"""Narrow combat repairs for the source-validated v87 candidate builder.

The caller validates the complete baseline hash. This transform also checks its
edit anchors so source drift cannot silently create a partial repair. It has no
filesystem, replay, or deployment dependency.
"""
from __future__ import annotations

import ast


# Predict one 20 Hz bearing step from three consistent visible samples (non-firing
# steering only; unchanged shot gate still measures observed hit volume).
BODY_TRACKING = '''
def _visible_body_drift(me, enemy, identity, tick, bearing, part, distance):
    p = (enemy.get('x', 0.), enemy.get('y', 0.), enemy.get('z', 0.))
    o = (me.get('x', 0.), me.get('y', 0.), me.get('z', 0.))
    v = (me.get('vx', 0.), me.get('vy', 0.))
    if (not all(type(x) in (int, float) and math.isfinite(x) for x in p + o + v + (bearing, distance))
            or type(tick) is not int or part not in ('chest', 'abdomen')
            or part not in (enemy.get('parts') or ()) or distance < 20.
            or not me.get('grounded') or me.get('blind_ticks')
            or me.get('ladder_id') or me.get('movement_mode') == 'ladder'
            or math.hypot(*v) > .50):
        MEM.pop('combat_body_track', None)
        return 0.
    k = (MEM.get('round'), identity, part, bool(me.get('crouch')), bool(enemy.get('crouch')))
    q = MEM.get('combat_body_track')
    if q and q[0] == k and q[1] == tick and q[3] == p and q[4] == o:
        return q[7]
    MEM['combat_body_track'] = (k, tick, bearing, p, o, 0., False, 0.)
    if (not q or q[0] != k or tick - q[1] != 3
            or math.hypot(p[0] - q[3][0], p[1] - q[3][1]) > .50 or abs(p[2] - q[3][2]) > .10
            or math.hypot(o[0] - q[4][0], o[1] - q[4][1]) > .03 or abs(o[2] - q[4][2]) > .03):
        return 0.
    s = wrap(bearing - q[2])
    if abs(s) > min(.012, math.atan2(.50, distance)) or (q[6] and (q[5] * s <= 0. or abs(s - q[5]) > .0015)):
        return 0.
    d = s if q[6] else 0.
    MEM['combat_body_track'] = (k, tick, bearing, p, o, s, True, d)
    return d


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
