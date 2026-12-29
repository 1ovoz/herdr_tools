import base64
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from contextlib import closing, redirect_stdout
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import struct
import zlib
import unittest
from unittest.mock import patch
import zipfile
import bridge

class LocalRemote:
    on=None
    def request(self, action, **args):
        result = subprocess.run([sys.executable, '-I', '-c', bridge.REMOTE], input=json.dumps({'action': action, **args}).encode(), capture_output=True, check=True)
        value = json.loads(result.stdout)
        if not value['ok']:
            raise bridge.Failure(value['code'], value['error'])
        return value

class Transfers(unittest.TestCase):
    def test_transport_enforces_output_limits_and_keeps_small_replies(self):
        def reply(program):
            return bridge.run_transfer_call([sys.executable,'-I','-c',program],b'content',5,bridge.Control(),None)
        self.assertEqual(reply('import sys;print(sys.stdin.read())').stdout.strip(),b'content')
        for stream,count in [('stdout',9*1024**2),('stderr',128*1024)]:
            with self.subTest(stream=stream), self.assertRaises(bridge.Failure):
                reply(f'import sys;sys.{stream}.write("q"*{count})')

    @unittest.skipIf(os.name=='nt','Uses a POSIX fixture launcher')
    def test_host_key_failures_do_not_disclose_full_stderr(self):
        cli=self.root/'fake-hc'
        cli.write_text('#!/bin/sh\necho "Host key verification failed. user-private-path" >&2\nexit 1\n')
        cli.chmod(0o700)
        with self.assertRaises(bridge.Failure) as error:
            bridge.RemoteClient('fixture',str(cli)).request('revision',path='doc')
        self.assertEqual(error.exception.code,'host_key')
        self.assertNotIn('user-private-path',str(error.exception))

    def test_invalid_machine_never_reaches_core(self):
        for name in ('--help','\tname','line\nend','  ',42):
            with self.subTest(name=name), patch.object(subprocess,'run') as run:
                run.return_value=subprocess.CompletedProcess([],0,b'{"ok":true}',b'')
                with self.assertRaises(bridge.Failure):
                    bridge.RemoteClient(name,'unused').request('revision',path='file.pdf')
                run.assert_not_called()

    def test_image_rejects_a_non_regular_source_before_reading(self):
        with self.assertRaises(bridge.Failure):
            bridge.render_image(self.local,self.downloads)

    def test_windows_filetime_matches_unix_nanoseconds_with_zero_fallback(self):
        stamp=getattr(bridge.file_host,'change_time_ns',lambda raw,fallback:raw)
        self.assertEqual(stamp(0,15),15)
        self.assertEqual(stamp(116444736000000001,15),100)

    def test_smaller_transport_recovers_without_publishing_partial_data(self):
        source=self.local/'large.bin'
        payload=os.urandom(bridge.CHUNK+312)
        source.write_bytes(payload)
        client=bridge.RemoteClient(None,'unused')
        request=client.request
        def limited(action,**fields):
            if action in ('write','write_at') and len(fields['data'])>bridge.LEGACY_CHUNK*4//3:
                request(action,**fields)  # Lost acknowledgement after writing the temporary file.
                raise bridge.Failure('connection','fixture limit')
            if action=='read' and fields['length']>bridge.LEGACY_CHUNK:
                raise bridge.Failure('connection','fixture limit')
            return request(action,**fields)
        with patch.object(client,'request',limited):
            bridge.upload(client,source,str(self.remote))
            bridge.download(client,str(self.remote/source.name),self.downloads)
        self.assertEqual((self.downloads/source.name).read_bytes(),payload)
        self.assertFalse(list(self.remote.glob('*.part')))
    def test_download_and_open_saves_programs_for_manual_review(self):
        with patch.object(sys,'platform','win32'), patch.object(os,'startfile',create=True) as launch:
            program={'path':'report.exe'}
            bridge.open_download(program)
            bridge.open_download({'path':'report.pdf','zone_marked':False})
            launch.assert_not_called()
            self.assertIn('Saved',program['message'])
            bridge.open_download({'path':'report.pdf','zone_marked':True})
            launch.assert_called_once_with('report.pdf')
    def test_bounded_text_preview(self):
        source=self.local/'sample.txt'
        source.write_text('한'*500000,encoding='utf8')
        result=self.client.request('text',path=str(source))
        self.assertEqual(result['text'],'한'*400001)
        self.assertEqual(result['revision'][0],source.stat().st_size)

    def test_html_document_preview(self):
        source = self.local / '미리보기.HTM'
        content = ('<!doctype html><html><head><title>Hidden title</title></head><body>'
                   '<h1>소개 &amp; 소식</h1><p style="color:red">A <b>bold</b> paragraph</p>'
                   '<img src="unavailable.png" alt="그림"><script>hidden()</script>'
                   '<iframe src="elsewhere">hidden frame</iframe><a href="other">Read</a></body></html>')
        source.write_text(content, encoding='utf8')
        request = {'action':'text','source':str(source),'job':'1'*32}
        output = io.StringIO()
        with patch.object(sys, 'argv', ['bridge','--home',str(self.local),'--hc','unused','--request',json.dumps(request)]), redirect_stdout(output):
            bridge.main()
        result = json.loads(output.getvalue())
        self.assertEqual(result['text'], content)
        self.assertIn('<h1>소개 &amp; 소식</h1>', result['html'])
        self.assertIn('<b>bold</b>', result['html'])
        self.assertIn('그림', result['html'])
        self.assertIn('Read', result['html'])
        for omitted in ('hidden', 'Hidden title', 'color:red', 'unavailable.png', 'href=', 'iframe', 'script'):
            self.assertNotIn(omitted, result['html'])

    def test_cache_evicts_stale_generated_files_only(self):
        paths=[self.local/name for name in ('111.png','222.png','333.png','note.png')]
        for path in paths:
            path.write_bytes(b'0123456789')
            os.utime(path,(1,1))
        bridge.mark_used(paths[1])
        bridge.prune_cache(self.local,r'\d+\.png',10,paths[2])
        self.assertEqual([p.exists() for p in paths],[False,True,True,True])

    @unittest.skipUnless(sys.platform=='darwin','macOS cache path policy')
    def test_mac_preview_rejects_any_alias_below_the_profile_home(self):
        cache_path=Path('data/personal-files')
        for index in range(1,len(cache_path.parts)+1):
            with self.subTest(part=cache_path.parts[index-1]):
                home=self.root/f'home-{index}'
                outside=self.root/f'outside-{index}'
                outside.mkdir()
                entry=home.joinpath(*cache_path.parts[:index])
                entry.parent.mkdir(parents=True)
                entry.symlink_to(outside,target_is_directory=True)
                request={'action':'image','source':str(self.local/'missing.png'),'job':'f'*32}
                command=[sys.executable,'-B',bridge.__file__,'--home',str(home),'--hc','unused',
                         '--request',json.dumps(request)]
                completed=subprocess.run(command,check=True,capture_output=True)
                self.assertEqual(json.loads(completed.stdout)['code'],'cache')
                self.assertEqual(list(outside.iterdir()),[])
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.local = self.root / 'local'; self.local.mkdir()
        self.remote = self.root / 'remote'; self.remote.mkdir()
        self.downloads = self.root / 'downloads'; self.downloads.mkdir()
        self.client = LocalRemote()
    def tearDown(self): self.temp.cleanup()
    def test_binary_multichunk_unicode_roundtrip(self):
        payload = bytes(range(256)) * 2500
        source = self.local / "테스트 ' $() ;.bin"; source.write_bytes(payload)
        bridge.upload(self.client, str(source), str(self.remote))
        result = bridge.download(self.client, str(self.remote / source.name), str(self.downloads))
        self.assertEqual(Path(result['path']).read_bytes(), payload)
        self.assertFalse(list(self.remote.glob('*.part')))

    @unittest.skipUnless(sys.platform == 'win32', 'Windows file sharing semantics')
    def test_open_progress_file_does_not_abort_upload(self):
        source = self.local / 'locked-progress.pdf'
        payload = bytes(range(256)) * 2500
        source.write_bytes(payload)
        job = '1' * 32
        progress_path = self.root / 'data' / 'personal-files' / 'jobs' / f'{job}.json'
        progress_path.parent.mkdir(parents=True)
        progress_path.write_text('{"done":0,"total":640000}', encoding='utf8')
        request = {'action': 'upload', 'source': str(source), 'directory': str(self.remote), 'job': job}
        with progress_path.open('rb'):
            result = subprocess.run(
                [sys.executable, '-X', 'utf8', bridge.__file__, '--hc', 'unused',
                 '--home', str(self.root), '--request', json.dumps(request)],
                capture_output=True, check=True, encoding='utf8',
            )
            self.assertTrue(json.loads(result.stdout)['ok'], result.stdout)
        self.assertEqual((self.remote / source.name).read_bytes(), payload)
        self.assertFalse(list(self.remote.glob('*.part')))
        self.assertFalse(progress_path.with_suffix('.tmp').exists())
    def test_zero_byte(self):
        source = self.local / 'empty.bin'; source.touch()
        bridge.upload(self.client, str(source), str(self.remote))
        result = bridge.download(self.client, str(self.remote/source.name), str(self.downloads))
        self.assertEqual(Path(result['path']).stat().st_size, 0)

    def test_move_preserves_contents_and_removes_source(self):
        source = self.local / '이동 시험.pdf'
        source.write_bytes(b'move bytes')
        result = self.client.request('move', path=str(source), directory=str(self.remote))
        self.assertFalse(source.exists())
        self.assertEqual(Path(result['path']).read_bytes(), b'move bytes')

    def test_move_collision_keeps_both_files(self):
        source = self.local / 'same.pdf'
        source.write_bytes(b'source')
        target = self.remote / source.name
        target.write_bytes(b'target')
        with self.assertRaises(bridge.Failure) as caught:
            self.client.request('move', path=str(source), directory=str(self.remote))
        self.assertEqual(caught.exception.code, 'exists')
        self.assertEqual(source.read_bytes(), b'source')
        self.assertEqual(target.read_bytes(), b'target')

    def file_action(self, action, source, **options):
        request = dict(action=action, source=str(source), job='a' * 32, **options)
        result = subprocess.run(
            [sys.executable, '-X', 'utf8', bridge.__file__, '--hc', 'unused',
             '--home', str(self.root), '--request', json.dumps(request)],
            capture_output=True, check=True, encoding='utf8',
        )
        return json.loads(result.stdout)

    def test_copy_publishes_independent_file_and_rejects_collision(self):
        source = self.local / "원본 '$.txt"
        source.write_bytes(b'original')
        os.utime(source, (1_600_000_000, 1_600_000_000))
        result = self.file_action('copy', source, directory=str(self.remote))
        self.assertTrue(result['ok'], result)
        target = self.remote / source.name
        self.assertEqual(Path(result['path']), target)
        self.assertEqual(target.read_bytes(), b'original')
        self.assertEqual(target.stat().st_mtime_ns, source.stat().st_mtime_ns)
        source.write_bytes(b'changed')
        result = self.file_action('copy', source, directory=str(self.remote), overwrite=True)
        self.assertEqual(result['code'], 'exists')
        self.assertEqual(target.read_bytes(), b'original')
        self.assertEqual(list(self.remote.iterdir()), [target])

    def test_concurrent_copies_publish_exactly_one_complete_file(self):
        first = self.local / 'same.bin'
        second = self.downloads / first.name
        sources = [first, second]
        first.write_bytes(b'A' * 2_000_000)
        second.write_bytes(b'B' * 2_000_000)
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(
                lambda source: self.file_action('copy', source, directory=str(self.remote)),
                sources,
            ))
        self.assertCountEqual([value.get('code', 'ok') for value in results], ['ok', 'exists'])
        winner = next(source for source, value in zip(sources, results) if value['ok'])
        target = self.remote / first.name
        self.assertEqual(target.read_bytes(), winner.read_bytes())
        self.assertEqual(list(self.remote.iterdir()), [target])

    def test_rename_requires_single_name_and_keeps_existing_file(self):
        source = self.local / 'first.txt'
        source.write_bytes(b'original')
        target = self.local / '두번째 $file.txt'
        target.write_bytes(b'other')
        result = self.file_action('rename', source, name=target.name)
        self.assertEqual(result['code'], 'exists')
        self.assertEqual(target.read_bytes(), b'other')
        invalid_names = ['', '.', '..', '../escape', 'sub/file', str(self.remote / 'escape')]
        if os.name == 'nt':
            invalid_names.extend(['CON .txt', 'COM¹', 'name:stream', 'trailing.', 'a\\b'])
        for invalid in invalid_names:
            with self.subTest(invalid=invalid):
                self.assertFalse(self.file_action('rename', source, name=invalid)['ok'])
                self.assertEqual(source.read_bytes(), b'original')
        target.unlink()
        result = self.file_action('rename', source, name=target.name)
        self.assertTrue(result['ok'], result)
        self.assertFalse(source.exists())
        self.assertEqual(Path(result['path']).read_bytes(), b'original')

    def test_delete_requires_confirmation_and_an_individual_file(self):
        source = self.local / 'selected.bin'
        source.write_bytes(b'selected')
        for confirmed in (False, 'true'):
            result = self.file_action('delete', source, confirmed=confirmed)
            self.assertFalse(result['ok'])
            self.assertTrue(source.exists())
        self.assertTrue(self.file_action('delete', source, confirmed=True)['ok'])
        self.assertFalse(source.exists())
        self.assertFalse(self.file_action('delete', self.local, confirmed=True)['ok'])
        self.assertTrue(self.local.is_dir())

    def selected_download(self, source, choice, **options):
        request = dict(action='download', choose=True, source=str(source),
                       directory=str(self.downloads), job='b' * 32, **options)
        argv = [bridge.__file__, '--hc', 'unused', '--home', str(self.root),
                '--request', json.dumps(request)]
        out = io.StringIO()
        with patch.object(sys, 'argv', argv), redirect_stdout(out), \
                patch.object(bridge, 'choose_download_path', return_value=choice):
            bridge.main()
        return json.loads(out.getvalue())

    def test_save_as_uses_chosen_directory_and_filename(self):
        source = self.remote / 'original.txt'
        source.write_bytes(b'original')
        chosen = self.local / '다른 이름.dat'
        result = self.selected_download(source, chosen)
        self.assertEqual(Path(result['path']), chosen)
        self.assertEqual(chosen.read_bytes(), b'original')
        self.assertEqual(list(self.downloads.iterdir()), [])
        chosen.write_bytes(b'keep')
        with self.assertRaises(bridge.Failure) as caught:
            self.selected_download(source, chosen, overwrite=True)
        self.assertEqual(caught.exception.code, 'exists')
        self.assertEqual(chosen.read_bytes(), b'keep')

    def test_download_decision_uses_the_selected_name_across_retries(self):
        source = self.remote / 'input.bin'
        source.write_bytes(b'new data')
        chosen = self.local / '보고서.txt'
        chosen.write_bytes(b'original')
        first_copy = self.local / '보고서 (1).txt'
        first_copy.write_bytes(b'previous copy')
        with self.assertRaises(bridge.Failure) as collision:
            self.selected_download(source, chosen)
        resume = collision.exception.resume
        self.assertIsNotNone(resume)
        copies = [self.selected_download(source, None, resume=resume, keep_both=True) for _ in range(2)]
        self.assertEqual([Path(item['path']).name for item in copies], ['보고서 (2).txt', '보고서 (3).txt'])
        self.assertEqual(chosen.read_bytes(), b'original')
        self.assertEqual(first_copy.read_bytes(), b'previous copy')
        result = self.selected_download(source, None, resume=resume, overwrite=True)
        self.assertEqual(Path(result['path']), chosen)
        self.assertEqual(chosen.read_bytes(), b'new data')

    def test_numbered_file_choice_survives_a_transfer_slice(self):
        class EndSlice(bridge.Control):
            def due(self): return True
        source=self.remote/'original'
        source.write_bytes(b'new')
        target=self.downloads/'selected'
        target.write_bytes(b'old')
        with self.assertRaises(bridge.Failure) as collision:
            self.selected_download(source,target)
        with patch.object(bridge,'Control',EndSlice):
            partial=self.selected_download(source,None,resume=collision.exception.resume,keep_both=True)
        result=self.selected_download(source,None,resume=partial['resume'])
        self.assertEqual(Path(result['path']),target.with_name('selected (1)'))
        self.assertEqual(target.read_bytes(),b'old')

    def test_concurrent_keep_both_downloads_publish_distinct_names(self):
        source = self.remote / 'note'
        source.write_bytes(b'content')
        original = self.downloads / 'note'
        original.write_bytes(b'original')
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(lambda _: bridge.local_download(source,self.downloads,keep_both=True), range(3)))
        self.assertEqual({Path(r['path']).name for r in results}, {'note (1)', 'note (2)', 'note (3)'})
        self.assertEqual(original.read_bytes(), b'original')

    def test_cancel_save_as_creates_no_file(self):
        source = self.remote / 'original.txt'
        source.write_bytes(b'original')
        result = self.selected_download(source, None)
        self.assertEqual(result, {'ok': True, 'cancelled': True})
        self.assertEqual(list(self.downloads.iterdir()), [])
    def test_upload_requires_overwrite(self):
        source = self.local / 'same.bin'; source.write_bytes(b'new')
        target = self.remote / source.name; target.write_bytes(b'original')
        with self.assertRaises(bridge.Failure) as caught: bridge.upload(self.client, str(source), str(self.remote))
        self.assertEqual(caught.exception.code, 'exists')
        self.assertEqual(target.read_bytes(), b'original')
        bridge.upload(self.client, str(source), str(self.remote), overwrite=True)
        self.assertEqual(target.read_bytes(), b'new')
    def test_download_requires_overwrite(self):
        source = self.remote / 'same.bin'; source.write_bytes(b'new')
        target = self.downloads / source.name; target.write_bytes(b'original')
        with self.assertRaises(bridge.Failure) as caught: bridge.download(self.client, str(source), str(self.downloads))
        self.assertEqual(caught.exception.code, 'exists')
        self.assertEqual(target.read_bytes(), b'original')
        bridge.download(self.client, str(source), str(self.downloads), overwrite=True)
        self.assertEqual(target.read_bytes(), b'new')
    def test_remote_source_mutation_does_not_publish(self):
        source = self.remote / 'change.bin'; source.write_bytes(b'original')
        real = self.client.request
        def changed(action, **args):
            if action == 'read': source.write_bytes(b'changed')
            return real(action, **args)
        self.client.request = changed
        with self.assertRaises(bridge.Failure): bridge.download(self.client, str(source), str(self.downloads))
        self.assertFalse((self.downloads/source.name).exists())
        self.assertFalse(list(self.downloads.glob('*.part')))
    def test_remote_publish_race_does_not_overwrite(self):
        source = self.local/'race.bin'; source.write_bytes(b'new')
        real = self.client.request
        def raced(action, **args):
            if action == 'finish': (self.remote/source.name).write_bytes(b'winner')
            return real(action, **args)
        self.client.request = raced
        with self.assertRaises(bridge.Failure): bridge.upload(self.client, str(source), str(self.remote))
        self.assertEqual((self.remote/source.name).read_bytes(), b'winner')
        self.assertFalse(list(self.remote.glob('*.part')))
    def test_folder_drop_rejected(self):
        with self.assertRaises(bridge.Failure): bridge.upload(self.client, str(self.local), str(self.remote))
    def test_remote_backslash_is_not_a_path_separator(self):
        self.client.on='lab'
        if sys.platform=='darwin':
            source=self.remote/'draft\\report.pdf';source.write_bytes(b'report')
            result=bridge.download(self.client,str(source),self.downloads)
            self.assertEqual(Path(result['path']),self.downloads/source.name)
        else:
            with self.assertRaises(bridge.Failure) as caught:
                bridge.download(self.client,'/remote/draft\\report.pdf',str(self.downloads))
            self.assertEqual(caught.exception.code,'name')
    def test_bound_stat_rejects_changed_pdf(self):
        source=self.remote/'fixture.pdf';source.write_bytes(b'version A')
        stat=self.client.request('stat',path=str(source))
        source.write_bytes(b'version B changed')
        with self.assertRaises(bridge.Failure):
            bridge.download(self.client,str(source),str(self.downloads),info=stat)
        self.assertFalse((self.downloads/source.name).exists())
    def test_replaced_upload_stage_is_rejected(self):
        source=self.local/'stage.bin';source.write_bytes(b'new data')
        real=self.client.request
        def changed(action,**args):
            if action=='write':
                stage=Path(args['path']);stage.unlink();stage.write_bytes(b'')
            return real(action,**args)
        self.client.request=changed
        with patch.object(bridge,'CHUNK_STEPS',((bridge.CHUNK,1),)):
            with self.assertRaises(bridge.Failure):bridge.upload(self.client,str(source),str(self.remote))
        self.assertFalse((self.remote/source.name).exists())

    def test_windows_upload_compares_change_times_from_the_same_source(self):
        host=bridge.file_host
        target=self.remote/'finished.bin'
        data=b'verified upload'
        for changed in (False,True):
            with self.subTest(changed=changed):
                part=self.remote/'.herdr-upload-fixture.part'
                part.write_bytes(data)
                info=part.lstat()
                fields={key:getattr(info,key) for key in dir(info) if key.startswith('st_')}
                fields.update(st_birthtime_ns=host.creation_time(info) or 1,st_ctime_ns=info.st_ctime_ns-100)
                named=SimpleNamespace(**{**fields,'st_ctime_ns':info.st_ctime_ns})
                opened=SimpleNamespace(**fields)
                request=dict(action='finish',part=str(part),identity=host.stage_identity(opened),
                             size=len(data),sha256=hashlib.sha256(data).hexdigest(),overwrite=False)
                windows_os=SimpleNamespace(**{**vars(os),'name':'nt','fstat':lambda fd:opened})
                revision=host.document_revision(part,info)
                final=revision[:-1]+[revision[-1]+100] if changed else revision
                with (patch.object(host,'os',windows_os), patch.object(type(part),'lstat',return_value=named),
                      patch.object(host,'document_revision',side_effect=[revision,final]),
                      patch.object(host,'publish_file') as publish, patch.object(host,'finish_stage')):
                    if changed:
                        with self.assertRaisesRegex(ValueError,'Temporary file was replaced'):
                            host.finish_upload(request,target)
                        publish.assert_not_called()
                    else:
                        self.assertEqual(host.finish_upload(request,target)['sha256'],request['sha256'])
                        publish.assert_called_once()

    def small_chunks(self):
        return patch.object(bridge,'CHUNK_STEPS',((64*1024,4),(16*1024,1)))

    def test_side_by_side_chunks_keep_their_order(self):
        payload=os.urandom(64*1024*9+123)
        source=self.local/'ordered.bin';source.write_bytes(payload)
        seen=[]
        real=self.client.request
        def recorded(action,**args):
            seen.append(action)
            return real(action,**args)
        self.client.request=recorded
        with self.small_chunks():
            bridge.upload(self.client,str(source),str(self.remote))
            result=bridge.download(self.client,str(self.remote/source.name),str(self.downloads))
        self.assertEqual((self.remote/source.name).read_bytes(),payload)
        self.assertEqual(Path(result['path']).read_bytes(),payload)
        self.assertEqual(seen.count('write_at'),10)
        self.assertEqual(seen.count('read'),10)
        self.assertNotIn('write',seen)

    def test_stage_swapped_between_chunks_publishes_nothing(self):
        source=self.local/'swap.bin';source.write_bytes(os.urandom(64*1024*3))
        real=self.client.request
        calls=[]
        def swapped(action,**args):
            if action=='write_at':
                calls.append(args['offset'])
                if len(calls)==3:
                    stage=Path(args['path']);stage.unlink();stage.write_bytes(b'')
            return real(action,**args)
        self.client.request=swapped
        with patch.object(bridge,'CHUNK_STEPS',((64*1024,2),)):
            with self.assertRaises(bridge.Failure):bridge.upload(self.client,str(source),str(self.remote))
        self.assertFalse((self.remote/source.name).exists())
        replacements=list(self.remote.glob('*.part'))
        self.assertEqual(len(replacements),1)
        self.assertEqual(replacements[0].read_bytes(),b'')  # The replacement belongs to someone else.

    def test_linked_stage_is_not_written(self):
        source=self.local/'linked.bin';source.write_bytes(b'private upload')
        victim=self.remote/'victim.txt';victim.write_bytes(b'keep')
        real=self.client.request
        def linked(action,**args):
            if action=='write_at':
                stage=Path(args['path']);stage.unlink();os.link(victim,stage)
            return real(action,**args)
        self.client.request=linked
        with self.assertRaises(bridge.Failure):bridge.upload(self.client,str(source),str(self.remote))
        self.assertEqual(victim.read_bytes(),b'keep')
        self.assertFalse((self.remote/source.name).exists())

    @unittest.skipIf(os.name=='nt','POSIX file modes')
    def test_upload_publishes_with_the_expected_mode(self):
        mask=os.umask(0o022)
        try:
            source=self.local/'run.sh';source.write_bytes(b'#!/bin/sh\necho v2\n')
            fresh=self.local/'fresh.txt';fresh.write_bytes(b'data')
            target=self.remote/source.name;target.write_bytes(b'#!/bin/sh\necho v1\n');target.chmod(0o755)
            for send in (lambda path,**o:bridge.upload(self.client,str(path),str(self.remote),**o),
                         lambda path,**o:bridge.local_upload(str(path),str(self.remote),**o)):
                target.chmod(0o755);(self.remote/fresh.name).unlink(missing_ok=True)
                send(source,overwrite=True);send(fresh)
                self.assertEqual(target.stat().st_mode&0o777,0o755,'Replacing a file keeps its mode')
                self.assertEqual((self.remote/fresh.name).stat().st_mode&0o777,0o644,'A new file gets the account default')
        finally:os.umask(mask)

    class Stops(bridge.Control):
        """Ends a run after a number of chunks, as the time limit would."""
        def __init__(self,chunks):
            super().__init__();self.chunks=chunks
        def due(self):
            self.chunks-=1
            return self.chunks<0

    def test_upload_continues_across_runs(self):
        payload=os.urandom(64*1024*7+5)
        source=self.local/'long.bin';source.write_bytes(payload)
        marks=[]
        with self.small_chunks():
            first=bridge.upload(self.client,str(source),str(self.remote),control=self.Stops(3),progress=lambda done,total:marks.append(done))
            self.assertTrue(first['partial'])
            self.assertEqual(first['resume']['offset'],64*1024*3)
            self.assertFalse((self.remote/source.name).exists())
            second=bridge.upload(self.client,str(source),str(self.remote),control=self.Stops(2),resume=first['resume'])
            self.assertEqual(second['resume']['offset'],64*1024*5)
            done=bridge.upload(self.client,str(source),str(self.remote),resume=second['resume'])
        self.assertEqual((self.remote/source.name).read_bytes(),payload)
        self.assertEqual(done['size'],len(payload))
        self.assertEqual(marks,sorted(marks))
        self.assertFalse(list(self.remote.glob('*.part')))

    def test_verification_waits_for_a_run_with_time_left(self):
        payload=os.urandom(64*1024*3)
        source=self.local/'late.bin';source.write_bytes(payload)
        remote=self.remote/'late-down.bin';remote.write_bytes(payload)
        def late():
            control=bridge.Control(None,3600);control.started-=bridge.FINISH_WITHIN_SECONDS+1
            return control
        seen=[]
        real=self.client.request
        def recorded(action,**args):
            seen.append(action)
            return real(action,**args)
        self.client.request=recorded
        with self.small_chunks():
            first=bridge.upload(self.client,str(source),str(self.remote),control=late())
            self.assertEqual((first['partial'],first['resume']['offset']),(True,len(payload)))
            self.assertNotIn('finish',seen)
            del seen[:]
            bridge.upload(self.client,str(source),str(self.remote),control=bridge.Control(None,3600),resume=first['resume'])
            self.assertEqual(seen,['finish'],'The next run only verifies and publishes')
            first=bridge.download(self.client,str(remote),str(self.downloads),control=late())
            self.assertEqual((first['partial'],first['resume']['offset']),(True,len(payload)))
            done=bridge.download(self.client,str(remote),str(self.downloads),control=bridge.Control(None,3600),resume=first['resume'])
        self.assertEqual((self.remote/source.name).read_bytes(),payload)
        self.assertEqual(Path(done['path']).read_bytes(),payload)

    def test_upload_does_not_continue_a_changed_source(self):
        source=self.local/'edited.bin';source.write_bytes(os.urandom(64*1024*4))
        with self.small_chunks():
            first=bridge.upload(self.client,str(source),str(self.remote),control=self.Stops(2))
            source.write_bytes(os.urandom(64*1024*4+1))
            with self.assertRaises(bridge.Failure) as caught:
                bridge.upload(self.client,str(source),str(self.remote),resume=first['resume'])
        self.assertEqual(caught.exception.code,'changed')
        self.assertEqual(list(self.remote.iterdir()),[])

    def test_download_continues_across_runs_and_verifies(self):
        payload=os.urandom(64*1024*6+77)
        source=self.remote/'long.bin';source.write_bytes(payload)
        with self.small_chunks(), patch.object(bridge,'HASH_LIMIT',1024):
            first=bridge.download(self.client,str(source),str(self.downloads),control=self.Stops(4))
            self.assertTrue(first['partial'])
            self.assertNotIn('sha256',first['resume']['info'],'Large files are hashed once, at the end')
            self.assertFalse((self.downloads/source.name).exists())
            # A corrupted staging file must not be published.
            part=Path(first['resume']['part'])
            done=bridge.download(self.client,str(source),str(self.downloads),resume=first['resume'])
            self.assertEqual(Path(done['path']).read_bytes(),payload)
            again=bridge.download(self.client,str(source),str(self.downloads),overwrite=True,control=self.Stops(4))
            part=Path(again['resume']['part'])
            data=bytearray(part.read_bytes());data[10]^=0xff;part.write_bytes(bytes(data))
            with self.assertRaises(bridge.Failure) as caught:
                bridge.download(self.client,str(source),str(self.downloads),overwrite=True,resume=again['resume'])
            self.assertEqual(caught.exception.code,'hash')
        self.assertEqual((self.downloads/source.name).read_bytes(),payload)
        self.assertFalse(list(self.downloads.glob('*.part')))

    def test_interrupted_transfer_offers_to_continue(self):
        payload=os.urandom(64*1024*8)
        source=self.remote/'flaky.bin';source.write_bytes(payload)
        upload_source=self.local/'flaky-up.bin';upload_source.write_bytes(payload)
        real=self.client.request
        state={'fail':6}
        def flaky(action,**args):
            if action in ('read','write_at'):
                state['fail']-=1
                if state['fail']<=0:raise bridge.Failure('connection','link dropped')
            return real(action,**args)
        self.client.request=flaky
        with self.small_chunks():
            with self.assertRaises(bridge.Failure) as caught:
                bridge.download(self.client,str(source),str(self.downloads))
            resume=caught.exception.resume
            self.assertGreater(resume['offset'],0)
            state['fail']=10**6
            done=bridge.download(self.client,str(source),str(self.downloads),resume=resume)
            self.assertEqual(Path(done['path']).read_bytes(),payload)
            state['fail']=6
            with self.assertRaises(bridge.Failure) as caught:
                bridge.upload(self.client,str(upload_source),str(self.remote))
            resume=caught.exception.resume
            self.assertGreater(resume['offset'],0)
            state['fail']=10**6
            bridge.upload(self.client,str(upload_source),str(self.remote),resume=resume)
        self.assertEqual((self.remote/upload_source.name).read_bytes(),payload)
        self.assertFalse(list(self.remote.glob('*.part'))+list(self.downloads.glob('*.part')))

    def test_retry_while_the_link_is_still_down_keeps_what_arrived(self):
        payload=os.urandom(64*1024*6)
        source=self.remote/'down.bin';source.write_bytes(payload)
        upload_source=self.local/'down-up.bin';upload_source.write_bytes(payload)
        real=self.client.request
        link={'up':True}
        def gated(action,**args):
            if action in ('read','write_at','write') and not link['up']:raise bridge.Failure('connection','link down')
            return real(action,**args)
        self.client.request=gated
        with self.small_chunks():
            first=bridge.download(self.client,str(source),str(self.downloads),control=self.Stops(4))
            started=bridge.upload(self.client,str(upload_source),str(self.remote),control=self.Stops(3))
            link['up']=False
            with self.assertRaises(bridge.Failure) as caught:
                bridge.download(self.client,str(source),str(self.downloads),resume=first['resume'])
            again=caught.exception.resume
            self.assertEqual((again['offset'],again['step']),(first['resume']['offset'],0),'A later retry uses the proven chunk size')
            with self.assertRaises(bridge.Failure) as caught:
                bridge.upload(self.client,str(upload_source),str(self.remote),resume=started['resume'])
            later=caught.exception.resume
            self.assertEqual(later['offset'],started['resume']['offset'])
            self.assertTrue(Path(later['part']).exists())
            link['up']=True
            done=bridge.download(self.client,str(source),str(self.downloads),resume=again)
            bridge.upload(self.client,str(upload_source),str(self.remote),resume=later)
        self.assertEqual(Path(done['path']).read_bytes(),payload)
        self.assertEqual((self.remote/upload_source.name).read_bytes(),payload)

    def test_cancel_request_stops_and_cleans_up(self):
        source=self.local/'stop.bin';source.write_bytes(os.urandom(64*1024*6))
        remote=self.remote/'stop-down.bin';remote.write_bytes(os.urandom(64*1024*6))
        marker=self.root/'cancel'
        def stop_after_two(done,total):
            if done>=64*1024*2:marker.touch()
        for run in (lambda:bridge.upload(self.client,str(source),str(self.remote),control=bridge.Control(marker),progress=stop_after_two),
                    lambda:bridge.download(self.client,str(remote),str(self.downloads),control=bridge.Control(marker),progress=stop_after_two),
                    lambda:bridge.local_upload(str(source),str(self.remote),control=bridge.Control(marker),progress=stop_after_two)):
            marker.unlink(missing_ok=True)
            with self.small_chunks(), patch.object(bridge,'CHUNK',64*1024):
                with self.assertRaises(bridge.Failure) as caught:run()
            self.assertEqual(caught.exception.code,'cancelled')
            self.assertEqual(sorted(p.name for p in self.remote.iterdir()),['stop-down.bin'])
            self.assertEqual(list(self.downloads.iterdir()),[])

    @unittest.skipIf(os.name == 'nt', 'POSIX command fixture')
    def test_cancel_remote_upload_interrupts_blocked_chunk_and_removes_stage(self):
        source=self.local/'stop.bin';source.write_bytes(b'chunk')
        started=self.root/'chunk-started'
        marker=self.root/'cancel'
        cli=self.root/'hc'
        cli.write_text(f'''#!/usr/bin/env python3
import json, subprocess, sys, time
from pathlib import Path
request=sys.stdin.buffer.read()
if json.loads(request)['action'] in ('write', 'write_at'):
    Path({str(started)!r}).touch()
    time.sleep(4)
subprocess.run(sys.argv[-4:],input=request,check=True)
''')
        cli.chmod(0o700)
        client=bridge.RemoteClient('fixture',str(cli))
        with ThreadPoolExecutor(max_workers=1) as pool:
            result=pool.submit(bridge.upload,client,source,str(self.remote),control=bridge.Control(marker))
            deadline=time.monotonic()+5
            while not started.exists() and time.monotonic()<deadline:time.sleep(0.02)
            self.assertTrue(started.exists(),'Upload did not reach the fixture chunk')
            marker.touch()
            try:
                with self.assertRaises(bridge.Failure) as caught:result.result(timeout=2)
            except TimeoutError:
                self.fail('Cancellation waited for the blocked chunk to return')
        self.assertEqual(caught.exception.code,'cancelled')
        self.assertEqual(list(self.remote.iterdir()),[])

    @unittest.skipIf(os.name=='nt','POSIX command fixture')
    def test_remote_host_receives_the_desktop_platform_policy(self):
        cli=self.root/'hc'
        cli.write_text(f'#!{sys.executable}\n'
                       'import json, sys\n'
                       'print(json.dumps(dict(ok=True, mac_client=json.load(sys.stdin).get("mac_client"))))\n')
        cli.chmod(0o700)
        client=bridge.RemoteClient('fixture',str(cli))
        for platform,expected in (('darwin',True),('win32',False)):
            with self.subTest(platform=platform), patch.object(sys,'platform',platform):
                self.assertIs(client.request('revision',path='/fixture')['mac_client'],expected)

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS remote download cancellation')
    def test_cancel_resumed_remote_download_interrupts_running_reads(self):
        source=self.remote/'resume.bin'
        source.write_bytes(b'a'*(4*1024)+b'b'*(4*1024)+b'c'*(4*1024))
        target=self.downloads/source.name
        target.write_bytes(b'existing destination')
        marker=self.root/'cancel'
        (self.root/'reads').mkdir()
        cli=self.root/'hc'
        cli.write_text(f'''#!{sys.executable}
import json, os, sys, time
from pathlib import Path
payload=sys.stdin.buffer.read()
request=json.loads(payload)
if request['action']=='read':
    Path({str(self.root/'reads')!r},str(os.getpid())).touch()
    time.sleep(3)
sys.exit(__import__('subprocess').run(sys.argv[-4:],input=payload,check=True).returncode)
''')
        cli.chmod(0o700)
        class OneSlice(bridge.Control):
            complete=False
            def due(self):return self.complete
        first=OneSlice()
        def pause(done,total):first.complete=True
        with patch.object(bridge,'CHUNK_STEPS',((4096,1),)):
            checkpoint=bridge.download(self.client,str(source),self.downloads,overwrite=True,
                                       progress=pause,control=first)['resume']
        self.assertEqual(checkpoint['offset'],4096)
        with patch.object(bridge,'CHUNK_STEPS',((4096,2),)), ThreadPoolExecutor(max_workers=1) as pool:
            client=bridge.RemoteClient('fixture',str(cli))
            result=pool.submit(bridge.download,client,str(source),self.downloads,overwrite=True,
                               control=bridge.Control(marker),resume=checkpoint)
            deadline=time.monotonic()+5
            while len(list((self.root/'reads').iterdir()))<2 and time.monotonic()<deadline:time.sleep(0.02)
            calls=list((self.root/'reads').iterdir())
            self.assertEqual(len(calls),2,'Both resumed reads must be running before cancellation')
            marker.touch()
            with self.assertRaises(bridge.Failure) as caught:result.result(timeout=1.5)
        self.assertEqual(caught.exception.code,'cancelled')
        self.assertIsNone(caught.exception.resume)
        self.assertEqual(target.read_bytes(),b'existing destination')
        self.assertEqual(list(self.downloads.iterdir()),[target])
        for call in calls:
            with self.assertRaises(ProcessLookupError):os.kill(int(call.name),0)

    @unittest.skipUnless(sys.platform=='darwin','macOS remote archive cancellation')
    def test_cancel_remote_zip_interrupts_delayed_start_and_next(self):
        source=self.remote/'archive'
        source.mkdir()
        (source/'payload').write_text('new contents')
        target=self.downloads/'archive.zip'
        target.write_text('existing destination')
        for delayed_action in ('archive-start','archive-next'):
            with self.subTest(action=delayed_action):
                job=self.root/delayed_action
                job.mkdir()
                started=job/'started'
                cancel=job/'cancel'
                cli=job/'hc'
                cli.write_text(f'''#!{sys.executable}
import json, os, subprocess, sys, time
from pathlib import Path
payload=sys.stdin.buffer.read()
if json.loads(payload)['action']=={delayed_action!r}:
    Path({str(started)!r}).write_text(str(os.getpid()))
    time.sleep(3)
subprocess.run(sys.argv[-4:],input=payload,check=True)
''')
                cli.chmod(0o700)
                client=bridge.RemoteClient('fixture',str(cli))
                resume=dict(kind='zip',filename=target.name,directory=str(target.parent))
                with patch.dict(os.environ,{'TMPDIR':str(job),'XDG_STATE_HOME':str(job/'state')}), \
                        ThreadPoolExecutor(max_workers=1) as pool:
                    result=pool.submit(bridge.download_zip,client,str(source),lambda *args:None,
                                       bridge.Control(cancel),resume,overwrite=True)
                    deadline=time.monotonic()+5
                    while not started.exists() and time.monotonic()<deadline:time.sleep(0.02)
                    self.assertTrue(started.exists())
                    cancel.touch()
                    with self.assertRaises(bridge.Failure) as caught:result.result(timeout=1.5)
                self.assertEqual(caught.exception.code,'cancelled')
                self.assertEqual(target.read_text(),'existing destination')
                self.assertEqual(list(job.glob('.herdr-archive-*')),[])
                with self.assertRaises(ProcessLookupError):os.kill(int(started.read_text()),0)

    @unittest.skipIf(os.name == 'nt', 'POSIX remote finalization')
    def test_cancel_during_remote_verification_leaves_the_existing_destination(self):
        source=self.local/'replace.txt';source.write_text('new data')
        target=self.remote/source.name;target.write_text('existing data')
        started=self.root/'hash-started'
        finished=self.root/'hash-finished'
        marker=self.root/'cancel'
        cli=self.root/'hc'
        hook=f'''import hashlib, time
from pathlib import Path
original = hashlib.sha256
def slow_hash(*args, **kwargs):
    Path({str(started)!r}).touch()
    time.sleep(3)
    return original(*args, **kwargs)
hashlib.sha256 = slow_hash
try:
    exec(REMOTE_PROGRAM)
finally:
    Path({str(finished)!r}).touch()
'''
        cli.write_text(f'''#!/usr/bin/env python3
import json, subprocess, sys
from pathlib import Path
request=sys.stdin.buffer.read()
command=sys.argv[-4:]
if json.loads(request)['action'] in ('finish','verify-upload'):
    command[-1]='REMOTE_PROGRAM = '+repr(command[-1])+'\\n'+{hook!r}
    request_file=Path(__file__).with_suffix('.request')
    response_file=Path(__file__).with_suffix('.response')
    request_file.write_bytes(request)
    with request_file.open('rb') as inp, response_file.open('wb') as out:
        subprocess.run(command,stdin=inp,stdout=out,check=True)
    sys.stdout.buffer.write(response_file.read_bytes())
else:
    subprocess.run(command,input=request,check=True)
''')
        cli.chmod(0o700)
        client=bridge.RemoteClient('fixture',str(cli))
        with ThreadPoolExecutor(max_workers=1) as pool:
            result=pool.submit(bridge.upload,client,source,str(self.remote),overwrite=True,control=bridge.Control(marker))
            deadline=time.monotonic()+5
            while not started.exists() and time.monotonic()<deadline:time.sleep(0.02)
            self.assertTrue(started.exists(),'Upload verification did not start')
            marker.touch()
            try:
                with self.assertRaises(bridge.Failure) as caught:result.result(timeout=2)
            except TimeoutError:
                self.fail('Cancellation waited for remote verification')
        self.assertEqual(caught.exception.code,'cancelled')
        deadline=time.monotonic()+5
        while not finished.exists() and time.monotonic()<deadline:time.sleep(0.02)
        self.assertTrue(finished.exists(),'The independent host verification did not finish')
        self.assertEqual(target.read_text(),'existing data')
        self.assertEqual(list(self.remote.iterdir()),[target])

    @unittest.skipIf(os.name == 'nt', 'POSIX remote finalization')
    def test_split_upload_publishes_only_the_requested_verified_bytes(self):
        host=bridge.file_host
        target=self.remote/'target.bin';target.write_bytes(b'old')
        with patch.object(host.tempfile,'gettempdir',return_value=str(self.root)):
            client=bridge.RemoteClient(None,'unused')
            started=client.request('begin',path=str(target),overwrite=True)
            chunk=dict(path=started['part'],identity=started['identity'],offset=0,data=base64.b64encode(b'new').decode())
            client.request('write_at',**chunk)
            request=dict(path=str(target),part=started['part'],identity=started['identity'][:2],overwrite=True,
                         size=3,sha256=hashlib.sha256(b'new').hexdigest())
            with self.assertRaises(bridge.Failure):client.request('publish-upload',**request)
            with self.assertRaises(bridge.Failure):client.request('verify-upload',**{**request,'sha256':'0'*64})
            client.request('verify-upload',**request)
            client.request('write_at',**{**chunk,'data':base64.b64encode(b'bad').decode()})
            with self.assertRaises(bridge.Failure):client.request('publish-upload',**request)
            self.assertEqual(target.read_bytes(),b'old')
            client.request('write_at',**chunk)
            client.request('verify-upload',**request)
            Path(started['part']).write_bytes(b'bad')
            with self.assertRaises(bridge.Failure):client.request('publish-upload',**request)
            self.assertEqual(target.read_bytes(),b'old')
            client.request('write_at',**chunk)
            client.request('verify-upload',**request)
            self.assertEqual(client.request('publish-upload',**request)['sha256'],request['sha256'])
            self.assertEqual(target.read_bytes(),b'new')
            self.assertEqual(list(self.remote.iterdir()),[target])
            with closing(host.stage_registry()) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM upload_verifications').fetchone(),(0,))

    @unittest.skipIf(os.name == 'nt', 'POSIX remote finalization')
    def test_remote_upload_verifies_and_publishes_across_hosts(self):
        class EndOfSlice(bridge.Control):
            def fresh(self):return False

        source=self.local/'upload.bin';source.write_bytes(b'final contents')
        actions=self.root/'actions'
        cli=self.root/'hc'
        cli.write_text(f'''#!/usr/bin/env python3
import json, subprocess, sys
request=sys.stdin.buffer.read()
with open({str(actions)!r},'a') as calls:
    calls.write(json.loads(request)['action']+'\\n')
subprocess.run(sys.argv[-4:],input=request,check=True)
''')
        cli.chmod(0o700)
        client=bridge.RemoteClient('fixture',str(cli))
        first=bridge.upload(client,source,str(self.remote),control=EndOfSlice())
        self.assertTrue(first['partial'])
        self.assertFalse((self.remote/source.name).exists())
        result=bridge.upload(client,source,str(self.remote),resume=first['resume'])
        self.assertEqual(Path(result['path']).read_bytes(),b'final contents')
        self.assertEqual(actions.read_text().splitlines(),['begin','write_at','verify-upload','publish-upload'])

    def test_discard_removes_only_staging_files(self):
        source=self.local/'drop.bin';source.write_bytes(os.urandom(64*1024*4))
        with self.small_chunks():
            first=bridge.upload(self.client,str(source),str(self.remote),control=self.Stops(2))
        part=Path(first['resume']['part'])
        self.assertTrue(part.exists())
        keep=self.remote/'keep.txt';keep.write_bytes(b'keep')
        bridge.discard(self.client,{'kind':'copy','part':str(keep),'offset':0})
        self.assertTrue(keep.exists())
        unknown=self.remote/'.herdr-upload-unregistered.part';unknown.touch()
        bridge.discard(self.client,{'kind':'copy','part':str(unknown)})
        self.assertTrue(unknown.exists())
        bridge.discard(self.client,first['resume'])
        self.assertFalse(part.exists())

    def test_same_computer_copy_matches_the_transfer_rules(self):
        payload=os.urandom(bridge.CHUNK+99)
        source=self.local/"로컬 ' $().bin";source.write_bytes(payload)
        result=bridge.local_upload(str(source),str(self.remote))
        target=self.remote/source.name
        self.assertEqual((Path(result['path']),target.read_bytes()),(target,payload))
        self.assertEqual(result['sha256'],hashlib.sha256(payload).hexdigest())
        with self.assertRaises(bridge.Failure) as caught:bridge.local_upload(str(source),str(self.remote))
        self.assertEqual(caught.exception.code,'exists')
        with self.assertRaises(bridge.Failure) as caught:bridge.local_upload(str(self.local),str(self.remote))
        self.assertEqual(caught.exception.code,'folder')
        with self.assertRaises(bridge.Failure):bridge.local_upload(str(source),str(self.remote/'missing'))
        saved=bridge.local_download(str(target),str(self.downloads),filename='other.bin')
        self.assertEqual(Path(saved['path']).read_bytes(),payload)
        self.assertTrue(saved['zone_marked'])
        with self.assertRaises(bridge.Failure) as caught:bridge.local_download(str(target),str(self.downloads),filename='other.bin')
        self.assertEqual(caught.exception.code,'exists')
        with patch.object(bridge,'CHUNK',64*1024):
            first=bridge.local_download(str(target),str(self.downloads),filename='resumed.bin',control=self.Stops(5))
            self.assertTrue(first['partial'])
            done=bridge.local_download(str(target),str(self.downloads),filename='resumed.bin',resume=first['resume'])
        self.assertEqual(Path(done['path']).read_bytes(),payload)
        self.assertEqual(done['sha256'],hashlib.sha256(payload).hexdigest())
        self.assertFalse(list(self.remote.glob('*.part'))+list(self.downloads.glob('*.part')))

    def test_stale_staging_files_are_removed_and_fresh_ones_kept(self):
        fd,path=bridge.file_host.new_stage(self.remote,'.herdr-upload-');os.close(fd)
        old=Path(path);old.write_bytes(b'left behind')
        unrelated=self.remote/'.herdr-upload-old.part';unrelated.touch();os.utime(unrelated,(1,1))
        fresh=self.remote/'.herdr-upload-new.part';fresh.write_bytes(b'in progress')
        mine=self.remote/'notes.part';mine.write_bytes(b'user file');os.utime(mine,(1,1))
        source=self.local/'next.bin';source.write_bytes(b'next')
        # Advance the clock. Darwin can also backdate creation time when mtime is moved into the past.
        later=old.stat().st_mtime+bridge.file_host.STALE_STAGE_SECONDS+1
        with patch.object(bridge.file_host.time,'time',return_value=later):
            bridge.upload(bridge.RemoteClient(None,'unused'),str(source),str(self.remote))
        self.assertEqual(sorted(p.name for p in self.remote.iterdir()),['.herdr-upload-new.part','.herdr-upload-old.part','next.bin','notes.part'])
        cache=self.root/'cache';cache.mkdir()
        dead=cache/'page.png.0123.part';dead.write_bytes(b'x');os.utime(dead,(1,1))
        live=cache/'page.png.4567.part';live.write_bytes(b'x')
        bridge.prune_cache(cache,r'\d+\.png',10,cache/'none.png')
        self.assertEqual([p.name for p in cache.glob('*.part')],[live.name])

    @unittest.skipIf(os.name == 'nt', 'POSIX staging path and ownership checks')
    def test_transfer_reaps_stale_registered_files_in_another_folder(self):
        host=bridge.file_host
        with patch.object(host.tempfile,'gettempdir',return_value=str(self.root)):
            fd,path=host.new_stage(self.remote,'.herdr-upload-');os.close(fd)
            old=Path(path)
            foreign=self.remote/'.herdr-upload-unregistered.part'
            foreign.write_bytes(b'leave alone')
            fd,path=host.new_stage(self.remote,'.herdr-upload-');os.close(fd)
            replacement=Path(path)
            replaced=self.remote/'actual-user-file'
            replaced.write_bytes(b'keep this inode')
            os.replace(replaced,replacement)
            later=replacement.stat().st_mtime+host.STALE_STAGE_SECONDS+1
            with patch.object(host.time,'time',return_value=later):
                fd,current=host.new_stage(self.downloads,'.herdr-download-');os.close(fd)
            self.assertFalse(old.exists())
            self.assertTrue(Path(current).is_file())
            self.assertEqual(foreign.read_bytes(),b'leave alone')
            self.assertEqual(replacement.read_bytes(),b'keep this inode')
            with closing(host.stage_registry()) as db:
                self.assertEqual(db.execute('SELECT name FROM stages').fetchall(),[(Path(current).name,)])

    @unittest.skipIf(os.name == 'nt', 'POSIX staging locks')
    def test_staging_sweep_skips_open_transfer_and_advances_in_batches(self):
        host=bridge.file_host
        with patch.object(host.tempfile,'gettempdir',return_value=str(self.root)):
            active_fd,active=host.new_stage(self.remote,'.herdr-upload-')
            try:
                fd,first=host.new_stage(self.remote,'.herdr-download-');os.close(fd)
                fd,last=host.new_stage(self.downloads,'.herdr-upload-');os.close(fd)
                later=Path(last).stat().st_mtime+host.STALE_STAGE_SECONDS+1
                with patch.object(host.time,'time',return_value=later), patch.object(host,'STAGE_SWEEP_BATCH',1):
                    host.sweep_stale(self.local)
                    self.assertTrue(all(Path(path).exists() for path in (active,first,last)))
                    host.sweep_stale(self.local)
                    self.assertTrue(Path(active).exists())
                    self.assertFalse(Path(first).exists())
                    self.assertTrue(Path(last).exists())
                    host.sweep_stale(self.local)
                    self.assertFalse(Path(last).exists())
            finally:
                os.close(active_fd)
            with patch.object(host.time,'time',return_value=later):
                host.sweep_stale(self.local)
            self.assertFalse(Path(active).exists())

    def test_mac_acl_unsupported_target_accepts_only_absent_acl(self):
        host=bridge.file_host
        with patch.object(host.ctypes,'CDLL') as load:
            native=load.return_value
            native.acl_init.return_value=2
            def set_unsupported(*args):
                host.ctypes.set_errno(errno.ENOTSUP)
                return -1
            native.acl_set_fd_np.side_effect=set_unsupported
            def no_acl(*args):
                host.ctypes.set_errno(errno.EOPNOTSUPP)
                return None
            native.acl_get_fd_np.side_effect=no_acl
            host.copy_mac_acl(10,11)
            host.copy_mac_acl(None,11)
            native.acl_get_fd_np.side_effect=None
            native.acl_get_fd_np.return_value=3
            with self.assertRaises(OSError) as caught:
                host.copy_mac_acl(10,11)
            self.assertEqual(caught.exception.errno,errno.ENOTSUP)

    @unittest.skipUnless(os.name=='nt','Windows NTFS and image export')
    def test_zone_preserved_on_local_download_and_files_copy(self):
        source=self.local/'sample.pdf'
        source.write_bytes(b'local contents')
        marker=b'[ZoneTransfer]\r\nZoneId=3\r\n'
        Path(str(source)+':Zone.Identifier').write_bytes(marker)
        saved=bridge.local_download(str(source),str(self.downloads))
        self.assertTrue(saved['zone_marked'])
        copied=self.remote/source.name
        bridge.file_host.copy_file(source,copied)
        for path in [saved['path'],copied]:
            self.assertEqual(Path(str(path)+':Zone.Identifier').read_bytes(),marker)

    @unittest.skipUnless(sys.platform=='darwin','macOS quarantine metadata')
    def test_mac_transfer_marks_remote_content_and_preserves_local_quarantine(self):
        source=self.local/'CON 보고서?.txt';source.write_text('fixture')
        marker=b'0081;12345678;Fixture;'
        attr='com.apple.quarantine'
        subprocess.run(['/usr/bin/xattr','-w',attr,marker.decode(),str(source)],check=True)
        local=bridge.local_download(source,self.downloads)
        copy=self.remote/source.name
        bridge.file_host.copy_file(source,copy)
        for path in (local['path'],copy):
            got=subprocess.check_output(['/usr/bin/xattr','-p',attr,str(path)]).rstrip(b'\n')
            self.assertEqual(got,marker)
        self.client.on='isolated-host'
        remote=bridge.download(self.client,str(copy),self.downloads,filename='AUX?.txt')
        uploaded=bridge.upload(self.client,source,str(self.root))
        for result in (remote,uploaded):
            path=Path(result['path'])
            self.assertEqual(path.read_text(),'fixture')
            self.assertRegex(subprocess.check_output(['/usr/bin/xattr','-p',attr,str(path)]),
                             rb'^0081;[a-f0-9]+;Herdr;')
        self.assertTrue(remote['zone_marked'])

    @unittest.skipUnless(sys.platform=='darwin','macOS extended ACLs')
    def test_mac_overwrite_preserves_mode_and_acl_locally_and_through_host(self):
        source=self.local/'acl.txt';source.write_text('new')
        target=self.remote/source.name;target.write_text('old')
        target.chmod(0o640)
        subprocess.run(['/bin/chmod','+a','everyone allow read',str(target)],check=True)
        before=target.stat()
        acl=lambda:subprocess.check_output(['/bin/ls','-le',str(target)]).splitlines()[1:]
        original_acl=acl()
        for send in (lambda:bridge.local_upload(source,self.remote,overwrite=True),
                     lambda:bridge.upload(self.client,source,str(self.remote),overwrite=True)):
            send()
            current=target.stat()
            self.assertEqual((current.st_mode,current.st_uid,current.st_gid),
                             (before.st_mode,before.st_uid,before.st_gid))
            self.assertEqual(acl(),original_acl)
            self.assertEqual(target.read_text(),'new')

    @unittest.skipUnless(sys.platform=='darwin','macOS resource forks and Finder metadata')
    def test_mac_copy_and_local_transfers_preserve_forks_and_extended_attributes(self):
        source=self.local/'metadata.txt';source.write_bytes(b'file data')
        source.chmod(0o640)
        subprocess.run(['/bin/chmod','+a','everyone allow read',str(source)],check=True)
        attrs={
            'com.apple.ResourceFork': b'fixture resource fork\0',
            'com.apple.FinderInfo': b'TEXTttxt'+bytes(24),
            'com.apple.quarantine': b'0081;12345678;Fixture;',
            'org.herdr.fixture': b'additional metadata',
        }
        for key,value in attrs.items():
            subprocess.run(['/usr/bin/xattr','-wx',key,value.hex(),str(source)],check=True)

        copied=self.remote/source.name
        downloaded=self.downloads/source.name
        uploaded=self.root/source.name
        for path,copy in ((copied,lambda:bridge.file_host.copy_file(source,copied)),
                          (downloaded,lambda:bridge.local_download(source,self.downloads)),
                          (uploaded,lambda:bridge.local_upload(source,self.root))):
            with self.subTest(path=path):
                copy()
                self.assertEqual(path.read_bytes(),source.read_bytes())
                for key,value in attrs.items():
                    output=subprocess.check_output(['/usr/bin/xattr','-px',key,str(path)])
                    self.assertEqual(bytes.fromhex(output.decode()),value,key)
        self.assertEqual(copied.stat().st_mode,source.stat().st_mode)
        acl=lambda path:subprocess.check_output(['/bin/ls','-le',str(path)]).splitlines()[1:]
        self.assertEqual(acl(copied),acl(source))

    @unittest.skipUnless(sys.platform=='darwin','macOS exclusive publication')
    def test_mac_overwrite_does_not_clobber_a_file_created_after_metadata_check(self):
        source=self.local/'race.txt';source.write_text('download')
        target=self.downloads/source.name
        prepare=bridge.file_host.prepare_publish
        def race(fd, destination, overwrite):
            previous=prepare(fd,destination,overwrite)
            target.write_text('winner')
            return previous
        with patch.object(bridge.file_host,'prepare_publish',race):
            with self.assertRaises(bridge.Failure) as caught:
                bridge.local_download(source,self.downloads,overwrite=True)
        self.assertEqual(caught.exception.code,'exists')
        self.assertEqual(target.read_text(),'winner')
        self.assertEqual(list(self.downloads.iterdir()),[target])

    @unittest.skipUnless(sys.platform=='darwin','macOS destination metadata check')
    def test_mac_overwrite_leaves_an_existing_destination_that_changes_before_publication(self):
        source=self.local/'race.txt';source.write_text('download')
        target=self.downloads/source.name;target.write_text('existing file')
        prepare=bridge.file_host.prepare_publish
        def update(fd, destination, overwrite):
            previous=prepare(fd,destination,overwrite)
            target.write_text('updated separately')
            return previous
        with patch.object(bridge.file_host,'prepare_publish',update):
            with self.assertRaisesRegex(ValueError,'Destination changed'):
                bridge.local_download(source,self.downloads,overwrite=True)
        self.assertEqual(target.read_text(),'updated separately')
        self.assertEqual(list(self.downloads.iterdir()),[target])

    @unittest.skipUnless(sys.platform=='darwin','macOS native save picker')
    def test_mac_picker_uses_json_and_kills_only_its_process_on_cancel(self):
        name='장표 "안내"?.pdf'
        echo='function run(args) {let input=JSON.parse(args[0]); return JSON.stringify({directory:input.directory,name:input.name});}'
        with patch.object(bridge,'MAC_SAVE_PICKER',echo,create=True), patch.object(bridge,'downloads_folder',return_value=str(self.downloads)):
            self.assertEqual(bridge.choose_download_path(name),self.downloads/name)
        marker=self.root/'picker.cancel'
        class CancelDuringPicker(bridge.Control):
            checks=0
            def check(inner):
                inner.checks+=1
                if inner.checks==3:marker.touch()
                return super().check()
        sleeper='function run() {delay(60);}'
        with subprocess.Popen(['/bin/sleep','60']) as unrelated:
            try:
                with patch.object(bridge,'MAC_SAVE_PICKER',sleeper,create=True):
                    with self.assertRaises(bridge.Failure) as caught:
                        bridge.choose_download_path(name,control=CancelDuringPicker(marker))
                self.assertEqual(caught.exception.code,'cancelled')
                self.assertIsNone(unrelated.poll())
            finally:
                unrelated.terminate()

    @unittest.skipUnless(sys.platform=='darwin','macOS Launch Services dispatch')
    def test_mac_open_download_only_dispatches_marked_non_executable_documents(self):
        paths=[self.downloads/name for name in ('-note.txt','app.command','script.txt','unmarked.txt')]
        for path in paths:path.write_text('fixture')
        paths[2].chmod(0o755)
        with patch.object(subprocess,'run') as launch:
            for index,path in enumerate(paths):
                bridge.open_download({'path':str(path),'zone_marked':index!=3})
            launch.assert_called_once()
            self.assertEqual(launch.call_args.args[0],['/usr/bin/open','--',str(paths[0])])

    @unittest.skipUnless(sys.platform=='darwin','macOS filename conversion')
    def test_mac_download_displays_numbered_name_after_colon_collision(self):
        source=self.remote/'12:30.txt'
        source.write_text('new content')
        marker=self.root/'cancel'
        request=dict(source=str(source),directory=str(self.downloads))
        target=self.downloads/'12：30.txt'
        target.write_text('original')
        # Run the remote protocol locally so the broker gets the remote filename and quarantine.
        client=bridge.RemoteClient('fixture','unused')
        with patch.object(client,'request',side_effect=lambda action,**fields:self.client.request(
                action,**{key:value for key,value in fields.items() if not key.startswith('_')})):
            with self.assertRaises(bridge.Failure) as caught:
                bridge.download_file(client,request,lambda *args:None,bridge.Control(marker),None)
            self.assertEqual(caught.exception.code,'exists')
            result=bridge.download_file(client,{**request,'keep_both':True},lambda *args:None,
                                        bridge.Control(marker),caught.exception.resume)
        numbered=self.downloads/'12：30 (1).txt'
        with patch.object(bridge,'open_local_path') as launch:
            bridge.open_download(result)
            launch.assert_called_once_with(numbered)
        self.assertIn(numbered.name,result['message'])
        self.assertEqual(Path(result['path']),numbered)
        self.assertEqual(numbered.read_text(),'new content')
        self.assertEqual(target.read_text(),'original')

    @unittest.skipUnless(sys.platform=='darwin','macOS ZIP filename conversion')
    def test_mac_zip_reports_adjusted_names_and_keeps_the_directory_structure(self):
        source=self.remote/'daily:logs'
        nested=source/'server:1'
        nested.mkdir(parents=True)
        (nested/'12:30.txt').write_text('log entry')
        (nested/'other.txt').write_text('separate ordinary file')
        client=bridge.RemoteClient(None,'unused')
        with patch.object(bridge,'choose_download_path',side_effect=lambda name,**options:self.downloads/name):
            result=bridge.download_zip(client,str(source),lambda *args:None,bridge.Control())
        target=self.downloads/'daily：logs.zip'
        self.assertEqual(Path(result['path']),target)
        self.assertIn(target.name,result['message'])
        self.assertIn('3',result['message'])
        with zipfile.ZipFile(target) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.read('daily：logs/server：1/12：30.txt'),b'log entry')
            self.assertEqual(archive.read('daily：logs/server：1/other.txt'),b'separate ordinary file')

    @unittest.skipUnless(os.name=='nt','Windows PNG export')
    def test_annotation_image_export_contains_only_selected_pixels(self):
        cache=self.local/'data'/'personal-files'
        directory=cache/'html-play-frames'/'2'
        directory.mkdir(parents=True)
        def chunk(kind,data):
            return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data))
        header=struct.pack('>IIBBBBB',6,4,8,2,0,0,0)
        data=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',header)+chunk(b'IDAT',zlib.compress(bytes([0]+[127,24,50]*6)*4))+chunk(b'IEND',b'')
        source=directory/(hashlib.sha256(data).hexdigest()+'.png')
        source.write_bytes(data)
        fields=dict(image=str(source.relative_to(self.local)),pixels=[1,1,2,3])
        clip=Path(bridge.annotation_clip(self.local,cache,fields)['path'])
        self.assertEqual(clip.parent,cache/'annotation-clips')
        self.assertEqual(struct.unpack('>II',clip.read_bytes()[16:24]),(2,3))
        self.assertEqual(bridge.annotation_clip(self.local,cache,fields)['path'],str(clip))
        with self.assertRaises(ValueError):bridge.annotation_clip(self.local,cache,{**fields,'pixels':[6,4,10,10]})

    @unittest.skipUnless(sys.platform.startswith('linux'),'Linux POSIX ACLs')
    def test_overwrite_preserves_owner_and_named_access_acl(self):
        source=self.local/'acl.txt';source.write_text('new')
        target=self.remote/source.name;target.write_text('old')
        # Linux POSIX ACL xattr contains a version, then tag, perm and numeric ID triples.
        entries=[(1,6,0xffffffff),(2,4,65534),(4,0,0xffffffff),(16,4,0xffffffff),(32,0,0xffffffff)]
        acl=struct.pack('<I',2)+b''.join(struct.pack('<HHI',*e) for e in entries)
        try:os.setxattr(target,'system.posix_acl_access',acl)
        except OSError as e:self.skipTest(str(e))
        before=target.stat()
        bridge.local_upload(str(source),str(self.remote),overwrite=True)
        self.assertEqual(os.getxattr(target,'system.posix_acl_access'),acl)
        self.assertEqual((target.stat().st_uid,target.stat().st_gid),(before.st_uid,before.st_gid))
        self.assertEqual(target.read_text(),'new')

    def test_empty_note_header_does_not_trigger_another_digest(self):
        doc=self.local/'test.html'
        doc.write_bytes(b'abc')
        request=dict(source=str(doc),job='a'*32)
        path=Path(self.in_process(action='annotation-store',key='key',**request)['path'])
        path.write_text(json.dumps({'digest':'a'*64,'items':[]}))
        self.assertFalse(self.in_process(action='text',noteKey='key',**request)['hasAnnotations'])

    def test_touch_preserves_remote_preview_cache_key(self):
        src=self.local/'pdf'/('a'*64+'.pdf')
        src.parent.mkdir()
        src.write_bytes(b'%PDF')
        cache=self.local/'pages'
        observed=getattr(bridge,'render_version',lambda p,cache:bridge.file_revision(p))
        before=observed(src,cache)
        time.sleep(0.03)
        bridge.mark_used(src)
        self.assertEqual(before,observed(src,cache))
        self.assertEqual(observed(src,self.remote/'other'),bridge.file_revision(src))

    @unittest.skipIf(os.name=='nt','Requires unprivileged link creation')
    def test_owner_follows_selected_name_when_link_is_retargeted(self):
        doc=self.local/'current.pdf'
        identify=getattr(bridge.file_host,'document_owner',lambda p:str(p.resolve(strict=True)))
        names=[]
        for writer in ('first.pdf','next.pdf'):
            target=self.local/writer
            target.write_bytes(b'abc')
            doc.symlink_to(target)
            names.append(identify(doc))
            doc.unlink()
        self.assertEqual(names[0],names[1])

    def test_viewer_detects_overwrite_even_after_restoring_mtime(self):
        doc=self.local/'paper.html'
        doc.write_text('one')
        first=doc.stat()
        def read(action):
            return self.in_process(action=action,source=str(doc),job='c'*32)['revision']
        initial=read('text')
        self.assertEqual(initial,read('revision'))
        time.sleep(0.03)
        doc.write_text('two')
        os.utime(doc,ns=(first.st_atime_ns,first.st_mtime_ns))
        self.assertNotEqual(initial,read('revision'))
        self.assertEqual(read('revision'),read('text'))
        self.assertEqual(len(self.client.request('stat',path=str(doc))['revision']),4)

    def test_note_digest_compares_ctime_only_between_matching_stat_sources(self):
        # CPython on Windows can report creation time for paths and change time
        # for handles. A change between two observations of the handle still matters.
        from types import SimpleNamespace
        doc=self.local/'report.pdf'
        doc.write_bytes(b'abc')
        info=doc.stat()
        attrs={key:getattr(info,key) for key in ('st_mode','st_size','st_dev','st_ino','st_mtime_ns')}
        def handle(offset):
            return SimpleNamespace(**attrs,st_ctime_ns=info.st_ctime_ns+offset)
        with patch.object(os,'fstat',side_effect=[handle(100),handle(100)]):
            result=bridge.file_host.note_identity(doc,{})
            self.assertEqual(result['digest'],hashlib.sha256(b'abc').hexdigest())
        with patch.object(os,'fstat',side_effect=[handle(100),handle(200)]):
            with self.assertRaisesRegex(ValueError,'changed'):
                bridge.file_host.note_identity(doc,{})

    def test_document_notes_bind_to_bytes_and_check_revision_before_save(self):
        doc=self.local/'원본.pdf'
        data=b'abc' * 500000
        doc.write_bytes(data)
        fields=dict(action='annotation-store',job='a'*32,key='notes.pdf',source=str(doc))
        stamp=':'.join(self.in_process(action='revision',source=str(doc),job='a'*32)['revision'])
        first=self.in_process(**fields,revision=stamp)
        self.assertEqual(first.get('digest'),hashlib.sha256(data).hexdigest())
        self.assertEqual(first['revision'],stamp)
        with patch.object(bridge.file_host.hashlib,'sha256',wraps=hashlib.sha256) as hashes:
            check=self.in_process(**fields,revision=stamp,verifyOnly=True)
            self.assertNotIn('digest',check)
            self.assertFalse(any(not c.args for c in hashes.call_args_list))
        st=doc.stat()
        os.utime(doc,ns=(st.st_atime_ns,st.st_mtime_ns+3000000000))
        again=self.in_process(**fields)
        self.assertNotEqual(first['revision'],again['revision'])
        self.assertEqual(first['digest'],again['digest'])
        replacement=doc.with_suffix('.other')
        replacement.write_bytes(b'def' * 500000)
        replacement.replace(doc)
        with self.assertRaises(bridge.Failure):
            self.in_process(**fields,revision=again['revision'],verifyOnly=True)
        changed=self.in_process(**fields)
        self.assertNotEqual(first['digest'],changed['digest'])
        self.assertEqual(first['path'],changed['path'])

    def test_html_annotation_hint_and_full_source_on_remote_host(self):
        doc=self.remote/'test.html'
        data=b'<div>'+b'a'*800000+b'</div>'
        doc.write_bytes(data)
        base=dict(job='b'*32,source=str(doc))
        key='remote-document'
        view=self.in_process(**base,action='text',noteKey=key)
        self.assertIs(view.get('hasAnnotations'),False)
        path=Path(self.in_process(**base,action='annotation-store',key=key)['path'])
        path.write_text('[{"text":"test"}]')
        self.assertTrue(self.in_process(**base,action='text',noteKey=key)['hasAnnotations'])
        remote=LocalRemote()
        remote.on='test'
        with patch.object(bridge,'RemoteClient',return_value=remote), patch.object(remote,'request',wraps=remote.request) as request:
            preview=self.in_process(**base,action='text',on='test',noteKey=key)
            request.reset_mock()
            answer=self.in_process(**base,action='annotation-store',key=key,on='test',revision=':'.join(preview['revision']))
            self.assertEqual(answer['digest'],hashlib.sha256(data).hexdigest())
            self.assertNotIn('data',answer)
            self.assertNotIn('text',answer)
            self.assertEqual(request.call_count,1)
        self.assertEqual(doc.read_bytes(),data)

    def test_annotation_read_refuses_non_documents_and_unstable_data(self):
        base=dict(action='annotation-store',job='a'*32,key='doc')
        with self.assertRaises(bridge.Failure):
            self.in_process(**base,source=str(self.local))
        doc=self.local/'test.html'
        doc.write_bytes(b'abc')
        with patch.object(bridge,'PDF_CACHE_BYTES',2), self.assertRaises(bridge.Failure):
            self.in_process(**base,source=str(doc))
        expected=self.in_process(**base,source=str(doc))
        self.assertEqual(expected.get('digest'),'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')

    def test_change_poll_answers_without_the_full_helper(self):
        source=self.local/'poll.pdf';source.write_bytes(b'12345')
        argv=lambda **q:['bridge.py','--hc','unused','--home',str(self.root),'--request',json.dumps(q)]
        quick=json.loads(bridge.quick_revision(argv(action='revision',source=str(source),job='c'*32)))
        self.assertEqual(quick,self.in_process(action='revision',source=str(source),job='c'*32))
        self.assertEqual(quick,self.file_action('revision',source))
        self.assertEqual(quick['revision'][0],'5')
        for request in (dict(action='revision',source=str(source),job='c'*32,on='lab'),
                        dict(action='revision',source=str(source),job='../x'),
                        dict(action='revision',source=str(self.local/'missing.pdf'),job='c'*32),
                        dict(action='text',source=str(source),job='c'*32)):
            self.assertIsNone(bridge.quick_revision(argv(**request)))
        self.assertIsNone(bridge.quick_revision(['bridge.py','--request']))

    def in_process(self, **request):
        out=io.StringIO()
        argv=[bridge.__file__,'--hc','unused','--home',str(self.root),'--request',json.dumps(request)]
        with patch.object(sys,'argv',argv), redirect_stdout(out):
            bridge.main()
        return json.loads(out.getvalue())

    def test_open_folder_accepts_only_folders(self):
        with patch.object(bridge,'open_local_path') as launch:
            program=self.local/'tool.exe';program.write_bytes(b'MZ')
            with self.assertRaises(bridge.Failure) as caught:
                self.in_process(action='folder',directory=str(program),job='d'*32)
            self.assertEqual(caught.exception.code,'folder')
            launch.assert_not_called()
            self.assertTrue(self.in_process(action='folder',directory=str(self.local),job='d'*32)['ok'])
            launch.assert_called_once_with(str(self.local))

    def test_long_transfer_keeps_its_progress_between_runs(self):
        payload=os.urandom(64*1024*5)
        source=self.local/'sliced.bin';source.write_bytes(payload)
        os.utime(source,ns=(1732100000000000100,1732100000000000100))
        job='e'*32
        progress=self.root/'data'/'personal-files'/'jobs'/f'{job}.json'
        request=dict(action='upload',source=str(source),directory=str(self.remote),job=job)
        class Short(bridge.Control):
            def __init__(self,cancel_file,seconds):
                super().__init__(cancel_file);self.chunks=2
            def due(self):
                self.chunks-=1
                return self.chunks<0
        with patch.object(bridge,'CHUNK',64*1024), patch.object(bridge,'Control',Short):
            first=self.in_process(**request)
            self.assertTrue(first['partial'])
            self.assertEqual(json.loads(progress.read_text()),{'done':64*1024*2,'total':len(payload)})
            # A JavaScript view stores the token between helper runs. Its numbers use doubles.
            returned=json.loads(json.dumps(first['resume']),parse_int=lambda value:int(float(value)))
            second=self.in_process(**request,resume=returned)
            self.assertTrue(second['partial'])
            progress.with_suffix('.cancel').touch()
            with self.assertRaises(bridge.Failure) as caught:
                self.in_process(**request,resume=second['resume'])
            self.assertEqual(caught.exception.code,'cancelled')
            self.assertEqual(list(progress.parent.iterdir()),[],'A finished run removes its progress and cancel request')
            self.assertEqual(list(self.remote.iterdir()),[])
            first=self.in_process(**request)
            self.assertTrue(self.in_process(action='discard',job=job,resume=first['resume'])['ok'])
            self.assertEqual(list(self.remote.iterdir()),[])
            first=self.in_process(**request)
            done=first
            while done.get('partial'):done=self.in_process(**request,resume=done['resume'])
        self.assertEqual(Path(done['path']).read_bytes(),payload)
        self.assertFalse(progress.exists())
    def test_unsafe_windows_leaf_rejected(self):
        with patch.object(sys,'platform','win32'):
            for name in ['CON.pdf','..','a:b.pdf','x\\y.pdf','trailing.']:
                with self.assertRaises(bridge.Failure): bridge.safe_leaf(name)

if __name__ == '__main__': unittest.main()
