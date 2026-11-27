import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from coach import config, omlx, loop


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class ModelOutputBudgetTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        env = root / '.env'
        env.write_text('LLM_PROVIDER=qwen\nLLM_BASE_URL=https://example.invalid/v1\n'
                       'LLM_MODEL=deepseek-v4.1-flash-1017\nLLM_API_KEY=test-only\n')
        self.cfg = config.load(env)
        self.enterContext(patch.object(loop,'STATE',root))
        self.enterContext(patch.object(omlx, 'load', return_value=self.cfg))
        self.trace = self.enterContext(patch.object(omlx, '_trace'))

    def complete(self, message, finish_reason, usage, think=False):
        response = {'choices':[{'message':message, 'finish_reason':finish_reason}], 'usage':usage}
        with patch.object(omlx.urllib.request, 'urlopen', return_value=Response(json.dumps(response).encode())):
            return omlx.chat_text(self.cfg.omlx_url, self.cfg.omlx_model, [], self.cfg.omlx_key,
                                  max_tokens=100, think=think)

    def test_aliyun_deepseek_obeys_both_requested_thinking_modes(self):
        for enabled in (True, False):
            payload = omlx.request_payload(self.cfg, self.cfg.omlx_model, [], 100, think=enabled)
            self.assertIs(payload['enable_thinking'], enabled)
        self.cfg.llm_provider = 'openai_compatible'
        self.assertNotIn('enable_thinking', omlx.request_payload(
            self.cfg, self.cfg.omlx_model, [], 100, think=False))

    def test_local_inkling_uses_its_own_control_for_short_calls(self):
        self.cfg.llm_provider = 'omlx'
        for model in ('Inkling-2-Mini-oQ4e-mtp', 'mlx-community/Inkling-2-Mini',
                      'mlx-community--Inkling-2-Mini'):
            with self.subTest(model=model):
                short = omlx.request_payload(self.cfg, model, [], 600, think=False)
                self.assertEqual(short['max_tokens'], 600)
                self.assertEqual(short['chat_template_kwargs'], {'reasoning_effort': 'minimal'})
                full = omlx.request_payload(self.cfg, model, [], None, think=True)
                self.assertNotIn('max_tokens', full)
                self.assertEqual(full['chat_template_kwargs'], {'enable_thinking': True})
        qwen = omlx.request_payload(self.cfg, 'Qwen3.8-27B-4bit', [], 600, think=False)
        self.assertEqual(qwen['chat_template_kwargs'], {'enable_thinking': False})

    def test_provider_default_allowance_omits_the_limit_and_handles_long_reasoning(self):
        response={'choices':[{'message':{'content':'{"ok":true}','reasoning_content':'analysis'},
            'finish_reason':'stop'}],'usage':{'completion_tokens_details':{'reasoning_tokens':12000}}}
        with patch.object(omlx.urllib.request,'urlopen',return_value=Response(json.dumps(response).encode())) as request:
            result=omlx.chat_text(self.cfg.omlx_url,self.cfg.omlx_model,[],max_tokens=None,think=True)
        payload=json.loads(request.call_args.args[0].data)
        self.assertNotIn('max_tokens',payload)
        self.assertNotIn('max_completion_tokens',payload)
        self.assertNotIn('thinking_budget',payload)
        self.assertTrue(payload['enable_thinking'])
        self.assertTrue(omlx._parse_json(result)['ok'])

    def test_racing_diagnosis_uses_provider_allowance_and_remains_thinking_enabled(self):
        answer={'comparison':'Damage at lap 3; fuel remained.','change':'One source-grounded lever.',
            'hypothesis':'Less instability may help completion.','evidence':['Reported damage retirement'],
            'plan':['Test compatibility and classified completion next match.'],'uncertainty':'No counterfactual damage simulator.'}
        with patch.object(loop,'chat_text',return_value=json.dumps(answer)) as request:
            result=json.loads(loop.diagnose(self.cfg,'racing',[{'role':'user','content':'latest observed DNF'}]))
        self.assertEqual(result,answer)
        self.assertIsNone(request.call_args.kwargs['max_tokens'])
        self.assertTrue(request.call_args.kwargs['think'])
        self.assertGreater(request.call_args.kwargs['timeout'],150)

    def test_local_racing_diagnosis_caps_generation_and_summarizes_partial_reasoning(self):
        self.cfg.llm_provider='omlx'
        signal=omlx.OmlxOutputBudgetError('μ'*2000,finish_reason='length')
        deferred={'decision':'need_evidence','reason':'Need a same-track control replay.'}
        with patch.object(loop,'chat_text',side_effect=signal) as analyze,patch.object(
                loop,'chat_json',return_value=deferred) as summarize:
            result=json.loads(loop.diagnose(self.cfg,'racing',[{'role':'user','content':'current race'}]))
        self.assertEqual(result,deferred)
        self.assertTrue(analyze.call_args.kwargs['think'])
        self.assertEqual(analyze.call_args.kwargs['max_tokens'],3072)
        summary=summarize.call_args.args[2][-1]['content'].split('\n',1)[1]
        self.assertEqual(len(summary.encode()),3000)

    def test_racing_diagnosis_accepts_short_comparison_points(self):
        answer = {'comparison':['Our third crossing was 413.72 s.', 'The winner finished at 411.91 s.'],
                  'change':'Shorten one exit cap.', 'hypothesis':'Earlier throttle may recover time.',
                  'evidence':['Parkland replay.'], 'plan':['Check changed controls and four clean laps.'],
                  'uncertainty':'Traffic may change the gain.'}
        with patch.object(loop, 'chat_text', return_value=json.dumps(answer)):
            result = json.loads(loop.diagnose(self.cfg, 'racing', [{'role':'user','content':'Parkland'}]))
        self.assertEqual(result, {**answer, 'comparison':' '.join(answer['comparison'])})

    def test_planning_stage_supersedes_embedded_formats_and_does_not_invent_comparisons(self):
        deferred={'decision':'need_evidence','reason':'Need another comparable observation.'}
        for game in ('fps','racing'):
            with self.subTest(game=game),patch.object(loop,'chat_text',return_value=json.dumps(deferred)) as request:
                loop.diagnose(self.cfg,game,[{'role':'user','content':'Later output format: strategy and experiment.'}])
                messages=request.call_args.args[2]
                self.assertIn('DIAGNOSIS STAGE ONLY',messages[0]['content'])
                self.assertIn('implementation',messages[0]['content'])
                content='\n'.join(row['content'] for row in messages)
                self.assertIn('Never invent a second row',content)
                self.assertNotIn('Compare two actual evidence rows with their measured numbers',content)
                if game=='racing':self.assertIn('explicitly mark missing conditions or comparisons unknown',content)

    def test_racing_long_wait_still_respects_the_release_deadline(self):
        from datetime import datetime,timedelta,timezone
        (loop.STATE/'racing.json').write_text(json.dumps({'session':{'enabled':True,
            'model_stop_at':(datetime.now(timezone.utc)+timedelta(seconds=40)).isoformat()}}))
        with patch.object(loop,'chat_text',return_value='{"decision":"no_change","reason":"Need a new observed match."}') as request:
            loop.diagnose(self.cfg,'racing',[{'role':'user','content':'latest evidence'}])
        self.assertGreater(request.call_args.kwargs['timeout'],1)
        self.assertLessEqual(request.call_args.kwargs['timeout'],35)

    def test_fps_comprehensive_reasoning_omits_output_cap_and_can_finish_after_submission(self):
        (loop.STATE/'fps.json').write_text(json.dumps({'session':{'enabled':True,'continuous_work':True,
            'model_stop_at':'2026-01-01T00:00:00Z'}}))
        with patch.object(loop,'chat_text',return_value='{"decision":"no_change","reason":"Need another played observation."}') as request:
            loop.diagnose(self.cfg,'fps',[{'role':'user','content':'latest evidence'}])
        self.assertIsNone(request.call_args.kwargs['max_tokens'])
        self.assertTrue(request.call_args.kwargs['think'])
        self.assertEqual(request.call_args.kwargs['timeout'],600)

    def test_reasoning_only_budget_exhaustion_is_infrastructure_failure(self):
        for finish_reason in ('length', None):
            with self.subTest(finish_reason=finish_reason), self.assertRaisesRegex(
                    omlx.OmlxTransportError, 'output budget') as raised:
                self.complete({'content':None, 'reasoning_content':'analysis'},
                              finish_reason, {'completion_tokens':100,
                                  'completion_tokens_details':{'reasoning_tokens':100}}, think=True)
            event = self.trace.call_args.args[0]
            self.assertEqual(event['event'], 'error')
            self.assertEqual(event['finish_reason'], finish_reason)
            self.assertEqual(event['content_chars'], 0)
            self.assertTrue(event['reasoning_recovery_available'])
            self.assertIsInstance(raised.exception,omlx.OmlxOutputBudgetError)
            self.assertEqual(raised.exception.reasoning,'analysis')

    def test_missing_reasoning_or_direct_answer_calls_do_not_offer_recovery(self):
        for message,think in [({'content':''},True),
                              ({'content':None,'reasoning_content':'unexpected analysis'},False)]:
            with self.subTest(think=think),self.assertRaises(omlx.OmlxTransportError) as raised:
                self.complete(message,'length',{'completion_tokens':100},think=think)
            self.assertNotIsInstance(raised.exception,omlx.OmlxOutputBudgetError)
            self.assertFalse(self.trace.call_args.args[0]['reasoning_recovery_available'])

    def test_empty_provider_answer_is_an_infrastructure_failure(self):
        with self.assertRaisesRegex(omlx.OmlxTransportError, 'no visible answer'):
            self.complete({'content':''}, 'stop', {'completion_tokens':0})
        self.assertEqual(self.trace.call_args.args[0]['event'], 'error')

    def test_valid_visible_text_preserves_reasoning_and_finish_metadata(self):
        result = self.complete({'content':'{"decision":"no_change"}',
                                'reasoning_content':'Tentative: {"decision":"implement"}'}, 'stop',
                               {'completion_tokens':50,
                                'completion_tokens_details':{'reasoning_tokens':20}}, think=True)
        self.assertEqual(omlx._parse_json(result), {'decision':'no_change'})
        event = self.trace.call_args.args[0]
        self.assertEqual((event['event'], event['finish_reason']), ('done', 'stop'))
        self.assertEqual(event['content'], '{"decision":"no_change"}')

    def test_diagnosis_summarizes_budget_artifact_once_with_current_evidence(self):
        # Even JSON found inside truncated analysis must pass the summary stage.
        reasoning='{"decision":"implement","hypothesis":"UNVERIFIED_ANALYSIS"}'
        signal=omlx.OmlxOutputBudgetError(reasoning,finish_reason='length')
        deferred={'decision':'need_evidence','reason':'Need a legal observation demonstrating the suspected gap.'}
        with patch.object(loop,'chat_text',side_effect=signal) as analyze,patch.object(
                loop,'chat_json',return_value=deferred) as summarize:
            result=json.loads(loop.diagnose(self.cfg,'fps',[{'role':'user','content':'CURRENT_SOURCE_EVIDENCE'}]))
        self.assertEqual(result,deferred)
        analyze.assert_called_once();summarize.assert_called_once()
        messages=summarize.call_args.args[2]
        self.assertIn('CURRENT_SOURCE_EVIDENCE',json.dumps(messages))
        self.assertIn(reasoning,messages[-1]['content'])
        self.assertIn('verify it against the current source/evidence',messages[-1]['content'])
        self.assertFalse(summarize.call_args.kwargs['think'])

    def test_other_infrastructure_errors_do_not_trigger_a_summary(self):
        for error in ('Model API HTTP 503','Model exhausted its output budget without reasoning'):
            with self.subTest(error=error),patch.object(
                    loop,'chat_text',side_effect=omlx.OmlxTransportError(error)) as analyze,patch.object(
                    loop,'chat_json') as summarize:
                with self.assertRaises(omlx.OmlxTransportError):
                    loop.diagnose(self.cfg,'fps',[{'role':'user','content':'evidence'}])
                analyze.assert_called_once();summarize.assert_not_called()

    def test_failed_summary_does_not_repeat_full_reasoning(self):
        with patch.object(loop,'chat_text',side_effect=omlx.OmlxOutputBudgetError('unfinished analysis')) as analyze,\
             patch.object(loop,'chat_json',side_effect=omlx.OmlxTransportError('summary timed out')) as summarize:
            with self.assertRaises(omlx.OmlxTransportError):
                loop.diagnose(self.cfg,'fps',[{'role':'user','content':'evidence'}])
        analyze.assert_called_once();summarize.assert_called_once()
