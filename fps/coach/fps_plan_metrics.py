"""Canonical paired-evaluation metrics shared by every FPS scoring consumer.

The evaluator (`fps_plan_evidence`), the study driver, reporting and any future
selection policy must import these definitions instead of re-deriving medians
or gain rules locally. Raw case rows stay authoritative; summaries are derived.
"""

from __future__ import annotations

import math
import statistics

# Conservative LOCAL research guardrails, not AGX rules or win-rate estimates.
MAX_RETAKE_SLOWDOWN_S = 5.0
MIN_FUSE_MARGIN_S = 1.0

COVERAGE_STATES = (
    "measured_success", "measured_failure", "not_run", "unavailable",
    "infrastructure_error", "decision_only", "inconclusive",
)

_SUMMARY_KEYS = (
    "improved_pairs", "worse_pairs", "added_completions", "lost_completions",
    "added_defuses_after_setup", "lost_defuses_after_setup",
    "median_completed_pair_time_delta_s", "retake_time_delta_by_case_s",
    "median_completed_retake_delta_s",
)


def median(values):
    """Standard statistics median (two-element populations use the midpoint)."""
    items = [float(value) for value in values]
    return round(statistics.median(items), 3) if items else None


def _arm_state(arm):
    if not isinstance(arm, dict) or not arm:
        return "not_run"
    status = arm.get("status")
    if arm.get("error") or arm.get("errors") or status in ("error", "infrastructure_error"):
        return "infrastructure_error"
    if status == "unavailable":
        return "unavailable"
    if status == "not_run":
        return "not_run"
    return "measured"


def pair_state(row):
    """One measured/coverage state for an opening pair."""
    states = [_arm_state(row[key]) for key in ("reference", "candidate")]
    for state in ("infrastructure_error", "unavailable", "not_run"):
        if state in states:
            return state
    return "measured"


def _counts(required):
    return {"required_pairs": required, "measured_pairs": 0, "not_run_pairs": 0,
            "unavailable_pairs": 0, "error_pairs": 0, "both_success_pairs": 0,
            "both_failure_pairs": 0, "one_success_pairs": 0}


def _count_pair(counts, state, before, after):
    if state != "measured":
        counts[{"not_run": "not_run_pairs", "unavailable": "unavailable_pairs",
                "infrastructure_error": "error_pairs"}[state]] += 1
        return
    counts["measured_pairs"] += 1
    counts["both_success_pairs" if before and after else
           "one_success_pairs" if before != after else "both_failure_pairs"] += 1


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _retake_pair(case_id, before, after, counts, states, added, lost, times, margins, risks):
    state = pair_state({"reference": before, "candidate": after})
    if state == "measured" and any(type(arm.get("objective_completed")) is not bool
                                   for arm in (before, after)):
        state = "unavailable"
    states[case_id] = state
    before_done = before.get("objective_completed") is True
    after_done = after.get("objective_completed") is True
    _count_pair(counts, state, before_done, after_done)
    if state != "measured":
        return
    if before_done != after_done:
        (added if after_done else lost).append(case_id)
    elif before_done and after_done:
        a, b = before.get("elapsed_s"), after.get("elapsed_s")
        delta = round(b - a, 3) if _number(a) and _number(b) else None
        if delta is not None:
            times[case_id] = delta
        a_margin, b_margin = before.get("fuse_margin_s"), after.get("fuse_margin_s")
        if _number(a_margin) and _number(b_margin):
            margins[case_id] = {"reference": a_margin, "candidate": b_margin,
                                "delta": round(b_margin - a_margin, 3)}
        if ((delta is not None and delta > MAX_RETAKE_SLOWDOWN_S)
                or (_number(a_margin) and _number(b_margin) and
                    b_margin < MIN_FUSE_MARGIN_S and b_margin < a_margin)):
            risks.append(case_id)


def summarize_pairs(rows):
    """Opening and required nested retake coverage are distinct denominators."""
    added, lost, wins, losses = [], [], [], []
    defuses_added, defuses_lost = [], []
    times, retakes, margins, risks = [], {}, {}, []
    states, retake_states = {}, {}
    counts, retake_counts = _counts(len(rows)), _counts(0)
    for row in rows:
        before, after = row["reference"], row["candidate"]
        state = pair_state(row)
        if state == "measured" and any(type(arm.get("arrived")) is not bool for arm in (before, after)):
            state = "unavailable"
        states[row["id"]] = state
        a, b = bool(before.get("arrived")), bool(after.get("arrived"))
        _count_pair(counts, state, a, b)
        if state == "measured":
            if a != b:
                (added if b else lost).append(row["id"])
                (wins if b else losses).append(row["id"])
            elif a and _number(before.get("elapsed_s")) and _number(after.get("elapsed_s")):
                delta = round(after["elapsed_s"] - before["elapsed_s"], 3)
                times.append(delta)
                if abs(delta) >= 1.0:
                    (wins if delta < 0 else losses).append(row["id"])
        before_retakes, after_retakes = before.get("retakes") or {}, after.get("retakes") or {}
        sites = set(before_retakes) | set(after_retakes)
        if row.get("role") == "defender":
            sites.update(("A", "B"))
        for site in sorted(sites):
            case_id = f"{row['id']}:plant-{site}"
            retake_counts["required_pairs"] += 1
            _retake_pair(case_id, before_retakes.get(site) or {}, after_retakes.get(site) or {},
                         retake_counts, retake_states, defuses_added, defuses_lost, retakes, margins, risks)
    return {
        "improved_pairs": wins, "worse_pairs": losses,
        "added_completions": added, "lost_completions": lost,
        "added_defuses_after_setup": defuses_added, "lost_defuses_after_setup": defuses_lost,
        "median_completed_pair_time_delta_s": median(times),
        "retake_time_delta_by_case_s": retakes,
        "median_completed_retake_delta_s": median(retakes.values()),
        "retake_margin_by_case_s": margins, "material_retake_regressions": risks,
        "coverage": counts, "coverage_states": states,
        "retake_coverage": retake_counts, "retake_coverage_states": retake_states,
        "objective_measurable": counts["measured_pairs"] > 0,
    }


def merge_rotation_objectives(summary, rotations, *, rotation_only=False):
    """Separate required objective pairs from decision-only guard probes."""
    counts, guards = _counts(0), {"required_pairs": len(rotations), "measured_pairs": 0}
    states, times, margins, risks = {}, {}, {}, []
    added, lost, completed, failed, retained, objective_cases, decision_only = [], [], [], [], [], [], []
    for row in rotations:
        case_id = f"{row['map_id']}:{row['scenario']}"
        a, b = row["reference"], row["candidate"]
        if all(type(arm.get("expected_guard_observed")) is bool and not arm.get("errors")
               and not arm.get("error") for arm in (a, b)):
            guards["measured_pairs"] += 1
        before, after = a.get("objective"), b.get("objective")
        expected = (row.get("fixture") or {}).get("reveal_tick") is not None or before is not None or after is not None
        if not expected:
            decision_only.append(case_id)
            continue
        objective_cases.append(case_id)
        counts["required_pairs"] += 1
        def outcome(value, arm):
            if value is None:
                return {"status": "not_run"}
            return {**value, "elapsed_s": value.get("elapsed_after_reveal_s"),
                    "errors": arm.get("errors") or value.get("errors")}
        _retake_pair(case_id, outcome(before, a), outcome(after, b), counts, states,
                     added, lost, times, margins, risks)
        if states[case_id] == "measured":
            if after.get("objective_completed"):
                completed.append(case_id)
            elif after.get("status") == "retained":
                retained.append(case_id)
            else:
                failed.append(case_id)
    summary["rotation_guard_coverage"] = guards
    if rotations:
        summary["rotation_coverage"] = {**counts, "decision_only_pairs": len(decision_only)}
        summary["rotation_coverage_states"] = states
        summary["rotation_outcomes"] = {
            "objective_cases": objective_cases, "decision_only_cases": decision_only,
            "completed": completed, "failed": failed, "retained": retained,
            "added_defuses": added, "lost_defuses": lost,
            "fuse_margin_delta_s": {key: value["delta"] for key, value in margins.items()},
            "median_fuse_margin_delta_s": median(value["delta"] for value in margins.values()),
        }
    summary["added_defuses_after_setup"] += added
    summary["lost_defuses_after_setup"] += lost
    summary["retake_time_delta_by_case_s"].update(times)
    summary["median_completed_retake_delta_s"] = median(summary["retake_time_delta_by_case_s"].values())
    summary["retake_margin_by_case_s"].update(margins)
    summary["material_retake_regressions"] += risks
    if rotation_only:
        summary["coverage"] = counts
        summary["coverage_states"] = states
    summary["objective_measurable"] = bool(summary["coverage"]["measured_pairs"] or counts["measured_pairs"])
    return summary


def gain(summary):
    """A positive local outcome only after coverage and adverse-case checks."""
    if not admissible(summary):
        return False
    opening_median = summary.get("median_completed_pair_time_delta_s")
    retake_median = summary.get("median_completed_retake_delta_s")
    opening_gain = bool(summary.get("added_completions") or (
        opening_median is not None and opening_median <= -1
        and len(summary.get("improved_pairs") or []) > len(summary.get("worse_pairs") or [])))
    retake_gain = retake_median is not None and retake_median <= -1
    return not (summary.get("lost_completions") or summary.get("lost_defuses_after_setup")) and bool(
        summary.get("added_defuses_after_setup") or retake_gain
        or (opening_gain and (retake_median is None or retake_median <= 0)))


def _complete(counts, *, minimum=0):
    measured = counts.get("measured_pairs", 0)
    required = counts.get("required_pairs", measured)
    return (measured >= minimum and required == measured
            and not any(counts.get(key, 0) for key in ("not_run_pairs", "unavailable_pairs", "error_pairs")))


def admissible(summary, *, min_measured_pairs=1):
    """Adequate objective coverage and no hidden material adverse case."""
    counts = summary.get("coverage") or {}
    if not _complete(counts, minimum=min_measured_pairs):
        return False
    if counts.get("both_failure_pairs", 0) >= counts["measured_pairs"]:
        return False
    for key in ("retake_coverage", "rotation_coverage", "rotation_guard_coverage"):
        population = summary.get(key) or {}
        if not _complete(population):
            return False
        if (key != "rotation_guard_coverage" and population.get("required_pairs", 0) > 0
                and population.get("both_failure_pairs", 0) >= population["measured_pairs"]):
            return False
    return not (summary.get("lost_completions") or summary.get("lost_defuses_after_setup")
                or summary.get("rotation_guard_failures") or summary.get("material_retake_regressions"))


def rank_key(entry):
    """Canonical ordering: admissibility before any favorable aggregate."""
    summary = entry.get("summary") or entry.get("score") or {}
    counts = summary.get("coverage") or {}

    def improvement(delta):
        return -delta if isinstance(delta, (int, float)) else -999.0

    return (
        bool(entry.get("ok")) and admissible(summary),
        counts.get("measured_pairs", summary.get("measured_rows", 0)),
        len(summary.get("added_defuses_after_setup") or []),
        improvement(summary.get("median_completed_retake_delta_s",
                                summary.get("median_retake_delta_s"))),
        improvement(summary.get("median_completed_pair_time_delta_s",
                                summary.get("median_opening_delta_s"))),
        bool(entry.get("gain")),
    )
