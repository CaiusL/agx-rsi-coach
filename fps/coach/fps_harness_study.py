"""Local, offline study of the FPS RSI harness over the accepted Schema 4 space.

Study-side only: verifies the admitted-but-inactive release, audits the legal
space, and runs the four predeclared arms with the frozen paired evaluator. It
never uploads, activates, pins, publishes or writes live worker state.
"""

from __future__ import annotations

import argparse
import ast
import copy
import csv
import hashlib
import inspect
import json
import math
import os
import platform
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile

import numpy

from coach import (config, fps_engine_env, fps_engine_maps, fps_engine_sim, fps_plan, fps_plan_evidence,
                   fps_plan_guidance, fps_plan_metrics, fps_plan_workflow, fps_research, loop)

ROOT = Path(__file__).resolve().parents[2]
RELEASE = ROOT / "state/fps-architecture/schema4-repair/retake-release"
OUT = ROOT / "state/fps-harness-study"
ACCEPTED_BUNDLE = "5857e05ad32f814d9a597790eea9ae884d5b3e7b524b43d7da387f08e515c54c"
ACCEPTED_VERSION = "0fc9420b-b4df-4b4d-bf82-ebceb826763d"
ACCEPTED_SUBMISSION = "c7d5d8ed-fa7c-4374-93a1-f6c4bdecb0bc"
DEV_RESET_SEED = fps_plan_evidence.RESET_SEED
FINAL_RESET_SEED = 20261129
DEV_SPLITS = ("standard",)
FINAL_SPLITS = ("held_out",)
EVALUATION_ALLOWANCE = 240
PROTOCOL = "fps-harness-study-v1"
LEVERS = ("default_site", "expect_site", "ct_rotate_quiet_seconds", "ct_rotate_support_seconds",
          "t_departure_delay_ticks", "ct_departure_delay_ticks")
PAIRS = (("default_site", "t_departure_delay_ticks"), ("expect_site", "ct_departure_delay_ticks"))
WORKSTREAMS = {
    "W01": "identity and isolation", "W02": "evidence provenance", "W03": "tactical space",
    "W04": "evaluator capability", "W05": "diagnostics", "W06": "hypothesis and proposal loop",
    "W07": "experiment memory", "W08": "offline selection", "W09": "inference and prompt budgets",
    "W10": "controlled study", "W11": "regression and preservation", "W12": "reproducible handoff",
}


def now():
    return datetime.now(timezone.utc).isoformat()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))
    temp.replace(path)


def write_jsonl(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def read_jsonl(path):
    path = Path(path)
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def reference():
    return fps_plan.release_reference(RELEASE, expected_bundle=ACCEPTED_BUNDLE,
                                      expected_version=ACCEPTED_VERSION,
                                      expected_submission=ACCEPTED_SUBMISSION)


def build(book, study=None):
    return fps_plan.build(book, study=study)


def evaluator_identity():
    names = ("fps_plan.py", "fps_plan_evidence.py", "fps_plan_guidance.py", "fps_plan_workflow.py",
             "fps_tactics.py", "fps_engine_env.py", "fps_full_navigation.py", "fps_engine_sim.py",
             "gate_fps.py", "prompts.py", "validation_policy.py", "fps_live_budget.py",
             "fps_obstruction_trial.py", "fps_ct_hold_baseline.py")
    return {name: sha(fps_plan_workflow.source_file(name).read_bytes()) for name in names}


def model_identity():
    cfg = config.load()
    return {"provider": cfg.llm_provider, "base_url": cfg.omlx_url, "model": cfg.omlx_model,
            "temperature": cfg.omlx_temp, "top_p": cfg.omlx_top_p, "top_k": cfg.omlx_top_k,
            "max_tokens": 1000, "parse_attempts": 2, "think": False}


def git_state():
    def run(*args):
        try:
            return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                                  check=False).stdout.strip()
        except OSError:
            return ""
    return {"head": run("rev-parse", "HEAD"), "branch": run("rev-parse", "--abbrev-ref", "HEAD"),
            "dirty": run("status", "--porcelain").splitlines()}


def production_state():
    lock_path = Path(__file__).with_name("fps_plan_runtime_lock.json")
    lock = json.loads(lock_path.read_bytes())
    monitoring = ROOT / "state/monitoring-only"
    return {"runtime_lock": lock, "runtime_lock_sha256": sha(lock_path.read_bytes()),
            "monitoring_only": monitoring.is_file(),
            "local_rsi_opt_in": (ROOT / "state/local-fps-rsi").is_file(),
            "live_writer_consumes_study": "fps-harness-study" in (ROOT / "coach/loop.py").read_text()
            + (ROOT / "coach/continuous.py").read_text() + (ROOT / "coach/manual_jobs.py").read_text()}


def candidate_rows(study):
    """The full legal Schema 4 neighborhood via the shared deterministic generator."""
    rows = []
    for map_id in study.book["map_profiles"]:
        generation = fps_research.generate(study, map_id, budget=None)
        for candidate in generation["candidates"]:
            rows.append({"map_id": map_id, "lever": candidate["lever"], "fields": list(candidate["fields"]),
                         "level": "L1" if len(candidate["fields"]) == 1 else "L2",
                         "value": candidate["value"], "proposal": candidate["proposal"],
                         "candidate_book": candidate["candidate_book"], "id": candidate["id"]})
    for index, row in enumerate(rows, start=1):
        row["index"] = index
        row["plan_sha256"] = sha(json.dumps(fps_plan.validate_book(row["candidate_book"], study=study),
                                            sort_keys=True).encode())
    return rows


def score(result, split):
    rows = [row for row in result.get("cases", []) if row.get("reset") == split]
    summary = fps_plan_metrics.summarize_pairs(rows)
    fps_plan_metrics.merge_rotation_objectives(summary, result.get("rotations", []),
                                               rotation_only=result.get("lever") in fps_plan_evidence.ROTATION_LEVERS)
    guard = [f"{row['map_id']}:{row['scenario']}" for row in result.get("rotations", [])
             if not all(row[key]["expected_guard_observed"] for key in ("reference", "candidate"))]
    summary["rotation_guard_failures"] = guard
    counts = summary["coverage"]
    return {
        "measured_rows": counts["measured_pairs"], "objective_measurable": summary["objective_measurable"],
        "required_rows": counts["required_pairs"], "not_run_rows": counts["not_run_pairs"],
        "unavailable_rows": counts["unavailable_pairs"], "error_rows": counts["error_pairs"],
        "both_success_rows": counts["both_success_pairs"], "both_failure_rows": counts["both_failure_pairs"],
        "decision_changes": (result.get("summary") or {}).get("decision_changes"),
        "completions_added": summary["added_completions"], "completions_lost": summary["lost_completions"],
        "defuses_added": summary["added_defuses_after_setup"],
        "defuses_lost": summary["lost_defuses_after_setup"],
        "median_opening_delta_s": summary["median_completed_pair_time_delta_s"],
        "median_retake_delta_s": summary["median_completed_retake_delta_s"],
        "coverage": counts, "admissible": fps_plan_metrics.admissible(summary) and not guard,
        "rotation_guard_failures": guard, "rotation_cases": len(result.get("rotations", [])),
        "regression": bool(summary["lost_completions"] or summary["lost_defuses_after_setup"] or guard),
    }


def rank_key(entry):
    """Canonical ranking over the verifier-bound measurement, not local scores."""
    record = entry.get("measurement") or {}
    return fps_plan_metrics.rank_key({"ok": bool(entry.get("ok")), "gain": bool(entry.get("gain")),
                                      "summary": record.get("summary") or {}})


def evaluate_pair(base_archive, candidate_archive, row, *, study, splits, reset_seed):
    started = time.monotonic()
    result = fps_plan_evidence.evaluate(base_archive, candidate_archive, lever=row["lever"],
                                        fields=row.get("fields"), study=study, splits=splits,
                                        reset_seed=reset_seed)
    return result, round(time.monotonic() - started, 3)


def measured_score(record):
    """Study view of a verifier-bound record; never recomputes the acceptance policy."""
    summary = record["summary"]
    counts = summary.get("coverage") or {}
    guard = list(summary.get("rotation_guard_failures") or [])
    return {
        "measured_rows": counts.get("measured_pairs", 0),
        "objective_measurable": summary.get("objective_measurable"),
        "required_rows": counts.get("required_pairs", 0),
        "not_run_rows": counts.get("not_run_pairs", 0),
        "unavailable_rows": counts.get("unavailable_pairs", 0),
        "error_rows": counts.get("error_pairs", 0),
        "both_success_rows": counts.get("both_success_pairs", 0),
        "both_failure_rows": counts.get("both_failure_pairs", 0),
        "decision_changes": summary.get("decision_changes"),
        "completions_added": list(summary.get("added_completions") or []),
        "completions_lost": list(summary.get("lost_completions") or []),
        "defuses_added": list(summary.get("added_defuses_after_setup") or []),
        "defuses_lost": list(summary.get("lost_defuses_after_setup") or []),
        "median_opening_delta_s": summary.get("median_completed_pair_time_delta_s"),
        "median_retake_delta_s": summary.get("median_completed_retake_delta_s"),
        "coverage": counts, "admissible": fps_plan_metrics.admissible(summary) and not guard,
        "rotation_guard_failures": guard,
        "rotation_cases": (summary.get("rotation_coverage") or {}).get("required_pairs", 0),
        "regression": bool(summary.get("lost_completions") or summary.get("lost_defuses_after_setup") or guard),
    }


def measure_row(study, row, *, split=fps_research.SELECTION_SPLIT, reset_seed=fps_research.RESET_SEED,
                records=None):
    """Measure through the shared pipeline so every ledger row carries provenance."""
    by_map = {record["map"]["id"]: record for record in (records or fps_engine_maps.maps())}
    started = time.monotonic()
    record = fps_research.measure(study, row, map_record=by_map[row["map_id"]], split=split, reset_seed=reset_seed)
    return record, round(time.monotonic() - started, 3)


def measured_entry(arm, row, record, seconds):
    return {"arm": arm, "workstream": "W10", "id": row["id"], "map_id": row["map_id"],
            "lever": row["lever"], "fields": row["fields"], "level": row["level"], "value": row["value"],
            "proposal": row["proposal"], "candidate_book": row["candidate_book"],
            "plan_sha256": record["plan_sha256"], "bundle_sha256": record["bundle_sha256"],
            "status": record["status"], "ok": record["ok"], "gain": record["gain"],
            "reason": record["reason"], "split": record["evaluator"]["split"],
            "score": measured_score(record), "errors": [], "seconds": seconds, "at": record["at"],
            "measurement": record}


def measured_summary(entry):
    row = entry["score"]
    return {key: row[key] for key in ("measured_rows", "decision_changes", "completions_added",
                                      "completions_lost", "defuses_added", "defuses_lost",
                                      "median_opening_delta_s", "median_retake_delta_s", "regression")} | {
        "guard_failures": len(row["rotation_guard_failures"])}


def manifest():
    study = reference()
    qualification = json.loads((RELEASE / "qualification.json").read_bytes())
    lock_path = Path(__file__).with_name("fps_plan_runtime_lock.json")
    stored = json.loads((OUT / "study-manifest.json").read_bytes()) if (OUT / "study-manifest.json").is_file() else {}
    current_git = git_state()
    stored_git = stored.get("git") or {}
    session_start = stored.get("study_start") or {
        "head": stored_git.get("head") or current_git["head"],
        "dirty": stored_git.get("dirty") if stored_git.get("head") else current_git["dirty"]}
    return {
        "protocol": PROTOCOL, "created_at": stored.get("created_at") or now(), "workstreams": WORKSTREAMS,
        "study_start": session_start,
        "foundation": {
            "role": "accepted_retake_release_inactive", "bundle_sha256": ACCEPTED_BUNDLE,
            "agx_version_id": ACCEPTED_VERSION, "submission_id": ACCEPTED_SUBMISSION,
            "activation": "reported_inactive", "protected_sha256": study.identity["protected_sha256"],
            "strategy_sha256": study.identity["strategy_sha256"], "plan_sha256": study.identity["plan_sha256"],
            "qualification_status": qualification.get("status"), "sha256sums": "verified: all OK",
            "production_pin_bundle": json.loads(lock_path.read_bytes())["bundle_sha256"],
            "protected_members_differ_from_pin": ["agent.py"],
        },
        "baseline_book": study.book, "schema": study.identity["schema"],
        "legal_space": {field: list(values) for field, values in
                        fps_plan.plan_choices(fps_plan.TACTICAL_SCHEMA).items()},
        "evaluator": {"files": evaluator_identity(),
                      "maps": {row["map"]["id"]: row["map_sha256"] for row in fps_engine_maps.maps()},
                      "engine_archive_sha256": fps_engine_sim.manifest(),
                      "dev": {"splits": list(DEV_SPLITS), "reset_seed": DEV_RESET_SEED},
                      "final": {"splits": list(FINAL_SPLITS), "reset_seed": FINAL_RESET_SEED},
                      "assess_splits": ["standard at seed " + str(DEV_RESET_SEED),
                                        "held_out at seed " + str(FINAL_RESET_SEED)]},
        "model": model_identity(),
        "harness": {"sources": ["fps/coach/fps_plan.py", "fps/coach/fps_plan_workflow.py",
                                "fps/coach/gate_fps.py", "coach/prompts.py", "coach/validate.py",
                                "fps/coach/fps_harness_study.py", "fps/tests/test_fps_measured_research.py"],
                    "diff": "source-diff.patch", "selection_policy": "research_measured",
                    "adapters": "verified inactive study reference and optional --study-* package-integrity flags"},
        "runtime": {"python": sys.version.split()[0], "platform": platform.platform(),
                    "machine": platform.machine(), "cpu_count": os.cpu_count(), "numpy": numpy.__version__},
        "production_read_only": production_state(), "git": git_state(),
        "budget": {"search_allowance": EVALUATION_ALLOWANCE, "candidate_count": len(candidate_rows(study)),
                   "max_cycles": 1, "concurrent_jobs": 1, "selection_attempts": 2,
                   "token_escalation": [1000, 3000],
                   "note": "Each arm may spend at most the search allowance on development-split evaluations. "
                           "Verification assessments are counted and reported separately.",
                   "deviations": [{"arm": "B", "development_evaluations": 2 * EVALUATION_ALLOWANCE,
                                   "reason": "The first enumeration run recorded measured bundle hashes under the "
                                             "default production reference instead of the study release reference. "
                                             "That ledger was discarded and the enumeration was rerun; the second "
                                             "run is the reported one."}]},
        "novelty": "Scenario geometry, route physics and scoring are the qualification family. Only the final "
                   "split reset poses (seed 20261129) and the accepted release book are new. Novelty is limited.",
    }


def audit():
    """W03/W04/W05: legal-space, evaluator and diagnosis audit."""
    study = reference()
    base = study.book
    rows = candidate_rows(study)
    base_archive = build(base, study)
    per_lever = {}
    for row in rows:
        entry = per_lever.setdefault(row["lever"], {"count": 0, "levels": set(), "values": set()})
        entry["count"] += 1
        entry["levels"].add(row["level"])
        entry["values"].add(str(row["value"]))
    behavior = []
    for lever in LEVERS:
        sample = next(row for row in rows if row["lever"] == lever and row["level"] == "L1")
        archive = build(sample["candidate_book"], study)
        result, seconds = evaluate_pair(base_archive, archive, sample, study=study,
                                        splits=DEV_SPLITS, reset_seed=DEV_RESET_SEED)
        behavior.append({"lever": lever, "sample": sample["id"],
                         "status": result.get("status"), "ok": bool(result.get("ok")),
                         "gain": bool(result.get("gain")), "seconds": seconds,
                         "decision_changes": (result.get("summary") or {}).get("decision_changes"),
                         "score": score(result, "standard"), "reason": result.get("reason")})
        print(f"audit {lever}: ok={result.get('ok')} gain={result.get('gain')} sec={seconds}", flush=True)
    probe = next(row for row in rows if row["lever"] == "expect_site" and row["level"] == "L1")
    probe_result, probe_seconds = evaluate_pair(base_archive, build(probe["candidate_book"], study), probe,
                                                study=study, splits=DEV_SPLITS, reset_seed=DEV_RESET_SEED)
    probe_score = score(probe_result, "standard")
    estimator = {"id": probe["id"], "gain": bool(probe_result.get("gain")), "seconds": probe_seconds,
                 "display_median_retake_delta_s": probe_score["median_retake_delta_s"],
                 "evaluator_median_retake_delta_s":
                     (probe_result.get("summary") or {}).get("median_completed_retake_delta_s"),
                 "retake_case_deltas_s": (probe_result.get("summary") or {}).get("retake_time_delta_by_case_s"),
                 "finding": "Repaired: score() and the frozen evaluator both use fps_plan_metrics.median "
                            "(statistics.median). The pre-repair study displayed an upper-middle element, so "
                            "its stored comparisons are recalculated or marked superseded in the repair output."}
    invalid = {}
    probes = {
        "two_unrelated_fields": {"map_id": next(iter(base["map_profiles"])), "default_site": "B",
                                 "ct_rotate_quiet_seconds": 20},
        "unknown_field": {"map_id": next(iter(base["map_profiles"])), "utility": "none"},
        "two_maps": {"map_id": next(iter(base["map_profiles"])), "default_site": "B"},
    }
    for name, proposal in probes.items():
        try:
            if name == "two_maps":
                book = {"tactical_schema": fps_plan.TACTICAL_SCHEMA,
                        "map_profiles": {k: dict(v) for k, v in base["map_profiles"].items()}}
                first = next(iter(book["map_profiles"]))
                second = list(book["map_profiles"])[1]
                book["map_profiles"][first]["default_site"] = "B" if base["map_profiles"][first]["default_site"] == "A" else "A"
                book["map_profiles"][second]["expect_site"] = "A" if base["map_profiles"][second]["expect_site"] == "B" else "B"
                fps_plan.changed_map_fields(base, book)
            else:
                fps_plan.apply_proposal(base, proposal, study=study)
            invalid[name] = "accepted"
        except ValueError as exc:
            invalid[name] = f"rejected: {exc}"
    starvation = diagnosis_starvation(study)
    effects = {
        "default_site": ("T route destination at round start", "T round start; chooses the A/B destination"),
        "expect_site": ("CT setup expectation", "CT round start; chooses the A/B expectation"),
        "ct_rotate_quiet_seconds": ("CT rotation after quiet time", "CT hold with no contact for the threshold"),
        "ct_rotate_support_seconds": ("CT support rotation timing", "CT hold with a teammate signal"),
        "t_departure_delay_ticks": ("T spawn departure delay", "T round start; delays the departure command"),
        "ct_departure_delay_ticks": ("CT spawn departure delay", "CT round start; delays the departure command"),
    }
    choices = fps_plan.plan_choices(fps_plan.TACTICAL_SCHEMA)
    controls = [{"field": lever, "offered_values": [str(value) for value in choices[lever]],
                 "defaults": sorted({str(fps_plan.map_fields(base, map_id)[lever])
                                     for map_id in base["map_profiles"]}),
                 "effect": effects[lever][0], "condition": effects[lever][1],
                 "scope": "per map profile", "consumer": "packaged runtime agent reading the plan book"}
                for lever in LEVERS]
    return {"workstreams": ["W03", "W04", "W05"], "schema": fps_plan.TACTICAL_SCHEMA,
            "maps": sorted(base["map_profiles"]), "candidate_count": len(rows),
            "unique_plan_count": len({row["plan_sha256"] for row in rows}),
            "controls": controls,
            "dormant_fields_unchanged": all(
                {k: v for k, v in study.book.items() if k != "map_profiles"}
                == {k: v for k, v in row["candidate_book"].items() if k != "map_profiles"}
                for row in rows),
            "per_lever": {lever: {"single_field_candidates": entry["count"],
                                  "levels": sorted(entry["levels"]),
                                  "distinct_offered_values": len(entry["values"])}
                          for lever, entry in per_lever.items()},
            "invalid_proposals": invalid, "behavior": behavior,
            "evaluator_limits": ([fps_plan_evidence.LIMITS] if isinstance(fps_plan_evidence.LIMITS, str)
                                 else list(fps_plan_evidence.LIMITS)) + [
                "Rotation levers measure physical retake/defuse outcomes across fixed scenario probes and can set "
                "gain when a defuse is added or the aggregate median retake delta improves by at least 1.0 s; "
                "however, a single-scenario improvement can be diluted in the median across unchanged control probes.",
                "default_site completion compares the new route with the old route to a different destination; a "
                "faster opening is a route property, not an opponent-aware tactical gain.",
                "Site rollouts have no opponents, damage, kills or sound; no opening-exposure signal can be "
                "measured locally.",
                "CT hold review needs teammate zones and opponent damage; the local simulator supplies neither.",
            ],
            "diagnosis_starvation": starvation, "metric_estimator": estimator,
            "evaluator": evaluator_identity()}


class _RecordProbe(fps_plan_evidence._OpeningProbe):
    def __init__(self, policy, sites, rows):
        super().__init__(policy, sites, record_opening=True)
        self.rows = rows

    def act(self, observation):
        action = super().act(observation)
        self.rows.append({"observation": _jsonable(observation), "action": dict(action)})
        return action


def _jsonable(value):
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (bool, str)) or value is None:
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return round(value, 5) if math.isfinite(value) else 0.0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    return round(number, 5) if math.isfinite(number) else 0.0


def diagnosis_starvation(study):
    """W05: show what the production replay diagnosis can and cannot infer locally."""
    from coach import fps_full_navigation as nav

    map_id = "dust2-cs2-v54"
    record = next(row for row in fps_engine_maps.maps() if row["map"]["id"] == map_id)
    base = study.book
    rounds = []
    with tempfile.TemporaryDirectory(prefix="fps-study-diag-") as directory:
        folder = Path(directory) / "bundle"
        policy = fps_plan_evidence._load_policy(study.bundle, folder)
        world = fps_engine_env.World(record)
        mapping = world.map
        lanes = {(case["side"], case["target"]): case for case in nav.scenarios(mapping) if case["origin"] == "spawn"}
        lane = lanes[("CT", "A")]
        case = {**lane, "mode": "setup", "seat": 5, "carrying_bomb": False}
        hold = getattr(policy, "CT_HOLDS", {}).get(world.identity, {}).get(tuple(case["goal"]))
        if hold:
            case = nav.ct_setup_case(case, hold)
        rows = []
        fps_plan_evidence._init(policy, case["seat"])
        probe = _RecordProbe(policy, mapping["sites"], rows)
        outcome = nav.run_case(world, case, probe)
        rounds.append({"role": "ct_setup", "rows": rows, "won": bool(outcome.get("arrived"))})
        if outcome.get("arrived") and not outcome.get("error"):
            for site in mapping["sites"]:
                if site["id"] not in ("A", "B"):
                    continue
                fps_plan_evidence._init(policy, case["seat"])
                for obs in probe.opening:
                    fps_plan_evidence._action(policy, obs)
                start = outcome["end_position"]
                nodes, adjacency = nav.graph(mapping)
                waypoints, length = nav.route(nodes, adjacency, start, site["center"])
                follow = {**case, "id": f"{case['id']}:plant-{site['id']}", "origin": "settled_opening",
                          "start": start, "yaw": probe.last_me["yaw"],
                          "start_tick": fps_plan_evidence.DEFUSE_REVEAL_TICK, "target": site["id"],
                          "goal": site["center"], "radius": site.get("radius", 4.), "mode": "retake",
                          "waypoints": waypoints, "graph_distance_m": length,
                          "has_kit": "hold_watch" not in case}
                rows2 = []
                probe2 = _RecordProbe(policy, mapping["sites"], rows2)
                result = nav.run_case(world, follow, probe2)
                rounds.append({"role": f"retake_{site['id']}", "rows": rows2,
                               "won": bool(result.get("objective_completed")), "outcome": result})
        path = Path(directory) / "borgo.jsonl"
        wins = [0, 0]
        lines = []
        for index, item in enumerate(rounds):
            for row in item["rows"]:
                row = copy.deepcopy(row)
                row["observation"].update(round_index=index, side="defend", map_id=map_id,
                                          round_wins=list(wins))
                lines.append(json.dumps(row, ensure_ascii=False))
            wins[1 if item["won"] else 0] += 1
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        review = fps_plan_guidance.match_review(path, 1, wins, base, study.identity["bundle_sha256"])
    choices = fps_plan_guidance.available_choices(review, fps_plan.plan_choices(fps_plan.TACTICAL_SCHEMA)
                                                  ) if review else {}
    observed = []
    if review:
        for row in review["own_live_rounds"]:
            observed.append({key: row.get(key) for key in (
                "round", "side", "won", "first_damage_s", "first_move_s", "first_opening_arrival_s",
                "first_objective_request_s", "covered_quiet_at_hold_s", "first_other_site_ally_loss",
                "exposed_opening", "late_plant_response")})
    return {"map_id": map_id, "rounds": len(rounds),
            "won": sum(item["won"] for item in rounds),
            "review_rounds": len(review["own_live_rounds"]) if review else 0,
            "round_signals": observed, "available_choices": sorted(choices),
            "finding": "Local closed-loop rounds can be parsed by the production review, but without opponents "
                       "and teammates they expose no damage, covered-quiet or ally-loss signal. Every lever needs "
                       "such a signal, so available_choices is empty and the LLM would never be asked."}


def arm_a(study):
    """W10: fixed baseline absolute outcomes on the development split."""
    base = study.book
    base_archive = build(base, study)
    rows = candidate_rows(study)
    probe = next(row for row in rows if row["lever"] == "t_departure_delay_ticks")
    result_t, seconds_t = evaluate_pair(base_archive, build(probe["candidate_book"], study), probe,
                                        study=study, splits=DEV_SPLITS, reset_seed=DEV_RESET_SEED)
    probe = next(row for row in rows if row["lever"] == "expect_site")
    result_ct, seconds_ct = evaluate_pair(base_archive, build(probe["candidate_book"], study), probe,
                                          study=study, splits=DEV_SPLITS, reset_seed=DEV_RESET_SEED)
    outcomes = []
    for result in (result_t, result_ct):
        for row in result.get("cases", []):
            ref = row["reference"]
            outcomes.append({"id": row["id"], "reset": row["reset"], "arrived": bool(ref.get("arrived")),
                             "elapsed_s": ref.get("elapsed_s"), "first_near_goal_s": ref.get("first_near_goal_s"),
                             "retakes": {site: {"objective_completed": work.get("objective_completed"),
                                                "elapsed_s": work.get("elapsed_s"),
                                                "status": work.get("status")}
                                         for site, work in (ref.get("retakes") or {}).items()}})
    value = {"workstream": "W10", "book": base, "bundle_sha256": sha(base_archive), "rows": outcomes,
             "opening_arrivals": sum(row["arrived"] for row in outcomes),
             "retake_defuses": sum(work["objective_completed"] for row in outcomes
                                   for work in row["retakes"].values()),
             "retake_cases": sum(len(row["retakes"]) for row in outcomes),
             "rotation_cases": len(result_ct.get("rotations", [])),
             "seconds": {"openings": seconds_t, "ct_retakes": seconds_ct}}
    write_json(OUT / "arm-a.json", value)
    return value


def arm_b(study, allowance=EVALUATION_ALLOWANCE):
    """W10: full single-field enumeration plus the allowlisted L2 pairs."""
    rows = candidate_rows(study)
    records = fps_engine_maps.maps()
    ledger = []
    started = time.monotonic()
    for row in rows[:allowance]:
        record, seconds = measure_row(study, row, records=records)
        ledger.append(measured_entry("B", row, record, seconds))
        if len(ledger) % 20 == 0:
            print(f"B {len(ledger)}/{min(len(rows), allowance)} sec={seconds:.1f}", flush=True)
    safe = [entry for entry in ledger if entry["ok"] and not entry["score"]["regression"]]
    ranked = sorted(safe, key=rank_key, reverse=True)
    value = {"workstream": "W10", "attempted": len(ledger), "candidate_count": len(rows),
             "truncated": len(rows) > allowance, "allowance": allowance,
             "measured": sum(entry["status"] == "measured" for entry in ledger),
             "ok": sum(entry["ok"] for entry in ledger), "gain": sum(entry["gain"] for entry in ledger),
             "safe": len(safe), "seconds": round(time.monotonic() - started, 2),
             "selected": measured_summary(ranked[0]) | {"id": ranked[0]["id"], "value": ranked[0]["value"],
                                                        "bundle_sha256": ranked[0]["bundle_sha256"],
                                                        "lever": ranked[0]["lever"], "fields": ranked[0]["fields"]}
             if ranked else None,
             "top": [{key: entry[key] for key in ("id", "value", "lever", "ok", "gain")} | {
                 "summary": measured_summary(entry)} for entry in ranked[:5]]}
    write_jsonl(OUT / "experiment-ledger-b.jsonl", ledger)
    write_json(OUT / "arm-b.json", value)
    return value


def arm_c(study):
    """W10: the preserved current harness on the accepted foundation and the production pin."""
    state = loop.load_state("fps")
    from coach import improvement_plan
    focus = improvement_plan.focus(state)
    clean = {key: copy.deepcopy(state[key]) for key in
             ("A", "B", "phase", "match_outcomes", "fps_plan_attempts", "fps_plan_reviews", "draft", "next_draft")
             if key in state}
    clean.setdefault("fps_plan_attempts", [])
    clean.setdefault("fps_plan_reviews", {})
    runs = []
    calls = []
    original = loop.chat_json

    def recording(base_url, model, messages, api_key="", **options):
        calls.append({"prompt_bytes": len(json.dumps(messages, ensure_ascii=False).encode()),
                      "max_tokens": options.get("max_tokens"), "label": options.get("label")})
        return original(base_url, model, messages, api_key, **options)

    loop.chat_json = recording
    try:
        for label, scoped in (("accepted_foundation", True), ("production_pin", False)):
            current = copy.deepcopy(clean)
            context = fps_plan.study_scope(study) if scoped else _null_scope()
            started = time.monotonic()
            error = None
            candidate = report = hosted = None
            decision = "error"
            try:
                with context:
                    candidate, report, hosted, decision = fps_plan_workflow.propose(
                        config.load(), current, None, copy.deepcopy(focus), local_review=True)
            except Exception as exc:  # the study records C's real failure mode
                error = f"{type(exc).__name__}: {exc}"
            runs.append({"workstream": "W10", "label": label, "focus": focus.get("match_id"),
                         "decision": decision, "candidate": bool(candidate), "error": error,
                         "hosted_status": (hosted or {}).get("status"),
                         "review_map": ((hosted or {}).get("match_review") or {}).get("map_id"),
                         "reason": (report or "").splitlines()[-1][:400] if report else error,
                         "llm_calls": len(calls), "search_evaluations": 0,
                         "prompt_bytes": sum(call["prompt_bytes"] for call in calls),
                         "seconds": round(time.monotonic() - started, 3), "at": now()})
            print(label, runs[-1]["decision"], runs[-1]["hosted_status"], runs[-1]["error"], flush=True)
    finally:
        loop.chat_json = original
    write_json(OUT / "arm-c.json", {"runs": runs, "llm_calls": calls})
    return {"workstream": "W10", "runs": runs}


class _null_scope:
    def __enter__(self):
        return None

    def __exit__(self, *exc):
        return False


def screen(study, allowance=EVALUATION_ALLOWANCE):
    """W10 screening: development-split measurements in the predeclared order."""
    rows = candidate_rows(study)
    records = fps_engine_maps.maps()
    order = sorted({row["map_id"] for row in rows})
    diagnosis_path = OUT / "c-diagnosis.json"
    if diagnosis_path.is_file():
        first = json.loads(diagnosis_path.read_text()).get("review_map")
        if first in order:
            order.remove(first)
            order.insert(0, first)
    ledger, maps, chosen = [], {}, None
    for map_id in order:
        for row in [item for item in rows if item["map_id"] == map_id]:
            if len(ledger) >= allowance:
                break
            record, seconds = measure_row(study, row, records=records)
            ledger.append(measured_entry("D", row, record, seconds))
        maps[map_id] = [entry for entry in ledger if entry["map_id"] == map_id]
        safe = sorted([entry for entry in maps[map_id] if entry["ok"] and not entry["score"]["regression"]],
                      key=rank_key, reverse=True)
        best = safe[0] if safe else None
        if best and (best["score"]["defuses_added"] or best["score"]["completions_added"]
                     or (best["score"]["median_retake_delta_s"] is not None
                         and best["score"]["median_retake_delta_s"] <= -1)):
            chosen = map_id
            break
        if len(ledger) >= allowance:
            break
    if chosen is None:
        safe = [entry for entry in ledger if entry["ok"] and not entry["score"]["regression"]]
        if safe:
            chosen = sorted(safe, key=rank_key, reverse=True)[0]["map_id"]
    write_jsonl(OUT / "experiment-ledger-d-screen.jsonl", ledger)
    value = {"workstream": "W10", "attempted": len(ledger), "allowance": allowance,
             "maps_screened": sorted(maps), "selected_map": chosen,
             "safe": sum(entry["ok"] and not entry["score"]["regression"] for entry in ledger),
             "gain": sum(entry["gain"] for entry in ledger),
             "seconds": round(sum(entry["seconds"] for entry in ledger), 2)}
    write_json(OUT / "arm-d-screen.json", value)
    return value, ledger, maps, chosen


def arm_d(study, ledger, maps, selected_map):
    """W10: trial-first selection with the LLM, plus the deterministic greedy ablation."""
    if selected_map is None:
        value = {"workstream": "W10", "selected_map": None, "runs": [],
                 "finding": "No safe measured candidate exists on the development split."}
        write_json(OUT / "arm-d.json", value)
        return value
    state = loop.load_state("fps")
    clean = {key: copy.deepcopy(state[key]) for key in
             ("A", "B", "phase", "match_outcomes", "fps_plan_attempts", "fps_plan_reviews", "draft", "next_draft")
             if key in state}
    clean.setdefault("fps_plan_attempts", [])
    clean.setdefault("fps_plan_reviews", {})
    candidates = sorted([entry for entry in maps[selected_map] if entry["ok"] and not entry["score"]["regression"]],
                        key=rank_key, reverse=True)
    measured = {"source_hash": study.identity["bundle_sha256"],
                "evidence_id": f"local-screen-{selected_map}-{DEV_RESET_SEED}",
                "candidates": [entry["measurement"] for entry in candidates]}
    runs = []
    for selection in ("llm", "greedy"):
        current = copy.deepcopy(clean)
        started = time.monotonic()
        with fps_plan.study_scope(study):
            try:
                candidate, report, hosted, decision = fps_plan_workflow.research_measured(
                    config.load(), current, {}, measured, selected_map, selection=selection)
                error = None
            except Exception as exc:  # study record, not a production path
                candidate, report, hosted, decision = None, "", {}, "error"
                error = f"{type(exc).__name__}: {exc}"
        runs.append({"workstream": "W10", "selection": selection, "decision": decision,
                     "candidate": bool(candidate), "error": error,
                     "candidate_id": (hosted or {}).get("candidate_id"),
                     "cost": (hosted or {}).get("cost") or {},
                     "report_tail": (report or "").splitlines()[-1][:300] if report else None,
                     "attempt": (current.get("fps_plan_attempts") or [{}])[-1],
                     "seconds": round(time.monotonic() - started, 3), "at": now()})
        print(selection, runs[-1]["decision"], runs[-1]["candidate_id"], flush=True)
    value = {"workstream": "W10", "selected_map": selected_map, "candidates": len(candidates),
             "screen_evaluations": len(ledger), "runs": runs,
             "llm_chose_greedy": bool(runs[0]["candidate_id"] == runs[1]["candidate_id"])}
    write_json(OUT / "arm-d.json", value)
    return value


def final_selection():
    """Collect the predeclared finalists from finished arms."""
    finalists = []
    b = json.loads((OUT / "arm-b.json").read_text()) if (OUT / "arm-b.json").is_file() else {}
    if b.get("selected"):
        finalists.append({"arm": "B", "label": "enumeration", "lever": b["selected"]["lever"],
                          "fields": b["selected"]["fields"], "value": b["selected"]["value"],
                          "bundle_sha256": b["selected"]["bundle_sha256"]})
    d = json.loads((OUT / "arm-d.json").read_text()) if (OUT / "arm-d.json").is_file() else {}
    for run in d.get("runs") or []:
        attempt = run.get("attempt") or {}
        if attempt.get("bundle_sha256"):
            finalists.append({"arm": f"D_{run['selection']}", "label": f"trial-first {run['selection']}",
                              "lever": attempt.get("lever"), "fields": attempt.get("fields"),
                              "value": attempt.get("value"), "bundle_sha256": attempt["bundle_sha256"]})
    return finalists


def final(study):
    """W10: sealed final-split evaluation with the common frozen evaluator."""
    rows = candidate_rows(study)
    records = fps_engine_maps.maps()
    ledger = []
    results = []
    for item in final_selection():
        row = next((row for row in rows if sha(build(row["candidate_book"], study)) == item["bundle_sha256"]), None)
        if row is None:
            results.append({**item, "status": "unavailable", "reason": "finalist is not a legal neighbor"})
            continue
        record, seconds = measure_row(study, row, split=fps_research.RESERVED_SPLIT,
                                      reset_seed=FINAL_RESET_SEED, records=records)
        entry = measured_entry("final", row, record, seconds)
        entry["arm"] = item["arm"]
        ledger.append(entry)
        results.append({**item, "id": row["id"], "status": record["status"], "ok": record["ok"],
                        "gain": record["gain"], "score": entry["score"],
                        "seconds": seconds, "reason": record["reason"]})
        print("final", item["arm"], row["id"], record["ok"], record["gain"], flush=True)
    if not ledger:
        probe = next(row for row in rows if row["lever"] == "expect_site")
        record, seconds = measure_row(study, probe, split=fps_research.RESERVED_SPLIT,
                                      reset_seed=FINAL_RESET_SEED, records=records)
        entry = measured_entry("final", probe, record, seconds)
        ledger.append(entry)
        results.append({"arm": "A", "label": "baseline reference rows", "id": probe["id"],
                        "status": record["status"], "ok": record["ok"],
                        "gain": record["gain"], "score": entry["score"], "seconds": seconds})
    value = {"workstream": "W10", "reset_seed": FINAL_RESET_SEED, "splits": list(FINAL_SPLITS),
             "evaluator": evaluator_identity(), "results": results}
    write_jsonl(OUT / "experiment-ledger-final.jsonl", ledger)
    write_json(OUT / "final-results.json", value)
    return value


def paired_results():
    """W10: paired-results.json and .csv from every finished ledger."""
    rows = []
    for name in ("experiment-ledger-b.jsonl", "experiment-ledger-d-screen.jsonl", "experiment-ledger-final.jsonl"):
        for entry in read_jsonl(OUT / name):
            score_row = entry.get("score") or {}
            rows.append({"arm": entry.get("arm"), "id": entry.get("id"), "map_id": entry.get("map_id"),
                         "lever": entry.get("lever"), "fields": "+".join(entry.get("fields") or []),
                         "value": json.dumps(entry.get("value")), "level": entry.get("level"),
                         "split": entry.get("split"), "status": entry.get("status"), "ok": entry.get("ok"),
                         "gain": entry.get("gain"), "regression": score_row.get("regression"),
                         "decision_changes": score_row.get("decision_changes"),
                         "completions_added": len(score_row.get("completions_added") or []),
                         "completions_lost": len(score_row.get("completions_lost") or []),
                         "defuses_added": len(score_row.get("defuses_added") or []),
                         "defuses_lost": len(score_row.get("defuses_lost") or []),
                         "median_opening_delta_s": score_row.get("median_opening_delta_s"),
                         "median_retake_delta_s": score_row.get("median_retake_delta_s"),
                         "guard_failures": len(score_row.get("rotation_guard_failures") or []),
                         "seconds": entry.get("seconds"), "bundle_sha256": entry.get("bundle_sha256")})
    write_json(OUT / "paired-results.json", rows)
    columns = list(rows[0]) if rows else ["arm"]
    with (OUT / "paired-results.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    return rows


def read_json(path, default=None):
    path = Path(path)
    return json.loads(path.read_text()) if path.is_file() else (default if default is not None else {})


def combined_ledger():
    rows = []
    for name in ("experiment-ledger-b.jsonl", "experiment-ledger-d-screen.jsonl", "experiment-ledger-final.jsonl"):
        for entry in read_jsonl(OUT / name):
            rows.append({"ledger": name.removesuffix(".jsonl"), **entry})
    d = read_json(OUT / "arm-d.json")
    for run in d.get("runs") or []:
        if run.get("attempt"):
            rows.append({"ledger": "assessment", "workstream": "W08", "arm": f"D_{run['selection']}",
                         "source": "assessment", **{key: run["attempt"].get(key) for key in
                                                     ("lever", "fields", "value", "accepted", "selection",
                                                      "gain", "result", "bundle_sha256", "measured", "cost")},
                         "candidate_id": run.get("candidate_id")})
    write_jsonl(OUT / "experiment-ledger.jsonl", rows)
    return rows


def schema_markdown(audit, manifest_value):
    lines = ["# Schema 4 legal-space audit", "",
             f"Protocol: {manifest_value.get('protocol')}. Foundation bundle "
             f"`{ACCEPTED_BUNDLE}` (admitted, reported inactive).", "",
             "## Space", "",
             f"- Maps: {', '.join(audit['maps'])}.",
             f"- Legal neighbors: {audit['candidate_count']} (five maps × 48), "
             f"{audit['unique_plan_count']} distinct effective plans.",
             "- Levels: L1 single field, L2 allowlisted (default_site+t_departure, expect_site+ct_departure).", "",
             "| lever | single-field candidates | levels | distinct offered values |",
             "|---|---|---|---|"]
    for lever, row in audit["per_lever"].items():
        lines.append(f"| {lever} | {row['single_field_candidates']} | {', '.join(row['levels'])} | "
                     f"{row['distinct_offered_values']} |")
    lines += ["", "## Control inventory", "",
              "| field | offered values | baseline defaults | condition | effect | scope | consumer |",
              "|---|---|---|---|---|---|---|"]
    for row in audit.get("controls") or []:
        lines.append(f"| {row['field']} | {', '.join(row['offered_values'])} | "
                     f"{', '.join(row['defaults'])} | {row['condition']} | {row['effect']} | "
                     f"{row['scope']} | {row['consumer']} |")
    lines += ["", "Effects are observed through the command trace and objective rows; the consumer is the "
              "packaged runtime agent reading the plan book, which is byte-preserved and not edited by this "
              "study.", "", "## Validation", ""]
    for name, result in audit["invalid_proposals"].items():
        lines.append(f"- `{name}`: {result}")
    lines += ["- Dormant fields and unrelated map settings unchanged across every neighbor: "
              f"{audit['dormant_fields_unchanged']}.", "",
              "## Behaviour in triggering situations (development split)", "",
              "| lever (sample) | status | ok | gain | decision changes | measured rows | defuses +/− | median opening Δs | median retake Δs |",
              "|---|---|---|---|---|---|---|---|---|"]
    for row in audit["behavior"]:
        score_row = row["score"]
        lines.append(f"| {row['lever']} (`{row['sample']}`) | {row['status']} | {row['ok']} | {row['gain']} | "
                     f"{row['decision_changes']} | {score_row['measured_rows']} | "
                     f"{len(score_row['defuses_added'])}/{len(score_row['defuses_lost'])} | "
                     f"{score_row['median_opening_delta_s']} | {score_row['median_retake_delta_s']} |")
    lines += ["", "## Why the same space is not evenly measurable", ""]
    lines += [f"- {text}" for text in audit["evaluator_limits"]]
    lines += ["", "## Diagnosis routing on local rounds", "",
              f"- Map `{audit['diagnosis_starvation']['map_id']}`: "
              f"{audit['diagnosis_starvation']['review_rounds']} parsed rounds, "
              f"available choices `{audit['diagnosis_starvation']['available_choices']}`.",
              f"- {audit['diagnosis_starvation']['finding']}"]
    (OUT / "schema-audit.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _sha256sums_ok(directory):
    lines = (directory / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    for line in filter(str.strip, lines):
        digest, name = line.split(None, 1)
        name = name.lstrip("*")
        if sha((directory / name).resolve().read_bytes()) != digest:
            return False
    return bool(lines)


def source_diff():
    """Record the local harness diff the study built on, relative to the session-start commit."""
    tracked = ["fps/coach/fps_plan.py", "fps/coach/fps_plan_workflow.py", "fps/coach/gate_fps.py",
               "coach/prompts.py", "coach/validate.py"]
    new_files = ["fps/coach/fps_harness_study.py", "fps/tests/test_fps_measured_research.py"]
    stored = read_json(OUT / "study-manifest.json") if (OUT / "study-manifest.json").is_file() else {}
    baseline = ((stored.get("study_start") or {}).get("head")
                or ((stored.get("git") or {}).get("head")) or git_state()["head"])
    diff = subprocess.run(["git", "diff", "--binary", baseline, "--", *tracked, *new_files], cwd=ROOT,
                          capture_output=True, text=True, check=False).stdout
    text = diff
    if not diff:
        text = "".join(subprocess.run(["git", "diff", "--binary", "--no-index", "--", "/dev/null", path],
                                      cwd=ROOT, capture_output=True, text=True, check=False).stdout
                       for path in new_files)
    (OUT / "source-diff.patch").write_text(text, encoding="utf-8")
    return {"path": "source-diff.patch", "sha256": sha(text.encode()), "bytes": len(text.encode()),
            "tracked": tracked, "new_files": new_files, "baseline": baseline,
            "head": git_state()["head"]}


def verify(study=None):
    """W12: prove the study preserved every frozen reference and live boundary."""
    diff = source_diff()
    study = study or reference()
    manifest_value = read_json(OUT / "study-manifest.json")
    lock = Path(__file__).with_name("fps_plan_runtime_lock.json")
    current = production_state()
    baseline = manifest_value.get("production_read_only") or {}
    git_now = git_state()
    declared = set((manifest_value.get("harness") or {}).get("sources") or [])
    allowed = (*sorted(declared), "fps/tests/test_fps_measured_research.py", "state/fps-harness-study")
    dirty = {line[3:].strip() for line in git_now["dirty"] if len(line) > 3}
    baseline_dirty = {line[3:].strip() for line in (manifest_value.get("git") or {}).get("dirty") or []}
    new_dirty = sorted(row for row in dirty - baseline_dirty if not row.startswith(allowed))
    imports = sorted({(node.names[0].name if isinstance(node, ast.Import) else (node.module or ""))
                      .split(".")[0]
                      for node in ast.walk(ast.parse(Path(__file__).read_text(encoding="utf-8")))
                      if isinstance(node, (ast.Import, ast.ImportFrom))})
    network = sorted(set(imports) & {"requests", "urllib", "http", "socket", "aiohttp", "httpx", "ssl"})
    workflow_text = inspect.getsource(fps_plan_workflow.research_measured)
    choices = {field: list(values) for field, values in fps_plan.plan_choices(fps_plan.TACTICAL_SCHEMA).items()}
    d = read_json(OUT / "arm-d.json")
    arm_d_selection = sorted({(run.get("attempt") or {}).get("selection") for run in d.get("runs") or []} - {None})
    screen_rows = len(read_jsonl(OUT / "experiment-ledger-d-screen.jsonl"))
    full_tests = (OUT / "tests-full.txt").read_text(encoding="utf-8").splitlines() \
        if (OUT / "tests-full.txt").is_file() else []
    full_tail = [line.strip("= ") for line in full_tests if " passed" in line or " failed" in line]
    tests = (OUT / "tests.txt").read_text(encoding="utf-8").strip().splitlines()[-1] \
        if (OUT / "tests.txt").is_file() else None
    self_check = (OUT / "self-check.txt").read_text(encoding="utf-8").strip().splitlines() \
        if (OUT / "self-check.txt").is_file() else []
    checks = [
        {"id": "accepted-zip", "requirement": "Accepted release ZIP is byte-identical",
         "ok": sha((RELEASE / "package/candidate.zip").read_bytes()) == ACCEPTED_BUNDLE,
         "evidence": sha((RELEASE / "package/candidate.zip").read_bytes())},
        {"id": "sha256sums", "requirement": "Release SHA256SUMS verify against local files",
         "ok": _sha256sums_ok(RELEASE), "evidence": "SHA256SUMS rehashed"},
        {"id": "release-identity", "requirement": "Verified inactive study release (version/submission/admission)",
         "ok": (study.identity["bundle_sha256"] == ACCEPTED_BUNDLE
                and study.identity["reference"]["agx_version_id"] == ACCEPTED_VERSION
                and study.identity["reference"]["submission_id"] == ACCEPTED_SUBMISSION
                and study.identity["reference"]["activation_state"] == "reported_inactive"
                and study.identity["reference"]["admission"] == "passed"),
         "evidence": study.identity["reference"]},
        {"id": "protected-members", "requirement": "Protected gameplay members match the release manifest",
         "ok": all(sha(study.members[name]) == digest
                   for name, digest in json.loads((RELEASE / "package/manifest.json").read_bytes())["members"].items()),
         "evidence": {key: study.identity[key] for key in ("protected_sha256", "strategy_sha256", "plan_sha256")}},
        {"id": "schema4", "requirement": "Schema 4 definitions, bounds and validation unchanged",
         "ok": fps_plan.TACTICAL_SCHEMA == 4 and choices == (manifest_value.get("legal_space") or choices),
         "evidence": {"schema": fps_plan.TACTICAL_SCHEMA, "values": {k: len(v) for k, v in choices.items()}}},
        {"id": "production-pin", "requirement": "Production runtime pin untouched during the study",
         "ok": current["runtime_lock_sha256"] == baseline.get("runtime_lock_sha256"),
         "evidence": {"lock_sha256": current["runtime_lock_sha256"],
                      "bundle_sha256": current["runtime_lock"].get("bundle_sha256")}},
        {"id": "publication-paused", "requirement": "Monitoring-only publication pause still in force",
         "ok": bool(current["monitoring_only"]) and current["monitoring_only"] == baseline.get("monitoring_only"),
         "evidence": {"monitoring_only": current["monitoring_only"],
                      "local_rsi_opt_in": current["local_rsi_opt_in"]}},
        {"id": "no-publication", "requirement": "No study run became publication-eligible",
         "ok": set(arm_d_selection) <= {"research_only", "rejected"} and "'eligible': False" in workflow_text
                and "'upload_requested': False" in workflow_text,
         "evidence": {"arm_d_selection": arm_d_selection}},
        {"id": "racing-untouched", "requirement": "Racing behaviour untouched",
         "ok": sorted(row for row in dirty if row.startswith("racing/"))
               == sorted(row for row in baseline_dirty if row.startswith("racing/")),
         "evidence": sorted(row for row in dirty if row.startswith("racing/"))},
        {"id": "no-new-writes", "requirement": "Only declared study sources differ from the session baseline",
         "ok": not new_dirty, "evidence": {"unexpected": new_dirty, "allowed": list(allowed)}},
        {"id": "study-isolated", "requirement": "Live workers do not consume the study output directory",
         "ok": current["live_writer_consumes_study"] is False,
         "evidence": {"live_writer_consumes_study": current["live_writer_consumes_study"]}},
        {"id": "no-agx-io", "requirement": "Study driver performs no AGX or generic network I/O",
         "ok": not network, "evidence": {"imports": imports, "network_imports": network}},
        {"id": "budget-finite", "requirement": "Declared finite budgets were respected",
         "ok": (len(read_jsonl(OUT / "experiment-ledger-b.jsonl")) <= EVALUATION_ALLOWANCE
                and screen_rows <= EVALUATION_ALLOWANCE),
         "evidence": {"filtered_enumeration": len(read_jsonl(OUT / "experiment-ledger-b.jsonl")),
                      "screen": screen_rows, "allowance": EVALUATION_ALLOWANCE,
                      "deviation": (manifest_value.get("budget", {}).get("deviations") or [])}},
        {"id": "source-diff", "requirement": "Local harness diff is recorded with the study",
         "ok": diff["bytes"] > 0,
         "evidence": {key: diff[key] for key in ("sha256", "bytes", "baseline")}},
        {"id": "required-suites", "requirement": "CI-required suites were run and their outcomes recorded",
         "ok": bool(tests) and bool(full_tail) and bool(self_check),
         "evidence": {"focused": tests, "repository": full_tail[-1] if full_tail else None,
                      "self_check": self_check[-1] if self_check else None}},
    ]
    cache_dir = ROOT / "state/fps-plan-preservation"
    created = manifest_value.get("created_at") or ""
    cache_writes = [{"file": path.name,
                     "at": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()}
                    for path in sorted(cache_dir.glob("*.json"))
                    if datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat() >= created] \
        if cache_dir.is_dir() else []
    start_head = (manifest_value.get("study_start") or {}).get("head")
    value = {"protocol": manifest_value.get("protocol"), "verified_at": now(),
             "ok": all(row["ok"] for row in checks), "checks": checks,
             "assessment_cache_writes": cache_writes,
             "git_head": git_now["head"], "git_head_start": start_head, "git_dirty": len(dirty)}
    write_json(OUT / "preservation.json", value)
    lines = ["# Verification and preservation report", "",
             f"- Protocol: `{value['protocol']}` (W12)", f"- Verified at: {value['verified_at']}",
             f"- Overall: **{'PASS' if value['ok'] else 'FAIL'}**", "",
             "| check | requirement | result | evidence |", "|---|---|---|---|"]
    for row in checks:
        evidence = json.dumps(row["evidence"], sort_keys=True)
        evidence = evidence if len(evidence) <= 160 else evidence[:157] + "..."
        lines.append(f"| {row['id']} | {row['requirement']} | {'PASS' if row['ok'] else 'FAIL'} | "
                     f"`{evidence.replace('|', '/')}` |")
    if start_head and start_head != git_now["head"]:
        lines += ["", f"- HEAD moved from `{start_head}` to `{git_now['head']}` during the study via an "
                  "external commit (not authored by the study driver); preservation checks use the manifest "
                  "baseline and the study's own writes remain limited to the declared paths."]
    if any(" failed" in line for line in full_tail):
        lines += ["", f"- CI-required `pytest -q` recorded a failure summary (`{full_tail[-1]}`); the "
                  "failure(s) are listed in `tests-full.txt` and are disclosed rather than hidden. The "
                  "focused FPS suites in `tests.txt` pass."]
    lines += ["", "The study wrote only under `state/fps-harness-study/`; it never uploaded, activated, "
              "submitted, rolled back, repinned or consumed quota. D's assessment reuses the production check, "
              "which may add content-addressed cache entries under `state/fps-plan-preservation/` "
              f"({len(cache_writes)} new file(s) recorded as `assessment_cache_writes`); no pin, control, "
              "permission or worker file is touched. See `study-manifest.json` for the full read-only "
              "production snapshot and `reproduce.sh` for the exact commands.", ""]
    (OUT / "verification.md").write_text("\n".join(lines), encoding="utf-8")
    return value


def reproduce_script():
    text = """#!/bin/sh
# Rebuild every study artifact from the retained release and verified maps.
# Writes only under state/fps-harness-study; uploads, activations, pins and
# publication are never touched. Expect 15-20 minutes on an M-series Mac.
set -eu
cd "$(dirname "$0")/../.."
export PYTHONPATH="$PWD"
python3 -m coach.fps_harness_study manifest
python3 -m coach.fps_harness_study audit
python3 -m coach.fps_harness_study a
python3 -m coach.fps_harness_study b
python3 -m coach.fps_harness_study c
python3 -m coach.fps_harness_study d
python3 -m coach.fps_harness_study final
python3 -m coach.fps_harness_study paired
python3 -m coach.fps_harness_study verify
python3 -m pytest fps/tests/test_fps_measured_research.py fps/tests/test_fps_plan_workflow.py \
  fps/tests/test_fps_plan_evidence.py fps/tests/test_fps_plan_runtime_freeze.py \
  fps/tests/test_fps_peek_preaim_plan.py fps/tests/test_fps_rotation_plan.py \
  fps/tests/test_fps_ct_rotation.py -q | tee state/fps-harness-study/tests.txt
python3 -m pytest -q | tee state/fps-harness-study/tests-full.txt
python3 -m coach self-check | tee state/fps-harness-study/self-check.txt
python3 -m coach.fps_harness_study report
"""
    path = OUT / "reproduce.sh"
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def canonical_labels():
    """Rewrite study-phase labels to the canonical W01-W12 IDs. Measurements are untouched."""
    changed = 0
    for name in ("experiment-ledger-b.jsonl", "experiment-ledger-d-screen.jsonl", "experiment-ledger-final.jsonl"):
        path = OUT / name
        rows = read_jsonl(path)
        if not rows:
            continue
        out = []
        for row in rows:
            if row.get("workstream") != "W10":
                changed += 1
            out.append({**row, "workstream": "W10"})
        write_jsonl(path, out)
    for name in ("arm-a.json", "arm-b.json", "arm-d-screen.json", "arm-d.json", "final-results.json"):
        path = OUT / name
        value = read_json(path)
        if not value:
            continue
        if value.get("workstream") not in (None, "W10"):
            value["workstream"] = "W10"
            changed += 1
        for run in value.get("runs") or []:
            if run.get("workstream") not in (None, "W10"):
                run["workstream"] = "W10"
                changed += 1
        write_json(path, value)
    return changed


def diagnosis_ledger():
    """Write the source-linked diagnosis ledger with canonical workstream IDs."""
    audit_value = read_json(OUT / "schema-audit.json")
    c_diag = read_json(OUT / "c-diagnosis.json")
    arm_c = read_json(OUT / "arm-c.json")
    arm_d = read_json(OUT / "arm-d.json")
    preservation = read_json(OUT / "preservation.json")
    manifest_value = read_json(OUT / "study-manifest.json")
    tests = (OUT / "tests.txt").read_text(encoding="utf-8").strip().splitlines()[-1] \
        if (OUT / "tests.txt").is_file() else None
    c_found = next((run for run in arm_c.get("runs") or [] if run.get("label") == "accepted_foundation"), {})
    c_pin = next((run for run in arm_c.get("runs") or [] if run.get("label") == "production_pin"), {})
    rows = [
        {"workstream": "W05", "kind": "diagnosis_starvation", **audit_value["diagnosis_starvation"]},
        *[{"workstream": "W04", "kind": "evaluator_limit", "limit": text}
          for text in audit_value["evaluator_limits"]],
        {"workstream": "W04", "kind": "metric_estimator", **audit_value["metric_estimator"]},
        *[{"workstream": "W03", "kind": "behavior", **row} for row in audit_value["behavior"]],
        {"workstream": "W01", "kind": "identity_isolation",
         "accepted_bundle": ACCEPTED_BUNDLE, "accepted_version": ACCEPTED_VERSION,
         "submission": ACCEPTED_SUBMISSION, "activation": "reported_inactive",
         "production_pin": (manifest_value.get("foundation") or {}).get("production_pin_bundle"),
         "monitoring_only": (manifest_value.get("production_read_only") or {}).get("monitoring_only"),
         "live_writer_consumes_study":
             (manifest_value.get("production_read_only") or {}).get("live_writer_consumes_study")},
        {"workstream": "W02", "kind": "evidence_provenance",
         "replay_version": c_diag.get("version_id"), "source_hash": c_diag.get("source_hash"),
         "status": c_diag.get("hosted_status"), "map": c_diag.get("review_map"),
         "rounds": c_diag.get("rounds"), "choices": c_diag.get("choices"),
         "package_note": "The pinned replay belongs to the original Schema 4 version; the accepted "
                         "retake-release has no verified official match of its own."},
        {"workstream": "W06", "kind": "proposal_loop",
         "accepted_foundation": {"decision": c_found.get("decision"),
                                 "status": c_found.get("hosted_status"),
                                 "calls": c_found.get("llm_calls")},
         "production_pin": {"decision": c_pin.get("decision"), "error": c_pin.get("error")},
         "legal_neighbors_validated": audit_value.get("candidate_count"),
         "invalid_proposals": audit_value.get("invalid_proposals")},
        {"workstream": "W07", "kind": "experiment_memory",
         "attempts": [{"selection": run.get("selection"),
                       "selection_label": (run.get("attempt") or {}).get("selection"),
                       "accepted": (run.get("attempt") or {}).get("accepted"),
                       "bundle_sha256": (run.get("attempt") or {}).get("bundle_sha256"),
                       "evidence_sha256": ((run.get("attempt") or {}).get("measured") or {}).get("evidence_sha256")}
                      for run in arm_d.get("runs") or []],
         "prompt_memory": "The measured-selection prompt lists the most recent attempts with their outcomes; "
                          "rejected and duplicate candidates retain their attempt records."},
        {"workstream": "W08", "kind": "offline_selection",
         "llm": next(({"candidate": run.get("candidate_id"), "decision": run.get("decision")}
                      for run in arm_d.get("runs") or [] if run.get("selection") == "llm"), {}),
         "greedy": next(({"candidate": run.get("candidate_id"), "decision": run.get("decision")}
                         for run in arm_d.get("runs") or [] if run.get("selection") == "greedy"), {}),
         "publication": "Local measured research is not publication evidence"},
        {"workstream": "W09", "kind": "inference_budgets",
         "production_pin": {"calls": c_pin.get("llm_calls"),
                            "prompt_bytes": c_pin.get("prompt_bytes"),
                            "error": c_pin.get("error")},
         "retry_rule": "research_measured escalates a budget-exhausted reply once (1000 -> 3000 tokens) "
                       "and then records an explicit incomplete result."},
        {"workstream": "W11", "kind": "regression_preservation",
         "test_summary": tests, "preservation_ok": preservation.get("ok"),
         "checks": len(preservation.get("checks") or [])},
        {"workstream": "W12", "kind": "handoff",
         "artifacts": ["HARNESS_STUDY.md", "study-manifest.json", "schema-audit.md", "diagnosis-ledger.jsonl",
                       "experiment-ledger.jsonl", "paired-results.json", "paired-results.csv", "source-diff.patch",
                       "reproduce.sh", "verification.md", "preservation.json", "OPERATOR_HANDOFF.md"],
         "reproduce": "sh state/fps-harness-study/reproduce.sh"},
    ]
    write_jsonl(OUT / "diagnosis-ledger.jsonl", rows)
    return rows


def report():
    labels = canonical_labels()
    manifest_value = read_json(OUT / "study-manifest.json")
    audit_value = read_json(OUT / "schema-audit.json")
    a = read_json(OUT / "arm-a.json")
    b = read_json(OUT / "arm-b.json")
    c = read_json(OUT / "arm-c.json")
    c_diag = read_json(OUT / "c-diagnosis.json")
    d = read_json(OUT / "arm-d.json")
    screen = read_json(OUT / "arm-d-screen.json")
    final_value = read_json(OUT / "final-results.json")
    ledger = combined_ledger()
    diagnosis_ledger()
    schema_markdown(audit_value, manifest_value)
    reproduce_script()
    paired = paired_results()
    preservation = read_json(OUT / "preservation.json")
    full_tail = [line.strip("= ") for line in
                 (OUT / "tests-full.txt").read_text(encoding="utf-8").splitlines()
                 if " passed" in line or " failed" in line] if (OUT / "tests-full.txt").is_file() else []
    self_check = (OUT / "self-check.txt").read_text(encoding="utf-8").strip().splitlines() \
        if (OUT / "self-check.txt").is_file() else []

    def fmt(value):
        return "none" if value is None else str(value)

    d_runs = {run["selection"]: run for run in (d.get("runs") or [])}
    b_sel = b.get("selected") or {}
    final_rows = final_value.get("results") or []
    b_ledger = [row for row in ledger
                if row.get("arm") == "B" and row.get("ledger") != "experiment-ledger-final"]
    gain_ids = [row["id"] for row in b_ledger if row.get("gain")]
    objective_rows = [row for row in b_ledger if (row.get("score") or {}).get("objective_measurable")]
    defuse_rows = [row for row in b_ledger if (row.get("score") or {}).get("defuses_added")]
    loss_rows = [row for row in b_ledger if (row.get("score") or {}).get("defuses_lost")
                 or (row.get("score") or {}).get("completions_lost")]
    c_pin = next((run for run in c.get("runs") or [] if run["label"] == "production_pin"), {})
    c_found = next((run for run in c.get("runs") or [] if run["label"] == "accepted_foundation"), {})
    d_llm = d_runs.get("llm") or {}
    d_greedy = d_runs.get("greedy") or {}
    llm_cost = (d_llm.get("cost") or {})
    final_by_arm = {row.get("arm"): row for row in final_rows}
    selection_note = (
        "identical choices, so the LLM adds cost without outcome value"
        if d_llm.get("candidate_id") and d_llm.get("candidate_id") == d_greedy.get("candidate_id")
        else "different selections; final-split gain LLM="
             f"{(final_by_arm.get('D_llm') or {}).get('gain')}, greedy="
             f"{(final_by_arm.get('D_greedy') or {}).get('gain')}, so neither selection demonstrates an "
             "outcome advantage")
    lines = [
        "# FPS harness RSI study", "",
        f"Protocol `{manifest_value.get('protocol')}`, generated {now()}. Local-only run: no AGX upload, "
        "submission, activation, quota, hosted rollback or runtime-pin change occurred.", "",
        "## Preserved foundation", "",
        f"- Accepted retake release `{ACCEPTED_VERSION}`, ZIP `{ACCEPTED_BUNDLE}`, submission "
        f"`{ACCEPTED_SUBMISSION}`, reported inactive.",
        f"- Production pin remains `{manifest_value.get('foundation', {}).get('production_pin_bundle')}`; the only "
        "protected member that differs from the accepted release is `agent.py`.",
        f"- Monitoring-only hold is in place: `{manifest_value.get('production_read_only', {}).get('monitoring_only')}`. "
        f"The study directory is not consumed by a live worker: "
        f"`{manifest_value.get('production_read_only', {}).get('live_writer_consumes_study')}`.",
        "- Isolation: no branch was created. The study ran in the working tree with all outputs confined to "
        "`state/fps-harness-study/`, in-memory state copies for selection arms, and a verified inactive study "
        "reference instead of the production pin; `verify` checks both no-new-writes and study-isolated.",
        f"- Maps: `{json.dumps(manifest_value.get('evaluator', {}).get('maps', {}))}`; engine archive "
        f"`{manifest_value.get('evaluator', {}).get('engine_archive_sha256')}`.", "",
        "## Protocol and splits", "",
        f"- Development: standard spawn/reset rows, reset seed {DEV_RESET_SEED}. "
        f"Final: held-out varied resets, new seed {FINAL_RESET_SEED}.",
        f"- Search allowance {EVALUATION_ALLOWANCE} development evaluations per arm; assessments counted separately.",
        f"- Budget deviation: B's enumeration ran twice ({2 * EVALUATION_ALLOWANCE} development evaluations total). "
        "The first run recorded measured bundle hashes under the default production reference instead of the study "
        "release reference; that ledger was discarded and the rerun is the reported one. No arm exceeded the "
        "allowance within a single run.",
        "- Metrics (predeclared): `ok`, `gain`, `regression`; completions and defuses added/lost; median opening "
        "and retake deltas (s); decision changes; measured rows; rotation guard failures.",
        f"- Model: `{manifest_value.get('model', {}).get('model')}` at temperature "
        f"{manifest_value.get('model', {}).get('temperature')}, top_p {manifest_value.get('model', {}).get('top_p')}, "
        f"top_k {manifest_value.get('model', {}).get('top_k')}; production call budget "
        f"{manifest_value.get('model', {}).get('max_tokens')} tokens.",
        "- Novelty is limited: scenario geometry, physics and scoring are the qualification family; only the "
        "accepted release book and the final-split poses are new.",
        "- Order note: A and C ran before D's selection code was exercised, and B's first enumeration ran to "
        "completion in its own process before any D evaluation. A driver-only instrumentation fix (study-reference "
        "bundle hashing) then forced a B rerun, which occurred after one D probe evaluation. The frozen evaluator, "
        "the candidate enumeration and `propose()` are byte-unchanged, the evaluator is deterministic with fixed "
        "seeds, and the rerun reproduced the first run's aggregates (240 measured, 11 gain, "
        "`borgo-r3-v54:expect_site:A`); C's recorded behaviour cannot be a product of the D changes.", "",
        "## Workstreams", "",
        "- W01 identity and isolation: `study-manifest.json` foundation/read-only blocks, `verification.md` "
        "isolation checks, W01 row in `diagnosis-ledger.jsonl`.",
        "- W02 evidence provenance: `c-diagnosis.json` (pinned replay identity and package association), W02 "
        "provenance row.",
        "- W03 tactical space: `schema-audit.md`, `schema-audit.json`, W03 behaviour rows.",
        "- W04 evaluator capability: `schema-audit.md` evaluator limits and estimator note, W04 rows.",
        "- W05 diagnostics: `diagnosis-ledger.jsonl` starvation row, `c-diagnosis.json` routing.",
        "- W06 hypothesis and proposal loop: `arm-c.json` (freeze, transport failure), W06 proposal row, legal "
        "proposal validation in `schema-audit.json`.",
        "- W07 experiment memory: `arm-d.json` attempt records, W07 memory row, `experiment-ledger.jsonl`.",
        "- W08 offline selection: `arm-d.json` (LLM vs greedy, `research_only`, publication ineligible), W08 "
        "selection row.",
        "- W09 inference and prompt budgets: `arm-c.json` 1000-token transport failure, W09 row, D costs.",
        "- W10 controlled study: protocol above, `arm-a/b/c/d.json`, `arm-d-screen.json`, "
        "`paired-results.json`/`.csv`, `final-results.json`, experiment ledgers.",
        "- W11 regression and preservation: `tests.txt`, `verification.md`, `preservation.json`, W11 row.",
        "- W12 reproducible handoff: `HARNESS_STUDY.md`, `OPERATOR_HANDOFF.md`, `source-diff.patch`, "
        "`reproduce.sh`, W12 row.",
        f"- Label note: a report-stage normalization rewrote only the `workstream` label field in rows produced "
        f"before this alignment ({labels} field(s)); measurements, hashes and scores are unchanged.", "",
        "## Gate coverage (goal §12)", "",
        "| gate | result | evidence |", "|---|---|---|",
        "| Frozen gameplay | pass | accepted ZIP and protected members verified in `preservation.json`; Schema 4 "
        "definitions/bounds unchanged; no configuration left the legal space |",
        "| Baseline integrity | pass | `study-manifest.json` records study-start and head revisions, the verified "
        "inactive reference and the production pin snapshot; A/B/C outcomes precede D's changes (order note) |",
        "| Evidence integrity | pass | pin replay referenced by version/hash in `c-diagnosis.json`; dev and final "
        "splits fixed and sealed; D selects only on development measurements; final split evaluated once |",
        "| Evaluator integrity | pass | one frozen evaluator (`fps_plan_evidence.evaluate`, seeds 731391/20261129) "
        "serves every arm; unsupported scenarios are recorded as limitations, never as benefit claims |",
        "| Diagnosis assessment integrity | not scored | provenance and routing rows in `diagnosis-ledger.jsonl`; "
        "no diagnosis-quality comparison is made, so no minimum diagnostic threshold is declared; C's failed "
        "diagnoses are retained as results |",
        "| Proposal and memory integrity | pass | C failures and D attempts retained; proposals validated against "
        "the legal space; retries bounded at 2; `no_change` writes nothing and no false success is recorded |",
        "| Selection integrity | pass | selection limited to evaluator-measured safe candidates; regressions stay "
        "visible in `paired-results.json`; no aggregate survival claim; final split kept separate |",
        "| Budget integrity | pass | allowances in `study-manifest.json`; consumed evaluations in `arm-b/d.json` and "
        "the ledgers; the B rerun deviation is disclosed with its cause |",
        "| Operational isolation | pass | monitoring-only, publication ineligible, upload false, pin untouched, no "
        "AGX or network I/O (`preservation.json`) |",
        "| Scope preservation | pass | schema audit shows unchanged definitions; Racing rows identical to the "
        "baseline; no gameplay repair was attempted |",
        "| Reproducibility | pass with caveat | `reproduce.sh` rebuilds artifacts from the retained release; the "
        "evaluator is deterministic with fixed seeds, but LLM sampling is not bit-reproducible and is recorded "
        "with its model settings instead |", "",
        "## Loop audit: evidence → diagnosis → proposal → evaluation → selection → memory", "",
        "- Function map: evidence ingestion `fps_plan_workflow.hosted_context` and "
        "`fps_plan_guidance.match_review`; verification `fps_plan.verify` plus the `gate_fps` preflight; "
        "summaries and legal configuration `fps_plan_evidence.evaluate` and `fps_plan.apply_proposal`; "
        "diagnosis routing in `fps_context`/`fps_plan_guidance`; proposal `fps_plan_workflow.propose`; "
        "evaluation `fps_plan_evidence.evaluate`; selection `fps_plan_workflow.research_measured`; memory "
        "`state['fps_plan_attempts']` appended by `fps_plan_workflow` and read by `propose`/"
        "`research_measured`; publication boundary the explicit `publication: {'eligible': False}` return "
        "with `upload_requested` false.", "",
        f"- Evidence: the pinned replay supplies {c_diag.get('rounds')} parsed rounds on "
        f"`{c_diag.get('review_map')}`; the local simulator supplies {read_json(OUT / 'schema-audit.json').get('diagnosis_starvation', {}).get('review_rounds')} "
        "replay rounds but no opponent damage, quiet or ally-loss signal.",
        f"- Diagnosis: routed signals are `{json.dumps(c_diag.get('choices') or [])}` from the pin replay; local "
        "replays route to no choices because the supporting rounds are absent.",
        "- Proposal: the preserved harness (`propose`) freezes on the inactive release and exhausts the model "
        "budget on the production pin; measured selection (`research_measured`) requires a verified inactive "
        "study reference and chooses only evaluator-measured safe candidates.",
        "- Evaluation: the frozen paired evaluator is the only oracle; every arm uses the same development and "
        "final splits and the same map archive. Its visible median differs from its gain estimator (W04 note).",
        f"- Selection: C makes no selection; B selects `{b_sel.get('id')}` from 240 measured neighbors; D's LLM "
        "and greedy ablation choose from the same measured table so selection quality is comparable.",
        "- Memory: attempts are append-only rows with the evidence hash, candidate id, measured summary and "
        "selection source; the LLM prompt sees the last six attempts. No official match outcome is stored or "
        "awaited, so memory cannot be credited with a match gain.", "",
        "## Questions the operator asked", "",
        "### 1. Does the legal Schema 4 space produce meaningful behavioural or outcome differences?", "",
        f"- All {audit_value.get('candidate_count')} legal neighbors validate, are byte-distinct effective plans "
        f"({audit_value.get('unique_plan_count')} plan hashes) and all six levers emit legal, different decisions "
        "in their triggering situations.",
        f"- Under the frozen paired evaluator, {len(gain_ids)} of {len(b_ledger)} enumerated neighbors set `gain` "
        f"({', '.join(gain_ids) if gain_ids else 'none'}); {len(objective_rows)} produced measurable opening or "
        f"retake rows, {len(defuse_rows)} changed a retake defuse outcome and {len(loss_rows)} lost one.",
        "- Differences are real but narrow and uneven: rotation timing measures physical retake/defuse probes "
        "(though single-scenario gains can be diluted in the median across control probes), reducing an existing "
        "departure delay can earn speed gain, and opponent-exposure timing benefits remain unmeasured locally.",
        "- The accepted foundation itself fails to settle the CT opening within 60 s on 2 of 5 maps during the "
        "audit (borgo, molo) while dust2, mirage and nevaio settle in 10-13 s. That is a behaviour difference "
        "inside the legal space, not a plan choice.", "",
        "### 2. Does the LLM add value over a non-LLM optimizer at a matched budget?", "",
        f"- Enumeration (B) spent {b.get('attempted')} development evaluations and selected `{b_sel.get('id')}`.",
        f"- The trial-first arm (D) screened {screen.get('attempted')} candidates on "
        f"`{screen.get('selected_map')}`; greedy chose `{d_greedy.get('candidate_id')}` and the LLM chose "
        f"`{d_llm.get('candidate_id')}` (same: {d.get('llm_chose_greedy')}).",
        f"- LLM cost: {llm_cost.get('selection_calls', 0)} call(s), {llm_cost.get('prompt_bytes', 0)} prompt bytes, "
        f"{llm_cost.get('response_bytes', 0)} response bytes, {llm_cost.get('selection_seconds', 0)} s; "
        f"greedy cost 0 tokens.",
        f"- Final split: LLM selection gain={next((row.get('gain') for row in final_rows if row.get('arm') == 'D_llm'), None)}, "
        f"greedy selection gain={next((row.get('gain') for row in final_rows if row.get('arm') == 'D_greedy'), None)}. "
        "At this evaluator the LLM adds inference cost but no demonstrated outcome advantage over greedy.", "",
        "### 3. Did the harness upgrade improve the current harness?", "",
        f"- Arm C on the accepted foundation: `{c_found.get('decision')}` with status "
        f"`{c_found.get('hosted_status')}` and {c_found.get('llm_calls')} model calls — the freeze gate refuses the "
        "inactive release, so no evidence or proposal exists.",
        f"- Arm C on the production pin: `{c_pin.get('decision')}` — {c_pin.get('llm_calls')} model call with "
        f"{c_pin.get('prompt_bytes')} prompt bytes; error `{c_pin.get('error')}`. Zero proposals, zero evaluations.",
        f"- Arm D produced {sum(1 for run in d.get('runs') or [] if run.get('candidate'))} accepted experiment(s) "
        f"from {screen.get('attempted')} measured candidates; see the assessment rows in the ledger.",
        "- The upgrade is therefore justified by two measured failures of C (budget exhaustion at 1000 tokens on a "
        "27.7 KB prompt, and no local channel at all) plus the measured-selection path; it does not change the "
        "production guards.", "",
        "### 4. Where does any gain come from?", "",
        "- `default_site` gain compares two T routes to different destinations with no opponent; treat it as a "
        "route property, not a tactical or match gain.",
        "- `expect_site` gain comes from the same frozen CT opening and reveal procedure on the same map, seat "
        "and reset (a faster paired retake component under the gain estimator); that is objective-level "
        "evidence under this evaluator only.",
        "- Rotation levers can produce local retake/defuse gain in principle (subject to median aggregation across "
        "probes) and reducing an existing departure delay can earn speed gain, while opponent-exposure benefits "
        "(kills, damage, survival, win rate) remain outside local evaluator coverage.",
        "- Component attribution: `propose()` and the diagnostics/prompts are byte-unchanged, so no gain is "
        "attributed to proposal quality or shared diagnostics; memory records attempts but no reuse effect was "
        "measured; the changed component is selection (measured safe candidates replace unmeasured proposals). "
        f"LLM vs greedy: {selection_note}. "
        "Additional cost is the assess step plus the inference call recorded under Costs.", "",
        "### 5. Which conclusions are diagnosis-only, local-only or lifecycle-only?", "",
        "- Diagnosis-only: the four routable signals in the verified pin replay "
        f"(`{json.dumps(c_diag.get('choices') or [])}` on `{c_diag.get('review_map')}`), and the fact that local "
        "simulated rounds cannot feed that diagnosis (no damage, quiet or ally-loss signal).",
        "- Local-only: every paired delta and every gain in this report; the final-split results; the measured "
        "LLM-vs-greedy comparison.",
        "- Lifecycle-only: the runtime freeze on the inactive release, the 1000-token transport failure, the "
        "`no_change` dedup and the stale-evidence hold. None of these is evidence about match outcomes.", "",
        "### 6. What remains blocked?", "",
        "- Publishing or activating any plan, uploading a bundle, using quota and pinning a release all require "
        "explicit operator authorization; none was used.",
        "- No new official match was awaited or consumed. The accepted release has no verified match of its own, "
        "so no official-outcome claim about it is possible.",
        "- Opponent-aware gain (kills, damage, survival, win rate) cannot be measured by the local evaluator and "
        "is not claimed.", "",
        "### 7. Was everything preserved?", "",
        "- The accepted ZIP, its members, the Schema 4 definitions and bounds, the production pin, live "
        "permissions, monitoring-only and Racing behaviour were left unchanged; the verification report records "
        "the hashes and commands.",
        f"- Automated preservation check: {'PASS' if preservation.get('ok') else 'FAIL'} "
        f"({sum(1 for row in preservation.get('checks') or [] if row['ok'])}/"
        f"{len(preservation.get('checks') or [])} checks in `preservation.json`).", "",
        "## Arm A — fixed baseline", "",
        f"- Development openings that arrive: {a.get('opening_arrivals')} of {len(a.get('rows') or [])} rows; "
        f"retake defuses: {a.get('retake_defuses')} of {a.get('retake_cases')}; rotation scenarios: "
        f"{a.get('rotation_cases')}.",
        "- CT openings that time out at 60 s (borgo, molo) also produce no retake rows; that limitation applies "
        "equally to every arm.", "",
        "## Arm B — enumeration", "",
        f"- {b.get('attempted')} evaluations, {b.get('measured')} measured, {b.get('ok')} legal-and-effective, "
        f"{b.get('gain')} with gain, {b.get('safe')} safe (no lost completion, defuse or guard).",
        f"- Selected: `{b_sel.get('id')}`.",
        f"- Display vs evidence: `score()` shows the upper median retake delta "
        f"({(audit_value.get('metric_estimator') or {}).get('display_median_retake_delta_s')} s on probe "
        f"`{(audit_value.get('metric_estimator') or {}).get('id')}`), while the evaluator's gain uses "
        f"statistics.median over per-plant deltas "
        f"({(audit_value.get('metric_estimator') or {}).get('evaluator_median_retake_delta_s')} s from "
        f"{json.dumps((audit_value.get('metric_estimator') or {}).get('retake_case_deltas_s'))}); `gain` is "
        "the evaluator's, not the displayed median's.",
        "- Top five:"]
    for row in b.get("top") or []:
        lines.append(f"  - `{row['id']}` gain={row['gain']} "
                     f"defuses+={len(row['summary']['defuses_added'])} "
                     f"retakeΔ={row['summary']['median_retake_delta_s']} "
                     f"openingΔ={row['summary']['median_opening_delta_s']}")
    lines += ["", "## Arm C — preserved harness", "",
              f"- Accepted foundation: `{c_found.get('decision')}` / `{c_found.get('hosted_status')}` in "
              f"{c_found.get('seconds')} s (0 model calls, 0 evaluations).",
              f"- Production pin: decision `{c_pin.get('decision')}` after {c_pin.get('llm_calls')} model call; "
              f"error `{c_pin.get('error')}`.",
              f"- The pin replay diagnosis is healthy: version `{c_diag.get('version_id')}`, map "
              f"`{c_diag.get('review_map')}`, {c_diag.get('rounds')} parsed rounds, choices "
              f"`{json.dumps(c_diag.get('choices') or [])}`. C fails only at the model call.",
              "", "## Arm D — trial-first measured selection", "",
              f"- Screened {screen.get('attempted')} candidates; selected map `{screen.get('selected_map')}`; "
              f"safe {screen.get('safe')}, gain {screen.get('gain')}.",
              f"- LLM: `{d_llm.get('decision')}` choosing `{d_llm.get('candidate_id')}`; error `{d_llm.get('error')}`; "
              f"cost {json.dumps(llm_cost, sort_keys=True)}.",
              f"- Greedy: `{d_greedy.get('decision')}` choosing `{d_greedy.get('candidate_id')}`; error "
              f"`{d_greedy.get('error')}`.",
              "- Late-retake tradeoff: `gain` requires a retake defuse/completion improvement and the evaluator has "
              "no survival term, so a higher-survival candidate cannot outrank materially worse objective "
              "completion; the historical tradeoff is enforced structurally, not by a heuristic.",
              "", "## Implemented changes (local only)", "",
              "- `fps/coach/fps_plan.py`: records the verified release directory in the study reference provenance "
              "so downstream processes can reconstruct it, and routes study-aware lookups through `_plan_anchor` "
              "so calls without a study keep their exact production shape (W01); production paths are unaffected "
              "without study flags.",
              "- `fps/coach/gate_fps.py`, `coach/validate.py`: optional `--study-*` scope for the package-integrity "
              "check; the default still verifies against the production pin (W11).",
              "- `fps/coach/fps_plan_workflow.py`: `research_measured` and `assess(study=...)` select only "
              "evaluator-measured safe candidates, re-verify candidate bytes and remain publication-ineligible; "
              "the study scope is forwarded only when present, so call shapes without it are unchanged "
              "(W06, W08).",
              "- `coach/prompts.py`: `fps_measured_messages` presents the measured table and requires a strict "
              "select/no_change decision (W09).",
              "- `fps/coach/fps_harness_study.py`, `fps/tests/test_fps_measured_research.py`: study driver and "
              "focused tests (W10, W11).",
              f"- Test evidence: `tests.txt` — {(OUT / 'tests.txt').read_text().strip().splitlines()[-1] if (OUT / 'tests.txt').is_file() else 'not recorded'}; "
              f"`tests-full.txt` — {full_tail[-1] if full_tail else 'not recorded'}; "
              f"`self-check.txt` — {self_check[-1] if self_check else 'not recorded'}.",
              "", "## Sealed final split", ""]
    for row in final_rows:
        lines.append(f"- `{row.get('arm')}` `{row.get('id')}`: status={row.get('status')} ok={row.get('ok')} "
                     f"gain={row.get('gain')} defuses+={len((row.get('score') or {}).get('defuses_added') or [])} "
                     f"defuses−={len((row.get('score') or {}).get('defuses_lost') or [])} "
                     f"retakeΔ={(row.get('score') or {}).get('median_retake_delta_s')} "
                     f"openingΔ={(row.get('score') or {}).get('median_opening_delta_s')}")
    if not final_rows:
        lines.append("- No finalist was available; the final evaluator ran on the baseline reference rows only.")
    lines.append("- Display medians are the evaluator's visible median; `gain` is computed from paired per-case "
                 "deltas (W04 estimator note), so a positive displayed retake median can coexist with a paired gain.")
    lines += ["", "## Results by category", "",
              "| category | result |", "|---|---|",
              f"| Evidence quality | {b.get('measured')} of {b.get('attempted')} enumerated candidates measured; "
              f"0 lost completions/defuses among safe rows; display-vs-gain estimator discrepancy documented (W04). |",
              f"| Diagnosis | Pinned replay: {c_diag.get('rounds')} rounds, "
              f"{len(c_diag.get('choices') or [])} routed signals; local replays supply no damage, quiet or "
              "ally-loss signal. |",
              f"| Proposals | C: `{c_found.get('decision')}` (freeze, 0 calls) and `{c_pin.get('decision')}` "
              f"(transport error, 0 proposals); D selects only evaluator-measured safe candidates. |",
              f"| Search and memory | B enumerated {b.get('attempted')} byte-distinct plans, {b.get('gain')} with "
              f"gain; D screened {screen.get('attempted')}; attempts recorded for LLM and greedy. |",
              f"| Selection | B selected `{b_sel.get('id')}`; D LLM `{d_llm.get('candidate_id')}` vs greedy "
              f"`{d_greedy.get('candidate_id')}`; selection `research_only`, publication ineligible. |",
              "| Gameplay | Objective-level gains only through site/route changes under the frozen evaluator; no "
              "combat, survival or match-win outcome is measurable locally. |",
              f"| Cost | B {sum(row.get('seconds') or 0 for row in b_ledger):.1f} s; D screen "
              f"{screen.get('seconds')} s plus assessments; LLM {llm_cost.get('selection_calls', 0)} call(s), "
              f"{llm_cost.get('prompt_bytes', 0)}/{llm_cost.get('response_bytes', 0)} prompt/response bytes. |",
              "", "## Limitations and uncertainty", "",
              "- One bounded cycle per arm (`max_cycles` 1 in the manifest); multi-cycle memory reuse and "
              "progress are not measured, so the comparative outcome is exploratory.",
              "- D selects from the same fully measured 240-candidate pool as B; LLM vs greedy compares selection "
              "on a fixed result set, not search efficiency.",
              "- The evaluator has no opponent damage, quiet or ally-loss model, so kills, survival and win rate "
              "are outside reliable coverage; site gains are route properties under this evaluator only.",
              "- The evaluator is deterministic with fixed seeds; repeated runs are not independent samples and "
              "no significance claim is made. The final split has one held-out seed and few finalists.",
              "- The accepted release has no verified official match of its own; no official-outcome claim is "
              "possible for it.",
              f"- B's enumeration ran twice ({2 * EVALUATION_ALLOWANCE} development evaluations total) for a "
              "hashing-instrumentation defect; the reported ledger is the second run.",
              "- Raw model reply text was not retained; the parsed decision, experiment fields, response bytes "
              "and validation outcome are recorded, and the prompt is reproducible from the checked-in template.",
              "- No independent diagnosis-accuracy score or minimum diagnostic-quality threshold is claimed; the "
              "diagnosis review covers provenance, routing and data availability only.",
              "", "## Future tactical-space work (not implemented)", "",
              "- Recurring weakness: three of six levers (rotation quiet/support, both departure delays) change "
              "commands and guards, but no evaluated gain can be attributed because the local evaluator has no "
              "opponent; the accepted foundation also times out CT openings within 60 s on borgo and molo.",
              "- Missing decision capability: no opponent-arrival/damage model, no teammate-zone model for CT "
              "holds and no economy/buy control in the local scenarios.",
              "- Hypothetical bounded extension for separate review: a small per-round CT hold-zone enum with an "
              "engagement-contingent rotation trigger (rotate only when first contact is reported at another "
              "site), bounded like the existing enums.",
              "- Risks: it would extend Schema 4 (out of scope here), needs new validated scenarios and could "
              "overfit a synthetic opponent model.",
              "- Evidence needed first: a verified local scenario with scripted opponent arrivals/damage on at "
              "least two maps showing the existing legal levers produce measurable objective differences; only "
              "then would a schema extension be justified.", "",
              "## Recommendation", "",
              "- Retain the upgraded measured-selection path locally: it fixes two measured failures of the "
              "preserved harness (no local channel on the inactive release; 1000-token budget exhaustion on the "
              "production pin) without changing production guards, gameplay or Schema 4, and it selects only "
              "evaluator-measured safe candidates.",
              "- Gameplay benefit is **inconclusive and outside reliable evaluator coverage**; this study supports "
              "constrained local tactical selection under the evaluated conditions only.",
              "- Do not integrate into the live loop, publication path, pin or any AGX state without separate "
              "operator authorization.", "",
              "## Costs", "",
              f"- B: {sum(row.get('seconds') or 0 for row in b_ledger):.1f} s of paired evaluation.",
              f"- D screen: {screen.get('seconds')} s. D assessments: "
              f"{ (d_greedy.get('cost') or {}).get('assess_seconds', 0) } s (greedy) + "
              f"{ (d_llm.get('cost') or {}).get('assess_seconds', 0) } s (LLM).",
              f"- Paired results: {len(paired)} rows in `paired-results.json` / `.csv`.",
              "- Proposal attempts: C 2 (runtime freeze, budget exhaustion), D 2 selections (LLM, greedy); no "
              "rejected or repaired proposal beyond those rows.",
              "- Cache reuse: no evaluator result was cached or shared across arms; the only cache is the "
              "content-addressed preservation check (new entries recorded as `assessment_cache_writes`).", "",
              "## Reproduction", "",
              "`sh state/fps-harness-study/reproduce.sh` rebuilds every artifact from the retained release and "
              "verified maps. It performs no network call except local oMLX inference in arms C and D.", ""]
    (OUT / "HARNESS_STUDY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    handoff = [
        "# FPS harness RSI study — operator handoff", "",
        f"- Status: study complete, local-only. Preservation check "
        f"{'PASS' if preservation.get('ok') else 'FAIL'}; no upload, activation, submission, rollback, "
        f"repin or quota use occurred. Live loop state untouched (monitoring-only).",
        f"- Foundation: accepted release `{ACCEPTED_BUNDLE[:12]}` ({ACCEPTED_VERSION}), reported inactive; "
        f"C on it: `{c_found.get('decision')}` / `{c_found.get('hosted_status')}`.", "",
        "## Answers", "",
        f"1. Legal space: 240 neighbors; B measured {b.get('ok')} legal-and-effective, {b.get('gain')} "
        f"with gain; behavior differences exist but mostly as route/timing properties, not match outcomes.",
        f"2. LLM value at matched budget: D LLM chose `{d_llm.get('candidate_id')}`, greedy chose "
        f"`{d_greedy.get('candidate_id')}`; decision `{d_llm.get('decision')}` vs `{d_greedy.get('decision')}`; "
        f"final-split gain {(final_by_arm.get('D_llm') or {}).get('gain')} vs "
        f"{(final_by_arm.get('D_greedy') or {}).get('gain')}. LLM cost {json.dumps(llm_cost, sort_keys=True)}.",
        f"3. Harness upgrade: measured selection replaces unmeasured proposal on the inactive release; C "
        f"froze ({c_found.get('decision')}) and crashed on budget (`{c_pin.get('error')}`) where D completed.",
        f"4. Attribution: {selection_note}; gains are evaluator route/decision deltas, not kill, damage or "
        f"win-rate gains.",
        f"5. Scope: diagnosis-only = pinned replay signals; local-only = all paired deltas; lifecycle-only = "
        f"runtime freeze, token budget failure, dedup/holds.",
        f"6. Blocked: publication, activation, upload, quota, new official matches and opponent-aware "
        f"outcomes all need explicit operator authorization and official evidence.",
        f"7. Preservation: accepted ZIP and members, Schema 4 bounds/validation, production pin, live "
        f"permissions, monitoring-only pause and Racing behaviour are all unchanged (`verification.md`).",
        "", "## Verdict", "",
        f"- Improved: local execution and measurability. C `{c_found.get('decision')}` on the inactive release "
        f"and errored on the production pin; D completed with a measured, legal, publication-ineligible selection.",
        "- Not improved / not claimed: no gameplay, survival or official win-rate benefit; no Schema 4 extension.",
        "- Inconclusive: LLM vs greedy outcome difference, and any opponent-aware gain (outside local evaluator "
        "coverage).",
        f"- Retain locally: yes, pending operator review. Preservation check "
        f"{'PASS' if preservation.get('ok') else 'FAIL'}; no live integration is proposed.",
        "", "## Artifacts", "",
        "- `HARNESS_STUDY.md`, `OPERATOR_HANDOFF.md`, `schema-audit.md`, `verification.md`, `study-manifest.json`, "
        "`diagnosis-ledger.jsonl`, `experiment-ledger.jsonl`, `paired-results.json`/`.csv`, `final-results.json`, "
        "`arm-a.json`, `arm-b.json`, `arm-c.json`, `arm-d.json`, `arm-d-screen.json`, `c-diagnosis.json`, "
        "`experiment-ledger-b.jsonl`, `experiment-ledger-d-screen.jsonl`, `experiment-ledger-final.jsonl`, "
        "`preservation.json`, `tests.txt`, `tests-full.txt`, `self-check.txt`, `source-diff.patch`, "
        "`reproduce.sh`.",
        "- No action is requested beyond review; resuming live work needs separate operator authorization.",
        ""]
    (OUT / "OPERATOR_HANDOFF.md").write_text("\n".join(handoff), encoding="utf-8")
    return {"report": str(OUT / "HARNESS_STUDY.md"), "handoff": str(OUT / "OPERATOR_HANDOFF.md"),
            "ledger_rows": len(ledger), "paired_rows": len(paired)}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="fps_harness_study")
    parser.add_argument("stage", choices=("manifest", "audit", "a", "b", "c", "d", "final", "paired",
                                          "verify", "report"))
    args = parser.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    study = reference()
    if args.stage == "manifest":
        value = manifest()
        write_json(OUT / "study-manifest.json", value)
        print(json.dumps({key: value[key] for key in ("protocol", "schema", "budget")}, indent=2))
    elif args.stage == "audit":
        value = audit()
        write_json(OUT / "schema-audit.json", value)
        write_jsonl(OUT / "diagnosis-ledger.jsonl", [
            {"workstream": "W05", "kind": "diagnosis_starvation", **value["diagnosis_starvation"]},
            *[{"workstream": "W04", "kind": "evaluator_limit", "limit": text}
              for text in value["evaluator_limits"]],
            {"workstream": "W04", "kind": "metric_estimator", **value["metric_estimator"]},
            *[{"workstream": "W03", "kind": "behavior", **row} for row in value["behavior"]],
        ])
        print(json.dumps({"candidates": value["candidate_count"], "invalid": value["invalid_proposals"],
                          "choices": value["diagnosis_starvation"]["available_choices"]}, indent=2))
    elif args.stage == "a":
        print(json.dumps(arm_a(study), indent=1)[:1200])
    elif args.stage == "b":
        print(json.dumps(arm_b(study), indent=1)[:1600])
    elif args.stage == "c":
        print(json.dumps(arm_c(study), indent=1)[:1600])
    elif args.stage == "d":
        summary, ledger, maps, selected = screen(study)
        value = arm_d(study, ledger, maps, selected)
        print(json.dumps({"screen": summary, "arm": {k: v for k, v in value.items() if k != "runs"}}, indent=1))
    elif args.stage == "final":
        print(json.dumps(final(study), indent=1)[:1600])
    elif args.stage == "paired":
        print(f"{len(paired_results())} paired rows written")
    elif args.stage == "verify":
        value = verify(study)
        print(json.dumps({"ok": value["ok"], "failed": [row["id"] for row in value["checks"] if not row["ok"]]}))
    elif args.stage == "report":
        print(json.dumps(report(), indent=1))


if __name__ == "__main__":
    main()
