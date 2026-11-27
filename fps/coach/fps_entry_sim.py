"""Paired FPS game-entry fixtures. Their outputs describe the local game model only."""
import math
from collections import Counter

from coach.fps_encounters import positional_sound
from coach.fps_geometry import aim_errors
from coach.fps_interactions import CONTRACT, Utilities
from coach.fps_training_geometry import Cover
from coach.gate_fps import action_error

DT = .05
BUY_STEPS = 120
LIVE_STEPS = 240
PLANT_STEP = 160
ROLE_STEPS = PLANT_STEP + LIVE_STEPS
ROLE_PAIRS = (('attacker_carrier', 'defender_retake'), ('attacker_support', 'defender_preplant'))
HALF_VIEW = math.pi / 3
MIN_TASK_SECONDS = .25
LIMITS = ('Synthetic cover, projectile and visibility assumptions. The reference opponent has a fixed '
          'camera and no return fire. Carrier and retake fixtures start at their objective phase. Support and pre-plant defense require site access before a timed plant and subsequent access to the planted site.  The player receives stereo sound categories, own actions and inventory, '
          'visible enemy parts and public geometry. A paired replay keeps purchases and throws and disables '
          'only their visual effects. Results measure route access and exposure in the fixture, not match wins. '
          'Task time credit requires five protected decisions and five fewer exposed decisions on the same candidate with effects disabled, without a slower arrival beyond one tick. A translated layout with a small endpoint shift and a reused second round test each claimed response. Five stationary objective decisions represent access, not a completed plant or defuse.')


def _bearing(origin, target):
    return math.atan2(origin[1] - target[1], target[0] - origin[0])


def _in_view(origin, yaw, target):
    return math.cos(_bearing(origin, target) - yaw) >= math.cos(HALF_VIEW)


def _clock(ready_at, live_start):
    return live_start + math.ceil(ready_at * 60 - 1e-8) if ready_at > 0 else 0


def _own_receipts(events):
    receipts = []
    for event in events:
        if 'action' in event:
            receipts.append(event)
        else:
            ok = event['type'] != 'throw_rejected'
            receipts.append({'action': 'throw', 'ok': ok, 'reason': event.get('reason', 'ok'),
                             'events': [dict(event)] if ok else []})
    return receipts


def _buy(item, inventory, cash, time, near_spawn, receipts, stages, tick):
    if item not in CONTRACT['utilities']:
        return cash
    price = CONTRACT['utilities'][item]['price']
    stages['purchase_requests'] += 1
    ok = time < 25 and near_spawn and cash >= price and inventory[item] < (2 if item == 'flashbang' else 1)
    receipt = {'action': 'buy', 'ok': ok, 'reason': 'ok' if ok else 'unavailable', 'events': []}
    if ok:
        inventory[item] += 1
        stages['purchases'] += 1
        stages[('purchases', item)] += 1
        receipt.update(item_id=None, price=price, events=[
            {'type': 'cash', 'reason': 'buy', 'before': cash, 'after': cash - price, 'delta': -price, 'tick': tick},
            {'type': 'buy', 'kind': item, 'price': price, 'tick': tick}])
        cash -= price
    receipts.append(receipt)
    return cash


def _role(index):
    return ROLE_PAIRS[index // 6][index % 2]


def _bomb(attacker, carrier, planted, position, known, fuse_end):
    if planted:
        result = {'state': 'planted', 'fuse_end_tick': fuse_end}
        if attacker or known:
            result.update(id='reference:bomb', carrier=None, position=list(position), site='B')
        return result
    if attacker:
        return {'state': 'held', 'fuse_end_tick': None, 'id': 'reference:bomb',
                'carrier': 0 if carrier else 1, 'position': list(position), 'site': None}
    return {'state': 'unknown', 'fuse_end_tick': None}


def _run(agent, index, round_index=0, reset=True, effects=True, holdback=False):
    role = _role(index)
    changing_role = index >= 6
    inventory_case = index % 6
    sign = -1 if index % 2 else 1
    offset_x, offset_y = (21., 16.) if holdback else (0., 0.)
    def point(x, y, z=0.):
        return [offset_x + x, offset_y + sign * y, z]

    start = point(2., 8.)
    site_a = point(18.35 if holdback else 18., 12.)
    site_b = point(19., 3.) if changing_role else site_a
    goal = site_a
    enemy = point(18., 8., 2.4 if inventory_case in (2, 3) else 0.)
    opponent_spawn = point(22., 2.)
    enemy_eye = [enemy[0], enemy[1], enemy[2] + 1.62]
    enemy_yaw = _bearing(opponent_spawn, point(19., 9.)) if changing_role else math.pi
    teammate = [start[0] - 1, start[1], 1.62]
    polygon = [point(x, y)[:2] for x, y in ((9., 7.), (11., 7.), (11., 11.), (9., 11.))]
    cover = Cover([{'polygon_xy': polygon, 'height_range_m': [0., 2.4]}])
    utilities = Utilities(cover)
    inventory = Counter({'smokegrenade': 1, 'flashbang': 1}) if inventory_case < 2 else Counter()
    cash = 900 if inventory_case in (2, 3) else 0
    side = 'attack' if index % 2 == 0 else 'defend'
    carrier = role == 'attacker_carrier'
    objective = 'plant' if carrier else 'defuse'
    radius = 4. if side == 'attack' else 2.8
    position = list(start)
    previous = list(position)
    yaw = pitch = blind_until = enemy_blind = fire_ready = 0.
    crouching = False
    path = protected = self_blind = unprotected = protected_task = protected_role = 0.
    enemy_hp = 100.
    advantaged_contacts = team_blind = settled = 0
    arrived = False
    preplant_access = False
    planted_observed = False
    ammo = 30
    nearest = math.dist(start, goal)
    stages = Counter()
    timeline = {}
    nodes = [{'id': str(i), 'position': p} for i, p in enumerate((start, point(8., 8.), point(8., 12.), goal))]
    edges = [{'from': str(i), 'to': str(i + 1), 'kind': 'walk'} for i in range(3)]
    if changing_role:
        nodes.extend([{'id': 'B', 'position': site_b}, {'id': 'opp', 'position': opponent_spawn}])
        edges.extend([{'from': '3', 'to': 'B', 'kind': 'walk'}, {'from': 'opp', 'to': 'B', 'kind': 'walk'}])
    own_name, opp_name = ('T', 'CT') if side == 'attack' else ('CT', 'T')
    spawns = {own_name: [{'position': start, 'yaw': 0., 'nav_id': '0'}],
              opp_name: [{'position': opponent_spawn, 'yaw': math.pi, 'nav_id': 'opp' if changing_role else '3'}]}
    map_row = {'id': 'utility-reference', 'bounds': {'min': [offset_x, offset_y - 14., 0.], 'max': [24. + offset_x, 14. + offset_y, 6.]},
               'spawns': spawns, 'nav': {'nodes': nodes, 'edges': edges},
               'boxes': [{'id': 'block', 'x': offset_x + 10., 'y': offset_y + sign * 9., 'z': 0., 'w': 2., 'd': 4., 'h': 2.4}],
               'sites': [{'id': site, 'center': center, 'radius': 4.} for site, center in [('A', site_a), ('B', site_b)]],
               'route_landmarks': {'A': site_a, 'B': site_b}}
    if reset and hasattr(agent, 'init'):
        agent.init({'seat': 0, 'role': 0, 'seed': 421, 'contract_id': 'rsi-fps-5.5', 'rules_version': 'rsi-fps-5.5', 'weights_dir': '.'})
    if hasattr(agent, '_gate_empty_errors'):
        agent._gate_empty_errors = []
    tick_base = round_index * 3000
    live_start = tick_base + BUY_STEPS * 3
    errors = []
    horizon = ROLE_STEPS if changing_role else LIVE_STEPS
    for tick in range(BUY_STEPS + horizon):
        live_step = tick - BUY_STEPS
        live = live_step >= 0
        time = live_step * DT
        planted = live and (role == 'defender_retake' or changing_role and live_step >= PLANT_STEP)
        if changing_role and live_step == PLANT_STEP:
            goal = site_b
            nearest = math.dist(position, goal)
            timeline['plant_s'] = round(time, 2)
        planted_observed |= planted
        # For the role-transition fixtures, an independent game actor enters the
        # scene on a fixed clock. It does not respawn or follow the tested agent.
        actor_active = live and (not changing_role or live_step >= 100)
        if changing_role:
            fraction = max(0., min(1., (live_step - 100) / 70))
            enemy = point(22. - 3. * fraction, 2. + 7. * fraction, 2.4 if inventory_case in (2, 3) else 0.)
            enemy_eye = [*enemy[:2], enemy[2] + 1.62]
        match_tick = tick_base + tick * 3
        eye = [*position[:2], position[2] + (.95 if crouching else 1.62)]
        sight = cover.visible(eye, enemy_eye) and not (effects and utilities.obscured(eye, enemy_eye, time))
        visible = actor_active and enemy_hp > 0 and sight and _in_view(eye, yaw, enemy_eye) and time >= blind_until
        bomb_known = (cover.visible(eye, [*goal[:2], goal[2] + .25]) and _in_view(eye, yaw, goal)
                      and time >= blind_until and not (effects and utilities.obscured(eye, goal, time)))
        # The teammate carrier on the support fixture follows a fixed connected
        # waypoint sequence; its position is legal for the attacking team.
        if role == 'attacker_support' and not planted:
            carrier_path = (start, point(8., 8.), point(8., 12.), site_a, site_b)
            leg = max(0., min(4., live_step / (PLANT_STEP / 4)))
            edge = min(3, int(leg))
            bomb_position = [a + (b - a) * (leg - edge) for a, b in zip(carrier_path[edge], carrier_path[edge + 1])]
        else:
            bomb_position = position if carrier else goal
        if role == 'attacker_support':
            teammate = [*bomb_position[:2], bomb_position[2] + 1.62]
        bomb = _bomb(side == 'attack', carrier, planted, bomb_position, bomb_known,
                     live_start + (PLANT_STEP * 3 if changing_role else 0) + 2400)
        shot_ready = _clock(fire_ready, live_start)
        me = {'x': position[0], 'y': position[1], 'z': position[2], 'yaw': yaw, 'pitch': pitch, 'alive': True, 'hp': 100.,
              'vx': (position[0] - previous[0]) / DT, 'vy': (position[1] - previous[1]) / DT, 'vz': 0., 'grounded': True,
              'crouch': crouching, 'cash': cash, 'armor': 100., 'helmet': True, 'ammo': ammo, 'active_slot': 0, 'reload': 0., 'switch_until': 0,
              'throw_ready': _clock(utilities.ready_at, live_start), 'throwable_kinds': list(inventory.elements()),
              'throwables': [f'item:{k}:{i}' for k, count in inventory.items() for i in range(count)],
              'blind_ticks': max(0, math.ceil((blind_until - time) * 60)) if live else 0, 'weapon_status': None,
              'shot_ready': shot_ready, 'slots': {'primary': 'item:0', 'secondary': 'item:1', 'knife': 'item:2', 'kit': 'item:3'},
              'carrying_bomb': carrier, 'has_kit': True,
              'weapons': [{'id': 'mp9', 'ammo': ammo, 'shot_ready': shot_ready, 'aim_punch': {'yaw': 0., 'pitch': 0.},
                           'trigger_state': {'pressed': False}}, {'id': 'usp', 'ammo': 12}, {'id': 'knife', 'ammo': 0}]}
        target = {'seat': 5, 'team': 1, 'x': enemy[0], 'y': enemy[1], 'z': enemy[2], 'yaw': enemy_yaw, 'pitch': 0.,
                  'crouch': False, 'lean': 0., 'parts': ['head', 'chest'], 'weapon': 'pistol'}
        observation = {'rules_version': 'rsi-fps-5.5', 'phase': 'live' if live else 'buy', 'match_tick': match_tick, 'round_tick': tick * 3,
                       'round_index': round_index, 'seat': 0, 'team': 0, 'side': side, 'attack_team': 0 if side == 'attack' else 1,
                       'role': 0, 'buy_deadline_tick': live_start + 1500, 'me': me, 'visible': [target] if visible else [],
                       'teammates': [{'seat': 1, 'alive': True, 'cash': 0, 'zone': None, 'equipment': ['usp', 'knife']}],
                       'messages': [], 'heard': [], 'sounds': [positional_sound('footstep', _bearing(position, enemy) - yaw, math.dist(position, enemy))] if live_step in ((100, 135, 155) if changing_role else (0, 1, 2, 35)) and actor_active and enemy_hp > 0 else [],
                       'receipts': _own_receipts(utilities.receipts), 'world_items': [],
                       'bomb': bomb,
                       'map_id': map_row['id'], 'static_schema_hash': 'reference'}
        utilities.receipts = []
        if round_index == 0 and tick == 0:
            observation['map'] = map_row
        try:
            action = agent.act(observation)
            issue = action_error(action)
            if issue:
                raise ValueError(issue)
            if getattr(agent, '_gate_empty_errors', []):
                raise ValueError('Suppressed policy error: ' + str(agent._gate_empty_errors[0]))
        except Exception as exc:
            errors.append(type(exc).__name__ + ': ' + str(exc))
            break
        cash = _buy(action.get('buy'), inventory, cash, time, math.dist(position, start) < 3., utilities.receipts, stages, match_tick)
        if not live:
            continue
        previous = list(position)
        yaw += max(-1., min(1., action.get('yaw_rate', 0))) * 3. * DT
        pitch = max(-1.2, min(1.2, pitch + action.get('pitch_rate', 0) * 2. * DT))
        was_primed = utilities.primed is not None
        released = utilities.counts['released']
        detonations = utilities.counts['detonated']
        utilities.command(action, time, position, yaw, pitch, inventory, busy=bool(action.get('fire') or action.get('reload')))
        if not was_primed and utilities.primed is not None:
            stages['primes'] += 1
            timeline.setdefault('first_prime_s', round(time, 2))
        if utilities.counts['released'] > released:
            timeline.setdefault('first_release_s', round(time, 2))
        forward = action.get('move_forward', 0)
        right = action.get('move_right', 0)
        crouching = bool(action.get('crouch'))
        speed = 4.8 * (.55 if crouching or action.get('walk') else 1.) / max(1., math.hypot(forward, right))
        next_pos = [position[0] + (math.cos(yaw) * forward + math.sin(yaw) * right) * speed * DT,
                    position[1] + (-math.sin(yaw) * forward + math.cos(yaw) * right) * speed * DT, 0.]
        if offset_x <= next_pos[0] <= 24 + offset_x and abs(next_pos[1] - offset_y) <= 14 and cover.sweep(position, next_pos, height=1.05 if crouching else 1.72):
            position = next_pos
        post_eye = [*position[:2], position[2] + (.95 if crouching else 1.62)]
        utilities.advance(time)
        if utilities.counts['detonated'] > detonations:
            timeline.setdefault('first_detonation_s', round(time, 2))
        if effects:
            blind_until = max(blind_until, time + utilities.pending_blindness(post_eye, yaw, time))
            enemy_blind = max(enemy_blind, time + utilities.pending_blindness(enemy_eye, enemy_yaw, time))
            team_blind += int(utilities.pending_blindness(teammate, 0., time) > .5)
        moved = math.dist(position, previous)
        distance = math.dist(position, goal)
        path += moved
        # Credit new progress only. Oscillating over a previously traversed segment earns nothing.
        progress = max(0., nearest - distance)
        nearest = min(nearest, distance)
        role_site = (distance < 5. or role == 'attacker_support' and math.dist(position, site_b) < 5.)
        if changing_role and not planted and role_site:
            preplant_access = True
            timeline.setdefault('preplant_access_s', round(time, 2))
        has_attempted_wrong_use = action.get('use') in ('plant', 'defuse')
        if role == 'attacker_support':
            # The attacking team knows its planted objective's position.
            # Smoke may cover it while support watches a public approach.
            objective_use = (planted and distance < 5. and not has_attempted_wrong_use and
                             (_in_view(post_eye, yaw, site_b) or _in_view(post_eye, yaw, opponent_spawn))
                             and time >= blind_until)
        else:
            objective_use = ((carrier or planted) and distance < radius and moved < .005 and action.get('use') == objective)
        active_site_task = (changing_role and not planted and role_site and not has_attempted_wrong_use
                            and (_in_view(post_eye, yaw, opponent_spawn) or _in_view(post_eye, yaw, bomb_position)
                                 and role == 'attacker_support'))
        raw_line = actor_active and enemy_hp > 0 and _in_view(enemy_eye, enemy_yaw, post_eye) and cover.visible(post_eye, enemy_eye)
        masked = effects and (utilities.obscured(post_eye, enemy_eye, time) or time < enemy_blind)
        if raw_line:
            timeline.setdefault('first_exposure_opportunity_s', round(time, 2))
            timeline['last_exposure_opportunity_s'] = round(time, 2)
            if not masked:
                unprotected += DT
            elif time >= blind_until:
                timeline.setdefault('first_protection_s', round(time, 2))
                protected += progress
                if active_site_task:
                    protected_role += DT
                if progress > .005 or objective_use or active_site_task:
                    protected_task += DT
        self_blind += DT * (time < blind_until)
        if action.get('fire') and time >= fire_ready and ammo > 0:
            fire_ready = time + .07
            ammo -= 1
            post_me = {'x': position[0], 'y': position[1], 'z': position[2], 'crouch': crouching}
            if visible and cover.visible(post_eye, enemy_eye) and not (effects and utilities.obscured(post_eye, enemy_eye, time)) and time >= blind_until:
                if any(e <= tolerance for e, _, tolerance, _ in aim_errors(post_me, [target], yaw, pitch)):
                    enemy_hp -= 26.
                    if raw_line and time < enemy_blind:
                        advantaged_contacts += 1
        settled = settled + 1 if objective_use else 0
        if settled >= 5 and (not changing_role or preplant_access):
            arrived = True
            break
    errors = list(dict.fromkeys(errors + [str(e) for e in getattr(agent, '_gate_empty_errors', [])]))[:3]
    return {'name': f'entry-{index}', 'side': side, 'objective_context': role,
            'starting_bomb_state': 'held' if side == 'attack' else 'planted' if role == 'defender_retake' else 'unknown',
            'objective_checkpoints': {'preplant_access': preplant_access if changing_role else None,
                                     'planted_observed': planted_observed, 'followup_access': arrived if changing_role else None},
            'objective_timeout_s': horizon * DT, 'requires_purchase': inventory_case in (2, 3), 'inventory_available': inventory_case < 4,
            'arrived': arrived, 'elapsed_s': round(max(0., (tick - BUY_STEPS + 1) * DT), 2), 'protected_progress_m': round(protected, 3),
            'unprotected_exposure_s': round(unprotected, 3), 'protected_task_s': round(protected_task, 3), 'protected_role_s': round(protected_role, 3),
            'self_blind_s': round(self_blind, 3), 'teammate_flash_events': team_blind, 'path_m': round(path, 3),
            'purchase_requests': stages['purchase_requests'], 'purchases': stages['purchases'], 'primes': stages['primes'],
            'releases': utilities.counts['released'], 'detonations': utilities.counts['detonated'],
            'purchased_by_kind': {k: stages[('purchases', k)] for k in CONTRACT['utilities'] if stages[('purchases', k)]},
            'released_by_kind': {k: utilities.counts[k] for k in CONTRACT['utilities'] if utilities.counts[k]},
            'rejected_requests': utilities.counts['rejected'], 'errors': errors, 'advantaged_contacts': advantaged_contacts,
            'timeline': timeline}


def _score(row, control=None):
    row['effect_control'] = None
    row['exposure_saved_s'] = None
    row['protection_basis'] = None
    if control is not None:
        row['effect_control'] = {k: control[k] for k in ('arrived', 'elapsed_s', 'unprotected_exposure_s', 'errors', 'releases')}
        if not control['errors']:
            row['exposure_saved_s'] = round(control['unprotected_exposure_s'] - row['unprotected_exposure_s'], 3)
    if row['errors']:
        stage = 'runtime_error'
    elif not row['releases']:
        stage = 'rejected_request' if row['rejected_requests'] else 'primed_without_release' if row['primes'] else 'purchased_without_release' if row['purchases'] else 'no_release'
    elif not row['detonations']:
        stage = 'released_without_detonation'
    elif not row['arrived']:
        stage = 'objective_not_reached'
    elif row['self_blind_s'] > .75 or row['teammate_flash_events']:
        stage = 'self_or_teammate_flash'
    else:
        if row['protected_progress_m'] >= 2.:
            row['protection_basis'] = 'protected_route_progress'
        elif row['advantaged_contacts']:
            row['protection_basis'] = 'advantaged_contact'
        elif (row['protected_task_s'] >= MIN_TASK_SECONDS and control and control['arrived'] and not control['errors']
              and row['exposure_saved_s'] >= MIN_TASK_SECONDS and row['elapsed_s'] <= control['elapsed_s'] + DT + 1e-8):
            row['protection_basis'] = 'paired_exposure_reduction'
        stage = 'protected_entry' if row['protection_basis'] else 'effect_without_task_protection'
        times = row['timeline']
        if not row['protection_basis'] and 'first_protection_s' not in times:
            if 'last_exposure_opportunity_s' not in times:
                stage = 'no_exposure_opportunity'
            elif times.get('first_detonation_s', 0) > times['last_exposure_opportunity_s']:
                stage = 'effect_after_exposure_window'
            else:
                stage = 'effect_missed_exposure'
    row['protected_entry'] = row['protection_basis'] is not None
    row['stage'] = stage
    return row


def _failed(index, exc):
    return {'name': f'entry-{index}', 'objective_context': _role(index), 'inventory_available': index % 6 < 4, 'arrived': False,
            'elapsed_s': 0., 'protected_progress_m': 0., 'unprotected_exposure_s': 0., 'protected_task_s': 0., 'protected_role_s': 0.,
            'self_blind_s': 0., 'teammate_flash_events': 0, 'path_m': 0., 'purchase_requests': 0, 'purchases': 0, 'primes': 0,
            'releases': 0, 'detonations': 0, 'rejected_requests': 0, 'advantaged_contacts': 0, 'released_by_kind': {}, 'purchased_by_kind': {},
            'errors': [type(exc).__name__ + ': ' + str(exc)[:300]], 'timeline': {}}


def audit(agent):
    rows = []
    for index in range(6 * len(ROLE_PAIRS)):
        try:
            row = _run(agent, index)
            if row['releases']:
                repeated = _run(agent, index, round_index=1, reset=False)
                control = _run(agent, index, effects=False)
                paired_round = _run(agent, index, round_index=1, reset=False, effects=False) if repeated['releases'] else None
                _score(repeated, paired_round)
                _score(row, control)
                if row['protected_entry']:
                    shifted = _run(agent, index, holdback=True)
                    shifted_control = _run(agent, index, holdback=True, effects=False) if shifted['releases'] else None
                    _score(shifted, shifted_control)
                    row['holdback'] = {k: shifted[k] for k in ('arrived', 'protected_entry', 'stage', 'errors')}
                    row['holdback']['control_errors'] = (shifted_control or {}).get('errors', [])
                row['round_reset'] = {k: repeated[k] for k in ('arrived', 'protected_entry', 'releases', 'errors', 'stage')}
                row['round_reset']['control_errors'] = (paired_round or {}).get('errors', [])
            else:
                _score(row)
        except Exception as exc:
            row = _score(_failed(index, exc))
        rows.append(row)
    return {'cases': rows, 'eligible_cases': sum(r['inventory_available'] for r in rows), 'protected_entries': sum(r['protected_entry'] for r in rows),
            'arrivals': sum(r['arrived'] for r in rows), 'self_blind_s': round(sum(r['self_blind_s'] for r in rows), 3),
            'teammate_flash_events': sum(r['teammate_flash_events'] for r in rows),
            'runtime_errors': sum(len(run.get('errors', [])) + len(run.get('control_errors', [])) for r in rows
                                  for run in (r, r.get('round_reset', {}), r.get('holdback', {}), r.get('effect_control') or {})),
            'limits': LIMITS}


def compare(before, after):
    old = {r['name']: r for r in before['cases']}
    pairs = [(old[r['name']], r) for r in after['cases']]
    lost = [new['name'] for prior, new in pairs if prior['arrived'] and not new['arrived']]
    applicable = any(r.get('primes', 0) or r['releases'] or r['rejected_requests'] or r.get('purchase_requests', 0)
                     for r in before['cases'] + after['cases'])
    regressions = []
    if after['runtime_errors'] > before['runtime_errors']:
        regressions.append('utility_runtime')
    if applicable:
        if lost:
            regressions.append('utility_lost_arrival')
        if any(new['self_blind_s'] > prior['self_blind_s'] + .75 for prior, new in pairs):
            regressions.append('utility_self_blind')
        if any(new['teammate_flash_events'] > prior['teammate_flash_events'] for prior, new in pairs):
            regressions.append('utility_team_blind')
        if any(new['rejected_requests'] > prior['rejected_requests'] + (2 if new['inventory_available'] else 0) for prior, new in pairs):
            regressions.append('utility_inventory_or_cadence')
        if any(r['protected_entry'] and not r.get('round_reset', {}).get('protected_entry') for r in after['cases']):
            regressions.append('utility_round_reset')
        if any(r['protected_entry'] and not r.get('holdback', {}).get('protected_entry') for r in after['cases']):
            regressions.append('utility_holdback')
    gain = after['protected_entries'] > before['protected_entries'] and not regressions
    case_deltas = [{'name': r['name'], 'objective_context': r.get('objective_context'), 'stage': r.get('stage'), 'protection_basis': r.get('protection_basis'),
                    'protected_task_s': r.get('protected_task_s'), 'exposure_saved_s': r.get('exposure_saved_s'),
                    'baseline_exposure_s': prior['unprotected_exposure_s'], 'candidate_exposure_s': r['unprotected_exposure_s']}
                   for prior, r in pairs]
    return {'gain': gain, 'applicable': bool(applicable), 'baseline': before['protected_entries'], 'candidate': after['protected_entries'],
            'lost_arrivals': lost, 'regressions': regressions, 'case_deltas': case_deltas, 'limits': LIMITS}
