"""Exercise the historical bounded-runtime reference for explicit source checks."""

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from coach import fps_context, fps_protected_baseline, loop, validation_policy
from coach.omlx import OmlxError


class FPSProtectionWorkflowTests(TestCase):
    def setUp(self):
        store=Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(loop,'STATE',store))
        self.baseline=fps_protected_baseline.freeze(store)
        self.source=self.baseline['source']
        self.strategy=self.baseline['strategy']

    def test_historical_bounded_gate_blocks_navigation_drift(self):
        peek=self.source.replace('PEEK_LOOKAHEAD = 12.','PEEK_LOOKAHEAD = 11.')
        fight=self.source.replace('tolerance = math.atan2(radius, distance)',
                                  'tolerance = math.atan2(radius, distance) * .9')
        self.assertNotEqual(self.source,fight)
        ok,report=loop.check('fps',peek,self.strategy,contract_only=True,preserve_peek=True)
        self.assertFalse(ok)
        self.assertIn('Changed: PEEK_LOOKAHEAD',report)
        with patch.object(loop,'validate_candidate',return_value=(True,'PASS fps_peek_preservation: 7/7')) as gate:
            ok,report=loop.check('fps',fight,self.strategy,contract_only=True,preserve_peek=True)
        gate.assert_called_once_with('fps',fight,self.strategy,contract_only=True,preserve_peek=True)
        self.assertTrue(ok,report)
        self.assertIn('PASS fps_navigation_baseline:',report)
        self.assertIn('PASS fps_peek_preservation:',report)

    def test_exact_archive_cannot_substitute_a_navigation_helper(self):
        result=BytesIO()
        with ZipFile(BytesIO(self.baseline['archive'])) as original, ZipFile(result,'w') as changed:
            for name in original.namelist():
                data=original.read(name)
                changed.writestr(name,data+b'\n# edited helper\n' if name=='nav_geometry.py' else data)
        ok,report=loop.check('fps',self.source,self.strategy,contract_only=True,preserve_peek=True,archive=result.getvalue())
        self.assertFalse(ok)
        self.assertIn('Changed: nav_geometry.py',report)

    def test_historical_source_planner_treats_navigation_as_diagnostic(self):
        target={'id':'navigation:corner_aim','priority_domain':'navigation_recovery'}
        other={'id':'encounter:near_cue_acquisition_steps'}
        state={'fps_baseline_evidence':{'measurements':[target,other]},
               'fps_navigation_request':{'mode':'navigation_recovery'}}
        fps_context.protect_navigation_planning(state,self.baseline['manifest']['bundle_sha256'])
        self.assertEqual(state['fps_baseline_evidence']['measurements'],[other])
        base={'decision':'implement','hypothesis':'Test a source-grounded change',
              'measurement':{'id':'official_match_outcome'}}
        with patch.object(validation_policy,'experimental',return_value=True):
            with self.assertRaisesRegex(OmlxError,'outside routine experiments'):
                fps_context.validate_plan({**base,'function':'recover_navigation'},self.source,[],protected_navigation=True)
            self.assertEqual(fps_context.validate_plan({**base,'function':'fight'},self.source,[],protected_navigation=True),'implement')
