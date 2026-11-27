import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from coach import fps_protected_baseline as baseline


def digest(data):
    return hashlib.sha256(data).hexdigest()


class ProtectedBaselineTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.store = root / 'state'
        self.folder = self.store / baseline.RETAINED
        self.source = 'def act(observation):\n    return {}\n'
        members = {'agent.py': self.source.encode(), 'strategy.py': b'STRATEGY = {}\n',
                   'nav_geometry.py': b'# reviewed helper\n'}
        data = io.BytesIO()
        with ZipFile(data, 'w') as package:
            for name, contents in members.items():
                package.writestr(name, contents)
        self.archive = data.getvalue()
        self.pin = root / 'pin.json'
        self.pin.write_text(json.dumps({'schema': 1, 'bundle_sha256': digest(self.archive),
            'source_sha256': digest(members['agent.py']), 'strategy_sha256': digest(members['strategy.py']),
            'book_sha256': digest(b'{}'), 'strategy': {},
            'asset_sha256': {'nav_geometry.py': digest(members['nav_geometry.py'])}}))
        pin = patch.object(baseline, 'PIN', self.pin)
        pin.start()
        self.addCleanup(pin.stop)

    def test_install_preserves_exact_bytes_and_can_read_without_rebuilding(self):
        self.assertIsNone(baseline.load(self.store))
        self.assertIsNone(baseline.identity(self.store))
        with patch('coach.bundle.build', return_value=self.archive) as build:
            first = baseline.freeze(self.store, self.source)
            duplicate = baseline.freeze(self.store)
        build.assert_called_once_with('fps', {}, self.source)
        self.assertEqual(first, duplicate)
        self.assertEqual(baseline.load(self.store)['source'], self.source)
        self.assertEqual(first['archive'], self.archive)
        self.assertEqual(first['path'], self.folder)
        self.assertEqual(baseline.identity(self.store)['bundle_sha256'], digest(self.archive))
        with self.assertRaises(baseline.BaselineError):
            baseline.freeze(self.store, self.source+'# unrelated revision\n')

    def test_bad_build_leaves_no_partial_baseline(self):
        with patch('coach.bundle.build', return_value=b'changed asset'):
            with self.assertRaises(baseline.BaselineError):
                baseline.freeze(self.store, self.source)
        self.assertFalse(self.folder.exists())

    def test_inconsistent_pin_leaves_no_partial_baseline(self):
        metadata = json.loads(self.pin.read_text())
        metadata['asset_sha256']['nav_geometry.py'] = '0' * 64
        self.pin.write_text(json.dumps(metadata))
        with patch('coach.bundle.build', return_value=self.archive):
            with self.assertRaises(baseline.BaselineError):
                baseline.freeze(self.store, self.source)
        self.assertFalse(self.folder.exists())

    def test_tampering_changes_cache_identity_and_cannot_be_overwritten(self):
        with patch('coach.bundle.build', return_value=self.archive):
            baseline.freeze(self.store, self.source)
        initial = baseline.identity(self.store)
        archive = self.folder / 'submission.zip'
        damaged = b'x' + self.archive[1:]
        archive.write_bytes(damaged)
        self.assertNotEqual(initial, baseline.identity(self.store))
        with self.assertRaises(baseline.BaselineError):
            baseline.load(self.store)
        with self.assertRaises(baseline.BaselineError):
            baseline.freeze(self.store, self.source)
        self.assertEqual(archive.read_bytes(), damaged)

    def test_missing_member_and_altered_metadata_fail_verification(self):
        with patch('coach.bundle.build', return_value=self.archive):
            baseline.freeze(self.store, self.source)
        manifest = self.folder / 'manifest.json'
        manifest.write_text('{}')
        with self.assertRaises(baseline.BaselineError):
            baseline.load(self.store)
        manifest.unlink()
        with self.assertRaises(baseline.BaselineError):
            baseline.identity(self.store)
