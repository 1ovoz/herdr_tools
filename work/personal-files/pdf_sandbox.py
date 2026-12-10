"""Launch the isolated platform PDF decoder. Only the broker writes the page cache."""
import ctypes as C
from ctypes import wintypes as W
from contextlib import contextmanager, ExitStack
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import threading
import uuid

MAX_EDGE = 4096
MAX_PAGES = 250000
MAX_CHARS = 50000


def runtime(vendor):
    """Publish a read/execute-only copy of the two worker files, atomically across helpers."""
    if sys.platform == 'darwin':
        from macos_decoder import worker_path
        return worker_path()
    dll = Path(vendor) / 'pypdfium2_raw' / 'pdfium.dll'
    source = Path(__file__).with_name('pdf_worker.cs')
    cache = Path(os.environ['LOCALAPPDATA']) / 'HerdrPdfRuntime'
    cache.mkdir(exist_ok=True)
    # Use the exact bytes that will be compiled and loaded, including during a concurrent upgrade.
    source_bytes, dll_bytes = source.read_bytes(), dll.read_bytes()
    digest = hashlib.sha256(b'Herdr PDF runtime 2\0'+source_bytes)
    digest.update(dll_bytes)
    version = digest.hexdigest()
    target = cache / version
    if not target.is_dir():
        root = Path(os.environ['SystemRoot'])
        # Inherit the private LOCALAPPDATA ACL, including the user's own SID when a prior
        # installer was elevated. Python's 0700 Windows temp dirs can be Administrators-only.
        work = cache/('stage-'+uuid.uuid4().hex)
        work.mkdir()
        try:
            copy = work/'worker.cs'
            copy.write_bytes(source_bytes)
            compiler = root / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
            subprocess.run([str(compiler), '/nologo', '/noconfig', '/r:System.dll', '/r:System.Core.dll', '/optimize+', '/platform:x64',
                            '/target:winexe', '/out:' + str(work/'worker.exe'), str(copy)],
                           cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=True,
                           timeout=35, creationflags=subprocess.CREATE_NO_WINDOW)
            copy.unlink()
            (work/'pdfium.dll').write_bytes(dll_bytes)
            # S-1-15-2-1 is ALL APPLICATION PACKAGES. Only these public program files
            # receive RX. The user PDF, its parent, and the cache directories receive no new ACE.
            subprocess.run([str(root/'System32/icacls.exe'), str(work), '/grant',
                            '*S-1-15-2-1:(OI)(CI)(RX)', '/T'], stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, check=True, timeout=15,
                           creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                work.rename(target)
            except FileExistsError:
                pass
        finally:
            if work.exists():
                shutil.rmtree(work)
    return target / 'worker.exe'


@contextmanager
def launch(executable, source, timeout=90):
    """Yield request/reply streams to a suspended-then-confined, one-process Windows job."""
    if sys.platform == 'darwin':
        import macos_decoder
        with macos_decoder.launch(executable, source, timeout) as streams:
            yield streams
        return
    import msvcrt
    k = C.WinDLL('kernel32', use_last_error=True)
    adv = C.WinDLL('advapi32', use_last_error=True)
    userenv = C.WinDLL('userenv', use_last_error=True)
    P, size = C.c_void_p, C.c_size_t

    class Startup(C.Structure):
        _fields_ = [('cb', W.DWORD), ('reserved', W.LPWSTR), ('desktop', W.LPWSTR), ('title', W.LPWSTR),
                    ('coords', W.DWORD*7), ('flags', W.DWORD), ('show', W.WORD), ('cbReserved2', W.WORD),
                    ('reserved2', P), ('stdin', P), ('stdout', P), ('stderr', P), ('attributes', P)]

    class Process(C.Structure):
        _fields_ = [('process', P), ('thread', P), ('pid', W.DWORD), ('tid', W.DWORD)]

    class Capabilities(C.Structure):
        _fields_ = [('sid', P), ('caps', P), ('count', W.DWORD), ('reserved', W.DWORD)]

    class BasicLimits(C.Structure):
        _fields_ = [('process_time', C.c_longlong), ('job_time', C.c_longlong), ('flags', W.DWORD),
                    ('min_ws', size), ('max_ws', size), ('max_processes', W.DWORD),
                    ('affinity', size), ('priority', W.DWORD), ('scheduling', W.DWORD)]

    class Limits(C.Structure):
        _fields_ = [('basic', BasicLimits), ('io', C.c_ulonglong*6), ('process_memory', size),
                    ('job_memory', size), ('peak_process', size), ('peak_job', size)]

    def fn(dll, name, result, *args):
        f = getattr(dll, name)
        f.restype = result
        f.argtypes = args
        return f

    def checked(result):
        if not result:
            raise C.WinError(C.get_last_error())
        return result

    close = fn(k, 'CloseHandle', W.BOOL, P)
    initialize = fn(k, 'InitializeProcThreadAttributeList', W.BOOL, P, W.DWORD, W.DWORD, C.POINTER(size))
    update = fn(k, 'UpdateProcThreadAttribute', W.BOOL, P, W.DWORD, size, P, size, P, P)
    create = fn(k, 'CreateProcessW', W.BOOL, W.LPCWSTR, W.LPWSTR, P, P, W.BOOL, W.DWORD, P,
                W.LPCWSTR, C.POINTER(Startup), C.POINTER(Process))
    stop = fn(k, 'TerminateJobObject', W.BOOL, P, W.UINT)
    wait = fn(k, 'WaitForSingleObject', W.DWORD, P, W.DWORD)
    with ExitStack() as stack:
        sid = P()
        profile = 'Herdr.Pdf.' + uuid.uuid4().hex
        hr = fn(userenv, 'CreateAppContainerProfile', C.c_long, W.LPCWSTR, W.LPCWSTR, W.LPCWSTR,
                P, W.DWORD, C.POINTER(P))(profile, profile, 'Herdr PDF preview', None, 0, C.byref(sid))
        if hr:
            raise OSError('Cannot create PDF AppContainer', hr)
        stack.callback(fn(userenv, 'DeleteAppContainerProfile', C.c_long, W.LPCWSTR), profile)
        stack.callback(fn(adv, 'FreeSid', P, P), sid)

        document = stack.enter_context(open(source, 'rb'))
        command_read, command_write = os.pipe()
        reply_read, reply_write = os.pipe()
        requests = stack.enter_context(os.fdopen(command_write, 'wb', buffering=0))
        replies = stack.enter_context(os.fdopen(reply_read, 'rb'))
        with ExitStack() as inherited:
            inherited.callback(os.close, command_read)
            inherited.callback(os.close, reply_write)
            document_handle, input_handle, output_handle = handles = [
                msvcrt.get_osfhandle(fd) for fd in (document.fileno(), command_read, reply_write)]
            for h in handles:
                os.set_handle_inheritable(h, True)
            inherited.callback(os.set_handle_inheritable, document_handle, False)
            job = checked(fn(k, 'CreateJobObjectW', P, P, W.LPCWSTR)(None, None))
            stack.callback(close, job)
            limit = Limits()
            limit.basic.flags = 0x2000 | 0x100 | 8  # KILL_ON_JOB_CLOSE, PROCESS_MEMORY, ACTIVE_PROCESS
            limit.basic.max_processes = 1
            limit.process_memory = 1024**3
            checked(fn(k, 'SetInformationJobObject', W.BOOL, P, C.c_int, P, W.DWORD)(
                job, 9, C.byref(limit), C.sizeof(limit)))
            # Windows joins the job during creation, even if the broker exits before ResumeThread.
            # Keep each value alive while Windows holds the attribute-list pointers.
            attributes = (
                (0x20009, Capabilities(sid, None, 0, 0)),  # SECURITY_CAPABILITIES
                (0x2000D, (P*1)(job)),                    # JOB_LIST
                (0x2000E, W.DWORD(1)),                    # CHILD_PROCESS_RESTRICTED
                (0x20002, (P*len(handles))(*handles)),    # HANDLE_LIST
            )
            size_needed = size()
            initialize(None, len(attributes), 0, C.byref(size_needed))
            attrs = C.create_string_buffer(size_needed.value)
            checked(initialize(attrs, len(attributes), 0, C.byref(size_needed)))
            inherited.callback(fn(k, 'DeleteProcThreadAttributeList', None, P), attrs)
            for key, val in attributes:
                checked(update(attrs, 0, key, C.byref(val), C.sizeof(val), None, None))
            si = Startup()
            si.desktop = "winsta0\\default"
            si.cb, si.flags = C.sizeof(si), 0x100  # STARTF_USESTDHANDLES
            si.stdin, si.stdout, si.stderr, si.attributes = input_handle, output_handle, output_handle, C.addressof(attrs)
            pi = Process()
            cmd = C.create_unicode_buffer(subprocess.list2cmdline([str(executable), str(document_handle)]))
            env_names = ('APPDATA','LOCALAPPDATA','SystemRoot','TEMP','TMP','USERPROFILE','WINDIR')
            env = C.create_unicode_buffer('\0'.join(key+'='+os.environ[key] for key in env_names)+'\0')
            checked(create(str(executable), cmd, None, None, True,
                           0x80000 | 0x8 | 0x400 | 4, env, str(executable.parent), C.byref(si), C.byref(pi)))
            stack.callback(close, pi.process)
            inherited.callback(close, pi.thread)
            try:
                token = P()
                checked(fn(adv, 'OpenProcessToken', W.BOOL, P, W.DWORD, C.POINTER(P))(pi.process, 8, C.byref(token)))
                inherited.callback(close, token)
                info = fn(adv, 'GetTokenInformation', W.BOOL, P, C.c_int, P, W.DWORD, C.POINTER(W.DWORD))
                for kind, expected in ((29, 1), (30, 0)):  # TokenIsAppContainer, TokenCapabilities.GroupCount
                    buf = C.create_string_buffer(256)
                    used = W.DWORD()
                    checked(info(token, kind, buf, len(buf), C.byref(used)))
                    if W.DWORD.from_buffer(buf).value != expected:
                        raise OSError('Unexpected Windows PDF sandbox token')
                # TokenAppContainerSid must be this request's fresh package identity.
                checked(info(token, 31, buf, len(buf), C.byref(used)))
                if not fn(adv, 'EqualSid', W.BOOL, P, P)(sid, P.from_buffer(buf)):
                    raise OSError('Unexpected Windows PDF sandbox identity')
                if fn(k, 'ResumeThread', W.DWORD, P)(pi.thread) == 0xffffffff:
                    raise C.WinError(C.get_last_error())
            except BaseException:
                fn(k, 'TerminateProcess', W.BOOL, P, W.UINT)(pi.process, 1)
                raise
        timer = threading.Timer(timeout, stop, (job, 1))
        timer.start()
        try:
            yield requests, replies
            requests.close()
            if wait(pi.process, 5000) != 0:
                raise OSError('PDF decoder did not exit')
            code = W.DWORD()
            checked(fn(k, 'GetExitCodeProcess', W.BOOL, P, C.POINTER(W.DWORD))(pi.process, C.byref(code)))
            if code.value:
                raise OSError('PDF decoder exited unsuccessfully (0x%08x)' % code.value)
        finally:
            timer.cancel()
            timer.join()
            stop(job, 1)
            wait(pi.process, 5000)


def read_bytes(stream, count):
    result = stream.read(count)
    if len(result) != count:
        raise ValueError('Incomplete PDF decoder reply')
    return result


def unpack(stream, fmt):
    return struct.unpack(fmt, read_bytes(stream, struct.calcsize(fmt)))


def page_size(pair):
    import math
    if not all(math.isfinite(v) and v > 0 for v in pair):
        raise ValueError('Invalid PDF page size')
    return pair


def characters(stream):
    count, = unpack(stream, '<i')
    if not 0 <= count <= MAX_CHARS:
        raise ValueError('Invalid PDF character count')
    result = []
    for code, x0, y0, x1, y1 in struct.iter_unpack('<I4i', read_bytes(stream, count*20)):
        text = chr(code) if 0 < code <= 0x10ffff and not 0xd800 <= code <= 0xdfff else ''
        if x0 == y0 == x1 == y1 == -1:
            box = None
        elif 0 <= x0 <= x1 <= 100000 and 0 <= y0 <= y1 <= 100000:
            box = [n/100000 for n in (x0, y0, x1, y1)]
        else:
            raise ValueError('Invalid PDF text coordinates')
        result.append({'t': text, 'r': box})
    return result
