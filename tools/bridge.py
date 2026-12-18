"""Provider-scoped bridge for non-ORM API call sites of the supplied Enterprise module.
No original source file is modified. Meta calls delegate to the original methods.
"""
from functools import wraps
from odoo.addons.whatsapp.tools.whatsapp_api import WhatsAppApi
from .openwa_api import OpenWA, is_openwa


def post_load():
    if getattr(WhatsAppApi, '_copier_openwa_bridge', False):
        return
    def adapt(name, handler):
        original = getattr(WhatsAppApi, name)
        @wraps(original)
        def dispatch(self, *args, **kwargs):
            if is_openwa(self.wa_account_id):
                return handler(OpenWA(self.wa_account_id), *args, **kwargs)
            return original(self, *args, **kwargs)
        setattr(WhatsAppApi, name, dispatch)

    adapt('_upload_whatsapp_document', lambda api, attachment: api.upload_reference(attachment))
    adapt('_get_whatsapp_document', lambda api, document_id: api.download(document_id))
    adapt('_send_whatsapp_to_identifier', lambda api, bsuid, number, message_type, send_vals, parent_message_id=False:
          api.send(number, message_type, send_vals, parent_message_id))
    adapt('_update_block_status', lambda api, operation, numbers: api.update_block(operation, numbers))
    WhatsAppApi._copier_openwa_bridge = True
