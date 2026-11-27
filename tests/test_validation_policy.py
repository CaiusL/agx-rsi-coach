import copy
import json
from pathlib import Path
import tempfile
from subprocess import CompletedProcess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from coach import (fps_engine_maps, fps_evaluation, fps_live_budget, fps_obstruction_trial, fps_plan,
                   fps_plan_evidence, fps_plan_workflow, loop, racing_evaluation, release, training,
                   validate, validation_policy as policy)
from coach.strategies import seed
from tests.test_draft_upload import state_for


class ExperimentalAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(policy,'ROOT',self.root))
        (self.root/'state').mkdir()
        self.enterContext(patch.object(loop,'STATE',self.root/'state'))
        self.enterContext(patch.object(release,'STORE',self.root/'releases'))
        self.config=self.root/'state/validation-policy.json'
        self.config.write_text(json.dumps({'games':{'fps':'experimental','racing':'experimental'}}))

    def reference(self, *, schema=fps_plan.ADMITTED_SCHEMA):
        try:
            return fps_plan.plan_reference(schema)
        except FileNotFoundError as exc:
            self.skipTest(f'Local admitted package inputs unavailable: {exc.filename}')

    def assessment_probes(self, tactical):
        self.enterContext(patch.object(fps_engine_maps,'maps',return_value=[]))
        self.enterContext(patch.object(fps_obstruction_trial,'plan_preservation',return_value={
            'ok':True,'identity':{'fixture':'preserved'},'routes':{},
        }))
        self.enterContext(patch.object(fps_evaluation,'assess',side_effect=AssertionError('Legacy behavioral evaluator used')))
        self.gate=self.enterContext(patch.object(loop,'validate_candidate',return_value=(True,'PASS syntax: valid')))
        self.runtime=self.enterContext(patch.object(fps_live_budget,'release_check',return_value=(True,'PASS runtime_callbacks: valid')))
        self.tactical=self.enterContext(patch.object(fps_plan_evidence,'evaluate',return_value=tactical))

    def sealed_plan(self,state):
        reference=self.reference()
        book=fps_plan.apply_proposal(reference.book,{'buy_style':'armor_pistol'})
        archive=fps_plan.build(book)
        draft={'strategy':book,'code':reference.members['agent.py'].decode(),'ready':True,
               'validation_stage':fps_plan_workflow.STAGE,
               'fps_plan':{**fps_plan.verify(archive,book=book),'lever':'buy_style'}}
        draft['id']=loop.draft_id(draft)
        draft['release_files']=release.prepare('fps',state,draft,archive=archive)
        state['draft']=draft
        return draft,archive

    def test_tactical_failure_is_warning_but_contract_fault_still_blocks(self):
        checks=[{'name':n,'ok':ok,'detail':n} for n,ok in
                [('syntax',True),('init',True),('action_keys',True),('aim_control',False),('attack_plants',False)]]
        raw={'ok':False,'checks':checks,'report':'original'}
        ok,report=policy.functional(raw,'fps')
        self.assertTrue(ok);self.assertIn('WARN aim_control:',report)
        self.assertNotIn('FAIL attack_plants',report);self.assertFalse(raw['ok'])
        checks[0]['ok']=False
        self.assertFalse(policy.functional(raw,'fps')[0])
        self.assertFalse(policy.functional({'checks':[]},'fps')[0])

    def test_plan_preservation_failures_are_blocking_under_experimental_admission(self):
        reference = self.reference()
        failures = ('navigation_jitter_recovery', 'combat_smg_cadence', 'defend_defuses')
        payload = {'ok': False, 'checks': [{'name': 'package_integrity', 'ok': True}] +
                   [{'name': name, 'ok': False} for name in failures],
                   'report': '\n'.join(f'FAIL {name}: fixture failed' for name in failures)}
        gate = CompletedProcess([], 1, stdout=json.dumps(payload), stderr='')

        with patch.object(validate.subprocess, 'run', return_value=gate) as run:
            passed, report = validate.check(
                'fps', reference.members['agent.py'].decode(), reference.book,
                archive=reference.bundle, preserve_peek=True, plan_only=True)

        self.assertFalse(passed)
        for name in failures:
            self.assertIn(f'FAIL {name}:', report)
        self.assertIn('--plan-only', run.call_args.args[0])
        self.assertNotIn('--contract-only', run.call_args.args[0])

    def test_contract_only_probe_reports_legal_actions_but_requires_the_obstruction_replay(self):
        code='def init(c):pass\ndef act(o):return {}\n'
        ok,report=validate.check('fps',code,seed('fps'),contract_only=True)
        self.assertFalse(ok,report)
        self.assertIn('PASS action_contract_attack:',report)
        self.assertIn('FAIL fps_mirage_seat2_obstruction:',report)

    def test_contract_only_probe_rejects_invalid_types_and_crashes(self):
        code='def init(c):pass\ndef act(o):return {}\n'
        for expression in ('{"fire":1}','{"move_forward":float("nan")}','None'):
            ok,report=validate.check('fps',code.replace('{}',expression),seed('fps'),contract_only=True)
            self.assertFalse(ok,report)
            self.assertIn('FAIL action_contract_attack:',report)
        ok,report=validate.check('fps',code.replace('return {}','raise RuntimeError("broken")'),seed('fps'),contract_only=True)
        self.assertFalse(ok,report)
        self.assertIn('FAIL runtime:',report)

    def test_behavioral_measurements_are_not_rewritten_as_success(self):
        raw={'ok':False,'reasons':['No measured gain','Response regression'],'regressions':['encounter_entry']}
        saved=copy.deepcopy(raw);result=policy.annotated('fps',raw)
        self.assertTrue(result['admission']['allowed']);self.assertFalse(result['ok'])
        self.assertEqual(raw,saved)
        self.assertTrue(fps_evaluation.report(result).startswith('WARN offline_experiment:'))
        breakdown=fps_evaluation.validation_breakdown(result,'PASS syntax: valid')
        self.assertFalse(breakdown['offline_passed']);self.assertTrue(breakdown['behavioral_advisory'])

    def test_runtime_replay_failure_is_never_waived_but_missing_data_is_disclosed(self):
        with patch.object(training,'check_replay',return_value=(False,'FAIL recorded_inputs: invalid action')):
            self.assertFalse(policy.replay('fps','source',{}, {})[0])
        with patch.object(training,'check_replay',side_effect=training.EvidenceUnavailable('Export pending')):
            ok,report=policy.replay('fps','source',{}, {})
            self.assertTrue(ok);self.assertIn('UNKNOWN',report)

    def test_caught_exception_with_legal_fallback_is_advisory_but_uncaught_error_blocks(self):
        facts={'calls':10,'swallowed_errors':2,'exceptions':0,'invalid_returns':0}
        with patch.object(training,'check_replay',return_value=(False,'FAIL recorded_inputs: '+json.dumps(facts))):
            ok,report=policy.replay('fps','source',{}, {})
            self.assertTrue(ok);self.assertIn('caught exceptions remain advisory',report)
        for field in ('exceptions','invalid_returns','wrong_track_calls'):
            bad={**facts,field:1}
            with patch.object(training,'check_replay',return_value=(False,'FAIL recorded_inputs: '+json.dumps(bad))):
                self.assertFalse(policy.replay('fps','source',{}, {})[0])

    def test_new_plan_does_not_need_a_fixture_id_or_invented_numeric_gain(self):
        reference=self.reference()
        proposal={'default_site':'B','thesis':'Compare settled plant work on paired starts.'}
        candidate=fps_plan.apply_proposal(reference.book,proposal)
        self.assertEqual(fps_plan.changed_lever(reference.book,candidate),'default_site')
        self.assertEqual(candidate['thesis'],proposal['thesis'])
        for extra in ({'function':'act'},{'fixture_id':'example'},{'gain':1.5}):
            with self.assertRaises(ValueError):
                fps_plan.apply_proposal(reference.book,{**proposal,**extra})

    def test_upload_preflight_runs_plan_checks_on_the_exact_archive_and_blocks_runtime_faults(self):
        state=state_for()
        draft,archive=self.sealed_plan(state)
        self.assessment_probes({'ok':True,'gain':False,'reason':'Legal buy tradeoff'})
        with patch.object(fps_plan_workflow,'release_key',return_value='fixture'):
            error,report=loop.validate_release('fps',state,draft['id'])
            self.assertIsNone(error,report)
            self.assertIn('PASS fps_plan_tactics:',report)
            self.gate.assert_called_once_with('fps',draft['code'],draft['strategy'],archive=archive,
                                              preserve_peek=True,plan_only=True)
            self.runtime.assert_called_once_with(archive,{},[])
            self.assertEqual(self.tactical.call_args.args[1],archive)
            state.pop('release_preflight',None)
            self.runtime.return_value=(False,'FAIL runtime_callbacks: invalid return')
            error,report=loop.validate_release('fps',state,draft['id'])
            self.assertIsNotNone(error)
            self.assertIn('FAIL runtime_callbacks:',report)
            self.tactical.assert_called_once()
        self.assertIsNotNone(loop.validate_release('fps',state,'wrong-identity')[0])

    def test_experimental_plan_admission_preserves_no_gain_and_requires_an_emitted_decision(self):
        reference=self.reference(schema=fps_plan.SCHEMA)
        state=state_for()
        cfg=SimpleNamespace(omlx_url='local',omlx_model='test',omlx_key='')
        self.assessment_probes({'ok':True,'gain':False,'reason':'Legal buy tradeoff','summary':{'decision_changes':12}})
        with patch.object(loop,'chat_json',return_value={'buy_style':'armor_pistol'}):
            loop.manual_improve(cfg,'fps',state,None)
        draft=state['draft']
        self.assertTrue(draft['ready'])
        self.assertEqual(draft['code'],reference.members['agent.py'].decode())
        self.assertTrue(draft['assessment']['ok'])
        self.assertFalse(draft['assessment']['gain'])
        self.assertFalse(draft['match_validated'])
        self.tactical.return_value={'ok':False,'gain':False,'reason':'No changed decision'}
        self.assertFalse(fps_plan_workflow.assess(draft,{})[0])
        self.config.write_text(json.dumps({'games':{'fps':'strict'}}))
        self.tactical.return_value={'ok':True,'gain':False,'reason':'Legal buy tradeoff'}
        self.assertFalse(fps_plan_workflow.assess(draft,{})[0])

    def test_racing_simulator_and_incumbent_verdicts_are_advisory(self):
        base={'strategy':seed('racing'),'code':'baseline'};candidate={'strategy':{**seed('racing'),'preview':.15},'code':'candidate'}
        result=racing_evaluation.choose(candidate,{},base,{'ok':False,'status':'no_local_rollout_gain','reasons':['No predicted progress gain']})
        self.assertTrue(result['ok']);self.assertFalse(result['advisory_decision']['ok'])
        self.assertEqual(result['status'],'experimental_trial')
        self.assertTrue(policy.driver_allowed({'ok':False,'facts':{'changed_active_actions':0,'baseline_errors':2}}))
        self.assertFalse(policy.driver_allowed({'ok':False,'facts':{'invalid_returns':1}}))

    def test_strict_policy_and_invalid_configuration_do_not_disable_checks(self):
        self.config.write_text('[]')
        self.assertEqual(policy.mode('fps'),'strict')
        self.assertFalse(policy.allows_behavior('fps',{'ok':False}))
        self.assertEqual(policy.functional({'ok':False,'report':'FAIL aim_control'},'fps'),(False,'FAIL aim_control'))


if __name__=='__main__':unittest.main()
