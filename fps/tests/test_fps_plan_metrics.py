import unittest

from coach import fps_plan_metrics as metrics


def pair(case_id, before, after, status=None, retakes=None):
    row = {"id": case_id,
           "reference": {"arrived": before, "elapsed_s": 10.0, "status": status} if before is not None else {"arrived": False, "status": status},
           "candidate": {"arrived": after, "elapsed_s": 10.0, "status": status} if after is not None else {"arrived": False, "status": status}}
    if retakes:
        row["reference"]["retakes"], row["candidate"]["retakes"] = retakes
    return row


class MetricContractTests(unittest.TestCase):
    def test_even_population_uses_statistics_median(self):
        self.assertEqual(metrics.median([-17.55, 15.10]), -1.225)

    def test_upper_middle_is_not_used(self):
        self.assertNotEqual(metrics.median([-17.55, 15.10]), 15.10)

    def test_odd_population(self):
        self.assertEqual(metrics.median([3.0]), 3.0)
        self.assertEqual(metrics.median([1.0, 2.0, 30.0]), 2.0)

    def test_empty_population(self):
        self.assertIsNone(metrics.median([]))

    def test_borgo_case_is_consistent_between_study_and_evaluator(self):
        from coach import fps_plan_evidence
        rows = [pair("borgo", True, True)]
        rows[0]["reference"]["retakes"] = {"A": {"objective_completed": True, "elapsed_s": 10.0},
                                           "B": {"objective_completed": True, "elapsed_s": 10.0}}
        rows[0]["candidate"]["retakes"] = {"A": {"objective_completed": True, "elapsed_s": -7.55},
                                           "B": {"objective_completed": True, "elapsed_s": 25.10}}
        gain, summary = fps_plan_evidence._objective_delta(rows)
        self.assertEqual(summary["median_completed_retake_delta_s"], -1.225)
        self.assertFalse(gain)  # A +15.1 s site regression cannot qualify via the median.
        self.assertEqual(summary["material_retake_regressions"], ["borgo:plant-B"])

    def test_both_failed_is_a_measured_failure_not_success(self):
        summary = metrics.summarize_pairs([pair("m", False, False)])
        self.assertEqual(summary["coverage"]["measured_pairs"], 1)
        self.assertEqual(summary["coverage"]["both_failure_pairs"], 1)
        self.assertFalse(summary["added_completions"])
        self.assertFalse(metrics.gain(summary))

    def test_not_run_is_not_measured(self):
        summary = metrics.summarize_pairs([pair("m", None, None, status="not_run")])
        self.assertEqual(summary["coverage"]["measured_pairs"], 0)
        self.assertEqual(summary["coverage"]["not_run_pairs"], 1)
        self.assertFalse(summary["objective_measurable"])
        self.assertFalse(metrics.admissible(summary))

    def test_both_completed_differs_from_neither_executed(self):
        executed = metrics.summarize_pairs([pair("m", True, True)])
        blocked = metrics.summarize_pairs([pair("m", None, None, status="not_run")])
        self.assertEqual(executed["coverage"]["both_success_pairs"], 1)
        self.assertEqual(blocked["coverage"]["both_success_pairs"], 0)
        self.assertTrue(executed["objective_measurable"])
        self.assertFalse(blocked["objective_measurable"])

    def test_lost_defuse_blocks_admissibility_and_gain(self):
        rows = [pair("m", True, True)]
        rows[0]["reference"]["retakes"] = {"A": {"objective_completed": True, "elapsed_s": 10.0}}
        rows[0]["candidate"]["retakes"] = {"A": {"objective_completed": False, "elapsed_s": 10.0}}
        lost = metrics.summarize_pairs(rows)
        self.assertEqual(lost["lost_defuses_after_setup"], ["m:plant-A"])
        self.assertFalse(metrics.admissible(lost))
        self.assertFalse(metrics.gain(lost))

    def test_infrastructure_error_is_unavailable_evidence(self):
        summary = metrics.summarize_pairs([pair("m", None, None, status="error")])
        self.assertEqual(summary["coverage"]["error_pairs"], 1)
        self.assertFalse(metrics.admissible(summary))

    def test_rank_prefers_admissibility_before_gain_flag(self):
        safe = {"ok": True, "gain": False,
                "summary": {"coverage": {"measured_pairs": 4, "not_run_pairs": 0, "unavailable_pairs": 0,
                                          "error_pairs": 0},
                            "median_completed_retake_delta_s": 0.0,
                            "median_completed_pair_time_delta_s": 0.0,
                            "added_defuses_after_setup": []}}
        qualified_but_incomplete = {"ok": True, "gain": True,
                                    "summary": {"coverage": {"measured_pairs": 1, "not_run_pairs": 3,
                                                              "unavailable_pairs": 0, "error_pairs": 0},
                                                "median_completed_retake_delta_s": -5.0,
                                                "median_completed_pair_time_delta_s": -5.0,
                                                "added_defuses_after_setup": ["x"]}}
        self.assertGreater(metrics.rank_key(safe), metrics.rank_key(qualified_but_incomplete))

    def test_late_retake_survival_does_not_offset_lost_defuses(self):
        # Synthetic same-foundation selector fixture: the published historical
        # associations are not present locally, so keep this case package-neutral.
        # Reference recovers 20/24 defuses; the candidate recovers 14/24 while
        # claiming better survival. Survival is not an objective vector and must
        # not make the six lost defuses eligible.
        candidate_rows = []
        incumbent_rows = []
        for index in range(24):
            candidate_row = pair(f"late-retake-{index:02d}", True, True)
            incumbent_row = pair(f"late-retake-{index:02d}", True, True)
            reference_done = index < 20
            candidate_done = index < 14
            candidate_row["reference"]["retakes"] = {
                "A": {"objective_completed": reference_done, "elapsed_s": 12.0}}
            candidate_row["candidate"]["retakes"] = {
                "A": {"objective_completed": candidate_done, "elapsed_s": 7.0 if candidate_done else 12.0}}
            candidate_row["reference"]["survival"] = 8
            candidate_row["candidate"]["survival"] = 24
            incumbent_row["reference"]["retakes"] = {
                "A": {"objective_completed": reference_done, "elapsed_s": 12.0}}
            incumbent_row["candidate"]["retakes"] = {
                "A": {"objective_completed": reference_done, "elapsed_s": 12.0}}
            candidate_rows.append(candidate_row)
            incumbent_rows.append(incumbent_row)

        candidate_summary = metrics.summarize_pairs(candidate_rows)
        incumbent_summary = metrics.summarize_pairs(incumbent_rows)

        self.assertEqual(len(candidate_summary["lost_defuses_after_setup"]), 6)
        self.assertFalse(metrics.gain(candidate_summary))
        self.assertFalse(metrics.admissible(candidate_summary))
        self.assertTrue(metrics.admissible(incumbent_summary))
        self.assertGreater(metrics.rank_key({"ok": True, "gain": False, "summary": incumbent_summary}),
                           metrics.rank_key({"ok": True, "gain": True, "summary": candidate_summary}))


if __name__ == "__main__":
    unittest.main()
