"""Exercise the side-peek audit on final packaged policy actions."""

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from coach import bundle, fps_side_peek
from coach.fps_compare import load
from coach.fps_side_peek import CONTROLS, EYE_HEIGHT, LONG_TURN, OPENINGS


ROOT = Path(__file__).resolve().parents[2]


class SidePeekTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory(prefix='fps-side-peek-test-')
        cls.addClassCleanup(directory.cleanup)
        cls.folder = Path(directory.name)
        source = (ROOT / 'fps/runtime/agent.py').read_text()
        bundle.write_fps_candidate(cls.folder, source, {'default_site': 'A'})
        with patch.object(sys, 'path', list(sys.path)), patch.dict(sys.modules):
            cls.result = fps_side_peek.audit(cls.folder, load)
        cls.cases = {case['id']: case for case in cls.result['cases']}

    def test_aims_into_a_side_opening_before_straight_travel_exposes_it(self):
        self.assertTrue(self.result['ok'], self.result)
        for layout, *_ in OPENINGS:
            with self.subTest(map_id=layout['id']):
                result = self.cases[layout['id']]
                self.assertTrue(result['ok'], result)
                self.assertLess(result['aim_error_before_deg'], 34.4)
                self.assertLess(result['aim_error_at_deg'], 34.4)

    def test_open_space_and_a_continuous_wall_do_not_trigger_the_side_check(self):
        for layout, *_ in CONTROLS:
            with self.subTest(map_id=layout['id']):
                result = self.cases[layout['id']]
                self.assertTrue(result['ok'], result)
                self.assertLess(result['max_course_error_deg'], 14.3)

    def test_clear_long_turn_is_preaimed_before_the_jiggle_range(self):
        result = self.cases[LONG_TURN[0]['id']]
        self.assertTrue(result['ok'], result)
        self.assertLess(result['early_aim_error_deg'], 20.1)

    def test_detects_a_policy_that_never_turns_during_the_approach(self):
        class RouteFacingPolicy:
            def init(self, context):
                pass

            def act(self, observation):
                return {'move_forward': 1.}

        result = fps_side_peek.audit(self.folder, lambda *_: RouteFacingPolicy())
        self.assertEqual(result['status'], 'measured')
        self.assertFalse(result['ok'])
        self.assertEqual(result['passed'], len(CONTROLS))
        self.assertTrue(all(case['failures'] for case in result['cases'] if not case['ok']))

    def test_missing_geometry_never_certifies_peek_behavior(self):
        with tempfile.TemporaryDirectory() as directory:
            result = fps_side_peek.audit(directory, lambda *_: self.fail('Loader should not run'))
        self.assertEqual(result['status'], 'unavailable')
        self.assertFalse(result['ok'])
        self.assertIn('geometry', result['reason'])


if __name__ == '__main__':
    unittest.main()
