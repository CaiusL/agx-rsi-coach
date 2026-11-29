import copy
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import ANY, Mock, patch

from coach import fps_experiment_memory as memory, fps_local_rsi, fps_plan_evidence
from fps.tests import schema4_fixture

MAP = 'dust2-cs2-v54'
OTHER = 'mirage-cs2-v54'


def result(gain=True):
    summary = {
        'paired_cases': 9, 'decision_changes': 9,
        'coverage': {'required_pairs': 9, 'measured_pairs': 9, 'not_run_pairs': 0, 'unavailable_pairs': 0,
                     'error_pairs': 0, 'both_success_pairs': 6, 'both_failure_pairs': 0, 'one_success_pairs': 3},
        'objective_measurable': True, 'evidence_level': 'L3',
        'added_completions': ['case-a'] if gain else [], 'lost_completions': [],
        'added_defuses_after_setup': [], 'lost_defuses_after_setup': [],
        'improved_pairs': ['case-a'] if gain else [], 'worse_pairs': [],
        'median_completed_pair_time_delta_s': -2.0 if gain else 0.5,
        'median_completed_retake_delta_s': None, 'retake_time_delta_by_case_s': {},
        'rotation_guard_failures': [],
    }
    return {'status': 'measured', 'ok': True, 'gain': gain, 'reason': 'ok', 'errors': [],
            'identity': {'fixture_sha256': 'f' * 64, 'engine_archive_sha256': 'e' * 64,
                         'maps': {MAP: 'm' * 64, OTHER: 'n' * 64}},
            'summary': summary}


class Evaluator:
    """Deterministic stand-in for the simulation evaluator; records exact candidate bytes."""

    def __init__(self, gain=False):
        self.gain = gain
        self.archives = []

    def __call__(self, *args, **kwargs):
        self.archives.append(hashlib.sha256(args[1]).hexdigest())
        return copy.deepcopy(result(self.gain))


def production_reference():
    return Mock(identity={'schema': 5, 'reference': {'study_reference': False}},
                book={'map_profiles': {MAP: {}}})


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
    def test_unapproved_schema_never_uses_the_measured_branch(self):
        with patch('coach.fps_plan.active_reference', return_value=production_reference()), \
                patch('coach.fps_experiment_memory.run_measured') as run, \
                patch('coach.fps_plan_workflow.research_measured') as measured:
            self.assertIsNone(fps_local_rsi._measured(Mock(), {}, {}, MAP))
        run.assert_not_called()
        measured.assert_not_called()

    def test_active_reference_requires_verified_choices_before_measuring(self):
        from coach import fps_plan
        fixture = schema4_fixture.reference()
        reference = fps_plan.Reference(fixture.bundle, fixture.members, fixture.book,
            {**fixture.identity, 'reference': {**fixture.identity['reference'], 'study_reference': False}})
        focus = {'match_id': 'm-1'}
        with patch('coach.fps_plan.active_reference', return_value=reference), \
                patch('coach.fps_plan_workflow.active_measured_choices', return_value=None), \
                patch('coach.fps_experiment_memory.run_measured') as run:
            self.assertIsNone(fps_local_rsi._measured(Mock(), {}, focus, MAP))
            run.assert_not_called()
        expected = (Mock(), 'PASS', {}, 'implemented')
        with patch('coach.fps_plan.active_reference', return_value=reference), \
                patch('coach.fps_plan_workflow.active_measured_choices', return_value={'expect_site': ('A', 'B')}), \
                patch('coach.fps_experiment_memory.run_measured',
                      return_value={'status': 'selected', 'measurements': [{'id': 'm'}]}) as run, \
                patch('coach.fps_plan_workflow.research_measured', return_value=expected) as measured:
            self.assertEqual(fps_local_rsi._measured(Mock(), {}, focus, MAP), expected)
            self.assertEqual(run.call_args.kwargs['levers'], ['expect_site'])
            self.assertTrue(measured.call_args.kwargs['allow_active'])

    def test_selected_run_is_handed_to_the_normal_measured_workflow(self):
        study = schema4_fixture.reference()
        run = {'status': 'selected', 'measurements': [{'id': 'm'}]}
        expected = (Mock(), 'PASS', {}, 'implemented')
        with patch('coach.fps_plan.active_reference', return_value=study), \
                patch('coach.fps_experiment_memory.run_measured', return_value=run) as execute, \
                patch('coach.fps_plan_workflow.research_measured', return_value=expected) as measured:
            self.assertEqual(fps_local_rsi._measured(Mock(), {}, {'match_id': 'm-1'}, MAP), expected)
        self.assertEqual(execute.call_args.args, (study, MAP))
        self.assertEqual(execute.call_args.kwargs['budget'], fps_local_rsi.MEASURED_BUDGET)
        self.assertIsNone(execute.call_args.kwargs['memory_path'])
        self.assertEqual(execute.call_args.kwargs['sequence'], 'm-1')
        measured.assert_called_once_with(
            ANY, {}, {'match_id': 'm-1'},
            {'source_hash': study.identity['bundle_sha256'], 'evidence_id': 'm-1',
             'candidates': [{'id': 'm'}]}, MAP, selection='greedy')

    def test_no_eligible_measurement_returns_explicit_no_change(self):
        study = schema4_fixture.reference()
        with patch('coach.fps_plan.active_reference', return_value=study), \
                patch('coach.fps_experiment_memory.run_measured',
                      return_value={'status': 'no_change'}) as execute, \
                patch('coach.fps_plan_workflow.research_measured') as measured:
            candidate, _, _, decision = fps_local_rsi._measured(Mock(), {}, {}, MAP)
            self.assertIsNone(candidate)
            self.assertEqual(decision, 'no_change')
        execute.assert_called_once()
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


class EndToEndMemoryTests(unittest.TestCase):
    """Regression coverage through the normal local-RSI entry point, not memory helpers."""

    def setUp(self):
        self.store = Path(tempfile.mkdtemp())
        self.memory_path = self.store / 'fps-local-rsi/experiments.jsonl'
        self.study = schema4_fixture.reference()
        self.map_record = schema4_fixture.map_record(MAP)
        self.active = patch('coach.fps_plan.active_reference', return_value=self.study)
        self.maps = patch('coach.fps_research._map_record',
                          side_effect=lambda map_id, records=None: schema4_fixture.map_record(map_id))
        self.workflow = patch('coach.fps_plan_workflow.research_measured',
                              return_value=(Mock(), 'PASS', {}, 'implemented'))
        self.active.start()
        self.maps.start()
        self.workflow.start()
        self.addCleanup(self.active.stop)
        self.addCleanup(self.maps.stop)
        self.addCleanup(self.workflow.stop)

    def run_evaluator(self, evaluator, *, budget=2):
        with patch('coach.fps_plan_evidence.evaluate', side_effect=evaluator):
            return fps_local_rsi._measured(Mock(), {}, {'match_id': 'm-1'}, MAP, self.store,
                                           budget=budget, map_record=self.map_record)

    def rows(self):
        return memory.load(self.memory_path)

    def experiments(self, map_id=MAP):
        return [row for row in self.rows() if row['kind'] == memory.KIND
                and row['candidate']['map_id'] == map_id]

    def test_selected_run_records_candidates_and_never_grants_publication(self):
        evaluator = Evaluator(gain=True)
        self.assertIsNotNone(self.run_evaluator(evaluator, budget=1))
        rows = self.rows()
        experiments = self.experiments()
        cycles = [row for row in rows if row['kind'] == memory.CYCLE_KIND]
        self.assertEqual(len(experiments), 1)
        self.assertEqual(experiments[0]['status'], 'retain')
        self.assertEqual(experiments[0]['decision']['action'], 'selected')
        self.assertEqual(experiments[0]['classification'], 'successful_local_experiment')
        self.assertEqual(cycles[0]['status'], 'selected')
        self.assertEqual(cycles[0]['publication']['eligible'], False)
        self.assertTrue(all(row.get('publication', {}).get('eligible') is not True for row in rows))
        self.assertEqual(len(evaluator.archives), 2)  # one measurement plus its reassessment

    def test_failed_full_assessment_is_not_retained_as_success(self):
        from coach import fps_plan_workflow
        with patch.object(fps_plan_workflow, 'research_measured',
                          return_value=(None, 'FAIL preservation', {}, 'rejected')):
            self.assertIsNone(self.run_evaluator(Evaluator(gain=True), budget=1)[0])
        row = self.experiments()[0]
        self.assertEqual(row['classification'], 'qualification_rejected')
        self.assertEqual(row['status'], 'reject')
        self.assertEqual(row['qualification']['status'], 'rejected')

    def test_unsuccessful_run_is_retained_with_its_disposition(self):
        evaluator = Evaluator(gain=False)
        self.assertIsNone(self.run_evaluator(evaluator, budget=1)[0])
        rows = self.rows()
        experiments = self.experiments()
        self.assertEqual(len(experiments), 1)
        self.assertEqual(experiments[0]['classification'], 'ineffective_configuration')
        self.assertEqual(experiments[0]['status'], 'reject')
        self.assertEqual(experiments[0]['result']['status'], 'measured')
        cycles = [row for row in rows if row['kind'] == memory.CYCLE_KIND]
        self.assertEqual(cycles[0]['status'], 'budget_exhausted')
        self.assertEqual(cycles[0]['publication']['eligible'], False)
        self.assertTrue(all(row.get('publication', {}).get('eligible') is not True for row in rows))

    def test_second_run_under_identical_dependencies_does_not_repeat_settled_evaluations(self):
        first = Evaluator()
        self.assertIsNone(self.run_evaluator(first, budget=2)[0])
        second = Evaluator()  # a restart that only knows the memory file
        self.assertIsNone(self.run_evaluator(second, budget=2)[0])
        self.assertEqual(len(first.archives), 2)
        self.assertEqual(len(second.archives), 2)
        self.assertTrue(set(first.archives).isdisjoint(second.archives))
        third = Evaluator()
        self.assertIsNone(self.run_evaluator(third, budget=1)[0])
        self.assertEqual(len(third.archives), 1)
        self.assertTrue(set(first.archives + second.archives).isdisjoint(third.archives))
        cycles = [row for row in self.rows() if row['kind'] == memory.CYCLE_KIND]
        self.assertEqual(len(cycles), 3)

    def test_changed_evaluator_reopens_only_the_affected_evidence(self):
        other = memory.configuration(self.study, {'map_id': OTHER, 'default_site': 'B'}, study=self.study)
        seeded = memory.row(
            reference=self.study, hypothesis={'id': f'{OTHER}:default_site', 'lever': 'default_site'},
            config=other, category='ineffective_configuration', disposition='reject',
            deps=memory.dependencies(self.study, map_sha256=schema4_fixture.map_record(OTHER)['map_sha256']),
            detail='other map evidence')
        memory.append(self.memory_path, [seeded])
        first = Evaluator()
        self.assertIsNone(self.run_evaluator(first, budget=1)[0])
        changed = {**fps_plan_evidence.evaluator_identity(), 'sha256': 'd' * 64}
        reopened = Evaluator()
        with patch('coach.fps_plan_evidence.evaluator_identity', return_value=changed):
            self.assertIsNone(self.run_evaluator(reopened, budget=1)[0])
        self.assertEqual(len(reopened.archives), 1)
        self.assertEqual(reopened.archives, first.archives)
        experiments = self.experiments()
        updated = [row for row in experiments if row['dependencies']['evaluator']['sha256'] == 'd' * 64]
        self.assertEqual(len(updated), 1)
        self.assertEqual(updated[0]['classification'], 'ineffective_configuration')
        self.assertEqual([row['record_id'] for row in self.experiments(OTHER)], [seeded['record_id']])
