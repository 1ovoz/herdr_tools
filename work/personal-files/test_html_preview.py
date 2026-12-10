import base64
from contextlib import ExitStack, redirect_stdout
import errno
import http.client
import io
import json
import os
from pathlib import Path
import select
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
import zlib

import bridge
import file_host


CHROMIUM_PLATFORM = sys.platform in ('win32', 'darwin')


class HtmlPreviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.site = self.root / 'site'
        self.site.mkdir()
        self.source = self.site / '문서.html'
        self.source.write_text('<h1>문서</h1>', encoding='utf8')
        self.client = bridge.RemoteClient(None, 'unused')

    def call(self, action, **fields):
        request = dict(action=action, source=str(self.source), job='1'*32, **fields)
        output = io.StringIO()
        with patch.object(sys, 'argv', ['bridge', '--home', str(self.root), '--hc', 'unused',
                                        '--request', json.dumps(request)]), redirect_stdout(output):
            bridge.main()
        return json.loads(output.getvalue())

    def resource(self, member):
        return file_host.reply(dict(action='html-resource', path=str(self.source), member=member))

    def test_scoped_host_read_preserves_relative_stylesheets_and_revision(self):
        (self.site / 'assets').mkdir()
        css = self.site / 'assets' / '배경.css'
        css.write_bytes(b'body{color:green}')
        result = self.resource('assets/배경.css')
        self.assertTrue(result['ok'], result)
        self.assertEqual(base64.b64decode(result['data']), css.read_bytes())
        self.assertEqual(result['revision'], file_host.revision(css))

    @unittest.skipIf(os.name == 'nt', 'A POSIX filename can contain a literal backslash')
    def test_root_document_reads_exact_selected_filename(self):
        import html_preview as html
        selected = self.site / r'chapter\notes.html'
        selected.write_bytes(b'<p>selected</p>')
        (self.site / 'notes.html').write_bytes(b'<p>another file</p>')
        resources = html.DocumentResources(self.client, str(selected), browser_view=True)
        self.assertEqual(resources.document, selected.read_bytes())

    def test_root_document_rejects_excess_size(self):
        with self.source.open('wb') as out:
            out.truncate(4 * 1024**2 + 1)
        self.assertFalse(self.resource(self.source.name)['ok'])

    def test_scoped_host_rejects_traversal_device_names_and_symlinks(self):
        (self.root / 'outside.css').write_text('outside')
        for member in ('../outside.css', str(self.root / 'outside.css'), 'NUL.css', 'a\\b.css', 'a.css:stream'):
            with self.subTest(member=member):
                self.assertFalse(self.resource(member)['ok'])
        try:
            (self.site / 'escape.css').symlink_to(self.root / 'outside.css')
        except OSError:
            return
        self.assertFalse(self.resource('escape.css')['ok'])

    def test_html_source_reads_declared_korean_encoding(self):
        source = '<meta charset="euc-kr"><h1>한글</h1>'
        self.source.write_bytes(source.encode('cp949'))
        result = self.call('text')
        self.assertEqual(result['text'], source)

    def test_automatic_server_exposes_only_requested_preview_assets(self):
        import html_preview
        (self.site / 'style.css').write_bytes(b'p{color:green}')
        (self.site / 'notes.txt').write_bytes(b'private')
        with html_preview.document_server(self.client, str(self.source)) as site:
            url = urlsplit(site.url)
            conn = http.client.HTTPConnection(url.hostname, url.port, timeout=4)
            def get(path, **headers):
                conn.request('GET', path, headers=headers)
                response = conn.getresponse()
                return response.status, response.headers, response.read()
            status, headers, content = get(url.path)
            self.assertEqual(status, 200)
            self.assertEqual(content, self.source.read_bytes())
            self.assertIn("script-src 'none'", headers['Content-Security-Policy'])
            sibling = url.path.rsplit('/', 1)[0] + '/'
            self.assertEqual(get(sibling+'style.css')[2], b'p{color:green}')
            for path in (sibling+'notes.txt', '/style.css', sibling+'%2e%2e/outside.css'):
                self.assertGreaterEqual(get(path)[0], 400)
            self.assertGreaterEqual(get(url.path, Host='elsewhere.invalid')[0], 400)
            conn.close()

    def test_explicit_local_open_uses_the_selected_html_file(self):
        with patch('webbrowser.open', return_value=True) as launch:
            self.assertTrue(self.call('html-open')['ok'])
        self.assertEqual(launch.call_args.args, (self.source.resolve().as_uri(),))
        self.source = self.site / 'example.exe'
        self.source.write_bytes(b'')
        with patch('webbrowser.open', return_value=True) as launch:
            with self.assertRaises(ValueError):
                self.call('html-open')
            launch.assert_not_called()

    def test_local_open_checks_the_resolved_document_type(self):
        target = self.site / 'notes.txt'
        target.write_text('notes')
        self.source.unlink()
        try:
            self.source.symlink_to(target)
        except OSError:
            self.skipTest('Creating symlinks requires Windows Developer Mode or permission')
        with patch('webbrowser.open', return_value=True) as launch:
            with self.assertRaises(ValueError):
                self.call('html-open')
            launch.assert_not_called()

    @unittest.skipUnless(CHROMIUM_PLATFORM, 'Desktop download provenance')
    def test_browser_open_of_a_download_uses_the_passive_server(self):
        import html_preview as html
        self.assertTrue(bridge.mark_download(self.source))

        def ready(args, **_options):
            html.publish_message(Path(args[4]), '')
            return subprocess.CompletedProcess(args, 0)

        with patch('webbrowser.open', return_value=True) as launch, \
                patch.object(html.subprocess, 'Popen', side_effect=ready) as server:
            self.assertTrue(self.call('html-open')['ok'])
        launch.assert_not_called()
        self.assertEqual(server.call_args.args[0][5:7], [str(self.source.resolve()), ''])

    def test_remote_browser_only_reads_referenced_passive_assets_and_batches_them(self):
        import html_preview as html
        self.source.write_text('<link rel="stylesheet" href="style.css"><img src="logo.png">'
                               '<script src="reader.js"></script>', encoding='utf8')
        files = {'style.css': b'body{background:url(tile.png)}', 'logo.png': b'logo',
                 'tile.png': b'tile', 'sibling.png': b'other', 'reader.js': b'script'}
        for name, body in files.items():
            (self.site/name).write_bytes(body)
        calls = []
        class Remote:
            on = 'named-server'
            def request(remote, action, **fields):
                calls.append(action)
                return self.client.request(action, **fields)
        with html.ResourceServer(Remote(), str(self.source), browser_view=True) as site:
            self.assertIn("script-src 'none'", site.policy)
            self.assertEqual(site.resource('style.css')[1], files['style.css'])
            self.assertEqual(site.resource('logo.png')[1], files['logo.png'])
            self.assertEqual(site.resource('tile.png')[1], files['tile.png'])
            self.assertEqual(site.resource('style.css')[1], files['style.css'])
            self.assertEqual(calls.count('html-resource'), 1)
            self.assertLessEqual(calls.count('html-resources'), 2)
            for member in ('sibling.png', 'reader.js', 'other.html', 'config.json'):
                with self.assertRaises(ValueError):
                    site.resource(member)

    def test_remote_assets_omitted_by_batch_budget_can_be_prefetched_again(self):
        import html_preview as html
        names = ['hero.png', 'logo.png', 'badge.png']
        self.source.write_text(''.join(f'<img src="{name}">' for name in names), encoding='utf8')
        (self.site / names[0]).write_bytes(b'0' * file_host.CHUNK)
        (self.site / names[1]).write_bytes(b'logo')
        (self.site / names[2]).write_bytes(b'badge')
        batches = []

        class Remote:
            on = 'named-server'

            def request(remote, action, **fields):
                if action == 'html-resources':
                    batches.append(fields['members'])
                return self.client.request(action, **fields)

        resources = html.DocumentResources(Remote(), str(self.source))
        self.assertEqual(len(resources.resource('hero.png')[1]), file_host.CHUNK)
        self.assertEqual(resources.resource('logo.png')[1], b'logo')
        self.assertEqual(resources.resource('badge.png')[1], b'badge')
        self.assertEqual(batches, [names, ['logo.png', 'badge.png']])

    def test_external_browser_server_sends_csp_and_releases_idle_slot(self):
        import html_preview as html
        slot = html.reserve_session(self.root/'browser-sessions', slots=3)
        ready = self.root/'ready'
        opened = []
        with patch.object(bridge, 'RemoteClient', return_value=self.client), \
                patch.object(html.webbrowser, 'open', side_effect=lambda url: opened.append(url) or True), \
                patch.object(html, 'BROWSER_IDLE', .4):
            child = threading.Thread(target=html.serve_browser, args=(ready, str(self.source), 'remote', 'hc', slot))
            child.start()
            try:
                deadline = time.monotonic() + 2
                while not ready.is_file() and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertEqual(json.loads(ready.read_text()), '')
                url = urlsplit(opened[0])
                conn = http.client.HTTPConnection(url.hostname, url.port, timeout=2)
                conn.request('GET', url.path)
                response = conn.getresponse()
                self.assertIn("script-src 'none'", response.headers['Content-Security-Policy'])
                self.assertEqual(response.read(), self.source.read_bytes())
                conn.close()
            finally:
                child.join(3)
            self.assertFalse(child.is_alive())
            self.assertFalse(slot.exists())

    def test_ipc_retries_only_temporary_windows_locks(self):
        import html_preview as html
        locked = PermissionError('sharing violation')
        locked.winerror = 32
        from unittest.mock import Mock
        read = Mock(side_effect=[locked, 'ready'])
        self.assertEqual(html.retry_ipc(read), 'ready')
        self.assertEqual(read.call_count, 2)
        with self.assertRaises(FileNotFoundError):
            html.retry_ipc(Mock(side_effect=FileNotFoundError()))

    @unittest.skipIf(os.name == 'nt', 'POSIX directory removal')
    def test_profile_removal_retries_when_directory_contents_change(self):
        import html_preview as html
        profile = self.root / 'browser-profile'
        profile.mkdir()
        (profile / 'settings').touch()
        remove = html.shutil.rmtree
        attempts = iter([False, True])

        def changing_contents(folder, **options):
            if not next(attempts):
                raise OSError(errno.ENOTEMPTY, 'Directory not empty')
            remove(folder, **options)

        with patch.object(html.shutil, 'rmtree', side_effect=changing_contents):
            html.remove_directory(profile)
        self.assertFalse(profile.exists())

    @unittest.skipUnless(sys.platform == 'win32', 'Windows process tree ownership')
    def test_browser_job_reaps_a_descendant_after_its_parent_exits(self):
        import _winapi
        import html_preview as html
        ready = self.root/'child.pid'
        # The bootstrap exits before the job closes. A direct parent.kill() can
        # no longer reach its still-running child.
        script = ('import subprocess,sys,pathlib; '
                  'p=subprocess.Popen([sys.executable,"-c","import time;time.sleep(60)"]); '
                  'pathlib.Path(sys.argv[1]).write_text(str(p.pid))')
        with ExitStack() as native:
            with ExitStack() as job:
                process = html.BrowserProcess([sys.executable,'-c',script,str(ready)], subprocess.STARTUPINFO(), job)
                process.wait(5)
                child = _winapi.OpenProcess(0x100000, False, int(ready.read_text()))
                native.callback(_winapi.CloseHandle, child)
                self.assertEqual(_winapi.WaitForSingleObject(child, 0), _winapi.WAIT_TIMEOUT)
            self.assertEqual(_winapi.WaitForSingleObject(child, 3000), _winapi.WAIT_OBJECT_0)

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS process tree ownership')
    def test_macos_browser_uses_inherited_pipes_and_reaps_descendants(self):
        import html_preview as html
        script = (
            'import json,os,subprocess,sys; '
            'child=subprocess.Popen([sys.executable,"-c","import time;time.sleep(60)"], pass_fds=(4,)); '
            'request=json.loads(os.read(3, 4096).rstrip(b"\\x00")); '
            'os.write(4, json.dumps(dict(id=request["id"], result=dict(method=request["method"]))).encode()+b"\\x00")'
        )
        profile = self.root/'browser-profile'
        profile.mkdir()
        with ExitStack() as cleanup:
            pipe = self.start_macos_browser(html, script, profile, cleanup)
            pipe.send('Browser.getVersion')
            pipe.process.wait(5)
            self.assertEqual(pipe.receive()['result'], {'method': 'Browser.getVersion'})
            self.assertTrue(select.select([pipe.reader], [], [], 1)[0])
            self.assertEqual(pipe.reader.read(), b'')
            self.assertFalse(profile.exists())

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS supervisor shutdown')
    def test_macos_browser_cleanup_reaps_stalled_supervisor(self):
        import html_preview as html
        profile = self.root / 'browser-profile'
        profile.mkdir()
        with subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], stdin=subprocess.PIPE) as supervisor:
            try:
                with patch.object(html.subprocess, 'Popen', return_value=supervisor), ExitStack() as cleanup:
                    html.MacBrowserProcess([], (), profile, cleanup)
                self.assertIsNotNone(supervisor.returncode)
                self.assertFalse(profile.exists())
            finally:
                if supervisor.poll() is None:
                    supervisor.kill()

    def start_macos_browser(self, html, script, profile, cleanup):
        read_command, write_command = os.pipe()
        read_result, write_result = os.pipe()
        writer = cleanup.enter_context(os.fdopen(write_command, 'wb'))
        reader = cleanup.enter_context(os.fdopen(read_result, 'rb', buffering=0))
        with os.fdopen(read_command, 'rb') as child_in, os.fdopen(write_result, 'wb') as child_out:
            process = html.MacBrowserProcess([sys.executable, '-c', script],
                                             (child_in.fileno(), child_out.fileno()), profile, cleanup)
        pipe = html.EdgePipe(reader, writer)
        pipe.process = process
        return pipe

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS view lease and process tree ownership')
    def test_macos_browser_shutdown_on_closed_or_expired_lease(self):
        import html_preview as html
        for closed in (True, False):
            with self.subTest(explicit_close=closed), ExitStack() as cleanup:
                folder = self.root/'lease-folder'
                folder.mkdir(exist_ok=True)
                profile = self.root/'browser-profile'
                profile.mkdir()
                lease = folder/'lease'
                lease.write_bytes(b'')
                pipe = self.start_macos_browser(html, 'import os,time;os.write(4,b"ready");time.sleep(60)',
                                                profile, cleanup)
                self.assertTrue(select.select([pipe.reader], [], [], 2)[0])
                self.assertEqual(pipe.reader.read(5), b'ready')
                with html.watch_owner(folder, pipe.process):
                    if closed:
                        lease.write_bytes(b'closed')
                    else:
                        old = time.time() - html.LEASE_SECONDS - 1
                        os.utime(lease, (old, old))
                    pipe.process.wait(4)
                self.assertFalse(profile.exists())

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS process tree ownership')
    def test_macos_browser_supervisor_cleans_profile_after_worker_is_killed(self):
        profile = self.root/'browser-profile'
        profile.mkdir()
        script = '''
import os, sys, time
from contextlib import ExitStack
from pathlib import Path
from html_preview import MacBrowserProcess
command, unused = os.pipe()
ready, result = os.pipe()
browser = 'import os,time;os.write(4,b"ready");time.sleep(60)'
with ExitStack() as cleanup:
    MacBrowserProcess([sys.executable, '-c', browser], (command, result), Path(sys.argv[1]), cleanup)
    os.close(result)
    if os.read(ready, 5) == b'ready':
        print('ready', flush=True)
        time.sleep(60)
'''
        with subprocess.Popen([sys.executable, '-c', script, str(profile)],
                              cwd=Path(__file__).parent, stdout=subprocess.PIPE) as worker:
            try:
                self.assertTrue(select.select([worker.stdout], [], [], 5)[0])
                self.assertEqual(worker.stdout.readline(), b'ready\n')
            finally:
                worker.kill()
                worker.wait(timeout=5)
        limit = time.monotonic() + 5
        while profile.exists() and time.monotonic() < limit:
            time.sleep(.05)
        self.assertFalse(profile.exists())

    @unittest.skipUnless(CHROMIUM_PLATFORM, 'Chromium view lease on Windows or macOS')
    def test_play_releases_workers_on_view_close_and_owner_loss(self):
        import html_preview as html
        if not next(html.play_browsers(), None):
            self.skipTest('Chrome or Edge is not installed')
        for closed in (True, False):
            with self.subTest(explicit_close=closed):
                started = self.call('html-play', op='start', leased=True, width=200, height=100)
                lease = Path(started['lease'])
                session = started['session']
                try:
                    frame = self.call('html-play', op='frame', initial=True, session=session)
                    self.assertTrue(frame['ok'], frame)
                    self.assertTrue(lease.is_file())
                    lease.write_text('closed' if closed else '', encoding='ascii')
                    limit = time.monotonic() + (4 if closed else html.LEASE_SECONDS + 4)
                    while lease.parent.is_dir() and time.monotonic() < limit:
                        time.sleep(.05)
                    self.assertFalse(lease.parent.exists())
                finally:
                    self.call('html-play', op='close', session=session)

    @unittest.skipUnless(CHROMIUM_PLATFORM, 'Chromium preview on Windows or macOS')
    def test_edge_renders_relative_css_image_and_tall_content_with_scripts_off(self):
        import html_preview as html
        if sys.platform == 'darwin' and not next(html.play_browsers(), None):
            self.skipTest('Chrome or Edge is not installed')
        (self.site / 'assets').mkdir()
        (self.site / 'assets' / 'pattern.svg').write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"><rect width="4" height="4" fill="#a32d51"/></svg>')
        (self.site / 'assets' / 'style.css').write_text('html{background:url(pattern.svg)}body{height:1350px;margin:0}')
        self.source.write_text('<link rel="stylesheet" href="assets/style.css"><body>'
                               '<script>document.documentElement.style.background="black"</script>')
        result = self.call('html-preview', width=460, height=340)
        self.assertEqual(result['width'], 460)
        self.assertEqual(result['height'], 1350)
        self.assertFalse(result['truncated'])
        self.assertEqual(result['revision'], [str(v) for v in bridge.file_revision(self.source)])
        image = self.root.joinpath(result['image']).read_bytes()
        self.assertEqual(struct.unpack('>II', image[16:24]), (460, 1350))
        # The PNG predictors use zero-valued neighbours at the top-left pixel.
        chunks = []
        i = 8
        while i < len(image):
            n = int.from_bytes(image[i:i+4], 'big')
            if image[i+4:i+8] == b'IDAT':
                chunks.append(image[i+8:i+8+n])
            i += 12+n
        self.assertEqual(zlib.decompress(b''.join(chunks))[1:4], bytes.fromhex('a32d51'))

    def test_play_resource_interception_serves_gets_under_the_document_only(self):
        import html_preview
        page = html_preview.PlayResources(self.client, str(self.source))
        (self.site / 'menu.js').write_bytes(b'document.body.dataset.open = 1')
        for url, method in [(page.url.replace('herdr-preview.invalid', 'localhost'), 'GET'),
                            ('file:///C:/Windows/private.html', 'GET'), (page.url, 'POST'),
                            (page.base + '%2e%2e/secret.js', 'GET'), (page.base + 'notes.txt', 'GET')]:
            with self.subTest(url=url):
                with self.assertRaises((ValueError, bridge.Failure)):
                    page.response(url, method)
        response = page.response(page.url, 'GET')
        headers = {h['name']: h['value'] for h in response['responseHeaders']}
        self.assertIn('sandbox allow-scripts', headers['Content-Security-Policy'])
        self.assertIn("worker-src 'none'", headers['Content-Security-Policy'])
        self.assertEqual(base64.b64decode(page.response(page.base+'menu.js', 'GET')['body']),
                         (self.site / 'menu.js').read_bytes())

    def test_play_rejects_an_invalid_session_or_unknown_operation(self):
        for session, op in [('../escape', 'frame'), ('1'*32, 'navigate')]:
            with self.subTest(session=session, op=op):
                with self.assertRaises(ValueError):
                    self.call('html-play', op=op, session=session)

    def test_play_slots_are_exclusive_and_are_reused_after_close(self):
        import html_preview as html
        sessions = self.root / 'sessions'
        folders = [html.reserve_session(sessions) for _ in range(6)]
        self.assertEqual({folder.name[0] for folder in folders}, set('012345'))
        with self.assertRaises(RuntimeError):
            html.reserve_session(sessions)
        folders[2].rmdir()
        self.assertEqual(html.reserve_session(sessions).name[0], folders[2].name[0])

    def test_play_images_obey_byte_and_count_bounds_and_keep_each_views_latest(self):
        import html_preview as html
        def frame(color):
            def chunk(kind, body):
                return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind+body))
            header = struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0)
            return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) +
                    chunk(b'IDAT', zlib.compress(bytes([0, color, 0, 0]))) + chunk(b'IEND', b''))
        first, second = self.root/'frames'/'0', self.root/'frames'/'1'
        size = len(frame(0))
        other = html.store_image(frame(0), 1, 1, second, play=True)
        for budget, count in [(2*size, 8), (8*size, 2)]:
            with patch.object(html, 'PLAY_SLOT_BYTES', budget), patch.object(html, 'PLAY_SLOT_FRAMES', count):
                previous = None
                for color in range(1, 10):
                    current = html.store_image(frame(color), 1, 1, first, play=True, previous=previous)
                    self.assertTrue(current.is_file() and (previous is None or previous.is_file()))
                    self.assertTrue(other.is_file())
                    files = list(first.glob('*.png'))
                    self.assertLessEqual(len(files), count)
                    self.assertLessEqual(sum(p.stat().st_size for p in files), budget)
                    previous = current
                self.assertEqual(html.store_image(frame(9), 1, 1, first, play=True, previous=previous), previous)

    @unittest.skipUnless(CHROMIUM_PLATFORM, 'Chromium interactive capture on Windows or macOS')
    def test_play_click_and_scroll_keep_dom_state_until_closed(self):
        import html_preview as html
        if not next(html.play_browsers(), None):
            self.skipTest('Chrome or Edge is not installed')
        def cli(**fields):
            request = dict(action='html-play', source=str(self.source), job='1'*32, **fields)
            proc = subprocess.run([sys.executable, '-X', 'utf8', bridge.__file__, '--home', str(self.root),
                                  '--hc', 'unused', '--request', json.dumps(request)],
                                 check=True, capture_output=True, timeout=130)
            return json.loads(proc.stdout)
        self.source.write_text('<!doctype html><meta charset="utf-8">'
                               '<style>*{margin:0}body{height:900px;background:#fff}'
                               'button{height:50px;width:80px}nav{height:50px}</style>'
                               '<button onclick="menu.hidden=false">☰</button>'
                               '<nav id="menu" hidden onclick="document.body.style.height=\'1200px\'">menu</nav>',
                               encoding='utf8')
        start = cli(op='start', width=320, height=240)
        self.assertTrue(start['ok'], start)
        self.assertEqual((start['width'], start['height']), (320, 240))
        session = start['session']
        def op(name, **fields):
            return cli(session=session, op=name, **fields)
        try:
            self.assertEqual(start['pagePath'], self.source.name)
            menu = op('click', x=25, y=25)
            self.assertNotEqual(menu['image'], start['image'])
            result = op('click', x=25, y=68)
            self.assertEqual(result['documentHeight'], 1200)
            scrolled = op('scroll', x=100, y=200, deltaX=0, deltaY=260)
            self.assertGreater(scrolled['scrollY'], 0)
            self.assertEqual(op('frame')['scrollY'], scrolled['scrollY'])
            resized = op('resize', width=400, height=300)
            self.assertEqual((resized['width'], resized['height']), (400, 300))
            self.assertEqual(resized['documentHeight'], 1200)
        finally:
            self.assertTrue(op('close')['ok'])
        self.assertFalse(op('frame')['ok'])
        self.assertFalse((self.root/'data'/'personal-files'/'html-sessions'/session).exists())
