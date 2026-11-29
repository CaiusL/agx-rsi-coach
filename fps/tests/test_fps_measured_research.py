import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from coach import fps_plan, fps_plan_workflow
from coach.omlx import OmlxError, OmlxTransportError

pytestmark = pytest.mark.fps_archive

MAP = 'dust2-cs2-v54'
BOOK = {'map_profiles': {MAP: {'default_site': 'A'}}}
CANDIDATE = {'tactical_schema': 4, 'map_profiles': {MAP: {'default_site': 'B'}}}
SHA = 'c' * 64


def study_reference(**overrides):
    provenance = {'study_reference': True, 'activation_state': 'reported_inactive',
                  'bundle_sha256': SHA}
    provenance.update(overrides)
    return fps_plan.Reference(bundle=b'zip', members={'agent.py': b'code'}, book=BOOK,
                              identity={'schema': 4, 'bundle_sha256': SHA, 'reference': provenance},
                              qualification={})


def measured_rows():
    return [
        {'id': 'm-1', 'map_id': MAP, 'lever': 'default_site', 'fields': ['default_site'],
         'value': 'B', 'safe': True, 'measured': True, 'bundle_sha256': SHA,
         'candidate_book': CANDIDATE},
        {'id': 'm-2', 'map_id': MAP, 'lever': 'expect_site', 'fields': ['expect_site'],
         'value': 'B', 'safe': False, 'measured': True, 'bundle_sha256': SHA,
         'candidate_book': CANDIDATE},
    ]


class StudyReferenceTests(unittest.TestCase):
    def test_accepts_inactive_study_release_with_matching_bytes(self):
        fps_plan.require_study_reference(study_reference(), SHA)

    def test_rejects_live_or_mismatched_releases(self):
        for provenance in ({'study_reference': False}, {'activation_state': 'active'},
                           {'activation_state': 'unavailable'}):
            with self.assertRaises(ValueError):
                fps_plan.require_study_reference(study_reference(**provenance), SHA)
        reference = study_reference()
        reference.identity['bundle_sha256'] = 'd' * 64
        with self.assertRaises(ValueError):
            fps_plan.require_study_reference(reference, SHA)


class MeasuredResearchTests(unittest.TestCase):
    def setUp(self):
        self.cfg = SimpleNamespace(omlx_url='http://localhost:1', omlx_model='model', omlx_key='')
        self.state = {'draft': {'revision': 2}}
        self.measured = {'source_hash': SHA, 'evidence_id': 'focus', 'candidates': measured_rows()}

    def run_measured(self, selection='llm'):
        self.build = Mock(return_value=b'zip')
        self.verify = Mock(return_value={'bundle_sha256': SHA, 'plan_sha256': 'p' * 64})
        patches = [
            patch('coach.upload_control.local_rsi_enabled', return_value=True),
            patch.object(fps_plan, 'active_reference', return_value=study_reference()),
            patch.object(fps_plan, 'require_study_reference'),
            patch.object(fps_plan, 'validate_book',
                         side_effect=lambda book: {'map_profiles': book['map_profiles']}),
            patch.object(fps_plan, 'build', self.build),
            patch.object(fps_plan, 'verify', self.verify),
            patch.object(fps_plan_workflow, '_target', return_value={'map_id': MAP}),
            patch.object(fps_plan_workflow, 'assess', return_value=(
                True, 'PASS', {'status': 'measured', 'gain': True, 'reason': 'ok',
                               'constituents': {}})),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        return fps_plan_workflow.research_measured(self.cfg, self.state, {}, self.measured,
                                                   MAP, selection=selection)

    def test_requires_local_opt_in_before_reading_anything(self):
        with patch('coach.upload_control.local_rsi_enabled', return_value=False):
            with self.assertRaises(ValueError):
                fps_plan_workflow.research_measured(self.cfg, self.state, {}, self.measured,
                                                    MAP, selection='greedy')

    def test_greedy_picks_first_safe_candidate_without_model_calls(self):
        with patch('coach.loop.chat_json', side_effect=AssertionError('no model call')):
            snapshot, report, hosted, status = self.run_measured('greedy')
        self.assertEqual(status, 'implemented')
        self.assertEqual(hosted['candidate_id'], 'm-1')
        self.assertEqual(snapshot['strategy']['tactical_schema'], 4)
        self.assertEqual(self.build.call_args.args[0]['tactical_schema'], 4)
        self.assertTrue(any(call.kwargs.get('book', {}).get('tactical_schema') == 4
                            for call in self.verify.call_args_list))
        self.assertEqual(snapshot['experiment']['selection_source'], 'greedy')
        self.assertEqual(snapshot['publication']['eligible'], False)
        self.assertEqual(snapshot['upload_requested'], False)
        self.assertEqual(self.state['fps_plan_attempts'][-1]['selection'], 'research_only')
        self.assertEqual(hosted['cost']['selection_calls'], 0)

    def test_model_choice_must_be_a_safe_candidate(self):
        reply = {'decision': 'select', 'candidate_id': 'm-2', 'name': 'n', 'thesis': 't',
                 'expected_improvement': 'e', 'falsifier': 'f'}
        with patch('coach.loop.chat_json', return_value=reply) as chat:
            with self.assertRaises(OmlxError):
                self.run_measured('llm')
        self.assertEqual(chat.call_count, 2)

    def test_budget_exhaustion_retries_once_with_a_larger_budget(self):
        reply = {'decision': 'select', 'candidate_id': 'm-1', 'name': 'n', 'thesis': 't',
                 'expected_improvement': 'e', 'falsifier': 'f'}
        error = OmlxTransportError('Model exhausted its output budget before producing a visible answer')
        with patch('coach.loop.chat_json', side_effect=[error, reply]) as chat:
            snapshot, _, _, status = self.run_measured('llm')
        self.assertEqual(status, 'implemented')
        self.assertEqual([call.kwargs['max_tokens'] for call in chat.call_args_list], [1000, 3000])
        self.assertEqual(snapshot['measured']['candidate_id'], 'm-1')

    def test_no_change_writes_nothing(self):
        with patch('coach.loop.chat_json', return_value={'decision': 'no_change', 'reason': 'no safe gain'}):
            snapshot, report, hosted, status = self.run_measured('llm')
        self.assertIsNone(snapshot)
        self.assertNotIn('fps_plan_attempts', self.state)
        self.assertEqual(status, 'no_change')
        self.assertEqual(hosted['status'], 'measured_no_change')
