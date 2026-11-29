import copy
import functools
import unittest
from unittest.mock import Mock, patch

import pytest

from coach import fps_engine_maps, fps_harness_study, fps_plan, fps_plan_workflow, fps_research
from coach.omlx import OmlxError, OmlxTransportError

pytestmark = pytest.mark.fps_archive

MAP = 'dust2-cs2-v54'
BOOK = {'map_profiles': {MAP: {'default_site': 'A'}}}
SHA = 'c' * 64


def study_reference(**overrides):
    provenance = {'study_reference': True, 'activation_state': 'reported_inactive',
                  'bundle_sha256': SHA}
    provenance.update(overrides)
    return fps_plan.Reference(bundle=b'zip', members={'agent.py': b'code'}, book=BOOK,
                              identity={'schema': 4, 'bundle_sha256': SHA, 'reference': provenance},
                              qualification={})


@functools.lru_cache(maxsize=1)
def released_reference():
    return fps_harness_study.reference()


def map_record(map_id=MAP):
    return next(record for record in fps_engine_maps.maps() if record['map']['id'] == map_id)


def outcome(gain=True):
    summary = {
        'paired_cases': 9, 'decision_changes': 9,
        'coverage': {'required_pairs': 9, 'measured_pairs': 9, 'not_run_pairs': 0, 'unavailable_pairs': 0,
                     'error_pairs': 0, 'both_success_pairs': 6, 'both_failure_pairs': 0, 'one_success_pairs': 3},
        'objective_measurable': True, 'evidence_level': 'L3',
        'added_completions': ['case-a'] if gain else [], 'lost_completions': [],
        'added_defuses_after_setup': [], 'lost_defuses_after_setup': [],
        'improved_pairs': ['case-a'] if gain else [], 'worse_pairs': [],
        'median_completed_pair_time_delta_s': -2.0 if gain else 0.5,
        'median_completed_retake_delta_s': None,
        'retake_time_delta_by_case_s': {}, 'rotation_guard_failures': [],
    }
    return {'status': 'measured', 'ok': True, 'gain': gain, 'reason': 'ok', 'errors': [],
            'identity': {'fixture_sha256': 'f' * 64, 'engine_archive_sha256': 'e' * 64, 'maps': {MAP: 'm' * 64}},
            'summary': summary}


def measurement(study, candidate, gain=True):
    response = outcome(gain)
    return fps_research.measure(study, candidate, map_record=map_record(),
                                evaluate_fn=lambda *args, **kwargs: copy.deepcopy(response))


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
        self.study = released_reference()
        self.rows = fps_research.generate(self.study, MAP, budget=2)['candidates']
        self.eligible = measurement(self.study, self.rows[0])
        self.ineligible = measurement(self.study, self.rows[1], gain=False)
        self.cfg = Mock(omlx_url='http://localhost:1', omlx_model='model', omlx_key='')
        self.state = {'draft': {'revision': 2}}

    def measured(self, records=None):
        return {'source_hash': self.study.identity['bundle_sha256'], 'evidence_id': 'focus',
                'candidates': [self.eligible, self.ineligible] if records is None else records}

    def run_measured(self, selection='llm', records=None):
        patches = [
            patch('coach.upload_control.local_rsi_enabled', return_value=True),
            patch.object(fps_plan, 'active_reference', return_value=self.study),
            patch.object(fps_plan, 'require_study_reference'),
            patch.object(fps_plan_workflow, 'assess', return_value=(
                True, 'PASS', {'status': 'measured', 'gain': True, 'reason': 'ok', 'constituents': {}})),
            patch.object(fps_research, 'reassess', return_value={'measurement': {}}),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        return fps_plan_workflow.research_measured(self.cfg, self.state, {}, self.measured(records),
                                                   MAP, selection=selection)

    def test_requires_local_opt_in_before_reading_anything(self):
        with patch('coach.upload_control.local_rsi_enabled', return_value=False):
            with self.assertRaises(ValueError):
                fps_plan_workflow.research_measured(self.cfg, self.state, {}, self.measured(), MAP,
                                                    selection='greedy')

    def test_greedy_selects_the_canonical_eligible_candidate_without_model_calls(self):
        with patch('coach.loop.chat_json', side_effect=AssertionError('no model call')):
            snapshot, report, hosted, status = self.run_measured('greedy')
        self.assertEqual(status, 'implemented')
        self.assertEqual(hosted['candidate_id'], self.eligible['id'])
        self.assertEqual(snapshot['measured']['candidate_id'], self.eligible['id'])
        self.assertEqual(snapshot['measured']['verification']['verified'], 2)
        self.assertEqual(snapshot['measured']['verification']['eligible'], 1)
        self.assertEqual(snapshot['strategy']['map_profiles'][MAP][self.rows[0]['lever']],
                         self.rows[0]['value'])
        self.assertEqual(snapshot['experiment']['selection_source'], 'greedy')
        self.assertEqual(snapshot['publication']['eligible'], False)
        self.assertEqual(snapshot['upload_requested'], False)
        self.assertEqual(self.state['fps_plan_attempts'][-1]['selection'], 'research_only')
        self.assertEqual(hosted['cost']['selection_calls'], 0)

    def test_model_choice_must_come_from_the_verified_eligible_pool(self):
        reply = {'decision': 'select', 'candidate_id': self.ineligible['id'], 'name': 'n', 'thesis': 't',
                 'expected_improvement': 'e', 'falsifier': 'f'}
        with patch('coach.loop.chat_json', return_value=reply) as chat:
            with self.assertRaises(OmlxError):
                self.run_measured('llm')
        self.assertEqual(chat.call_count, 2)

    def test_budget_exhaustion_retries_once_with_a_larger_budget(self):
        reply = {'decision': 'select', 'candidate_id': self.eligible['id'], 'name': 'n', 'thesis': 't',
                 'expected_improvement': 'e', 'falsifier': 'f'}
        error = OmlxTransportError('Model exhausted its output budget before producing a visible answer')
        with patch('coach.loop.chat_json', side_effect=[error, reply]) as chat:
            snapshot, _, _, status = self.run_measured('llm')
        self.assertEqual(status, 'implemented')
        self.assertEqual([call.kwargs['max_tokens'] for call in chat.call_args_list], [1000, 3000])
        self.assertEqual(snapshot['measured']['candidate_id'], self.eligible['id'])

    def test_no_change_writes_nothing(self):
        with patch('coach.loop.chat_json', return_value={'decision': 'no_change', 'reason': 'no safe gain'}):
            snapshot, report, hosted, status = self.run_measured('llm')
        self.assertIsNone(snapshot)
        self.assertNotIn('fps_plan_attempts', self.state)
        self.assertEqual(status, 'no_change')
        self.assertEqual(hosted['status'], 'measured_no_change')

    def test_metadata_only_candidates_cannot_borrow_eligibility(self):
        legacy = [{'id': self.eligible['id'], 'map_id': MAP, 'lever': 'default_site',
                   'fields': ['default_site'], 'value': 'B', 'safe': True, 'measured': {'completions_added': 1}}]
        snapshot, report, hosted, status = self.run_measured('greedy', records=legacy)
        self.assertIsNone(snapshot)
        self.assertEqual(status, 'no_change')
        self.assertTrue(hosted['rejected'])
        self.assertIn('provenance', hosted['rejected'][0]['reason'])
        self.assertNotIn('fps_plan_attempts', self.state)

    def test_tampered_safe_flag_is_rejected_before_selection(self):
        tampered = copy.deepcopy(self.eligible)
        tampered['safe'] = not tampered['safe']
        snapshot, report, hosted, status = self.run_measured('greedy', records=[tampered])
        self.assertIsNone(snapshot)
        self.assertEqual(status, 'no_change')
        self.assertIn('digest changed', hosted['rejected'][0]['reason'])
