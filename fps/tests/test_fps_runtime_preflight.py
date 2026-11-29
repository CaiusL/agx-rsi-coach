import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import pytest

from coach import (bundle, fps_engine_maps, fps_live_budget, fps_obstruction_trial,
                   fps_plan, fps_plan_evidence, fps_plan_workflow, loop, release, training, validation_policy)
from coach.strategies import seed
from tests.test_draft_upload import state_for

@pytest.mark.fps_archive
class RuntimePreflightTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(training, 'STORE', root / 'training'))
        self.enterContext(patch.object(loop, 'save_state'))
        self.enterContext(patch.object(loop, 'log'))
        self.enterContext(patch.object(validation_policy, 'mode', return_value='experimental'))
        self.enterContext(patch.object(loop, 'validate_candidate', return_value=(True, 'PASS syntax: valid')))
        self.enterContext(patch.object(release, 'STORE', root / 'releases'))
        self.enterContext(patch.object(fps_obstruction_trial, 'plan_preservation', return_value={
            'ok': True, 'routes': {}, 'identity': {},
        }))
        self.preservation_id = self.enterContext(patch.object(
            fps_obstruction_trial, 'plan_preservation_identity', return_value={'test': 'v1'}))
        self.enterContext(patch.object(fps_plan_evidence, 'evaluate', return_value={'ok': True, 'gain': True}))
        self.records = [{'map': {'id': 'test'}, 'map_sha256': 'geometry-v1'}]
        self.maps = self.enterContext(patch.object(fps_engine_maps, 'maps', return_value=self.records))
        self.runtime = self.enterContext(patch.object(fps_live_budget, 'release_check',
            return_value=(True, 'PASS runtime_callbacks: all sampled callbacks passed')))
        self.state = state_for()
        self.focus = {'match_id': 'latest', 'seat': 1}
        self.state['B']['last'] = self.focus
        try:
            reference = fps_plan.reference()
        except FileNotFoundError as exc:
            self.skipTest(f'Local admitted package inputs unavailable: {exc.filename}')
        self.book = fps_plan.apply_proposal(reference.book, {'default_site': 'B'})
        self.code = reference.members['agent.py'].decode()
        self.archive = fps_plan.build(self.book, source=self.code)
        self.draft = {'strategy': self.book, 'code': self.code, 'ready': True,
                      'validation_stage': fps_plan_workflow.STAGE,
                      'fps_plan': {**fps_plan.verify(self.archive), 'lever': 'default_site'}}
        self.selected = self.draft['id'] = loop.draft_id(self.draft)
        self.state['draft'] = self.draft
        self.draft['release_files'] = release.prepare('fps', self.state, self.draft, archive=self.archive)

    def validate(self):
        return loop.validate_release('fps', self.state, self.selected)

    def test_callback_violation_blocks_experimental_upload_and_is_not_cached(self):
        self.runtime.return_value = False, 'FAIL runtime_callbacks: side switch callback 341 exceeded budget'
        with patch.object(loop, 'ensure_live') as submit:
            self.assertFalse(loop.upload_draft(None, 'fps', self.state, Mock(), self.selected))
        submit.assert_not_called()
        self.runtime.assert_called_once_with(self.archive, {}, self.records)
        self.assertFalse((self.state.get('release_preflight') or {}).get('passed'))
        self.assertIn('runtime_callbacks', self.state['manual_result']['blockers'])

        self.runtime.return_value = True, 'PASS runtime_callbacks: all sampled callbacks passed'
        error, report = self.validate()
        self.assertIsNone(error, report)
        self.assertEqual(self.runtime.call_count, 2)

    def test_pass_reused_only_for_exact_archive_and_geometry(self):
        with patch.object(loop, 'build', side_effect=AssertionError('plan ZIP may not be rebuilt')):
            for _ in range(2):
                error, report = self.validate()
                self.assertIsNone(error, report)
                self.assertIn('PASS runtime_callbacks:', report)
            self.runtime.assert_called_once_with(self.archive, {}, self.records)

            self.maps.return_value = [{'map': {'id': 'test'}, 'map_sha256': 'geometry-v2'}]
            self.assertIsNone(self.validate()[0])
            self.assertEqual(self.runtime.call_count, 2)

            Path(self.draft['release_files']['archive']).write_bytes(self.archive + b'changed-asset')
            self.assertIn('FAIL fps_plan_scope:', self.validate()[1])
            self.assertEqual(self.runtime.call_count, 2)

    def test_preflight_cache_binds_obstruction_replay_inputs(self):
        replay_digests = dict.fromkeys(('fixture_sha256', 'map_sha256', 'simulator_sha256', 'evaluator_sha256'), 'test')
        self.preservation_id.return_value = replay_digests
        self.assertIsNone(self.validate()[0])
        self.assertIsNone(self.validate()[0])
        self.assertEqual(self.runtime.call_count, 1)
        for count, field in enumerate(replay_digests, 2):
            replay_digests[field] = 'changed'
            self.assertIsNone(self.validate()[0])
            self.assertEqual(self.runtime.call_count, count, field)

    def test_automatic_upload_cannot_bypass_runtime_check(self):
        self.state['B'].update(self.draft)
        self.runtime.return_value = False, 'FAIL runtime_callbacks: initialization raised an exception'
        with patch.object(loop, 'upload') as submit:
            self.assertFalse(loop.ensure_live(None, 'fps', self.state, Mock(), 'B', True))
        submit.assert_not_called()
        self.runtime.assert_called_once_with(self.archive, {}, self.records)

    def test_manual_upload_is_bound_to_exact_reviewed_archive(self):
        with (patch.object(loop, 'quota_open', return_value=True),
              patch.object(loop, 'round_payload', return_value={}),
              patch.object(loop, 'ensure_agent', return_value='agent'),
              patch.object(loop, 'register'),
              patch.object(loop, 'upload', return_value=('submission', None)) as submit):
            self.assertTrue(loop.upload_draft(None, 'fps', self.state, Mock(), self.selected))
        self.runtime.assert_called_once_with(self.archive, {}, self.records)
        submit.assert_called_once()
        self.assertEqual(submit.call_args.kwargs['expected_sha'], hashlib.sha256(self.archive).hexdigest())
        self.assertEqual(submit.call_args.kwargs['archive'], self.archive)


class RuntimePackageCheckTests(unittest.TestCase):
    def test_real_package_exception_after_side_switch_is_a_runtime_failure(self):
        code = '''def init(context):
    pass

def act(observation):
    if observation['phase'] == 'live' and observation['round_index'] == 12:
        raise ValueError('halftime callback failed')
    return {}
'''
        archive = bundle.build('fps', seed('fps'), code)
        ok, report = fps_live_budget.release_check(archive, {}, [])
        self.assertFalse(ok, report)
        self.assertIn('runtime-smoke-test:side-switch', report)
        self.assertIn('halftime callback failed', report)
        self.assertIn('"would_disable_at_callback":341', report)

    def test_verified_trace_fault_is_reported_separately_from_current_candidate(self):
        code = 'def init(context): pass\ndef act(observation): return {}\n'
        archive = bundle.build('fps', seed('fps'), code)
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(training, 'STORE', root))
        match = '0cd8af64-6362-4a60-98f7-4794d1a4bfa9'
        path, _ = training.paths('fps', match, 1)
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [{'type': 'metadata', 'seed': 419},
                {'observation': {'phase': 'buy', 'seat': 1}},
                {'observation': {'phase': 'live', 'seat': 1}, 'fault': True}]
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
        stat = path.stat()
        focus = {'match_id': match, 'seat': 1, 'training': {
            'status': 'verified', 'match_id': match, 'seat': 1,
            'file_size': stat.st_size, 'file_mtime_ns': stat.st_mtime_ns}}
        ok, report = fps_live_budget.release_check(archive, focus, [])
        self.assertTrue(ok, report)
        facts = json.loads(report.split(': ', 1)[1])
        self.assertEqual(facts['recorded_fault_callbacks'], [2])
        self.assertEqual(facts['recorded_inputs'], 'checked')
        self.assertEqual(facts['scenarios'], 4)
