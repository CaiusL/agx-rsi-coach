import copy
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from coach import fps_experiment_memory as memory, fps_plan, fps_research
from fps.tests import schema4_fixture

MAP = "dust2-cs2-v54"
OTHER = "mirage-cs2-v54"


def study():
    return schema4_fixture.reference()


def deps(reference=None, **overrides):
    overrides.setdefault("map_sha256", map_record()["map_sha256"])
    return memory.dependencies(reference or study(), **overrides)


def map_record(map_id=MAP):
    return schema4_fixture.map_record(map_id)


def alternative(reference, map_id=MAP, lever="default_site"):
    profile = fps_plan.map_fields(reference.book, map_id)
    choices = fps_plan.plan_choices(fps_plan.TACTICAL_SCHEMA)
    return next(value for value in choices[lever] if value != profile[lever])


def proposal(reference, map_id=MAP, lever="default_site"):
    return {"map_id": map_id, lever: alternative(reference, map_id, lever)}


def fake(gain=True, ok=True, **overrides):
    summary = {
        "paired_cases": 9, "decision_changes": 9,
        "coverage": {"required_pairs": 9, "measured_pairs": 9, "not_run_pairs": 0, "unavailable_pairs": 0,
                     "error_pairs": 0, "both_success_pairs": 6, "both_failure_pairs": 0, "one_success_pairs": 3},
        "objective_measurable": True, "evidence_level": "L3",
        "added_completions": ["case-a"] if gain else [], "lost_completions": [],
        "added_defuses_after_setup": [], "lost_defuses_after_setup": [],
        "improved_pairs": ["case-a"] if gain else [], "worse_pairs": [],
        "median_completed_pair_time_delta_s": -2.0 if gain else 0.5,
        "median_completed_retake_delta_s": None, "retake_time_delta_by_case_s": {},
        "rotation_guard_failures": [],
    }
    summary.update(overrides)
    return {"status": "measured", "ok": ok, "gain": gain, "reason": "ok", "errors": [],
            "identity": {"fixture_sha256": "f" * 64, "engine_archive_sha256": "e" * 64,
                         "maps": {MAP: "m" * 64}},
            "summary": summary}


def metadata_row(reference, map_id=MAP, lever="default_site", category="successful_local_experiment",
                 disposition="retain", at=None, proposal_value=None):
    config = memory.configuration(reference, proposal_value or proposal(reference, map_id, lever),
                                  study=reference)
    return memory.row(reference=reference, hypothesis={"id": f"{map_id}:{lever}", "lever": lever},
                      config=config, category=category, disposition=disposition, deps=deps(reference),
                      detail="test row", at=at)


def measured_row(reference, proposal_value, outcome):
    config = memory.configuration(reference, proposal_value, study=reference)
    candidate = {"id": f"{config['map_id']}:{'+'.join(config['fields'])}:{config['value']}",
                 "map_id": config["map_id"], "lever": config["fields"][0], "fields": config["fields"],
                 "value": config["value"], "proposal": proposal_value,
                 "candidate_book": config["candidate_book"]}
    record = fps_research.measure(reference, candidate, map_record=map_record(config["map_id"]),
                                  evaluate_fn=lambda *args, **kwargs: copy.deepcopy(outcome))
    category, detail = memory.classify(status=record["status"], ok=record["ok"], gain=record["gain"],
                                       reason=record["reason"], summary=record["summary"])
    return memory.row(reference=reference, hypothesis={"id": "test", "lever": config["fields"][0]},
                      config=config, record=record, category=category, disposition="retain",
                      deps=memory._deps_from_record(reference, record),
                      cost={"seconds": 0.5, "evaluations": 1}, detail=detail)


def family_rows(reference, lever, category="ineffective_configuration", disposition="reject"):
    template = memory._hypothesis_template(MAP, lever)
    return [metadata_row(reference, lever=lever, proposal_value=candidate["proposal"],
                         category=category, disposition=disposition)
            for candidate in fps_research.generation_order(
                reference, MAP, levers=[lever], hypotheses=[{"lever": lever}],
                pairs=[tuple(pair) for pair in template["pairs"]])]


class IdentityTests(unittest.TestCase):
    def test_equivalent_configurations_expressed_differently_share_one_identity(self):
        reference = study()
        plain = memory.configuration(reference, proposal(reference))
        styled = memory.configuration(reference, {**proposal(reference), "name": "Site B",
                                                  "thesis": "Same effective change."})
        self.assertEqual(plain["book_sha256"], styled["book_sha256"])
        self.assertEqual(memory.config_id(plain, reference), memory.config_id(styled, reference))
        self.assertNotEqual(plain["proposal"], styled["proposal"])

    def test_same_hypothesis_under_different_map_context_is_a_distinct_experiment(self):
        reference = study()
        first = memory.configuration(reference, proposal(reference, MAP))
        second = memory.configuration(reference, proposal(reference, OTHER))
        self.assertNotEqual(first["change_sha256"], second["change_sha256"])

    def test_changed_foundation_reopens_prior_evidence_as_superseded(self):
        reference = study()
        config = memory.configuration(reference, proposal(reference))
        old = memory.row(reference=reference, hypothesis={"id": "h", "lever": "default_site"}, config=config,
                         category="ineffective_configuration", disposition="reject", deps=deps(reference),
                         detail="old evidence")
        changed = deps(reference, evaluator={**deps(reference)["evaluator"], "sha256": "new"})
        decision = memory.proposals_for(reference, [old], config["proposal"], deps=changed, study=reference)
        self.assertEqual(decision["action"], "revisit")
        self.assertIn("evaluator", decision["reason"])
        view = memory.reconcile([old, memory.row(
            reference=reference, hypothesis={"id": "h", "lever": "default_site"}, config=config,
            category="successful_local_experiment", disposition="retain", deps=changed, detail="new evidence")])
        self.assertEqual(view["superseded"][0]["record_id"], old["record_id"])


class ClassificationTests(unittest.TestCase):
    def test_negative_evidence_categories_are_distinct(self):
        cases = {
            "invalid_proposal": memory.classify(skipped="illegal"),
            "duplicate": memory.classify(skipped="duplicate"),
            "insufficient_evidence": memory.classify(skipped="budget"),
            "timeout": memory.classify(status="error", reason="evaluation timed out"),
            "infrastructure_failure": memory.classify(status="error", reason="simulator crashed"),
            "evaluator_limitation": memory.classify(summary={**fake()["summary"], "objective_measurable": False}),
            "ineffective_configuration": memory.classify(status="measured", ok=True, gain=False,
                                                         summary=fake()["summary"]),
        }
        regression = memory.classify(status="measured", ok=True, gain=False,
                                     summary={**fake()["summary"], "lost_completions": ["x"]})
        success = memory.classify(status="measured", ok=True, gain=True, summary=fake()["summary"])
        categories = [category for category, _ in cases.values()] + [regression[0], success[0]]
        self.assertEqual(set(categories), set(memory.CATEGORIES) - {"superseded_evidence", "qualification_rejected",
                                                                   "officially_evaluated_result"})

    def test_transient_failure_is_bounded_and_never_permanent(self):
        reference = study()
        config = memory.configuration(reference, proposal(reference))
        row = memory.row(reference=reference, hypothesis={"id": "h"}, config=config, category="infrastructure_failure",
                         disposition="revisit", deps=deps(reference), detail="simulator crash")
        retry = memory.proposals_for(reference, [row], config["proposal"], deps=deps(reference), study=reference)
        self.assertEqual(retry["action"], "retry")
        second = memory.row(reference=reference, hypothesis={"id": "h"}, config=config,
                            category="infrastructure_failure", disposition="revisit", deps=deps(reference),
                            detail="simulator crash again", at="2999-01-01T00:00:00+00:00")
        blocked = memory.proposals_for(reference, [row, second], config["proposal"], deps=deps(reference),
                                       study=reference)
        self.assertEqual(blocked["action"], "blocked")
        changed = deps(reference, evaluator={**deps(reference)["evaluator"], "sha256": "new"})
        reopened = memory.proposals_for(reference, [row, second], config["proposal"], deps=changed, study=reference)
        self.assertEqual(reopened["action"], "revisit")

    def test_measured_negative_evidence_is_not_rerun_against_unchanged_dependencies(self):
        reference = study()
        row = metadata_row(reference, category="ineffective_configuration", disposition="reject")
        blocked = memory.proposals_for(reference, [row], proposal(reference), deps=deps(reference), study=reference)
        self.assertEqual(blocked["action"], "blocked")
        self.assertIn("unchanged evidence", blocked["reason"])
        changed = deps(reference, split="held_out")
        reopened = memory.proposals_for(reference, [row], proposal(reference), deps=changed, study=reference)
        self.assertEqual(reopened["action"], "revisit")


class StorageTests(unittest.TestCase):
    def test_append_load_reconcile_and_truncated_tail(self):
        reference = study()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.jsonl"
            first = metadata_row(reference, at="2026-11-01T00:00:00+00:00")
            memory.append(path, [first])
            with path.open("a", encoding="utf-8") as handle:
                handle.write('{"schema": 2, "kind": "fps-exp')
            rows = memory.load(path)
            self.assertEqual([row["record_id"] for row in rows], [first["record_id"]])
            memory.append(path, [metadata_row(reference, at="2026-11-02T00:00:00+00:00")])
            view = memory.reconcile(memory.load(path))
            self.assertEqual(len(view["experiments"]), 1)
            self.assertEqual(view["duplicates"][0]["record_id"], first["record_id"])

    def test_truncated_multibyte_tail_recovery_preserves_prior_record(self):
        reference = study()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.jsonl"
            first = metadata_row(reference)
            first["note"] = "日本語"
            path.write_bytes((json.dumps(first, ensure_ascii=False) + "\n").encode("utf-8"))
            with path.open("ab") as handle:
                handle.write(b'{"note":"' + "日本語".encode("utf-8")[:-1])
            self.assertEqual(memory.load(path), [first])
            second = metadata_row(reference, lever="expect_site")
            memory.append(path, [second])
            self.assertEqual(memory.load(path), [first, second])

    def test_late_result_does_not_override_the_newer_result(self):
        reference = study()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.jsonl"
            newer = metadata_row(reference, at="2026-11-02T00:00:00+00:00")
            late = metadata_row(reference, category="ineffective_configuration", disposition="reject",
                                at="2026-11-01T00:00:00+00:00")
            memory.append(path, [newer, late])
            view = memory.reconcile(memory.load(path))
            self.assertEqual(view["experiments"][0]["record_id"], newer["record_id"])

    def test_malformed_intermediate_record_is_reported_with_its_line(self):
        reference = study()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.jsonl"
            first = metadata_row(reference, at="2026-11-01T00:00:00+00:00")
            later = metadata_row(reference, lever="expect_site", at="2026-11-02T00:00:00+00:00")
            memory.append(path, [first])
            with path.open("a", encoding="utf-8") as handle:
                handle.write('{"schema": 2, "kind": "fps-exper\n')
                handle.write(json.dumps(later) + "\n")
            with self.assertRaisesRegex(memory.MemoryError_, "line 2"):
                memory.load(path)

    def test_unsupported_schema_record_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.jsonl"
            path.write_text(json.dumps({"schema": 99, "kind": "other"}) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(memory.MemoryError_, "line 1"):
                memory.load(path)

    def test_duplicate_workers_append_serialized_rows(self):
        reference = study()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.jsonl"
            rows = [metadata_row(reference, lever="default_site") for _ in range(12)]

            def worker():
                for item in rows:
                    memory.append(path, [item])

            threads = [threading.Thread(target=worker) for _ in range(3)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(len(memory.load(path)), 36)


class MigrationTests(unittest.TestCase):
    def legacy_entry(self, reference, bundle, at="2026-11-29T17:45:00+00:00"):
        value = alternative(reference)
        return {"arm": "B", "workstream": "W10", "id": f"{MAP}:default_site:{value}", "map_id": MAP,
                "lever": "default_site", "fields": ["default_site"], "level": "L1", "value": value,
                "proposal": {"map_id": MAP, "default_site": value},
                "candidate_book": reference.book, "plan_sha256": "p" * 64, "bundle_sha256": bundle,
                "status": "measured", "ok": True, "gain": True, "reason": "Measured.",
                "split": "standard", "seconds": 0.5, "at": at,
                "score": {"measured_rows": 2, "objective_measurable": True, "completions_added": [],
                          "completions_lost": [], "defuses_added": [], "defuses_lost": [],
                          "median_opening_delta_s": -1.7, "median_retake_delta_s": None,
                          "rotation_guard_failures": [], "regression": False}, "errors": []}

    def test_existing_ledger_rows_migrate_and_link_official_outcomes(self):
        reference = study()
        entry = self.legacy_entry(reference, "b" * 64)
        attempts = [{"bundle_sha256": "b" * 64, "official_outcomes": {
            "match-1": {"version_id": "v1", "seat": "A", "round_wins": 13, "outcome": "win"}}},
                    {"bundle_sha256": "b" * 64, "official_outcomes": {
                        "match-1": {"version_id": "v1", "seat": "A", "round_wins": 13, "outcome": "win"}}}]
        migrated = memory.migrate_legacy(entry, reference=reference, attempts=attempts)
        self.assertEqual(migrated["classification"], "successful_local_experiment")
        self.assertTrue(migrated["legacy"]["original_gain"])
        self.assertEqual(migrated["official"]["events"]["match-1"]["outcome"], "win")
        self.assertEqual(memory.official_associations(attempts).keys(), {"match-1"})

    def test_migrated_legacy_evidence_is_revisited_after_evaluator_correction(self):
        reference = study()
        entry = self.legacy_entry(reference, "b" * 64)
        migrated = memory.migrate_legacy(entry, reference=reference)
        decision = memory.proposals_for(reference, [migrated], entry["proposal"], deps=deps(reference),
                                        study=reference)
        self.assertEqual(decision["action"], "revisit")
        self.assertIn("evaluator", decision["reason"])
        backlog = memory.hypotheses(MAP, rows=[migrated], deps=deps(reference), reference=reference)
        default_site = next(item for item in backlog if item["lever"] == "default_site")
        self.assertEqual(default_site["memory"]["status"], "revisit")

    def test_current_evidence_suppresses_an_equivalent_new_measurement(self):
        reference = study()
        current = metadata_row(reference)
        decision = memory.proposals_for(reference, [current], proposal(reference), deps=deps(reference),
                                        study=reference)
        self.assertEqual(decision["action"], "duplicate")


class CycleTests(unittest.TestCase):
    fresh = staticmethod(lambda item, reference, **kwargs: {
        "measurement": {"fixture_sha256": item["record"]["evaluator"]["fixture_sha256"]}})

    def run_cycle(self, path, *, cycle_index=1, budget=2, frozen=None, replay=None, evaluate=None):
        return memory.cycle(study(), MAP, memory_path=path, cycle_index=cycle_index, budget=budget,
                            evaluate_fn=evaluate or (lambda *args, **kwargs: copy.deepcopy(fake())),
                            map_record=map_record(), frozen=frozen, replay=replay)

    def test_cycle_measures_records_and_selects_one_hypothesis(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
                fps_research, "reassess", side_effect=self.fresh):
            path = Path(directory) / "memory.jsonl"
            record = self.run_cycle(path)
            self.assertEqual(record["status"], "selected")
            self.assertEqual(record["hypothesis"]["lever"], "default_site")
            self.assertEqual(record["measured"], 2)
            rows = memory.load(path)
            experiments = [row for row in rows if row["kind"] == memory.KIND]
            self.assertEqual({row["classification"] for row in experiments},
                             {"successful_local_experiment"})
            self.assertTrue(all(row["cost"]["evaluations"] == 1 for row in experiments))
            self.assertEqual(record["publication"]["eligible"], False)
            self.assertTrue(all(row["publication"]["eligible"] is False for row in rows
                                if row["kind"] == memory.CYCLE_KIND))

    def test_replay_is_duplicate_and_frozen_candidate_is_blocked(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
                fps_research, "reassess", side_effect=self.fresh):
            path = Path(directory) / "memory.jsonl"
            self.run_cycle(path)
            replay = self.run_cycle(path, cycle_index=2, replay=f"{MAP}:default_site")
            self.assertEqual(replay["status"], "duplicate")
            self.assertEqual(replay["measured"], 0)
            frozen_path = Path(directory) / "frozen.jsonl"
            config = memory.configuration(study(), proposal(study()), study=study())
            blocked = self.run_cycle(frozen_path, budget=1,
                                     frozen={"book_sha256": [config["book_sha256"]]})
            frozen_entry = next(item for item in blocked["entries"] if item["status"] == "blocked")
            self.assertEqual(frozen_entry["classification"], "superseded_evidence")
            self.assertEqual(blocked["measured"], 1)
            frozen_rows = [row for row in memory.load(frozen_path) if row["kind"] == memory.KIND
                           and row["candidate"]["book_sha256"] == config["book_sha256"]]
            self.assertTrue(frozen_rows)
            self.assertTrue(all(row["status"] == "blocked" for row in frozen_rows))

    def test_restart_continues_from_memory_with_the_next_hypothesis(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
                fps_research, "reassess", side_effect=self.fresh):
            path = Path(directory) / "memory.jsonl"
            first = self.run_cycle(path)
            self.assertEqual(first["hypothesis"]["lever"], "default_site")
            resumed = self.run_cycle(path, cycle_index=1)
            self.assertEqual(resumed["hypothesis"]["lever"], "expect_site")
            self.assertEqual(resumed["status"], "selected")

    def test_exhausted_hypothesis_families_stop_the_sequence(self):
        reference = study()
        rows = [item for lever in memory.HYPOTHESES for item in family_rows(reference, lever)]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.jsonl"
            memory.append(path, rows)
            result = memory.run_sequence(reference, MAP, memory_path=path, cycles=3, budget=2,
                                         evaluate_fn=lambda *args, **kwargs: fake(), map_record=map_record())
            self.assertEqual(len(result["cycles"]), 1)
            self.assertEqual(result["cycles"][0]["status"], "exhausted")
            self.assertEqual(result["cycles"][0]["measured"], 0)
            self.assertTrue(all(item["status"] == "exhausted"
                                for item in result["cycles"][0]["backlog"]))

    def test_a_failed_value_leaves_the_rest_of_its_family_actionable(self):
        reference = study()
        evaluate = Mock(side_effect=lambda *args, **kwargs: copy.deepcopy(fake()))
        with tempfile.TemporaryDirectory() as directory, patch.object(
                fps_research, "reassess", side_effect=self.fresh):
            path = Path(directory) / "memory.jsonl"
            memory.append(path, [metadata_row(reference, category="ineffective_configuration",
                                              disposition="reject")])
            backlog = memory.hypotheses(MAP, rows=memory.load(path), deps=deps(reference), reference=reference)
            default_site = next(item for item in backlog if item["lever"] == "default_site")
            self.assertEqual(default_site["memory"]["status"], "fresh")
            self.assertGreater(default_site["memory"]["remaining"], 1)
            record = self.run_cycle(path, budget=2, evaluate=evaluate)
            self.assertEqual(record["hypothesis"]["lever"], "default_site")
            self.assertEqual(record["measured"], 2)
            self.assertEqual(record["status"], "selected")
            self.assertEqual(evaluate.call_count, 2)
            experiments = [row for row in memory.load(path) if row["kind"] == memory.KIND]
            self.assertEqual(len(experiments), 4)  # original failure, one no-cost skip, two new measurements

    def test_budget_skips_are_left_untested_not_settled(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
                fps_research, "reassess", side_effect=self.fresh):
            path = Path(directory) / "memory.jsonl"
            record = self.run_cycle(path, budget=1)
            self.assertEqual(record["status"], "selected")
            self.assertEqual(record["measured"], 1)
            self.assertEqual(len(record["budget_skipped"]), 3)
            experiments = [row for row in memory.load(path) if row["kind"] == memory.KIND]
            self.assertEqual(len(experiments), 1)
            skipped_ids = {item["id"] for item in record["budget_skipped"]}
            self.assertTrue(skipped_ids.isdisjoint({row["candidate"]["id"] for row in experiments}))

    def test_normal_entry_point_run_is_recorded_with_its_selection(self):
        reference = study()
        config = memory.configuration(reference, proposal(reference), study=reference)
        candidate = {"id": f"{MAP}:default_site:{config['value']}", "map_id": config["map_id"],
                     "lever": "default_site", "fields": config["fields"], "value": config["value"],
                     "proposal": proposal(reference), "candidate_book": config["candidate_book"]}
        record = fps_research.measure(reference, candidate, map_record=map_record(),
                                      evaluate_fn=lambda *args, **kwargs: copy.deepcopy(fake()))
        run = {"status": "selected", "map_id": MAP, "measurements": [record],
               "hypotheses": [{"id": f"{MAP}:default_site", "lever": "default_site",
                               "memory": {"status": "fresh"}}],
               "selection": {"status": "selected", "item": {"record": record}},
               "verified": 1, "eligible": 1, "rejected": [], "seconds": 1.0}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "experiments.jsonl"
            written = memory.record_run(reference, run, memory_path=path)
            rows = memory.load(path)
        self.assertEqual(written["rows"], 1)
        experiments = [row for row in rows if row["kind"] == memory.KIND]
        self.assertEqual(len(experiments), 1)
        self.assertEqual(experiments[0]["status"], "retain")
        self.assertEqual(experiments[0]["candidate"]["id"], candidate["id"])
        self.assertEqual(rows[-1]["status"], "selected")
        self.assertEqual(rows[-1]["publication"]["eligible"], False)

    def test_budget_exhaustion_is_explicit(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
                fps_research, "reassess", side_effect=self.fresh):
            path = Path(directory) / "memory.jsonl"
            no_gain = lambda *args, **kwargs: copy.deepcopy(fake(gain=False))
            result = memory.run_sequence(study(), MAP, memory_path=path, cycles=1, budget=1,
                                         evaluate_fn=no_gain, map_record=map_record())
            self.assertEqual(result["cycles"][0]["status"], "budget_exhausted")
            self.assertEqual(result["cycles"][0]["measured"], 1)


class RecordRunTests(unittest.TestCase):
    def measured_run(self, status="no_change", gain=False, selection=None):
        reference = study()
        config = memory.configuration(reference, proposal(reference), study=reference)
        candidate = {"id": f"{MAP}:default_site:{config['value']}", "map_id": MAP,
                     "lever": "default_site", "fields": config["fields"], "value": config["value"],
                     "proposal": proposal(reference), "candidate_book": config["candidate_book"]}
        record = fps_research.measure(reference, candidate, map_record=map_record(),
                                      evaluate_fn=lambda *args, **kwargs: copy.deepcopy(fake(gain=gain)))
        return reference, candidate, {"status": status, "map_id": MAP, "measurements": [record],
                                      "hypotheses": [{"id": f"{MAP}:default_site", "lever": "default_site"}],
                                      "selection": selection or {"status": "no_change",
                                                                 "reason": "No verified eligible measurement exists."},
                                      "verified": 0, "eligible": 0, "rejected": [], "seconds": 0.4,
                                      "cost": {"evaluations": 1}}

    def test_stale_selection_is_persisted_as_superseded_evidence(self):
        reference, candidate, run = self.measured_run(
            status="stale", gain=True,
            selection={"status": "stale", "stale_id": f"{MAP}:default_site:B",
                       "reason": "Selected measurement is stale: outcome vector changed"})
        run["eligible"] = 1
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "experiments.jsonl"
            memory.record_run(reference, run, memory_path=path)
            rows = memory.load(path)
        experiments = [row for row in rows if row["kind"] == memory.KIND]
        self.assertEqual(experiments[0]["classification"], "superseded_evidence")
        self.assertEqual(experiments[0]["status"], "reject")
        self.assertEqual(experiments[0]["decision"]["action"], "stale")
        self.assertEqual(rows[-1]["status"], "stale")
        self.assertEqual(rows[-1]["stale"], f"{MAP}:default_site:B")

    def test_verification_rejection_is_persisted_as_superseded_evidence(self):
        reference, candidate, run = self.measured_run()
        run["verification_rejected"] = [{"id": candidate["id"], "reason": "Measurement record digest changed"}]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "experiments.jsonl"
            memory.record_run(reference, run, memory_path=path)
            rows = memory.load(path)
        experiments = [row for row in rows if row["kind"] == memory.KIND]
        self.assertEqual(experiments[0]["classification"], "superseded_evidence")
        self.assertEqual(experiments[0]["status"], "reject")
        self.assertIn("digest changed", experiments[0]["decision"]["detail"])

    def test_evaluator_limited_measurement_is_retained_as_revisitable(self):
        reference = study()
        config = memory.configuration(reference, proposal(reference), study=reference)
        candidate = {"id": f"{MAP}:default_site:{config['value']}", "map_id": MAP,
                     "lever": "default_site", "fields": config["fields"], "value": config["value"],
                     "proposal": proposal(reference), "candidate_book": config["candidate_book"]}
        limited = fake()
        limited["summary"]["objective_measurable"] = False
        record = fps_research.measure(reference, candidate, map_record=map_record(),
                                      evaluate_fn=lambda *args, **kwargs: copy.deepcopy(limited))
        run = {"status": "no_change", "map_id": MAP, "measurements": [record], "hypotheses": [],
               "selection": {"status": "no_change", "reason": "No verified eligible measurement exists."},
               "verified": 0, "eligible": 0, "rejected": [], "seconds": 0.4,
               "cost": {"evaluations": 1}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "experiments.jsonl"
            memory.record_run(reference, run, memory_path=path)
            rows = memory.load(path)
        experiments = [row for row in rows if row["kind"] == memory.KIND]
        self.assertEqual(experiments[0]["classification"], "evaluator_limitation")
        self.assertEqual(experiments[0]["status"], "revisit")
        self.assertEqual(experiments[0]["revisit"]["on"], ["evaluator", "fixture", "context"])


    def test_no_change_run_persists_the_measured_negative_evidence(self):
        reference, candidate, run = self.measured_run()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "experiments.jsonl"
            written = memory.record_run(reference, run, memory_path=path)
            rows = memory.load(path)
        self.assertEqual(written["rows"], 1)
        experiments = [row for row in rows if row["kind"] == memory.KIND]
        self.assertEqual(experiments[0]["candidate"]["id"], candidate["id"])
        self.assertEqual(experiments[0]["classification"], "ineffective_configuration")
        self.assertEqual(experiments[0]["status"], "reject")
        self.assertEqual(rows[-1]["status"], "no_change")
        self.assertEqual(rows[-1]["publication"]["eligible"], False)

    def test_budget_exhausted_run_without_measurements_is_still_persisted(self):
        reference = study()
        run = {"status": "budget_exhausted", "map_id": MAP, "measurements": [], "hypotheses": [],
               "budget_skipped": [{"id": f"{MAP}:default_site:B", "reason": "budget"}],
               "selection": {"status": "no_change", "reason": "No verified eligible measurement exists."},
               "rejected": [], "seconds": 0.1, "cost": {"evaluations": 0},
               "map_sha256": map_record()["map_sha256"]}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "experiments.jsonl"
            written = memory.record_run(reference, run, memory_path=path)
            rows = memory.load(path)
        self.assertEqual(written["rows"], 0)
        cycle = [row for row in rows if row["kind"] == memory.CYCLE_KIND][0]
        self.assertEqual(cycle["status"], "budget_exhausted")
        self.assertEqual(cycle["budget_skipped"], run["budget_skipped"])
        self.assertEqual(cycle["publication"]["eligible"], False)
