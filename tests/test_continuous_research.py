import copy
from datetime import datetime,timedelta,timezone
import fcntl
import io
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from coach import continuous,loop,sessions,improvement_queue,ui,hybrid_ml
from coach import fps_plan, fps_plan_workflow, release
from coach.strategies import render
from tests.test_draft_upload import state_for


class ContinuousResearchTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(loop,'STATE',self.root))
        self.enterContext(patch.object(release,'STORE',self.root/'releases'))
        self.enterContext(patch.object(continuous,'_child',None))
        try:
            self.reference=fps_plan.reference()
        except FileNotFoundError:
            # CI has no retained AGX artifact. Keep the seal, member hashes,
            # validator and release writer real while substituting its reference.
            book={**state_for('fps')['A']['strategy'],'default_site':'A','expect_site':'A','buy_style':'full_rifle'}
            members={'agent.py':b'def act(observation): return {}\n','strategy.py':render(book).encode()}
            buffer=io.BytesIO()
            with ZipFile(buffer,'w') as archive:
                for name,data in members.items():archive.writestr(name,data)
            blob=buffer.getvalue()
            identity=fps_plan._identity(blob,members,book,{'bundle_sha256':fps_plan._sha(blob)},
                                        fps_plan.ADMITTED_SCHEMA)
            self.reference=fps_plan.Reference(blob,members,book,identity)
            self.enterContext(patch.object(fps_plan,'reference',return_value=self.reference))
        self.now=datetime.now(timezone.utc)
        for game in ('fps','racing'):
            state=state_for(game)
            state['session']=sessions.new({'start_at':(self.now+timedelta(hours=1)).isoformat()},self.now)
            state['session']['continuous_work']=True
            state['B']['last']={'match_id':'source','status':'succeeded'}
            state['draft']=self.draft(game,'selected',lever='expect_site')
            loop.save_state(game,state)

    def test_background_scheduler_honors_evidence_bound_deferrals_and_wakes_on_changes(self):
        cfg=SimpleNamespace(llm_provider='omlx',omlx_model='test')
        for game in ('fps','racing'):
            state=loop.load_state(game)
            state['fps_planning' if game=='fps' else 'racing_planning']={
                'decision':'no_change' if game=='fps' else 'need_evidence',
                'reason':'Await the selected experiment result.',
                'context':fps_plan_workflow.planning_context(cfg,state) if game=='fps' else 'stable',
                'planner':['omlx','test']}
            loop.save_state(game,state)
        with patch.object(loop,'racing_evidence_key',return_value='stable') as race_key,\
             patch.object(loop,'racing_completion_review_needed',return_value=False) as review:
            for game in ('fps','racing'):self.assertTrue(continuous.cached_deferral(cfg,game,loop.load_state(game)))
            with patch.object(continuous.subprocess,'Popen') as spawn:
                continuous.start_next(cfg,self.root)
            spawn.assert_not_called()
            state=loop.load_state('fps')
            state['B']['last']['training']={'status':'verified','sha256':'new-export'}
            loop.save_state('fps',state)
            race_key.return_value='new-data-or-prompt'
            for game in ('fps','racing'):self.assertFalse(continuous.cached_deferral(cfg,game,loop.load_state(game)))
            race_key.return_value='stable';review.return_value=True
            self.assertFalse(continuous.cached_deferral(cfg,'racing',loop.load_state('racing')))
            state['fps_planning']['context']=fps_plan_workflow.planning_context(cfg,state)
            self.assertTrue(continuous.cached_deferral(cfg,'fps',state))
            cfg.omlx_model='different'
            self.assertFalse(continuous.cached_deferral(cfg,'fps',state))

    def test_winner_control_reference_can_reopen_old_exhausted_pace_search(self):
        from coach import racing_ghost_tasks

        cfg=SimpleNamespace(llm_provider='omlx',omlx_model='test')
        state=loop.load_state('racing')
        focus={'match_id':'source', 'status':'succeeded', 'training':{'source_hash':'parent'}}
        progress={'status':'exhausted', 'source_match_id':'source', 'parent_sha256':'parent',
                  'winner_match_id':'winner'}
        state['racing_sim_baseline']={'match_id':'source', 'ghost_work':progress}
        with patch('coach.racing_mac.focus_for', return_value=focus), \
             patch('coach.racing_cycle.research_focus', return_value=focus), \
             patch.object(racing_ghost_tasks, 'reference', return_value={'winner_match_id':'winner'}), \
             patch('coach.improvement_plan.holding', return_value=None):
            self.assertFalse(continuous.cached_deferral(cfg,'racing',state))
            progress['control_reference_version']=racing_ghost_tasks.CONTROL_REFERENCE_VERSION
            self.assertTrue(continuous.cached_deferral(cfg,'racing',state))

    def draft(self,game,name,*,lever='default_site'):
        if game=='fps':
            reference=self.reference
            book=fps_plan.apply_proposal(reference.book,{lever:'B','name':name})
            code=reference.members['agent.py'].decode()
            archive=fps_plan.build(book,source=code)
            identity=fps_plan.verify(archive,book=book)
            value={'strategy':book,'code':code,'ready':True,'author':'omlx',
                   'validation_stage':fps_plan_workflow.STAGE,'fps_plan':{**identity,'lever':lever}}
            value['id']=loop.draft_id(value)
            value['release_files']=release.prepare(game,{},value,archive=archive)
            return value
        value={'strategy':{**state_for(game)['A']['strategy'],'name':name},
               'code':f'def act(o): return {{"test": {name!r}}}\n','ready':True}
        value['id']=loop.draft_id(value)
        return value

    def finish(self,game='fps',candidate=None,status='completed',identifier='a'*32):
        state=loop.load_state(game);folder=self.root/'research'/identifier
        request={'id':identifier,'game':game,'status':'running','session_id':state['session']['id'],
                 'source_match_id':'source','working_id':continuous.working(state)['id'],
                 'result_context':continuous.result_context(state,game)}
        output=copy.deepcopy(state)
        if candidate:output['draft']=candidate
        output['A']['live_hash']='must-not-publish'
        output['session']['enabled']=False
        output['repair_diagnosis']={'text':'retained evidence'}
        continuous.write(folder/'input.json',state)
        continuous.write(folder/'output.json',output)
        continuous.write(folder/'result.json',{'status':status,'seconds':17,'error':'provider unavailable'})
        continuous.write(self.root/'research/job.json',request)
        return folder

    def test_cutoff_freezes_once_but_does_not_make_research_ineligible(self):
        state=loop.load_state('fps');state['session']['model_stop_at']=(self.now-timedelta(seconds=1)).isoformat()
        self.assertTrue(continuous.freeze(state,self.now));selected=copy.deepcopy(state['session']['release_snapshot'])
        state['draft']['strategy']['name']='changed outside selection'
        self.assertFalse(continuous.freeze(state,self.now));self.assertEqual(selected,state['session']['release_snapshot'])
        state['session'].update(status='uploaded',upload_started=self.now.isoformat())
        self.assertTrue(continuous.eligible(state,self.now))

    def test_late_gain_carries_forward_without_overwriting_publication(self):
        state=loop.load_state('fps');state['session']['model_stop_at']=(self.now-timedelta(seconds=1)).isoformat()
        continuous.freeze(state,self.now);loop.save_state('fps',state)
        candidate=self.draft('fps','late-gain');self.finish(candidate=candidate)
        continuous.collect(self.root);after=loop.load_state('fps')
        self.assertEqual(after['draft'],state['draft']);self.assertEqual(after['A'],state['A'])
        self.assertEqual(after['next_draft']['id'],candidate['id']);self.assertTrue(after['session']['enabled'])
        self.assertEqual(after['session']['accepted'],1)
        continuous.collect(self.root);self.assertEqual(loop.load_state('fps')['session']['accepted'],1)
        continuous.promote(after);self.assertEqual(after['draft']['id'],candidate['id'])

    def test_played_runtime_trial_counts_as_local_progress_without_selecting_it(self):
        state = loop.load_state('fps')
        state['session'].update(no_progress=3, status='stalled')
        loop.save_state('fps', state)
        folder = self.finish()
        output = continuous.read(folder/'output.json')
        output['fps_planning'] = {'decision': 'research_retained', 'hosted_context': {
            'research_only': True, 'local_trial': {'bundle_sha256': 'a'*64}}}
        continuous.write(folder/'output.json', output)
        continuous.collect(self.root)
        after = loop.load_state('fps')
        self.assertEqual(after['draft'], state['draft'])
        self.assertEqual(after['session']['accepted'], 0)
        self.assertEqual(after['session']['no_progress'], 0)
        self.assertEqual(after['session']['status'], 'research_retained')
        self.assertEqual(after['research']['candidate_scope'], 'local_review')

    def test_held_racing_draft_can_be_replaced_by_result_ready_before_upload(self):
        from coach import racing_retained
        state=loop.load_state('racing')
        clock=datetime.now(timezone.utc)
        upload=clock-timedelta(seconds=5)
        cutoff=upload-timedelta(minutes=1)
        state['session'].update(model_stop_at=cutoff.isoformat(),upload_at=upload.isoformat(),
                                round_at=(upload+timedelta(minutes=12)).isoformat())
        state['draft']['source_match_id']='older-match'
        state['racing_retained_review']={'key':racing_retained.inputs(state)[0],'status':'no_effect'}
        self.assertFalse(continuous.freeze(state,cutoff,game='racing'))
        loop.save_state('racing',state)
        candidate={**self.draft('racing','replacement'),'source_match_id':'source'}
        result=self.finish(game='racing',candidate=candidate)/'result.json'
        ready_at=(upload-timedelta(seconds=20)).timestamp()
        os.utime(result,(ready_at,ready_at))

        continuous.collect(self.root)  # First publisher poll after upload_at.
        updated=loop.load_state('racing')
        self.assertEqual(updated['draft']['id'],candidate['id'])
        self.assertNotIn('next_draft',updated)
        self.assertTrue(continuous.freeze(updated,clock,game='racing'))
        self.assertEqual(updated['session']['release_snapshot']['id'],candidate['id'])

    def test_worker_result_started_before_a_win_cannot_replace_the_selected_draft(self):
        state = loop.load_state('fps')
        candidate = self.draft('fps', 'stale tactical change')
        self.finish(candidate=candidate)
        state['B']['last'] = {'match_id': 'new-win', 'status': 'succeeded',
                              'team': 1, 'round_wins': [3, 13]}
        loop.save_state('fps', state)

        continuous.collect(self.root)
        after = loop.load_state('fps')
        self.assertEqual(after['draft'], state['draft'])
        self.assertNotIn('next_draft', after)
        self.assertEqual(after['session']['accepted'], 0)
        self.assertEqual(after['research']['status'], 'queued')

    def test_before_snapshot_gain_is_current_round_contender(self):
        candidate=self.draft('fps','early-gain');self.finish(candidate=candidate)
        continuous.collect(self.root);after=loop.load_state('fps')
        self.assertEqual(after['draft']['id'],candidate['id']);self.assertNotIn('next_draft',after)

    def test_racing_worker_replans_after_every_candidate_failed_and_keeps_feedback(self):
        folder=self.finish(game='racing')
        output=continuous.read(folder/'output.json')
        output['improvement_plan']={'status':'waiting_result','jobs':[{'id':'1','status':'blocked'}]}
        output['racing_sim_attempts']=[{'match_id':'source','reason':'wall contact'}]
        continuous.write(folder/'output.json',output)
        continuous.collect(self.root)
        state=loop.load_state('racing')
        self.assertEqual(state['racing_sim_attempts'],output['racing_sim_attempts'])
        self.assertEqual(state['improvement_plan_generation'],1)
        self.assertNotIn('improvement_plan',state)
        self.assertEqual(state['improvement_plan_history'][-1]['jobs'][0]['status'],'blocked')
        self.assertEqual(state['session']['accepted'],0)
        self.assertEqual(state['research']['status'],'queued')

    def test_racing_baseline_evaluation_survives_metadata_only_worker_results(self):
        folder=self.finish(game='racing');output=continuous.read(folder/'output.json')
        output['racing_rsi']={'stage':'calibration_unavailable','source_match_id':'source',
            'coverage':{'calibration_matches':1}}
        continuous.write(folder/'output.json',output)
        before=loop.load_state('racing')['draft']['id']
        continuous.collect(self.root);after=loop.load_state('racing')
        self.assertEqual(after['racing_rsi']['coverage']['calibration_matches'],1)
        self.assertEqual(after['draft']['id'],before)
        self.assertEqual(after['session']['accepted'],0)

    def test_third_rejection_preserves_plan_and_a_new_manual_replan_wins_a_race(self):
        state=loop.load_state('fps');state['session']['no_progress']=2
        loop.save_state('fps',state);folder=self.finish()
        output=continuous.read(folder/'output.json')
        output['improvement_plan']={'basis':'kept','jobs':[{'status':'repair'}]}
        output['fps_planning']={'decision':'implement','hypothesis':'kept'}
        continuous.write(folder/'output.json',output)
        continuous.collect(self.root);after=loop.load_state('fps')
        self.assertEqual(after['session']['no_progress'],3)
        self.assertEqual(after['improvement_plan']['basis'],'kept')
        self.assertEqual(after['fps_planning']['hypothesis'],'kept')
        after['research'].pop('last_applied_job',None);loop.save_state('fps',after)
        self.finish()
        after['improvement_plan_generation']=1
        after.pop('improvement_plan');after.pop('fps_planning');loop.save_state('fps',after)
        continuous.collect(self.root);after=loop.load_state('fps')
        self.assertNotIn('improvement_plan',after)
        self.assertNotIn('fps_planning',after)
        self.assertEqual(after['improvement_plan_generation'],1)

    def test_name_only_candidate_does_not_count_as_progress(self):
        state=loop.load_state('fps');candidate=self.draft('fps','renamed',lever='expect_site')
        self.finish(candidate=candidate);continuous.collect(self.root);after=loop.load_state('fps')
        self.assertEqual(after['draft']['id'],state['draft']['id']);self.assertEqual(after['session']['accepted'],0)
        self.assertEqual(after['manual_result']['status'],'duplicate_skipped')

    def test_next_round_generation_anchors_to_played_strategy(self):
        state=loop.load_state('racing');played=copy.deepcopy(state['B'])
        state['next_draft']=self.draft('racing','future-unplayed');continuous.promote(state)
        baseline=loop.session_baseline(state,played=True)
        self.assertEqual(baseline['strategy'],played['strategy']);self.assertEqual(baseline['code'],played['code'])
        self.assertNotEqual(baseline['strategy']['name'],state['draft']['strategy']['name'])

    def test_new_match_does_not_discard_a_passing_descendant(self):
        candidate=self.draft('fps','spans-round');self.finish(candidate=candidate)
        state=loop.load_state('fps');state['session']['id']='next-session';state['B']['last']['match_id']='new-source'
        loop.save_state('fps',state);continuous.collect(self.root);after=loop.load_state('fps')
        self.assertEqual(after['draft']['id'],candidate['id']);self.assertTrue(after['draft']['revalidation_required'])
        self.assertNotIn('repair_diagnosis',after)

    def test_same_match_evidence_change_cannot_overwrite_current_plan_or_penalize_it(self):
        for game in ('fps','racing'):
            with self.subTest(game=game):
                self.finish(game=game)
                state=loop.load_state(game)
                state['B']['last']['training']={'status':'verified','sha256':'new-export'}
                state['improvement_plan']={'basis':'new-evidence','jobs':[]}
                state['manual_result']={'status':'current-evidence-review'}
                loop.save_state(game,state)
                continuous.collect(self.root);after=loop.load_state(game)
                self.assertEqual(after['improvement_plan']['basis'],'new-evidence')
                self.assertEqual(after['manual_result']['status'],'current-evidence-review')
                self.assertNotIn('repair_diagnosis',after)
                self.assertEqual(after['session']['no_progress'],0)
                self.assertTrue(continuous.job(self.root)['changed_context'])

    def test_same_match_public_evidence_or_evaluator_change_marks_descendant_for_revalidation(self):
        starting_state=loop.load_state('fps')
        for change in ('public_evidence','evaluator','played_source','prompt_version','ml_adviser_version'):
            with self.subTest(change=change):
                loop.save_state('fps',copy.deepcopy(starting_state))
                candidate=self.draft('fps',change);self.finish(candidate=candidate)
                state=loop.load_state('fps')
                if change=='public_evidence':
                    state['B']['last']['public_analysis']={'status':'verified','schema':2,'facts':{'kills':4}}
                elif change=='played_source':state['B']['code']+='\n# newly attributed played source\n'
                elif change in ('prompt_version','ml_adviser_version'):state['session'][change]='new-planning-evidence'
                loop.save_state('fps',state)
                if change=='evaluator':
                    with patch.object(loop.fps_evaluation,'evaluator_fingerprint',return_value='new-evaluator'):
                        continuous.collect(self.root)
                else:continuous.collect(self.root)
                after=loop.load_state('fps')
                self.assertEqual(after['draft']['id'],candidate['id'])
                self.assertTrue(after['draft']['revalidation_required'])
                self.assertEqual(after['draft']['research_source_match'],'source')
                self.assertNotIn('repair_diagnosis',after)

    def test_preupgrade_worker_without_saved_context_requires_revalidation(self):
        candidate=self.draft('fps','preupgrade');self.finish(candidate=candidate)
        request=continuous.job(self.root);request.pop('result_context')
        continuous.write(self.root/'research/job.json',request)
        continuous.collect(self.root);after=loop.load_state('fps')
        self.assertEqual(after['draft']['id'],candidate['id'])
        self.assertTrue(after['draft']['revalidation_required'])

    def test_old_model_worker_cannot_replace_the_protected_navigation_draft(self):
        from coach.fps_protected_baseline import freeze
        state=loop.load_state('fps')
        candidate={'strategy':{**state_for('fps')['A']['strategy'],'name':'old-unprotected-worker'},
                   'code':'def act(o): return {}\n','ready':True,'author':'omlx'}
        candidate['id']=loop.draft_id(candidate)
        self.finish(candidate=candidate)
        freeze(self.root)
        continuous.collect(self.root)
        after=loop.load_state('fps')
        self.assertEqual(after['draft']['id'],state['draft']['id'])
        self.assertIn('FAIL fps_plan_scope:',after['manual_result']['reason'])
        self.assertNotIn('repair_diagnosis',after)

    def test_old_match_wait_or_no_change_cannot_penalize_the_new_match(self):
        for status in ('completed','waiting_evidence'):
            with self.subTest(status=status):
                state=loop.load_state('fps');state.get('research',{}).pop('last_applied_job',None)
                state['B']['last']['match_id']='source';loop.save_state('fps',state)
                folder=self.finish(status=status)
                output=continuous.read(folder/'output.json');output['manual_result']={'status':'obsolete-no-change'}
                continuous.write(folder/'output.json',output)
                state=loop.load_state('fps');state['B']['last']={'match_id':'new-source','training':{'status':'verified'}}
                state['session']['id']='new-session';state['session']['no_progress']=0
                state['manual_result']={'status':'new-match-review'};loop.save_state('fps',state)
                continuous.collect(self.root);after=loop.load_state('fps')
                self.assertEqual(after['manual_result'],{'status':'new-match-review'})
                self.assertEqual(after['session']['no_progress'],0)
                self.assertEqual(after['research']['status'],'queued')
                self.assertIsNone(after['research']['last_error'])
                self.assertNotIn('waiting_evidence_version',after['research'])
                self.assertTrue(continuous.eligible(after,datetime.fromisoformat(after['research']['retry_at'])))

    def test_stopped_or_superseded_work_cannot_replace_selection(self):
        for stopped in (True,False):
            self.finish(candidate=self.draft('fps','obsolete'))
            state=loop.load_state('fps')
            if stopped:state['session']['enabled']=False
            else:state['session']['enabled']=True;state['draft']=self.draft('fps','new-parent')
            before=copy.deepcopy(state['draft']);loop.save_state('fps',state)
            state.get('research',{}).pop('last_applied_job',None);loop.save_state('fps',state)
            continuous.collect(self.root);self.assertEqual(loop.load_state('fps')['draft'],before)

    def test_provider_failure_preserves_partial_research_without_strategy_penalty(self):
        self.finish(status='infrastructure_error');continuous.collect(self.root);after=loop.load_state('fps')
        self.assertEqual(after['repair_diagnosis']['text'],'retained evidence')
        self.assertEqual(after['session']['no_progress'],0);self.assertEqual(after['session']['accepted'],0)
        self.assertEqual(after['research']['status'],'retrying')

    def test_racing_prompt_budget_blocks_until_inputs_change_without_counting_an_attempt(self):
        cfg = SimpleNamespace(omlx_model='test', llm_provider='omlx', racing_prompt_byte_limit=24_000)
        state = loop.load_state('racing')
        state['session']['attempts'] = 3
        state['research'] = {'infrastructure_errors': 2}
        loop.save_state('racing', state)
        folder = self.finish(game='racing')
        continuous.write(folder/'result.json', {'status': 'prompt_budget', 'seconds': 1,
            'error': 'Mandatory Racing context cannot fit.', 'block': continuous.prompt_budget_key(cfg, state)})
        continuous.collect(self.root)
        after = loop.load_state('racing')
        self.assertEqual(after['session']['attempts'], 2)
        self.assertEqual(after['session']['no_progress'], 0)
        self.assertEqual(after['research']['infrastructure_errors'], 2)
        self.assertEqual(after['research']['status'], 'blocked_prompt_budget')
        self.assertTrue(continuous.cached_deferral(cfg, 'racing', after))
        cfg.racing_prompt_byte_limit = 36_000
        self.assertFalse(continuous.cached_deferral(cfg, 'racing', after))

    def test_stale_racing_prompt_budget_still_refunds_the_original_session(self):
        state = loop.load_state('racing')
        state['session']['attempts'] = 2
        loop.save_state('racing', state)
        folder = self.finish(game='racing')
        state['draft'] = self.draft('racing', 'new selection')
        loop.save_state('racing', state)
        continuous.write(folder/'result.json', {'status': 'prompt_budget', 'seconds': 1,
            'error': 'Mandatory Racing context cannot fit.', 'block': 'obsolete'})
        continuous.collect(self.root)
        after = loop.load_state('racing')
        self.assertEqual(after['session']['attempts'], 1)
        self.assertEqual(after['research']['last_status'], 'stale_result')
        self.assertNotIn('prompt_budget_block', after['research'])

    def context_failure(self, cfg, identifier):
        state = loop.load_state('racing')
        folder = self.finish(game='racing', identifier=identifier)
        continuous.write(folder/'result.json', {'status': 'context_retrieval', 'seconds': 1,
            'error': 'Racing context retrieval blocked: source unavailable',
            'lookup_errors': [{'reference': 'source:missing', 'reason': 'Unknown reference'}],
            'available_references': ['index:source:1'],
            'block': continuous.prompt_budget_key(cfg, state)})
        continuous.collect(self.root)
        return loop.load_state('racing')

    def test_context_failure_retries_once_then_holds_without_false_strategy_verdict(self):
        cfg = SimpleNamespace(omlx_model='test', llm_provider='omlx')
        state = loop.load_state('racing')
        state['session']['attempts'] = 2
        state['research'] = {'infrastructure_errors': 7}
        state['improvement_plan'] = {'schema': 1, 'basis': 'basis', 'created_at': 'created',
            'source_match_id': 'source', 'status': 'working', 'jobs': [
                {'id': '1', 'status': 'implementing', 'attempts': 0, 'verdicts': []}]}
        loop.save_state('racing', state)
        first = self.context_failure(cfg, 'a' * 32)
        self.assertEqual(first['research']['status'], 'retrying_context')
        self.assertEqual(first['session']['attempts'], 1)
        self.assertEqual(first['research']['infrastructure_errors'], 7)
        self.assertEqual(first['research']['context_recovery']['failures'], 1)
        self.assertFalse(continuous.eligible(first, sessions.timestamp(first['research']['last_finished_at']), game='racing'))
        # Collection is idempotent, including the operational refund.
        continuous.collect(self.root)
        self.assertEqual(loop.load_state('racing'), first)
        second = self.context_failure(cfg, 'b' * 32)
        self.assertEqual(second['research']['status'], 'blocked_context')
        self.assertIsNone(second['research']['retry_at'])
        self.assertEqual(second['session']['attempts'], 0)
        self.assertEqual(second['session']['no_progress'], 0)
        self.assertEqual(second['research']['infrastructure_errors'], 7)
        task = second['improvement_plan']['jobs'][0]
        self.assertEqual((task['status'], task['attempts'], task['verdicts']), ('blocked_context', 0, []))
        self.assertEqual(second['draft'], state['draft'])
        self.assertNotIn('prompt_budget_block', second['research'])
        self.assertEqual(continuous.research_hold(cfg, 'racing', second)['state'], 'blocked_context')
        changed = copy.deepcopy(second)
        changed['B']['last']['training'] = {'status': 'verified', 'sha256': 'new-evidence'}
        with patch('coach.improvement_plan.holding', return_value=None):
            self.assertIsNone(continuous.research_hold(cfg, 'racing', changed))
        continuous.prepare_racing_recovery(changed, continuous.prompt_budget_key(cfg, changed))
        self.assertNotIn('context_recovery', changed['research'])
        self.assertNotIn('context_block', changed['research'])

    def test_context_failure_advances_existing_jobs_without_resetting_plan_allowance(self):
        state = loop.load_state('racing')
        state['improvement_plan'] = {'basis': 'basis', 'created_at': 'created', 'status': 'working',
            'jobs': [{'id': '1', 'status': 'implementing', 'attempts': 1, 'verdicts': [{'accepted': False}]},
                     {'id': '2', 'status': 'queued', 'attempts': 0, 'verdicts': []}]}
        result = {'block': 'inputs', 'error': 'Unknown reference'}
        before = copy.deepcopy(state['improvement_plan']['jobs'][0])
        self.assertEqual(continuous.recover_racing_context(state, result), 30)
        self.assertEqual(continuous.recover_racing_context(state, result), 0)
        self.assertEqual(state['research']['status'], 'queued')
        self.assertEqual(state['improvement_plan']['status'], 'working')
        self.assertEqual(state['improvement_plan']['jobs'][0]['attempts'], before['attempts'])
        self.assertEqual(state['improvement_plan']['jobs'][0]['verdicts'], before['verdicts'])
        self.assertNotIn('context_block', state['research'])
        continuous.prepare_racing_recovery(state, 'inputs')
        self.assertEqual(state['research']['context_recovery']['job_id'], '1')
        self.assertEqual(continuous.recover_racing_context(state, result), 30)
        self.assertEqual(state['research']['context_recovery']['failures'], 1)
        self.assertEqual(state['research']['context_recovery']['job_id'], '2')

    def test_context_failure_can_replan_only_inside_existing_admitted_budget(self):
        from coach import racing_experiment
        for used in (1, 3):
            state = loop.load_state('racing')
            state['racing_research'] = {'champion': {'bundle_sha256': 'parent'}, 'plan_attempts': {
                str(i): {'basis': 'basis', 'status': 'implement'} for i in range(used)}}
            state['improvement_plan'] = {'basis': 'basis', 'created_at': 'created',
                'racing_attempt_id': '0', 'jobs': [{'id': '1', 'status': 'implementing', 'attempts': 0, 'verdicts': []}]}
            result = {'block': 'inputs', 'error': 'Unknown reference'}
            continuous.recover_racing_context(state, result)
            delay = continuous.recover_racing_context(state, result)
            self.assertEqual(len(state['racing_research']['plan_attempts']), used)
            self.assertEqual(state['racing_research']['plan_attempts']['0']['status'], 'context_blocked')
            self.assertEqual(state['research']['status'], 'queued' if used == 1 else 'blocked_context')
            self.assertEqual(delay, 0 if used == 1 else None)
            with patch.object(racing_experiment, 'basis', return_value='basis'):
                self.assertEqual(racing_experiment.holding(SimpleNamespace(), state), used == 3)
            self.assertNotIn('improvement_plan_generation', state)

    def test_context_failure_before_admission_is_bounded_and_does_not_create_plan_attempts(self):
        state = {}
        result = {'block': 'inputs', 'error': 'Need an unavailable source'}
        self.assertEqual(continuous.recover_racing_context(state, result), 30)
        self.assertIsNone(continuous.recover_racing_context(state, result))
        self.assertNotIn('racing_research', state)
        self.assertNotIn('improvement_plan', state)
        self.assertEqual(state['research']['status'], 'blocked_context')

    def test_changed_context_result_refunds_without_blocking_new_evidence(self):
        cfg = SimpleNamespace(omlx_model='test', llm_provider='omlx')
        state = loop.load_state('racing')
        state['session']['attempts'] = 1
        loop.save_state('racing', state)
        folder = self.finish(game='racing')
        state['B']['last']['training'] = {'status': 'verified', 'sha256': 'new-evidence'}
        loop.save_state('racing', state)
        continuous.write(folder/'result.json', {'status': 'context_retrieval', 'seconds': 1,
            'error': 'Old missing context', 'block': 'obsolete'})
        continuous.collect(self.root)
        after = loop.load_state('racing')
        self.assertEqual(after['session']['attempts'], 0)
        self.assertEqual(after['research']['status'], 'queued')
        self.assertEqual(after['research']['last_status'], 'context_changed')
        self.assertNotIn('context_recovery', after['research'])
        self.assertNotIn('context_block', after['research'])

    def test_worker_classifies_context_failure_separately_from_input_overflow(self):
        from coach import racing_experiment
        cfg = SimpleNamespace(base_url='test', account_key=lambda *args: 'test', omlx_model='test', llm_provider='omlx')
        folder = self.finish(game='racing')
        state = continuous.read(folder/'input.json')
        state['racing_research'] = {'champion': {'bundle_sha256': 'parent'}}
        continuous.write(folder/'input.json', state)
        failure = racing_experiment.RacingContextError('Exact source unavailable',
            lookup_errors=[{'reference': 'source:missing', 'reason': 'Unknown'}],
            available_references=['index:source:1'])
        before = (self.root/'racing.json').read_bytes()
        with patch('coach.config.load', return_value=cfg), patch('coach.agx.Agx'), \
             patch.object(loop, 'manual_improve', side_effect=failure), patch.object(loop, 'upload_draft') as publish:
            continuous.run_worker(folder)
        result = continuous.read(folder/'result.json')
        self.assertEqual(result['status'], 'context_retrieval')
        self.assertEqual(result['lookup_errors'], failure.lookup_errors)
        self.assertEqual(result['available_references'], ['index:source:1'])
        self.assertEqual(before, (self.root/'racing.json').read_bytes())
        publish.assert_not_called()

    def test_current_context_block_survives_restart_and_yields_to_other_game(self):
        cfg = SimpleNamespace(llm_provider='omlx', omlx_model='test')
        state = loop.load_state('racing')
        key = continuous.context_recovery_key(state, continuous.prompt_budget_key(cfg, state))
        state['research'] = {'status': 'blocked_context', 'context_block': key, 'last_error': 'Missing source'}
        loop.save_state('racing', state)
        self.assertTrue(continuous.cached_deferral(cfg, 'racing', loop.load_state('racing')))
        with patch.object(continuous.subprocess, 'Popen') as spawn:
            spawn.return_value.pid = 42
            continuous.start_next(cfg, self.root)
        self.assertEqual(continuous.job(self.root)['game'], 'fps')
        self.assertEqual(spawn.call_count, 1)

    def test_current_runtime_hold_yields_to_racing_and_matches_queue(self):
        cfg = SimpleNamespace(llm_provider='omlx', omlx_model='test')
        fps = loop.load_state('fps')
        fps['fps_planning'] = {'decision': 'manual_review', 'report': 'Exact played runtime must be verified.',
                              'context': fps_plan_workflow.planning_context(cfg, fps)}
        loop.save_state('fps', fps)
        states = {game: loop.load_state(game) for game in ('fps', 'racing')}
        before = copy.deepcopy(states)
        queue = improvement_queue.view(states, {}, {}, 42, cfg=cfg)
        rows = {row['game']: row for row in queue['items']}
        self.assertEqual(rows['fps']['state'], 'manual_review_required')
        self.assertIsNone(rows['fps']['position'])
        self.assertEqual(rows['racing']['state'], 'queued')
        self.assertEqual(states, before)
        with patch.object(continuous.subprocess, 'Popen') as spawn:
            spawn.return_value.pid = 42
            continuous.start_next(cfg, self.root)
        self.assertEqual(continuous.job(self.root)['game'], 'racing')
        self.assertEqual(spawn.call_count, 1)

    def test_legacy_session_context_recovery_is_bounded_and_does_not_count_provider_error(self):
        from coach import racing_experiment
        cfg = SimpleNamespace(llm_provider='omlx', omlx_model='test')
        state = loop.load_state('racing')
        state['session'].pop('continuous_work')
        before = copy.deepcopy(state['draft'])
        failure = racing_experiment.RacingContextError('Exact source unavailable')
        with patch.object(loop, 'load_state', return_value={}), \
             patch.object(loop, 'refresh_match_evidence'), patch.object(loop, 'watch_manual_game'), \
             patch.object(loop, 'refresh_racing_draft', return_value=False), \
             patch.object(loop, 'review_selected_racing_completion', return_value=False), \
             patch.object(loop, 'manual_improve', side_effect=failure) as model:
            self.assertIn('Exact source unavailable', loop.session_step(cfg, 'racing', state, None))
            self.assertEqual(state['session']['status'], 'retrying_context')
            state['session']['retry_at'] = (self.now - timedelta(seconds=1)).isoformat()
            loop.session_step(cfg, 'racing', state, None)
            self.assertEqual(state['session']['status'], 'blocked_context')
            loop.session_step(cfg, 'racing', state, None)
            self.assertEqual(model.call_count, 2)
        self.assertEqual(state['session']['attempts'], 0)
        self.assertEqual(state['session'].get('infrastructure_errors', 0), 0)
        self.assertEqual(state['session']['no_progress'], 0)
        self.assertEqual(state['draft'], before)

    def test_data_wait_does_not_consume_error_budget_and_fresh_export_wakes_it(self):
        state=loop.load_state('fps');state['research']={'infrastructure_errors':7}
        state['B']['last']['training']={'status':'preparing'};loop.save_state('fps',state)
        self.finish(status='waiting_evidence');continuous.collect(self.root);after=loop.load_state('fps')
        self.assertEqual(after['research']['status'],'waiting_evidence')
        self.assertEqual(after['research']['infrastructure_errors'],7)
        self.assertEqual(after['session']['no_progress'],0)
        now=datetime.fromisoformat(after['research']['last_finished_at'])
        self.assertFalse(continuous.eligible(after,now))
        after['B']['last']['training']={'status':'verified','sha256':'new-export'}
        self.assertTrue(continuous.eligible(after,now))

    def test_explicit_yield_keeps_selection_and_avoids_a_false_infrastructure_failure(self):
        original=copy.deepcopy(loop.load_state('fps')['draft'])
        folder=self.finish();(folder/'result.json').unlink()
        continuous.write(folder/'yield.json',{'job_id':folder.name,'reason':'Current requested game has priority'})
        with patch.object(continuous,'active',return_value=False):continuous.collect(self.root)
        after=loop.load_state('fps')
        self.assertEqual(after['draft'],original)
        self.assertEqual(after['research']['last_status'],'yielded')
        self.assertEqual(after['research']['status'],'queued')
        self.assertIsNone(after['research']['last_error'])

    def test_fps_functional_navigation_repairs_do_not_yield_to_strategy_backoff(self):
        state=loop.load_state('fps');state['B']['last']['training']={'status':'verified'}
        state['research']={'status':'queued','last_status':'completed','retry_at':(self.now+timedelta(minutes=4)).isoformat()}
        state['gate']={'ok':False};state['manual_result']={'blockers':['navigation_masked_connectivity']}
        self.assertTrue(continuous.eligible(state,self.now,game='fps'))
        self.assertFalse(continuous.eligible(state,self.now,game='racing'))
        state['research']['last_status']='infrastructure_error'
        self.assertFalse(continuous.eligible(state,self.now,game='fps'))

    def test_racing_noop_with_a_bounded_repair_uses_short_retry(self):
        for status, expected_delay in (('repair', 20), ('blocked', 480)):
            with self.subTest(status=status):
                state = loop.load_state('racing')
                original = state['draft']
                state['session']['no_progress'] = 3
                state['research'] = {}
                loop.save_state('racing', state)
                folder = self.finish(game='racing')
                output = continuous.read(folder/'output.json')
                output['manual_result'] = {'status':'duplicate_skipped'}
                output['improvement_plan'] = {'status':'working' if status == 'repair' else 'waiting_result',
                                              'jobs':[{'status':status}]}
                continuous.write(folder/'output.json', output)
                continuous.collect(self.root)
                after = loop.load_state('racing')
                research = after['research']
                delay = sessions.timestamp(research['retry_at']) - sessions.timestamp(research['last_finished_at'])
                self.assertEqual(round(delay.total_seconds()), expected_delay)
                self.assertEqual(after['draft'], original)

    def test_file_lock_prevents_second_model_worker_after_restart(self):
        folder=self.root/'research';folder.mkdir()
        with (folder/'worker.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.assertTrue(continuous.active(self.root))
            with patch.object(continuous.subprocess,'Popen') as spawn:
                continuous.start_next(SimpleNamespace(llm_provider='omlx'),self.root);spawn.assert_not_called()
        self.assertFalse(continuous.active(self.root))

    def test_spawn_failure_retries_without_crashing_or_consuming_strategy_attempt(self):
        with patch.object(continuous.subprocess,'Popen',side_effect=OSError('spawn failed')):
            continuous.start_next(SimpleNamespace(llm_provider='omlx'),self.root)
        continuous.collect(self.root);after=loop.load_state('fps')
        self.assertEqual(after['session']['no_progress'],0);self.assertEqual(after['research']['status'],'retrying')

    def test_worker_has_no_release_alarm_and_writes_only_isolated_state(self):
        folder=self.finish();state=continuous.read(folder/'input.json')
        state['_research_workspace']=str(folder/'state.json')
        state['session']['model_stop_at']=(self.now-timedelta(hours=1)).isoformat()
        continuous.write(folder/'input.json',state);before=(self.root/'fps.json').read_bytes()
        def generate(cfg,game,work,*args,**kwargs):
            work['repair_diagnosis']={'text':'finished after cutoff'};loop.save_state(game,work)
        with (patch('coach.config.load',return_value=SimpleNamespace(base_url='test',account_key=lambda *a:'test')),
             patch('coach.agx.Agx'),patch.object(loop,'manual_improve',side_effect=generate),
             patch.object(loop,'upload_draft') as upload,patch.object(sessions,'until',side_effect=AssertionError('release alarm'))):
            continuous.run_worker(folder)
        self.assertEqual(before,(self.root/'fps.json').read_bytes());upload.assert_not_called()
        self.assertEqual(continuous.read(folder/'result.json')['status'],'completed')
        self.assertEqual(continuous.read(folder/'output.json')['repair_diagnosis']['text'],'finished after cutoff')

    def test_release_can_run_while_worker_holds_the_model_lock(self):
        state=loop.load_state('fps');state['session']['upload_at']=(self.now-timedelta(seconds=1)).isoformat()
        state['session']['model_stop_at']=(self.now-timedelta(minutes=1)).isoformat()
        folder=self.root/'research';folder.mkdir()
        with (folder/'worker.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with (patch.object(loop.training,'read',return_value={}),patch('coach.fps_match_data.read',return_value={}),
                 patch.object(loop.fps_evaluation,'corpus',return_value=[]),patch.object(loop,'upload_draft',return_value=True) as upload,
                 patch.object(hybrid_ml,'version',return_value='test')):
                loop.session_step(SimpleNamespace(), 'fps',state,None)
        upload.assert_called_once();self.assertEqual(state['session']['status'],'uploaded')

    def test_fallback_uses_verified_live_when_selected_draft_is_unready(self):
        state=loop.load_state('fps');state['draft']['ready']=False
        state['session']['model_stop_at']=(self.now-timedelta(seconds=1)).isoformat()
        live=state['B'];live['live_hash']=loop.digest(live['strategy'],live['code'])
        self.assertTrue(continuous.freeze(state,self.now))
        self.assertEqual(state['draft']['id'],live['live_hash']);self.assertFalse(state['next_draft']['ready'])

    def test_publisher_persists_new_background_analysis_while_worker_runs(self):
        state=loop.load_state('racing')
        result={'status':'verified','schema':4,'match_id':'source'}
        with (patch.object(loop.training,'read',return_value={}),
              patch('coach.racing_match_data.read',return_value=result),
              patch.object(loop.map_awareness,'refresh',return_value={}),patch('coach.map_catalog.record')):
            loop.session_step(SimpleNamespace(llm_provider='omlx',omlx_model='test'),'racing',state,None)
        self.assertEqual(loop.load_state('racing')['B']['last']['public_analysis'],result)

    def test_publisher_sync_reconciles_racing_exposure(self):
        from coach import racing_evaluation, racing_retained
        with (patch.object(racing_evaluation,'refresh_background',return_value=False),
              patch.object(racing_retained,'refresh',return_value=False)):
            continuous.sync(self.root)
        self.assertEqual(loop.load_state('racing')['racing_exposure']['history'],[])
        self.assertNotIn('racing_exposure',loop.load_state('fps'))

    def test_queue_and_session_view_distinguish_release_from_active_research(self):
        states={g:loop.load_state(g) for g in ('fps','racing')}
        states['fps']['session']['status']='uploaded';continuous.freeze(states['fps'],self.now)
        rows=improvement_queue.view(states,{'pid':42,'kind':'idle'},{},42,self.now,
             research={'active':True,'game':'fps','started_at':self.now.isoformat()})['items']
        row=next(r for r in rows if r['game']=='fps')
        self.assertEqual(row['state'],'running');self.assertEqual(row['release_state'],'uploaded')
        view=ui.session_view(states['fps']);self.assertIn('release_selection',view)
        self.assertNotIn('release_snapshot',view)


    def test_installed_plan_dispatches_only_runnable_source_job(self):
        from coach import racing_pit_witness, racing_workflow, training
        state = loop.load_state('racing')
        state['B']['last']['training'] = {'match_id': 'source', 'seat': 9, 'status': 'verified'}
        diagnosis = {'change': 'Skip the pit stop', 'function': 'Driver.pit_approach',
                     'next_jobs': [{'change': 'Improve corner exit', 'function': 'Driver.act'}]}
        anchor = {'status': 'verified', 'entry_tick': 123657, 'match_id': 'source'}
        authored = []
        with patch.object(training, 'paths', return_value=(Path('/tmp/trace'), None)), \
             patch.object(racing_pit_witness, 'anchor', return_value=anchor):
            selected = loop.install_runnable_racing_plan(state, 'basis', diagnosis)
            authored.append(selected['function'])  # The exact value passed to the source author.
            self.assertEqual(authored, ['Driver.act'])
            self.assertEqual(state['improvement_plan']['jobs'][0]['status'], 'blocked')
            self.assertEqual(state['_plan_job_id'], '2')
            with self.assertRaises(racing_workflow.NoNewRacingExperiment):
                loop.install_runnable_racing_plan(state, 'new-basis',
                    {'change': 'Skip the pit stop', 'function': 'Driver.pit_approach'})
            self.assertEqual(authored, ['Driver.act'])

    def test_pit_failure_advances_and_survives_worker_merge(self):
        from coach import improvement_plan, racing_pit_witness
        state = loop.load_state('racing')
        state['B']['last']['training'] = {'match_id': 'source', 'seat': 9, 'status': 'verified'}
        diagnosis = {'change': 'Skip the pit stop', 'function': 'Driver.pit_approach',
                     'next_jobs': [{'change': 'Improve clean corner exit', 'function': 'Driver.act'}]}
        anchor = {'status': 'verified', 'entry_tick': 123657, 'match_id': 'source'}
        with patch.object(racing_pit_witness, 'anchor', return_value=anchor):
            plan = improvement_plan.install(state, 'racing', 'test', diagnosis)
        self.assertEqual(plan['jobs'][0]['status'], 'blocked')
        self.assertEqual(improvement_plan.begin(state, 'test')['function'], 'Driver.act')
        loop.save_state('racing', state)
        folder = self.finish(game='racing', status='waiting_evidence')
        output = continuous.read(folder/'output.json')
        output['racing_pit_witness_failures'] = [{'match_id': 'source', 'parent_sha256': 'parent',
            'entry_tick': 123657, 'semantic_lever': 'pit_request_cancellation', 'status': 'pit_request_unchanged'}]
        continuous.write(folder/'output.json', output)
        continuous.collect(self.root)
        result = loop.load_state('racing')
        self.assertEqual(result['racing_pit_witness_failures'][0]['status'], 'pit_request_unchanged')
        self.assertEqual(result['improvement_plan']['jobs'][0]['status'], 'blocked')
        self.assertEqual(result['improvement_plan']['jobs'][1]['status'], 'implementing')

if __name__=='__main__':unittest.main()
