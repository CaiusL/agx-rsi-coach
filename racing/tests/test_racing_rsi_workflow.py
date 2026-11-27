import copy
from concurrent.futures import Future
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch
import uuid

from coach import config, continuous, loop, match_retention, racing_dynamics, racing_evaluation as evaluation, training
from coach.strategies import seed
from tests.test_draft_upload import state_for

MID=str(uuid.UUID(int=999))


class ImmediateExecutor:
    def submit(self, function, *args):
        future=Future();future.set_result(function(*args));return future


class RacingRsiTests(unittest.TestCase):
    def test_ers_observations_are_durations_and_energy_instead_of_event_counts(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(training,'STORE',Path(folder)/'training'),\
             patch.object(racing_dynamics,'folder',return_value=Path(folder)/'dynamics'):
            raw,_=training.paths('racing',MID,0);raw.parent.mkdir(parents=True)
            rows=[]
            for t,mode,power in ((0.,3,100.),(.1,1,0.),(.2,1,0.)):
                rows.append({'seat':0,'observation':{'phase':'race','time':t,
                    'self':{'status':'racing','ers_power_kw':power}},
                    'action':{'ers_mode':mode,'throttle':.5,'brake':0.}})
            raw.write_text(''.join(json.dumps(r)+'\n' for r in rows));stat=raw.stat()
            trace={'status':'verified','match_id':MID,'seat':0,'sha256':'verified',
                'file_size':stat.st_size,'file_mtime_ns':stat.st_mtime_ns}
            focus={'match_id':MID,'seat':0,'training':trace,'recording':{'facts':{'ers_modes':{'3':999}}}}
            result=evaluation.control_diagnostics(focus);race=result['phases']['race']
            self.assertEqual(race['commanded_mode_seconds']['3'],.1)
            self.assertEqual(race['positive_deployment_mj_estimate'],.01)
            self.assertEqual(race['observed_seconds'],.2)
            self.assertEqual(evaluation.control_diagnostics(focus),result)
            raw.write_text('changed')
            self.assertEqual(evaluation.control_diagnostics(focus)['status'],'unavailable')
    def test_cpu_baseline_preparation_does_not_wait_for_a_model_worker(self):
        state=state_for('racing');state['B']['last']={'match_id':MID}
        before=copy.deepcopy(state)
        def prepare(view,*_):
            view['racing_rsi']={'preparation_key':'current','source_match_id':MID,'stage':'calibration_unavailable',
                               'control_diagnostics':{'status':'unavailable'}}
            view['B']['strategy']['fuel_load_kg']=999  # A worker cannot change the live setup.
        with patch.object(evaluation,'_baseline_pool',ImmediateExecutor()),\
             patch.object(evaluation,'_baseline_future',None),patch.object(evaluation,'_baseline_request',None),\
             patch.object(evaluation,'preparation_key',return_value='current'),\
             patch.object(evaluation,'prepare',side_effect=prepare),\
             patch.object(continuous,'active',return_value=True):
            self.assertTrue(evaluation.refresh_background(state))
            self.assertEqual(state['racing_rsi']['stage'],'evaluating_baseline')
            self.assertTrue(evaluation.refresh_background(state))
            self.assertEqual(state['racing_rsi']['stage'],'calibration_unavailable')
            self.assertFalse(evaluation.refresh_background(state))
        self.assertEqual(state['A'],before['A']);self.assertEqual(state['B'],before['B'])

    def test_cpu_result_from_an_old_match_cannot_replace_current_diagnostics(self):
        state=state_for('racing');state['B']['last']={'match_id':MID}
        state['racing_rsi']={'source_match_id':MID,'stage':'awaiting_baseline_evaluation'}
        stale=Future();stale.set_result({'preparation_key':'old','source_match_id':'old',
                                      'stage':'ready_for_candidate_comparison'})
        class Queued:
            def submit(self,*args):return Future()
        with patch.object(evaluation,'_baseline_pool',Queued()),patch.object(evaluation,'_baseline_future',stale),\
             patch.object(evaluation,'_baseline_request','old'),\
             patch.object(evaluation,'preparation_key',return_value='current'):
            self.assertTrue(evaluation.refresh_background(state))
        self.assertEqual(state['racing_rsi']['source_match_id'],MID)
        self.assertEqual(state['racing_rsi']['stage'],'evaluating_baseline')

    def test_cpu_preparation_failure_backs_off_then_retries_the_same_identity(self):
        state=state_for('racing');state['B']['last']={'match_id':MID}
        failed=Future();failed.set_exception(OSError('temporary evaluation failure'))
        def prepare(view,*_):
            view['racing_rsi']={'preparation_key':'current','source_match_id':MID,
                               'stage':'ready_for_candidate_comparison','control_diagnostics':{'status':'unavailable'}}
        with patch.object(evaluation,'_baseline_pool',ImmediateExecutor()), \
             patch.object(evaluation,'_baseline_future',failed), \
             patch.object(evaluation,'_baseline_request','current'), \
             patch.object(evaluation,'preparation_key',return_value='current'), \
             patch.object(evaluation,'prepare',side_effect=prepare) as prepare_call:
            self.assertTrue(evaluation.refresh_background(state))
            self.assertEqual(state['racing_rsi']['stage'],'evaluation_unavailable')
            self.assertFalse(evaluation.refresh_background(state))
            prepare_call.assert_not_called()
            state['racing_rsi']['retry_after']='2000-01-01T00:00:00+00:00'
            self.assertTrue(evaluation.refresh_background(state))
            self.assertTrue(evaluation.refresh_background(state))
            self.assertEqual(state['racing_rsi']['stage'],'ready_for_candidate_comparison')
            prepare_call.assert_called_once()

    def test_classified_lap_deficit_sets_a_pace_benchmark(self):
        focus={'match_id':MID,'seat':1,'recording':{'facts':{'classified':True,'final_position':9,
            'completed_laps':3,'winner_completed_laps':4,'qualifying_s':178.,'finish_time_s':540.}},
            'public_analysis':{'status':'verified','match_id':MID,'our_seat':1,'winner_seat':5,
                'field_results':{'5':{'qualifying_s':120.,'finish_time_s':510.}},
                'telemetry_by_seat_and_phase':{'1':{'race':{'mean_active_speed_mps':38.8}},
                                             '5':{'race':{'mean_active_speed_mps':54.5}}}}}
        result=evaluation.race_benchmark(focus)
        self.assertEqual(result['priority'],'race_pace')
        self.assertEqual(result['qualifying_deficit_s'],58.)
        self.assertEqual(result['winner_completed_laps'],4)
        self.assertNotIn('finish_time_gap_s',result)
        focus['public_analysis']['match_id']='different'
        self.assertIsNone(evaluation.race_benchmark(focus))

    def test_baseline_preparation_is_cached_and_calibration_changes_reopen_it(self):
        state=state_for('racing');focus={'match_id':MID};baseline=state['A']
        result={'status':'calibration_unavailable','reasons':['Need another matching match'],
                'calibration':{'contexts':{'dry':{'status':'collecting_calibration'}}}}
        with patch.object(evaluation,'bind_played'),patch.object(loop,'played_for_result',return_value=seed('racing')),\
             patch.object(evaluation,'version',return_value='first') as version,\
             patch.object(evaluation,'assess',return_value=result) as assess,\
             patch.object(evaluation,'evidence',return_value={'calibration_matches':1}):
            self.assertTrue(evaluation.prepare(state,focus,baseline))
            self.assertFalse(evaluation.prepare(state,focus,baseline));self.assertEqual(assess.call_count,1)
            state['racing_rsi'].pop('control_diagnostics')
            self.assertTrue(evaluation.prepare(state,focus,baseline));self.assertEqual(assess.call_count,2)
            version.return_value='new-matching-data'
            self.assertTrue(evaluation.prepare(state,focus,baseline));self.assertEqual(assess.call_count,3)
        state['racing_evaluations']=[{'name':'unstable','assessment_status':'no_local_rollout_gain',
            'selection':{'status':'incumbent_retained','reasons':['Heading error regressed']}}]
        packet=evaluation.prompt(state)
        self.assertIn('Need another matching match',packet);self.assertIn('Heading error regressed',packet)

    def test_transient_evaluation_failure_retries_without_new_match_evidence(self):
        state=state_for('racing');focus={'match_id':MID};baseline=state['A']
        with patch.object(evaluation,'bind_played'), \
             patch.object(loop,'played_for_result',return_value=seed('racing')), \
             patch.object(evaluation,'version',return_value='unchanged-data'), \
             patch.object(evaluation,'evidence',return_value={}), \
             patch.object(evaluation,'assess',return_value=evaluation.unranked(
                 'Rollout subprocess timed out','evaluation_unavailable')) as assess:
            self.assertTrue(evaluation.prepare(state,focus,baseline))
            self.assertIn('retry_after',state['racing_rsi'])
            self.assertFalse(evaluation.prepare(state,focus,baseline))
            self.assertEqual(assess.call_count,1)
            state['racing_rsi']['retry_after']='2000-01-01T00:00:00+00:00'
            assess.return_value=evaluation.unranked('Collect another matching match')
            self.assertTrue(evaluation.prepare(state,focus,baseline))
            self.assertEqual(assess.call_count,2)
            self.assertEqual(state['racing_rsi']['stage'],'calibration_unavailable')
            self.assertFalse(evaluation.prepare(state,focus,baseline))

    def test_prelog_played_binding_cannot_be_replaced_by_an_unplayed_setup(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(config,'ROOT',Path(folder)),\
             patch.object(racing_dynamics,'folder',return_value=Path(folder)/'dynamics'),\
             patch.object(training,'STORE',Path(folder)/'training'):
            trace={'status':'verified','match_id':MID,'seat':0,'sha256':'own-verified-decisions'}
            focus={'match_id':MID,'seat':0,'created_at':'2026-11-17T00:00:00Z','training':trace}
            book=seed('racing')
            self.assertTrue(evaluation.bind_played(focus,book));self.assertFalse(evaluation.bind_played(focus,book))
            self.assertEqual(evaluation.played_book(focus),book)
            with self.assertRaisesRegex(ValueError,'binding changed'):
                evaluation.bind_played(focus,{**book,'fuel_load_kg':9})
            raw,_=training.paths('racing',MID,0)
            with patch.object(racing_dynamics,'capture',return_value={'saved':True}) as capture:
                self.assertEqual(evaluation.capture_export(raw,trace),{'saved':True})
                self.assertEqual(capture.call_args.args[2],book)
                self.assertEqual(capture.call_args.args[1]['created_at'],focus['created_at'])
                self.assertIsNone(evaluation.capture_export(raw,{**trace,'sha256':'different-source'}))

    def test_verified_background_cache_also_captures_without_replacing_export_futures(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(training,'STORE',Path(folder)),\
             patch.object(training,'_executor',ImmediateExecutor()),patch.object(training,'_racing_captures',{}),\
             patch.object(training,'_pending',{}),patch.object(evaluation,'capture_export',side_effect=[None,{'saved':True}]) as capture:
            raw,cache=training.paths('racing',MID,0);raw.parent.mkdir(parents=True);raw.write_text('verified export')
            stat=raw.stat();summary={'status':'verified','schema':training.SCHEMA,'match_id':MID,'seat':0,
                'sha256':'verified','file_size':stat.st_size,'file_mtime_ns':stat.st_mtime_ns}
            cache.write_text(json.dumps(summary));focus={'status':'succeeded','match_id':MID,'seat':0}
            for _ in range(3):self.assertEqual(training.read(None,'racing',focus,background=True),summary)
            self.assertEqual(capture.call_count,2);self.assertFalse(training._pending)

    def test_retention_waits_for_racing_dynamics_to_be_durable(self):
        older=str(uuid.UUID(int=1));newer=str(uuid.UUID(int=2))
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);store=root/'training';(store/'racing').mkdir(parents=True)
            for mid in (older,newer):
                (store/'racing'/f'{mid}-seat0.jsonl').write_text('verified')
                (store/'racing'/f'{mid}-seat0.summary.json').write_text(json.dumps(
                    {'status':'verified','match_id':mid,'seat':0,'sha256':mid}))
            with patch.multiple(match_retention,TRAINING=store,RECORDINGS=root/'recordings',LOGS=root/'logs',HISTORY=root/'history'),\
                 patch.object(training,'STORE',store),patch.object(match_retention,'latest_only',return_value=True),\
                 patch.object(match_retention,'_created',side_effect=lambda g,m:'1' if m==older else '2'),\
                 patch.object(evaluation,'capture_export',return_value=None) as capture:
                self.assertEqual(match_retention.prune('racing')['pending_ml_capture'],1)
                raw=store/'racing'/f'{older}-seat0.jsonl';self.assertTrue(raw.exists())
                capture.return_value={'saved':True}
                match_retention.prune('racing');self.assertFalse(raw.exists())

    def test_legacy_rsi_upload_cannot_skip_rejected_candidate_evaluation(self):
        state=state_for('racing');state['B']['rsi_pending']=True
        before=copy.deepcopy(state['B']);state['_candidate_focus']={'match_id':MID}
        with patch.object(evaluation,'admit',return_value=(False,'FAIL racing_selection: heading regressed')) as admit,\
             patch.object(loop,'save_state'),patch.object(loop,'log'),patch.object(loop,'upload') as upload,\
             patch.object(loop,'ensure_agent') as agent:
            self.assertFalse(loop.ensure_live(SimpleNamespace(),'racing',state,SimpleNamespace(),'B',True))
        admit.assert_called_once();upload.assert_not_called();agent.assert_not_called()
        self.assertEqual(state['B'],before);self.assertFalse(state['racing_rsi_upload']['passed'])

    def test_preupgrade_plan_ready_also_requires_automatic_admission(self):
        state=state_for('racing');state['plan_ready']=True
        self.assertNotIn('rsi_pending',state['B'])
        with patch.object(evaluation,'admit',return_value=(False,'FAIL racing_selection: no gain')) as admit,\
             patch.object(loop,'save_state'),patch.object(loop,'log'),patch.object(loop,'upload') as upload:
            self.assertFalse(loop.ensure_live(SimpleNamespace(),'racing',state,SimpleNamespace(),'B',True))
        admit.assert_called_once();upload.assert_not_called()

    def test_calibration_data_changes_invalidate_cached_racing_plans(self):
        state=state_for('racing');cfg=SimpleNamespace(llm_provider='omlx',omlx_model='test')
        with patch.object(evaluation,'version',return_value='one'):
            before=loop.racing_evidence_key(cfg,state,{})
        with patch.object(evaluation,'version',return_value='two'):
            after=loop.racing_evidence_key(cfg,state,{})
        self.assertNotEqual(before,after)

    def test_publisher_marks_a_new_match_pending_without_running_heavy_evaluation(self):
        state=state_for('racing');state['B']['last']={'match_id':MID}
        state['racing_rsi']={'source_match_id':'old','stage':'ready_for_candidate_comparison'}
        with patch.object(evaluation,'evidence',return_value={'calibration_matches':2}),\
             patch.object(evaluation,'assess') as assess:
            self.assertTrue(evaluation.reconcile(state))
            self.assertFalse(evaluation.reconcile(state))
        assess.assert_not_called()
        self.assertEqual(state['racing_rsi']['stage'],'awaiting_baseline_evaluation')
        self.assertEqual(state['racing_rsi']['coverage']['calibration_matches'],2)

    def test_research_worker_prepares_racing_before_a_metadata_only_review(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(loop,'STATE',Path(folder)):
            root=Path(folder);identifier='a'*32;workspace=root/'research'/identifier
            state=state_for('racing');state['draft']={'strategy':seed('racing'),'code':'wrapper','ready':True}
            state['B']['last']={'match_id':MID,'status':'succeeded'}
            continuous.write(workspace/'input.json',state)
            continuous.write(root/'research/job.json',{'id':identifier,'game':'racing'})
            calls=[]
            cfg=SimpleNamespace(base_url='http://unused',account_key=lambda *_:'test')
            def prepare(state,*_):calls.append('calibrate');state['racing_rsi']={'stage':'collecting_calibration'}
            def review(*_):calls.append('review');return True
            with patch.object(config,'load',return_value=cfg),patch('coach.agx.Agx'),\
                 patch.object(evaluation,'prepare',side_effect=prepare),\
                 patch.object(loop,'review_selected_racing_completion',side_effect=review),\
                 patch.object(loop,'manual_improve') as improve:
                continuous.run_worker(workspace)
            self.assertEqual(calls,['calibrate','review']);improve.assert_not_called()
            output=continuous.read(workspace/'output.json')
            self.assertEqual(output['racing_rsi']['stage'],'collecting_calibration')


if __name__=='__main__':unittest.main()
