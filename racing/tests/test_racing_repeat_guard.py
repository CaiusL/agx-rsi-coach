from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from coach import loop, racing_workflow
from coach.config import load
from coach.omlx import OmlxError, OmlxTransportError
from coach.strategies import seed


class RacingRepeatTests(unittest.TestCase):
    def setUp(self):
        self.base = seed('racing')
        self.base['preview'] = .18
        self.chosen = {**self.base, 'name': 'selected', 'preview': .2}
        self.code = 'current-wrapper'
        self.state = {'draft': {'id': 'selected-id', 'strategy': self.chosen, 'ready': True,
                                'code': self.code},
                      'session': {'enabled': True, 'source_match': 'played-match',
                                  'candidates': [{'id': 'selected-id', 'name': 'selected',
                                                  'book': self.chosen}],
                                  'functional_keys': [loop.functional_draft_key(
                                      {'strategy': self.chosen, 'code': self.code})]}}
        self.diagnosis = json.dumps({'comparison': 'played values', 'change': 'one lever',
                                     'hypothesis': 'test a measured gap'})
        self.enterContext(patch.object(loop, 'log'))
        self.enterContext(patch.object(loop, 'diagnose', return_value=self.diagnosis))
        self.enterContext(patch.object(loop.awareness, 'plan'))

    def propose(self, response):
        with patch.object(loop, 'chat_json', return_value=response):
            return loop.propose(load(), 'racing', self.base, 'facts',
                                live_code=self.code, proposal_state=self.state)

    def test_renamed_selected_setup_is_rejected_before_replay_and_packaging(self):
        renamed = {**self.chosen, 'name': 'new-name', 'thesis': 'Different wording',
                   'front_wing': float(self.chosen['front_wing'])}
        original = deepcopy(self.state)
        with patch.object(loop, 'chat_text', return_value=json.dumps(renamed)) as repair, patch.object(
                loop.training, 'check_replay') as replay, patch.object(loop.release, 'prepare') as package:
            with self.assertRaises(racing_workflow.NoNewRacingExperiment) as raised:
                self.propose(renamed)
        self.assertEqual(raised.exception.kind, 'duplicate_functional')
        self.assertEqual(repair.call_count, 2)
        self.assertEqual(self.state, original)
        replay.assert_not_called()
        package.assert_not_called()

    def test_repair_can_choose_a_distinct_supported_baseline_change(self):
        different = {**self.base, 'name': 'new-yaw', 'yaw_gain': .7}
        with patch.object(loop, 'chat_text', return_value=json.dumps(different)) as repair:
            selected = self.propose(self.chosen)
        self.assertEqual(selected['yaw_gain'], .7)
        self.assertEqual(selected['preview'], .18)
        repair.assert_called_once()
        self.assertIn('already the selected', repair.call_args.args[2][-1]['content'])

    def test_previous_wrapper_does_not_prevent_validating_the_repair(self):
        self.state['draft']['code'] = 'old-wrapper'
        self.state['session']['functional_keys'] = [loop.functional_draft_key(
            {'strategy': self.chosen, 'code': 'old-wrapper'})]
        self.assertEqual(self.propose(self.chosen)['preview'], .2)
        memory = racing_workflow.attempt_memory(self.state, self.base, self.code)
        self.assertFalse(memory['validated_session_experiments'][0]['validated_with_current_wrapper'])

    def test_memory_explains_selected_unplayed_change_and_numeric_history(self):
        memory = racing_workflow.attempt_memory(self.state, self.base, self.code)
        self.assertTrue(memory['selected']['unplayed'])
        self.assertEqual(memory['selected']['baseline_changes'],
                         {'preview': {'baseline': .18, 'candidate': .2}})
        self.state['draft']['ready'] = False
        history = {**self.chosen, 'front_wing': float(self.chosen['front_wing'])}
        self.state['session']['candidates'][0]['book'] = history
        self.state['session']['functional_keys'] = [loop.functional_draft_key(
            {'strategy': history, 'code': self.code})]
        self.assertTrue(racing_workflow.repeat_problem(self.state, self.chosen, self.code))

    def test_diagnosis_can_defer_before_generating_an_artifact(self):
        deferred = {'decision': 'need_evidence', 'reason': 'Need a live result for selected preview .2'}
        with patch.object(loop, 'diagnose', return_value=json.dumps(deferred)), patch.object(
                loop, 'chat_json') as generate:
            with self.assertRaises(racing_workflow.NoNewRacingExperiment) as raised:
                loop.propose(load(), 'racing', self.base, 'facts',
                             live_code=self.code, proposal_state=self.state)
        self.assertEqual(raised.exception.kind, 'need_evidence')
        generate.assert_not_called()

    def test_implemented_hypothesis_cannot_wait_on_an_unreleased_setup(self):
        selected=self.state['draft']
        selected['uploaded_id']=selected['id']
        self.state['racing_trial']={'status':'superseded','draft_id':'old'}
        memory=racing_workflow.attempt_memory(self.state,self.base,self.code)
        self.assertEqual(memory['selected']['setup']['preview'],.2)
        self.assertFalse(memory['selected']['unplayed'])
        wait={'decision':'need_evidence','evidence_source':'official_trial','awaiting_draft_id':'old'}
        self.assertTrue(racing_workflow.artifact_wait_issue(wait,memory))
        self.state['racing_trial']['status']='waiting_for_scope'
        memory=racing_workflow.attempt_memory(self.state,self.base,self.code)
        self.assertFalse(racing_workflow.artifact_wait_issue(wait,memory))
        self.assertTrue(racing_workflow.artifact_wait_issue({**wait,'awaiting_draft_id':'unknown'},memory))
        self.assertFalse(racing_workflow.artifact_wait_issue({**wait,'evidence_source':'local'},memory))

    def test_artifact_or_repair_can_defer_with_a_reason(self):
        deferred = {'decision': 'no_change', 'reason': 'Current evidence only supports the selected experiment'}
        with self.assertRaises(racing_workflow.NoNewRacingExperiment) as raised:
            self.propose(deferred)
        self.assertEqual(raised.exception.reason, deferred['reason'])
        with patch.object(loop, 'chat_text', return_value=json.dumps(deferred)):
            with self.assertRaises(racing_workflow.NoNewRacingExperiment):
                self.propose(self.chosen)

    def test_malformed_repair_and_provider_failure_keep_their_error_types(self):
        with patch.object(loop, 'chat_text', return_value='not JSON'):
            with self.assertRaises(OmlxError) as raised:
                self.propose(self.chosen)
        self.assertIn('malformed JSON', str(raised.exception))
        with patch.object(loop, 'chat_text', side_effect=OmlxTransportError('rate limit')):
            with self.assertRaises(OmlxTransportError):
                self.propose(self.chosen)
        with self.assertRaises(OmlxError):
            self.propose({'decision':'need_evidence', 'reason':''})


if __name__ == '__main__':
    unittest.main()
