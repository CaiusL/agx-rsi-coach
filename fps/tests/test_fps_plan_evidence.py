"""Check the evidence against normal callbacks from the admitted runtime."""

import unittest

import pytest

from coach import fps_engine_maps, fps_plan, fps_plan_evidence

pytestmark = pytest.mark.fps_archive


class PlanEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.reference = fps_plan.reference()
        except FileNotFoundError as exc:
            raise unittest.SkipTest("The local admitted FPS package is unavailable") from exc

    def evaluate(self, lever, value, *, reference=None, expected_ok=True, **options):
        reference = reference or self.reference
        candidate = fps_plan.build(fps_plan.apply_proposal(reference.book, {lever: value}))
        result = fps_plan_evidence.evaluate(reference.bundle, candidate, lever=lever, **options)
        self.assertEqual(result["status"], "measured", result.get("reason"))
        self.assertEqual(result["ok"], expected_ok, result.get("reason"))
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["identity"]["packages"]["candidate"]["bundle_sha256"],
                         fps_plan.verify(candidate)["bundle_sha256"])
        self.assertTrue(result["identity"]["fixture_sha256"])
        return result

    def borgo(self):
        records = [record for record in fps_engine_maps.maps() if record["map"]["id"].startswith("borgo-")]
        if not records:
            self.skipTest("The local Borgo public map is unavailable")
        return records

    def test_buy_pairs_measure_decisions_and_deadline_without_claiming_a_gain(self):
        verdict = self.evaluate("buy_style", "armor_pistol")
        self.assertFalse(verdict["gain"])
        self.assertEqual(verdict["summary"]["paired_cases"], 22)
        self.assertEqual(verdict["summary"]["decision_changes"], 12)
        cases = {row["id"]: row for row in verdict["cases"]}
        for side, primary in (("attack", "ak47"), ("defend", "m4a1")):
            full = cases[f"{side}:full_budget"]
            self.assertEqual(full["reference"]["emitted_first_purchase"], primary)
            self.assertEqual(full["candidate"]["intended_first_purchase"], "armor")
            self.assertEqual(full["candidate"]["emitted_first_purchase"], "armor")
            self.assertGreater(full["cash_difference"], 0)
            self.assertIsNotNone(cases[f"{side}:at_deadline"]["candidate"]["emitted_first_purchase"])
            self.assertIsNone(cases[f"{side}:after_deadline"]["candidate"]["emitted_first_purchase"])
            self.assertFalse(cases[f"{side}:owned_fallback"]["decision_changed"])

    def test_paired_site_rollouts_keep_candidate_objective_and_share_spawn_resets(self):
        borgo = self.borgo()

        t_verdict = self.evaluate("default_site", "B", records=borgo)
        self.assertEqual(len(t_verdict["cases"]), 4)
        for pair in t_verdict["cases"]:
            for arm, site in (("reference", "A"), ("candidate", "B")):
                self.assertEqual(pair[arm]["emitted_decision"]["site"], site)
                self.assertEqual(pair[arm]["first_objective_command"]["site"], site)
                if pair["role"] == "carrier":
                    self.assertEqual(pair[arm]["max_consecutive_objective_work_s"], 3.0)
                else:
                    self.assertIsNone(pair[arm]["objective_completed"])
        self.assertEqual({row["role"] for row in t_verdict["cases"]}, {"carrier", "support"})
        self.assertEqual({row["reset"] for row in t_verdict["cases"]}, {"standard", "held_out"})

        ct_verdict = self.evaluate("expect_site", "B", records=borgo)
        self.assertEqual(len(ct_verdict["cases"]), 2)
        for pair in ct_verdict["cases"]:
            for arm, site in (("reference", "A"), ("candidate", "B")):
                self.assertEqual(pair[arm]["emitted_decision"]["site"], site)
                retakes = pair[arm]["retakes"]
                self.assertEqual(set(retakes), {"A", "B"})
                self.assertEqual(retakes[site]["objective_work_s"], 5.0)
                self.assertEqual(retakes["A"]["start"], retakes["B"]["start"])
                self.assertEqual(retakes["A"]["yaw"], retakes["B"]["yaw"])
                for bomb_site, reveal in retakes.items():
                    self.assertEqual(reveal["bomb_site"], bomb_site)
                    self.assertEqual(reveal["reveal_tick"], fps_plan_evidence.DEFUSE_REVEAL_TICK)
                    self.assertEqual(reveal["status"], "measured")
        self.assertEqual(len(ct_verdict["rotations"]), 8)
        for row in ct_verdict["rotations"]:
            self.assertTrue(row["reference"]["expected_guard_observed"], row)
            self.assertTrue(row["candidate"]["expected_guard_observed"], row)
        expired = next(row for row in ct_verdict["rotations"] if row["scenario"] == "support_expires_in_contact")
        for arm in ("reference", "candidate"):
            self.assertIsNone(expired[arm]["commitment"])
            self.assertEqual(expired[arm]["support_until_tick"] - expired[arm]["observed_loss_tick"], 5 * 60)

    def test_retakes_score_each_bomb_site_against_the_same_site(self):
        def outcomes(a, b):
            return {"arrived": True, "elapsed_s": 10.0, "retakes": {
                "A": {"objective_completed": a}, "B": {"objective_completed": b},
            }}
        gain, summary = fps_plan_evidence._objective_delta([{
            "id": "matched", "reference": outcomes(True, False), "candidate": outcomes(False, True),
        }])
        self.assertFalse(gain)
        self.assertEqual(summary["lost_defuses_after_setup"], ["matched:plant-A"])
        self.assertEqual(summary["added_defuses_after_setup"], ["matched:plant-B"])

    def test_rotation_threshold_levers_change_commitment_on_shared_fixtures(self):
        reference = fps_plan.plan_reference()
        for field, value, scenario in (
            ("ct_rotate_quiet_seconds", 16, "quiet_short_window"),
            ("ct_rotate_support_seconds", 7, "support_contact_release"),
        ):
            with self.subTest(field=field):
                # Both settings change legal decisions, but the longer support
                # window loses a defuse in the corrected objective simulation.
                verdict = self.evaluate(field, value, reference=reference, records=self.borgo(),
                                        expected_ok=(field != "ct_rotate_support_seconds"))
                if field == "ct_rotate_support_seconds":
                    self.assertFalse(verdict["gain"])
                    self.assertFalse(verdict["admissible"])
                    self.assertTrue(verdict["summary"]["lost_defuses_after_setup"])
                probe = next(row for row in verdict["rotations"] if row["scenario"] == scenario)
                self.assertTrue(probe["decision_changed"])
                self.assertEqual(probe["candidate"]["commitment"]["target"], "B")
                self.assertIsNone(probe["reference"]["commitment"])
                self.assertEqual(verdict["summary"]["rotation_guard_failures"], [])

    def test_rotation_objective_cases_separate_measured_and_decision_only_evidence(self):
        reference = fps_plan.plan_reference()
        verdict = self.evaluate("ct_rotate_quiet_seconds", 16, reference=reference, records=self.borgo())
        rows = {row["scenario"]: row for row in verdict["rotations"]}
        measured = rows["quiet_covered"]
        self.assertEqual(measured["evidence_level"], "L3")
        for arm in ("reference", "candidate"):
            objective = measured[arm]["objective"]
            self.assertEqual(objective["status"], "completed")
            self.assertTrue(objective["objective_completed"])
            self.assertGreater(objective["fuse_margin_s"], 0)
            self.assertEqual(objective["fuse_seconds"], fps_plan_evidence.ROTATION_FUSE_SECONDS)
            self.assertIsNotNone(objective["phase_s"]["commit_latency_s"])
            self.assertIsNotNone(objective["phase_s"]["travel_after_reveal_s"])
        self.assertGreater(measured["candidate"]["objective"]["fuse_margin_s"],
                           measured["reference"]["objective"]["fuse_margin_s"])
        decision_only = rows["quiet_uncovered"]
        self.assertEqual(decision_only["evidence_level"], "L2")
        for arm in ("reference", "candidate"):
            self.assertIsNone(decision_only[arm]["objective"])
        outcomes = verdict["summary"]["rotation_outcomes"]
        self.assertEqual(len(outcomes["objective_cases"]), 3)
        self.assertEqual(len(outcomes["decision_only_cases"]), 6)
        self.assertEqual(outcomes["fuse_margin_delta_s"][f"{measured['map_id']}:quiet_covered"], 2.0)
        self.assertEqual(verdict["summary"]["evidence_level"], "L3")
        self.assertEqual(verdict["evidence"]["level"], "L3")
        self.assertTrue(verdict["evidence"]["levels"]["L4_contextual"].startswith("blocked"))

        support = self.evaluate("ct_rotate_support_seconds", 7, reference=reference, records=self.borgo(),
                                expected_ok=False)
        self.assertFalse(support["gain"])
        self.assertFalse(support["admissible"])
        self.assertEqual(support["summary"]["rotation_guard_failures"], [])
        support_rows = {row["scenario"]: row for row in support["rotations"]}
        released = support_rows["support_contact_release"]
        self.assertTrue(released["decision_changed"])
        self.assertEqual(released["evidence_level"], "L3")
        self.assertIsNone(released["reference"]["objective"]["phase_s"]["commit_latency_s"])
        candidate = released["candidate"]["objective"]
        self.assertFalse(candidate["objective_completed"])
        self.assertEqual(candidate["status"], "fuse_expired")
        self.assertEqual(candidate["fuse_margin_s"], 0.0)
        self.assertIsNone(candidate["first_near_after_reveal_s"])
        self.assertEqual(support["summary"]["rotation_outcomes"]["failed"],
                         [f"{released['map_id']}:support_contact_release"])
        # The reference is no longer frozen in place when the bomb is
        # revealed without a pre-plant rotation commitment. Compare the raw
        # paired outcomes, rather than assuming that both arms failed.
        lost = [f"{row['map_id']}:{row['scenario']}" for row in support["rotations"]
                if (row["reference"].get("objective") or {}).get("objective_completed") is True
                and (row["candidate"].get("objective") or {}).get("objective_completed") is False]
        self.assertTrue(lost, "The native support fixture must exercise a lost defuse")
        self.assertEqual(support["summary"]["rotation_outcomes"]["lost_defuses"], lost)
        self.assertEqual(support["summary"]["lost_defuses_after_setup"], lost)
        self.assertIn("lost completion", support["reason"])

    def test_tight_fuse_expires_retakes_after_the_declared_deadline(self):
        reference = fps_plan.plan_reference()
        candidate = fps_plan.build(fps_plan.apply_proposal(reference.book, {"expect_site": "B"}))
        verdict = fps_plan_evidence.evaluate(reference.bundle, candidate, lever="expect_site",
                                             records=self.borgo(), retake_fuse_seconds=16)
        self.assertEqual(verdict["status"], "measured")
        self.assertEqual(verdict["retake_fuse_seconds"], 16)
        case = next(row for row in verdict["cases"] if row["role"] == "defender")
        for arm in ("reference", "candidate"):
            site = case[arm]["selected_site"]
            other = "B" if site == "A" else "A"
            held = case[arm]["retakes"][site]
            far = case[arm]["retakes"][other]
            self.assertEqual(held["fuse_seconds"], 16)
            self.assertTrue(held["objective_completed"], held)
            self.assertFalse(held["fuse_expired"])
            self.assertEqual(held["fuse_margin_s"], round(16 - held["elapsed_s"], 3))
            self.assertTrue(far["fuse_expired"], far)
            self.assertFalse(far["objective_completed"])
            self.assertEqual(far["elapsed_s"], 16.0)
            self.assertEqual(far["fuse_margin_s"], 0.0)
            self.assertIn("fuse_expired", far["issues"])
        normal = self.evaluate("expect_site", "B", reference=reference, records=self.borgo())
        normal_case = next(row for row in normal["cases"] if row["role"] == "defender")
        for arm in ("reference", "candidate"):
            site = normal_case[arm]["selected_site"]
            other = "B" if site == "A" else "A"
            far = normal_case[arm]["retakes"][other]
            self.assertTrue(far["objective_completed"], far)
            self.assertFalse(far["fuse_expired"])
            self.assertGreater(far["fuse_margin_s"], 0)
            self.assertEqual(far["fuse_margin_s"], round(40 - far["elapsed_s"], 3))

        reference = fps_plan.plan_reference()
        for field, value, case in (
            ("t_primary", "mac10", "attack:full_budget"),
            ("t_fallback", "mac10", "attack:fallback_cash"),
            ("ct_primary", "mp9", "defend:full_budget"),
            ("ct_fallback", "m4a1", "defend:fallback_cash"),
        ):
            with self.subTest(field=field):
                verdict = self.evaluate(field, value, reference=reference)
                chosen = next(row for row in verdict["cases"] if row["id"] == case)
                expected = "armor" if field == "ct_fallback" else value
                self.assertTrue(chosen["decision_changed"])
                self.assertEqual(chosen["candidate"]["emitted_first_purchase"], expected)
                self.assertFalse(chosen["candidate"]["errors"])

    def test_short_rotation_probe_allows_legal_commit_at_the_deadline(self):
        tick = fps_plan_evidence.START_TICK
        plan = {"ct_rotate_quiet_seconds": 12}
        fixture = {"loss_tick": tick + 180, "end_tick": tick + 720}
        commit = {"target": "B", "reason": "quiet", "planned_length_m": 60.,
                  "quiet_since": tick, "committed_at": tick + 720}
        guard = fps_plan_evidence._rotation_guard
        self.assertTrue(guard("quiet_short_window", commit, None, "B", plan, fixture))
        self.assertFalse(guard("quiet_short_window", {**commit, "committed_at": tick + 717},
                               None, "B", plan, fixture))
        self.assertFalse(guard("quiet_covered", commit, None, "B", plan, fixture))

    def test_evidence_rejects_metadata_only_or_mismatched_lever(self):
        candidate = fps_plan.build(fps_plan.apply_proposal(self.reference.book, {"expect_site": "B"}))
        with self.assertRaisesRegex(ValueError, "fields differ"):
            fps_plan_evidence.evaluate(self.reference.bundle, candidate, lever="default_site")
        with self.assertRaisesRegex(ValueError, "exactly one"):
            fps_plan_evidence.evaluate(self.reference.bundle, self.reference.bundle, lever="expect_site")


if __name__ == "__main__":
    unittest.main()
