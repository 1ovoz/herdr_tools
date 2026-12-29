import base64,ctypes,errno,hashlib,json,os,re,shutil,sys,tempfile,stat,time
import zipfile
import zlib
import unicodedata
import uuid
from contextlib import ExitStack, closing, contextmanager, suppress
from contextvars import ContextVar
from pathlib import Path
# Windows also reserves device names with extensions, spaces, and superscript digits.
WINDOWS_INVALID_LEAF = (
    r'(?i)^$|[\x00-\x1f<>:"/\\|?*]|[ .]$|'
    r'^(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]) *(?:\.|$)'
)

# One call carries one chunk. herdr-core accepts at most 8 MB piped in or out, base64 included.
CHUNK = 4 * 1024 * 1024
STALE_STAGE_SECONDS = 24 * 3600
STAGE_SWEEP_BATCH = 16
UNSUPPORTED_STAGE_LOCK = (errno.ENOTSUP,errno.EOPNOTSUPP,errno.ENOSYS)
# ZipFile keeps an in-memory central directory. Bound both the member count and long path names.
ARCHIVE_SLICE_BYTES = 32 * 1024**2
ARCHIVE_SLICE_SECONDS = 1.5
ARCHIVE_MAX_ENTRIES = 100_000
ARCHIVE_MAX_NAME_BYTES = 16 * 1024**2
ARCHIVE_MAX_SOURCE_BYTES = 4 * 1024**3
ARCHIVE_MAX_OUTPUT_BYTES = 4 * 1024**3
ARCHIVE_FREE_RESERVE = 256 * 1024**2
ARCHIVE_DATABASE_RESERVE = 64 * 1024**2
ARCHIVE_SWEEP_SECONDS = 600
ARCHIVE_NAME = re.compile(r'\.herdr-archive-[a-f0-9]{32}')
ARCHIVE_SPACE_ERROR = 'Not enough temporary space on the source machine. Free space or download smaller subfolders.'
ARCHIVE_SIZE_ERROR = 'This folder is too large for one ZIP. Download smaller subfolders.'
ARCHIVE_MAINTENANCE_ACTIONS = ('begin','stat','text','new-file','new-folder','copy','move','rename','delete')
MAC_CLIENT = ContextVar('mac_client',default=None)

def mac_client():
    platform=MAC_CLIENT.get()
    return sys.platform=='darwin' if platform is None else platform

def private_state_directory():
    if os.name=='nt':
        base=Path(os.environ.get('LOCALAPPDATA') or Path.home()/'AppData'/'Local')
    else:
        base=Path(os.environ.get('XDG_STATE_HOME',''))
        if not base.is_absolute():
            base=Path.home()/('Library/Application Support' if sys.platform=='darwin' else '.local/state')
    directory=base/'herdr-mod-kit'
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    if not archive_owned(directory):
        raise OSError('Unsafe Herdr state directory.')
    return directory

def host_program(source):
    # hc passes the command through the Windows process command line. Keep source and paths
    # off that command line as plain text and stay well below its 32K-character limit.
    packed=base64.b64encode(zlib.compress(source.encode('utf8'),9)).decode('ascii')
    return f"import base64,zlib\nexec(zlib.decompress(base64.b64decode('{packed}')))"

def archive_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT)

@contextmanager
def archive_directory(path, name, parent_fd, expected, changed='A folder changed while creating the ZIP. Retry.'):
    if os.name=='nt':
        # Pin each directory against rename/deletion while its children are inspected.
        # OPEN_REPARSE_POINT opens the junction itself so the check never follows it.
        from ctypes import wintypes
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        create=kernel.CreateFileW
        create.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,ctypes.c_void_p,
                         wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
        create.restype=wintypes.HANDLE
        handle=create(str(path),0x80,3,None,3,0x02000000|0x00200000,None)
        if handle==ctypes.c_void_p(-1).value:raise ctypes.WinError(ctypes.get_last_error())
        try:
            actual=path.lstat()
            if archive_link(actual) or not os.path.samestat(expected,actual):
                raise ValueError(changed)
            yield None
        finally:
            kernel.CloseHandle(wintypes.HANDLE(handle))
    else:
        fd=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent_fd)
        try:
            if not os.path.samestat(expected,os.fstat(fd)):
                raise ValueError(changed)
            yield fd
        finally:os.close(fd)

@contextmanager
def archive_entry(source, member):
    """Keep the parent chain of the selected member open, including across a file read."""
    path=source
    name=path
    parent=None
    info=path.lstat()
    with ExitStack() as dirs:
        for leaf in member.split('/')[1:]:
            if archive_link(info) or not stat.S_ISDIR(info.st_mode):
                raise ValueError('A folder changed while creating the ZIP. Retry.')
            parent=dirs.enter_context(archive_directory(path,name,parent,info))
            path=path/leaf
            name=path if parent is None else leaf
            info=path.lstat() if parent is None else os.stat(name,dir_fd=parent,follow_symlinks=False)
        yield path,name,parent,info

def archive_member_name(state, member):
    return member.replace(':','：') if state.get('mac_names') else member

def queue_member(db, state, member):
    archive_name=archive_member_name(state,member)
    leaf=archive_name.rsplit('/',1)[-1]
    if state.get('mac_names'):
        # Keep relative names safe for ZIP readers that treat backslashes as separators.
        if leaf in ('','.','..') or re.search(r'[:\\\x00-\x1f]',leaf):
            raise ValueError('A name in this folder cannot be safely extracted: '+member)
    elif re.search(WINDOWS_INVALID_LEAF,leaf):
        raise ValueError('A name in this folder cannot be safely extracted on Windows: '+member)
    state['entries']+=1
    state['names']+=len(archive_name.encode('utf8'))+1
    if state['entries']>ARCHIVE_MAX_ENTRIES or state['names']>ARCHIVE_MAX_NAME_BYTES:
        raise ValueError('This folder has too many entries or long paths for one ZIP. Download smaller subfolders.')
    db.execute('INSERT INTO members(name) VALUES (?)',(member,))

def zip_entry(name, directory, stamp):
    try:date=time.localtime(stamp)[:6]
    except (OSError,OverflowError,ValueError):date=(1980,1,1,0,0,0)
    if not 1980<=date[0]<=2107:date=(1980,1,1,0,0,0)
    item=zipfile.ZipInfo(name+'/' if directory else name,date)
    item.compress_type=zipfile.ZIP_STORED if directory else zipfile.ZIP_DEFLATED
    item.external_attr=(0o40755<<16)|0x10 if directory else 0o100644<<16
    return item

def write_member(db, state, output, member, work, deadline, byte_limit):
    """Append one member, or enough of a large member to return before the host call times out."""
    source=Path(state['source'])
    with archive_entry(source,member) as (path,name,parent,info):
        directory=stat.S_ISDIR(info.st_mode)
        if (archive_link(info) or (not directory and not stat.S_ISREG(info.st_mode))
                or (state['exclude'] and path==Path(state['exclude']))
                or (path.parent==work.parent and ARCHIVE_NAME.fullmatch(path.name))):
            if state.get('file') or path==source:
                raise ValueError('The source changed while creating the ZIP. Retry.')
            return True
        if directory and state.get('file'):raise ValueError('A file changed while creating the ZIP. Retry.')
        archive_name=archive_member_name(state,member)
        folded=(unicodedata.normalize('NFC',archive_name) if state.get('mac_names') else archive_name).casefold()
        if db.execute('SELECT 1 FROM members WHERE folded=?',(folded,)).fetchone():
            raise ValueError('Names in this folder would collide on a case-insensitive filesystem: '+member)
        item=zip_entry(archive_name,directory,info.st_mtime)
        start=output.tell()
        if directory:
            with archive_directory(path,name,parent,info) as fd:
                with os.scandir(path if fd is None else fd) as children:
                    for child in children:
                        if child.is_symlink():continue
                        queue_member(db,state,member+'/'+child.name)
            item.CRC=0
            output.write(item.FileHeader(False))
        else:
            flags=os.O_RDONLY|getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_NONBLOCK',0)|getattr(os,'O_BINARY',0)
            with os.fdopen(os.open(name,flags,dir_fd=parent),'rb') as original:
                before=os.fstat(original.fileno())
                if not stat.S_ISREG(before.st_mode) or not os.path.samestat(info,before):
                    raise ValueError('A file changed while creating the ZIP. Retry.')
                identity=stage_identity(before)
                zip64=before.st_size*1.05>zipfile.ZIP64_LIMIT
                part=state.get('file')
                if mac_client() or state.get('mac_names'):
                    previous=state['done']-(part['read'] if part else 0)
                    if previous+before.st_size>ARCHIVE_MAX_SOURCE_BYTES:
                        raise ArchiveLimit(ARCHIVE_SIZE_ERROR)
                if part:
                    if part['revision']!=identity:raise ValueError('A file changed while creating the ZIP. Retry.')
                    start=part['start']
                else:
                    part=state['file']={'start':start,'read':0,'crc':0,'revision':identity}
                    item.CRC=0
                    output.write(item.FileHeader(zip64))
                original.seek(part['read'])
                compressor=zlib.compressobj(1,zlib.DEFLATED,-15)
                while part['read']<before.st_size and state['done']<byte_limit:
                    size=min(1024**2, before.st_size-part['read'],byte_limit-state['done'])
                    block=original.read(size)
                    if not block:raise ValueError('A file changed while creating the ZIP. Retry.')
                    output.write(compressor.compress(block))
                    part['crc']=zlib.crc32(block,part['crc'])
                    part['read']+=len(block)
                    state['done']+=len(block)
                    if time.monotonic()>=deadline:break
                if stage_identity(os.fstat(original.fileno()))!=identity:
                    raise ValueError('A file changed while creating the ZIP. Retry.')
                complete=part['read']==before.st_size
                # FULL_FLUSH ends a byte-aligned, nonfinal deflate block and resets its history.
                # The next short-lived Python process can continue with a fresh raw compressor.
                output.write(compressor.flush(zlib.Z_FINISH if complete else zlib.Z_FULL_FLUSH))
                if not complete:return False
                item.CRC=part['crc']
                item.file_size=part['read']
                end=output.tell()
                item.compress_size=end-start-len(item.FileHeader(zip64))
                output.seek(start)
                output.write(item.FileHeader(zip64))
                output.seek(end)
                del state['file']
        db.execute('UPDATE members SET header=?, size=?, packed=?, crc=?, directory=?, stamp=?, folded=? WHERE id=?',
                   (start,item.file_size,item.compress_size,item.CRC,directory,info.st_mtime,folded,state['next']))
        if state.get('mac_names') and ':' in member.rsplit('/',1)[-1]:
            state['renamed']=state.get('renamed',0)+1
    return True

def finish_archive(db, state, output):
    # The local headers and deflate streams are already complete. ZipFile writes the standard
    # central directory and ZIP64 end records at the current position of this open stream.
    with zipfile.ZipFile(output,'w') as bundle:
        for name,header,size,packed,crc,directory,stamp in db.execute(
                'SELECT name,header,size,packed,crc,directory,stamp FROM members WHERE header IS NOT NULL ORDER BY id'):
            item=zip_entry(archive_member_name(state,name),directory,stamp)
            item.header_offset,item.file_size,item.compress_size,item.CRC=header,size,packed,crc
            if size*1.05>zipfile.ZIP64_LIMIT:item.extract_version=item.create_version=45
            bundle.filelist.append(item)

class ArchiveLimit(ValueError):
    pass

def archive_space(path):
    # SQLite indexes and rollback pages need working space in addition to the ZIP itself.
    _,_,free=shutil.disk_usage(path)
    available=free-ARCHIVE_FREE_RESERVE-ARCHIVE_DATABASE_RESERVE
    if available<=0:raise ArchiveLimit(ARCHIVE_SPACE_ERROR)
    return available

class ArchiveOutput:
    def __init__(self, output, maximum, space):
        self.output=output
        self.maximum=maximum
        self.space=space

    def __getattr__(self, name):
        return getattr(self.output,name)

    def write(self, data):
        end=self.output.tell()+len(data)
        if end>self.maximum:raise ArchiveLimit(ARCHIVE_SIZE_ERROR)
        if end>self.space:raise ArchiveLimit(ARCHIVE_SPACE_ERROR)
        return self.output.write(data)

def archive_next(db, state, work):
    path=work/'folder.zip'
    if not state.get('ready'):
        deadline=time.monotonic()+ARCHIVE_SLICE_SECONDS
        byte_limit=state['done']+ARCHIVE_SLICE_BYTES
        with path.open('r+b') as stream:
            # SQLite commits the input position, output offset and CRC together. Replay any
            # uncommitted suffix after an interrupted host call, including a partially written index.
            stream.seek(state['end'])
            stream.truncate()
            output=stream
            if mac_client() or state.get('mac_names'):
                if state['done']>ARCHIVE_MAX_SOURCE_BYTES or state['end']>ARCHIVE_MAX_OUTPUT_BYTES:
                    raise ArchiveLimit(ARCHIVE_SIZE_ERROR)
                output=ArchiveOutput(stream,ARCHIVE_MAX_OUTPUT_BYTES,state['end']+archive_space(work))
            while True:
                row=db.execute('SELECT name FROM members WHERE id=?',(state['next'],)).fetchone()
                if row is None:
                    finish_archive(db,state,output)
                    state['ready']=True
                    break
                if write_member(db,state,output,row[0],work,deadline,byte_limit):state['next']+=1
                if state['done']>=byte_limit or time.monotonic()>=deadline:break
            state['end']=output.tell()
        db.execute('UPDATE job SET state=?',(json.dumps(state),))
    result={'done':state['done']}
    if state.get('renamed'):result['renamed']=state['renamed']
    if state.get('ready'):result.update(ready=True,path=str(path))
    return result

def clean_archive(work, mac_archive=False):
    names=('queue-journal','queue','folder.zip','lease')
    if mac_archive:names+=('queue-wal','queue-shm')
    for name in names:
        with suppress(OSError):(work/name).unlink(missing_ok=True)
    with suppress(OSError):work.rmdir()

def archive_owned(work):
    info=work.lstat()
    return (stat.S_ISDIR(info.st_mode) and not archive_link(info)
            and (not hasattr(os,'geteuid') or (info.st_uid==os.geteuid() and not info.st_mode&0o077)))

def sweep_archives(temp, mac_archive=False):
    cutoff=time.time()-STALE_STAGE_SECONDS
    for old in temp.glob('.herdr-archive-*'):
        if mac_archive and not ARCHIVE_NAME.fullmatch(old.name):continue
        with suppress(OSError):
            if archive_owned(old):
                lease=old/'lease'
                if mac_archive:
                    try:info=lease.lstat()
                    except FileNotFoundError:info=old.lstat()
                    if archive_link(info):continue
                else:
                    info=lease.stat() if lease.exists() else old.stat()
                if info.st_mtime<cutoff:
                    clean_archive(old,mac_archive)

@contextmanager
def archive_lock(marker, wait):
    fd=os.open(marker,os.O_CREAT|os.O_RDWR|getattr(os,'O_NOFOLLOW',0),0o600)
    try:
        info=marker.lstat()
        if archive_link(info) or not stat.S_ISREG(info.st_mode) or not os.path.samestat(info,os.fstat(fd)):
            raise OSError('Unsafe ZIP maintenance file.')
        if os.name=='nt':
            import msvcrt
            lock=lambda: msvcrt.locking(fd,msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            lock=lambda: fcntl.flock(fd,fcntl.LOCK_EX|(0 if wait else fcntl.LOCK_NB))
        try:
            lock()
        except OSError:
            if wait:raise
            yield None
        else:
            yield fd
    finally:os.close(fd)

def archive_sweep_due(info):
    return not info.st_size or info.st_mtime<=time.time()-ARCHIVE_SWEEP_SECONDS

def sweep_archives_when_due(temp, fd):
    if archive_sweep_due(os.fstat(fd)):
        sweep_archives(temp,mac_archive=True)
        os.write(fd,b'1')

def archive_maintenance():
    # Keep stat and edit requests responsive while another process is packing a slice.
    with suppress(OSError):
        marker=private_state_directory()/'archive-maintenance'
        if marker.exists() and not archive_sweep_due(marker.stat()):return
        with archive_lock(marker,wait=False) as fd:
            if fd is not None:sweep_archives_when_due(Path(tempfile.gettempdir()).resolve(),fd)

def archive_request(q):
    temp=Path(tempfile.gettempdir()).resolve()
    if not (mac_client() or q.get('mac_names') is True):
        return archive_operation(q,temp)
    marker=private_state_directory()/'archive-maintenance'
    with archive_lock(marker,wait=True) as fd:
        if q['action']=='archive-start':
            sweep_archives_when_due(temp,fd)
        return archive_operation(q,temp)

def archive_operation(q, temp):
    import sqlite3
    def disk_full(error):
        return (isinstance(error,OSError) and error.errno in (errno.ENOSPC,getattr(errno,'EDQUOT',errno.ENOSPC))
                or isinstance(error,sqlite3.DatabaseError) and str(error)=='database or disk is full')
    token=q['token']
    mac_archive=mac_client() or q.get('mac_names') is True
    if not isinstance(token,str) or not re.fullmatch('[a-f0-9]{32}',token):raise ValueError('Invalid ZIP job.')
    work=temp/('.herdr-archive-'+token)
    if q['action']=='archive-start' and not os.path.lexists(work):
        source=Path(q['path'])
        if not source.is_absolute():raise ValueError('Select an absolute folder path.')
        source=source.parent.resolve()/source.name
        info=source.lstat()
        if archive_link(info) or not stat.S_ISDIR(info.st_mode):raise ValueError('Select a regular folder.')
        if mac_archive:
            archive_space(temp)
        else:
            sweep_archives(temp)
        work.mkdir(mode=0o700)
        try:
            (work/'lease').touch()
            (work/'folder.zip').touch()
            state=dict(source=str(source),exclude=q.get('exclude',''),next=1,done=0,end=0,entries=0,names=0,
                       mac_names=q.get('mac_names') is True)
            with closing(sqlite3.connect(work/'queue')) as db, db:
                db.execute('CREATE TABLE job (state TEXT)')
                db.execute('CREATE TABLE members (id INTEGER PRIMARY KEY, name TEXT, header INTEGER, '
                           'size INTEGER, packed INTEGER, crc INTEGER, directory INTEGER, stamp REAL, folded TEXT UNIQUE)')
                queue_member(db,state,source.name or 'folder')
                db.execute('INSERT INTO job VALUES (?)',(json.dumps(state),))
        except BaseException as error:
            clean_archive(work,mac_archive)
            if mac_archive and disk_full(error):
                raise ArchiveLimit(ARCHIVE_SPACE_ERROR) from error
            raise
        return {}
    if mac_archive and q['action']=='archive-drop' and not os.path.lexists(work):return {}
    if not archive_owned(work):raise ValueError('ZIP temporary folder is no longer available.')
    if mac_archive and q['action']=='archive-drop':
        clean_archive(work,mac_archive=True)
        return {}
    os.utime(work/'lease',None)
    state={}
    try:
        with closing(sqlite3.connect(work/'queue',timeout=30)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if q['action']=='archive-next':
                state=json.loads(db.execute('SELECT state FROM job').fetchone()[0])
                return archive_next(db,state,work)
    except (ValueError,OSError,sqlite3.DatabaseError) as error:
        full=disk_full(error)
        if (mac_archive or state.get('mac_names')) and (full or isinstance(error,ValueError)):
            clean_archive(work,mac_archive=True)
            if full:
                raise ArchiveLimit(ARCHIVE_SPACE_ERROR) from error
        raise
    if q['action']=='archive-drop':clean_archive(work)
    return {}

def revision(p):
    s=p.stat()
    return [s.st_size,s.st_mtime_ns,s.st_ino,s.st_dev]

def change_time_ns(filetime, fallback):
    return (filetime-116444736000000000)*100 if filetime>0 else fallback

def document_revision(p, info=None):
    """A cheap invalidation hint for viewers. Keep transfer checkpoints unchanged."""
    s = info if info is not None else p.stat()
    changed = s.st_ctime_ns
    if os.name == 'nt':
        # Windows ctime can be the birth time. NTFS ChangeTime also observes
        # in-place rewrites when a publishing tool restores the last write time.
        from ctypes import wintypes as win
        api = ctypes.WinDLL('kernel32', use_last_error=True)
        open_attributes = api.CreateFileW
        open_attributes.restype = win.HANDLE
        open_attributes.argtypes = (win.LPCWSTR, win.DWORD, win.DWORD, ctypes.c_void_p,
                                    win.DWORD, win.DWORD, win.HANDLE)
        h = open_attributes(str(p), 0x80, 7, None, 3, 0, None)
        if h != win.HANDLE(-1).value:
            try:
                # FILE_BASIC_INFO has four LARGE_INTEGER timestamps and an attribute word.
                basic = (ctypes.c_longlong * 5)()
                read_info=api.GetFileInformationByHandleEx
                read_info.restype=win.BOOL
                read_info.argtypes=(win.HANDLE,ctypes.c_int,ctypes.c_void_p,win.DWORD)
                if read_info(h, 0, ctypes.byref(basic), ctypes.sizeof(basic)):
                    changed=change_time_ns(basic[3],changed)
            finally:
                close=api.CloseHandle
                close.argtypes=(win.HANDLE,)
                close.restype=win.BOOL
                close(h)
    return [s.st_size, s.st_mtime_ns, s.st_ino, s.st_dev, changed]

def document_owner(p):
    # Keep on-disk casing for ordinary Windows paths. For junctions and links,
    # the selected name must stay the same when the target changes.
    selected=os.path.abspath(p)
    actual=str(p.resolve(strict=True))
    key=actual if os.path.normcase(selected)==os.path.normcase(actual) else selected
    return hashlib.sha256(key.encode('utf8')).hexdigest()

def note_identity(p, request):
    """Compare the original on its own host. Only metadata and a digest leave it."""
    initial = p.stat()
    if not stat.S_ISREG(initial.st_mode):
        raise ValueError('Annotations require a regular document.')
    limit = request.get('max_bytes')
    if limit is not None and initial.st_size > limit:
        raise ValueError('Document exceeds the annotation size limit.')
    version = document_revision(p, initial)
    token = ':'.join(map(str, version))
    stale = 'Document changed during annotation. Reopen the document.'
    if request.get('revision') not in (None, token):
        raise ValueError(stale)
    result = {'revision':token}
    if os.name == 'nt':
        result['owner'] = document_owner(p)
    if request.get('verifyOnly') is True:
        return result

    def check(info):
        if (not stat.S_ISREG(info.st_mode) or not os.path.samestat(initial,info)
                or initial.st_size != info.st_size or initial.st_mtime_ns != info.st_mtime_ns):
            raise ValueError(stale)

    # Stop at the original length. A growing file or a replacement FIFO must
    # not turn a background comparison into unbounded work.
    flags = os.O_RDONLY | getattr(os,'O_BINARY',0) | getattr(os,'O_NONBLOCK',0)
    fingerprint = hashlib.sha256()
    with os.fdopen(os.open(p,flags),'rb') as reader:
        # Windows stat(path) and fstat(fd) may expose different meanings of
        # ctime. Compare each clock only to itself, retaining both race checks.
        opened = os.fstat(reader.fileno())
        check(opened)
        left = initial.st_size
        while left:
            chunk = reader.read(min(left, 1024**2))
            if not chunk:
                raise ValueError(stale)
            fingerprint.update(chunk)
            left -= len(chunk)
        final = os.fstat(reader.fileno())
        check(final)
        if final.st_ctime_ns != opened.st_ctime_ns:
            raise ValueError(stale)
    if document_revision(p) != version:
        raise ValueError(stale)
    result['digest'] = fingerprint.hexdigest()
    return result

def html_resource(source, member, *, document=False):
    # member is relative to the selected HTML file's folder, on the source machine.
    if source.suffix.lower() not in ('.htm', '.html'):
        raise ValueError('Select an HTML file.')
    if document:
        member = source.name  # Interpret the selected path on its own host.
    if not document or os.name == 'nt':
        if not isinstance(member, str):
            raise ValueError('Invalid HTML resource path.')
        parts = member.split('/')
        if (len(member) > 2048 or len(parts) > 32 or
                any(re.search(WINDOWS_INVALID_LEAF, part) for part in parts)):
            raise ValueError('Invalid HTML resource path.')
    with archive_entry(source.parent, 'root/' + member) as (_, name, parent_fd, info):
        if not stat.S_ISREG(info.st_mode) or archive_link(info):
            raise ValueError('HTML resources must be regular files.')
        flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0)
        with os.fdopen(os.open(name, flags, dir_fd=parent_fd), 'rb') as stream:
            before = os.fstat(stream.fileno())
            if not os.path.samestat(before, info) or not stat.S_ISREG(before.st_mode):
                raise ValueError('HTML resource changed. Retry.')
            if before.st_size > CHUNK:
                raise ValueError('HTML documents and individual assets support up to 4 MiB.')
            data = stream.read(before.st_size + 1)
            if len(data) != before.st_size or stage_identity(os.fstat(stream.fileno())) != stage_identity(before):
                raise ValueError('HTML resource changed. Retry.')
    version = [before.st_size, before.st_mtime_ns, before.st_ino, before.st_dev]
    if document:
        version = document_revision(source,before)
    return dict(data=base64.b64encode(data).decode('ascii'),revision=version)


def html_resources(source, members, budget):
    if not isinstance(members, list) or len(members) > 16 or not 0 <= budget <= CHUNK:
        raise ValueError('Invalid HTML asset batch.')
    result = {}
    for member in members:
        try:
            resource = html_resource(source, member)
        except (OSError, ValueError):
            continue
        size = resource['revision'][0]
        if size > budget:
            break
        budget -= size
        result[member] = resource['data']
    return dict(resources=result)


def html_text(path):
    with path.open('rb') as raw:
        head = raw.read(1024)
        encoding = 'utf-8-sig'
        if head.startswith((b'\xff\xfe', b'\xfe\xff')):
            encoding = 'utf-16'
        elif not head.startswith(b'\xef\xbb\xbf'):
            match = re.search(rb"""<meta\b[^>]*?charset\s*=\s*['"]?([a-zA-Z0-9_-]+)""", head, re.I)
            if match:
                import codecs
                label = match[1].decode('ascii').lower()
                try:
                    codec = codecs.lookup({'euc-kr': 'cp949', 'ks_c_5601-1987': 'cp949'}.get(label, label))
                    if getattr(codec, '_is_text_encoding', False):
                        encoding = codec.name
                except LookupError:
                    pass
        import io
        raw.seek(0)
        with io.TextIOWrapper(raw, encoding=encoding, errors='replace') as text:
            return text.read(400001)

def preview_text(path):
    def read(encoding):
        flags=os.O_RDONLY|getattr(os,'O_NONBLOCK',0)|getattr(os,'O_BINARY',0)
        with os.fdopen(os.open(path,flags),encoding=encoding) as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError('Select an individual file')
            return stream.read(400001)

    try:
        return read('utf-8-sig')
    except UnicodeDecodeError:
        if not mac_client():raise
    try:
        text=read('cp949')
    except UnicodeDecodeError:
        return None
    return None if re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f]',text) else text


def digest(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1048576),b''):h.update(b)
    return h.hexdigest()
def creation_time(info,path=None):
    birth=getattr(info,'st_birthtime_ns',0)
    if birth:return birth
    if os.name=='nt':return info.st_ctime_ns  # Before Python 3.12, Windows exposed creation through st_ctime.
    if sys.platform=='darwin':return round(getattr(info,'st_birthtime',0)*10**9)
    if path is None or not sys.platform.startswith('linux'):return 0
    # Python on Linux omits btime even on filesystems that return it through statx(2).
    # The Linux statx ABI reserves 256 bytes; stx_btime is at offset 80.
    import struct
    statx=getattr(ctypes.CDLL(None),'statx',None)
    if statx is None:return 0
    data=ctypes.create_string_buffer(256)
    descriptor=isinstance(path,int)
    if statx(path if descriptor else -100,b'' if descriptor else os.fsencode(path),
             0x1000 if descriptor else 0x100,0x800,data)!=0:return 0
    if not struct.unpack_from('=I',data)[0]&0x800:return 0
    sec,nsec=struct.unpack_from('=qI',data,80)
    return sec*10**9+nsec

def stage_identity(s,path=None):return [s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,creation_time(s,path)]

def protect_stage(path, fd, exclusive=False):
    if os.name=='nt':return
    import fcntl
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB if exclusive else fcntl.LOCK_SH)
    except OSError as error:
        # A volume without advisory locks is also ineligible for the stale-file sweep.
        if mac_client() and error.errno==errno.ENOLCK:
            raise OSError(errno.ENOLCK,'The destination filesystem could not lock the temporary file. Retry or choose a different folder.') from error
        if exclusive or error.errno not in UNSUPPORTED_STAGE_LOCK:raise
    if not os.path.samestat(os.fstat(fd),path.lstat()):
        raise ValueError('Temporary file was replaced')

def pin_stage(path):
    if os.name=='nt':return None   # Keep Windows sharing and replacement semantics.
    fd=os.open(path,os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:
        protect_stage(path,fd)
    except BaseException:
        os.close(fd)
        raise
    return fd

def open_stage(p,expected,flags,birth=0,exclusive=False):
    # `expected` is a whole identity, or only its device and inode when chunks arrive out of order.
    if p.is_symlink():raise ValueError('Temporary file was replaced')
    if os.name!='nt' and flags&os.O_WRONLY:flags=(flags&~os.O_WRONLY)|os.O_RDWR
    fd=os.open(p,flags|getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_BINARY',0)|getattr(os,'O_NONBLOCK',0))
    try:
        protect_stage(p,fd,exclusive)
        s=os.fstat(fd)
        mine=not hasattr(os,'geteuid') or s.st_uid==os.geteuid()
        seen=stage_identity(s,fd)
        previous=list(expected)
        if len(previous)==5 and previous[-1]==0:previous.pop()  # Old Linux resume data had no creation time.
        if (not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or not mine or len(previous)<2 or
                seen[:len(previous)]!=previous or (birth and birth!=seen[-1])):
            raise ValueError('Temporary file was replaced')
    except BaseException:
        os.close(fd)
        raise
    return fd
def default_mode():
    mask=os.umask(0);os.umask(mask)
    return 0o666&~mask

def copy_mac_acl(source_fd, target_fd):
    # Clear any ACL inherited by the new inode when the original has no extended ACL.
    extended_acl=0x100
    unsupported=(errno.ENOTSUP,errno.EOPNOTSUPP)
    libc=ctypes.CDLL(None,use_errno=True)
    get=libc.acl_get_fd_np
    get.argtypes=[ctypes.c_int,ctypes.c_int];get.restype=ctypes.c_void_p
    set_acl=libc.acl_set_fd_np
    set_acl.argtypes=[ctypes.c_int,ctypes.c_void_p,ctypes.c_int];set_acl.restype=ctypes.c_int
    init=libc.acl_init
    init.argtypes=[ctypes.c_int];init.restype=ctypes.c_void_p
    free=libc.acl_free
    free.argtypes=[ctypes.c_void_p]
    acl=get(source_fd,extended_acl) if source_fd is not None else None
    has_acl=bool(acl)
    if not has_acl:
        if source_fd is not None:
            code=ctypes.get_errno()
            if code not in (errno.ENOENT,*unsupported):
                raise OSError(code,'Cannot read the original ACL.')
        acl=init(0)
        if not acl:raise OSError(ctypes.get_errno(),'Cannot initialize an empty ACL.')
    try:
        if set_acl(target_fd,acl,extended_acl)!=0:
            code=ctypes.get_errno()
            if has_acl or code not in unsupported:
                raise OSError(code,'Cannot preserve the file ACL.')
    finally:
        free(acl)

def check_destination(target, expected, directory=None):
    current=target.lstat() if directory is None else os.stat(target.name,dir_fd=directory,follow_symlinks=False)
    if expected.st_ctime_ns!=current.st_ctime_ns or not os.path.samestat(expected,current):
        raise ValueError('Destination changed; retry.')

def copy_file_access(fd, original, old, *, editing=False):
    mac=sys.platform=='darwin'
    if not mac and (not sys.platform.startswith('linux') or not hasattr(os,'listxattr')):
        raise ValueError('Cannot verify the existing access controls on this host.')
    existing=set() if mac else set(os.listxattr(original))
    if 'security.capability' in existing:
        raise ValueError('Cannot replace a file with Linux capabilities.')
    if (mac or editing) and old.st_mode&(stat.S_ISUID|stat.S_ISGID):
        raise ValueError('Cannot replace a file with set-user-ID or set-group-ID permissions.')
    staged=os.fstat(fd)
    if (staged.st_uid,staged.st_gid)!=(old.st_uid,old.st_gid):
        try:
            os.fchown(fd,old.st_uid,old.st_gid)
        except PermissionError as error:
            if not mac_client():raise
            raise ValueError('Cannot preserve the original file owner or group. Choose a different name.') from error
    mode=stat.S_IMODE(old.st_mode) if mac or editing else old.st_mode & 0o777
    if not editing:os.fchmod(fd,mode)
    if mac:
        copy_mac_acl(original,fd)
    else:
        if editing and existing.intersection(('security.ima','security.evm')):
            raise ValueError('Cannot preserve content-bound file signatures.')
        inherited=set(os.listxattr(fd))
        for name in existing|inherited:
            if editing or name=='security.selinux' or ('acl' in name.lower() and name.startswith(('system.','security.','trusted.'))):
                if name in existing:
                    value=os.getxattr(original,name)
                    if name not in inherited or os.getxattr(fd,name)!=value:
                        os.setxattr(fd,name,value)
                else:
                    os.removexattr(fd,name)
    if editing:os.fchmod(fd,mode)

def prepare_publish(fd, target, overwrite):
    """Apply access metadata to the new inode before it becomes visible."""
    if os.name=='nt':
        return
    if overwrite:
        try:
            old=target.lstat()
        except FileNotFoundError:
            old=None
        if old is not None:
            if not stat.S_ISREG(old.st_mode):
                raise ValueError('Only a regular file can be replaced.')
            with os.fdopen(os.open(target,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as current:
                original=current.fileno()
                if not os.path.samestat(old,os.fstat(original)):
                    raise ValueError('Destination changed; retry.')
                copy_file_access(fd,original,old)
                check_destination(target,old)
            return old if sys.platform=='darwin' else None
    os.fchmod(fd,default_mode())

def legacy_records_directory():
    uid=str(os.geteuid()) if hasattr(os,'geteuid') else 'user'
    return Path(tempfile.gettempdir())/('herdr-transfer-records-'+uid)

def legacy_records_database():
    directory=legacy_records_directory()
    previous=directory/'stages.sqlite3'
    try:
        if not archive_owned(directory):return
        info=previous.lstat()
        if (archive_link(info) or not stat.S_ISREG(info.st_mode)
                or hasattr(os,'geteuid') and info.st_uid!=os.geteuid()):
            return
    except FileNotFoundError:
        return
    return previous,info

def import_legacy_stages(db):
    database=legacy_records_database()
    if database is None:return
    previous,info=database
    db.execute('CREATE TABLE IF NOT EXISTS stage_imports (source TEXT PRIMARY KEY)')
    source=json.dumps([str(previous),info.st_dev,info.st_ino])
    if db.execute('SELECT 1 FROM stage_imports WHERE source=?',(source,)).fetchone():return
    db.execute('ATTACH DATABASE ? AS previous_stage_db',(previous.absolute().as_uri()+'?mode=ro',))
    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM stage_imports WHERE source=?',(source,)).fetchone():return
            if db.execute("SELECT 1 FROM previous_stage_db.sqlite_master WHERE type='table' AND name='stages'").fetchone():
                db.execute('INSERT OR IGNORE INTO stages SELECT * FROM previous_stage_db.stages')
            if os.name!='nt' and db.execute("SELECT 1 FROM previous_stage_db.sqlite_master WHERE type='table' "
                                            "AND name='upload_verifications'").fetchone():
                db.execute('''INSERT OR IGNORE INTO upload_verifications
                              SELECT previous.folder,previous.name,proof
                              FROM previous_stage_db.upload_verifications
                              JOIN previous_stage_db.stages AS previous USING(folder,name)
                              JOIN stages AS current ON current.folder=previous.folder
                                   AND current.name=previous.name AND current.identity=previous.identity''')
            db.execute('INSERT INTO stage_imports VALUES (?)',(source,))
    finally:
        db.execute('DETACH DATABASE previous_stage_db')

def legacy_upload_proof(key):
    import sqlite3
    with suppress(OSError,sqlite3.DatabaseError):
        database=legacy_records_database()
        if database is None:return
        previous,_=database
        with closing(sqlite3.connect(previous.absolute().as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
            return db.execute('''SELECT proof FROM upload_verifications JOIN stages USING(folder,name)
                                 WHERE folder=? AND name=? AND identity=?''',key).fetchone()

def stage_registry():
    # Mac clients retain ownership records across a source host's reboot.
    import sqlite3
    persistent=mac_client()
    directory=private_state_directory() if persistent else legacy_records_directory()
    directory.mkdir(mode=0o700,exist_ok=True)
    if not archive_owned(directory):
        raise OSError('Unsafe temporary records directory.')
    path=directory/'stages.sqlite3'
    if persistent:
        with suppress(FileNotFoundError):
            info=path.lstat()
            if archive_link(info) or not stat.S_ISREG(info.st_mode):
                raise OSError('Unsafe transfer records database.')
    db=sqlite3.connect(path,uri=persistent)
    try:
        db.execute('CREATE TABLE IF NOT EXISTS stages (folder TEXT, name TEXT, identity TEXT NOT NULL, PRIMARY KEY(folder,name))')
        if os.name!='nt':
            db.execute('CREATE TABLE IF NOT EXISTS upload_verifications (folder TEXT, name TEXT, proof TEXT NOT NULL, PRIMARY KEY(folder,name))')
            db.execute('''CREATE TRIGGER IF NOT EXISTS discard_upload_verification AFTER DELETE ON stages
                          BEGIN DELETE FROM upload_verifications WHERE folder=OLD.folder AND name=OLD.name; END''')
        if persistent:
            # A missing, busy or obsolete temporary database must not block new transfers.
            with suppress(OSError,sqlite3.DatabaseError):import_legacy_stages(db)
    except BaseException:
        db.close()
        raise
    return db

def record_identity(info,path):
    return json.dumps([info.st_dev,info.st_ino,creation_time(info,path),info.st_uid])

def clear_upload_verification(part):
    if os.name=='nt':return
    key=(str(part.parent.resolve()),part.name)
    with closing(stage_registry()) as db, db:
        # The chunk holds a shared file lock. A verifier needs the exclusive lock to record a proof.
        if db.execute('SELECT 1 FROM upload_verifications WHERE folder=? AND name=?',key).fetchone():
            db.execute('DELETE FROM upload_verifications WHERE folder=? AND name=?',key)

def upload_verification(part,fd,info,target,q,save):
    identity=record_identity(info,fd)
    version=[info.st_size,info.st_mtime_ns,info.st_ctime_ns]
    proof=json.dumps([str(target),q['overwrite'],q.get('quarantine') is True,q['sha256'],*version])
    key=(str(part.parent.resolve()),part.name,identity)
    with closing(stage_registry()) as db, db:
        if not save:
            row=db.execute('''SELECT proof FROM upload_verifications JOIN stages USING(folder,name)
                              WHERE folder=? AND name=? AND identity=?''',key).fetchone()
            if row==(proof,):return
            # A previous helper can verify after the one-time migration took its snapshot.
            # An existing proof for the current contents still binds its own destination.
            save=mac_client() and (row is None or json.loads(row[0])[-3:]!=version) and legacy_upload_proof(key)==(proof,)
            if save:
                db.execute('INSERT OR IGNORE INTO stages VALUES (?,?,?)',key)
        if save:
            result=db.execute('''INSERT OR REPLACE INTO upload_verifications
                                 SELECT folder,name,? FROM stages WHERE folder=? AND name=? AND identity=?''',(proof,*key))
            if result.rowcount==1:return
    raise ValueError('The temporary upload must be verified before publication. Retry the upload.')

def new_stage(folder,prefix):
    sweep_stale(folder)
    fd,name=tempfile.mkstemp(prefix=prefix,suffix='.part',dir=folder)
    try:
        protect_stage(Path(name),fd)
        with closing(stage_registry()) as db, db:
            db.execute('INSERT OR REPLACE INTO stages VALUES (?,?,?)',
                       (str(folder.resolve()),Path(name).name,record_identity(os.fstat(fd),fd)))
    except BaseException:
        os.close(fd)
        os.unlink(name)
        raise
    return fd,name

def finish_stage(path, remove=False):
    # A stale or duplicated cancel request can only remove its registered inode.
    path=Path(path)
    folder=str(path.parent.resolve())
    with closing(stage_registry()) as db, db:
        row=db.execute('SELECT identity FROM stages WHERE folder=? AND name=?',(folder,path.name)).fetchone()
        if row is None:return
        if remove:
            try:
                info=path.lstat()
                if stat.S_ISREG(info.st_mode) and info.st_nlink==1 and record_identity(info,path)==row[0]:
                    path.unlink()
            except FileNotFoundError:pass
        db.execute('DELETE FROM stages WHERE folder=? AND name=?',(folder,path.name))

def sweep_stale(folder):
    if os.name!='nt':
        sweep_registered_stages()
        return
    directory=str(folder.resolve())
    cutoff=time.time()-STALE_STAGE_SECONDS
    with closing(stage_registry()) as db, db:
        for name,identity in db.execute('SELECT name,identity FROM stages WHERE folder=?',(directory,)).fetchall():
            if Path(name).name!=name:continue
            path=folder/name
            try:
                info=path.lstat()
                if record_identity(info,path)==identity and stat.S_ISREG(info.st_mode) and info.st_nlink==1:
                    if info.st_mtime>=cutoff:continue
                    if not info.st_ino or not creation_time(info,path) or (hasattr(os,'geteuid') and info.st_uid!=os.geteuid()):continue
                    # A shared, non-sticky directory allows other users to replace names.
                    parent=folder.stat()
                    if os.name!='nt' and parent.st_mode & 0o022 and not parent.st_mode & stat.S_ISVTX:continue
                    path.unlink()
            except FileNotFoundError:pass
            except OSError:continue
            db.execute('DELETE FROM stages WHERE folder=? AND name=?',(directory,name))

def sweep_registered_stages():
    # A rotating rowid cursor bounds each pass and lets it advance past busy or unavailable folders.
    with closing(stage_registry()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS sweep_cursor (id INTEGER PRIMARY KEY, last_row INTEGER NOT NULL)')
        row=db.execute('SELECT last_row FROM sweep_cursor WHERE id=1').fetchone()
        cursor=row[0] if row else 0
        query='SELECT rowid,folder,name,identity FROM stages WHERE rowid>? ORDER BY rowid LIMIT ?'
        batch=db.execute(query,(cursor,STAGE_SWEEP_BATCH)).fetchall()
        if not batch and cursor:batch=db.execute(query,(0,STAGE_SWEEP_BATCH)).fetchall()
        cursor=batch[-1][0] if len(batch)==STAGE_SWEEP_BATCH else 0
        db.execute('INSERT OR REPLACE INTO sweep_cursor VALUES (1,?)',(cursor,))
    cutoff=time.time()-STALE_STAGE_SECONDS
    reaped=[]
    for _,folder,name,identity in batch:
        try:
            if reap_stage(Path(folder),name,identity,cutoff):reaped.append((folder,name,identity))
        except (OSError,ValueError):
            continue  # The directory may be disconnected, changing or temporarily inaccessible.
    if reaped:
        with closing(stage_registry()) as db, db:
            db.executemany('DELETE FROM stages WHERE folder=? AND name=? AND identity=?',reaped)

def reap_stage(folder,name,identity,cutoff):
    import fcntl
    if not folder.is_absolute() or '..' in folder.parts or not re.fullmatch(r'\.herdr-(upload|download|copy)-[a-zA-Z0-9_]+\.part',name):
        return True
    # Pin the whole directory chain and never follow a link at the recorded path.
    with ExitStack() as dirs:
        directory,parent_info=pin_folder(dirs,folder,allow_missing=mac_client())
        if mac_client() and parent_info.st_dev!=json.loads(identity)[0]:
            # An unmounted share may expose a directory on the containing filesystem.
            return False
        if directory is None:return True
        owner=os.geteuid()
        if parent_info.st_uid not in (0,owner) or parent_info.st_mode & 0o022 and not parent_info.st_mode & stat.S_ISVTX:
            return False
        try:
            info=os.stat(name,dir_fd=directory,follow_symlinks=False)
        except FileNotFoundError:
            return True
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=owner:
            return True
        if info.st_nlink!=1 or info.st_mtime>=cutoff or not info.st_ino:
            return False
        fd=os.open(name,os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            current=os.stat(name,dir_fd=directory,follow_symlinks=False)
            if not os.path.samestat(current,os.fstat(fd)) or current.st_nlink!=1 or current.st_mtime>=cutoff:
                return False
            if not creation_time(current,fd):return False
            if record_identity(current,fd)==identity:
                os.unlink(name,dir_fd=directory)
            return True
        finally:os.close(fd)

def stage_path(p):
    if not p.name.startswith('.herdr-upload-') or not p.name.endswith('.part'):
        raise ValueError('Invalid temporary upload')
    return p
class ExclusiveRenameUnavailable(ValueError):
    pass


def rename_no_replace(source, target, source_fd=None, target_fd=None):
    try:
        if os.name=='nt':
            os.rename(source,target)
        elif sys.platform=='darwin':
            rename=ctypes.CDLL(None,use_errno=True).renameatx_np
            rename.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
            rename.restype=ctypes.c_int
            if rename(-2 if source_fd is None else source_fd,os.fsencode(source),
                      -2 if target_fd is None else target_fd,os.fsencode(target),4)!=0:  # RENAME_EXCL
                code=ctypes.get_errno()
                raise OSError(code,os.strerror(code))
        elif sys.platform.startswith('linux'):
            # renameat2 with RENAME_NOREPLACE makes the move atomic without clobbering.
            rename=getattr(ctypes.CDLL(None,use_errno=True),'renameat2',None)
            if rename is None:
                raise ValueError('This server does not support moving files without overwriting')
            rename.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
            if rename(-100 if source_fd is None else source_fd,os.fsencode(source),
                      -100 if target_fd is None else target_fd,os.fsencode(target),1)!=0:
                code=ctypes.get_errno()
                raise OSError(code,os.strerror(code))
        else:
            raise ValueError('Moving files is supported on Windows, macOS and Linux hosts')
    except OSError as error:
        if error.errno==errno.EXDEV:
            raise ValueError('The destination is on a different filesystem') from error
        if error.errno in (errno.ENOSYS,errno.ENOTSUP,errno.EOPNOTSUPP):
            raise ExclusiveRenameUnavailable('This filesystem does not support moving files without overwriting') from error
        raise
def publish_new_file(part, target):
    if os.name=='nt':
        os.rename(part,target)
    elif sys.platform=='darwin':
        try:
            rename_no_replace(part,target)
        except ExclusiveRenameUnavailable:
            if not mac_client():
                raise
            try:
                # A new hard link publishes the complete staged inode in one step.
                os.link(part,target,follow_symlinks=False)
            except OSError as error:
                if error.errno not in (errno.ENOTSUP,errno.EOPNOTSUPP,errno.ENOSYS,errno.EPERM):
                    raise
                if os.path.lexists(target):
                    raise FileExistsError(errno.EEXIST,os.strerror(errno.EEXIST),target) from error
                raise ValueError('Herdr cannot safely save a new file here. Save to a local Mac folder '
                                 'such as Downloads, then copy the file to this volume in Finder.') from error
            part.unlink()
    else:
        os.link(part,target)
        part.unlink()

def publish_file(part, target, overwrite, previous=None, staged=None):
    if sys.platform=='darwin' and overwrite:
        if previous is None:
            publish_new_file(part,target)
            return
        # Darwin's O_SEARCH is O_EXEC | O_DIRECTORY. Publishing only requires directory search access.
        directory=os.open(target.parent,getattr(os,'O_SEARCH',0x40000000|os.O_DIRECTORY))
        try:
            if part.parent!=target.parent and not os.path.samestat(os.fstat(directory),part.parent.stat()):
                raise ValueError('Destination folder changed; retry.')
            if staged is not None:
                current=os.stat(part.name,dir_fd=directory,follow_symlinks=False)
                if not os.path.samestat(staged,current) or staged.st_ctime_ns!=current.st_ctime_ns or current.st_nlink!=1:
                    raise ValueError('Temporary file was replaced')
            check_destination(target,previous,directory)
            os.replace(part.name,target.name,src_dir_fd=directory,dst_dir_fd=directory)
        finally:
            os.close(directory)
        return
    if overwrite:os.replace(part,target)
    else:publish_new_file(part,target)

MAC_QUARANTINE=b'com.apple.quarantine'

def mac_quarantine(file):
    libc=ctypes.CDLL(None,use_errno=True)
    descriptor=isinstance(file,int)
    get=libc.fgetxattr if descriptor else libc.getxattr
    get.argtypes=[ctypes.c_int if descriptor else ctypes.c_char_p,ctypes.c_char_p,ctypes.c_void_p,
                  ctypes.c_size_t,ctypes.c_uint32,ctypes.c_int]
    get.restype=ctypes.c_ssize_t
    value=ctypes.create_string_buffer(65536)
    size=get(file if descriptor else os.fsencode(file),MAC_QUARANTINE,value,len(value),0,0)
    if size>=0:return value.raw[:size]
    code=ctypes.get_errno()
    if code in (errno.ENOATTR,errno.ENOTSUP):return None
    raise OSError(code,os.strerror(code),file)

def set_mac_quarantine(file, value=None):
    if value is None:value=f'0081;{int(time.time()):x};Herdr;'.encode('ascii')
    libc=ctypes.CDLL(None,use_errno=True)
    descriptor=isinstance(file,int)
    set_attr=libc.fsetxattr if descriptor else libc.setxattr
    set_attr.argtypes=[ctypes.c_int if descriptor else ctypes.c_char_p,ctypes.c_char_p,ctypes.c_char_p,
                       ctypes.c_size_t,ctypes.c_uint32,ctypes.c_int]
    set_attr.restype=ctypes.c_int
    if set_attr(file if descriptor else os.fsencode(file),MAC_QUARANTINE,value,len(value),0,0 if descriptor else 1)!=0:
        code=ctypes.get_errno()
        raise OSError(code,os.strerror(code),file)
    if mac_quarantine(file)!=value:
        raise OSError('Could not verify macOS quarantine metadata.')

def preserve_zone(source, part):
    if os.name!='nt':return True
    try:
        with open(str(source)+':Zone.Identifier','rb') as stream:
            value=stream.read(65537)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    if len(value)>65536:return False
    try:
        marker=str(part)+':Zone.Identifier'
        with open(marker,'wb') as stream:stream.write(value)
        with open(marker,'rb') as stream:return stream.read(65537)==value
    except OSError:
        return False

def copy_mac_forks(source_fd, target_fd, include_data=False):
    """Copy Finder metadata and the resource fork, optionally with the data fork."""
    quarantine=mac_quarantine(source_fd)
    copy=ctypes.CDLL(None,use_errno=True).fcopyfile
    copy.argtypes=[ctypes.c_int,ctypes.c_int,ctypes.c_void_p,ctypes.c_uint32]
    copy.restype=ctypes.c_int
    flags=4 | (8 if include_data else 0)  # COPYFILE_XATTR | COPYFILE_DATA
    if copy(source_fd,target_fd,None,flags)!=0:
        code=ctypes.get_errno()
        raise OSError(code,'Cannot copy macOS file metadata: '+os.strerror(code))
    if quarantine is not None and mac_quarantine(target_fd)!=quarantine:
        set_mac_quarantine(target_fd,quarantine)

def check_mac_copy_source(source, source_fd, expected, follow_symlinks=True):
    for current in (os.fstat(source_fd),source.stat() if follow_symlinks else source.lstat()):
        if current.st_ctime_ns!=expected.st_ctime_ns or stage_identity(current)!=stage_identity(expected):
            raise ValueError('Source changed during copy; retry')

def copy_mac_file(source, target):
    flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK
    with os.fdopen(os.open(source,flags),'rb') as original:
        source_fd=original.fileno()
        before=os.fstat(source_fd)
        if not stat.S_ISREG(before.st_mode):raise ValueError('Select an individual regular file')
        target_fd,name=new_stage(target.parent,'.herdr-copy-')
        part=Path(name)
        try:
            copy_mac_forks(source_fd,target_fd,include_data=True)
            os.fchmod(target_fd,stat.S_IMODE(before.st_mode)&~(stat.S_ISUID|stat.S_ISGID))
            os.utime(target_fd,ns=(before.st_atime_ns,before.st_mtime_ns))
            copy_mac_acl(source_fd,target_fd)
            check_mac_copy_source(source,source_fd,before,follow_symlinks=False)
            staged=part.lstat()
            if staged.st_nlink!=1 or staged.st_size!=before.st_size or not os.path.samestat(staged,os.fstat(target_fd)):
                raise ValueError('Temporary file was replaced')
            publish_new_file(part,target)
        except BaseException:
            with suppress(FileNotFoundError):
                if os.path.samestat(part.lstat(),os.fstat(target_fd)):
                    try:
                        part.unlink()
                    except PermissionError:
                        # The copied ACL may prevent removal after a failed publication.
                        copy_mac_acl(None,target_fd)
                        part.unlink()
            raise
        finally:
            os.close(target_fd)
            with suppress(OSError):finish_stage(part)

def copy_file(source, target):
    if os.path.lexists(target):
        raise FileExistsError(str(target))
    if sys.platform=='darwin':
        copy_mac_file(source,target)
        return
    before=revision(source)
    fd,part_name=new_stage(target.parent,'.herdr-copy-')
    part=Path(part_name)
    try:
        with os.fdopen(fd,'wb',closefd=False) as output, source.open('rb') as original:
            shutil.copyfileobj(original,output,1024*1024)
        if os.name=='nt':
            os.close(fd)
            fd=None
        if not preserve_zone(source,part):
            raise OSError('Cannot preserve the Windows security zone on the copy.')
        shutil.copystat(source,part)
        if revision(source)!=before or part.stat().st_size!=before[0]:
            raise ValueError('Source changed during copy; retry')
        publish_new_file(part,target)
    finally:
        if fd is not None:os.close(fd)
        try:
            part.unlink(missing_ok=True)
        except PermissionError:
            if os.name!='nt':raise
            # A failed publish can leave a stage with the source's read-only flag.
            part.chmod(stat.S_IWRITE)
            part.unlink()
        with suppress(OSError):finish_stage(part)
def checked_name(name):
    if not isinstance(name,str) or not name or Path(name).name!=name or name in ('.','..') or '\0' in name:
        raise ValueError('Enter a single name')
    if os.name=='nt' and re.search(WINDOWS_INVALID_LEAF,name):
        raise ValueError('Enter a valid Windows name')
    if sys.platform=='darwin' and re.search(r'[:\x00-\x1f]',name):
        raise ValueError('Enter a valid macOS name')
    return name

def create_item(directory, name, action):
    if not directory.is_absolute() or not directory.is_dir():
        raise ValueError('Choose an existing destination folder')
    target=directory/checked_name(name)
    if os.path.lexists(target):
        raise FileExistsError(str(target))
    if action=='new-folder':
        target.mkdir()
    else:
        with target.open('xb'):
            pass
    return dict(path=str(target))

FOLDER_CHANGED = 'A folder changed during the operation. Refresh and try again.'

def workspace_member(path, root, root_allowed=False):
    if not path.is_absolute() or not root.is_absolute() or '..' in path.parts or '..' in root.parts:
        raise ValueError('Choose a folder inside the workspace.')
    try:
        relative=path.relative_to(root)
    except ValueError as error:
        raise ValueError('Choose a folder inside the workspace.') from error
    if not relative.parts and not root_allowed:
        raise ValueError('The workspace root is protected.')
    if os.name=='nt' and any(re.search(WINDOWS_INVALID_LEAF,part) for part in relative.parts):
        raise ValueError('Choose a regular Windows folder.')
    return root.resolve(strict=True)/relative

def folder_info(path, parent):
    return path.lstat() if parent is None else os.stat(path.name,dir_fd=parent,follow_symlinks=False)

def pin_folder(dirs, path, forbidden=None, allow_missing=False):
    current=Path(path.anchor)
    parent=None
    info=None
    for leaf in ('',*path.parts[1:]):
        current=current/leaf
        try:
            info=folder_info(current,parent)
        except FileNotFoundError:
            if allow_missing and info is not None:return None,info
            raise
        if archive_link(info) or not stat.S_ISDIR(info.st_mode):
            raise ValueError('Choose a regular folder without symbolic links or junctions in its path.')
        if forbidden is not None and os.path.samestat(info,forbidden):
            raise ValueError('Choose a destination outside the selected folder.')
        parent=dirs.enter_context(archive_directory(current,current if parent is None else leaf,
                                                   parent,info,FOLDER_CHANGED))
    return parent,info

EDIT_LIMIT = 256 * 1024
EDIT_BOM = b'\xef\xbb\xbf'
EDIT_CONTROLS = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]')
EDIT_NEWLINES = re.compile(r'\r\n|\r|\n')


class TextEditError(ValueError):
    pass


def editable_name(path):
    name=path.name.lower()
    return name=='.env' or name.startswith('.env.') or path.suffix.lower() in ('.md','.markdown','.txt')


def edit_path(path):
    if (not isinstance(path,str) or not path or '\0' in path):
        raise TextEditError('edit_failed')
    p=Path(path)
    if not p.is_absolute() or '..' in p.parts or not editable_name(p):
        raise TextEditError('edit_failed')
    if os.name=='nt' and any(re.search(WINDOWS_INVALID_LEAF,part) for part in p.parts[1:]):
        raise TextEditError('edit_failed')
    return p


def edit_file_info(info):
    return (stat.S_ISREG(info.st_mode) and not archive_link(info) and info.st_nlink==1
            and bool(info.st_mode&0o222) and not info.st_mode&(stat.S_ISUID|stat.S_ISGID)
            and not getattr(info,'st_flags',0)
            and (os.name=='nt' or info.st_uid==os.geteuid()))


def windows_edit_open(path, access, sharing, creation, security=None):
    import msvcrt
    from ctypes import wintypes as win
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    create=kernel.CreateFileW
    create.argtypes=(win.LPCWSTR,win.DWORD,win.DWORD,ctypes.c_void_p,win.DWORD,win.DWORD,win.HANDLE)
    create.restype=win.HANDLE
    # OPEN_REPARSE_POINT keeps the initial open from following a replaced leaf.
    handle=create(str(path),access,sharing,security,creation,0x00200080,None)
    if handle==win.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return msvcrt.open_osfhandle(handle,os.O_RDWR|os.O_BINARY)
    except BaseException:
        kernel.CloseHandle.argtypes=(win.HANDLE,)
        kernel.CloseHandle(handle)
        raise


def windows_edit_owner(fd):
    import msvcrt
    from ctypes import wintypes as win
    adv=ctypes.WinDLL('advapi32',use_last_error=True)
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.GetCurrentProcess.restype=win.HANDLE
    kernel.CloseHandle.argtypes=(win.HANDLE,)
    kernel.LocalFree.argtypes=(ctypes.c_void_p,)
    adv.OpenProcessToken.argtypes=(win.HANDLE,win.DWORD,ctypes.POINTER(win.HANDLE))
    adv.GetTokenInformation.argtypes=(win.HANDLE,ctypes.c_int,ctypes.c_void_p,win.DWORD,ctypes.POINTER(win.DWORD))
    adv.GetSecurityInfo.argtypes=(win.HANDLE,ctypes.c_int,win.DWORD,*([ctypes.c_void_p]*5))
    adv.EqualSid.argtypes=(ctypes.c_void_p,ctypes.c_void_p)
    adv.ConvertSidToStringSidW.argtypes=(ctypes.c_void_p,ctypes.POINTER(win.LPWSTR))
    token=win.HANDLE()
    if not adv.OpenProcessToken(kernel.GetCurrentProcess(),8,ctypes.byref(token)):
        raise TextEditError('edit_failed')
    descriptor=ctypes.c_void_p()
    sid=ctypes.c_void_p()
    owner=win.LPWSTR()
    try:
        size=win.DWORD()
        adv.GetTokenInformation(token,1,None,0,ctypes.byref(size))  # TokenUser
        if not size.value:
            raise TextEditError('edit_failed')
        data=ctypes.create_string_buffer(size.value)
        if not adv.GetTokenInformation(token,1,data,size,ctypes.byref(size)):
            raise TextEditError('edit_failed')
        if adv.GetSecurityInfo(msvcrt.get_osfhandle(fd),1,1,ctypes.byref(sid),None,None,None,ctypes.byref(descriptor)):
            raise TextEditError('edit_failed')
        user=ctypes.c_void_p.from_buffer(data)
        if not adv.EqualSid(user,sid) or not adv.ConvertSidToStringSidW(user,ctypes.byref(owner)):
            raise TextEditError('edit_failed')
        return owner.value
    finally:
        if owner:kernel.LocalFree(owner)
        if descriptor:kernel.LocalFree(descriptor)
        kernel.CloseHandle(token)


def windows_edit_stage(path, owner):
    from ctypes import wintypes as win
    class SecurityAttributes(ctypes.Structure):
        _fields_=[('length',win.DWORD),('descriptor',ctypes.c_void_p),('inherit',win.BOOL)]

    adv=ctypes.WinDLL('advapi32',use_last_error=True)
    convert=adv.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes=(win.LPCWSTR,win.DWORD,ctypes.POINTER(ctypes.c_void_p),ctypes.c_void_p)
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.LocalFree.argtypes=(ctypes.c_void_p,)
    descriptor=ctypes.c_void_p()
    # A protected owner-only DACL avoids the destination folder's inherited access rules.
    if not convert(f'O:{owner}D:P(A;;FA;;;{owner})',1,ctypes.byref(descriptor),None):
        raise TextEditError('edit_failed')
    try:
        attributes=SecurityAttributes(ctypes.sizeof(SecurityAttributes),descriptor,False)
        return windows_edit_open(path,0xc0000000,0,1,ctypes.byref(attributes))  # CREATE_NEW
    finally:
        kernel.LocalFree(descriptor)


def windows_edit_replace(stage, path, original):
    from ctypes import wintypes as win
    replace=ctypes.WinDLL('kernel32',use_last_error=True).ReplaceFileW
    replace.argtypes=(win.LPCWSTR,win.LPCWSTR,win.LPCWSTR,win.DWORD,ctypes.c_void_p,ctypes.c_void_p)
    replace.restype=win.BOOL
    backup=stage.with_name('.herdr-edit-'+uuid.uuid4().hex+'.bak')
    # ReplaceFileW merges the original DACL and alternate streams. A backup gives us
    # the original name to restore if the filesystem aborts after moving the original.
    if not replace(str(path),str(stage),str(backup),0,None,None):
        error=ctypes.WinError(ctypes.get_last_error())
        with suppress(OSError):
            if os.path.samestat(backup.lstat(),original):rename_no_replace(backup,path)
        raise error
    if os.path.samestat(backup.lstat(),original):backup.unlink()


@contextmanager
def edit_open(p, saving=False):
    with ExitStack() as parents:
        directory,_=pin_folder(parents,p.parent)
        if not os.access(p.parent,os.W_OK|os.X_OK):
            raise TextEditError('edit_failed')
        initial=folder_info(p,directory)
        if not edit_file_info(initial):
            code='edit_conflict' if saving and (archive_link(initial) or initial.st_nlink!=1) else 'edit_failed'
            raise TextEditError(code)
        if initial.st_size>EDIT_LIMIT:
            raise TextEditError('edit_conflict' if saving else 'edit_limit')
        if os.name=='nt':
            try:
                # Sharing deletion lets ReplaceFileW drain the original while write sharing
                # is withheld so another writer cannot change its data during the save.
                fd=windows_edit_open(p,0xc0000000,5,3)
            except OSError as error:
                if saving and getattr(error,'winerror',None) in (32,33):
                    raise TextEditError('edit_conflict') from None
                raise
        else:
            fd=os.open(p.name,os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
        try:
            if not os.path.samestat(initial,os.fstat(fd)):
                raise TextEditError('edit_conflict')
            owner=windows_edit_owner(fd) if os.name=='nt' else None
            if saving and os.name!='nt':
                import fcntl
                try:
                    fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:
                    raise TextEditError('edit_conflict') from None
            yield directory,fd,owner
        finally:
            os.close(fd)


def edit_token(p, info, fd, data, revision):
    snapshot=[os.path.normcase(str(p)),revision,info.st_mode,info.st_uid,info.st_gid,
              creation_time(info,fd),hashlib.sha256(data).hexdigest()]
    return hashlib.sha256(json.dumps(snapshot).encode('ascii')).hexdigest()


def edit_snapshot(p, directory, fd):
    original=os.fstat(fd)
    selected=folder_info(p,directory)
    if (not edit_file_info(original) or not edit_file_info(selected) or original.st_size>EDIT_LIMIT
            or not os.path.samestat(original,selected)):
        raise TextEditError('edit_conflict')
    revision=document_revision(p,selected)
    with os.fdopen(fd,'rb',closefd=False) as reader:
        reader.seek(0)
        data=reader.read(EDIT_LIMIT+1)
    current=folder_info(p,directory)
    final=os.fstat(fd)
    if (not os.path.samestat(current,selected) or not edit_file_info(current)
            or (original.st_ctime_ns,original.st_mtime_ns)!=(final.st_ctime_ns,final.st_mtime_ns)
            or len(data)!=original.st_size or document_revision(p,current)!=revision):
        raise TextEditError('edit_conflict')
    return data,edit_token(p,selected,fd,data,revision),revision,selected


def edit_encoding(data):
    bom=data.startswith(EDIT_BOM)
    text=data.decode('utf-8-sig' if bom else 'utf-8')
    styles=set(EDIT_NEWLINES.findall(text))
    if EDIT_CONTROLS.search(text) or len(styles)>1:
        raise TextEditError('edit_failed')
    return text,bom,styles.pop() if styles else '\n'


def edit_preview(p):
    try:
        p=edit_path(str(p))
        with edit_open(p) as (directory,fd,_):
            data,token,revision,_=edit_snapshot(p,directory,fd)
            text,_,newline=edit_encoding(data)
        return dict(text=text.replace(newline,'\n'),editToken=token,revision=revision)
    except (OSError,ValueError):
        return None


def write_edited_text(p, directory, fd, owner, data, token):
    part=p.with_name('.herdr-edit-'+uuid.uuid4().hex+'.part')
    name=part if directory is None else part.name
    if os.name=='nt':
        staged=windows_edit_stage(part,owner)
    else:
        staged=os.open(name,os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_RDWR,0o600,dir_fd=directory)
    stage_info=None
    try:
        stage_info=os.fstat(staged)
        if sys.platform=='darwin':copy_mac_acl(None,staged)
        with os.fdopen(staged,'wb',closefd=False) as output:
            output.write(data)
        if os.name!='nt':
            if sys.platform=='darwin':copy_mac_forks(fd,staged)
            copy_file_access(staged,fd,os.fstat(fd),editing=True)
        os.fsync(staged)
        stage_info=os.fstat(staged)
        if directory is None:
            os.close(staged)
            staged=None
            # Windows may finalize the last write time when the writer closes.
            closed=folder_info(part,directory)
            if not os.path.samestat(stage_info,closed) or closed.st_size!=len(data):
                raise TextEditError('edit_failed')
            stage_info=closed
        if directory is not None and not os.path.samestat(os.fstat(directory),p.parent.lstat()):
            raise TextEditError('edit_conflict')
        _,current_token,_,original=edit_snapshot(p,directory,fd)
        if current_token!=token:
            raise TextEditError('edit_conflict')
        current=folder_info(part,directory)
        if (not os.path.samestat(stage_info,current) or current.st_nlink!=1 or archive_link(current)
                or (stage_info.st_size,stage_info.st_mtime_ns)!=(current.st_size,current.st_mtime_ns)):
            raise TextEditError('edit_failed')
        if os.name=='nt':
            windows_edit_replace(part,p,original)
        else:
            os.replace(name,p.name,src_dir_fd=directory,dst_dir_fd=directory)
        published=folder_info(p,directory)
        if not os.path.samestat(stage_info,published):
            raise TextEditError('edit_conflict')
        revision=document_revision(p,published)
        return dict(editToken=edit_token(p,published,staged,data,revision),revision=revision)
    finally:
        try:
            # Windows creates the stage with share mode zero, including on failed writes.
            # Close it before deleting and use the captured identity to guard cleanup.
            if directory is None and staged is not None:
                os.close(staged)
                staged=None
            current=folder_info(part,directory)
            if stage_info is not None and os.path.samestat(current,stage_info) and current.st_nlink==1:
                try:
                    os.unlink(name,dir_fd=directory)
                except PermissionError:
                    if sys.platform!='darwin':raise
                    copy_mac_acl(None,staged)
                    os.unlink(name,dir_fd=directory)
        except FileNotFoundError:
            pass
        finally:
            if staged is not None:os.close(staged)


def save_text(q):
    p=edit_path(q.get('path'))
    token=q.get('editToken')
    text=q.get('text')
    if not isinstance(token,str) or not re.fullmatch(r'[0-9a-f]{64}',token):
        raise TextEditError('edit_conflict')
    if not isinstance(text,str):raise TextEditError('edit_failed')
    if len(text)>2*EDIT_LIMIT:raise TextEditError('edit_limit')
    if EDIT_CONTROLS.search(text):raise TextEditError('edit_failed')
    try:
        with edit_open(p,saving=True) as (directory,fd,owner):
            data,current,_,_=edit_snapshot(p,directory,fd)
            if current!=token:raise TextEditError('edit_conflict')
            _,bom,newline=edit_encoding(data)
            raw=EDIT_NEWLINES.sub(newline,text).encode('utf-8')
            if bom:raw=EDIT_BOM+raw
            elif raw.startswith(EDIT_BOM):raise TextEditError('edit_failed')
            if len(raw)>EDIT_LIMIT:raise TextEditError('edit_limit')
            return write_edited_text(p,directory,fd,owner,raw,token)
    except TextEditError:
        raise
    except FileNotFoundError:
        raise TextEditError('edit_conflict') from None
    except (OSError,ValueError):
        raise TextEditError('edit_failed') from None

def remove_folder(path, parent, expected):
    # Each directory is opened without following links and remains pinned while its children
    # are removed. Windows directory reparse points are removed with rmdir itself.
    name=path if parent is None else path.name
    with archive_directory(path,name,parent,expected,FOLDER_CHANGED) as fd:
        with os.scandir(path if fd is None else fd) as children:
            for entry in children:
                child=path/entry.name
                info=folder_info(child,fd)
                child_name=child if fd is None else entry.name
                if archive_link(info):
                    if os.name=='nt' and info.st_file_attributes & stat.FILE_ATTRIBUTE_DIRECTORY:
                        os.rmdir(child_name)
                    else:
                        os.unlink(child_name,dir_fd=fd)
                elif stat.S_ISDIR(info.st_mode):
                    if info.st_dev!=expected.st_dev:
                        raise ValueError('Cannot permanently delete a folder containing a mounted filesystem.')
                    remove_folder(child,fd,info)
                else:
                    os.unlink(child_name,dir_fd=fd)
    if not os.path.samestat(folder_info(path,parent),expected):
        raise ValueError(FOLDER_CHANGED)
    os.rmdir(name,dir_fd=parent)

def edit_folder(q, selected):
    action=q['action']
    if action not in ('rename','move','delete'):
        raise ValueError('Choose a supported folder operation.')
    if action=='delete' and q.get('confirmed') is not True:
        raise ValueError('Confirm permanent deletion first.')
    root=Path(q['source_root'])
    source=workspace_member(selected,root)
    with ExitStack() as dirs:
        parent,parent_info=pin_folder(dirs,source.parent)
        expected=folder_info(source,parent)
        if archive_link(expected) or not stat.S_ISDIR(expected.st_mode):
            raise ValueError('Select a regular folder.')
        if os.path.samestat(expected,root.stat()):
            raise ValueError('The workspace root is protected.')
        if action=='delete':
            if expected.st_dev!=parent_info.st_dev:
                raise ValueError('Cannot permanently delete a mounted filesystem.')
            remove_folder(source,parent,expected)
            return dict(path=str(selected))
        if action=='rename':
            name=checked_name(q['name'])
            if name==source.name:return dict(path=str(selected))
            target=source.with_name(name)
            destination=parent
            requested=selected.with_name(name)
        else:
            directory=Path(q['directory'])
            folder=workspace_member(directory,Path(q.get('destination_root',root)),root_allowed=True)
            destination,destination_info=pin_folder(dirs,folder,forbidden=expected)
            if os.path.samestat(destination_info,parent_info):
                return dict(path=str(selected))
            target=folder/source.name
            requested=directory/source.name
        if not os.path.samestat(folder_info(source,parent),expected):
            raise ValueError(FOLDER_CHANGED)
        rename_no_replace(source if parent is None else source.name,
                          target if destination is None else target.name,parent,destination)
        return dict(path=str(requested))

def edit_file(q, source):
    if not source.is_absolute() or not stat.S_ISREG(source.lstat().st_mode):
        raise ValueError('Select an individual regular file')
    action=q['action']
    if action=='delete':
        if q.get('confirmed') is not True:
            raise ValueError('Confirm permanent deletion first')
        source.unlink()
        return dict(path=str(source))
    if action=='rename':
        name=checked_name(q['name'])
        if name==source.name:
            return dict(path=str(source))
        target=source.with_name(name)
    else:
        directory=Path(q['directory'])
        if not directory.is_absolute() or not directory.is_dir():
            raise ValueError('Choose an existing destination folder')
        if action=='move' and directory.resolve()==source.parent.resolve():
            return dict(path=str(source))
        target=directory/source.name
    if action=='copy':
        copy_file(source,target)
    else:
        rename_no_replace(source,target)
    return dict(path=str(target))
def finish_upload(q,target):
    action=q['action']
    split=action!='finish'
    if split and os.name=='nt':raise ValueError('Separate upload verification is unavailable on this host')
    part=stage_path(Path(q['part']))
    if part.is_symlink() or part.parent!=target.parent:raise ValueError('Invalid upload temporary file')
    fd=open_stage(part,q['identity'],os.O_RDWR if split else os.O_RDONLY,q.get('birth',0),exclusive=split)
    try:
        before=os.fstat(fd)
        if os.name=='nt':
            # Windows path and descriptor stats can report different ctime clocks.
            # Bind the name to the open file, then compare each clock to itself.
            named=part.lstat()
            if archive_link(named) or named.st_nlink!=1 or stage_identity(named)!=stage_identity(before):
                raise ValueError('Temporary file was replaced')
            named_version=document_revision(part,named)
        if before.st_size!=q['size']:raise ValueError('Upload verification failed')
        if action!='publish-upload':
            with os.fdopen(fd,'rb',closefd=False) as original:
                digest=hashlib.sha256()
                for block in iter(lambda:original.read(1048576),b''):digest.update(block)
            current=os.fstat(fd)
            if (digest.hexdigest()!=q['sha256'] or current.st_ctime_ns!=before.st_ctime_ns
                    or stage_identity(current)!=stage_identity(before)):
                raise ValueError('Upload verification failed')
        if action=='verify-upload':
            upload_verification(part,fd,before,target,q,save=True)
            return {}
        if split:upload_verification(part,fd,before,target,q,save=False)
        if sys.platform=='darwin' and q.get('quarantine') is True:set_mac_quarantine(fd)
        previous=prepare_publish(fd,target,q['overwrite'])
        staged=os.fstat(fd)
        if os.name=='nt':
            os.close(fd)
            fd=None
        else:
            named=staged
        current=part.lstat()
        if (archive_link(current) or current.st_nlink!=1 or stage_identity(current)!=stage_identity(before)
                or current.st_ctime_ns!=named.st_ctime_ns
                or (os.name=='nt' and document_revision(part,current)!=named_version)):
            raise ValueError('Temporary file was replaced')
        publish_file(part,target,q['overwrite'],previous,staged)
    finally:
        if fd is not None:os.close(fd)
    with suppress(OSError):finish_stage(part)
    return dict(path=str(target),size=before.st_size,sha256=q['sha256'])

def go(q):
    if q['action'] in ('archive-start','archive-next','archive-drop'):return archive_request(q)
    a=q['action']
    if a=='save-text':return save_text(q)
    if mac_client() and a in ARCHIVE_MAINTENANCE_ACTIONS:archive_maintenance()
    if a in ('begin','finish','verify-upload','publish-upload') and 'directory' in q:p=Path(q['directory'])/checked_name(q['name'])
    else:p=Path(q['path'])
    if a in ('new-file','new-folder'):
        return create_item(p,q['name'],a)
    if a in ('copy','move','rename','delete'):
        if q.get('is_directory') is True:return edit_folder(q,p)
        return edit_file(q,p)
    if a=='html-resource':return html_resource(p,q.get('member'),document=q.get('document') is True)
    if a=='html-resources':return html_resources(p,q['members'],q['budget'])
    if a=='note-identity':
        return note_identity(p,q)
    if a=='text':
        before=document_revision(p)
        if not p.is_file():raise ValueError('Select an individual file')
        if editable_name(p):
            result=edit_preview(p)
            if result is not None:
                if before!=result['revision']:raise ValueError('The file changed while opening. Retry.')
                return result
            try:
                text=preview_text(p)
            except UnicodeDecodeError:
                raise ValueError('Text preview requires valid UTF-8.') from None
            if text is not None and EDIT_CONTROLS.search(text):text=None
        elif p.suffix.lower() in ('.htm', '.html'):
            text = html_text(p)
        else:
            text=preview_text(p)
        if before!=document_revision(p):raise ValueError('The file changed while opening. Retry.')
        return dict(text=None if text is None or '\0' in text else text,revision=before)
    if a=='revision':
        if not p.is_file():raise ValueError('File is not available')
        return dict(revision=document_revision(p))
    # Downloaded preview chunks carry the viewer stamp. Regular transfers
    # continue to use the four values understood by existing resume records.
    stamp = document_revision if q.get('viewer') or (a in ('read','digest') and len(q['revision'])==5) else revision
    if a=='stat':
        if not p.is_file():raise ValueError('Select an individual file')
        rev=stamp(p);out=dict(size=rev[0],revision=rev)
        # Hashing a large file delays the first byte. Past the caller's limit, `digest` verifies at the end instead.
        if rev[0]<=q.get('hash_limit',rev[0]):
            out['sha256']=digest(p)
            if rev!=stamp(p):raise ValueError('Source changed; retry')
        return out
    if a=='digest':
        if stamp(p)!=q['revision']:raise ValueError('Source changed; retry')
        sha=digest(p)
        if stamp(p)!=q['revision']:raise ValueError('Source changed; retry')
        return dict(sha256=sha)
    if a=='read':
        if stamp(p)!=q['revision']:raise ValueError('Source changed; retry')
        with p.open('rb') as f:
            f.seek(q['offset']);data=f.read(max(0,min(q['length'],CHUNK)))
        if stamp(p)!=q['revision']:raise ValueError('Source changed; retry')
        return dict(data=base64.b64encode(data).decode())
    if a=='begin':
        if not p.parent.is_dir():raise ValueError('Upload folder no longer exists')
        if os.path.lexists(p) and not q['overwrite']:raise FileExistsError(str(p))
        fd,name=new_stage(p.parent,'.herdr-upload-')
        part=Path(name)
        split_finish=False
        try:
            if os.name!='nt':
                try:
                    protect_stage(part,fd,exclusive=True)
                    split_finish=True
                except OSError as error:
                    if error.errno not in UNSUPPORTED_STAGE_LOCK:raise
            return dict(part=name,identity=stage_identity(os.fstat(fd),fd),split_finish=split_finish)
        except BaseException:
            with suppress(OSError):finish_stage(part,remove=True)
            raise
        finally:os.close(fd)
    if a=='write_at':
        # Chunks sent side by side land at their own offsets; `finish` verifies the whole file.
        p=stage_path(p)
        b=base64.b64decode(q['data'],validate=True)
        if len(b)>CHUNK or q['offset']<0:raise ValueError('Upload chunk too large')
        fd=open_stage(p,q['identity'][:2],os.O_WRONLY,q['identity'][4] if len(q['identity'])>4 else 0)
        try:
            clear_upload_verification(p)
            os.lseek(fd,q['offset'],os.SEEK_SET)
            view=memoryview(b)
            while view:view=view[os.write(fd,view):]
        finally:os.close(fd)
        return {}
    if a=='write':
        p=stage_path(p)
        b=base64.b64decode(q['data'],validate=True)
        if len(b)>CHUNK:raise ValueError('Upload chunk too large')
        fd=open_stage(p,q['identity'],os.O_WRONLY|os.O_APPEND)
        with os.fdopen(fd,'ab') as f:
            if os.fstat(f.fileno()).st_size!=q['offset']:raise ValueError('Upload position mismatch')
            clear_upload_verification(p)
            f.write(b);f.flush()
        identity=stage_identity(p.stat(),p)
        return dict(size=identity[2],identity=identity)
    if a in ('finish','verify-upload','publish-upload'):return finish_upload(q,p)
    if a=='abort':
        finish_stage(stage_path(p),remove=True);return {}
    raise ValueError('Unknown file operation')

def reply(request):
    platform=MAC_CLIENT.set(request['mac_client'] is True if 'mac_client' in request else None)
    try:
        return dict(ok=True,**go(request))
    except TextEditError as error:
        return dict(ok=False,code=str(error),error=str(error))
    except FileExistsError:
        message='The destination already contains an item with this name.' if request['action'] in ('copy','move','rename','new-file','new-folder') else 'A file with this name already exists. Replace it?'
        return dict(ok=False,code='exists',error=message)
    except Exception as e:
        return dict(ok=False,code='transfer',error=str(e)[:300])
    finally:
        MAC_CLIENT.reset(platform)

if __name__=='__main__':
    print(json.dumps(reply(json.load(sys.stdin))))
