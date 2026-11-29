import json
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from coach import fps_context, fps_plan, fps_plan_workflow, fps_workflow, loop, release, series
from coach.omlx import OmlxTransportError
from tests.support import fps_state

class FeedbackRecoveryTests(unittest.TestCase):
    def local_reference(self):
        try:
            return fps_plan.reference()
        except FileNotFoundError as exc:
            self.skipTest(f'Local admitted package inputs unavailable: {exc.filename}')

    @pytest.mark.fps_archive
    def test_refinement_stages_a_validated_plan_without_stacking_repair_code(self):
        reference=self.local_reference()
        state=fps_state()
        book=fps_plan.apply_proposal(reference.book,{'default_site':'B'})
        archive=fps_plan.build(book)
        state['B'].update(code=reference.members['agent.py'].decode(),strategy=book,ready=True,
                          validation_stage=fps_plan_workflow.STAGE,
                          fps_plan={**fps_plan.verify(archive),'lever':'default_site'})
        state['code_best']={'code':'stale source rewrite','ok':True}
        state.update(plan_ready=True,refine={'iters':1})
        def stage(cfg,game,working,client,*,shared):
            self.assertTrue(shared)
            self.assertEqual(fps_plan_workflow.scope(working['B'],archive)[0],archive)
            return False
        with patch.object(loop,'stage_plan_b',side_effect=stage) as publish,\
             patch.object(loop,'improve_code') as repair,patch.object(loop,'save_state'):
            self.assertEqual(loop.refine_step(None,'fps',state,None),'FPS plan is ready for activation.')
        publish.assert_called_once();repair.assert_not_called()

    def test_omitted_caller_is_completed_without_discarding_the_helpers_partial_fix(self):
        baseline='def recover():\n    return 1\ndef _act(o):\n    return {}\n'
        partial=baseline.replace('return 1','return 2')
        cfg=SimpleNamespace(omlx_url='unused',omlx_model='test',omlx_key='')
        plan={'function':'_act','change':'Call the revised recovery helper during escape.'}
        with patch.object(loop,'chat_text',return_value='```python\ndef _act(o):\n    return recover()\n```') as correction:
            completed=loop.complete_planned_patch(cfg,plan,baseline,partial)
        self.assertIn('return 2',completed);self.assertIn('return recover()',completed)
        correction.assert_called_once();self.assertFalse(correction.call_args.kwargs['think'])

    @pytest.mark.fps_archive
    def test_admitted_plan_basis_ignores_live_source_and_unpublished_repair(self):
        self.local_reference()
        reference=fps_plan.plan_reference()
        state=fps_state();live='def _act(o):\n    return {}\n';repair='def _act(o):\n    return {"yaw_rate":1}\n'
        book=state['A']['strategy']
        state['A'].update(code=live,live_hash='live');state['B'].update(code=live)
        state['draft']={'id':'repair','anchor_id':'live','ready':True,'validation_stage':'offline_experiment',
            'strategy':{**book,'name':'repair'},'code':repair,'behavior_assessment':{'ok':True,'gains':['navigation_recovery']}}
        def assess(snapshot,focus,*,archive):
            self.assertEqual(snapshot['code'],reference.members['agent.py'].decode())
            self.assertEqual(fps_plan_workflow.scope(snapshot,archive)[1]['reference'],reference.identity['reference'])
            return True,'PASS fps_plan_tactics: selected objective',{}
        cfg=SimpleNamespace(omlx_url='local',omlx_model='test',omlx_key='')
        with tempfile.TemporaryDirectory() as folder,patch.object(loop,'STATE',Path(folder)),\
             patch.object(release,'STORE',Path(folder)/'releases'),patch.object(loop,'save_state'),\
             patch.object(loop,'chat_json',return_value={'default_site':'B'}) as model,\
             patch.object(fps_plan_workflow,'assess',side_effect=assess) as validate:
            loop.manual_improve(cfg,'fps',state,None)
        validate.assert_called_once()
        packet=json.loads(model.call_args.args[2][1]['content'])
        self.assertEqual(packet['current_plan'],fps_plan.validate_book(reference.book))
        self.assertEqual(state['A']['code'],live);self.assertNotIn('generation_parent_id',state['draft'])

    def test_rejected_attempt_keeps_current_hypothesis_before_book_naming(self):
        state=fps_state()
        state['repair_diagnosis']={'text':json.dumps({
            'hypothesis':'A new nearby cue is suppressed after the alert expires.',
            'change':'Accept a refreshed cue after expiration.'})}
        draft={'code':state['A']['code'],'strategy':{
            **state['A']['strategy'],'thesis':'An older bomb-search experiment.'}}
        assessment={'ok':False,'gains':[],'reasons':['Response regressions: near_cue_acquisition'],
            'encounter_entry':{
                'baseline':{'acquired':26,'acquisition_steps':149,
                    'near_cue':{'acquired':35,'acquisition_steps':687}},
                'candidate':{'acquired':26,'acquisition_steps':149,
                    'near_cue':{'acquired':51,'acquisition_steps':341}}}}
        fps_workflow.record(state,draft,assessment,False)
        attempt=state['fps_experiments'][-1]
        self.assertEqual(attempt['hypothesis'],'A new nearby cue is suppressed after the alert expires.')
        self.assertEqual(attempt['change_claim'],'Accept a refreshed cue after expiration.')
        self.assertEqual(attempt['observed_acquisition']['candidate']['acquisition_steps'],149)
        self.assertEqual(attempt['observed_near_cue_acquisition'],{
            'baseline':{'acquired':35,'acquisition_steps':687},
            'candidate':{'acquired':51,'acquisition_steps':341}})
        for invalid in ('not json','[]'):
            state['repair_diagnosis']['text']=invalid
            fps_workflow.record(state,draft,{'ok':False},False)
            self.assertEqual(state['fps_experiments'][-1]['hypothesis'],draft['strategy']['thesis'])

    @pytest.mark.fps_archive
    def test_rejected_tactical_evidence_reaches_next_model_request_and_retains_incumbent(self):
        self.local_reference()
        state=fps_state()
        incumbent={'id':'pending','code':'pending','ready':True,'validation_stage':'offline_experiment',
                   'strategy':state['A']['strategy']}
        state['draft']=incumbent
        state['A']['live_hash']='live'
        cfg=SimpleNamespace(omlx_url='local',omlx_model='test',omlx_key='')
        failure='FAIL fps_plan_tactics: less settled objective work'
        with patch.object(loop,'save_state'),patch.object(loop,'log'),\
             patch.object(loop,'chat_json',side_effect=[{'expect_site':'B'},
                          {'decision':'no_change','reason':'Need another public observation.'}]) as model,\
             patch.object(fps_plan_workflow,'assess',return_value=(False,failure,{'reason':'less settled objective work'})):
            loop.manual_improve(cfg,'fps',state,None)
            self.assertEqual(state['manual_result']['rejection_reasons'],[failure])
            self.assertEqual(state['draft'],incumbent)
            loop.manual_improve(cfg,'fps',state,None)
        row=state['fps_plan_attempts'][-1]
        self.assertFalse(row['accepted']);self.assertEqual(row['lever'],'expect_site')
        self.assertEqual(row['result'],'less settled objective work')
        packet=json.loads(model.call_args.args[2][1]['content'])
        self.assertEqual(packet['previous_paired_trials'], [{
            field: row[field] for field in ('source_match_id', 'lever', 'value', 'accepted', 'selection', 'gain', 'result')
        }])
        self.assertEqual(state['draft'],incumbent)

    def test_backfill_results_without_rewinding_focus(self):
        older={'id':'old','status':'succeeded','created_at':'2026-11-15T13:00:00+02:00'}
        newer={'id':'new','status':'succeeded','created_at':'2026-11-15T12:00:00Z'}
        state={};record={};client=SimpleNamespace(api_key='test')
        with patch.object(loop,'my_matches',return_value=([older,newer],{})),patch.object(loop,'save_state'):
            match,_=loop.fresh_match(client,'fps',record,state)
            self.assertEqual(match['id'],'new')
            loop.remember(record,match,'fps')
            self.assertIsNone(loop.fresh_match(client,'fps',record,state)[0])
        self.assertEqual([r['match_id'] for r in state['match_outcomes']],['old','new'])
        self.assertEqual(record['last']['match_id'],'new')

    def test_late_trace_links_verified_release_only_and_backfills_archive(self):
        current=str(uuid.uuid4());old=str(uuid.uuid4())
        state={'fps_experiments':[{'accepted':True,'name':'duplicate','draft_id':d} for d in ('one','two')],
               'counted_series':{'id':'test','releases':[],'next_version':1},'B':{'submission_id':'submission'}}
        state['release_attempt']={'stage':'published','draft_id':'two','bundle_sha256':'bundle',
                                  'activation_response':{'version_id':'version'}}
        series.admitted(state,{'id':'two','strategy':{'name':'duplicate'}})
        summary={'match_id':current,'seat':2,'status':'succeeded','created_at':'2026-11-15T12:00:00Z',
                 'recording':{'facts':{'our_kills':2}},'training':{'status':'preparing'}}
        fps_workflow.observe(state,summary,{'name':'duplicate'})
        self.assertFalse(any(e.get('observed_match_id') for e in state['fps_experiments']))
        verified={'status':'verified','game':'fps','match_id':current,'seat':2,'version_id':'version','source_hash':'bundle'}
        state['fps_observed_results'].insert(0,{'match_id':old,'played_name':'legacy'})
        legacy={'accepted':False,'gains':['navigation'],'reasons':[]}
        state['fps_experiments'].append(legacy)
        state['match_outcomes']=[{'match_id':old,'seat':0}]
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'match-history/fps';path.mkdir(parents=True)
            history={'training_summaries':[{**verified,'match_id':old,'seat':0,'version_id':'historic','source_hash':'other'}]}
            (path/(old+'.md')).write_text('```json\n'+json.dumps(history)+'\n```')
            fps_workflow.reconcile_observations(state,{**summary,'training':{**verified,'seat':1}},Path(folder))
            self.assertFalse(state['fps_observed_results'][-1].get('verified_identity'))
            fps_workflow.reconcile_observations(state,{**summary,'training':verified},Path(folder))
        self.assertEqual(state['fps_observed_results'][0]['version_id'],'historic')
        self.assertNotIn('draft_id',state['fps_observed_results'][0])
        self.assertEqual(state['fps_observed_results'][-1]['draft_id'],'two')
        self.assertNotIn('observed_match_id',state['fps_experiments'][0])
        self.assertEqual(state['fps_experiments'][1]['observed_match_id'],current)
        self.assertEqual(legacy['deciding_comparison'],'unknown_legacy')
        self.assertEqual(legacy['previously_reported_gains'],['navigation'])

    def test_provider_failure_does_not_consume_patch_retries(self):
        state=fps_state()
        state.pop('code_best',None)
        cfg=SimpleNamespace(omlx_url='unused',omlx_model='test',omlx_key='')
        with tempfile.TemporaryDirectory() as folder,patch.object(loop,'STATE',Path(folder)),\
             patch.object(loop,'log'),patch.object(loop,'save_state'),patch.object(loop,'candidate_context',return_value='fixture'),\
             patch.object(loop,'diagnose',return_value='fix fixture'),patch.object(fps_context,'evidence',return_value='fixture'),\
             patch.object(loop,'chat_json',side_effect=OmlxTransportError('provider rate limit')) as model:
            with self.assertRaises(OmlxTransportError):
                loop.improve_code(cfg,'fps',state,'focus','FAIL syntax: fixture',max_attempts=3)
        model.assert_called_once()
        self.assertNotIn('generation_error',state)
        self.assertNotIn('repair_feedback',state)
