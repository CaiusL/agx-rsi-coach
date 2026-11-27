"""Compare top fraggers and our seat using completed public FPS replays."""

from collections import Counter, defaultdict, deque
import math
from statistics import median

SCHEMA = 2
STATUS = 'observed_public_top_frag'
SIDES = ('T', 'CT')
SOURCE_KINDS = ('events', 'frames', 'static')
AIM_CONE_DEG = 12
SETTLED_SPEED = .5
HIT_PARTS = ('head', 'upper', 'lower')
LIMITS = ('One historical match, grouped by map and side. Team, opponents and roles differ. '
          'First bullet damage can occur without public visibility. Public visibility is sampled at frame cadence. '
          'Pre-aim is a yaw-alignment proxy against the later opponent using historical positions. '
          'It does not identify a wall crossing, a private observation, an aim action or the cause of a kill. '
          'Head-hit shares measure hit location among HP-damaging bullets and attributable kills. '
          'Use results to propose a site, rotation or buy hypothesis and require the existing paired plan checks.')


def _seat(value):
    return type(value) is int and 0 <= value < 10


def _enemies(first, second):
    return _seat(first) and _seat(second) and first // 5 != second // 5


def _killer(event):
    seat = event.get('killer', event.get('killer_seat'))
    attackers = event.get('attackers') or []
    return seat if _seat(seat) else attackers[0] if len(attackers) == 1 else None


def _position(player):
    return tuple(player[key] for key in ('x', 'y', 'z'))


def _hit_counts():
    return {'enemy_bullet_hits': 0, 'enemy_head_hits': 0}


def _aim_counts():
    return {**_hit_counts(), 'bullet_kills_with_known_hit_location': 0, 'headshot_kills': 0, 'by_weapon': {}}


def _count_hit(counts, part):
    counts['enemy_bullet_hits'] += 1
    counts['enemy_head_hits'] += part == 'head'


def _aim_summary(rounds):
    total = _aim_counts()
    weapons = total['by_weapon']
    for row in rounds:
        aim = row['aim']
        for key in ('enemy_bullet_hits', 'enemy_head_hits', 'bullet_kills_with_known_hit_location', 'headshot_kills'):
            total[key] += aim[key]
        for weapon, counts in aim['by_weapon'].items():
            aggregate = weapons.setdefault(weapon, _hit_counts())
            for key, count in counts.items():
                aggregate[key] += count
    return total


class TopFragAudit:
    """Stream only the frame evidence needed for each player's first contact."""

    def __init__(self, events, map_row, own, *, physics_hz, frame_hz):
        self.map_id = map_row.get('id')
        self.own = own
        self.sites = map_row.get('sites') or []
        self.rounds = {}
        self.top = []
        self.rows = {}
        self.history = {}
        self.last_round = None
        self.round_wins = None
        self.seen_live = set()
        if (not self.map_id or not _seat(own) or type(physics_hz) is not int or type(frame_hz) is not int
                or not 1 <= frame_hz <= physics_hz):
            return
        self.hz = physics_hz
        self.gap = math.ceil(physics_hz / frame_hz)
        self.window = math.ceil(.25 * physics_hz)
        starts = {e['round_index']: e for e in events if e.get('type') == 'round_start'
                  and e.get('attack_team') in (0, 1) and type(e.get('round_index')) is int
                  and type(e.get('match_tick')) is int and type(e.get('buy_freeze_end_tick')) is int}
        ends = {e.get('round_index'): e.get('match_tick') for e in events if e.get('type') == 'round_end'}
        self.rounds = {index: start for index, start in sorted(starts.items())
                       if type(ends.get(index)) is int
                       and start['match_tick'] <= start['buy_freeze_end_tick'] <= ends[index]}
        match_ends = [e for e in events if e.get('type') == 'match_end']
        if len(match_ends) != 1 or self.rounds.keys() != starts.keys() or self.rounds.keys() != ends.keys():
            self.rounds = {}
            return
        self.round_wins = match_ends[0].get('round_wins')
        by_round = {index: [] for index in self.rounds}
        scoreboard = Counter()
        timed_events = (e for e in events if type(e.get('match_tick')) is int)
        for e in sorted(timed_events, key=lambda e: e['match_tick']):
            idx = e.get('round_index')
            if idx not in self.rounds or not self.rounds[idx]['match_tick'] <= e['match_tick'] <= ends[idx]:
                continue
            by_round[idx].append(e)
            if e.get('type') == 'kill' and _enemies(seat := _killer(e), e.get('target')):
                scoreboard[seat] += 1
        if scoreboard:
            best = max(scoreboard.values())
            self.top = sorted(seat for seat, kills in scoreboard.items() if kills == best)
        for idx, start in self.rounds.items():
            self.rows[idx] = self._round_rows(by_round[idx], start)

    def _round_rows(self, events, start):
        rows = {seat: {'round': start['round_index'] + 1,
                       'side': 'T' if seat // 5 == start['attack_team'] else 'CT',
                       'kills': 0, 'deaths': 0, 'opening_kill': False, 'opening_death': False,
                       'kills_after_plant': 0, 'purchases': Counter(), 'aim': _aim_counts()}
                for seat in dict.fromkeys((self.own, *self.top))}
        weapons_by_tick = defaultdict(set)
        for event in events:
            if event.get('type') == 'fire' and event.get('player') in rows and isinstance(event.get('weapon'), str):
                weapons_by_tick[event['player'], event['match_tick']].add(event['weapon'])
        latest_damage = {}
        opening = plant = False
        for event in events:
            kind, tick = event.get('type'), event['match_tick']
            player, target = event.get('player'), event.get('target')
            if kind == 'buy':
                item, buyer = event.get('kind'), event.get('seat')
                if buyer in rows and isinstance(item, str) and item:
                    rows[buyer]['purchases'][item] += 1
            elif kind == 'plant_complete':
                plant = True
            elif kind == 'kill':
                killer = _killer(event)
                damage_tick, damage = latest_damage.pop(target, (None, None))
                if target in rows:
                    rows[target]['deaths'] += 1
                if _enemies(killer, target):
                    if killer in rows:
                        row = rows[killer]
                        row['kills'] += 1
                        row['opening_kill'] |= not opening
                        row['kills_after_plant'] += plant
                        if (damage and damage_tick == tick and damage.get('player') == killer
                                and damage.get('kind') == 'bullet' and damage.get('part') in HIT_PARTS):
                            row['aim']['bullet_kills_with_known_hit_location'] += 1
                            row['aim']['headshot_kills'] += damage['part'] == 'head'
                    if target in rows and not opening:
                        rows[target]['opening_death'] = True
                    opening = True
            elif (kind == 'fire' and player in rows and tick >= start['buy_freeze_end_tick']
                  and isinstance(event.get('weapon'), str)):
                rows[player].setdefault('first_fire', {'tick': tick, 'weapon': event['weapon']})
            elif (kind == 'hit' and _seat(target) and type(hp := event.get('hp_damage')) in (int, float)
                  and math.isfinite(hp) and hp > 0 and tick >= start['buy_freeze_end_tick']):
                previous_tick, _ = latest_damage.get(target, (None, None))
                latest_damage[target] = (tick, event if previous_tick != tick else None)
                if event.get('kind') != 'bullet' or not _enemies(player, target):
                    continue
                if player in rows:
                    aim = rows[player]['aim']
                    part = event.get('part')
                    _count_hit(aim, part)
                    weapons = weapons_by_tick.get((player, tick), ())
                    if len(weapons) == 1:
                        weapon = next(iter(weapons))
                        _count_hit(aim['by_weapon'].setdefault(weapon, _hit_counts()), part)
                for seat, rival in ((player, target), (target, player)):
                    if seat in rows:
                        rows[seat].setdefault('first_bullet', {'tick': tick, 'rival': rival, 'hit_first': player == seat,
                            'live_s': round((tick - start['buy_freeze_end_tick']) / self.hz, 4)})
        return rows

    def step(self, frame):
        idx = frame.get('round_index')
        if idx not in self.rows or frame.get('phase') != 'live':
            return
        if idx != self.last_round:
            self.history = {seat: deque() for seat in self.rows[idx]}
            self.last_round = idx
        self.seen_live.add(idx)
        tick = frame['match_tick']
        players = {p['seat']: p for p in frame['players'] if p.get('alive')}
        visibility = frame.get('visible')
        for seat, row in self.rows[idx].items():
            me = players.get(seat)
            fire, contact = row.get('first_fire'), row.get('first_bullet')
            if me and fire and 0 <= fire['tick'] - tick <= self.gap and all(k in me for k in ('vx', 'vy')):
                speed = math.hypot(me['vx'], me['vy'])
                fire.update(sample_tick=tick, speed_m_s=round(speed, 4), settled=speed <= SETTLED_SPEED)
            if me and 'site_before_bullet' not in row and (not contact or tick < contact['tick']):
                for site in self.sites:
                    if math.dist(_position(me), site['center']) <= site['radius']:
                        row['site_before_bullet'] = site['id']
                        break
            if contact and 'first_visible_tick' not in contact and tick <= contact['tick'] + self.gap:
                self._observe_contact(tick, visibility, seat, me, players.get(contact['rival']), contact)

    def _observe_contact(self, tick, visibility, seat, me, rival, contact):
        history = self.history[seat]
        while history and tick - history[0][0] > self.window:
            history.popleft()
        if (not me or not rival or 'yaw' not in me or not isinstance(visibility, list)
                or seat >= len(visibility) or not isinstance(visibility[seat], list)):
            history.clear()
            return
        if contact['rival'] not in visibility[seat]:
            bearing = math.atan2(me['y'] - rival['y'], rival['x'] - me['x'])
            error = abs(math.degrees(math.remainder(bearing - me['yaw'], math.tau)))
            history.append((tick, error))
            return
        contact['first_visible_tick'] = tick
        times = [sample_tick for sample_tick, _ in history] + [tick]
        if (contact['tick'] - tick <= self.hz and history and tick - times[0] >= self.window - self.gap
                and all(0 < b - a <= self.gap for a, b in zip(times, times[1:]))):
            error = max(error for _, error in history)
            contact.update(hidden_samples=len(history), worst_hidden_yaw_error_deg=round(error, 4),
                           aligned_before_visibility=error <= AIM_CONE_DEG)

    def summary(self):
        if not self.rounds or set(self.rounds) != self.seen_live:
            return {'schema': SCHEMA, 'status': 'unavailable', 'reason': 'Incomplete public map or round frames'}
        players = []
        for seat in dict.fromkeys((self.own, *self.top)):
            rounds = [r[seat] for r in self.rows.values()]
            sides = {side: _summarize(r for r in rounds if r['side'] == side) for side in SIDES}
            players.append({'seat': seat, 'kills': sum(r['kills'] for r in rounds),
                            'deaths': sum(r['deaths'] for r in rounds), 'by_side': sides,
                            'aim': _aim_summary(rounds), 'rounds': rounds})
        definitions = {'site': 'First entry inside a published 3D site radius before first enemy bullet HP damage, '
                               'or any live entry in a round without such a hit.',
                       'first_fire': f'Last live sample in the {self.gap} ticks at or before first fire. '
                                     f'Settled at or under {SETTLED_SPEED} m/s horizontal speed.',
                       'pre_aim': f'All sampled yaw errors at most {AIM_CONE_DEG}° in the {self.window} ticks before '
                                  'first sampled visibility of the first bullet counterpart. Requires contiguous '
                                  f'hidden frames and visibility from one second before to {self.gap} ticks after damage.',
                       'aim': 'Counts positive enemy bullet HP hits and their head subset. A finishing hit '
                              'counts when exactly one positive HP hit to that victim precedes the kill in the same '
                              'tick. The hit must be a bullet from the credited killer and have a known location. '
                              'Weapon splits require a unique weapon among the attacker’s same-tick fire events.'}
        return {'schema': SCHEMA, 'status': STATUS, 'map_id': self.map_id, 'own_seat': self.own,
                'top_frag_seats': self.top, 'round_wins': self.round_wins, 'players': players,
                'definitions': definitions, 'limits': LIMITS}


def _summarize(records):
    rounds = list(records)
    bullets = [r['first_bullet'] for r in rounds if 'first_bullet' in r]
    fires = [r['first_fire'] for r in rounds if 'first_fire' in r]
    aim = [row['aligned_before_visibility'] for row in bullets if 'aligned_before_visibility' in row]
    purchases = Counter()
    for row in rounds:
        purchases.update(row['purchases'])
    return {'rounds': len(rounds), 'kills': sum(r['kills'] for r in rounds),
            'deaths': sum(r['deaths'] for r in rounds), 'opening_kills': sum(r['opening_kill'] for r in rounds),
            'opening_deaths': sum(r['opening_death'] for r in rounds),
            'multi_kill_rounds': sum(r['kills'] >= 2 for r in rounds),
            'kills_after_plant': sum(r['kills_after_plant'] for r in rounds),
            'bullet_contact_rounds': len(bullets), 'first_bullet_hit_rounds': sum(b['hit_first'] for b in bullets),
            'median_first_bullet_s': round(median(b['live_s'] for b in bullets), 3) if bullets else None,
            'first_fire_weapons': dict(Counter(f['weapon'] for f in fires)),
            'first_fire_sampled': sum('settled' in f for f in fires),
            'first_fire_settled': sum(f.get('settled', False) for f in fires), 'purchases': dict(purchases),
            'pre_aim_sampled': len(aim), 'pre_aim_aligned': sum(aim), 'aim': _aim_summary(rounds),
            'first_site_before_damage': dict(Counter(r['site_before_bullet'] for r in rounds if 'site_before_bullet' in r))}


def planning_evidence(focus):
    """Bind the bounded summary to this match, own seat, map and public inputs."""
    public = focus.get('public_analysis') or {}
    audit = public.get('top_frag') or {}
    sources = public.get('source_files') or {}
    hashes = {kind: (sources.get(kind) or {}).get('sha256') for kind in SOURCE_KINDS}
    if (public.get('status') != 'verified' or not focus.get('match_id') or public.get('match_id') != focus['match_id']
            or not _seat(focus.get('seat')) or public.get('our_seat') != focus['seat']
            or audit.get('own_seat') != focus['seat'] or audit.get('schema') != SCHEMA or audit.get('status') != STATUS
            or not audit.get('map_id') or audit['map_id'] != (public.get('map') or {}).get('id')
            or any(not isinstance(value, str) or len(value) != 64 or any(c not in '0123456789abcdef' for c in value)
                   for value in hashes.values())):
        return None
    return {'schema': SCHEMA, 'status': STATUS, 'match_id': focus['match_id'], 'map_id': audit['map_id'],
            'own_seat': focus['seat'], 'top_frag_seats': audit['top_frag_seats'], 'source_sha256': hashes,
            'players': [{key: p[key] for key in ('seat', 'kills', 'deaths', 'by_side', 'aim') if key in p}
                        for p in audit['players']],
            'limits': LIMITS}


def main():
    import argparse
    import json
    import uuid
    from pathlib import Path
    from coach import fps_match_data, public_match_data

    parser = argparse.ArgumentParser(description='Inspect top fraggers in retained AGX public FPS recordings.')
    parser.add_argument('match_id', type=uuid.UUID)
    parser.add_argument('seat', type=int, choices=range(10))
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    match_id = str(args.match_id)
    paths = {kind: fps_match_data.STORE / match_id / f'{kind}.download' for kind in SOURCE_KINDS}
    try:
        before = {kind: public_match_data.sha(path) for kind, path in paths.items()}
        report = fps_match_data.analyze(paths, {'match_id': match_id, 'seat': args.seat})['top_frag']
        if before != {kind: public_match_data.sha(path) for kind, path in paths.items()}:
            raise ValueError('Retained exports changed during analysis')
    except (OSError, ValueError) as exc:
        parser.exit(1, f'{exc}\n')
    report.update(match_id=match_id, source_sha256=before)
    if args.output:
        public_match_data.save(args.output, report)
    else:
        print(json.dumps(report, indent=2))
    raise SystemExit(report['status'] != STATUS)


if __name__ == '__main__':
    main()
