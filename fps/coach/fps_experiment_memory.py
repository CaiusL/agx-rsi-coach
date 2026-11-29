"""Experiment memory and bounded multi-cycle RSI over the shared measured pipeline.

Local only. Rows are append-only JSONL so a restart, a duplicate worker or an
interrupted evaluation never rewrites earlier evidence. Each row binds the
foundation, the incumbent and candidate effective configurations, schema rules,
map/scenario context, hypothesis, evaluator and fixture, seed conditions, result
and coverage, status, cost and the dependency conditions under which the result
may be revisited.

Negative evidence is classified instead of collapsed into "failed": an invalid
proposal, a duplicate, an ineffective configuration, a measured regression, an
evaluator limitation, an infrastructure failure, a timeout, insufficient
evidence, superseded evidence, a successful local experiment and an officially
evaluated result are separate states with separate revisit rules. A simulator
failure never permanently marks a tactic as poor; a measured outcome is not
re-run against unchanged evidence.
"""

from __future__ import annotations

import copy
import fcntl
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from coach import fps_plan, fps_plan_evidence, fps_research

SCHEMA = 2
KIND = "fps-experiment"
CYCLE_KIND = "fps-cycle"
POLICY = fps_research.POLICY

CATEGORIES = (
    "invalid_proposal", "duplicate", "ineffective_configuration", "measured_regression",
    "evaluator_limitation", "infrastructure_failure", "timeout", "insufficient_evidence",
    "superseded_evidence", "successful_local_experiment", "officially_evaluated_result",
)
RETAINED = ("successful_local_experiment", "officially_evaluated_result")
NEGATIVE_MEASURED = ("ineffective_configuration", "measured_regression")
TRANSIENT = ("infrastructure_failure", "timeout")
MAX_UNCHANGED_ATTEMPTS = {"infrastructure_failure": 2, "timeout": 2}

REVISIT_ON = {
    "invalid_proposal": ["rules"],
    "duplicate": [],
    "ineffective_configuration": ["foundation", "evaluator", "rules", "context", "fixture"],
    "measured_regression": ["foundation", "evaluator", "rules", "context", "fixture"],
    "evaluator_limitation": ["evaluator", "fixture", "context"],
    "infrastructure_failure": ["evaluator", "fixture"],
    "timeout": ["evaluator", "fixture"],
    "insufficient_evidence": ["fixture", "evaluator"],
    "superseded_evidence": [],
    "successful_local_experiment": [],
    "officially_evaluated_result": [],
}

HYPOTHESES = {
    "default_site": {
        "statement": "Running the T default toward the site the CT setup under-covers shortens opening arrivals.",
        "predicted_effect": "Median completed opening time improves by at least 1 s, or a defuse is added, with no loss.",
        "falsifier": "No measurable opening or retake delta, any lost completion/defuse, or a rotation guard failure.",
        "pairs": [("default_site", "t_departure_delay_ticks")],
    },
    "expect_site": {
        "statement": "Holding the CT setup against the site actually contacted improves retakes without losing openings.",
        "predicted_effect": "A defuse is added or the retake median improves by at least 1 s, with no loss.",
        "falsifier": "No measurable retake or defuse delta, any loss, or a rotation guard failure.",
        "pairs": [("expect_site", "ct_departure_delay_ticks")],
    },
    "ct_rotate_quiet_seconds": {
        "statement": "The quiet rotation threshold matches the observed contact cadence and avoids wasted rotations.",
        "predicted_effect": "Rotation guards remain observed with no loss and a measured decision change.",
        "falsifier": "A rotation guard failure, unmeasurable coverage, or no measured decision change.",
        "pairs": [],
    },
    "ct_rotate_support_seconds": {
        "statement": "The support rotation window matches the observed rejoin timing.",
        "predicted_effect": "Rotation guards remain observed with no loss and a measured decision change.",
        "falsifier": "A rotation guard failure, unmeasurable coverage, or no measured decision change.",
        "pairs": [],
    },
    "t_departure_delay_ticks": {
        "statement": "Staggered T departures reduce opening collisions and shorten arrivals.",
        "predicted_effect": "Median completed opening time improves by at least 1 s with no loss.",
        "falsifier": "No measurable opening improvement, or any lost completion.",
        "pairs": [],
    },
    "ct_departure_delay_ticks": {
        "statement": "Staggered CT departures reduce early isolation losses before setup settles.",
        "predicted_effect": "Median completed opening time improves with no lost retake.",
        "falsifier": "No measurable improvement, any lost retake, or a rotation guard failure.",
        "pairs": [],
    },
}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _canon(value):
    return json.loads(json.dumps(value, sort_keys=True))


def _intent(value, default=False):
    return value is True if value is not None else default


# --------------------------------------------------------------------------
# identities


def dependencies(reference, *, evaluator=None, split=fps_research.SELECTION_SPLIT,
                 reset_seed=fps_research.RESET_SEED, fuse_seconds=fps_research.FUSE_SECONDS,
                 map_sha256=None):
    """The full dependency vector; any material change reopens revisit candidates."""
    identity = reference.identity
    provenance = identity.get("reference") or {}
    evaluator = evaluator or fps_plan_evidence.evaluator_identity()
    row = {
        "foundation": {"bundle_sha256": identity["bundle_sha256"], "plan_sha256": identity.get("plan_sha256"),
                       "schema": identity["schema"],
                       "version_id": provenance.get("agx_version_id") or provenance.get("version_id"),
                       "submission_id": provenance.get("submission_id"),
                       "activation_state": provenance.get("activation_state")},
        "rules": {"tactical_schema": fps_plan.TACTICAL_SCHEMA, "map_schema": fps_plan.MAP_SCHEMA,
                  "levers": sorted(fps_plan.plan_choices(fps_plan.TACTICAL_SCHEMA)),
                  "policy": POLICY, "record_schema": SCHEMA},
        "evaluator": {key: evaluator.get(key) for key in (
            "schema", "reset_seed", "sha256", "fixture_sha256", "engine_archive_sha256", "maps", "policy")},
        "context": {"map_sha256": map_sha256, "split": split, "reset_seed": reset_seed,
                    "retake_fuse_seconds": fuse_seconds, "opponents": "frozen_local_simulator"},
    }
    return {**row, "digest": _sha(row)}


def _deps_from_record(reference, record):
    evaluator = record.get("evaluator") or {}
    return dependencies(reference, evaluator=evaluator, split=evaluator.get("split"),
                        reset_seed=evaluator.get("reset_seed"),
                        fuse_seconds=evaluator.get("retake_fuse_seconds"),
                        map_sha256=(record.get("evaluator") or {}).get("map_sha256"))


def configuration(reference, proposal, *, study=None):
    """Canonical candidate configuration with foundation-independent change identity."""
    book = fps_plan.apply_proposal(reference.book, proposal, study=study or reference)
    effective = fps_plan.validate_book(copy.deepcopy(book), study=study or reference)
    map_id, fields = fps_plan.changed_map_fields(reference.book, book)
    values = fps_plan.map_fields(book, map_id)
    value = [values[field] for field in fields]
    change = {"map_id": map_id, "fields": list(fields), "value": value if len(value) > 1 else value[0]}
    incumbent = fps_plan.map_fields(reference.book, map_id)
    return {
        "map_id": map_id, "fields": list(fields), "value": value if len(value) > 1 else value[0],
        "incumbent": _canon(incumbent), "candidate": _canon({field: values[field] for field in fields}),
        "proposal": _canon(proposal), "candidate_book": book,
        "book_sha256": _sha(_canon(effective)), "change_sha256": _sha(change),
    }


def config_id(config, reference):
    return _sha({"foundation": reference.identity["bundle_sha256"], "book": config["book_sha256"],
                 "map": config["map_id"]})


def experiment_id(config, reference, deps):
    return _sha({"config": config_id(config, reference), "deps": deps["digest"]})


def _record_id(experiment):
    return f"exp_{experiment[:20]}"


# --------------------------------------------------------------------------
# classification and revisit policy


def classify(*, status="measured", ok=False, gain=False, reason="", summary=None, errors=None,
             skipped=None):
    """One explicit category for every outcome; never a bare boolean."""
    summary = summary or {}
    lowered = str(reason or "").lower()
    if skipped:
        if skipped in ("duplicate",):
            return "duplicate", "An equivalent effective configuration is already recorded."
        if skipped in ("illegal", "invalid"):
            return "invalid_proposal", "The proposal is not legal in the current rules."
        if skipped == "budget":
            return "insufficient_evidence", "The cycle budget ended before this configuration was measured."
        return "invalid_proposal", f"Generation skipped the proposal: {skipped}"
    if status == "timeout" or "timeout" in lowered or "timed out" in lowered:
        return "timeout", reason or "The evaluation timed out."
    if errors or status in ("error", "failed", "crashed", "infrastructure_error"):
        return "infrastructure_failure", reason or "; ".join(map(str, errors or [])) or "Evaluation failed."
    if status != "measured":
        return "insufficient_evidence", reason or f"Measurement status is {status!r}."
    coverage = summary.get("coverage") or {}
    if (coverage.get("unavailable_pairs") or coverage.get("error_pairs")
            or summary.get("objective_measurable") is False):
        return "evaluator_limitation", "The evaluator cannot measure the declared scenarios or objective."
    if (coverage.get("measured_pairs") != coverage.get("required_pairs") or coverage.get("not_run_pairs")
            or summary.get("evidence_level") != "L3" or summary.get("objective_measurable") is not True):
        return "insufficient_evidence", "Coverage or evidence level is incomplete."
    if summary.get("lost_completions") or summary.get("lost_defuses_after_setup") \
            or summary.get("rotation_guard_failures"):
        return "measured_regression", "The candidate loses a completion, defuse or rotation guard."
    if gain:
        return "successful_local_experiment", "The verified measurement meets the gain policy."
    return "ineffective_configuration", "The configuration is measured but does not meet the gain policy."


def revisit_policy(category):
    return {"on": list(REVISIT_ON.get(category, [])),
            "retry_unchanged": MAX_UNCHANGED_ATTEMPTS.get(category, 0),
            "reusable": category in RETAINED}


def _dependency_changes(previous, current):
    changes = []
    for section in ("foundation", "evaluator", "rules", "context"):
        before, after = previous.get(section) or {}, current.get(section) or {}
        if _canon(before) != _canon(after):
            changes.append(section)
    return changes


def _action_for(rows, deps):
    """Decide whether recorded evidence already settles this exact experiment."""
    if not rows:
        return {"action": "fresh", "reason": "No prior experiment memory."}
    latest = rows[-1]
    same_deps = latest.get("dependencies", {}).get("digest") == deps["digest"]
    category = latest.get("classification")
    attempted = sum(1 for row in rows if row.get("classification") == category
                    and row.get("dependencies", {}).get("digest") == deps["digest"])
    retry = revisit_policy(category)["retry_unchanged"]
    if category in RETAINED:
        if same_deps:
            return {"action": "duplicate", "reason": "A retained result already exists for this configuration.",
                    "previous": latest.get("record_id")}
        changes = _dependency_changes(latest.get("dependencies") or {}, deps)
        return {"action": "revisit", "reason": "Retained evidence predates a dependency change: "
                  + ", ".join(changes), "previous": latest.get("record_id"), "changed": changes}
    if category in ("duplicate", "superseded_evidence", "invalid_proposal"):
        return {"action": "blocked", "reason": f"Prior evidence is {category}; do not retry unchanged.",
                "previous": latest.get("record_id")}
    if not same_deps:
        changes = _dependency_changes(latest.get("dependencies") or {}, deps)
        return {"action": "revisit", "reason": "A materially relevant dependency changed: " + ", ".join(changes),
                "previous": latest.get("record_id"), "changed": changes}
    if retry and attempted < retry:
        return {"action": "retry", "reason": f"Transient {category}; unchanged retry {attempted + 1}/{retry}.",
                "previous": latest.get("record_id")}
    return {"action": "blocked", "reason": f"{category} under unchanged evidence; not retried.",
            "previous": latest.get("record_id")}


# --------------------------------------------------------------------------
# rows


def row(*, reference, hypothesis, config=None, record=None, category, disposition, deps,
        cost=None, action=None, detail=None, source="local-rsi", legacy=None, official=None,
        at=None):
    """One immutable experiment-memory row with the complete identity set."""
    config = config or configuration(reference, record["proposal"])
    experiment = experiment_id(config, reference, deps)
    summary = (record or {}).get("summary") or {}
    coverage = summary.get("coverage") or {}
    evaluator = (record or {}).get("evaluator") or deps["evaluator"]
    result = {
        "status": (record or {}).get("status"), "ok": bool((record or {}).get("ok")),
        "gain": bool((record or {}).get("gain")), "safe": bool((record or {}).get("safe")),
        "eligible": bool((record or {}).get("eligible")),
        "reason": (record or {}).get("reason") or detail,
        "outcome": _canon((record or {}).get("outcome") or {}),
        "coverage": _canon(coverage), "evidence_level": summary.get("evidence_level"),
        "measurement_sha256": (record or {}).get("measurement_sha256"),
        "fixture_sha256": evaluator.get("fixture_sha256"),
    }
    return _canon({
        "schema": SCHEMA, "kind": KIND, "policy": POLICY, "record_id": _record_id(experiment),
        "experiment": {"id": experiment, "config_id": config_id(config, reference),
                       "change_id": config["change_sha256"]},
        "at": at or _now(), "source": source,
        "foundation": deps["foundation"],
        "incumbent": {"map_id": config["map_id"], "book_sha256": _sha(_canon(
            fps_plan.validate_book(copy.deepcopy(reference.book), study=reference))),
            "map_profile": config["incumbent"]},
        "candidate": {"id": (record or {}).get("id"), "map_id": config["map_id"],
                      "fields": config["fields"], "value": config["value"],
                      "proposal": config["proposal"], "book_sha256": config["book_sha256"],
                      "bundle_sha256": (record or {}).get("bundle_sha256"),
                      "plan_sha256": (record or {}).get("plan_sha256"),
                      "map_profile": config["candidate"]},
        "rules": deps["rules"], "context": {"map_id": config["map_id"], **deps["context"]},
        "hypothesis": _canon(hypothesis),
        "evaluator": evaluator, "dependencies": deps,
        "result": result, "classification": category,
        "revisit": revisit_policy(category),
        "decision": {"action": action or disposition, "detail": detail},
        "status": disposition, "cost": _canon(cost or {}),
        "official": _canon(official or {}), "legacy": _canon(legacy or {}),
    })


def official_associations(attempts):
    """Official outcomes are keyed by the exact evaluated bundle, never by tactic alone."""
    events = {}
    for attempt in attempts or []:
        for event_id, value in (attempt.get("official_outcomes") or {}).items():
            events[event_id] = {"event_id": event_id, "bundle_sha256": attempt.get("bundle_sha256"),
                                **_canon(value)}
    return events


def attach_official(rows, attempts):
    """Attach preserved official associations by bundle identity; repeated events count once."""
    events = official_associations(attempts)
    for item in rows:
        bundle = ((item.get("candidate") or {}).get("bundle_sha256")
                  or (item.get("result") or {}).get("bundle_sha256"))
        matched = {event_id: event for event_id, event in events.items()
                   if bundle and event.get("bundle_sha256") == bundle}
        if matched:
            item["official"] = {"events": matched,
                                "classification": "officially_evaluated_result" if matched else None}
    return rows


def migrate_legacy(entry, *, reference, source="study-ledger", attempts=None):
    """Backward-compatible interpretation of a pre-memory ledger row."""
    if not isinstance(entry, dict) or not entry.get("id"):
        return None
    score = entry.get("score") or {}
    status = entry.get("status")
    ok = entry.get("ok")
    gain = entry.get("gain")
    measured = score.get("measured_rows")
    summary = {"coverage": {"measured_pairs": measured,
                            "required_pairs": score.get("required_rows", measured),
                            "not_run_pairs": score.get("not_run_rows", 0),
                            "unavailable_pairs": score.get("unavailable_rows", 0),
                            "error_pairs": score.get("error_rows", 0)},
               "evidence_level": "L3" if ok else None,
               "objective_measurable": score.get("objective_measurable"),
               "lost_completions": score.get("completions_lost"),
               "lost_defuses_after_setup": score.get("defuses_lost"),
               "rotation_guard_failures": score.get("rotation_guard_failures")}
    category, detail = classify(status=status or "measured", ok=ok, gain=gain, summary=summary,
                                errors=entry.get("errors"), reason=entry.get("reason"))
    stored_measurement = entry.get("measurement") or {}
    stored_evaluator = stored_measurement.get("evaluator") or {}
    evaluator = {"sha256": stored_evaluator.get("sha256"), "fixture_sha256": stored_evaluator.get("fixture_sha256"),
                 "split": stored_evaluator.get("split") or entry.get("split") or "standard",
                 "reset_seed": stored_evaluator.get("reset_seed") or fps_research.RESET_SEED, "policy": POLICY,
                 "retake_fuse_seconds": stored_evaluator.get("retake_fuse_seconds") or fps_research.FUSE_SECONDS}
    deps = dependencies(reference, evaluator=evaluator)
    proposal = entry.get("proposal") or {field: value for field, value in zip(
        entry.get("fields") or [], entry.get("value") if isinstance(entry.get("value"), list)
        else [entry.get("value")])}
    proposal = {"map_id": entry.get("map_id"), **proposal}
    record = {"proposal": proposal, "status": status, "ok": ok, "gain": gain,
              "reason": entry.get("reason"), "summary": summary,
              "bundle_sha256": entry.get("bundle_sha256"), "plan_sha256": entry.get("plan_sha256")}
    item = row(reference=reference, hypothesis={"id": entry["id"], "lever": entry.get("lever"),
                                                "statement": "Migrated pre-memory study entry.",
                                                "support": {"source": source}},
               config=configuration(reference, proposal), record=record, category=category,
               disposition="retain" if category in RETAINED else "reject",
               deps=deps, cost={"seconds": entry.get("seconds"), "evaluations": 1},
               action="migrated", detail=detail, source=source,
               legacy={"source": source, "original_id": entry["id"], "original_status": status,
                       "original_ok": ok, "original_gain": gain,
                       "entry_sha256": _sha(_canon(entry))})
    if attempts:
        attach_official([item], attempts)
    return item


# --------------------------------------------------------------------------
# storage and reconciliation


class MemoryError_(ValueError):
    """The experiment-memory file is corrupt or inconsistent."""


def load(path):
    """Read append-only memory, ignoring only a truncated final line after a crash."""
    path = Path(path)
    if not path.is_file():
        return []
    raw = path.read_text(encoding="utf-8")
    rows, lines = [], raw.splitlines()
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            if line.rstrip().endswith("}"):
                raise MemoryError_(f"Experiment memory is corrupt at line {index + 1}")
            continue
        if value.get("schema") == SCHEMA and value.get("kind") in (KIND, CYCLE_KIND):
            rows.append(value)
        elif value.get("schema") == 1:
            rows.append(value)
        else:
            raise MemoryError_(f"Unsupported experiment-memory schema at line {index + 1}")
    return rows


def append(path, rows):
    """Atomic single-writer append under an advisory lock; safe for duplicate workers."""
    path = Path(path)
    rows = [row for row in rows if row]
    if not rows:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    with open(lock_path, "a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            with open(path, "a+", encoding="utf-8") as handle:
                handle.seek(0, os.SEEK_END)
                if handle.tell():
                    handle.seek(handle.tell() - 1)
                    if handle.read(1) != "\n":
                        handle.write("\n")
                for item in rows:
                    handle.write(json.dumps(item, sort_keys=True) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    return path


def reconcile(rows):
    """Latest-valid view: duplicates, conflicts, superseded evidence and restarts."""
    experiments = [row for row in rows if row.get("kind") == KIND]
    cycles = [row for row in rows if row.get("kind") == CYCLE_KIND]
    by_experiment, by_change, by_config = {}, {}, {}
    for item in experiments:
        key = (item.get("experiment") or {}).get("id") or item.get("record_id")
        by_experiment.setdefault(key, []).append(item)
        by_change.setdefault(((item.get("experiment") or {}).get("change_id"),
                              item.get("context", {}).get("map_id")), []).append(item)
        by_config.setdefault((item.get("experiment") or {}).get("config_id"), []).append(item)
    for bucket in by_experiment.values():
        bucket.sort(key=lambda item: (item.get("at") or "", item.get("record_id") or ""))
    latest, duplicates, conflicts = [], [], []
    for key, bucket in by_experiment.items():
        newest = bucket[-1]
        newest[("reconciliation")] = {"attempts": len(bucket)}
        latest.append(newest)
        for earlier in bucket[:-1]:
            same_result = (earlier.get("result") or {}).get("outcome") == (newest.get("result") or {}).get("outcome")
            (duplicates if same_result else conflicts).append({
                "record_id": earlier.get("record_id"), "latest": newest.get("record_id"),
                "experiment": key, "at": earlier.get("at")})
    superseded = []
    for (change, map_id), bucket in by_change.items():
        buckets = {}
        for item in bucket:
            buckets.setdefault((item.get("dependencies") or {}).get("digest"), []).append(item)
        if len(buckets) <= 1:
            continue
        ordered = sorted(buckets.items(), key=lambda pair: max(
            (item.get("at") or "") for item in pair[1]))
        newest_key = ordered[-1][0]
        for digest, older in ordered[:-1]:
            for item in older:
                if (change, map_id) and (item.get("dependencies") or {}).get("digest") != newest_key:
                    superseded.append({"record_id": item.get("record_id"),
                                       "superseded_by": [row.get("record_id") for row in ordered[-1][1]],
                                       "change_id": change, "map_id": map_id,
                                       "reason": "A later result used a materially different dependency set."})
    return {"experiments": latest, "all": experiments, "cycles": cycles,
            "by_experiment": by_experiment, "by_change": by_change, "by_config": by_config,
            "duplicates": duplicates, "conflicts": conflicts, "superseded": superseded}


def proposals_for(reference, rows, proposal, *, deps, study=None, frozen=None):
    """Memory decision for one proposal before any evaluation is spent."""
    try:
        config = configuration(reference, proposal, study=study)
    except (ValueError, KeyError, TypeError) as exc:
        return {"action": "invalid", "category": "invalid_proposal", "reason": str(exc), "config": None}
    bundle = fps_plan.build(config["candidate_book"], study=study or reference)
    identity = fps_plan.verify(bundle, book=config["candidate_book"], study=study or reference)
    frozen = frozen or {}
    if (config["book_sha256"] in set(frozen.get("book_sha256") or [])
            or identity["bundle_sha256"] in set(frozen.get("bundle_sha256") or [])):
        return {"action": "blocked", "category": "superseded_evidence",
                "reason": "The candidate conflicts with the frozen publication selection.",
                "config": config, "identity": identity}
    view = reconcile(rows)
    config_key = config_id(config, reference)
    exact = view["by_config"].get(config_key) or []
    if exact:
        latest = sorted(exact, key=lambda item: item.get("at") or "")[-1]
        decision = _action_for(sorted(view["by_experiment"].get(
            (latest.get("experiment") or {}).get("id"), []), key=lambda item: item.get("at") or ""), deps)
        return {"action": decision["action"], "category": decision.get("reason") and latest.get("classification"),
                "reason": decision["reason"], "previous": decision.get("previous"), "config": config,
                "identity": identity}
    changes = view["by_change"].get((config["change_sha256"], config["map_id"])) or []
    if changes:
        latest = sorted(changes, key=lambda item: item.get("at") or "")[-1]
        changed = _dependency_changes(latest.get("dependencies") or {}, deps)
        if changed:
            return {"action": "revisit", "category": latest.get("classification"),
                    "reason": "Prior evidence for this change is superseded; dependency changed: "
                              + ", ".join(changed),
                    "previous": latest.get("record_id"), "config": config, "identity": identity}
        return {"action": _action_for([latest], deps)["action"],
                "category": latest.get("classification"),
                "reason": "Prior equivalent change is recorded under unchanged evidence.",
                "previous": latest.get("record_id"), "config": config, "identity": identity}
    return {"action": "fresh", "category": None, "reason": "No prior experiment.", "config": config,
            "identity": identity}


# --------------------------------------------------------------------------
# hypothesis backlog and bounded cycles


def _hypothesis_template(map_id, lever):
    template = HYPOTHESES[lever]
    return {"id": f"{map_id}:{lever}", "map_id": map_id, "lever": lever,
            "statement": template["statement"], "predicted_effect": template["predicted_effect"],
            "falsifier": template["falsifier"], "pairs": [list(pair) for pair in template["pairs"]]}


def _hypothesis_state(rows, map_id, lever, deps):
    relevant = [item for item in rows if item.get("kind") == KIND
                and (item.get("candidate") or {}).get("map_id") == map_id
                and lever in ((item.get("candidate") or {}).get("fields") or [])]
    if not relevant:
        return {"status": "fresh", "records": []}
    relevant.sort(key=lambda item: item.get("at") or "")
    retained = [item for item in relevant if item.get("classification") in RETAINED
                and (item.get("dependencies") or {}).get("digest") == deps["digest"]]
    if retained:
        return {"status": "retained", "records": [item.get("record_id") for item in retained[-3:]],
                "reason": "A retained local experiment already covers this lever."}
    stale = [item for item in relevant if item.get("classification") in RETAINED]
    if stale:
        return {"status": "revisit", "records": [item.get("record_id") for item in stale[-3:]],
                "reason": "Retained evidence predates a foundation, evaluator or context change and is superseded.",
                "previous": stale[-1].get("record_id")}
    latest = relevant[-1]
    decision = _action_for([item for item in relevant if item.get("classification") == latest.get("classification")],
                           deps)
    status = {"fresh": "revisit", "revisit": "revisit", "retry": "revisit",
              "duplicate": "blocked", "blocked": "blocked"}.get(decision["action"], "blocked")
    return {"status": status, "records": [latest.get("record_id")],
            "reason": decision["reason"], "previous": latest.get("record_id")}


def hypotheses(map_id, *, evidence=None, rows=None, deps=None, reference=None):
    """Finite supported backlog; memory decides what is actionable."""
    evidence_rows = (evidence or {}).get("hypotheses") or []
    deps = deps or dependencies(reference)
    reasons = {item.get("lever"): item for item in evidence_rows}
    order = [item.get("lever") for item in evidence_rows if item.get("lever") in HYPOTHESES]
    order += [lever for lever in fps_plan.plan_choices(fps_plan.TACTICAL_SCHEMA) if lever not in order]
    backlog = []
    for position, lever in enumerate(order, start=1):
        item = _hypothesis_template(map_id, lever)
        support = reasons.get(lever) or {}
        item["support"] = {"source": support.get("source") or (evidence or {}).get("source")
                           or "declared legal control",
                           "evidence_id": support.get("evidence_id") or support.get("match_id"),
                           "reason": support.get("reason") or "Declared legal control on the approved map."}
        item["priority"] = position
        item["memory"] = _hypothesis_state(rows or [], map_id, lever, deps)
        backlog.append(item)
    return backlog


def _actionable(backlog, replay=None):
    if replay:
        return next((item for item in backlog if item["id"] == replay), None)
    return next((item for item in backlog if item["memory"]["status"] in ("fresh", "revisit")), None)


def cycle(reference, map_id, *, memory_path, cycle_index, budget, rows=None, evidence=None,
          mode="deterministic", chooser=None, evaluate_fn=None, map_record=None, frozen=None,
          source="local-rsi", sequence=None, replay=None):
    """One bounded research cycle: one hypothesis, legal candidates, memory disposition."""
    rows = load(memory_path) if rows is None else rows
    deps = dependencies(reference)
    backlog = hypotheses(map_id, evidence=evidence, rows=rows, deps=deps, reference=reference)
    hypothesis = _actionable(backlog, replay)
    cycle_id = _sha({"sequence": sequence or map_id, "cycle": cycle_index, "at": _now()})[:20]
    if hypothesis is None:
        settled = [item for item in backlog if item["memory"]["status"] in ("retained", "blocked")]
        return {"kind": CYCLE_KIND, "schema": SCHEMA, "cycle_id": cycle_id, "cycle_index": cycle_index,
                "sequence": sequence or map_id, "map_id": map_id, "status": "no_change",
                "reason": "No actionable hypothesis remains: " + ", ".join(
                    f"{item['lever']}={item['memory']['status']}" for item in backlog) + ".",
                "backlog": backlog, "settled": len(settled), "experiments": [], "selected": None,
                "measured": 0, "verified": 0, "eligible": 0, "rejected": [],
                "cost": {"seconds": 0.0, "evaluations": 0},
                "publication": {"eligible": False,
                                "reason": "Local measured research is not publication evidence."}}
    generation = fps_research.generate(reference, map_id, levers=[hypothesis["lever"]],
                                       hypotheses=[hypothesis], budget=budget,
                                       pairs=[tuple(pair) for pair in hypothesis.get("pairs") or []])
    measured, entries, measured_records = 0, [], []
    for candidate in generation["candidates"]:
        decision = proposals_for(reference, rows + entries, candidate["proposal"], deps=deps, frozen=frozen)
        config = decision.get("config")
        if decision["action"] in ("duplicate", "blocked", "invalid"):
            category = ({"duplicate": "duplicate", "blocked": "superseded_evidence",
                         "invalid": "invalid_proposal"})[decision["action"]]
            item = row(reference=reference, hypothesis=hypothesis, config=config,
                       category=decision.get("category") or category, disposition=decision["action"],
                       deps=deps, cost={"seconds": 0.0, "evaluations": 0}, action=decision["action"],
                       detail=decision["reason"], source=source)
            entries.append(item)
            continue
        started = _monotonic()
        try:
            record = fps_research.measure(reference, candidate, map_record=map_record or fps_research._map_record(
                map_id, None), evaluate_fn=evaluate_fn)
        except (fps_research.MeasurementError, ValueError) as exc:
            category, detail = classify(status="error", reason=str(exc))
            entries.append(row(reference=reference, hypothesis=hypothesis, config=config, category=category,
                               disposition="revisit", deps=deps,
                               cost={"seconds": _seconds(started), "evaluations": 1},
                               action=decision["action"], detail=detail, source=source))
            measured += 1
            continue
        category, detail = classify(status=record.get("status"), ok=record.get("ok"),
                                    gain=record.get("gain"), reason=record.get("reason"),
                                    summary=record.get("summary"), errors=record.get("errors"))
        disposition = ("retain" if category in RETAINED else
                       "revisit" if category in TRANSIENT + ("insufficient_evidence", "evaluator_limitation")
                       else "reject")
        entry = row(reference=reference, hypothesis=hypothesis, config=config, record=record,
                    category=category, disposition=disposition, deps=deps,
                    cost={"seconds": _seconds(started), "evaluations": 1},
                    action=decision["action"], detail=detail, source=source)
        entries.append(entry)
        measured_records.append({"entry": entry, "record": record, "candidate": candidate})
        measured += 1
    pool = fps_research.verify_pool([item["record"] for item in measured_records], reference, map_id=map_id)
    choice = fps_research.select(pool, reference, mode=mode, chooser=chooser) if pool["eligible"] else {
        "status": "no_change", "reason": "No verified eligible measurement exists.",
        "rejected": []}
    selected = None
    if choice.get("status") == "selected":
        selected_id = choice["id"]
        selected = next((item for item in measured_records
                         if item["record"]["id"] == selected_id), None)
        for item in entries:
            if selected is not None and item is selected["entry"]:
                item["status"] = "retain"
                item["decision"] = {"action": "selected", "detail": "Selected from the verified eligible pool."}
            elif item["classification"] in RETAINED:
                item["status"] = "reject"
                item["decision"] = {"action": "not_selected",
                                    "detail": "Measured gain, but a stronger verified candidate was selected."}
    status = ("selected" if selected else
              "duplicate" if entries and all(item["status"] == "duplicate" for item in entries) else
              "blocked" if entries and all(item["status"] in ("blocked", "invalid") for item in entries) else
              "budget_exhausted" if generation.get("exhausted") else "no_change")
    append(memory_path, entries)
    record = {"kind": CYCLE_KIND, "schema": SCHEMA, "cycle_id": cycle_id, "cycle_index": cycle_index,
              "sequence": sequence or map_id, "map_id": map_id, "status": status,
              "hypothesis": hypothesis, "generated": generation["required"],
              "attempted": generation["attempted"], "budget": budget,
              "backlog": [{"id": item["id"], "lever": item["lever"],
                           "status": item["memory"]["status"]} for item in backlog],
              "measured": measured, "verified": len(pool["verified"]), "eligible": len(pool["eligible"]),
              "rejected": pool["rejected"], "entries": [{"record_id": item["record_id"],
                                                         "classification": item["classification"],
                                                         "status": item["status"]}
                                                        for item in entries],
              "selected": ({"record_id": selected["entry"]["record_id"], "id": selected["candidate"]["id"],
                            "bundle_sha256": (selected["record"] or {}).get("bundle_sha256")}
                           if selected else None),
              "selection": {"status": choice.get("status"), "reason": choice.get("reason"),
                            "rejected": choice.get("rejected") or []},
              "cost": {"seconds": sum((item.get("cost") or {}).get("seconds") or 0 for item in entries),
                       "evaluations": measured},
              "publication": {"eligible": False,
                              "reason": "Local measured research is not publication evidence."},
              "at": _now()}
    append(memory_path, [record])
    return record


def record_run(reference, run, *, memory_path, source="local-rsi", sequence=None):
    """Persist one measured pipeline run (normal local RSI entry point) as memory."""
    hypotheses = run.get("hypotheses") or []
    entries = []
    for record in run.get("measurements") or []:
        if not isinstance(record, dict) or "proposal" not in record or "candidate_book" not in record:
            continue
        config = configuration(reference, record["proposal"], study=reference)
        category, detail = classify(status=record.get("status"), ok=record.get("ok"),
                                    gain=record.get("gain"), reason=record.get("reason"),
                                    summary=record.get("summary"), errors=record.get("errors"))
        disposition = ("retain" if category in RETAINED else
                       "revisit" if category in TRANSIENT + ("insufficient_evidence", "evaluator_limitation")
                       else "reject")
        hypothesis = next((item for item in hypotheses if item.get("lever") == record.get("lever")),
                          {"id": record.get("id"), "lever": record.get("lever")})
        entries.append(row(reference=reference, hypothesis=hypothesis, config=config, record=record,
                           category=category, disposition=disposition,
                           deps=_deps_from_record(reference, record),
                           cost={"seconds": None, "evaluations": 1}, detail=detail, source=source))
    if not entries:
        return None
    selected_id = ((run.get("selection") or {}).get("item") or {}).get("record", {}).get("id")
    for item in entries:
        if selected_id and (item.get("candidate") or {}).get("id") == selected_id:
            item["status"] = "retain"
            item["decision"] = {"action": "selected", "detail": "Selected from the verified eligible pool."}
        elif item["classification"] in RETAINED:
            item["status"] = "reject"
            item["decision"] = {"action": "not_selected",
                                "detail": "Measured gain, but a stronger verified candidate was selected."}
    cycle = {"kind": CYCLE_KIND, "schema": SCHEMA, "cycle_id": _sha({"run": selected_id, "at": _now()})[:20],
             "cycle_index": None, "sequence": sequence or (run.get("map_id") or ""), "map_id": run.get("map_id"),
             "status": run.get("status"),
             "measured": len(entries), "verified": run.get("verified"), "eligible": run.get("eligible"),
             "rejected": run.get("rejected") or [], "selected": selected_id,
             "selection": {key: (run.get("selection") or {}).get(key) for key in ("status", "reason")},
             "cost": {"seconds": run.get("seconds"), "evaluations": len(entries)},
             "backlog": [{"id": item.get("id"), "lever": item.get("lever"),
                          "status": (item.get("memory") or {}).get("status")} for item in hypotheses],
             "publication": {"eligible": False,
                             "reason": "Local measured research is not publication evidence."},
             "source": source, "at": _now()}
    append(memory_path, entries + [cycle])
    return {"rows": len(entries), "cycle": cycle["cycle_id"], "memory": str(memory_path)}


def _monotonic():
    import time
    return time.monotonic()


def _seconds(started):
    return round(_monotonic() - started, 3)


def run_sequence(reference, map_id, *, memory_path, cycles=3, budget=2, **kwargs):
    """Bounded multi-cycle RSI; each cycle reads the memory written by earlier cycles."""
    results = []
    for index in range(1, int(cycles) + 1):
        record = cycle(reference, map_id, memory_path=memory_path, cycle_index=index,
                       budget=budget, **kwargs)
        results.append(record)
        print(f"cycle {index} {record['status']} hypothesis={((record.get('hypothesis') or {}).get('lever'))} "
              f"measured={record.get('measured')} selected={(record.get('selected') or {}).get('id')}",
              flush=True)
        if record["status"] in ("no_change", "blocked"):
            break
    return {"sequence": kwargs.get("sequence") or map_id, "map_id": map_id, "cycles": results,
            "status": (results[-1]["status"] if results else "no_change"),
            "memory": str(memory_path),
            "publication": {"eligible": False,
                            "reason": "Local measured research is not publication evidence."}}
