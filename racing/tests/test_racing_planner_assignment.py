import ast
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from coach import racing_cycle, racing_distance_edit


class RacingAssignmentTests(unittest.TestCase):
    def test_traffic_assignment_requires_encounter_and_independent_holdout(self):
        ids = ('11111111-1111-1111-1111-111111111111', '22222222-2222-2222-2222-222222222222')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for mid in ids:
                folder = root/'recordings/racing'/mid
                folder.mkdir(parents=True)
                (folder/'seat1.summary.json').write_text(json.dumps({'track': {'id': 'crossover'}}))
            def scenario(desc, **kwargs):
                return root, 1, desc['match_id'], None
            def rows(path):
                yield {'observation': {'tick': 0, 'phase': 'race', 'self': {
                    'status': 'racing', 'pit_state': 0, 'lap': 1, 's': 1900., 'speed_mps': 35.},
                    'weather': {'track_wetness': .9}, 'rivals': []}}
                yield {'observation': {'tick': 120, 'phase': 'race', 'self': {
                    'status': 'racing', 'pit_state': 0, 'lap': 1, 's': 2100., 'speed_mps': 35.},
                    'weather': {'track_wetness': .9}, 'rivals': [
                        {'gap_m': 30., 'dn': 1., 'speed_mps': 20.}]}}
                yield {'observation': {'tick': 240, 'phase': 'race', 'self': {
                    'status': 'racing', 'pit_state': 0, 'lap': 1, 's': 2250., 'speed_mps': 35.},
                    'weather': {'track_wetness': .9}, 'rivals': []}}
            focus = {'match_id': ids[0], 'public_analysis': {'track': {'id': 'crossover'}}}
            target = {'station_m': [2000, 2200], 'laps': [1], 'wetness': [.8, 1.]}
            with patch('coach.racing_field_gate.scenario', side_effect=scenario), patch('coach.public_match_data.rows', side_effect=rows):
                result = racing_cycle.traffic_assignment(focus, target, store=root)
                self.assertEqual(result['primary']['match_id'], ids[0])
                self.assertEqual(result['holdout']['match_id'], ids[1])
                self.assertIsNone(racing_cycle.traffic_assignment(focus, {**target, 'station_m': [10, 20]}, store=root))
                (root/'recordings/racing'/ids[1]/'seat1.summary.json').unlink()
                missing = racing_cycle.traffic_assignment(focus, target, store=root)
                self.assertTrue(missing['missing_holdout'])
                self.assertIsNone(missing['holdout'])

            for lever in ('Driver.traffic_path', 'brake_bias_front_pct'):
                work = {'B': {}, 'racing_experiment': {'lever': lever, 'why_this_lever': 'Clear the traffic queue',
                                                        'test_target': target}}
                with patch.object(racing_cycle, 'traffic_assignment', return_value=result) as selector:
                    experiment = racing_cycle.attach_traffic_assignment(work, focus)
                selector.assert_called_once_with(focus, target)
                self.assertEqual(work['B']['experiment']['traffic_assignment'], result)
                self.assertIs(work['racing_experiment'], experiment)
            work = {'B': {}, 'racing_experiment': {'lever': 'Driver.prepare_pace', 'why_this_lever': 'Improve corner speed'},
                    'improvement_plan': {'diagnosis': {'change': 'Raise corner speed',
                                                        'evidence': ['Traffic was clear']}}}
            with patch.object(racing_cycle, 'traffic_assignment') as selector:
                racing_cycle.attach_traffic_assignment(work, focus)
            selector.assert_not_called()
            self.assertNotIn('experiment', work['B'])


    def test_context_includes_diagnosed_braking_calculation(self):
        padding = '\n'.join(f'        filler_{i} = {i}' for i in range(260))
        source = f'''def prepare_pace(self):
    if abs(self.length - 5803.167) < 0.1:
        if 2000 < self.c['s'] < 2500:
            line = self.reference_line
{padding}
        brake_margin = self.measured_brake_margin
        decel = brake_margin * self.braking
        self.braking_budget = decel
'''
        method = ast.parse(source).body[0]
        context = racing_distance_edit.method_context(
            method, 'brake_margin measured_brake_margin', track_length=5803.167, stations=[2250, 2500])
        self.assertIn('brake_margin = self.measured_brake_margin', context)
        self.assertLessEqual(len(context.encode()), 4800)

    def test_reviewer_records_driver_and_setup_outcomes(self):
        state = {}
        racing_cycle.record_test(state, {'change': 'Driver.steering', 'status': 'target_untested',
                                         'reason': 'No changed calls', 'baseline_sha256': 'a',
                                         'bundle_sha256': 'b'}, 'change steering')
        racing_cycle.record_test(state, {'change': 'front_wing', 'status': 'coverage_failed',
                                         'reason': 'Road exit', 'baseline_sha256': 'c',
                                         'bundle_sha256': 'd'}, 'change wing')
        first, second = (r['review_decision'] for r in state['racing_sim_attempts'])
        self.assertEqual((first['kind'], first['outcome']), ('driver', 'control_unchanged'))
        self.assertEqual((second['kind'], second['outcome']), ('setup', 'safety_or_performance_regression'))
        self.assertEqual(first['candidate_sha256'], 'b')
