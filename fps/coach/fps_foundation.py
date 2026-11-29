"""Prepare offline candidates from the exact, locally admitted FPS archive."""

import argparse
import json
from pathlib import Path

from coach import fps_plan
from coach.fps_hybrid_validation import validate_archive
from coach.public_match_data import save
from coach.strategies import render


ML_MEMBERS = frozenset(("nav_ml.py", "weights/fps_nav_ml.npz", "weights/fps_nav_ml_manifest.npz"))
HYBRID_DOC = b'    """ML may propose quiet travel controls; the rules own all priorities."""\n'
MAPS = ("borgo", "dust2", "mirage", "molo", "nevaio")
QUALIFICATION = "fps-deterministic-foundation-v1"


def _replace(source, old, new=b""):
    if source.count(old) != 1:
        raise ValueError(f"Expected exactly one match for {old[:90]!r} in the reviewed source")
    return source.replace(old, new, 1)


def without_ml(source):
    """Remove the inference stage and keep the existing geometry budgets."""
    source = _replace(source, b"from nav_ml import NavML, weapon_speed\n")
    for name in ("MODEL_SHA256", "ADAPTER_SHA256", "MODE", "MAPS", "MIN_RANGE"):
        prefix = f"NAV_ML_{name} = ".encode()
        line, = (row for row in source.splitlines(keepends=True) if row.startswith(prefix))
        source = _replace(source, line)
    start = source.index(b'    MEM["nav_ml"] = NavML(')
    end = source.index(b"\n\n", start)
    source = _replace(source, source[start:end])
    start = source.index(b"        try:\n            action = _hybrid_travel(observation, action)\n")
    end = source.index(b"        action = _mirage_b_crossing_watch", start)
    block = source[start:end]
    if b"action = _hybrid_travel(observation, action)" not in block:
        raise ValueError("Navigation budget section no longer isolates the inference hook")
    source = _replace(source, block)
    start = source.index(b"def _hybrid_travel(")
    end = source.index(b"def _warm_navigation(", start)
    source = _replace(source, source[start:end])
    if any(token in source for token in (b"nav_ml", b"NAV_ML", b"_hybrid_travel", b"weapon_speed")):
        raise ValueError("An unreviewed navigation ML dependency remains")
    return source


def tactical_interface(source):
    """Add quiet opening departure timing, defaulting to immediate movement."""
    helper = b'''def _opening_departure_hold(observation, me, side, round_tick):
    field = "t_departure_delay_ticks" if side == "attack" else "ct_departure_delay_ticks"
    delay = _map_plan(MEM.get("map") or {}).get(field, 0)
    if not delay or observation.get("phase") != "live":
        return False
    opening = MEM.setdefault("opening_live_tick", round_tick)
    bomb = observation.get("bomb") or {}
    urgent = (observation.get("visible") or observation.get("sounds") or me.get("blind_ticks")
              or (MEM.get("previous_hp") is not None and me.get("hp", 100) < MEM["previous_hp"])
              or bomb.get("state") in ("world", "planted"))
    if urgent:
        MEM["opening_live_tick"] = round_tick - delay
        return False
    return round_tick - opening < delay
'''
    source = _replace(source, b"def seat_departure_tick(seat):\n    return 0\n", helper)
    source = _replace(source, b"    MEM['round'] = index\n",
                      b"    MEM['round'] = index\n    MEM.pop('opening_live_tick', None)\n")
    return _replace(source,
                    b"    departure_tick = seat_departure_tick(seat)\n    holding = round_tick < departure_tick\n",
                    b"    holding = _opening_departure_hold(observation, me, side, round_tick)\n")


def approved_members(trial):
    receipt = json.loads((trial / "agx-receipt.json").read_bytes())
    archive = next((trial / name for name in ("qualified.zip", "candidate.zip")
                    if (trial / name).is_file()), trial / "qualified.zip")
    blob = archive.read_bytes()
    qualification = (trial / "qualification.json").read_bytes()
    activation = receipt.get("activation_response") or {}
    if (receipt.get("state") != "activated" or receipt.get("admission") != "passed"
            or fps_plan._sha(blob) != receipt.get("bundle_sha256")
            or fps_plan._sha(qualification) != receipt.get("qualification_sha256")
            or any(not receipt.get(key) or receipt[key] != activation.get(key)
                   for key in ("agent_id", "version_id", "submission_id"))):
        raise ValueError("The reference needs exact admission, activation, and qualification evidence")
    return receipt, fps_plan._members(blob, None)


def molo_rotation_arrival(source):
    """Brake before the quiet hold radius so an arriving CT cannot coast out."""
    speed = b"            speed = .50 if precision or _nav_mirage_a_stair_entry(route) else .75 if MEM.get('nav_rejoining') else 1.\n"
    return _replace(source, speed, speed + b"""            if (rotation and MEM['ct_rotation'].get('target') == 'B'
                    and ct_hold and dest == ct_hold[0] and hold_radius == .9
                    and geometry and geometry.identity == MOLO_AWP_GEOMETRY and 1.8 > dist_to_dest
                    and me.get('grounded') and not recent_contact and not me.get('blind_ticks')
                    and MEM['tick'] >= MEM.get('alert_until', 0)):
                speed = min(speed, .35)
""")


def prepare(trial, output, mode):
    if mode not in ("ablation", "ml-free", "tactical"):
        raise ValueError(f"Unsupported FPS foundation preparation mode: {mode}")
    receipt, members = approved_members(trial)
    members = derive_members(members, mode, molo_repair=receipt["bundle_sha256"] == fps_plan.CT_RAMP_REJOIN_SHA256)
    archive = fps_plan._archive(members)
    package_check = validate_archive(archive)
    if not package_check["ok"]:
        raise ValueError(f"Candidate package failed preflight: {package_check['errors']}")
    output.mkdir(parents=True, exist_ok=True)
    with (output / "candidate.zip").open("xb") as stream:
        stream.write(archive)
    manifest = {
        "mode": mode, "parent_version": receipt["version_id"], "parent_sha256": receipt["bundle_sha256"],
        "candidate_sha256": fps_plan._sha(archive),
        "members": {name: fps_plan._sha(data) for name, data in members.items()},
    }
    save(output / "manifest.json", manifest)
    return manifest


def derive_members(members, mode, *, molo_repair=False):
    members = members.copy()
    if not ML_MEMBERS <= members.keys():
        raise ValueError("The reference does not contain the reviewed ML members")
    if mode == "ablation":
        members["agent.py"] = _replace(members["agent.py"], HYBRID_DOC,
                                         HYBRID_DOC + b"    return rule  # Navigation ML ablation\n")
    else:
        members["agent.py"] = without_ml(members["agent.py"])
        if molo_repair:
            members["agent.py"] = molo_rotation_arrival(members["agent.py"])
        members = {name: data for name, data in members.items() if name not in ML_MEMBERS}
        if mode == "tactical":
            members["agent.py"] = tactical_interface(members["agent.py"])
            book = fps_plan.migrate_map_book(fps_plan._literal_book(members["strategy.py"]))
            fps_plan._validated(book, book, fps_plan.TACTICAL_SCHEMA)
            members["strategy.py"] = render(book).encode()
    return members


def _require(condition, name):
    if not condition:
        raise ValueError(f"FPS foundation qualification failed: {name}")


def _trial86_coverage(report, read, manifest, members, schema, maps):
    """Check matched Trial 86 recovery, combat and default migration."""
    from coach.fps_live_budget import LIMITS

    trial = fps_plan.ROOT / "state/fps-policy-trials/86-ct-ramp-rejoin"
    receipt, original = approved_members(trial)
    mode = "tactical" if schema == fps_plan.TACTICAL_SCHEMA else "ml-free"
    parent = receipt["bundle_sha256"]
    candidate = manifest["candidate_sha256"]
    _require(parent == fps_plan.CT_RAMP_REJOIN_SHA256 and manifest["parent_version"] == receipt["version_id"]
             and manifest["mode"] == mode and members == derive_members(original, mode, molo_repair=True),
             "exact Trial 86 derivative")
    hashes = {name: fps_plan._sha(fps_plan._archive(derive_members(original, name, molo_repair=True)))
              for name in ("ml-free", "tactical")}
    paired = json.loads(read("ct-ramp-paired.json"))
    _require(paired["packages"] == {"trial86": parent, **hashes} and set(paired["maps"]) == set(MAPS),
             "matched ramp package scope")
    peak_ms = LIMITS["subsequent_callback_cpu_ms"]
    ramp_cases = 0
    worst_arrival_delta = 0.
    for name, group in paired["maps"].items():
        _require(group["map_sha256"] == maps[name] and len(group["cases"]) ==
                 {"dust2": 8, "molo": 5, "nevaio": 2}.get(name, 4), name + " ramp fixture")
        for case in group["cases"]:
            before, after = (case["arms"][arm] for arm in ("trial86", mode))
            retries = sorted({row["marker"][2] for row in after["samples"] if row["marker"][2]})
            _require(after["pinned_seconds"] > 0 and 0 < len(retries) <= 2
                     and after["peak_post_first_ms"] <= peak_ms
                     and after["callback_cpu_ms"] <= LIMITS["seat_total_cpu_ms"], name + " bounded ramp recovery")
            if case["scope"] == "persistent_pin":
                last = retries[-1]
                prior_leg = next(row["marker"][0] for row in after["samples"] if row["tick"] == last)
                _require(not before["arrived"] and not after["arrived"] and len(retries) == 2
                         and last < case["tick"] + case["clear_after_ticks"]
                         and any(row["tick"] > last and row["marker"][0] and row["marker"][0] != prior_leg
                                 for row in after["samples"]), "persistent Molo pin fallback")
            else:
                descent = case["scope"] == "mid_descent"
                dust2_lip = name == "dust2" and case["scope"] == "descent" and case["clear_after_ticks"] == 120
                within_limit = (after["arrival_s"] is not None and after["arrival_s"] <= 30.
                                if dust2_lip else not before["arrived"]
                                or (after["arrival_s"] is not None and after["arrival_s"] <= before["arrival_s"] + (1. if descent else 2.)))
                _require(after["arrived"] and after["one_meter_after_release_s"] is not None
                         and after["one_meter_after_release_s"] <= (1.5 if descent else 2.)
                         and within_limit,
                         name + " timed ramp completion")
                if before["arrived"]:
                    worst_arrival_delta = max(worst_arrival_delta, after["arrival_s"] - before["arrival_s"])
            ramp_cases += 1

    recorded = report(f"molo-recorded-{candidate[:12]}.json")
    prior = json.loads(read(f"molo-recorded-trial86-{parent[:12]}.json"))
    before, after = prior["candidate"], recorded["candidate"]
    _require(prior["bundle_sha256"] == parent and prior["match_id"] == recorded["match_id"]
             and all(prior[key] == recorded[key] for key in ("frames_sha256", "decisions_sha256"))
             and recorded["map_sha256"] == maps["molo"]
             and after["arrival_s_after_branch"] <= before["arrival_s_after_branch"] + 1.
             and after["arrival_s_after_branch"] + 5. <= recorded["baseline"]["arrival_s_after_branch"]
             and after["route_m"] < 65. and after["callback_cpu_ms"] <= peak_ms
             and any(row[4] for row in after["samples"]) and any(row[6] for row in after["samples"]),
             "recorded Molo ramp recovery")
    repeated = json.loads(read("molo-rotation-followup.json"))
    rotation_runs = repeated["runs"]
    original_pair = repeated["original_pair"]
    _require(repeated["packages"] == {"trial86": parent, **hashes}
             and repeated["map_sha256"] == maps["molo"] and len(rotation_runs) == 8
             and all(run[mode]["arrival_s"] is not None
                     and run[mode]["arrival_s"] <= original_pair["baseline"]["arrival_s"] + 2.
                     and run[mode]["peak_callback_ms"] <= peak_ms
                     and run[mode]["blocker"] == original_pair["baseline"]["blocker"]
                     for run in rotation_runs), "repeatable Molo CT hold arrival")
    combat = {}
    for name, map_sha in maps.items():
        row = json.loads(read(name + "-combat.json"))
        _require(row["ok"] and row["map_sha256"] == map_sha and len(row["cases"]) == 96
                 and row["package_sha256"] == {"baseline": parent, "candidate": candidate}
                 and all({k: v for k, v in pair["result"]["baseline"].items() if k != "max_callback_ms"} ==
                         {k: v for k, v in pair["result"]["candidate"].items() if k != "max_callback_ms"}
                         and pair["result"]["candidate"]["max_callback_ms"] <= peak_ms
                         for pair in row["cases"]), name + " native combat")
        combat[name] = len(row["cases"])
    migration = None
    if schema == fps_plan.TACTICAL_SCHEMA:
        defaults = report("tactical-default-equivalence.json")
        groups = defaults["maps"]
        _require(defaults["ok"] and defaults["schema3_sha256"] == hashes["ml-free"]
                 and set(name.split("-")[0] for name in groups) == set(MAPS)
                 and all(group["pairs"] == len(group["results"]) == 14 and not group["mismatches"]
                         and group["map_sha256"] == maps[name.split("-")[0]]
                         and all(row["reference"] == row["candidate"] and not row["candidate"].get("error")
                                 for row in group["results"]) for name, group in groups.items()),
                 "default-equivalent migration on all five maps")
        migration = {name: group["pairs"] for name, group in groups.items()}
    return {"parent_version": receipt["version_id"], "parent_qualification_sha256": receipt["qualification_sha256"],
            "matched_ramp_cases": ramp_cases, "worst_ramp_arrival_delta_s": round(worst_arrival_delta, 3),
            "molo_recorded_after_branch_s": after["arrival_s_after_branch"],
            "molo_pinned_rotation_seconds": [run[mode]["arrival_s"] for run in rotation_runs],
            "native_combat_cases": combat,
            "migration_default_cases": migration}


def qualification(directory):
    """Check exact local evidence before creating a reviewable qualification."""
    from coach.fps_live_budget import LIMITS

    manifest = json.loads((directory / "manifest.json").read_bytes())
    blob = (directory / "candidate.zip").read_bytes()
    digest = fps_plan._sha(blob)
    parent = manifest["parent_sha256"]
    members = fps_plan._members(blob, None)
    schema = fps_plan._schema(fps_plan._literal_book(members["strategy.py"]))
    _require(manifest["candidate_sha256"] == digest and manifest["members"] == {
        name: fps_plan._sha(data) for name, data in members.items()
    }, "package manifest")
    _require(not ML_MEMBERS.intersection(members) and b"nav_ml" not in members["agent.py"]
             and validate_archive(blob)["ok"], "deterministic archive")
    evidence = {}

    def read(name):
        path = directory / "qualification-evidence" / name
        raw = path.read_bytes()
        evidence[str(path.relative_to(directory))] = fps_plan._sha(raw)
        return raw

    def report(name, key="bundle_sha256"):
        row = json.loads(read(name))
        _require(row.get(key) == digest, name + " package identity")
        return row

    gates = {"full": 64, "contract": 7}
    for gate, count in gates.items():
        row = report(f"{gate}-gate.json", "package_sha256")
        _require(row["ok"] and len(row["checks"]) == count and all(c["ok"] for c in row["checks"]), gate)
    obstructions = report("obstructions.json", "package_sha256")
    _require(obstructions["ok"] and len(obstructions["scenarios"]) == 3
             and all(row["ok"] for row in obstructions["scenarios"]), "fixed and timed obstructions")
    contact = json.loads(read("recorded-contact.json"))
    fire = contact["results"]["candidate"]
    _require(contact["ok"] and contact["package_sha256"] == {"baseline": parent, "candidate": digest}
             and fire == contact["results"]["baseline"] and 0 <= fire["seconds_from_visible"] <= .40
             and 0 <= fire["head_error_m"] <= .14, "recorded moving-target fire response")
    route_counts = {}
    route_maps = {}
    route_peak = 0.
    for map_name in MAPS:
        row = report(map_name + "-routes.json")
        groups = row["candidate"]
        cases = [case for group in groups.values() for case in group.values()]
        _require(row["ok"] and row["parent_sha256"] == parent and len(cases) == 36
                 and all(case["arrived"] and case["cpu_ok"] and not case["swallowed_errors"] for case in cases),
                 map_name + " route matrix")
        route_counts[map_name] = len(cases)
        route_maps[map_name] = row["map_sha256"]
        route_peak = max(route_peak, max(case["max_post_first_cpu_ms"] for case in cases))
    stamp = digest[:12]
    spawn = report(f"spawn-native-{stamp}.json")
    _require(set(spawn["maps"]) == set(MAPS) and spawn["parent_sha256"] == parent, "spawn maps")
    spawn_count = 0
    for row in spawn["maps"].values():
        _require(set(row["sides"]) == {"attack", "defend"}, "spawn sides")
        for cases in row["sides"].values():
            _require(set(cases) == {"release_5_5s", "sustained_15s"}, "spawn pressure cases")
            for name, pair in cases.items():
                spawn_count += 1
                case = pair["candidate"]
                delta = case["one_meter_after_release_s"]
                _require(case["exit_s"] is not None and case["peak_callback_ms"] <= 50
                         and ((delta is not None and delta <= 1.5)
                              or (name == "sustained_15s" and case["exit_s"] <= 15)), "spawn egress")
    rotations = report("rotation-native.json", "candidate_sha256")
    pairs = [p for row in rotations["maps"].values() for p in row["cases"].values()]
    _require(rotations["baseline_sha256"] == parent and set(rotations["maps"]) == set(MAPS)
             and len(pairs) == 20, "pre-plant rotation matrix")
    for pair in pairs:
        before, after = pair["baseline"], pair["candidate"]
        _require(after["arrival_s"] is not None and after["peak_callback_ms"] <= 50
                 and after["blocker"] == before["blocker"]
                 and (before["arrival_s"] is None or after["arrival_s"] <= before["arrival_s"] + 2),
                 "pre-plant rotation preservation")
    retakes = report(f"retakes-{stamp}.json")
    _require(len(retakes["cases"]) == 10, "retake coverage")
    for name, pair in retakes["cases"].items():
        before, after = (pair["arms"][arm] for arm in ("baseline", "candidate"))
        _require(after["objective_completed"] and after["elapsed_s"] <= 40
                 and (not before["objective_completed"] or after["elapsed_s"] <= before["elapsed_s"] + 1),
                 name + " retake/defuse")
    repeats = report(f"retake-repeats-{stamp}-dust2-B_to_A.json")
    arms = repeats["cases"]["dust2-cs2-v54:CT:B_to_A"]["arms"]
    target = [case for case in arms if case["arm"] == "candidate"]
    _require(len(arms) == 12 and len(target) == 6 and all(case["objective_completed"] and case["elapsed_s"] <= 32
                                                        for case in target), "repeated Dust2 retake")
    mirage = {}
    for label, count in (("standard", 4), ("heldout", 8)):
        row = report(f"mirage-{label}-{stamp}-r{count}.json")
        _require(len(row["runs"]) == count, "Mirage stair repeats " + label)
        mirage[label] = []
        for run in row["runs"]:
            case = run["result"]
            _require(case["objective_completed"] and case["elapsed_s"] <= 32
                     and case["cpu_ok"] and case["longest_dwell_s"] < 1 and not case["swallowed_errors"]
                     and not any(step[-1] for step in run["timeline"]), "Mirage covered stair planting")
            mirage[label].append(case["elapsed_s"])
    cpu = {}
    for trace in ("eebc46da", "8f79de8b"):
        label, raw = read(f"runtime-{trace}.txt").decode().split(": ", 1)
        row = json.loads(raw)
        own, = (r for r in row["scenario_results"] if r["name"] == "recorded-own-seat")
        total = own["total_cpu_ms_including_initialization"]
        peak = row["max_post_first_cpu_ms"]
        _require(label == "PASS runtime_callbacks" and row["identity"]["bundle_sha256"] == digest
                 and total <= LIMITS["seat_total_cpu_ms"] and peak <= LIMITS["subsequent_callback_cpu_ms"]
                 and own["empty_active_live_callbacks"] == 0 and not row["recorded_fault_callbacks"],
                 trace + " full-seat CPU/runtime")
        cpu[trace] = {"seat_cpu_ms": total, "peak_ms": peak}
    tactical = {}
    if schema == fps_plan.TACTICAL_SCHEMA:
        pairs = sorted((directory / "qualification-evidence").glob("*-L[12].json"))
        _require(len(pairs) == 20, "L1 and L2 paired departure coverage")
        for path in pairs:
            row = json.loads(read(path.name))
            _require(row["ok"] and row["identity"]["packages"]["reference"]["bundle_sha256"] == digest
                     and row["summary"]["decision_changes"] == row["summary"]["paired_cases"] > 0, path.name)
            tactical[path.stem] = row["summary"]["paired_cases"]
    result = {
        "protocol": QUALIFICATION, "status": "passed_local_qualification", "plan_schema": schema,
        "packages": {"candidate": digest, "parent": parent}, "route_counts": route_counts,
        "gates": gates, "recorded_contact": fire, "obstructions": 3,
        "spawn_cases": spawn_count, "preplant_cases": len(rotations["maps"]) * 4,
        "retake_cases": len(retakes["cases"]), "dust2_repeats": len(target), "mirage_stair_seconds": mirage,
        "route_peak_ms": route_peak, "cpu": cpu, "tactical_cases": tactical, "evidence_sha256": evidence,
    }

    if parent == fps_plan.CT_RAMP_REJOIN_SHA256:
        result["trial86"] = _trial86_coverage(report, read, manifest, members, schema, route_maps)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument("--mode", choices=("ablation", "ml-free", "tactical", "qualify"), required=True)
    args = parser.parse_args()
    if args.mode == "qualify":
        report = qualification(args.trial)
        save(args.trial / "qualification.json", report)
    elif args.output:
        report = prepare(args.trial, args.output, args.mode)
    else:
        parser.error("candidate preparation requires an output directory")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
