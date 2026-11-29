"""Shared FPS research pipeline: evidence -> diagnosis -> hypotheses -> candidates.

Local-only. Nothing here uploads, activates, publishes, changes the runtime pin,
or consumes upload quota. Measured selection is valid only against a verified
reference package; publication remains a separate controlled operation.

The pipeline binds every measurement to the exact reference and candidate ZIPs,
the effective book, the evaluator and fixture identities, the scenario split and
seed, coverage and the acceptance policy. A caller-supplied ``safe`` flag is
never trusted; it is recomputed from the bound outcome vector and must agree.
"""

from __future__ import annotations

import copy
import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from coach import fps_plan, fps_plan_evidence, fps_plan_metrics

POLICY = "fps-research-v1"
SELECTION_SPLIT = "standard"
RESERVED_SPLIT = "held_out"
RESET_SEED = fps_plan_evidence.RESET_SEED
FUSE_SECONDS = fps_plan_evidence.ROTATION_FUSE_SECONDS
DEFAULT_BUDGET = 24
OUTCOME_KEYS = (
    "added_completions", "lost_completions", "added_defuses_after_setup", "lost_defuses_after_setup",
    "median_completed_pair_time_delta_s", "median_completed_retake_delta_s",
    "coverage_states", "objective_measurable",
)
RECORD_REQUIRED = (
    "schema", "kind", "id", "map_id", "map_sha256", "lever", "fields", "value", "proposal",
    "candidate_book", "plan_sha256", "bundle_sha256", "reference", "evaluator", "status", "ok",
    "gain", "reason", "summary", "outcome", "safe", "eligible", "measured", "at", "measurement_sha256",
)


class MeasurementError(ValueError):
    """A measurement record is stale, incompatible, tampered or incomplete."""


def _now():
    return datetime.now(timezone.utc).isoformat()


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _canonical(value):
    return json.loads(json.dumps(value, sort_keys=True))


def _reference_record(reference):
    identity = reference.identity
    return {"bundle_sha256": identity["bundle_sha256"], "plan_sha256": identity.get("plan_sha256"),
            "schema": identity["schema"], "book": _canonical(reference.book)}


def _map_record(map_id, records):
    from coach import fps_engine_maps

    records = fps_engine_maps.maps() if records is None else list(records)
    for record in records:
        if record["map"]["id"] != map_id:
            continue
        if fps_engine_maps.fingerprint(record["map"]) != record["map_sha256"]:
            raise MeasurementError(f"Public map fingerprint changed: {map_id}")
        return record
    raise MeasurementError(f"Public map record is unavailable: {map_id}")


def candidate_id(map_id, fields, value):
    flat = value if isinstance(value, (list, tuple)) else [value]
    return f"{map_id}:{'+'.join(fields)}:{'+'.join(str(item) for item in flat)}"


def _value(profile, fields):
    values = [profile[field] for field in fields]
    return values[0] if len(values) == 1 else values


def generation_order(reference, map_id, *, levers=None, hypotheses=None, pairs=None):
    """Deterministic legal order, optionally prioritizing diagnosed levers.

    ``pairs`` narrows or widens the allowlisted site/departure combinations a
    hypothesis may own; the default keeps the enumeration-only behavior.
    """
    choices = fps_plan.plan_choices(fps_plan.TACTICAL_SCHEMA)
    profile = fps_plan.map_fields(reference.book, map_id)
    order = [lever for lever in choices if levers is None or lever in levers]
    priority = [row["lever"] for row in (hypotheses or []) if row.get("lever") in order]
    order = list(dict.fromkeys(priority + order))
    singles = []
    for lever in order:
        for value in choices[lever]:
            if value == profile[lever]:
                continue
            singles.append({"map_id": map_id, "lever": lever, "fields": (lever,),
                            "value": value, "proposal": {"map_id": map_id, lever: value},
                            "hypothesis": next((row for row in (hypotheses or []) if row.get("lever") == lever), None)})
    if pairs is None:
        planned = (("default_site", "t_departure_delay_ticks"),
                   ("expect_site", "ct_departure_delay_ticks")) if levers is None else ()
    else:
        planned = tuple(tuple(pair) for pair in pairs)
    combined = []
    for site, delay in planned:
        if site not in choices or delay not in choices or site not in order:
            continue
        for site_value in choices[site]:
            if site_value == profile[site]:
                continue
            for delay_value in choices[delay]:
                if delay_value == profile[delay]:
                    continue
                combined.append({"map_id": map_id, "lever": site, "fields": (site, delay),
                                 "value": [site_value, delay_value],
                                 "proposal": {"map_id": map_id, site: site_value, delay: delay_value},
                                 "hypothesis": next((row for row in (hypotheses or [])
                                                     if row.get("lever") == site), None)})
    return singles + combined


def generate(reference, map_id, *, levers=None, hypotheses=None, budget=DEFAULT_BUDGET, pairs=None):
    """Enumerate legal candidates deterministically, normalize, dedupe and budget.

    ``budget=None`` means full enumeration. Contextual filtering happens by
    passing ``levers`` and ``hypotheses``; the legal space is never widened.
    """
    if not fps_plan.is_map_schema(reference.identity["schema"]):
        raise ValueError("Measured FPS research requires the approved map schema")
    if map_id not in reference.book["map_profiles"]:
        raise ValueError("Measured FPS research requires an approved public map_id")
    rows = generation_order(reference, map_id, levers=levers, hypotheses=hypotheses, pairs=pairs)
    seen, candidates, skipped = set(), [], []
    for row in rows:
        if budget is not None and len(candidates) >= int(budget):
            skipped.append({"reason": "budget", "proposal": row["proposal"], "id": candidate_id(
                row["map_id"], row["fields"], row["value"])})
            continue
        try:
            book = fps_plan.apply_proposal(reference.book, row["proposal"], study=reference)
            effective_book = fps_plan.validate_book(copy.deepcopy(book), study=reference)
            effective = _digest(effective_book)
        except ValueError as exc:
            skipped.append({"reason": "illegal", "proposal": row["proposal"], "detail": str(exc)})
            continue
        if effective in seen:
            skipped.append({"reason": "duplicate", "proposal": row["proposal"]})
            continue
        seen.add(effective)
        candidates.append({
            "id": candidate_id(row["map_id"], row["fields"], row["value"]),
            "map_id": row["map_id"], "lever": row["lever"], "fields": list(row["fields"]),
            "value": row["value"], "proposal": row["proposal"], "candidate_book": book,
            "plan_sha256": effective, "hypothesis": row.get("hypothesis"),
        })
    attempted = len(rows) if budget is None else min(len(rows), int(budget))
    return {"map_id": map_id, "candidates": candidates, "skipped": skipped,
            "required": len(rows), "attempted": attempted, "budget": budget,
            "exhausted": len(skipped) and any(row["reason"] == "budget" for row in skipped)}


def _outcome(summary):
    return {key: summary.get(key) for key in (
        "added_completions", "lost_completions", "added_defuses_after_setup", "lost_defuses_after_setup",
        "median_completed_pair_time_delta_s", "median_completed_retake_delta_s",
        "decision_changes", "rotation_guard_failures", "rotation_outcomes", "rotation_coverage",
        "evidence_level", "coverage", "retake_coverage", "rotation_guard_coverage",
        "retake_margin_by_case_s", "material_retake_regressions", "retake_time_delta_by_case_s")}


def _safe(summary, result):
    coverage = summary.get("coverage") or {}
    guards = summary.get("rotation_guard_failures") or []
    level = summary.get("evidence_level")
    return bool(
        result.get("status") == "measured" and result.get("ok") is True
        and level == "L3" and summary.get("objective_measurable") is True
        and coverage.get("measured_pairs", 0) >= 1
        and coverage.get("required_pairs") == coverage.get("measured_pairs")
        and fps_plan_metrics.admissible(summary)
        and not coverage.get("not_run_pairs") and not coverage.get("unavailable_pairs")
        and not coverage.get("error_pairs")
        and not summary.get("lost_completions") and not summary.get("lost_defuses_after_setup")
        and not guards and not (result.get("errors") or [])
    )


def measure(reference, candidate, *, map_record, evaluate_fn=None, split=SELECTION_SPLIT,
            reset_seed=RESET_SEED, fuse_seconds=FUSE_SECONDS):
    """Measure one legal candidate on the declared development split."""
    if not fps_plan.is_map_schema(reference.identity["schema"]):
        raise ValueError("Measured FPS research requires the approved map schema")
    book = copy.deepcopy(candidate["candidate_book"])
    fps_plan.validate_book(copy.deepcopy(book), study=reference)
    from coach import fps_engine_maps

    if map_record.get("map_sha256") != fps_engine_maps.fingerprint(map_record["map"]):
        raise MeasurementError(f"Public map fingerprint changed: {candidate['map_id']}")
    archive = fps_plan.build(book, study=reference)
    identity = fps_plan.verify(archive, book=book, study=reference)
    evaluate_fn = evaluate_fn or fps_plan_evidence.evaluate
    result = evaluate_fn(reference.bundle, archive, lever=candidate["lever"],
                         fields=candidate["fields"], records=[map_record], study=reference,
                         splits=(split,), reset_seed=reset_seed, retake_fuse_seconds=fuse_seconds)
    evaluator = {**fps_plan_evidence.evaluator_identity(), "fixture_sha256": (result.get("identity") or {}).get("fixture_sha256"),
                 "engine_archive_sha256": (result.get("identity") or {}).get("engine_archive_sha256"),
                 "maps": (result.get("identity") or {}).get("maps"),
                 "split": split, "reset_seed": reset_seed, "retake_fuse_seconds": fuse_seconds,
                 "policy": POLICY}
    summary = _canonical(result.get("summary") or {})
    outcome = _canonical(_outcome(summary))
    safe = _safe(summary, result)
    record = {
        "schema": 1, "kind": "fps-measurement", "id": candidate["id"], "map_id": candidate["map_id"],
        "map_sha256": map_record["map_sha256"],
        "lever": candidate["lever"], "fields": list(candidate["fields"]), "value": candidate["value"],
        "proposal": candidate["proposal"], "candidate_book": book,
        "plan_sha256": identity["plan_sha256"], "bundle_sha256": identity["bundle_sha256"],
        "reference": _reference_record(reference), "evaluator": evaluator,
        "status": result.get("status"), "ok": bool(result.get("ok")), "gain": bool(result.get("gain")),
        "reason": result.get("reason"), "summary": summary, "outcome": outcome,
        "errors": _canonical(result.get("errors") or []),
        "safe": safe, "eligible": bool(safe and result.get("gain")),
        "measured": result.get("status") == "measured", "at": _now(),
    }
    record["measurement_sha256"] = _digest(record)
    return record


def verify_record(record, reference):
    """Rebuild and verify exact bytes, identities, coverage and acceptance policy."""
    if not isinstance(record, dict):
        raise MeasurementError("Measurement record must be an object")
    missing = [key for key in RECORD_REQUIRED if key not in record]
    if missing:
        raise MeasurementError("Measurement record lacks provenance: " + ", ".join(missing))
    if record.get("schema") != 1 or record.get("kind") != "fps-measurement":
        raise MeasurementError("Unsupported measurement record schema")
    if _digest({key: value for key, value in record.items() if key != "measurement_sha256"}) != record["measurement_sha256"]:
        raise MeasurementError("Measurement record digest changed")
    if _canonical(record["reference"]) != _reference_record(reference):
        raise MeasurementError("Measurement was taken against a different reference")
    if not fps_plan.is_map_schema(reference.identity["schema"]):
        raise MeasurementError("Measured FPS research requires the approved map schema")
    if record["map_id"] not in reference.book["map_profiles"]:
        raise MeasurementError("Measurement map is not in the reference book")
    if not isinstance(record.get("map_sha256"), str) or len(record["map_sha256"]) != 64:
        raise MeasurementError("Measurement lacks a bound public map fingerprint")
    try:
        book = copy.deepcopy(record["candidate_book"])
        fps_plan.validate_book(copy.deepcopy(book), study=reference)
        rebuilt = fps_plan.build(book, study=reference)
        identity = fps_plan.verify(rebuilt, book=book, study=reference)
        applied = fps_plan.apply_proposal(reference.book, record["proposal"], study=reference)
    except (ValueError, KeyError, TypeError) as exc:
        raise MeasurementError("Measurement candidate is no longer legal: " + str(exc)) from exc
    if _canonical(applied) != _canonical(book):
        raise MeasurementError("Measurement candidate book differs from its proposal")
    if identity["bundle_sha256"] != record["bundle_sha256"] or identity["plan_sha256"] != record["plan_sha256"]:
        raise MeasurementError("Candidate bytes changed since measurement")
    map_id, fields = fps_plan.changed_map_fields(reference.book, book)
    if map_id != record["map_id"] or tuple(fields) != tuple(record["fields"]) or record["lever"] not in fields:
        raise MeasurementError("Measured lever or fields differ from the candidate change")
    if record["value"] != _value(fps_plan.map_fields(book, map_id), record["fields"]):
        raise MeasurementError("Measured value differs from the effective candidate configuration")
    current_evaluator = fps_plan_evidence.evaluator_identity()
    if _canonical(record["evaluator"]).get("sha256") != current_evaluator.get("sha256"):
        raise MeasurementError("Measurement evaluator identity changed")
    if record["evaluator"].get("policy") != POLICY:
        raise MeasurementError("Measurement acceptance policy changed")
    if record["evaluator"].get("split") != SELECTION_SPLIT or record["evaluator"].get("reset_seed") != RESET_SEED:
        raise MeasurementError("Measurement split or seed is not the declared selection scope")
    if record["evaluator"].get("retake_fuse_seconds") != FUSE_SECONDS:
        raise MeasurementError("Measurement fuse differs from the declared evaluator contract")
    summary = record["summary"]
    outcome = _canonical(_outcome(summary))
    if outcome != _canonical(record["outcome"]):
        raise MeasurementError("Measurement summary and outcome vector disagree")
    safe = _safe(summary, record)
    if record["safe"] is not safe:
        raise MeasurementError("Caller-supplied safe flag disagrees with the bound outcome")
    if record["eligible"] is not bool(safe and record.get("gain")):
        raise MeasurementError("Eligibility disagrees with the bound outcome")
    coverage = summary.get("coverage") or {}
    if coverage.get("measured_pairs") != coverage.get("required_pairs"):
        raise MeasurementError("Measurement coverage is incomplete")
    return {"record": record, "book": book, "archive": rebuilt, "identity": identity,
            "map_id": map_id, "archive_sha256": identity["bundle_sha256"]}


def verify_pool(records, reference, *, map_id=None):
    """Verify a batch; reject stale, incompatible or metadata-only records."""
    verified, rejected = [], []
    for record in records:
        try:
            item = verify_record(record, reference)
            if map_id is not None and item["map_id"] != map_id:
                raise MeasurementError("Measurement is for a different map")
            verified.append(item)
        except MeasurementError as exc:
            rejected.append({"id": (record or {}).get("id") if isinstance(record, dict) else None,
                             "reason": str(exc)})
    verified.sort(key=lambda item: fps_plan_metrics.rank_key(
        {"ok": item["record"]["ok"], "gain": item["record"]["gain"], "summary": item["record"]["summary"]}),
        reverse=True)
    eligible = [item for item in verified if item["record"]["eligible"]]
    return {"verified": verified, "eligible": eligible, "rejected": rejected}


def reassess(item, reference, *, map_record=None, evaluate_fn=None, split=SELECTION_SPLIT):
    """Re-run the declared development measurement and compare the outcome vector."""
    record = item["record"]
    map_record = map_record or _map_record(record["map_id"], None)
    evaluate_fn = evaluate_fn or fps_plan_evidence.evaluate
    result = evaluate_fn(reference.bundle, item["archive"], lever=record["lever"], fields=record["fields"],
                         records=[map_record], study=reference, splits=(split,),
                         reset_seed=RESET_SEED, retake_fuse_seconds=FUSE_SECONDS)
    summary = _canonical(result.get("summary") or {})
    fresh = {"status": result.get("status"), "ok": bool(result.get("ok")), "gain": bool(result.get("gain")),
             "outcome": _canonical(_outcome(summary)), "summary": summary,
             "fixture_sha256": (result.get("identity") or {}).get("fixture_sha256")}
    stale = []
    if fresh["fixture_sha256"] != record["evaluator"].get("fixture_sha256"):
        stale.append("fixture identity changed")
    if fresh["status"] != record["status"] or fresh["ok"] != record["ok"] or fresh["gain"] != record["gain"]:
        stale.append("paired result changed")
    if fresh["outcome"] != _canonical(record["outcome"]):
        stale.append("outcome vector changed")
    if stale:
        raise MeasurementError("Selected measurement is stale: " + ", ".join(stale))
    return {**result, "measurement": fresh, "item": item}


def diagnosis(map_id, *, evidence=None, levers=None):
    """Deterministic hypothesis set: prioritizes diagnosed levers, never widens legality."""
    evidence = evidence or {}
    reasons = {row.get("lever"): row.get("reason") for row in evidence.get("hypotheses") or []}
    ordered = list(evidence.get("levers") or levers or fps_plan.plan_choices(fps_plan.TACTICAL_SCHEMA))
    return [{"id": f"{map_id}:{lever}", "map_id": map_id, "lever": lever,
             "reason": reasons.get(lever) or "Declared legal control on the approved map.",
             "priority": index + 1} for index, lever in enumerate(dict.fromkeys(ordered))]


def selection_table(records):
    """Prompt/audit table for either selection mode; identical population and fields."""
    return [{"id": item["record"]["id"], "lever": item["record"]["lever"], "fields": item["record"]["fields"],
             "value": item["record"]["value"], "gain": item["record"]["eligible"],
             "summary": {key: (item["record"]["summary"].get(key) or []) if isinstance(
                 item["record"]["summary"].get(key), list) else item["record"]["summary"].get(key)
                 for key in ("added_defuses_after_setup", "lost_defuses_after_setup",
                             "added_completions", "lost_completions",
                             "median_completed_retake_delta_s", "median_completed_pair_time_delta_s")},
             "rank": index} for index, item in enumerate(records)]


def select(pool, reference, *, mode="deterministic", chooser=None, table=None):
    """Choose one verified eligible candidate; recheck identity before returning."""
    eligible = pool.get("eligible") or []
    if not eligible:
        return {"status": "no_change", "reason": "No verified eligible measurement exists.",
                "rejected": pool.get("rejected") or []}
    table = selection_table(eligible) if table is None else table
    if mode == "deterministic":
        chosen_id = eligible[0]["record"]["id"]
    elif mode == "llm":
        if chooser is None:
            raise ValueError("LLM selection requires a chooser callback")
        chosen_id = chooser({"map_id": eligible[0]["record"]["map_id"], "candidates": table,
                             "rejected": pool.get("rejected") or []})
        if chosen_id is None:
            return {"status": "no_change", "reason": "Selection declined every verified eligible measurement.",
                    "rejected": pool.get("rejected") or [], "table": table}
        if chosen_id not in {row["id"] for row in table}:
            raise ValueError("LLM selected a candidate outside the verified eligible pool")
    else:
        raise ValueError("selection must be 'deterministic' or 'llm'")
    chosen = next(item for item in eligible if item["record"]["id"] == chosen_id)
    try:
        fresh = reassess(chosen, reference)
    except MeasurementError as exc:
        return {"status": "stale", "reason": str(exc), "rejected": pool.get("rejected") or [],
                "stale_id": chosen_id}
    return {"status": "selected", "id": chosen_id, "item": chosen, "fresh": fresh,
            "table": table, "rejected": pool.get("rejected") or []}


def run(reference, map_id, *, evidence=None, hypotheses=None, levers=None, budget=DEFAULT_BUDGET,
        mode="deterministic", chooser=None, evaluate_fn=None, map_record=None):
    """The full local pipeline through an explicit research disposition."""
    started = time.monotonic()
    hypotheses = hypotheses or diagnosis(map_id, evidence=evidence, levers=levers)
    generation = generate(reference, map_id, levers=levers, hypotheses=hypotheses, budget=budget)
    if not generation["candidates"]:
        return {"status": "no_change", "reason": "No legal distinct candidate remains.",
                "hypotheses": hypotheses, "generation": generation,
                "publication": {"eligible": False, "reason": "Local measured research is not publication evidence."}}
    map_record = map_record or _map_record(map_id, None)
    records, rejected = [], list(generation["skipped"])
    for candidate in generation["candidates"]:
        try:
            records.append(measure(reference, candidate, map_record=map_record, evaluate_fn=evaluate_fn))
        except (MeasurementError, ValueError) as exc:
            rejected.append({"id": candidate["id"], "reason": str(exc)})
    pool = verify_pool(records, reference, map_id=map_id)
    rejected.extend(pool["rejected"])
    choice = select(pool, reference, mode=mode, chooser=chooser)
    disposition = choice["status"]
    if disposition == "no_change" and generation.get("exhausted"):
        disposition = "budget_exhausted"
    return {"status": disposition, "map_id": map_id, "hypotheses": hypotheses,
            "generation": {"required": generation["required"], "attempted": generation["attempted"],
                           "budget": generation["budget"], "exhausted": generation["exhausted"]},
            "measurements": records, "verified": len(pool["verified"]), "eligible": len(pool["eligible"]),
            "rejected": rejected, "selection": choice,
            "seconds": round(time.monotonic() - started, 3),
            "publication": {"eligible": False, "reason": "Local measured research is not publication evidence."}}


def append_memory(path, row):
    """Append one experiment-memory row; identity stays attached to the outcome."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")
    return path


def memory_row(result, *, reference, disposition=None, source=None):
    """Compact immutable memory row for one pipeline run."""
    choice = (result.get("selection") or {})
    item = choice.get("item") or {}
    record = item.get("record") or {}
    return {"schema": 1, "policy": POLICY, "at": _now(), "source": source or "local-rsi",
            "status": disposition or result.get("status"), "map_id": result.get("map_id"),
            "reference_sha256": reference.identity.get("bundle_sha256"),
            "evaluator_sha256": fps_plan_evidence.evaluator_identity()["sha256"],
            "candidate_id": record.get("id"), "lever": record.get("lever"), "fields": record.get("fields"),
            "value": record.get("value"), "bundle_sha256": record.get("bundle_sha256"),
            "measurement_sha256": record.get("measurement_sha256"),
            "outcome": record.get("outcome"), "safe": record.get("safe"), "eligible": record.get("eligible"),
            "fresh": (choice.get("fresh") or {}).get("measurement"),
            "rejected": (result.get("rejected") or [])[:8],
            "hypotheses": result.get("hypotheses"), "generation": result.get("generation"),
            "publication": result.get("publication")}
