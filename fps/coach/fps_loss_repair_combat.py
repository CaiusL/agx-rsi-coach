"""Narrow combat repairs for the source-validated v87 candidate builder.

The caller validates the complete baseline hash. This transform also checks its
edit anchors so source drift cannot silently create a partial repair. It has no
filesystem, replay, or deployment dependency.
"""
from __future__ import annotations

import ast


BODY_TRACKING = '''
def _visible_body_drift(me, enemy, identity, tick, bearing, part, distance):
    """Predict one 20 Hz bearing step from three consistent visible samples.

    This only steers a non-firing action. The unchanged shot gate still measures
    the currently observed hit volume and predicts recoil at the fire tick.
    Require a settled observer and bounded, level target motion; never carry a
    prediction across lost visibility, identity/stance changes, or sample gaps.
    """
    point = tuple(enemy.get(axis, 0.) for axis in ('x', 'y', 'z'))
    origin = tuple(me.get(axis, 0.) for axis in ('x', 'y', 'z'))
    velocity = (me.get('vx', 0.), me.get('vy', 0.))
    values = point + origin + velocity + (bearing, distance)
    if (not all(type(value) in (int, float) and math.isfinite(value) for value in values)
            or type(tick) is not int or part not in ('chest', 'abdomen')
            or part not in (enemy.get('parts') or ()) or distance < 20.
            or not me.get('grounded') or me.get('blind_ticks')
            or me.get('ladder_id') or me.get('movement_mode') == 'ladder'
            or math.hypot(*velocity) > .50):
        MEM.pop('combat_body_track', None)
        return 0.
    key = (MEM.get('round'), identity, part, bool(me.get('crouch')), bool(enemy.get('crouch')))
    previous = MEM.get('combat_body_track')
    fresh = (key, tick, bearing, point, origin, 0., False, 0.)
    # Stance evaluation may call fight twice for the same observed pose.
    if (previous and previous[0] == key and previous[1] == tick
            and previous[3] == point and previous[4] == origin):
        return previous[7]
    MEM['combat_body_track'] = fresh
    if not previous or previous[0] != key or tick - previous[1] != 3:
        return 0.
    if (math.hypot(point[0] - previous[3][0], point[1] - previous[3][1]) > .50
            or abs(point[2] - previous[3][2]) > .10
            or math.hypot(origin[0] - previous[4][0], origin[1] - previous[4][1]) > .03
            or abs(origin[2] - previous[4][2]) > .03):
        return 0.
    step = wrap(bearing - previous[2])
    # Reject jumps rather than clipping them into a plausible prediction.
    if abs(step) > min(.012, math.atan2(.50, distance)):
        return 0.
    if previous[6] and (previous[5] * step <= 0. or abs(step - previous[5]) > .0015):
        return 0.
    lead = step if previous[6] else 0.
    MEM['combat_body_track'] = (key, tick, bearing, point, origin, step, True, lead)
    return lead


'''


def _replace_once(source: str, old: str, new: str, label: str) -> str:
    if source.count(old) != 1:
        raise ValueError("The audited v87 combat anchor changed: " + label)
    return source.replace(old, new, 1)


def _remove_velocity_veto(source: str) -> str:
    source = _replace_once(
        source,
        "        if side == 'attack':\n"
        "            fight_action = _settled_long_attack_shot(observation, me, enemy, fight_action, previous_hp)\n",
        "", "long attack veto call",
    )
    tree = ast.parse(source)
    definitions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                   and node.name == "_settled_long_attack_shot"]
    if len(definitions) != 1:
        raise ValueError("The audited v87 long attack veto definition changed")
    node = definitions[0]
    lines = source.splitlines(keepends=True)
    del lines[node.lineno - 1:node.end_lineno]
    return "".join(lines)


def transform(source: str) -> str:
    """Remove the ready-shot veto and add bounded visible-body steering.

    Input must be the already hash-validated v87 agent. Reapplication or a
    changed edit boundary fails closed; the original source is never mutated.
    """
    source = _remove_velocity_veto(source)
    source = _replace_once(source, "def fight(me, enemy):\n",
                           BODY_TRACKING.lstrip() + "def fight(me, enemy):\n", "fight entry")
    source = _replace_once(source, "    tracking_lead = 0.\n",
                           "    tracking_lead = 0.\n    body_tracking = part in ('chest', 'abdomen')\n",
                           "body aim selection")
    source = _replace_once(
        source,
        "                    tracking_lead = drift\n",
        "                    tracking_lead = drift\n                    body_tracking = False\n",
        "long head selection",
    )
    source = _replace_once(
        source,
        "                if not fallback:\n                    pitch_error, aligned = head_pitch_error, head_aligned\n",
        "                if not fallback:\n                    pitch_error, aligned = head_pitch_error, head_aligned\n"
        "                    body_tracking = False\n",
        "near head selection",
    )
    source = _replace_once(
        source,
        "    # Contact reached with a visible part but still 0 shots: the gate must\n",
        "    if body_tracking and profile and not conflict:\n"
        "        tracking_lead = _visible_body_drift(me, enemy, identity, tick, bearing, part, distance)\n"
        "    else:\n"
        "        MEM.pop('combat_body_track', None)\n"
        "    # Contact reached with a visible part but still 0 shots: the gate must\n",
        "body steering only",
    )
    source = _replace_once(
        source,
        "                   'combat_head_track', 'combat_head_attempt')\n",
        "                   'combat_head_track', 'combat_head_attempt', 'combat_body_track')\n",
        "stance memory snapshot",
    )
    source = _replace_once(
        source,
        "                  'bomb_rotation_route_seed', 'transition_threat'):\n",
        "                  'bomb_rotation_route_seed', 'transition_threat', 'combat_body_track'):\n",
        "round reset",
    )
    source = _replace_once(
        source,
        "    if not me.get('alive', True) or observation.get('phase') in ('post', 'finished'):\n",
        "    if not me.get('alive', True) or observation.get('phase') in ('post', 'finished'):\n"
        "        MEM.pop('combat_body_track', None)\n",
        "dead or ended reset",
    )
    source = _replace_once(
        source,
        "    contact_hold = _recent_contact_hold(me, observation, bomb_target, bomb_located)\n",
        "    MEM.pop('combat_body_track', None)\n"
        "    contact_hold = _recent_contact_hold(me, observation, bomb_target, bomb_located)\n",
        "occlusion reset",
    )
    compile(source, "agent.py", "exec")
    return source
