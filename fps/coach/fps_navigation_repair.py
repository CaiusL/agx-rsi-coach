"""Apply the directly requested navigation recovery repair to a played policy.

This is a source transformation, not a replacement strategy or a release action.
The generated helpers have no dependency on the coach or its simulator.
"""
import ast


HELPERS = '''
def _nav_remaining(pos):
    route = MEM.get("route") or []
    if not route:
        return None
    return dist3(pos, route[0]) + sum(dist3(a, b) for a, b in zip(route, route[1:]))


def _nav_record(observation, action):
    # Observe the command after every combat/sound/objective override has run.
    me = observation.get("me") or {}
    if observation.get("phase") != "live" or not me.get("alive", True) or "x" not in me:
        MEM["nav_previous"] = None
        MEM["nav_progress"] = None
        MEM["nav_still"] = None
        return
    pos = (me.get("x", 0), me.get("y", 0), me.get("z", 0))
    moving = math.hypot(action.get("move_forward", 0), action.get("move_right", 0)) > .2
    if not moving or action.get("use") in ("plant", "defuse"):
        MEM["nav_progress"] = None
        MEM["nav_still"] = None
    route = MEM.get("route") or []
    leg = MEM.get("nav_leg")
    if not leg and route:
        leg = (pos, tuple(route[0]))
    MEM["nav_previous"] = {
        "tick": observation.get("match_tick", observation.get("round_tick", 0)),
        "pos": pos, "moving": moving, "use": action.get("use"),
        "goal": MEM.get("goal"), "leg": leg, "remaining": _nav_remaining(pos),
    }


def escape_action(me):
    error = wrap(MEM.get("escape_yaw", me.get("yaw", 0)) - me.get("yaw", 0))
    rate = clip(error / .15, -1, 1)
    # The physical camera turns before translation; use that returned yaw.
    relative = wrap(error - rate * .15)
    return {"yaw_rate": rate, "move_forward": .55 * math.cos(relative),
            "move_right": -.55 * math.sin(relative)}


def recover_navigation(me, pos, action):
    """Replan a failed connection using actual commands and route advancement.

    A real stop clears the movement window. Moving in a circle cannot keep it
    alive forever: only reducing the remaining route distance resets the timer.
    A failed connection is penalized, never bypassed by deleting its waypoint.
    """
    tick = MEM.get("tick", 0)
    moving = math.hypot(action.get("move_forward", 0), action.get("move_right", 0)) > .2
    if not moving or action.get("use") in ("plant", "defuse"):
        MEM["nav_progress"] = None
        MEM["nav_still"] = None
        return
    if tick < MEM.get("escape_until", 0):
        if tick >= MEM.get("escape_flip_tick", tick + 1) and not MEM.get("escape_flipped"):
            if dist3(pos, MEM.get("escape_start_pos") or pos) < .15:
                MEM["escape_yaw"] = wrap(MEM.get("escape_yaw", 0) + math.pi)
            MEM["escape_flipped"] = True
        action.update(escape_action(me))
        return
    previous = MEM.get("nav_previous")
    remaining = _nav_remaining(pos)
    if (not previous or not previous.get("moving") or previous.get("use") in ("plant", "defuse")
            or previous.get("goal") != MEM.get("goal") or remaining is None
            or not 0 < tick - previous.get("tick", tick) <= 12):
        MEM["nav_progress"] = None
        MEM["nav_still"] = None
        return
    still = MEM.get("nav_still")
    if still is None or dist3(pos, still["pos"]) > .15:
        still = {"pos": pos, "tick": tick}
        MEM["nav_still"] = still
    recently_stationary = tick - still["tick"] >= 30
    window = MEM.get("nav_progress")
    if window is None or window.get("goal") != MEM.get("goal"):
        window = {"tick": previous["tick"], "pos": previous["pos"], "goal": MEM.get("goal"),
                  "best": previous.get("remaining") if previous.get("remaining") is not None else remaining,
                  "travel": 0., "leg": previous.get("leg")}
        MEM["nav_progress"] = window
    window["travel"] += dist3(pos, previous["pos"])
    if remaining < window["best"] - .3:
        MEM["nav_progress"] = {"tick": tick, "pos": pos, "goal": MEM.get("goal"),
                               "best": remaining, "travel": 0., "leg": previous.get("leg")}
        return
    elapsed = tick - window["tick"]
    stationary = recently_stationary or (dist3(pos, window["pos"]) < .25 and window["travel"] < .6)
    if not recently_stationary and elapsed < (30 if stationary else 120):
        return
    leg = MEM.get("nav_leg") or previous.get("leg") or window.get("leg")
    if leg and len(leg) == 2:
        key = (tuple(leg[0]), tuple(leg[1]))
        MEM.setdefault("blocked_edges", {})[key] = tick + 600
        MEM["nav_failed_leg"] = key
    MEM["route"] = []
    MEM["nav_leg"] = None
    MEM["peek"] = None
    MEM["nav_progress"] = None
    MEM["nav_still"] = None
    MEM["nav_recovery_events"] = MEM.get("nav_recovery_events", 0) + 1
    if stationary:
        turn = 1 if (MEM.get("seat", 0) + MEM["nav_recovery_events"]) % 2 else -1
        target = leg[1] if leg else pos
        bearing = math.atan2(-(target[1] - pos[1]), target[0] - pos[0])
        geometry = MEM.get("nav_geometry")
        step_retry = bool(me.get("grounded") and target[2] > pos[2] + .15 and geometry and geometry.ready)
        MEM["escape_yaw"] = wrap(bearing if step_retry else bearing + turn * math.pi / 2)
        MEM["escape_until"] = tick + 30
        MEM["escape_flip_tick"] = tick + 15
        MEM["escape_flipped"] = step_retry
        MEM["escape_start_pos"] = pos
        action.update(escape_action(me))
        if step_retry:
            action["jump"] = True
    else:
        MEM["escape_until"] = 0
        action["move_forward"] = action["move_right"] = 0.


def act(observation):
    try:
        action = _act(observation)
    except Exception:
        action = {}
    _nav_record(observation, action)
    return action
'''


GOAL_TRANSITION = '''
goal_key = tuple(round(v, 1) for v in dest) if dest else None
if MEM.get("goal") != goal_key:
    MEM["goal"] = goal_key
    MEM["route"] = []
    MEM["nav_leg"] = None
    MEM["nav_progress"] = None
    MEM["escape_until"] = 0
if dest and ((side == "attack" and is_carrier and dist3(pos, dest) < site_radius - .5)
             or (retaking and bomb_located and dist3(pos, dest) < 2.5)):
    MEM["escape_until"] = 0
'''

ROUND_RESET = '''
MEM["blocked_edges"] = {}
MEM["nav_previous"] = None
MEM["nav_progress"] = None
MEM["nav_still"] = None
MEM["nav_leg"] = None
MEM["nav_failed_leg"] = None
MEM["nav_recovery_events"] = 0
'''


def apply(source):
    """Patch existing recovery functions/callers and retain unrelated source."""
    tree = ast.parse(source)
    functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    if '_nav_record' in functions:
        return source
    required = {'act', '_act', 'reset_round', 'recover_navigation', 'escape_action'}
    if required - functions.keys():
        raise ValueError('Navigation repair requires existing callers: ' + ', '.join(sorted(required - functions.keys())))
    replacements = {n.name: n for n in ast.parse(HELPERS).body}
    reset = functions['reset_round']
    reset.body.extend(ast.parse(ROUND_RESET).body)
    caller = functions['_act']
    escape = next((i for i, n in enumerate(caller.body) if isinstance(n, ast.If)
                   and any(isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id == 'escape_action'
                           for c in ast.walk(n))), None)
    if escape is None:
        raise ValueError('Navigation escape caller was not found')
    caller.body[escape:escape] = ast.parse(GOAL_TRANSITION).body
    # The final active-alert override must run before recovery evaluates motion.
    recovery = next((i for i, n in enumerate(caller.body) if isinstance(n, ast.If)
                     and isinstance(n.test, ast.UnaryOp) and isinstance(n.test.operand, ast.Name)
                     and n.test.operand.id == 'holding' and any(isinstance(c, ast.Call)
                         and isinstance(c.func, ast.Name) and c.func.id == 'recover_navigation' for c in ast.walk(n))), None)
    if recovery is None or recovery + 1 >= len(caller.body):
        raise ValueError('Final recovery/alert caller ordering was not found')
    recovery_node = caller.body.pop(recovery)
    alert = caller.body[recovery]
    if not isinstance(alert, ast.If) or not any(isinstance(c, ast.Name) and c.id == 'alert' for c in ast.walk(alert.test)):
        raise ValueError('Recovery is not adjacent to its final alert override')
    caller.body.insert(recovery + 1, recovery_node)
    replacements.update(reset_round=reset, _act=caller)
    edits = []
    for name, node in replacements.items():
        old = functions.get(name)
        if old is not None:
            edits.append((old.lineno - 1, old.end_lineno, ast.unparse(node) + '\n'))
    lines = source.splitlines(keepends=True)
    for start, end, text in sorted(edits, reverse=True):
        lines[start:end] = [text]
    additions = [n for name, n in replacements.items() if name not in functions]
    result = ''.join(lines).rstrip() + '\n\n' + '\n\n'.join(ast.unparse(n) for n in additions) + '\n'
    compile(result, 'agent.py', 'exec')
    return result
