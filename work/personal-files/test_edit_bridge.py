"""Synthetic payloads only. No real credentials, profile, or SSH server."""
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
import io
import json
import sys
import tempfile
import unittest

import bridge


class EditorBridge(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        tmp = patch.object(bridge.tempfile, 'gettempdir', return_value=str(self.root))
        tmp.start()
        self.addCleanup(tmp.stop)

    def request(self, action, **fields):
        q = dict(action=action, job='9'*32, **fields)
        args = ['bridge.py', '--home', str(self.root), '--hc', 'fake', '--request', json.dumps(q)]
        output = io.StringIO()
        with patch.object(sys, 'argv', args), redirect_stdout(output):
            bridge.main()
        return json.loads(output.getvalue())

    def test_content_leaves_disk_before_host_request(self):
        payload = 'FAKE=not-a-secret\n가나다'
        ready = self.request('edit-prepare')
        draft = Path(ready['path'])
        self.assertFalse(draft.exists())
        if sys.platform != 'win32':
            self.assertEqual(draft.parent.stat().st_mode & 0o077, 0)
        draft.write_text(json.dumps(dict(text=payload, editToken='test-token')))
        def save(client, action, **fields):
            self.assertNotIn(payload, ' '.join(sys.argv))
            self.assertFalse(draft.exists())
            self.assertEqual(client.on, 'lab')
            self.assertEqual(action, 'save-text')
            self.assertEqual(fields, dict(path='/workspace/.env', text=payload, editToken='test-token'))
            return {'editToken':'fresh', 'revision':[123456789123456789]}
        with patch.object(bridge.RemoteClient, 'request', save):
            saved = self.request('save-text', source='/workspace/.env', on='lab', ticket=ready['ticket'])
        self.assertEqual(saved['revision'], ['123456789123456789'])
        self.assertEqual(saved['editToken'], 'fresh')
        self.assertNotIn(payload, str(saved))
        self.assertFalse(draft.parent.exists())

    def test_conflict_or_invalid_handoff_never_keeps_body(self):
        for body in ('bad input', json.dumps({'text':'KEEP_PRIVATE', 'editToken':'old'})):
            ready = self.request('edit-prepare')
            path = Path(ready['path'])
            path.write_text(body)
            with patch.object(bridge.RemoteClient, 'request', side_effect=bridge.Failure('edit_conflict', 'KEEP_PRIVATE')):
                with self.assertRaises(bridge.Failure) as err:
                    self.request('save-text', source='/workspace/.env', ticket=ready['ticket'])
            self.assertNotIn('KEEP_PRIVATE', str(err.exception))
            if body.startswith('{'):
                self.assertEqual(err.exception.code, 'edit_conflict')
            self.assertFalse(path.parent.exists())

    def test_cleanup_limited_to_own_temporary_directory(self):
        sentinel = self.root/'body'
        sentinel.write_text('unrelated')
        with self.assertRaises(bridge.Failure):
            self.request('edit-discard', ticket='../')
        ready = self.request('edit-prepare')
        draft = Path(ready['path'])
        draft.write_text('partial')
        self.request('edit-discard', ticket=ready['ticket'])
        self.assertFalse(draft.parent.exists())
        self.assertEqual(sentinel.read_text(), 'unrelated')
