from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

import bridge
import file_host


class HostProcess:
    """Exercise the isolated stdin/stdout protocol used by hc, without a registered machine."""
    on = 'test-host'

    def request(self, action, **fields):
        response = subprocess.run(
            [sys.executable, '-I', '-c', bridge.REMOTE],
            input=json.dumps(dict(action=action, **fields)), encoding='utf8',
            capture_output=True, check=True,
        )
        value = json.loads(response.stdout)
        if not value['ok']:
            raise bridge.Failure(value['code'], value['error'])
        return value


class FolderDownload(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.source = self.home / '자료'
        self.source.mkdir()
        self.target = self.home / '사본.zip'
        self.suggestions = []

    def run_job(self, choice, remote=False, **options):
        request = dict(action='download-zip', source=str(self.source), choose=True,
                       on='test-host' if remote else None, job='b'*32, **options)
        argv = [bridge.__file__, '--hc', 'unused', '--home', str(self.home),
                '--request', json.dumps(request)]
        out = io.StringIO()
        def picker(name, **options):
            self.suggestions.append(name)
            return choice
        client = HostProcess() if remote else bridge.RemoteClient(None, 'unused')
        with patch.object(sys, 'argv', argv), redirect_stdout(out), \
                patch.object(bridge, 'choose_download_path', picker), \
                patch.object(bridge, 'RemoteClient', return_value=client):
            bridge.main()
        return json.loads(out.getvalue())

    def test_local_and_isolated_host_pack_unicode_and_empty_directories(self):
        (self.source / '하위').mkdir()
        (self.source / '빈 폴더').mkdir()
        payload = os.urandom(bridge.CHUNK + 9)
        (self.source / '하위' / '문서.bin').write_bytes(payload)
        for remote in (False, True):
            with self.subTest(remote=remote):
                result = self.run_job(self.target, remote=remote)
                self.assertEqual(Path(result['path']), self.target)
                with zipfile.ZipFile(self.target) as bundle:
                    self.assertEqual(bundle.read('자료/하위/문서.bin'), payload)
                    self.assertTrue(bundle.getinfo('자료/빈 폴더/').is_dir())
                    self.assertIsNone(bundle.testzip())
                self.target.unlink()
        self.assertEqual(self.suggestions, ['자료.zip', '자료.zip'])

    def test_chosen_path_is_retained_for_explicit_replace_and_skipped_in_source(self):
        self.target = self.source / '기록.zip'
        self.target.write_bytes(b'original')
        with self.assertRaises(bridge.Failure) as caught:
            self.run_job(self.target)
        self.assertEqual(caught.exception.code, 'exists')
        self.assertEqual(self.target.read_bytes(), b'original')
        self.run_job(None, resume=caught.exception.resume, overwrite=True)
        with zipfile.ZipFile(self.target) as bundle:
            self.assertEqual(bundle.namelist(), ['자료/'])
        self.assertEqual(self.suggestions, ['자료.zip'])

    def test_numbered_zip_keeps_existing_files_after_a_slice(self):
        class EndSlice(bridge.Control):
            def due(self): return True
        self.target.write_bytes(b'old zip')
        self.target.with_stem('사본 (1)').write_bytes(b'old copy')
        with self.assertRaises(bridge.Failure) as collision:
            self.run_job(self.target)
        with patch.object(bridge, 'Control', EndSlice):
            partial = self.run_job(None, resume=collision.exception.resume, keep_both=True)
        result = self.run_job(None, resume=partial['resume'])
        self.assertEqual(Path(result['path']), self.target.with_stem('사본 (2)'))
        with zipfile.ZipFile(result['path']) as archive:
            self.assertEqual(archive.namelist(), ['자료/'])
        self.assertEqual(self.target.read_bytes(), b'old zip')
        self.assertEqual(self.suggestions, ['자료.zip'])

    def test_cancel_picker_creates_nothing(self):
        self.assertEqual(self.run_job(None), dict(ok=True, cancelled=True))
        self.assertFalse(self.target.exists())

    def test_extensionless_save_choice_uses_zip_suffix(self):
        result = self.run_job(self.home / '기록')
        self.assertEqual(Path(result['path']), self.home / '기록.zip')
        self.assertTrue(zipfile.is_zipfile(result['path']))

    @unittest.skipIf(os.name=='nt', 'Needs a case-sensitive source folder')
    def test_case_colliding_siblings_return_an_error_before_publication(self):
        (self.source / 'Art').mkdir()
        if (self.source / 'ART').exists():self.skipTest('The source volume is case-insensitive')
        (self.source / 'ART').write_bytes(b'keep')
        with self.assertRaisesRegex(bridge.Failure, 'would collide'):
            self.run_job(self.target)
        self.assertFalse(self.target.exists())

    @unittest.skipUnless(sys.platform=='darwin','macOS ZIP destinations')
    def test_zip_preserves_mac_names_and_marks_the_remote_archive(self):
        self.source=self.home/'CON 프로젝트?'
        self.source.mkdir()
        name='AUX 일정|.txt'
        (self.source/name).write_text('fixture')
        for remote in (False,True):
            with self.subTest(remote=remote):
                self.run_job(self.target,remote=remote)
                with zipfile.ZipFile(self.target) as bundle:
                    self.assertEqual(bundle.read(f'{self.source.name}/{name}'),b'fixture')
                if remote:
                    marker=subprocess.check_output(['/usr/bin/xattr','-p','com.apple.quarantine',str(self.target)])
                    self.assertRegex(marker,rb'^0081;[a-f0-9]+;Herdr;')
                self.target.unlink()

    def test_cancel_job_preserves_an_existing_destination(self):
        self.target.write_bytes(b'original')
        with self.assertRaises(bridge.Failure) as collision:
            self.run_job(self.target)
        marker = self.home / 'data/personal-files/jobs' / ('b'*32 + '.cancel')
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()
        with self.assertRaises(bridge.Failure) as cancelled:
            self.run_job(None, resume=collision.exception.resume, overwrite=True)
        self.assertEqual(cancelled.exception.code, 'cancelled')
        self.assertEqual(self.target.read_bytes(), b'original')
        self.assertFalse(marker.exists())

    def test_links_within_the_tree_are_skipped_and_linked_roots_rejected(self):
        outside = self.home / 'unrelated'
        outside.mkdir()
        (outside / 'outside.txt').write_text('private')
        try:
            (self.source / 'linked directory').symlink_to(outside, target_is_directory=True)
            (self.source / 'linked file').symlink_to(outside / 'outside.txt')
        except OSError:
            self.skipTest('Symlink creation unavailable')
        self.run_job(self.target)
        with zipfile.ZipFile(self.target) as bundle:
            self.assertEqual(bundle.namelist(), ['자료/'])
        self.target.unlink()
        self.source = self.source / 'linked directory'
        with self.assertRaises(bridge.Failure):
            self.run_job(self.target)
        self.assertFalse(self.target.exists())

    def test_replace_confirmation_and_folder_selection_survive_a_slice(self):
        class EndSlice(bridge.Control):
            def due(self):return True
        self.target.write_bytes(b'original')
        with self.assertRaises(bridge.Failure) as collision:
            self.run_job(self.target)
        self.assertIn(str(self.target), str(collision.exception))
        with patch.object(bridge, 'Control', EndSlice):
            first = self.run_job(None, resume=collision.exception.resume, overwrite=True)
        self.assertTrue(first['partial'])
        self.assertEqual(self.target.read_bytes(), b'original')
        self.run_job(None, resume=first['resume'])
        with zipfile.ZipFile(self.target) as bundle:
            self.assertEqual(bundle.namelist(), ['자료/'])
        self.assertEqual(self.suggestions, ['자료.zip'])

    def test_cancel_between_slices_removes_host_workspace(self):
        class EndSlice(bridge.Control):
            def due(self):return True
        temp = self.home / 'staging'
        temp.mkdir()
        with patch.object(tempfile, 'tempdir', str(temp)):
            with patch.object(bridge, 'Control', EndSlice):
                first = self.run_job(self.target)
            self.assertTrue(first['partial'])
            self.assertTrue(list(temp.iterdir()))
            marker = self.home / 'data/personal-files/jobs' / ('b'*32 + '.cancel')
            marker.touch()
            with self.assertRaises(bridge.Failure) as cancelled:
                self.run_job(None, resume=first['resume'])
            self.assertEqual(cancelled.exception.code, 'cancelled')
            for _ in range(100):
                if not list(temp.iterdir()):break
                time.sleep(0.025)
            self.assertFalse(list(temp.iterdir()))
        self.assertFalse(self.target.exists())

    def test_limits_bound_zip_metadata_and_report_failure_before_publication(self):
        (self.source / 'deeply named file').write_bytes(b'contents')
        for key, limit in [('ARCHIVE_MAX_ENTRIES', 1), ('ARCHIVE_MAX_NAME_BYTES', 10)]:
            with self.subTest(key=key), tempfile.TemporaryDirectory(dir=self.home) as temp:
                with patch.object(tempfile, 'tempdir', temp), patch.object(file_host, key, limit):
                    with self.assertRaises(bridge.Failure):
                        self.run_job(self.target)
                self.assertFalse(self.target.exists())
                self.assertEqual(list(Path(temp).iterdir()), [])

    def test_compression_can_continue_inside_one_member_after_host_process_exits(self):
        payload = os.urandom(700_000)
        (self.source / 'large.bin').write_bytes(payload)
        fields = dict(token='a'*32)
        def request(action, **extra):
            return file_host.reply(dict(action=action, **fields, **extra))
        with patch.object(tempfile, 'tempdir', str(self.home)), \
                patch.object(file_host, 'ARCHIVE_SLICE_BYTES', 128_000, create=True), \
                patch.object(subprocess, 'Popen', side_effect=AssertionError('detached child')):
            start = request('archive-start', path=str(self.source))
            self.assertTrue(start['ok'], start)
            try:
                status = request('archive-next')
                self.assertTrue(status['ok'], status)
                self.assertFalse(status.get('ready'))
                self.assertGreater(status['done'], 0)
                self.assertLess(status['done'], len(payload))
                for _ in range(10):
                    status = request('archive-next')
                    self.assertTrue(status['ok'], status)
                    if status.get('ready'):break
                self.assertTrue(status['ready'])
                with zipfile.ZipFile(status['path']) as bundle:
                    self.assertEqual(bundle.read('자료/large.bin'), payload)
                    self.assertIsNone(bundle.testzip())
            finally:
                request('archive-drop')


class MacClientArchiveLimits(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.source = self.root / 'source'
        self.source.mkdir()
        self.temporary = self.root / 'temporary'
        self.temporary.mkdir()
        self.work = self.temporary / ('.herdr-archive-' + 'd'*32)
        for change in (patch.object(tempfile, 'tempdir', str(self.temporary)),
                       patch.dict(os.environ, {'XDG_STATE_HOME': str(self.root / 'state'),
                                               'LOCALAPPDATA': str(self.root / 'state')})):
            change.start()
            self.addCleanup(change.stop)

    def request(self, action, token='d'*32, mac_client=True, **fields):
        return file_host.reply(dict(action=action, token=token, mac_client=mac_client, **fields))

    def start(self, **fields):
        return self.request('archive-start', path=str(self.source), **fields)

    def test_admission_leaves_no_workspace_when_temporary_volume_is_full(self):
        with patch.object(file_host.shutil, 'disk_usage', return_value=(100, 100, 0)), \
                patch.object(file_host, 'ARCHIVE_FREE_RESERVE', 10, create=True):
            result = self.start()
        self.assertFalse(result['ok'], result)
        self.assertIn('space', result['error'])
        self.assertFalse(self.work.exists())

    def test_limit_removes_only_the_oversized_job(self):
        with patch.object(file_host, 'ARCHIVE_MAX_SOURCE_BYTES', 512, create=True):
            (self.source / 'first').write_bytes(b'x' * 300)
            (self.source / 'second').write_bytes(b'x' * 300)
            self.assertTrue(self.start()['ok'])
            self.assertTrue(self.start(token='e'*32)['ok'])
            result = self.request('archive-next')
        self.assertFalse(result['ok'], result)
        self.assertIn('smaller subfolders', result['error'])
        self.assertFalse(self.work.exists())
        self.assertTrue((self.temporary / ('.herdr-archive-' + 'e'*32)).is_dir())

    def test_packed_size_includes_zip_headers_and_central_directory(self):
        with patch.object(file_host, 'ARCHIVE_MAX_OUTPUT_BYTES', 100, create=True):
            self.assertTrue(self.start()['ok'])
            result = self.request('archive-next')
        self.assertFalse(result['ok'], result)
        self.assertIn('smaller subfolders', result['error'])
        self.assertFalse(self.work.exists())

    def test_can_resume_until_source_volume_loses_required_space(self):
        (self.source / 'data').write_bytes(os.urandom(512))
        with patch.object(file_host, 'ARCHIVE_SLICE_BYTES', 128):
            self.assertTrue(self.start()['ok'])
            first = self.request('archive-next')
            self.assertEqual(first['done'], 128)
            with patch.object(file_host.shutil, 'disk_usage', return_value=(100, 100, 0)):
                result = self.request('archive-next')
        self.assertFalse(result['ok'], result)
        self.assertIn('space', result['error'])
        self.assertFalse(self.work.exists())

    def test_ordinary_host_request_reaps_an_expired_zip_only(self):
        self.assertTrue(self.start()['ok'])
        self.assertTrue(self.start(token='e'*32)['ok'])
        past = time.time() - file_host.STALE_STAGE_SECONDS - 1
        os.utime(self.work / 'lease', (past,past))
        with patch.object(file_host, 'ARCHIVE_SWEEP_SECONDS', 0, create=True):
            result = self.request('new-folder', path=str(self.root), name='new folder')
        self.assertTrue(result['ok'], result)
        self.assertFalse(self.work.exists())
        self.assertTrue((self.temporary / ('.herdr-archive-' + 'e'*32)).is_dir())

    def test_can_discard_a_job_interrupted_before_the_lease_exists(self):
        self.work.mkdir(mode=0o700)
        self.assertTrue(self.request('archive-drop')['ok'])
        self.assertFalse(self.work.exists())

    @unittest.skipIf(os.name=='nt', 'Windows folders cannot contain ASCII colons')
    def test_mac_zip_escapes_colons_in_parent_and_child_names(self):
        folder = self.source / 'hour:minute'
        folder.mkdir()
        (folder / '12:34.log').write_bytes(b'timestamp')
        self.assertTrue(self.start(mac_names=True)['ok'])
        result = self.request('archive-next')
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['renamed'], 2)
        with zipfile.ZipFile(result['path']) as archive:
            self.assertEqual(archive.read('source/hour：minute/12：34.log'), b'timestamp')
            self.assertTrue(archive.getinfo('source/hour：minute/').is_dir())

    @unittest.skipIf(os.name=='nt', 'Windows folders cannot contain ASCII colons')
    def test_mapped_mac_zip_name_cannot_replace_a_distinct_member(self):
        (self.source / '12:34').write_bytes(b'first')
        (self.source / '12：34').write_bytes(b'second')
        self.assertTrue(self.start(mac_names=True)['ok'])
        result = self.request('archive-next')
        self.assertFalse(result['ok'], result)
        self.assertIn('would collide', result['error'])
        self.assertFalse(self.work.exists())

    def test_windows_client_does_not_use_mac_archive_limits(self):
        with patch.object(file_host.shutil, 'disk_usage', side_effect=AssertionError('queried space')):
            self.assertTrue(self.start(mac_client=False)['ok'])
            self.assertTrue(self.request('archive-next', mac_client=False)['ready'])

    def test_discarding_a_missing_job_retains_the_windows_client_error(self):
        self.assertFalse(self.request('archive-drop',mac_client=False)['ok'])
        self.assertTrue(self.request('archive-drop')['ok'])

    def test_windows_client_start_still_reaps_legacy_workspace_names(self):
        legacy = self.temporary / '.herdr-archive-legacy'
        legacy.mkdir(mode=0o700)
        lease = legacy / 'lease'
        lease.touch()
        past = time.time() - file_host.STALE_STAGE_SECONDS - 1
        os.utime(lease,(past,past))
        self.assertTrue(self.start()['ok'])
        self.assertTrue(legacy.is_dir())
        self.assertTrue(self.start(mac_client=False,token='e'*32)['ok'])
        self.assertFalse(legacy.exists())
