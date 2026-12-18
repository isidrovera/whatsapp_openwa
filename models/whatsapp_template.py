from odoo import fields, models, _
from odoo.exceptions import AccessError, UserError
from ..tools.openwa_api import is_openwa


class WhatsappTemplate(models.Model):
    _inherit = 'whatsapp.template'

    wa_provider = fields.Selection(related='wa_account_id.wa_provider', readonly=True)

    def write(self, vals):
        if 'wa_account_id' in vals:
            new_account = self.env['whatsapp.account'].browse(vals['wa_account_id'])
            if any(t.wa_account_id != new_account and (is_openwa(t.wa_account_id) or is_openwa(new_account)) for t in self):
                vals = dict(vals, status='draft', quality='none', wa_template_uid=False)
        return super().write(vals)

    def button_submit_template(self):
        self.ensure_one()
        if not is_openwa(self.wa_account_id):
            return super().button_submit_template()
        if not self.env.user.has_group('whatsapp.group_whatsapp_admin'):
            raise AccessError(_('Solo un administrador de WhatsApp puede habilitar plantillas.'))
        self.check_access('write')
        if self.status != 'draft':
            raise UserError(_('La plantilla debe estar en borrador.'))
        if self.header_type in ('image', 'video', 'document') and not (self.header_attachment_id or self.report_id):
            raise UserError(_('Configure el archivo o reporte de encabezado.'))
        # Native composer and automations require approved; this is an internal flag only.
        self.write({'status': 'approved', 'quality': 'none', 'wa_template_uid': False})
        self.message_post(body=_('Plantilla habilitada localmente para OpenWA; no implica aprobación de Meta.'))

    def button_sync_template(self):
        self.ensure_one()
        if is_openwa(self.wa_account_id):
            raise UserError(_('Las plantillas OpenWA se administran exclusivamente en Odoo.'))
        return super().button_sync_template()
