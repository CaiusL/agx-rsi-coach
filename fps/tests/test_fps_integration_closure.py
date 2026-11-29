"""Self-contained regressions for FPS evaluator and lifecycle integration."""
import unittest

from coach import fps_plan_metrics as metrics, fps_research


class CoverageTests(unittest.TestCase):
    def test_required_missing_nested_retake_is_not_a_gain(self):
        arms = {"arrived": True, "elapsed_s": 20.0, "status": "measured"}
        before = {**arms, "retakes": {"A": {"objective_completed": True, "elapsed_s": 12.0},
                                     "B": {"status": "not_run"}}}
        after = {**arms, "elapsed_s": 10.0,
                 "retakes": {"A": {"objective_completed": True, "elapsed_s": 8.0}}}
        summary = metrics.summarize_pairs([{"id": "ct", "role": "defender",
                                           "reference": before, "candidate": after}])
        self.assertEqual(summary["retake_coverage"]["required_pairs"], 2)
        self.assertEqual(summary["retake_coverage"]["not_run_pairs"], 1)
        self.assertFalse(metrics.admissible(summary))
        self.assertFalse(metrics.gain(summary))

    def test_rotation_objective_gain_survives_decision_only_guard_population(self):
        a = {"objective_completed": False, "status": "fuse_expired"}
        b = {"objective_completed": True, "status": "completed", "elapsed_after_reveal_s": 10.0}
        def arm(objective):
            return {"objective": objective, "expected_guard_observed": True, "errors": []}
        rows = [
            {"map_id": "m", "scenario": "retake", "fixture": {"reveal_tick": 10},
             "reference": arm(a), "candidate": arm(b)},
            {"map_id": "m", "scenario": "retain", "fixture": {},
             "reference": arm(None), "candidate": arm(None)},
        ]
        summary = metrics.merge_rotation_objectives(metrics.summarize_pairs([]), rows, rotation_only=True)
        summary["evidence_level"] = "L3"
        self.assertTrue(summary["objective_measurable"])
        self.assertEqual(summary["coverage"]["measured_pairs"], 1)
        self.assertEqual(summary["rotation_guard_coverage"]["required_pairs"], 2)
        self.assertTrue(metrics.gain(summary))
        self.assertTrue(fps_research._safe(summary, {"status": "measured", "ok": True}))
        rows[0]["candidate"]["objective"] = None
        missing = metrics.merge_rotation_objectives(metrics.summarize_pairs([]), rows, rotation_only=True)
        self.assertFalse(metrics.gain(missing))

    def test_small_deadline_margin_regression_blocks_gain(self):
        before = {"arrived": True, "elapsed_s": 20.0, "retakes": {
            "A": {"objective_completed": True, "elapsed_s": 10.0, "fuse_margin_s": 1.2}}}
        after = {"arrived": True, "elapsed_s": 10.0, "retakes": {
            "A": {"objective_completed": True, "elapsed_s": 10.5, "fuse_margin_s": 0.7}}}
        summary = metrics.summarize_pairs([{"id": "m", "reference": before, "candidate": after}])
        self.assertFalse(metrics.gain(summary))
        self.assertEqual(summary["material_retake_regressions"], ["m:plant-A"])
