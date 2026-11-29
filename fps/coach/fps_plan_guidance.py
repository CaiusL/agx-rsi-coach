"""Bounded decision evidence from verified own-seat decisions."""

from math import atan2, degrees, dist, hypot, remainder, tau

from coach import fps_ct_hold_baseline
from coach.public_match_data import rows

SIDES = {'attack': 'T', 'defend': 'CT'}
PLAN_SIGNALS = {'default_site': ('T', 'exposed_opening'), 'expect_site': ('CT', 'exposed_opening'),
                't_departure_delay_ticks': ('T', 'exposed_opening'),
                'ct_departure_delay_ticks': ('CT', 'exposed_opening'),
                'ct_rotate_quiet_seconds': ('CT', 'covered_quiet_at_hold_s'),
                'ct_rotate_support_seconds': ('CT', 'first_other_site_ally_loss')}


def available_choices(review, choices):
    return {lever: values for lever, values in choices.items()
            if len(supporting_rounds(review, lever)) >= 2}


def supporting_rounds(review, lever):
    return [row['round'] for row in review['own_live_rounds'] if supports(lever, row)]


def supports(lever, row):
    side, signal = PLAN_SIGNALS[lever]
    if row.get('side') != side or not row.get(signal):
        return False
    if lever.startswith('ct_rotate_'):
        return bool(row.get('late_plant_response'))
    return True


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


def match_review(path, team, final_score, book, reference_sha=None):
    rounds = {}
    map_ids = set()
    teammate_zones = {}
    current_round = None
    quiet_start = quiet_tick = None
    holds = fps_ct_hold_baseline.anchors(reference_sha, book.get('tactical_schema'))
    map_sites = {}
    for row in rows(path):
        obs = row.get('observation') or {}
        index = obs.get('round_index')
        if type(index) is not int or obs.get('side') not in SIDES:
            continue
        map_id = obs.get('map_id')
        if map_id:
            map_ids.add(map_id)
        if obs.get('map'):
            map_sites = {site['id']: site for site in obs['map'].get('sites', [])}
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
        if abs(action.get('move_forward', 0)) + abs(action.get('move_right', 0)) > .1:
            summary.setdefault('first_move_s', seconds)
        hp = me.get('hp')
        if isinstance(hp, (int, float)):
            if hp < summary.get('_remaining_hp', hp):
                summary.setdefault('first_damage_s', seconds)
            summary['_remaining_hp'] = hp
        if action.get('use') in ('plant', 'defuse'):
            summary.setdefault('first_objective_request_s', seconds)
        profile = book['map_profiles'].get(map_id) or {}
        site = profile.get('default_site' if obs['side'] == 'attack' else 'expect_site')
        position = tuple(me.get(axis, float('inf')) for axis in ('x', 'y', 'z'))
        if obs['side'] == 'attack':
            destination = map_sites.get(site) or {}
            at_setup = destination.get('center') and dist(destination['center'], position) <= destination.get('radius', 4)
        else:
            hold = holds.get(map_id, {}).get(site)
            at_setup = hold and dist(hold[0], position) <= .94
        if at_setup:
            summary.setdefault('first_opening_arrival_s', seconds)
        if summary['side'] == 'CT':
            bomb = obs.get('bomb') or {}
            if bomb.get('state') == 'planted':
                summary.setdefault('first_plant_notice_s', seconds)
                if bomb.get('site') in ('A', 'B'):
                    summary.setdefault('first_observed_plant_site', {'site': bomb['site'], 's': seconds})
            home = (book['map_profiles'].get(map_id) or {}).get('expect_site')
            teammates = obs.get('teammates') or []
            hold = holds.get(map_id, {}).get(home)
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
        if ('last_alive_s' not in summary or not isinstance(before, list) or not isinstance(after, list)
                or len(before) != 2 or len(after) != 2):
            continue
        if after[team] == before[team] + 1 and after[1-team] == before[1-team]:
            summary['won'] = True
        elif after[1-team] == before[1-team] + 1 and after[team] == before[team]:
            summary['won'] = False
        else:
            continue
        damage = summary.get('first_damage_s', float('inf'))
        move = summary.get('first_move_s', float('inf'))
        response = min(summary.get('first_fire_request_s', float('inf')),
                       summary.get('first_objective_request_s', float('inf')),
                       summary.get('first_opening_arrival_s', float('inf')))
        summary['exposed_opening'] = move <= damage < response
        # A rotation trigger alone does not establish a tactical weakness.
        home = book['map_profiles'][map_id].get('expect_site')
        plant = summary.get('first_observed_plant_site') or {}
        summary['late_plant_response'] = (
            not summary['won'] and plant.get('site') in ('A', 'B') and plant['site'] != home
            and 'first_objective_request_s' not in summary
        )
        summary.pop('first_live_tick')
        summary.pop('_first_contact_cursor', None)
        summary.pop('_remaining_hp', None)
        samples.append(summary)
    if not samples:
        return None
    return {'map_id': map_id, 'score': [final_score[team], final_score[1-team]],
            'own_live_rounds': samples,
            'measurement_limits': 'Times start at the first recorded live decision. Ally loss uses the last '
                'observed coarse zone. A buy request is not a purchase receipt. First visibility is not first damage. '
                'Covered quiet measures an observed stretch near the reviewed hold with coarse teammate coverage '
                'and no visible enemy before planting. Opening exposure means HP fell after the first movement '
                'request and before the first fire or objective request. A pre-plant trigger followed by an '
                'opposite-site lost plant with no own defuse request is a rotation investigation cue. '
                'Pre-aim evidence uses the first visible target bearing and the '
                'uninterrupted 20 Hz duration when exactly one enemy stays visible. A fire request is a command; '
                'the public shot tick is separate.'}
