"""Standalone transport unit tests with stubbed Odoo imports. No real calls."""
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock

try:
    import requests
except ImportError:
    sys.modules['requests'] = types.ModuleType('requests')

for name in ('odoo', 'odoo.addons', 'odoo.addons.whatsapp', 'odoo.addons.whatsapp.tools',
             'odoo.addons.whatsapp.tools.whatsapp_exception'):
    sys.modules.setdefault(name, types.ModuleType(name))
sys.modules['odoo'].modules = types.SimpleNamespace(module=types.SimpleNamespace(current_test=False))


class WhatsAppError(Exception):
    def __init__(self, message='', failure_type=None):
        super().__init__(message)
        self.failure_type = failure_type


sys.modules['odoo.addons.whatsapp.tools.whatsapp_exception'].WhatsAppError = WhatsAppError
spec = importlib.util.spec_from_file_location('adapter', Path(__file__).parents[1] / 'tools/openwa_api.py')
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.account = Mock()
        self.account.sudo.return_value = self.account
        self.account.openwa_session_id = 'b799bf2b-8d25-4242-81ae-c4672fa6f138'
        self.gateway = adapter.OpenWA(self.account)
        self.gateway.request = Mock(return_value={'messageId': 'true_51999999999@c.us_id'})

    def test_phone(self):
        self.assertEqual(adapter.chat_id('+51999999999'), '51999999999@c.us')
        with self.assertRaises(WhatsAppError):
            adapter.chat_id('99999@lid')

    def test_status(self):
        self.assertEqual(adapter.status_from_ack({'ack': 3}), 'read')
        self.assertEqual(adapter.status_from_ack({'status': 'delivered'}), 'delivered')

    def test_send_text(self):
        result = self.gateway.send('51999999999', 'text', {'body': 'Hola'})
        self.assertEqual(self.gateway.request.call_args.args,
                         ('POST', '/messages/send-text', {'chatId': '51999999999@c.us', 'text': 'Hola'}))
        self.assertEqual(result['msg_uid'], self.gateway.uid('true_51999999999@c.us_id'))

    def test_reply_scope(self):
        with self.assertRaises(WhatsAppError):
            self.gateway.send('51999999999', 'text', {'body': 'Hola'}, 'wamid.meta')
        self.gateway.request.assert_not_called()
        self.gateway.send('51999999999', 'text', {'body': 'Hola'}, self.gateway.uid('message-1'))
        self.assertEqual(self.gateway.request.call_args.args[2]['quotedMessageId'], 'message-1')

    def test_lid(self):
        self.gateway.request.return_value = {'phone': '51999999999'}
        self.assertEqual(self.gateway.resolve_phone('12345@lid'), '51999999999')
        self.assertIsNone(self.gateway.resolve_phone('12345@g.us'))

    def test_media_url(self):
        self.gateway.send('51999999999', 'document', {'link': 'https://example.com/a.pdf', 'filename': 'a.pdf', 'caption': 'PDF'})
        payload = self.gateway.request.call_args.args[2]
        self.assertEqual(payload['filename'], 'a.pdf')
        self.assertEqual(payload['caption'], 'PDF')

    def test_interactive_text_fallback(self):
        text, media = adapter.render_interactive({'body': {'text': 'Seleccione'}, 'action': {'buttons': [{'reply': {'title': 'Soporte'}}]}})
        self.assertEqual(text, 'Seleccione\n\nSoporte')
        self.assertIsNone(media)

    def test_media_inline(self):
        self.assertEqual(self.gateway.download('["51999999999@c.us", "m1", "aG9sYQ=="]'), b'hola')
        self.gateway.request.assert_not_called()

    def test_ack_failure(self):
        self.gateway.request.return_value = {}
        with self.assertRaises(WhatsAppError):
            self.gateway.send('51999999999', 'text', {'body': 'Hola'})


if __name__ == '__main__':
    unittest.main(verbosity=2)
