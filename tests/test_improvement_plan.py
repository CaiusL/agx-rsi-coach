import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from coach import continuous, fps_context, improvement_plan, improvement_queue, loop, racing_driver, racing_workflow, sessions
from coach.config import load
from tests.test_draft_upload import state_for


SOURCE = 'def fight(o):\n    return {"fire": True}\n'


def artifact(function='fight'):
    return {'decision': 'implement', 'comparison': 'Unsafe requests 4 versus 0.',
        'change': 'Guard the current request', 'hypothesis': 'The current branch requests unsafe fire.',
        'evidence': ['4 unsafe requests'], 'plan': ['Implement the guard', 'Run paired validation'],
        'uncertainty': 'Local response does not establish match kills.', 'function': function,
        'source_quote': 'return {"fire": True}', 'rejection_review': 'Test the actual unsafe branch.',
        'measurement': {'id': 'unsafe', 'baseline': 4, 'expected': 2}}


class ImprovementPlanTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(loop, 'STATE', self.root))
        self.enterContext(patch.object(loop, 'ROOT', self.root))
        self.enterContext(patch.object(loop, 'save_state'))
        self.enterContext(patch.object(loop, 'log'))

    def test_jobs_resume_repair_advance_and_wait_without_discarding_verdicts(self):
        state = {'_candidate_focus': {'match_id': 'played'}}
        primary = {**artifact(), 'next_jobs': [{**artifact('other'), 'change': 'Independent second experiment'}]}
        plan = improvement_plan.install(state, 'fps', 'evidence', primary)
        self.assertEqual(improvement_plan.begin(state, 'evidence')['function'], 'fight')
        improvement_plan.finish(state, '1', False, ['No measured gain'], 'retained')
        self.assertEqual(improvement_plan.begin(state, 'evidence')['function'], 'fight')
        self.assertEqual(improvement_plan.execution(state)['job']['verdicts'][0]['reasons'], ['No measured gain'])
        improvement_plan.finish(state, '1', False, ['Regression'], 'retained')
        self.assertEqual(improvement_plan.begin(state, 'evidence')['function'], 'other')
        improvement_plan.finish(state, '2', True, [], 'selected')
        self.assertIsNone(improvement_plan.current(plan))
        self.assertEqual([j['status'] for j in plan['jobs']], ['blocked', 'passed'])
        self.assertEqual(plan['status'], 'waiting_result')
        self.assertIn('1/2 jobs passed local selection', plan['reason'])

    def test_explicit_improve_reopens_exhausted_plan_but_resumes_pending_job(self):
        state = {}
        improvement_plan.install(state, 'fps', 'k', artifact())
        improvement_plan.reopen(state, 'fps')
        self.assertIn('improvement_plan', state)
        improvement_plan.finish(state, '1', True)
        state.update(fps_planning={'decision': 'no_change'}, repair_diagnosis={'text': 'old'})
        improvement_plan.reopen(state, 'fps')
        self.assertNotIn('improvement_plan', state)
        self.assertNotIn('fps_planning', state)
        self.assertNotIn('repair_diagnosis', state)
        self.assertEqual(state['improvement_plan_history'][0]['jobs'][0]['status'], 'passed')

    def test_canonical_view_uses_played_slot_while_a_workspace_uses_its_pinned_match(self):
        state={'phase':'play_B','B':{'last':{'match_id':'current'}},'_candidate_focus':{'match_id':'previous'}}
        plan=improvement_plan.install(state,'fps','k',artifact())
        self.assertEqual(plan['source_match_id'],'current')
        self.assertEqual(improvement_plan.view(state)['source_match_id'],'current')
        for marker in ('_draft_workspace','_research_workspace'):
            workspace={**state,marker:True}
            self.assertEqual(improvement_plan.focus(workspace)['match_id'],'previous')
            self.assertIsNone(improvement_plan.view(workspace))

    def test_transport_interruption_does_not_consume_implementation_attempts(self):
        state = {}
        plan = improvement_plan.install(state, 'fps', 'k', artifact())
        improvement_plan.begin(state, 'k')
        # A restarted worker reads the persisted implementing state.
        restored = json.loads(json.dumps(state))
        self.assertIsNotNone(improvement_plan.begin(restored, 'k'))
        self.assertEqual(plan['jobs'][0]['attempts'], 0)
        self.assertEqual(restored['improvement_plan']['jobs'][0]['attempts'], 0)

    def test_planning_protocol_errors_get_one_retry_then_visible_hold(self):
        state = {}
        for count in (1, 2):
            improvement_plan.planning_failed(state, 'fps', 'k', 'Missing hypothesis')
            with patch.object(improvement_plan, 'basis', return_value='k'):
                self.assertEqual(improvement_plan.holding(load(), 'fps', state), count == 2)
        self.assertIn('Planning artifact invalid', state['improvement_plan']['reason'])

    def test_deferral_has_no_jobs_and_does_not_force_an_alternative_call(self):
        state = {}
        improvement_plan.install(state, 'racing', 'k', {'decision': 'need_evidence', 'reason': 'Need the selected race result'})
        self.assertEqual(state['improvement_plan']['jobs'], [])
        with patch.object(improvement_plan, 'basis', return_value='k'):
            self.assertTrue(continuous.cached_deferral(load(), 'racing', state))
        with patch.object(improvement_plan, 'basis', return_value='new-evidence'):
            self.assertFalse(continuous.cached_deferral(load(), 'racing', state))

        # A stale legacy deferral must not override the new plan basis.
        state['racing_planning'] = {'decision': 'no_change', 'context': 'legacy-key'}
        with patch.object(improvement_plan, 'basis', return_value='new-evidence'), \
             patch.object(loop, 'racing_evidence_key', return_value='legacy-key'):
            self.assertFalse(continuous.cached_deferral(load(), 'racing', state))

    def test_basis_changes_on_evidence_source_provider_but_not_trials_or_rejections(self):
        cfg = SimpleNamespace(llm_provider='qwen', omlx_model='model')
        state = state_for('fps'); state['B']['last'] = {'match_id': 'm', 'seat': 2}
        before = improvement_plan.basis(cfg, 'fps', state)
        state.update(draft={'id': 'a new local trial'}, behavior_feedback='Rejected trial', fps_retry_generation=99)
        state['session'] = {'no_progress': 10, 'functional_keys': ['new trial']}
        self.assertEqual(before, improvement_plan.basis(cfg, 'fps', state))
        state['B']['last']['match_id'] = 'new-match'
        self.assertNotEqual(before, improvement_plan.basis(cfg, 'fps', state))
        state['B']['last']['match_id'] = 'm'; state['B']['code'] = SOURCE
        self.assertNotEqual(before, improvement_plan.basis(cfg, 'fps', state))
        state['B']['code'] = state['A']['code']; cfg.omlx_model = 'other-model'
        self.assertNotEqual(before, improvement_plan.basis(cfg, 'fps', state))

    def test_racing_plan_identity_excludes_accepted_trial_list(self):
        cfg = load(); state = state_for('racing')
        state['session'] = {'baseline': copy.deepcopy(state['B'])}
        with patch.object(racing_driver, 'effect_review', return_value={}), patch.object(racing_workflow, 'execution_audit', return_value={}):
            before = improvement_plan.basis(cfg, 'racing', state)
            state['draft'] = {'id': 'new-selection'}
            state['session']['functional_keys'] = ['accepted-a', 'accepted-b']
            self.assertEqual(before, improvement_plan.basis(cfg, 'racing', state))
            state['B']['last']['match_id'] = 'new-evidence'
            self.assertNotEqual(before, improvement_plan.basis(cfg, 'racing', state))

    def test_fps_job_implementation_reuses_plan_instead_of_calling_diagnose_again(self):
        state = state_for(); state['A']['code'] = state['B']['code'] = SOURCE
        state['_improvement_basis'] = 'k'
        state['fps_baseline_evidence'] = {'measurements': [
            {'id': 'unsafe', 'baseline': 4, 'direction': 'decrease', 'minimum_gain': 1}]}
        patch_source = 'def fight(o):\n    return {"fire": False}\n'
        planned = {**artifact(), 'next_jobs': [{**artifact('other'), 'change': 'Queued sibling experiment'}]}
        with patch.object(loop, 'candidate_context', return_value='context'), \
             patch.object(loop, 'diagnose', return_value=json.dumps(planned)) as diagnose, \
             patch.object(loop, 'chat_text', return_value='```python\n'+patch_source+'```') as implement, \
             patch.object(loop, 'check', return_value=(True, 'PASS syntax: ok')), \
             patch.object(loop, '_passed_book', return_value={**state['A']['strategy'], 'name': 'candidate'}), \
             patch.object(fps_context, 'evidence', return_value='measured evidence'):
            for attempt in range(2):
                state['code_best'] = {}
                book, code = loop.improve_code(load(), 'fps', state, 'facts', 'PASS syntax: ok', force=True)
                self.assertEqual(code, patch_source)
                improvement_plan.finish(state, state['_plan_job_id'], False, ['No selected gain'])
            self.assertEqual(diagnose.call_count, 1)
            self.assertEqual(implement.call_count, 2)
            for call in implement.call_args_list:
                self.assertNotIn('Queued sibling experiment', json.dumps(call.args))
        self.assertEqual(improvement_plan.current(state['improvement_plan'])['id'], '2')
        self.assertEqual(state['improvement_plan']['jobs'][1]['attempts'], 0)

    def test_racing_job_reuses_diagnosis_across_implementation_repair(self):
        state = state_for('racing'); state['_improvement_basis'] = 'k'
        first = {**artifact(), 'target': 'setup', 'next_jobs': [{**artifact(), 'target': 'setup', 'change': 'Queued fuel experiment'}]}
        baseline = state['A']['strategy']
        with patch.object(loop, 'diagnose', return_value=json.dumps(first)) as diagnose, \
             patch.object(loop, 'chat_json', return_value={**baseline, 'kv': baseline['kv'] + .1, 'name': 'candidate'}) as implement, \
             patch.object(racing_driver, 'pending_artifact', return_value=None), \
             patch.object(racing_driver, 'context', return_value={}), \
             patch.object(racing_driver, 'effect_review', return_value={}):
            for _ in range(2):
                loop.propose(load(), 'racing', baseline, 'facts', live_code='wrapper', proposal_state=state)
                improvement_plan.finish(state, state['_plan_job_id'], False, ['Replay rejected'])
            self.assertEqual(diagnose.call_count, 1)
            for call in implement.call_args_list:
                self.assertNotIn('Queued fuel experiment', json.dumps(call.args))

    def test_fps_repair_edits_verified_failed_implementation_without_losing_its_other_change(self):
        source=SOURCE+'\ndef annotation(o):\n    return 0\n'
        state=state_for();state['A']['code']=state['B']['code']=source
        state['_improvement_basis']='k'
        state['fps_baseline_evidence']={'measurements':[{'id':'unsafe','baseline':4,'direction':'decrease','minimum_gain':1}]}
        replies=['```python\ndef fight(o):\n    return {}\n\ndef annotation(o):\n    return 1\n```',
                 '```python\ndef fight(o):\n    return {"fire": False}\n```']
        with patch.object(loop,'candidate_context',return_value='context'), \
             patch.object(loop,'diagnose',return_value=json.dumps(artifact())), \
             patch.object(loop,'chat_text',side_effect=replies) as implement, \
             patch.object(loop,'check',return_value=(True,'PASS syntax: ok')), \
             patch.object(loop,'_passed_book',return_value=state['A']['strategy']), \
             patch.object(fps_context,'evidence',return_value='paired verdict'):
            loop.improve_code(load(),'fps',state,'facts','PASS syntax: ok',force=True)
            ref=state['_fps_tested_implementation']
            improvement_plan.finish(state,'1',False,['No measured gain'],tested_implementation=ref)
            # A missing file, a different parent, a stale book or a different hash
            # cannot redirect a repair to another implementation.
            job=state['improvement_plan']['jobs'][0]
            folder=self.root/'candidates/fps'
            self.assertIsNone(fps_context.tested_repair_source(job,source+'\n',state['A']['strategy'],folder))
            self.assertIsNone(fps_context.tested_repair_source(job,source,{'other':True},folder))
            with patch.dict(ref,sha256='mismatch'):
                self.assertIsNone(fps_context.tested_repair_source(job,source,state['A']['strategy'],folder))
            state['code_best']={}
            _,repaired=loop.improve_code(load(),'fps',state,'facts','PASS syntax: ok',force=True)
        self.assertIn('return 1',repaired)
        self.assertIn('exact previously tested implementation',str(implement.call_args.args[2]))
        self.assertEqual(state['A']['code'],source)

    def test_unchanged_repair_correction_can_edit_a_body_only(self):
        source='mode=1\ndef act(obs):\n    return {}\n'
        with patch.object(loop,'chat_json',return_value={'edits':[{'old':'return {}','new':'return dict()'}]}):
            self.assertIn('return dict()',loop.correct_unchanged_repair(load(),source,[{'role':'user','content':'cases'}],{}))
        with patch.object(loop,'chat_json',return_value={'edits':[{'old':'mode=1','new':'mode=2'},
                {'old':'return {}','new':'return dict()'}]}), self.assertRaises(loop.OmlxError):
            loop.correct_unchanged_repair(load(),source,[{'role':'user','content':'cases'}],{})

    def test_queue_shows_finished_plan_wait_and_fresh_matches_do_not_inherit_it(self):
        state = state_for(); state['B']['last'] = {'match_id': 'm'}
        state['session'] = {**sessions.new({'start_at': (datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()}), 'continuous_work': True}
        improvement_plan.install(state, 'fps', 'k', artifact())
        improvement_plan.finish(state, '1', True)
        row = next(r for r in improvement_queue.view({'fps': state}, {}, {}, 123)['items'] if r['game'] == 'fps')
        self.assertEqual(row['state'], 'waiting_result')
        self.assertEqual(row['plan']['jobs'][0]['status'], 'passed')
        state['B']['last']['match_id'] = 'next-match'
        self.assertIsNone(improvement_plan.view(state))


if __name__ == '__main__':
    unittest.main()
