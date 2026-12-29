import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


TOOLS = Path(__file__).resolve().parent
LAUNCHER = TOOLS / 'herdr-qa'


@unittest.skipUnless(sys.platform == 'darwin', 'The isolated desktop launcher requires macOS')
class QALauncher(unittest.TestCase):
    def test_fresh_isolated_profiles_and_failed_install(self):
        self.assertTrue(LAUNCHER.is_file(), 'The fixed QA launcher is missing')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            assets = root / 'share/herdr-qa'
            installer = assets / 'installer/kit.py'
            installer.parent.mkdir(parents=True)
            samples = assets / 'samples'
            samples.mkdir()
            for name in ('preview.html', 'field-notes.css', 'bee-visits.png', 'fixture.pdf'):
                (samples / name).write_text(name)
            (assets / 'sheet-main.json').write_text('{"id":"test-layout"}')
            (assets / 'finder-drop.txt').write_text('Finder test')
            installer.write_text(
                'import json, os, pathlib, sys\n'
                'env = {k:v for k,v in os.environ.items() if k.startswith(("HERDR_APP_", "HC_", "XDG_"))}\n'
                'pathlib.Path("install-call.json").write_text(json.dumps([sys.argv[1:], env]))\n'
            )
            desktop = root / 'Herdr'
            desktop.write_text('#!/bin/sh\necho desktop-started\n/bin/pwd -P\n'
                               'printf "%s\\n" "$HERDR_APP_HOME" "$HERDR_APP_NO_UPDATE" "$HC_SESSION"\n')
            desktop.chmod(0o700)
            command = [sys.executable, '-I', '-B', '-c',
                       "import runpy, sys; from pathlib import Path; "
                       "runpy.run_path(sys.argv[1])['launch'](*map(Path,sys.argv[2:]))",
                       str(LAUNCHER), str(assets), str(desktop), str(root)]
            production = root / 'real-profile'
            inherited = dict(os.environ, HERDR_APP_HOME=str(production), HERDR_APP_NO_UPDATE='0',
                             HC_SESSION='real', HC_SOCKET='real.sock', HC_TERMINAL_ID='real')
            seen = set()
            for _ in range(2):
                output = subprocess.check_output(command, text=True, env=inherited)
                workspace, profile, update, session = output.splitlines()[-4:]
                qa = Path(workspace).parent
                self.assertEqual(qa.parent, root)
                self.assertNotIn(qa, seen)
                seen.add(qa)
                self.assertEqual(Path(profile), qa / 'profile')
                self.assertEqual(update, '1')
                self.assertEqual(session, qa.name)
                self.assertEqual(qa.stat().st_mode & 0o777, 0o700)
                self.assertEqual((qa / 'finder-drop.txt').read_text(), 'Finder test')
                self.assertEqual(json.loads((qa / 'profile/shared.json').read_text())['layout'], 'herdr-mod-kit')
                self.assertEqual((qa / 'profile/layouts/main.json').read_bytes(), (assets / 'sheet-main.json').read_bytes())
                for source in samples.iterdir():
                    self.assertEqual((qa / 'Herdr QA' / source.name).read_bytes(), source.read_bytes())
                args, env = json.loads((qa / 'Herdr QA/install-call.json').read_text())
                self.assertEqual(args, ['install', '--app-home', profile])
                self.assertEqual([env['HERDR_APP_HOME'], env['HERDR_APP_NO_UPDATE'], env['HC_SESSION']],
                                 [profile, update, session])
                self.assertNotIn('HC_SOCKET', env)
                self.assertNotIn('HC_TERMINAL_ID', env)
                for var, folder in [('CONFIG_HOME', 'config'), ('STATE_HOME', 'state'), ('CACHE_HOME', 'cache'),
                                    ('DATA_HOME', 'data'), ('RUNTIME_DIR', 'run')]:
                    self.assertEqual(env['XDG_' + var], str(qa / folder))
                    self.assertTrue((qa / folder).is_dir())
            installer.write_text('raise SystemExit(7)')
            failed = subprocess.run(command, capture_output=True, text=True, env=inherited)
            self.assertNotEqual(failed.returncode, 0)
            self.assertNotIn('desktop-started', failed.stdout.splitlines())
            self.assertFalse(production.exists())


if __name__ == '__main__':
    unittest.main()
