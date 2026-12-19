import secrets
import uuid
from urllib.parse import quote, urlsplit

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.addons.whatsapp.tools.whatsapp_exception import WhatsAppError
from ..tools.openwa_api import OpenWA, is_openwa

ADMIN = 'whatsapp.group_whatsapp_admin'
EVENTS = ['message.received', 'message.ack', 'message.failed', 'message.reaction',
          'session.status', 'session.authenticated', 'session.disconnected']


class WhatsappAccount(models.Model):
    _inherit = 'whatsapp.account'

    wa_provider = fields.Selection([('meta', 'Meta Cloud API'), ('openwa', 'OpenWA')],
                                   required=True, default='meta', tracking=True, index=True)
    # Meta fields remain mandatory for Meta via conditional validation below.
    app_uid = fields.Char(required=False)
    account_uid = fields.Char(required=False)
    phone_uid = fields.Char(required=False)
    openwa_url = fields.Char('URL del servidor OpenWA', groups=ADMIN, copy=False)
    openwa_api_key = fields.Char('API Key', groups=ADMIN, copy=False)
    openwa_session_id = fields.Char('UUID de sesión', copy=False, index=True)
    openwa_webhook_secret = fields.Char('Secreto del webhook', groups=ADMIN, copy=False,
                                       default=lambda self: secrets.token_urlsafe(32))
    openwa_webhook_id = fields.Char('ID del webhook', groups=ADMIN, copy=False, readonly=True)
    openwa_webhook_base_url = fields.Char(
        'URL base de recepción OpenWA', groups=ADMIN, copy=False,
        help='Opcional. URL base pública o interna de Odoo, sin la ruta del webhook. '
             'Si se deja vacío se usa la URL pública de Odoo.')
    openwa_webhook_url = fields.Char('URL de recepción OpenWA', compute='_compute_openwa_webhook_url', groups=ADMIN)
    openwa_status = fields.Char('Estado OpenWA', readonly=True, copy=False)
    openwa_unlimited_chat = fields.Boolean('Permitir conversaciones sin límite Meta de 24 h', default=True)
    openwa_last_check = fields.Datetime('Última verificación', readonly=True, copy=False)

    _check_app_credentials = models.Constraint(
        """CHECK (wa_provider = 'openwa' OR COALESCE(is_oauth_onboarded, false)
              OR (COALESCE(app_secret, '') != '' AND COALESCE(token, '') != ''))""",
        'App Secret y Access Token son obligatorios para Meta salvo OAuth.',
    )
    _openwa_session_unique = models.Constraint(
        'unique(openwa_session_id)', 'La sesión OpenWA ya está vinculada a otra cuenta.')

    @api.constrains('wa_provider', 'app_uid', 'account_uid', 'phone_uid', 'openwa_url', 'openwa_session_id',
                    'openwa_api_key', 'openwa_webhook_secret')
    def _check_provider_credentials(self):
        for account in self.sudo():
            if account.wa_provider == 'meta':
                if not all((account.app_uid, account.account_uid, account.phone_uid)):
                    raise ValidationError(_('Meta requiere App ID, Account ID y Phone Number ID.'))
                continue
            url = urlsplit(account.openwa_url or '')
            if url.scheme not in ('http', 'https') or not url.hostname or url.username or url.password or url.query or url.fragment:
                raise ValidationError(_('Ingrese una URL HTTP(S) de OpenWA sin credenciales, consulta ni fragmento.'))
            try:
                if str(uuid.UUID(account.openwa_session_id or '')) != account.openwa_session_id:
                    raise ValueError()
            except (ValueError, AttributeError):
                raise ValidationError(_('Ingrese el UUID completo de sesión en minúsculas, no la API Key.'))
            if not account.openwa_api_key or len(account.openwa_webhook_secret or '') < 24:
                raise ValidationError(_('Configure API Key y secreto de webhook de al menos 24 caracteres.'))
            if account.is_oauth_onboarded:
                raise ValidationError(_('No convierta una cuenta OAuth de Meta; cree otra cuenta OpenWA.'))

    @api.constrains('wa_provider', 'openwa_webhook_base_url')
    def _check_openwa_webhook_base_url(self):
        for account in self.sudo():
            if account.wa_provider != 'openwa' or not account.openwa_webhook_base_url:
                continue
            base = account.openwa_webhook_base_url.strip()
            try:
                url = urlsplit(base)
                port = url.port
                valid = (
                    url.scheme in ('http', 'https') and bool(url.hostname)
                    and url.username is None and url.password is None
                    and url.path in ('', '/') and not url.query and not url.fragment
                    and '?' not in base and '#' not in base
                    and not any(c.isspace() for c in base)
                    and (port is None or 1 <= port <= 65535)
                )
            except ValueError:
                valid = False
            if not valid:
                raise ValidationError(_('Ingrese una URL base HTTP(S) de Odoo válida, '
                                        'sin credenciales, ruta, consulta ni fragmento.'))

    def write(self, vals):
        if any(key in vals for key in ('wa_provider', 'openwa_session_id')):
            for account in self:
                changing = any(key in vals and vals[key] != account[key] for key in ('wa_provider', 'openwa_session_id'))
                if changing and (account.is_oauth_onboarded or
                    self.env['whatsapp.message'].sudo().search_count([('wa_account_id', '=', account.id)], limit=1) or
                    self.env['whatsapp.template'].sudo().search_count([('wa_account_id', '=', account.id)], limit=1) or
                    self.env['discuss.channel'].sudo().search_count([('wa_account_id', '=', account.id)], limit=1)):
                    raise UserError(_('No cambie el proveedor o sesión de una cuenta con historial. Cree otra cuenta.'))
        return super().write(vals)

    @api.depends('wa_provider', 'openwa_webhook_base_url')
    def _compute_openwa_webhook_url(self):
        for account in self:
            if not account.id or account.wa_provider != 'openwa':
                account.openwa_webhook_url = False
                continue
            base = (account.openwa_webhook_base_url or '').strip() or account.get_base_url()
            account.openwa_webhook_url = '%s/whatsapp/openwa/webhook/%s' % (base.rstrip('/'), account.id)

    @api.depends('wa_provider', 'openwa_status', 'is_oauth_onboarded', 'is_phone_registered', 'is_webhook_subscribed')
    def _compute_state(self):
        meta = self.filtered(lambda x: x.wa_provider != 'openwa')
        super(WhatsappAccount, meta)._compute_state()
        for account in self - meta:
            account.state = 'connected' if account.openwa_status == 'ready' else 'disconnected'

    def _check_openwa_admin(self):
        self.ensure_one()
        self.check_access('write')
        if not self.env.user.has_group(ADMIN):
            raise AccessError(_('Se requiere ser administrador de WhatsApp.'))

    def _openwa_refresh(self):
        self.ensure_one()
        info = OpenWA(self).session_info()
        self.write({'openwa_status': info.get('status') or 'unknown',
                    'phone_number': info.get('phone') or self.phone_number,
                    'openwa_last_check': fields.Datetime.now()})
        return info

    def button_test_connection(self):
        self.ensure_one()
        if not is_openwa(self):
            return super().button_test_connection()
        self._check_openwa_admin()
        try:
            info = self._openwa_refresh()
        except WhatsAppError as e:
            raise UserError(e.error_message or str(e))
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'title': _('OpenWA'), 'message': _('Estado de sesión: %s', info.get('status')),
                           'type': 'success' if info.get('status') == 'ready' else 'warning', 'sticky': True}}

    def action_openwa_webhook(self):
        self._check_openwa_admin()
        if not is_openwa(self):
            raise UserError(_('Seleccione OpenWA.'))
        api_client = OpenWA(self)
        payload = {'url': self.openwa_webhook_url, 'events': EVENTS, 'secret': self.openwa_webhook_secret, 'active': True}
        try:
            existing = api_client.request('GET', '/webhooks')
            if isinstance(existing, dict):
                existing = existing.get('data', existing.get('items'))
            if not isinstance(existing, list) or any(
                not isinstance(item, dict) or not isinstance(item.get('id'), str)
                or not item['id'] or not isinstance(item.get('url'), str)
                for item in existing
            ):
                raise UserError(_('No se pudo verificar la lista de webhooks de OpenWA.'))

            # Update the registered webhook when the URL changes, instead of creating a second one.
            registered = [item for item in existing if item['id'] == self.openwa_webhook_id]
            candidates = [item for item in existing if item['url'] == payload['url']]
            if len(registered) > 1 or len(candidates) > 1:
                raise UserError(_('Hay varios webhooks coincidentes. Revise los duplicados en OpenWA.'))
            if registered and candidates and registered[0]['id'] != candidates[0]['id']:
                raise UserError(_('Ya existe otro webhook para la nueva URL. Revise los duplicados en OpenWA.'))
            if registered or candidates:
                hook_id = (registered or candidates)[0]['id']
                api_client.request('PUT', '/webhooks/' + quote(hook_id, safe=''), payload)
            else:
                result = api_client.request('POST', '/webhooks', {k: v for k, v in payload.items() if k != 'active'})
                hook_id = result.get('id') or (result.get('data') or {}).get('id')
                if not hook_id:
                    raise UserError(_('No se recibió ID de webhook. Revise OpenWA antes de repetir.'))
            self.openwa_webhook_id = hook_id
        except WhatsAppError as e:
            raise UserError(e.error_message or str(e))
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'title': _('OpenWA'), 'message': _('Webhook configurado.'), 'type': 'success',
                           'next': {'type': 'ir.actions.client', 'tag': 'reload'}}}

    def action_openwa_disable_webhook(self):
        self._check_openwa_admin()
        if not is_openwa(self) or not self.openwa_webhook_id:
            return
        try:
            OpenWA(self).request('PUT', '/webhooks/' + quote(self.openwa_webhook_id, safe=''), {'active': False})
        except WhatsAppError as e:
            raise UserError(e.error_message or str(e))
        self.openwa_webhook_id = False

    def button_sync_whatsapp_account_templates(self):
        self.ensure_one()
        if is_openwa(self):
            return self.action_open_templates()
        return super().button_sync_whatsapp_account_templates()

    @api.model
    def _cron_openwa_status(self):
        for account in self.sudo().search([('wa_provider', '=', 'openwa')]):
            try:
                account._openwa_refresh()
            except WhatsAppError:
                account.write({'openwa_status': 'unreachable', 'openwa_last_check': fields.Datetime.now()})
