"""Build on the target OS; macOS output is an unsigned/ad-hoc signed .app."""
from pathlib import Path
import subprocess
import sys
import os
import argparse
import platform
import shutil
import tempfile

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument('--dmg', action='store_true')
options = parser.parse_args()
args = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--windowed',
        '--name', 'Muse for WeChat',
        '--add-data', 'web:web', '--add-data', 'vendor:vendor', '--add-data', 'assets:assets',
        '--add-data', 'LICENSE:.', '--add-data', 'THIRD_PARTY_NOTICES.md:.',
        '--hidden-import', 'qrcode', '--hidden-import', 'qrcode.image.svg',
        '--paths', 'vendor', '--hidden-import', 'ilink', '--exclude-module', 'cryptography']
if sys.platform == 'darwin':
    args += ['--osx-bundle-identifier', 'local.muse-for-wechat.connector']
with tempfile.TemporaryDirectory(prefix='mfw-build-') as temporary:
    staging = Path(temporary) / 'dist'
    subprocess.run(args + ['--distpath', str(staging), 'run.py'], cwd=root,
                   env={**os.environ, 'PYINSTALLER_CONFIG_DIR': str(root / 'build/pyinstaller-cache')}, check=True)
    output = root / 'dist'
    output.mkdir(exist_ok=True)
    if sys.platform == 'darwin':
        app = staging / 'Muse for WeChat.app'
        # Sign our own generated bundle, outside file-provider folders that add Finder metadata.
        subprocess.run(['codesign', '--force', '--deep', '--sign', '-', str(app)], check=True)
        subprocess.run(['codesign', '--verify', '--deep', '--strict', str(app)], check=True)
        stem = 'Muse-for-WeChat-0.1.0-macOS-' + platform.machine()
        subprocess.run(['ditto', '-c', '-k', '--norsrc', '--noextattr', '--keepParent', str(app), str(output / (stem + '.zip'))], check=True)
        if options.dmg:
            image_root = Path(temporary) / 'installer'
            image_root.mkdir()
            subprocess.run(['ditto', '--norsrc', '--noextattr', str(app), str(image_root / app.name)], check=True)
            (image_root / 'Applications').symlink_to('/Applications')
            subprocess.run(['hdiutil', 'create', '-volname', 'Muse for WeChat', '-srcfolder', str(image_root),
                            '-ov', '-format', 'UDZO', str(output / (stem + '.dmg'))], check=True)
    else:
        target = output / 'Muse for WeChat'
        if target.exists(): shutil.rmtree(target)
        shutil.copytree(staging / 'Muse for WeChat', target)
        shutil.make_archive(str(output / 'Muse-for-WeChat-0.1.0-' + platform.system() + '-' + platform.machine()), 'zip', output, target.name)
