"""Serve only the selected document and its assets, and capture Chromium's layout."""
import base64
from contextlib import contextmanager, ExitStack, suppress
import errno
import hashlib
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import posixpath
import re
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import quote, unquote, urlsplit
import webbrowser

import file_host


# Explicit MIME types keep preview behavior independent of a PC's file associations.
ASSETS = {
    '.css': 'text/css', '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
    '.gif': 'image/gif', '.webp': 'image/webp', '.avif': 'image/avif', '.svg': 'image/svg+xml',
    '.ico': 'image/x-icon', '.bmp': 'image/bmp', '.woff': 'font/woff', '.woff2': 'font/woff2',
    '.otf': 'font/otf', '.ttf': 'font/ttf'
}
INTERACTIVE_ASSETS = {
    **ASSETS, '.js': 'text/javascript', '.mjs': 'text/javascript', '.json': 'application/json',
    '.html': 'text/html', '.htm': 'text/html', '.wasm': 'application/wasm',
    '.mp3': 'audio/mpeg', '.ogg': 'audio/ogg', '.mp4': 'video/mp4', '.webm': 'video/webm',
}
PREVIEW_POLICY = ("sandbox allow-same-origin; default-src 'none'; script-src 'none'; "
                  "style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; "
                  "base-uri 'self'; form-action 'none'; frame-ancestors 'none'")
PLAY_POLICY = ("sandbox allow-scripts allow-same-origin; default-src 'none'; "
               "script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
               "img-src 'self' data: blob:; font-src 'self' data:; media-src 'self' blob:; "
               "connect-src 'self'; worker-src 'none'; frame-src 'none'; "
               "base-uri 'self'; form-action 'none'; frame-ancestors 'none'")
MAX_REQUESTS = 128
MAX_BYTES = 32 * 1024**2
CAPTURE_SECONDS = 45
MAX_HEIGHT = 12000
MAX_PIXELS = 12_000_000
PLAY_SLOTS = 6
PLAY_SLOT_BYTES = 96 * 1024**2
PLAY_SLOT_FRAMES = 32
# RGBA for the largest permitted viewport, plus PNG compression and headers.
PLAY_FRAME_BYTES = MAX_PIXELS * 4 + 1024**2


def document_name(source):
    name = source.replace('\\', '/').rsplit('/', 1)[-1]
    if Path(name).suffix.lower() not in ('.html', '.htm'):
        raise ValueError('Select an HTML file.')
    return name


# Discover static asset references without interpreting document scripts. The host
# still opens each member under the selected directory with its normal checks.
CSS_URL = re.compile(r"""url\(\s*['"]?([^)'"]+)['"]?\s*\)|@import\s+['"]([^'"]+)['"]""", re.I)


class AssetReferences(HTMLParser):
    def __init__(self, member):
        super().__init__()
        self.parent = posixpath.dirname(member)
        self.members = {}
        self.in_style = False

    def add(self, value):
        if not value or len(value) > 2048 or len(self.members) >= MAX_REQUESTS:
            return
        try:
            url = urlsplit(value.strip())
            path = unquote(url.path, errors='strict')
        except ValueError:
            return
        if url.netloc or url.scheme or not path or path.startswith('/') or '\\' in path:
            return
        member = posixpath.normpath(posixpath.join(self.parent, path))
        if not member.startswith('../') and posixpath.splitext(member)[1].lower() in ASSETS:
            self.members[member] = None

    def css(self, text):
        for match in CSS_URL.finditer(text):
            self.add((match.group(1) or match.group(2)).strip())

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        self.in_style = tag == 'style'
        self.css(attrs.get('style') or '')
        if tag in ('img', 'source', 'input', 'video', 'image'):
            self.add(attrs.get('src') or attrs.get('poster') or attrs.get('href') or attrs.get('xlink:href'))
            for candidate in (attrs.get('srcset') or '').split(','):
                parts = candidate.split()
                if parts:
                    self.add(parts[0])
        if tag == 'link' and {'stylesheet','icon','preload'} & set((attrs.get('rel') or '').lower().split()):
            self.add(attrs.get('href'))

    def handle_data(self, data):
        if self.in_style:
            self.css(data)

    def handle_endtag(self, tag):
        if tag == 'style':
            self.in_style = False


def asset_references(member, body):
    suffix = posixpath.splitext(member)[1].lower()
    if suffix not in ('.css', '.svg', '.html', '.htm'):
        return {}
    if body.startswith((b'\xff\xfe', b'\xfe\xff')):
        text = body.decode('utf-16', errors='replace')
    else:
        charset = re.search(rb"""(?:charset\s*=\s*['"]?|@charset\s*['"])([\w.-]+)""", body[:1024], re.I)
        encoding = charset.group(1).decode('ascii') if charset else 'utf-8-sig'
        try:
            text = body.decode('cp949' if encoding.lower() == 'euc-kr' else encoding, errors='replace')
        except (LookupError, ValueError):
            text = body.decode('utf8', errors='replace')
    refs = AssetReferences(member)
    if suffix == '.css':
        refs.css(text)
    else:
        # HTMLParser may reject malformed marked sections. Leave the main page readable.
        with suppress(AssertionError, ValueError):
            refs.feed(text)
            refs.close()
    return refs.members


class DocumentResources:
    def __init__(self, client, source, interactive=False, browser_view=False):
        self.client = client
        self.source = source
        self.name = document_name(source)
        document = client.request('html-resource', path=source, document=True)
        self.document = base64.b64decode(document['data'], validate=True)
        self.revision = document['revision']
        self.interactive = interactive
        self.browser_view = browser_view
        self.prefix = '/' + secrets.token_urlsafe(24) + '/'
        self.lock = threading.Lock()
        self.remaining_bytes = MAX_BYTES
        self.served_document = threading.Event()
        self.remaining_requests = MAX_REQUESTS
        self.last_request = time.monotonic()
        self.references = asset_references(self.name, self.document) if client.on or browser_view else {}
        self.cache = {}
        self.cache_bytes = 0
        self.prefetched = set()

    def load(self, member):
        if member == self.name:
            return self.document
        if self.browser_view and member not in self.references:
            raise ValueError('This asset is not referenced by the document.')
        if self.client.on and member not in self.cache:
            budget = min(file_host.CHUNK, MAX_BYTES - self.cache_bytes)
            candidates = [member] + [m for m in self.references if m != member and m not in self.prefetched][:15]
            values = self.client.request('html-resources', path=self.source, members=candidates, budget=budget)
            self.prefetched.add(member)
            for name, data in values['resources'].items():
                if name not in candidates or name in self.cache:
                    continue
                body = base64.b64decode(data, validate=True)
                if len(body) > budget:
                    raise ValueError('Resource limit reached.')
                budget -= len(body)
                self.cache[name] = body
                self.cache_bytes += len(body)
                self.prefetched.add(name)
            if member not in self.cache:
                raise ValueError('Unavailable resource.')
        if member in self.cache:
            body = self.cache[member]
        else:
            value = self.client.request('html-resource', path=self.source, member=member)
            body = base64.b64decode(value['data'], validate=True)
        if self.client.on or self.browser_view:
            for name in asset_references(member, body):
                if len(self.references) < MAX_REQUESTS:
                    self.references[name] = None
        return body

    def resource(self, member):
        assets = INTERACTIVE_ASSETS if self.interactive else ASSETS
        mime = 'text/html' if member == self.name else assets.get(Path(member).suffix.lower())
        if not mime:
            raise ValueError('Unavailable resource.')
        with self.lock:
            if self.remaining_requests <= 0 or self.remaining_bytes <= 0:
                raise ValueError('Resource limit reached.')
            self.remaining_requests -= 1
            body = self.load(member)
            if len(body) > self.remaining_bytes:
                raise ValueError('Resource limit reached.')
            self.remaining_bytes -= len(body)
            self.last_request = time.monotonic()
        return mime, body


class ResourceServer(DocumentResources, ThreadingHTTPServer):
    """One random loopback URL for one document on one Herdr host."""
    daemon_threads = True

    def __init__(self, client, source, *, browser_view=False):
        DocumentResources.__init__(self, client, source, browser_view=browser_view)
        self.policy = PREVIEW_POLICY
        self.slots = threading.BoundedSemaphore(8)
        ThreadingHTTPServer.__init__(self, ('127.0.0.1', 0), ResourceHandler)
        self.authority = '127.0.0.1:' + str(self.server_port)
        self.url = 'http://' + self.authority + self.prefix + quote(self.name)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.close_request(request)
            return
        super().process_request(request, address)

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()


class PlayResources(DocumentResources):
    """Serve an isolated virtual origin through DevTools. No listening socket."""
    def __init__(self, client, source):
        super().__init__(client, source, True)
        self.base = 'http://herdr-preview.invalid' + self.prefix
        self.url = self.base + quote(self.name)

    def member(self, url):
        if not isinstance(url, str) or not url.startswith(self.base):
            raise ValueError('This address is outside the HTML preview.')
        return unquote(urlsplit(url).path[len(self.prefix):], errors='strict')

    def response(self, url, method):
        if method != 'GET':
            raise ValueError('The preview only reads document resources.')
        mime, body = self.resource(self.member(url))
        headers = {'Content-Type': mime, 'Content-Security-Policy': PLAY_POLICY,
                   'Referrer-Policy': 'no-referrer', 'Cache-Control': 'no-store',
                   'X-Content-Type-Options': 'nosniff', 'X-DNS-Prefetch-Control': 'off',
                   'Permissions-Policy': 'camera=(), microphone=(), geolocation=(), usb=(), display-capture=()'}
        return dict(responseCode=200, responseHeaders=[dict(name=k, value=v) for k,v in headers.items()],
                    body=base64.b64encode(body).decode('ascii'))


class ResourceHandler(BaseHTTPRequestHandler):
    timeout = 3

    def log_message(self, *args):
        pass

    def do_GET(self):
        site = self.server
        path = urlsplit(self.path).path
        if self.headers.get('Host') != site.authority or not path.startswith(site.prefix):
            self.send_error(404)
            return
        try:
            member = unquote(path[len(site.prefix):], errors='strict')
            mime, body = site.resource(member)
        except Exception:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', site.policy)
        self.end_headers()
        with suppress(OSError):
            self.wfile.write(body)
            if member == site.name:
                site.served_document.set()


@contextmanager
def document_server(client, source, *, browser_view=False):
    with ResourceServer(client, source, browser_view=browser_view) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def find_edge():
    for folder in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA'):
        if os.environ.get(folder):
            exe = Path(os.environ[folder]) / 'Microsoft/Edge/Application/msedge.exe'
            if exe.is_file():
                return exe
    raise RuntimeError('Microsoft Edge is required for the HTML preview. Open the document in your browser or select Source.')


def play_browsers():
    if sys.platform == 'darwin':
        for name, bundle in [('Chrome', 'Google Chrome'), ('Edge', 'Microsoft Edge')]:
            for folder in (Path('/Applications'), Path.home()/'Applications'):
                exe = folder / (bundle + '.app') / 'Contents/MacOS' / bundle
                if exe.is_file() and os.access(exe, os.X_OK):
                    yield name, exe
                    break
        return
    for name, relative in [('Chrome', 'Google/Chrome/Application/chrome.exe'),
                           ('Edge', 'Microsoft/Edge/Application/msedge.exe')]:
        for key in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA'):
            folder = os.environ.get(key)
            if folder and (Path(folder) / relative).is_file():
                yield name, Path(folder) / relative
                break


class EdgePipe:
    """Chromium DevTools Protocol over two inherited pipes."""
    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer
        self.pending = bytearray()
        self.current_id = 0
        self.session = None
        self.loaded = set()
        self.write_lock = threading.Lock()

    def receive(self):
        start = 0
        while True:
            end = self.pending.find(0, start)
            if end >= 0:
                frame = self.pending[:end]
                del self.pending[:end+1]
                message = json.loads(frame)
                if message.get('method') == 'Page.lifecycleEvent':
                    event = message['params']
                    if len(self.loaded) >= 512:
                        self.loaded.clear()
                    self.loaded.add((event['loaderId'], event['name']))
                return message
            start = len(self.pending)
            block = self.reader.read(65536)
            if not block:
                raise RuntimeError('The browser stopped before the HTML preview finished.')
            self.pending.extend(block)
            if len(self.pending) > 80 * 1024**2:
                raise RuntimeError('The rendered HTML image exceeds the preview limit.')

    def send(self, method, **params):
        with self.write_lock:
            self.current_id += 1
            message = dict(id=self.current_id, method=method, params=params)
            if self.session and not method.startswith('Browser.'):
                message['sessionId'] = self.session
            self.writer.write(json.dumps(message).encode() + b'\0')
            self.writer.flush()
            return self.current_id

    def call(self, method, **params):
        request_id = self.send(method, **params)
        while True:
            response = self.receive()
            if response.get('id') == request_id:
                if 'error' in response:
                    raise RuntimeError('The browser could not render this document (' + method + ').')
                return response['result']


class BrowserProcess:
    """Own a Chromium process tree from before its first thread runs."""
    def __init__(self, argv, startup, cleanup):
        import _winapi
        import ctypes
        from ctypes import wintypes
        from ctypes import c_size_t as size, c_longlong as longlong

        class BasicLimits(ctypes.Structure):
            _fields_ = [('process_time', longlong), ('job_time', longlong), ('flags', wintypes.DWORD),
                        ('min_ws', size), ('max_ws', size), ('processes', wintypes.DWORD),
                        ('affinity', size), ('priority', wintypes.DWORD), ('scheduling', wintypes.DWORD)]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [('basic', BasicLimits), ('io', ctypes.c_ulonglong * 6), ('memory', size * 4)]

        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
        kernel.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
        kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        kernel.ResumeThread.argtypes = (wintypes.HANDLE,)
        kernel.ResumeThread.restype = wintypes.DWORD
        job = kernel.CreateJobObjectW(None, None)
        if not job:
            raise ctypes.WinError(ctypes.get_last_error())
        cleanup.callback(_winapi.CloseHandle, job)
        limits = ExtendedLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())

        # CPython's Windows CreateProcess wrapper supports STARTUPINFO.handle_list.
        # Own the primary thread until the job is assigned, before Chromium can fork.
        flags = subprocess.CREATE_NO_WINDOW | 4  # CREATE_SUSPENDED
        self.handle, thread, self.pid, _ = _winapi.CreateProcess(
            argv[0], subprocess.list2cmdline(argv), None, None, True, flags, None, None, startup)
        cleanup.callback(_winapi.CloseHandle, self.handle)
        try:
            if not kernel.AssignProcessToJobObject(job, self.handle) or kernel.ResumeThread(thread) == 0xffffffff:
                raise ctypes.WinError(ctypes.get_last_error())
        except BaseException:
            _winapi.TerminateProcess(self.handle, 1)
            raise
        finally:
            _winapi.CloseHandle(thread)
        kernel.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
        self.kill = lambda: kernel.TerminateJobObject(job, 1)

    def poll(self):
        import _winapi
        return None if _winapi.WaitForSingleObject(self.handle, 0) == _winapi.WAIT_TIMEOUT else 0

    def wait(self, timeout):
        import _winapi
        if _winapi.WaitForSingleObject(self.handle, int(timeout * 1000)) == _winapi.WAIT_TIMEOUT:
            raise subprocess.TimeoutExpired('HTML preview browser', timeout)


class MacBrowserProcess:
    """Keep the browser group under a supervisor that can survive the worker."""
    def __init__(self, argv, child_fds, profile, cleanup):
        self.profile = profile
        self.supervisor = subprocess.Popen(
            [sys.executable, '-X', 'utf8', __file__, '--mac-browser', str(profile),
             *map(str, child_fds), *argv], pass_fds=child_fds, start_new_session=True,
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cleanup.callback(self.close)

    def kill(self):
        # EOF wakes the supervisor even if the worker itself was killed.
        self.supervisor.stdin.close()

    def poll(self):
        return self.supervisor.poll()

    def wait(self, timeout):
        self.supervisor.wait(timeout=timeout)

    def close(self):
        self.kill()
        try:
            result = self.supervisor.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.supervisor.kill()
            result = self.supervisor.wait(timeout=1)
        # The supervisor owns the profile until it has been reaped.
        if result != 0:
            remove_directory(self.profile)


def supervise_mac_browser(profile, read_fd, write_fd, argv):
    import fcntl
    import select
    import signal

    try:
        with ExitStack() as cleanup:
            # Chromium expects fd 3 for commands and fd 4 for replies. Duplicate
            # both first so neither mapping can clobber the other's source.
            actions = [(os.POSIX_SPAWN_OPEN, 0, os.devnull, os.O_RDONLY, 0)]
            for source, target in [(read_fd, 3), (write_fd, 4)]:
                cleanup.callback(os.close, source)
                duplicate = fcntl.fcntl(source, fcntl.F_DUPFD_CLOEXEC, 5)
                cleanup.callback(os.close, duplicate)
                os.set_inheritable(source, False)
                actions.append((os.POSIX_SPAWN_DUP2, duplicate, target))
            pid = os.posix_spawn(argv[0], argv, os.environ, file_actions=actions, setpgroup=0,
                                 setsigdef=(signal.SIGPIPE,))
        try:
            with ExitStack() as cleanup:
                queue = select.kqueue()
                cleanup.callback(queue.close)
                # Watch for owner EOF and browser exit without reaping the leader
                # early, so cleanup cannot signal a recycled process group ID.
                queue.control([
                    select.kevent(0, filter=select.KQ_FILTER_READ, flags=select.KQ_EV_ADD),
                    select.kevent(pid, filter=select.KQ_FILTER_PROC, flags=select.KQ_EV_ADD,
                                  fflags=select.KQ_NOTE_EXIT),
                ], 1)
        finally:
            try:
                os.killpg(pid, signal.SIGKILL)
            except OSError as exc:
                if exc.errno not in (errno.ESRCH, errno.EPERM):
                    raise
                # A sandbox can return EPERM for a group with no live members.
                # If only the group signal was denied, still stop the browser.
                with suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)
            finally:
                os.waitpid(pid, 0)
    finally:
        remove_directory(profile)


@contextmanager
def edge_session(exe=None):
    play = exe is not None
    mac = sys.platform == 'darwin'
    if exe is None:
        if mac:
            browser = next(play_browsers(), None)
            if browser is None:
                raise RuntimeError('Install Google Chrome or Microsoft Edge for HTML preview, or select Source.')
            _, exe = browser
        else:
            exe = find_edge()
    with ExitStack() as profile_cleanup, ExitStack() as cleanup:
        # Edge may briefly hold its profile open after Browser.close.
        profile = tempfile.mkdtemp(prefix='herdr-html-')
        profile_cleanup.callback(remove_directory, Path(profile))
        read_command, write_command = os.pipe()
        read_result, write_result = os.pipe()
        writer = cleanup.enter_context(os.fdopen(write_command, 'wb'))
        reader = cleanup.enter_context(os.fdopen(read_result, 'rb', buffering=0))
        with os.fdopen(read_command, 'rb') as child_in, os.fdopen(write_result, 'wb') as child_out:
            argv = [
                str(exe), '--headless', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
                '--disable-background-networking', '--disable-extensions', '--disable-sync', '--disable-component-update',
                '--disable-features=msEdgeFirstRunExperience', '--disable-quic',
                *(['--proxy-server=http://unreachable.invalid:9', '--proxy-bypass-list=<-loopback>',
                   '--host-resolver-rules=MAP * ~NOTFOUND', '--force-webrtc-ip-handling-policy=disable_non_proxied_udp']
                  if play else ['--proxy-server=http://127.0.0.1:9', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1']),
                '--hide-scrollbars', '--force-device-scale-factor=1',
                '--user-data-dir=' + profile, '--remote-debugging-pipe',
            ]
            child_fds = child_in.fileno(), child_out.fileno()
            if mac:
                process = MacBrowserProcess([*argv, 'about:blank'], child_fds, Path(profile), cleanup)
                profile_cleanup.pop_all()
            else:
                import msvcrt
                handles = [msvcrt.get_osfhandle(fd) for fd in child_fds]
                for handle in handles:
                    os.set_handle_inheritable(handle, True)
                start = subprocess.STARTUPINFO()
                start.lpAttributeList = {'handle_list': handles}
                process = BrowserProcess([*argv, '--remote-debugging-io-pipes=' + ','.join(map(str, handles)),
                                          'about:blank'], start, cleanup)
        timer = threading.Timer(2 * 3600 if play else CAPTURE_SECONDS, process.kill)
        timer.daemon = True
        timer.start()
        try:
            pipe = EdgePipe(reader, writer)
            pipe.process = process
            yield pipe
        finally:
            with suppress(OSError, ValueError):
                pipe.send('Browser.close')
            writer.close()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                if not mac:
                    process.kill()
                    process.wait(timeout=3)
            finally:
                timer.cancel()
                timer.join()


def render(client, source, width, height, directory):
    width = max(64, min(4096, int(width)))
    height = max(64, min(4096, int(height)))
    with document_server(client, source) as site, edge_session() as edge:
        tabs = edge.call('Target.getTargets')['targetInfos']
        tab = next(target for target in tabs if target['type'] == 'page')
        edge.session = edge.call('Target.attachToTarget', targetId=tab['targetId'], flatten=True)['sessionId']
        edge.call('Emulation.setScriptExecutionDisabled', value=True)
        edge.call('Emulation.setDeviceMetricsOverride', width=width, height=height, deviceScaleFactor=1, mobile=False)
        edge.call('Page.enable')
        edge.call('Page.setLifecycleEventsEnabled', enabled=True)
        navigation = edge.call('Page.navigate', url=site.url)
        if navigation.get('errorText') or not navigation.get('loaderId'):
            raise RuntimeError('The browser could not open the HTML preview: ' + navigation.get('errorText', 'navigation failed'))
        while (navigation['loaderId'], 'networkIdle') not in edge.loaded:
            edge.receive()
        if not site.served_document.is_set():
            raise RuntimeError('The browser could not load the HTML document.')
        layout = edge.call('Page.getLayoutMetrics')['cssContentSize']
        natural_height = max(height, math.ceil(layout['height']))
        pixels_high = min(natural_height, MAX_HEIGHT, MAX_PIXELS // width)
        capture = edge.call('Page.captureScreenshot', format='png', captureBeyondViewport=True,
                            clip=dict(x=0, y=0, width=width, height=pixels_high, scale=1))
        data = base64.b64decode(capture['data'], validate=True)
        revision = site.revision
    current = client.request('revision', path=source)['revision']
    if current != revision:
        raise ValueError('HTML changed while opening. Retry.')
    path = store_image(data, width, pixels_high, directory)
    return dict(image=path, width=width, height=pixels_high, truncated=natural_height > pixels_high,
                documentWidth=max(width, layout['width']), documentHeight=natural_height,
                revision=[str(v) for v in (revision if client.on else revision[:3])])


def reserve_frame_space(directory, path, size, previous):
    # One live worker owns each slot. Count orphaned partials against the same
    # limits and make room before opening a new partial, even on a full disk.
    entries = []
    for item in directory.iterdir():
        if (item.suffix == '.part' or re.fullmatch(r'[0-9a-f]{64}\.png', item.name)) and not item.is_symlink():
            info = item.stat()
            entries.append((max(info.st_atime_ns, info.st_mtime_ns), item, info.st_size))
    exists = any(item == path for _, item, _ in entries)
    count = len(entries) + (0 if exists else 1)
    total = sum(n for _, _, n in entries) + (0 if exists else size)
    for _, item, n in sorted(entries):
        if count <= PLAY_SLOT_FRAMES and total <= PLAY_SLOT_BYTES:
            return
        if item in (path, previous):
            continue
        try:
            item.unlink()
        except OSError:
            continue
        total -= n
        count -= 1
    if count > PLAY_SLOT_FRAMES or total > PLAY_SLOT_BYTES:
        raise RuntimeError('The HTML Play image cache is full. Stop Play and try again.')


def store_image(data, width, height, directory, *, play=False, previous=None):
    if len(data) < 24 or data[:8] != b'\x89PNG\r\n\x1a\n' or struct.unpack('>II', data[16:24]) != (width, height):
        raise RuntimeError('The browser returned an incomplete HTML image.')
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (hashlib.sha256(data).hexdigest() + '.png')
    if play:
        if len(data) > PLAY_FRAME_BYTES:
            raise RuntimeError('The HTML Play image exceeds the preview limit.')
        reserve_frame_space(directory, path, len(data), previous)
    if not path.exists():
        part = tempfile.NamedTemporaryFile(dir=directory, suffix='.part', delete=False)
        temporary = Path(part.name)
        try:
            with part:
                part.write(data)
            with suppress(FileExistsError):
                file_host.publish_new_file(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    return path


class PlayConnection:
    """Read the pipe continuously so scripts can load assets between user input events."""
    def __init__(self, pipe, site):
        self.pipe = pipe
        self.site = site
        self.condition = threading.Condition()
        self.expected = None
        self.answer = None
        self.error = None
        threading.Thread(target=self.read_loop, daemon=True).start()

    def read_loop(self):
        try:
            while True:
                event = self.pipe.receive()
                method = event.get('method')
                if method == 'Fetch.requestPaused':
                    params = event['params']
                    request = params['request']
                    try:
                        response = self.site.response(request['url'], request['method'])
                    except Exception:
                        self.pipe.send('Fetch.failRequest', requestId=params['requestId'], errorReason='BlockedByClient')
                    else:
                        self.pipe.send('Fetch.fulfillRequest', requestId=params['requestId'], **response)
                elif method == 'Page.javascriptDialogOpening':
                    self.pipe.send('Page.handleJavaScriptDialog', accept=False)
                with self.condition:
                    if self.expected is not None and event.get('id') == self.expected:
                        self.answer = event
                    self.condition.notify_all()
        except Exception:
            with self.condition:
                self.error = 'The preview browser stopped. Start Play again.'
                self.condition.notify_all()

    def wait(self, predicate):
        if not self.condition.wait_for(lambda: self.error or predicate(), timeout=CAPTURE_SECONDS):
            raise RuntimeError('The HTML preview timed out. Start Play again.')
        if self.error:
            raise RuntimeError(self.error)

    def call(self, method, **params):
        with self.condition:
            self.answer = None
            self.expected = self.pipe.send(method, **params)
            self.wait(lambda: self.answer is not None)
            self.expected = None
            if 'error' in self.answer:
                raise RuntimeError('The browser could not apply ' + method + '.')
            return self.answer['result']


KEYS = {
    'Enter': ('Enter', 13), 'Tab': ('Tab', 9), 'Escape': ('Escape', 27),
    'Backspace': ('Backspace', 8), 'Delete': ('Delete', 46), ' ': ('Space', 32),
    'ArrowLeft': ('ArrowLeft', 37), 'ArrowUp': ('ArrowUp', 38), 'ArrowRight': ('ArrowRight', 39),
    'ArrowDown': ('ArrowDown', 40), 'PageUp': ('PageUp', 33), 'PageDown': ('PageDown', 34),
    'Home': ('Home', 36), 'End': ('End', 35),
}


class PlayPage:
    def __init__(self, pipe, site, width, height, directory):
        self.site = site
        self.directory = directory
        self.last_image = None
        pipe.call('Browser.setDownloadBehavior', behavior='deny')
        tabs = pipe.call('Target.getTargets')['targetInfos']
        tab = next(target for target in tabs if target['type'] == 'page')
        pipe.session = pipe.call('Target.attachToTarget', targetId=tab['targetId'], flatten=True)['sessionId']
        self.connection = PlayConnection(pipe, site)
        self.call = self.connection.call
        self.resize(width, height)
        self.call('Page.enable')
        self.call('Page.setLifecycleEventsEnabled', enabled=True)
        self.call('Page.setInterceptFileChooserDialog', enabled=True)
        self.call('Fetch.enable', patterns=[dict(urlPattern='*')])
        nav = self.call('Page.navigate', url=site.url)
        if nav.get('errorText') or not nav.get('loaderId'):
            raise RuntimeError('The browser could not open this HTML document.')
        with self.connection.condition:
            self.connection.wait(lambda: (nav['loaderId'], 'load') in pipe.loaded)

    def resize(self, width, height):
        self.width = max(64, min(4096, int(width)))
        self.height = max(64, min(4096, MAX_PIXELS // self.width, int(height)))
        self.call('Emulation.setDeviceMetricsOverride', width=self.width, height=self.height,
                  deviceScaleFactor=1, mobile=False)

    def apply(self, request):
        op = request['op']
        if op == 'resize':
            self.resize(request['width'], request['height'])
        elif op in ('click', 'scroll'):
            x, y = float(request.get('x', self.width/2)), float(request.get('y', self.height/2))
            if not (0 <= x < self.width and 0 <= y < self.height):
                raise ValueError('Input coordinates are outside the HTML viewport.')
            if op == 'click':
                self.call('Input.dispatchMouseEvent', type='mouseMoved', x=x, y=y)
                for event in ('mousePressed', 'mouseReleased'):
                    self.call('Input.dispatchMouseEvent', type=event, button='left', clickCount=1, x=x, y=y)
            else:
                dx, dy = float(request.get('deltaX', 0)), float(request.get('deltaY', 0))
                if not (abs(dx) <= 100000 and abs(dy) <= 100000):
                    raise ValueError('The scroll distance is outside the preview range.')
                self.call('Input.dispatchMouseEvent', type='mouseWheel', x=x, y=y, deltaX=dx, deltaY=dy)
        elif op == 'text':
            text = request.get('text')
            if not isinstance(text, str) or len(text) > 2048:
                raise ValueError('Input text exceeds the preview limit.')
            self.call('Input.insertText', text=text)
        elif op == 'key':
            key = request.get('key')
            if key == 'Space':
                key = ' '
            if key not in KEYS:
                raise ValueError('This key is unavailable in the HTML preview.')
            code, vk = KEYS[key]
            fields = dict(key=key, code=code, windowsVirtualKeyCode=vk, modifiers=8 if request.get('shift') else 0)
            self.call('Input.dispatchKeyEvent', type='keyDown', **fields)
            if key in ('Enter', ' '):
                self.call('Input.dispatchKeyEvent', type='char', text='\r' if key == 'Enter' else key, **fields)
            self.call('Input.dispatchKeyEvent', type='keyUp', **fields)
        elif op not in ('start', 'frame'):
            raise ValueError('Unknown HTML preview operation.')
        # Input, especially wheel input, is applied asynchronously by the compositor.
        if op != 'frame':
            time.sleep(0.14)
        layout = self.call('Page.getLayoutMetrics')
        frame = self.call('Page.getFrameTree')['frameTree']['frame']
        page_path = self.site.member(frame['url'])
        fragment = frame.get('urlFragment') or urlsplit(frame['url']).fragment
        if fragment:
            page_path += '#' + fragment.lstrip('#')
        screenshot = self.call('Page.captureScreenshot', format='png', captureBeyondViewport=False)
        if len(screenshot['data']) > 4 * ((PLAY_FRAME_BYTES + 2) // 3):
            raise RuntimeError('The HTML Play image exceeds the preview limit.')
        path = store_image(base64.b64decode(screenshot['data'], validate=True), self.width, self.height,
                           self.directory, play=True, previous=self.last_image)
        self.last_image = path
        revision = self.site.revision if self.site.client.on else self.site.revision[:3]
        viewport = layout['cssVisualViewport']
        return dict(image=str(path), width=self.width, height=self.height, pagePath=page_path,
                    documentWidth=layout['cssContentSize']['width'], documentHeight=layout['cssContentSize']['height'],
                    scrollX=viewport['pageX'], scrollY=viewport['pageY'], revision=list(map(str,revision)))


LEASE_SECONDS = 8
BROWSER_IDLE = 45
BROWSER_LIFETIME = 15 * 60
SESSION_IDLE = 5 * 60
SESSION_OPS = frozenset({'start', 'frame', 'click', 'scroll', 'resize', 'text', 'key', 'close'})
SESSION_ID = re.compile(r'[0-9a-f]{32}')


def retry_ipc(operation, *, retryable_posix_errors=()):
    retryable_winerrors = (5, 32, 33)
    deadline = time.monotonic() + 0.6
    delay = 0.01
    max_delay = 0.1

    while True:
        try:
            return operation()
        except OSError as exc:
            windows_lock = getattr(exc, 'winerror', None) in retryable_winerrors
            posix_error = os.name == 'posix' and exc.errno in retryable_posix_errors
            if not (windows_lock or posix_error):
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise
            time.sleep(min(delay, remaining))
            delay = min(delay * 2, max_delay)


def publish_message(path, payload):
    partial = path.with_suffix(".tmp")
    partial.write_text(json.dumps(payload), encoding="utf8")
    try:
        retry_ipc(lambda: os.replace(partial, path))
    except BaseException:
        with suppress(OSError):
            retry_ipc(lambda: partial.unlink(missing_ok=True))
        raise


def remove_directory(folder):
    def on_error(_function, _path, exc_info):
        error = exc_info[1]
        if not isinstance(error, FileNotFoundError):
            raise error

    retry_ipc(lambda: shutil.rmtree(folder, onerror=on_error),
              retryable_posix_errors=(errno.ENOTEMPTY, errno.EBUSY))


@contextmanager
def watch_owner(folder, process):
    """Interrupt even a blocked CDP call when its view stops renewing ownership."""
    lease = folder/'lease'
    leased = lease.is_file()
    done = threading.Event()
    def watch():
        while not done.wait(0.4):
            try:
                if (folder/'stop').exists() or not folder.is_dir():
                    break
                if leased:
                    stamp = retry_ipc(lease.stat)
                    if stamp.st_size or time.time() - stamp.st_mtime > LEASE_SECONDS:
                        break
            except OSError:
                break
        else:
            return
        process.kill()
    thread = threading.Thread(target=watch, daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join()


def play_worker(folder, source, machine, hc, width, height):
    from bridge import RemoteClient
    def stopped():
        if (folder/'stop').exists() or not folder.is_dir():
            return True
        try:
            stamp = retry_ipc((folder/'lease').stat)
            return bool(stamp.st_size or time.time() - stamp.st_mtime > LEASE_SECONDS)
        except FileNotFoundError:
            return False
    try:
        site = PlayResources(RemoteClient(machine or None, hc), source)
        error = 'Install Google Chrome or Microsoft Edge to use Play.'
        with ExitStack() as owner:
            for browser, exe in play_browsers():
                if stopped():
                    return
                try:
                    with ExitStack() as attempt:
                        pipe = attempt.enter_context(edge_session(exe))
                        attempt.enter_context(watch_owner(folder, pipe.process))
                        # Limit startup even when the browser never replies to the first pipe command.
                        timer = threading.Timer(CAPTURE_SECONDS, pipe.process.kill)
                        timer.daemon = True
                        timer.start()
                        try:
                            frames = folder.parent.parent/'html-play-frames'/folder.name[0]
                            page = PlayPage(pipe, site, width, height, frames)
                        finally:
                            timer.cancel()
                            timer.join()
                        owner.enter_context(attempt.pop_all())
                    break
                except Exception as exc:
                    error = str(exc)
            else:
                raise RuntimeError(error)
            idle_deadline = time.monotonic() + SESSION_IDLE
            while time.monotonic() < idle_deadline and pipe.process.poll() is None and not stopped():
                requests = sorted(folder.glob('*.request'), key=lambda p: p.stat().st_mtime_ns)
                if not requests:
                    time.sleep(0.1)
                    continue
                for item in requests:
                    if stopped():
                        return
                    if not SESSION_ID.fullmatch(item.stem):
                        continue
                    try:
                        command = json.loads(retry_ipc(lambda: item.read_text(encoding='utf8')))
                        result = page.apply(command)
                        publish_message(item.with_suffix('.answer'), dict(result=dict(**result, browser=browser)))
                    except Exception as exc:
                        publish_message(item.with_suffix('.answer'), dict(error=str(exc)[:300]))
                    finally:
                        retry_ipc(lambda: item.unlink(missing_ok=True))
                    idle_deadline = time.monotonic() + SESSION_IDLE
    except Exception as exc:
        if folder.is_dir() and not stopped():
            publish_message(folder/'error.json', str(exc)[:300])
            for _ in range(100):
                if stopped():
                    break
                time.sleep(0.05)
    finally:
        remove_directory(folder)


def reserve_session(sessions, *, slots=PLAY_SLOTS, stale_age=3*3600):
    sessions.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Serialize slot allocation across the separate bridge processes. Closing the file
    # releases its native lock, including if a starting bridge is forcibly terminated.
    with (sessions/'.allocation').open('a+b') as lock:
        if os.name == 'nt':
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        active = 0
        available = set('0123456789abcdef'[:slots])
        for folder in sessions.iterdir():
            if not SESSION_ID.fullmatch(folder.name):
                continue
            try:
                stamp = folder.stat().st_mtime
            except FileNotFoundError:
                continue
            if stamp < time.time()-stale_age:
                remove_directory(folder)
            else:
                active += 1
                available.discard(folder.name[0])
        if active >= slots or not available:
            raise RuntimeError('The HTML preview session limit was reached. Close a preview and try again.')
        # The first digit assigns a reusable image directory, even after a crash.
        # The other 31 random hex digits identify this particular session.
        folder = sessions/(min(available) + secrets.token_hex(16)[1:])
        folder.mkdir(mode=0o700)
        return folder


def play(client, request, root):
    op = request.get('op')
    if op not in SESSION_OPS:
        raise ValueError('Unknown HTML preview operation.')
    sessions = root/'html-sessions'
    child = None
    if op == 'start':
        document_name(request['source'])
        folder = reserve_session(sessions)
        token = folder.name
        try:
            leased = request.get('leased') is True
            if leased:
                (folder/'lease').touch()
            child = subprocess.Popen([sys.executable, '-X', 'utf8', __file__, '--play', str(folder),
                                      request['source'], client.on or '', str(client.hc),
                                      str(int(request.get('width', 900))), str(int(request.get('height', 700)))],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            threading.Thread(target=child.wait, daemon=True).start()
            if leased:
                return dict(session=token, lease=str(folder/'lease'))
        except BaseException:
            remove_directory(folder)
            raise
    else:
        token = request.get('session')
        if not isinstance(token, str) or not SESSION_ID.fullmatch(token):
            raise ValueError('Invalid HTML preview session.')
        folder = sessions/token
    if op == 'close':
        try:
            retry_ipc((folder/'stop').touch)
            deadline = time.monotonic() + 7
            while folder.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            if folder.exists():
                raise RuntimeError('The HTML Play session did not close in time.')
        except FileNotFoundError:
            pass
        return {}
    if not folder.is_dir() or (folder/'stop').exists():
        raise RuntimeError('This HTML preview expired. Start Play again.')
    message = folder/(secrets.token_hex(16)+'.request')
    answer = message.with_suffix('.answer')
    try:
        command = {key: request[key] for key in ('op','width','height','x','y','deltaX','deltaY','text','key','shift')
                   if key in request}
        publish_message(message, command)
        deadline = time.monotonic() + (2 * CAPTURE_SECONDS + 30 if child or request.get('initial') else CAPTURE_SECONDS + 5)
        while time.monotonic() < deadline:
            if answer.is_file():
                response = json.loads(retry_ipc(lambda: answer.read_text(encoding='utf8')))
                if 'error' in response:
                    raise RuntimeError(response['error'])
                return dict(**response['result'], session=token)
            if (folder/'error.json').is_file():
                raise RuntimeError(json.loads(retry_ipc(lambda: (folder/'error.json').read_text(encoding='utf8'))))
            if not folder.is_dir() or child and child.poll() is not None:
                raise RuntimeError('The HTML preview stopped. Start Play again.')
            time.sleep(0.045)
        raise RuntimeError('The HTML preview timed out. Start Play again.')
    except BaseException:
        if child:
            with suppress(OSError):
                (folder/'stop').touch()
        raise
    finally:
        # The worker owns queued requests; only it may remove them after execution.
        retry_ipc(lambda: answer.unlink(missing_ok=True))


def download_marked(path):
    try:
        if sys.platform == 'darwin':
            return file_host.mac_quarantine(path) is not None
        if os.name == 'nt':
            with open(str(path)+':Zone.Identifier', 'rb'):
                return True
    except FileNotFoundError:
        return False
    except OSError:
        # If the provenance cannot be read, use the passive browser view.
        return True
    return False


def open_document(client, source, root):
    document_name(source)
    if not client.on:
        path = Path(source).resolve(strict=True)
        document_name(str(path))
        if not path.is_file():
            raise RuntimeError('Cannot open this HTML file in your default browser.')
        if not download_marked(path):
            if not webbrowser.open(path.as_uri()):
                raise RuntimeError('Cannot open this HTML file in your default browser.')
            return
        source = str(path)
    slot = reserve_session(root/'html-browser-sessions', slots=3, stale_age=BROWSER_LIFETIME+120)
    with tempfile.TemporaryDirectory(prefix='herdr-html-start-') as tmp:
        ready = Path(tmp)/'ready'
        child = None
        try:
            child = subprocess.Popen([sys.executable, '-X', 'utf8', __file__, str(ready), source,
                                      client.on or '', str(client.hc), str(slot)], stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            deadline = time.monotonic() + 30
            while not ready.is_file():
                if child.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError('Cannot start the HTML browser preview.')
                time.sleep(0.05)
            message = json.loads(retry_ipc(lambda: ready.read_text(encoding='utf8')))
            if message:
                raise RuntimeError(message)
        except BaseException:
            if child is not None and child.poll() is None:
                child.kill()
                child.wait()
            remove_directory(slot)
            raise


def serve_browser(ready, source, machine, hc, slot):
    from bridge import RemoteClient
    try:
        with document_server(RemoteClient(machine or None, hc), source, browser_view=True) as site:
            if not webbrowser.open(site.url):
                raise RuntimeError('Cannot open the default browser.')
            publish_message(ready, '')
            deadline = time.monotonic() + BROWSER_LIFETIME
            while time.monotonic() < min(deadline, site.last_request + BROWSER_IDLE):
                time.sleep(0.5)
    except Exception as error:
        if ready.parent.is_dir():
            publish_message(ready, str(error)[:300])
    finally:
        remove_directory(Path(slot))


if __name__ == '__main__':
    if sys.argv[1] == "--play":
        play_worker(Path(sys.argv[2]), *sys.argv[3:])
    elif sys.argv[1] == '--mac-browser' and sys.platform == 'darwin':
        supervise_mac_browser(Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), sys.argv[5:])
    else:
        serve_browser(Path(sys.argv[1]), *sys.argv[2:])
