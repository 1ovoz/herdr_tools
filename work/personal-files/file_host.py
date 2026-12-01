import base64,ctypes,errno,hashlib,json,os,re,shutil,sys,tempfile,stat,time
import zipfile
import zlib
from contextlib import ExitStack, closing, contextmanager, suppress
from pathlib import Path
# Windows also reserves device names with extensions, spaces, and superscript digits.
WINDOWS_INVALID_LEAF = (
    r'(?i)^$|[\x00-\x1f<>:"/\\|?*]|[ .]$|'
    r'^(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]) *(?:\.|$)'
)

# One call carries one chunk. herdr-core accepts at most 8 MB piped in or out, base64 included.
CHUNK = 4 * 1024 * 1024
STALE_STAGE_SECONDS = 24 * 3600
# ZipFile keeps an in-memory central directory. Bound both the member count and long path names.
ARCHIVE_SLICE_BYTES = 32 * 1024**2
ARCHIVE_SLICE_SECONDS = 1.5
ARCHIVE_MAX_ENTRIES = 100_000
ARCHIVE_MAX_NAME_BYTES = 16 * 1024**2

def host_program(source):
    # hc passes the command through the Windows process command line. Keep source and paths
    # off that command line as plain text and stay well below its 32K-character limit.
    packed=base64.b64encode(zlib.compress(source.encode('utf8'))).decode('ascii')
    return f"import base64,zlib\nexec(zlib.decompress(base64.b64decode('{packed}')))"

def archive_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT)

@contextmanager
def archive_directory(path, name, parent_fd, expected):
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
                raise ValueError('A folder changed while creating the ZIP. Retry.')
            yield None
        finally:
            kernel.CloseHandle(wintypes.HANDLE(handle))
    else:
        fd=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent_fd)
        try:
            if not os.path.samestat(expected,os.fstat(fd)):
                raise ValueError('A folder changed while creating the ZIP. Retry.')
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

def queue_member(db, state, member):
    if re.search(WINDOWS_INVALID_LEAF,member.rsplit('/',1)[-1]):
        raise ValueError('A name in this folder cannot be safely extracted on Windows: '+member)
    state['entries']+=1
    state['names']+=len(member.encode('utf8'))+1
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
                or (path.parent==work.parent and re.fullmatch(r'\.herdr-archive-[a-f0-9]{32}',path.name))):
            if state.get('file') or path==source:
                raise ValueError('The source changed while creating the ZIP. Retry.')
            return True
        if directory and state.get('file'):raise ValueError('A file changed while creating the ZIP. Retry.')
        folded=member.casefold()
        if db.execute('SELECT 1 FROM members WHERE folded=?',(folded,)).fetchone():
            raise ValueError('Names in this folder would collide when extracted on Windows: '+member)
        item=zip_entry(member,directory,info.st_mtime)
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
    return True

def finish_archive(db, output):
    # The local headers and deflate streams are already complete. ZipFile writes the standard
    # central directory and ZIP64 end records at the current position of this open stream.
    with zipfile.ZipFile(output,'w') as bundle:
        for name,header,size,packed,crc,directory,stamp in db.execute(
                'SELECT name,header,size,packed,crc,directory,stamp FROM members WHERE header IS NOT NULL ORDER BY id'):
            item=zip_entry(name,directory,stamp)
            item.header_offset,item.file_size,item.compress_size,item.CRC=header,size,packed,crc
            if size*1.05>zipfile.ZIP64_LIMIT:item.extract_version=item.create_version=45
            bundle.filelist.append(item)

def archive_next(db, state, work):
    path=work/'folder.zip'
    if not state.get('ready'):
        deadline=time.monotonic()+ARCHIVE_SLICE_SECONDS
        byte_limit=state['done']+ARCHIVE_SLICE_BYTES
        with path.open('r+b') as output:
            # SQLite commits the input position, output offset and CRC together. Replay any
            # uncommitted suffix after an interrupted host call, including a partially written index.
            output.seek(state['end'])
            output.truncate()
            while True:
                row=db.execute('SELECT name FROM members WHERE id=?',(state['next'],)).fetchone()
                if row is None:
                    finish_archive(db,output)
                    state['ready']=True
                    break
                if write_member(db,state,output,row[0],work,deadline,byte_limit):state['next']+=1
                if state['done']>=byte_limit or time.monotonic()>=deadline:break
            state['end']=output.tell()
        db.execute('UPDATE job SET state=?',(json.dumps(state),))
    result={'done':state['done']}
    if state.get('ready'):result.update(ready=True,path=str(path))
    return result

def clean_archive(work):
    for name in ('queue-journal','queue','folder.zip','lease'):
        with suppress(OSError):(work/name).unlink(missing_ok=True)
    with suppress(OSError):work.rmdir()

def archive_owned(work):
    info=work.lstat()
    return (stat.S_ISDIR(info.st_mode) and not archive_link(info)
            and (not hasattr(os,'geteuid') or (info.st_uid==os.geteuid() and not info.st_mode&0o077)))

def archive_request(q):
    import sqlite3
    token=q['token']
    if not isinstance(token,str) or not re.fullmatch('[a-f0-9]{32}',token):raise ValueError('Invalid ZIP job.')
    temp=Path(tempfile.gettempdir()).resolve()
    work=temp/('.herdr-archive-'+token)
    if q['action']=='archive-start' and not os.path.lexists(work):
        source=Path(q['path'])
        if not source.is_absolute():raise ValueError('Select an absolute folder path.')
        source=source.parent.resolve()/source.name
        info=source.lstat()
        if archive_link(info) or not stat.S_ISDIR(info.st_mode):raise ValueError('Select a regular folder.')
        for old in temp.glob('.herdr-archive-*'):
            with suppress(OSError):
                if archive_owned(old):
                    lease=old/'lease'
                    last_used=lease.stat().st_mtime if lease.exists() else old.stat().st_mtime
                    if time.time()-last_used>STALE_STAGE_SECONDS:clean_archive(old)
        work.mkdir(mode=0o700)
        try:
            (work/'lease').touch()
            (work/'folder.zip').touch()
            state=dict(source=str(source),exclude=q.get('exclude',''),next=1,done=0,end=0,entries=0,names=0)
            with closing(sqlite3.connect(work/'queue')) as db, db:
                db.execute('CREATE TABLE job (state TEXT)')
                db.execute('CREATE TABLE members (id INTEGER PRIMARY KEY, name TEXT, header INTEGER, '
                           'size INTEGER, packed INTEGER, crc INTEGER, directory INTEGER, stamp REAL, folded TEXT UNIQUE)')
                queue_member(db,state,source.name or 'folder')
                db.execute('INSERT INTO job VALUES (?)',(json.dumps(state),))
        except BaseException:
            clean_archive(work)
            raise
        return {}
    if not archive_owned(work):raise ValueError('ZIP temporary folder is no longer available.')
    os.utime(work/'lease',None)
    with closing(sqlite3.connect(work/'queue',timeout=30)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        if q['action']=='archive-next':
            state=json.loads(db.execute('SELECT state FROM job').fetchone()[0])
            return archive_next(db,state,work)
    if q['action']=='archive-drop':clean_archive(work)
    return {}

def revision(p):
    s=p.stat()
    return [s.st_size,s.st_mtime_ns,s.st_ino,s.st_dev]
def html_resource(source, member):
    # member is relative to the selected HTML file's folder, on the source machine.
    if source.suffix.lower() not in ('.htm', '.html'):
        raise ValueError('Select an HTML file.')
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
    return dict(data=base64.b64encode(data).decode('ascii'),
                revision=[before.st_size, before.st_mtime_ns, before.st_ino, before.st_dev])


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


def digest(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1048576),b''):h.update(b)
    return h.hexdigest()
def creation_time(info,path=None):
    birth=getattr(info,'st_birthtime_ns',0)
    if birth:return birth
    if os.name=='nt':return info.st_ctime_ns  # Before Python 3.12, Windows exposed creation through st_ctime.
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
def open_stage(p,expected,flags,birth=0):
    # `expected` is a whole identity, or only its device and inode when chunks arrive out of order.
    if p.is_symlink():raise ValueError('Temporary file was replaced')
    fd=os.open(p,flags|getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_BINARY',0))
    s=os.fstat(fd)
    mine=not hasattr(os,'geteuid') or s.st_uid==os.geteuid()
    seen=stage_identity(s,fd)
    previous=list(expected)
    if len(previous)==5 and previous[-1]==0:previous.pop()  # Old Linux resume data had no creation time.
    if (not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or not mine or len(previous)<2 or
            seen[:len(previous)]!=previous or (birth and birth!=seen[-1])):
        os.close(fd);raise ValueError('Temporary file was replaced')
    return fd
def default_mode():
    mask=os.umask(0);os.umask(mask)
    return 0o666&~mask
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
            if not sys.platform.startswith('linux') or not hasattr(os,'listxattr'):
                raise ValueError('Cannot verify the existing access controls on this host.')
            with os.fdopen(os.open(target,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as current:
                original=current.fileno()
                if not os.path.samestat(old,os.fstat(original)):
                    raise ValueError('Destination changed; retry.')
                existing=os.listxattr(original)
                if 'security.capability' in existing:
                    raise ValueError('Cannot replace a file with Linux capabilities.')
                staged=os.fstat(fd)
                if (staged.st_uid,staged.st_gid)!=(old.st_uid,old.st_gid):
                    os.fchown(fd,old.st_uid,old.st_gid)
                os.fchmod(fd,old.st_mode & 0o777)
                attrs=set(existing)|set(os.listxattr(fd))
                for name in attrs:
                    if name=='security.selinux' or ('acl' in name.lower() and name.startswith(('system.','security.','trusted.'))):
                        if name in existing:
                            value=os.getxattr(original,name)
                            if name not in os.listxattr(fd) or os.getxattr(fd,name)!=value:
                                os.setxattr(fd,name,value)
                        else:
                            os.removexattr(fd,name)
                if old.st_ctime_ns!=target.lstat().st_ctime_ns or not os.path.samestat(old,target.lstat()):
                    raise ValueError('Destination changed; retry.')
            return
    os.fchmod(fd,default_mode())

def stage_registry():
    # Keep ownership records outside the user's transfer destinations.
    import sqlite3
    uid=str(os.geteuid()) if hasattr(os,'geteuid') else 'user'
    directory=Path(tempfile.gettempdir())/('herdr-transfer-records-'+uid)
    directory.mkdir(mode=0o700,exist_ok=True)
    info=directory.lstat()
    if archive_link(info) or not stat.S_ISDIR(info.st_mode) or (os.name!='nt' and
            (info.st_uid!=os.geteuid() or info.st_mode & 0o077)):
        raise OSError('Unsafe temporary records directory.')
    db=sqlite3.connect(directory/'stages.sqlite3')
    try:
        db.execute('CREATE TABLE IF NOT EXISTS stages (folder TEXT, name TEXT, identity TEXT NOT NULL, PRIMARY KEY(folder,name))')
    except BaseException:
        db.close()
        raise
    return db

def record_identity(info,path):
    return json.dumps([info.st_dev,info.st_ino,creation_time(info,path),info.st_uid])

def new_stage(folder,prefix):
    sweep_stale(folder)
    fd,name=tempfile.mkstemp(prefix=prefix,suffix='.part',dir=folder)
    try:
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

def stage_path(p):
    if not p.name.startswith('.herdr-upload-') or not p.name.endswith('.part'):
        raise ValueError('Invalid temporary upload')
    return p
def rename_no_replace(source, target):
    try:
        if os.name=='nt':
            os.rename(source,target)
        elif sys.platform.startswith('linux'):
            # renameat2 with RENAME_NOREPLACE makes the move atomic without clobbering.
            rename=getattr(ctypes.CDLL(None,use_errno=True),'renameat2',None)
            if rename is None:
                raise ValueError('This server does not support moving files without overwriting')
            rename.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
            if rename(-100,os.fsencode(source),-100,os.fsencode(target),1)!=0:
                code=ctypes.get_errno()
                raise OSError(code,os.strerror(code))
        else:
            raise ValueError('Moving files is supported on Windows and Linux hosts')
    except OSError as error:
        if error.errno==errno.EXDEV:
            raise ValueError('The destination is on a different filesystem') from error
        if error.errno in (errno.ENOSYS,errno.EOPNOTSUPP):
            raise ValueError('This filesystem does not support moving files without overwriting') from error
        raise
def publish_new_file(part, target):
    if os.name=='nt':
        os.rename(part,target)
    else:
        os.link(part,target)
        part.unlink()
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

def copy_file(source, target):
    if os.path.lexists(target):
        raise FileExistsError(str(target))
    before=revision(source)
    fd,part_name=new_stage(target.parent,'.herdr-copy-')
    part=Path(part_name)
    try:
        with os.fdopen(fd,'wb') as output, source.open('rb') as original:
            shutil.copyfileobj(original,output,1024*1024)
        if not preserve_zone(source,part):
            raise OSError('Cannot preserve the Windows security zone on the copy.')
        shutil.copystat(source,part)
        if revision(source)!=before or part.stat().st_size!=before[0]:
            raise ValueError('Source changed during copy; retry')
        publish_new_file(part,target)
    finally:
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
def go(q):
    if q['action'] in ('archive-start','archive-next','archive-drop'):return archive_request(q)
    a=q['action'];p=Path(q['path'])
    if a in ('new-file','new-folder'):
        return create_item(p,q['name'],a)
    if a in ('copy','move','rename','delete'):
        return edit_file(q,p)
    if a=='html-resource':return html_resource(p,q['member'])
    if a=='html-resources':return html_resources(p,q['members'],q['budget'])
    if a=='text':
        before=revision(p)
        if not p.is_file():raise ValueError('Select an individual file')
        if p.suffix.lower() in ('.htm', '.html'):
            text = html_text(p)
        else:
            with p.open(encoding='utf-8-sig') as stream:
                text=stream.read(400001)
        if before!=revision(p):raise ValueError('The file changed while opening. Retry.')
        return dict(text=None if '\0' in text else text,revision=before)
    if a=='revision':
        if not p.is_file():raise ValueError('File is not available')
        return dict(revision=revision(p))
    if a=='stat':
        if not p.is_file():raise ValueError('Select an individual file')
        rev=revision(p);out=dict(size=rev[0],revision=rev)
        # Hashing a large file delays the first byte. Past the caller's limit, `digest` verifies at the end instead.
        if rev[0]<=q.get('hash_limit',rev[0]):
            out['sha256']=digest(p)
            if rev!=revision(p):raise ValueError('Source changed; retry')
        return out
    if a=='digest':
        if revision(p)!=q['revision']:raise ValueError('Source changed; retry')
        sha=digest(p)
        if revision(p)!=q['revision']:raise ValueError('Source changed; retry')
        return dict(sha256=sha)
    if a=='read':
        if revision(p)!=q['revision']:raise ValueError('Source changed; retry')
        with p.open('rb') as f:
            f.seek(q['offset']);data=f.read(max(0,min(q['length'],CHUNK)))
        if revision(p)!=q['revision']:raise ValueError('Source changed; retry')
        return dict(data=base64.b64encode(data).decode())
    if a=='begin':
        if not p.parent.is_dir():raise ValueError('Upload folder no longer exists')
        if os.path.lexists(p) and not q['overwrite']:raise FileExistsError(str(p))
        fd,part=new_stage(p.parent,'.herdr-upload-');os.close(fd)
        return dict(part=part,identity=stage_identity(os.stat(part),part))
    if a=='write_at':
        # Chunks sent side by side land at their own offsets; `finish` verifies the whole file.
        p=stage_path(p)
        b=base64.b64decode(q['data'],validate=True)
        if len(b)>CHUNK or q['offset']<0:raise ValueError('Upload chunk too large')
        fd=open_stage(p,q['identity'][:2],os.O_WRONLY,q['identity'][4] if len(q['identity'])>4 else 0)
        try:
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
            f.write(b);f.flush()
        identity=stage_identity(p.stat(),p)
        return dict(size=identity[2],identity=identity)
    if a=='finish':
        part=stage_path(Path(q['part']))
        if part.is_symlink() or part.parent!=p.parent:raise ValueError('Invalid upload temporary file')
        fd=open_stage(part,q['identity'],os.O_RDONLY,q.get('birth',0))
        with os.fdopen(fd,'rb') as f:
            seen=stage_identity(os.fstat(f.fileno()))
            h=hashlib.sha256()
            for block in iter(lambda:f.read(1048576),b''):h.update(block)
            if seen[2]!=q['size'] or h.hexdigest()!=q['sha256']:raise ValueError('Upload verification failed')
            prepare_publish(f.fileno(),p,q['overwrite'])
        if stage_identity(part.stat())!=seen:raise ValueError('Temporary file was replaced')
        if q['overwrite']:os.replace(part,p)
        else:publish_new_file(part,p)
        with suppress(OSError):finish_stage(part)
        return dict(path=str(p),size=p.stat().st_size,sha256=q['sha256'])
    if a=='abort':
        finish_stage(stage_path(p),remove=True);return {}
    raise ValueError('Unknown file operation')

def reply(request):
    try:
        return dict(ok=True,**go(request))
    except FileExistsError:
        message='The destination already contains an item with this name.' if request['action'] in ('copy','move','rename','new-file','new-folder') else 'A file with this name already exists. Replace it?'
        return dict(ok=False,code='exists',error=message)
    except Exception as e:
        return dict(ok=False,code='transfer',error=str(e)[:300])

if __name__=='__main__':
    print(json.dumps(reply(json.load(sys.stdin))))
