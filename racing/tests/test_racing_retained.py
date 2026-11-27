import copy
import unittest
from unittest.mock import patch

from coach import fps_evaluation, loop, racing_driver, racing_retained
from tests.test_draft_upload import state_for


def fixture():
    state = state_for('racing')
    state['B']['last'] = {'match_id': 'current', 'seat': 3,
                          'training': {'status': 'verified', 'sha256': 'current-export'}}
    state['draft'] = {
        'strategy': {**state['B']['strategy'], 'name': 'old-trial'},
        'code': 'candidate', 'ready': True, 'source_match_id': 'previous',
        'experiment': {'lever': 'Driver.budget_deployment'},
    }
    state['draft']['id'] = loop.draft_id(state['draft'])
    state['session'] = {'id': 'scheduled', 'enabled': True}
    return state


class RetainedRacingTests(unittest.TestCase):
    def test_zero_changes_requires_baseline_to_reproduce_recorded_commands(self):
        state = fixture()
        facts = {'phases': {'race': {'active_calls': 10}}, 'baseline_action_mismatches': 0,
                 'recorded_active_actions': 10, 'changed_active_actions': 0}
        with patch.object(racing_driver, 'assess', return_value={'facts': facts}):
            state['racing_retained_review'] = racing_retained.measure(*racing_retained.inputs(state))
            self.assertEqual(racing_retained.current(state)['status'], 'no_effect')
            facts['baseline_action_mismatches'] = 1
            self.assertEqual(racing_retained.measure(*racing_retained.inputs(state))['status'], 'unavailable')

        new = copy.deepcopy(state)
        new['B']['last']['training']['sha256'] = 'replacement-export'
        self.assertEqual(racing_retained.current(new)['status'], 'pending')
        new['draft']['source_match_id'] = 'current'
        self.assertIsNone(racing_retained.current(new))
        state['draft']['strategy']['fuel_load_kg'] += 1
        self.assertIsNone(racing_retained.current(state))

    def test_scheduled_release_holds_no_effect_and_retries_missing_evidence(self):
        state = fixture()
        draft_id = state['draft']['id']
        with (patch.object(loop, 'recover_published_draft', return_value=False),
              patch.object(loop, 'save_state'),
              patch.object(racing_retained, 'refresh'),
              patch.object(loop, 'validate_release') as preflight):
            with self.assertRaises(fps_evaluation.EvidenceUnavailable):
                loop.upload_draft(None, 'racing', state, None, draft_id, request_id='scheduled')
            state['racing_retained_review'] = {'key': racing_retained.inputs(state)[0],
                'status': 'no_effect', 'reason': 'Zero changed commands'}
            self.assertFalse(loop.upload_draft(None, 'racing', state, None, draft_id, request_id='scheduled'))
            self.assertEqual(state['manual_result']['status'], 'retained_replay_hold')
            self.assertTrue(state['draft']['ready'])
            preflight.assert_not_called()
