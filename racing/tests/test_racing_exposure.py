import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from coach import racing_exposure


def fixture(catalog_id, track, scope=None):
    release = {'catalog_id': catalog_id, 'catalog_scope': scope or {},
               'version_id': 'v1', 'bundle_sha256': 'source1', 'draft_id': 'd1'}
    state = {'release_identities': [release]}
    focus = {
        'match_id': 'm1', 'seat': 4, 'created_at': '2026-11-19T00:00:00+00:00',
        'training': {'status': 'verified', 'match_id': 'm1', 'seat': 4,
                     'version_id': 'v1', 'source_hash': 'source1', 'sha256': 'trace1'},
        'public_analysis': {'status': 'verified', 'match_id': 'm1', 'our_seat': 4,
                            'track': {'id': track}},
    }
    return state, focus


def record(state):
    return state['racing_exposure']['history'][-1]


class RacingExposureTests(unittest.TestCase):
    def test_name_and_wrong_archive_identity_do_not_establish_attribution(self):
        state, focus = fixture('parkland_pit_timing', 'highland')
        state['draft'] = {'strategy': {'name': racing_exposure.LEGACY_NAME}}
        focus['training']['source_hash'] = 'not-the-released-bundle'
        racing_exposure.reconcile(state, focus)
        self.assertEqual(state['racing_exposure']['history'], [])
        focus['training']['source_hash'] = 'source1'
        racing_exposure.reconcile(state, focus)
        self.assertEqual(record(state)['status'], 'untested')
        self.assertEqual(record(state)['target_track'], 'parkland')
        self.assertEqual(record(state)['track_id'], 'highland')
        self.assertFalse(racing_exposure.reconcile(state, focus))

    def test_pit_timing_requires_bound_replay_and_unambiguous_entry_lap(self):
        state, focus = fixture('parkland_pit_timing', 'parkland', {'stop_lap': 2})
        replay = focus['public_analysis']
        replay['pit_timeline_by_seat'] = {
            '4': [{'kind': 'pit_entry', 'elapsed_from_lights_out_s': 199.95}],
        }
        replay['our_result'] = {'completed_laps': 3}
        replay['race_control_line_segments_by_seat'] = {'4': [
            {'to_completed_laps': n, 'elapsed_from_lights_out_bounds_s': [n*100-.1, n*100+.1]}
            for n in (1, 2, 3)
        ]}
        racing_exposure.reconcile(state, focus)
        self.assertEqual(record(state)['status'], 'unknown')
        replay['pit_timeline_by_seat']['4'][0]['elapsed_from_lights_out_s'] = 275.
        replay['our_seat'] = 5  # No evidence from another participant.
        self.assertFalse(racing_exposure.reconcile(state, focus))
        replay['our_seat'] = 4
        racing_exposure.reconcile(state, focus)
        self.assertEqual(record(state)['status'], 'exercised')
        self.assertEqual(record(state)['pit_entry_laps'], [2])
        self.assertEqual(len(state['racing_exposure']['history']), 1)

    def test_sector_opportunity_requires_exact_trace_and_does_not_establish_activation(self):
        state, focus = fixture('crossover_corner_recovery', 'crossover',
                               {'station_m': [5000, 5500], 'regime': 'damp'})
        audit = {'status': 'verified_replay', 'action_mismatches': 0, 'match_id': 'm1',
                 'seat': 4, 'trace_sha256': 'other-trace', 'sectors': [
            {'phase': 'race', 'context': 'recovery', 'regime': 'damp',
             'station_m': [5000, 5250], 'calls': 8},
            {'phase': 'race', 'context': 'recovery', 'regime': 'wet',
             'station_m': [5000, 5250], 'calls': 12},
            {'phase': 'race', 'context': 'recovery', 'regime': 'damp',
             'station_m': [5500, 5750], 'calls': 9},
        ]}
        racing_exposure.reconcile(state, focus, audit)
        self.assertEqual(record(state)['status'], 'unknown')
        audit['trace_sha256'] = 'trace1'
        racing_exposure.reconcile(state, focus, audit)
        self.assertEqual(record(state)['status'], 'eligible_unmeasured')
        self.assertEqual(record(state)['applicable_calls'], 8)
        totals = racing_exposure.evidence(state)['experiments']['crossover_corner_recovery']['counts']
        self.assertEqual(totals['exercised'], 0)

    def test_verified_legacy_wrong_track_deployment_stays_untested(self):
        state, focus = fixture('parkland_pit_timing', 'highland')
        release = state['release_identities'][0]
        release.pop('catalog_id')
        release.update(name=racing_exposure.LEGACY_NAME, submission_id='submit',
                       active_from='2026-11-18T22:00:00+00:00')
        focus['training'] = {'status': 'preparing'}
        focus['public_analysis']['our_result'] = {'wet_race': True}
        book = {'name': racing_exposure.LEGACY_NAME, 'start_compound': 'soft',
                'thesis': 'Parkland overcut. Move stop from lap 1 to lap 2.',
                'stops': [{'lap': 2, 'compound': 'medium'}]}
        log = {'slot': 'B', 'played_strategy': book, 'result': focus,
               'next_plan_b': {'strategy': book, 'last': focus, 'submission_id': 'submit'}}
        with tempfile.TemporaryDirectory() as folder, patch.object(racing_exposure, 'LOGS', Path(folder)):
            (Path(folder)/'m1.json').write_text(json.dumps(log))
            racing_exposure.reconcile(state, {})
            self.assertEqual(record(state)['status'], 'untested')
            self.assertTrue(record(state)['wet_race'])
            self.assertEqual(record(state)['attribution'], 'legacy_played_book_and_submission')
            self.assertFalse(racing_exposure.reconcile(state, {}))
