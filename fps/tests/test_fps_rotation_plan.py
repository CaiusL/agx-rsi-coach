"""Validate the isolated CT rotation timing interface on real callbacks."""

import unittest

import pytest

from coach import fps_plan, fps_rotation_plan

class FPSRotationPlanTests(unittest.TestCase):
    def test_rejects_untyped_and_multi_lever_plans(self):
        for quiet, support in ((True, 5), (18, 3.5), (0, 5), (18, 11)):
            with self.subTest(quiet=quiet, support=support), self.assertRaises(ValueError):
                fps_rotation_plan.RotationPlan(quiet, support)
        with self.assertRaisesRegex(ValueError, "one CT rotation threshold"):
            fps_rotation_plan.evaluate(fps_rotation_plan.RotationPlan(12, 8))

    @pytest.mark.fps_archive
    def test_default_actions_and_earlier_later_guarded_decisions(self):
        for field, value, scenario, rotate_earlier in (
            ("quiet_seconds", 12, "quiet_paired_window", True),
            ("quiet_seconds", 22, "quiet_paired_window", False),
            ("support_seconds", 3, "support_paired_window", False),
            ("support_seconds", 8, "support_paired_window", True),
        ):
            with self.subTest(field=field, value=value):
                plan = fps_rotation_plan.RotationPlan(**{field: value})
                try:
                    verdict = fps_rotation_plan.evaluate(plan)
                except FileNotFoundError as exc:
                    self.skipTest(f"Local paired experiment inputs unavailable: {exc.filename}")
                self.assertTrue(verdict["ok"], [row for row in verdict["cases"] if not row["gameplay_passed"]
                                               or not row["cpu_passed"] or not row["default_actions_match"]])
                self.assertFalse(verdict["upload_eligible"])
                self.assertEqual(verdict["observed_stay_rotate_differences"], [scenario])
                cases = {row["fixture"]["name"]: row for row in verdict["cases"]}
                self.assertIsNotNone(cases[scenario]["candidate" if rotate_earlier else "baseline"]["departure"])
                self.assertIsNone(cases[scenario]["baseline" if rotate_earlier else "candidate"]["commit"])
                for guard in ("quiet_uncovered", "support_expires_during_contact", "observed_non_site_loss"):
                    self.assertIsNone(cases[guard]["candidate"]["commit"])

    @pytest.mark.fps_archive
    def test_versioned_runtime_uses_the_protected_plan_lane(self):
        try:
            reference = fps_plan.reference()
        except FileNotFoundError as exc:
            self.skipTest(f"Local admitted package inputs unavailable: {exc.filename}")
        package, identity = fps_rotation_plan._package(reference, fps_rotation_plan.RotationPlan())
        v1_protected = reference.identity["protected_sha256"]
        v2_protected = identity["protected_sha256"]
        self.assertEqual(set(v2_protected), set(v1_protected))
        for name, digest in v1_protected.items():
            if name != "agent.py":
                self.assertEqual(v2_protected[name], digest)
        self.assertEqual(fps_plan.verify(package), fps_plan.plan_reference().identity)
        with self.assertRaisesRegex(ValueError, "agent.py"):
            fps_plan.verify(package, book=reference.book)


if __name__ == "__main__":
    unittest.main()
