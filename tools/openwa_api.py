import base64
import hashlib
import json
import re
from urllib.parse import quote, urlsplit

import requests
from odoo.addons.whatsapp.tools.whatsapp_exception import WhatsAppError
from odoo import modules

MEDIA = {'image', 'video', 'audio', 'document', 'sticker'}
MAX_MEDIA = 32 * 1024 * 1024


def is_openwa(account):
    return bool(account and 'wa_provider' in account._fields and account.wa_provider == 'openwa')


def chat_id(number):
    value = str(number or '').strip()
    if not re.fullmatch(r'\+?\d{7,15}', value):
        raise WhatsAppError('Número internacional inválido.', failure_type='phone_invalid')
    return value.lstrip('+') + '@c.us'


def status_from_ack(data):
    status = data.get('status')
    if status in ('sent', 'delivered', 'read', 'failed'):
        return status
    if status == 'played':
        return 'read'
    return {-1: 'failed', 1: 'sent', 2: 'delivered', 3: 'read', 4: 'read'}.get(data.get('ack'))


def render_template(template, values):
    """Reuse native prepared components; translate their transport representation to text/media."""
    components = values.get('components', [])
    header, body, footer = template.header_text or '', template.body or '', template.footer_text or ''
    media = None
    for component in components:
        kind = component.get('type')
        params = component.get('parameters', [])
        if kind == 'header' and params:
            p = params[0]
            if p['type'] == 'text':
                for var in template.variable_ids.filtered(lambda v: v.line_type == 'header'):
                    header = header.replace(var.name, str(p.get('text', '')))
            elif p['type'] in MEDIA:
                media = (p['type'], dict(p[p['type']]))
            elif p['type'] == 'location':
                loc = p['location']
                header = '\n'.join(filter(None, [loc.get('name'), loc.get('address'),
                    'https://maps.google.com/?q=%s,%s' % (loc['latitude'], loc['longitude'])]))
        elif kind == 'body':
            variables = template.variable_ids.filtered(lambda v: v.line_type == 'body')
            variables = variables.sorted(key=lambda v: template.body.find(v.name) if template.variable_type == 'named' else v._extract_variable_value())
            # Replace all placeholders simultaneously; values may themselves contain braces.
            substitutions = {v.name: str(p.get('text', '')) for v, p in zip(variables, params)}
            if substitutions:
                body = re.sub('|'.join(re.escape(k) for k in sorted(substitutions, key=len, reverse=True)), lambda m: substitutions[m.group()], body)
    lines = [header if template.header_type in ('text', 'location') else '', body, footer]
    suffixes = {str(c.get('index')): c.get('parameters', [{}])[0].get('text', '')
                for c in components if c.get('type') == 'button' and c.get('parameters')}
    for i, button in enumerate(template.button_ids):
        url = button.website_url or ''
        if url:
            suffix = suffixes.get(str(i), '')
            if suffix:
                url = url.rstrip('/') + '/' + suffix.lstrip('/')
            lines.append('%s: %s' % (button.name, url))
        else:
            phone = getattr(button, 'call_number', False) or getattr(button, 'phone_number', False)
            lines.append('%s%s' % (button.name, ': ' + str(phone) if phone else ''))
    return '\n\n'.join(x for x in lines if x), media


def render_interactive(vals):
    head = vals.get('header') or {}
    media = (head['type'], dict(head[head['type']])) if head.get('type') in MEDIA else None
    lines = [head.get('text'), (vals.get('body') or {}).get('text'), (vals.get('footer') or {}).get('text')]
    action = vals.get('action') or {}
    if action.get('parameters'):
        p = action['parameters']
        lines.append('%s: %s' % (p.get('display_text', ''), p.get('url', '')))
    for b in action.get('buttons', []):
        lines.append(b.get('reply', {}).get('title'))
    for section in action.get('sections', []):
        lines.append(section.get('title'))
        lines.extend(' — '.join(filter(None, [r.get('title'), r.get('description')])) for r in section.get('rows', []))
    return '\n\n'.join(x for x in lines if x), media


class OpenWA:
    def __init__(self, account):
        self.account = account
        self.config = account.sudo()
        self.session = self.config.openwa_session_id or ''

    def uid(self, raw):
        return 'openwa:%s:%s' % (self.session, raw)

    def raw_uid(self, uid):
        prefix = self.uid('')
        if not uid or not uid.startswith(prefix):
            raise WhatsAppError('El mensaje citado pertenece a otra sesión.', failure_type='unknown')
        return uid[len(prefix):]

    def request(self, method, path='', payload=None, binary=False, key=None):
        if modules.module.current_test:
            raise WhatsAppError('Solicitudes externas deshabilitadas durante tests.')
        neutral = self.account.env['ir.config_parameter'].sudo().get_bool('database.is_neutralized')
        if neutral:
            raise WhatsAppError('OpenWA deshabilitado en una base neutralizada.', failure_type='account')
        cfg = self.config
        if not cfg.active or not cfg.openwa_url or not cfg.openwa_api_key or not self.session:
            raise WhatsAppError('Configure la cuenta OpenWA activa.', failure_type='account')
        base = cfg.openwa_url.rstrip('/')
        if not base.endswith('/api'):
            base += '/api'
        headers = {'X-API-Key': cfg.openwa_api_key, 'Accept': 'application/json'}
        if key:
            headers['Idempotency-Key'] = key
        try:
            with requests.request(method, base + '/sessions/' + quote(self.session, safe='') + path,
                                  json=payload, headers=headers, timeout=(5, 45), allow_redirects=False, stream=binary) as response:
                if not 200 <= response.status_code < 300:
                    # Do not leak credentials or gateway payloads into Odoo logs.
                    raise WhatsAppError('OpenWA HTTP %s. Revise el servidor y el historial antes de reintentar.' % response.status_code,
                                        failure_type='account' if response.status_code in (401, 403) else 'unknown')
                if binary:
                    chunks, size = [], 0
                    for chunk in response.iter_content(65536):
                        size += len(chunk)
                        if size > MAX_MEDIA:
                            raise WhatsAppError('Adjunto supera el límite de 32 MB.')
                        chunks.append(chunk)
                    return b''.join(chunks)
                if response.status_code == 204 or not response.content:
                    return {}
                return response.json()
        except requests.RequestException as e:
            raise WhatsAppError('OpenWA sin respuesta confirmada; compruebe el chat antes de reenviar.', failure_type='unknown') from e
        except ValueError as e:
            raise WhatsAppError('Respuesta de OpenWA no válida.', failure_type='unknown') from e

    def session_info(self):
        result = self.request('GET')
        return result.get('data', result)

    def resolve_phone(self, jid):
        if not isinstance(jid, str):
            return None
        if re.fullmatch(r'\d{7,15}@(c\.us|s\.whatsapp\.net)', jid):
            return jid.split('@')[0]
        if re.fullmatch(r'\d+@lid', jid):
            result = self.request('GET', '/contacts/%s/phone' % quote(jid, safe=''))
            number = result.get('phone') or result.get('phoneNumber') or result.get('number')
            if isinstance(number, str):
                number = number.split('@')[0].lstrip('+')
                if re.fullmatch(r'\d{7,15}', number):
                    return number
        return None

    def upload_reference(self, attachment):
        attachment.ensure_one()
        attachment.check_access('read')
        # Local pointer, not uploaded until the send route consumes it.
        return 'odoo-attachment:%d' % attachment.id

    def media_payload(self, values):
        if values.get('link'):
            if urlsplit(values['link']).scheme not in ('http', 'https'):
                raise WhatsAppError('URL de adjunto inválida.')
            return {'url': values['link'], **({'filename': values['filename']} if values.get('filename') else {})}
        ref = values.get('id', '')
        if not re.fullmatch(r'odoo-attachment:\d+', ref):
            raise WhatsAppError('Referencia de adjunto inválida.')
        attachment = self.account.env['ir.attachment'].browse(int(ref.split(':')[1])).exists()
        if not attachment:
            raise WhatsAppError('Adjunto no encontrado.')
        attachment.check_access('read')
        if attachment.file_size > MAX_MEDIA:
            raise WhatsAppError('Adjunto supera el límite de 32 MB.')
        # Odoo 20 exposes a BinaryValue (e.g. LocalBinaryFile) rather than raw bytes.
        data = attachment.raw
        if not isinstance(data, (bytes, bytearray, memoryview)):
            try:
                data = getattr(data, 'content', None)
            except OSError as e:
                raise WhatsAppError('No se pudo leer el adjunto de Odoo.') from e
        if not isinstance(data, (bytes, bytearray, memoryview)) or not data or len(data) > MAX_MEDIA:
            raise WhatsAppError('Adjunto vacío, inválido o superior a 32 MB.')
        return {'base64': base64.b64encode(data).decode(), 'mimetype': attachment.mimetype or 'application/octet-stream',
                'filename': values.get('filename') or attachment.name}

    def download(self, reference):
        try:
            parts = json.loads(reference)
            jid, mid = parts[:2]
            if len(parts) == 3 and parts[2]:
                data = base64.b64decode(parts[2], validate=True)
                if len(data) > MAX_MEDIA:
                    raise WhatsAppError('Adjunto supera el límite de 32 MB.')
                return data
        except (ValueError, TypeError):
            raise WhatsAppError('Referencia multimedia OpenWA inválida.')
        return self.request('GET', '/messages/%s/%s/media' % (quote(jid, safe=''), quote(mid, safe='')), binary=True)

    def send(self, number, message_type, vals, parent=False, message=None):
        target = chat_id(number)
        text = None
        media = None
        if message_type == 'template':
            if not message or not message.wa_template_id:
                raise WhatsAppError('Falta la plantilla local.')
            text, media = render_template(message.wa_template_id, vals)
        elif message_type == 'interactive':
            text, media = render_interactive(vals)
        elif message_type == 'text':
            text = vals.get('body', '')
        elif message_type in MEDIA:
            media = (message_type, vals)
            text = vals.get('caption')
        elif message_type == 'reaction':
            self.request('POST', '/messages/react', {'chatId': target, 'messageId': self.raw_uid(vals.get('message_id')), 'emoji': vals.get('emoji', '')})
            return {'msg_uid': vals.get('message_id')}
        else:
            raise WhatsAppError('Tipo de mensaje OpenWA no soportado: %s' % message_type)
        payload = {'chatId': target}
        if parent:
            payload['quotedMessageId'] = self.raw_uid(parent)
        if media:
            kind, source = media
            payload.update(self.media_payload(source))
            if text and kind in ('image', 'video', 'document'):
                payload['caption'] = text
            if kind == 'audio' and source.get('voice'):
                payload['ptt'] = True
        else:
            kind = 'text'
            if not text:
                raise WhatsAppError('El mensaje está vacío.')
            payload['text'] = text
        key = None
        if message:
            dbuuid = self.account.env['ir.config_parameter'].sudo().get_str('database.uuid')
            key = hashlib.sha256(('%s:%s:%s' % (dbuuid, self.session, message.id)).encode()).hexdigest()
        response = self.request('POST', '/messages/send-' + kind, payload, key=key)
        response = response.get('data', response)
        mid = response.get('messageId') or response.get('id')
        if isinstance(mid, dict):
            mid = mid.get('_serialized') or mid.get('id')
        if not isinstance(mid, str) or not mid:
            raise WhatsAppError('OpenWA no devolvió ID. Compruebe el chat antes de reenviar.', failure_type='unknown')
        return {'msg_uid': self.uid(mid), 'wa_id': number}

    def update_block(self, operation, numbers):
        updated, failures = [], {}
        for number in numbers:
            try:
                self.request('POST' if operation == 'block' else 'DELETE',
                             '/contacts/%s/block' % quote(chat_id(number), safe=''))
                updated.append(number)
            except WhatsAppError as e:
                failures[number] = str(e)
        return {'updated_numbers': set(updated), 'failures': failures}
