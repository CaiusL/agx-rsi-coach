import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from coach import continuous, loop, racing_coverage, racing_cycle, racing_damage_probe, racing_mac, racing_resources, training
from racing.tests.test_racing_mac_workflow import focus


class RacingCycleTests(unittest.TestCase):
    def test_racing_rearms_when_agx_assigns_no_match(self):
        from datetime import datetime, timedelta, timezone
        from coach.config import load
        now = datetime.now(timezone.utc)
        failed = now - timedelta(minutes=10)
        future = {'start_at':(now + timedelta(hours=1)).isoformat()}
        state = {'A':{}, 'B':{'strategy':{'name':'live'}, 'last':{'match_id':'played'}}, 'phase':'play_B',
                 'loss_streak':2, 'session':{'id':'failed-window', 'enabled':True, 'continuous_work':True,
                 'status':'no_candidate', 'round_at':failed.isoformat(), 'source_match':'played'}}

        def refresh(*_):
            state['round_observation'] = {'observed_at':now.isoformat(), 'round_state':'failed',
                                          'match_assigned':False, 'next_round':future}
            return 'Round failed'

        with patch.object(loop, 'save_state'), patch.object(loop, 'watch_manual_game', side_effect=refresh), \
                patch.object(training, 'read', return_value=None), patch('coach.racing_match_data.read', return_value=None):
            message = loop.session_step(load(), 'racing', state, None)
        self.assertIn('re-armed', message)
        self.assertEqual(state['session']['round_at'], future['start_at'])
        self.assertEqual(state['session']['previous_void_session'], 'failed-window')
        self.assertTrue(state['session']['continuous_work'])
        self.assertEqual(state['loss_streak'], 2)

    def test_one_available_damage_replay_allows_local_research(self):
        latest = focus('latest', track='parkland', status='finished')
        control = focus('cross-control', wetness=.8)
        state = {'racing_baselines_initialized':True}
        damage = [{'match_id':'available'}, {'match_id':'waiting'}]
        with patch.object(racing_cycle,'research_focus',return_value=control), \
                patch.object(racing_cycle,'crossover_damage_cases',return_value=damage), \
                patch.object(racing_cycle,'verified_replay',side_effect=lambda mid: control if mid=='available' else None), \
                patch.object(racing_cycle,'uncalibrated',return_value=False):
            self.assertIsNone(racing_mac.wait_reason(state, latest))

    def test_open_highland_trial_allows_verified_parkland_research_but_holds_release(self):
        latest = focus('parkland-race', track='parkland', wetness=.8, status='finished')
        latest['training'] = {'status':'verified', 'match_id':'parkland-race', 'seat':7,
                              'version_id':'published', 'source_hash':'live-zip'}
        state = {'racing_baselines_initialized':True,
                 'session':{'enabled':True, 'continuous_work':True},
                 'racing_trial':{'status':'waiting_for_scope', 'scope':'highland:wet',
                                 'version_id':'published', 'bundle_sha256':'live-zip'}}
        with patch.object(racing_cycle, 'crossover_damage_cases', return_value=[]), \
                patch.object(racing_cycle, 'uncalibrated', return_value=False), \
                patch.object(racing_cycle.racing_reference, 'pace_held', return_value=True):
            self.assertIs(racing_cycle.research_focus(state, latest), latest)
            self.assertIsNone(racing_mac.wait_reason(state, latest))
            self.assertIn('official result', racing_mac.release_issue(state, {'id':'next'}, latest))
            latest['training']['source_hash'] = 'older-zip'
            self.assertIn('released experiment', racing_mac.wait_reason(state, latest))

    def test_damage_probe_advances_and_retests_on_evaluator_change(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(training, 'STORE', root))
        objective = {'baseline_sha256':'v49', 'evaluator':'first', 'cases':[
            {'match_id':'dry', 'weather_at_incident':'dry', 'verdict':'unexplained_damage',
             'last_racing_sample':{'s':2139.068,'speed_mps':31.4827},
             'left_edge_advisory':{'first_warning_tick':110980}},
        ]}
        first = racing_damage_probe.next_probe(objective)
        self.assertEqual(first['speed_percent'], 90)
        continuous.write(racing_damage_probe.result_path(objective,first), {'status':'rejected'})
        second = racing_damage_probe.next_probe(objective)
        self.assertEqual(second['speed_percent'], 85)
        continuous.write(racing_damage_probe.result_path(objective,second), {'status':'rejected'})
        self.assertIsNone(racing_damage_probe.next_probe(objective))
        self.assertEqual(racing_damage_probe.next_probe({**objective,'evaluator':'station-extended'}), first)
        objective['cases'].extend([
            {'match_id':'launch', 'weather_at_incident':'wet', 'verdict':'unexplained_damage',
             'last_racing_sample':{'s':5766.737,'speed_mps':7.86,'phase_tick':72},
             'left_edge_advisory':{'first_warning_tick':111287}},
            {'match_id':'corner', 'weather_at_incident':'wet', 'verdict':'unexplained_damage',
             'last_racing_sample':{'s':2723.827,'speed_mps':10.02,'phase_tick':6475},
             'left_edge_advisory':{'first_warning_tick':118012}},
        ])
        queue = [r for r in racing_damage_probe.probes(objective)
                 if not racing_damage_probe.result_path(objective,r).exists()]
        self.assertEqual([r['kind'] for r in queue], ['launch-gap','launch-gap','wet-corner-edge','wet-corner-edge'])
        self.assertEqual(racing_damage_probe.next_probe(objective),queue[0])

    def test_launch_steering_probe_follows_a_partial_gap_improvement_once(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(training, 'STORE', root))
        case = {'match_id':'launch', 'weather_at_incident':'wet', 'verdict':'unexplained_damage',
                'last_racing_sample':{'s':5766,'speed_mps':7.86,'phase_tick':72},
                'left_edge_advisory':{'first_warning_tick':111287,'warning_n_m':4.0}}
        objective = {'baseline_sha256':'v49','evaluator':'first','cases':[case]}
        trial, other = racing_damage_probe.probes(objective)
        change = {'first_changed_tick':111249,'reached_station':True,'peak_projected_left_m':[5.68,5.02]}
        paired = {'ok':True,'replays':[{'match_id':'launch','variants':{'recorded_traffic':change}}]}
        for probe in (trial, other):
            continuous.write(racing_damage_probe.result_path(objective, probe), {'status':'rejected'})
        self.assertIsNone(racing_damage_probe.next_probe(objective))
        verdict = {'review':{'crossover_damage':paired}}
        path = racing_damage_probe.result_path(objective, trial)
        continuous.write(path, verdict)
        followup = racing_damage_probe.next_probe(objective)
        self.assertEqual(followup, {'match_id':'launch','kind':'launch-steering-lookahead','min_lookahead_m':6})
        continuous.write(racing_damage_probe.result_path(objective, followup), {'status':'rejected'})
        self.assertIsNone(racing_damage_probe.next_probe(objective))

    def test_unresolved_crossover_damage_pins_priority_after_a_parkland_finish(self):
        latest = {**focus('today', track='parkland', wetness=.8, status='finished', laps=4),
                  'training': {'source_hash':'live'}}
        last_damage = {'match_id':'last-damage', 'scope':'crossover:wet',
                       'damage_retirement':True, 'bundle_sha256':'live'}
        state = {'session':{'continuous_work':True},
                 'racing_completion':{'crossover:wet':{'match_id':'last-damage','clean_full_distance':False}},
                 'racing_official_feedback':[dict(last_damage,match_id='older'),last_damage]}
        self.assertEqual([r['match_id'] for r in racing_cycle.crossover_damage_cases(state, latest)],
                         ['last-damage','older'])
        state['racing_completion']['crossover:wet'].update(match_id='three-lap-finish')
        self.assertEqual([r['match_id'] for r in racing_cycle.crossover_damage_cases(state, latest)],
                         ['last-damage','older'])
        state['phase'] = 'play_B'
        state['B'] = {'live_hash':'draft'}
        state['release_attempt'] = {'outcome':'complete','draft_id':'draft','bundle_sha256':'live'}
        state['racing_sim_baseline'] = {'crossover_damage_target':{'baseline_sha256':'live','cases':[last_damage]}}
        state['racing_official_feedback'] = []
        self.assertEqual(racing_cycle.crossover_damage_cases(state,{}), [last_damage])
        parent = {'draft_id':'live','failing':[{'track':'highland','profile':'saturated'}]}
        self.assertIsNone(racing_cycle.distance_target(state, latest, parent, parent['failing']))
        state['racing_completion']['crossover:wet']['clean_full_distance'] = True
        self.assertEqual(racing_cycle.crossover_damage_cases(state, latest), [])
        self.assertEqual(racing_cycle.distance_target(state, latest, parent, parent['failing'])['track'], 'highland')

    def test_distance_target_prioritizes_latest_track_then_rotates_after_two_misses(self):
        latest = focus('latest', track='crossover', wetness=.8)
        cases = [
            {'track':'crossover', 'profile':'saturated', 'completed_laps':3, 'distance_m':20366.1},
            {'track':'parkland', 'profile':'wet', 'completed_laps':4},
        ]
        parent = {'draft_id':'current', 'failing':cases}
        state = {'racing_sim_attempts':[]}
        self.assertEqual(racing_cycle.distance_target(state, latest, parent, cases)['track'], 'crossover')
        parkland_result = focus('latest-parkland', track='parkland')
        self.assertEqual(racing_cycle.distance_target(state, parkland_result, parent, cases,
                                                       damage_checkpoint=True)['track'], 'crossover')
        attempts = state['racing_sim_attempts']
        missed = {'track':'crossover', 'profile':'saturated', 'passed':False}
        attempts.extend({'distance_trial':{**missed, 'parent_id': parent_id}}
                        for parent_id in ('previous', 'current'))
        self.assertEqual(racing_cycle.distance_target(state, latest, parent, cases)['prior_unsuccessful_attempts'], 1)
        attempts.append({'distance_trial':{**missed, 'parent_id':'current'}})
        self.assertEqual(racing_cycle.distance_target(state, latest, parent, cases)['track'], 'parkland')

    def test_distance_objective_and_regression_replay_can_be_on_different_circuits(self):
        simulation = {'distance_target': {'track':'parkland', 'profile':'saturated'}}
        self.assertEqual(racing_cycle.cross_track_distance(simulation, focus(track='highland')),
                         simulation['distance_target'])
        self.assertIsNone(racing_cycle.cross_track_distance(simulation, focus(track='parkland')))

    def test_parkland_incident_gate_needs_exposure_and_a_clean_candidate_exit(self):
        from coach import racing_corner_screen as corner

        event = {'tick':1380, 's_m':1105.97, 'lap':0, 'kind':'off_track'}
        target = {'track':'parkland', 'profile':'saturated', 'first_event':event}
        before = {'reached':True, 'event':event, 'compared_calls':77, 'changed_calls':0}
        after = {'reached':True, 'cleared':True, 'event':None, 'min_road_m':.5}
        with patch.object(corner, '_drive', return_value=before) as drive:
            self.assertEqual(corner.screen('parent', 'candidate', target)['status'], 'corner_no_control_effect')
        drive.assert_called_once_with('parent', 'parkland', 'saturated', event, compare='candidate')

        exposed = {**before, 'changed_calls':12}
        regressions = ({'event':event}, {'cleared':False}, {'reached':False}, {'min_road_m':-.01})
        for changes in regressions:
            with self.subTest(changes=changes), patch.object(corner, '_drive', side_effect=[exposed, {**after, **changes}]):
                self.assertEqual(corner.screen('parent', 'candidate', target)['status'], 'corner_not_improved')
        with patch.object(corner, '_drive', side_effect=[exposed, after]) as drive:
            self.assertTrue(corner.screen('parent', 'candidate', target)['ok'])
        self.assertEqual(drive.call_count, 2)

        with patch.object(corner, '_drive', return_value={**before, 'event':None}) as drive:
            self.assertEqual(corner.screen('parent', 'candidate', target)['status'], 'corner_unreproduced')
        drive.assert_called_once()

    def test_drying_case_feeds_incident_wetness_and_reports_an_unchanged_outcome(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        event = {'tick':1375, 's_m':1106.24, 'kind':'off_track'}
        case = {'track':'parkland', 'profile':'drying', 'clock_s':663.4,
                'completed_laps':4, 'clean':False, 'end':'finished', 'elapsed_s':404.38,
                'min_road_m':-13.68, 'distance_m':23183.51, 'pit_stops':0}
        parent = {'draft_id':'parent', 'failing':[case]}
        state = {}
        target = racing_cycle.distance_target(state, focus(track='parkland'), parent,
                                              [{**case, 'first_event':event}])
        self.assertAlmostEqual(target['estimated_wetness_at_first_event'], .9568)
        continuous.write(folder/'report.json', {'cases':[{**case, 'events':[event]}]})
        review = {'status':'coverage_failed', 'coverage':{'ok':False, 'cases':18, 'folder':str(folder),
                   'failures':[{'track':'parkland', 'weather':'drying'}]}}
        racing_cycle.record_test(state, review, 'move the steering target inward', target)
        trial = state['racing_sim_attempts'][0]['distance_trial']
        self.assertTrue(trial['outcome_unchanged'])
        self.assertFalse(trial['passed'])
        self.assertIn('Parkland drying matched the parent outcome', review['reason'])

    def test_timeout_progress_preserves_clean_finish_pace_and_other_failures(self):
        saturation = ('crossover', 'saturated')
        wet = ('crossover', 'wet')
        before = {
            saturation: {'end':'time_limit', 'elapsed_s':663.4, 'clean':True,
                         'distance_m':20366.1, 'completed_laps':3},
            wet: {'end':'finished', 'elapsed_s':621.2, 'clean':True,
                  'distance_m':23213, 'completed_laps':4},
        }
        after = {**before, saturation:{**before[saturation], 'distance_m':20774.7}}
        self.assertAlmostEqual(racing_cycle._timeout_gain(before, after, {saturation}), 408.6)
        after[wet] = {**after[wet], 'elapsed_s':622}
        self.assertEqual(racing_cycle._timeout_gain(before, after, {saturation}), 0)

    def test_generation_uses_live_package_then_only_a_strictly_improving_verified_child(self):
        import hashlib
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(training,'STORE',root))
        anchor={'id':'live','series_version':49,'bundle_sha256':'live-sha','archive':'archive.zip'}
        diagnostic={'match_id':'incident','baseline_sha256':'benchmark','trace_sha256':'trace','evaluator':'sim'}
        self.enterContext(patch('coach.racing_reference._setup',return_value=anchor))
        failed=[{'track':'crossover','weather':'wet'},{'track':'parkland','weather':'damp'}]
        matrix={'cases':18,'failures':failed,'evaluator':'matrix'}
        self.enterContext(patch.object(racing_coverage,'screen',return_value=matrix))
        state={'B':{'live_hash':'live'},'phase':'play_B'}
        revision={'strategy':{'name':'one change'},'code':'source'}
        blob=b'screened candidate';sha=hashlib.sha256(blob).hexdigest()
        self.enterContext(patch('coach.bundle.build',return_value=blob))
        folder=root/'racing-repairs/incident'/sha
        coverage={**matrix,'bundle_sha256':sha,'failures':failed[:1]}
        report={**diagnostic,'draft_id':loop.draft_id(revision),'bundle_sha256':sha,
                'change_parent_sha256':'live-sha','full_incident':{'ok':True},'coverage':coverage}
        continuous.write(folder/'review.json',report)
        continuous.write(folder/'revision.json',revision)
        (folder/'candidate.zip').write_bytes(blob)
        def parent(**options):
            return racing_cycle.development_parent(state,{'match_id':'incident'},{},{'id':'old'},diagnostic,**options)
        child,info=parent()
        self.assertEqual((child['id'],info['passed']),(report['draft_id'],17))
        self.assertEqual(parent(damage_ids=['damage'])[0]['id'],'live')
        report['crossover_damage'] = {'ok':True,'match_ids':['damage'],
                                      'baseline_sha256':'live-sha','bundle_sha256':sha}
        continuous.write(folder/'review.json',report)
        self.assertEqual(parent(damage_ids=['damage'])[0]['id'],report['draft_id'])
        self.assertEqual(parent(damage_ids=['damage','unverified'])[0]['id'],'live')
        (folder/'candidate.zip').write_bytes(b'other package')
        self.assertEqual(parent()[0]['id'],'live')
        (folder/'candidate.zip').write_bytes(blob)
        report['coverage']['failures']=[{'track':'highland','weather':'dry'}]
        continuous.write(folder/'review.json',report)
        self.assertEqual(parent()[0]['id'],'live')

    def test_failed_factual_calibration_routes_to_linked_contact_until_inputs_change(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(loop,'STATE',root))
        self.enterContext(patch.object(training,'STORE',root/'training'))
        evaluator=self.enterContext(patch.object(racing_mac,'_fingerprint',return_value='sim'))
        crash=focus('19f808b0-0226-4d97-a51d-7597566d6b74')
        crash['training']={'sha256':'trace'}
        crash['public_analysis']['our_result']['retirements']=[{'phase':'race','reason':'damage','tick':120}]
        contact=focus('423748ae-e42b-47dd-af3e-4e6c3c8966a0')
        contact['created_at']='2026-11-19T00:39:00+00:00'
        contact['public_analysis']['our_result']['retirements']=crash['public_analysis']['our_result']['retirements']
        contact['public_analysis']['our_incidents']=[{'phase':'race','tick':118,'payload':{'reason':'contact'}}]
        latest=focus('today',track='highland',wetness=.6,status='finished',laps=4)
        state={'session':{'continuous_work':True},'racing_baselines':{'crossover:dry':{'baseline':{'bundle_sha256':'base'}}},
               'racing_completion':{'crossover:dry':{'match_id':crash['match_id'],'created_at':crash['created_at'],
                                                    'clean_full_distance':False}}}
        for f in (crash,contact):continuous.write(root/'logs/racing'/f"{f['match_id']}.json",{'result':f})
        review={'match_id':crash['match_id'],'scope':'crossover:dry','status':'baseline_measured','evaluator':'sim',
                'baseline_sha256':'base','trace_sha256':'trace','full_incident':{'observed_reproduced':False,'calibration':[{}]}}
        self.assertEqual(racing_cycle.priority_match(state,latest),crash['match_id'])
        racing_cycle.record_calibration(review,crash)
        self.assertEqual(racing_cycle.priority_match(state,latest),contact['match_id'])
        self.assertEqual(racing_cycle.priority_match(state,crash),contact['match_id'])
        evaluator.return_value='new sim'
        self.assertEqual(racing_cycle.priority_match(state,latest),crash['match_id'])

    def test_incident_target_uses_matching_trace_and_latest_result_keeps_its_identity(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(loop,'STATE',root))
        self.enterContext(patch.object(training,'STORE',root/'training'))
        latest = focus('today',track='highland',wetness=.8,status='finished',laps=4)
        incident = focus('aee8609f-202d-40c0-9dba-9eed56d7d1b9')
        mid = incident['match_id']
        state = {'session':{'continuous_work':True},'racing_completion':{'crossover:dry':
                 {'match_id':mid,'clean_full_distance':False}},'racing_baselines':{'crossover:dry':{'baseline':{'id':'base'}}}}
        raw,summary = training.paths('racing',mid,7)
        raw.parent.mkdir(parents=True)
        raw.write_text('test')
        continuous.write(summary,{'status':'verified','match_id':mid,'seat':7,'file_size':4,
                                  'file_mtime_ns':raw.stat().st_mtime_ns})
        continuous.write(root/'recordings/racing'/mid/'seat7.summary.json',incident['public_analysis'])
        continuous.write(root/'logs/racing'/f'{mid}.json',{'result':incident})
        for track, wetness in [('parkland',0),('highland',.8),('crossover',.8)]:
            with self.subTest(track=track):
                clean=focus('today',track=track,wetness=wetness,status='finished',laps=4)
                self.assertEqual(racing_cycle.research_focus(state,clean)['match_id'],mid)
                self.assertEqual(clean['match_id'],'today')
        current_failure = focus('new-failure',track='highland',wetness=.8)
        self.assertIs(racing_cycle.research_focus(state,current_failure),current_failure)
        same_scope = focus('new-clean',track='crossover',status='finished',laps=4)
        self.assertIs(racing_cycle.research_focus(state,same_scope),same_scope)
        raw.write_text('corrupt')
        self.assertIs(racing_cycle.research_focus(state,latest),latest)

    def test_official_finish_is_feedback_but_needs_same_build_and_witness_for_credit(self):
        official = focus('official',status='finished',laps=4)
        official['public_analysis']['our_result']['final_position']=1
        official['training']={'match_id':'official','seat':7,'status':'verified','version_id':'v','source_hash':'sha'}
        state={'racing_trial':{'version_id':'v','bundle_sha256':'other','exposure':{'match_id':'official','witness':{'corner_tick':12}}}}
        self.assertTrue(racing_cycle.official_result(state,official))
        self.assertFalse(racing_cycle.official_result(state,official))
        self.assertFalse(state['racing_official_feedback'][0]['trial_exercised'])
        state['racing_trial']['bundle_sha256']='sha'
        self.assertTrue(racing_cycle.official_result(state,official))
        self.assertEqual(len(state['racing_official_feedback']),1)
        prompt=racing_cycle.prompt(state,official)
        self.assertIn('"position":1',prompt)
        self.assertIn('"trial_exercised":true',prompt)

    def test_unrelated_target_cannot_release_against_a_stale_clean_control(self):
        latest=focus('latest',track='parkland',status='finished')
        latest['training']={'sha256':'trace'}
        draft={'id':'candidate','racing_mac':{'ok':True,'bundle_sha256':'sha','other_track_replay':{
            'match_id':'latest','trace_sha256':'old','ok':True}},'release_files':{'bundle_sha256':'sha'}}
        with patch.object(racing_cycle,'research_focus',return_value=focus('older')):
            self.assertIn('control replay',racing_mac.release_issue({},draft,latest))
        draft['racing_mac']['other_track_replay']['trace_sha256']='trace'
        self.assertTrue(racing_cycle.preserves_latest(draft,latest))
        draft['release_files']['bundle_sha256']='replacement'
        self.assertFalse(racing_cycle.preserves_latest(draft,latest))

    def test_multicircuit_repair_requires_clean_checkpoint_on_the_latest_track(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(training, 'STORE', root))
        self.enterContext(patch.object(racing_coverage, 'fingerprint', return_value='sim'))
        latest = focus('latest', track='parkland', status='finished')
        latest['training'] = {'sha256':'trace'}
        checkpoint = 'a' * 64
        report_path = root/'racing-coverage'/'sim'/checkpoint/'report.json'
        cases = [{'track':'parkland','profile':profile,'completed_laps':4,'clean':True,
                  'end':'finished','dry_compound_rule_met':True} for profile in racing_coverage.PROFILES]
        report = {'bundle_sha256':checkpoint,'evaluator':'sim','cases':cases}
        draft = {'release_files':{'bundle_sha256':'candidate'}, 'racing_mac':{'ok':True,'bundle_sha256':'candidate',
                 'coverage':{'ok':True}, 'other_track_replay':{'ok':True,'match_id':'latest','trace_sha256':'trace',
                                                               'checkpoint_sha256':checkpoint}}}
        self.assertFalse(racing_cycle.preserves_latest(draft, latest))
        continuous.write(report_path, report)
        self.assertTrue(racing_cycle.preserves_latest(draft, latest))
        draft['racing_mac']['coverage']['ok'] = False
        self.assertFalse(racing_cycle.preserves_latest(draft, latest))
        draft['racing_mac']['coverage']['ok'] = True
        cases[-1]['dry_compound_rule_met'] = False
        continuous.write(report_path, report)
        self.assertFalse(racing_cycle.preserves_latest(draft, latest))
        cases[-1]['dry_compound_rule_met'] = True
        cases[-1]['clean'] = False
        continuous.write(report_path, report)
        self.assertFalse(racing_cycle.preserves_latest(draft, latest))

    def test_weather_sweep_caches_each_cell_and_holds_a_single_failed_finish(self):
        tmp=Path(self.enterContext(tempfile.TemporaryDirectory()))
        package=tmp/'bundle';package.write_bytes(b'fixture')
        def result(args,**kw):
            track,profile=args[-2:]
            self.assertEqual(kw['env']['VECLIB_MAXIMUM_THREADS'],'1')
            row={'track':track,'profile':profile,'end':'finished','completed_laps':4,'clean':True,
                 'dry_compound_rule_met':True,'events':[],'lap_crossings_s':[185,370,560,744]}
            return type('Result',(),{'stdout':json.dumps(row)})
        with patch.object(racing_coverage,'fingerprint',return_value='sim'),patch.object(training,'STORE',tmp),\
             patch.object(racing_resources,'wait_for_capacity'),patch.object(racing_coverage.subprocess,'run',side_effect=result) as sim:
            self.assertTrue(racing_coverage.screen(package,package)['ok'])
            self.assertEqual(sim.call_count,18)
            data=racing_coverage.measure(package)
            cell=Path(data['folder'])/'highland-wetting.json'
            r=json.loads(cell.read_text());r.update(end='time_limit',completed_laps=3)
            continuous.write(cell,r)
            cell=Path(data['folder'])/'crossover-wetting.json'
            r=json.loads(cell.read_text());r.update(wet_race=False,compounds=['soft'],dry_compound_rule_met=False)
            continuous.write(cell,r)
            benchmark={'track':'highland','profiles':['wet'],'finish_s':610}
            verdict=racing_coverage.screen(package,package,winner_flag=benchmark)
            self.assertEqual(sim.call_count,18)
            self.assertFalse(verdict['ok'])
            self.assertEqual([(row['track'], row['reasons']) for row in verdict['failures']], [
                ('crossover', ['dry compound requirement']), ('highland', ['four laps incomplete']),
            ])
            cases=verdict['winner_flag']['synthetic_cases']
            self.assertEqual([row['profile'] for row in cases],['wet'])
            self.assertEqual(cases[0]['candidate']['status'],'before_flag')

    def test_pressure_waits_then_resumes(self):
        with patch.object(racing_resources,'busy',side_effect=['macOS memory pressure','CPU load',None]),\
             patch.object(racing_resources.time,'sleep') as wait:
            racing_resources.wait_for_capacity()
            self.assertEqual(wait.call_count,2)

    def test_new_damage_on_exact_build_reopens_research_without_claiming_exposure(self):
        f=focus('new-damage',track='highland',wetness=.8)
        f['training']={'status':'verified','source_hash':'sha','version_id':'v','seat':7,'match_id':'new-damage'}
        trial={'scope':'crossover:dry','version_id':'v','bundle_sha256':'sha','status':'waiting_for_scope'}
        state={'racing_baselines_initialized':True,'racing_trial':trial}
        self.assertIsNone(racing_mac.wait_reason(state,f))
        self.assertEqual(trial['status'],'waiting_for_scope')
        f['training']['source_hash']='another-car'
        self.assertIsNotNone(racing_mac.wait_reason(state,f))

    def test_lap_four_trial_keeps_exact_build_until_the_first_wet_highland_result(self):
        draft={'id':'opening','racing_mac':{'ok':True,'scope':'highland:wet',
            'objective':'lap_four_before_flag','bundle_sha256':'opening-zip'}}
        state={'racing_baselines_initialized':True,'release_attempt':{'draft_id':'opening',
            'bundle_sha256':'opening-zip','activation_response':{'version_id':'published'}}}
        racing_mac.record_trial(state,draft)
        f=focus('played',track='highland',wetness=.8,status='finished')
        f['training']={'status':'verified','match_id':'played','seat':7,'sha256':'trace',
                       'source_hash':'opening-zip','version_id':'published'}
        self.assertFalse(racing_mac.observe_trial(state,f))
        f['public_analysis']['our_result'].update(wet_race=True,control_line_crossing_s=621.29,final_position=7)
        f['public_analysis'].update(winner_seat=0,field_results={'0':{'final_position':1,
            'finish_event_position':1,'completed_laps':4,'control_line_crossing_s':609.97}})
        f['training']['version_id']='other-version'
        self.assertIsNotNone(racing_mac.wait_reason(state,f))
        self.assertFalse(racing_mac.observe_trial(state,f))
        f['training']['version_id']='published'
        self.assertTrue(racing_mac.observe_trial(state,f))
        trial=state['racing_trial']
        self.assertEqual(trial['status'],'observed')
        self.assertEqual(trial['winner_flag']['official']['gap_s'],11.32)
        self.assertFalse(racing_mac.observe_trial(state,f))
