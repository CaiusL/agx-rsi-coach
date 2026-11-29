"""Replay approved CT holds using the packaged controller on public geometry."""

import ast
import hashlib
import json
from pathlib import Path


CHECK = "fps_ct_hold_baseline"
FIXTURE = Path(__file__).resolve().parents[2] / "fps/tests/fixtures/fps_ct_hold_baseline_v1.json"
CURRENT_FIXTURE = FIXTURE.with_name("fps_ct_hold_baseline_v2.json")
SEAT = 7


def _fixture_path(reference_sha=None, schema=None):
    from coach import fps_plan

    if (schema == fps_plan.TACTICAL_SCHEMA
            or reference_sha in (fps_plan.CHECKED_DETOURS_SHA256, fps_plan.CT_RAMP_REJOIN_SHA256,
                                 fps_plan.ML_FREE_SHA256)
            or reference_sha and reference_sha == json.loads(CURRENT_FIXTURE.read_bytes())["reference_bundle_sha256"]):
        return CURRENT_FIXTURE
    return FIXTURE


def fixture(reference_sha=None, schema=None):
    data = json.loads(_fixture_path(reference_sha, schema).read_bytes())
    if data["schema"] != 1 or len(data["maps"]) != 5 or any(
            set(row["sites"]) != {"A", "B"} for row in data["maps"].values()):
        raise ValueError("Invalid approved CT hold fixture")
    return data


def anchors(reference_sha=None, schema=None):
    return {map_id: {site: (tuple(row["point"]), tuple(row["watch"]))
                     for site, row in table["sites"].items()}
            for map_id, table in fixture(reference_sha, schema)["maps"].items()}


def identity(reference_sha=None, schema=None):
    return {
        "fixture_sha256": hashlib.sha256(_fixture_path(reference_sha, schema).read_bytes()).hexdigest(),
        "evaluator_sha256": hashlib.sha256(b"".join(Path(__file__).with_name(name).read_bytes()
            for name in ("fps_ct_hold_baseline.py", "fps_full_navigation.py", "fps_engine_sim.py", "fps_tactics.py"))).hexdigest(),
    }


def check(folder, package_identity):
    from coach import fps_engine_env, fps_engine_maps, fps_engine_sim, fps_full_navigation as nav, fps_plan
    from coach.fps_live_budget import package_identity as directory_identity
    from coach.fps_mirage_seat2 import _package_folder, _policy

    proof = {"bundle_sha256": package_identity["bundle_sha256"]}
    results = []
    try:
        schema = package_identity['schema']
        reference = fps_plan.plan_reference(schema)
        reference_sha = reference.identity["bundle_sha256"]
        data = fixture(reference_sha, schema)
        proof.update(identity(reference_sha, schema), fixture_reference_package_sha256=data["reference_bundle_sha256"],
                     maps={map_id: row["sha256"] for map_id, row in data["maps"].items()})
        if package_identity["reference"]["bundle_sha256"] != reference_sha:
            raise ValueError("Candidate is based on a different pinned CT controller")
        protected = directory_identity(folder)["files"]
        protected.pop("strategy.py", None)
        if protected != reference.identity["protected_sha256"]:
            raise ValueError("Packaged CT controller differs from the approved gameplay files")
        expected = anchors(reference_sha, schema)
        proof["simulator_sha256"] = fps_engine_sim.manifest()
        records = {row["map"]["id"]: row for row in fps_engine_maps.maps()}
        wanted = {}
        for map_id, spec in data["maps"].items():
            record = records[map_id]
            if record["map_sha256"] != spec["sha256"] or fps_engine_maps.fingerprint(record["map"]) != spec["sha256"]:
                raise ValueError(f"CT hold map fingerprint differs for {map_id}")
            wanted[spec["sha256"]] = {tuple(site["center"]): expected[map_id][site["id"]]
                                      for site in record["map"]["sites"]}
        tree = ast.parse((folder / "agent.py").read_bytes())
        values = [ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                  and any(isinstance(target, ast.Name) and target.id == "CT_HOLDS" for target in node.targets)]
        if values != [wanted]:
            raise ValueError("Packaged CT hold positions or watch targets differ from the reviewed table")
        # The same approved strategy and protected files drive both fixtures.
        # Only the selectable site is overridden for these physical controls.
        with _package_folder(Path(reference_sha + ".zip"), reference.bundle) as control, _policy(control) as agent:
            for map_id, spec in data["maps"].items():
                world = fps_engine_env.World(records[map_id])
                cases = [case for case in nav.scenarios(world.map) if case["mode"] == "setup"]
                for split, resets in (("standard", cases), ("held_out", nav.varied_resets(
                        world, cases, data["held_out_reset_seed"]))):
                    for reset in resets:
                        site = reset["target"]
                        # Force only the site assignment. Agent code and movement assets
                        # are the actual package; map geometry and scoring stay in the harness.
                        agent.STRATEGY["map_profiles"][map_id]["expect_site"] = site
                        agent.init({"contract_id": "rsi-fps-5.5", "seat": SEAT, "role": 0,
                                    "seed": 419, "weights_dir": str(control)})
                        cap = spec["sites"][site]["setup_deadline_seconds"]
                        case = nav.ct_setup_case({**reset, "seat": SEAT, "max_setup_seconds": cap},
                                                 expected[map_id][site])
                        measured = nav.run_case(world, case, agent)
                        results.append({"map_id": map_id, "site": site, "split": split,
                                        "setup_s": measured.get("route_arrival_s"), "max_setup_s": cap,
                                        "first_in_hold_area_s": measured.get("first_near_goal_s"),
                                        "hold_readiness": measured.get("hold_readiness") or {},
                                        "ok": measured["arrived"] and not measured.get("error"),
                                        "error": measured.get("error") or measured.get("reason")})
    except (OSError, ImportError, ValueError, SyntaxError, TypeError, KeyError, RuntimeError) as exc:
        return {"ok": False, "detail": f"{type(exc).__name__}: {exc}", "identity": proof, "cases": results}
    missed = [f"{row['map_id']} {row['site']} {row['split']} ({describe_miss(row)})"
              for row in results if not row['ok']]
    detail = f"{len(results) - len(missed)}/20 fixed CT setups reached the reviewed hold and watch angle."
    if missed:
        detail += " Failed: " + ", ".join(missed)
    result = {"ok": len(results) == 20 and not missed, "detail": detail,
              "identity": {**proof, "reference_package_sha256": reference_sha}, "cases": results}
    return result


def describe_miss(row):
    if row.get('error'):
        return row['error']
    arrival = row['first_in_hold_area_s']
    deadline = row['max_setup_s']
    if arrival is None:
        return f"hold area never entered by {deadline:.2f} s"
    readiness = row['hold_readiness']
    settled = readiness.get('settled_position_s')
    if settled is None:
        return f"entered at {arrival:.2f} s, position never settled by {deadline:.2f} s"
    detail = f"entered at {arrival:.2f} s, feet settled at {settled:.2f} s, watch not ready by {deadline:.2f} s"
    if 'final_yaw_error_deg' in readiness:
        detail += f", final yaw error {readiness['final_yaw_error_deg']:.1f}°"
    if readiness.get('final_watch_ray_clear') is False:
        detail += ", watch ray blocked at final pose"
    return detail
