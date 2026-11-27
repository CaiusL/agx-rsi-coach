import copy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from coach import bundle, fps_corner_aim
from coach.fps_compare import load

ROOT = Path(__file__).resolve().parents[2]


class CornerAimTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reports = []
            for name, source in (
                ('catalog', 'fps/tests/fixtures/fps_v22_navigation.py'),
                ('geometry', 'fps/runtime/agent.py'),
            ):
                package = root / name
                package.mkdir()
                bundle.write_fps_candidate(package, (ROOT / source).read_text(), {'default_site': 'A'})
                with patch.object(sys, 'path', list(sys.path)), patch.dict(sys.modules):
                    reports.append(fps_corner_aim.audit(package, load))
        cls.baseline, cls.candidate = reports

    def test_packages_reduce_cover_aim_on_both_splits_and_preserve_arrivals(self):
        result = fps_corner_aim.compare(self.baseline, self.candidate)
        self.assertEqual(result['status'], 'measured', result)
        self.assertTrue(result['gain'], result)
        self.assertFalse(result['regression'], result)
        self.assertGreaterEqual(result['baseline']['longest_cover_facing_s'], .3)
        self.assertGreater(result['candidate']['cases_with_opening'], result['baseline']['cases_with_opening'])
        for split in ('development', 'validation'):
            baseline, candidate = (result['splits'][split][side] for side in ('baseline', 'candidate'))
            self.assertLess(candidate['cover_facing_fraction'], baseline['cover_facing_fraction'])
            self.assertEqual(candidate['arrivals'], baseline['arrivals'])
            self.assertEqual(candidate['arrivals'], candidate['case_count'])

    def test_fallback_routes_progress_when_aim_has_no_open_angle_or_geometry(self):
        cases = self.candidate['cases']
        occluded = next(case for case in cases if case['occluded_layout'])
        unknown = next(case for case in cases if not case['geometry_available'])
        self.assertGreater(occluded['no_clear_angle_decisions'], 0)
        self.assertTrue(occluded['arrived'], occluded)
        self.assertTrue(unknown['arrived'], unknown)
        self.assertIsNone(unknown['error'])

    def test_lower_cover_exposure_cannot_hide_lost_arrival(self):
        candidate = copy.deepcopy(self.candidate)
        failed = candidate['cases'][0]
        failed['arrived'] = False
        result = fps_corner_aim.compare(self.baseline, candidate)
        self.assertFalse(result['gain'], result)
        self.assertTrue(result['regression'], result)
        self.assertIn(failed['id'], result['regression_cases'])

    def test_package_without_geometry_or_catalog_reports_unavailable(self):
        with tempfile.TemporaryDirectory() as directory:
            result = fps_corner_aim.audit(Path(directory), None)
        self.assertEqual(result['status'], 'unavailable')
        comparison = fps_corner_aim.compare(self.baseline, result)
        self.assertEqual(comparison['status'], 'unavailable')
        self.assertFalse(comparison['gain'])


if __name__ == '__main__':
    unittest.main()
