import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from coach import racing_distance_edit, racing_driver, racing_ghost_tasks as tasks
from coach.omlx import OmlxError
from coach.strategies import seed


class WinnerGhostTaskTests(unittest.TestCase):
    def test_corner_target_groups_equivalent_laps_and_keeps_other_grip_separate(self):
        def passage(lap, wetness):
            point = [30., wetness, .5, 0., 0.]
            return {'lap':lap, **dict.fromkeys(('own_entry', 'own_exit', 'winner_entry', 'winner_exit'), point)}

        witness = passage(4, .70)
        sector = {'station_m':[4400,4650]}
        target = tasks._corner_target(sector, witness, [passage(1, .67), passage(2, .94), witness])
        self.assertEqual(target, {'station_m':[4400,4650], 'laps':[0,3], 'wetness':[.645,.725]})

    def test_winner_control_inside_sector_can_assign_the_edit(self):
        def run(step, middle_throttle, middle_wetness):
            samples = []
            for i in range(13):
                station = i * 62.5
                throttle = middle_throttle if station == 375 else .25
                wetness = middle_wetness if 250 < station < 500 else .76
                samples.append([i * step, station, 0, 25, station, 1, wetness, throttle, 0, 0])
            return {'samples':samples, 'completed_laps':4, 'elapsed_s':450., 'clean':True,
                    'recorded_weather_through_s':480., 'lap_crossings_s':[12 * step]}

        baseline = run(.20, .25, .76)
        ghost = run(.10, .92, .78)
        scenario = {'track':'parkland', 'profile':'wet', 'winner_match_id':'winner', 'winner_s':400.,
                    'weather_sha256':'weather', 'ghost':{'samples':ghost['samples'], 'result':ghost}}
        focus = {'match_id':'official', 'public_analysis':{'track':{'length_m':750.}}}
        parent = {'id':'exact', 'bundle_sha256':'parent'}

        with patch.object(tasks, 'reference', return_value=scenario), patch.object(tasks, '_baseline', return_value=baseline):
            _, selected = tasks.select({}, focus, parent)
            model = tasks.model_task(selected)
            self.assertEqual(model['control'], 'throttle')
            self.assertEqual(model['locked_test_target']['station_m'], [250, 500])
            self.assertEqual(model['movement_witness_lap'], 1)
            self.assertEqual(model['control_reference'][1], {
                'station_m':375.0, 'baseline':[25.0, .76, .25, 0.0, 0.0],
                'winner':[25.0, .78, .92, 0.0, 0.0], 'line_gap_m':0.0})

        ghost = run(.10, .92, .96)
        scenario['ghost'] = {'samples':ghost['samples'], 'result':ghost}
        with patch.object(tasks, 'reference', return_value=scenario), patch.object(tasks, '_baseline', return_value=baseline):
            _, selected = tasks.select({}, focus, parent)
            self.assertIsNone(selected)

    def test_short_screen_requires_the_named_control_and_gain_before_full_race(self):
        task = {'id':'example', 'track':'parkland', 'profile':'saturated', 'parent_sha256':'parent',
                'winner_match_id':'winner', 'winner_s':390., 'weather_sha256':'weather', 'baseline_finish_s':450.,
                'test_target':{'station_m':[4000,4250], 'laps':[0], 'wetness':[.6,.7]}}
        passage = {'lap':1, 'exit_s':70., 'elapsed_s':8., 'wetness':[.63,.65]}
        before = {'clean':True, 'sector_passages':[passage], 'recorded_weather_through_s':455.,
                  'target_exposure':{'0':{'eligible_calls':20, 'changed_controls':{'brake':5, 'throttle':2}}}}
        after = {**before, 'sector_passages':[{**passage, 'elapsed_s':7.5}]}
        finish = {'clean':True, 'completed_laps':4, 'end':'finished', 'elapsed_s':440., 'recorded_weather_through_s':455.}
        with TemporaryDirectory() as folder:
            package = Path(folder)/'candidate.zip'
            package.write_bytes(b'candidate')
            with patch.object(tasks, '_simulate', return_value=before) as run:
                result = tasks.screen('played.zip', package, task, 'steer')
                self.assertEqual(result['status'], 'target_untested')
                self.assertEqual(result['target_diagnostic']['code'], 'target_control_unchanged')
                self.assertEqual(result['target_diagnostic']['eligible_calls'], 20)
                self.assertEqual(run.call_count, 1)
            ledger = {}
            recorded_task = {**task, 'method':'prepare_pace'}
            review = {**result, 'sector_screen':result}
            tasks.record(ledger, recorded_task, review)
            self.assertTrue(tasks.retry_pending(ledger, recorded_task))
            self.assertFalse(tasks.completed(ledger, recorded_task))
            tasks.record(ledger, recorded_task, review)
            self.assertFalse(tasks.retry_pending(ledger, recorded_task))
            self.assertTrue(tasks.completed(ledger, recorded_task))
            with patch.object(tasks, '_simulate', return_value={**before, 'sector_passages':[]}):
                missed = tasks.screen('played.zip', package, task, 'steer')
                self.assertEqual(missed['target_diagnostic']['code'], 'target_not_reached')
            with patch.object(tasks, '_simulate', side_effect=[before, before]) as run:
                self.assertEqual(tasks.screen('played.zip', package, task, 'brake')['status'], 'sector_not_improved')
                self.assertEqual(run.call_count, 2)
            with patch.object(tasks, '_simulate', side_effect=[before, {**after, 'clean':False}]) as run:
                self.assertEqual(tasks.screen('played.zip', package, task, 'brake')['status'], 'sector_regression')
                self.assertEqual(run.call_count, 2)
            with patch.object(tasks, '_simulate', side_effect=[before, after, finish]) as run:
                result = tasks.screen('played.zip', package, task, 'brake')
                self.assertTrue(result['ok'])
                self.assertEqual(result['recorded_finish']['gap_s'], 50.)
                self.assertEqual(run.call_count, 3)
            again = {**passage, 'lap':4, 'exit_s':352.}
            multi = {**task, 'test_target':{**task['test_target'], 'laps':[0,3]}}
            before = {**before, 'sector_passages':[passage, again]}
            after = {**after, 'sector_passages':[*after['sector_passages'], {**again, 'elapsed_s':8.2}]}
            with patch.object(tasks, '_simulate', side_effect=[before, after]) as run:
                result = tasks.screen('played.zip', package, multi, 'brake')
                self.assertEqual(result['status'], 'sector_not_improved')
                self.assertEqual([r['gain_s'] for r in result['passages']], [.5,-.2])
                self.assertEqual(run.call_args_list[0].kwargs['stop_after_lap'], 3)
                self.assertEqual(run.call_count, 2)
            after['sector_passages'][-1] = again
            with patch.object(tasks, '_simulate', side_effect=[before, after, finish]):
                result = tasks.screen('played.zip', package, multi, 'brake')
                self.assertTrue(result['ok'])
                self.assertEqual([r['lap'] for r in result['passages']], [0,3])

    def test_model_cannot_move_the_task_to_another_control_or_sector(self):
        source = 'class Driver:\n    def prepare_pace(self, brake):\n        return brake * 0.9\n'
        code = racing_driver.snapshot('wrapper', source)
        cfg = SimpleNamespace(omlx_url='unused', omlx_model='test', omlx_key='')
        sector = {'station_m':[4000,4250], 'laps':[1], 'wetness':[.9,1.]}
        target = {'track':'parkland', 'profile':'saturated', 'parent_id':'exact', 'task_id':'task',
                  'track_length_m':5795., 'control':'brake', 'locked_test_target':sector}
        edit = {'method':'Driver.prepare_pace', 'before':'    return brake * 0.9', 'after':'    return brake * 0.92',
                'control':'brake', 'hypothesis':'Test the measured braking reserve.', 'falsifier':'No sector gain.'}
        with patch.object(racing_distance_edit, 'chat_json', return_value=edit) as model:
            _, _, experiment, _ = racing_distance_edit.propose(
                cfg, {}, seed('racing'), code, target, {}, None, selected_method='prepare_pace')
            self.assertEqual(experiment['test_target'], sector)
            self.assertEqual(experiment['ghost_control'], 'brake')
            self.assertEqual(json.loads(model.call_args.args[2][1]['content'])['case']['locked_test_target'], sector)
        for answer in ({**edit, 'control':'steer'}, {**edit, 'test_target':{**sector, 'laps':[0]}}):
            with patch.object(racing_distance_edit, 'chat_json', return_value=answer), self.assertRaises(OmlxError):
                racing_distance_edit.propose(cfg, {}, seed('racing'), code, target, {}, None, selected_method='prepare_pace')
        for condition in ("self.c['lap'] == 1", 'self.s > 5795'):
            answer = {**edit, 'after':f'    return brake * (0.92 if {condition} else 0.9)'}
            with patch.object(racing_distance_edit, 'chat_json', return_value=answer), self.assertRaisesRegex(OmlxError, 'physical corner'):
                racing_distance_edit.propose(cfg, {}, seed('racing'), code, target, {}, None, selected_method='prepare_pace')
        edit['after'] = "    return brake * (0.92 if 4000 <= self.c['s'] <= 4250 and self.wet >= .9 else 0.9)"
        with patch.object(racing_distance_edit, 'chat_json', return_value=edit):
            _, code_after, _, _ = racing_distance_edit.propose(
                cfg, {}, seed('racing'), code, target, {}, None, selected_method='prepare_pace')
        self.assertIn("self.c['s']", racing_driver.unpack(code_after)[1])

    def test_locked_sector_excerpt_uses_matching_circuit_and_station(self):
        filler = ''.join(f'        harmless_{i} = self.wet * 0.25\n' for i in range(100))
        source = ('class Driver:\n    def prepare_pace(self):\n'
                  '        station = self.c["s"]\n'
                  '        if abs(self.length - 5803.167) < 0.1:\n'
                  '            if 5120 <= station <= 5360:\n'
                  '                corner = self.wet * 0.7\n'
                  '        if abs(self.length - 5795.843) < 0.1:\n'
                  '            if 5250 <= station <= 5500:\n'
                  '                saturated_first_line = self.wet * 0.6\n'
                  + filler + '        return corner\n')
        code = racing_driver.snapshot('wrapper', source)
        cfg = SimpleNamespace(omlx_url='unused', omlx_model='test', omlx_key='')
        target = {'track':'crossover', 'profile':'saturated', 'parent_id':'exact', 'task_id':'task',
                  'track_length_m':5803.167, 'control':'brake',
                  'diagnosis':{'note':'Review saturated_first_line and steering.'},
                  'locked_test_target':{'station_m':[5250,5500], 'laps':[2], 'wetness':[.9,1.]}}
        edit = {'method':'Driver.prepare_pace', 'before':'            corner = self.wet * 0.7',
                'after':'            corner = self.wet * 0.72', 'control':'brake',
                'hypothesis':'Use the measured braking reserve.', 'falsifier':'No sector gain.'}
        with patch.object(racing_distance_edit, 'chat_json', return_value=edit) as model:
            racing_distance_edit.propose(cfg, {}, seed('racing'), code, target, {}, None,
                                         selected_method='prepare_pace')
        excerpt = json.loads(model.call_args.args[2][1]['content'])['editable_methods'][edit['method']]
        self.assertIn('5120 <= station <= 5360', excerpt)
        self.assertNotIn('saturated_first_line', excerpt)
        self.assertNotIn('5795.843', excerpt)
        self.assertLessEqual(len(excerpt.encode()), 4800)
