"""Small navigation corrections for the reviewed v87 executable.

The caller verifies the complete baseline.  These edits use only the agent's
own pose, an observed friendly plant, and the existing public map atlas.  They
do not change navigation clearance, CPU limits, runtime pins, or deployment.
"""
from __future__ import annotations


SUPPORT_REDIRECT = '''
LOSS_REPAIR_NEVAIO = '3baf67d178b516b30fc11a6415d068d028451be5c1780eaca728546ec5f1b9af'


def _loss_repair_support_redirect(pos, previous_goal, center, radius, support):
    """Retain checked support/transit reattachment after a remote plant.

    A formation point can already be at A while the player remains far away.
    Replacing that goal with A's post-plant position must not remove the
    checked support/transit attachment needed by the same public corridor.
    The existing planner still checks every connector and honors its CPU budget.
    """
    return ((previous_goal is not None and dist2(previous_goal, center) > radius) or
            (support.get('planted') and dist3(pos, center) > radius + .5))


def _loss_repair_approach_ray(geometry, me, target, direction):
    """Validate the public lane now or just ahead, within optional work time.

    A bounded forecast can prepare a turn before the opening.  It never
    supplies movement: the existing route owns translation.  Exact eye and
    forecast keys make a successful static ray reusable only at that pose.
    """
    eye = (me['x'], me['y'], me['z'] + (.95 if me.get('crouch') else 1.62))
    checked = (target[0], target[1], target[2] + 1.64)
    lead = min(2.5, .4 * math.hypot(me.get('vx', 0.), me.get('vy', 0.)))
    forecast = (eye[0] + direction[0] * lead, eye[1] + direction[1] * lead, eye[2])
    key = (geometry.identity, eye, checked, forecast)
    previous = MEM.get('loss_repair_approach_ray')
    if previous and previous[0] == key:
        return previous[1]
    deadline = min(MEM.get('side_peek_deadline', 0.), process_time() + .002)
    if process_time() >= deadline:
        return False
    clear = not geometry.raycast(eye, checked)[0]
    if not clear and lead > .15:
        if process_time() >= deadline:
            return False
        # Do not forecast through a wall between the current and future eye.
        if not geometry.raycast(eye, forecast)[0]:
            if process_time() >= deadline:
                return False
            clear = not geometry.raycast(forecast, checked)[0]
    MEM['loss_repair_approach_ray'] = key, clear
    return clear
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
    # The old Nevaio departure band ended before a second opening farther down
    # the same public east corridor, and did not cover its westward route offset.
    # Keep the known A approach in view where its ray clears, then prepare the
    # final B retake separately.  None of these headings comes
    # from a hidden opponent or a recorded opponent position.
    source = _replace_once(
        source,
        """        ('defend', ('rotation',), (118., 120.6, 64.5, 68.9, -.15, .25), (0., -1.), (102., 90., 2.4)),
        ('defend', ('travel', 'rotation'), (118., 120.6, 64.5, 67.1, -.15, .25), None, (102., 90., 2.4)),""",
        """        ('defend', ('rotation', 'retake'), (116.8, 120.6, 32., 68.9, -.15, .25), (0., -1.), (102., 90., 2.4)),
        ('defend', ('travel', 'rotation'), (118., 120.6, 64.5, 67.1, -.15, .25), None, (102., 90., 2.4)),
        ('defend', ('retake',), (49., 70., 20., 24.8, -.15, .25), (-1., 0.), (52., 32., 0.)),""",
        "Nevaio exposed corridors",
    )

    # Three physics ticks apply yaw increments .05, .10, .15. Re-expressing a
    # translation at their middle heading keeps the original travel direction
    # while aiming; using the final heading introduces a turn-dependent drift.
    # Scope this correction and the ray guard to the changed Nevaio watches.
    start = source.index("def _watch_exposed_approach(observation, action):")
    end = source.index("\n\nDUEL_CROUCH_DELAY", start)
    watch = source[start:end]
    watch = _replace_once(watch, "        inside = xmin <= x <= xmax and ymin <= y <= ymax",
                          "        repaired_watch = geometry.identity == LOSS_REPAIR_NEVAIO and direction is not None\n"
                          "        movement_frame = .10 if repaired_watch else .15\n"
                          "        inside = xmin <= x <= xmax and ymin <= y <= ymax", "approach scope")
    watch = _replace_once(watch, "heading = yaw + .15 * old_rate",
                          "heading = yaw + movement_frame * old_rate", "approach movement frame")
    watch = _replace_once(watch, "delta = .15 * (old_rate - yaw_rate)",
                          "delta = movement_frame * (old_rate - yaw_rate)", "approach movement rotation")
    watch = _replace_once(watch, "        dx, dy = target[0] - x, target[1] - y",
                          "        if repaired_watch and not _loss_repair_approach_ray(geometry, me, target, direction):\n"
                          "            continue\n"
                          "        dx, dy = target[0] - x, target[1] - y", "approach public ray")
    source = source[:start] + watch + source[end:]

    # Reuse the already-authored warehouse heading at the existing Molo MP9
    # post.  Validate the ray from the actual settled pose and retain the old
    # near crossing within 43 degrees; rifle and AWP posts remain unchanged.
    source = _replace_once(
        source,
        """    primary = None
    if hold and rotating and not borgo_b and geometry.identity == BORGO_RIFLE_MAP:""",
        """    primary = None
    weapons = me.get('weapons') or ()
    if (not attacking and hold and geometry.identity == MOLO_AWP_GEOMETRY
            and site == MOLO_AWP_HOME and weapons and (weapons[0] or {}).get('id') == 'mp9'
            and me.get('active_slot') == 0 and dist3(pos, hold[0]) <= .9):
        checked = MOLO_RIFLE_HOLD[1]
        bearing = math.atan2(eye[1] - checked[1], checked[0] - eye[0])
        old_bearing = math.atan2(eye[1] - hold[1][1], hold[1][0] - eye[0])
        if (abs(wrap(bearing - old_bearing)) <= .75 and
                ((target == checked and state.get('target_eye') == eye) or
                 (process_time() < deadline and not geometry.raycast(eye, checked)[0]))):
            state['target'] = target = primary = checked
            state['target_eye'] = eye
            state.pop('covered', None)
            state.pop('covered_threat', None)
    if hold and rotating and not borgo_b and geometry.identity == BORGO_RIFLE_MAP:""",
        "Molo MP9 settled public heading",
    )
    return source.rstrip() + "\n\n" + SUPPORT_REDIRECT.lstrip()
