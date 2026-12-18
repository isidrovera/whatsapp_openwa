from odoo import models
from ..tools.openwa_api import OpenWA, is_openwa


class WhatsappMessage(models.Model):
    _inherit = 'whatsapp.message'

    def _send_with_identifier(self, wa_api, **send_kwargs):
        self.ensure_one()
        if not is_openwa(self.wa_account_id):
            return super()._send_with_identifier(wa_api, **send_kwargs)
        return OpenWA(self.wa_account_id).send(
            self.mobile_number_formatted,
            send_kwargs['message_type'], send_kwargs['send_vals'],
            send_kwargs.get('parent_message_id'), message=self,
        )
