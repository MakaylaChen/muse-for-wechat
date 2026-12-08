"""macOS standalone ZIP smoke test. No installed project Python used by the app."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request


def main():
    archive = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix='mfw-package-') as temporary:
        root = Path(temporary)
        subprocess.run(['ditto', '-x', '-k', str(archive), str(root)], check=True)
        app = root / 'Muse for WeChat.app'
        subprocess.run(['codesign', '--verify', '--deep', '--strict', str(app)], check=True)
        capture = root / 'capture-url'
        capture.write_text('#!/bin/sh\nprintf "%s" "$1" > "$MFW_CAPTURE_PATH"\n')
        capture.chmod(0o700)
        address = root / 'address'
        env = {**os.environ, 'BROWSER':str(capture) + ' %s', 'MFW_CAPTURE_PATH':str(address), 'MFW_DATA_DIR':str(root / 'private-data')}
        executable = app / 'Contents/MacOS/Muse for WeChat'
        results = {}
        for demo in (False, True):
            address.unlink(missing_ok=True)
            process = subprocess.Popen([str(executable)] + (['--demo'] if demo else []), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                deadline = time.monotonic() + 15
                while not address.exists() and time.monotonic() < deadline:
                    if process.poll() is not None: raise RuntimeError('Packaged app exited before opening UI')
                    time.sleep(0.1)
                if not address.exists(): raise RuntimeError('Packaged UI URL was not captured')
                url = urllib.parse.urlsplit(address.read_text())
                token = urllib.parse.parse_qs(url.fragment)['token'][0]
                base = f'{url.scheme}://{url.netloc}'
                def call(action=None, value=''):
                    headers = {'X-MFW-Token':token}
                    data = None
                    path = '/api/state'
                    if action:
                        headers['Content-Type']='application/json'
                        data = json.dumps({'action':action,'value':value}).encode()
                        path = '/api/action'
                    with urllib.request.urlopen(urllib.request.Request(base + path, headers=headers, data=data), timeout=5) as response:
                        return json.load(response)
                def wait_for(predicate, timeout=15):
                    end = time.monotonic() + timeout
                    while time.monotonic() < end:
                        state = call()
                        if predicate(state): return state
                        if state['phase'] == 'error': raise RuntimeError('Packaged app entered error: ' + state['notice'])
                        time.sleep(0.2)
                    raise RuntimeError('Packaged state transition timed out')
                initial = call()
                assert initial['demo'] == demo and initial['phase'] == 'idle'
                assert not initial['museConnected']
                original_address = address.read_text()
                address.unlink()
                repeated = subprocess.run([str(executable)] + (['--demo'] if demo else []), env=env,
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
                assert repeated.returncode == 0 and address.read_text() == original_address
                results['reopenExistingUI'] = 'passed'
                call('connect')
                qr = wait_for(lambda s:s['phase']=='qr', timeout=50)
                if not demo:
                    assert qr['qr'].startswith('data:image/')
                    results['liveQR'] = 'passed (no login performed)'
                else:
                    call('demo-scan')
                    binding = wait_for(lambda s:s['phase']=='binding')
                    call('demo-bind', binding['bindingCode'])
                    wait_for(lambda s:s['phase']=='ready')
                    call('start')
                    wait_for(lambda s:s['phase']=='running')
                    call('test')
                    sent = wait_for(lambda s:s['delivery']=='simulated')
                    call('demo-message', sent['testCode'])
                    wait_for(lambda s:s['phoneConfirmed'])
                    results['packagedDemoRoundTrip'] = 'passed'
                call('stop')
                wait_for(lambda s:s['phase']=='stopped', timeout=45)
                call('quit')
                process.wait(timeout=10)
                assert process.returncode == 0
                results['demo' if demo else 'live'] = 'started and exited cleanly'
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=10)
        results['signature'] = 'ad-hoc signature verified after archive extraction'
        print(json.dumps(results, ensure_ascii=False))


if __name__ == '__main__': main()
