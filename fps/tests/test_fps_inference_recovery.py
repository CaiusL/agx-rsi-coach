"""M4 bounded inference recovery on the normal FPS proposal path."""

import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import urllib.error

import pytest

from coach import fps_plan_workflow, omlx
from coach.omlx import (OmlxEmptyResponseError, OmlxMalformedJsonError, OmlxOutputBudgetError,
                        OmlxOutputExhaustedError, OmlxPromptBudgetError, OmlxServerError,
                        OmlxTruncatedOutputError)

pytestmark = pytest.mark.fps_archive


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def review_rows():
    return [
        {'round': 21, 'side': 'CT', 'exposed_opening': True},
        {'round': 22, 'side': 'CT', 'exposed_opening': True},
        {'round': 23, 'side': 'CT', 'exposed_opening': True},
    ]


def inference():
    return {'calls': 0, 'prompt_bytes': 0, 'input_tokens': 0, 'max_tokens': None,
            'max_tokens_policy': 'provider_default', 'max_tokens_omitted': 0,
            'seconds': 0.0, 'retry_tokens': 0, 'attempts': []}


class BoundedProposalTests(unittest.TestCase):
    def setUp(self):
        self.cfg = SimpleNamespace(omlx_url='local', omlx_model='test', omlx_key='',
                                   llm_provider='omlx')
        self.hosted = {'status': 'verified_runtime_observation', 'match_id': 'm1',
                       'trace_path': '/tmp/t.json',
                       'round_situation': {'rounds': [{'round': 22}]},
                       'peek_preaim_plan': {'hypothesis': 'peek'},
                       'match_review': {'map_id': 'borgo-r3-v54', 'own_live_rounds': review_rows()}}
        self.plan = {'tactical_schema': 4, 'map_profiles': {'borgo-r3-v54': {'expect_site': 'A'}}}
        self.choices = {'expect_site': ('A', 'B')}

    def bounded(self, inference_state=None):
        return fps_plan_workflow._bounded_raw(
            self.cfg, self.plan, self.choices, self.hosted, [], {}, None,
            inference_state if inference_state is not None else inference())

    def test_normal_compact_request_is_measured_and_classified(self):
        meter = inference()
        with patch.object(fps_plan_workflow, 'prompt_usage',
                          return_value={'prompt_bytes': 900, 'input_tokens': 220,
                                        'estimated_input_tokens': None}), \
                patch('coach.loop.chat_json', return_value={'decision': 'no_change', 'reason': 'ok'}) as model:
            raw = self.bounded(meter)
        self.assertEqual(raw, {'decision': 'no_change', 'reason': 'ok'})
        self.assertEqual(meter['calls'], 1)
        self.assertIsNone(meter['max_tokens'])
        self.assertEqual(meter['max_tokens_policy'], 'provider_default')
        self.assertEqual(meter['max_tokens_omitted'], 1)
        self.assertEqual(meter['input_tokens'], 220)
        self.assertEqual(meter['attempts'][0]['stage'], 'normal')
        self.assertEqual(meter['attempts'][0]['max_tokens_policy'], 'provider_default')
        self.assertIsNone(model.call_args.kwargs['max_tokens'])
        self.assertEqual(model.call_args.kwargs['think'], False)

    def test_output_budget_exhaustion_recovers_once_with_reduced_contract(self):
        meter = inference()
        exhausted = OmlxOutputExhaustedError(finish_reason='length',
                                             usage={'completion_tokens': 1000})
        with patch('coach.loop.chat_json', side_effect=[exhausted, {'decision': 'no_change', 'reason': 'ok'}]) as model:
            raw = self.bounded(meter)
        self.assertEqual(raw['decision'], 'no_change')
        self.assertEqual([call.kwargs['max_tokens'] for call in model.call_args_list], [None, 3000])
        self.assertEqual(meter['max_tokens'], 3000)
        self.assertEqual(meter['max_tokens_policy'], 'mixed')
        self.assertEqual(meter['max_tokens_omitted'], 1)
        self.assertIn('output allowance', model.call_args_list[1].args[2][-1]['content'])
        self.assertEqual([row['stage'] for row in meter['attempts']], ['normal', 'reduced_contract'])
        self.assertEqual(meter['calls'], 2)
        self.assertEqual(meter['retry_tokens'], 1000)
        self.assertEqual(meter['attempts'][0]['kind'], 'output_budget')

    def test_persistent_output_exhaustion_is_blocked_not_retried_forever(self):
        meter = inference()
        exhausted = OmlxOutputExhaustedError(finish_reason='length')
        with patch('coach.loop.chat_json', side_effect=exhausted) as model:
            with self.assertRaises(fps_plan_workflow._InferenceBlocked) as raised:
                self.bounded(meter)
        self.assertEqual(model.call_count, 2)
        self.assertEqual(raised.exception.kinds, ['output_budget', 'output_budget'])
        self.assertEqual(meter['calls'], 2)
        self.assertNotIn('fallback', meter)

    def large_hosted(self):
        hosted = dict(self.hosted)
        hosted['round_situation'] = {'rounds': [{'round': 20 + index, 'side': 'CT',
                                                 'first_visible_tick': index * 17}
                                                for index in range(120)]}
        hosted['peek_preaim_plan'] = {'rows': [{'round': index, 'yaw_error_deg': index / 3}
                                               for index in range(80)]}
        return hosted

    def test_input_overflow_compacts_optional_artifacts_and_retries_once(self):
        meter = inference()
        self.hosted = self.large_hosted()
        with patch('coach.loop.chat_json',
                   side_effect=[OmlxPromptBudgetError('context too long', remote=True),
                                {'decision': 'no_change', 'reason': 'ok'}]) as model:
            self.bounded(meter)
        packet = json.loads(model.call_args_list[0].args[2][1]['content'])
        recovered = json.loads(model.call_args_list[1].args[2][1]['content'])
        self.assertNotIn('omitted_for_prompt_budget', packet['hosted_context']['round_situation'])
        self.assertTrue(recovered['hosted_context']['round_situation']['omitted_for_prompt_budget'])
        self.assertLess(len(json.dumps(recovered).encode()), len(json.dumps(packet).encode()))
        self.assertEqual(meter['attempts'][1]['stage'], 'input_recovery')

    def test_transient_failure_retries_once_then_blocks(self):
        meter = inference()
        with patch('coach.loop.chat_json',
                   side_effect=[OmlxServerError('Model API HTTP 503: busy', status_code=503),
                                {'decision': 'no_change', 'reason': 'ok'}]) as model:
            self.bounded(meter)
        self.assertEqual([row['stage'] for row in meter['attempts']], ['normal', 'transient_retry'])
        self.assertEqual(meter['calls'], 2)

        persistent = inference()
        with patch('coach.loop.chat_json', side_effect=OmlxServerError('HTTP 503', status_code=503)) as model:
            with self.assertRaises(fps_plan_workflow._InferenceBlocked):
                self.bounded(persistent)
        self.assertEqual(model.call_count, 2)

    def test_oversized_prompt_is_compacted_before_the_first_call(self):
        meter = inference()
        self.hosted = self.large_hosted()
        # Exercise a budget the compact representation can actually satisfy.
        compact, _ = fps_plan_workflow._compact_prompt_evidence(self.hosted)
        def size(hosted):
            messages = fps_plan_workflow.fps_plan_messages(self.plan, self.choices, hosted, [], {}, None)
            return fps_plan_workflow.prompt_usage(self.cfg, self.cfg.omlx_model, messages)['prompt_bytes']
        limit = size(compact)
        self.assertLess(limit, size(self.hosted))
        with patch.object(fps_plan_workflow, 'PROMPT_BYTE_LIMIT', limit), \
                patch('coach.loop.chat_json', return_value={'decision': 'no_change', 'reason': 'ok'}) as model:
            self.bounded(meter)
        self.assertEqual(model.call_count, 1)
        self.assertLessEqual(meter['prompt_bytes'], limit)
        packet = json.loads(model.call_args.args[2][1]['content'])
        self.assertTrue(packet['hosted_context']['round_situation']['omitted_for_prompt_budget'])
        compaction = meter['prompt_compaction']
        self.assertIn('round_situation', compaction['omitted'])
        self.assertGreater(compaction['bytes_before'], compaction['bytes_after'])

    def test_compaction_cannot_bypass_a_hard_input_limit(self):
        meter = inference()
        self.hosted = self.large_hosted()
        with patch.object(fps_plan_workflow, 'PROMPT_BYTE_LIMIT', 2000), \
                patch('coach.loop.chat_json') as model:
            with self.assertRaises(fps_plan_workflow._InferenceBlocked):
                self.bounded(meter)
        model.assert_not_called()
        self.assertEqual(meter['calls'], 0)

    def test_mixed_transport_failures_are_bounded(self):
        meter = inference()
        with patch('coach.loop.chat_json', side_effect=[
                OmlxOutputExhaustedError(finish_reason='length'),
                omlx.OmlxConnectionError('connection reset')]) as model:
            with self.assertRaises(fps_plan_workflow._InferenceBlocked):
                self.bounded(meter)
        self.assertEqual(model.call_count, 2)
        self.assertEqual(meter['calls'], 2)

    def test_deterministic_fallback_satisfies_the_guided_contract(self):
        review = {'map_id': 'borgo-r3-v54', 'own_live_rounds': review_rows()}
        raw = fps_plan_workflow._fallback_target(self.choices, self.plan, 'borgo-r3-v54', review)
        self.assertEqual(raw['map_id'], 'borgo-r3-v54')
        self.assertEqual(raw['expect_site'], 'B')
        self.assertEqual(raw['evidence_rounds'], [21, 22, 23])
        self.assertEqual(fps_plan_workflow._guided_target(raw, review), [21, 22, 23])

    def test_fallback_is_absent_without_supported_rounds(self):
        review = {'map_id': 'borgo-r3-v54', 'own_live_rounds': [{'round': 21, 'side': 'CT'}]}
        self.assertIsNone(fps_plan_workflow._fallback_target(self.choices, self.plan, 'borgo-r3-v54', review))


class TypedProviderErrorTests(unittest.TestCase):
    def setUp(self):
        self.cfg = SimpleNamespace(llm_provider='omlx', llm_token_field='max_tokens',
                                   llm_send_sampling=False, llm_fallback_models=[],
                                   omlx_model='test')

    def complete(self, message, finish_reason, usage=None, max_tokens=100, think=False):
        response = {'choices': [{'message': message, 'finish_reason': finish_reason}],
                    'usage': usage or {}}
        with patch('coach.omlx.urllib.request.urlopen',
                   return_value=Response(json.dumps(response).encode())):
            return omlx._complete(
                'http://local', 'test', [], '', 30, max_tokens, None, think, '', cfg=self.cfg)

    def test_visible_output_exhaustion_is_typed(self):
        with self.assertRaises(OmlxOutputExhaustedError) as raised:
            self.complete({'content': ''}, 'length', {'completion_tokens': 100})
        self.assertEqual(raised.exception.kind, 'output_budget')
        self.assertTrue(raised.exception.retryable)

    def test_empty_answer_is_typed_separately(self):
        with self.assertRaises(OmlxEmptyResponseError) as raised:
            self.complete({'content': ''}, 'stop')
        self.assertEqual(raised.exception.kind, 'empty_response')

    def test_server_failure_is_retryable_and_typed(self):
        error = urllib.error.HTTPError('http://local', 503, 'busy', {}, io.BytesIO(b'busy'))
        with patch('coach.omlx.urllib.request.urlopen', side_effect=error):
            with self.assertRaises(OmlxServerError) as raised:
                omlx._complete('http://local', 'test', [], '', 30, 100,
                                                   None, False, '', cfg=self.cfg)
        self.assertEqual((raised.exception.kind, raised.exception.status_code), ('http_server', 503))
        self.assertTrue(raised.exception.retryable)

    def test_context_rejection_is_typed_for_any_label(self):
        detail = b'{"error":"maximum context length exceeded"}'
        error = urllib.error.HTTPError('http://local', 400, 'bad', {}, io.BytesIO(detail))
        with patch('coach.omlx.urllib.request.urlopen', side_effect=error):
            with self.assertRaises(OmlxPromptBudgetError) as raised:
                omlx._complete('http://local', 'test', [], '', 30, 100,
                                                   None, False, 'fps · tactical plan', cfg=self.cfg)
        self.assertEqual(raised.exception.kind, 'input_overflow')
        self.assertFalse(raised.exception.retryable)

    def test_malformed_and_truncated_json_are_distinct(self):
        with self.assertRaises(OmlxMalformedJsonError) as malformed:
            omlx._parse_json('{"a": }')
        self.assertEqual(malformed.exception.kind, 'malformed_json')
        with self.assertRaises(OmlxTruncatedOutputError) as truncated:
            omlx._parse_json('{"a": 1')
        self.assertEqual(truncated.exception.kind, 'truncated_output')


if __name__ == '__main__':
    unittest.main()
