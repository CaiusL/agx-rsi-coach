import copy
import unittest
from unittest.mock import patch
from coach import fps_asset_transport as transport,fps_peek_zones,fps_evaluation,training,validate,series


class AssetTransportTests(unittest.TestCase):
    def state(self):
        state={'phase':'play_B','draft':{'ready':True,'code':'source','strategy':{'name':'chosen'}},
                'B':{'code':'played','strategy':{'name':'played'},'last':{'match_id':'match','training':{'status':'verified'}}},
                'session':{'status':'upload_failed'},'release_attempt':{'outcome':'failed'}}
        from coach.loop import draft_id
        state['draft']['id']=draft_id(state['draft']);return state

    def test_frozen_round_keeps_its_snapshot_and_packaging_repair_carries_forward(self):
        state=self.state();old=copy.deepcopy(state['draft'])
        parity={'calls':23,'changed_actions':0,'runtime_errors':[0,0],'regressions':[]}
        with patch.object(fps_peek_zones,'migrate_source',return_value='npz-source'),\
             patch.object(validate,'check',return_value=(True,'PASS functional')),\
             patch.object(training,'check_replay',return_value=(True,'PASS replay')),\
             patch.object(fps_evaluation,'assess',side_effect=[parity,{'ok':True}]),\
             patch.object(fps_evaluation,'report',return_value='PASS measured'),\
             patch.object(series,'stamp'):
            self.assertTrue(transport.refresh(state))
        self.assertEqual(state['draft'],old)
        self.assertEqual(state['next_draft']['code'],'npz-source')
        self.assertEqual(state['next_draft']['strategy'],old['strategy'])
        self.assertEqual(state['next_draft']['harness_revision']['recorded_action_parity_calls'],23)

    def test_changed_recorded_actions_do_not_claim_a_transport_only_refresh(self):
        state=self.state();original=copy.deepcopy(state)
        with patch.object(fps_peek_zones,'migrate_source',return_value='npz-source'),\
             patch.object(validate,'check',return_value=(True,'PASS')),\
             patch.object(training,'check_replay',return_value=(True,'PASS')),\
             patch.object(fps_evaluation,'assess',return_value={'calls':23,'changed_actions':1,'runtime_errors':[0,0],'regressions':[]}):
            with self.assertRaisesRegex(ValueError,'parity'):transport.refresh(state)
        self.assertEqual(state,original)
