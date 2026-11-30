"""Small navigation corrections for the reviewed v87 executable.

The caller verifies the complete baseline.  These edits use only the agent's
own pose, an observed friendly plant, and the existing public map atlas.  They
do not change navigation clearance, CPU limits, runtime pins, or deployment.
"""
from __future__ import annotations


# Retain checked support/transit reattachment after a remote plant and validate
# public approach lanes now or just ahead within optional work time.
SUPPORT_REDIRECT = '''
LOSS_REPAIR_NEVAIO = '3baf67d178b516b30fc11a6415d068d028451be5c1780eaca728546ec5f1b9af'


def _loss_repair_support_redirect(pos, previous_goal, center, radius, support):
    return ((previous_goal is not None and dist2(previous_goal, center) > radius) or
            (support.get('planted') and dist3(pos, center) > radius + .5))


def _loss_repair_approach_ray(geometry, me, target, direction):
    e = (me['x'], me['y'], me['z'] + (.95 if me.get('crouch') else 1.62))
    c = (target[0], target[1], target[2] + 1.64)
    l = min(2.5, .4 * math.hypot(me.get('vx', 0.), me.get('vy', 0.)))
    f = (e[0] + direction[0] * l, e[1] + direction[1] * l, e[2])
    k = (geometry.identity, e, c, f)
    p = MEM.get('loss_repair_approach_ray')
    if p and p[0] == k:
        return p[1]
    d = min(MEM.get('side_peek_deadline', 0.), process_time() + .002)
    if process_time() >= d:
        return False
    ok = not geometry.raycast(e, c)[0]
    if not ok and l > .15:
        if process_time() >= d:
            return False
        if not geometry.raycast(e, f)[0]:
            if process_time() >= d:
                return False
            ok = not geometry.raycast(f, c)[0]
    MEM['loss_repair_approach_ray'] = k, ok
    return ok
'''


def _replace_once(source: str, old: str, new: str, label: str) -> str:
    if source.count(old) != 1:
        raise ValueError("The audited v87 navigation boundary changed: " + label)
    return source.replace(old, new, 1)


def transform(source: str) -> str:
    """Apply bounded, public-geometry navigation fixes to audited source."""
    source = _replace_once(
        source,
        "                and MEM.get('goal') is not None and dist2(MEM['goal'], site_center) > site_radius):",
        "                and _loss_repair_support_redirect(pos, MEM.get('goal'), site_center, site_radius, support)):",
        "same-site post-plant redirect",
    )
    source = _replace_once(
        source,
        """        ('defend', ('rotation',), (118., 120.6, 64.5, 68.9, -.15, .25), (0., -1.), (102., 90., 2.4)),
        ('defend', ('travel', 'rotation'), (118., 120.6, 64.5, 67.1, -.15, .25), None, (102., 90., 2.4)),""",
        """        ('defend', ('rotation', 'retake'), (116.8, 120.6, 32., 68.9, -.15, .25), (0., -1.), (102., 90., 2.4)),
        ('defend', ('travel', 'rotation'), (118., 120.6, 64.5, 67.1, -.15, .25), None, (102., 90., 2.4)),
        ('defend', ('retake',), (49., 70., 20., 24.8, -.15, .25), (-1., 0.), (52., 32., 0.)),""",
        "Nevaio exposed corridors",
    )

    start = source.index("def _watch_exposed_approach(observation, action):")
    end = source.index("\n\nDUEL_CROUCH_DELAY", start)
    watch = source[start:end]
    watch = _replace_once(watch, "        inside = xmin <= x <= xmax and ymin <= y <= ymax",
                          "        _rw = geometry.identity == LOSS_REPAIR_NEVAIO and direction is not None\n"
                          "        _mf = .10 if _rw else .15\n"
                          "        inside = xmin <= x <= xmax and ymin <= y <= ymax", "approach scope")
    watch = _replace_once(watch, "heading = yaw + .15 * old_rate",
                          "heading = yaw + _mf * old_rate", "approach movement frame")
    watch = _replace_once(watch, "delta = .15 * (old_rate - yaw_rate)",
                          "delta = _mf * (old_rate - yaw_rate)", "approach movement rotation")
    watch = _replace_once(watch, "        dx, dy = target[0] - x, target[1] - y",
                          "        if _rw and not _loss_repair_approach_ray(geometry, me, target, direction):\n"
                          "            continue\n"
                          "        dx, dy = target[0] - x, target[1] - y", "approach public ray")
    source = source[:start] + watch + source[end:]

    source = _replace_once(
        source,
        """    primary = None
    if hold and rotating and not borgo_b and geometry.identity == BORGO_RIFLE_MAP:""",
        """    primary = None
    _w = me.get('weapons') or ()
    if (not attacking and hold and geometry.identity == MOLO_AWP_GEOMETRY and site == MOLO_AWP_HOME
            and _w and (_w[0] or {}).get('id') == 'mp9' and me.get('active_slot') == 0 and dist3(pos, hold[0]) <= .9):
        _c = MOLO_RIFLE_HOLD[1]
        if (abs(wrap(math.atan2(eye[1] - _c[1], _c[0] - eye[0]) - math.atan2(eye[1] - hold[1][1], hold[1][0] - eye[0]))) <= .75
                and ((target == _c and state.get('target_eye') == eye)
                     or (process_time() < deadline and not geometry.raycast(eye, _c)[0]))):
            state['target'] = target = primary = _c
            state['target_eye'] = eye
            state.pop('covered', None)
            state.pop('covered_threat', None)
    if hold and rotating and not borgo_b and geometry.identity == BORGO_RIFLE_MAP:""",
        "Molo MP9 settled public heading",
    )
    return source.rstrip() + "\n\n" + SUPPORT_REDIRECT.lstrip()
