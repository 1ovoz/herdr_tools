import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'herdr-mod-kit'))
import kit


class MacInstaller(unittest.TestCase):
    def test_package_inventory_allows_only_regular_finder_metadata_on_mac(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            common = root / 'common'
            common.mkdir()
            payload = common / 'bridge.py'
            payload.write_text('payload')
            expected = {'bridge.py': kit.hash_file(payload)}
            (common / '.DS_Store').touch()
            (common / '._bridge.py').touch()
            with patch.object(kit, 'PACKAGE_TARGET', 'windows-x64'), self.assertRaises(kit.KitError):
                kit.inspect_tree(root, 'common', expected)
            with patch.object(kit, 'PACKAGE_TARGET', 'macos-arm64'):
                kit.inspect_tree(root, 'common', expected)
                extra = common / 'extra.py'
                extra.touch()
                with self.assertRaisesRegex(kit.KitError, 'unexpected_file'):
                    kit.inspect_tree(root, 'common', expected)
                extra.unlink()
                link = common / '._link'
                link.symlink_to(payload)
                with self.assertRaisesRegex(kit.KitError, 'linked_install_path'):
                    kit.inspect_tree(root, 'common', expected)
                link.unlink()
                payload.write_text('modified')
                with self.assertRaisesRegex(kit.KitError, 'file_changed_or_missing'):
                    kit.inspect_tree(root, 'common', expected)

    def test_invalid_worker_signature_stops_before_renderer_runs(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(kit, 'PACKAGE_TARGET', 'macos-arm64'):
            helpers = Path(tmp)
            with patch.object(kit.subprocess, 'run') as run:
                run.return_value.returncode = 1
                self.assertFalse(kit.renderer_check(helpers, helpers))
                self.assertEqual(run.call_count, 1)
                self.assertEqual(run.call_args.args[0], [
                    '/usr/bin/codesign', '--verify', '--strict', str(helpers / 'macos_decoder')
                ])

    def test_builtin_cmd_w_is_preserved_with_and_without_keys_file(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(kit, 'PACKAGE_TARGET', 'macos-arm64'):
            path = Path(tmp) / 'keys.json'
            self.assertEqual(kit.prepare_tab_key(path, True, False), (None, False, 'ok'))
            path.write_text(json.dumps({'global': {'cmd-w': 'other'}, 'terminal': {'ctrl-w': 'send:abc'}}))
            self.assertEqual(kit.prepare_tab_key(path, True, False), (None, False, 'conflict_global'))

    def test_macos_document_helpers_exclude_windows_worker(self):
        with patch.object(kit, 'PACKAGE_TARGET', 'macos-arm64'):
            helpers = kit.helper_files(('pdf',))
            self.assertIn('macos_decoder', helpers)
            self.assertIn('macos_decoder.py', helpers)
            self.assertNotIn('pdf_worker.cs', helpers)
            self.assertNotIn('macos_decoder', kit.helper_files(('transfer',)))


@unittest.skipUnless(sys.platform == 'darwin', 'Builds an Apple Silicon development kit')
class MacStagedKit(unittest.TestCase):
    def test_install_reinstall_and_diagnose_in_isolated_profile(self):
        import importlib.util
        import os
        import platform
        import shutil
        import subprocess
        from types import SimpleNamespace

        if platform.machine() != 'arm64':
            self.skipTest('The Herdr desktop build targets arm64')
        tools_dir = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            installer = root / 'installer'
            subprocess.run([sys.executable, '-B', str(tools_dir / 'stage.py'), '--macos-dir', str(installer)], check=True)
            spec = importlib.util.spec_from_file_location('macos_kit', installer / 'kit.py')
            mac = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mac)
            records = mac.payload_records()
            mac.check_package(records)
            cache_path = Path('data/herdr-mod-kit/files')
            for index in range(1, len(cache_path.parts)+1):
                with self.subTest(preview_path=cache_path.parts[index-1]):
                    alias_profile = root/f'alias-profile-{index}'
                    outside = root/f'outside-{index}'
                    outside.mkdir()
                    entry = alias_profile.joinpath(*cache_path.parts[:index])
                    entry.parent.mkdir(parents=True)
                    entry.symlink_to(outside, target_is_directory=True)
                    request = json.dumps(dict(action='image', source=str(root/'missing.png'), job='f'*32))
                    response = subprocess.run([sys.executable, '-B', str(installer/'common'/'bridge.py'),
                                               '--home', str(alias_profile), '--hc', 'unused', '--request', request],
                                              check=True, capture_output=True)
                    self.assertEqual(json.loads(response.stdout)['code'], 'cache')
                    self.assertEqual(list(outside.iterdir()), [])
            (installer / 'common/.DS_Store').touch()
            (installer / 'mods/._icons').touch()
            self.assertFalse(any(key.endswith(('.dll', '.cs')) or '/vendor/' in key for key in records))
            profile = root / 'profile'
            (profile / 'layouts').mkdir(parents=True)
            layout = profile / 'layouts/main.json'
            shutil.copyfile(tools_dir / 'fixtures/sheet-main.json', layout)
            original = layout.read_bytes()
            keys = profile / 'keys.json'
            keys.write_text('{"global":{"cmd-w":"tab.close","cmd-m":"window.minimize"}}')
            key_bytes = keys.read_bytes()
            runner = Path(sys.executable)
            options = SimpleNamespace(features=None, usage_machine=None, activate=False, hc=str(runner), verbose=False)

            # Exercise installer ownership, backups and diagnostics separately from the desktop probes.
            with patch.object(mac, 'version', return_value='herdr-app 0.1.20'), \
                 patch.object(mac, 'native_check', return_value=(True, 'ok')), \
                 patch.object(mac, 'renderer_check', return_value=True):
                mac.install(options, profile, runner, runner)
                target = profile / 'layouts/herdr-mod-kit.json'
                layout_data = mac.read_json(target)
                sidebar = next(node for node in mac.nodes(layout_data) if node.get('id') == 'sidebar')
                sidebar['size'] = {'px': 309}
                target.write_text(json.dumps(layout_data))
                mac.install(options, profile, runner, runner)
                self.assertEqual(mac.read_json(target), layout_data)
                self.assertEqual(keys.read_bytes(), key_bytes)
                self.assertEqual(layout.read_bytes(), original)
                state_path = profile / 'data/herdr-mod-kit/install.json'
                (profile / 'mods/herdr-kit-files/.DS_Store').touch()
                cache = profile / mac.HELPERS / '__pycache__'
                cache.mkdir(exist_ok=True)
                (cache / '.DS_Store').touch()
                (cache / '._bridge.pyc').touch()
                state = mac.read_json(state_path)
                state.pop('usage_machine')
                state_path.write_text(json.dumps(state))
                mac.install(options, profile, runner, runner)
                self.assertIsNone(mac.read_json(state_path).get('usage_machine'))
                worker = profile / mac.HELPERS / 'macos_decoder'
                self.assertTrue(os.access(worker, os.X_OK))
                self.assertEqual(mac.diagnose(options, profile, runner), 0)
                worker.chmod(0o600)
                self.assertEqual(mac.diagnose(options, profile, runner), 1)
                mac.install(options, profile, runner, runner)
                self.assertTrue(os.access(worker, os.X_OK))
                worker.write_bytes(b'changed')
                self.assertEqual(mac.diagnose(options, profile, runner), 1)
