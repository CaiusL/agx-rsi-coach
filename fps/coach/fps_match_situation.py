"""Join public round events to what the played seat actually observed."""

from collections import Counter
import json
from math import dist
from uuid import UUID


def _position(player):
    return [round(player[axis], 3) for axis in ('x', 'y', 'z')]


class RoundAudit:
    def __init__(self, events, seat, physics_hz):
        self.seat = seat
        self.team = seat // 5
        self.hz = physics_hz
        self.rounds = {}
        self.incoming = {}
        self.smokes = []
        throws = {}
        for event in events:
            kind = event.get('type')
            index = event.get('round_index')
            if type(index) is not int:
                continue
            if kind == 'round_start':
                self.rounds[index] = {
                    'round': index + 1, 'side': 'T' if event['attack_team'] == self.team else 'CT',
                    'live_tick': event['buy_freeze_end_tick'], 'own_kills': 0,
                    'own_smokes_purchased': 0, 'own_smokes_thrown': 0,
                }
            round_row = self.rounds.get(index)
            if round_row is None:
                continue
            tick = event['match_tick']
            if kind == 'round_end':
                round_row.update(won=event['round_winner'] == self.team, reason=event.get('reason'))
            elif kind == 'kill':
                round_row['own_kills'] += event.get('killer') == seat
                if event.get('target') == seat:
                    round_row.setdefault('death_tick', tick)
            elif kind == 'fire' and event.get('player') == seat:
                round_row.setdefault('first_shot_tick', tick)
            elif kind == 'hit' and event.get('target') == seat and event.get('kind') == 'bullet':
                self.incoming.setdefault(index, (tick, event.get('player')))
            elif kind == 'plant_complete_detail':
                round_row['plant'] = {'site': event.get('site'), 'tick': tick}
            elif event.get('kind') == 'smokegrenade':
                if kind == 'buy' and event.get('seat') == seat:
                    round_row['own_smokes_purchased'] += 1
                elif kind == 'throw':
                    round_row['own_smokes_thrown'] += event.get('player') == seat
                    throws[event.get('item_id')] = (index, tick, event.get('player'))
                elif kind == 'detonate':
                    start = throws.get(event.get('item_id'))
                    if start and start[0] == index and start[2] == event.get('player'):
                        self.smokes.append({'round': index + 1, 'seat': start[2],
                                            'throw_tick': start[1], 'detonate_tick': tick,
                                            'landing': event.get('position')})
        self.first_hits = sorted((tick, index, seat) for index, (tick, seat) in self.incoming.items())
        self.cursor = 0

    def frame(self, frame, previous):
        while self.cursor < len(self.first_hits):
            tick, index, attacker = self.first_hits[self.cursor]
            if tick > frame['match_tick']:
                return
            self.cursor += 1
            # Prefer the exact tick, then the last same-round live frame at most
            # one 20 Hz decision before the shot. Report the sampling offset.
            sample = frame if frame['match_tick'] == tick else previous
            hit = {'tick': tick, 'attacker': attacker}
            if (sample and sample.get('round_index') == index and sample.get('phase') == 'live'
                    and 0 <= tick - sample['match_tick'] <= 3):
                players = {p['seat']: p for p in sample['players']}
                own, opponent = players.get(self.seat), players.get(attacker)
                if own and opponent:
                    start, end = _position(own), _position(opponent)
                    hit.update(own_position=start, attacker_position=end, frame_age_ticks=tick-sample['match_tick'],
                               range_m=round(dist(start, end), 1), weapon=own.get('weapon_id'),
                               attacker_weapon=opponent.get('weapon_id'))
            self.rounds[index]['first_bullet_hit'] = hit

    def decision(self, observation):
        row = self.rounds.get(observation.get('round_index'))
        if row is None or observation.get('seat') != self.seat:
            return
        me = observation.get('me') or {}
        if observation.get('phase') == 'buy':
            row.setdefault('opening_cash', me.get('cash'))
        if observation.get('phase') != 'live' or me.get('alive') is not True:
            return
        tick = observation['match_tick']
        visible = observation.get('visible') or ()
        if visible:
            row.setdefault('first_visible_tick', tick)
            incoming = self.incoming.get(observation['round_index'])
            if incoming is not None and any(enemy.get('seat') == incoming[1] for enemy in visible):
                row.setdefault('first_attacker_visible_tick', tick)
        bomb = observation.get('bomb') or {}
        if bomb.get('state') == 'planted':
            row.setdefault('first_plant_notice_tick', tick)
            if bomb.get('site') in ('A', 'B'):
                row.setdefault('first_plant_site_notice', {'site': bomb['site'], 'tick': tick})
        slots = me.get('weapons') or ()
        primary = (slots[0] or {}).get('id') if slots else None
        has_role_gear = me.get('helmet') if row['side'] == 'T' else me.get('has_kit')
        if ('full_buy_spare_cash' not in row and has_role_gear and (me.get('armor') or 0) >= 50
                and primary in ('ak47', 'm4a1', 'm4a4', 'sg553', 'awp', 'scar20')
                and tick <= (observation.get('buy_deadline_tick') or -1)):
            row['full_buy_spare_cash'] = me.get('cash')
        if me.get('carrying_bomb'):
            row['carried_bomb'] = True

    def summary(self, verified):
        completed = [row for row in self.rounds.values() if 'won' in row]
        counts = Counter()
        for row in completed:
            counts['own_smokes_purchased'] += row['own_smokes_purchased']
            counts['own_smokes_thrown'] += row['own_smokes_thrown']
            if verified:
                counts['full_buy_with_300_spare'] += (row.get('full_buy_spare_cash') or 0) >= 300
            hit = row.get('first_bullet_hit')
            if hit:
                seen = row.get('first_visible_tick')
                hit['before_own_shot'] = row.get('first_shot_tick', float('inf')) > hit['tick']
                if verified:
                    hit['before_first_visible'] = seen is None or seen > hit['tick']
                    hit['before_attacker_visible'] = row.get('first_attacker_visible_tick', float('inf')) > hit['tick']
        return {'status': 'joined' if verified else 'public_only', 'physics_hz': self.hz,
                'own_trace_sha256': verified.get('sha256') if verified else None,
                'played_bundle_sha256': verified.get('source_hash') if verified else None,
                'counts': dict(counts), 'rounds': completed, 'observed_smoke_landings': self.smokes}


def evidence(focus):
    public = focus.get('public_analysis') or {}
    situation = _joined(focus, public)
    if situation is not None:
        return situation
    # Read the same cache that the background collector writes. A completed
    # analysis can be shown before the watcher next persists its focus.
    from coach.fps_match_data import SCHEMA, STORE

    seat = focus.get('seat')
    if type(seat) is int and 0 <= seat <= 9:
        try:
            match_id = str(UUID(str(focus.get('match_id'))))
            cached = json.loads((STORE / match_id / f'seat{seat}.summary.json').read_bytes())
        except (OSError, ValueError):
            cached = {}
        if cached.get('schema') == SCHEMA:
            situation = _joined(focus, cached)
            if situation is not None:
                return situation
    return {'status': 'unavailable'}


def _joined(focus, public):
    if (public.get('status') == 'verified' and public.get('match_id') == focus.get('match_id')
            and public.get('our_seat') == focus.get('seat')):
        situation = public.get('round_situation')
        if situation and situation.get('own_trace_sha256') == (focus.get('training') or {}).get('sha256'):
            return situation
    return None
