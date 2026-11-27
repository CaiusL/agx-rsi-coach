"""Bounded decision evidence from the verified own-seat replay of a loss."""

from math import atan2, degrees, dist, hypot, remainder, tau

from coach import fps_ct_hold_baseline
from coach.public_match_data import rows

SIDES = {'attack': 'T', 'defend': 'CT'}
MAX_ROUNDS = 16
PLAN_SIGNALS = {'default_site': ('T', None), 'expect_site': ('CT', None),
                'ct_rotate_quiet_seconds': ('CT', 'covered_quiet_at_hold_s'),
                'ct_rotate_support_seconds': ('CT', 'first_other_site_ally_loss')}


def available_choices(review, choices):
    return {lever: values for lever, values in choices.items()
            if any(supports(lever, row) for row in review['own_live_lost_rounds'])}


def supports(lever, row):
    side, signal = PLAN_SIGNALS[lever]
    return row.get('side') == side and (signal is None or bool(row.get(signal)))


def contact_sample(summary, obs, me, action, seconds):
    """Time the first uninterrupted visible target using recorded own decisions."""
    visible = obs.get('visible') or ()
    tick = obs['match_tick']
    if action.get('fire'):
        summary.setdefault('first_fire_request_s', seconds)
    if visible and 'first_visible_s' not in summary:
        summary['first_visible_s'] = seconds
        slots, slot = me.get('weapons') or (), me.get('active_slot')
        gun = (slots[slot] or {}) if type(slot) is int and 0 <= slot < len(slots) else {}
        summary['weapon_at_contact'] = gun.get('id')
        targets = [enemy for enemy in visible if type(enemy.get('seat')) is int
                   and all(isinstance(enemy.get(axis), (int, float)) for axis in ('x', 'y'))]
        if len(visible) == len(targets) == 1 and all(
                isinstance(me.get(axis), (int, float)) for axis in ('x', 'y', 'yaw')):
            enemy = targets[0]
            dx, dy = enemy['x'] - me['x'], enemy['y'] - me['y']
            summary['first_contact'] = {
                'horizontal_range_m': round(hypot(dx, dy), 1),
                'yaw_error_deg': round(abs(degrees(remainder(atan2(-dy, dx) - me['yaw'], tau))), 1),
                'weapon_ready_on_first_visible': bool((gun.get('ammo') or 0) > 0
                    and (gun.get('shot_ready') or 0) <= tick and (me.get('switch_until') or 0) <= tick
                    and not (gun.get('reload_state') or me.get('reload') or me.get('blind_ticks'))
                    and (gun.get('reload_until') or 0) <= tick),
                'continuous_visible_s': 0.,
            }
            summary['_first_contact_cursor'] = (enemy['seat'], tick - 3)
    cursor = summary.get('_first_contact_cursor')
    if cursor is None:
        return
    enemy_seat, last = cursor
    if tick - last != 3 or len(visible) != 1 or visible[0].get('seat') != enemy_seat:
        summary.pop('_first_contact_cursor')
        return
    summary['_first_contact_cursor'] = (enemy_seat, tick)
    contact = summary['first_contact']
    duration = round(seconds - summary['first_visible_s'], 2)
    contact['continuous_visible_s'] = duration
    if action.get('fire'):
        contact.setdefault('first_fire_request_delay_s', duration)


def loss_review(path, team, final_score, book, reference_sha=None):
    rounds = {}
    map_ids = set()
    teammate_zones = {}
    current_round = None
    quiet_start = quiet_tick = None
    holds = fps_ct_hold_baseline.anchors(reference_sha)
    for row in rows(path):
        obs = row.get('observation') or {}
        index = obs.get('round_index')
        if type(index) is not int or obs.get('side') not in SIDES:
            continue
        map_id = obs.get('map_id')
        if map_id:
            map_ids.add(map_id)
        action = row.get('applied_action') or row.get('action') or {}
        me = obs.get('me') or {}
        if index != current_round:
            teammate_zones.clear()
            current_round = index
            quiet_start = quiet_tick = None
        summary = rounds.setdefault(index, {'round': index + 1, 'side': SIDES[obs['side']],
                                            'opening_score': obs.get('round_wins')})
        if obs.get('phase') == 'buy':
            summary.setdefault('cash_in_buy_phase', me.get('cash'))
            if action.get('buy') not in (None, 'none'):
                summary.setdefault('first_buy_request', action['buy'])
        if obs.get('phase') != 'live' or me.get('alive') is not True:
            continue
        tick = obs['match_tick']
        first = summary.setdefault('first_live_tick', tick)
        seconds = round((tick - first) / 60, 2)
        contact_sample(summary, obs, me, action, seconds)
        if summary['side'] == 'CT':
            bomb = obs.get('bomb') or {}
            if bomb.get('state') == 'planted':
                summary.setdefault('first_plant_notice_s', seconds)
                if bomb.get('site') in ('A', 'B'):
                    summary.setdefault('first_observed_plant_site', {'site': bomb['site'], 's': seconds})
            home = (book['map_profiles'].get(map_id) or {}).get('expect_site')
            teammates = obs.get('teammates') or []
            hold = holds.get(map_id, {}).get(home)
            position = tuple(me.get(axis, float('inf')) for axis in ('x', 'y', 'z'))
            quiet = (bomb.get('state') != 'planted' and not obs.get('visible') and not me.get('blind_ticks')
                     and hold and dist(hold[0], position) <= .94 and hypot(me.get('vx', 0), me.get('vy', 0)) < .5
                     and any(mate.get('alive') is True and mate.get('zone') == home for mate in teammates))
            if quiet:
                if quiet_tick is None or not 0 < tick - quiet_tick <= 6:
                    quiet_start = tick
                quiet_tick = tick
                duration = round((tick - quiet_start) / 60, 2)
                summary['covered_quiet_at_hold_s'] = max(duration, summary.get('covered_quiet_at_hold_s', 0.))
            else:
                quiet_start = quiet_tick = None
            for mate in teammates:
                seat = mate.get('seat')
                if mate.get('alive') is True:
                    teammate_zones[seat] = mate.get('zone')
                elif mate.get('alive') is False:
                    zone = teammate_zones.pop(seat, None)
                    if bomb.get('state') != 'planted' and zone in ('A', 'B') and home and zone != home:
                        summary.setdefault('first_other_site_ally_loss', {'last_zone': zone, 's': seconds,
                            'local_enemy_visible': bool(obs.get('visible'))})
        summary['last_alive_s'] = seconds
    if len(map_ids) != 1:
        return None
    map_id, = map_ids
    if map_id not in book['map_profiles']:
        return None
    samples = []
    for index, summary in sorted(rounds.items()):
        before = summary.pop('opening_score')
        after = rounds[index + 1]['opening_score'] if index + 1 in rounds else final_score
        if (isinstance(before, list) and isinstance(after, list) and len(before) == len(after) == 2
                and after[1-team] == before[1-team] + 1 and after[team] == before[team]
                and 'last_alive_s' in summary):
            summary.pop('first_live_tick')
            summary.pop('_first_contact_cursor', None)
            samples.append(summary)
    if not samples:
        return None
    return {'map_id': map_id, 'score': [final_score[team], final_score[1-team]],
            'own_live_lost_rounds': samples[-MAX_ROUNDS:],
            'measurement_limits': 'Times start at the first recorded live decision. Ally loss uses the last '
                'observed coarse zone. A buy request is not a purchase receipt. First visibility is not first damage. '
                'Covered quiet measures an observed stretch near the reviewed hold with coarse teammate coverage '
                'and no visible enemy before planting. Pre-aim evidence uses the first visible target bearing and the '
                'uninterrupted 20 Hz duration when exactly one enemy stays visible. A fire request is a command; '
                'the public shot tick is separate.'}
