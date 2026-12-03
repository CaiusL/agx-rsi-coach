"""M3 lifecycle: reason-aware waits, context invalidation and bounded progression."""

import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pytest

from coach import (fps_ct_hold_baseline, fps_live_budget, fps_match_situation, fps_peek_preaim_baseline,
                   fps_plan, fps_plan_lifecycle, fps_plan_workflow, fps_top_frag,
                   upload_control, validation_policy)
from coach import series

pytestmark = pytest.mark.fps_archive

ARCHIVE_SLOT = 14
EXPORT_SLOT = 15
TRACE_PATH_SLOT = 16


def attempt(lever, epoch, *, value='B', accepted=False, sha='s' * 64, match='m1', reference='a' * 64):
    return {'lever': lever, 'fields': [lever], 'value': value, 'accepted': accepted,
            'bundle_sha256': sha, 'source_match_id': match, 'reference_sha256': reference,
            'evidence_epoch': epoch, 'result': 'paired comparison'}


class LifecycleCoreTests(unittest.TestCase):
    def setUp(self):
        patches = [
            patch.object(fps_plan_workflow, '_evaluator_key',
                         return_value={'schema': 4, 'sha256': 'e' * 64, 'reset_seed': 731391}),
            patch.object(fps_plan_workflow, '_fixture_key', return_value='f' * 64),
            patch.object(fps_top_frag, 'planning_evidence', return_value=None),
            patch.object(fps_match_situation, 'evidence', return_value={'status': 'idle'}),
            patch.object(fps_plan, 'protected_runtime_pin',
                         return_value={'bundle_sha256': 'a' * 64, 'agx_version_id': 'v' * 8}),
            patch.object(fps_peek_preaim_baseline, 'identity', return_value='peek'),
            patch.object(fps_ct_hold_baseline, 'identity', return_value='ct'),
            patch.object(validation_policy, 'view', return_value={'experimental': True}),
            patch.object(upload_control, 'local_rsi_enabled', return_value=True),
            patch.object(upload_control, 'monitoring_only', return_value=False),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        self.focus = {'match_id': 'm1', 'seat': 0, 'status': 'succeeded',
                      'training': {'status': 'verified', 'match_id': 'm1', 'seat': 0, 'sha256': 't' * 64}}
        self.state = {'phase': 'play_A', 'A': {'last': self.focus, 'agent_id': 'agent'}, 'B': {}}
        self.cfg = SimpleNamespace(llm_provider='omlx', omlx_model='m')

    def test_missing_archive_restoration_changes_only_the_archive_dependency(self):
        with patch.object(series, 'played_bundles', return_value=[]):
            before = fps_plan_workflow.planning_context(self.cfg, self.state)
        with patch.object(series, 'played_bundles',
                          return_value=[(Path('/x/fps-v1.zip'), {'bundle_sha256': 'b' * 64})]):
            after = fps_plan_workflow.planning_context(self.cfg, self.state)
        self.assertNotEqual(before, after)
        changed = [index for index, (a, b) in enumerate(zip(before, after)) if a != b]
        self.assertEqual(changed, [ARCHIVE_SLOT])

    def test_incomplete_export_completion_changes_the_export_and_path_slots(self):
        self.focus['training'].update(file_size=10, file_mtime_ns=20)
        with patch.object(series, 'played_bundles', return_value=None), \
                patch.object(fps_live_budget, '_verified_release_trace', return_value=None):
            before = fps_plan_workflow.planning_context(self.cfg, self.state)
        self.focus['training'].update(file_size=30, file_mtime_ns=40)
        with patch.object(series, 'played_bundles', return_value=None), \
                patch.object(fps_live_budget, '_verified_release_trace', return_value=Path('/tmp/e.json')):
            after = fps_plan_workflow.planning_context(self.cfg, self.state)
        changed = [index for index, (a, b) in enumerate(zip(before, after)) if a != b]
        self.assertEqual(changed, [EXPORT_SLOT, TRACE_PATH_SLOT])

    def test_pending_research_context_survives_a_process_restart(self):
        with patch.object(series, 'played_bundles', return_value=None), \
                patch.object(fps_live_budget, '_verified_release_trace', return_value=None):
            before = fps_plan_workflow.planning_context(self.cfg, self.state)
            self.state = json.loads(json.dumps(self.state))
            after = fps_plan_workflow.planning_context(self.cfg, self.state)
        self.assertEqual(before, after)


class WaitStateTests(unittest.TestCase):
    def hosted(self, **extra):
        hosted = {'status': 'verified_runtime_observation', 'match_id': 'm1', 'sha256': 't' * 64,
                  'version_id': 'v' * 8, 'source_hash': 's' * 64, 'round_wins': [13, 7]}
        hosted.update(extra)
        return hosted

    def test_duplicate_followed_by_a_different_eligible_hypothesis(self):
        epoch = fps_plan_lifecycle.evidence_epoch(self.hosted())
        rows = [attempt('default_site', epoch)]
        choices = {'default_site': ['A', 'B'], 'ct_rotate_quiet_seconds': [8, 9]}
        allowed = fps_plan_lifecycle.alternatives(choices, rows, [['default_site']])
        self.assertEqual(allowed, ['ct_rotate_quiet_seconds'])
        budget = fps_plan_lifecycle.budget_status(rows, duplicates=1)
        status = fps_plan_lifecycle.wait_state('duplicate', {'duplicate': {'reason': 'already evaluated'}},
                                               budget=budget, choices=choices, rows=rows)
        self.assertEqual(status['state'], 'duplicate_hypothesis')
        self.assertFalse(status['operator_required'])
        self.assertTrue(status['another_hypothesis'])
        self.assertEqual(status['retry'], 'new_hypothesis')

    def test_rejected_experiment_leaves_room_for_another_hypothesis(self):
        epoch = fps_plan_lifecycle.evidence_epoch(self.hosted())
        rows = [attempt('default_site', epoch)]
        budget = fps_plan_lifecycle.budget_status(rows)
        self.assertFalse(budget['exhausted'])
        self.assertEqual(budget['remaining']['hypotheses'], 4)
        status = fps_plan_lifecycle.wait_state('rejected', {'reason': 'paired opening regressed'},
                                               budget=budget, choices={'expect_site': ['A', 'B']}, rows=rows)
        self.assertEqual(status['state'], 'hypothesis_rejected')
        self.assertTrue(status['another_hypothesis'])
        self.assertFalse(status['operator_required'])
        self.assertIn('another hypothesis available', fps_plan_lifecycle.summary(status))

    def test_genuine_no_change_is_not_reported_as_waiting_for_evidence(self):
        status = fps_plan_lifecycle.wait_state('no_change', {'reason': 'verified rounds show no weakness'})
        self.assertEqual(status['state'], 'waiting_no_change')
        self.assertEqual(status['retry'], 'new_evidence')
        self.assertFalse(status['operator_required'])
        self.assertNotEqual(status['state'], 'waiting_evidence')

    def test_research_budget_exhaustion_names_its_reason(self):
        epoch = fps_plan_lifecycle.evidence_epoch(self.hosted())
        rows = [attempt(lever, epoch) for lever in ('default_site', 'expect_site',
                'ct_rotate_quiet_seconds', 't_departure_delay_ticks', 'ct_departure_delay_ticks')]
        budget = fps_plan_lifecycle.budget_status(rows)
        self.assertTrue(budget['exhausted'])
        status = fps_plan_lifecycle.wait_state('budget_exhausted', {}, budget=budget, choices={}, rows=rows)
        self.assertEqual(status['state'], 'research_budget_exhausted')
        self.assertEqual(status['retry'], 'new_evidence')
        self.assertIn('budget 0 hypotheses', fps_plan_lifecycle.summary(status))

    def test_foundation_review_requires_operator_action(self):
        status = fps_plan_lifecycle.wait_state(
            'manual_review', {'status': 'verified_runtime_observation'})
        self.assertEqual(status['state'], 'manual_review_required')
        self.assertTrue(status['operator_required'])
        self.assertEqual(status['retry'], 'operator')
        self.assertIn('operator action required', fps_plan_lifecycle.summary(status))

    def test_stale_attempts_do_not_consume_the_current_epoch_budget(self):
        current = fps_plan_lifecycle.evidence_epoch(self.hosted())
        stale = 'x' * 64
        state = {'fps_plan_attempts': [attempt('default_site', current), attempt('expect_site', stale)]}
        rows, stale_rows, epoch = fps_plan_lifecycle.epoch_attempts(
            state, self.hosted(), 'a' * 64)
        self.assertEqual(epoch, current)
        self.assertEqual([row['lever'] for row in rows], ['default_site'])
        self.assertEqual([row['lever'] for row in stale_rows], ['expect_site'])
        budget = fps_plan_lifecycle.budget_status(rows)
        self.assertEqual(budget['remaining']['hypotheses'], 4)
        status = fps_plan_lifecycle.wait_state('rejected', {}, budget=budget, rows=rows,
                                               stale=len(stale_rows))
        self.assertEqual(status['stale_attempts'], 1)

    def test_late_result_stays_attached_to_its_original_candidate(self):
        state = {'fps_plan_attempts': [
            {'bundle_sha256': 's' * 64, 'accepted': True},
            {'bundle_sha256': 'x' * 64, 'accepted': False},
        ]}
        focus = {'match_id': 'm1', 'seat': 0, 'status': 'succeeded', 'round_wins': [13, 7],
                 'training': {'status': 'verified', 'match_id': 'm1', 'seat': 0,
                              'version_id': 'v' * 8, 'source_hash': 's' * 64}}
        fps_plan_workflow.remember_result(state, focus)
        self.assertIn('m1', state['fps_plan_attempts'][0]['official_outcomes'])
        self.assertNotIn('official_outcomes', state['fps_plan_attempts'][1])

    def test_operator_pause_returns_a_paused_state_not_an_evidence_wait(self):
        cfg = SimpleNamespace(llm_provider='omlx', omlx_model='m', omlx_url='local', omlx_key='')
        state = {'phase': 'play_A', 'A': {'last': {}}, 'B': {}}
        with patch.object(upload_control, 'monitoring_only', return_value=True), \
                patch.object(upload_control, 'local_rsi_enabled', return_value=False):
            candidate, _, hosted, decision = fps_plan_workflow.propose(cfg, state, None, {})
        self.assertIsNone(candidate)
        self.assertEqual(decision, 'monitoring_only')
        self.assertEqual(hosted['research_status']['state'], 'monitoring_only')
        self.assertTrue(hosted['research_status']['operator_required'])
        self.assertNotEqual(decision, 'no_change')


if __name__ == '__main__':
    unittest.main()
