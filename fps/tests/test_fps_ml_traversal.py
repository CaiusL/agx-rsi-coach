import math
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from coach import fps_engine_env as env
from coach import fps_ml_traversal as traversal


class Geometry:
    ready = True
    def floor(self, x, y, z, **kwargs): return 0.
    def clear(self, a, b): return True


class World:
    identity = 'static-geometry'
    map = {'id': 'test'}
    routes = {'train': [([0, 0, 0], [5, 0, 0], 'train-edge')], 'heldout': []}
    mv = SimpleNamespace(max_speed=lambda weapon: 5., PlayerState=lambda **kw: SimpleNamespace(
        **{'vx': 0., 'vy': 0., 'grounded': True, **kw}))
    def __init__(self, blocked=False):
        self.calls = 0; self.blocked = blocked
    def advance(self, state, index, speed, decisions=1, tick=0):
        self.calls += 1
        if index == 1 and not self.blocked: state.x += .25*decisions
        return state
    def features(self, state, goal, speed, previous, stall, progress):
        return np.zeros(len(env.FEATURES), np.float32)


def policy(x):
    result = np.zeros((len(x), len(env.ACTIONS))); result[:, 1] = 1
    return result


def observation(arrived, seconds=1., dwell=0.):
    return {'status': 'measured', 'arrived': arrived, 'elapsed_s': seconds,
            'longest_dwell_s': dwell, 'blocked_motion_s': dwell}


class TraversalTests(unittest.TestCase):
    def test_probe_executes_the_frozen_network_in_the_simulator(self):
        world = World()
        with patch.object(world, 'features', wraps=world.features) as features:
            result = traversal.probe(world, policy, [0, 0, 0], [5, 0, 0], geometry=Geometry(), speed=5.)
        self.assertEqual(result['status'], 'measured')
        self.assertTrue(result['arrived']); self.assertGreater(world.calls, 10)
        self.assertGreater(features.call_count, 10)
        self.assertEqual(result['reset']['position'], [0., 0., 0.])
        self.assertLessEqual(result['end_distance_m'], 1.05)

    def test_blocked_trajectory_is_a_failure_with_measured_dwell(self):
        world = World(blocked=True)
        result = traversal.probe(world, policy, [0, 0, 0], [5, 0, 0], geometry=Geometry(), speed=5., max_sim_seconds=3.)
        self.assertFalse(result['arrived']); self.assertEqual(result['elapsed_s'], 3.)
        self.assertEqual(result['longest_dwell_s'], 3.)
        self.assertEqual(result['blocked_motion_s'], 3.)

    def test_wrong_floor_cannot_be_captured_despite_horizontal_arrival(self):
        result = traversal.probe(World(), policy, [0, 0, 0], [5, 0, 2], geometry=Geometry(), speed=5., max_sim_seconds=3.)
        self.assertFalse(result['arrived'])

    def test_invalid_floor_reset_is_unavailable_not_a_negative_label(self):
        geometry = Geometry(); geometry.floor = lambda *a, **kw: None
        result = traversal.probe(World(), policy, [0, 0, 0], [5, 0, 0], geometry=geometry, speed=5.)
        self.assertEqual(result, {'status': 'invalid_reset'})

    def test_nonfinite_policy_output_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'prediction'):
            traversal.probe(World(), lambda x: np.full((1, len(env.ACTIONS)), np.nan),
                            [0, 0, 0], [5, 0, 0], geometry=Geometry(), speed=5.)

    def test_cost_is_directed_smoothed_finite_and_frozen(self):
        a, b = [0, 0, 0], [5, 0, 0]
        cache = {'entries': {traversal.edge_key(a, b): {'trials': [observation(False, 3, 3)]}}}
        costs = traversal.cost_provider(cache)
        failed = costs(a, b, 1)
        self.assertTrue(math.isfinite(failed)); self.assertGreater(failed, costs(b, a, 1))
        cache['entries'].clear()
        self.assertEqual(costs(a, b, 1), failed)
        with self.assertRaises(ValueError): costs(a, b, math.inf)

    def test_successes_lower_the_cost_and_one_failure_does_not_delete_an_edge(self):
        a, b = [0, 0, 0], [5, 0, 0]; key = traversal.edge_key(a, b)
        failed = traversal.cost_provider({'entries': {key: {'trials': [observation(False, 5, 4)]}}})(a, b, 1)
        passed = traversal.cost_provider({'entries': {key: {'trials': [observation(True)]*3}}})(a, b, 1)
        self.assertGreater(failed, passed); self.assertGreaterEqual(passed, 1)

    def test_snap_preserves_heldout_reverse_and_duplicate_group_boundaries(self):
        world = World(); world.routes = {'heldout': [([0, 0, .1], [5, 0, .1], 'heldout-edge')], 'train': []}
        for a, b in [([0, 0, 0], [5, 0, 0]), ([5, 0, 0], [0, 0, 0]), ([1, 0, -.9], [3, 0, -.9])]:
            self.assertEqual(traversal.training_group(world, a, b), ('heldout', ['heldout-edge']))

    def test_cache_identity_separates_weights_physics_speed_and_protocol(self):
        world = World()
        with patch.object(traversal.sim, 'manifest', return_value='physics-v1'):
            original = traversal.identity(world, 'weights-v1')
            changed_model = traversal.identity(world, 'weights-v2')
            changed_speed = traversal.identity(world, 'weights-v1', speed=7.)
            changed_horizon = traversal.identity(world, 'weights-v1', max_sim_seconds=12.)
            changed_seed = traversal.identity(world, 'weights-v1', seed=420)
        with patch.object(traversal.sim, 'manifest', return_value='physics-v2'):
            changed_physics = traversal.identity(world, 'weights-v1')
        for changed in (changed_model, changed_speed, changed_horizon, changed_physics, changed_seed):
            self.assertNotEqual(original, changed)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'cache.json'; traversal._save(path, {'identity': original, 'entries': {}})
            self.assertEqual(traversal.load(path, original)['identity'], original)
            self.assertEqual(traversal.load(path, changed_model), {'identity': changed_model, 'entries': {}})

    def test_changed_inference_implementation_invalidates_same_weights(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(traversal.sim,'manifest',return_value='physics'):
            path=Path(directory)/'inference.py';path.write_text('def forward(): return 1')
            with patch.object(traversal.kit_policy,'__file__',str(path)):
                before=traversal.identity(World(),'same-weights')
                path.write_text('def forward(): return 2')
                after=traversal.identity(World(),'same-weights')
        self.assertEqual(before['model_sha256'],after['model_sha256'])
        self.assertNotEqual(before['adapter_sha256'],after['adapter_sha256'])

    def test_calibration_reuses_only_same_checkpoint_and_enforces_trial_budget(self):
        world = World(); edges = [([0, 0, 0], [5, 0, 0])]
        with tempfile.TemporaryDirectory() as directory, patch.object(traversal.sim, 'manifest', return_value='physics'),\
             patch.object(traversal, 'probe', return_value=observation(True)) as probe:
            path = Path(directory)/'cache.json'
            first = traversal.calibrate(world, policy, edges, model_sha256='weights-v1', cache_path=path,
                                        geometry=Geometry(), max_trials=1, trials_per_edge=3)
            self.assertEqual(first['run']['attempted_trials'], 1)
            self.assertEqual(len(first['entries']), 1)
            self.assertEqual(first['run']['stop_reason'], 'trial_budget')
            second = traversal.calibrate(world, policy, edges, model_sha256='weights-v1', cache_path=path,
                                         geometry=Geometry(), max_trials=0, trials_per_edge=1)
            self.assertEqual(probe.call_count, 1); self.assertEqual(second['run']['reused_trials'], 1)
            self.assertEqual(traversal.cache_digest(first), traversal.cache_digest(second))
            third = traversal.calibrate(world, policy, edges, model_sha256='weights-v2', cache_path=path,
                                        geometry=Geometry(), max_trials=1, trials_per_edge=1)
            self.assertEqual(probe.call_count, 2); self.assertNotEqual(first['identity'], third['identity'])

    def test_wall_budget_does_not_start_simulator_trials_after_expiry(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(traversal.sim, 'manifest', return_value='physics'),\
             patch.object(traversal, 'probe') as probe:
            result = traversal.calibrate(World(), policy, [([0, 0, 0], [5, 0, 0])], model_sha256='weights',
                cache_path=Path(directory)/'cache.json', geometry=Geometry(), max_wall_seconds=0)
            probe.assert_not_called(); self.assertEqual(result['run']['stop_reason'], 'wall_budget')

    def test_heldout_connection_is_never_probed_and_timings_do_not_change_digest(self):
        world = World(); world.routes = {'train': [], 'heldout': [([0, 0, 0], [5, 0, 0], 'heldout')]}
        with tempfile.TemporaryDirectory() as directory, patch.object(traversal.sim, 'manifest', return_value='physics'),\
             patch.object(traversal, 'probe') as probe:
            result = traversal.calibrate(world, policy, [([0, 0, .1], [5, 0, .1])], model_sha256='weights',
                cache_path=Path(directory)/'cache.json', geometry=Geometry())
            probe.assert_not_called(); self.assertEqual(result['run']['excluded_heldout_edges'], 1)
            before = traversal.cache_digest(result); result['run']['wall_seconds'] = 99
            self.assertEqual(before, traversal.cache_digest(result))


if __name__ == '__main__': unittest.main()
