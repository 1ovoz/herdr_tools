import json
import errno
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import file_host
from edit_fixture import create_document


class TextEdits(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.path = self.root / '.env'
        create_document(self.path, b'KEY=original\n')

    def request(self, action, path=None, **fields):
        with mock.patch.object(file_host, 'archive_maintenance'):
            return file_host.go(dict(action=action, path=str(path or self.path), **fields))

    def read(self, path=None):
        return self.request('text', path)

    def save(self, token, text, path=None):
        return self.request('save-text', path, editToken=token, text=text)

    def test_supported_names_and_exact_round_trip(self):
        for name, bom, newline in (('.env', b'\xef\xbb\xbf', b'\r\n'),
                                    ('.env.local', b'', b'\n'),
                                    ('README.MD', b'', b'\r'),
                                    ('guide.markdown', b'', b'\r\n'),
                                    ('메모.TXT', b'', b'\n')):
            with self.subTest(name=name):
                path = self.root / name
                if path == self.path:
                    path.unlink()
                create_document(path, bom + b'KEY=one' + newline + b'END')
                opened = self.read(path)
                self.assertEqual(opened['text'], 'KEY=one\nEND')
                token = opened['editToken']
                self.assertRegex(token, r'^[a-f0-9]{64}$')
                saved = self.save(token, 'KEY=한글\nEND\n', path)
                self.assertNotEqual(token, saved['editToken'])
                self.assertEqual(path.read_bytes(), bom + 'KEY=한글'.encode() + newline + b'END' + newline)
                self.assertEqual(saved['revision'], file_host.document_revision(path))
                self.assertEqual(saved['editToken'], self.read(path)['editToken'])

    def test_empty_and_exact_size_limit(self):
        self.path.write_bytes(b'')
        opened = self.read()
        self.assertEqual(opened['text'], '')
        limit = 256 * 1024
        self.save(opened['editToken'], 'x' * limit)
        token = self.read()['editToken']
        with self.assertRaisesRegex(ValueError, '^edit_limit$'):
            self.save(token, '한' * (limit // 3 + 1))
        self.assertEqual(self.path.read_bytes(), b'x' * limit)
        self.path.write_bytes(b'x\r\n')
        token = self.read()['editToken']
        with self.assertRaisesRegex(ValueError, '^edit_limit$'):
            self.save(token, '\n' * (limit // 2 + 1))
        self.assertEqual(self.path.read_bytes(), b'x\r\n')

    def test_read_only_previews(self):
        for data in (b'a\r\nb\nc', b'a\x00b', b'a\x07b', b'x' * (256 * 1024 + 1)):
            with self.subTest(data=data[:10]):
                self.path.write_bytes(data)
                self.assertNotIn('editToken', self.read())
        path = self.root / 'environment.json'
        path.write_text('{}', encoding='utf8')
        self.assertNotIn('editToken', self.read(path))

    def test_non_utf8_fallback_never_offers_editing_or_discloses_contents(self):
        self.path.write_bytes('한글'.encode('cp949'))
        for mac_client in (True, False):
            with mock.patch.object(file_host, 'archive_maintenance'):
                result = file_host.reply(dict(action='text', path=str(self.path), mac_client=mac_client))
            self.assertNotIn('editToken', result)
            if mac_client:
                self.assertEqual(result.get('text'), '한글')
            else:
                self.assertFalse(result['ok'])
                self.assertEqual(result['error'], 'Text preview requires valid UTF-8.')

    def test_hard_links_and_symlinks_are_read_only(self):
        hard = self.root / 'hard.txt'
        try:
            os.link(self.path, hard)
        except OSError:
            self.skipTest('Hard links are unavailable on this volume')
        self.assertNotIn('editToken', self.read())
        self.assertNotIn('editToken', self.read(hard))
        hard.unlink()
        symlink = self.root / 'symbolic.txt'
        try:
            symlink.symlink_to(self.path)
            folder = self.root / 'alias'
            folder.symlink_to(self.root, target_is_directory=True)
        except OSError:
            self.skipTest('Creation of symbolic links is unavailable')
        self.assertNotIn('editToken', self.read(symlink))
        self.assertNotIn('editToken', self.read(folder / self.path.name))

    def test_read_only_file_is_not_editable(self):
        token = self.read()['editToken']
        self.path.chmod(stat.S_IREAD)
        self.addCleanup(self.path.chmod, stat.S_IREAD | stat.S_IWRITE)
        self.assertNotIn('editToken', self.read())
        with self.assertRaisesRegex(ValueError, '^edit_(?:failed|conflict)$'):
            self.save(token, 'replacement')
        self.assertEqual(self.path.read_bytes(), b'KEY=original\n')

    def test_content_changes_conflict_even_if_mtime_and_size_match(self):
        token = self.read()['editToken']
        original = self.path.stat()
        self.path.write_bytes(b'KEY=modified\n')
        os.utime(self.path, ns=(original.st_atime_ns, original.st_mtime_ns))
        with self.assertRaisesRegex(ValueError, '^edit_conflict$'):
            self.save(token, 'replacement')
        self.assertEqual(self.path.read_bytes(), b'KEY=modified\n')

    def test_same_content_in_a_replacement_is_a_conflict(self):
        before = self.path.stat()
        token = self.read()['editToken']
        replacement = self.root / 'replacement'
        create_document(replacement, self.path.read_bytes())
        os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
        os.replace(replacement, self.path)
        with self.assertRaisesRegex(ValueError, '^edit_conflict$'):
            self.save(token, 'replacement')
        self.assertEqual(self.path.read_bytes(), b'KEY=original\n')

    def test_token_is_bound_to_document_and_retired_after_save(self):
        token = self.read()['editToken']
        other = self.path.with_name('.env.other')
        create_document(other, self.path.read_bytes())
        with self.assertRaisesRegex(ValueError, '^edit_conflict$'):
            self.save(token, 'replacement', other)
        self.save(token, 'first save')
        with self.assertRaisesRegex(ValueError, '^edit_conflict$'):
            self.save(token, 'second save')
        self.assertEqual(self.path.read_bytes(), b'first save')

    def test_each_save_returns_a_token_for_the_next_save(self):
        token = self.read()['editToken']
        for content in ('first save', 'next save', 'last save'):
            saved = self.save(token, content)
            token = saved['editToken']
            self.assertEqual(saved, {key: value for key, value in self.read().items() if key != 'text'})
        self.assertEqual(self.path.read_bytes(), b'last save')

    def test_opened_file_removal_is_a_conflict(self):
        token = self.read()['editToken']
        self.path.unlink()
        with self.assertRaisesRegex(ValueError, '^edit_conflict$'):
            self.save(token, 'replacement')
        self.assertFalse(self.path.exists())

    def test_malformed_or_binary_edits_do_not_disclose_bytes(self):
        token = self.read()['editToken']
        for invalid in (None, ['SECRET'], 'SECRET\x00', 'SECRET\udc80'):
            with self.subTest(invalid=repr(invalid)):
                reply = file_host.reply(dict(action='save-text', path=str(self.path), text=invalid,
                                             editToken=token))
                self.assertFalse(reply['ok'])
                self.assertEqual(reply['code'], 'edit_failed')
                self.assertNotIn('SECRET', json.dumps(reply))
        reply = file_host.reply(dict(action='save-text', path=str(self.path), text='updated', editToken='invalid'))
        self.assertEqual(reply['code'], 'edit_conflict')
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_relative_paths_and_unsupported_names_cannot_be_written(self):
        token = self.read()['editToken']
        other = self.root / 'app.json'
        other.write_bytes(b'{"enabled":true}')
        for path in (Path('.env'), self.root / '..' / self.root.name / '.env', other):
            with self.subTest(path=path):
                with self.assertRaisesRegex(ValueError, '^edit_failed$'):
                    self.save(token, 'replacement', path)
        self.assertEqual(other.read_bytes(), b'{"enabled":true}')

    @unittest.skipIf(os.name == 'nt', 'POSIX ownership and permission bits')
    def test_save_preserves_posix_access_and_cleans_unused_stage(self):
        self.path.chmod(0o640)
        before = self.path.stat()
        token = self.read()['editToken']
        with mock.patch.object(file_host.os, 'replace', side_effect=OSError('private filesystem detail')):
            with self.assertRaisesRegex(ValueError, '^edit_failed$'):
                self.save(token, 'unsaved content')
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.assertEqual(self.path.read_bytes(), b'KEY=original\n')
        self.save(token, 'saved content')
        after = self.path.stat()
        self.assertEqual((after.st_uid, after.st_gid, stat.S_IMODE(after.st_mode)),
                         (before.st_uid, before.st_gid, stat.S_IMODE(before.st_mode)))

    @unittest.skipIf(os.name == 'nt', 'POSIX flush failure path')
    def test_external_write_during_staging_is_not_published(self):
        token = self.read()['editToken']
        flush = os.fsync

        def change_source(fd):
            flush(fd)
            self.path.write_bytes(b'EXTERNAL=durable\n')

        with mock.patch.object(file_host.os, 'fsync', side_effect=change_source):
            with self.assertRaisesRegex(ValueError, '^edit_conflict$'):
                self.save(token, 'should be discarded')
        self.assertEqual(self.path.read_bytes(), b'EXTERNAL=durable\n')
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_windows_flush_failure_closes_the_exclusive_handle_before_cleanup(self):
        descriptors = {}
        unlink = os.unlink

        def exclusive_stage(path, _owner):
            fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
            descriptors[path] = fd
            return fd

        def windows_unlink(path, *, dir_fd):
            try:
                os.fstat(descriptors[path])
            except OSError as error:
                self.assertEqual(error.errno, errno.EBADF)
            else:
                raise PermissionError(32, 'Sharing violation: stage handle is still open')
            unlink(path, dir_fd=dir_fd)

        with mock.patch.object(file_host.os, 'name', 'nt'), mock.patch.object(file_host.sys, 'platform', 'win32'), \
                mock.patch.object(file_host, 'windows_edit_stage', side_effect=exclusive_stage), \
                mock.patch.object(file_host.os, 'unlink', side_effect=windows_unlink), \
                mock.patch.object(file_host.os, 'fsync', side_effect=OSError('fixture flush failure')):
            with self.assertRaisesRegex(OSError, '^fixture flush failure$'):
                file_host.write_edited_text(self.path, None, None, 'fixture', b'SECRET', 'token')
        self.assertEqual(self.path.read_bytes(), b'KEY=original\n')
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_windows_partial_replacement_restores_original_from_backup(self):
        replace_error = OSError('fixture replacement failure')
        stage = self.root / '.herdr-edit-fixture.part'
        stage.write_bytes(b'SECRET')
        before = self.path.stat()

        def partial_replace(target, _stage, backup, *_args):
            os.rename(target, backup)
            return False

        kernel = mock.Mock()
        kernel.ReplaceFileW.side_effect = partial_replace
        with mock.patch.object(file_host.ctypes, 'WinDLL', return_value=kernel, create=True), \
                mock.patch.object(file_host.ctypes, 'get_last_error', return_value=1176, create=True), \
                mock.patch.object(file_host.ctypes, 'WinError', return_value=replace_error, create=True):
            with self.assertRaisesRegex(OSError, '^fixture replacement failure$'):
                file_host.windows_edit_replace(stage, self.path, before)
        self.assertEqual(self.path.read_bytes(), b'KEY=original\n')
        self.assertTrue(os.path.samestat(self.path.stat(), before))
        self.assertEqual(set(self.root.iterdir()), {self.path, stage})

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS file metadata')
    def test_save_retains_macos_quarantine_and_acl(self):
        acl = 'everyone deny execute'
        subprocess.run(['/bin/chmod', '+a', acl, str(self.path)], check=True, capture_output=True)
        file_host.set_mac_quarantine(self.path, b'0081;12345678;test;')
        before = subprocess.check_output(['/bin/ls', '-le', str(self.path)]).splitlines()[1:]
        self.save(self.read()['editToken'], 'updated')
        after = subprocess.check_output(['/bin/ls', '-le', str(self.path)]).splitlines()[1:]
        self.assertEqual(before, after)
        self.assertEqual(file_host.mac_quarantine(self.path), b'0081;12345678;test;')

    @unittest.skipUnless(os.name == 'nt', 'Windows default file ownership')
    def test_windows_default_owner_policy(self):
        path = self.root / 'default.txt'
        path.write_bytes(b'default owner')
        result = subprocess.run(
            ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
             "$ErrorActionPreference='Stop'; "
             "$owner=[IO.File]::GetAccessControl($env:HERDR_FIXTURE_PATH).GetOwner([Security.Principal.SecurityIdentifier]); "
             "if ($owner -eq [Security.Principal.WindowsIdentity]::GetCurrent().User) { exit 0 }; "
             "if ($owner.Value -eq 'S-1-5-32-544') { exit 10 }; exit 11"],
            env=dict(os.environ, HERDR_FIXTURE_PATH=str(path)), timeout=30)
        self.assertIn(result.returncode, (0, 10))
        if result.returncode == 10:
            print('Default owner is Administrators. Verifying read-only behavior.')
            self.assertNotIn('editToken', self.read(path))
            with self.assertRaises(ValueError):
                self.save(self.read()['editToken'], 'changed', path)
        else:
            self.assertIn('editToken', self.read(path))
        self.assertEqual(path.read_bytes(), b'default owner')

    @unittest.skipUnless(os.name == 'nt', 'Windows access list')
    def test_save_retains_windows_acl(self):
        with self.path.open('rb') as current:
            user = file_host.windows_edit_owner(current.fileno())
        subprocess.run(['icacls', str(self.path), '/inheritance:r', '/grant:r', f'*{user}:(F)'],
                       check=True, capture_output=True)
        before = subprocess.check_output(['icacls', str(self.path)])
        self.save(self.read()['editToken'], 'updated')
        self.assertEqual(subprocess.check_output(['icacls', str(self.path)]), before)
        with self.path.open('rb') as current:
            self.assertEqual(file_host.windows_edit_owner(current.fileno()), user)

    @unittest.skipUnless(os.name == 'nt', 'Windows alternate data stream')
    def test_save_retains_windows_alternate_data_streams(self):
        stream = Path(str(self.path) + ':Zone.Identifier')
        try:
            stream.write_bytes(b'[ZoneTransfer]\r\nZoneId=3\r\n')
        except OSError:
            self.skipTest('Alternate data streams are unavailable on this volume')
        self.save(self.read()['editToken'], 'replacement')
        self.assertEqual(stream.read_bytes(), b'[ZoneTransfer]\r\nZoneId=3\r\n')
        self.assertEqual(self.path.read_bytes(), b'replacement')

    def test_embedded_host_accepts_multiline_edits_via_stdin(self):
        path = str(self.path)
        program = file_host.host_program(Path(file_host.__file__).read_text(encoding='utf8'))
        command = subprocess.list2cmdline(['C:\\' + 'p' * 240, 'exec', '--timeout', '60', '--on',
                                          '이' * 255, '-i', 'python3', '-I', '-c', program])
        self.assertLess(len(command.encode('utf-16-le')) // 2 + 1, 32_767)
        token = self.read()['editToken']
        content = 'KEY=한글\n' * 15_000
        result = subprocess.run([sys.executable, '-I', '-c', program], check=True, capture_output=True,
                                input=json.dumps(dict(action='save-text', path=path, editToken=token,
                                                      text=content)).encode())
        self.assertTrue(json.loads(result.stdout)['ok'], result.stdout)
        self.assertEqual(self.path.read_bytes(), content.encode())


if __name__ == '__main__':
    unittest.main()
