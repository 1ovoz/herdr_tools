"""Darwin broker for the bundled, read-only PDFKit/ImageIO worker."""
from contextlib import contextmanager
import ctypes
from pathlib import Path
import subprocess
import threading
import time

from pdf_sandbox import unpack


def build_worker(output):
    """Build during development or packaging. The installed bridge only executes its packaged worker."""
    subprocess.run(['/usr/bin/xcrun', 'clang', '-arch', 'arm64', '-mmacosx-version-min=11.0', '-O2', '-fobjc-arc',
                    '-framework', 'Foundation', '-framework', 'PDFKit', '-framework', 'CoreGraphics',
                    '-framework', 'ImageIO', str(Path(__file__).with_suffix('.m')), '-o', str(output)],
                   check=True, timeout=60)


def worker_path():
    return Path(__file__).with_name('macos_decoder')


def sandbox_command(worker, source):
    # Open the input before launch. The decoder receives a descriptor and never needs
    # the document pathname, its parent directory, a cache path, or network access.
    profile = """(version 1)
(deny default)
(allow process-exec file-read* file-map-executable (literal (param "WORKER")))
; CoreFoundation treats the standalone executable's directory as its main bundle.
(allow file-read-metadata (literal (param "WORKER_DIR")))
(allow file-read-data file-read-metadata (literal (param "SOURCE")))
(allow file-read* file-map-executable (subpath "/System/Library") (subpath "/usr/lib"))
(allow file-read* (subpath "/usr/share") (subpath "/Library/Fonts")
                  (literal "/dev/null") (literal "/dev/urandom") (literal "/dev/random"))
(allow sysctl-read)
(allow mach-lookup (global-name "com.apple.fonts")
                   (global-name "com.apple.FontObjectsServer")
                   (global-name "com.apple.FontServer"))
"""
    # Recent systems require additional dyld startup rules. Older macOS releases
    # do not ship that profile and use the framework and library rules above.
    if Path('/System/Library/Sandbox/Profiles/dyld-support.sb').is_file():
        profile += '(import "dyld-support.sb")'
    path = worker.resolve(strict=True)
    return ['/usr/bin/sandbox-exec', '-D', 'WORKER='+str(path), '-D', 'WORKER_DIR='+str(path.parent),
            '-D', 'SOURCE='+str(Path(source).resolve(strict=True)), '-p', profile, str(path)]


def watch_worker(child, stopped, timeout, pid_info):
    # macOS does not implement RLIMIT_DATA for heap allocations. Query the
    # child's resident size from the broker, independent of the document parser.
    # proc_taskinfo starts with two uint64_t fields, virtual_size and resident_size.
    info = ctypes.create_string_buffer(96)
    deadline = time.monotonic() + timeout
    while not stopped.wait(0.2):
        size = pid_info(child.pid, 4, 0, info, len(info))  # PROC_PIDTASKINFO
        resident_bytes = int.from_bytes(info.raw[8:16], 'little')
        if size != len(info) or resident_bytes > 1024**3 or time.monotonic() >= deadline:
            child.kill()
            return


@contextmanager
def launch(worker, source, timeout=90, mode='pdf', rect=()):
    with open(source, 'rb') as document:
        command = sandbox_command(worker, source) + [str(document.fileno()), mode, *map(str, rect)]
        pid_info = ctypes.CDLL('/usr/lib/libproc.dylib').proc_pidinfo
        pid_info.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int)
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, cwd='/', env={'PATH':'/usr/bin:/bin'},
                              pass_fds=(document.fileno(),)) as child:
            stopped = threading.Event()
            guard = threading.Thread(target=watch_worker, args=(child, stopped, timeout, pid_info))
            guard.start()
            try:
                if child.stdout.read(4) != b'HDR1':
                    raise OSError('macOS could not start the sandboxed document decoder')
                yield child.stdin.raw, child.stdout
                child.stdin.close()
                if child.wait(timeout=5):
                    raise ValueError('The macOS decoder rejected the document')
            finally:
                stopped.set()
                guard.join()
                if child.poll() is None:
                    child.kill()
                child.wait()


def image_png(source, output, encode, rect=()):
    with launch(worker_path(), source, timeout=35, mode='crop' if rect else 'image', rect=rect) as (_, reply):
        width, height = unpack(reply, '<II')
        if rect:
            valid = (width, height) == tuple(rect[2:]) and 0 < width * height <= 12000000
        else:
            valid = 0 < width <= 2560 and 0 < height <= 2560
        if not valid:
            raise ValueError('Invalid native image dimensions')
        encode(reply, width, height, output)
