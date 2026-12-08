"""Local-only controller. All iLink mutations run on one worker thread."""
from __future__ import annotations

import base64
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import queue
import secrets
import shutil
import sqlite3
import sys
import threading
import time
import urllib.parse
import zipfile

ROOT = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1]))


def same_code(left, right):
    return secrets.compare_digest(left.encode('utf-8'), right.encode('utf-8'))


def environment():
    runtime = Path(os.environ.get('HATCH_HOOK_RUNTIME', '/nonexistent'))
    tools = {name: bool(shutil.which(name)) for name in ('bash', 'jq', 'flock', 'timeout', 'python3')}
    available = sys.platform.startswith('linux') and runtime.is_file() and all(tools.values())
    return {'appInstalled': Path('/Applications/Muse.app').exists(),
            'hookRuntime': runtime.is_file(), 'tools': tools, 'compatible': available,
            'platformSupported': sys.platform.startswith('linux'),
            'message': '检测到 Hook 环境；仍需在 Muse 注册 Hook 并完成真实收发验证。' if available
            else '尚未检测到可用的 Muse Hook 环境。安装 Muse 桌面应用不等于开放了连接接口。可先测试微信通道，再导出接入包交给具备 Hook 能力的 Muse。'}


class BridgeError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


ERRORS = {
    'NETWORK': '网络暂时不可用，正在自动重连。请检查网络或稍后再试。',
    'AUTH': '微信授权已失效，请停止连接后重新扫码。',
    'STALE': '微信会话暂时不可用，将退避重试；暂时不需要重新扫码。',
    'QR_EXPIRED': '二维码已过期或已取消，请重新获取二维码。',
    'VERIFY': '微信要求额外身份验证。请先在微信官方流程中完成验证，再重新连接；本版不代填或绕过验证。',
    'PROTOCOL': '微信返回了当前版本无法识别的结果。请停止连接并检查接口兼容性。',
    'SEND': '发送结果未确认，可能已送达。为避免重复，本工具不会自动重发；请在手机上查看。',
    'BIND_TIMEOUT': '主人绑定已超时，请点击重新绑定并使用新的验证码。',
    'STATE': '当前状态无法执行这个操作，请等待当前步骤完成或先停止连接。',
    'STORAGE': '本地数据无法保存，已停止处理。请检查磁盘空间和文件权限。',
}


class LiveBridge:
    def __init__(self, data):
        os.environ['ILINK_DATA_DIR'] = str(data)
        spec = importlib.util.spec_from_file_location('mfw_ilink', ROOT / 'vendor/ilink.py')
        self.ilink = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.ilink)
        # Text-only MVP: never fetch unsolicited media/CDN URLs.
        self.ilink.download_media_item = lambda *args: None
        original_api = self.ilink.api
        self.api_failure = None

        def checked_api(*args, **kwargs):
            try:
                result = original_api(*args, **kwargs)
            except Exception:
                self.api_failure = 'NETWORK'
                raise BridgeError('NETWORK') from None
            if not isinstance(result, dict):
                self.api_failure = 'PROTOCOL'
                raise BridgeError('PROTOCOL')
            # Tencent's current types use errcode; the pinned Python bridge reads code.
            error_code = result.get('errcode', result.get('code', 0))
            if error_code == -14 or result.get('ret') == -14:
                return {**result, 'code': -14, 'ret': 0}
            if error_code:
                self.api_failure = 'PROTOCOL'
                raise BridgeError('PROTOCOL')
            if result.get('code', 0) not in (0, -14) or result.get('ret', 0) != 0:
                self.api_failure = 'PROTOCOL'
                raise BridgeError('PROTOCOL')
            return result
        self.ilink.api = checked_api

    def authorized(self):
        return bool(self.ilink.load_session().get('bot_token'))

    def owner(self):
        owners = self.ilink.load_owner_ids()
        return next(iter(owners), None)

    def qr(self):
        result = self.ilink._fetch_qrcode()
        if not result.get('qrcode') or not result.get('qrcode_img_content'):
            raise BridgeError('PROTOCOL')
        payload = result['qrcode_img_content']
        if payload.startswith('data:image/png;base64,') and len(payload) < 500_000:
            picture = payload
        elif payload.startswith(('https://', 'http://')):
            import qrcode
            import qrcode.image.svg
            buf = io.BytesIO()
            qrcode.make(payload, image_factory=qrcode.image.svg.SvgPathImage,
                        border=3).save(buf)
            picture = 'data:image/svg+xml;base64,' + base64.b64encode(buf.getvalue()).decode()
        else:
            raise BridgeError('PROTOCOL')
        return result['qrcode'], picture

    def login(self, qr):
        st = self.ilink.api('GET', 'ilink/bot/get_qrcode_status?qrcode=' + urllib.parse.quote(qr, safe=''), timeout=35)
        status = st.get('status', '')
        if st.get('need_verifycode') or st.get('need_verify_code') or st.get('verify_url') or status in ('need_verify', 'verify', 'verify_code'):
            raise BridgeError('VERIFY')
        if status in ('confirmed', 'binded') and st.get('bot_token'):
            self.ilink._save_login_session(st)
            return True
        if status in ('expired', 'canceled'):
            raise BridgeError('QR_EXPIRED')
        if st.get('redirect') or st.get('redirect_url') or st.get('binded_redirect'):
            # No unvalidated server-supplied redirects or credential forwarding.
            raise BridgeError('VERIFY')
        if status not in ('wait', 'scaned', 'scanned', 'pending', ''):
            raise BridgeError('PROTOCOL')
        return False

    def bind_poll(self, code):
        s = self.ilink.load_session()
        result = self.ilink.api('POST', 'ilink/bot/getupdates',
                               {'get_updates_buf': s.get('cursor', ''), 'base_info': {'channel_version': self.ilink.CHANNEL_VERSION}},
                               token=s.get('bot_token'), timeout=40)
        if result.get('code') == -14:
            raise BridgeError('STALE')
        winner = None
        for m in result.get('msgs') or []:
            text = ''.join((i.get('text_item') or {}).get('text', '')
                           for i in m.get('item_list', []) if i.get('type') == 1)
            if (m.get('message_type') == 1 and isinstance(m.get('from_user_id'), str)
                    and m.get('context_token') and same_code(text.strip(), code)):
                winner = m
                break
        # Persist the owner before advancing the cursor. Never bind an arbitrary first sender.
        if winner:
            self.ilink.save_owner(winner['from_user_id'])
            self.ilink.save_contacts({winner['from_user_id']: {'context_token': winner['context_token'], 'updated_at': int(time.time())}})
        if result.get('get_updates_buf'):
            s['cursor'] = result['get_updates_buf']
            self.ilink.save_session(s)
        return bool(winner)

    def poll(self):
        self.api_failure = None
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = self.ilink.cmd_poll()
        out = buf.getvalue().strip()
        if rc:
            raise BridgeError(self.api_failure or ('STALE' if 'TOKEN_STALE' in out else 'AUTH' if out in ('NO_TOKEN', 'TOKEN_EXPIRED') else 'NETWORK'))
        try:
            return json.loads(out)
        except ValueError:
            raise BridgeError('PROTOCOL') from None

    def commit(self, block):
        self.ilink.mark_seen(block.get('ids') or [])
        if block.get('cursor'):
            s = self.ilink.load_session()
            s['cursor'] = block['cursor']
            self.ilink.save_session(s)

    def send(self, user, context, text, key):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = self.ilink.cmd_send(user, context, text, key=key)
        if rc:
            raise BridgeError('SEND')
        return 'submitted'


class DemoBridge:
    """Explicit simulation, isolated database; no network or real credentials."""
    def __init__(self, data):
        self.bound = False
        self.logged = False
        self.messages = []
        self.failures = 0
        self.sent = set()
        self.binding_input = ''

    def authorized(self): return self.logged
    def owner(self): return 'demo-owner' if self.bound else None
    def qr(self): return 'demo', ''
    def login(self, qr): return self.logged
    def bind_poll(self, code):
        self.bound = same_code(self.binding_input, code)
        return self.bound
    def poll(self):
        if self.failures:
            self.failures -= 1
            raise BridgeError('NETWORK')
        msgs, self.messages = self.messages, []
        return {'msgs': msgs, 'commit': {'ids': [m['message_id'] for m in msgs], 'cursor': 'demo'}}
    def commit(self, block): pass
    def send(self, user, context, text, key):
        self.sent.add(key)
        return 'simulated'


class Controller:
    def __init__(self, data, demo=False, bridge=None):
        self.data = Path(data)
        self.data.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.data, 0o700)
        self.demo = demo
        self.bridge = bridge or (DemoBridge(self.data) if demo else LiveBridge(self.data))
        self.db = sqlite3.connect(self.data / 'messages.sqlite3', check_same_thread=False)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('CREATE TABLE IF NOT EXISTS inbox (id TEXT PRIMARY KEY, payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT "received")')
        self.db.commit()
        self.lock = threading.RLock()
        self.commands = queue.Queue()
        self.stop_event = threading.Event()
        self.shutdown_event = threading.Event()
        self.state = {'phase': 'idle', 'notice': '', 'qr': '', 'bindingCode': '',
                      'received': 0, 'sent': 0, 'retries': 0, 'delivery': '', 'testCode': '',
                      'phoneConfirmed': False, 'muse': environment(), 'demo': demo,
                      'museConnected': False, 'events': []}
        self.qr_id = None
        self.deadline = 0
        self.running = False
        self.thread = None
        uncertain = self.db.execute('SELECT COUNT(*) FROM inbox WHERE status="sending"').fetchone()[0]
        if uncertain:
            self.event('检测到上次未确认的发送，已保留记录并停止自动重发，请在手机上核实。')

    def update(self, **kwargs):
        with self.lock:
            self.state.update(kwargs)

    def event(self, text):
        with self.lock:
            self.state['events'] = ([{'time': time.strftime('%H:%M:%S'), 'text': text}] + self.state['events'])[:30]

    def snapshot(self):
        with self.lock:
            return json.loads(json.dumps(self.state))

    def submit(self, action, value=''):
        if action == 'stop':
            self.stop_event.set()
            self.update(phase='stopping', notice='正在停止；当前网络请求结束后释放连接。')
            return
        self.commands.put((action, value))

    def start_worker(self):
        self.thread = threading.Thread(target=self.loop, name='ilink-worker', daemon=True)
        self.thread.start()

    def dispatch(self, action, value=''):
        phase = self.state['phase']
        if action == 'detect':
            self.update(muse=environment())
        elif action == 'connect':
            if phase not in ('idle', 'stopped', 'error', 'needs_auth'):
                raise BridgeError('STATE')
            self.stop_event.clear()
            if self.bridge.authorized():
                self.after_login()
            else:
                self.qr_id, picture = self.bridge.qr()
                self.deadline = time.monotonic() + 300
                self.update(phase='qr', qr=picture, notice='请用微信扫码并在手机上确认授权。')
        elif action == 'bind':
            if not self.bridge.authorized() or self.bridge.owner() or phase not in ('binding', 'error', 'stopped'):
                raise BridgeError('STATE')
            self.begin_bind()
        elif action == 'reauthorize':
            if phase not in ('stopped', 'error', 'needs_auth', 'ready'):
                raise BridgeError('STATE')
            self.running = False
            if self.demo:
                self.bridge.logged = False
                self.bridge.bound = False
            else:
                for name in ('session.json', 'owner.json', 'contacts.json', 'seen_ids.json', 'token_stale.json', 'delivery_pending.json'):
                    (self.data / name).unlink(missing_ok=True)
            with self.db:
                self.db.execute('DELETE FROM inbox')
            self.update(phase='idle', received=0, sent=0, delivery='', testCode='', phoneConfirmed=False)
            self.dispatch('connect')
        elif action == 'start':
            if phase not in ('ready', 'stopped') or not self.bridge.owner() or not self.bridge.authorized():
                raise BridgeError('STATE')
            self.stop_event.clear()
            self.running = True
            self.update(phase='running', notice='微信通道测试中。收到的文字会回复“测试回声”；此模式不会调用 Muse。')
            self.event('已启动微信通道测试')
        elif action == 'test':
            if not self.running or phase != 'running':
                raise BridgeError('STATE')
            code = '测试-' + secrets.token_hex(3).upper()
            self.update(testCode=code, phoneConfirmed=False, delivery='sending')
            user = self.bridge.owner()
            context = 'demo' if self.demo else (self.bridge.ilink.load_contacts().get(user) or {}).get('context_token')
            if not context:
                raise BridgeError('STATE')
            result = self.bridge.send(user, context, 'Muse for WeChat 连通测试：' + code + '。收到后请将这段测试码发回机器人。', 'test-' + secrets.token_hex(16))
            self.update(delivery=result)
            self.event('测试消息已模拟发送' if self.demo else '测试消息已获服务端受理；等待手机回发测试码')
        elif action == 'demo-scan' and self.demo:
            if phase != 'qr': raise BridgeError('STATE')
            self.bridge.logged = True
        elif action == 'demo-bind' and self.demo:
            if phase != 'binding': raise BridgeError('STATE')
            self.bridge.binding_input = value
        elif action == 'demo-message' and self.demo:
            if phase != 'running': raise BridgeError('STATE')
            self.bridge.messages.append({'message_id': secrets.token_hex(8), 'from_user_id': 'demo-owner', 'context_token': 'demo', 'kind': 'text', 'text': value[:1000] or '你好'})
        elif action == 'demo-network' and self.demo:
            if phase != 'running': raise BridgeError('STATE')
            self.bridge.failures = 2
        else:
            raise BridgeError('STATE')

    def after_login(self):
        self.update(qr='', notice='微信已授权。')
        if self.bridge.owner():
            self.update(phase='ready', bindingCode='', notice='主人已绑定，可启动微信通道测试。')
        else:
            self.begin_bind()

    def begin_bind(self):
        self.deadline = time.monotonic() + 600
        code = '绑定-' + secrets.token_hex(4).upper()
        self.update(phase='binding', bindingCode=code, notice='请在 10 分钟内将下方验证码发给机器人。只有验证码匹配才能绑定主人。')

    def ingest(self, batch):
        # Transaction precedes upstream cursor commit. Replays are unique by message id + item index.
        with self.db:
            item_counts = {}
            for msg in batch.get('msgs') or []:
                if not msg.get('message_id') or msg.get('from_user_id') != self.bridge.owner():
                    continue
                mid = str(msg['message_id'])
                i = item_counts.get(mid, 0)
                item_counts[mid] = i + 1
                identity = mid + ':' + str(i)
                self.db.execute('INSERT OR IGNORE INTO inbox(id,payload) VALUES (?,?)', (identity, json.dumps(msg, ensure_ascii=False)))
        self.bridge.commit(batch.get('commit') or {})

    def process(self):
        rows = self.db.execute('SELECT id,payload FROM inbox WHERE status="received" ORDER BY rowid LIMIT 20').fetchall()
        for identity, raw in rows:
            if self.stop_event.is_set(): return
            msg = json.loads(raw)
            if msg.get('from_user_id') != self.bridge.owner(): continue
            # Persist intent before sending: crash/ambiguous result never triggers an automatic resend.
            with self.db:
                self.db.execute('UPDATE inbox SET status="sending" WHERE id=?', (identity,))
            self.update(received=self.state['received'] + 1)
            if msg.get('kind') != 'text':
                result = 'unsupported'
                self.event('收到非文字消息，本版仅测试文字；未下载附件')
            else:
                text = msg.get('text', '')
                if self.state['testCode'] and text.strip() == self.state['testCode']:
                    self.update(phoneConfirmed=True)
                    self.event('手机回发测试码匹配，收发闭环通过' if not self.demo else '模拟收发闭环通过')
                try:
                    result = self.bridge.send(msg['from_user_id'], msg.get('context_token'), '测试回声：' + text[:1000], 'echo-' + identity)
                    self.update(sent=self.state['sent'] + 1, delivery=result)
                    self.event('已完成一次模拟回声' if self.demo else '收到主人文字，测试回声已获服务端受理')
                except BridgeError:
                    result = 'unconfirmed'
                    self.update(delivery=result, notice=ERRORS['SEND'])
                    self.event(ERRORS['SEND'])
            with self.db:
                self.db.execute('UPDATE inbox SET status=? WHERE id=?', (result, identity))

    def tick(self):
        if self.stop_event.is_set():
            self.running = False
            self.qr_id = None
            self.update(phase='stopped', qr='', bindingCode='', notice='连接已停止。授权保留在本机，关闭窗口不会退出程序；可点击退出程序。')
            return
        phase = self.state['phase']
        if phase in ('qr', 'binding') and time.monotonic() >= self.deadline:
            raise BridgeError('QR_EXPIRED' if phase == 'qr' else 'BIND_TIMEOUT')
        if phase == 'qr' and self.bridge.login(self.qr_id):
            self.after_login()
        elif phase == 'binding' and self.bridge.bind_poll(self.state['bindingCode']):
            self.update(phase='ready', bindingCode='', notice='主人绑定成功。可启动微信通道测试。')
            self.event('主人验证码验证通过')
        elif self.running:
            was_reconnecting = self.state['retries'] > 0
            batch = self.bridge.poll()
            if self.stop_event.is_set(): return
            self.ingest(batch)
            self.update(phase='running', retries=0)
            if was_reconnecting:
                self.update(notice='网络已恢复，微信通道测试继续运行。此模式不会调用 Muse。')
                self.event('网络连接已恢复')
            self.process()

    def loop(self):
        retry_at = 0
        while not self.shutdown_event.is_set():
            try:
                try:
                    action, value = self.commands.get(timeout=0.2)
                except queue.Empty:
                    action = None
                if action:
                    self.dispatch(action, value)
                if time.monotonic() >= retry_at or self.stop_event.is_set():
                    self.tick()
                    retry_at = time.monotonic() + (1 if self.demo else 2)
            except BridgeError as e:
                message = ERRORS.get(e.code, ERRORS['PROTOCOL'])
                self.event(message)
                if e.code in ('NETWORK', 'STALE'):
                    retries = self.state['retries'] + 1
                    if self.running: self.update(phase='reconnecting')
                    self.update(retries=retries, notice=message)
                    retry_at = time.monotonic() + min(30, 2 ** min(retries, 5)) + secrets.randbelow(1000) / 1000
                elif e.code == 'STATE':
                    self.update(notice=message)
                elif e.code == 'SEND':
                    self.update(delivery='unconfirmed', notice=message)
                else:
                    self.running = False
                    self.update(phase='needs_auth' if e.code == 'AUTH' else 'error', qr='', bindingCode='', notice=message)
            except Exception:
                self.running = False
                self.update(phase='error', notice=ERRORS['STORAGE'])
                self.event(ERRORS['STORAGE'])

    def close(self):
        self.stop_event.set()
        self.shutdown_event.set()
        if self.thread: self.thread.join(timeout=100)
        if not self.thread or not self.thread.is_alive(): self.db.close()


def make_muse_bundle():
    """Export code + contract only. Deliberately excludes local credentials and chats."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for path, target in [(ROOT / 'vendor/ilink.py', 'ilink.py'),
                             (ROOT / 'vendor/LICENSE.wechat-ilink-muse-bridge', 'LICENSE'),
                             (ROOT / 'assets/MUSE_SETUP.md', 'MUSE_SETUP.md'),
                             (ROOT / 'assets/safe_bind.py', 'safe_bind.py')]:
            z.write(path, target)
        for name in ('ilink-watch.sh', 'ilink-warm-wait.sh', 'README.md'):
            z.write(ROOT / 'vendor/muse-hook' / name, 'muse-hook/' + name)
    return buf.getvalue()
