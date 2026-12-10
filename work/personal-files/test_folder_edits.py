import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import bridge
import file_host


class FolderEdits(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        self.root = self.home / 'workspace'
        self.source = self.root / 'source'
        self.inner = self.source / 'nested'
        self.inner.mkdir(parents=True)
        (self.inner / 'data.txt').write_bytes(b'folder contents')
        self.destination = self.home / 'other workspace'
        self.destination.mkdir()

    def edit(self, action, source=None, **fields):
        return file_host.reply(dict(action=action, path=str(source or self.source),
                                    source_root=str(self.root), is_directory=True, **fields))

    def test_bridge_renames_a_folder_and_preserves_the_tree(self):
        request = dict(action='rename', source=str(self.source), source_root=str(self.root),
                       is_directory=True, name='새 이름', job='c'*32)
        result = subprocess.run([sys.executable, bridge.__file__, '--hc', 'unused', '--home', str(self.home),
                                 '--request', json.dumps(request)], capture_output=True, text=True, check=True)
        target = self.root / '새 이름'
        self.assertEqual(Path(json.loads(result.stdout)['path']), target)
        self.assertFalse(self.source.exists())
        self.assertEqual((target / 'nested' / 'data.txt').read_bytes(), b'folder contents')

    def test_move_to_another_workspace_on_the_same_host(self):
        result = self.edit('move', directory=str(self.destination), destination_root=str(self.destination))
        self.assertTrue(result['ok'], result)
        self.assertFalse(self.source.exists())
        self.assertEqual((self.destination / 'source' / 'nested' / 'data.txt').read_bytes(), b'folder contents')

    def test_move_never_overwrites_a_destination_file_or_empty_folder(self):
        target = self.destination / self.source.name
        for directory in (False, True):
            with self.subTest(directory=directory):
                if directory:
                    target.mkdir()
                else:
                    target.write_bytes(b'original')
                result = self.edit('move', directory=str(self.destination), destination_root=str(self.destination))
                self.assertEqual(result.get('code'), 'exists', result)
                self.assertTrue(self.source.is_dir())
                if directory:
                    target.rmdir()
                else:
                    self.assertEqual(target.read_bytes(), b'original')
                    target.unlink()

    def test_move_to_self_descendant_and_outside_destination_root_is_refused(self):
        for enemy in (self.source, self.inner, self.destination):
            with self.subTest(enemy=enemy):
                result = self.edit('move', directory=str(enemy))
                self.assertFalse(result['ok'])
                self.assertTrue(self.inner.is_dir())

    def test_move_to_a_descendant_of_an_overlapping_workspace_is_refused(self):
        result = self.edit('move', directory=str(self.inner), destination_root=str(self.inner))
        self.assertFalse(result['ok'])
        self.assertTrue(self.inner.is_dir())

    def test_same_parent_move_is_a_noop(self):
        result = self.edit('move', directory=str(self.root), destination_root=str(self.root))
        self.assertEqual(result, dict(ok=True, path=str(self.source)))

    def test_root_and_parent_alias_are_protected(self):
        for source in (self.root, self.source / '..', self.home):
            with self.subTest(source=source):
                self.assertFalse(self.edit('delete', source=source, confirmed=True)['ok'])
        self.assertTrue(self.inner.is_dir())

    def test_delete_requires_boolean_confirmation(self):
        self.assertFalse(self.edit('delete')['ok'])
        self.assertFalse(self.edit('delete', confirmed='true')['ok'])
        self.assertTrue(self.edit('delete', confirmed=True)['ok'])
        self.assertFalse(self.source.exists())

    def test_delete_does_not_follow_directory_or_file_links(self):
        safety = self.destination / 'outside.txt'
        safety.write_bytes(b'outside')
        try:
            linked = self.source / 'linked'
            linked.symlink_to(self.destination, target_is_directory=True)
            (self.source / 'linked.txt').symlink_to(safety)
        except OSError:
            self.skipTest('Symlink creation unavailable')
        self.assertFalse(self.edit('delete', source=linked, confirmed=True)['ok'])
        self.assertFalse(self.edit('delete', source=linked / 'outside.txt', confirmed=True)['ok'])
        self.assertTrue(self.edit('delete', confirmed=True)['ok'])
        self.assertFalse(self.source.exists())
        self.assertEqual(safety.read_bytes(), b'outside')

    @unittest.skipUnless(os.name=='nt', 'Windows directory junctions')
    def test_delete_removes_junction_without_visiting_its_target(self):
        data = self.destination / 'outside.txt'
        data.write_bytes(b'keep')
        junction = self.source / 'junction'
        cmd = os.environ.get('ComSpec', 'cmd.exe')
        result = subprocess.run([cmd, '/d', '/c', 'mklink', '/J', str(junction), str(self.destination)],
                                capture_output=True)
        if result.returncode:
            self.skipTest('Temporary volume does not support junctions')
        self.assertFalse(self.edit('delete', source=junction, confirmed=True)['ok'])
        self.assertTrue(self.edit('delete', confirmed=True)['ok'])
        self.assertFalse(self.source.exists())
        self.assertEqual(data.read_bytes(), b'keep')

    def test_folder_marker_cannot_modify_a_file(self):
        file = self.inner / 'data.txt'
        self.assertFalse(self.edit('delete', source=file, confirmed=True)['ok'])
        self.assertEqual(file.read_bytes(), b'folder contents')


if __name__ == '__main__':
    unittest.main()
