import unittest
from unittest.mock import patch
from coach import racing_field_gate


class TrafficFieldGateTests(unittest.TestCase):
    def result(self, seconds=100, *, clean=True, laps=4, end='finished', changed=1, peers=True):
        return {'evaluator': 'e', 'weather_sha256': 'w', 'tyres_legal': True,
                'exposure': {'eligible_calls': int(peers), 'changed_calls': int(changed == 2)},
                'result': {'clean': clean, 'completed_laps': laps, 'end': end, 'elapsed_s': seconds,
                           'samples': [[0, 0, 0, 0, 0, 0, 0, changed, 0, 0]],
                           'min_peer_clearance_m': {1: 1.} if peers else {}}}

    def run_gate(self, outcomes):
        assignment = {'primary': {'match_id': 'a'}, 'holdout': {'match_id': 'b'}}
        from copy import deepcopy
        outcomes = deepcopy(outcomes)
        for index, outcome in enumerate(outcomes):
            outcome['bundle_sha256'] = 'parent' if index % 2 == 0 else 'candidate'
        with (patch.object(racing_field_gate, 'scenario', side_effect=[('root', 1, 'a', None), ('root', 1, 'b', None)]),
              patch.object(racing_field_gate, 'run', side_effect=outcomes),
              patch.object(racing_field_gate.pub, 'sha', side_effect=lambda path: str(path)),
              patch.object(racing_field_gate.cov, 'fingerprint', return_value='e')):
            return racing_field_gate.screen('parent', 'candidate', assignment)

    def test_requires_primary_gain_and_independent_clean_holdout(self):
        result = self.run_gate([self.result(changed=2), self.result(95, changed=2),
                                self.result(changed=2), self.result(100, changed=2)])
        self.assertTrue(result['ok'])

    def test_distance_only_and_untested_holdout_are_not_release_evidence(self):
        for holdout in (self.result(100, changed=1), self.result(100, changed=2, peers=False)):
            with self.subTest(holdout=holdout):
                result = self.run_gate([self.result(changed=2), self.result(95, changed=2), holdout, {**holdout}])
                self.assertFalse(result['ok'])
        result = self.run_gate([self.result(changed=2), self.result(95, laps=3, end='time_limit', changed=2),
                                self.result(changed=2), self.result(100, changed=2)])
        self.assertFalse(result['ok'])

    def test_scenario_rejects_external_paths(self):
        with self.assertRaises(ValueError):
            racing_field_gate.scenario({'match_id': '../../tmp', 'path': '/tmp/fake'})

    def test_missing_holdout_blocks_without_simulating(self):
        assignment = {'primary': None, 'holdout': None, 'missing_holdout': True}
        with patch.object(racing_field_gate, 'run') as runner:
            result = racing_field_gate.screen('parent', 'candidate', assignment)
        self.assertFalse(result['ok'])
        self.assertEqual(result['status'], 'field_not_validated')
        runner.assert_not_called()

    def test_release_rejects_different_candidate_or_assignment(self):
        assignment = {'primary': {'match_id': 'a'}, 'holdout': {'match_id': 'b'}}
        field = {'ok': True, 'assignment': assignment, 'candidate_sha256': 'candidate',
                 'parent_sha256': 'parent', 'evaluator': 'e', 'cases': [{}, {}]}
        with patch.object(racing_field_gate.cov, 'fingerprint', return_value='e'):
            self.assertFalse(racing_field_gate.release_valid(field, assignment, 'other', 'parent'))
            self.assertFalse(racing_field_gate.release_valid(field, {'primary': None}, 'candidate', 'parent'))

    def test_setup_requires_an_effective_changed_design(self):
        import json
        import tempfile
        from pathlib import Path
        from zipfile import ZipFile

        with tempfile.TemporaryDirectory() as folder:
            parent, candidate = (Path(folder)/name for name in ('parent.zip', 'candidate.zip'))
            for path, pressure in ((parent, 29), (candidate, 28)):
                with ZipFile(path, 'w') as archive:
                    archive.writestr('design.json', json.dumps({'design': {'pressure': pressure}}))
            assignment = {'primary': {'match_id': 'a'}, 'holdout': {'match_id': 'b'}}
            before = self.result(changed=1)
            before['effective_design_sha256'] = 'old'
            after = self.result(95, changed=1)
            after['effective_design_sha256'] = 'new'
            hold = self.result(100, changed=1)
            hold['effective_design_sha256'] = 'new'
            from hashlib import sha256
            before['bundle_sha256'] = sha256(parent.read_bytes()).hexdigest()
            after['bundle_sha256'] = hold['bundle_sha256'] = sha256(candidate.read_bytes()).hexdigest()
            with (patch.object(racing_field_gate, 'scenario', side_effect=[('root', 1, 'a', None), ('root', 1, 'b', None)]),
                  patch.object(racing_field_gate, 'run', side_effect=[before, after, before, hold]),
                  patch.object(racing_field_gate.cov, 'fingerprint', return_value='e')):
                result = racing_field_gate.screen(parent, candidate, assignment, setup=True)
            self.assertTrue(result['ok'])
            self.assertTrue(all(case['effective_setup_changed'] for case in result['cases']))

    def test_warmup_traffic_is_not_counted_as_exposure(self):
        witness = racing_field_gate.traffic_witness
        warmup = {'phase': 'race', 'tick': 99, 'rivals': [{'gap_m': 20}]}
        actual = {**warmup, 'tick': 100}
        self.assertFalse(witness(warmup, 100))
        self.assertTrue(witness(actual, 100))
        self.assertFalse(witness({**actual, 'phase': 'qualifying'}, 100))
