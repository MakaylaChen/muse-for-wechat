import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from unittest.mock import patch

from muse_wechat.core import BridgeError, Controller, DemoBridge, LiveBridge, make_muse_bundle, same_code
from muse_wechat.server import instance_lock, make_server, reopen_existing


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.c = Controller(self.temp.name, demo=True)

    def tearDown(self):
        self.c.close()
        self.temp.cleanup()

    def ready(self):
        self.c.dispatch('connect')
        self.c.dispatch('demo-scan')
        self.c.tick()
        self.c.dispatch('demo-bind', self.c.state['bindingCode'])
        self.c.tick()
        self.assertEqual(self.c.state['phase'], 'ready')

    def message(self, identity='123', text='你好', owner='demo-owner'):
        return {'message_id': identity, 'from_user_id': owner, 'context_token': 'demo', 'kind': 'text', 'text': text}

    def test_unicode_challenge_and_wrong_owner(self):
        self.assertTrue(same_code('绑定-ABCD1234', '绑定-ABCD1234'))
        self.c.dispatch('connect')
        self.c.dispatch('demo-scan')
        self.c.tick()
        self.c.dispatch('demo-bind', '不是验证码')
        self.c.tick()
        self.assertEqual(self.c.state['phase'], 'binding')
        self.assertIsNone(self.c.bridge.owner())
        self.c.dispatch('demo-bind', self.c.state['bindingCode'])
        self.c.tick()
        self.assertEqual(self.c.state['phase'], 'ready')

    def test_binding_deadline_fails_closed(self):
        self.c.bridge.logged = True
        self.c.begin_bind()
        self.c.deadline = time.monotonic() - 1
        with self.assertRaisesRegex(BridgeError, 'BIND_TIMEOUT'):
            self.c.tick()
        self.assertIsNone(self.c.bridge.owner())

    def test_full_round_trip(self):
        self.ready()
        self.c.dispatch('start')
        self.c.dispatch('test')
        self.c.dispatch('demo-message', self.c.state['testCode'])
        self.c.tick()
        self.assertTrue(self.c.state['phoneConfirmed'])
        self.assertEqual(self.c.state['received'], 1)
        self.assertFalse(self.c.state['museConnected'])
        self.assertEqual(self.c.state['delivery'], 'simulated')

    def test_dedupe_stable_when_batch_grouping_changes(self):
        self.ready()
        a, b = self.message('a'), self.message('b')
        self.c.ingest({'msgs': [a, b]})
        self.c.ingest({'msgs': [b]})
        self.c.process()
        self.assertEqual(self.c.state['received'], 2)
        self.assertEqual(len(self.c.bridge.sent), 2)

    def test_stranger_not_queued(self):
        self.ready()
        self.c.ingest({'msgs': [self.message(owner='stranger')]})
        self.assertEqual(self.c.db.execute('SELECT COUNT(*) FROM inbox').fetchone()[0], 0)

    def test_queue_durable_before_cursor_commit(self):
        self.ready()
        def crash(_):
            self.assertEqual(self.c.db.execute('SELECT COUNT(*) FROM inbox').fetchone()[0], 1)
            raise OSError('simulated commit crash')
        self.c.bridge.commit = crash
        with self.assertRaises(OSError): self.c.ingest({'msgs': [self.message()]})
        self.assertEqual(self.c.db.execute('SELECT status FROM inbox').fetchone()[0], 'received')

    def test_ambiguous_send_never_automatically_repeated(self):
        self.ready()
        self.c.ingest({'msgs': [self.message()]})
        with patch.object(self.c.bridge, 'send', side_effect=BridgeError('SEND')) as send:
            self.c.process()
            self.c.process()
            self.assertEqual(send.call_count, 1)
        self.assertEqual(self.c.state['delivery'], 'unconfirmed')

    def test_crash_after_send_intent_never_repeats(self):
        self.ready()
        self.c.ingest({'msgs': [self.message()]})
        with self.c.db: self.c.db.execute('UPDATE inbox SET status="sending"')
        with patch.object(self.c.bridge, 'send') as send:
            self.c.process()
            send.assert_not_called()

    def test_reconnect_and_stop(self):
        self.ready()
        self.c.dispatch('start')
        self.c.bridge.failures = 1
        with self.assertRaisesRegex(BridgeError, 'NETWORK'): self.c.tick()
        self.c.tick()
        self.assertEqual(self.c.state['phase'], 'running')
        self.c.submit('stop')
        self.c.tick()
        self.assertEqual(self.c.state['phase'], 'stopped')
        self.assertFalse(self.c.running)

    def test_reauthorize_clears_demo_owner_and_queue(self):
        self.ready()
        self.c.ingest({'msgs': [self.message()]})
        self.c.dispatch('reauthorize')
        self.assertEqual(self.c.state['phase'], 'qr')
        self.assertIsNone(self.c.bridge.owner())
        self.assertEqual(self.c.db.execute('SELECT COUNT(*) FROM inbox').fetchone()[0], 0)

    def test_invalid_transition(self):
        with self.assertRaisesRegex(BridgeError, 'STATE'): self.c.dispatch('start')
        with self.assertRaisesRegex(BridgeError, 'STATE'): self.c.dispatch('test')

    def test_snapshot_has_no_chat_or_tokens(self):
        self.ready()
        self.c.ingest({'msgs': [self.message(text='SENSITIVE_TEXT')]})
        snapshot = json.dumps(self.c.snapshot())
        self.assertNotIn('SENSITIVE_TEXT', snapshot)
        self.assertNotIn('context_token', snapshot)

    def test_instance_lock(self):
        with instance_lock(Path(self.temp.name)):
            with self.assertRaises(OSError): instance_lock(Path(self.temp.name))

    def test_reopening_running_app_opens_same_local_ui(self):
        url = 'http://127.0.0.1:12345/#token=' + 'a' * 43
        (Path(self.temp.name) / 'ui-access.json').write_text(json.dumps({'url':url}))
        with patch('webbrowser.open') as browser:
            self.assertTrue(reopen_existing(Path(self.temp.name)))
            browser.assert_called_once_with(url)

    def test_reopen_rejects_external_address(self):
        (Path(self.temp.name) / 'ui-access.json').write_text(json.dumps({'url':'https://evil.example/#token=' + 'a' * 43}))
        with patch('webbrowser.open') as browser:
            self.assertFalse(reopen_existing(Path(self.temp.name)))
            browser.assert_not_called()


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.bridge = LiveBridge(Path(self.temp.name))

    def tearDown(self): self.temp.cleanup()

    def response(self, data):
        result = unittest.mock.MagicMock()
        result.__enter__.return_value.read.return_value = json.dumps(data).encode()
        return result

    def test_current_errcode_minus14_normalized(self):
        with patch('urllib.request.urlopen', return_value=self.response({'ret': -1, 'errcode': -14})):
            result = self.bridge.ilink.api('GET', 'test')
        self.assertEqual(result['code'], -14)

    def test_application_error_not_accepted_as_empty_poll(self):
        self.bridge.ilink.save_session({'bot_token': 'fake'})
        with patch('urllib.request.urlopen', return_value=self.response({'ret': -9, 'errcode': 99})):
            with self.assertRaisesRegex(BridgeError, 'PROTOCOL'): self.bridge.poll()

    def test_silent_send_without_message_id_fails(self):
        self.bridge.ilink.save_session({'bot_token': 'fake'})
        with patch('urllib.request.urlopen', return_value=self.response({'ret': 0})):
            with self.assertRaisesRegex(BridgeError, 'SEND'):
                self.bridge.send('owner', 'fake-context', 'hello', 'stable-key')

    def test_extra_verification_not_bypassed(self):
        with patch.object(self.bridge.ilink, 'api', return_value={'status': 'confirmed', 'bot_token': 'fake', 'need_verifycode': True}):
            with self.assertRaisesRegex(BridgeError, 'VERIFY'): self.bridge.login('fake')
        self.assertFalse(self.bridge.authorized())

    def test_external_login_redirect_not_followed(self):
        with patch.object(self.bridge.ilink, 'api', return_value={'redirect_url': 'http://localhost/private'}):
            with self.assertRaisesRegex(BridgeError, 'VERIFY'): self.bridge.login('fake')

    def test_bind_accepts_only_matching_sender(self):
        self.bridge.ilink.save_session({'bot_token': 'fake'})
        def msg(sender, text):
            return {'message_type': 1, 'from_user_id': sender, 'context_token': 'context', 'item_list': [{'type':1, 'text_item':{'text':text}}]}
        with patch.object(self.bridge.ilink, 'api', return_value={'msgs':[msg('stranger','hello'),msg('owner','绑定-12345678')]}):
            self.assertTrue(self.bridge.bind_poll('绑定-12345678'))
        self.assertEqual(self.bridge.owner(), 'owner')

    def test_qr_url_generated_locally(self):
        with patch.object(self.bridge.ilink, '_fetch_qrcode', return_value={'qrcode':'opaque', 'qrcode_img_content':'https://example.com/scan'}):
            identity, image = self.bridge.qr()
        self.assertEqual(identity, 'opaque')
        self.assertTrue(image.startswith('data:image/svg+xml;base64,'))

    def test_malformed_qr_not_rendered(self):
        with patch.object(self.bridge.ilink, '_fetch_qrcode', return_value={'qrcode':'opaque', 'qrcode_img_content':'javascript:alert(1)'}):
            with self.assertRaisesRegex(BridgeError, 'PROTOCOL'): self.bridge.qr()


class HTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.c = Controller(cls.temp.name, demo=True)
        cls.server = make_server(cls.c)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.c.close()
        cls.temp.cleanup()

    def call(self, path='/api/state', headers=None, data=None):
        req = urllib.request.Request(self.base + path, headers=headers or {}, data=data)
        return urllib.request.urlopen(req)

    def test_root_security_headers(self):
        with self.call('/') as r:
            self.assertIn('frame-ancestors', r.headers['Content-Security-Policy'])
            self.assertEqual(r.headers['Cache-Control'], 'no-store')

    def test_state_requires_per_launch_bearer(self):
        with self.assertRaises(urllib.error.HTTPError) as e: self.call()
        self.assertEqual(e.exception.code, 403)
        e.exception.close()
        with self.call(headers={'X-MFW-Token':self.server.local_token}) as r:
            self.assertTrue(json.load(r)['demo'])

    def test_cross_origin_and_dns_rebinding_blocked(self):
        for extra in [{'Origin':'https://evil.example'}, {'Host':'evil.example'}, {'Sec-Fetch-Site':'cross-site'}]:
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.call(headers={'X-MFW-Token':self.server.local_token, **extra})
            self.assertEqual(e.exception.code, 403)
            e.exception.close()

    def test_malformed_json_rejected(self):
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.call('/api/action', headers={'X-MFW-Token':self.server.local_token, 'Content-Type':'application/json'}, data=b'[]')
        self.assertEqual(e.exception.code, 400)
        e.exception.close()

    def test_bundle_excludes_state(self):
        with zipfile.ZipFile(io.BytesIO(make_muse_bundle())) as z:
            self.assertIn('safe_bind.py', z.namelist())
            self.assertIn('MUSE_SETUP.md', z.namelist())
            self.assertFalse(any('session' in n or 'sqlite' in n or n.endswith('owner.json') for n in z.namelist()))


if __name__ == '__main__': unittest.main()
