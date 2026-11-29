"""Canonical paired-evaluation metrics shared by every FPS scoring consumer.

The evaluator (`fps_plan_evidence`), the study driver, reporting and any future
selection policy must import these definitions instead of re-deriving medians
or gain rules locally. Raw case rows stay authoritative; summaries are derived.
"""

from __future__ import annotations

import statistics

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
    status = arm.get("status")
    if arm.get("error") or status == "error":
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


def summarize_pairs(rows):
    """Derive the canonical objective summary from raw paired opening rows.

    `gain` is not computed here; callers combine the objective vectors with
    `gain()` so that one flag never hides coverage or a lost completion.
    """
    added, lost, wins, losses = [], [], [], []
    defuses_added, defuses_lost = [], []
    times, retakes = [], {}
    states = {}
    counts = {"required_pairs": len(rows), "measured_pairs": 0, "not_run_pairs": 0,
              "unavailable_pairs": 0, "error_pairs": 0, "both_success_pairs": 0,
              "both_failure_pairs": 0, "one_success_pairs": 0}
    for row in rows:
        before, after = row["reference"], row["candidate"]
        state = pair_state(row)
        states[row["id"]] = state
        if state == "not_run":
            counts["not_run_pairs"] += 1
        elif state == "unavailable":
            counts["unavailable_pairs"] += 1
        elif state == "infrastructure_error":
            counts["error_pairs"] += 1
        else:
            counts["measured_pairs"] += 1
            before_arrived, after_arrived = bool(before.get("arrived")), bool(after.get("arrived"))
            if before_arrived and after_arrived:
                counts["both_success_pairs"] += 1
            elif before_arrived != after_arrived:
                counts["one_success_pairs"] += 1
            else:
                counts["both_failure_pairs"] += 1
            if before_arrived != after_arrived:
                (added if after_arrived else lost).append(row["id"])
                (wins if after_arrived else losses).append(row["id"])
            elif before_arrived:
                delta = round(after["elapsed_s"] - before["elapsed_s"], 3)
                times.append(delta)
                if abs(delta) >= 1.0:
                    (wins if delta < 0 else losses).append(row["id"])
        for site, before_work in (before.get("retakes") or {}).items():
            after_work = (after.get("retakes") or {}).get(site) or {}
            if before_work.get("status") == "not_run" or after_work.get("status") == "not_run":
                continue
            case_id = f"{row['id']}:plant-{site}"
            before_done = bool(before_work.get("objective_completed"))
            after_done = bool(after_work.get("objective_completed"))
            if before_done != after_done:
                (defuses_added if after_done else defuses_lost).append(case_id)
            elif before_done and after_done:
                retakes[case_id] = round(after_work["elapsed_s"] - before_work["elapsed_s"], 3)
    return {
        "improved_pairs": wins, "worse_pairs": losses,
        "added_completions": added, "lost_completions": lost,
        "added_defuses_after_setup": defuses_added, "lost_defuses_after_setup": defuses_lost,
        "median_completed_pair_time_delta_s": median(times),
        "retake_time_delta_by_case_s": retakes,
        "median_completed_retake_delta_s": median(retakes.values()),
        "coverage": counts, "coverage_states": states,
        "objective_measurable": counts["measured_pairs"] > 0,
    }


def gain(summary):
    """The pre-existing objective gain rule, expressed once."""
    opening_median = summary.get("median_completed_pair_time_delta_s")
    retake_median = summary.get("median_completed_retake_delta_s")
    opening_gain = bool(summary.get("added_completions") or (
        opening_median is not None and opening_median <= -1
        and len(summary.get("improved_pairs") or []) > len(summary.get("worse_pairs") or [])))
    retake_gain = retake_median is not None and retake_median <= -1
    return not (summary.get("lost_completions") or summary.get("lost_defuses_after_setup")) and bool(
        summary.get("added_defuses_after_setup") or retake_gain
        or (opening_gain and (retake_median is None or retake_median <= 0)))


def admissible(summary, *, min_measured_pairs=1):
    """Whether a measured population may support an experimental selection.

    Requires a complete paired population: a not-run, unavailable or errored
    scenario is a blocked measurement, not evidence of a safe candidate.
    """
    counts = summary.get("coverage") or {}
    return bool(
        counts.get("measured_pairs", 0) >= min_measured_pairs
        and not counts.get("not_run_pairs")
        and not counts.get("unavailable_pairs")
        and not counts.get("error_pairs")
        and not summary.get("lost_completions")
        and not summary.get("lost_defuses_after_setup"))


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
