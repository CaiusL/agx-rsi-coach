import tempfile
import unittest
from pathlib import Path
from unittest.mock import ANY, Mock, patch

import pytest

from coach import fps_local_rsi

pytestmark = pytest.mark.fps_archive

MAP = 'dust2-cs2-v54'


def reference(study):
    provenance = {'study_reference': study, 'activation_state': 'reported_inactive'}
    schema = 4 if study else 5
    return Mock(identity={'schema': schema, 'reference': provenance}, book={'map_profiles': {MAP: {}}})


class MapSelectionTests(unittest.TestCase):
    def test_review_then_public_then_focus(self):
        state = {'fps_plan_reviews': {'m-1': {'map_id': 'mirage-cs2-v54'}}}
        self.assertEqual(fps_local_rsi._map_id(state, {'match_id': 'm-1'}), 'mirage-cs2-v54')
        with patch('coach.fps_top_frag.planning_evidence', return_value={'map_id': 'molo-r3-v54'}):
            self.assertEqual(fps_local_rsi._map_id({}, {'match_id': 'm-2'}), 'molo-r3-v54')
        with patch('coach.fps_top_frag.planning_evidence', return_value=None):
            self.assertEqual(fps_local_rsi._map_id({}, {'map_id': MAP}), MAP)
            self.assertIsNone(fps_local_rsi._map_id({}, {'match_id': 'm-3'}))


class MeasuredBranchTests(unittest.TestCase):
    def test_production_reference_never_uses_the_measured_branch(self):
        with patch('coach.fps_plan.active_reference', return_value=reference(False)), \
                patch('coach.fps_research.run') as run, \
                patch('coach.fps_plan_workflow.research_measured') as measured:
            self.assertIsNone(fps_local_rsi._measured(Mock(), {}, {}, MAP))
        run.assert_not_called()
        measured.assert_not_called()

    def test_selected_run_is_handed_to_the_normal_measured_workflow(self):
        study = reference(True)
        study.identity['bundle_sha256'] = 'c' * 64
        run = {'status': 'selected', 'measurements': [{'id': 'm'}]}
        expected = (Mock(), 'PASS', {}, 'implemented')
        with patch('coach.fps_plan.active_reference', return_value=study), \
                patch('coach.fps_research.run', return_value=run) as execute, \
                patch('coach.fps_plan_workflow.research_measured', return_value=expected) as measured:
            self.assertEqual(fps_local_rsi._measured(Mock(), {}, {'match_id': 'm-1'}, MAP), expected)
        execute.assert_called_once_with(study, MAP, budget=fps_local_rsi.MEASURED_BUDGET)
        measured.assert_called_once_with(
            ANY, {}, {'match_id': 'm-1'},
            {'source_hash': 'c' * 64, 'evidence_id': 'm-1', 'candidates': [{'id': 'm'}]}, MAP,
            selection='greedy')

    def test_no_eligible_measurement_falls_back_to_authoring(self):
        study = reference(True)
        with patch('coach.fps_plan.active_reference', return_value=study), \
                patch('coach.fps_research.run', return_value={'status': 'no_change'}), \
                patch('coach.fps_plan_workflow.research_measured') as measured:
            self.assertIsNone(fps_local_rsi._measured(Mock(), {}, {}, MAP))
        measured.assert_not_called()

    def test_evaluate_falls_back_when_no_map_or_measurement_exists(self):
        previous = {}
        expected = (None, 'NOTE fps_plan_tactics: waiting', {'reason': 'waiting'}, 'need_evidence')
        store, folder = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        with patch.object(fps_local_rsi, '_map_id', return_value=None), \
                patch('coach.continuous.read', return_value=previous), \
                patch('coach.continuous.write') as write, \
                patch('coach.fps_plan_workflow.propose', return_value=expected) as propose:
            status, verdict = fps_local_rsi.evaluate(Mock(), {}, {'match_id': 'm-1'}, store, folder, Mock())
        self.assertEqual(status, 'need_evidence')
        self.assertEqual(verdict['reason'], 'waiting')
        propose.assert_called_once()
        write.assert_called_once_with(store / 'fps-local-rsi/history.json', {})
        self.assertEqual((folder / 'validation.log').read_text(), 'NOTE fps_plan_tactics: waiting\n')
        self.assertFalse((folder / 'candidate.json').exists())
        self.assertFalse((folder / 'candidate.zip').exists())

    def test_evaluate_preserves_previous_research_history(self):
        previous = {'fps_plan_attempts': [{'draft_id': 'previous'}],
                    'fps_plan_reviews': {'m-0': {'map_id': MAP}}}
        expected = (None, 'NOTE fps_plan_tactics: waiting', {'reason': 'waiting'}, 'need_evidence')
        store, folder = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        state = {}
        with patch.object(fps_local_rsi, '_map_id', return_value=None), \
                patch('coach.continuous.read', return_value=previous), \
                patch('coach.continuous.write') as write, \
                patch('coach.fps_plan_workflow.propose', return_value=expected):
            status, _ = fps_local_rsi.evaluate(Mock(), state, {'match_id': 'm-1'}, store, folder, Mock())
        self.assertEqual(status, 'need_evidence')
        self.assertEqual(state['fps_plan_attempts'], previous['fps_plan_attempts'])
        self.assertEqual(state['fps_plan_reviews'], previous['fps_plan_reviews'])
        write.assert_called_once_with(store / 'fps-local-rsi/history.json', previous)

    def test_evaluate_writes_the_reviewed_candidate_and_its_history(self):
        candidate = {'strategy': {'name': 'candidate'}, 'code': 'def act(o): return {}'}
        expected = (candidate, 'PASS fps_plan_tactics: ok', {'reason': 'ok'}, 'implemented')
        previous = {'fps_plan_attempts': [{'draft_id': 'previous'}]}
        store, folder = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        identity = {'bundle_sha256': 'b' * 64}
        check = Mock()
        with patch.object(fps_local_rsi, '_map_id', return_value=None), \
                patch('coach.continuous.read', return_value=previous), \
                patch('coach.continuous.write') as write, \
                patch('coach.fps_plan_workflow.propose', return_value=expected), \
                patch('coach.fps_plan.build', return_value=b'zip-bytes') as build, \
                patch('coach.fps_plan_workflow.scope', return_value=({}, identity)) as scope, \
                patch('coach.fps_plan.require_protected_runtime') as protect:
            status, verdict = fps_local_rsi.evaluate(Mock(), {}, {'match_id': 'm-1'}, store, folder, check)
        self.assertEqual(status, 'review_ready')
        build.assert_called_once_with(candidate['strategy'], source=candidate['code'])
        scope.assert_called_once_with(candidate, b'zip-bytes')
        protect.assert_called_once()
        self.assertEqual((folder / 'candidate.zip').read_bytes(), b'zip-bytes')
        self.assertEqual((folder / 'validation.log').read_text(), 'PASS fps_plan_tactics: ok\n')
        self.assertEqual([call.args[0] for call in write.call_args_list],
                         [folder / 'candidate.json', store / 'fps-local-rsi/history.json'])
        self.assertEqual(write.call_args_list[0].args[1], candidate)
        self.assertEqual(write.call_args_list[1].args[1], previous)
        self.assertEqual(verdict['candidate_name'], 'candidate')
        self.assertEqual(verdict['bundle_sha256'], identity['bundle_sha256'])
        check.assert_called_once_with()

    def test_selected_run_records_experiment_memory_when_the_store_is_available(self):
        study = reference(True)
        study.identity['bundle_sha256'] = 'c' * 64
        run = {'status': 'selected', 'measurements': [{'id': 'm'}]}
        expected = (Mock(), 'PASS', {}, 'implemented')
        store = Path(tempfile.mkdtemp())
        with patch('coach.fps_plan.active_reference', return_value=study), \
                patch('coach.fps_research.run', return_value=run), \
                patch('coach.fps_plan_workflow.research_measured', return_value=expected), \
                patch('coach.fps_experiment_memory.record_run') as record:
            self.assertEqual(fps_local_rsi._measured(Mock(), {}, {'match_id': 'm-1'}, MAP, store), expected)
        record.assert_called_once_with(
            study, run, memory_path=store / 'fps-local-rsi/experiments.jsonl',
            source='local-rsi', sequence='m-1')
