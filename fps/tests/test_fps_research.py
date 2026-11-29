import copy
import unittest
from unittest.mock import patch

import pytest

from coach import fps_engine_maps, fps_harness_study, fps_plan, fps_plan_evidence, fps_research

pytestmark = pytest.mark.fps_archive

MAP = "dust2-cs2-v54"


def reference():
    return fps_harness_study.reference()


def map_record(map_id=MAP):
    return next(record for record in fps_engine_maps.maps() if record["map"]["id"] == map_id)


def result(gain=True, ok=True, **summary_overrides):
    summary = {
        "paired_cases": 9, "decision_changes": 9,
        "coverage": {"required_pairs": 9, "measured_pairs": 9, "not_run_pairs": 0, "unavailable_pairs": 0,
                     "error_pairs": 0, "both_success_pairs": 6, "both_failure_pairs": 0, "one_success_pairs": 3},
        "objective_measurable": True, "evidence_level": "L3",
        "added_completions": ["case-a"], "lost_completions": [],
        "added_defuses_after_setup": [], "lost_defuses_after_setup": [],
        "improved_pairs": ["case-a"], "worse_pairs": [],
        "median_completed_pair_time_delta_s": -2.0, "median_completed_retake_delta_s": None,
        "retake_time_delta_by_case_s": {}, "rotation_guard_failures": [],
    }
    summary.update(summary_overrides)
    return {"status": "measured", "ok": ok, "gain": gain, "reason": "ok", "errors": [],
            "identity": {"fixture_sha256": "f" * 64, "engine_archive_sha256": "e" * 64, "maps": {MAP: "m" * 64}},
            "summary": summary}


def candidates(study, count=2):
    return fps_research.generate(study, MAP, budget=count)["candidates"]


def record(study, candidate, outcome=None):
    outcome = outcome or result()
    return fps_research.measure(study, candidate, map_record=map_record(),
                                evaluate_fn=lambda *args, **kwargs: copy.deepcopy(outcome))


class GenerationTests(unittest.TestCase):
    def test_generation_is_deterministic_deduped_and_bounded(self):
        study = reference()
        full = fps_research.generate(study, MAP, budget=None)
        bounded = fps_research.generate(study, MAP)
        ids = [row["id"] for row in full["candidates"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(full["required"], len(ids))
        self.assertFalse(full["exhausted"])
        self.assertEqual([row["id"] for row in bounded["candidates"]], ids[:fps_research.DEFAULT_BUDGET])
        self.assertTrue(bounded["exhausted"])
        for row in full["candidates"]:
            book = copy.deepcopy(row["candidate_book"])
            fps_plan.validate_book(copy.deepcopy(book), study=study)
            map_id, fields = fps_plan.changed_map_fields(study.book, book)
            self.assertEqual((map_id, tuple(fields)), (MAP, tuple(row["fields"])))
        digests = {fps_research._digest(fps_plan.validate_book(copy.deepcopy(row["candidate_book"]), study=study))
                   for row in full["candidates"]}
        self.assertEqual(len(digests), len(ids))


class MeasurementProvenanceTests(unittest.TestCase):
    def test_record_binds_reference_evaluator_split_and_bytes(self):
        study = reference()
        item = fps_research.verify_record(record(study, candidates(study)[0]), study)
        self.assertEqual(item["identity"]["bundle_sha256"],
                         fps_research.verify_record(item["record"], study)["archive_sha256"])
        self.assertEqual(item["record"]["evaluator"]["split"], fps_research.SELECTION_SPLIT)
        self.assertEqual(item["record"]["evaluator"]["reset_seed"], fps_research.RESET_SEED)
        self.assertTrue(item["record"]["safe"])
        self.assertTrue(item["record"]["eligible"])

    def test_tampered_digest_and_caller_safe_flag_are_rejected(self):
        study = reference()
        stored = record(study, candidates(study)[0])
        tampered = copy.deepcopy(stored)
        tampered["safe"] = not stored["safe"]
        with self.assertRaisesRegex(fps_research.MeasurementError, "digest changed"):
            fps_research.verify_record(tampered, study)
        recomputed = copy.deepcopy(tampered)
        recomputed["measurement_sha256"] = fps_research._digest(
            {key: value for key, value in recomputed.items() if key != "measurement_sha256"})
        with self.assertRaises(fps_research.MeasurementError):
            fps_research.verify_record(recomputed, study)

    def test_metadata_only_caller_records_cannot_be_eligible(self):
        study = reference()
        legacy = {"id": f"{MAP}:default_site:B", "map_id": MAP, "lever": "default_site",
                  "fields": ["default_site"], "value": "B", "safe": True, "measured": {"completions_added": 1}}
        pool = fps_research.verify_pool([legacy], study, map_id=MAP)
        self.assertEqual(pool["verified"], [])
        self.assertEqual(pool["eligible"], [])
        self.assertIn("provenance", pool["rejected"][0]["reason"])

    def test_reassess_rejects_a_changed_outcome(self):
        study = reference()
        item = fps_research.verify_record(record(study, candidates(study)[0]), study)
        with patch.object(fps_plan_evidence, "evaluate",
                          return_value={**result(), "summary": {**result()["summary"], "added_completions": []}}):
            with self.assertRaisesRegex(fps_research.MeasurementError, "stale"):
                fps_research.reassess(item, study)


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.study = reference()
        rows = candidates(self.study, 2)
        self.eligible = record(self.study, rows[0])
        self.no_gain = record(self.study, rows[1], outcome=result(gain=False,
                                                                  added_completions=[], improved_pairs=[],
                                                                  median_completed_pair_time_delta_s=0.5))
        self.pool = fps_research.verify_pool([self.no_gain, self.eligible], self.study, map_id=MAP)

    def fresh(self, item, reference, **kwargs):
        return {"measurement": {"fixture_sha256": item["record"]["evaluator"]["fixture_sha256"]}}

    def test_deterministic_and_llm_modes_select_the_same_verified_candidate(self):
        self.assertEqual(len(self.pool["eligible"]), 1)
        with patch.object(fps_research, "reassess", side_effect=self.fresh):
            deterministic = fps_research.select(self.pool, self.study)
            llm = fps_research.select(
                self.pool, self.study, mode="llm",
                chooser=lambda payload: payload["candidates"][0]["id"])
        self.assertEqual(deterministic["id"], llm["id"])
        self.assertEqual(deterministic["id"], self.eligible["id"])

    def test_llm_may_decline_and_cannot_choose_ineligible_records(self):
        with patch.object(fps_research, "reassess", side_effect=self.fresh):
            declined = fps_research.select(self.pool, self.study, mode="llm", chooser=lambda payload: None)
            with self.assertRaises(ValueError):
                fps_research.select(self.pool, self.study, mode="llm",
                                    chooser=lambda payload: self.no_gain["id"])
        self.assertEqual(declined["status"], "no_change")

    def test_run_reports_explicit_disposition_and_stays_publication_ineligible(self):
        with patch.object(fps_research, "reassess", side_effect=self.fresh):
            deterministic = fps_research.run(self.study, MAP, budget=2,
                                             evaluate_fn=lambda *args, **kwargs: result(), map_record=map_record())
            llm = fps_research.run(self.study, MAP, budget=2, mode="llm",
                                   chooser=lambda payload: payload["candidates"][0]["id"],
                                   evaluate_fn=lambda *args, **kwargs: result(), map_record=map_record())
        self.assertEqual(deterministic["status"], "selected")
        self.assertEqual(deterministic["selection"]["id"], llm["selection"]["id"])
        self.assertEqual(deterministic["publication"],
                         {"eligible": False, "reason": "Local measured research is not publication evidence."})
        self.assertEqual(llm["verified"], 2)
