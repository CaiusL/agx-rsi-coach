import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from coach import config,model_switch,omlx


class ModelSwitchTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name)
        for mocked in (patch.object(config,'ROOT',self.root),patch.object(model_switch,'STORE',self.root/'state'),patch.dict(os.environ,{},clear=True)):
            mocked.start();self.addCleanup(mocked.stop)
        (self.root/'.env').write_text('OMLX_MODEL=local-test\nOMLX_API_KEY=local-private\nQWEN_BASE_URL=https://example.invalid/v1\nQWEN_MODEL_1=qwen-test\nQWEN_MODEL_2=second-test\nQWEN_API_KEY=remote-private\n')

    def test_request_waits_for_coach_boundary_and_never_serializes_keys(self):
        request=model_switch.request('qwen','2')
        self.assertEqual(config.load().llm_provider,'omlx')
        self.assertEqual(model_switch.status()['pending']['id'],request['id'])
        updated=model_switch.apply_pending(config.load())
        self.assertEqual(updated.llm_provider,'qwen');self.assertEqual(updated.omlx_model,'second-test')
        self.assertEqual(updated.omlx_key,'remote-private');self.assertEqual(updated.llm_fallback_models,())
        text=json.dumps(model_switch.status())+'\n'+''.join(p.read_text() for p in (self.root/'state').glob('*.json'))
        self.assertNotIn('remote-private',text);self.assertNotIn('local-private',text)
        model_switch.request('omlx');local=model_switch.apply_pending(updated)
        self.assertEqual(local.omlx_model,'local-test');self.assertEqual(local.omlx_key,'local-private')

    def test_selection_rejects_missing_configuration_and_unknown_slots(self):
        for profile,slot in [('other','1'),('qwen','3')]:
            with self.assertRaises(ValueError):model_switch.request(profile,slot)
        (self.root/'.env').write_text('OMLX_MODEL=local-test\n')
        with self.assertRaises(ValueError):model_switch.request('qwen')
        self.assertFalse(model_switch.status()['options'][0]['configured'])

    def test_provider_payload_snapshot_and_thinking_fields(self):
        qwen=config.load(selection={'profile':'qwen','model_slot':'1'})
        payload=omlx.request_payload(qwen,qwen.omlx_model,[],100,{'top_k':20,'temperature':.3},True)
        self.assertTrue(payload['enable_thinking']);self.assertNotIn('chat_template_kwargs',payload);self.assertNotIn('top_k',payload)
        other=config.load(selection={'profile':'qwen','model_slot':'2'})
        self.assertNotIn('enable_thinking',omlx.request_payload(other,other.omlx_model,[],100,think=False))

    def test_experiment_profile_is_pinned_to_one_worker_match_and_selected_parent(self):
        from coach import continuous
        state={'A':{'last':{'match_id':'m1'}},'draft':{'id':'retained'}}
        target=self.root/'state/research/fps-provider-experiment.json'
        continuous.write(target,{'profile':'qwen','model_slot':'2','match_id':'m1','draft_id':'retained'})
        selected=continuous.experiment_provider(self.root/'state','fps',state)
        with config.worker_provider(selected):
            self.assertEqual(config.load().omlx_model,'second-test')
        self.assertEqual(config.load().omlx_model,'local-test')
        self.assertIsNone(continuous.experiment_provider(self.root/'state','racing',state))
        state['next_draft']={'id':'passed'}
        self.assertIsNone(continuous.experiment_provider(self.root/'state','fps',state))
        del state['next_draft']
        state['A']['last']['match_id']='m2'
        self.assertIsNone(continuous.experiment_provider(self.root/'state','fps',state))

    def test_invalid_pending_request_preserves_working_configuration(self):
        cfg=config.load()
        model_switch.write('model_provider_request.json',{'profile':'invalid','model_slot':'1','id':'invalid'})
        self.assertIs(model_switch.apply_pending(cfg),cfg)
        self.assertEqual(model_switch.status()['runtime']['status'],'error')

    def test_ui_and_release_service_can_recover_from_invalid_saved_provider(self):
        from coach import __main__ as cli, ui
        model_switch.request('qwen')
        selected = model_switch.apply_pending(config.load())
        (self.root/'.env').write_text('UI_TOKEN=test-ui-token\nAGX_API_KEY=test-agx\nOMLX_MODEL=local-test\n')
        with self.assertRaises(ValueError):
            config.load()
        service = model_switch.apply_pending(selected)
        self.assertEqual(service.llm_provider, 'unavailable')
        self.assertEqual(service.account_key('fps', 'A'), 'test-agx')
        self.assertEqual(service.ui_token, 'test-ui-token')
        with patch.object(cli, 'run_forever') as run:
            cli.main(['coach', 'run'])
            self.assertEqual(run.call_args.args[0].llm_provider, 'unavailable')
        with patch.object(ui, '_round_cache', {'at': 0, 'data': {}}), patch('coach.agx.Agx') as client:
            client.return_value.get.return_value = (200, {}, b'{}')
            self.assertIn('fps', ui._rounds())
        with patch.object(omlx.urllib.request, 'urlopen') as network:
            with self.assertRaises(omlx.OmlxTransportError):
                omlx.chat_text('', '', [])
            network.assert_not_called()
        model_switch.request('omlx')
        self.assertEqual(model_switch.apply_pending(service).omlx_model, 'local-test')


if __name__=='__main__':unittest.main()
