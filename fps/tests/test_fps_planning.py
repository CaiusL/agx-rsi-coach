import copy
import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from coach import fps_context, fps_evaluation, fps_workflow, hybrid_ml, loop, sessions
from coach.config import load
from coach.omlx import OmlxError, OmlxTransportError
from coach.strategies import seed


SOURCE='def fight(o):\n    return {"fire": True}\n'


def assessment():
    quality={'aim_samples':100,'mean_aim_error_rad':.1,'unsafe_fire':4,'aligned_ready_fire':20}
    row={'trace':'development','split':'development','quality':{'baseline':quality,'candidate':quality},
         'baseline':{'blocked_sustained_responses':1},'opportunities':{'blocked_responses':5},
         'combat_examples':[{'window':2,'note':'ready'}]}
    return {'ok':False,'reasons':['No measured gain'],'gains':[],'traces':[row,
        {**row,'trace':'HIDDEN','split':'holdout','quality':{'secret':123}}],
        'tactical_fixtures':{'baseline':[{'name':'objective_hidden_search','ok':True}],
                            'candidate':[{'name':'objective_hidden_search','ok':True}]}}


def plan():
    return {'decision':'implement','function':'fight','source_quote':'return {"fire": True}',
            'rejection_review':'Utility bought but not used; test unsafe-fire protection instead.',
            'measurement':{'id':'development:unsafe_fire','baseline':4,'expected':3}}


class PlanningTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('coach.validation_policy.mode',return_value='strict'))

    def test_plan_correction_dependencies_include_helper_owned_escape_state(self):
        source=('def recover_navigation():\n    MEM["escape_flip_tick"] = 25\n'
                'def _act(o):\n    recover_navigation()\n    return {}\n'
                'def fight(o):\n    return {"fire": True}\n')
        dependencies=fps_context.function_dependencies(source,'_act')
        self.assertEqual(list(dependencies),['recover_navigation'])
        self.assertIn('escape_flip_tick',dependencies['recover_navigation'])
        self.assertEqual(fps_context.function_dependencies(source,'missing'),{})

    def test_comprehensive_reasoning_uses_provider_allowance_for_both_providers(self):
        deferred=json.dumps({'decision':'need_evidence','reason':'Need a new recorded example.'})
        for provider,model in [('qwen','deepseek-v4.1-flash-1017'),
                               ('omlx','Qwen3.8-27B-4bit')]:
            cfg=replace(load(),llm_provider=provider,omlx_model=model)
            with self.subTest(model=model),patch.object(loop,'chat_text',return_value=deferred) as reasoning:
                loop.diagnose(cfg,'fps',[{'role':'user','content':'Current evidence'}])
            self.assertIsNone(reasoning.call_args.kwargs['max_tokens'])
            self.assertTrue(reasoning.call_args.kwargs['think'])

    def test_real_report_round_trip_retains_development_quality_and_examples(self):
        result=assessment();text=fps_evaluation.report(result);packet=fps_context.feedback(text)
        self.assertEqual(packet['quality_audits'][0]['quality']['baseline']['unsafe_fire'],4)
        self.assertEqual(packet['quality_audits'][0]['opportunities']['blocked_responses'],5)
        self.assertEqual(packet['combat_examples'][0]['window'],2)
        self.assertNotIn('HIDDEN',json.dumps(packet))

    def test_baseline_audit_reaches_generation_packet_without_holdout_leak(self):
        baseline=fps_context.development(assessment())
        with patch.object(hybrid_ml,'enabled',return_value=False):
            packet=fps_context.evidence({'fps_baseline_evidence':baseline},SOURCE,{'name':'live'})
        self.assertEqual(json.loads(packet.split('\n',1)[1])['current_evaluation'],baseline)
        self.assertNotIn('HIDDEN',packet)
        self.assertNotIn('fixture:objective_hidden_search',json.dumps(baseline['measurements']))

    def test_plan_rejects_invented_headroom_wrong_source_and_fictitious_baseline(self):
        measurements=fps_context.development(assessment())['measurements']
        self.assertEqual(fps_context.validate_plan(plan(),SOURCE,measurements),'implement')
        for update in ({'function':'missing'}, {'source_quote':'invented condition'},
                       {'measurement':{'id':'fixture:objective_hidden_search','baseline':0,'expected':1}},
                       {'measurement':{'id':'development:unsafe_fire','baseline':5,'expected':3}},
                       {'measurement':{'id':'development:unsafe_fire','baseline':4,'expected':4}},
                       {'measurement':{'id':'development:unsafe_fire','baseline':4,'expected':float('nan')}}):
            with self.subTest(update=update),self.assertRaises(OmlxError):
                fps_context.validate_plan({**plan(),**update},SOURCE,measurements)

    def test_semantic_rejection_survives_comments_and_new_name(self):
        state={'phase':'play_B','B':{'live_hash':'live'},'_candidate_focus':{'match_id':'m'},
            'fps_experiments':[{'semantic_source_sha256':fps_context.source_key(SOURCE),
                'functional_book_sha256':fps_context.book_key({}), 'anchor_id':'live','basis_match_id':'m',
                'accepted':False,'reasons':['No measured gain']}]}
        self.assertEqual(fps_context.previous_rejection(state,'# another try\n'+SOURCE,{'name':'renamed'}),['No measured gain'])
        state['_candidate_focus']['match_id']='new'
        self.assertIsNone(fps_context.previous_rejection(state,SOURCE,{}))

    def test_rounded_continuous_measurement_is_allowed_without_fabricating_gain(self):
        target={'id':'aim','baseline':.03471860373225196,'direction':'decrease','minimum_gain':.001,'strict':True}
        proposed={**plan(),'measurement':{'id':'aim','baseline':.0347,'expected':.0335}}
        self.assertEqual(fps_context.validate_plan(proposed,SOURCE,[target]),'implement')
        with self.assertRaises(OmlxError):
            fps_context.validate_plan({**proposed,'measurement':{'id':'aim','baseline':.03474,'expected':.03373}},SOURCE,[target])

    def test_deferred_plan_skips_code_generation_and_does_not_mutate_live(self):
        state={'phase':'play_B','A':{'code':SOURCE,'strategy':{'name':'live'}},
            'B':{'code':SOURCE,'strategy':{'name':'live'},'live_hash':'live'}}
        original=copy.deepcopy(state)
        deferred={'decision':'need_evidence','reason':'Need a replay example showing utility use.'}
        with tempfile.TemporaryDirectory() as folder,patch.object(loop,'STATE',Path(folder)),\
             patch.object(loop,'candidate_context',return_value='context'),patch.object(loop,'save_state'),\
             patch.object(loop,'log'),patch.object(loop,'diagnose',return_value=json.dumps(deferred)),\
             patch.object(loop,'chat_text') as implement:
            self.assertEqual(loop.improve_code(load(),'fps',state,'facts','PASS syntax: ok',force=True),(None,None))
        implement.assert_not_called()
        self.assertEqual(state['fps_planning']['decision'],'need_evidence')
        for slot in ('A','B'):self.assertEqual(state[slot],original[slot])

    def test_deferred_plan_accepts_the_models_existing_uncertainty_explanation(self):
        deferred={'decision':'no_change','uncertainty':'Need a new match to observe individual blocked-episode durations.'}
        self.assertEqual(fps_context.validate_plan(deferred,SOURCE,[]),'no_change')
        self.assertEqual(deferred['reason'],deferred['uncertainty'])
        with self.assertRaises(OmlxError):fps_context.validate_plan({'decision':'no_change'},SOURCE,[])

    def test_waiting_plan_keeps_upload_stage_and_new_evidence_active(self):
        from coach import fps_plan_workflow

        cfg=load()
        now=datetime.now(timezone.utc)
        session=sessions.new({'start_at':(now+timedelta(hours=1)).isoformat()})
        state={'phase':'play_B','A':{},'B':{'code':SOURCE,'strategy':{},'live_hash':'live','last':{}},
               'session':session}
        state['fps_planning']={'decision':'no_change','reason':'Need a new paired hypothesis.',
            'context':fps_plan_workflow.planning_context(cfg,state)}
        # session_step computes the corpus version before checking deferred plans.
        session['corpus_version']=hashlib.sha256(b'[]').hexdigest()[:16]
        session['prompt_version']=hashlib.sha256(Path(loop.__file__).with_name('prompts.py').read_bytes()).hexdigest()[:16]
        with patch.object(loop,'save_state'),patch.object(loop.fps_evaluation,'corpus',return_value=[]),\
             patch.object(loop,'manual_improve') as improve,patch.object(loop,'watch_manual_game'),\
             patch.object(hybrid_ml,'enabled',return_value=False):
            message=loop.session_step(cfg,'fps',state,None)
        self.assertIn('waiting_no_change',message)
        self.assertIn('Need a new paired hypothesis.',message)
        improve.assert_not_called()
        self.assertTrue(session['enabled'])
        self.assertEqual(sessions.stage(session,datetime.fromisoformat(session['upload_at'])),'upload')
        changed=copy.deepcopy(state);changed['B']['last']={'match_id':'new-evidence'}
        self.assertNotEqual(fps_plan_workflow.planning_context(cfg,changed),state['fps_planning']['context'])

    def deferred_session(self, plan):
        from coach import fps_plan_workflow

        cfg=load()
        session=sessions.new({'start_at':(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()})
        state={'phase':'play_B','A':{},'B':{'code':SOURCE,'strategy':{},'live_hash':'live','last':{}},
               'session':session}
        plan=copy.deepcopy(plan)
        plan['context']=fps_plan_workflow.planning_context(cfg,state)
        state['fps_planning']=plan
        session['corpus_version']=hashlib.sha256(b'[]').hexdigest()[:16]
        session['prompt_version']=hashlib.sha256(Path(loop.__file__).with_name('prompts.py').read_bytes()).hexdigest()[:16]
        with patch.object(loop,'save_state'),patch.object(loop.fps_evaluation,'corpus',return_value=[]),\
             patch.object(loop,'manual_improve') as improve,patch.object(loop,'watch_manual_game'),\
             patch.object(hybrid_ml,'enabled',return_value=False):
            message=loop.session_step(cfg,'fps',state,None)
        improve.assert_not_called()
        return message,session

    def test_deferred_status_keeps_structured_authority_and_distinct_explanations(self):
        message,session=self.deferred_session({
            'decision':'budget_exhausted','reason':'Fallback budget reason.','next_recheck':'fallback recheck',
            'hosted_context':{'status':'measured_research','reason':'Authoritative budget reason.',
                'research_status':{'state':'research_budget_exhausted','decision':'budget_exhausted',
                    'reason':'Authoritative budget reason.','retry':'new_evidence','operator_required':False,
                    'another_hypothesis':False,
                    'next_recheck':'when official evidence or the planning context changes'}}})
        self.assertIn('research_budget_exhausted',message)
        self.assertIn('Authoritative budget reason.',message)
        self.assertIn('next recheck when official evidence or the planning context changes',message)
        self.assertNotIn('Fallback budget reason.',message)
        self.assertEqual(session['status'],'research_budget_exhausted')

        dependency,session=self.deferred_session({
            'decision':'need_evidence','reason':'Need a healthy export.',
            'hosted_context':{'status':'evidence_hold','trace_status':'unattributed_export'}})
        self.assertIn('waiting_evidence',dependency)
        self.assertIn('blocking dependency unattributed_export',dependency)
        self.assertEqual(session['status'],'waiting_evidence')

        operator,session=self.deferred_session({
            'decision':'manual_review','reason':'The runtime export faulted.',
            'hosted_context':{'status':'faulted_export'}})
        self.assertIn('manual_review_required',operator)
        self.assertIn('operator action required',operator)
        self.assertEqual(session['status'],'manual_review_required')

    def test_invalid_plan_gets_one_compact_correction_before_source_generation(self):
        state={'phase':'play_B','A':{'code':SOURCE,'strategy':{}},
            'B':{'code':SOURCE,'strategy':{},'live_hash':'live'}}
        deferred={'decision':'need_evidence','reason':'Need a measured unsafe-fire example.'}
        with tempfile.TemporaryDirectory() as folder,patch.object(loop,'STATE',Path(folder)),\
             patch.object(loop,'candidate_context',return_value='context'),patch.object(loop,'save_state'),\
             patch.object(loop,'log'),patch.object(loop,'diagnose',return_value=json.dumps(plan())) as diagnose,\
             patch.object(loop,'chat_json',return_value=deferred) as correction,\
             patch.object(fps_context,'planning_key',side_effect=['submitted-context','changed-context']) as key,\
             patch.object(loop,'chat_text') as implement:
            self.assertEqual(loop.improve_code(load(),'fps',state,'facts','PASS syntax: ok',force=True),(None,None))
        diagnose.assert_called_once();implement.assert_not_called();correction.assert_called_once()
        self.assertEqual(state['fps_planning']['context'],'submitted-context');key.assert_called_once()
        packet=json.loads(correction.call_args.args[2][1]['content'])
        self.assertIn('supplied measurement',packet['validation_error'])
        self.assertEqual(packet['named_function_source'],SOURCE.strip())
        self.assertEqual(state['fps_planning']['decision'],'need_evidence')
        self.assertEqual(json.loads(state['repair_diagnosis']['text'])['reason'],deferred['reason'])
        self.assertFalse(correction.call_args.kwargs['think'])

    def test_source_quote_correction_reuses_the_diagnosis_and_reaches_patching(self):
        book=seed('fps')
        state={'phase':'play_B','A':{'code':SOURCE,'strategy':book},
            'B':{'code':SOURCE,'strategy':book,'live_hash':'live'},
            'fps_baseline_evidence':fps_context.development(assessment())}
        abbreviated={**plan(),'source_quote':'return {...}'}
        fixed='def fight(o):\n    return {"fire": False}\n'
        with tempfile.TemporaryDirectory() as folder,patch.object(loop,'STATE',Path(folder)),patch.object(loop,'ROOT',Path(folder)),\
             patch.object(loop,'candidate_context',return_value='context'),patch.object(loop,'save_state'),\
             patch.object(loop,'log'),patch.object(loop,'diagnose',return_value=json.dumps(abbreviated)) as diagnose,\
             patch.object(loop,'chat_json',return_value=plan()) as correction,\
             patch.object(loop,'chat_text',return_value='```python\n'+fixed+'```') as implement,\
             patch.object(loop,'check',return_value=(True,'PASS syntax: ok')),patch.object(loop,'_passed_book',return_value=book):
            self.assertEqual(loop.improve_code(load(),'fps',state,'facts','PASS syntax: ok',force=True),(book,fixed))
        diagnose.assert_called_once();correction.assert_called_once();implement.assert_called_once()
        self.assertEqual(json.loads(state['repair_diagnosis']['text'])['source_quote'],plan()['source_quote'])
        packet=json.loads(correction.call_args.args[2][1]['content'])
        self.assertEqual(packet['measurements'],state['fps_baseline_evidence']['measurements'])
        self.assertIn('current condition exactly',packet['validation_error'])
        self.assertTrue(state['repair_diagnosis']['format_corrected'])

    def test_invalid_or_unavailable_correction_cannot_start_source_generation(self):
        invalid={**plan(),'source_quote':'return {...}'}
        for response in (invalid,OmlxTransportError('rate limited')):
            state={'phase':'play_B','A':{'code':SOURCE,'strategy':{}},
                'B':{'code':SOURCE,'strategy':{},'live_hash':'live'},
                'fps_baseline_evidence':fps_context.development(assessment())}
            kwargs={'side_effect':response} if isinstance(response,Exception) else {'return_value':response}
            with self.subTest(response=response),tempfile.TemporaryDirectory() as folder,patch.object(loop,'STATE',Path(folder)),\
                 patch.object(loop,'candidate_context',return_value='context'),patch.object(loop,'save_state'),\
                 patch.object(loop,'log'),patch.object(loop,'diagnose',return_value=json.dumps(invalid)) as diagnose,\
                 patch.object(loop,'chat_json',**kwargs) as correction,patch.object(loop,'chat_text') as implement:
                if isinstance(response,Exception):
                    with self.assertRaises(OmlxTransportError):
                        loop.improve_code(load(),'fps',state,'facts','PASS syntax: ok',force=True)
                    self.assertNotIn('generation_error',state)
                else:
                    self.assertEqual(loop.improve_code(load(),'fps',state,'facts','PASS syntax: ok',force=True),(None,None))
                    self.assertIn('Planning correction rejected',state['generation_error'])
                diagnose.assert_called_once();correction.assert_called_once();implement.assert_not_called()
                self.assertEqual(state['B']['code'],SOURCE)

    def test_validated_plan_reaches_source_generation(self):
        book=seed('fps')
        state={'phase':'play_B','A':{'code':SOURCE,'strategy':book},
            'B':{'code':SOURCE,'strategy':book,'live_hash':'live'},
            'fps_baseline_evidence':fps_context.development(assessment())}
        fixed='def fight(o):\n    return {"fire": False}\n'
        with tempfile.TemporaryDirectory() as folder,patch.object(loop,'STATE',Path(folder)),patch.object(loop,'ROOT',Path(folder)),\
             patch.object(loop,'candidate_context',return_value='context'),patch.object(loop,'save_state'),\
             patch.object(loop,'log'),patch.object(loop,'diagnose',return_value=json.dumps(plan())),\
             patch.object(loop,'chat_text',return_value='```python\n'+fixed+'```') as implement,\
             patch.object(loop,'check',return_value=(True,'PASS syntax: ok')),patch.object(loop,'_passed_book',return_value=book):
            self.assertEqual(loop.improve_code(load(),'fps',state,'facts','PASS syntax: ok',force=True),(book,fixed))
        implement.assert_called_once()
        self.assertIn('development:unsafe_fire',json.dumps(implement.call_args.args[2]))


if __name__=='__main__':unittest.main()
