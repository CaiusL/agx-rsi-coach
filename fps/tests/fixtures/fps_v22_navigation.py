"""METHOD
Category: rules; search
Approach: One seat. The bomb carrier plants. An attacker without the bomb
hunts kills until it is planted. Defenders hold, then retake a planted bomb.
Data & training: Public match score. The coach rewrites strategy.py.
Direct author: Codex, navigation repair 2026-11-17, from played FPS v21.
Changes (movement and combat repair):
  - Shared floor-aware navigator using packaged, identity-bound public geometry.
  - Checked directed connections, stable goals and final-command recovery.
  - Bounded jump retry after observed obstruction on an upward route leg.
  - Timed persistent recovery, blocked-waypoint replanning and directed navigation.
  - Visible-part stance-aware aim and actual-shot weapon-specific burst control.
Earlier revisions:
  - Staggered departure: hold movement until round_tick >= 360 + (seat%5)*90.
  - Stuck-recovery is gated so it never fires during the intentional hold.
  - Per-seat lateral offset around the site center so seats fan out.
  - Carrier keeps a small offset so it still lands inside the site radius.
  - One-time jiggle peek (10 ticks, 2 direction reversals) then walk.
  - Fix engagement: fire when aligned, compensate recoil, reload when empty.
  - Fix aim: lower burst size, stronger recoil compensation, tighter aim gates.
  - Fix runtime: clip the FULL yaw/pitch rate (aim error + recoil compensation)
    so the sum can never leave [-1,1]. Previously the recoil term was added
    after the aim-error clip, letting yaw_rate exceed the legal bound and
    trip the gate's finite-bounds validation.
END
"""

import math

from strategy import STRATEGY
from nav_geometry import Geometry

MEM = {}

PRICES = {
    "armor": 650,
    "helmet": 1000,
    "defusekit": 400,
    "flashbang": 200,
    "smokegrenade": 300,
    "molotov": 400,
    "incgrenade": 500,
    "ak47": 2700,
    "m4a1": 2900,
    "galilar": 1800,
    "mac10": 1050,
    "mp9": 1250,
    "tec9": 500,
    "fiveseven": 500,
}

WISH = {
    "armor_pistol": ["armor"],
    "force_rifle": ["galilar", "mp9", "armor", "flashbang"],
    "smg_force": ["mac10", "mp9", "armor"],
    "full_rifle": ["ak47", "m4a1", "armor", "defusekit", "smokegrenade", "flashbang", "molotov", "incgrenade"],
}

SIDE_OK = {
    "galilar": "attack",
    "mac10": "attack",
    "tec9": "attack",
    "molotov": "attack",
    "ak47": "attack",
    "mp9": "defend",
    "fiveseven": "defend",
    "incgrenade": "defend",
    "m4a1": "defend",
    "defusekit": "defend",
}

# Per-seat lateral offset (meters) around the site center.
SEAT_OFFSETS = [
    (0.0, 0.0),
    (1.2, 0.8),
    (-1.2, 0.8),
    (0.8, -1.2),
    (-0.8, -1.2),
    (1.5, -0.5),
    (-1.5, 0.5),
    (0.5, 1.5),
    (-0.5, -1.5),
    (1.0, 1.0),
]

PEEK = {"out": 4, "back": 4, "max": 1, "turn": 0.6, "near": 6.0}
AIM = {"burst_max": 4, "burst_pause": 8, "yaw_gate": 0.12, "pitch_gate": 0.15, "stop_dist": 15.0}


def clip(value, low, high):
    return max(low, min(high, value))


def wrap(angle):
    while angle > math.pi:
        angle -= 2 * math.pi
    while angle < -math.pi:
        angle += 2 * math.pi
    return angle


def dist3(a, b):
    return math.sqrt((a[0]-b[0])**2 + (a[1]-b[1])**2 + (a[2]-b[2])**2)


def dist2(a, b):
    return math.sqrt((a[0]-b[0])**2 + (a[1]-b[1])**2)


def build_nav(map_obj):
    # Geometry is public, version-bound data shipped in the same submission.
    geometry = Geometry(map_obj or {}, MEM.get("weights_dir") or ".")
    MEM["nav_geometry"] = geometry
    MEM["nav_edge_clear"] = {}
    MEM["blocked_edges"] = {}
    MEM["nav_leg"] = None
    MEM["nav_graph_prechecked"] = False
    prepared = geometry.navigation() if geometry.ready else None
    if prepared is not None:
        MEM["nav_graph_prechecked"] = True
        return prepared
    nodes = []
    for original in (map_obj or {}).get("nav", {}).get("nodes", []):
        node = dict(original)
        p = list(node.get("position", [0, 0, 0]))
        if geometry.ready:
            z = geometry.floor(p[0], p[1], p[2], max_up=.6, max_down=1.5)
            if z is None:
                continue
            p[2] = z
        node["position"] = p
        nodes.append(node)
    by_id = {n["id"]: n for n in nodes}
    adj = {}
    for edge in (map_obj or {}).get("nav", {}).get("edges", []):
        a, b = edge.get("from"), edge.get("to")
        if edge.get("kind") == "ladder" or a not in by_id or b not in by_id:
            continue
        adj.setdefault(a, []).append(dict(edge))
        if edge.get("kind") == "walk":
            adj.setdefault(b, []).append({"from": b, "to": a, "kind": "walk"})
    # Public source adjacency is a hint. Nearby links are admitted only after
    # body/floor checks in pathfind, including their direction of traversal.
    if geometry.ready:
        buckets = {}
        for n in nodes:
            p = n["position"]
            buckets.setdefault((int(p[0]//5), int(p[1]//5)), []).append(n)
        for n in nodes:
            p = n["position"]
            cell = (int(p[0]//5), int(p[1]//5))
            linked = {e["to"] for e in adj.get(n["id"], [])}
            neighbors = []
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for other in buckets.get((cell[0]+dx, cell[1]+dy), []):
                        d = dist3(p, other["position"])
                        if other["id"] != n["id"] and other["id"] not in linked and d <= 5.:
                            neighbors.append((d, str(other["id"]), other["id"]))
            for _, _, target in sorted(neighbors)[:8]:
                adj.setdefault(n["id"], []).append({"from": n["id"], "to": target, "kind": "geometry_candidate"})
    return nodes, by_id, adj


def find_nearest_node(pos, nodes):
    if not nodes:
        return None
    best = None
    best_d = float('inf')
    for n in nodes:
        p = n.get("position", [0, 0, 0])
        d = dist3(pos, p)
        if d < best_d:
            best_d = d
            best = n
    return best


def _hint_pathfind(start_pos, end_pos, nodes, by_id, adj):
    import heapq

    def _segment_clear(a, b):
        boxes = (MEM.get('map') or {}).get('boxes') or []
        if not boxes:
            return True
        ax, ay, az = (a[0], a[1], a[2])
        bx, by, bz = (b[0], b[1], b[2])
        for box in boxes:
            cx, cy, cz = (box.get('x', 0), box.get('y', 0), box.get('z', 0))
            w, d, h = (box.get('w', 0), box.get('d', 0), box.get('h', 0))
            x_min, x_max = (cx - w / 2, cx + w / 2)
            y_min, y_max = (cy - d / 2, cy + d / 2)
            z_min, z_max = (cz, cz + h)

            # Check body height overlap relative to segment foot heights
            # The body extends from the foot height (z) to foot height + 1.8m
            seg_z_min = min(az, bz)
            seg_z_max = max(az, bz) + 1.8

            # If the vertical ranges don't overlap, no collision
            if seg_z_max <= z_min or seg_z_min >= z_max:
                continue

            # Horizontal slab test with expanded bounds for 0.3m clearance
            dx, dy = (bx - ax, by - ay)
            if dx == 0 and dy == 0:
                # Point check with expanded bounds
                x_min_e = x_min - 0.3
                x_max_e = x_max + 0.3
                y_min_e = y_min - 0.3
                y_max_e = y_max + 0.3
                if x_min_e < ax < x_max_e and y_min_e < ay < y_max_e:
                    return False
                continue

            p1, p2 = (-1, 1)
            t1 = 0.0
            t2 = 1.0

            # Use expanded bounds for the primary slab test
            x_min_e = x_min - 0.3
            x_max_e = x_max + 0.3
            y_min_e = y_min - 0.3
            y_max_e = y_max + 0.3

            if abs(dx) > 1e-06:
                inv = 1.0 / dx
                t1 = (x_min_e - ax) * inv
                t2 = (x_max_e - ax) * inv
                if t1 > t2:
                    t1, t2 = (t2, t1)
                p1 = max(p1, t1)
                p2 = min(p2, t2)
            else:
                # Parallel to X axis: check if the point is outside the expanded slab
                if ax < x_min_e or ax > x_max_e:
                    continue

            if abs(dy) > 1e-06:
                inv = 1.0 / dy
                t1 = (y_min_e - ay) * inv
                t2 = (y_max_e - ay) * inv
                if t1 > t2:
                    t1, t2 = (t2, t1)
                p1 = max(p1, t1)
                p2 = min(p2, t2)
            else:
                # Parallel to Y axis: check if the point is outside the expanded slab
                if ay < y_min_e or ay > y_max_e:
                    continue

            if p1 > p2 or p2 < 0 or p1 > 1:
                continue

            # If we reach here, the segment (with clearance) intersects the box horizontally,
            # and the body height overlaps the box vertically.
            return False

        return True

    if not nodes:
        return [list(end_pos)]

    tick = MEM.get("tick", 0)
    blocked = MEM.setdefault("blocked_waypoints", {})
    blocked = {key: until for key, until in blocked.items() if until > tick}
    MEM["blocked_waypoints"] = blocked

    # 1. Select start/goal nodes with visibility validation
    start_node = None
    best_sd = float('inf')
    for n in nodes:
        p = n.get("position", [0, 0, 0])
        d = dist3(start_pos, p)
        if d < best_sd:
            if _segment_clear(start_pos, p):
                start_node = n
                best_sd = d

    if not start_node:
        # Fallback to nearest if no clear connector exists
        start_node = find_nearest_node(start_pos, nodes)

    end_node = None
    best_ed = float('inf')
    for n in nodes:
        p = n.get("position", [0, 0, 0])
        d = dist3(end_pos, p)
        if d < best_ed:
            if _segment_clear(end_pos, p):
                end_node = n
                best_ed = d

    if not end_node:
        end_node = find_nearest_node(end_pos, nodes)

    if not start_node or not end_node:
        return []

    first, last = start_node["id"], end_node["id"]
    queue = [(0.0, 0, first)]
    serial = 0
    costs = {first: 0.0}
    parent = {}

    while queue:
        cost, _, here = heapq.heappop(queue)
        if cost != costs[here]:
            continue
        if here == last:
            break
        for edge in adj.get(here, []):
            there = edge["to"]
            if there not in by_id:
                continue
            p1 = by_id[here]["position"]
            p2 = by_id[there]["position"]
            w = dist3(p1, p2)
            if tuple(p2) in blocked:
                w += 1e6
            if MEM.get('blocked_edges', {}).get((tuple(p1), tuple(p2)), 0) > tick:
                w += 30.
            if not _segment_clear(p1, p2):
                w += 1e6
            new = cost + w
            if new < costs.get(there, float("inf")):
                costs[there] = new
                parent[there] = here
                serial += 1
                heapq.heappush(queue, (new, serial, there))

    if last not in costs:
        return []

    ids = [last]
    while ids[-1] != first:
        ids.append(parent[ids[-1]])
    ids.reverse()

    route = [list(start_pos)]
    for i in ids:
        route.append(list(by_id[i]["position"]))
    route.append(list(end_pos))

    return route


def pathfind(start_pos, end_pos, nodes, by_id, adj):
    geometry = MEM.get("nav_geometry")
    if not geometry or not geometry.ready:
        # Unknown map: retain public hint planning, without certifying clearance.
        return _hint_pathfind(start_pos, end_pos, nodes, by_id, adj)
    import heapq
    tick = MEM.get("tick", 0)
    blocked = {key: expiry for key, expiry in MEM.get("blocked_edges", {}).items() if expiry > tick}
    MEM["blocked_edges"] = blocked
    cache = MEM.setdefault("nav_edge_clear", {})
    def clear(a, b):
        key = (tuple(a), tuple(b))
        if key not in cache:
            cache[key] = geometry.clear(a, b)
        return cache[key]
    start, goal = list(start_pos), list(end_pos)
    for p in (start, goal):
        floor = geometry.floor(p[0], p[1], p[2], max_up=.6, max_down=1.5)
        if floor is None:
            return []
        p[2] = floor
    def avoided(a, b):
        # Recovery can fail on a compressed connection spanning several source
        # edges. Penalize that directed corridor as well as the exact pair.
        for (u, v), expiry in blocked.items():
            if (tuple(a), tuple(b)) == (u, v):
                return True
            dx, dy = v[0]-u[0], v[1]-u[1]
            size = dx*dx+dy*dy
            if size < .01:
                continue
            forward = (b[0]-a[0])*dx+(b[1]-a[1])*dy
            mid = [(a[i]+b[i])/2 for i in range(3)]
            t = ((mid[0]-u[0])*dx+(mid[1]-u[1])*dy)/size
            if forward > 0 and -.05 <= t <= 1.05 and abs(mid[2]-(u[2]+t*(v[2]-u[2]))) < .6:
                if math.hypot(mid[0]-u[0]-t*dx, mid[1]-u[1]-t*dy) < .5:
                    return True
        return False
    if clear(start, goal) and not avoided(start, goal):
        MEM["nav_plan_status"] = "geometry_direct"
        return [start, goal]
    if not nodes:
        return []
    def connectors(position):
        ordered = sorted(nodes, key=lambda n: dist3(position, n["position"]))
        accepted = []
        for n in ordered[:32]:
            distance = dist3(position, n["position"])
            if distance > 16.:
                break
            if clear(position, n["position"]):
                accepted.append((n["id"], distance + (30. if avoided(position, n["position"]) else 0.)))
                if len(accepted) >= 3:
                    break
        return accepted
    starts = connectors(start)
    # Goal connections must be checked in the direction the player traverses.
    goals = []
    for n in sorted(nodes, key=lambda n: dist3(goal, n["position"]))[:32]:
        distance = dist3(goal, n["position"])
        if distance > 16.:
            break
        if clear(n["position"], goal):
            goals.append((n["id"], distance + (30. if avoided(n["position"], goal) else 0.)))
            if len(goals) >= 3:
                break
    targets = dict(goals)
    if not starts or not targets:
        MEM["nav_plan_status"] = "no_supported_connector"
        return []
    queue = []
    costs = {}
    parents = {}
    serial = 0
    for key, cost in starts:
        costs[key] = cost
        parents[key] = None
        heapq.heappush(queue, (cost, serial, key))
        serial += 1
    best = float("inf")
    last = None
    while queue:
        cost, _, here = heapq.heappop(queue)
        if cost != costs[here]:
            continue
        if cost >= best:
            break
        if here in targets and cost + targets[here] < best:
            best, last = cost + targets[here], here
        a = by_id[here]["position"]
        for edge in adj.get(here, []):
            there = edge["to"]
            b = by_id[there]["position"]
            if not (MEM.get("nav_graph_prechecked") and edge.get("geometry_checked")) and not clear(a, b):
                continue
            penalty = 30. if avoided(a, b) else 0.
            value = cost + dist3(a, b) + penalty
            if value < costs.get(there, float("inf")):
                costs[there] = value
                parents[there] = here
                heapq.heappush(queue, (value, serial, there))
                serial += 1
    if last is None:
        MEM["nav_plan_status"] = "no_supported_route"
        return []
    ids = [last]
    while parents[ids[-1]] is not None:
        ids.append(parents[ids[-1]])
    ids.reverse()
    route = [start] + [list(by_id[key]["position"]) for key in ids] + [goal]
    # Follow the checked graph connections. A long shortcut across multiple
    # stair/floor transitions need not behave like those individual edges.
    result = route
    MEM["nav_plan_status"] = "geometry_graph"
    return result


def reset_round(obs):
    index = obs.get('round_index')
    if MEM.get('round') == index:
        return
    MEM['round'] = index
    MEM['attempted'] = set()
    MEM['stuck'] = 0
    MEM['last_pos'] = None
    MEM['route'] = []
    MEM['goal'] = None
    MEM['last_enemy'] = None
    MEM['last_enemy_tick'] = 0
    MEM['burst'] = 0
    MEM['burst_pause'] = 0
    MEM['peek_done'] = False
    MEM['peek'] = None
    MEM['peeked'] = set()
    MEM['departed'] = False
    MEM['progress_anchor'] = None
    MEM['progress_tick'] = 0
    MEM['escape_until'] = 0
    MEM['escapes'] = 0
    MEM['blocked_waypoints'] = {}
    MEM['combat_ammo'] = None
    MEM['actual_burst'] = 0
    MEM['burst_until'] = 0
    MEM['entry_points'] = {}
    MEM['previous_hp'] = None
    MEM['alert_until'] = 0
    MEM['sound_check_after'] = 0
    MEM['bomb_planted'] = False
    MEM['bomb_position'] = None
    MEM['bomb_searched_sites'] = set()
    MEM['blocked_edges'] = {}
    MEM['nav_previous'] = None
    MEM['nav_progress'] = None
    MEM['nav_still'] = None
    MEM['nav_leg'] = None
    MEM['nav_failed_leg'] = None
    MEM['nav_recovery_events'] = 0


def bomb_objective(observation, pos):
    """Search public sites or pursue a bomb position observed this round."""
    bomb = observation.get("bomb") or {}
    if observation.get("side") != "defend" or bomb.get("state") != "planted":
        return None, False
    if not MEM.get("bomb_planted"):
        MEM["bomb_planted"] = True
        MEM["route"] = []
        MEM["goal"] = None
        MEM["peek"] = None
        MEM["peek_done"] = True
        MEM["escape_until"] = 0
        MEM["alert_until"] = 0
        MEM["progress_anchor"] = None
        MEM["stuck"] = 0
    position = bomb.get("position")
    if isinstance(position, (list, tuple)) and len(position) >= 2:
        target = tuple(position[:3]) if len(position) >= 3 else (position[0], position[1], 0.)
        if all(isinstance(v, (int, float)) and math.isfinite(v) for v in target):
            MEM["bomb_position"] = target
    if MEM.get("bomb_position") is not None:
        return MEM["bomb_position"], True
    sites = (MEM.get("map") or {}).get("sites") or []
    choices = []
    searched = MEM.setdefault("bomb_searched_sites", set())
    for index, site in enumerate(sites):
        center = site.get("center")
        if not center or len(center) < 2:
            continue
        point = (center[0], center[1], center[2] if len(center) > 2 else 0.)
        distance = dist2(pos, point)
        if distance < max(1.5, site.get("radius", 4.) * .75) and abs(pos[2]-point[2]) < 1.5:
            searched.add(index)
        choices.append((distance, index, point))
    pending = [item for item in choices if item[1] not in searched]
    if not pending and choices:
        # A waypoint visit is not proof that a hidden bomb is absent. Continue
        # searching public sites; never manufacture a position or issue use.
        searched.clear()
        pending = sorted(choices, reverse=True)[:1]
    return (min(pending)[2], False) if pending else (None, False)


def owned(me):
    found = set()
    if (me.get("armor") or 0) > 0:
        found.add("armor")
    if me.get("helmet"):
        found.add("helmet")
    if me.get("has_kit"):
        found.add("defusekit")
    for weapon in me.get("weapons") or []:
        if isinstance(weapon, dict) and weapon.get("id"):
            found.add(weapon["id"])
    return found


def wish_list(side):
    # Full buys must not remain on an SMG merely because the old book forced it.
    primary = ["ak47", "galilar"] if side == "attack" else ["m4a1", "mp9"]
    if STRATEGY.get("buy_style") == "armor_pistol":
        return ["armor"]
    return primary + ["armor", "helmet"] + (["defusekit"] if side == "defend" else [])


def _in_buy(obs):
    if obs.get("phase") == "buy":
        return True
    if obs.get("phase") != "live":
        return False
    deadline = obs.get("buy_deadline_tick")
    tick = obs.get("match_tick")
    return deadline is not None and tick is not None and tick <= deadline


def buy(obs, me, side):
    if not _in_buy(obs):
        return None
    have = owned(me)
    cash = me.get("cash") or 0
    attempted = MEM.setdefault("attempted", set())
    primary = "ak47" if side == "attack" else "m4a1"
    fallback = "galilar" if side == "attack" else "mp9"
    guns = have & {"ak47", "m4a1", "galilar", "mac10", "mp9"}
    choices = []
    if not guns and STRATEGY.get("buy_style") != "armor_pistol":
        if cash >= PRICES[primary]:
            choices.append(primary)
        elif cash >= PRICES[fallback] + (0 if "armor" in have else PRICES["armor"]):
            choices.append(fallback)
    # Protection and a CT kit precede unused utility. Preserve an owned primary.
    if (me.get("armor") or 0) < 50:
        choices.append("armor")
    if guns:
        if not me.get("helmet"):
            choices.append("helmet")
        if side == "defend" and not me.get("has_kit"):
            choices.append("defusekit")
    for item in choices:
        if item in attempted or cash < PRICES[item]:
            continue
        attempted.add(item)
        return item
    return None


def get_site_center(obs, side, seat):
    map_obj = MEM.get("map")
    if not map_obj:
        return None
    sites = map_obj.get("sites", [])
    if not sites:
        return None
    if side == "attack":
        letter = STRATEGY.get("default_site", "A")
    else:
        letter = STRATEGY.get("expect_site", STRATEGY.get("default_site", "A"))
    idx = 0 if letter == "A" else 1
    if idx >= len(sites):
        idx = seat % len(sites)
    site = sites[idx]
    center = site.get("center")
    if center and len(center) >= 2:
        z = center[2] if len(center) > 2 else 0
        return (float(center[0]), float(center[1]), float(z))
    return None


def get_site_radius(obs, side, seat):
    map_obj = MEM.get("map")
    if not map_obj:
        return 4.0
    sites = map_obj.get("sites", [])
    if not sites:
        return 4.0
    if side == "attack":
        letter = STRATEGY.get("default_site", "A")
    else:
        letter = STRATEGY.get("expect_site", STRATEGY.get("default_site", "A"))
    idx = 0 if letter == "A" else 1
    if idx >= len(sites):
        idx = seat % len(sites)
    return sites[idx].get("radius", 4.0)


def _has_primary(me):
    weapons = me.get("weapons") or []
    return bool(weapons and weapons[0])


def nearest_enemy(me, visible):
    best = None
    best_dist = 1e9
    for enemy in visible:
        if "x" not in enemy or "y" not in enemy:
            continue
        d = math.hypot(enemy["x"] - me["x"], enemy["y"] - me["y"])
        if d < best_dist:
            best, best_dist = enemy, d
    return best


def fight(me, enemy):
    """Aim at a visible, stance-adjusted part; stay settled through cooldowns."""
    dx, dy = enemy["x"] - me["x"], enemy["y"] - me["y"]
    distance = max(.1, math.hypot(dx, dy))
    heights = {"head": 1.64, "chest": 1.18, "abdomen": .88}
    parts = enemy.get("parts")
    part = next((p for p in ("chest", "head", "abdomen") if p in (parts or [])), "chest")
    height = heights[part] * (.6 if enemy.get("crouch") else 1.)
    eye = .95 if me.get("crouch") else 1.62
    dz = enemy.get("z", 0) + height - me.get("z", 0) - eye
    slot = 0 if _has_primary(me) else 1
    weapons = me.get("weapons") or []
    gun = (weapons[slot] or {}) if slot < len(weapons) else {}
    punch = gun.get("aim_punch") or {}
    yaw_error = wrap(math.atan2(-dy, dx) - me.get("yaw", 0) - 2 * punch.get("yaw", 0))
    pitch_error = math.atan2(dz, distance) - me.get("pitch", 0) - 2 * punch.get("pitch", 0)
    radius = .10 if part == "head" else .23
    tolerance = math.atan2(radius, distance)
    aligned = abs(yaw_error) <= tolerance and abs(pitch_error) <= tolerance
    tick = MEM.get("tick", 0)
    ammo = gun.get("ammo", me.get("ammo", 0)) or 0
    identity = (gun.get("item_id", gun.get("id")), enemy.get("seat"))
    prior = MEM.get("combat_ammo")
    if prior and prior[0] == identity and ammo < prior[1]:
        MEM["actual_burst"] = MEM.get("actual_burst", 0) + prior[1] - ammo
    elif not prior or prior[0] != identity or ammo > prior[1]:
        MEM["actual_burst"] = 0
        MEM["burst_until"] = 0
    MEM["combat_ammo"] = (identity, ammo)
    semi = gun.get("id") in ("pistol", "usp", "tec9", "fiveseven")
    if not semi and MEM.get("actual_burst", 0) >= 4:
        MEM["burst_until"] = tick + 9
        MEM["actual_burst"] = 0
    conflict = bool(me.get("reload") or gun.get("reload_state") or
                    (gun.get("reload_until") or 0) > tick or
                    (me.get("switch_until") or 0) > tick or
                    me.get("active_slot", slot) != slot)
    trigger = not semi or not (gun.get("trigger_state") or {}).get("pressed")
    ready = not conflict and (gun.get("shot_ready") or 0) <= tick
    settled = math.hypot(me.get("vx", 0), me.get("vy", 0)) < .5
    fire = bool(aligned and settled and ready and trigger and ammo > 0 and
                tick >= MEM.get("burst_until", 0) and not me.get("blind_ticks") and
                (parts is None or any(p in heights for p in parts)))
    return {"yaw_rate": clip(yaw_error / .15, -1, 1),
            "pitch_rate": clip(pitch_error / .1, -1, 1),
            "move_forward": 0., "move_right": 0., "fire": fire,
            "weapon_slot": slot,
            "reload": bool(ammo == 0 and gun.get("reserve", 30) > 0 and not conflict)}


def corner_ahead(pos, route):
    if len(route) < 2:
        return False
    a, b, c = pos, route[0], route[1]
    v1 = (b[0] - a[0], b[1] - a[1])
    v2 = (c[0] - b[0], c[1] - b[1])
    n1, n2 = math.hypot(*v1), math.hypot(*v2)
    if n1 < 0.5 or n2 < 0.5:
        return False
    cosang = (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)
    return cosang < math.cos(PEEK["turn"])


def jiggle_peek(me, route):
    """A bounded peek before continuing the route."""
    if MEM.get("peek") is None:
        return None
    peek = MEM["peek"]
    if "prev_dir" not in peek:
        peek["prev_dir"] = None
    if "reversals" not in peek:
        peek["reversals"] = 0
    if "tick" not in peek:
        peek["tick"] = 0

    cycle = 16  # 8 out, 8 back -> 1 reversal, 16 strafe ticks
    if peek["tick"] >= cycle:
        MEM["peek_done"] = True
        MEM["peek"] = None
        return None

    phase = peek["tick"] % 8
    if phase < 4:
        move_forward, move_right = 0.0, peek["dir"]
    else:
        move_forward, move_right = 0.0, -peek["dir"]

    peek["tick"] += 1

    target = route[1] if len(route) > 1 else route[0]
    dx, dy = target[0] - me["x"], target[1] - me["y"]
    want = math.atan2(-dy, dx)
    error = wrap(want - (me.get("yaw") or 0))

    # Delay lateral strafe until camera is oriented toward the next leg (<90 deg error)
    if abs(error) > math.pi / 2:
        move_forward = 0.0
        move_right = 0.0

    dir_now = peek["dir"] if phase < 4 else (-peek["dir"])
    if peek["prev_dir"] is not None and dir_now != peek["prev_dir"]:
        peek["reversals"] += 1
    peek["prev_dir"] = dir_now

    return {
        "yaw_rate": clip(error / 0.25, -1, 1),
        "move_forward": move_forward,
        "move_right": move_right,
        "weapon_slot": 0 if _has_primary(me) else 1,
    }


def steer_to(me, point, look=None, speed=1.0):
    dx, dy = point[0]-me["x"], point[1]-me["y"]
    distance = math.hypot(dx, dy)
    move_yaw = math.atan2(-dy, dx)
    target = look if look is not None else point
    desired = math.atan2(-(target[1]-me["y"]), target[0]-me["x"])
    rate = clip(wrap(desired-me.get("yaw", 0))/.15, -1, 1)
    # Physics applies yaw before body-relative translation. Compensate every
    # movement path, including route-facing movement without a gaze target.
    next_yaw = me.get("yaw", 0)+rate*.15
    relative = wrap(move_yaw-next_yaw)
    amount = min(speed, max(.12, distance/0.25))
    return {"yaw_rate":rate, "move_forward":amount*math.cos(relative),
            "move_right":-amount*math.sin(relative)}, distance


def escape_action(me):
    error = wrap(MEM.get('escape_yaw', me.get('yaw', 0)) - me.get('yaw', 0))
    rate = clip(error / 0.15, -1, 1)
    relative = wrap(error - rate * 0.15)
    return {'yaw_rate': rate, 'move_forward': 0.55 * math.cos(relative), 'move_right': -0.55 * math.sin(relative)}


def recover_navigation(me, pos, action):
    """Replan a failed connection using actual commands and route advancement.

    A real stop clears the movement window. Moving in a circle cannot keep it
    alive forever: only reducing the remaining route distance resets the timer.
    A failed connection is penalized, never bypassed by deleting its waypoint.
    """
    tick = MEM.get('tick', 0)
    moving = math.hypot(action.get('move_forward', 0), action.get('move_right', 0)) > 0.2
    if not moving or action.get('use') in ('plant', 'defuse'):
        MEM['nav_progress'] = None
        MEM["nav_still"] = None
        return
    if tick < MEM.get('escape_until', 0):
        if tick >= MEM.get('escape_flip_tick', tick + 1) and (not MEM.get('escape_flipped')):
            if dist3(pos, MEM.get('escape_start_pos') or pos) < 0.15:
                MEM['escape_yaw'] = wrap(MEM.get('escape_yaw', 0) + math.pi)
            MEM['escape_flipped'] = True
        action.update(escape_action(me))
        return
    previous = MEM.get('nav_previous')
    remaining = _nav_remaining(pos)
    if not previous or not previous.get('moving') or previous.get('use') in ('plant', 'defuse') or (previous.get('goal') != MEM.get('goal')) or (remaining is None) or (not 0 < tick - previous.get('tick', tick) <= 12):
        MEM['nav_progress'] = None
        MEM["nav_still"] = None
        return
    still = MEM.get("nav_still")
    if still is None or dist3(pos, still["pos"]) > .15:
        still = {"pos": pos, "tick": tick}
        MEM["nav_still"] = still
    recently_stationary = tick - still["tick"] >= 30
    window = MEM.get('nav_progress')
    if window is None or window.get('goal') != MEM.get('goal'):
        window = {'tick': previous['tick'], 'pos': previous['pos'], 'goal': MEM.get('goal'), 'best': previous.get('remaining') if previous.get('remaining') is not None else remaining, 'travel': 0.0, 'leg': previous.get('leg')}
        MEM['nav_progress'] = window
    window['travel'] += dist3(pos, previous['pos'])
    if remaining < window['best'] - 0.3:
        MEM['nav_progress'] = {'tick': tick, 'pos': pos, 'goal': MEM.get('goal'), 'best': remaining, 'travel': 0.0, 'leg': previous.get('leg')}
        return
    elapsed = tick - window['tick']
    stationary = recently_stationary or (dist3(pos, window['pos']) < 0.25 and window['travel'] < 0.6)
    if not recently_stationary and elapsed < (30 if stationary else 120):
        return
    leg = MEM.get("nav_leg") or previous.get("leg") or window.get("leg")
    if leg and len(leg) == 2:
        key = (tuple(leg[0]), tuple(leg[1]))
        MEM.setdefault('blocked_edges', {})[key] = tick + 600
        MEM['nav_failed_leg'] = key
    MEM['route'] = []
    MEM['nav_leg'] = None
    MEM['peek'] = None
    MEM['nav_progress'] = None
    MEM["nav_still"] = None
    MEM['nav_recovery_events'] = MEM.get('nav_recovery_events', 0) + 1
    if stationary:
        turn = 1 if (MEM.get('seat', 0) + MEM['nav_recovery_events']) % 2 else -1
        target = leg[1] if leg else pos
        bearing = math.atan2(-(target[1] - pos[1]), target[0] - pos[0])
        geometry = MEM.get('nav_geometry')
        step_retry = bool(me.get('grounded') and target[2] > pos[2] + .15 and geometry and geometry.ready)
        MEM['escape_yaw'] = wrap(bearing if step_retry else bearing + turn * math.pi / 2)
        MEM['escape_until'] = tick + 30
        MEM['escape_flip_tick'] = tick + 15
        MEM['escape_flipped'] = step_retry
        MEM['escape_start_pos'] = pos
        action.update(escape_action(me))
        if step_retry:
            action['jump'] = True
    else:
        MEM['escape_until'] = 0
        action['move_forward'] = action['move_right'] = 0.0


def seat_departure_tick(seat):
    return 0


def seat_offset(seat, is_carrier):
    """Return (dx, dy) lateral offset for this seat."""
    off = SEAT_OFFSETS[seat % len(SEAT_OFFSETS)]
    if is_carrier:
        # Carrier must land at the site center so dist_to_dest is reliably
        # well inside the plant gate (site_radius - 0.5). Zero offset avoids
        # the radius-edge flakiness that can delay the plant in real matches.
        return (0.0, 0.0)
    return off



def opposition_entry(obs, site):
    """A public-map approach estimate, never an unseen enemy position."""
    if not site:
        return None
    key = (obs.get("side"), tuple(site))
    cached = MEM.setdefault("entry_points", {})
    if key in cached:
        return cached[key]
    spawns = (MEM.get("map") or {}).get("spawns") or {}
    enemy_keys = ("CT", "defend") if obs.get("side") == "attack" else ("T", "attack")
    raw = next((spawns[k] for k in enemy_keys if spawns.get(k)), [])
    if isinstance(raw, list) and raw and isinstance(raw[0], (int, float)):
        positions = [raw]
    else:
        positions = [x.get("position") if isinstance(x, dict) else x for x in raw]
        positions = [x for x in positions if isinstance(x, (list, tuple)) and len(x) >= 2]
    if not positions:
        return None
    start = tuple(sum(p[i] if len(p) > i else 0 for p in positions) / len(positions) for i in range(3))
    route = pathfind(start, site, MEM["nodes"], MEM["by_id"], MEM["adj"])
    entry = next((p for p in reversed(route) if dist2(p, site) >= 16), start)
    cached[key] = entry
    return entry


def awareness(obs, me):
    """Use only own HP changes and coarse public seat sound cues."""
    tick = MEM["tick"]
    hp = me.get("hp", 100)
    before = MEM.get("previous_hp")
    if before is None:
        before = hp
    MEM["previous_hp"] = hp
    if obs.get("visible") or obs.get("phase") != "live" or me.get("blind_ticks"):
        return
    damaged = hp < before - .1
    sounds = obs.get("sounds") or obs.get("heard") or []
    cues = [s for s in sounds if isinstance(s, dict) and
            s.get("distance_band") == "near" and s.get("type") in ("footstep", "land_hard", "land_soft", "fire", "gunshot") and
            s.get("direction") in ("left", "right", "back", "behind", "front")]
    in_alert = tick < MEM.get("alert_until", 0)
    if damaged:
        # No attacker coordinates were received: look back briefly, do not invent a target.
        delta = math.pi
        MEM["alert_until"] = tick + 60
        MEM["alert_kind"] = "damage"
    elif cues:
        if in_alert and MEM.get("alert_kind") != "sound":
            return
        direction = cues[0]["direction"]
        delta = {"left":math.pi/2, "right":-math.pi/2, "back":math.pi, "behind":math.pi, "front":0}[direction]
        MEM["alert_until"] = tick + 30
        MEM["alert_kind"] = "sound"
    else:
        return
    if not in_alert and tick < MEM.get("sound_check_after", 0):
        return
    MEM["alert_yaw"] = wrap(me.get("yaw", 0) + delta)
    # A follow-up cue can arrive well inside 60 ticks; a shorter re-check window
    # lets the newest cue refresh alert_yaw instead of being dropped.
    MEM["sound_check_after"] = tick + 12


def watch_entry(me, action, look):
    if look is None:
        return
    error = wrap(math.atan2(-(look[1]-me["y"]), look[0]-me["x"]) - me.get("yaw", 0))
    action["yaw_rate"] = clip(error / .15, -1, 1)
    distance = max(.1, math.hypot(look[0]-me["x"], look[1]-me["y"]))
    action["pitch_rate"] = clip((math.atan2(look[2]+1.18-me["z"]-1.62, distance)-me.get("pitch",0))/.1,-1,1)


def init(context):
    if context.get("contract_id") != "rsi-fps-5.5":
        raise ValueError("Expected rsi-fps-5.5")
    MEM.clear()
    MEM["seat"] = context.get("seat")
    MEM["map"] = None
    MEM["nodes"] = []
    MEM["by_id"] = {}
    MEM["adj"] = {}
    MEM["weights_dir"] = context.get("weights_dir")
    MEM["peek_catalog"] = None
    Geometry.preload(context.get("weights_dir") or ".")


def act(observation):
    try:
        action = _act(observation)
    except Exception:
        action = {}
    _nav_record(observation, action)
    return action


def _act(observation):
    if observation.get('map') and observation['map'] != MEM.get('map'):
        MEM['map'] = observation['map']
        MEM['nodes'], MEM['by_id'], MEM['adj'] = build_nav(observation['map'])
        MEM['route'] = []
        MEM['goal'] = None
        MEM['nav_progress'] = None
    me = observation.get('me') or {}
    if not me.get('alive', True) or observation.get('phase') in ('post', 'finished'):
        return {}
    reset_round(observation)
    round_tick = observation.get('round_tick') or 0
    MEM['tick'] = observation.get('match_tick', round_tick)
    side = observation.get('side') or 'attack'
    seat = observation.get('seat', MEM.get('seat', 0))
    action = {}
    item = buy(observation, me, side)
    if item:
        action['buy'] = item
    if observation.get('phase') == 'buy' or 'x' not in me:
        return action
    pos = (me.get('x', 0), me.get('y', 0), me.get('z', 0))
    departure_tick = seat_departure_tick(seat)
    holding = round_tick < departure_tick
    awareness(observation, me)
    enemy = nearest_enemy(me, [e for e in observation.get('visible') or [] if e.get('alive', True)])
    bomb = observation.get('bomb') or {}
    bomb_state = bomb.get('state')
    retaking = side == 'defend' and bomb_state == 'planted'
    bomb_target, bomb_located = bomb_objective(observation, pos)
    if retaking:
        holding = False
    if enemy:
        MEM['alert_until'] = 0
        action.update(fight(me, enemy))
        MEM['last_enemy'] = enemy
        MEM['last_enemy_tick'] = round_tick
        MEM['stuck'] = 0
        MEM['progress_anchor'] = None
        return action
    is_carrier = bool(me.get('carrying_bomb'))
    hunting = side == 'attack' and (not is_carrier) and (bomb_state != 'planted')
    last_enemy = MEM.get('last_enemy')
    chase = hunting and last_enemy and (round_tick - MEM.get('last_enemy_tick', 0) < 160)
    site_center = get_site_center(observation, side, seat)
    site_radius = get_site_radius(observation, side, seat)
    # This estimate is only consumed near a defensive setup. Defer its route
    # search until needed; attack/retake movement has no use for it.
    entry = opposition_entry(observation, site_center) if side == 'defend' and not retaking and site_center and dist3(pos, site_center) < site_radius + 2. else None
    if chase:
        dest = (last_enemy['x'], last_enemy['y'], last_enemy.get('z') or 0)
    elif retaking:
        dest = bomb_target
    elif site_center:
        ox, oy = seat_offset(seat, is_carrier)
        dest = (site_center[0] + ox, site_center[1] + oy, site_center[2])
        geometry = MEM.get('nav_geometry')
        # A formation offset is a preference, not permission to stand inside
        # a wall or on a different floor. Retain the same public site goal.
        if geometry and geometry.ready and not geometry.clear(dest, dest):
            dest = tuple(site_center)
    else:
        dest = None
    goal_key = tuple((round(v, 1) for v in dest)) if dest else None
    if MEM.get('goal') != goal_key:
        MEM['goal'] = goal_key
        MEM['route'] = []
        MEM['nav_leg'] = None
        MEM['nav_progress'] = None
        MEM['escape_until'] = 0
    if dest and (side == 'attack' and is_carrier and (dist3(pos, dest) < site_radius - 0.5) or (retaking and bomb_located and (dist3(pos, dest) < 2.5))):
        MEM['escape_until'] = 0
    if MEM['tick'] < MEM.get('escape_until', 0) and (not holding):
        action.update(escape_action(me))
        action['weapon_slot'] = 0 if _has_primary(me) else 1
        recover_navigation(me, pos, action)
        return action
    if dest:
        goal_key = (round(dest[0], 1), round(dest[1], 1), round(dest[2], 1))
        if MEM.get('goal') != goal_key or not MEM.get('route'):
            MEM['goal'] = goal_key
            MEM['route'] = pathfind(pos, dest, MEM['nodes'], MEM['by_id'], MEM['adj'])
        route = MEM['route']
        while len(route) > 1 and dist2(pos, route[0]) < 0.45 and (abs(pos[2] - route[0][2]) < 0.6):
            previous = route.pop(0)
            MEM['nav_leg'] = (tuple(previous), tuple(route[0]))
        geometry = MEM.get('nav_geometry')
        dist_to_dest = dist3(pos, dest)
        planting = side == 'attack' and is_carrier and (dist_to_dest < site_radius - 0.5)
        defusing = retaking and bomb_located and (dist_to_dest < 2.5)
        if not route and geometry and geometry.ready and not planting and not defusing:
            action.update(move_forward=0.0, move_right=0.0)
            return action
        next_point = route[0] if route else dest
        dist_to_dest = dist3(pos, dest)
        planting = side == 'attack' and is_carrier and (dist_to_dest < site_radius - 0.5)
        defusing = retaking and bomb_located and (dist_to_dest < 2.5)
        if holding:
            action['move_forward'] = 0.0
            action['move_right'] = 0.0
            action['weapon_slot'] = 0 if _has_primary(me) else 1
            if _has_primary(me) and (me.get('ammo') or 0) == 0:
                action['reload'] = True
            return action
        peeking = False
        if not hunting and (not planting) and (not defusing) and (len(route) > 1) and (not MEM.get('peek_done')):
            key = (round(route[0][0], 1), round(route[0][1], 1))
            if MEM.get('peek') is None and key not in MEM.setdefault('peeked', set()) and (dist3(pos, route[0]) < PEEK['near']) and corner_ahead(pos, route):
                MEM['peek'] = {'tick': 0, 'dir': 1.0, 'key': key, 'prev_dir': None, 'reversals': 0}
            if MEM.get('peek') is not None:
                peek = jiggle_peek(me, route)
                if peek:
                    action.update(peek)
                    peeking = True
                else:
                    MEM.setdefault('peeked', set()).add(key)
        if not peeking:
            look = None
            if side == 'defend' and (not defusing) and (not retaking) and entry and (dist_to_dest < site_radius):
                look = entry
            if last_enemy and round_tick - MEM.get('last_enemy_tick', 0) < 90:
                look = (last_enemy['x'], last_enemy['y'], last_enemy.get('z', 0))
            if look is None and (not planting) and (not defusing):
                look = _peek_zone_look(observation, me, pos)
            move, _ = steer_to(me, next_point, look=look)
            action.update(move)
        if side == 'defend' and (not defusing) and (bomb_state != 'planted') and (dist_to_dest < 0.9):
            action['move_forward'] = action['move_right'] = 0.0
            watch_entry(me, action, entry)
        if planting:
            action['use'] = 'plant'
            action['move_forward'] = 0.0
            action['move_right'] = 0.0
            MEM['peek'] = None
        if defusing:
            action['move_forward'] = 0.0
            action['move_right'] = 0.0
            speed = math.hypot(me.get('vx') or 0, me.get('vy') or 0)
            if speed < 0.5:
                action['use'] = 'defuse'
                action['move_forward'] = 0.0
                action['move_right'] = 0.0
                MEM['peek'] = None
            action['weapon_slot'] = 0 if _has_primary(me) else 1
            return action
    if not dest and last_enemy and (round_tick - MEM.get('last_enemy_tick', 0) < 40):
        chase_dest = (last_enemy['x'], last_enemy['y'], last_enemy.get('z') or 0)
        move, _ = steer_to(me, chase_dest)
        action.update(move)
    if _has_primary(me) and 'weapon_slot' not in action:
        action['weapon_slot'] = 0
    if _has_primary(me) and (me.get('ammo') or 0) == 0 and ('reload' not in action):
        action['reload'] = True
    if me.get('ladder_id'):
        action['ladder'] = 'attach'
        action['move_forward'] = 1.0
    if 'move_forward' not in action and 'move_right' not in action:
        action['move_forward'] = 0.0
        action['move_right'] = 0.0
    alert = MEM['tick'] < MEM.get('alert_until', 0)
    if alert and MEM['tick'] >= MEM.get('escape_until', 0) and (action.get('use') not in ('plant', 'defuse')):
        action['move_forward'] = action['move_right'] = 0.0
        action['yaw_rate'] = clip(wrap(MEM['alert_yaw'] - me.get('yaw', 0)) / 0.15, -1, 1)
    if not holding:
        recover_navigation(me, pos, action)
    if _has_primary(me) and (me.get('ammo') or 0) == 0 and ('reload' not in action):
        action['reload'] = True
    return action

def _peek_zone_look(obs, me, pos):
    """Project public cover cells near the own camera; None for unknown maps."""
    map_id = (obs.get('map') or MEM.get('map') or {}).get('id')
    if not map_id:
        return None
    catalog = MEM.get('peek_catalog')
    if catalog is None:
        catalog = {}
        try:
            import json
            import os
            path = os.path.join(MEM.get('weights_dir') or '.', 'weights/fps_peek_zones.npz')
            import numpy as np
            with np.load(path, allow_pickle=False) as catalog_npz:
                catalog = json.loads(catalog_npz['json_utf8'].tobytes().decode('utf-8'))
        except Exception:
            catalog = {}
        MEM['peek_catalog'] = catalog
    maps = (catalog or {}).get('maps') or {}
    entry = maps.get(map_id)
    if not isinstance(entry, dict):
        return None
    cells = entry.get('cells') or []
    yaw = me.get('yaw', 0)
    pitch = me.get('pitch', 0)
    eye = pos[2] + (0.95 if me.get('crouch') else 1.62)
    best = None
    best_score = 1000000000.0
    for cell in cells:
        if not isinstance(cell, (list, tuple)) or len(cell) < 3:
            continue
        cx, cy, cz = (cell[0], cell[1], cell[2])
        dx, dy = (cx - pos[0], cy - pos[1])
        horizontal = math.hypot(dx, dy)
        if horizontal < 1.5 or horizontal > 14.0:
            continue
        bearing = math.atan2(-dy, dx)
        yaw_off = abs(wrap(bearing - yaw))
        if yaw_off > 0.95:
            continue
        pitch_off = abs(math.atan2(cz + 1.0 - eye, max(0.1, horizontal)) - pitch)
        if pitch_off > 0.6:
            continue
        score = horizontal + 2.0 * yaw_off + 3.0 * pitch_off
        if score < best_score:
            best_score = score
            best = (cx, cy, cz)
    return best

def _nav_remaining(pos):
    route = MEM.get('route') or []
    if not route:
        return None
    return dist3(pos, route[0]) + sum((dist3(a, b) for a, b in zip(route, route[1:])))

def _nav_record(observation, action):
    me = observation.get('me') or {}
    if observation.get('phase') != 'live' or not me.get('alive', True) or 'x' not in me:
        MEM['nav_previous'] = None
        MEM['nav_progress'] = None
        MEM["nav_still"] = None
        return
    pos = (me.get('x', 0), me.get('y', 0), me.get('z', 0))
    moving = math.hypot(action.get('move_forward', 0), action.get('move_right', 0)) > 0.2
    if not moving or action.get('use') in ('plant', 'defuse'):
        MEM['nav_progress'] = None
        MEM['nav_still'] = None
    route = MEM.get('route') or []
    leg = MEM.get('nav_leg')
    if not leg and route:
        leg = (pos, tuple(route[0]))
    MEM['nav_previous'] = {'tick': observation.get('match_tick', observation.get('round_tick', 0)), 'pos': pos, 'moving': moving, 'use': action.get('use'), 'goal': MEM.get('goal'), 'leg': leg, 'remaining': _nav_remaining(pos)}
