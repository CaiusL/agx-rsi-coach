from copy import deepcopy
from http.client import IncompleteRead
from threading import Event
import unittest
from unittest.mock import patch

from coach import loop, ui
from coach.strategies import seed


class RoundStatusTests(unittest.TestCase):
    def test_board_round_cache_returns_while_agx_is_blocked(self):
        started, release = Event(), Event()
        cached = {"racing": {"round_state": "waiting"}}

        def interrupted_response(*_):
            started.set()
            release.wait(2)
            raise IncompleteRead(b"partial")

        with patch.object(ui, "_round_cache", {"at": 0, "data": cached}), \
             patch.object(ui, "_round_refresh", None), patch.object(ui, "load_service"), \
             patch("coach.agx.Agx") as client:
            client.return_value.get.side_effect = interrupted_response
            try:
                self.assertEqual(ui._rounds(background=True), cached)
                self.assertTrue(started.wait(2))
                worker = ui._round_refresh
                self.assertEqual(ui._rounds(background=True), cached)
                self.assertIs(ui._round_refresh, worker)
            finally:
                release.set()
                ui._round_refresh.join(2)
            self.assertIn("IncompleteRead", ui._rounds(background=True)["racing"]["error"])


class AttemptStatusTests(unittest.TestCase):
    def state(self, status='no_candidate'):
        draft = {'strategy':seed('racing'), 'code':'validated-wrapper', 'ready':True,
                 'series_version':14, 'revision':52}
        draft['id'] = loop.draft_id(draft)
        return {'draft':draft, 'manual_result':{
            'game':'racing', 'status':status, 'draft_id':draft['id'],
            'blockers':['duplicate_functional'], 'candidate_ready':True}}

    def test_legacy_repeat_names_the_ready_selected_revision_without_mutating_state(self):
        state = self.state()
        original = deepcopy(state)
        result = ui.manual_result_view(state, 'racing')
        self.assertEqual(result['status'], 'duplicate_skipped')
        self.assertEqual(result['retained_draft']['series_version'], 14)
        self.assertTrue(result['retained_draft']['ready'])
        self.assertFalse(result['retained_draft']['uploaded'])
        self.assertEqual(result['blockers'], ['duplicate_functional'])
        self.assertEqual(state, original)

    def test_explicit_defer_uses_current_draft_publication_status(self):
        state = self.state('waiting_evidence')
        state['draft']['uploaded_id'] = state['draft']['id']
        state['manual_result']['reason'] = 'Need a new played match to evaluate this hypothesis.'
        result = ui.manual_result_view(state, 'racing')
        self.assertTrue(result['retained_draft']['uploaded'])
        self.assertEqual(result['reason'], state['manual_result']['reason'])

    def test_recovered_draft_uses_matching_ledger_and_completed_receipt(self):
        state = self.state()
        draft = state['draft']
        draft.pop('series_version'); draft.pop('revision')
        draft['uploaded_id'] = draft['id']
        state['counted_series'] = {'releases':[{'draft_id':draft['id'], 'version':62}]}
        state['release_attempt'] = {'game':'racing', 'draft_id':draft['id'], 'stage':'published',
                                    'outcome':'complete', 'platform_number':96}
        original = deepcopy(state)
        retained = ui.manual_result_view(state, 'racing')['retained_draft']
        self.assertEqual((retained['series_version'], retained['platform_number'], retained['revision']), (62, 96, None))
        self.assertEqual(state, original)
        for key, value in [('draft_id','stale'), ('game','fps'), ('stage','publishing'),
                           ('outcome','uncertain'), ('platform_number',None)]:
            changed = deepcopy(state); changed['release_attempt'][key] = value
            self.assertIsNone(ui.manual_result_view(changed, 'racing')['retained_draft']['platform_number'])
        state['draft'].pop('uploaded_id')
        self.assertIsNone(ui.manual_result_view(state, 'racing')['retained_draft']['platform_number'])

    def test_missing_numbers_are_not_invented(self):
        state = self.state()
        state['draft'].pop('series_version'); state['draft'].pop('revision')
        retained = ui.manual_result_view(state, 'racing')['retained_draft']
        self.assertIsNone(retained['series_version'])
        self.assertIsNone(retained['revision'])
        self.assertIsNone(retained['platform_number'])

    def test_actual_validation_failure_keeps_its_blocker(self):
        state = self.state()
        state['manual_result']['blockers'].append('recorded_inputs')
        result = ui.manual_result_view(state, 'racing')
        self.assertEqual(result['status'], 'no_candidate')
        self.assertEqual(result['blockers'], ['duplicate_functional','recorded_inputs'])
        self.assertEqual(result['retained_draft']['series_version'],14)

    def test_rejected_fps_attempt_keeps_published_version_and_its_own_verdict_separate(self):
        draft={'strategy':seed('fps'),'code':'published policy','ready':True,
               'series_version':9,'revision':10}
        draft['id']=draft['uploaded_id']=loop.draft_id(draft)
        failure={'functional_passed':54,'functional_total':54,'offline_passed':False,
                 'near_cue_acquisition_steps':{'baseline':341,'candidate':769}}
        state={'draft':draft,'manual_result':{'game':'fps','status':'no_candidate',
            'draft_id':draft['id'],'blockers':['offline_experiment'],
            'candidate_source':'state/candidates/fps/rejected.py','validation_breakdown':failure}}
        original=deepcopy(state)
        result=ui.manual_result_view(state,'fps')
        self.assertEqual(result['status'],'no_candidate')
        self.assertEqual(result['validation_breakdown'],failure)
        self.assertEqual(result['candidate_source'],'state/candidates/fps/rejected.py')
        self.assertTrue(result['retained_draft']['uploaded'])
        self.assertEqual(result['retained_draft']['series_version'],9)
        self.assertEqual(state,original)

    def test_verified_fps_replay_on_new_runtime_shows_hold_and_blocks_legacy_draft(self):
        draft = {'strategy': seed('fps'), 'code': 'old policy', 'ready': True, 'series_version': 26}
        draft['id'] = loop.draft_id(draft)
        hosted = {'status': 'awaiting_played_evidence', 'trace_status': 'unattributed_export',
                  'match_id': 'played-match', 'version_id': '6d1763ec-new', 'source_hash': 'new-zip', 'sha256': 'trace'}
        state = {'draft': draft, 'phase': 'play_B', 'A': {'agent_id': 'fps-agent'},
                 'B': {'last': {'match_id': 'played-match', 'training': {'status': 'verified', 'sha256': 'trace'}}},
                 'fps_planning': {'hosted_context': hosted},
                 'manual_result': {'game': 'fps', 'status': 'waiting_evidence', 'draft_id': draft['id']}}
        original = deepcopy(state)
        pin = {'agx_version_id': 'e7d15edf-old', 'bundle_sha256': 'old-zip'}
        with patch('coach.fps_plan.protected_runtime_pin', return_value=pin):
            result = ui.manual_result_view(state, 'fps')
        self.assertEqual(result['status'], 'waiting_runtime')
        self.assertIn('6d1763ec', result['reason'])
        self.assertIn('e7d15edf', result['reason'])
        self.assertEqual(result['retained_draft']['series_version'], 26)
        self.assertIn('predates', result['retained_draft']['release_blocker'])
        self.assertEqual(ui.draft_view(state)['release_blocker'], result['retained_draft']['release_blocker'])
        self.assertEqual(state, original)

    def test_fresh_fps_export_replaces_a_stale_runtime_wait(self):
        pin = {'agx_version_id': 'protected-version', 'bundle_sha256': 'a' * 64}
        focus = {'match_id': 'new-match', 'status': 'succeeded', 'seat': 3}
        state = {'phase': 'play_B', 'A': {'agent_id': 'fps-agent'}, 'B': {'last': focus},
                 'fps_planning': {'hosted_context': {'match_id': 'previous-match'}},
                 'manual_result': {'game': 'fps', 'status': 'waiting_evidence', 'reason': 'Previous round'}}
        with patch('coach.fps_plan.protected_runtime_pin', return_value=pin):
            pending = ui.manual_result_view(state, 'fps')
            self.assertIn('latest FPS match', pending['reason'])
            focus['training'] = {'game': 'fps', 'status': 'verified', 'match_id': 'new-match', 'seat': 3,
                                 'version_id': pin['agx_version_id'], 'source_hash': pin['bundle_sha256']}
            ready = ui.manual_result_view(state, 'fps')
            self.assertEqual(ready['status'], 'evidence_ready')
            self.assertIn('ready for research', ready['reason'])
            focus['training']['counts'] = {'fault_calls': 1}
            self.assertEqual(ui.manual_result_view(state, 'fps')['status'], 'waiting_runtime')
        self.assertEqual(state['manual_result']['reason'], 'Previous round')

    def test_stale_unready_or_modified_draft_cannot_claim_a_ready_revision(self):
        cases = []
        stale = self.state()
        stale['manual_result']['draft_id'] = 'older-selected-draft'
        cases.append(stale)
        unready = self.state()
        unready['draft']['ready'] = False
        cases.append(unready)
        modified = self.state()
        modified['draft']['code'] = 'unvalidated-change'
        cases.append(modified)
        for state in cases:
            with self.subTest(state=state):
                result = ui.manual_result_view(state, 'racing')
                self.assertEqual(result['status'], 'no_candidate')
                self.assertNotIn('retained_draft', result)

    def test_published_draft_keeps_latency_tradeoff_visible(self):
        state={'draft':{'strategy':{'name':'experiment'},'code':'def act(o): return {}',
            'behavior_assessment':{'near_cue_comparison':{
                'selection_status':'coverage_gain_with_latency_tradeoffs',
                'latency_tradeoff_accepted':True,'worst_delay_seconds':1.0,'views':['full audit']}}}}
        view=ui.draft_view(state)
        self.assertEqual(view['guard_selection'],{
            'selection_status':'coverage_gain_with_latency_tradeoffs',
            'latency_tradeoff_accepted':True,'worst_delay_seconds':1.0})
        state['draft'].pop('behavior_assessment')
        self.assertEqual(ui.draft_view(state)['guard_selection'],{})

    def test_static_contact_tradeoff_is_visible_even_when_near_cue_has_no_tradeoff(self):
        state={'draft':{'strategy':{'name':'experiment'},'code':'def act(o): return {}',
            'behavior_assessment':{
                'near_cue_comparison':{'selection_status':'no_measured_gain',
                    'latency_tradeoff_accepted':False,'worst_delay_seconds':0.},
                'encounter_comparison':{'selection_status':'bounded_latency_gain',
                    'latency_tradeoff_accepted':True,'worst_delay_seconds':.05}}}}
        guard=ui.draft_view(state)['guard_selection']
        self.assertEqual(guard['selection_status'],'bounded_latency_gain')
        self.assertTrue(guard['latency_tradeoff_accepted'])
        self.assertEqual(guard['worst_delay_seconds'],.05)

    def test_saved_retained_descriptor_is_rebuilt_or_removed(self):
        state = self.state('duplicate_skipped')
        state['manual_result']['retained_draft'] = {'series_version':99, 'ready':True}
        self.assertEqual(ui.manual_result_view(state, 'racing')['retained_draft']['series_version'],14)
        state['manual_result']['draft_id'] = 'stale'
        self.assertNotIn('retained_draft', ui.manual_result_view(state,'racing'))


if __name__ == '__main__':
    unittest.main()
