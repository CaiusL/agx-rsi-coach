import errno
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import urllib.error

from coach import omlx,ui,loop,validation_policy
from coach.strategies import seed


class ModelTestIsolationTests(unittest.TestCase):
    def config(self):
        return SimpleNamespace(llm_token_field='max_tokens',llm_provider='omlx',llm_send_sampling=False)

    def test_unmocked_model_request_is_stopped_before_any_real_transport(self):
        with patch.object(omlx,'_trace'),self.assertRaisesRegex(AssertionError,'Unit tests must mock model transport'):
            omlx._complete('http://127.0.0.1:8000/v1','test-model',[],'',1,20,cfg=self.config())

    def test_oversized_racing_prefill_is_blocked_before_connecting(self):
        messages = [{'role':'user','content':'μ' * (omlx.RACING_PROMPT_BYTE_LIMIT//2+1)}]
        with patch.object(omlx,'_trace') as trace, patch.object(omlx,'_open_model_request') as network:
            with self.assertRaisesRegex(omlx.OmlxTransportError,'Racing prompt exceeds the local input budget'):
                omlx._complete('http://127.0.0.1:8000/v1','test-model',messages,'',1,20,
                               label='racing · diagnosis and strategy planning',cfg=self.config())
            network.assert_not_called()
            self.assertEqual(trace.call_args.args[0]['error_kind'],'prompt_budget')

    def test_unit_traces_are_outside_production_state_and_include_process_identity(self):
        production=Path(omlx.__file__).resolve().parents[1]/'state'
        self.assertFalse(omlx.TRACE.resolve().is_relative_to(production))
        with tempfile.TemporaryDirectory() as directory,patch.object(omlx,'TRACE',Path(directory)/'trace.jsonl'):
            omlx._trace({'event':'error','id':'synthetic','error':'unit failure'})
            row=json.loads(omlx.TRACE.read_text())
        self.assertEqual(row['pid'],os.getpid())

    def test_permission_denial_is_infrastructure_error_not_model_quality(self):
        for error in (PermissionError(errno.EPERM,'Operation not permitted'),
                      urllib.error.URLError(PermissionError(errno.EACCES,'Permission denied'))):
            with self.subTest(error=type(error).__name__),patch.object(omlx,'_trace') as trace,\
                 patch.object(omlx.urllib.request,'urlopen',side_effect=error) as network:
                with self.assertRaises(omlx.OmlxTransportError):
                    omlx._complete('http://127.0.0.1:8000/v1','test-model',[],'',1,20,cfg=self.config())
                network.assert_called_once()
                self.assertEqual(trace.call_args.args[0]['error_kind'],'permission_denied')
                self.assertIn('Local OS denied',trace.call_args.args[0]['error'])

    def test_only_explicit_test_annotation_is_excluded_from_live_calls(self):
        events=[{'id':'unit','event':'start','source':'coach','label':'fps · planning format correction','at':1},
                {'id':'unit','event':'error','error':'Operation not permitted','at':2},
                {'id':'real','event':'start','source':'coach','label':'fps · planning','at':3},
                {'id':'real','event':'error','error':'Actual service error','at':4},
                {'id':'unit','event':'annotation','source':'unit_test','note':'Confirmed synthetic fixture request'}]
        with patch.object(ui,'_tail',return_value='\n'.join(json.dumps(r) for r in events)),\
             patch.object(ui,'_decisions',return_value=[]):result=ui._reasoning()
        self.assertEqual([r['id'] for r in result],['real'])
        self.assertEqual(result[0]['state'],'error')

    def test_experimental_format_repair_does_not_reintroduce_gain_thresholds(self):
        source='def act(o):\n    return {}\n'
        plan={'decision':'implement','function':'act'}  # missing hypothesis exercises repair
        state={'A':{'code':source,'strategy':seed('fps')},'B':{'code':source,'strategy':seed('fps')}}
        cfg=SimpleNamespace(llm_provider='omlx',omlx_url='http://test.invalid/v1',omlx_model='test',omlx_key='')
        with tempfile.TemporaryDirectory() as directory,patch.object(loop,'STATE',Path(directory)),\
             patch.object(validation_policy,'mode',return_value='experimental'),\
             patch.object(loop,'candidate_context',return_value='test-context'),patch.object(loop,'save_state'),\
             patch.object(loop,'log'),patch.object(loop,'diagnose',return_value=json.dumps(plan)),\
             patch.object(loop,'chat_json',return_value={'decision':'no_change','reason':'Need a measured map route'}) as correction,\
             patch.object(loop,'chat_text',side_effect=AssertionError('Unexpected generation')),\
             patch('coach.hybrid_ml.enabled',return_value=False):
            result=loop.improve_code(cfg,'fps',state,'facts','PASS syntax: valid',force=True,max_attempts=1)
        self.assertEqual(result,(None,None))
        text=correction.call_args.args[2][0]['content']
        self.assertIn('numeric gain predictions are optional',text)
        self.assertNotIn('expected must exceed its minimum_gain',text)


if __name__=='__main__':unittest.main()
