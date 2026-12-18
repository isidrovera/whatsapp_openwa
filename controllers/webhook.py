import hashlib
import hmac
import json
import logging

from odoo import http, fields
from odoo.http import request
from odoo.addons.whatsapp.tools.whatsapp_exception import WhatsAppError
from ..tools.openwa_api import OpenWA, is_openwa, status_from_ack, MEDIA

_logger = logging.getLogger(__name__)
RANK = {'outgoing': 0, 'sent': 1, 'delivered': 2, 'read': 3, 'replied': 4}


class OpenWAWebhook(http.Controller):
    @http.route('/whatsapp/openwa/webhook/<int:account_id>', type='http', auth='public',
                methods=['POST'], csrf=False)
    def receive(self, account_id, **kwargs):
        _logger.info('OpenWA webhook recibido: cuenta=%s db=%s', account_id, request.env.cr.dbname)

        def result(code, message):
            _logger.info('OpenWA webhook resultado: cuenta=%s HTTP=%s motivo=%s',
                         account_id, code, message)
            return request.make_json_response({'result': message}, status=code)

        account = request.env['whatsapp.account'].sudo().browse(account_id).exists()
        if not account or not account.active or not is_openwa(account) or not account.openwa_webhook_secret:
            return result(404, 'not found')
        neutral = request.env['ir.config_parameter'].sudo().get_bool('database.is_neutralized')
        if neutral:
            return result(403, 'neutralized')
        if request.httprequest.content_length and request.httprequest.content_length > 2 * 1024 * 1024:
            return result(413, 'payload too large')
        raw = request.httprequest.get_data()
        if len(raw) > 2 * 1024 * 1024:
            return result(413, 'payload too large')
        expected = 'sha256=' + hmac.new(account.openwa_webhook_secret.encode(), raw, hashlib.sha256).hexdigest()
        signature = request.httprequest.headers.get('X-OpenWA-Signature', '')
        if not hmac.compare_digest(signature, expected):
            return result(401, 'invalid signature')
        try:
            envelope = json.loads(raw)
            event, data = envelope['event'], envelope['data']
            if not isinstance(event, str) or not event:
                return result(400, 'invalid event')
            if not isinstance(data, dict) or envelope['sessionId'] != account.openwa_session_id:
                return result(403, 'invalid session')
        except (ValueError, TypeError, KeyError):
            return result(400, 'invalid body')

        if event == 'test':
            return result(200, 'test ok')

        _logger.info('OpenWA evento verificado: cuenta=%s evento=%r', account_id, event[:100])
        try:
            # Serialize callbacks per account; native unique msg_uid provides durable message deduplication.
            with request.env.cr.savepoint():
                request.env.cr.execute('SELECT pg_advisory_xact_lock(%s, %s)', (947213, account.id))
                return self._process(account, event, data, result)
        except WhatsAppError as e:
            _logger.warning('OpenWA webhook account %s: %s', account.id, e.failure_type or 'processing error')
            return result(503, 'retry')
        except Exception:
            _logger.exception('OpenWA webhook processing failed for account %s', account.id)
            return result(500, 'processing error')

    def _process(self, account, event, data, result):
        gateway = OpenWA(account)
        messages = request.env['whatsapp.message'].sudo()
        if event.startswith('session.'):
            state = data.get('status') or {'session.authenticated': 'authenticating', 'session.disconnected': 'disconnected'}.get(event)
            if state:
                account.write({'openwa_status': state, 'openwa_last_check': fields.Datetime.now()})
            return result(200, 'ok')
        raw_id = data.get('messageId') or data.get('id')
        if not isinstance(raw_id, str) or not raw_id:
            return result(200, 'no message id')
        uid = gateway.uid(raw_id)
        current = messages.search([('wa_account_id', '=', account.id), ('msg_uid', '=', uid)], limit=1)

        if event in ('message.ack', 'message.failed'):
            status = 'failed' if event == 'message.failed' else status_from_ack(data)
            if not status:
                return result(200, 'unsupported status')
            if not current:
                # A receipt may arrive before the sending transaction commits.
                return result(503, 'message not yet present')
            if current.message_type != 'outbound':
                return result(200, 'ignored')
            if current.state in ('cancel', 'replied') or (status == 'failed' and RANK.get(current.state, 0) >= 2):
                return result(200, 'ignored')
            if status != 'failed' and RANK.get(status, 0) < RANK.get(current.state, 0):
                return result(200, 'ignored')
            messages._process_statuses({'statuses': [{'id': uid, 'status': status}]})
            if status == 'failed':
                current.failure_reason = 'OpenWA: el proveedor informó un fallo.'
            return result(200, 'ok')

        if event == 'message.reaction':
            if not current or data.get('fromMe'):
                return result(200, 'ignored')
            sender = data.get('senderId') or data.get('from')
            number = gateway.resolve_phone(sender)
            if not number or number != current.mobile_number_formatted:
                return result(200, 'ignored')
            channel = account._find_active_channel(number, create_if_not_found=False)
            if channel and current.mail_message_id:
                current.mail_message_id._post_whatsapp_reaction(data.get('reaction') or '', channel.whatsapp_partner_id)
            return result(200, 'ok')

        if event != 'message.received' or current or data.get('fromMe') or data.get('isGroup'):
            return result(200, 'ignored')
        jid = data.get('chatId') or data.get('from')
        if data.get('kind') not in (None, 'individual') or not isinstance(jid, str) or not jid.endswith(('@c.us', '@s.whatsapp.net', '@lid')):
            return result(200, 'unsupported chat')
        number = gateway.resolve_phone(jid)
        if not number:
            return result(503, 'unresolved contact')
        name = data.get('pushName') or data.get('senderName') or number
        kind = {'chat': 'text', 'voice': 'audio', 'ptt': 'audio'}.get(data.get('type'), data.get('type'))
        msg = {'id': uid, 'from': number, 'type': kind}
        if kind == 'text':
            msg['text'] = {'body': str(data.get('body') or '')}
        elif kind in MEDIA:
            media = data.get('media') or {}
            if not isinstance(media, dict):
                media = {}
            mimetype = media.get('mimetype') or data.get('mimetype') or {'image': 'image/jpeg', 'video': 'video/mp4', 'audio': 'audio/ogg', 'sticker': 'image/webp'}.get(kind, 'application/octet-stream')
            msg[kind] = {'id': json.dumps([jid, raw_id, media.get('data')]), 'mime_type': mimetype,
                         'filename': media.get('filename') or data.get('filename'),
                         'caption': data.get('caption') or data.get('body') or '',
                         'voice': data.get('type') in ('ptt', 'voice')}
        elif kind == 'location':
            loc = data.get('location') or {}
            if loc.get('latitude') is None or loc.get('longitude') is None:
                return result(200, 'unsupported location')
            msg['location'] = loc
        elif data.get('body'):
            msg.update({'type': 'text', 'text': {'body': str(data['body'])}})
        else:
            return result(200, 'unsupported message type')

        quoted = data.get('quotedMessageId')
        if not quoted and isinstance(data.get('quotedMessage'), dict):
            quoted = data['quotedMessage'].get('id')
        if isinstance(quoted, str):
            parent_uid = gateway.uid(quoted)
            parent = messages.search([('wa_account_id', '=', account.id), ('msg_uid', '=', parent_uid),
                                      ('mobile_number_formatted', '=', number)], limit=1)
            if parent:
                msg['context'] = {'id': parent_uid}
        account._process_messages({'messages': [msg], 'contacts': [{'profile': {'name': str(name)[:180]}}]})
        return result(200, 'ok')
