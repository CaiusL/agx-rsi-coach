import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from coach import fps_development, fps_live_budget, fps_match_data, fps_plan, fps_plan_workflow, loop
from coach.config import load
from coach.omlx import OmlxError
from tests.support import fps_state


class DevelopmentProbeTests(unittest.TestCase):
    def test_probe_uses_the_requested_gap_and_matches_the_source(self):
        source = 'def init(context): pass\ndef act(observation): return {"yaw_rate": 0.0}\n'
        for name, gap in fps_development.SCENARIOS.items():
            if gap is None:continue
            result = fps_development.run(name, source, {}, .96)
            self.assertEqual((result['cue_gap_ticks'], result['cases']), (gap, 8))
            self.assertEqual(len(result['source_sha256']), 64)
            self.assertLessEqual(len(result['diagnostic_examples']),2)
            sample=result['diagnostic_examples'][0]['controller_samples'][0]
            self.assertEqual(sample['match_tick'],1200+gap)
            self.assertTrue(sample['observed_coarse_cues'])
            self.assertEqual(sample['controller_before'],{})
            self.assertEqual(sample['controller_after'],{})
        self.assertEqual(fps_development.run('cue_refresh_36_ticks', source, {}, None)['status'], 'unavailable')

    def test_navigation_probe_does_not_require_a_view_angle_calibration(self):
        source='def init(context): pass\ndef act(observation): return {}\n'
        result=fps_development.run('blocked_corridor_recovery',source,{},None)
        self.assertEqual(result['status'],'measured')
        self.assertEqual((len(result['cases']),result['arrived'],result['errors']),(18,0,0))

    def test_planner_receives_one_measurement_then_can_defer(self):
        requested = {'decision':'need_evidence', 'probe':'cue_refresh_30_ticks', 'reason':'Inspect an earlier cue'}
        measured = {'status':'measured', 'acquired':3, 'cases':8}
        run = Mock(return_value=measured)
        with patch.object(loop, 'chat_text', return_value=json.dumps(requested)), patch.object(
                loop, 'chat_json', return_value={**requested,'development_probe':{'acquired':80}}) as followup:
            plan = json.loads(loop.diagnose(load(), 'fps', [{'role':'user','content':'evidence'}], development_probe=run))
        run.assert_called_once_with(requested['probe'])
        self.assertEqual(plan['development_probe'], measured)
        self.assertEqual(plan['decision'], 'need_evidence')
        self.assertNotIn('probe', plan)
        self.assertIn(json.dumps(measured), followup.call_args.args[2][-1]['content'])

    def test_unknown_tool_never_runs(self):
        call = Mock()
        with patch.object(loop, 'chat_text', return_value='{"decision":"need_evidence","probe":"upload"}'):
            with self.assertRaises(OmlxError):
                loop.diagnose(load(), 'fps', [{'role':'user','content':'evidence'}], development_probe=call)
        call.assert_not_called()

    def test_pending_trace_does_not_block_controlled_plan_trials_or_supply_hosted_evidence(self):
        try:
            fps_plan.reference()
        except FileNotFoundError as exc:
            self.skipTest(f'Local admitted package inputs unavailable: {exc.filename}')
        state = fps_state()
        state['A']['last'] = {'match_id':'pending', 'status':'succeeded', 'seat':0}
        with (patch.object(loop, 'save_state'), patch('coach.match_retention.latest_only', return_value=True),
              patch.object(loop.fps_evaluation, 'corpus', side_effect=AssertionError('legacy corpus')),
              patch.object(loop.training, 'read', return_value={'status':'preparing'}) as queue,
              patch.object(loop, 'write_plan') as rewrite,
              patch.object(loop, 'chat_json', return_value={'decision':'no_change','reason':'Hold selection'}) as generate):
            loop.manual_improve(load(), 'fps', state, Mock())
        queue.assert_called_once()
        rewrite.assert_not_called()
        generate.assert_called_once()
        packet=json.loads(generate.call_args.args[2][1]['content'])
        self.assertEqual(packet['hosted_context'],{'status':'unverified','match_id':'pending'})
        self.assertEqual(state['fps_planning']['context'],fps_plan_workflow.planning_context(load(),state))

    def test_hosted_evidence_requires_matching_version_hash_and_healthy_callbacks(self):
        summary={
            'match_id':'match','seat':0,'version_id':'admitted-version','source_hash':'admitted-hash',
            'rules_version':'rsi-fps-5.5','sha256':'verified-export','counts':{},'calls':100,
            'examples':{},'behavior':{},'outcome':{'round_wins':[13,1]},
        }
        reference=Mock(identity={'reference':{'agx_version_id':'admitted-version','bundle_sha256':'admitted-hash'}},
                       book={'name':'admitted-plan'})
        focus={'match_id':'match','seat':0,'training':{'sha256':'verified-export'}}
        with (patch.object(fps_live_budget,'_verified_release_trace',return_value=Path('verified.jsonl')),
              patch.object(loop.training,'summarize',return_value=summary) as summarize):
            result=fps_plan_workflow.hosted_context({},focus,reference)
            self.assertEqual(result['status'],'verified_runtime_observation')
            self.assertEqual(result['played_name'],'admitted-plan')
            summarize.assert_called_once_with(Path('verified.jsonl'),'fps','match',0)
            for field in ('source_hash','version_id','sha256'):
                with self.subTest(field=field):
                    summarize.return_value={**summary,field:'mismatch'}
                    expected='invalid_export' if field=='sha256' else 'unattributed_export'
                    self.assertEqual(fps_plan_workflow.hosted_context({},focus,reference)['status'],expected)
            summarize.return_value={**summary,'counts':{'fault_calls':1},'examples':{'recorded_fault':'runtime'}}
            fault=fps_plan_workflow.hosted_context({},focus,reference)
            self.assertEqual((fault['status'],fault['first_fault']),('faulted_export','runtime'))


class PublicExportRetryTests(unittest.TestCase):
    def test_retry_downloads_only_the_malformed_or_incomplete_artifact(self):
        focus = {'match_id':'c0858dff-6503-4a78-8dbc-be534017a969', 'status':'succeeded', 'seat':2}
        frames = json.dumps({'match_tick':0,'round_index':0,'players':[]}).encode()
        files = {'events':b'{"type":"match_end","match_tick":0}', 'static':b'{}', 'frames':frames}
        for bad in (b'{"', b'', b'\x1f\x8b\x08'):
            with self.subTest(bad=bad), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                calls = []
                def download(path, params, target, timeout):
                    kind = path.rsplit('/', 1)[1]
                    calls.append(kind)
                    target.write_bytes(bad if kind == 'frames' and calls.count(kind) == 1 else files[kind])
                    return 200, {}
                client = Mock(download=download)
                with patch.object(fps_match_data, 'STORE', folder), patch.object(
                        fps_match_data.training,'paths',return_value=(folder/'absent',folder/'absent-summary')), patch(
                        'coach.public_match_data.time.time',return_value=100):
                    result = fps_match_data.read(client, focus, background=False)
                    self.assertEqual(result['status'], 'unavailable')
                    self.assertFalse((folder/focus['match_id']/'frames.download').exists())
                    with patch('coach.public_match_data.time.time',return_value=221):
                        self.assertEqual(fps_match_data.read(client, focus, background=False)['status'], 'verified')
                self.assertEqual(calls, ['events','static','frames','frames'])
