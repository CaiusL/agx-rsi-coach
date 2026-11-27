import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from coach import racing_section_gaps, replay_racing, training


DRIVER = '''
class Driver:
    length = 6999.367
    def act(self, observation):
        if observation.get("driver_error"): raise KeyError("missing_state")
        return {"throttle": 0.0, "brake": 1.0, "steer": observation.get("steer", 0.0)}
'''
AGENT = '''
import formula_driver
_driver = None
def init(context): pass
def act(observation):
    global _driver
    if observation.get("unbound"): return {"throttle": 0.0, "brake": 1.0, "steer": 0.0}
    _driver = formula_driver.Driver()
    try: return _driver.act(observation)
    except Exception: return {"throttle": 0.0, "brake": 1.0, "steer": 0.0}
'''


def records(**extra):
    metadata = {'type': 'metadata', 'rules_version': 'rsi-racing-4.4',
                'participants': [{'seat': 6}]}
    # Published Highland qualifying spawn, close to another map's geometry.
    observation = {'phase': 'qualifying', 'track_length_m': 6999.367,
                   'self': {'x': -193.049675, 'y': 767.656065, 'status': 'racing'}, **extra}
    return [metadata, {'step': 0, 'observation': observation}]


class RacingReplayTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(tmp)
        self.enterContext(patch.object(sys, 'path', list(sys.path)))
        self.enterContext(patch.dict(sys.modules))
        (self.root/'formula_driver.py').write_text(DRIVER)
        (self.root/'agent.py').write_text(AGENT)

    def replay(self, **extra):
        trace = self.root/'trace.jsonl'
        trace.write_text(''.join(json.dumps(r)+'\n' for r in records(**extra)))
        return replay_racing.run(self.root, trace)

    def test_legitimate_braking_is_reported_and_allowed_when_driver_is_bound(self):
        ok, facts = self.replay()
        self.assertTrue(ok)
        self.assertEqual(facts['phases']['qualifying']['braking_calls'], 1)
        self.assertEqual(facts['unbound_active_calls'], 0)

    def test_partial_braking_is_not_misreported_as_no_braking(self):
        (self.root/'formula_driver.py').write_text(DRIVER.replace('"brake": 1.0','"brake": 0.4'))
        ok,facts=self.replay()
        self.assertTrue(ok)
        self.assertEqual(facts['phases']['qualifying']['braking_calls'],1)
        self.assertEqual(facts['phases']['qualifying']['full_braking_calls'],0)

    def test_paired_replay_counts_actual_active_command_changes(self):
        baseline=self.root/'baseline';baseline.mkdir()
        (baseline/'agent.py').write_text(AGENT)
        (baseline/'formula_driver.py').write_text(DRIVER.replace('observation.get("steer", 0.0)','0.5'))
        trace=self.root/'trace.jsonl';trace.write_text(''.join(json.dumps(r)+'\n' for r in records()))
        ok,facts=replay_racing.run(self.root,trace,baseline)
        self.assertTrue(ok);self.assertEqual(facts['changed_active_actions'],1)
        self.assertEqual(facts['baseline_errors'],0)
        self.assertEqual(facts['steering_effects']['abs_decreased'],1)
        self.assertEqual(facts['steering_effects']['abs_increased'],0)
        self.assertEqual(facts['steering_effects']['max_delta'],.5)

    def test_paired_replay_detects_swallowed_baseline_errors(self):
        baseline=self.root/'baseline';baseline.mkdir()
        (baseline/'agent.py').write_text(AGENT)
        (baseline/'formula_driver.py').write_text(DRIVER.replace('if observation.get("driver_error"):', 'if True:'))
        trace=self.root/'trace.jsonl';trace.write_text(''.join(json.dumps(r)+'\n' for r in records()))
        _,facts=replay_racing.run(self.root,trace,baseline)
        self.assertGreater(facts['baseline_errors'],0)

    def test_located_active_car_cannot_silently_remain_unbound(self):
        ok, facts = self.replay(unbound=True)
        self.assertFalse(ok)
        self.assertEqual(facts['unbound_active_calls'], 1)

    def test_wrapper_swallowing_driver_exception_remains_visible(self):
        ok, facts = self.replay(driver_error=True)
        self.assertFalse(ok)
        self.assertEqual(facts['exceptions'], 0)
        self.assertEqual(facts['swallowed_errors'], 1)

    def test_wrong_track_or_invalid_action_fails(self):
        self.assertEqual(self.replay(track_length_m=5803.167)[1]['wrong_track_calls'], 1)
        self.assertEqual(self.replay(steer=float('nan'))[1]['invalid_returns'], 1)


class RacingSectionGapTests(unittest.TestCase):
    def test_grid_approach_does_not_count_as_the_first_lap_final_sector(self):
        def run(times):
            return {'samples': [[t, 0, 0, 30, s, 1, .1, .5, 0, 0] for t, s in times],
                    'result': {'completed_laps': 1, 'lap_crossings_s': [10.2]}}

        flying = run([(0., 88), (.1, 94), (.2, 2), (9.9, 86), (10., 90), (10.1, 97)])
        reference = run([(0., 2), (9.9, 86), (10., 90), (10.1, 97)])
        audit = racing_section_gaps.compare(flying, reference, 100, [90])
        self.assertEqual(audit['sections'][-1]['station_m'], [90, 100])
        self.assertAlmostEqual(audit['sections'][-1]['gap_s'], 0.)

    def test_partitions_equal_distance_time_and_checks_wetness(self):
        def run(delay, finish, wet):
            samples = [[first + delay, 0, 0, speed, station, 1, wet, throttle, 0, 0]
                       for first, station, speed, throttle in [(.0, 0, 20, .4), (.1, 5, 25, .6), (.2, 10, 30, .8)]]
            return {'samples':samples, 'result':{'completed_laps':1, 'lap_crossings_s':[finish]}}

        reference = run(1, 4, .75)
        audit = racing_section_gaps.compare(run(2, 6, .80), reference, 20, [4, 8])
        self.assertAlmostEqual(sum(section['gap_s'] for section in audit['sections']), 2.)
        middle = audit['sections'][1]
        self.assertEqual(middle['matched_passages'], 1)
        self.assertAlmostEqual(middle['laps'][0]['winner_exit'][2], .72)
        drier = racing_section_gaps.compare(run(2, 6, .6), reference, 20, [4, 8])
        self.assertEqual(drier['sections'][1]['matched_passages'], 0)


class RacingTrainingGateTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(tmp)
        self.enterContext(patch.object(training, 'STORE', self.root/'training'))
        self.enterContext(patch('coach.match_retention.latest_only', return_value=True))
        raw, _ = training.paths('racing', '5f149fca-4e4e-4739-90e4-40316e602c22', 6)
        raw.parent.mkdir(parents=True)
        raw.write_text(''.join(json.dumps(r)+'\n' for r in records()))
        stat = raw.stat()
        self.focus = {'match_id': '5f149fca-4e4e-4739-90e4-40316e602c22', 'seat': 6,
                      'training': {'status': 'verified', 'match_id': '5f149fca-4e4e-4739-90e4-40316e602c22',
                                   'seat': 6, 'file_size': stat.st_size, 'file_mtime_ns': stat.st_mtime_ns,
                                   'sha256': 'verified-test-decisions'}}
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            archive.writestr('agent.py', AGENT)
            archive.writestr('formula_driver.py', DRIVER)
        self.bundle = buffer.getvalue()

    def test_gate_extracts_racing_bundle_and_retries_transient_worker_error(self):
        def evaluate(args, **kwargs):
            self.assertEqual(Path(args[2]).name, 'replay_racing.py')
            folder = Path(args[3])
            self.assertTrue((folder/'formula_driver.py').is_file())
            return SimpleNamespace(stdout='{"ok":true,"facts":{"calls":1}}\n')
        with patch('coach.bundle.build', return_value=self.bundle), patch.object(
                subprocess, 'run', side_effect=[subprocess.TimeoutExpired('runner', 90), evaluate]) as runner:
            with self.assertRaises(training.EvidenceUnavailable):
                training.check_replay('racing', AGENT, {}, self.focus)
            runner.side_effect = evaluate
            self.assertTrue(training.check_replay('racing', AGENT, {}, self.focus)[0])
            self.assertTrue(training.check_replay('racing', AGENT, {}, self.focus)[0])
        self.assertEqual(runner.call_count, 2)

    def test_latest_only_racing_waits_for_its_own_verified_trace(self):
        with patch('coach.bundle.build') as build:
            with self.assertRaises(training.EvidenceUnavailable):
                training.check_replay('racing', AGENT, {}, {**self.focus, 'training': {'status': 'preparing'}})
        build.assert_not_called()
