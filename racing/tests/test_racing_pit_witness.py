import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from coach import racing_pit_witness as witness


class PitWitnessTests(unittest.TestCase):
    def test_cancellation_not_approach_pace(self):
        self.assertTrue(witness.cancellation({'strategy': {'thesis': 'Skip a same compound pit stop'}}))
        self.assertFalse(witness.cancellation({'strategy': {'thesis': 'Improve pit approach braking speed'}}))
        self.assertFalse(witness.cancellation({'strategy': {'thesis': 'Avoid stopping behind the traffic pack'}}))
        self.assertTrue(witness.cancellation({'strategy': {'thesis': 'Keep current tyres'},
            'experiment': {'lever': 'Driver.pit', 'semantic_lever': 'pit_request_cancellation'}}))

    def test_anchor_and_wrong_target(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            mid = 'match'
            summary = root/'recordings/racing'/mid/'seat9.summary.json'
            summary.parent.mkdir(parents=True)
            summary.write_text(json.dumps({'status': 'verified', 'match_id': mid, 'seat': 9, 'our_seat': 9, 'pit_timeline_by_seat': {'9': [{'kind': 'pit_entry', 'tick': 12, 'payload': {'requested_compound': 'soft'}}]}}))
            raw = root/'trace.jsonl'
            rows = []
            for tick in (8, 10, 12):
                rows.append({'observation': {'phase': 'race', 'tick': tick, 'self': {'s': 5000+tick, 'lap': 1, 'status': 'racing', 'pit_state': 0}, 'weather': {'track_wetness': 1.0}}, 'action': {'pit_request': True, 'pit_compound': 'soft'}})
            raw.write_text(''.join(json.dumps(r)+'\n' for r in rows))
            focus = {'match_id': mid, 'seat': 9, 'training': {'status': 'verified', 'match_id': mid, 'seat': 9, 'sha256': 'trace'}}
            with patch.object(witness.training, 'STORE', root/'training'):
                result = witness.anchor(focus, raw)
            self.assertEqual(result['request_count'], 3)
            self.assertEqual(result['lap'], 1)
            self.assertFalse(witness.target_contains({'station_m': [0, 400], 'laps': [0], 'wetness': [.5, 1]}, result))
            self.assertTrue(witness.target_contains({'station_m': [5000, 5100], 'laps': [1], 'wetness': [.5, 1]}, result))

    def test_canonical_target_ignores_model_window(self):
        observed = {'status': 'verified', 'station_m': [5235.65, 5355.229], 'lap': 1, 'wetness': [1.0, 1.0]}
        self.assertEqual(witness.canonical_target(observed, 5803.167),
                         {'station_m': [5235.65, 5355.229], 'laps': [1], 'wetness': [1.0, 1.0]})
        with self.assertRaises(ValueError):
            witness.canonical_target({'status': 'unverified_parent_request'}, 5803.167)

    def test_zero_official_requests_distinct(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); mid = 'match'
            path = root/'recordings/racing'/mid/'seat9.summary.json'; path.parent.mkdir(parents=True)
            path.write_text(json.dumps({'status': 'verified', 'match_id': mid, 'seat': 9, 'our_seat': 9, 'pit_timeline_by_seat': {'9': [{'kind': 'pit_entry', 'tick': 10, 'payload': {'requested_compound': 'soft'}}]}}))
            raw = root/'trace'; raw.write_text('{}\n')
            focus = {'match_id': mid, 'seat': 9, 'training': {'status': 'verified', 'match_id': mid, 'seat': 9}}
            with patch.object(witness.training, 'STORE', root/'training'):
                self.assertEqual(witness.anchor(focus, raw)['status'], 'zero_official_requests')

if __name__ == '__main__': unittest.main()
