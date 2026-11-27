import json
import unittest
from unittest.mock import patch

from coach import fps_context, loop, prompts, racing_workflow
from coach.config import load
from coach.strategies import seed
from tests.test_draft_upload import state_for


class PromptStageContractTests(unittest.TestCase):
    def test_racing_initial_checkpoint_can_defer_without_forcing_a_setup_change(self):
        book = seed('racing')
        messages = prompts.plan_messages('racing', book, 'No finished match yet.', 'init')
        request = messages[-1]['content']
        self.assertIn('Otherwise return {"decision":"need_evidence"', request)
        self.assertNotIn('Even if no cause is identified, change one lever', request)
        self.assertNotIn('never return the current best unchanged', request)
        with patch.object(loop, 'chat_json', return_value={
                'decision': 'need_evidence', 'reason': 'Need our first completed own-seat recording.'}), \
             patch.object(loop, 'chat_text') as retry:
            with self.assertRaises(racing_workflow.NoNewRacingExperiment) as held:
                loop.propose(load(), 'racing', book, 'No finished match yet.', 'init')
        self.assertEqual(held.exception.kind, 'need_evidence')
        retry.assert_not_called()

    def test_deferred_initial_checkpoint_is_saved_without_repeated_model_calls(self):
        state=state_for('racing');before=state['B'].copy()
        snapshot={'ours':{'rank':3,'rating':1200},'field_size':10}
        with patch.object(loop,'field_snapshot',return_value=snapshot),patch.object(loop,'write_plan',
                side_effect=racing_workflow.NoNewRacingExperiment('Need our first completed recording.')) as plan,\
             patch.object(loop,'save_state'),patch.object(loop,'log'):
            self.assertTrue(loop.ensure_checkpoint(load(),'racing',state,None))
            self.assertFalse(loop.ensure_checkpoint(load(),'racing',state,None))
        plan.assert_called_once()
        self.assertEqual(state['B'],before)
        self.assertFalse(state['plan_ready'])
        self.assertEqual(state['checkpoint']['decision'],'need_evidence')
        self.assertIn('first completed recording',state['checkpoint']['reason'])

    def test_book_prompt_does_not_require_inventing_a_second_match(self):
        for game in ('fps', 'racing'):
            with self.subTest(game=game):
                request = prompts.plan_messages(game, seed(game), 'One match is supplied.', 'loss')[-1]['content']
                self.assertIn('when comparable rows are supplied', request)
                self.assertIn('never invent a match', request)
                self.assertNotIn('Compare at least two matches', request)

    def test_fixture_repair_takes_priority_over_encounter_experiment_scope(self):
        messages = fps_context.lean(prompts.repair_edit_messages(
            {}, 'def fight(o):\n    return {}\n', 'FAIL recoil_alignment: incorrect compensation',
            'Repair the observed alignment failure.', 'encounter_entry priority headroom'))
        system = messages[0]['content']
        self.assertIn('with all functional checks passing', system)
        self.assertIn('During fixture repair, current FAIL checks take priority', system)
        self.assertIn('Return ONLY JSON: {"edits"', system)
        self.assertNotIn('this iteration must target that', system)

    def test_function_generation_has_one_helper_contract_with_and_without_peek_assets(self):
        source = 'def act(o):\n    return {}\n'
        diagnosis = json.dumps({'function': 'act', 'measurement': {'id': 'encounter:acquisition_steps'}})
        reply = ('```python\ndef act(o):\n    return _response(o)\n\n'
                 'def _response(o):\n    return {"move_forward": 1}\n```')
        for evidence in ('Measured current condition.', 'Measured current condition. fps_peek_zones.json'):
            with self.subTest(evidence=evidence):
                system = prompts.behavior_messages({}, source, evidence, 'PASS syntax: ok', diagnosis)[0]['content']
                self.assertIn('You may add up to two connected private helper functions', system)
                self.assertNotIn('whose names already exist. No full-file rewrite', system)
                revised = loop.apply_function_replacements(source, reply, allow_helpers=True)
                self.assertEqual(set(fps_context.changed_functions(source, revised)), {'act', '_response'})

    def test_closed_loop_metric_does_not_require_changing_historical_replay_actions(self):
        diagnosis = json.dumps({'function': 'act', 'measurement': {'id': 'map_navigation_arrival_steps'}})
        system = prompts.behavior_messages({}, 'def act(o): return {}', '', 'PASS syntax: ok', diagnosis)[0]['content']
        self.assertIn('Test the supplied planned measurement prediction', system)
        self.assertIn('a different permitted gain does not prove', system)
        self.assertIn('historical replay actions are identical', system)
        self.assertNotIn('A paired replay rejects identical action sequences', system)

    def test_utility_generation_preserves_the_same_protected_fight_contract_as_validation(self):
        diagnosis = json.dumps({'function': 'act', 'measurement': {'id': 'utility:protected_entries'}})
        system = prompts.behavior_messages({}, 'def act(o): return {}', '', 'PASS syntax: ok', diagnosis)[0]['content']
        self.assertIn('Preserve fight exactly', system)
        self.assertIn('same-source effect-disabled control', system)

    def test_racing_template_facts_are_not_claimed_for_revised_driver_methods(self):
        self.assertIn('If the current\n  Driver source has been revised', prompts.RACING_CARD)
        self.assertIn('inspect that exact source and its bound telemetry', prompts.RACING_CARD)

    def test_peek_catalog_loader_matches_the_numeric_submission_asset_contract(self):
        diagnosis = json.dumps({'function': 'act', 'measurement': {'id': 'map_navigation_arrival_steps'}})
        for filename in ('fps_peek_zones.json', 'weights/fps_peek_zones.npz'):
            with self.subTest(filename=filename):
                system = prompts.behavior_messages({}, 'def act(o): return {}', filename,
                                                   'PASS syntax: ok', diagnosis)[0]['content']
                self.assertIn('packaged as weights/fps_peek_zones.npz', system)
                self.assertIn('numpy.load(...,allow_pickle=False)', system)
                self.assertIn('numeric json_utf8 array bytes', system)
                self.assertIn('A local import inside a replacement function is allowed', system)
                self.assertNotIn('supplied as fps_peek_zones.json', system)
                self.assertNotIn('No full-file rewrite, imports,', system)


if __name__ == '__main__':
    unittest.main()
