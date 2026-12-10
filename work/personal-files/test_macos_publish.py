import errno
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import file_host


@unittest.skipUnless(sys.platform == 'darwin', 'macOS publication fallback')
class MacPublication(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.part = Path(tmp.name) / 'transfer.part'
        self.target = self.part.with_name('document.txt')
        self.part.write_bytes(b'complete document')
        rename = patch.object(file_host, 'rename_no_replace', side_effect=file_host.ExclusiveRenameUnavailable())
        rename.start()
        self.addCleanup(rename.stop)

    def test_fallback_publishes_complete_file_then_releases_staging_name(self):
        before = self.part.stat()
        file_host.publish_new_file(self.part, self.target)
        self.assertTrue(os.path.samestat(before, self.target.stat()))
        self.assertFalse(self.part.exists())
        self.assertEqual(self.target.read_bytes(), b'complete document')

    def test_concurrent_name_claim_preserves_both_files(self):
        link = os.link
        def concurrent_link(*args, **kwargs):
            self.target.write_bytes(b'other file')
            return link(*args, **kwargs)
        with patch.object(os, 'link', side_effect=concurrent_link), self.assertRaises(FileExistsError):
            file_host.publish_new_file(self.part, self.target)
        self.assertEqual(self.target.read_bytes(), b'other file')
        self.assertEqual(self.part.read_bytes(), b'complete document')

    def test_unsupported_volume_gives_recovery_path_without_partial_file(self):
        with patch.object(os, 'link', side_effect=OSError(errno.ENOTSUP, 'not supported')):
            with self.assertRaisesRegex(ValueError, 'Finder'):
                file_host.publish_new_file(self.part, self.target)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.part.read_bytes(), b'complete document')
