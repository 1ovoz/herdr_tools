"""Serve only the selected document and its assets, and capture Edge's screen layout."""
import base64
from contextlib import contextmanager, ExitStack, suppress
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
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


class DocumentResources:
    def __init__(self, client, source, interactive):
        self.client = client
        self.source = source
        self.name = document_name(source)
        document = client.request('html-resource', path=source, member=self.name)
        self.document = base64.b64decode(document['data'], validate=True)
        self.revision = document['revision']
        self.interactive = interactive
        self.prefix = '/' + secrets.token_urlsafe(24) + '/'
        self.lock = threading.Lock()
        self.remaining_bytes = MAX_BYTES
        self.served_document = threading.Event()
        self.remaining_requests = MAX_REQUESTS

    def resource(self, member):
        assets = INTERACTIVE_ASSETS if self.interactive else ASSETS
        mime = 'text/html' if member == self.name else assets.get(Path(member).suffix.lower())
        if not mime:
            raise ValueError('Unavailable resource.')
        with self.lock:
            if self.remaining_requests <= 0 or self.remaining_bytes <= 0:
                raise ValueError('Resource limit reached.')
            self.remaining_requests -= 1
        if member == self.name:
            body = self.document
        else:
            value = self.client.request('html-resource', path=self.source, member=member)
            body = base64.b64decode(value['data'], validate=True)
        with self.lock:
            if len(body) > self.remaining_bytes:
                raise ValueError('Resource limit reached.')
            self.remaining_bytes -= len(body)
        return mime, body


class ResourceServer(DocumentResources, ThreadingHTTPServer):
    """One random loopback URL for one document on one Herdr host."""
    daemon_threads = True

    def __init__(self, client, source, interactive):
        DocumentResources.__init__(self, client, source, interactive)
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
        if not site.interactive:
            self.send_header('Content-Security-Policy', PREVIEW_POLICY)
        self.end_headers()
        with suppress(OSError):
            self.wfile.write(body)
            if member == site.name:
                site.served_document.set()


@contextmanager
def document_server(client, source, interactive):
    with ResourceServer(client, source, interactive) as server:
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
    for name, relative in [('Chrome', 'Google/Chrome/Application/chrome.exe'),
                           ('Edge', 'Microsoft/Edge/Application/msedge.exe')]:
        for key in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA'):
            folder = os.environ.get(key)
            if folder and (Path(folder) / relative).is_file():
                yield name, Path(folder) / relative
                break


class EdgePipe:
    """Chromium DevTools Protocol over two inherited handles. No debugging port."""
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
                raise RuntimeError('Edge stopped before the HTML preview finished.')
            self.pending.extend(block)
            if len(self.pending) > 80 * 1024**2:
                raise RuntimeError('The rendered HTML image exceeds the preview limit.')

    def send(self, method, **params):
        with self.write_lock:
            self.current_id += 1
            message = dict(id=self.current_id, method=method, params=params)
            if self.session:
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
                    raise RuntimeError('Edge could not render this document (' + method + ').')
                return response['result']


@contextmanager
def edge_session(exe=None):
    play = exe is not None
    exe = exe or find_edge()
    import msvcrt
    with ExitStack() as cleanup:
        # Edge may briefly hold its profile open after Browser.close.
        profile = tempfile.mkdtemp(prefix='herdr-html-')
        cleanup.callback(shutil.rmtree, profile, ignore_errors=True)
        read_command, write_command = os.pipe()
        read_result, write_result = os.pipe()
        writer = cleanup.enter_context(os.fdopen(write_command, 'wb'))
        reader = cleanup.enter_context(os.fdopen(read_result, 'rb', buffering=0))
        with os.fdopen(read_command, 'rb') as child_in, os.fdopen(write_result, 'wb') as child_out:
            handles = [msvcrt.get_osfhandle(f.fileno()) for f in (child_in, child_out)]
            for handle in handles:
                os.set_handle_inheritable(handle, True)
            start = subprocess.STARTUPINFO()
            start.lpAttributeList = {'handle_list': handles}
            process = subprocess.Popen([
                str(exe), '--headless', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
                '--disable-background-networking', '--disable-extensions', '--disable-sync', '--disable-component-update',
                '--disable-features=msEdgeFirstRunExperience', '--disable-quic',
                *(['--proxy-server=http://unreachable.invalid:9', '--proxy-bypass-list=<-loopback>',
                   '--host-resolver-rules=MAP * ~NOTFOUND', '--force-webrtc-ip-handling-policy=disable_non_proxied_udp']
                  if play else ['--proxy-server=http://127.0.0.1:9', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1']),
                '--hide-scrollbars', '--force-device-scale-factor=1',
                '--user-data-dir=' + profile, '--remote-debugging-pipe',
                '--remote-debugging-io-pipes=' + ','.join(map(str, handles)), 'about:blank',
            ], startupinfo=start, creationflags=subprocess.CREATE_NO_WINDOW,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        timer = threading.Timer(2 * 3600 if play else CAPTURE_SECONDS, process.kill)
        timer.daemon = True
        timer.start()
        try:
            pipe = EdgePipe(reader, writer)
            pipe.process = process
            yield pipe
        finally:
            writer.close()  # Closing the command pipe asks this isolated Edge process to exit.
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
            finally:
                timer.cancel()


def render(client, source, width, height, directory):
    width = max(64, min(4096, int(width)))
    height = max(64, min(4096, int(height)))
    with document_server(client, source, interactive=False) as site, edge_session() as edge:
        tabs = edge.call('Target.getTargets')['targetInfos']
        tab = next(target for target in tabs if target['type'] == 'page')
        edge.session = edge.call('Target.attachToTarget', targetId=tab['targetId'], flatten=True)['sessionId']
        edge.call('Emulation.setScriptExecutionDisabled', value=True)
        edge.call('Emulation.setDeviceMetricsOverride', width=width, height=height, deviceScaleFactor=1, mobile=False)
        edge.call('Page.enable')
        edge.call('Page.setLifecycleEventsEnabled', enabled=True)
        navigation = edge.call('Page.navigate', url=site.url)
        if navigation.get('errorText') or not navigation.get('loaderId'):
            raise RuntimeError('Edge could not open the HTML preview: ' + navigation.get('errorText', 'navigation failed'))
        while (navigation['loaderId'], 'networkIdle') not in edge.loaded:
            edge.receive()
        if not site.served_document.is_set():
            raise RuntimeError('Edge could not load the HTML document.')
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


SESSION_IDLE = 5 * 60
SESSION_OPS = frozenset({'start', 'frame', 'click', 'scroll', 'resize', 'text', 'key', 'close'})
SESSION_ID = re.compile(r'[0-9a-f]{32}')


def publish_message(path, payload):
    partial = path.with_suffix('.tmp')
    partial.write_text(json.dumps(payload), encoding='utf8')
    os.replace(partial, path)


def play_worker(folder, source, machine, hc, width, height):
    from bridge import RemoteClient
    def stopped():
        return (folder/'stop').exists() or not folder.exists()
    try:
        site = PlayResources(RemoteClient(machine or None, hc), source)
        error = 'Install Google Chrome or Microsoft Edge to use Play.'
        with ExitStack() as owner:
            for browser, exe in play_browsers():
                try:
                    with ExitStack() as attempt:
                        pipe = attempt.enter_context(edge_session(exe))
                        # Limit startup even when the browser never replies to the first pipe command.
                        timer = threading.Timer(CAPTURE_SECONDS, pipe.process.kill)
                        timer.daemon = True
                        timer.start()
                        try:
                            frames = folder.parent.parent/'html-play-frames'/folder.name[0]
                            page = PlayPage(pipe, site, width, height, frames)
                        finally:
                            timer.cancel()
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
                    time.sleep(0.045)
                    continue
                for item in requests:
                    if stopped():
                        return
                    if not SESSION_ID.fullmatch(item.stem):
                        continue
                    try:
                        command = json.loads(item.read_text(encoding='utf8'))
                        result = page.apply(command)
                        publish_message(item.with_suffix('.answer'), dict(result=dict(**result, browser=browser)))
                    except Exception as exc:
                        publish_message(item.with_suffix('.answer'), dict(error=str(exc)[:300]))
                    finally:
                        item.unlink(missing_ok=True)
                    idle_deadline = time.monotonic() + SESSION_IDLE
    except Exception as exc:
        if folder.is_dir():
            publish_message(folder/'error.json', str(exc)[:300])
            for _ in range(100):
                if stopped():
                    break
                time.sleep(0.05)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def reserve_session(sessions):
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
        available = set('0123456789abcdef'[:PLAY_SLOTS])
        for folder in sessions.iterdir():
            if not SESSION_ID.fullmatch(folder.name):
                continue
            try:
                stamp = folder.stat().st_mtime
            except FileNotFoundError:
                continue
            if stamp < time.time()-3*3600:
                # The browser hard lifetime is two hours. Only a dead worker can remain.
                shutil.rmtree(folder, ignore_errors=True)
            else:
                active += 1
                available.discard(folder.name[0])
        if active >= PLAY_SLOTS or not available:
            raise RuntimeError('Close another HTML Play tab and try again.')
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
            child = subprocess.Popen([sys.executable, '-X', 'utf8', __file__, '--play', str(folder),
                                      request['source'], client.on or '', str(client.hc),
                                      str(int(request.get('width', 900))), str(int(request.get('height', 700)))],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            threading.Thread(target=child.wait, daemon=True).start()
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
    else:
        token = request.get('session')
        if not isinstance(token, str) or not SESSION_ID.fullmatch(token):
            raise ValueError('Invalid HTML preview session.')
        folder = sessions/token
    if op == 'close':
        try:
            (folder/'stop').touch()
            deadline = time.monotonic() + 7
            while folder.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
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
        deadline = time.monotonic() + (2 * CAPTURE_SECONDS + 30 if child else CAPTURE_SECONDS + 5)
        while time.monotonic() < deadline:
            if answer.is_file():
                response = json.loads(answer.read_text(encoding='utf8'))
                if 'error' in response:
                    raise RuntimeError(response['error'])
                return dict(**response['result'], session=token)
            if (folder/'error.json').is_file():
                raise RuntimeError(json.loads((folder/'error.json').read_text(encoding='utf8')))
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
        answer.unlink(missing_ok=True)


def open_document(client, source):
    document_name(source)
    if not client.on:
        path = Path(source).resolve(strict=True)
        document_name(str(path))
        if not path.is_file() or not webbrowser.open(path.as_uri()):
            raise RuntimeError('Cannot open this HTML file in your default browser.')
        return
    # The short-lived bridge exits after acknowledging the click. Its child owns the
    # remote document's URL so relative assets and page interactions keep working.
    with tempfile.TemporaryDirectory(prefix='herdr-html-start-') as tmp:
        ready = Path(tmp) / 'ready'
        child = subprocess.Popen([sys.executable, '-X', 'utf8', __file__, str(ready), source, client.on, client.hc],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        deadline = time.monotonic() + 30
        while not ready.exists():
            if child.poll() is not None or time.monotonic() > deadline:
                child.kill()
                child.wait()
                raise RuntimeError('Cannot start the remote HTML document. Check the file host connection.')
            time.sleep(0.05)
        message = json.loads(ready.read_text(encoding='utf8'))
        if message:
            raise RuntimeError(message)


def serve_browser(ready, source, machine, hc):
    from bridge import RemoteClient
    def report(message):
        pending = ready.with_suffix('.tmp')
        pending.write_text(json.dumps(message), encoding='utf8')
        os.replace(pending, ready)
    try:
        with document_server(RemoteClient(machine, hc), source, interactive=True) as site:
            if not webbrowser.open(site.url):
                raise RuntimeError('Cannot open the default browser.')
            report('')
            time.sleep(15 * 60)
    except Exception as error:
        if ready.parent.is_dir():
            report(str(error)[:300])


if __name__ == '__main__':
    if sys.argv[1] == "--play":
        play_worker(Path(sys.argv[2]), *sys.argv[3:])
    else:
        serve_browser(Path(sys.argv[1]), *sys.argv[2:])
