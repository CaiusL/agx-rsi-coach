import hashlib
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from coach import fps_engine_maps, fps_live_budget, fps_obstruction_trial, fps_plan, fps_plan_evidence
from coach import loop, release, validate, validation_policy
from coach.omlx import OmlxError
from tests.test_draft_upload import state_for


class PeekWorkflowTests(unittest.TestCase):
    def setUp(self):
        try:
            self.reference = fps_plan.reference()
        except FileNotFoundError as exc:
            self.skipTest(f'Local admitted package inputs unavailable: {exc.filename}')
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        gate = root / 'peek-test-gate.py'
        gate.write_text(
            'import sys\nfrom unittest.mock import patch\n'
            f'sys.path.insert(0, {str(validate.GATE.parents[2])!r})\n'
            'from coach.gate_fps import main\n'
            'with patch("coach.fps_mirage_seat2.check_packaged_agent", '
            'return_value={"ok": True, "detail": "Passed in this peek workflow test"}):\n'
            '    raise SystemExit(main())\n'
        )
        self.enterContext(patch.object(validate, 'GATE', gate))
        self.enterContext(patch.object(loop, 'STATE', root))
        self.enterContext(patch.object(release, 'STORE', root / 'releases'))
        self.enterContext(patch.object(loop, 'save_state'))
        self.enterContext(patch.object(loop, 'log'))
        self.enterContext(patch.object(validation_policy, 'mode', return_value='experimental'))
        self.replay = self.enterContext(patch.object(validation_policy, 'replay', return_value=(True, 'PASS recorded_inputs: valid')))
        self.tactics = self.enterContext(patch.object(fps_plan_evidence, 'evaluate', return_value={'ok': True, 'gain': 1}))
        self.enterContext(patch.object(fps_obstruction_trial, 'plan_preservation',
                                     return_value={'ok': True, 'identity': {}, 'routes': {}}))
        self.enterContext(patch.object(fps_engine_maps, 'maps', return_value=[]))
        self.runtime = self.enterContext(patch.object(fps_live_budget, 'release_check', return_value=(True, 'PASS runtime_callbacks: valid')))
        self.cfg = SimpleNamespace(omlx_url='local', omlx_model='test', omlx_key='')
        self.book = self.reference.book
        self.code = self.reference.members['agent.py'].decode()
        self.regressed = self.code.replace('look = _side_peek_look(eye, eye_height, next_point, geometry)', 'look = None')
        self.assertNotEqual(self.regressed, self.code)

    def test_manual_improve_retains_passing_draft_if_model_removes_peek(self):
        state = state_for()
        bad_reply = {'expect_site': 'B', 'code': self.regressed}
        with patch.object(loop, 'chat_json', side_effect=[{'default_site': 'B'}, bad_reply, bad_reply]):
            loop.manual_improve(self.cfg, 'fps', state, None)
            saved = state['draft'].copy()
            self.assertTrue(state['draft']['peek_preservation_required'])
            self.assertIn('PASS fps_peek_preservation:', state['draft']['report'])
            with self.assertRaisesRegex(OmlxError, 'failed validation'):
                loop.manual_improve(self.cfg, 'fps', state, None)
        self.assertEqual(state['draft'], saved)

        with (patch.object(loop, 'chat_json', return_value={'expect_site': 'B'}),
              patch.object(loop, 'validate_candidate', return_value=(
                  False, 'FAIL fps_peek_preservation: generated-side-peek-right')) as gate):
            loop.manual_improve(self.cfg, 'fps', state, None)
        self.assertEqual(fps_plan.read_book(gate.call_args.kwargs['archive'])['expect_site'], 'B')
        self.assertEqual(state['draft'], saved)
        self.assertIn('fps_peek_preservation', state['manual_result']['blockers'])
        self.tactics.assert_called_once()

    def test_predating_model_draft_fails_exact_preflight_before_upload(self):
        state = state_for()
        draft = {'strategy': self.book, 'code': self.regressed, 'ready': True, 'anchor_id': 'played',
                 'context': 'earlier-evaluator', 'revision': 1, 'optimization_goal': 'quality'}
        state['draft'] = draft
        selected = draft['id'] = loop.draft_id(draft)
        with patch.object(loop, 'ensure_live') as submit:
            self.assertFalse(loop.upload_draft(None, 'fps', state, Mock(), selected))
        self.assertIn('fps_plan_scope', state['manual_result']['blockers'])
        submit.assert_not_called()
        self.runtime.assert_not_called()
        self.replay.assert_not_called()

    def test_release_and_runtime_validate_the_same_passing_archive(self):
        state = state_for()
        with patch.object(loop, 'chat_json', return_value={'default_site': 'B'}):
            loop.manual_improve(self.cfg, 'fps', state, None)
        draft = state['draft']
        archive = Path(draft['release_files']['archive']).read_bytes()
        error, report = loop.validate_release('fps', state, draft['id'])
        self.assertIsNone(error, report)
        self.assertIn('PASS fps_peek_preservation:', report)
        self.assertEqual([call.args[0] for call in self.runtime.call_args_list], [archive, archive])
        self.assertEqual(state['release_preflight']['runtime_bundle_sha256'], hashlib.sha256(archive).hexdigest())

        bad_archive = BytesIO()
        with ZipFile(BytesIO(archive)) as original, ZipFile(bad_archive, 'w') as changed:
            for name in original.namelist():
                changed.writestr(name, self.regressed.encode() if name == 'agent.py' else original.read(name))
        ok, report = validate.check('fps', self.code, draft['strategy'], plan_only=True,
                                    preserve_peek=True, archive=bad_archive.getvalue())
        self.assertFalse(ok, report)
        self.assertIn('FAIL package_integrity:', report)

        # The explicit source gate must still catch the behavioral regression.
        ok, report = validate.check('fps', self.code, draft['strategy'], preserve_peek=True,
                                    archive=bad_archive.getvalue())
        self.assertFalse(ok, report)
        self.assertIn('FAIL fps_peek_preservation:', report)

    def test_pending_legacy_automatic_rewrite_cannot_upload_after_regression(self):
        state = state_for()
        state['B'].update(code=self.regressed, strategy=self.book, live_hash=None)
        state['code_best'] = {'book': self.book, 'code': self.regressed}
        state['plan_ready'] = True
        with patch.object(loop, 'upload') as submit:
            self.assertFalse(loop.ensure_live(None, 'fps', state, Mock(), 'B', True))
        submit.assert_not_called()
        self.runtime.assert_not_called()


if __name__ == '__main__':
    unittest.main()
