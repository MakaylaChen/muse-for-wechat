"""Optional UI integration test. Requires playwright + an installed Chrome."""
import json
from pathlib import Path
import sys
import tempfile
import threading

from playwright.sync_api import sync_playwright, expect
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from muse_wechat.core import Controller
from muse_wechat.server import make_server


def main():
    destination = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path('ui-results')
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        controller = Controller(tmp, demo=True)
        controller.start_worker()
        server = make_server(controller)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        failures = []
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(channel='chrome', headless=True)
                page = browser.new_page(viewport={'width':1280, 'height':1000}, device_scale_factor=1)
                page.on('pageerror', lambda error: failures.append(str(error)))
                page.goto(f'http://127.0.0.1:{server.server_port}/#token={server.local_token}')
                expect(page.locator('#demo-banner')).to_be_visible()
                expect(page.locator('#phase')).to_have_text('未连接')
                page.screenshot(path=str(destination / '01-initial-demo.png'), full_page=True)
                page.locator('#connect').click()
                expect(page.locator('#phase')).to_have_text('等待扫码', timeout=5000)
                page.locator('[data-action="demo-scan"]').click()
                expect(page.locator('#phase')).to_have_text('等待主人验证', timeout=5000)
                challenge = page.locator('#binding-code').inner_text()
                page.locator('#demo-bind-input').fill('错误验证码')
                page.locator('#demo-bind').click()
                expect(page.locator('#phase')).to_have_text('等待主人验证')
                page.locator('#demo-bind-input').fill(challenge)
                page.locator('#demo-bind').click()
                expect(page.locator('#phase')).to_have_text('已授权', timeout=5000)
                page.locator('#start').click()
                expect(page.locator('#phase')).to_have_text('微信测试运行中', timeout=5000)
                page.locator('#test').click()
                expect(page.locator('#delivery')).to_contain_text('模拟发送完成', timeout=5000)
                page.locator('#demo-message-input').fill(controller.snapshot()['testCode'])
                page.locator('#demo-message').click()
                expect(page.locator('#confirmed')).to_have_text('模拟通过', timeout=5000)
                expect(page.locator('#received')).to_have_text('1')
                # Simulate network failures and observe actual timer-based recovery.
                page.locator('[data-action="demo-network"]').click()
                expect(page.locator('#phase')).to_have_text('正在重连', timeout=5000)
                expect(page.locator('#phase')).to_have_text('微信测试运行中', timeout=20000)
                page.screenshot(path=str(destination / '02-running-demo.png'), full_page=True)
                page.set_viewport_size({'width':390,'height':844})
                page.screenshot(path=str(destination / '03-mobile-demo.png'), full_page=True)
                assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
                page.locator('#stop').click()
                expect(page.locator('#phase')).to_have_text('已停止', timeout=5000)
                page.on('dialog', lambda dialog: dialog.accept())
                page.locator('#reauthorize').click()
                expect(page.locator('#phase')).to_have_text('等待扫码', timeout=5000)
                assert not failures, failures
                browser.close()
            print(json.dumps({'passed':True, 'checks':['initial render','wrong binding code rejected','QR simulation','challenge binding','text test round trip','timer-based reconnect','390px layout','stop','reauthorize','no JS errors'], 'screenshots':3}, ensure_ascii=False))
        finally:
            server.shutdown()
            server.server_close()
            controller.close()
            thread.join()


if __name__ == '__main__': main()
