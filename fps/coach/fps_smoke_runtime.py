"""Source for the isolated smoke-plan trial adapter."""

import math


def _apply_smoke_plan(obs, action):
    """Execute one prequalified quiet support throw using only own-seat inputs."""
    phase = obs.get('phase')
    if phase not in ('buy', 'live'):
        return action
    map_obj = MEM.get('map') or {}
    side = obs.get('side')
    plans = SMOKE_LINEUPS.get(map_obj.get('id'), {}).get(side)
    geometry = MEM.get('nav_geometry')
    if not plans or geometry is None or not geometry.ready:
        return action
    me = obs.get('me') or {}
    if not me.get('alive'):
        MEM.pop('smoke_attempt', None)
        return action
    key = (obs.get('round_index'), geometry.identity, side)
    state = MEM.get('smoke_attempt')
    if state is None or state['key'] != key:
        state = {'key': key, 'phase': 'idle', 'bought': False}
        MEM['smoke_attempt'] = state
    if state['phase'] == 'done':
        return action
    bomb = obs.get('bomb') or {}
    tick = obs.get('match_tick', 0)
    if side == 'attack':
        site = _planned_site_letter(map_obj, 'attack')
        eligible = bomb.get('state') == 'held' and not me.get('carrying_bomb')
    else:
        site = bomb.get('site')
        eligible = bomb.get('state') == 'planted' and bool(me.get('has_kit'))
    plan = plans.get(site)
    owned_smoke = 'smokegrenade' in (me.get('throwable_kinds') or ())
    if phase == 'buy':
        if side == 'defend':
            plan = next(iter(plans.values()))
        slots = me.get('weapons') or ()
        primary = (slots[0] or {}).get('id') if slots else None
        loadout = ((eligible and primary == 'ak47' and me.get('helmet')) if side == 'attack'
                   else (primary in ('m4a1', 'm4a4', 'scar20') and me.get('has_kit')))
        if (plan and geometry.identity == plan['map_sha256'] and loadout
                and not state['bought'] and not owned_smoke and not action.get('buy')
                and (me.get('armor') or 0) >= 50
                and (me.get('cash') or 0) >= 300 and _in_buy(obs)):
            state['bought'] = True
            return {**action, 'buy': 'smokegrenade'}
        return action

    step = state['phase']
    eligible = eligible and plan and geometry.identity == plan['map_sha256']
    if step != 'idle':
        eligible = eligible and site == state['site']
    if side == 'defend' and eligible:
        remaining = (bomb.get('fuse_end_tick') or 0) - tick
        # Keep a kit defuse and travel reserve. Once the smoke is in the
        # air, spend the same certified time budget against its actual guard.
        reserve = plan['retake_reserve_ticks']
        if step == 'wait':
            reserve += max(0, state['until'] - tick)
        elif step in ('idle', 'align', 'prime'):
            reserve += plan['bloom_guard_ticks'] + (100 if step == 'idle' else max(0, state['deadline']-tick))
        eligible = remaining >= reserve
    if step == 'idle':
        if (not eligible or not owned_smoke or not me.get('grounded')
                or tick < (me.get('throw_ready') or 0) or (me.get('ammo') or 0) <= 0
                or not (action.get('move_forward') or action.get('move_right'))):
            return action
        x, y, z = plan['trigger']
        if ((me['x']-x)**2 + (me['y']-y)**2 > plan['trigger_radius']**2 or abs(me['z']-z) > .24
                or MEM.get('peek') or action.get('jump') or action.get('crouch')):
            return action
    if (not eligible or obs.get('visible') or me.get('blind_ticks') or action.get('fire')
            or action.get('use') or action.get('reload') or tick < MEM.get('alert_until', 0)
            or any(sound.get('distance_band') == 'near' and sound.get('direction') != 'self'
                   for sound in obs.get('sounds') or ())):
        if step != 'idle':
            state['phase'] = 'done'
        return {**action, 'throw_state': 'cancel'} if step in ('prime', 'release') else action
    if step == 'wait' and tick >= state['until']:
        state['phase'] = 'done'
        return action
    if step == 'release' and not owned_smoke:
        state.update(phase='wait', until=tick + plan['bloom_guard_ticks'])
        step = 'wait'
    if step == 'idle':
        state.update(phase='align', deadline=tick + 100, site=site)
        step = 'align'
    if step != 'wait' and (tick > state['deadline'] or not owned_smoke or not me.get('grounded')):
        state['phase'] = 'done'
        return {**action, 'throw_state': 'cancel'} if step in ('prime', 'release') else action

    # This hold and camera orientation are specific to the utility action.
    # All travel, recoil, fighting and objective actions use the original policy.
    hold = {**action, 'move_forward': 0., 'move_right': 0., 'yaw_rate': 0., 'pitch_rate': 0.,
            'jump': False, 'crouch': False}
    if step == 'wait':
        return {**hold, 'yaw_rate': action.get('yaw_rate', 0.), 'pitch_rate': action.get('pitch_rate', 0.)}
    if step == 'release':
        return hold
    yaw_delta = (plan['yaw'] - me['yaw'] + math.pi) % math.tau - math.pi
    pitch_delta = plan['pitch'] - me['pitch']
    hold['yaw_rate'] = max(-1., min(1., yaw_delta / .15))
    hold['pitch_rate'] = max(-1., min(1., pitch_delta / .10))
    x, y, z = plan['launch']
    stopped = math.hypot(me['vx'], me['vy']) <= .005 and abs(me.get('vz') or 0.) <= .005
    at_launch = (abs(me['z']-z) <= .035
                 and (me['x']-x)**2 + (me['y']-y)**2 <= plan['launch_radius']**2)
    if stopped and not at_launch:
        state['phase'] = 'done'
        return {**action, 'throw_state': 'cancel'} if step == 'prime' else action
    if not stopped or me.get('crouch') or abs(yaw_delta) > .003 or abs(pitch_delta) > .003:
        return hold
    if step == 'align':
        state.update(phase='prime', prime_tick=tick)
        return {**hold, 'throw': 'smokegrenade', 'throw_state': 'prime', 'throw_mode': plan['mode']}
    if tick >= max(state['prime_tick'] + 12, me.get('throw_ready') or 0):
        state.update(phase='release', deadline=tick + 15)
        return {**hold, 'throw': 'smokegrenade', 'throw_state': 'release', 'throw_mode': plan['mode']}
    return hold
