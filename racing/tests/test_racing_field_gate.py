import unittest
from unittest.mock import patch
from coach import racing_field_gate


class TrafficFieldGateTests(unittest.TestCase):
    def result(self, seconds=100, *, clean=True, laps=4, end='finished', changed=1, peers=True):
        return {'evaluator': 'e', 'weather_sha256': 'w', 'tyres_legal': True,
                'exposure': {'eligible_calls': int(peers), 'changed_calls': int(changed == 2)},
                'track': 'parkland', 'raced_sha256': 'parent', 'timing_samples': [],
                'result': {'min_road_m': 1., 'clean': clean, 'completed_laps': laps, 'end': end, 'elapsed_s': seconds,
                           'samples': [[0, 0, 0, 0, 0, 0, 0, changed, 0, 0]],
                           'min_peer_clearance_m': {1: 1.} if peers else {}}}

    def run_gate(self, outcomes, timing_ok=True):
        window = {'station_m': [10, 20], 'laps': [0], 'wetness': [0, 1]}
        timing = {'pre_station_m': 10, 'post_station_m': 20, 'lap': 1}
        assignment = {'primary': {'match_id': 'a', 'encounter': window, 'timing': timing},
                      'holdout': {'match_id': 'b', 'encounter': window}}
        from copy import deepcopy
        outcomes = deepcopy(outcomes)
        for index, outcome in enumerate(outcomes):
            outcome['bundle_sha256'] = 'parent' if index % 2 == 0 else 'candidate'
        with (patch.object(racing_field_gate, 'scenario', side_effect=[('root', 1, 'a', None), ('root', 1, 'b', None)]),
              patch.object(racing_field_gate, 'run', side_effect=outcomes),
              patch.object(racing_field_gate.pub, 'sha', side_effect=lambda path: str(path)),
              patch.object(racing_field_gate, 'field_fingerprint', return_value='e'),
              patch.object(racing_field_gate, '_official_samples', return_value=[]),
              patch.object(racing_field_gate, '_bound_timing_spec', return_value={}),
              patch.object(racing_field_gate, '_marker_samples', return_value=[]),
              patch('coach.racing_field_timing.evaluate_timing_case', return_value={'ok': timing_ok, 'status': 'gain_supported' if timing_ok else 'no_gain', 'reason': 'no verified gain'})):
            return racing_field_gate.screen('parent', 'candidate', assignment)

    def test_pit_commands_count_only_at_a_real_encounter_and_do_not_replace_gate(self):
        target = {'station_m': [10, 20], 'laps': [0], 'wetness': [0, 1]}
        obs = {'phase': 'race', 'tick': 10, 'self': {'status': 'racing', 'pit_state': 0, 'lap': 0, 's': 15},
               'weather': {'track_wetness': .8}, 'rivals': [{'gap_m': 10, 'dn': 1}]}
        self.assertTrue(racing_field_gate.traffic_witness(obs, 0, target))
        self.assertTrue(racing_field_gate.traffic_controls_changed({'pit_request': True}, {'pit_request': False}))
        self.assertTrue(racing_field_gate.traffic_controls_changed({'pit_compound': 'soft'}, {'pit_compound': 'medium'}))
        obs['rivals'] = []
        self.assertFalse(racing_field_gate.traffic_witness(obs, 0, target))
        no_gain = self.run_gate([self.result(changed=2), self.result(100, changed=2),
                                 self.result(changed=2), self.result(100, changed=2)], timing_ok=False)
        self.assertFalse(no_gain['ok'])
        no_holdout = self.run_gate([self.result(changed=2), self.result(95, changed=2),
                                    self.result(changed=2), self.result(100, peers=False)])
        self.assertFalse(no_holdout['ok'])

    def test_requires_primary_gain_and_independent_clean_holdout(self):
        result = self.run_gate([self.result(changed=2), self.result(95, changed=2),
                                self.result(changed=2), self.result(100, changed=2)])
        self.assertTrue(result['ok'])

    def test_exercised_holdout_may_use_unchanged_safe_controls(self):
        result = self.run_gate([self.result(changed=2), self.result(95),
                                self.result(changed=1), self.result(100, changed=1)])
        self.assertTrue(result['ok'])

    def test_holdout_candidate_must_also_see_the_recorded_encounter(self):
        result = self.run_gate([self.result(changed=2), self.result(95),
                                self.result(changed=1), self.result(100, peers=False)])
        self.assertFalse(result['ok'])

    def test_missing_timing_is_not_rank_or_whole_race_credit(self):
        assignment = {'primary': {'match_id': 'a'}, 'holdout': {'match_id': 'b'}}
        field = {'ok': True, 'assignment': assignment, 'candidate_sha256': 'c',
                 'parent_sha256': 'p', 'evaluator': 'e', 'cases': [{}, {}]}
        with patch.object(racing_field_gate, 'field_fingerprint', return_value='e'):
            self.assertFalse(racing_field_gate.release_valid(field, assignment, 'c', 'p'))

    def test_distance_only_and_untested_holdout_are_not_release_evidence(self):
        for holdout in (self.result(100, changed=2, peers=False),):
            with self.subTest(holdout=holdout):
                result = self.run_gate([self.result(changed=2), self.result(95, changed=2), holdout, {**holdout}])
                self.assertFalse(result['ok'])
        result = self.run_gate([self.result(changed=2), self.result(95, laps=3, end='time_limit', changed=2),
                                self.result(changed=2), self.result(100, changed=2)])
        self.assertFalse(result['ok'])

    def test_full_paired_receipt_is_recomputed_at_release(self):
        from copy import deepcopy
        import json
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from coach import racing_field_timing
        def sample(t, station):
            return {'time_s': t, 'x_m': station, 'y_m': 0., 'speed_mps': 10., 'station_m': station,
                    'lap': 1, 'n_m': 0., 'peers': {'2': {'gap_m': 20., 'dn_m': 1.}}}
        parent_samples = [sample(0.,9.), sample(.1,11.), sample(5.,19.), sample(5.1,21.), sample(10.,49.), sample(10.1,51.)]
        candidate_samples = [sample(0.,9.), sample(.1,11.), sample(4.,19.), sample(4.1,21.), sample(8.,49.), sample(8.1,51.)]
        window = {'station_m': [10, 20], 'laps': [0], 'wetness': [0, 1]}
        timing = {'lap': 1, 'pre_station_m': 10, 'post_station_m': 20, 'next_lap': 1,
                  'next_station_m': 50, 'next_line_kind': 'control_line', 'control_line_description': 'sector',
                  'calibration_stations_m': [10, 20]}
        assignment = {'primary': {'match_id': 'a', 'checkpoint_tick': 1, 'encounter': window, 'timing': timing},
                      'holdout': {'match_id': 'b', 'checkpoint_tick': 1, 'encounter': window}}
        def run_row(sha, samples, changed):
            return {'evaluator': 'e', 'weather_sha256': 'frame', 'trace_sha256': 'trace', 'frame_sha256': 'frame',
                    'events_sha256': 'events', 'raced_sha256': 'parent', 'bundle_sha256': sha, 'track': 'test',
                    'tyres_legal': True, 'timing_samples': samples,
                    'exposure': {'eligible_calls': 2, 'changed_calls': changed},
                    'result': {'clean': True, 'completed_laps': 4, 'end': 'finished', 'min_road_m': 1.,
                               'events': [], 'min_peer_clearance_m': {'2': 1.}}}
        before, after = run_row('parent', parent_samples, 1), run_row('candidate', candidate_samples, 0)
        before['exposure']['first_change'] = {'observation': {'phase': 'race', 'tick': 2,
            'self': {'status': 'racing', 'pit_state': 0, 'lap': 0, 's': 15},
            'weather': {'track_wetness': .5}, 'rivals': [{'seat': 2, 'gap_m': 20, 'dn': 1}]},
            'parent': {'throttle': .2}, 'candidate': {'throttle': .5}}
        before['exposure']['first_encounter'] = deepcopy(before['exposure']['first_change']['observation'])
        after['exposure']['first_encounter'] = deepcopy(before['exposure']['first_change']['observation'])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for mid in ('a', 'b'):
                d = root/'recordings/racing'/mid; d.mkdir(parents=True)
                (d/'seat1.summary.json').write_text(json.dumps({'source_files': {'frames': {'sha256':'frame'}, 'events': {'sha256':'events'}}}))
                t = root/'training/racing'; t.mkdir(parents=True, exist_ok=True)
                (t/f'{mid}-seat1.summary.json').write_text(json.dumps({'sha256':'trace', 'source_hash':'parent'}))
            def scenario(desc): return (root, 1, desc['match_id'], 1)
            with (patch.object(racing_field_gate, 'scenario', side_effect=scenario),
                  patch.object(racing_field_gate, 'run', side_effect=[deepcopy(before), deepcopy(after), deepcopy(before), deepcopy(after)]),
                  patch.object(racing_field_gate.pub, 'sha', side_effect=lambda p: str(p)),
                  patch.object(racing_field_gate, 'field_fingerprint', return_value='e'),
                  patch.object(racing_field_gate, '_official_samples', return_value=deepcopy(parent_samples)),
                  patch.object(racing_field_gate.rr, 'Track', return_value=SimpleNamespace(L=100, raw={'sectors':[{'end_s':50}, {'end_s':100}]})),
                  patch.object(racing_field_gate.ghosts, 'weather_path', return_value=root/'missing')):
                field = racing_field_gate.screen('parent', 'candidate', assignment)
                self.assertTrue(field['ok'], field['reason'])
                self.assertNotIn('recorded_samples', field['cases'][0])
                self.assertNotIn('timing_samples', field['cases'][1]['parent'])
                self.assertLessEqual(len(field['cases'][0]['parent']['timing_samples']), 6)
                self.assertTrue(racing_field_gate.release_valid(field, assignment, 'candidate', 'parent'))
                altered = deepcopy(field); altered['cases'][0]['candidate']['timing_samples'] = parent_samples
                self.assertFalse(racing_field_gate.release_valid(altered, assignment, 'candidate', 'parent'))
                altered = deepcopy(field); altered['cases'][1]['candidate']['result']['contact'] = {'seat': 2}
                self.assertFalse(racing_field_gate.release_valid(altered, assignment, 'candidate', 'parent'))
                altered = deepcopy(field); altered['cases'][1]['candidate']['weather_sha256'] = 'stale'
                self.assertFalse(racing_field_gate.release_valid(altered, assignment, 'candidate', 'parent'))

    def test_next_marker_is_first_published_sector(self):
        spec = {'lap': 1, 'pre_station_m': 954., 'post_station_m': 1250., 'next_lap': 1,
                'next_station_m': 2041.9754913461004, 'next_line_kind': 'control_line',
                'control_line_description': 'Parkland sector 1'}
        bound = racing_field_gate._bound_timing_spec(spec, 'parkland', 'p', 'p')
        self.assertEqual(bound['next_station_m'], spec['next_station_m'])
        with self.assertRaises(ValueError):
            racing_field_gate._bound_timing_spec({**spec, 'next_station_m': 3837.953935252857}, 'parkland', 'p', 'p')
        with self.assertRaises(ValueError):
            racing_field_gate._bound_timing_spec({**spec, 'next_lap': 2, 'next_station_m': 0,
                                                 'next_line_kind': 'lap_line'}, 'parkland', 'p', 'p')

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

    def test_setup_only_does_not_substitute_for_calibrated_timing(self):
        self.assertFalse(racing_field_gate.release_valid(
            {'ok': True, 'cases': [{}, {}]}, {'primary': {}, 'holdout': {}}, 'candidate', 'parent'))

    def test_warmup_traffic_is_not_counted_as_exposure(self):
        witness = racing_field_gate.traffic_witness
        warmup = {'phase': 'race', 'tick': 99, 'rivals': [{'gap_m': 20, 'dn': 1}]}
        actual = {**warmup, 'tick': 100}
        self.assertFalse(witness(warmup, 100))
        self.assertTrue(witness(actual, 100))
        self.assertFalse(witness({**actual, 'phase': 'qualifying'}, 100))
