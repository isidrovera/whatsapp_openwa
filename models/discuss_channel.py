from datetime import timedelta
from odoo import api, fields, models


class DiscussChannel(models.Model):
    _inherit = 'discuss.channel'

    @api.depends('last_wa_mail_message_id', 'wa_account_id.wa_provider', 'wa_account_id.openwa_unlimited_chat')
    def _compute_whatsapp_channel_valid_until(self):
        super()._compute_whatsapp_channel_valid_until()
        for channel in self:
            account = channel.wa_account_id.sudo()
            if channel.channel_type == 'whatsapp' and account.wa_provider == 'openwa' and account.openwa_unlimited_chat:
                # Native JS uses this timestamp and a browser timer (max ~24.8 days).
                channel.whatsapp_channel_valid_until = fields.Datetime.now() + timedelta(days=14)
