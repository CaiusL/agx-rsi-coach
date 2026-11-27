from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from coach import loop, sessions, training
from coach.config import load
from coach.strategies import seed


class RacingRefreshTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(loop, 'STATE', Path(tmp)))
        self.enterContext(patch.object(loop, 'save_state'))
        self.enterContext(patch.object(loop, 'log'))
        self.enterContext(patch.object(loop, 'runtime_code', return_value='fixed-wrapper'))
        self.check = self.enterContext(patch.object(loop, 'check', return_value=(True, 'PASS racing_spawn')))
        self.replay = self.enterContext(patch.object(training, 'check_replay', return_value=(True, 'PASS recorded_inputs')))
        self.package = self.enterContext(patch.object(loop.release, 'prepare', return_value={'archive': 'new-snapshot'}))
        book = seed('racing')
        selected = {'strategy': book, 'code': 'old-wrapper', 'revision': 4,
                    'ready': True, 'upload_requested': True, 'active_from': 'previous',
                    'release_files': {'archive': 'old-snapshot'}, 'series_version': 2}
        selected['id'] = selected['uploaded_id'] = loop.draft_id(selected)
        future = datetime.now(timezone.utc) + timedelta(hours=2)
        self.state = {'phase': 'play_B', 'draft': selected,
            'A': {'strategy': deepcopy(book), 'code': 'old-live-wrapper'},
            'B': {'strategy': deepcopy(book), 'code': 'old-live-wrapper', 'live_hash': 'old-live',
                'last': {'status': 'succeeded', 'match_id': 'latest-match', 'seat': 6,
                    'training': {'status': 'verified', 'match_id': 'latest-match', 'seat': 6}}},
            'session': sessions.new({'start_at': future.isoformat()}),
            'counted_series': {'id': 'counted-test', 'next_version': 3, 'releases': []}}

    def test_refresh_preserves_book_and_live_slots_and_prepares_new_identity(self):
        previous = deepcopy(self.state)
        self.assertTrue(loop.refresh_racing_draft(self.state))
        refreshed = self.state['draft']
        self.assertEqual(refreshed['strategy'], previous['draft']['strategy'])
        self.assertEqual(refreshed['revision'], 5)
        self.assertEqual(refreshed['series_version'], 3)
        self.assertEqual(refreshed['code'], 'fixed-wrapper')
        self.assertNotEqual(refreshed['id'], previous['draft']['id'])
        self.assertNotIn('uploaded_id', refreshed)
        self.assertNotIn('active_from', refreshed)
        self.assertEqual(refreshed['harness_revision']['parent_draft_id'], previous['draft']['id'])
        self.assertEqual(self.state['A'], previous['A'])
        self.assertEqual(self.state['B'], previous['B'])
        self.replay.assert_called_once_with('racing', 'fixed-wrapper', previous['draft']['strategy'],
                                           self.state['B']['last'])
        self.package.assert_called_once()
        self.assertFalse(loop.refresh_racing_draft(self.state))

    def test_failed_replay_or_packaging_retains_the_selected_draft(self):
        previous = deepcopy(self.state)
        self.replay.return_value = (False, 'FAIL unbound_active_calls')
        with self.assertRaisesRegex(ValueError, 'recorded-input validation'):
            loop.refresh_racing_draft(self.state)
        self.assertEqual(self.state, previous)
        self.replay.return_value = (True, 'PASS recorded_inputs')
        self.package.side_effect = OSError('snapshot unavailable')
        with self.assertRaises(OSError):
            loop.refresh_racing_draft(self.state)
        self.assertEqual(self.state, previous)

    def test_latest_match_evidence_must_match_its_seat(self):
        self.state['B']['last']['training']['seat'] = 2
        with self.assertRaises(training.EvidenceUnavailable):
            loop.refresh_racing_draft(self.state)
        self.replay.assert_not_called()
        self.package.assert_not_called()

    def test_reservation_and_non_model_author_and_disabled_sessions_are_skipped(self):
        initial = deepcopy(self.state)
        self.state['round_authority'] = {'author': 'codex', 'round_at': self.state['session']['round_at']}
        self.assertFalse(loop.refresh_racing_draft(self.state))
        self.state = deepcopy(initial)
        self.state['draft']['author'] = 'codex'
        self.assertFalse(loop.refresh_racing_draft(self.state))
        self.state = deepcopy(initial)
        self.state['session']['enabled'] = False
        self.assertFalse(loop.refresh_racing_draft(self.state))
        self.replay.assert_not_called()
        self.check.assert_not_called()

    def test_session_counts_refresh_without_an_extra_model_call(self):
        with patch.object(loop, 'load_state', return_value={}), patch.object(
                loop.training, 'read', return_value=self.state['B']['last']['training']), patch(
                'coach.racing_match_data.read', return_value=None), patch.object(
                loop, 'watch_manual_game'), patch.object(loop, 'manual_improve') as model, patch.object(
                loop.improvement_queue, 'mark'):
            loop.session_step(load(), 'racing', self.state, None)
        model.assert_not_called()
        self.assertEqual(self.state['session']['accepted'], 1)
        self.assertEqual(len(self.state['session']['candidates']), 1)
