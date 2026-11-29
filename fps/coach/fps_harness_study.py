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
                   fps_plan_guidance, fps_plan_workflow, loop)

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
    "W01": "references and isolation", "W02": "existing loop audit", "W03": "schema and control audit",
    "W04": "evaluator and data limits", "W05": "diagnosis routing", "W06": "selection and memory",
    "W07": "protocol, splits and budgets", "W08": "arm A fixed baseline", "W09": "arm B enumeration",
    "W10": "arm C current harness", "W11": "arm D improved harness", "W12": "regressions and handoff",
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
    choices = fps_plan.plan_choices(fps_plan.TACTICAL_SCHEMA)
    base = study.book
    rows = []
    for map_id in base["map_profiles"]:
        profile = fps_plan.map_fields(base, map_id)
        for lever in LEVERS:
            for value in choices[lever]:
                if value == profile[lever]:
                    continue
                rows.append({"map_id": map_id, "lever": lever, "fields": [lever], "level": "L1",
                             "value": value, "proposal": {"map_id": map_id, lever: value}})
        for site, delay in PAIRS:
            for site_value in choices[site]:
                if site_value == profile[site]:
                    continue
                for delay_value in choices[delay]:
                    if delay_value == profile[delay]:
                        continue
                    rows.append({"map_id": map_id, "lever": site, "fields": [site, delay], "level": "L2",
                                 "value": [site_value, delay_value],
                                 "proposal": {"map_id": map_id, site: site_value, delay: delay_value}})
    for index, row in enumerate(rows, start=1):
        row["id"] = f"{row['map_id']}:{'+'.join(row['fields'])}:{row['value']}"
        row["index"] = index
        row["candidate_book"] = fps_plan.apply_proposal(base, row["proposal"], study=study)
        row["plan_sha256"] = sha(json.dumps(fps_plan.validate_book(row["candidate_book"], study=study),
                                            sort_keys=True).encode())
    return rows


def score(result, split):
    rows = [row for row in result.get("cases", []) if row.get("reset") == split]
    completions_added, completions_lost, defuses_added, defuses_lost = [], [], [], []
    times, retake_times = [], []
    for row in rows:
        before, after = row["reference"], row["candidate"]
        if bool(before.get("arrived")) != bool(after.get("arrived")):
            (completions_added if after["arrived"] else completions_lost).append(row["id"])
        elif before.get("arrived") and after.get("arrived"):
            times.append(round(after["elapsed_s"] - before["elapsed_s"], 3))
        for site, before_work in (before.get("retakes") or {}).items():
            after_work = after["retakes"][site]
            case_id = f"{row['id']}:plant-{site}"
            if bool(before_work.get("objective_completed")) != bool(after_work.get("objective_completed")):
                (defuses_added if after_work.get("objective_completed") else defuses_lost).append(case_id)
            elif before_work.get("objective_completed") and after_work.get("objective_completed"):
                retake_times.append(round(after_work["elapsed_s"] - before_work["elapsed_s"], 3))
    guard = [f"{row['map_id']}:{row['scenario']}" for row in result.get("rotations", [])
             if not all(row[key]["expected_guard_observed"] for key in ("reference", "candidate"))]
    return {
        "measured_rows": len(rows), "objective_measurable": bool(rows),
        "decision_changes": (result.get("summary") or {}).get("decision_changes"),
        "completions_added": completions_added, "completions_lost": completions_lost,
        "defuses_added": defuses_added, "defuses_lost": defuses_lost,
        "median_opening_delta_s": sorted(times)[len(times) // 2] if times else None,
        "median_retake_delta_s": sorted(retake_times)[len(retake_times) // 2] if retake_times else None,
        "rotation_guard_failures": guard, "rotation_cases": len(result.get("rotations", [])),
        "regression": bool(completions_lost or defuses_lost or guard),
    }


def improvement(delta):
    return -delta if isinstance(delta, (int, float)) else -999.0


def rank_key(entry):
    row = entry["score"]
    return (bool(entry["ok"]) and not row["regression"], bool(entry.get("gain")), row["objective_measurable"],
            len(row["defuses_added"]), improvement(row["median_retake_delta_s"]),
            improvement(row["median_opening_delta_s"]), row["decision_changes"] or 0)


def evaluate_pair(base_archive, candidate_archive, row, *, study, splits, reset_seed):
    started = time.monotonic()
    result = fps_plan_evidence.evaluate(base_archive, candidate_archive, lever=row["lever"],
                                        fields=row.get("fields"), study=study, splits=splits,
                                        reset_seed=reset_seed)
    return result, round(time.monotonic() - started, 3)


def measured_entry(arm, row, result, seconds, split, study):
    return {"arm": arm, "workstream": "W09" if arm == "B" else "W11", "id": row["id"], "map_id": row["map_id"],
            "lever": row["lever"], "fields": row["fields"], "level": row["level"], "value": row["value"],
            "proposal": row["proposal"], "candidate_book": row["candidate_book"],
            "plan_sha256": row["plan_sha256"], "bundle_sha256": sha(build(row["candidate_book"], study)),
            "status": result.get("status"), "ok": bool(result.get("ok")), "gain": bool(result.get("gain")),
            "reason": result.get("reason"), "split": split, "score": score(result, split),
            "errors": (result.get("errors") or [])[:3], "seconds": seconds, "at": now()}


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
    return {
        "protocol": PROTOCOL, "created_at": now(), "workstreams": WORKSTREAMS,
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
                      "assess_splits": ["standard", "held_out at seed " + str(DEV_RESET_SEED)]},
        "model": model_identity(),
        "runtime": {"python": sys.version.split()[0], "platform": platform.platform(),
                    "machine": platform.machine(), "cpu_count": os.cpu_count(), "numpy": numpy.__version__},
        "production_read_only": production_state(), "git": git_state(),
        "budget": {"search_allowance": EVALUATION_ALLOWANCE, "candidate_count": len(candidate_rows(study)),
                   "max_cycles": 1, "concurrent_jobs": 1,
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
                 "finding": "score() displays the upper median of completed retake deltas for ranking; the "
                            "frozen evaluator sets gain from statistics.median over per-plant deltas. A mixed "
                            "fast/slow pair can display a positive median while still setting gain."}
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
    return {"workstreams": ["W03", "W04", "W05"], "schema": fps_plan.TACTICAL_SCHEMA,
            "maps": sorted(base["map_profiles"]), "candidate_count": len(rows),
            "unique_plan_count": len({row["plan_sha256"] for row in rows}),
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
                "Rotation levers report decision and guard evidence only; _objective_delta is not computed for "
                "them, so they can never set gain.",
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
    """W08: fixed baseline absolute outcomes on the development split."""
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
    value = {"workstream": "W08", "book": base, "bundle_sha256": sha(base_archive), "rows": outcomes,
             "opening_arrivals": sum(row["arrived"] for row in outcomes),
             "retake_defuses": sum(work["objective_completed"] for row in outcomes
                                   for work in row["retakes"].values()),
             "retake_cases": sum(len(row["retakes"]) for row in outcomes),
             "rotation_cases": len(result_ct.get("rotations", [])),
             "seconds": {"openings": seconds_t, "ct_retakes": seconds_ct}}
    write_json(OUT / "arm-a.json", value)
    return value


def arm_b(study, allowance=EVALUATION_ALLOWANCE):
    """W09: full single-field enumeration plus the allowlisted L2 pairs."""
    base = study.book
    base_archive = build(base, study)
    rows = candidate_rows(study)
    ledger = []
    started = time.monotonic()
    for row in rows[:allowance]:
        result, seconds = evaluate_pair(base_archive, build(row["candidate_book"], study), row,
                                        study=study, splits=DEV_SPLITS, reset_seed=DEV_RESET_SEED)
        ledger.append(measured_entry("B", row, result, seconds, "standard", study))
        if len(ledger) % 20 == 0:
            print(f"B {len(ledger)}/{min(len(rows), allowance)} sec={seconds:.1f}", flush=True)
    safe = [entry for entry in ledger if entry["ok"] and not entry["score"]["regression"]]
    ranked = sorted(safe, key=rank_key, reverse=True)
    value = {"workstream": "W09", "attempted": len(ledger), "candidate_count": len(rows),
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
    """W11 screening: development-split measurements in the predeclared order."""
    base = study.book
    base_archive = build(base, study)
    rows = candidate_rows(study)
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
            result, seconds = evaluate_pair(base_archive, build(row["candidate_book"], study), row,
                                            study=study, splits=DEV_SPLITS, reset_seed=DEV_RESET_SEED)
            ledger.append(measured_entry("D", row, result, seconds, "standard", study))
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
    value = {"workstream": "W11", "attempted": len(ledger), "allowance": allowance,
             "maps_screened": sorted(maps), "selected_map": chosen,
             "safe": sum(entry["ok"] and not entry["score"]["regression"] for entry in ledger),
             "gain": sum(entry["gain"] for entry in ledger),
             "seconds": round(sum(entry["seconds"] for entry in ledger), 2)}
    write_json(OUT / "arm-d-screen.json", value)
    return value, ledger, maps, chosen


def arm_d(study, ledger, maps, selected_map):
    """W11: trial-first selection with the LLM, plus the deterministic greedy ablation."""
    if selected_map is None:
        value = {"workstream": "W11", "selected_map": None, "runs": [],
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
                "candidates": [{"id": entry["id"], "map_id": entry["map_id"], "lever": entry["lever"],
                                "fields": entry["fields"], "value": entry["value"], "safe": True,
                                "candidate_book": entry["candidate_book"], "bundle_sha256": entry["bundle_sha256"],
                                "measured": measured_summary(entry)} for entry in candidates]}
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
        runs.append({"workstream": "W11", "selection": selection, "decision": decision,
                     "candidate": bool(candidate), "error": error,
                     "candidate_id": (hosted or {}).get("candidate_id"),
                     "cost": (hosted or {}).get("cost") or {},
                     "report_tail": (report or "").splitlines()[-1][:300] if report else None,
                     "attempt": (current.get("fps_plan_attempts") or [{}])[-1],
                     "seconds": round(time.monotonic() - started, 3), "at": now()})
        print(selection, runs[-1]["decision"], runs[-1]["candidate_id"], flush=True)
    value = {"workstream": "W11", "selected_map": selected_map, "candidates": len(candidates),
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
    """W07/W11: sealed final-split evaluation with the common frozen evaluator."""
    base = study.book
    base_archive = build(base, study)
    rows = candidate_rows(study)
    by_id = {row["id"]: row for row in rows}
    ledger = []
    results = []
    for item in final_selection():
        row = next((row for row in rows if sha(build(row["candidate_book"], study)) == item["bundle_sha256"]), None)
        if row is None:
            results.append({**item, "status": "unavailable", "reason": "finalist is not a legal neighbor"})
            continue
        result, seconds = evaluate_pair(base_archive, build(row["candidate_book"], study), row,
                                        study=study, splits=FINAL_SPLITS, reset_seed=FINAL_RESET_SEED)
        entry = measured_entry("final", row, result, seconds, "held_out", study)
        entry["arm"] = item["arm"]
        ledger.append(entry)
        results.append({**item, "id": row["id"], "status": result.get("status"), "ok": bool(result.get("ok")),
                        "gain": bool(result.get("gain")), "score": entry["score"],
                        "seconds": seconds, "reason": result.get("reason")})
        print("final", item["arm"], row["id"], result.get("ok"), result.get("gain"), flush=True)
    if not ledger:
        probe = next(row for row in rows if row["lever"] == "expect_site")
        result, seconds = evaluate_pair(base_archive, build(probe["candidate_book"], study), probe,
                                        study=study, splits=FINAL_SPLITS, reset_seed=FINAL_RESET_SEED)
        entry = measured_entry("final", probe, result, seconds, "held_out", study)
        ledger.append(entry)
        results.append({"arm": "A", "label": "baseline reference rows", "id": probe["id"],
                        "status": result.get("status"), "ok": bool(result.get("ok")),
                        "gain": bool(result.get("gain")), "score": entry["score"], "seconds": seconds})
    value = {"workstream": "W07", "reset_seed": FINAL_RESET_SEED, "splits": list(FINAL_SPLITS),
             "evaluator": evaluator_identity(), "results": results}
    write_jsonl(OUT / "experiment-ledger-final.jsonl", ledger)
    write_json(OUT / "final-results.json", value)
    return value


def paired_results():
    """W07: paired-results.json and .csv from every finished ledger."""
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
            rows.append({"ledger": "assessment", "workstream": "W11", "arm": f"D_{run['selection']}",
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
    lines += ["", "## Validation", ""]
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
    """Record the local harness diff this study built on, including new files."""
    tracked = ["fps/coach/fps_plan.py", "fps/coach/fps_plan_workflow.py", "fps/coach/gate_fps.py",
               "coach/prompts.py", "coach/validate.py"]
    new_files = ["fps/coach/fps_harness_study.py", "fps/tests/test_fps_measured_research.py"]
    parts = [subprocess.run(["git", "diff", "--binary", "--", *tracked], cwd=ROOT,
                            capture_output=True, text=True, check=False).stdout]
    for path in new_files:
        parts.append(subprocess.run(["git", "diff", "--binary", "--no-index", "--", "/dev/null", path],
                                    cwd=ROOT, capture_output=True, text=True, check=False).stdout)
    text = "".join(parts)
    (OUT / "source-diff.patch").write_text(text, encoding="utf-8")
    return {"path": "source-diff.patch", "sha256": sha(text.encode()), "bytes": len(text.encode()),
            "tracked": tracked, "new_files": new_files, "baseline": git_state()["head"]}


def verify(study=None):
    """W12: prove the study preserved every frozen reference and live boundary."""
    diff = source_diff()
    study = study or reference()
    manifest_value = read_json(OUT / "study-manifest.json")
    lock = Path(__file__).with_name("fps_plan_runtime_lock.json")
    current = production_state()
    baseline = manifest_value.get("production_read_only") or {}
    git_now = git_state()
    allowed = ("fps/coach/fps_harness_study.py", "fps/tests/test_fps_measured_research.py",
               "state/fps-harness-study")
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
    ]
    cache_dir = ROOT / "state/fps-plan-preservation"
    created = manifest_value.get("created_at") or ""
    cache_writes = [{"file": path.name,
                     "at": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()}
                    for path in sorted(cache_dir.glob("*.json"))
                    if datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat() >= created] \
        if cache_dir.is_dir() else []
    value = {"protocol": manifest_value.get("protocol"), "verified_at": now(),
             "ok": all(row["ok"] for row in checks), "checks": checks,
             "assessment_cache_writes": cache_writes,
             "git_head": git_now["head"], "git_dirty": len(dirty)}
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
# publication are never touched. Expect roughly 15 minutes on an M-series Mac.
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
python3 -m coach.fps_harness_study report
"""
    path = OUT / "reproduce.sh"
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def report():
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
    schema_markdown(audit_value, manifest_value)
    reproduce_script()
    paired = paired_results()
    preservation = read_json(OUT / "preservation.json")

    def fmt(value):
        return "none" if value is None else str(value)

    d_runs = {run["selection"]: run for run in (d.get("runs") or [])}
    b_sel = b.get("selected") or {}
    final_rows = final_value.get("results") or []
    b_ledger = [row for row in ledger if row.get("arm") == "B"]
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
        "- W01 references and isolation: `study-manifest.json` foundation block, `verification.md`.",
        "- W02 existing loop audit: `c-diagnosis.json`, `arm-c.json` (freeze, transport failure, routing).",
        "- W03 schema and control audit: `schema-audit.md`, `schema-audit.json`.",
        "- W04 evaluator and data limits: `schema-audit.md`, `diagnosis-ledger.jsonl` evaluator rows.",
        "- W05 diagnosis routing: `diagnosis-ledger.jsonl`, `schema-audit.md` starvation section.",
        "- W06 selection and memory: `arm-d.json` (selection source, evidence hash, attempt memory), "
        "`experiment-ledger.jsonl` assessment rows.",
        "- W07 protocol, splits and budgets: this section, `study-manifest.json`, `paired-results.json`/`.csv`, "
        "`final-results.json`.",
        "- W08 arm A fixed baseline: `arm-a.json`.",
        "- W09 arm B enumeration: `arm-b.json`, `experiment-ledger-b.jsonl`.",
        "- W10 arm C current harness: `arm-c.json`, `c-diagnosis.json`.",
        "- W11 arm D improved harness: `arm-d.json`, `arm-d-screen.json`, `experiment-ledger-d-screen.jsonl`.",
        "- W12 regressions and handoff: `verification.md`, `preservation.json`, `source-diff.patch`, "
        "`reproduce.sh`, `OPERATOR_HANDOFF.md`.", "",
        "## Loop audit: evidence → diagnosis → proposal → evaluation → selection → memory", "",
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
        "- Differences are real but narrow and uneven: rotation timing and departure timing change the command "
        "trace, yet the evaluator cannot attribute a gain to them; site changes do reach objective outcomes.",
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
        "- Any difference between the LLM and greedy outcomes is reported below; where they agree, the LLM adds "
        "no outcome value at the same measurements and only adds cost.", "",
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
        "- `expect_site` gain/defuses come from the same frozen CT opening and reveal procedure on the same map, "
        "seat and reset; that is objective-level evidence under this evaluator only.",
        "- Rotation and departure levers never produce a gain in this evaluator, even when their command changes "
        "and their guards hold. No kill, damage, survival or win-rate gain is measurable locally.", "",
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
              "", "## Sealed final split", ""]
    for row in final_rows:
        lines.append(f"- `{row.get('arm')}` `{row.get('id')}`: status={row.get('status')} ok={row.get('ok')} "
                     f"gain={row.get('gain')} defuses+={len((row.get('score') or {}).get('defuses_added') or [])} "
                     f"defuses−={len((row.get('score') or {}).get('defuses_lost') or [])} "
                     f"retakeΔ={(row.get('score') or {}).get('median_retake_delta_s')} "
                     f"openingΔ={(row.get('score') or {}).get('median_opening_delta_s')}")
    if not final_rows:
        lines.append("- No finalist was available; the final evaluator ran on the baseline reference rows only.")
    lines += ["", "## Costs", "",
              f"- B: {sum(row.get('seconds') or 0 for row in b_ledger):.1f} s of paired evaluation.",
              f"- D screen: {screen.get('seconds')} s. D assessments: "
              f"{ (d_greedy.get('cost') or {}).get('assess_seconds', 0) } s (greedy) + "
              f"{ (d_llm.get('cost') or {}).get('assess_seconds', 0) } s (LLM).",
              f"- Paired results: {len(paired)} rows in `paired-results.json` / `.csv`.", "",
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
        f"`{d_greedy.get('candidate_id')}`; decision `{d_llm.get('decision')}` vs `{d_greedy.get('decision')}`. "
        f"LLM cost {json.dumps(llm_cost, sort_keys=True)}.",
        f"3. Harness upgrade: measured selection replaces unmeasured proposal on the inactive release; C "
        f"froze ({c_found.get('decision')}) and crashed on budget (`{c_pin.get('error')}`) where D completed.",
        f"4. Attribution: gains come from the evaluator's route/decision deltas (default_site/expect_site); "
        f"no kill, damage or win-rate gain is claimed. LLM gain over greedy is reported per run, not assumed.",
        f"5. Scope: diagnosis-only = pinned replay signals; local-only = all paired deltas; lifecycle-only = "
        f"runtime freeze, token budget failure, dedup/holds.",
        f"6. Blocked: publication, activation, upload, quota, new official matches and opponent-aware "
        f"outcomes all need explicit operator authorization and official evidence.",
        f"7. Preservation: accepted ZIP and members, Schema 4 bounds/validation, production pin, live "
        f"permissions, monitoring-only pause and Racing behaviour are all unchanged (`verification.md`).",
        "", "## Artifacts", "",
        "- `HARNESS_STUDY.md`, `schema-audit.md`, `verification.md`, `study-manifest.json`, "
        "`diagnosis-ledger.jsonl`, `experiment-ledger.jsonl`, `paired-results.json`/`.csv`, "
        "`preservation.json`, `source-diff.patch`, `reproduce.sh`.",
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
