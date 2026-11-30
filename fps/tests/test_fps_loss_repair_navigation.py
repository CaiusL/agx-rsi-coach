"""Portable tests of generated navigation changes using public assets.

CALLER is an authored miniature test harness, not a submitted agent or a copy
of its functions. These tests exercise patch insertion, helper decisions,
static rays and command kinematics. They do not claim full-agent integration
or match outcomes. No downloaded submissions, match exports or new map
fixtures are needed; geometry comes from files already in this repository.
"""
from copy import deepcopy
import importlib.util
import json
import math
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from coach.fps_loss_repair_navigation import SUPPORT_REDIRECT, transform


ROOT = Path(__file__).resolve().parents[2]
CALLER = '''
APPROACH_WATCHES = {
    NEVAIO_MAP: (
        ('defend', ('rotation',), (118., 120.6, 64.5, 68.9, -.15, .25), (0., -1.), (102., 90., 2.4)),
        ('defend', ('travel', 'rotation'), (118., 120.6, 64.5, 67.1, -.15, .25), None, (102., 90., 2.4)),
    ),
    'synthetic-other': (
        ('defend', ('travel',), (0., 10., 0., 10., -1., 1.), (0., -1.), (3., 9., 0.)),
    ),
}


def route_for_goal(pos, site_center, site_radius, support, destination, action, side='attack'):
    if action.get('use'):
        return action
    goal_key = tuple(destination)
    if MEM.get('goal') != goal_key:
        if (side == 'attack' and (support.get('planted') or support.get('committed'))
                and MEM.get('goal') is not None and dist2(MEM['goal'], site_center) > site_radius):
            MEM['nav_support_redirect'] = goal_key
        else:
            MEM['nav_support_redirect'] = None
        MEM['goal'] = goal_key
    transit = MEM.get('nav_support_redirect') == goal_key
    return planner(pos, destination, ct_transit=transit)


def _watch_exposed_approach(observation, action):
    # Minimal caller contracts: tactical work precedes optional watch work.
    if observation.get('visible') or any(action.get(k) for k in ('use', 'fire', 'reload', 'jump', 'throw_state')):
        return action
    me, geometry = observation['me'], MEM['nav_geometry']
    x, y, z = me['x'], me['y'], me['z']
    watches = APPROACH_WATCHES.get(geometry.identity, ())
    for side, phases, bounds, direction, target in watches:
        if observation['side'] != side or observation['task'] not in phases or direction is None:
            continue
        xmin, xmax, ymin, ymax, zmin, zmax = bounds
        inside = xmin <= x <= xmax and ymin <= y <= ymax
        if not inside or not zmin <= z <= zmax:
            continue
        forward, right = action.get('move_forward', 0.), action.get('move_right', 0.)
        yaw, old_rate = me.get('yaw', 0.), action.get('yaw_rate', 0.)
        heading = yaw + .15 * old_rate
        world = (math.cos(heading) * forward + math.sin(heading) * right,
                 -math.sin(heading) * forward + math.cos(heading) * right)
        if sum(v * d for v, d in zip(world, direction)) <= 0.:
            continue
        dx, dy = target[0] - x, target[1] - y
        yaw_rate = clip(wrap(math.atan2(-dy, dx) - yaw) / .15, -1., 1.)
        delta = .15 * (old_rate - yaw_rate)
        scale = observation.get('speed_scale', 1.)
        return dict(action, yaw_rate=yaw_rate,
                    move_forward=scale * (forward * math.cos(delta) + right * math.sin(delta)),
                    move_right=scale * (-forward * math.sin(delta) + right * math.cos(delta)))
    return action


DUEL_CROUCH_DELAY = 0


def hold_target(site, pos, me, action, geometry, hold, *, attacking=False, alert=False):
    if alert or action.get('use') or action.get('fire'):
        return None
    state = MEM.setdefault('nav_site_watch', {})
    eye = (pos[0], pos[1], pos[2] + 1.62)
    target = state.get('target')
    deadline = MEM.get('side_peek_deadline', 0.)
    rotating, borgo_b = False, False
    primary = None
    if hold and rotating and not borgo_b and geometry.identity == BORGO_RIFLE_MAP:
        primary = hold[1]
    if primary is None:
        target = hold[1]
    return target
'''


@pytest.fixture(scope="module")
def public_maps():
    """Adapt tracked public landmarks to the tracked geometry-query helper.

    The kit has landmarks instead of the runtime observation's nav schema.
    Bind a synthetic nav shell to the *same* already-tracked mesh arrays.
    Only the test catalog's nav-shell fingerprint changes; mesh/map identity,
    geometry arrays and all production files remain unchanged. This fixture
    does not assert that its synthetic nav shell is a runtime observation.
    """
    spec = importlib.util.spec_from_file_location("loss_repair_public_geometry", ROOT / "fps/runtime/nav_geometry.py")
    geometry_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(geometry_module)
    path = ROOT / "fps/assets/navigation.npz"
    catalog = geometry_module._load(str(path), path.stat().st_size, path.stat().st_mtime_ns)
    result = {}
    for slug in ("nevaio", "molo"):
        kit = json.loads((ROOT / f"fps/agx-fps-kit/data/fps-{slug}.mapdata.json").read_text())
        landmarks = {row["id"]: tuple(row["position"]) for row in kit["landmarks"]}
        shell = {"id": kit["map_id"], "nav": {"edges": [], "nodes": [
            {"id": name, "position": list(pos)} for name, pos in landmarks.items()]}}
        metadata = deepcopy(catalog[0])
        metadata["maps"][kit["map_id"]]["nav_sha256"] = geometry_module.nav_fingerprint(shell)
        geometry = geometry_module.Geometry(shell, None, _catalog=(metadata, catalog[1]))
        assert geometry.ready
        assert geometry.identity == catalog[0]["maps"][kit["map_id"]]["map_sha256"]
        result[slug] = SimpleNamespace(geometry=geometry, landmarks=landmarks, kit=kit)
    return result


def make_policy(public_maps, *, corrected=True):
    """Run the actual transform against only the authored caller above."""
    molo = public_maps["molo"]
    warehouse = molo.landmarks["warehouse_s"]
    namespace = {
        "MEM": {"side_peek_deadline": 1., "nav_geometry": public_maps["nevaio"].geometry},
        "math": math, "process_time": lambda: 0., "dist2": lambda a, b: math.dist(a[:2], b[:2]),
        "dist3": math.dist, "clip": lambda value, low, high: max(low, min(high, value)),
        "wrap": lambda value: (value + math.pi) % (2. * math.pi) - math.pi,
        "NEVAIO_MAP": public_maps["nevaio"].geometry.identity,
        "MOLO_AWP_GEOMETRY": molo.geometry.identity, "MOLO_AWP_HOME": molo.landmarks["B"],
        "MOLO_RIFLE_HOLD": (molo.landmarks["office_door"], (*warehouse[:2], warehouse[2] + 1.64)),
        "BORGO_RIFLE_MAP": "synthetic-unrelated", "planner": lambda *args, **kw: kw,
    }
    # Helpers also stand alone, without any downloaded baseline source.
    exec(SUPPORT_REDIRECT, namespace)
    exec(transform(CALLER) if corrected else CALLER, namespace)
    return namespace


@pytest.fixture
def policy(public_maps):
    return make_policy(public_maps)


def observation(pos=(117.5, 44., 0.), *, yaw=math.pi / 2, task="rotation", **me):
    return {"side": "defend", "task": task, "visible": [],
            "me": {"x": pos[0], "y": pos[1], "z": pos[2], "yaw": yaw,
                   "vx": 0., "vy": -4., "crouch": False, **me}}


def three_tick_translation(yaw, action):
    """Three constant-speed command substeps; no engine or actor simulation."""
    x = y = 0.
    for _ in range(3):
        yaw += action.get("yaw_rate", 0.) * .05
        forward, right = action.get("move_forward", 0.), action.get("move_right", 0.)
        x += math.cos(yaw) * forward + math.sin(yaw) * right
        y += -math.sin(yaw) * forward + math.cos(yaw) * right
    return x, y


def unit(vector):
    return tuple(value / math.hypot(*vector) for value in vector)


@pytest.mark.parametrize("old_goal,own_pos,planted,expected", [
    ((1., 1., 0.), (30., 0., 0.), True, True),
    (None, (30., 0., 0.), True, True),
    ((1., 1., 0.), (1., 1., 0.), True, False),
    ((1., 1., 0.), (30., 0., 0.), False, False),
    ((20., 0., 0.), (1., 1., 0.), False, True),
    (None, (30., 0., 0.), False, False),
])
def test_redirect_uses_player_distance_and_observed_plant(policy, old_goal, own_pos, planted, expected):
    assert bool(policy["_loss_repair_support_redirect"](
        own_pos, old_goal, (0., 0., 0.), 4., {"planted": planted})) is expected


@pytest.mark.parametrize("previous", ["same-site", "cold"])
def test_injected_redirect_selects_existing_transit_attachment(public_maps, previous):
    nevaio = public_maps["nevaio"]
    center, gate = nevaio.landmarks["A"], nevaio.landmarks["ice_gate"]
    pos = (gate[0], gate[1] - 19., gate[2])
    destination = (center[0], center[1] + 9., center[2])
    # This checks the attachment selected by the patch, not a whole-agent
    # route rollout. The established ordinary/transit reaches are inputs.
    assert nevaio.geometry.clear(pos, gate)
    results = []
    for corrected in (False, True):
        p = make_policy(public_maps, corrected=corrected)
        p["MEM"]["goal"] = ((center[0] + 1., center[1] + 1., center[2])
                            if previous == "same-site" else None)

        def planner(start, goal, *, ct_transit):
            attached = math.dist(start, gate) <= (20. if ct_transit else 16.)
            return {"transit": ct_transit, "attached": attached, "goal": goal}

        p["planner"] = planner
        results.append(p["route_for_goal"](pos, center, 4., {"planted": True}, destination, {}))
    assert results[0]["attached"] is False and results[0]["transit"] is False
    assert results[1]["attached"] is True and results[1]["transit"] is True
    assert results[0]["goal"] == results[1]["goal"] == destination


def test_redirect_preserves_objective_action_and_defender_scope(policy):
    args = ((30., 0., 0.), (0., 0., 0.), 4., {"planted": True}, (0., 8., 0.))
    action = {"use": "plant", "weapon_slot": 0}
    assert policy["route_for_goal"](*args, action) is action
    assert "goal" not in policy["MEM"]
    assert policy["route_for_goal"](*args, {}, side="defend") == {"ct_transit": False}


@pytest.mark.parametrize("old_rate", [-1., -.3, 0., .4, 1.])
@pytest.mark.parametrize("scale", [1., .35])
def test_changed_watch_preserves_three_substep_world_direction(policy, old_rate, scale):
    obs = observation()
    obs["speed_scale"] = scale
    action = {"move_forward": .8, "move_right": .2, "yaw_rate": old_rate,
              "weapon_slot": 0, "crouch": False}
    after = policy["_watch_exposed_approach"](obs, action)
    assert after is not action
    before_motion = three_tick_translation(obs["me"]["yaw"], action)
    after_motion = three_tick_translation(obs["me"]["yaw"], after)
    assert unit(after_motion) == pytest.approx(unit(before_motion), abs=1e-12)
    ratio = math.hypot(*after_motion) / (scale * math.hypot(*before_motion))
    assert abs(ratio - 1.) < .00084
    assert after["weapon_slot"] == 0 and after["crouch"] is False
    assert action["yaw_rate"] == old_rate


@pytest.mark.parametrize("task", ["rotation", "retake"])
def test_changed_watch_uses_checked_public_lane(policy, task):
    obs = observation(task=task)
    action = {"move_forward": 1., "yaw_rate": 0.}
    after = policy["_watch_exposed_approach"](obs, action)
    assert after["yaw_rate"] > 0.
    assert not after.get("fire")


@pytest.mark.parametrize("control", ["use", "fire", "reload", "jump", "throw_state"])
def test_patch_insertion_leaves_caller_priority_before_optional_rays(policy, control):
    obs = observation()
    action = {"move_forward": 1., control: "defuse" if control == "use" else True}
    with patch.object(policy["MEM"]["nav_geometry"], "raycast", side_effect=AssertionError("priority")):
        assert policy["_watch_exposed_approach"](obs, action) is action


def test_changed_watch_skips_visible_contact_wrong_side_and_wrong_direction(policy):
    action = {"move_forward": 1., "yaw_rate": 0.}
    visible = observation()
    visible["visible"] = [{"seat": 1}]
    attacking = observation()
    attacking["side"] = "attack"
    northbound = observation(yaw=-math.pi / 2, vy=4.)
    for obs in (visible, attacking, northbound):
        assert policy["_watch_exposed_approach"](obs, action) is action


def test_final_b_retake_public_ray_keeps_requested_full_speed(policy):
    obs = observation((60., 22., 0.), yaw=math.pi, task="retake", vx=-4., vy=0.)
    action = {"move_forward": 1., "yaw_rate": 0., "weapon_slot": 0}
    after = policy["_watch_exposed_approach"](obs, action)
    assert after is not action
    assert math.hypot(after["move_forward"], after["move_right"]) == pytest.approx(1.)
    assert unit(three_tick_translation(math.pi, after)) == pytest.approx((-1., 0.), abs=1e-12)


def test_blocked_lane_does_not_steer(policy):
    action = {"move_forward": 1., "yaw_rate": 0.}
    assert policy["_watch_exposed_approach"](observation((117.5, 56., 0.)), action) is action


def test_forecast_checks_eye_path_and_future_lane_with_three_rays(policy):
    geometry = policy["MEM"]["nav_geometry"]
    obs = observation((117.5, 47.4, 0.))
    eye, future, target = (117.5, 47.4, 1.62), (117.5, 45.8, 1.62), (102., 90., 4.04)
    assert geometry.raycast(eye, target)[0]
    assert not geometry.raycast(eye, future)[0]
    assert not geometry.raycast(future, target)[0]
    with patch.object(geometry, "raycast", wraps=geometry.raycast) as rays:
        assert policy["_loss_repair_approach_ray"](geometry, obs["me"], (102., 90., 2.4), (0., -1.))
    assert rays.call_count == 3


def test_forecast_does_not_cross_a_blocked_eye_path(policy):
    blocked = SimpleNamespace(identity="synthetic", raycast=lambda a, b: (True, .5, None))
    with patch.object(blocked, "raycast", wraps=blocked.raycast) as rays:
        assert not policy["_loss_repair_approach_ray"](
            blocked, observation()["me"], (102., 90., 2.4), (0., -1.))
    assert rays.call_count == 2


def test_optional_ray_slice_stops_without_caching_unfinished_query(policy):
    geometry = policy["MEM"]["nav_geometry"]
    times = iter((0., 0., .003))
    policy["process_time"] = lambda: next(times)
    with patch.object(geometry, "raycast", wraps=geometry.raycast) as rays:
        assert not policy["_loss_repair_approach_ray"](
            geometry, observation((117.5, 47.4, 0.))["me"], (102., 90., 2.4), (0., -1.))
    assert rays.call_count == 1
    assert "loss_repair_approach_ray" not in policy["MEM"]


def test_exact_pose_cache_does_no_geometry_work_when_optional_budget_is_empty(policy):
    geometry = policy["MEM"]["nav_geometry"]
    me = observation()["me"]
    ray = policy["_loss_repair_approach_ray"]
    assert ray(geometry, me, (102., 90., 2.4), (0., -1.))
    policy["MEM"]["side_peek_deadline"] = 0.
    with patch.object(geometry, "raycast", side_effect=AssertionError("empty budget")):
        assert ray(geometry, me, (102., 90., 2.4), (0., -1.))
        assert not ray(geometry, {**me, "x": me["x"] + .01}, (102., 90., 2.4), (0., -1.))
        assert not ray(geometry, {**me, "crouch": True}, (102., 90., 2.4), (0., -1.))


def molo_hold_fixture(policy, public_maps):
    """Use public office/warehouse landmarks, not a submitted-agent hold."""
    molo = public_maps["molo"]
    pos = molo.landmarks["office_door"]
    old_watch = (pos[0] + 4., pos[1] - 8., pos[2] + 1.64)
    return molo.geometry, pos, (pos, old_watch), policy["MOLO_RIFLE_HOLD"][1]


def test_molo_injected_mp9_selection_uses_clear_actual_ray(policy, public_maps):
    geometry, pos, hold, target = molo_hold_fixture(policy, public_maps)
    me = {"weapons": [{"id": "mp9"}], "active_slot": 0}
    result = policy["hold_target"](policy["MOLO_AWP_HOME"], pos, me, {}, geometry, hold)
    assert result == target
    assert not geometry.raycast((*pos[:2], pos[2] + 1.62), target)[0]
    policy["MEM"]["side_peek_deadline"] = 0.
    with patch.object(geometry, "raycast", side_effect=AssertionError("empty budget")):
        assert policy["hold_target"](policy["MOLO_AWP_HOME"], pos, me, {}, geometry, hold) == target


@pytest.mark.parametrize("change", ["rifle", "pistol-slot", "distant", "too-wide", "blocked", "alert", "use"])
def test_molo_injected_selection_respects_scope_geometry_and_priorities(policy, public_maps, change):
    geometry, pos, hold, target = molo_hold_fixture(policy, public_maps)
    me, action = {"weapons": [{"id": "mp9"}], "active_slot": 0}, {}
    if change == "rifle":
        me["weapons"][0]["id"] = "m4a1"
    elif change == "pistol-slot":
        me["active_slot"] = 1
    elif change == "distant":
        pos = (pos[0] + 2., pos[1], pos[2])
    elif change == "too-wide":
        hold = (hold[0], (pos[0], pos[1] + 8., pos[2]))
    elif change == "blocked":
        geometry = SimpleNamespace(identity=geometry.identity, raycast=lambda a, b: (True, .5, None))
    elif change == "use":
        action["use"] = "defuse"
    result = policy["hold_target"](policy["MOLO_AWP_HOME"], pos, me, action, geometry, hold,
                                    alert=change == "alert")
    assert result != target


def test_other_map_movement_frame_is_unchanged(public_maps):
    obs = observation((5., 5., 0.), task="travel")
    action = {"move_forward": .8, "move_right": .2, "yaw_rate": .4}
    results = []
    for corrected in (False, True):
        p = make_policy(public_maps, corrected=corrected)
        p["MEM"]["nav_geometry"] = SimpleNamespace(identity="synthetic-other")
        results.append(p["_watch_exposed_approach"](obs, action))
    assert results[0] == results[1]


def test_changed_or_duplicate_patch_boundary_is_rejected():
    with pytest.raises(ValueError, match="boundary changed"):
        transform(CALLER.replace("and MEM.get('goal') is not None", "and False"))
    with pytest.raises(ValueError, match="boundary changed"):
        transform(CALLER + CALLER)
