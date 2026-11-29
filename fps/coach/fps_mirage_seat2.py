"""Packaged-policy replay of the exact Mirage Seat 2 noncarrier reset."""

import argparse
from contextlib import contextmanager
from copy import copy, deepcopy
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from coach import fps_engine_maps, fps_engine_sim, fps_live_budget, fps_preservation_plan
from coach.fps_tactics import base_observation
from coach.public_match_data import sha

ROOT = fps_engine_sim.ROOT
FIXTURE = ROOT / "fps/tests/fixtures/fps_mirage_seat2_obstruction_v1.json"
POSITION_FIELDS = ("x", "y", "z")
STATE_FIELDS = POSITION_FIELDS + (
    "vx", "vy", "vz", "yaw", "pitch", "grounded", "crouch", "movement_mode", "ladder_id",
)
TIME_FIELDS = ("exit_15m_seconds", "site_enter_seconds")


def _hash_if_present(path):
    try:
        return sha(path)
    except OSError:
        return None


def _fixture():
    fixture = json.loads(FIXTURE.read_bytes())
    if fixture["schema"] != 1:
        raise ValueError("Unsupported Mirage Seat 2 fixture version")
    return fixture


def _map_path(fixture):
    return fps_engine_sim.DATA / "maps" / (fixture["map_id"] + ".json")


def _mapping(fixture):
    retained = json.loads(_map_path(fixture).read_bytes())
    mapping = retained["map"]
    if (
        retained["schema"] != 1
        or retained["map_sha256"] != fixture["map_sha256"]
        or fps_engine_maps.fingerprint(mapping) != fixture["map_sha256"]
        or mapping["id"] != fixture["map_id"]
    ):
        raise ValueError("Retained Mirage map checksum differs from the Seat 2 fixture")
    spawn = mapping["spawns"][fixture["spawn_team"]][fixture["spawn_index"]]
    objective = next(s for s in mapping["sites"] if s["id"] == fixture["objective"]["id"])
    if spawn != fixture["spawn"] or objective != fixture["objective"]:
        raise ValueError("Published Mirage spawn or objective differs from the Seat 2 fixture")
    return mapping


def replay_identity(package_path=None):
    """Identify all inputs, including when unavailable, without loading an agent."""
    inputs = {
        name: _hash_if_present(Path(__file__).with_name(name + ".py"))
        for name in (
            "fps_mirage_seat2", "fps_engine_maps", "fps_engine_sim", "fps_live_budget", "fps_preservation_plan",
            "fps_tactics", "gate_fps",
        )
    }
    identity = {
        "fixture_sha256": _hash_if_present(FIXTURE),
        "evaluator_sha256": hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest(),
        "simulator_manifest_sha256": _hash_if_present(fps_engine_sim.ENGINE / "install-manifest.json"),
        "scene_sha256": None,
        "map_sha256": None,
        "mesh_sha256": None,
        "fixture_plan_sha256": fps_preservation_plan.STRATEGY_SHA256,
    }
    try:
        identity["simulator_sha256"] = fps_engine_sim.manifest()
    except (OSError, KeyError, ValueError, TypeError):
        identity["simulator_sha256"] = None
    try:
        fixture = _fixture()
        identity["scene_sha256"] = _hash_if_present(_map_path(fixture))
        mapping = _mapping(fixture)
        identity["map_sha256"] = fixture["map_sha256"]
        positions = mapping["collision"][0]["positions"]
        identity["mesh_sha256"] = _hash_if_present(fps_engine_sim.DATA / "assets" / positions["path"])
    except (OSError, KeyError, ValueError, TypeError, IndexError, StopIteration):
        identity.update(map_sha256=None, mesh_sha256=None)
    if package_path is not None:
        path = Path(package_path)
        if path.is_dir():
            try:
                identity["package_members_sha256"] = fps_live_budget.package_identity(path)["sha256"]
            except OSError:
                identity["package_members_sha256"] = None
        else:
            identity["package_sha256"] = _hash_if_present(path)
    return identity


@contextmanager
def _package_folder(path, archive_bytes=None):
    if path.is_dir():
        yield path
        return
    data = path.read_bytes() if archive_bytes is None else archive_bytes
    with TemporaryDirectory(prefix="fps-mirage-seat2-") as folder, ZipFile(BytesIO(data)) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)) or any(
            Path(name).is_absolute() or ".." in Path(name).parts for name in names
        ):
            raise ValueError("Invalid packaged agent member paths")
        archive.extractall(folder)
        yield Path(folder)


@contextmanager
def _policy(folder):
    from coach.gate_fps import monitor_empty_errors

    # The test may share a process with another policy. Restore every bundled
    # top-level module afterwards, including helpers absent from older ZIPs.
    modules = set(fps_live_budget.HELPERS) | {p.stem for p in folder.glob("*.py")}
    previous = {name: sys.modules.pop(name) for name in modules if name in sys.modules}
    previous_path = list(sys.path)
    previous_bytecode = sys.dont_write_bytecode
    try:
        agent = fps_live_budget._load(folder)
        sys.path.insert(0, str(folder))
        monitor_empty_errors(agent)
        yield agent
    finally:
        for name in modules:
            sys.modules.pop(name, None)
        sys.modules.update(previous)
        sys.path[:] = previous_path
        sys.dont_write_bytecode = previous_bytecode


def _position(state):
    return (state.x, state.y, state.z)


def _project(direction, start, end):
    return (end[0] - start[0]) * direction[0] + (end[1] - start[1]) * direction[1]


class ApproachEpisodes:
    """Measure directed contacts using commands and an actor-free physics probe.

    Route telemetry describes each episode for diagnostics. It cannot split
    or merge attempts or determine whether the static hull corroborated one.
    """

    def __init__(self, mover, world, speed, interval, limits):
        self.mover = mover
        self.world = world
        self.speed = speed
        self.interval = interval
        self.limits = limits
        self.episodes = []
        self.active = None
        self.previous_blocked = None
        self.static_crossings = []

    def _matches(self, event, contact, direction):
        known = event["contact"]
        cosine = sum(a * b for a, b in zip(direction, event["direction"]))
        return (
            abs(known[2] - contact[2]) <= self.limits["floor_tolerance_m"]
            and math.dist(known[:2], contact[:2]) <= self.limits["contact_radius_m"]
            and cosine >= self.limits["direction_cosine_min"]
        )

    def _static_probe(self, state, direction, tick):
        # A deterministic short walk with the simulator's actual supported
        # player hull and step/drop behavior, with no transient player input.
        start = _position(state)
        for crouch in (state.crouch, not state.crouch):
            trial = copy(state)
            trial.vx = trial.vy = trial.vz = 0.0
            trial.yaw = math.atan2(-direction[1], direction[0])
            trial.last_jump = False
            trial.jump_buffer = 0.0
            action = {"move_forward": self.limits["static_probe_move_forward"], "crouch": crouch}
            for offset in range(self.limits["static_probe_ticks"]):
                self.mover.step(trial, action, self.speed, self.world, tick=tick + offset)
                if _project(direction, start, _position(trial)) >= self.limits["static_probe_passage_m"]:
                    return False
        return True

    @staticmethod
    def _leg(memory, position):
        selected = memory.get("nav_selected_leg")
        if isinstance(selected, dict):
            return {key: deepcopy(selected[key]) for key in ("start", "end", "edge") if key in selected}
        route = memory.get("route") or ()
        return {"start": position, "end": deepcopy(route[0]), "inferred": True} if route else None

    def step(self, before, after, action, tick, memory):
        start, end = _position(before), _position(after)
        forward, right = action.get("move_forward", 0), action.get("move_right", 0)
        magnitude = math.hypot(forward, right)
        if (
            magnitude <= self.limits["movement_min"] or not before.grounded
            or action.get("jump") or action.get("use", "none") != "none"
        ):
            self._disengage(tick)
            return
        yaw = before.yaw + action.get("yaw_rate", 0) * self.mover.p.yaw_rate * self.mover.p.dt * (self.interval + 1) / 2
        cosine, sine = math.cos(yaw), math.sin(yaw)
        direction = ((forward * cosine + right * sine) / magnitude, (-forward * sine + right * cosine) / magnitude)
        if (
            _project(direction, start, end) >= self.limits["max_progress_m"]
            or math.dist(start[:2], end[:2]) >= self.limits["max_translation_m"]
        ):
            self._disengage(tick)
            return
        if self.active and self._matches(self.active, start, direction):
            self.active["last_tick"] = tick
            return
        self.active = None
        previous = self.previous_blocked
        self.previous_blocked = {"tick": tick, "contact": start, "direction": direction}
        prior = next((event for event in self.static_crossings if self._matches(event, start, direction)), None)
        sustained = previous and tick - previous["tick"] == self.interval and self._matches(previous, start, direction)
        if not prior and not sustained:
            return
        static = prior is not None or self._static_probe(before, direction, tick)
        event = {
            "first_tick": previous["tick"] if sustained else tick,
            "last_tick": tick,
            "contact": start,
            "floor_m": start[2],
            "direction": direction,
            "selected_leg": self._leg(memory, start),
            "static": static,
            "renewed_static_attempt": prior is not None,
            "static_since_tick": prior["static_since_tick"] if prior else tick if static else None,
        }
        self.episodes.append(event)
        if event["static"] and prior is None:
            self.static_crossings.append(event)
        self.active = event

    def _disengage(self, tick):
        self.previous_blocked = None
        if self.active and tick - self.active["last_tick"] >= self.limits["disengage_decisions"] * self.interval:
            self.active = None


def _run(runtime, mapping, fixture, folder):
    from coach.gate_fps import action_error

    movement, mover, world = runtime
    spawn = fixture["spawn"]
    initial = spawn["position"]
    state = movement.PlayerState(**dict(zip(POSITION_FIELDS, initial)), yaw=spawn["yaw"])
    speed = movement.max_speed(fixture["me"]["weapons"][fixture["me"]["active_slot"]]["id"])
    physics_hz = fixture["physics_hz"]
    interval = physics_hz // fixture["decision_hz"]
    buy_ticks = fixture["buy_ticks"]
    last_tick = buy_ticks + physics_hz * fixture["live_seconds"]
    observation = base_observation(fixture["side"])
    observation["me"].update(deepcopy(fixture["me"]))
    observation.update(
        seat=fixture["seat_index"], side=fixture["side"], team=fixture["team"], map_id=mapping["id"],
        buy_deadline_tick=fixture["buy_deadline_tick"], bomb=deepcopy(fixture["bomb"]),
        map={key: value for key, value in mapping.items() if key != "render"},
    )
    objective = fixture["objective"]
    exited = entered = None
    closest_distance = math.dist(initial, objective["center"])
    closest_at = 0.0
    maximum = travel = 0.0
    jumps = callbacks = 0
    issues = []
    checkpoints = []
    reported_exclusions = []
    attempts = ApproachEpisodes(mover, world, speed, interval, fixture["approaches"])
    with _policy(folder) as agent:
        agent.init({
            "contract_id": fixture["contract_id"], "seat": fixture["seat_index"], "weights_dir": str(folder),
            "role": fixture["role"], "seed": fixture["seed"],
        })
        for tick in range(0, last_tick, interval):
            buy_phase = tick < buy_ticks
            observation.update(
                round_tick=tick, match_tick=tick, phase="buy" if buy_phase else "live",
                phase_remaining_ticks=(buy_ticks if buy_phase else fixture["live_end_tick"]) - tick,
            )
            observation["me"].update({field: getattr(state, field) for field in STATE_FIELDS})
            action = agent.act(deepcopy(observation))
            callbacks += 1
            error = action_error(action)
            if error:
                issues.append({"tick": tick, "error": error})
                action = {}
            observation.pop("map", None)
            if buy_phase:
                if action.get("buy") == "armor":
                    observation["me"].update(armor=100, cash=150)
                continue
            previous = copy(state)
            for offset in range(interval):
                mover.step(state, action, speed, world, tick=tick + offset)
            memory = getattr(agent, "MEM", {}) or {}
            attempts.step(previous, state, action, tick, memory)
            reported = memory.get("nav_last_exclusion")
            if isinstance(reported, dict) and (
                not reported_exclusions or reported != reported_exclusions[-1]["exclusion"]
            ):
                reported_exclusions.append({
                    "tick": tick, "position": _position(previous), "exclusion": deepcopy(reported),
                    "selected_leg": attempts._leg(memory, _position(previous)),
                })
            travel += math.dist(_position(previous)[:2], _position(state)[:2])
            maximum = max(maximum, math.dist(_position(state)[:2], initial[:2]))
            elapsed = (tick + interval - buy_ticks) / physics_hz
            if maximum > 15 and exited is None:
                exited = elapsed
            site_distance = math.dist(_position(state), objective["center"])
            if site_distance < closest_distance:
                closest_distance, closest_at = site_distance, elapsed
            if site_distance < objective["radius"] and entered is None:
                entered = elapsed
            jumps += bool(action.get("jump"))
            if elapsed.is_integer():
                checkpoints.append({
                    "seconds": elapsed, "position": _position(state),
                    "selected_leg": attempts._leg(memory, _position(previous)),
                })
        swallowed = agent._gate_empty_errors
    return {
        "exit_15m_seconds": exited,
        "site_enter_seconds": entered,
        "closest_site_distance_m": round(closest_distance, 3),
        "closest_site_seconds": closest_at,
        "renewed_static_attempts": sum(event["renewed_static_attempt"] for event in attempts.episodes),
        "approach_episodes": attempts.episodes,
        "reported_exclusions": reported_exclusions,
        "jump_requests": jumps,
        "callbacks": callbacks,
        "legal_action_errors": issues,
        "swallowed_errors": swallowed,
        "horizontal_path_m": travel,
        "max_spawn_horizontal_m": maximum,
        "final_position": _position(state),
        "checkpoints": checkpoints,
    }


def _runtime(fixture):
    mapping = _mapping(fixture)
    _, movement, mover, world = fps_engine_sim.runtime_map(mapping)
    return mapping, (movement, mover, world)


def check_controls():
    """Reproduce the expected measurements from each exact, unmodified ZIP."""
    fixture = _fixture()
    mapping, runtime = _runtime(fixture)
    runs = []
    for name, expected in fixture["controls"].items():
        archive = ROOT / expected["archive"]
        data = archive.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest != expected["sha256"]:
            raise ValueError(f"Mirage control {name} archive checksum differs")
        with _package_folder(archive, data) as folder:
            for repeat in range(1, fixture["repeats"] + 1):
                row = _run(runtime, mapping, fixture, folder)
                row.update(
                    control=name, repeat=repeat, package_sha256=digest,
                    ok=not row["legal_action_errors"] and not row["swallowed_errors"]
                    and all(row[key] == expected[key] for key in TIME_FIELDS),
                )
                runs.append(row)
    return {"ok": all(row["ok"] for row in runs), "identity": replay_identity(), "runs": runs}


def check_packaged_agent(path, *, package_sha256=None):
    """Replay a staged copy with the fixed A plan and retain the candidate identity."""
    path = Path(path).resolve()
    identity = replay_identity(path)
    if path.is_dir() and package_sha256 is not None:
        identity["package_sha256"] = package_sha256
    runs = []
    try:
        fixture = _fixture()
        mapping, runtime = _runtime(fixture)
        limits = fixture["acceptance"]
        data = path.read_bytes() if not path.is_dir() else None
        if data is not None:
            identity["package_sha256"] = hashlib.sha256(data).hexdigest()
        with _package_folder(path, data) as folder:
            before = fps_live_budget.package_identity(folder)["sha256"]
            identity["package_members_sha256"] = before
            identity["candidate_plan_sha256"] = sha(folder / "strategy.py")
            with fps_preservation_plan.workspace(folder) as replay:
                replay_members = fps_live_budget.package_identity(replay)["sha256"]
                identity["replay_members_sha256"] = replay_members
                for repeat in range(1, fixture["repeats"] + 1):
                    row = _run(runtime, mapping, fixture, replay)
                    row.update(
                        repeat=repeat,
                        ok=not row["legal_action_errors"] and not row["swallowed_errors"]
                        and all(row[key] is not None and row[key] <= bound for key, bound in limits.items()),
                    )
                    runs.append(row)
                if replay_members != fps_live_budget.package_identity(replay)["sha256"]:
                    raise ValueError("Packaged agent modified the staged replay inputs")
            if before != fps_live_budget.package_identity(folder)["sha256"]:
                raise ValueError("Packaged agent modified its replay inputs")
    except Exception as exc:
        return {"ok": False, "detail": f"{type(exc).__name__}: {exc}", "identity": identity, "runs": runs}
    detail = " | ".join(_run_detail(row) for row in runs)
    return {"ok": bool(runs) and all(row["ok"] for row in runs), "detail": detail, "identity": identity, "runs": runs}


def _run_detail(row):
    exit_time = row['exit_15m_seconds']
    entry = row['site_enter_seconds']
    exit_text = 'did not exit' if exit_time is None else f'exit={exit_time}s'
    entry_text = 'A not entered' if entry is None else f'A={entry}s'
    if entry is None and 'closest_site_distance_m' in row:
        entry_text += f" (closest {row['closest_site_distance_m']:.2f}m at {row['closest_site_seconds']:.2f}s)"
    return (f"repeat {row['repeat']} {exit_text} {entry_text} "
            f"renewed_static_attempts={row['renewed_static_attempts']} jumps={row['jump_requests']} "
            f"errors={len(row['legal_action_errors']) + len(row['swallowed_errors'])}")


def check_isolated_package(path):
    """Give the time-sliced planner the same fresh process as the standalone replay."""
    path = Path(path).resolve()
    try:
        done = subprocess.run([sys.executable, "-m", "coach.fps_mirage_seat2", str(path)],
                              cwd=ROOT, capture_output=True, text=True, timeout=40)
        verdict = json.loads(done.stdout)["candidate"]
        if type(verdict["ok"]) is not bool or done.returncode != int(not verdict["ok"]):
            raise ValueError("Inconsistent isolated replay verdict")
        return verdict
    except (OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "detail": f"Isolated Mirage replay failed: {exc}",
                "identity": replay_identity(path), "runs": []}


def check_fixed_map_plan(path, package_identity):
    """Run the exact plan archive in a fresh process with the fixed fixture."""
    from coach import fps_plan

    reference = fps_plan.plan_reference(package_identity.get('schema', fps_plan.MAP_SCHEMA))
    reference_sha = reference.identity["bundle_sha256"]
    expected = {**replay_identity(), "package_sha256": reference_sha}
    if package_identity["protected_sha256"] != reference.identity["protected_sha256"]:
        return {"ok": False, "detail": "Map plan changed the replay's protected files.",
                "identity": expected, "runs": []}
    # Per-decision time slices can alter the route. A prior pass for the same
    # bytes is not proof that these two protected repeats passed.
    verdict = check_isolated_package(path)
    current = {**verdict["identity"], "reference_package_sha256": reference_sha}
    expected["package_sha256"] = package_identity["bundle_sha256"]
    if any(current.get(key) != value for key, value in expected.items()):
        return {"ok": False, "detail": "Fresh Mirage replay inputs differ from the verified plan.",
                "identity": current, "runs": []}
    return {**verdict, "identity": current}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path, nargs="?")
    parser.add_argument("--controls", action="store_true")
    args = parser.parse_args()
    if not args.controls and args.package is None:
        parser.error("supply a package or --controls")
    result = {}
    if args.controls:
        result["controls"] = check_controls()
    if args.package and all(verdict["ok"] for verdict in result.values()):
        result["candidate"] = check_packaged_agent(args.package)
    print(json.dumps(result, indent=2, allow_nan=False))
    sys.exit(0 if all(verdict["ok"] for verdict in result.values()) else 1)
