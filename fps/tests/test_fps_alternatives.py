import unittest
from types import SimpleNamespace
from unittest.mock import patch
import json
import tempfile
from pathlib import Path

from coach import loop,fps_context
from coach.omlx import OmlxTransportError,OmlxError
from coach.config import load


SOURCE='def navigate(obs):\n    if obs.get("stalled"):\n        return {"move_right": .5}\n    return {}\n'
METRIC={'id':'latest:blocked_sustained_responses','metric':'blocked_sustained_responses',
        'baseline':2,'direction':'increase','minimum_gain':1,'opportunities':3,
        'diagnostic_examples':[{'round':4,'window':12,'motion':'stationary'}]}
DEFER={'decision':'need_evidence','reason':'The cue was processed; another awareness edit lacks evidence.',
       'function':'awareness','development_probe':{'status':'measured','acquired':5,'cases':8}}


class FpsAlternativeTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('coach.validation_policy.mode',return_value='strict'))
        self.cfg=SimpleNamespace(omlx_url='https://example.invalid',omlx_model='test',omlx_key='test')
        self.state={'fps_baseline_evidence':{'measurements':[METRIC]}}
        self.enterContext(patch.object(fps_context,'evidence',return_value='Latest match: 12 rounds without contact.'))

    def test_unsupported_cue_plan_can_select_a_measured_navigation_failure(self):
        plan={'decision':'implement','comparison':'2 sustained responses out of 3 opportunities.',
            'change':'Revise the stalled navigation condition.','hypothesis':'The current branch stops recovery too early.',
            'evidence':['A captured stationary window lasted 12 decisions.'],'plan':['Test that same window.'],
            'uncertainty':'A response audit does not prove escape; reject if next match stalls again.',
            'function':'navigate','source_quote':'if obs.get("stalled"):',
            'rejection_review':'The cue hypothesis was disproved; this targets a separate captured failure.',
            'measurement':{'id':METRIC['id'],'baseline':2,'expected':3}}
        with patch.object(loop,'chat_json',return_value=plan) as call:
            result=loop.reconsider_fps_plan(self.cfg,DEFER,SOURCE,{},self.state,'PASS navigation: preserved')
        self.assertEqual(result['decision'],'implement')
        self.assertEqual(result['measurement']['id'],METRIC['id'])
        self.assertEqual(result['alternative_review']['deferred_reason'],DEFER['reason'])
        call.assert_called_once();self.assertFalse(call.call_args.kwargs['think'])
        self.assertIn('stationary',call.call_args.args[2][1]['content'])

    def test_rejected_experiment_revises_existing_rationale_without_full_thinking_repeat(self):
        cfg=SimpleNamespace(llm_provider='qwen',omlx_model='deepseek-test',omlx_url='https://example.invalid',omlx_key='test')
        plan={'decision':'need_evidence','reason':'Need a geometry reproducer for the remaining failure.'}
        prior=json.dumps({'hypothesis':'A stale cue caused failure','measurement':{'baseline':341,'expected':320}})
        with patch.object(loop,'chat_text',return_value=json.dumps(plan)) as call:
            self.assertEqual(json.loads(loop.diagnose(cfg,'fps',[{'role':'user','content':'Actual verdict: cue updated, acquisition regressed.'}],
                prior_diagnosis=prior)),plan)
        self.assertFalse(call.call_args.kwargs['think'])
        self.assertIn('revise hypothesis after test',call.call_args.kwargs['label'])
        prompt='\n'.join(message['content'] for message in call.call_args.args[2])
        self.assertIn('Actual verdict: cue updated',prompt)
        self.assertIn(prior,prompt)

    def test_incomplete_diagnosis_gets_one_artifact_correction_then_still_requires_a_plan(self):
        incomplete={'decision':'implement','function':'navigate','hypothesis':'Recovery expires too soon.'}
        for reply,valid in (({'decision':'need_evidence','reason':'Need a route-completion reproducer.'},True),
                            ({'decision':'implement','change':'Try recovery.'},False)):
            with self.subTest(reply=reply),patch.object(loop,'chat_text',return_value=json.dumps(incomplete)),\
                 patch.object(loop,'chat_json',return_value=reply) as correct:
                if valid:
                    self.assertEqual(json.loads(loop.diagnose(self.cfg,'fps',[{'role':'user','content':'Actual rejection: no arrival gain.'}])),reply)
                else:
                    with self.assertRaisesRegex(OmlxError,'no actionable diagnosis'):
                        loop.diagnose(self.cfg,'fps',[{'role':'user','content':'Actual rejection: no arrival gain.'}])
                correct.assert_called_once()
                self.assertFalse(correct.call_args.kwargs['think'])
                self.assertIn('Actual rejection: no arrival gain.',str(correct.call_args.args[2]))
                self.assertIn('incomplete planning artifact correction',correct.call_args.kwargs['label'])

    def test_no_independent_headroom_does_not_create_another_model_call(self):
        with patch.object(loop,'chat_json') as call:
            result=loop.reconsider_fps_plan(self.cfg,DEFER,SOURCE,{}, {},'PASS syntax: preserved')
        self.assertIs(result,DEFER);call.assert_not_called()

    def test_an_unsupported_aim_hypothesis_can_check_a_different_domain(self):
        original={'decision':'need_evidence','reason':'This aiming change lacks evidence.',
                  'measurement':{'id':'latest:mean_aim_error_rad'}}
        answer={'decision':'need_evidence','reason':'Need geometry for the independent navigation window.'}
        with patch.object(loop,'chat_json',return_value=answer) as call:
            result=loop.reconsider_fps_plan(self.cfg,original,SOURCE,{},self.state,'PASS syntax: preserved')
        call.assert_called_once()
        self.assertEqual(result['alternative_review']['measurements'],[METRIC['id']])

    def test_function_call_notation_is_resolved_only_to_an_existing_function(self):
        plan={'decision':'implement','function':'navigate(obs)','source_quote':'if obs.get("stalled"):',
              'rejection_review':'A separate captured navigation failure.',
              'measurement':{'id':METRIC['id'],'baseline':2,'expected':3}}
        self.assertEqual(fps_context.validate_plan(plan,SOURCE,[METRIC]),'implement')
        self.assertEqual(plan['function'],'navigate')
        for invalid in (['navigate'],{'name':'navigate'}):
            with self.assertRaises(OmlxError):
                fps_context.validate_plan({**plan,'function':invalid},SOURCE,[METRIC])

    def test_missing_function_reference_gets_full_source_then_alternative_review(self):
        invalid={'decision':'implement','function':'missing_helper','source_quote':'if obs.get("stalled"):',
                 'measurement':{'id':METRIC['id'],'baseline':2,'expected':3}}
        corrected={'decision':'need_evidence','function':'awareness','reason':'The cue hypothesis is unsupported.'}
        alternative={'decision':'need_evidence','reason':'Need waypoint geometry for the measured navigation failure.'}
        state={'phase':'play_B','A':{'strategy':{},'code':SOURCE},
               'B':{'strategy':{},'code':SOURCE,'live_hash':'live'},
               'fps_baseline_evidence':{'measurements':[METRIC]}}
        state['_candidate_focus']={'match_id':'m','seat':1,
            'training':{'status':'verified','match_id':'m','seat':1,'sha256':'trace'}}
        cfg=load();state['fps_planning']={**DEFER,'planner':[cfg.llm_provider,cfg.omlx_model],
            'review_identity':fps_context.review_identity(state,SOURCE,{})}
        with tempfile.TemporaryDirectory() as folder,patch.object(loop,'STATE',Path(folder)),\
             patch.object(loop,'save_state'),patch.object(loop,'log'),\
             patch.object(loop,'diagnose',return_value=json.dumps(invalid)) as diagnose,\
             patch.object(loop,'chat_json',side_effect=[corrected,alternative]) as calls,\
             patch.object(loop,'chat_text') as generate:
            self.assertEqual(loop.improve_code(load(),'fps',state,'facts','PASS syntax: preserved',force=True),(None,None))
        self.assertEqual(calls.call_count,2);generate.assert_not_called()
        self.assertEqual(json.loads(diagnose.call_args.kwargs['prior_diagnosis'])['reason'],DEFER['reason'])
        packet=json.loads(calls.call_args_list[0].args[2][1]['content'])
        self.assertIsNone(packet['named_function_source'])
        self.assertEqual(packet['current_agent_source'],SOURCE)
        self.assertIn('alternative measured hypothesis',calls.call_args_list[1].kwargs['label'])
        self.assertEqual(state['fps_planning']['reason'],alternative['reason'])
        self.assertEqual(state['A']['code'],SOURCE)

    def test_other_measured_aim_headroom_is_not_hidden_by_the_cue_deferral(self):
        target={'id':'latest:mean_aim_error_rad','metric':'mean_aim_error_rad','baseline':.046,
                'direction':'decrease','minimum_gain':.001,'strict':True}
        plan={'decision':'implement','comparison':'Aim error is .046 radians.',
            'change':'Investigate camera control during the captured navigation branch.',
            'hypothesis':'The current navigation branch may control the camera before contact.',
            'function':'navigate','source_quote':'if obs.get("stalled"):',
            'rejection_review':'Cue refresh already works; use the measured angular-control opportunity.',
            'measurement':{'id':target['id'],'baseline':.046,'expected':.044}}
        with patch.object(loop,'chat_json',return_value=plan):
            result=loop.reconsider_fps_plan(self.cfg,DEFER,SOURCE,{},
                {'fps_baseline_evidence':{'measurements':[target]}},'PASS syntax: preserved')
        self.assertEqual(result['decision'],'implement')
        self.assertEqual(result['measurement']['id'],target['id'])

    def test_alternative_can_still_defer_and_is_not_forced_into_source_generation(self):
        deferred={'decision':'need_evidence','reason':'Need the upcoming waypoint geometry for the stalled window.'}
        with patch.object(loop,'chat_json',return_value=deferred) as call:
            result=loop.reconsider_fps_plan(self.cfg,DEFER,SOURCE,{},self.state,'PASS syntax: preserved')
        self.assertEqual(result['decision'],'need_evidence');call.assert_called_once()
        self.assertEqual(result['reason'],deferred['reason'])

    def test_fictitious_alternative_measurement_is_not_accepted(self):
        invalid={'decision':'implement','function':'navigate','source_quote':'if obs.get("stalled"):',
            'comparison':'2 responses out of 3 opportunities.','change':'Revise the observed stalled branch.',
            'hypothesis':'A separate failure window has navigation headroom.',
            'rejection_review':'This is separate from the unsupported cue hypothesis.',
            'measurement':{'id':'invented','baseline':2,'expected':3}}
        with patch.object(loop,'chat_json',return_value=invalid):
            result=loop.reconsider_fps_plan(self.cfg,DEFER,SOURCE,{},self.state,'PASS syntax: preserved')
        self.assertEqual(result['decision'],'need_evidence')
        self.assertEqual(result['alternative_review']['status'],'unsupported')
        self.assertIn('supplied measurement',result['alternative_review']['reason'])

    def test_provider_failure_retains_infrastructure_retry(self):
        with patch.object(loop,'chat_json',side_effect=OmlxTransportError('rate limit')):
            with self.assertRaises(OmlxTransportError):
                loop.reconsider_fps_plan(self.cfg,DEFER,SOURCE,{},self.state,'PASS syntax: preserved')

    def test_baseline_navigation_headroom_keeps_its_actual_failure_examples(self):
        audit={'traces':[{'trace':'latest','split':'development',
            'baseline':{'blocked_sustained_responses':2},'quality':{'baseline':{}},
            'opportunities':{'blocked_responses':3},'blocked_examples':METRIC['diagnostic_examples']}]}
        measured=fps_context.development(audit)['measurements'][0]
        self.assertEqual(measured['baseline'],2)
        self.assertEqual(measured['opportunities'],3)
        self.assertEqual(measured['diagnostic_examples'],METRIC['diagnostic_examples'])


if __name__=='__main__':unittest.main()
