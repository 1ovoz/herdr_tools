import base64
from contextlib import closing
import errno
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import file_host


@unittest.skipIf(os.name=='nt', 'Tests for POSIX hosts selected by a Mac client')
class MacHostChanges(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home=Path(temporary.name).resolve()
        self.tmp=self.home/'temporary'
        self.tmp.mkdir()
        self.target=self.home/'target'
        self.target.mkdir()
        self.settings={'TMPDIR':str(self.tmp),'XDG_STATE_HOME':str(self.home/'state')}
        for change in (patch.dict(os.environ,self.settings),patch.object(tempfile,'tempdir',str(self.tmp))):
            change.start()
            self.addCleanup(change.stop)

    def request(self, action, mac_client=True, **fields):
        return file_host.reply(dict(action=action,mac_client=mac_client,**fields))

    def test_private_registry_survives_a_replaced_host_temp_directory(self):
        blocked=self.tmp/f'herdr-transfer-records-{os.geteuid()}'
        blocked.mkdir()
        blocked.chmod(0o755)
        target=self.target/'file'
        started=self.request('begin',path=str(target),overwrite=False)
        self.assertTrue(started['ok'],started)
        part=Path(started['part'])
        self.assertTrue(part.is_file())
        fresh=self.home/'fresh temp after restart'
        fresh.mkdir()
        with patch.object(tempfile,'tempdir',str(fresh)):
            self.assertTrue(self.request('abort',path=str(part))['ok'])
        self.assertFalse(part.exists())
        self.assertEqual(list(blocked.iterdir()),[])

    def check_previous_protocol_verification(self, migrate_before_verification):
        host=file_host.host_program(Path(file_host.__file__).read_text(encoding='utf8'))
        def request(action, mac_client, **fields):
            result=subprocess.run([sys.executable,'-I','-c',host],text=True,capture_output=True,check=True,
                                  input=json.dumps(dict(action=action,mac_client=mac_client,**fields)))
            value=json.loads(result.stdout)
            self.assertTrue(value['ok'],value)
            return value
        target=self.target/'file'
        started=request('begin',False,path=str(target),overwrite=False)
        if migrate_before_verification:
            request('abort',True,path=str(self.target/'.herdr-upload-not-present.part'))
        content=b'checked before restart'
        request('write_at',False,path=started['part'],identity=started['identity'],offset=0,
                data=base64.b64encode(content).decode())
        finish=dict(path=str(target),part=started['part'],identity=started['identity'][:2],
                    birth=started['identity'][4],size=len(content),sha256=hashlib.sha256(content).hexdigest(),
                    overwrite=False)
        request('verify-upload',False,**finish)
        self.assertFalse(self.request('publish-upload',**dict(finish,sha256='0'*64))['ok'])
        self.assertFalse(target.exists())
        request('publish-upload',True,**finish)
        self.assertEqual(target.read_bytes(),content)
        self.assertFalse(Path(started['part']).exists())

    def test_previous_protocol_verification_migrates_to_the_private_registry(self):
        self.check_previous_protocol_verification(migrate_before_verification=False)

    def test_previous_protocol_can_verify_after_the_private_registry_migrated(self):
        self.check_previous_protocol_verification(migrate_before_verification=True)

    def test_legacy_proof_does_not_override_a_current_mac_destination(self):
        old=self.target/'older destination'
        new=self.target/'confirmed destination'
        content=b'file ready'
        started=self.request('begin',False,path=str(old),overwrite=False)
        self.assertTrue(started['ok'],started)
        written=self.request('write_at',False,path=started['part'],identity=started['identity'],offset=0,
                             data=base64.b64encode(content).decode())
        self.assertTrue(written['ok'],written)
        finish=dict(path=str(old),part=started['part'],identity=started['identity'][:2],
                    birth=started['identity'][4],size=len(content),sha256=hashlib.sha256(content).hexdigest(),
                    overwrite=False)
        previous=self.request('verify-upload',False,**finish)
        self.assertTrue(previous['ok'],previous)
        updated=self.request('verify-upload',**dict(finish,path=str(new)))
        self.assertTrue(updated['ok'],updated)
        self.assertFalse(self.request('publish-upload',**finish)['ok'])
        self.assertFalse(old.exists())
        result=self.request('publish-upload',**dict(finish,path=str(new)))
        self.assertTrue(result['ok'],result)
        self.assertEqual(new.read_bytes(),content)

    def test_staging_sweeper_distinguishes_removed_ancestor_from_a_missing_volume(self):
        vanished=self.target/'disappeared parent'/'destination'
        vanished.mkdir(parents=True)
        result=self.request('begin',path=str(vanished/'file'),overwrite=False)
        self.assertTrue(result['ok'],result)
        Path(result['part']).unlink()
        vanished.rmdir()
        vanished.parent.rmdir()
        token=file_host.MAC_CLIENT.set(True)
        try:
            with closing(file_host.stage_registry()) as db, db:
                folder,identity=db.execute('SELECT folder, identity FROM stages').fetchone()
                record=json.loads(identity)
                record[0]+=1
                db.execute('INSERT INTO stages VALUES (?,?,?)',(folder,'.herdr-upload-other.part',json.dumps(record)))
            file_host.sweep_registered_stages()
            with closing(file_host.stage_registry()) as db:
                self.assertEqual(db.execute('SELECT name FROM stages').fetchall(),[('.herdr-upload-other.part',)])
        finally:
            file_host.MAC_CLIENT.reset(token)

    def test_cp949_fallback_keeps_utf8_and_binary_preview_behavior(self):
        samples=[('korean.txt','인코딩 확인'.encode('cp949'),'인코딩 확인'),
                 ('utf8.txt','UTF-8 원문'.encode('utf-8-sig'),'UTF-8 원문'),
                 ('binary.txt',b'\0\xff\xff',None)]
        for name,raw,text in samples:
            with self.subTest(name=name):
                file=self.target/name
                file.write_bytes(raw)
                actual=self.request('text',path=str(file))
                self.assertEqual(actual.get('text','missing'),text,actual)
                self.assertEqual(file.read_bytes(),raw)
        result=self.request('text',mac_client=False,path=str(self.target/'korean.txt'))
        self.assertFalse(result['ok'])

    def test_denied_original_owner_preservation_leaves_destination_intact(self):
        target=self.target/'file'
        target.write_bytes(b'original')
        with tempfile.TemporaryFile(dir=self.target) as staged:
            original_stat=os.fstat(staged.fileno())
            def get_stat(fd):
                if fd==staged.fileno():return SimpleNamespace(st_uid=original_stat.st_uid+1,st_gid=original_stat.st_gid)
                return real_fstat(fd)
            real_fstat=os.fstat
            with patch.object(os,'fstat',side_effect=get_stat), \
                    patch.object(os,'fchown',side_effect=PermissionError(errno.EPERM,'fixture denied')):
                token=file_host.MAC_CLIENT.set(True)
                try:
                    with self.assertRaisesRegex(ValueError,'preserve the original file owner'):
                        file_host.prepare_publish(staged.fileno(),target,True)
                finally:
                    file_host.MAC_CLIENT.reset(token)
        self.assertEqual(target.read_bytes(),b'original')
        self.assertEqual(target.stat().st_uid,original_stat.st_uid)

    def test_enolck_is_explained_and_does_not_leave_a_staging_file(self):
        import fcntl
        with patch.object(fcntl,'flock',side_effect=OSError(errno.ENOLCK,'fixture lock failure')):
            result=self.request('begin',path=str(self.target/'file'),overwrite=False)
        self.assertFalse(result['ok'])
        self.assertIn('could not lock the temporary file',result['error'])
        self.assertFalse(list(self.target.iterdir()))
