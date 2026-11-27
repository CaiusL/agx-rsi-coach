import copy
from contextlib import redirect_stdout
from io import StringIO
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from coach import __main__ as cli, fps_plan, fps_plan_workflow, loop, validate


class FPSPlanCLITests(unittest.TestCase):
    def test_dry_run_uses_local_plan_generation_without_touching_the_live_slot(self):
        cfg = SimpleNamespace()
        state = {'phase': 'play_B', 'A': {}, 'B': {
            'strategy': {'default_site': 'A'}, 'fps_plan': {'bundle_sha256': 'live'}, 'live_hash': 'live',
        }}
        live = copy.deepcopy(state['B'])
        candidate = {'id': 'draft', 'strategy': {'name': 'B draft', 'default_site': 'B'}, 'ready': True,
                     'release_files': {'archive': 'reviewed.zip'}}

        def propose(cfg, work, client, focus):
            work['fps_plan_attempts'] = [{'draft_id': 'draft'}]
            return candidate, 'PASS fps_plan_tactics: B selected', {}, 'implemented'

        with (patch.object(loop, 'GAMES', {'fps': {}}), patch.object(loop, 'load_state', return_value=state),
              patch.object(loop, 'save_state') as save, patch.object(loop, 'log') as log,
              patch.object(loop, 'propose', side_effect=AssertionError('legacy proposer')),
              patch.object(fps_plan_workflow, 'propose', side_effect=propose) as plan):
            loop.dry_run(cfg)

        plan.assert_called_once()
        passed_cfg, work, client, focus = plan.call_args.args
        self.assertIs(passed_cfg, cfg)
        self.assertIsNot(work, state)
        self.assertIsNone(client)
        self.assertEqual(focus, {})
        self.assertEqual(state['B'], live)
        self.assertNotIn('fps_plan_attempts', state)
        self.assertNotIn('draft', state)
        save.assert_not_called()
        self.assertIn('reviewed.zip', log.call_args.args[0])

    def test_gate_uses_the_exact_selected_plan_snapshot(self):
        draft = {'validation_stage': fps_plan_workflow.STAGE, 'code': 'selected source',
                 'strategy': {'name': 'B draft'}}
        with (patch.object(loop, 'load_state', return_value={'draft': draft}),
              patch.object(fps_plan_workflow, 'scope', return_value=(b'reviewed archive', {})) as scope,
              patch.object(fps_plan, 'plan_reference', side_effect=AssertionError('wrong reference')),
              patch.object(validate, 'check', return_value=(True, 'PASS fixture')) as check,
              redirect_stdout(StringIO()), self.assertRaises(SystemExit) as result):
            cli.gate()

        self.assertEqual(result.exception.code, 0)
        scope.assert_called_once_with(draft)
        check.assert_called_once_with('fps', draft['code'], draft['strategy'], archive=b'reviewed archive',
                                      preserve_peek=True, plan_only=True)

    def test_gate_stops_if_the_selected_plan_snapshot_changed(self):
        with (patch.object(loop, 'load_state', return_value={'draft': {'fps_plan': {}}}),
              patch.object(fps_plan_workflow, 'scope', side_effect=ValueError('bundle differs')),
              patch.object(validate, 'check') as check,
              self.assertRaisesRegex(SystemExit, 'bundle differs')):
            cli.gate()

        check.assert_not_called()
