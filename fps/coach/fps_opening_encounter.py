"""Deterministic, geometry-aware first-contact probes for FPS opening plans."""

import math

WINDOW_TICKS = 180
MAX_RANGE_M = 32
LIMITS = ("Stationary opponent with line-of-sight acquisition, reaction delay and fixed damage. "
          "Excludes spawn-sightline placements where map geometry allows; cross-site switches on "
          "separated maps use per-route lane fixtures for diagnostics. Does not model "
          "dynamic enemy rotation timing. Uses synthetic aim and hit rules. Results apply to these local fixtures.")


def _select_point(world, lanes, *, route_set, exclude, reaction, allow_spawn_los=True):
    routes = [[p for p in lane['waypoints'][1:] if math.dist(p, lane['start']) >= 6] for lane in lanes]
    starts = [lane['start'] for lane in lanes]
    points = {tuple(p) for a, b, _ in world.routes[route_set] for p in (a, b)} - exclude
    nearby = []
    for point in points:
        if any(math.dist(point, s) < 8 for s in starts):
            continue
        distances = [min((math.dist(point, p) for p in route), default=math.inf) for route in routes]
        if max(distances) <= MAX_RANGE_M:
            nearby.append((max(distances), point))
    no_spawn_los, with_spawn_los = [], []
    for _, point in sorted(nearby):
        eye = (point[0], point[1], point[2] + 1.32)
        if not all(any(math.dist(point, p) <= MAX_RANGE_M and not world.geometry.raycast(
                eye, (p[0], p[1], p[2] + 1.62))[0] for p in route) for route in routes):
            continue
        sees_spawn = any(math.dist(point, s) <= MAX_RANGE_M and not world.geometry.raycast(
            eye, (s[0], s[1], s[2] + 1.62))[0] for s in starts)
        (with_spawn_los if sees_spawn else no_spawn_los).append(point)
    if no_spawn_los:
        return {'position': no_spawn_los[0], 'reaction_ticks': reaction, 'placement': 'shared', 'spawn_los': False}
    if allow_spawn_los and with_spawn_los:
        return {'position': with_spawn_los[0], 'reaction_ticks': reaction, 'placement': 'shared', 'spawn_los': True}
    return None


def fixtures(world, lanes):
    """Choose separate opposing positions from public protocol geometry before any rollout."""
    selected = {}
    used = set()
    for split, route_set, reaction in (('standard', 'train', 12), ('held_out', 'heldout', 18)):
        shared = _select_point(world, lanes, route_set=route_set, exclude=used, reaction=reaction,
                               allow_spawn_los=(len(lanes) == 1))
        if shared is not None:
            selected[split] = shared
            used.add(tuple(shared['position']))
            continue
        if len(lanes) > 1:
            by_target = {}
            split_used = set(used)
            for lane in lanes:
                picked = _select_point(world, [lane], route_set=route_set, exclude=split_used,
                                       reaction=reaction, allow_spawn_los=True)
                if picked is None:
                    by_target = {}
                    break
                picked = {**picked, 'placement': 'per_route'}
                by_target[lane['target']] = picked
                split_used.add(tuple(picked['position']))
            if by_target:
                selected[split] = {'placement': 'per_route', 'reaction_ticks': reaction, 'by_target': by_target}
                used.update(tuple(item['position']) for item in by_target.values())
    return selected


def resolve_fixture(fixture, target=None):
    """Resolve a shared or per-route encounter fixture for one arm's target site."""
    if not isinstance(fixture, dict):
        return None
    if 'by_target' in fixture:
        return fixture['by_target'].get(target)
    return fixture


class Encounter:
    def __init__(self, world, fixture, side):
        self.geometry = world.geometry
        self.position = fixture['position']
        self.delay = fixture['reaction_ticks']
        self.enemy_seat = 5 if side == 'T' else 0
        self.hp = self.enemy_hp = 100
        self.contact = self.clear_since = self.first_action = self.before_action_hp = None
        self.enemy_ready = self.own_ready = 0
        self.visible = False
        self.error = math.inf
        self.complete = False

    def observe(self, observation):
        me = observation['me']
        tick = observation['match_tick']
        own = (me['x'], me['y'], me['z'] + (.95 if me['crouch'] else 1.62))
        x, y, z = self.position
        target = (x, y, z + 1.32)
        if self.contact is not None and tick >= self.contact + WINDOW_TICKS:
            self.complete = True
        los = (self.enemy_hp > 0 and math.dist(own, target) <= MAX_RANGE_M
               and not self.geometry.raycast(own, target)[0])
        if los:
            if self.contact is None:
                self.contact = tick
            if self.clear_since is None:
                self.clear_since = tick
            if not self.complete and tick >= max(self.clear_since + self.delay, self.enemy_ready):
                self.hp = max(0, self.hp - 20)
                self.enemy_ready = tick + 21
        else:
            self.clear_since = None
        bearing = math.atan2(own[1] - y, x - own[0])
        self.error = abs(math.remainder(me['yaw'] - bearing, math.tau))
        self.visible = los and self.error < .95
        observation['visible'] = ([{'seat': self.enemy_seat, 'alive': True, 'x': x, 'y': y, 'z': z,
                                    'crouch': False, 'parts': ['chest']}] if self.visible else [])
        me.update(hp=self.hp, alive=self.hp > 0)
        me['weapons'][0]['shot_ready'] = self.own_ready
        return self.hp > 0

    def act(self, action, tick):
        if (self.visible and self.error < .08 and action.get('fire') and tick >= self.own_ready
                and not self.complete):
            if self.first_action is None:
                self.first_action, self.before_action_hp = tick, self.hp
            self.own_ready = tick + 9
            self.enemy_hp = max(0, self.enemy_hp - 34)

    def metrics(self):
        return {'contact_tick': self.contact, 'first_action_tick': self.first_action,
                'damage_before_first_action': (100 - self.before_action_hp
                                               if self.before_action_hp is not None else None),
                'survived_opening': (False if not self.hp else True if self.complete else None), 'hp': self.hp}


def summarize(rows):
    groups = {}
    for row in rows:
        key = (row['map_id'], row['side'], row['role'], row['split'])
        counts = groups.setdefault(key, {'map_id': key[0], 'side': key[1], 'role': key[2], 'split': key[3],
                                         'pairs': 0, 'matched': 0, 'gains': 0, 'regressions': 0})
        counts['pairs'] += 1
        before, after = row['reference'], row['candidate']
        same_opposition = ((row.get('fixture') or {}).get('placement') != 'per_route'
                           and before.get('fixture_position') == after.get('fixture_position'))
        exercised = same_opposition and all(arm.get('contact_tick') is not None and not arm.get('error')
                                            for arm in (before, after))
        completed = bool(after.get('arrived'))
        progress_loss = ((before.get('arrived') and not completed)
                         or after.get('progress_fraction', 0) + .1 < before.get('progress_fraction', 0))
        survival_loss = before.get('survived_opening') is True and after.get('survived_opening') is False
        damage = [arm.get('damage_before_first_action') for arm in (before, after)]
        measured_damage = None not in damage
        regression = same_opposition and bool(progress_loss or (exercised and (survival_loss or
                                              (measured_damage and damage[1] > damage[0]))))
        gain = bool(exercised and completed and not regression and after.get('survived_opening') is True
                    and (before.get('survived_opening') is False or (measured_damage and damage[1] < damage[0])))
        row.update(matched_contact=exercised, objective_regression=same_opposition and bool(progress_loss),
                   regression=regression, gain=gain)
        counts['matched'] += exercised
        counts['gains'] += gain
        counts['regressions'] += regression
    final = [row for row in rows if row['split'] == 'held_out']
    placements = sorted({placement for row in rows
                         if (placement := (row.get('fixture') or {}).get('placement'))})
    return {'status': 'measured' if any(row['matched_contact'] for row in rows) else 'unmeasured',
            'limits': LIMITS, 'placements': placements, 'cohorts': list(groups.values()), 'cases': rows,
            'gain': (bool(final) and all(row['matched_contact'] for row in final)
                     and any(row['gain'] for row in final) and not any(row['regression'] for row in rows))}
