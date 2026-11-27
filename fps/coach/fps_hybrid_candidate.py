"""Build a pinned ML travel candidate from an exact uploaded FPS source."""
import ast
import hashlib
import re
from pathlib import Path

from coach.config import ROOT


HOOK = '''
def _hybrid_travel(observation, rule):
    """ML may propose quiet travel controls; the rules own all priorities."""
    controller = MEM.get('nav_ml')
    stats = MEM.setdefault('nav_ml_stats', {'applied': 0, 'fallbacks': 0, 'preemptions': {}})
    me = observation.get('me') or {}
    tick = observation.get('match_tick', observation.get('round_tick', 0))
    def fallback(reason):
        if controller is not None:
            controller.suspend(reason)
        stats['fallbacks'] += 1
        stats['preemptions'][reason] = stats['preemptions'].get(reason, 0) + 1
        MEM['nav_ml_active'] = False
        return rule
    if controller is None or not controller.ready:
        return fallback('unavailable')
    if observation.get('phase') != 'live' or not me.get('alive', True) or 'x' not in me:
        return fallback('phase')
    bomb = observation.get('bomb') or {}
    if observation.get('side') == 'defend' and bomb.get('state') == 'planted':
        return fallback('retake_priority')
    if observation.get('round_tick', 0) < seat_departure_tick(observation.get('seat', MEM.get('seat', 0))):
        return fallback('departure_hold')
    goal = MEM.get('goal')
    key = ((MEM.get('map') or {}).get('id'), observation.get('round_index'), goal)
    if key != MEM.get('nav_ml_goal_key'):
        controller.suspend('goal_change')
        MEM['nav_ml_goal_key'] = key
    if NAV_ML_MAPS and not any(str(key[0]).startswith(name) for name in NAV_ML_MAPS):
        return fallback('map_fallback')
    if any(enemy.get('alive', True) for enemy in observation.get('visible') or []):
        return fallback('combat')
    if rule.get('fire') or rule.get('use') in ('plant', 'defuse'):
        return fallback('objective_or_fire')
    if tick < MEM.get('alert_until', 0) or observation.get('sounds'):
        return fallback('threat_cue')
    last_enemy = MEM.get('last_enemy')
    if last_enemy and (observation.get('round_tick', 0) - MEM.get('last_enemy_tick', 0) < 160):
        return fallback('recent_contact')
    if MEM.get('peek') is not None or me.get('ladder_id') or me.get('movement_mode') == 'ladder':
        return fallback('peek_or_ladder')
    if tick < MEM.get('escape_until', 0) or rule.get('jump'):
        return fallback('rule_recovery')
    if math.hypot(rule.get('move_forward', 0), rule.get('move_right', 0)) <= .2:
        return fallback('intentional_hold')
    if any(rule.get(name) for name in ('walk', 'sprint', 'lean')):
        return fallback('movement_modifier')
    route = MEM.get('route') or []
    geometry = MEM.get('nav_geometry')
    if not route or not goal or geometry is None or not geometry.ready or not geometry.validated_graph:
        return fallback('unchecked_route')
    pos = (me['x'], me.get('y', 0), me.get('z', 0))
    target = route[0]
    if not NAV_ML_MIN_RANGE <= dist3(pos, target) <= 10.:
        return fallback('precision_or_long_leg')
    if observation.get('side') == 'defend' and dist3(pos, goal) < 3.:
        return fallback('defensive_setup')
    if not me.get('grounded') or not geometry.clear(pos, target):
        return fallback('unsupported_connection')
    if NAV_ML_MODE == 'recovery':
        anchor = MEM.get('nav_ml_anchor')
        if anchor is None or dist3(pos, anchor['pos']) >= .25:
            MEM['nav_ml_anchor'] = {'pos': pos, 'tick': tick}
            return fallback('rule_progress')
        if tick - anchor['tick'] < 24:
            return fallback('rule_progress')
    speed = weapon_speed(me, rule.get('weapon_slot', me.get('active_slot')))
    if speed is None:
        return fallback('unknown_speed')
    controller.bind_geometry(geometry)
    proposal = controller.propose(me, target, speed, tick)
    if proposal is None:
        return fallback('policy_fallback')
    # The current route was checked for walking. Existing rule jump recovery
    # stays responsible for unsupported transitions and significant rises.
    if proposal.get('jump') and target[2] - pos[2] < .08:
        return fallback('unjustified_jump')
    action = dict(rule)
    for name in ('move_forward', 'move_right', 'yaw_rate', 'pitch_rate', 'crouch', 'jump'):
        if name in proposal:
            action[name] = proposal[name]
    controller.record(me, action, tick, active=True)
    MEM['nav_ml_active'] = True
    stats['applied'] += 1
    return action
'''


BUDGET_ACT = '''def act(observation):
    token = (observation.get('round_index'), observation.get('match_tick', observation.get('round_tick', 0)))
    MEM['nav_frame_token'] = token
    me = observation.get('me') or {}
    MEM['nav_current_pose'] = (me.get('x', 0), me.get('y', 0), me.get('z', 0))
    MEM['nav_own_grounded'] = bool(me.get('grounded'))
    MEM['nav_partial_action'] = {}
    peek = MEM.get('peek')
    MEM['nav_peek_before'] = (id(peek), peek.get('tick', 0)) if isinstance(peek, dict) else None
    allowance = NAV_PLANNING_SECONDS if observation.get('phase') == 'live' else .002
    geometry = MEM.get('nav_geometry')
    if geometry is not None and hasattr(geometry, 'begin_budget'):
        geometry.begin_budget(allowance, token=token)
    try:
        try:
            action = _act(observation)
        except PlanningPending:
            MEM['nav_planning_holds'] = MEM.get('nav_planning_holds', 0) + 1
            action = _pending_navigation_action(observation)
        except Exception:
            action = {}
        geometry = MEM.get('nav_geometry')
        if geometry is not None and hasattr(geometry, 'begin_budget'):
            geometry.begin_budget(allowance, token=token)
        if observation.get('phase') == 'buy':
            try:
                _warm_navigation(observation)
            except PlanningPending:
                MEM['nav_warmup_pending'] = MEM.get('nav_warmup_pending', 0) + 1
        if geometry is not None and hasattr(geometry, 'limit_budget'):
            geometry.limit_budget(.002)
        try:
            action = _hybrid_travel(observation, action)
        except PlanningPending:
            # A slow optional ML eligibility query cannot erase a completed,
            # legal rule action; finish checking that connection next frame.
            MEM['nav_ml_active'] = False
            controller = MEM.get('nav_ml')
            if controller is not None:
                controller.suspend('planning_pending')
        _nav_record(observation, action)
        route = MEM.get('route') or []
        if route:
            MEM['nav_peek_route'] = (MEM.get('round'), MEM.get('goal'), [tuple(p) for p in route[:2]])
        return action
    finally:
        geometry = MEM.get('nav_geometry')
        if geometry is not None and hasattr(geometry, 'end_budget'):
            geometry.end_budget()
'''


WARMUP = '''
def _warm_navigation(observation):
    """Use legitimate buy callbacks to prepare the initial checked route."""
    geometry = MEM.get('nav_geometry')
    me = observation.get('me') or {}
    if geometry is None or not geometry.ready or not me.get('alive', True) or 'x' not in me:
        return
    side = observation.get('side') or 'attack'
    seat = observation.get('seat', MEM.get('seat', 0))
    center = get_site_center(observation, side, seat)
    if center is None:
        return
    ox, oy = seat_offset(seat, bool(me.get('carrying_bomb')))
    goal = (center[0] + ox, center[1] + oy, center[2])
    if not geometry.clear(goal, goal):
        goal = tuple(center)
    key = tuple(round(v, 1) for v in goal)
    if MEM.get('goal') == key and MEM.get('route'):
        return
    pos = (me['x'], me.get('y', 0), me.get('z', 0))
    route = pathfind(pos, goal, MEM['nodes'], MEM['by_id'], MEM['adj'])
    if route:
        MEM['goal'] = key
        MEM['route'] = route
        MEM['nav_warmup_ready'] = True
'''


PLAN_CONTINUATION = '''
def pathfind(start_pos, end_pos, nodes, by_id, adj):
    """Resume an own route from a stable observed pose despite tiny slope drift."""
    geometry = MEM.get('nav_geometry')
    own = MEM.get('nav_current_pose')
    if (geometry is None or not geometry.ready or own is None or not MEM.get('nav_own_grounded')
            or dist3(start_pos, own) > .001):
        return _checked_pathfind(start_pos, end_pos, nodes, by_id, adj)
    context = (id(geometry), MEM.get('round'), tuple(end_pos))
    request = MEM.get('nav_plan_request')
    if (not request or request['context'] != context or dist2(start_pos, request['origin']) > .01
            or abs(start_pos[2] - request['origin'][2]) > .08):
        request = {'context': context, 'origin': tuple(start_pos), 'route': None}
        MEM['nav_plan_request'] = request
    if request['route'] is None:
        request['route'] = _checked_pathfind(request['origin'], end_pos, nodes, by_id, adj)
    route = request['route']
    if route:
        # This short, constant-size certificate attaches the *current* own
        # pose to the frozen plan. Calling the original sweep avoids creating
        # another moving-key continuation; it checks at most two XY samples.
        if (dist2(start_pos, route[0]) > .01 or
                not _SharedGeometry.clear(geometry, start_pos, route[0])):
            MEM.pop('nav_plan_request', None)
            return []
    MEM.pop('nav_plan_request', None)
    return route


def _pending_navigation_action(observation):
    """Planning waits never suppress immediate objective or threat controls."""
    me = observation.get('me') or {}
    action = dict(MEM.get('nav_partial_action') or {})
    action['move_forward'] = action['move_right'] = 0.
    action.setdefault('yaw_rate', 0.)
    action.setdefault('pitch_rate', 0.)
    if observation.get('phase') != 'live' or not me.get('alive', True):
        return action
    pos = (me.get('x', 0), me.get('y', 0), me.get('z', 0))
    side = observation.get('side') or 'attack'
    seat = observation.get('seat', MEM.get('seat', 0))
    center = get_site_center(observation, side, seat)
    if (side == 'attack' and me.get('carrying_bomb') and center and
            dist3(pos, center) < get_site_radius(observation, side, seat) - .5):
        action['use'] = 'plant'
    if side == 'defend' and (observation.get('bomb') or {}).get('state') == 'planted':
        target, located = bomb_objective(observation, pos)
        if located and target and dist3(pos, target) < 2.5 and math.hypot(me.get('vx', 0), me.get('vy', 0)) < .5:
            action['use'] = 'defuse'
    if action.get('use') in ('plant', 'defuse'):
        action['weapon_slot'] = 0 if _has_primary(me) else 1
        return action
    if MEM.get('tick', 0) < MEM.get('alert_until', 0):
        action['yaw_rate'] = clip(wrap(MEM['alert_yaw'] - me.get('yaw', 0)) / .15, -1, 1)
    elif MEM.get('peek') is not None:
        # The original bounded peek uses an already checked retained route.
        peek = MEM['peek']
        saved = MEM.get('nav_peek_route')
        route = MEM.get('route') or (saved[2] if saved and saved[:2] == (MEM.get('round'), MEM.get('goal')) else [])
        if MEM.get('nav_peek_before') != (id(peek), peek.get('tick', 0)):
            action.update(MEM.get('nav_partial_action') or {})
        elif route:
            action.update(jiggle_peek(me, route) or {})
    else:
        enemy = MEM.get('last_enemy')
        if enemy and observation.get('round_tick', 0) - MEM.get('last_enemy_tick', 0) < 90:
            look = (enemy['x'], enemy['y'], enemy.get('z', 0))
            move, _ = steer_to(me, pos, look=look)
            action['yaw_rate'] = move['yaw_rate']
    action['weapon_slot'] = 0 if _has_primary(me) else 1
    return action
'''


def build(source,model_sha256,*,mode='travel',maps=(),min_range=1.4):
    if not re.fullmatch('[0-9a-f]{64}',model_sha256):raise ValueError('Pinned SHA-256 model required')
    if mode not in ('travel','recovery'):raise ValueError('Unknown hybrid mode')
    tree=ast.parse(source)
    if any(isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name=='_hybrid_travel' for node in tree.body):
        raise ValueError('Source already contains an ML travel hook')
    old='from nav_geometry import Geometry'
    if source.count(old)!=1:raise ValueError('Expected one shared public geometry import')
    additions=(old+'\nfrom nav_ml import NavML, weapon_speed\n'
        f'NAV_ML_MODEL_SHA256 = {model_sha256!r}\n'
        f'NAV_ML_ADAPTER_SHA256 = {hashlib.sha256((ROOT/"fps/runtime/nav_ml.py").read_bytes()).hexdigest()!r}\n'
        f'NAV_BUDGET_SHA256 = {hashlib.sha256((ROOT/"fps/runtime/nav_budget.py").read_bytes()).hexdigest()!r}\n'
        'NAV_PLANNING_SECONDS = .016\n'
        f'NAV_ML_MODE = {mode!r}\n'
        f'NAV_ML_MAPS = {tuple(maps)!r}\nNAV_ML_MIN_RANGE = {float(min_range)!r}')
    result=source.replace(old,additions,1)
    old='    Geometry.preload(context.get("weights_dir") or ".")'
    if result.count(old)!=1:raise ValueError('Expected a single navigation initializer')
    result=result.replace(old,old+'\n    MEM["nav_ml"] = NavML(context.get("weights_dir") or ".", expected_sha256=NAV_ML_MODEL_SHA256)\n'
        '    MEM["nav_ml_stats"] = {"applied": 0, "fallbacks": 0, "preemptions": {}}',1)
    parsed=ast.parse(result);wrapper=next(node for node in parsed.body if isinstance(node,ast.FunctionDef) and node.name=='act')
    lines=result.splitlines(keepends=True)
    result=''.join(lines[:wrapper.lineno-1])+BUDGET_ACT+'\n'+''.join(lines[wrapper.end_lineno:])
    result=result.replace('from nav_geometry import Geometry\n',
        'from nav_geometry import Geometry as _SharedGeometry\nfrom nav_budget import Geometry, PlanningPending\n',1)
    old='    geometry = Geometry(map_obj or {}, MEM.get("weights_dir") or ".")'
    if result.count(old)!=1:raise ValueError('Expected one public map geometry binding')
    result=result.replace(old,old+'\n    geometry.begin_budget(NAV_PLANNING_SECONDS, token=MEM.get("nav_frame_token"))',1)
    old='def pathfind(start_pos, end_pos, nodes, by_id, adj):'
    if result.count(old)!=1:raise ValueError('Expected one checked path planner')
    result=result.replace(old,'def _checked_pathfind(start_pos, end_pos, nodes, by_id, adj):',1)
    old='    action = {}\n    item = buy(observation, me, side)'
    if result.count(old)!=1:raise ValueError('Expected one priority action builder')
    result=result.replace(old,'    action = {}\n    MEM["nav_partial_action"] = action\n    item = buy(observation, me, side)',1)
    result=result.replace('Category: rules; search','Category: rules; search; machine learning',1)
    result=result.replace('Data & training: Public match score. The coach rewrites strategy.py.',
        'Data & training: Frozen simulator-trained local navigation weights; rules retain combat and objectives. '
        'The model only proposes bounded quiet-travel controls with public geometry and rule fallback.',1)
    result+='\n'+HOOK+'\n'+WARMUP+'\n'+PLAN_CONTINUATION
    compile(result,'agent.py','exec')
    return result
