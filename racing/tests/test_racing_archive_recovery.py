import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from coach import loop, racing_reference, release


class RacingArchiveRecoveryTests(unittest.TestCase):
    def test_confirmed_publication_registers_for_future_played_lookup(self):
        receipt_dir = Path('state/training/racing-pace-trials/podium-all-maps/deadline-release/publication')
        if not (receipt_dir / 'draft.json').is_file():
            self.skipTest('Recorded v95 publication fixture is unavailable')
        draft = json.loads((receipt_dir / 'draft.json').read_text())
        receipt = json.loads((receipt_dir / 'publication.json').read_text())
        receipt.pop('outcome', None)
        state = {
            'A': {}, 'B': {},
            'draft': draft, 'release_attempt': receipt,
            'counted_series': {'id': 'fixture', 'next_version': 61, 'releases': []},
        }
        with tempfile.TemporaryDirectory() as temp:
            store = Path(temp)
            with patch.object(release, 'STORE', store), patch('coach.racing_mac.record_trial'):
                self.assertTrue(loop.recover_published_draft(state, draft['id']))
            archive = Path(draft['release_files']['archive'])
            self.assertEqual(archive.name, 'racing-v61.zip')
            self.assertEqual(draft['release_files']['bundle_sha256'], receipt['bundle_sha256'])
            focus = {'match_id': 'fixture-match', 'seat': 9, 'training': {
                'status': 'verified', 'game': 'racing', 'match_id': 'fixture-match', 'seat': 9,
                'source_hash': receipt['bundle_sha256'], 'version_id': receipt['admitted_version_id'],
            }}
            from coach import series
            original = series.played_bundles
            with patch.object(series, 'played_bundles',
                              side_effect=lambda state, game, focus: original(state, game, focus, store=store)):
                recovered = racing_reference._setup(state, focus)
                self.assertIsNotNone(recovered)
                self.assertEqual(recovered['bundle_sha256'], receipt['bundle_sha256'])

    def test_split_module_snapshot_registers_and_recovers_exact_played_archive(self):
        receipt_dir = Path('state/training/racing-pace-trials/podium-all-maps/deadline-release/publication')
        if not (receipt_dir / 'draft.json').is_file():
            self.skipTest('Recorded v95 publication fixture is unavailable')
        draft = json.loads((receipt_dir / 'draft.json').read_text())
        receipt = json.loads((receipt_dir / 'publication.json').read_text())
        draft['ready'] = True
        state = {
            'counted_series': {'id': 'fixture', 'next_version': 1, 'releases': []},
            'release_identities': [{
                'draft_id': draft['id'],
                'version_id': receipt['admitted_version_id'],
                'bundle_sha256': receipt['bundle_sha256'],
            }],
        }
        with tempfile.TemporaryDirectory() as temp:
            store = Path(temp)
            with patch.object(release, 'STORE', store):
                prepared = release.prepare('racing', state, draft)
            self.assertEqual(prepared['bundle_sha256'], receipt['bundle_sha256'])
            manifest = json.loads(Path(prepared['manifest']).read_text())
            self.assertEqual(manifest['racing_source'], draft['code'])
            focus = {'match_id': 'fixture-match', 'seat': 9, 'training': {
                'status': 'verified', 'game': 'racing', 'match_id': 'fixture-match', 'seat': 9,
                'source_hash': receipt['bundle_sha256'], 'version_id': receipt['admitted_version_id'],
            }}
            from coach import series
            original = series.played_bundles

            def fixture_bundles(state, game, focus):
                return original(state, game, focus, store=store)

            with patch.object(series, 'played_bundles', side_effect=fixture_bundles):
                recovered = racing_reference._setup(state, focus)
                self.assertIsNotNone(recovered)
                self.assertEqual(recovered['bundle_sha256'], receipt['bundle_sha256'])
                self.assertEqual(recovered['code'], draft['code'])
                focus['training']['source_hash'] = '0' * 64
                self.assertIsNone(racing_reference._setup(state, focus))


if __name__ == '__main__':
    unittest.main()
