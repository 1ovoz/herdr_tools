"""Personal Files helper. Paths are argv/JSON, never interpolated shell code."""
import json
import os
import sys

def quick_revision(argv):
    """Answer a viewer's change poll for a file on this computer.

    Every open document asks every few seconds, so this runs before the heavier imports below.
    Anything unusual returns None and takes the ordinary path, which reports the error."""
    try:
        q=json.loads(argv[argv.index('--request')+1])
        job=q.get('job')
        if q.get('action')!='revision' or q.get('on'):return None
        if not isinstance(job,str) or len(job)!=32 or job.strip('0123456789abcdef'):return None
        s=os.stat(q['source'])
        if os.name=='nt':
            from file_host import document_revision
            version=document_revision(q['source'],s)
        else:
            version=(s.st_size,s.st_mtime_ns,s.st_ino,s.st_dev,s.st_ctime_ns)
        return json.dumps({'ok':True,'revision':[str(part) for part in version]})
    except (ValueError,IndexError,KeyError,TypeError,AttributeError,OSError):
        return None

if __name__=='__main__':
    quick=quick_revision(sys.argv)
    if quick is not None:
        print(quick)
        sys.exit(0)

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
import hashlib
from itertools import count
from html import escape
from html.parser import HTMLParser
import math
import ntpath
from pathlib import Path
import re
import stat
import struct
import subprocess
import tempfile
import threading
import time
import uuid
import zlib
import ctypes

import file_host
from file_host import CHUNK, WINDOWS_INVALID_LEAF
PAGE_CACHE_BYTES = 256 * 1024**2
PDF_CACHE_BYTES = 512 * 1024**2
LEGACY_CHUNK = 180 * 1024
# Bytes per call and calls in flight, tried in order. The later steps are the transports of earlier releases.
CHUNK_STEPS = ((CHUNK, 4), (1024 * 1024, 1), (LEGACY_CHUNK, 1))
HASH_LIMIT = 64 * 1024**2
# The app ends a helper after ten minutes. A transfer hands back well before that and continues in the next
# run. Whole-file verification can itself take minutes, so it only starts early in a run.
SLICE_SECONDS = 180
FINISH_WITHIN_SECONDS = 60
SLOW_CALL_SECONDS = 300
ABORT_SECONDS = 2
MAX_BATCH_CHARS = 120000

class HtmlPreview(HTMLParser):
    """Emit only native rich-text elements. Never pass source attributes to the viewer."""
    tags = set('p div blockquote pre code strong b em i u s del sub sup ul ol li h1 h2 h3 h4 h5 h6 table thead tbody tfoot tr th td'.split())
    hidden = set('head title script style template iframe object svg math noscript'.split())

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.open_tags = []
        self.skip = []
        self.elements = 0

    def handle_starttag(self, tag, attrs):
        if tag == 'body' and self.skip == ['head']:
            self.skip.clear()
        if tag in self.hidden:
            self.skip.append(tag)
        if self.skip:
            return
        self.elements += 1
        if self.elements > 3000 or len(self.open_tags) >= 64:
            raise self.LimitReached
        if tag in self.tags:
            self.parts.append(f'<{tag}>')
            self.open_tags.append(tag)
        elif tag in ('br', 'hr'):
            self.parts.append(f'<{tag}>')
        elif tag == 'img':
            self.handle_data(dict(attrs).get('alt') or '')

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip[-1]:
                self.skip.pop()
        elif tag in self.open_tags:
            while self.open_tags:
                opened = self.open_tags.pop()
                self.parts.append(f'</{opened}>')
                if opened == tag:
                    break

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(escape(data, quote=False))

    class LimitReached(Exception):
        pass

    @classmethod
    def render(cls, source):
        parser = cls()
        limited = len(source) > 100000
        try:
            parser.feed(source[:100000])
            parser.close()
        except cls.LimitReached:
            limited = True
        parser.parts.extend(f'</{tag}>' for tag in reversed(parser.open_tags))
        if limited:
            parser.parts.append('<p>Preview limit reached. Select Source to keep reading.</p>')
        return ''.join(parser.parts)


class Failure(Exception):
    def __init__(self, code, message, resume=None):
        super().__init__(message)
        self.code = code
        self.resume = resume

class Control:
    """Lets one transfer span several helper runs, and stop when its dialog asks."""
    def __init__(self, cancel_file=None, seconds=None):
        self.cancel_file=cancel_file
        self.started=time.monotonic()
        self.deadline=self.started+seconds if seconds else None
    def check(self):
        if self.cancel_file is not None and os.path.exists(self.cancel_file):
            raise Failure('cancelled','Transfer cancelled.')
    def due(self):
        return self.deadline is not None and time.monotonic()>=self.deadline
    def fresh(self):
        return self.deadline is None or time.monotonic()-self.started<FINISH_WITHIN_SECONDS

# The same packaged file handles local requests and executes on the chosen Herdr machine.
REMOTE = file_host.host_program(Path(file_host.__file__).read_text(encoding='utf8'))

class RemoteClient:
    def __init__(self, on, hc): self.on, self.hc = on, hc

    def cancellable_request(self, action, control, stop, **args):
        return self.request(action,_control=control,_stop=stop,**args)

    def request(self, action, *, _control=None, _stop=None, **args):
        request={'action':action,**args}
        if self.on is not None and (not isinstance(self.on,str) or not self.on.strip()
                or self.on.lstrip().startswith('-') or not self.on.isprintable()):
            raise Failure('connection','Invalid Herdr machine name.')
        if self.on:
            request['mac_client']=sys.platform=='darwin'
            # Whole-file hashes can take longer than a chunk.
            seconds=SLOW_CALL_SECONDS if action in ('stat','digest','finish','verify-upload','note-identity') else 60
            if action in ('html-resource','html-resources','publish-upload'):seconds=10
            bounded_abort=action in ('abort','archive-drop')
            if bounded_abort:seconds=ABORT_SECONDS
            # -I: the host's home folder is the working directory there, and must not supply modules.
            command=[self.hc,'exec','--timeout',str(seconds),'--on',self.on,'-i','python3','-I','-c',REMOTE]
            payload=json.dumps(request).encode()
            timeout=seconds if bounded_abort else seconds+15
            try:
                result=run_transfer_call(command,payload,timeout,_control,_stop)
            except subprocess.TimeoutExpired:
                raise Failure('connection','The file host did not answer in time. Check its Herdr connection.')
            if result.returncode:
                diagnostic=result.stderr.lower()
                if b'host key verification failed' in diagnostic or b'remote host identification has changed' in diagnostic:
                    raise Failure('host_key','SSH host identity could not be verified. Check the machine fingerprint before reconnecting.')
                raise Failure('connection','Cannot reach the file host. Check its Herdr connection.')
            try:value=json.loads(result.stdout)
            except ValueError:raise Failure('connection','Invalid response from the file host.')
        else:
            value=file_host.reply(request)
        if not value.get('ok'): raise Failure(value.get('code','transfer'), value.get('error','Transfer failed'))
        return value

def run_transfer_call(command,payload,timeout,control,stop):
    def check():
        if control is not None:control.check()
        if stop is not None and stop.is_set():raise Failure('connection','Transfer request stopped.')
    check()
    deadline=time.monotonic()+timeout
    flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
    with subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                          creationflags=flags) as process, ThreadPoolExecutor(max_workers=3) as pipes:
        def send():
            with suppress(BrokenPipeError), process.stdin:
                process.stdin.write(payload)
        def receive(stream,limit):
            # Read incrementally so short metadata replies don't allocate a full chunk.
            data=bytearray()
            if os.name=='posix':
                from select import select
            while True:
                # A remote helper may outlive the cancelled Core client while
                # holding an inherited pipe. Do not wait for that helper's EOF.
                if os.name=='posix' and not select([stream],[],[],0.1)[0]:
                    if process.poll() is not None and not select([stream],[],[],0)[0]:
                        return bytes(data)
                    continue
                block=stream.read1(min(65536,limit+1-len(data)))
                if not block:return bytes(data)
                data.extend(block)
                if len(data)>limit:
                    with suppress(ProcessLookupError):process.kill()
                    raise Failure('connection','File host response too large.')
        try:
            sent=pipes.submit(send)
            reply=pipes.submit(receive,process.stdout,8*1024**2)
            errors=pipes.submit(receive,process.stderr,64*1024)
            while process.poll() is None:
                check()
                remaining=deadline-time.monotonic()
                if remaining<=0:raise subprocess.TimeoutExpired(command,timeout)
                with suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=min(remaining,0.2))
            output,diagnostic=reply.result(),errors.result()
            sent.result()
            return subprocess.CompletedProcess(command,process.returncode,output,diagnostic)
        finally:
            if process.poll() is None:
                with suppress(ProcessLookupError):process.kill()

def transfer_request(client,control,action,*,stop=None,**args):
    request=getattr(client,'cancellable_request',None)
    if request is not None and client.on:return request(action,control,stop,**args)
    return client.request(action,**args)

def safe_leaf(name):
    if sys.platform=='darwin':
        try:return file_host.checked_name(name)
        except ValueError as error:raise Failure('name',str(error)) from error
    if not isinstance(name,str) or re.search(WINDOWS_INVALID_LEAF,name):
        raise Failure('name', 'This filename cannot be saved on Windows. Rename it on the server first.')
    return name

def download_leaf(name):
    if sys.platform=='darwin' and isinstance(name,str):name=name.replace(':','：')
    return safe_leaf(name)

def remote_leaf(path):
    if path.startswith('\\\\') or re.match(r'^[a-zA-Z]:[\\/]',path):
        return ntpath.basename(path.rstrip('/\\'))
    return path.rstrip('/').rsplit('/',1)[-1]

def file_revision(path):
    return tuple(file_host.document_revision(path))

def transfer_revision(path):
    s=path.stat();return (s.st_size,s.st_mtime_ns,s.st_ino)

def mark_download(path):
    if sys.platform=='darwin':
        try:file_host.set_mac_quarantine(path)
        except OSError as error:raise Failure('quarantine','Could not mark this download with macOS quarantine metadata.') from error
        return True
    try:
        with open(str(path)+':Zone.Identifier','w',encoding='ascii') as zone:
            zone.write('[ZoneTransfer]\nZoneId=3\n')
        return True
    except OSError:
        return False  # Some destination filesystems do not support Windows security zones.

def open_local_path(path):
    if sys.platform=='darwin':
        try:
            subprocess.run(['/usr/bin/open','--',str(Path(path).absolute())],check=True,capture_output=True,timeout=10)
        except (OSError,subprocess.SubprocessError) as error:
            raise Failure('open','macOS could not open this path.') from error
    elif sys.platform=='win32':os.startfile(str(path))
    else:raise Failure('open','Opening files from Herdr requires the Windows or macOS desktop.')

def open_download(result):
    path=Path(result['path'])
    if path.suffix.lower() in {'.pdf','.txt','.log','.png','.jpg','.jpeg','.gif','.bmp'} and result.get('zone_marked') is True:
        if sys.platform=='darwin':
            with suppress(OSError,Failure):
                mode=path.lstat().st_mode
                if stat.S_ISREG(mode) and not mode&0o111:
                    open_local_path(path)
                    return
        else:
            open_local_path(path)
            return
    result['message']=result.get('message','Saved.')+' Open this file manually from its destination.'

def discard(client, state):
    """Remove the staging file of a transfer that will not continue."""
    if isinstance(state,dict) and state.get('kind')=='zip':
        discard(client,state.get('transfer'))
        if state.get('token'):
            with suppress(Exception):client.request('archive-drop',token=state['token'])
        return
    if not isinstance(state,dict) or not isinstance(state.get('part'),str):return
    if state.get('kind')=='upload' and getattr(client,'on',None):
        with suppress(Exception):client.request('abort',path=state['part'])
        return
    part=Path(state['part'])
    if part.name.startswith(('.herdr-upload-','.herdr-download-')) and part.name.endswith('.part') and not part.is_symlink():
        with suppress(OSError):file_host.finish_stage(part,remove=True)

def upload(client, source, target_dir, overwrite=False, progress=None, control=None, resume=None):
    control=control or Control()
    source=Path(source)
    if not source.is_file(): raise Failure('folder','Drop individual files, not folders.')
    # The host validates the leaf using its own filesystem rules.
    destination={'directory':target_dir,'name':source.name}
    before=transfer_revision(source)
    if resume and tuple(resume.get('revision',()))!=before:
        discard(client,resume)
        raise Failure('changed','The local source changed. Retry the upload.')
    step=resume['step'] if resume else 0
    while True:
        try:
            return upload_stage(client,source,destination,overwrite,progress,control,before,step,resume)
        except Failure as error:
            if error.code!='large_chunk':raise
        step+=1;resume=None

def upload_stage(client, source, destination, overwrite, progress, control, before, step, state):
    size,workers=CHUNK_STEPS[step]
    # Several chunks in flight are written at their offsets. One at a time keeps the earlier append protocol.
    positional=workers>1
    if state:
        part,identity,offset=state['part'],state['identity'],state['offset']
        support_split=state.get('split_finish') is True
    else:
        control.check()
        started=client.request('begin',overwrite=overwrite,**destination)
        part,identity,offset=started['part'],started['identity'],0
        support_split=started.get('split_finish') is True
    split_finish=support_split and isinstance(client,RemoteClient) and bool(client.on) and os.name!='nt'
    first=offset
    total=before[0]
    digest=None if offset else hashlib.sha256()
    position=offset
    flights=[]
    stopped=threading.Event()
    publication_started=False
    def checkpoint():
        return {'kind':'upload','part':part,'identity':identity,'offset':offset,'step':step,
                'revision':list(before),'split_finish':split_finish}
    def settle(limit):
        nonlocal offset,identity
        while len(flights)>limit:
            future,end=flights.pop(0)
            written=future.result()
            if not positional:identity=written['identity']
            offset=end
            if progress:progress(offset,total)
    try:
        with source.open('rb') as stream, ThreadPoolExecutor(workers) as pool:
            stream.seek(offset)
            try:
                while not control.due():
                    control.check()
                    data=stream.read(size)
                    if not data:break
                    if digest:digest.update(data)
                    fields=dict(path=part,offset=position,data=base64.b64encode(data).decode(),identity=identity)
                    position+=len(data)
                    call=pool.submit(transfer_request,client,control,'write_at' if positional else 'write',stop=stopped,**fields)
                    flights.append((call,position))
                    settle(workers-1)
                settle(0)
            finally:
                stopped.set()
                for future,_ in flights:future.cancel()
        control.check()
        if (position<total and control.due()) or not control.fresh():
            return {'partial':True,'resume':checkpoint()}
        if before!=transfer_revision(source): raise Failure('changed','The local source changed. Retry the upload.')
        sha=digest.hexdigest() if digest else file_digest(source,control)
        if before!=transfer_revision(source): raise Failure('changed','The local source changed. Retry the upload.')
        control.check()
        fields=dict(part=part,overwrite=overwrite,size=position,sha256=sha,identity=identity[:2] if positional else identity,
                    birth=identity[4] if len(identity)>4 else 0,quarantine=bool(client.on),**destination)
        if split_finish:
            transfer_request(client,control,'verify-upload',**fields)
            if before!=transfer_revision(source):raise Failure('changed','The local source changed. Retry the upload.')
            control.check()
            # Once publication starts, collect the actual result even if Cancel is requested.
            publication_started=True
            return client.request('publish-upload',**fields)
        return client.request('finish',**fields)
    except Failure as error:
        if publication_started and error.code=='connection':
            raise Failure('connection','The connection dropped during publication. Check the destination before retrying.',
                          checkpoint()) from error
        if error.code=='connection' and positional and offset:
            # The link has carried chunks of this size, so this is an interruption: a retry continues from here.
            raise Failure('connection',str(error),checkpoint()) from error
        with suppress(Exception):client.request('abort',path=part)
        if error.code=='connection' and offset==first and step+1<len(CHUNK_STEPS):
            # Nothing of this size arrived: the transport may not carry it.
            raise Failure('large_chunk','Retry with a smaller transfer size') from error
        raise
    except BaseException:
        with suppress(Exception):client.request('abort',path=part)
        raise

def resumed_part(directory, state, prefix):
    part=Path(state['part']);offset=state['offset']
    usable=(part.parent.resolve()==Path(directory).resolve() and part.name.startswith(prefix) and part.name.endswith('.part')
            and not part.is_symlink() and part.is_file() and isinstance(offset,int) and 0<=offset<=part.stat().st_size)
    if not usable:raise Failure('transfer','This transfer can no longer continue. Start it again.')
    return part,offset

def publish_download(part, target, overwrite, private=False, keep_both=False):
    previous=None
    staged_info=None
    if os.name!='nt' and not private:
        with Path(part).open('rb') as staged:
            previous=file_host.prepare_publish(staged.fileno(),target,overwrite and not keep_both)
            if previous is not None:staged_info=os.fstat(staged.fileno())
    if keep_both:
        for number in count(1):
            candidate = target.with_name(f'{target.stem} ({number}){target.suffix}')
            if os.path.lexists(candidate):
                continue
            try:
                file_host.publish_new_file(part,candidate)
                return candidate
            except FileExistsError:
                continue  # Another download claimed this name after the check.
    try:file_host.publish_file(Path(part),target,overwrite,previous,staged_info)
    except FileExistsError:raise Failure('exists','A file with this name already exists. Replace it?')
    return target

def download(client, source, target_dir, overwrite=False, progress=None, filename=None, info=None, control=None, resume=None, private=False, keep_both=False):
    control=control or Control()
    remote=bool(getattr(client,'on',None))
    mac=sys.platform=='darwin'
    leaf=remote_leaf(source) if remote else Path(source).name
    name=download_leaf(filename or leaf)
    directory=Path(target_dir);directory.mkdir(parents=True,exist_ok=True)
    target=directory/name
    if os.path.lexists(target) and not overwrite and not keep_both: raise Failure('exists','A file with this name already exists. Replace it?',resume)
    def request(action, *, stop=None, **fields):
        if mac:return transfer_request(client,control,action,stop=stop,**fields)
        return client.request(action,**fields)
    if resume:
        part,offset=resumed_part(directory,resume,'.herdr-download-')
        info,step=resume['info'],resume['step']
    else:
        info=info or request('stat',path=source,hash_limit=HASH_LIMIT)
        fd,name_part=file_host.new_stage(directory,'.herdr-download-');os.close(fd)
        part,offset,step=Path(name_part),0,0
    total=info['size']
    digest=None if offset else hashlib.sha256()
    proven=step   # the last step that delivered data, so a retry does not stay on a smaller size it fell back to
    def state():
        return {'kind':'download','part':str(part),'offset':offset,'step':proven,'info':info,
                'directory':str(directory),'filename':name}
    def read(start,length,stop):
        result=request('read',path=source,offset=start,length=length,revision=info['revision'],stop=stop)
        block=base64.b64decode(result['data'],validate=True)
        if len(block)!=length:raise Failure('transfer','Incomplete download; retry.')
        return block
    keep=False
    pinned=None
    try:
        pinned=file_host.pin_stage(part)
        if private and mac:private_preview_permissions(pinned,0o600)
        output=part.open('r+b') if pinned is None else os.fdopen(pinned,'r+b',closefd=False)
        with output as stream, ThreadPoolExecutor(max(workers for _,workers in CHUNK_STEPS)) as pool:
            stream.truncate(offset);stream.seek(offset)
            flights=[];position=offset;received=False
            stopped=threading.Event() if mac else None
            try:
                while offset<total:
                    size,workers=CHUNK_STEPS[step]
                    try:
                        # Ranges are requested side by side and written in order.
                        while position<total and len(flights)<workers and not control.due():
                            control.check()
                            length=min(size,total-position)
                            flights.append((pool.submit(read,position,length,stopped),length));position+=length
                        if not flights:break
                        future,length=flights.pop(0)
                        block=future.result()
                    except Failure as error:
                        if stopped is not None:stopped.set()
                        for future,_ in flights:future.cancel()
                        flights=[];position=offset
                        if error.code!='connection':raise
                        if received or step+1>=len(CHUNK_STEPS):
                            if not offset:raise
                            keep=True
                            raise Failure('connection',str(error),state()) from error
                        step+=1;received=False
                        if mac:stopped=threading.Event()
                        continue
                    stream.write(block);offset+=length;received=True;proven=step
                    if digest:digest.update(block)
                    if progress:progress(offset,total)
            finally:
                if stopped is not None:stopped.set()
                for future,_ in flights:future.cancel()
        if mac:control.check()
        if offset<total or not control.fresh():
            keep=True
            return {'partial':True,'resume':state()}
        expected=info.get('sha256') or request('digest',path=source,revision=info['revision'])['sha256']
        actual=digest.hexdigest() if digest else file_digest(part,control if mac else None)
        if actual!=expected:raise Failure('hash','Download verification failed; retry.')
        marked=mark_download(part) if remote and sys.platform in ('darwin','win32') else True
        control.check()
        target=publish_download(part,target,overwrite,private,keep_both)
        return {'path':str(target),'size':offset,'sha256':actual,'zone_marked':marked}
    finally:
        if pinned is not None:os.close(pinned)
        if not keep:
            with suppress(OSError):file_host.finish_stage(part,remove=True)

def local_copy(source, target, overwrite, prefix, progress, control, resume, keep_both=False):
    """Copy between folders of this computer in one pass, without the chunk protocol used for other machines."""
    control=control or Control()
    source_info=source.stat()
    before=(source_info.st_size,source_info.st_mtime_ns,source_info.st_ino)
    if resume:
        if tuple(resume.get('revision',()))!=before:
            discard(None,resume)
            raise Failure('changed','The source changed. Retry.')
        part,offset=resumed_part(target.parent,resume,prefix)
    else:
        fd,name=file_host.new_stage(target.parent,prefix);os.close(fd)
        part,offset=Path(name),0
    digest=None if offset else hashlib.sha256()
    keep=False
    pinned=None
    try:
        pinned=file_host.pin_stage(part)
        output=part.open('r+b') if pinned is None else os.fdopen(pinned,'r+b',closefd=False)
        with output as stream, source.open('rb') as original:
            original.seek(offset);stream.truncate(offset);stream.seek(offset)
            while not control.due():
                control.check()
                block=original.read(CHUNK)
                if not block:break
                stream.write(block);offset+=len(block)
                if digest:digest.update(block)
                if progress:progress(offset,before[0])
            partial=(offset<before[0] and control.due()) or (digest is None and not control.fresh())
            if sys.platform=='darwin' and not partial and offset==before[0]:
                control.check()
                stream.flush()
                file_host.copy_mac_forks(original.fileno(),stream.fileno())
                file_host.check_mac_copy_source(source,original.fileno(),source_info)
        if partial:
            keep=True
            return {'partial':True,'resume':{'kind':'copy','part':str(part),'offset':offset,'revision':list(before),
                                             'directory':str(target.parent),'filename':target.name}}
        if before!=transfer_revision(source) or offset!=before[0]:raise Failure('changed','The source changed. Retry.')
        sha=digest.hexdigest() if digest else file_digest(part)
        control.check()
        marked=file_host.preserve_zone(source,part)
        target=publish_download(part,target,overwrite,keep_both=keep_both)
        return {'path':str(target),'size':offset,'sha256':sha,'zone_marked':marked}
    finally:
        if pinned is not None:os.close(pinned)
        if not keep:
            with suppress(OSError):file_host.finish_stage(part,remove=True)

def local_upload(source, target_dir, overwrite=False, progress=None, control=None, resume=None):
    source=Path(source)
    if not source.is_file(): raise Failure('folder','Drop individual files, not folders.')
    directory=Path(target_dir)
    if not directory.is_dir(): raise Failure('transfer','Upload folder no longer exists')
    target=directory/safe_leaf(source.name)
    if os.path.lexists(target) and not overwrite: raise Failure('exists','A file with this name already exists. Replace it?',resume)
    return local_copy(source,target,overwrite,'.herdr-upload-',progress,control,resume)

def local_download(source, target_dir, overwrite=False, progress=None, filename=None, control=None, resume=None, keep_both=False):
    source=Path(source)
    if not source.is_file(): raise Failure('transfer','Select an individual file')
    directory=Path(target_dir);directory.mkdir(parents=True,exist_ok=True)
    target=directory/download_leaf(filename or source.name)
    if os.path.lexists(target) and not overwrite and not keep_both: raise Failure('exists','A file with this name already exists. Replace it?',resume)
    return local_copy(source,target,overwrite,'.herdr-download-',progress,control,resume,keep_both)

def downloads_folder():
    if os.name=='nt':
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders') as key:
            return os.path.expandvars(winreg.QueryValueEx(key,'{374DE290-123F-4565-9164-39C4925E467B}')[0])
    return str(Path.home()/'Downloads')

MAC_SAVE_PICKER=r'''
ObjC.import('AppKit');

function run(args) {
    const options = JSON.parse(args[0]);
    const app = $.NSApplication.sharedApplication;
    app.setActivationPolicy($.NSApplicationActivationPolicyAccessory);
    // Use the directory panel so Herdr can handle existing names in its transfer dialog.
    const panel = $.NSOpenPanel.openPanel;
    panel.title = 'Download as';
    panel.prompt = 'Save';
    panel.message = 'Choose a folder and enter a filename.';
    panel.canChooseFiles = false;
    panel.canChooseDirectories = true;
    panel.canCreateDirectories = true;
    panel.directoryURL = $.NSURL.fileURLWithPath(options.directory);

    const accessory = $.NSView.alloc.initWithFrame($.NSMakeRect(0, 0, 420, 42));
    const label = $.NSTextField.labelWithString('Save As:');
    label.frame = $.NSMakeRect(12, 13, 70, 18);
    const name = $.NSTextField.alloc.initWithFrame($.NSMakeRect(82, 10, 326, 24));
    name.stringValue = options.name;
    name.accessibilityLabel = 'Save As';
    accessory.addSubview(label);
    accessory.addSubview(name);
    panel.accessoryView = accessory;
    panel.accessoryViewDisclosed = true;

    app.activateIgnoringOtherApps(true);
    if (Number(panel.runModal) !== Number($.NSModalResponseOK)) return '';
    return JSON.stringify({directory: ObjC.unwrap(panel.URL.path), name: ObjC.unwrap(name.stringValue)});
}
'''

def run_download_picker(command, control, platform, options=None, **kwargs):
    # Each picker owns its own process. Cancelling a transfer stops only that picker.
    try:
        picker=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,encoding='utf-8',**kwargs)
    except OSError as error:
        raise Failure('dialog',f'Could not start the {platform} download location picker.') from error
    with picker:
        try:
            while True:
                control.check()
                try:
                    selected,_=picker.communicate(options,timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    options=None
            control.check()
        finally:
            if picker.poll() is None:
                with suppress(ProcessLookupError):picker.kill()
                picker.communicate()
        if picker.returncode:
            raise Failure('dialog',f'Could not open the {platform} download location picker.')
    return selected

def choose_download_path(name, zip_archive=False, control=None):
    control=control or Control()
    control.check()
    try:
        suggested=download_leaf(name)
    except Failure:
        suggested='folder.zip' if zip_archive else 'download'
    options=json.dumps(dict(name=suggested,directory=downloads_folder(),zip=zip_archive))
    if sys.platform=='darwin':
        selected=run_download_picker(['/usr/bin/osascript','-l','JavaScript','-e',MAC_SAVE_PICKER,options],
                                     control,'macOS',stdin=subprocess.DEVNULL)
        if not selected.strip():return None
        try:
            value=json.loads(selected)
            directory=Path(value['directory'])
            if not directory.is_absolute() or not directory.is_dir():raise ValueError('Invalid folder')
            return directory/safe_leaf(value['name'])
        except (TypeError,ValueError,KeyError) as error:
            raise Failure('dialog','The macOS picker did not return a valid destination.') from error
    if os.name!='nt':
        raise Failure('dialog','The download location picker requires the Windows or macOS desktop.')
    # The dialog runs on the desktop host. Pass user paths as UTF-8 JSON on stdin.
    script=r'''
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$options = [Console]::In.ReadToEnd() | ConvertFrom-Json
Add-Type -AssemblyName System.Windows.Forms
$dialog = [Windows.Forms.SaveFileDialog]::new()
try {
    $dialog.Title = 'Download as'
    $dialog.FileName = $options.name
    $dialog.InitialDirectory = $options.directory
    $dialog.Filter = 'All files (*.*)|*.*'
    $dialog.AddExtension = $false
    if ($options.zip) {
        $dialog.Filter = 'ZIP archive (*.zip)|*.zip'
        $dialog.DefaultExt = 'zip'
        $dialog.AddExtension = $true
    }
    $dialog.OverwritePrompt = $false
    if ($dialog.ShowDialog() -eq [Windows.Forms.DialogResult]::OK) {
        [Console]::Write($dialog.FileName)
    }
} finally { $dialog.Dispose() }
'''
    selected=run_download_picker(
        [str(Path(os.environ['SystemRoot'])/'System32'/'WindowsPowerShell'/'v1.0'/'powershell.exe'),
         '-NoProfile','-NonInteractive','-STA','-Command',script],
        control,'Windows',options,stdin=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return Path(selected) if selected else None

def fetch(client, source, directory, **options):
    if client.on:return download(client,source,directory,**options)
    return local_download(source,directory,**options)

def download_file(client, request, progress, control, resume):
    source=request['source']
    leaf=remote_leaf(source) if client.on else Path(source).name
    control.check()
    if resume:
        target=Path(resume['directory'])/safe_leaf(resume['filename'])
    elif request.get('choose'):
        target=choose_download_path(leaf,control=control)
        if target is None:return {'cancelled':True}
    else:
        target=Path(request.get('directory') or downloads_folder())/download_leaf(leaf)
    if target.is_dir():raise Failure('folder','Choose a file as the download destination.')
    # A decision about one chosen path must never follow a new Save As selection.
    confirmed = bool(resume) or not request.get('choose')
    previous = resume or {}
    overwrite = confirmed and request.get('overwrite', previous.get('overwrite')) is True
    keep_both = confirmed and request.get('keep_both', previous.get('keep_both')) is True
    transfer = resume if resume and resume.get('part') else None
    try:
        result=fetch(client,source,target.parent,filename=target.name,overwrite=overwrite,
                     keep_both=keep_both,progress=progress,control=control,resume=transfer)
        if result.get('partial'):
            result['resume'].update(overwrite=overwrite,keep_both=keep_both)
        elif sys.platform=='darwin' and ':' in leaf:
            result['message']=f'Saved as {Path(result["path"]).name}.'
        return result
    except Failure as error:
        if error.code!='exists':
            if error.resume:error.resume.update(overwrite=overwrite,keep_both=keep_both)
            raise
        destination = error.resume or {'kind':'destination','directory':str(target.parent),'filename':target.name}
        raise Failure('exists',f'Replace the existing file at {target}?',destination) from error

def download_zip(client, source, progress, control, resume=None, overwrite=False, keep_both=False):
    leaf=remote_leaf(source) if client.on else Path(source).name
    def archive_request(action, **fields):
        if sys.platform=='darwin':return transfer_request(client,control,action,**fields)
        return client.request(action,**fields)
    if resume:
        if resume.get('kind')!='zip':raise Failure('transfer','Invalid ZIP job.')
        state=dict(resume)
        target=Path(state['directory'])/safe_leaf(state['filename'])
        if overwrite:state['overwrite']=True
        if keep_both:state['keep_both']=True
    else:
        suggestion=(leaf or 'folder')+'.zip'
        try:suggestion=download_leaf(suggestion)
        except Failure:suggestion='folder.zip'
        target=choose_download_path(suggestion,zip_archive=True,control=control)
        if target is None:return {'cancelled':True}
        if not target.suffix:target=target.with_name(target.name+'.zip')
        safe_leaf(target.name)
        state={'kind':'zip','directory':str(target.parent),'filename':target.name}
    overwrite=state.get('overwrite') is True
    keep_both=state.get('keep_both') is True
    keep=False
    try:
        control.check()
        if target.is_dir():raise Failure('folder','Choose a file as the ZIP destination.')
        if os.path.lexists(target) and not overwrite and not keep_both:
            raise Failure('exists','The ZIP destination already exists.')
        if not state.get('started'):
            token=state.setdefault('token',uuid.uuid4().hex)
            exclude='' if client.on else str(target.parent.resolve()/target.name)
            archive_request('archive-start',path=source,token=token,exclude=exclude,mac_names=sys.platform=='darwin')
            state['started']=True
            progress(0,0,'archive')
        while True:
            control.check()
            if control.due():
                keep=True
                return {'partial':True,'resume':state}
            status=archive_request('archive-next',token=state['token'])
            if status.get('ready'):break
            progress(status['done'],0,'archive')
        control.check()
        options=dict(overwrite=overwrite,keep_both=keep_both,progress=lambda done,total:progress(done,total,'download'),
                     control=control,resume=state.get('transfer'),filename=target.name)
        result=fetch(client,status['path'],target.parent,**options)
        if result.get('partial'):
            keep=True
            state['transfer']=result['resume']
            return {'partial':True,'resume':state}
        if sys.platform=='darwin' and (':' in leaf or status.get('renamed')):
            result['message']=f'Saved as {Path(result["path"]).name}.'
            renamed=status.get('renamed',0)
            if renamed==1:result['message']+=' One name was adjusted for macOS in the ZIP.'
            if renamed>1:result['message']+=f' {renamed} names were adjusted for macOS in the ZIP.'
        return result
    except Failure as error:
        if error.code in ('exists','connection'):
            keep=True
            if error.resume:state['transfer']=error.resume
            # fetch may already have removed a part which failed its final no-replace publish.
            elif state.get('transfer') and not Path(state['transfer']['part']).exists():
                state.pop('transfer')
            message=f'Replace the existing file at {target}?' if error.code=='exists' else str(error)
            raise Failure(error.code,message,state) from error
        raise
    finally:
        if not keep:discard(client,state)

def write_pdf_png(pixels, width, height, stream):
    """Encode broker-validated, fixed-length RGBA rows into a PNG."""
    from pdf_sandbox import read_bytes
    def chunk(kind,data):
        stream.write(struct.pack('>I',len(data))+kind)
        stream.write(data)
        stream.write(struct.pack('>I',zlib.crc32(data,zlib.crc32(kind))&0xffffffff))
    compressor=zlib.compressobj(1)
    stream.write(b'\x89PNG\r\n\x1a\n')
    chunk(b'IHDR',struct.pack('>IIBBBBB',width,height,8,6,0,0,0))
    for _ in range(height):
        block=compressor.compress(b'\0'+read_bytes(pixels,width*4))
        if block:chunk(b'IDAT',block)
    chunk(b'IDAT',compressor.flush())
    chunk(b'IEND',b'')

def file_digest(path,control=None):
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):
            if control is not None:control.check()
            digest.update(block)
    return digest.hexdigest()

def private_preview_permissions(fd, mode):
    # A legacy cache may contain an alias to a file outside the profile. Only repair its own inode.
    info=os.fstat(fd)
    regular=mode==0o600 and stat.S_ISREG(info.st_mode) and info.st_nlink==1
    if info.st_uid!=os.geteuid() or not (regular or mode==0o700 and stat.S_ISDIR(info.st_mode)):
        raise Failure('cache','The preview cache contains an unsafe path. Check the Herdr profile.')
    file_host.copy_mac_acl(None,fd)
    if stat.S_IMODE(info.st_mode)!=mode:os.fchmod(fd,mode)

def prepare_preview_directory(directory):
    if sys.platform!='darwin':
        directory.mkdir(parents=True,exist_ok=True)
        return
    try:
        directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:private_preview_permissions(fd,0o700)
        finally:os.close(fd)
    except OSError as error:
        raise Failure('cache','Cannot secure the preview cache directory. Check the Herdr profile.') from error

def prepare_profile_preview_cache(home, root):
    # The staged kit adds a level below data. Validate each ancestor before making its child.
    try:
        home.mkdir(parents=True,exist_ok=True)
        directory=home
        for component in root.parent.relative_to(home).parts:
            directory=directory/component
            directory.mkdir(mode=0o700,exist_ok=True)
            info=directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o022:
                raise Failure('cache','The preview cache must be in the Herdr profile data directory.')
    except OSError as error:
        raise Failure('cache','Cannot secure the preview cache directory. Check the Herdr profile.') from error
    prepare_preview_directory(root)

def preview_cached_file(path):
    if sys.platform!='darwin':return path.exists()
    try:
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        try:private_preview_permissions(fd,0o600)
        finally:os.close(fd)
    except FileNotFoundError:return False
    except OSError as error:
        raise Failure('cache','Cannot secure this preview cache file. Check the Herdr profile.') from error
    return True

def open_preview_temp(path):
    if sys.platform!='darwin':return path.open('xb')
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    try:
        private_preview_permissions(fd,0o600)
        return os.fdopen(fd,'wb')
    except BaseException:
        os.close(fd)
        raise

def prune_cache(directory, pattern, budget, keep, private=False):
    # Keep recently used assets available to open tabs. Limit directory scans to once per minute.
    now=time.time()
    marker=directory/'.last-cleanup'
    try:
        if private:
            if preview_cached_file(marker):
                if now-marker.stat().st_mtime<60:return
                marker.touch()
            else:
                with open_preview_temp(marker):pass
        else:
            if marker.exists() and now-marker.stat().st_mtime<60:return
            marker.touch()
        entries=[]
        for entry in directory.iterdir():
            if entry.name.endswith('.part') and not entry.is_symlink():
                # Left by a helper that was ended while writing.
                with suppress(OSError):
                    if now-entry.stat().st_mtime>3600:entry.unlink()
            elif re.fullmatch(pattern,entry.name) and not entry.is_symlink():
                with suppress(OSError):
                    info=entry.stat()
                    entries.append((max(info.st_atime,info.st_mtime),entry,info.st_size))
        total=sum(size for _,_,size in entries)
        for used,entry,size in sorted(entries):
            if now-used<600 or (total<=budget and now-used<7*86400):break
            if entry!=keep:
                with suppress(OSError):
                    entry.unlink()
                    total-=size
    except (OSError,Failure):
        pass

def mark_used(path):
    info=path.stat()
    os.utime(path,ns=(time.time_ns(),info.st_mtime_ns))

def macos_image_png(source, output, rect=()):
    import macos_decoder
    try:
        macos_decoder.image_png(source,output,write_pdf_png,rect)
    except ValueError as error:
        raise Failure('image','Cannot decode the image or its selected area. Check the preview limits.') from error
    except (OSError,subprocess.SubprocessError) as error:
        raise Failure('renderer','macOS image sandbox unavailable. Check the personal-files helper.') from error

def render_version(path, cache):
    stamp=file_revision(path)
    # Remote copies already include the source revision in their immutable
    # filename. Updating the access time for LRU eviction also bumps ctime.
    if (path.parent.parent==Path(cache).parent and
            ((path.parent.name=='pdf' and re.fullmatch(r'[0-9a-f]{64}\.pdf',path.name)) or
             (path.parent.name=='image-sources' and re.fullmatch(r'[0-9a-f]{64}\.img',path.name)))):
        return stamp[:4]
    return stamp

def render_image(source, cache):
    source=Path(source)
    if not stat.S_ISREG(source.stat().st_mode):
        raise Failure('image','Select a regular image file.')
    stamp=render_version(source,cache)
    if stamp[0]>128*1024**2:raise Failure('size','Image preview supports files up to 128 MiB.')
    with open(source,'rb',opener=lambda p,f:os.open(p,f|getattr(os,'O_NONBLOCK',0))) as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise Failure('image','Image source changed.')
        signature=stream.read(8)
    is_png=signature==b'\x89PNG\r\n\x1a\n'
    if not is_png and not signature.startswith(b'\xff\xd8\xff'):raise Failure('image','Expected a PNG or JPEG image.')
    identity=hashlib.sha256((str(source)+str(stamp)).encode()).hexdigest()
    prepare_preview_directory(cache)
    target=cache/(identity+'.png')
    if not preview_cached_file(target):
        # WIC runs on the Windows desktop. Never give it a URL or an executable document.
        script=r'''
$ErrorActionPreference='Stop'
[Console]::InputEncoding=[Text.UTF8Encoding]::new($false)
$q=[Console]::In.ReadToEnd() | ConvertFrom-Json
Add-Type -AssemblyName PresentationCore
$inputFile=[IO.File]::OpenRead($q.source)
try {
    $decoder=if ($q.png) {
        [Windows.Media.Imaging.PngBitmapDecoder]::new($inputFile,'DelayCreation','None')
    } else {
        [Windows.Media.Imaging.JpegBitmapDecoder]::new($inputFile,'DelayCreation','None')
    }
    $frame=$decoder.Frames[0]
    $w=$frame.PixelWidth
    $h=$frame.PixelHeight
    if ($w -lt 1 -or $h -lt 1 -or [long]$w*$h -gt 100000000) {throw 'dimensions'}
    $orientation=1
    if (!$q.png) {try {$orientation=[int]$frame.Metadata.GetQuery('/app1/ifd/{ushort=274}')} catch {}}
    $inputFile.Position=0
    $bitmap=[Windows.Media.Imaging.BitmapImage]::new()
    $bitmap.BeginInit()
    $bitmap.CacheOption='OnLoad'
    $bitmap.CreateOptions='IgnoreColorProfile'
    $bitmap.StreamSource=$inputFile
    if ($w -ge $h) {$bitmap.DecodePixelWidth=[Math]::Min(2560,$w)}
    else {$bitmap.DecodePixelHeight=[Math]::Min(2560,$h)}
    $bitmap.EndInit()
    $result=$bitmap
    if ($orientation -in 2..8) {
        $matrices=@('','', '-1,0,0,1,0,0','-1,0,0,-1,0,0','1,0,0,-1,0,0','0,1,1,0,0,0','0,1,-1,0,0,0','0,-1,-1,0,0,0','0,-1,1,0,0,0')
        $transform=[Windows.Media.MatrixTransform]::new([Windows.Media.Matrix]::Parse($matrices[$orientation]))
        $result=[Windows.Media.Imaging.TransformedBitmap]::new($bitmap,$transform)
    }
    $encoder=[Windows.Media.Imaging.PngBitmapEncoder]::new()
    $encoder.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($result))
    $outputFile=[IO.File]::Open($q.target,[IO.FileMode]::CreateNew)
    try {$encoder.Save($outputFile)} finally {$outputFile.Dispose()}
} finally {$inputFile.Dispose()}
'''
        temp=target.with_name(target.name+'.'+uuid.uuid4().hex+'.part')
        try:
            if sys.platform=='darwin':
                with open_preview_temp(temp) as output:
                    macos_image_png(source,output)
            else:
                shell=Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
                proc=subprocess.run([str(shell),'-NoProfile','-NonInteractive','-STA','-Command',script],
                                    input=json.dumps(dict(source=str(source),target=str(temp),png=is_png)).encode(),
                                    capture_output=True,timeout=35,creationflags=subprocess.CREATE_NO_WINDOW)
                if proc.returncode:raise Failure('image','Cannot decode image. Check the file and the 100-megapixel preview limit.')
            os.replace(temp,target)
        finally:temp.unlink(missing_ok=True)
    mark_used(target)
    prune_cache(cache,r'[a-f0-9]{64}\.png',PAGE_CACHE_BYTES,target,private=sys.platform=='darwin')
    with target.open('rb') as stream:
        width,height=struct.unpack('>II',stream.read(24)[16:24])
    return dict(image=str(target),width=width,height=height)

def render_pdf_pages(path, page_indexes, width, cache, include_sizes=False, include_chars=True):
    """Decode in the platform sandbox. The broker chooses every cache path and image dimension."""
    import pdf_sandbox as sandbox
    if os.name!='nt' and sys.platform!='darwin':raise Failure('renderer','PDF preview requires the Windows or macOS sandbox.')
    if not page_indexes:raise Failure('pdf','No page was requested.')
    vendor=str(Path(__file__).parent/'vendor')
    path,cache=Path(path),Path(cache)
    stamp=render_version(path,cache)
    if sys.platform == 'darwin' and stamp[0] > PDF_CACHE_BYTES:
        raise Failure('size', f'Mac PDF preview supports files up to {PDF_CACHE_BYTES // 1024**2} MiB.')
    identity=hashlib.sha256((str(path)+str(stamp)).encode()).hexdigest()
    width=max(300,min(sandbox.MAX_EDGE,int(width)))
    budget=MAX_BATCH_CHARS
    value={'pdf':str(path),'rendered':[]}
    prepare_preview_directory(cache)
    try:
        worker=sandbox.runtime(vendor)
        with sandbox.launch(worker,path) as (requests,replies):
            count,=sandbox.unpack(replies,'<i')
            if not 1<=count<=sandbox.MAX_PAGES:raise ValueError('Invalid page count')
            value['pages']=count
            requests.write(struct.pack('<?',bool(include_sizes)))
            if include_sizes:
                data=sandbox.read_bytes(replies,count*8)
                value['sizes']=[list(sandbox.page_size(pair)) for pair in struct.iter_unpack('<ff',data)]
            for position,requested in enumerate(page_indexes):
                page_index=max(0,min(count-1,int(requested)))
                wanted=include_chars[position] if isinstance(include_chars,list) else include_chars
                requests.write(struct.pack('<i',page_index))
                pw,ph=sandbox.page_size(sandbox.unpack(replies,'<ff'))
                scale=min(width/max(pw,1),sandbox.MAX_EDGE/max(ph,1))
                w=max(1,min(width,math.ceil(pw*scale)))
                h=max(1,min(sandbox.MAX_EDGE,math.ceil(ph*scale)))
                result=cache/f'{identity}-{page_index}-{w}x{h}.png'
                pixels=not preview_cached_file(result)
                requests.write(struct.pack('<ii??',w,h,pixels,bool(wanted)))
                if pixels:
                    temp=result.with_name(result.name+'.'+uuid.uuid4().hex+'.part')
                    try:
                        with open_preview_temp(temp) as stream:write_pdf_png(replies,w,h,stream)
                        os.replace(temp,result)
                    finally:temp.unlink(missing_ok=True)
                chars=sandbox.characters(replies) if wanted else []
                mark_used(result)
                value['rendered'].append(dict(image=str(result),page=page_index,width=w,height=h,chars=chars))
                budget-=len(chars)
                if budget<=0:break
            requests.write(struct.pack('<i',-1))
    except ValueError as error:
        raise Failure('pdf','Cannot decode this PDF. Check the document and its preview limits.') from error
    except (OSError,subprocess.SubprocessError) as error:
        platform_name='macOS' if sys.platform=='darwin' else 'Windows'
        raise Failure('renderer',f'{platform_name} PDF sandbox unavailable. Check the personal-files helper.') from error
    prune_cache(cache,r'[a-f0-9]{64}-\d+-(?:\d+|\d+x\d+)\.png',PAGE_CACHE_BYTES,result,private=sys.platform=='darwin')
    return value

def render_pdf(path, page_index, width, cache, include_sizes=False, include_chars=True):
    value=render_pdf_pages(path,[page_index],width,cache,include_sizes,include_chars)
    return {**value.pop('rendered')[0],**value}

def annotation_clip(home, root, request):
    relative=Path(request['image'])
    source=(home/relative).resolve(strict=True)
    frame_root=(root/'html-play-frames').resolve()
    if (relative.is_absolute() or not re.fullmatch(r'[0-9a-f]{64}\.png',source.name)
            or not (source.parent==(root/'html').resolve() or
                    source.parent.parent==frame_root and source.parent.name in tuple('012345'))):
        raise ValueError('Invalid annotation image.')
    with source.open('rb') as stream:
        header=stream.read(24)
    if header[:8]!=b'\x89PNG\r\n\x1a\n' or header[12:16]!=b'IHDR':
        raise ValueError('Invalid annotation PNG.')
    w,h=struct.unpack('>II',header[16:24])
    rect=request['pixels']
    if len(rect)!=4 or not all(type(n) is int for n in rect) or not (0<w*h<=12000000):
        raise ValueError('Invalid annotation area.')
    x,y,width,height=rect
    left,top=max(0,x),max(0,y)
    right,bottom=min(w,x+width),min(h,y+height)
    if left>=right or top>=bottom:raise ValueError('The selection is outside the image.')
    coords=[left,top,right-left,bottom-top]
    key=hashlib.sha256(json.dumps([source.name,coords]).encode()).hexdigest()
    directory=root/'annotation-clips'
    directory.mkdir(parents=True,exist_ok=True)
    target=directory/(key+'.png')
    if not target.exists():
        script="""[Console]::InputEncoding=[Text.UTF8Encoding]::new($false)
$ErrorActionPreference='Stop'
$q=([Console]::In.ReadToEnd() | ConvertFrom-Json)
Add-Type -AssemblyName System.Drawing
$image=[Drawing.Bitmap]::new([string]$q.source)
try {
    $rect=[Drawing.Rectangle]::new($q.rect[0],$q.rect[1],$q.rect[2],$q.rect[3])
    $clip=$image.Clone($rect,[Drawing.Imaging.PixelFormat]::Format32bppArgb)
    try { $clip.Save([string]$q.out,[Drawing.Imaging.ImageFormat]::Png) } finally { $clip.Dispose() }
} finally { $image.Dispose() }"""
        with tempfile.NamedTemporaryFile(dir=directory,suffix='.part',delete=False) as tmp:
            temporary=Path(tmp.name)
        try:
            if sys.platform=='darwin':
                with temporary.open('wb') as output:
                    macos_image_png(source,output,coords)
            else:
                shell=Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
                result=subprocess.run([str(shell),'-NoProfile','-NonInteractive','-Command',script],
                    input=json.dumps(dict(source=str(source),out=str(temporary),rect=coords)).encode('ascii'),
                    capture_output=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
                if result.returncode:raise ValueError('Could not export the selected image.')
            with suppress(FileExistsError):file_host.publish_new_file(temporary,target)
        finally:
            temporary.unlink(missing_ok=True)
    mark_used(target)
    prune_cache(directory,r'[0-9a-f]{64}\.png',32*1024**2,target)
    return {'path':str(target)}


def sweep_jobs(folder):
    # Progress snapshots and cancel requests of helpers that were ended before removing their own.
    limit=time.time()-86400
    with suppress(OSError):
        folder.mkdir(parents=True,exist_ok=True)
        for entry in folder.iterdir():
            with suppress(OSError):
                if not entry.is_symlink() and entry.is_file() and entry.stat().st_mtime<limit:entry.unlink()

def render_request(q, local, cache, home):
    def shown(item):
        item['image']=str(Path(item['image']).relative_to(home)).replace('\\','/')
    options=dict(include_sizes=q.get('sizes',False),include_chars=q.get('chars',True))
    pages=q.get('pages')
    if isinstance(pages,list) and pages:
        result=render_pdf_pages(local,pages[:6],q.get('width',1100),cache,**options)
        for page in result['rendered']:shown(page)
    else:
        result=render_pdf(local,q.get('page',0),q.get('width',1100),cache,**options)
        shown(result)
    return result

def note_path(root, key):
    return root/'annotations'/(hashlib.sha256(key.encode('utf8')).hexdigest()+'.json')

def stored_notes(root, request):
    key=request.get('noteKey')
    if isinstance(key,str):
        with suppress(OSError):
            path=note_path(root,key)
            info=path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size<=2:
                return False
            # Empty digest records are tiny. Avoid reading an unbounded sidecar,
            # or hashing an entire large PDF just to discover an empty list.
            if info.st_size<=512:
                with suppress(ValueError,UnicodeError,RecursionError):
                    with path.open('rb') as stream:
                        record=json.loads(stream.read(513))
                    if isinstance(record,dict) and record.get('items')==[]:
                        if not record.get('owner'):
                            return False
                        if not request.get('on') and os.name=='nt':
                            owner=file_host.document_owner(Path(request['source']))
                            return owner!=record['owner']
                        # A remote Windows owner can have a case-specific sidecar.
                        return bool(request.get('on'))
            return True
    return False

def note_location(root, client, request):
    key=request['key']
    path=note_path(root,key)
    data={'path':str(path)}
    if 'source' in request:
        source=request['source']
        native_pdf=not client.on and os.name=='nt' and Path(source).suffix.lower()=='.pdf'
        identity=client.request('note-identity',path=source,revision=request.get('revision'),
                                verifyOnly=request.get('verifyOnly') is True,
                                max_bytes=None if native_pdf else PDF_CACHE_BYTES)
        # The selected host supplies content identifiers, never local save paths.
        data['revision']=identity['revision']
        if 'digest' in identity:
            data['digest']=identity['digest']
        if identity.get('owner'):
            if not re.fullmatch('[a-f0-9]{64}',identity['owner']):
                raise Failure('file','Invalid document identity.')
            data['owner']=identity['owner']
            data['variantPath']=str(note_path(root,key+'#'+data['owner']))
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    return data

EDIT_DROP = re.compile(r'herdr-edit-[a-f0-9]{32}')


def make_edit_drop(folder):
    # Never expose the editor body through a command line. Only the current
    # user and the system should be able to access this temporary handoff.
    if os.name != 'nt' or sys.version_info >= (3, 13):
        folder.mkdir(mode=0o700)
    else:
        # On earlier Windows Python versions mkdir ignores the permission bits.
        from ctypes import wintypes as win
        class SecurityAttributes(ctypes.Structure):
            _fields_ = [('length', win.DWORD), ('descriptor', ctypes.c_void_p), ('inherit', win.BOOL)]
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        advapi = ctypes.WinDLL('advapi32', use_last_error=True)
        descriptor = ctypes.c_void_p()
        convert = advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW
        convert.argtypes = (win.LPCWSTR, win.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p)
        if not convert('D:P(A;OICI;FA;;;OW)(A;OICI;FA;;;SY)', 1, ctypes.byref(descriptor), None):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            attrs = SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)
            kernel.CreateDirectoryW.argtypes = (win.LPCWSTR, ctypes.POINTER(SecurityAttributes))
            if not kernel.CreateDirectoryW(str(folder), ctypes.byref(attrs)):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            kernel.LocalFree(descriptor)
    if not file_host.archive_owned(folder):
        raise PermissionError('Cannot protect the editor handoff.')


def remove_edit_drop(folder):
    if not EDIT_DROP.fullmatch(folder.name) or not file_host.archive_owned(folder):
        raise PermissionError('Unexpected editor handoff.')
    (folder/'body').unlink(missing_ok=True)
    folder.rmdir()


def edit_request(client, request):
    action = request['action']
    temp = Path(tempfile.gettempdir()).resolve()
    try:
        if action == 'edit-prepare':
            # Only a crash between delivery and consumption can leave a handoff.
            for old in temp.glob('herdr-edit-*'):
                with suppress(OSError):
                    if old.lstat().st_mtime < time.time()-600:
                        remove_edit_drop(old)
            ticket = uuid.uuid4().hex
            folder = temp/('herdr-edit-'+ticket)
            make_edit_drop(folder)
            return {'ticket':ticket, 'path':str(folder/'body')}
        ticket = request.get('ticket')
        if not isinstance(ticket, str) or not re.fullmatch('[a-f0-9]{32}', ticket):
            raise ValueError('Invalid ticket')
        folder = temp/('herdr-edit-'+ticket)
        if action == 'edit-discard':
            with suppress(FileNotFoundError):
                remove_edit_drop(folder)
            return {}
        if not file_host.archive_owned(folder):
            raise PermissionError('Unexpected editor handoff.')
        body = folder/'body'
        try:
            info = body.lstat()
            if file_host.archive_link(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError('Invalid editor handoff')
            with body.open('rb') as stream:
                if not os.path.samestat(info, os.fstat(stream.fileno())):
                    raise ValueError('Editor handoff changed')
                raw = stream.read(2*1024*1024+1)
        finally:
            remove_edit_drop(folder)
        if len(raw)>2*1024*1024:
            raise Failure('edit_limit','File too large.')
        data = json.loads(raw)
        if not isinstance(data,dict):
            raise ValueError('Invalid editor handoff')
        if action == 'edit-take':
            if data.get('kind')!='tab-draft' or not isinstance(data.get('data'),dict):
                raise ValueError('Invalid tab draft')
            return {'data':data['data']}
        if 'kind' in data:
            raise ValueError('Invalid save handoff')
        if not isinstance(data['text'],str) or not isinstance(data['editToken'],str):
            raise ValueError('Invalid editor handoff')
        if len(data['text'].encode('utf8'))>256*1024:
            raise Failure('edit_limit','File too large.')
        saved = client.request('save-text',path=request['source'],text=data['text'],editToken=data['editToken'])
        return {'revision':list(map(str,saved['revision'])), 'editToken':saved['editToken']}
    except Exception as exc:
        if isinstance(exc,Failure) and exc.code=='edit_conflict':
            raise Failure('edit_conflict','The file changed. Your edits are still open.') from None
        if isinstance(exc,Failure) and exc.code=='edit_limit':
            raise Failure('edit_limit','File too large.') from None
        if action == 'edit-take':
            raise Failure('edit_failed','Could not retrieve the tab draft.') from None
        raise Failure('edit_failed','Could not save the file. Check the file before retrying.') from None


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--hc',required=True);parser.add_argument('--home',required=True);parser.add_argument('--request',required=True)
    args=parser.parse_args();q=json.loads(args.request)
    home=Path(args.home)
    root=home/'data'/'personal-files'
    job=q.get('job','')
    if not re.fullmatch('[a-f0-9]{32}',job):raise Failure('job','Invalid file job')
    action=q['action']
    mac_preview=sys.platform=='darwin' and action in ('preview','image','render')
    if mac_preview:
        prepare_profile_preview_cache(home,root)
    else:
        root.mkdir(parents=True,exist_ok=True)
    jobs=root/'jobs'
    progress_path=jobs/(job+'.json')
    progress_temp=progress_path.with_suffix('.tmp')
    cancel_file=jobs/(job+'.cancel')
    def progress(done,total,phase=None):
        # A Windows reader can briefly prevent replacing the progress snapshot.
        with suppress(OSError):
            progress_path.parent.mkdir(exist_ok=True)
            snapshot={'done':done,'total':total}
            if phase:snapshot['phase']=phase
            progress_temp.write_text(json.dumps(snapshot),encoding='utf8')
            os.replace(progress_temp,progress_path)
    client=RemoteClient(q.get('on'),args.hc)
    control=Control(cancel_file,SLICE_SECONDS)
    resume=q.get('resume')
    if isinstance(resume,str):resume=json.loads(resume)
    unfinished=False
    try:
        if action=='revision':
            result=client.request('revision',path=q['source']) if q.get('on') else {'revision':list(file_revision(Path(q['source'])))}
            result['revision']=[str(number) for number in result['revision']]
        elif action in ('edit-prepare','edit-discard','edit-take','save-text'):
            result=edit_request(client,q)
        elif action=='annotation-store':
            result=note_location(root,client,q)
        elif action=='annotation-clip':
            result=annotation_clip(Path(args.home),root,q)
        elif action=='text':
            result=client.request('text',path=q['source'])
            if Path(q['source']).suffix.lower() in ('.htm', '.html') and result['text'] is not None:
                result['html'] = HtmlPreview.render(result['text'])
            result['revision']=[str(number) for number in result['revision']]
            result['hasAnnotations']=stored_notes(root,q)
        elif action=='upload':
            sweep_jobs(jobs)
            options=dict(overwrite=q.get('overwrite',False),progress=progress,control=control,resume=resume)
            if q.get('on'):result=upload(client,q['source'],q['directory'],**options)
            else:result=local_upload(q['source'],q['directory'],**options)
        elif action in ('new-file','new-folder'):result=client.request(action,path=q['directory'],name=q['name'])
        elif action in ('copy','move','rename','delete'):
            fields={'path':q['source']}
            if q.get('is_directory') is True:
                fields.update(is_directory=True,source_root=q['source_root'])
                if 'destination_root' in q:fields['destination_root']=q['destination_root']
            if action in ('copy','move'):fields['directory']=q['directory']
            if action=='rename':fields['name']=q['name']
            if action=='delete':fields['confirmed']=q.get('confirmed')
            result=client.request(action,**fields)
        elif action=='download-zip':
            sweep_jobs(jobs)
            result=download_zip(client,q['source'],progress,control,resume,q.get('overwrite') is True,q.get('keep_both') is True)
        elif action=='download':
            sweep_jobs(jobs)
            result=download_file(client,q,progress,control,resume)
            if q.get('open') and not result.get('cancelled') and not result.get('partial'):open_download(result)
        elif action=='discard':
            discard(client,resume);result={}
        elif action in ('html-preview','html-open','html-play'):
            import html_preview
            if action=='html-open':
                html_preview.open_document(client,q['source'],root)
                result={}
            elif action=='html-play':
                result=html_preview.play(client,q,root)
            else:
                result=html_preview.render(client,q['source'],q.get('width',900),q.get('height',700),root/'html')
            if 'image' in result:
                path=Path(result['image'])
                mark_used(path)
                if action=='html-preview':
                    prune_cache(path.parent,r'[a-f0-9]{64}\.png',PAGE_CACHE_BYTES,path)
                result['image']=path.relative_to(args.home).as_posix()
        elif action in ('preview','image'):
            if q.get('on'):
                # The cached copy is named after the file's revision, so opening it again hashes neither side.
                info=client.request('stat',path=q['source'],hash_limit=0,viewer=True)
                limit=128*1024**2 if action=='image' else PDF_CACHE_BYTES
                if info['size']>limit:
                    raise Failure('size',f'Remote preview limit is {limit//1024**2} MiB. Download the file to open it locally.')
                identity=hashlib.sha256(json.dumps([q['on'],q['source'],info['revision']]).encode()).hexdigest()
                local=root/'image-sources'/(identity+'.img') if action=='image' else root/'pdf'/(identity+'.pdf')
                if mac_preview:prepare_preview_directory(local.parent)
                if not preview_cached_file(local):
                    try:
                        # Verified against the host's hash before it takes its cache name.
                        download(client,q['source'],str(local.parent),progress=progress,filename=local.name,info=info,private=True)
                    except Failure as error:
                        if error.code!='exists':raise
                    if mac_preview and not preview_cached_file(local):
                        raise Failure('cache_miss','Remote preview cache expired.')
                mark_used(local)
                prune_cache(local.parent,r'[a-f0-9]{64}\.(?:pdf|img)',PDF_CACHE_BYTES,local,private=mac_preview)
                revision=info['revision']
            else:
                local=Path(q['source'])
                revision=file_revision(local)
            if action=='image':
                result=render_image(local,root/'images')
                result['image']=str(Path(result['image']).relative_to(args.home)).replace('\\','/')
            else:
                result=render_request(q,local,root/'pages',args.home)
            if not q.get('on') and revision!=file_revision(local):raise Failure('changed','File changed while opening')
            result['revision']=[str(number) for number in revision]
            if action=='preview':
                result['hasAnnotations']=stored_notes(root,q)
        elif action=='render':
            if mac_preview:
                pdf_directory=root/'pdf'
                requested=Path(q['source'])
                if (requested.parent.resolve()!=root.resolve()/'pdf'
                        or not re.fullmatch(r'[a-f0-9]{64}\.pdf',requested.name)):
                    raise Failure('pdf','Invalid PDF cache path')
                prepare_preview_directory(pdf_directory)
                local=pdf_directory/requested.name
                if not preview_cached_file(local):raise Failure('cache_miss','Remote preview cache expired.')
            else:
                local=Path(q['source']).resolve()
                allowed=(root/'pdf').resolve()
                if not local.is_relative_to(allowed):raise Failure('pdf','Invalid PDF cache path')
                if not local.is_file():raise Failure('cache_miss','Remote preview cache expired.')
            mark_used(local)
            result=render_request(q,local,root/'pages',args.home)
        elif action=='folder':
            folder=q.get('directory') or downloads_folder()
            if not os.path.isdir(folder):raise Failure('folder','This folder is not available.')
            open_local_path(folder);result={}
        else:raise Failure('action','Unknown Files action')
        unfinished=bool(result.get('partial'))
        # The UI echoes this state. Keep native file IDs and nanosecond timestamps out of JS numbers.
        if result.get('resume') is not None:
            result['resume']=json.dumps(result['resume'],separators=(',',':'))
    except Failure as error:
        if error.code == 'cancelled' and resume and not (action=='download-zip' and sys.platform=='darwin'):
            discard(client,resume)
        raise
    finally:
        # A transfer that continues in the next run keeps its progress on screen.
        if not unfinished:
            for leftover in (progress_temp,progress_path,cancel_file):
                with suppress(OSError):
                    leftover.unlink(missing_ok=True)
    print(json.dumps({'ok':True,**result},ensure_ascii=False,separators=(',',':')))

if __name__=='__main__':
    try:main()
    except Exception as e:
        print(json.dumps({'ok':False,'code':getattr(e,'code','error'),'error':str(e)[:300],
                          **({'resume':json.dumps(e.resume,separators=(',',':'))} if getattr(e,'resume',None) else {})},ensure_ascii=False))
