"""Stage, install twice, diagnose, and preview local fixtures in a temporary Mac profile."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid


def main():
    tools = Path(__file__).resolve().parent
    fixtures = tools / 'fixtures'
    with tempfile.TemporaryDirectory(prefix='herdr-macos-check-') as temp:
        installer = Path(temp) / 'installer'
        profile = Path(temp) / 'profile'
        subprocess.run([sys.executable, '-B', tools / 'stage.py', '--macos-dir', installer], check=True)
        layouts = profile / 'layouts'
        layouts.mkdir(parents=True)
        shutil.copyfile(fixtures / 'sheet-main.json', layouts / 'main.json')
        for action in ('install', 'install', 'diagnose'):
            subprocess.run([sys.executable, '-I', '-B', installer / 'kit.py', action, '--app-home', profile], check=True)
        assert (layouts / 'main.json').read_bytes() == (fixtures / 'sheet-main.json').read_bytes()
        helpers = profile / 'data/herdr-mod-kit/helpers'
        runtime = json.loads((helpers / 'runtime.json').read_text())
        for action, source in [('preview', tools.parent / 'personal-files/fixture.pdf'),
                               ('image', fixtures / 'bee-visits.png'), ('html-preview', fixtures / 'preview.html')]:
            request = {'action': action, 'source': str(source), 'job': uuid.uuid4().hex, 'width': 800, 'height': 600}
            output = subprocess.check_output([runtime['python'], '-B', helpers / 'bridge.py', '--home', profile,
                                              '--hc', runtime['hc'], '--request', json.dumps(request)], text=True)
            result = json.loads(output)
            if not result.get('ok') or not (profile / result['image']).is_file():
                raise RuntimeError(f"{action} failed: {result.get('error', 'missing preview')}")
        subprocess.run([sys.executable, '-B', tools / 'check-file-actions.py', helpers / 'bridge.py'], check=True)
        print('Native installation, reinstallation, diagnostics, previews and file actions passed.')


if __name__ == '__main__':
    main()
