"""Measure the decisions made by an unchanged pair of FPS plan archives."""

from __future__ import annotations

import copy
import hashlib
import io
import json
import math
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

from coach import fps_engine_maps, fps_engine_sim, fps_plan, fps_plan_metrics
from coach.fps_live_budget import HELPERS, _load
from coach.fps_tactics import base_observation
from coach.gate_fps import action_error


SCHEMA = 2
RESET_SEED = 731391
START_TICK = 360
DEFUSE_REVEAL_TICK = START_TICK + 60 * 60
OPENING_ROLES = {
    "default_site": (("T", "carrier", 0, "plant"), ("T", "support", 2, "setup")),
    "expect_site": (("CT", "defender", 5, "setup"),),
}
BUY_OPTIONS = {
    "attack": ("t_primary", "t_fallback", "ak47", "galilar"),
    "defend": ("ct_primary", "ct_fallback", "m4a1", "mp9"),
}
WEAPON_PRICES = {"ak47": 2700, "galilar": 1800, "mac10": 1050, "m4a1": 2900, "mp9": 1250}
BUY_LEVERS = {"buy_style", "t_primary", "t_fallback", "ct_primary", "ct_fallback"}
ROTATION_LEVERS = {"ct_rotate_quiet_seconds", "ct_rotate_support_seconds"}
BUY_DEADLINE = 1860
ROTATION_CASES = (
    "quiet_covered", "quiet_uncovered", "quiet_coverage_leaves_at_departure",
    "other_site_loss", "teammate_stays_alive", "no_confirmed_loss", "local_contact_delays_support",
    "support_expires_in_contact",
)
ROTATION_OBJECTIVE_CASES = (
    "quiet_covered", "other_site_loss", "local_contact_delays_support", "support_contact_release",
)
ROTATION_DEFUSE_SECONDS = 5.
ROTATION_DECISION_SECONDS = .05
ROTATION_FUSE_SECONDS = 40.
LIMITS = (
    "Local controlled callbacks with an exact package on each arm. Site rollouts have no opponents. "
    "The chosen site is evaluated against the same map, seat and reset as the reference. "
    "Both CT opening arms face the same A and B planted-bomb reveals at a fixed tick. "
    "Each reveal starts from that arm's settled opening endpoint and replays the same own-observation prefix. "
    "Rotation decision probes hold the supplied own pose fixed and report commitment and movement commands; "
    "objective rotation probes apply the supplied movement simulator from the first emitted movement and time a "
    "closed-loop retake of the other site, including defuse work, after the same plant reveal on both arms. "
    "The declared fuse is enforced: work that would end after fuse expiry is not counted as a completed objective. "
    "Objective rotation outcomes depend on when the plant lands relative to the emitted route; a plant during a "
    "long leg is measured as-is and does not generalize to every plant tick. "
    "Retention scenarios carry no planted-bomb evidence, so they remain decision-only. "
    "Buy pairs assume spawn buy-region eligibility and compare legal purchases and retained cash. "
    "Cash, weapon and armor tradeoffs do not establish match gains. "
    "Fuse margins are measured against a declared simulator fuse, not an official round deadline."
)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _digest(value):
    return _sha(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())


def _load_policy(archive, folder):
    with ZipFile(io.BytesIO(archive)) as bundle:
        bundle.extractall(folder)
    original = {name: sys.modules.get(name) for name in set(HELPERS) | {path.stem for path in folder.glob('*.py')}}
    bytecode = sys.dont_write_bytecode
    try:
        return _load(folder)
    finally:
        sys.dont_write_bytecode = bytecode
        for name, module in original.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module


def _init(policy, seat, seed=RESET_SEED):
    policy.init({
        "contract_id": "rsi-fps-5.5", "seat": seat, "role": 0, "seed": seed,
        "weights_dir": str(Path(policy.__file__).parent),
    })


def _action(policy, obs):
    action = policy.act(copy.deepcopy(obs))
    problem = action_error(action)
    if problem or (not action and obs["phase"] == "live"):
        raise ValueError(problem or "Empty or faulted active callback")
    return action


class _OpeningProbe:
    def __init__(self, policy, sites, *, record_opening=False):
        self.policy = policy
        self.sites = {tuple(item["center"]): item["id"] for item in sites}
        self.emitted = None
        self.first_command = None
        self.last_me = None
        self.opening = [] if record_opening else None

    def __getattr__(self, name):
        return getattr(self.policy, name)

    def act(self, observation):
        action = _action(self.policy, observation)
        if self.opening is not None:
            self.opening.append(observation)
        self.last_me = observation["me"]
        state = self.policy.MEM.get("nav_site_watch") or {}
        site, _ = state.get("site") or ((), False)
        site = self.sites.get(site)
        goal = self.policy.MEM.get("goal")
        if self.emitted is None and site and goal is not None:
            self.emitted = {"site": site, "tick": observation["match_tick"], "navigation_goal": goal, "action": action}
        if self.first_command is None and site and (action.get("use") or _moves(action)):
            self.first_command = {"site": site, "tick": observation["match_tick"], "action": action}
        return action


def _objective_metrics(outcome, case):
    keys = (
        "status", "reason", "error", "arrived", "elapsed_s", "first_near_goal_s",
        "route_arrived", "route_arrival_s", "objective_completed", "objective_work_s", "max_consecutive_objective_work_s",
        "prompt_completion", "end_position", "end_distance_m", "reset_delta_m", "blocked_motion_s",
        "fuse_expired", "fuse_margin_s", "issues",
    )
    metrics = {key: outcome[key] for key in keys if key in outcome}
    start_distance = math.dist(case["start"], case["goal"])
    if "end_distance_m" in metrics and start_distance:
        metrics["progress_fraction"] = round(1 - metrics["end_distance_m"] / start_distance, 4)
    return metrics


def _opening_run(policy, world, lane, role, nav, *, fuse_seconds=ROTATION_FUSE_SECONDS):
    _init(policy, lane["seat"])
    probe = _OpeningProbe(policy, world.map["sites"], record_opening=role == "defender")
    outcome = nav.run_case(world, lane, probe)
    result = {
        "selected_site": lane["target"], "emitted_decision": probe.emitted,
        "first_objective_command": probe.first_command,
        "route_id": lane["id"], **_objective_metrics(outcome, lane),
    }
    if role != "defender":
        return result

    retakes = result["retakes"] = {}
    for site in world.map["sites"]:
        bomb_site = site["id"]
        if bomb_site not in ("A", "B"):
            continue
        reveal = {"bomb_site": bomb_site, "reveal_tick": DEFUSE_REVEAL_TICK}
        if not result.get("arrived") or result.get("error"):
            retakes[bomb_site] = {**reveal, "status": "not_run", "objective_completed": False,
                                  "reason": "Opening did not settle"}
            continue
        # Restart each continuation from the same legal inputs. A controller
        # can retain live planner generators that cannot be copied safely.
        _init(policy, lane["seat"])
        for obs in probe.opening:
            _action(policy, obs)
        start, goal = outcome["end_position"], site["center"]
        nodes, adjacency = nav.graph(world.map)
        waypoints, length = nav.route(nodes, adjacency, start, goal)
        followup = {
            **lane, "id": f"{lane['id']}:plant-{bomb_site}", "origin": "settled_opening",
            "start": start, "yaw": probe.last_me["yaw"], "start_tick": DEFUSE_REVEAL_TICK,
            "target": bomb_site, "goal": goal, "radius": site.get("radius", 4.),
            "mode": "retake", "waypoints": waypoints, "graph_distance_m": length,
            "has_kit": "hold_watch" not in lane, "fuse_ticks": int(fuse_seconds * 60),
        }
        defuse = nav.run_case(world, followup, _OpeningProbe(policy, world.map["sites"]))
        retakes[bomb_site] = {**reveal, "start": start, "yaw": followup["yaw"],
                             "fuse_seconds": fuse_seconds,
                             "fuse_margin_s": (defuse.get("fuse_margin_s")
                                               if defuse.get("status") == "measured" else None),
                             **_objective_metrics(defuse, followup)}
    return result


def _round_purchases(policy, side, plan, scenario):
    name, cash, armor, initial_primary, helmet, kit, phase, tick = scenario
    _init(policy, 0 if side == "attack" else 5)
    obs = base_observation(side)
    obs.pop("map")
    obs.update(seat=0 if side == "attack" else 5, phase=phase, buy_deadline_tick=BUY_DEADLINE)
    me = obs["me"]
    me.update(
        cash=cash, armor=armor, helmet=helmet, has_kit=kit, active_slot=int(initial_primary is None),
        weapons=[{"id": initial_primary, "ammo": 20} if initial_primary else None, {"id": "pistol"}, {"id": "knife"}],
    )
    primary_field, fallback_field, default_primary, default_fallback = BUY_OPTIONS[side]
    primary = plan.get(primary_field, default_primary)
    fallback = plan.get(fallback_field, default_fallback)
    primary_price, fallback_price = WEAPON_PRICES[primary], WEAPON_PRICES[fallback]
    style = plan["buy_style"]
    expected = None
    if phase in ("buy", "live") and tick <= BUY_DEADLINE:
        if style != "armor_pistol" and not initial_primary:
            if cash >= primary_price:
                expected = primary
            elif cash >= fallback_price + (0 if armor > 0 else 650):
                expected = fallback
        if expected is None:
            if armor < 50 and cash >= 650:
                expected = "armor"
            elif initial_primary and not helmet and cash >= 1000:
                expected = "helmet"
            elif initial_primary and side == "defend" and not kit and cash >= 400:
                expected = "defusekit"
    receipts = []
    errors = []
    for index in range(6):
        current_tick = tick + index * 3
        obs.update(round_tick=current_tick, match_tick=current_tick)
        try:
            action = _action(policy, obs)
            item = action.get("buy")
            if item in (None, "none"):
                continue
            prices = {
                primary: primary_price, fallback: fallback_price, "armor": 650,
                "helmet": 350 if me["armor"] == 100 else 1000,
                **({"defusekit": 400} if side == "defend" else {}),
            }
            price = prices.get(item)
            owned = (
                (item == "armor" and me["armor"] == 100) or
                (item == "helmet" and me["armor"] == 100 and me["helmet"]) or
                (item == "defusekit" and me["has_kit"])
            )
            if price is None or price > me["cash"] or current_tick > BUY_DEADLINE or owned:
                errors.append(f"Unexpected or illegal buy item {item!r} at tick {current_tick}")
                break
            receipts.append({"tick": current_tick, "item": item, "cost": price})
            me["cash"] -= price
            if item == "armor":
                me["armor"] = 100
            elif item == "helmet":
                me.update(armor=100, helmet=True)
            elif item == "defusekit":
                me["has_kit"] = True
            else:
                me["weapons"][0] = {"id": item, "ammo": 20}
                me["active_slot"] = 0
        except ValueError as exc:
            errors.append(str(exc))
            break
    first = receipts[0]["item"] if receipts else None
    if first != expected:
        errors.append(f"Intended first purchase {expected!r}, observed {first!r}")
    return {
        "buy_style": style, "intended_first_purchase": expected, "emitted_first_purchase": first,
        "primary_preference": primary, "fallback_preference": fallback,
        "receipts": receipts, "cash_remaining": me["cash"], "armor": me["armor"],
        "primary": (me["weapons"][0] or {}).get("id"), "helmet": me["helmet"], "has_kit": me["has_kit"],
        "errors": errors,
    }


def _buy_cases(policies, plans):
    rows = []
    for side, (_, _, primary, fallback) in BUY_OPTIONS.items():
        primary_price, fallback_price = WEAPON_PRICES[primary], WEAPON_PRICES[fallback]
        scenarios = (
            ("unaffordable", 649, 0, None, False, False, "buy", 3),
            ("armor_cash", 650, 0, None, False, False, "buy", 3),
            ("fallback_cash", fallback_price + 650, 0, None, False, False, "buy", 3),
            ("fallback_with_armor", fallback_price, 100, None, False, False, "buy", 3),
            ("primary_cash", primary_price, 0, None, False, False, "buy", 3),
            ("full_budget", 10000, 0, None, False, False, "buy", 3),
            ("owned_fallback", 10000, 80, fallback, False, False, "buy", 3),
            ("owned_equipped", 10000, 100, primary, True, True, "buy", 3),
            ("in_live_window", 10000, 0, None, False, False, "live", 900),
            ("at_deadline", 10000, 0, None, False, False, "live", BUY_DEADLINE),
            ("after_deadline", 10000, 0, None, False, False, "live", BUY_DEADLINE + 3),
        )
        for scenario in scenarios:
            name, cash, armor, weapon, helmet, kit, phase, tick = scenario
            result = {key: _round_purchases(policies[key], side, plan, scenario)
                      for key, plan in plans.items()}
            before, after = result["reference"], result["candidate"]
            rows.append({
                "id": f"{side}:{name}", "side": side, "start": {
                    "cash": cash, "armor": armor, "primary": weapon, "helmet": helmet, "kit": kit,
                    "phase": phase, "tick": tick, "buy_deadline_tick": BUY_DEADLINE, "region": "spawn",
                },
                **result,
                "decision_changed": before["emitted_first_purchase"] != after["emitted_first_purchase"],
                "cash_difference": after["cash_remaining"] - before["cash_remaining"],
            })
    return rows


def _rotation_fixture(scenario, plans, *, fuse_seconds=ROTATION_FUSE_SECONDS):
    quiet = [plan.get("ct_rotate_quiet_seconds", 18) * 60 for plan in plans.values()]
    support = [plan.get("ct_rotate_support_seconds", 5) * 60 for plan in plans.values()]
    loss_tick = START_TICK + 3 * 60
    end_tick = (START_TICK + max(quiet) + 4 * 60 if scenario.startswith("quiet_")
                else loss_tick + max(support) + 3 * 60)
    blind_until = None
    if scenario == "quiet_short_window":
        end_tick = START_TICK + min(quiet) + 57
    if scenario == "support_expires_in_contact":
        blind_until = loss_tick + max(support)
    elif scenario == "support_contact_release":
        # Let the 2-second local-contact guard elapse exactly at the
        # shorter support deadline. Both arms see the same allied loss.
        blind_until = loss_tick + min(support) - 2 * 60 + 3
    # One plant reveal, one second after the decision window closes on both
    # arms, so the measured retake follows the emitted commitment instead of
    # pre-empting the commitment probe itself.
    reveal_tick = None
    if scenario in ROTATION_OBJECTIVE_CASES:
        reveal_tick = end_tick + 60
    fuse_end_tick = (reveal_tick + int(fuse_seconds * 60)
                     if reveal_tick is not None else None)
    return {"loss_tick": loss_tick, "end_tick": end_tick, "blind_until": blind_until,
            "coverage_departure_tick": START_TICK + min(quiet), "fuse_seconds": fuse_seconds,
            "reveal_tick": reveal_tick, "fuse_end_tick": fuse_end_tick}


def _rotation_probe(policy, mapping, plan, scenario, nav, fixture, world=None):
    _init(policy, 5)
    home_id = plan["expect_site"]
    sites = {site["id"]: site for site in mapping["sites"]}
    other = "B" if home_id == "A" else "A"
    center = tuple(sites[home_id]["center"])
    hold = getattr(policy, "CT_HOLDS", {}).get(fps_engine_maps.fingerprint(mapping), {}).get(center)
    x, y, z = hold[0] if hold else center
    obs = base_observation("defend")
    obs.update(
        seat=5, map=nav.observation_map(mapping), bomb={"state": "held"},
        teammates=[{"seat": 6, "alive": scenario in ("quiet_covered", "quiet_short_window",
                                                     "quiet_coverage_leaves_at_departure"), "zone": home_id},
                   {"seat": 7, "alive": True, "zone": other}],
    )
    obs["me"].update(x=x, y=y, z=z, vz=0.)
    if hold:
        obs["me"]["yaw"] = math.atan2(y-hold[1][1], hold[1][0]-x)
    state = speed = None
    reset = [x, y, z]
    if world is not None:
        speed = world.mv.max_speed('m4a1')
        state = world.mv.PlayerState(x=x, y=y, z=z, yaw=obs["me"].get("yaw", 0.))
        world.advance(state, 0, speed, decisions=8)
        reset = [state.x, state.y, state.z]
        obs["me"].update({k: getattr(state, k) for k in (
            'x', 'y', 'z', 'vx', 'vy', 'vz', 'yaw', 'pitch', 'grounded', 'crouch', 'movement_mode', 'ladder_id')})
    reveal = fixture.get("reveal_tick")
    fuse_end = fixture.get("fuse_end_tick")
    objective = state is not None and reveal is not None
    goal = list(sites[other]["center"])
    end_tick = max(fixture["end_tick"], (fuse_end or 0) + 3 * 60) if objective else fixture["end_tick"]
    loss_tick = fixture["loss_tick"]
    saw_loss = scenario in ("other_site_loss", "local_contact_delays_support", "support_expires_in_contact",
                            "support_contact_release")
    committed = emitted_move = support_until = None
    errors = []
    moving = completed = expired = False
    first_near = None
    reveal_position = None
    reveal_yaw = None
    held = 0
    defuse_work = max_work = 0.
    tick = START_TICK
    for tick in range(START_TICK, end_tick + 1, 3):
        obs.update(round_tick=tick, match_tick=tick)
        if state is not None:
            obs["me"].update({k: getattr(state, k) for k in (
                'x', 'y', 'z', 'vx', 'vy', 'vz', 'yaw', 'pitch', 'grounded', 'crouch', 'movement_mode', 'ladder_id')})
        if scenario == "quiet_coverage_leaves_at_departure" and tick == fixture["coverage_departure_tick"]:
            obs["teammates"][0]["zone"] = "mid"
        if tick == loss_tick and saw_loss:
            obs["teammates"][1] = {"seat": 7, "alive": False}
        if tick == loss_tick and scenario == "no_confirmed_loss":
            obs["teammates"].pop()
            obs["sounds"] = [{"type": "fire", "direction": "right", "distance_band": "far"}]
        else:
            obs["sounds"] = []
        if scenario == "local_contact_delays_support" and tick == loss_tick:
            obs["visible"] = [{"seat": 0, "alive": True, "x": x + 2, "y": y, "z": z, "parts": ["chest"]}]
        else:
            obs["visible"] = []
        obs["me"]["blind_ticks"] = (max(0, fixture["blind_until"] - tick)
                                    if fixture["blind_until"] is not None and tick >= loss_tick else 0)
        if objective and tick >= reveal:
            obs["bomb"] = {"state": "planted", "position": goal, "site": other, "fuse_end_tick": fuse_end}
        else:
            obs["bomb"] = {"state": "held"}
        try:
            action = _action(policy, obs)
        except ValueError as exc:
            errors.append(str(exc))
            break
        obs.pop("map", None)
        memory = policy.MEM.get("ct_rotation") or {}
        support_until = memory.get("support_until", support_until)
        if committed is None and memory.get("target"):
            committed = {key: memory.get(key) for key in ("target", "reason", "committed_at", "planned_length_m", "quiet_since")}
        if emitted_move is None and committed is not None and _moves(action):
            emitted_move = {"tick": tick, "action": action}
            if not objective:
                break
            moving = True
        if not (objective and moving and state is not None):
            continue
        before = [state.x, state.y, state.z]
        distance = math.dist(before, goal)
        revealed = tick >= reveal
        if revealed and reveal_position is None:
            reveal_position = [round(state.x, 3), round(state.y, 3), round(state.z, 3)]
            reveal_yaw = round(state.yaw, 4)
        if revealed and fuse_end is not None and tick >= fuse_end:
            expired = True
            break
        task = (revealed and distance < 2.8 and state.grounded and action.get("use") == "defuse"
                and nav.objective_ready(world, state, {"mode": "retake", "target": other, "goal": goal}, False))
        if revealed and distance < 2.8 and first_near is None:
            first_near = tick - reveal
        for k in range(3):
            world.mover.step(state, action, speed, world.physics, tick=tick + k, objective_locked=task)
        held = held + 1 if task and math.hypot(state.vx, state.vy) <= .1 + 1e-9 else 0
        max_work = max(max_work, held)
        defuse_work = max(defuse_work, held * ROTATION_DECISION_SECONDS)
        if held * ROTATION_DECISION_SECONDS >= ROTATION_DEFUSE_SECONDS:
            completed = True
            break
    objective_result = None
    if objective:
        status = ("completed" if completed else "fuse_expired" if expired
                  else "retained" if committed is None and emitted_move is None else "not_completed")
        objective_result = {
            "status": status, "bomb_site": other, "reveal_tick": reveal, "fuse_end_tick": fuse_end,
            "fuse_seconds": fixture.get("fuse_seconds", ROTATION_FUSE_SECONDS), "objective_completed": bool(completed),
            "first_near_after_reveal_s": round(first_near / 60, 3) if first_near is not None else None,
            "defuse_work_s": round(defuse_work, 3), "max_consecutive_defuse_s": round(max_work * ROTATION_DECISION_SECONDS, 3),
            "fuse_margin_s": (round((fuse_end - (tick + 3)) / 60, 3) if completed
                              else round((fuse_end - tick) / 60, 3) if expired else None),
            "reveal_position": reveal_position, "reveal_yaw": reveal_yaw,
            "elapsed_after_reveal_s": (round((tick + (0 if expired else 3) - reveal) / 60, 3)
                                       if completed or expired else None),
            "end_position": ([round(state.x, 3), round(state.y, 3), round(state.z, 3)]
                             if state is not None else None),
            "end_distance_m": round(math.dist([state.x, state.y, state.z], goal), 3) if state is not None else None,
            "phase_s": {
                "pre_reveal_s": round((reveal - START_TICK) / 60, 3),
                "commit_latency_s": round((emitted_move["tick"] - START_TICK) / 60, 3) if emitted_move else None,
                "rotation_lead_s": round((reveal - emitted_move["tick"]) / 60, 3) if emitted_move else None,
                "travel_after_reveal_s": round(first_near / 60, 3) if first_near is not None else None,
                "defuse_work_s": round(defuse_work, 3),
            },
        }
    return {
        "home_site": home_id, "other_site": other, "own_reset": reset,
        "trigger": scenario, "observed_loss_tick": loss_tick if saw_loss else None,
        "support_until_tick": support_until, "commitment": committed, "movement_emitted": emitted_move,
        "objective": objective_result,
        "expected_guard_observed": _rotation_guard(scenario, committed, emitted_move, other, plan, fixture),
        "errors": errors,
    }


def _moves(action):
    return math.hypot(action.get("move_forward", 0), action.get("move_right", 0)) > .1


def _rotation_guard(scenario, commit, movement, other, plan, fixture):
    if scenario in ("quiet_uncovered", "quiet_coverage_leaves_at_departure", "teammate_stays_alive",
                    "no_confirmed_loss", "support_expires_in_contact"):
        return commit is None
    quiet_ticks = plan.get("ct_rotate_quiet_seconds", 18) * 60
    support_ticks = plan.get("ct_rotate_support_seconds", 5) * 60
    loss_tick = fixture["loss_tick"]
    min_delay = 2 * 60 if scenario == "local_contact_delays_support" else 0
    if scenario == "support_contact_release":
        min_delay = fixture["blind_until"] - 3 + 2 * 60 - loss_tick
        if min_delay >= support_ticks:
            return commit is None
    if scenario == "quiet_short_window" and START_TICK + quiet_ticks > fixture["end_tick"]:
        return commit is None
    short = scenario in ("quiet_short_window", "support_contact_release")
    if not commit:
        return short and movement is None
    # The short probe can end after a checked commitment and before the
    # first movement command. The full-window trials verify departure.
    if (not short and not movement) or commit["target"] != other or not commit["planned_length_m"]:
        return False
    tick = commit["committed_at"]
    if scenario in ("quiet_covered", "quiet_short_window"):
        return commit["reason"] == "quiet" and tick - commit["quiet_since"] >= quiet_ticks
    return commit["reason"] == "ally_down" and min_delay <= tick - loss_tick < support_ticks


def _rotation_cases(policies, plans, mapping, nav, lever, world=None, *, fuse_seconds=ROTATION_FUSE_SECONDS):
    decision_probe = {"ct_rotate_quiet_seconds": "quiet_short_window",
                      "ct_rotate_support_seconds": "support_contact_release"}.get(lever)
    scenarios = (*ROTATION_CASES, decision_probe) if decision_probe else ROTATION_CASES
    for scenario in scenarios:
        fixture = _rotation_fixture(scenario, plans, fuse_seconds=fuse_seconds)
        arms = {key: _rotation_probe(policy, mapping, plans[key], scenario, nav, fixture, world=world)
                for key, policy in policies.items()}
        changed = (scenario == decision_probe and bool(arms["reference"]["commitment"])
                   != bool(arms["candidate"]["commitment"]))
        if scenario == "quiet_covered" and lever == "ct_rotate_quiet_seconds":
            before, after = (arms[key]["commitment"] for key in ("reference", "candidate"))
            if before and after:
                delta = (after["committed_at"] - after["quiet_since"]
                         - before["committed_at"] + before["quiet_since"])
                planned = plans["candidate"][lever] - plans["reference"][lever]
                changed = abs(delta) >= 15 and delta * planned > 0
        measured = all((arms[key].get("objective") or {}).get("status") for key in policies)
        yield {"map_id": mapping["id"], "scenario": scenario, "fixture": fixture, **arms,
               "evidence_level": "L3" if measured else "L2", "decision_changed": changed}


def _opening_cases(policies, plans, lever, records, nav, env, *, delay_field=None, splits=("standard", "held_out"),
                   reset_seed=RESET_SEED, fuse_seconds=ROTATION_FUSE_SECONDS):
    openings, rotations = [], []
    for record in records:
        world = env.World(record)
        mapping = world.map
        lanes = {(case["side"], case["target"]): case for case in nav.scenarios(mapping) if case["origin"] == "spawn"}
        for side, role, seat, mode in OPENING_ROLES[lever]:
            origin = lanes[(side, "A")]
            # The existing held-out generator is keyed by route ID. Generate
            # the reset once and apply that identical pose/yaw to both sites.
            varied = nav.varied_resets(world, [origin], reset_seed)[0]
            for split, reset in (("standard", origin), ("held_out", varied)):
                if split not in splits:
                    continue
                treatments = {}
                for key, plan in plans.items():
                    lane = lanes[(side, plan[lever])]
                    case = {
                        **lane, "id": lane["id"] + (f"@reset-{reset_seed}" if split == "held_out" else ""),
                        "start": reset["start"], "yaw": reset["yaw"], "mode": mode, "seat": seat,
                        "carrying_bomb": role == "carrier",
                        "waypoints": [reset["start"], *lane["waypoints"][1:]] if lane["waypoints"] else [],
                    }
                    if role == "defender":
                        hold = getattr(policies[key], "CT_HOLDS", {}).get(world.identity, {}).get(tuple(case["goal"]))
                        if hold:
                            case = nav.ct_setup_case(case, hold)
                    treatments[key] = _opening_run(policies[key], world, case, role, nav,
                                                   fuse_seconds=fuse_seconds)
                declared = all((result["emitted_decision"] or {}).get("site") == result["selected_site"]
                               for result in treatments.values())
                commands = [treatments[key]["first_objective_command"] for key in ("reference", "candidate")]
                tick_delta = commands[1]["tick"] - commands[0]["tick"] if all(commands) else None
                delay_delta = plans["candidate"][delay_field] - plans["reference"][delay_field] if delay_field else 0
                openings.append({
                    "id": f"{mapping['id']}:{role}:{split}", "map_id": mapping["id"], "reset": split,
                    "position": reset["start"], "yaw": reset["yaw"], "role": role, "seat": seat,
                    **treatments, "departure_command_delta_ticks": tick_delta,
                    "decision_changed": declared and (plans["reference"][lever] != plans["candidate"][lever]
                        if not delay_delta else bool(tick_delta and tick_delta * delay_delta > 0)),
                })
        if lever == "expect_site":
            rotations.extend(_rotation_cases(policies, plans, mapping, nav, lever, world=world,
                                             fuse_seconds=fuse_seconds))
    return openings, rotations


def _objective_delta(rows):
    summary = fps_plan_metrics.summarize_pairs(rows)
    return fps_plan_metrics.gain(summary), summary


def evaluator_identity():
    """Stable identity for provenance-bound measured records."""
    files = [Path(__file__), Path(__file__).with_name("gate_fps.py"), Path(__file__).with_name("fps_tactics.py"),
             Path(__file__).with_name("fps_plan_metrics.py")]
    from coach import fps_engine_env as env, fps_full_navigation as nav
    files.extend(Path(module.__file__) for module in (env, nav, fps_engine_sim))
    return {"schema": SCHEMA, "reset_seed": RESET_SEED,
            "sha256": {file.name: _sha(file.read_bytes()) for file in files}}


def evaluate(reference_archive: bytes, candidate_archive: bytes, *, lever: str, fields=None, records=None,
             study=None, splits=("standard", "held_out"), reset_seed=RESET_SEED,
             retake_fuse_seconds=ROTATION_FUSE_SECONDS) -> dict:
    """Measure the actual changed decisions across exact verified ZIPs."""
    archives = {"reference": reference_archive, "candidate": candidate_archive}
    identities = {key: fps_plan.verify(archive, study=study) for key, archive in archives.items()}
    books = {key: fps_plan.read_book(archive, study=study) for key, archive in archives.items()}
    plans = {key: fps_plan.validate_book(book, study=study) for key, book in books.items()}
    selected_map_id = None
    if fps_plan.is_map_schema(identities["reference"]["schema"]):
        selected_map_id, changed = fps_plan.changed_map_fields(books["reference"], books["candidate"])
        plans = {key: plan["map_profiles"][selected_map_id] for key, plan in plans.items()}
    else:
        changed = (fps_plan.changed_lever(books["reference"], books["candidate"], study=study),)
    if tuple(fields or (lever,)) != changed or lever != changed[0]:
        raise ValueError("FPS plan evidence fields differ from the actual ZIP change")
    delay_field = next((field for field in changed if field in fps_plan.DEPARTURE_CHOICES), None)
    opening_field = ({"t_departure_delay_ticks": "default_site", "ct_departure_delay_ticks": "expect_site"}[delay_field]
                     if delay_field else lever)
    identity = {"packages": identities, "plans": plans, "maps": {}, "engine_archive_sha256": None}
    if selected_map_id:
        identity["selected_map_id"] = selected_map_id
    result = {
        "schema": SCHEMA, "lever": lever, "identity": identity, "ok": False,
        "gain": False, "cases": [], "rotations": [], "limits": LIMITS,
        "retake_fuse_seconds": retake_fuse_seconds,
    }
    identity["evaluator_sha256"] = evaluator_identity()["sha256"]
    try:
        from coach import fps_engine_env as env, fps_full_navigation as nav
        with tempfile.TemporaryDirectory(prefix="fps-plan-evidence-") as directory:
            policies = {key: _load_policy(archive, Path(directory) / key) for key, archive in archives.items()}
            if lever in BUY_LEVERS:
                rows, rotations = _buy_cases(policies, plans), []
            else:
                records = fps_engine_maps.maps() if records is None else list(records)
                if selected_map_id:
                    records = [record for record in records if record["map"]["id"] == selected_map_id]
                if not records:
                    raise ValueError("No verified public maps for the paired site trial")
                identity["engine_archive_sha256"] = fps_engine_sim.manifest()
                for record in records:
                    map_id = record["map"]["id"]
                    if map_id in identity["maps"] or fps_engine_maps.fingerprint(record["map"]) != record["map_sha256"]:
                        raise ValueError("Duplicated or unverified public map in paired site trial: " + map_id)
                    identity["maps"][map_id] = record["map_sha256"]
                if lever in ROTATION_LEVERS:
                    rows = []
                    rotations = []
                    for record in records:
                        world = env.World(record)
                        rotations.extend(_rotation_cases(policies, plans, record["map"], nav, lever, world=world,
                                                         fuse_seconds=retake_fuse_seconds))
                else:
                    rows, rotations = _opening_cases(policies, plans, opening_field, records, nav, env,
                                                     delay_field=delay_field, splits=splits, reset_seed=reset_seed,
                                                     fuse_seconds=retake_fuse_seconds)
    except (ImportError, OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        return {**result, "status": "unavailable", "reason": f"{type(exc).__name__}: {exc}"}

    identity["fixture_sha256"] = _digest({
        "reset_seed": reset_seed, "cases": [{k: v for k, v in row.items() if k not in (
            "reference", "candidate", "decision_changed", "cash_difference", "departure_command_delta_ticks"
        )} for row in rows],
        "rotation_cases": [{key: row[key] for key in ("map_id", "scenario", "fixture")} for row in rotations],
        "retake_reveal": ({"sites": ("A", "B"), "tick": DEFUSE_REVEAL_TICK,
                           "fuse_seconds": retake_fuse_seconds} if lever == "expect_site" else None),
    })
    errors = []
    for index, row in enumerate(rows + rotations):
        for key in policies:
            arm = row[key]
            if arm.get("errors") or arm.get("error"):
                errors.append({"case": row.get("id", row.get("scenario", index)), "arm": key,
                               "detail": arm.get("errors") or arm["error"]})
            for site, retake in arm.get("retakes", {}).items():
                if retake.get("error") or retake.get("status") == "unavailable":
                    errors.append({"case": f"{row['id']}:plant-{site}", "arm": key,
                                   "detail": retake.get("error") or retake.get("reason")})
    decisions = rotations if lever in ROTATION_LEVERS else rows
    changed = sum(row["decision_changed"] for row in decisions)
    paired = sum(
        all(row[key].get("status", "measured") == "measured" for key in policies) for row in decisions
    )
    objective_rows = opening_field in OPENING_ROLES
    local_gain, score = _objective_delta(rows)
    rotation_added, rotation_lost = [], []
    rotation_completed, rotation_failed, rotation_retained = [], [], []
    rotation_margins = {}
    for row in rotations:
        before = row["reference"].get("objective")
        after = row["candidate"].get("objective")
        if not before or not after:
            continue
        case_id = f"{row['map_id']}:{row['scenario']}"
        if after.get("objective_completed"):
            rotation_completed.append(case_id)
        elif after.get("status") == "retained":
            rotation_retained.append(case_id)
        else:
            rotation_failed.append(case_id)
        if before["objective_completed"] != after["objective_completed"]:
            (rotation_added if after["objective_completed"] else rotation_lost).append(case_id)
        elif before["objective_completed"] and None not in (before.get("fuse_margin_s"), after.get("fuse_margin_s")):
            rotation_margins[case_id] = round(after["fuse_margin_s"] - before["fuse_margin_s"], 3)
    rotation_objective = bool(rotation_completed or rotation_failed or rotation_retained)
    if rotation_added or rotation_lost:
        score["added_defuses_after_setup"] = list(score.get("added_defuses_after_setup") or []) + rotation_added
        score["lost_defuses_after_setup"] = list(score.get("lost_defuses_after_setup") or []) + rotation_lost
    if rotation_objective:
        score["rotation_outcomes"] = {
            "objective_cases": [f"{row['map_id']}:{row['scenario']}" for row in rotations
                                if row["reference"].get("objective")],
            "decision_only_cases": [f"{row['map_id']}:{row['scenario']}" for row in rotations
                                    if not row["reference"].get("objective")],
            "completed": rotation_completed, "failed": rotation_failed, "retained": rotation_retained,
            "added_defuses": rotation_added, "lost_defuses": rotation_lost,
            "fuse_margin_delta_s": rotation_margins,
            "median_fuse_margin_delta_s": fps_plan_metrics.median(rotation_margins.values()),
        }
        score["rotation_coverage"] = {
            "measured_pairs": sum(bool(row["reference"].get("objective")) for row in rotations),
            "decision_only_pairs": sum(not row["reference"].get("objective") for row in rotations),
            "required_pairs": len(rotations),
        }
    if objective_rows or rotation_added or rotation_lost:
        local_gain = fps_plan_metrics.gain(score)
    else:
        local_gain = False
    score["evidence_level"] = "L3" if objective_rows or rotation_objective else "L2"
    score["evidence_levels"] = {
        "L1_compatibility": "package integrity, protected members and legal actions",
        "L2_tactical": "emitted decisions, guards and commanded timing",
        "L3_local_objective": ("timed completion, defuse work and fuse margins" if objective_rows or rotation_objective
                               else "not measured by this lever"),
        "L4_contextual": "blocked: the supplied simulators omit opponent combat, damage and reactions",
        "L5_official": "not collected: hosted official evidence requires separately authorized operation",
    }
    if not objective_rows:
        decision_only = (len(rows) if lever in BUY_LEVERS else
                         sum(1 for row in rotations if not row["reference"].get("objective")))
        score["decision_only_cases"] = decision_only
        measured = len(rows) if lever in BUY_LEVERS else score.get("rotation_coverage", {}).get("measured_pairs", 0)
        score["coverage"] = {"measured_pairs": measured,
                             "not_run_pairs": 0, "unavailable_pairs": 0, "error_pairs": 0,
                             "required_pairs": len(rows if lever in BUY_LEVERS else rotations)}
    if delay_field:
        score["departure_command_delta_ticks"] = {row["id"]: row["departure_command_delta_ticks"] for row in rows}
    if lever in BUY_LEVERS:
        score["cash_delta_by_case"] = {row["id"]: row["cash_difference"] for row in rows if row["decision_changed"]}
    guard_failures = [
        f"{row['map_id']}:{row['scenario']}:{key}"
        for row in rotations for key in policies if not row[key]["expected_guard_observed"]
    ]
    score["rotation_guard_failures"] = guard_failures
    objective_losses = score.get("lost_completions", []) + score.get("lost_defuses_after_setup", [])
    expected_changes = len(rows) if opening_field in OPENING_ROLES else 1
    ok = bool(changed and changed >= expected_changes and paired == len(decisions) and not errors and not guard_failures)
    reason = "Paired callbacks emitted a different legal plan decision."
    if not ok:
        reason = "A paired measurement, emitted decision, rotation guard, or action check failed."
    elif objective_losses:
        reason = "Paired decisions were legal. A matched opening or retake lost completion."
        if selected_map_id or lever == "expect_site" or rotation_lost:
            ok = False
    return {
        **result, "status": "measured", "ok": ok, "gain": ok and local_gain, "reason": reason,
        "cases": rows, "rotations": rotations, "errors": errors,
        "admissible": bool(ok and fps_plan_metrics.admissible(score)) if objective_rows or rotation_objective else False,
        "evidence": {"level": score["evidence_level"], "levels": score["evidence_levels"],
                     "coverage": score.get("coverage"), "rotation_coverage": score.get("rotation_coverage")},
        "summary": {"paired_cases": paired, "decision_changes": changed, **score},
    }
