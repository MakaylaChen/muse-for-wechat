"""Loopback UI with per-launch bearer, Host/Origin validation and no CORS."""
import argparse
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import threading
import tempfile
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .core import Controller, ROOT, make_muse_bundle


def data_dir(demo=False):
    override = os.environ.get('MFW_DATA_DIR')
    if override:
        base = Path(override)
    elif sys.platform == 'darwin':
        base = Path.home() / 'Library/Application Support/Muse for WeChat'
    elif sys.platform == 'win32':
        base = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'Muse for WeChat'
    else:
        base = Path(os.environ.get('XDG_DATA_HOME', str(Path.home() / '.local/share'))) / 'muse-for-wechat'
    return base / ('demo' if demo else 'live')


def instance_lock(directory):
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle = open(directory / 'instance.lock', 'a+b')
    try:
        if sys.platform == 'win32':
            import msvcrt
            handle.write(b'0')
            handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        raise
    return handle


def reopen_existing(directory):
    try:
        url = json.loads((directory / 'ui-access.json').read_text())['url']
        parsed = urllib.parse.urlsplit(url)
        token = urllib.parse.parse_qs(parsed.fragment).get('token', [''])[0]
        if (parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or not parsed.port
                or parsed.path != '/' or parsed.query or parsed.username or parsed.password or len(token) != 43):
            return False
        webbrowser.open(url)
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def make_server(controller, port=0):
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass  # Never log bearer, QR or request bodies.

        def respond(self, code, body, mime='application/json; charset=utf-8', attachment=None):
            if isinstance(body, dict): body = json.dumps(body, ensure_ascii=False).encode()
            if isinstance(body, str): body = body.encode()
            self.send_response(code)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' data:; script-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; connect-src 'self'")
            if attachment: self.send_header('Content-Disposition', 'attachment; filename="' + attachment + '"')
            self.end_headers()
            self.wfile.write(body)

        def valid(self, auth=False):
            expected = '127.0.0.1:' + str(self.server.server_port)
            if self.headers.get('Host') != expected: return False
            if self.headers.get('Origin') not in (None, 'http://' + expected): return False
            if self.headers.get('Sec-Fetch-Site') == 'cross-site': return False
            if auth:
                supplied = self.headers.get('X-MFW-Token', '').encode('utf-8')
                if not secrets.compare_digest(supplied, token.encode('utf-8')): return False
            return True

        def do_GET(self):
            if not self.valid(self.path.startswith('/api/')):
                return self.respond(403, {'error': '本机访问验证失败，请从应用重新打开。'})
            static = {'/': ('index.html', 'text/html; charset=utf-8'),
                      '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
                      '/style.css': ('style.css', 'text/css; charset=utf-8')}
            if self.path in static:
                name, mime = static[self.path]
                return self.respond(200, (ROOT / 'web' / name).read_bytes(), mime)
            if self.path == '/api/state': return self.respond(200, controller.snapshot())
            if self.path == '/api/muse-bundle':
                return self.respond(200, make_muse_bundle(), 'application/zip', 'Muse-Hook-Setup.zip')
            return self.respond(404, {'error': '找不到这个页面。'})

        def do_POST(self):
            if not self.valid(True): return self.respond(403, {'error': '本机访问验证失败。'})
            if self.path != '/api/action': return self.respond(404, {'error': '找不到这个操作。'})
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if length < 0 or length > 8192: return self.respond(413, {'error': '内容过长。'})
                if self.headers.get_content_type() != 'application/json':
                    return self.respond(415, {'error': '请求格式应为 JSON。'})
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict): raise ValueError()
                action = body.get('action')
                value = body.get('value', '')
                allowed = {'detect', 'connect', 'bind', 'start', 'stop', 'test', 'reauthorize', 'quit'}
                if not controller.demo: allowed.add('open-demo')
                if controller.demo: allowed |= {'demo-scan', 'demo-bind', 'demo-message', 'demo-network'}
                if action not in allowed or not isinstance(value, str): raise ValueError()
            except (ValueError, TypeError):
                return self.respond(400, {'error': '无法识别这个操作。'})
            if action == 'quit':
                controller.submit('stop')
                self.respond(200, {'ok': True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            if action == 'open-demo':
                import subprocess
                cmd = [sys.executable] if getattr(sys, 'frozen', False) else [sys.executable, str(ROOT / 'run.py')]
                child_env = {**os.environ, 'PYINSTALLER_RESET_ENVIRONMENT': '1'}
                subprocess.Popen(cmd + ['--demo'], env=child_env)
                return self.respond(202, {'ok': True})
            controller.submit(action, value)
            self.respond(202, {'ok': True})

    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.daemon_threads = True
    server.local_token = token
    return server


def main():
    parser = argparse.ArgumentParser(description='Muse for WeChat 本机连接器')
    parser.add_argument('--demo', action='store_true', help='独立模拟模式，不访问微信')
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--port', type=int, default=0)
    args = parser.parse_args()
    os.umask(0o077)
    directory = data_dir(args.demo)
    try:
        lock = instance_lock(directory)
    except OSError:
        if not args.no_browser and reopen_existing(directory): return 0
        if sys.platform == 'darwin':
            import subprocess
            subprocess.run(['osascript', '-e', 'display alert "Muse for WeChat 已在运行" message "请使用已打开的连接窗口，或先退出之前的程序。"'])
        else:
            print('Muse for WeChat 已在运行，请先退出之前的程序。')
        return 2
    controller = Controller(directory, demo=args.demo)
    controller.start_worker()
    server = make_server(controller, args.port)
    url = f'http://127.0.0.1:{server.server_port}/#token={server.local_token}'
    with tempfile.NamedTemporaryFile('w', dir=directory, delete=False) as access:
        json.dump({'url':url}, access)
        temp_name = access.name
    os.replace(temp_name, directory / 'ui-access.json')
    # Intentionally no URL/token in console output or logs.
    if not args.no_browser: webbrowser.open(url)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        controller.close()
        server.server_close()
        (directory / 'ui-access.json').unlink(missing_ok=True)
        lock.close()
    return 0
