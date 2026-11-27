import math
import unittest

from coach import fps_navigation_repair as repair


# A small caller reproducer keeps the two decision-order bugs executable without
# depending on ignored historical submissions or the simulator installation.
CALLER = '''
import math
MEM = {}
def clip(x, lo, hi): return max(lo, min(hi, x))
def wrap(x): return math.atan2(math.sin(x), math.cos(x))
def dist3(a, b): return math.dist(a, b)
def reset_round(obs):
    if MEM.get("round") == obs.get("round_index"): return
    MEM["round"] = obs.get("round_index")
    MEM["route"] = []
    MEM["goal"] = None
def escape_action(me): return {"move_right": 1}
def recover_navigation(me, pos, action): pass
def pathfind(pos, dest, *args): return [list(dest)]
def act(observation): return _act(observation)
def _act(observation):
    reset_round(observation)
    me = observation["me"]
    MEM["tick"] = observation["match_tick"]
    pos = (me["x"], me["y"], me["z"])
    side = observation.get("side", "attack")
    is_carrier = me.get("carrying_bomb", False)
    retaking = observation.get("retaking", False)
    bomb_located = observation.get("bomb_located", False)
    site_radius = 4.
    dest = observation.get("dest")
    holding = observation.get("holding", False)
    action = {}
    if MEM["tick"] < MEM.get("escape_until", 0) and not holding:
        action.update(escape_action(me))
        recover_navigation(me, pos, action)
        return action
    if dest:
        goal_key = tuple(round(v, 1) for v in dest)
        if MEM.get("goal") != goal_key or not MEM.get("route"):
            MEM["goal"] = goal_key
            MEM["route"] = pathfind(pos, dest)
        action.update(move_forward=1., move_right=0.)
        if is_carrier and dist3(pos, dest) < site_radius - .5:
            action.update(move_forward=0., move_right=0., use="plant")
        if retaking and bomb_located and dist3(pos, dest) < 2.5:
            action.update(move_forward=0., move_right=0., use="defuse")
    alert = MEM["tick"] < MEM.get("alert_until", 0)
    if not holding:
        recover_navigation(me, pos, action)
    if alert and MEM["tick"] >= MEM.get("escape_until", 0) and action.get("use") not in ("plant", "defuse"):
        action["move_forward"] = action["move_right"] = 0.
    return action
'''


def policy():
    namespace = {}
    exec(repair.apply(CALLER), namespace)
    return namespace


def observation(tick, pos=(0., 0., 0.), **values):
    return {"phase": "live", "match_tick": tick, "round_tick": tick, "round_index": 0,
            "me": dict(zip(("x", "y", "z"), pos), alive=True, grounded=True, yaw=0.),
            "dest": [10., 0., 0.], **values}


class NavigationRepairTests(unittest.TestCase):
    def test_real_alert_stop_never_accumulates_blocked_motion(self):
        p = policy();m = p["MEM"]
        m.update(round=0, goal=(10., 0., 0.), route=[[10., 0., 0.]], alert_until=300,
                 nav_progress={"tick": -100, "pos": (0., 0., 0.), "goal": (10., 0., 0.), "best": 10., "travel": 0.})
        for tick in range(0, 180, 3):
            action = p["act"](observation(tick))
            self.assertEqual(action["move_forward"], 0.)
        self.assertEqual(m.get("nav_recovery_events", 0), 0)
        self.assertFalse(m["nav_previous"]["moving"])
        self.assertIsNone(m["nav_progress"])

    def test_first_movement_after_a_long_intentional_hold_gets_a_fresh_window(self):
        p = policy();m = p["MEM"]
        m.update(round=0, goal=(10., 0., 0.), route=[[10., 0., 0.]], alert_until=300)
        p["act"](observation(297))
        action = p["act"](observation(300))
        self.assertEqual(action["move_forward"], 1.)
        self.assertEqual(m.get("nav_recovery_events", 0), 0)

    def test_stationary_failure_penalizes_a_directed_leg_and_replans_without_skipping(self):
        p = policy();m = p["MEM"]
        leg = ((0., 0., 0.), (10., 0., 0.))
        m.update(round=0, goal=(10., 0., 0.), route=[[10., 0., 0.], [10., 10., 0.]], nav_leg=leg)
        for tick in range(0, 36, 3):
            obs = observation(tick);m["tick"] = tick;action = {"move_forward": 1.}
            p["recover_navigation"](obs["me"], (0., 0., 0.), action)
            p["_nav_record"](obs, action)
        self.assertEqual(m["goal"], (10., 0., 0.))
        self.assertEqual(m["route"], [])
        self.assertIn(leg, m["blocked_edges"])
        self.assertNotIn((leg[1], leg[0]), m["blocked_edges"])
        self.assertNotIn("blocked_waypoints", m)
        self.assertEqual(m["nav_recovery_events"], 1)

    def test_looping_travel_does_not_count_as_route_advancement(self):
        p = policy();m = p["MEM"]
        m.update(round=0, goal=(10., 0., 0.), route=[[10., 0., 0.]],
                 nav_leg=((0., 0., 0.), (10., 0., 0.)))
        for index, tick in enumerate(range(0, 150, 3)):
            pos = (0., 1. if index % 2 else -1., 0.)
            obs = observation(tick, pos);m["tick"] = tick;action = {"move_forward": 1.}
            p["recover_navigation"](obs["me"], pos, action)
            p["_nav_record"](obs, action)
            if m.get("nav_recovery_events"):
                break
        self.assertEqual(m["nav_recovery_events"], 1)
        self.assertGreater(tick, 30)
        self.assertEqual(m.get("escape_until"), 0)
        self.assertEqual(action["move_forward"], 0.)

    def test_ordinary_route_progress_and_vertex_consumption_do_not_trigger_recovery(self):
        p = policy();m = p["MEM"]
        m.update(round=0, goal=(20., 0., 0.), route=[[10., 0., 0.], [20., 0., 0.]])
        for index, tick in enumerate(range(0, 150, 3)):
            pos = (index * .3, 0., 0.)
            if pos[0] >= 10.:
                m["route"] = [[20., 0., 0.]]
            obs = observation(tick, pos);m["tick"] = tick;action = {"move_forward": 1.}
            p["recover_navigation"](obs["me"], pos, action)
            p["_nav_record"](obs, action)
        self.assertEqual(m.get("nav_recovery_events", 0), 0)

    def test_goal_change_cancels_old_escape_before_early_return(self):
        p = policy();m = p["MEM"]
        m.update(round=0, goal=(10., 0., 0.), route=[[10., 0., 0.]],
                 escape_until=1000, escape_yaw=math.pi / 2)
        action = p["act"](observation(30, dest=[20., 0., 0.]))
        self.assertEqual(m["escape_until"], 0)
        self.assertEqual(m["goal"], (20., 0., 0.))
        self.assertEqual(m["route"], [[20., 0., 0.]])
        self.assertEqual(action["move_forward"], 1.)

    def test_in_range_objective_work_cancels_escape_and_is_preserved(self):
        for side, task in (("attack", "plant"), ("defend", "defuse")):
            p = policy();m = p["MEM"]
            m.update(round=0, goal=(10., 0., 0.), route=[[10., 0., 0.]],
                     escape_until=1000, escape_yaw=math.pi / 2)
            obs = observation(30, (9., 0., 0.), side=side, retaking=side == "defend", bomb_located=True)
            obs["me"]["carrying_bomb"] = side == "attack"
            action = p["act"](obs)
            self.assertEqual(action["use"], task)
            self.assertEqual(action["move_forward"], 0.)
            self.assertEqual(m["escape_until"], 0)
            self.assertIsNone(m["nav_progress"])

    def test_round_reset_clears_old_edge_penalties_and_command_history(self):
        p = policy();m = p["MEM"]
        m.update(round=0, blocked_edges={(1, 2): 1000}, nav_previous={"moving": True}, nav_recovery_events=4)
        p["reset_round"]({"round_index": 1})
        self.assertEqual(m["blocked_edges"], {})
        self.assertIsNone(m["nav_previous"])
        self.assertEqual(m["nav_recovery_events"], 0)

    def test_transform_is_idempotent_and_preserves_unrelated_function_source(self):
        source = CALLER + '\ndef fight(me, enemy):\n    # Preserve my firing policy.\n    return {"fire": False}\n'
        changed = repair.apply(source)
        self.assertIn('def fight(me, enemy):\n    # Preserve my firing policy.\n    return {"fire": False}', changed)
        self.assertEqual(repair.apply(changed), changed)


if __name__ == '__main__':
    unittest.main()
