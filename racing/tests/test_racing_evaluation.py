import copy
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import numpy as np

from coach import bundle, loop, racing_assets, racing_driver, racing_dynamics as dynamics, training
from coach import racing_evaluation as evaluation, racing_profiles
from coach import racing_workflow
from coach.strategies import seed


def observation():
    return {'phase': 'qualifying', 'rules_version': 'rsi-racing-4.4', 'seat': 0, 'time': 0.,
            'tick': 0, 'phase_tick': 0, 'track_length_m': 5803.166698722436, 'rivals': [],
            'weather': {'track_wetness': 0.},
            'self': {'s': 100., 'n': 0., 'heading_error': 0., 'speed_mps': 30., 'yaw_rate': 0.,
                     'steer': 0., 'status': 'racing', 'pit_state': 0, 'lap': 0, 'compound': 'soft',
                     'tyre_temp_c': [80.]*4, 'g_lat': 0.},
            'preview': {'columns': ['distance_m', 'curvature_1pm', 'grade', 'half_width_left_m', 'half_width_right_m'],
                        'rows': [[15., 0., 0., 8., 8.]]}}


def metric(progress=60., offroad=0., heading=.1, outside=False):
    return {'progress_m': progress, 'offroad_exposure_ms': offroad, 'lateral_integral_ms': 0.,
            'heading_integral_rad_s': heading, 'outside_speed_support': outside}


class FlatTrack:
    name = 'synthetic-straight'
    length = 5803.166698722436
    columns = ['x_m', 'y_m', 'curvature_1pm', 'half_width_left_m', 'half_width_right_m']

    def at(self, field, s):
        return s if field == 'x_m' else 8. if field.startswith('half_width') else 0.


class RacingDynamicsTests(unittest.TestCase):
    def test_lookahead_math_uses_the_larger_term_from_the_actual_source(self):
        book={**seed('racing'),'ld_min':7,'ld_time':.35}
        rows=racing_workflow.controller_evidence(book=book)['source_checked_lookahead_examples']
        self.assertEqual([r['actual_max_lookahead_m'] for r in rows],[9.4,11.8])
        self.assertTrue(all(r['active_term']=='minimum' for r in rows))
    def test_public_track_coordinates_use_the_actual_station_period(self):
        track = dynamics.Track(5803.166698722436)
        self.assertEqual(track.name, 'crossover')
        self.assertAlmostEqual(float(track.at('x_m', 25)), float(track.at('x_m', 25+track.length)))
        with self.assertRaisesRegex(ValueError, 'exact public circuit'):
            dynamics.Track(6999.478)

    def test_fit_identifies_held_out_control_response(self):
        rng = np.random.default_rng(13)
        x = rng.normal(size=(1500, len(dynamics.FEATURES))); x[:, 0] = 1.
        weights = np.zeros((len(dynamics.FEATURES), 3)); weights[1, 0] = 8.; weights[2, 0] = 14.
        weights[5, 1] = -2.; weights[9, 1] = 3.; weights[8, 2] = -4.; weights[9, 2] = 1.2
        model = dynamics.fit(x[:1000], x[:1000]@weights)
        error = np.sqrt(np.mean((x[1000:]@np.asarray(model['weights'])-x[1000:]@weights)**2))
        self.assertLess(error, .02)

    def test_no_safety_or_progress_regression_can_be_hidden_by_a_gain(self):
        baseline = [{'id': str(i), 'metrics': metric()} for i in range(2)]
        candidate = [{'id': str(i), 'metrics': metric(progress=63.)} for i in range(2)]
        self.assertTrue(dynamics.compare(candidate, baseline, 'fixture')['ok'])
        for change in ({'offroad_exposure_ms': .1}, {'progress_m': 58.},
                       {'heading_integral_rad_s': .2}, {'outside_speed_support': True}):
            trial = copy.deepcopy(candidate); trial[1]['metrics'].update(change)
            self.assertFalse(dynamics.compare(trial, baseline, 'fixture')['ok'])
        self.assertFalse(dynamics.compare(baseline, baseline, 'fixture')['ok'])

    def test_bad_heldout_trajectories_remove_an_otherwise_fitted_model(self):
        o = observation(); key = dynamics.context(o)
        model = {'weights': np.zeros((len(dynamics.FEATURES), 3)).tolist(),
                 'rate_bounds': [[-10.]*3, [10.]*3]}
        cases = [{'context': key, 'observation': o, 'steps': [({'steer': 0.}, 1.)],
                  'expected': [100., 4., 0., 30., 0., 0.]} for _ in range(2)]
        calibration = {'models': {key: model}}
        dynamics.validate_rollouts(calibration, cases, FlatTrack())
        self.assertFalse(calibration['models'])
        self.assertEqual(calibration['rollout_validation'][key]['status'], 'rollout_not_validated')

    def test_closed_loop_progress_changes_with_candidate_actions(self):
        o = observation(); key = dynamics.context(o)
        weights = np.zeros((len(dynamics.FEATURES), 3)); weights[1, 0] = 8.; weights[2, 0] = 14.
        model = {'weights': weights.tolist(), 'rate_bounds': [[-30., -3., -3.], [20., 3., 3.]],
                 'speed_range': [0., 80.], 'temperature_range': [50., 100.], 'wetness_range': [0., 1.]}
        cases = [{'id': str(i), 'context': key, 'family': 'braking', 'observation': o,
                  'steps': [({'throttle': .5, 'brake': 0., 'steer': 0.}, 1/30)]*60,
                  'expected': [168., 0., 0., 38., 0., 0.]} for i in range(2)]
        with tempfile.TemporaryDirectory() as folder, patch.object(dynamics, 'Track', return_value=FlatTrack()),\
                patch.object(sys, 'path', list(sys.path)), patch.dict(sys.modules):
            roots = [Path(folder)/name for name in ('candidate', 'baseline')]
            for root, throttle in zip(roots, (.8, .5)):
                root.mkdir(); (root/'agent.py').write_text('def init(context): pass\n'
                    f'def act(o): return {{"throttle":{throttle},"brake":0.,"steer":0.}}\n')
            result = dynamics.run(*roots, {'length': FlatTrack.length, 'cases': cases,
                                           'calibration': {'models': {key: model}}})
        self.assertTrue(result['ok'], result)
        self.assertGreater(result['candidate'][0]['metrics']['progress_m'], result['baseline'][0]['metrics']['progress_m'])

    def test_capture_and_fit_keep_current_and_future_matches_out_of_training(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); store = root/'derived'; summaries = []
            for number in range(3):
                o = observation(); rng = np.random.default_rng(number); rows = []
                for step in range(800):
                    action = {'throttle': float(rng.random()), 'brake': float(rng.random()*.3),
                              'steer': float(rng.uniform(-.5, .5))}
                    rows.append({'seat': 0, 'observation': copy.deepcopy(o), 'action': action})
                    c = o['self']; dt = 1/30
                    c['speed_mps'] += dt*(8*action['throttle']-14*action['brake']-.03*c['speed_mps'])
                    c['yaw_rate'] += dt*(3*action['steer']-2*c['yaw_rate'])
                    c['steer'] += dt*(1.2*action['steer']-4*c['steer'])
                    o['time'] += dt; o['tick'] += 2
                raw = root/f'{number}.jsonl'; raw.write_text(''.join(json.dumps(r)+'\n' for r in rows)); stat = raw.stat()
                summary = {'status': 'verified', 'match_id': f'match-{number}', 'seat': 0,
                           'created_at': f'2026-11-{10+number}T00:00:00+00:00', 'sha256': str(number),
                           'file_size': stat.st_size, 'file_mtime_ns': stat.st_mtime_ns}
                meta = dynamics.capture(raw, summary, seed('racing'), store)
                self.assertNotIn('observation', meta)
                self.assertEqual(meta['features'], dynamics.FEATURES)
                summaries.append((raw, summary))
            result = dynamics.calibrate(*summaries[1], seed('racing'), store)
            stats = next(iter(result['contexts'].values()))
            self.assertEqual(stats['training_matches'], ['match-0'])
            self.assertEqual(stats['holdout_match'], 'match-1')
            self.assertEqual(stats['status'], 'transition_validated')
            with self.assertRaisesRegex(ValueError, 'changed'):
                dynamics.capture(summaries[1][0], {**summaries[1][1], 'file_size': -1}, seed('racing'), store)


class RacingSelectionTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('coach.validation_policy.mode', return_value='strict'))
        self.base = {'strategy': seed('racing'), 'code': 'driver'}
        self.first = {'strategy': {**seed('racing'), 'kv': 1.8}, 'code': 'driver', 'ready': True, 'id': 'first'}
        self.next = {'strategy': {**seed('racing'), 'kv': 1.7}, 'code': 'driver'}

    def test_one_unranked_official_trial_is_stable_until_played(self):
        unranked = evaluation.unranked('Collect another match')
        self.assertEqual(evaluation.choose(self.first, {}, self.base, unranked)['status'], 'official_calibration_trial')
        self.assertFalse(evaluation.choose(self.next, self.first, self.base, unranked)['ok'])
        self.first['uploaded_id'] = self.first['id']
        self.assertTrue(evaluation.choose(self.next, self.first, self.first, unranked)['ok'])

    def test_measured_candidate_must_improve_both_anchor_and_incumbent(self):
        gain = {'ok': True, 'status': 'local_rollout_gain'}
        self.assertFalse(evaluation.choose(self.next, self.first, self.base, gain)['ok'])
        self.assertFalse(evaluation.choose(self.next, self.first, self.base, gain, {'ok': False})['ok'])
        self.assertTrue(evaluation.choose(self.next, self.first, self.base, gain, gain)['ok'])

    def test_new_match_does_not_inherit_an_old_unranked_trial_lock(self):
        unranked=evaluation.unranked('Matching calibration is unavailable')
        self.first['source_match_id']='old-match'
        self.assertTrue(evaluation.choose(self.next,self.first,self.base,unranked,source_match_id='new-match')['ok'])
        self.first['source_match_id']='new-match'
        self.assertFalse(evaluation.choose(self.next,self.first,self.base,unranked,source_match_id='new-match')['ok'])

    def test_legacy_completion_review_supplies_the_old_trial_source(self):
        self.first['experiment']={'completion':{'source_match_id':'old-match'}}
        self.assertEqual(evaluation.trial_source(self.first),'old-match')
        self.assertTrue(evaluation.choose(self.next,self.first,self.base,evaluation.unranked('Missing calibration'),
            source_match_id='new-match')['ok'])

    def test_policy_hold_is_separate_from_a_negative_physical_measurement(self):
        held={'ok':False,'status':'incumbent_retained','reasons':['Keep selected trial']}
        result=evaluation.feedback(evaluation.unranked('Missing calibration'),held)
        self.assertEqual(result['validation_kind'],'selection_hold')
        self.assertEqual(result['measurement_status'],'calibration_unavailable')
        trial=evaluation.feedback(evaluation.unranked('Missing calibration'),
            {'ok':True,'status':'official_calibration_trial'})
        self.assertEqual(trial['validation_kind'],'unmeasured_trial')

    def test_evaluator_failure_and_measured_regression_cannot_become_calibration_trials(self):
        for status in ('evaluation_unavailable', 'evidence_unavailable', 'no_local_rollout_gain'):
            self.assertFalse(evaluation.choose(self.first, {}, self.base, evaluation.unranked('Failed', status))['ok'])

    def test_legacy_selection_is_labelled_without_changing_submission_bytes(self):
        state={'draft':copy.deepcopy(self.first)};before=loop.draft_id(state['draft'])
        self.assertTrue(evaluation.reconcile(state))
        self.assertEqual(loop.draft_id(state['draft']),before)
        self.assertFalse(state['draft']['improvement_verified'])
        self.assertFalse(evaluation.reconcile(state))


class RacingSetupScopeTests(unittest.TestCase):
    def test_profile_pit_changes_cannot_be_ranked_as_controller_gains(self):
        base = seed('racing')
        changed = {**base, 'map_profiles': {'highland': {'stops': [
            {**base['stops'][0], 'lap': 2}]}}}
        with tempfile.TemporaryDirectory() as folder:
            raw = Path(folder)/'trace.jsonl'; raw.write_text('verified own-seat export')
            stat = raw.stat()
            trace = {'status': 'verified', 'match_id': 'own-match', 'seat': 0, 'sha256': 'verified',
                     'file_size': stat.st_size, 'file_mtime_ns': stat.st_mtime_ns}
            focus = {'match_id': trace['match_id'], 'seat': 0, 'training': trace}
            with patch.object(training, 'paths', return_value=(raw, raw)), \
                    patch.object(evaluation, 'capture_export'), \
                    patch.object(evaluation, 'played_book', return_value=base), \
                    patch.object(dynamics, 'calibrate') as calibrate:
                result = evaluation.assess('candidate', changed, 'baseline', base, focus)
                self.assertEqual(result['status'], 'unsupported_setup_change')
                calibrate.assert_not_called()
                # The baseline must match the recorded effective pit schedule too.
                result = evaluation.assess('candidate', changed, 'baseline', changed, focus)
                self.assertEqual(result['status'], 'unsupported_setup_change')
                calibrate.assert_not_called()

    def test_profile_controller_changes_preserve_the_rollout_setup(self):
        base = seed('racing')
        changed = {**base, 'map_profiles': {'highland': {'preview': .15}}}
        self.assertTrue(evaluation.rollout_setup_matches(changed, base))
        self.assertFalse(evaluation.rollout_setup_matches({**base, 'fuel_load_kg': 9}, base))


class RacingProfileTests(unittest.TestCase):
    def setUp(self):
        self.loader = racing_assets.module_at('profile_test_loader', Path('racing/assets/template/agent.py'))
        self.root = racing_assets.ASSETS/'highland'; self.raw = (self.root/'plan.npz').read_bytes()
        self.data = self.loader.load_plan(self.root); n = self.data['plan']['n_nodes']
        self.profile = {'base_sha256': hashlib.sha256(self.raw).hexdigest(), 'offset_m': [.1]*n,
                        'speed_scale': [.98]*n, 'calibration': {'holdout_match': 'fixture'}}

    def test_profile_bundle_is_reproducible_and_keeps_baseline_files(self):
        book = seed('racing'); wrapper = loop.runtime_code('racing'); source = racing_driver.baseline()
        baseline = bundle.build('racing', book, wrapper)
        snapshot = racing_driver.snapshot(wrapper, source, {'highland': self.profile})
        first = bundle.build('racing', book, snapshot); self.assertEqual(first, bundle.build('racing', book, snapshot))
        with zipfile.ZipFile(io.BytesIO(first)) as archive:
            self.assertNotEqual(archive.read('weights/highland/plan.npz'), self.raw)
            self.assertEqual(archive.read('weights/crossover/plan.npz'), (racing_assets.ASSETS/'crossover/plan.npz').read_bytes())
        self.assertEqual(baseline, bundle.build('racing', book, wrapper))
        self.assertEqual((self.root/'plan.npz').read_bytes(), self.raw)
        refreshed = racing_driver.refresh_wrapper(snapshot, wrapper+'\n')
        self.assertEqual(racing_profiles.profiles(refreshed), {'highland': self.profile})

    def test_bad_geometry_or_stale_reference_cannot_be_packaged(self):
        for field, value in (('base_sha256', 'stale'), ('offset_m', [100.]*len(self.profile['offset_m'])),
                             ('speed_scale', [float('nan')]*len(self.profile['speed_scale']))):
            with self.subTest(field=field), self.assertRaises(ValueError):
                racing_profiles.apply(self.data, {**self.profile, field: value}, hashlib.sha256(self.raw).hexdigest())


if __name__ == '__main__':
    unittest.main()
