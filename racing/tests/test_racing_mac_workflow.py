from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from coach import racing_driver, racing_mac, racing_reference, racing_rules, racing_sector_screen
from coach.racing_mac_runner import _agent, _sample, evaluate
from coach.racing_traffic import RaceTraffic


def focus(match='crash', track='crossover', wetness=0, laps=3, status='retired'):
    return {'match_id': match, 'seat': 7, 'status': 'succeeded', 'created_at': '2026-11-20T00:39:00+00:00',
            'public_analysis': {'status': 'verified', 'match_id': match, 'our_seat': 7,
                'track': {'id': track, 'length_m': 5803.167},
                'weather_by_phase': {'race': {'peak_wetness': wetness}},
                'our_result': {'race_status': status, 'classified': True, 'completed_laps': laps,
                    'winner_completed_laps': 4, 'classification_rules_version': racing_rules.VERSION,
                    'incidents': 0, 'retirements': [] if status == 'finished' else [{'reason': 'damage'}]}}}


class MacWorkflowTests(TestCase):
    def test_traffic_checkpoint_warms_driver_without_consuming_the_checkpoint(self):
        traffic = RaceTraffic.__new__(RaceTraffic)
        traffic.seat = 2
        traffic.checkpoint = {'tick': 12}
        seen = []

        def act(observation):
            seen.append(observation['tick'])
            return {'throttle': .4, 'brake': 0., 'steer': 0.}

        with TemporaryDirectory() as folder:
            traffic.trace = Path(folder)/'decisions.jsonl'
            rows = [{'type': 'metadata'}] + [
                {'seat': seat, 'observation': {'tick': tick}}
                for seat, tick in [(2, 4), (3, 6), (2, 8), (2, 10), (2, 12), (2, 14)]
            ]
            traffic.trace.write_text(''.join(json.dumps(row)+'\n' for row in rows))
            traffic.warm_driver(SimpleNamespace(act=act), [])
        self.assertEqual(seen, [4, 8, 10])

    def test_simulated_overlap_can_disagree_with_recorded_clearance(self):
        from coach import racing_distance_runner  # Loads the shared track geometry.

        traffic = RaceTraffic.__new__(RaceTraffic)
        traffic.track = SimpleNamespace(id='parkland')
        traffic.ticks = (101, 104)
        traffic.contact = {'seat': 6, 'tick': 103, 'clearance_m': -.02}
        traffic.hold, traffic.blocker = {}, None
        traffic.own_poses = {101: (0., 0., 0.), 104: (1., 0., 0.)}
        traffic.peer_rows = {6: {101: (18., 0., 0.), 104: (19., 0., 0.)}}

        self.assertGreater(traffic.recorded_contact_clearance(), 12.)
        self.assertLess(traffic.contact['clearance_m'], 0.)
        traffic.peer_rows[6].pop(104)
        self.assertIsNone(traffic.recorded_contact_clearance())

    def test_paired_drivers_load_their_own_pace_helpers(self):
        metadata = {'participants': [{'seat': 0}], 'rules_version': 'rsi-racing-4.4'}
        with TemporaryDirectory() as temp, patch.dict(sys.modules):
            root = Path(temp)
            agents = []
            for name, throttle in (('candidate', .6), ('parent', .4)):
                bundle = root / f'{name}.zip'
                with ZipFile(bundle, 'w') as archive:
                    archive.writestr('parkland_pace_v55.py', f'THROTTLE = {throttle}\n')
                    archive.writestr('wet_braking_after_traffic.py', f'BRAKE = {1-throttle}\n')
                    archive.writestr('formula_pace.py', 'from parkland_pace_v55 import THROTTLE\n'
                                     'from wet_braking_after_traffic import BRAKE\n')
                    archive.writestr('formula_driver.py', 'from formula_pace import THROTTLE, BRAKE\n\n'
                                     'class Driver:\n'
                                     '    def act(self, observation):\n'
                                     '        return {"throttle": THROTTLE, "brake": round(BRAKE, 1)}\n')
                    archive.writestr('agent.py', 'from formula_driver import Driver\n\n'
                                     'def init(context):\n'
                                     '    global act\n'
                                     '    act = Driver().act\n')
                agent, _ = _agent(bundle, root / name, name, metadata)
                agents.append(agent)
            self.assertEqual([agent.act({}) for agent in agents],
                             [{'throttle': .6, 'brake': .4}, {'throttle': .4, 'brake': .6}])

    def test_control_preflight_prefers_verified_replay_and_stops_on_a_mac_witness(self):
        from contextlib import nullcontext
        import json
        from pathlib import Path
        from types import SimpleNamespace

        target = {'station_m':[500,750],'laps':[2],'wetness':[.5,1]}
        parent, candidate = Path('parent.zip'), Path('candidate.zip')
        clear = {'eligible_calls':18,'exercised':False}
        witness = {'eligible_calls':1,'exercised':True}
        responses = [SimpleNamespace(returncode=0,stdout=json.dumps(row)) for row in (clear, witness)]
        with patch.object(racing_sector_screen.racing_coverage,'sim_slot',side_effect=nullcontext), \
                patch.object(racing_sector_screen.subprocess,'run',side_effect=responses) as run:
            replay = racing_sector_screen.preflight(parent,candidate,'highland',target,witness)
            self.assertEqual(replay['source'], 'verified_replay')
            run.assert_not_called()
            probe = racing_sector_screen.preflight(parent,candidate,'highland',target,clear)
            self.assertTrue(probe['exercised'])
            self.assertEqual(probe['eligible_calls'],19)
            self.assertEqual(run.call_count,2)

    def test_failed_edit_key_ignores_draft_metadata_and_formatting(self):
        first = {'strategy':{'name':'first'},
                 'code':racing_driver.snapshot('pass','class Driver:\n    def steer(self):\n        return .8\n')}
        same = {'strategy':{'name':'renamed'},
                'code':racing_driver.snapshot('pass','class Driver:\n    def steer(self):\n        """A new title."""\n        return 0.80\n')}
        different = {'strategy':{'name':'other'},
                     'code':racing_driver.snapshot('pass','class Driver:\n    def steer(self):\n        return .7\n')}
        first_key = racing_mac._edit_key(first,'Driver.steer')
        self.assertEqual(first_key,racing_mac._edit_key(same,'Driver.steer'))
        self.assertNotEqual(first_key,racing_mac._edit_key(different,'Driver.steer'))

    def test_sector_exposure_requires_the_exact_lap_station_and_wetness(self):
        import json

        target = racing_sector_screen.validate(
            {'station_m':[500,750], 'laps':[2], 'wetness':[.5,.8]}, 6999)
        rows = []
        for tick, lap, station, wetness in (
                (10, 1, 520, .6), (12, 2, 460, .6), (14, 2, 520, .49),
                (16, 2, 520, .5), (18, 2, 750, .8), (20, 2, 750, .801)):
            rows.append(json.dumps({'observation': {
                'phase':'race', 'tick':tick, 'self':{'status':'racing','lap':lap,'s':station},
                'weather':{'track_wetness':wetness}}}))
        ticks = set()
        _sample(rows, None, False, 'wet', target, ticks)
        self.assertEqual(ticks, {16,18})
        exposure = {}
        matched = json.loads(rows[3])['observation']
        racing_sector_screen.record(exposure, matched, {'throttle':.5}, {'throttle':.5, 'debug_target':30})
        self.assertEqual(exposure[2], {'eligible_calls':1,'changed_calls':0})
        racing_sector_screen.record(exposure, matched, {'throttle':.5}, {'throttle':.6})
        self.assertEqual(exposure[2]['first_change']['controls']['throttle'], {'parent':.5,'candidate':.6})

    def test_sector_gate_counts_only_changed_controls_and_requires_clean_completion(self):
        target = {'station_m':[500,750],'laps':[2],'wetness':[.5,1]}
        parent = {'profile':'wetting','target_exposure':{2:{'eligible_calls':10,'changed_calls':0}},
                  'sector_passages':[{'lap':3,'elapsed_s':8.0}]}
        candidate = {'profile':'wetting','clean':True,'completed_laps':4,
                     'sector_passages':[{'lap':3,'elapsed_s':7.8}]}
        cases = [{'parent':parent,'candidate':candidate}]
        screen = racing_sector_screen.verdict
        result = screen('highland', target, cases)
        self.assertEqual(result['status'], 'target_untested')
        self.assertFalse(result['exercised'])
        parent['target_exposure'][2]['changed_calls'] = 3
        self.assertTrue(screen('highland', target, cases)['ok'])
        candidate.update(clean=False, completed_laps=3)
        result = screen('highland', target, cases)
        self.assertTrue(result['exercised'])
        self.assertFalse(result['ok'])
        self.assertEqual(result['status'], 'sector_regression')

    def test_damage_cannot_displace_a_shorter_undamaged_run(self):
        running = focus('clock-expired', laps=2, status='running')
        running['public_analysis']['our_result']['retirements'] = []
        damaged = focus('damaged', laps=3)
        with patch.object(racing_reference, '_setup', side_effect=lambda state, row: {'id': row['match_id']}):
            for first, second in ((running, damaged), (damaged, running)):
                state = {}
                racing_reference.observe_baseline(state, first)
                racing_reference.observe_baseline(state, second)
                self.assertEqual(racing_reference.benchmark_for(state, running)['baseline']['id'], 'clock-expired')

    def test_smaller_road_exit_in_damage_corner_is_still_unresolved(self):
        case = dict(kind='damage_lead_in', supported=True, new_incident=False,
                    clearance_signal=1, progress_signal=1, after={'off_track': True})
        control = dict(case, kind='clean_control', after={'off_track': False})
        for survival in (True, False):
            self.assertFalse(evaluate([case, control], survival, damage_reported=True)[0])

    def test_reference_keeps_equal_finish_and_separates_weather(self):
        state = {}
        dry = focus()
        with patch.object(racing_reference, '_setup', side_effect=lambda state, row: {'id': row['match_id']}):
            self.assertTrue(racing_reference.observe_baseline(state, dry))
            self.assertFalse(racing_reference.observe_baseline(state, focus('another-retirement')))
            self.assertTrue(racing_reference.observe_baseline(state, focus('clean', laps=4, status='finished')))
            self.assertFalse(racing_reference.observe_baseline(state, focus('later', laps=4, status='finished')))
            self.assertTrue(racing_reference.observe_baseline(state, focus('wet', wetness=.8)))
        self.assertEqual(racing_reference.benchmark_for(state, dry)['baseline']['id'], 'clean')
        self.assertEqual(racing_reference.benchmark_for(state, focus(wetness=.8))['baseline']['id'], 'wet')
        self.assertEqual(racing_reference.protected_matches(state), {'clean', 'wet'})

    def test_semantic_change_and_runtime_scope(self):
        baseline = {'strategy': {'name': 'prior', 'race_margin': 1.0},
                    'code': racing_driver.snapshot('pass', 'class Driver:\n    def steer(self):\n        return 1\n')}
        candidate = {'strategy': {'name': 'trial', 'race_margin': 1.0},
                     'code': racing_driver.snapshot('pass', 'class Driver:\n    def steer(self):\n        return -1\n')}
        self.assertEqual(racing_mac.changes(candidate, baseline), ['Driver.steer'])
        mixed = focus(wetness=.8)
        mixed['public_analysis']['retirement_windows'] = [
            {'tick':154,'phase':'race','reported_reason':'damage','preceding_public_samples':[
                {'tick':153,'phase':'race','status':'racing','wetness':0.0}]}]
        self.assertEqual(racing_reference.context(mixed),'crossover:wet')
        scoped = racing_mac.scope_driver(candidate, baseline, mixed)
        _, text = racing_driver.unpack(scoped)
        namespace = {}
        exec(compile(text, '<scoped driver>', 'exec'), namespace)
        driver = namespace['Driver']()
        driver.length = 5803.167
        driver.o = {'phase': 'race', 'weather': {'track_wetness': 0}}
        self.assertEqual(driver.steer(), -1)
        driver.o['weather']['track_wetness'] = .6
        self.assertEqual(driver.steer(), 1)
        driver.o['weather']['track_wetness'] = 0
        driver.length = 6999.367
        self.assertEqual(driver.steer(), 1)
        candidate['strategy']['race_margin'] = .99
        self.assertEqual(racing_mac.changes(candidate, baseline), ['race_margin', 'Driver.steer'])

    def test_distance_driver_scope_uses_the_synthetic_target_circuit(self):
        baseline = {'strategy':{}, 'code':racing_driver.snapshot(
            'pass', 'class Driver:\n    def steer(self):\n        return 1\n')}
        candidate = {'strategy':{}, 'code':racing_driver.snapshot(
            'pass', 'class Driver:\n    def steer(self):\n        return -1\n')}
        code = racing_mac.scope_driver(candidate, baseline, focus(track='highland'),
                                       shared_race_rule=True, distance_track='parkland')
        namespace = {}
        exec(racing_driver.unpack(code)[1], namespace)
        driver = namespace['Driver']()
        driver.o = {'phase':'race'}
        driver.length = 6999.367
        self.assertEqual(driver.steer(), 1)
        driver.length = 5795.843
        self.assertEqual(driver.steer(), -1)
        driver.o['phase'] = 'qualifying'
        self.assertEqual(driver.steer(), 1)

    def test_different_track_replay_accepts_neutral_controls_but_holds_regression(self):
        control = {'kind':'clean_control', 'supported':True, 'new_incident':False,
                   'progress_signal':0, 'clearance_signal':0}
        neutral = {'ok':False, 'status':'inconclusive', 'windows':[control],
                   'reason':'No improvement beyond replay error on a supported target window.'}
        self.assertTrue(racing_mac._control_replay_passed(neutral))
        for update in ({'new_incident':True}, {'clearance_signal':-1},
                       {'progress_signal':-1}, {'supported':False}):
            with self.subTest(update=update):
                self.assertFalse(racing_mac._control_replay_passed({**neutral,'windows':[{**control,**update}]}))
        self.assertFalse(racing_mac._control_replay_passed({**neutral, 'full_incident':{'ok':False}}))

    def test_baseline_refreshes_archived_identity_with_full_live_trace(self):
        latest = focus()
        latest['training'] = {'status': 'verified', 'sha256': 'full', 'source_hash': 'bundle'}
        archived = deepcopy(latest)
        archived['training'].pop('sha256')
        setup = {'strategy': {}, 'code': 'pass', 'id': 'baseline', 'source_id': 'source',
                 'archive': 'baseline.zip', 'bundle_sha256': 'bundle'}
        state = {}
        with patch.object(racing_reference, '_setup', return_value=setup):
            self.assertTrue(racing_reference.observe_baseline(state, archived))
        self.assertEqual(racing_reference.benchmark_for(state, archived)['focus']['training']['status'],
                         'archived_summary')
        reference, _ = racing_reference.comparison(state, latest, {})
        self.assertEqual(reference['training']['sha256'], 'full')
        self.assertTrue(racing_reference.observe_baseline(state, latest))

    def test_release_holds_missing_or_stale_cpu_review(self):
        f = focus()
        state = {'racing_baselines_initialized': True, 'racing_baselines': {
            'crossover:dry': {'baseline': {'id': 'original', 'bundle_sha256': 'base-sha'}}}}
        draft = {'id': 'next', 'release_files': {'bundle_sha256': 'archive-sha'}}
        self.assertIn('one-change Mac CPU', racing_mac.release_issue(state, draft, f))
        draft['racing_mac'] = {'ok': True, 'draft_id': 'next', 'scope': 'crossover:dry', 'match_id': 'crash',
            'baseline_id': 'original', 'baseline_sha256': 'base-sha', 'bundle_sha256': 'archive-sha', 'evaluator': 'current'}
        with patch.object(racing_mac, '_fingerprint', return_value='current'):
            self.assertIsNone(racing_mac.release_issue(state, draft, f))
            self.assertIsNotNone(racing_mac.release_issue(state, draft, focus('next-result')))
            self.assertIn('scheduled release', racing_mac.wait_reason(state, f, draft))
        state['racing_trial'] = {'status': 'waiting_for_scope', 'scope': 'crossover:dry'}
        self.assertIn('official result', racing_mac.release_issue(state, draft, f))

    def test_trial_waits_for_the_exact_release_and_actual_weather_exposure(self):
        f = focus()
        state = {'racing_trial': {'status': 'waiting_for_scope', 'scope': 'crossover:dry',
                                  'version_id': 'remote-next', 'bundle_sha256': 'sha'}}
        f['training'] = {'status':'verified', 'match_id':f['match_id'], 'seat':f['seat'],
                         'version_id':'remote-next', 'source_hash':'sha', 'sha256':'trace'}
        state['racing_trial']['exposure_spec'] = {'targets':[{'corner':[10,20], 'approach':[5,20]}]}
        f['public_analysis']['weather_by_phase']['race']['peak_wetness'] = 1
        wrong = deepcopy(f)
        wrong['training']['source_hash'] = 'other'
        with patch.object(racing_mac.racing_trial_evidence, 'audit') as audit:
            self.assertFalse(racing_mac.observe_trial(state, wrong))
            audit.assert_not_called()
            audit.return_value = {'witness': None, 'corner_passages': 1, 'changed_target_calls': 0}
            self.assertTrue(racing_mac.observe_trial(state, f))
            self.assertFalse(racing_mac.observe_trial(state, f))
            audit.assert_called_once()
            self.assertEqual(state['racing_trial']['status'], 'waiting_for_scope')
            f['training']['match_id'] = f['public_analysis']['match_id'] = f['match_id'] = 'next'
            audit.return_value = {'witness': {'corner_tick':10}, 'corner_passages':1, 'changed_target_calls':1}
            self.assertTrue(racing_mac.observe_trial(state, f))
            self.assertEqual(state['racing_trial']['status'], 'observed')

    def test_same_passage_needs_corner_and_applied_difference_in_local_weather(self):
        from coach.racing_trial_evidence import Passage
        passage = Passage({'corner':[20,25], 'approach':[10,35]}, 'dry', 5803.)
        def frame(tick, station, wet, applied, candidate=.5, lap=0):
            obs = {'phase':'race','tick':tick,'track_length_m':5803., 'weather':{'track_wetness':wet},
                   'self':{'s':station,'lap':lap,'status':'racing'}}
            passage.inspect(obs, {'brake':0.}, {'brake':candidate}, {'applied_action':{'brake':applied}})
        frame(1, 11, .05, .5)
        frame(2, 40, .04, .5)
        frame(3, 21, .6, .5, lap=1)
        frame(4, 22, .04, 0., lap=1)
        self.assertIsNone(passage.witness)
        frame(5, 23, .04, 0., candidate=0., lap=1)
        self.assertIsNone(passage.witness)
        frame(6, 24, .05, .5, lap=1)
        self.assertEqual(passage.witness['corner_tick'], 3)
        self.assertEqual(passage.witness['action']['tick'], 6)

    def test_completion_priority_survives_a_parkland_observation(self):
        state = {}
        self.assertTrue(racing_reference.observe_priority(state, focus()))
        self.assertTrue(racing_reference.pace_held(state, focus(track='parkland')))
        self.assertFalse(racing_reference.pace_held(state, focus(track='highland', wetness=.6)))

    def test_survival_gate_requires_a_signal_beyond_replay_error(self):
        case = {'kind': 'damage_lead_in', 'supported': True, 'new_incident': False,
                'clearance_signal': 0, 'progress_signal': 1}
        quiet = {**case, 'kind': 'clean_control', 'clearance_signal': 0}
        self.assertEqual(evaluate([case, quiet], True)[1], 'inconclusive')
        case['clearance_signal'] = 1
        self.assertEqual(evaluate([case, quiet], True)[1], 'screen_passed')
        quiet['new_incident'] = True
        self.assertEqual(evaluate([case, quiet], True)[1], 'regression')

    def test_missing_damage_window_holds_an_otherwise_passing_screen(self):
        risk = {'kind': 'corner_risk', 'supported': True, 'new_incident': False,
                'clearance_signal': 1, 'progress_signal': 1}
        windows = [risk, {**risk, 'kind': 'clean_control', 'clearance_signal': 0}]
        self.assertTrue(evaluate(windows, True)[0])
        self.assertEqual(evaluate(windows, True, damage_reported=True)[1], 'inconclusive')
        self.assertEqual(evaluate(windows, False, damage_reported=True)[1], 'inconclusive')
        windows.append({**risk, 'kind': 'damage_lead_in'})
        self.assertTrue(evaluate(windows, True, damage_reported=True)[0])
