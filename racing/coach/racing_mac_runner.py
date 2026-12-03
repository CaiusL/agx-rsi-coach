"""Isolated replay-seeded CPU probe. Called by racing_mac with checked archives."""

from collections import deque
from copy import deepcopy
import importlib.util
import json
import math
from pathlib import Path
import sys
import zipfile

import numpy as np


def _agent(path, root, name, metadata, *, watched=None, scope=None):
    root.mkdir()
    with zipfile.ZipFile(path) as archive:
        archive.extractall(root)
    # Imports are shared across loads unless each bundle gets its own modules.
    dependencies = {source.stem for source in root.glob('*.py') if source.name != 'agent.py'}
    previous = {module: sys.modules.pop(module) for module in dependencies if module in sys.modules}
    sys.path.insert(0, str(root))
    try:
        spec = importlib.util.spec_from_file_location(name, root/'agent.py')
        agent = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(agent)
        driver = sys.modules['formula_driver'].Driver
        act = driver.act
        errors = []

        def checked(self, observation):
            try:
                return act(self, observation)
            except Exception as exc:
                errors.append(str(exc))
                raise

        driver.act = checked
        if watched:
            def instrument(method_name, method):
                def observed(self, *args, **kwargs):
                    counts = watched[method_name]
                    counts['calls'] += 1
                    if all(required is None or getattr(self, attribute, None) == required
                           for attribute, required in scope.items()):
                        counts['in_scope'] += 1
                    return method(self, *args, **kwargs)
                return observed

            for name in watched:
                setattr(driver, name, instrument(name, getattr(driver, name)))
        participant = metadata['participants'][0]
        agent.init({'contract_id': metadata['rules_version'], 'seat': participant['seat'],
                    'role': participant.get('role', 0), 'seed': metadata.get('seed', 1), 'weights_dir': str(root)})
        return agent, errors
    finally:
        sys.path.remove(str(root))
        for module in dependencies:
            sys.modules.pop(module, None)
        sys.modules.update(previous)


def _design(path):
    with zipfile.ZipFile(path) as package:
        return json.loads(package.read('design.json'))['design']


def _select(raw, geometry, failure, regime, test_target=None, target_ticks=None):
    """Choose one observed failure window, separated risk windows, and a quiet control."""
    with raw.open() as trace:
        return _sample(trace, geometry, failure, regime, test_target, target_ticks)


def _sample(trace, geometry, failure, regime, test_target=None, target_ticks=None):
    if test_target:
        from coach.racing_sector_screen import matches
    buffer = deque(maxlen=46)
    risk_windows = []
    quiet = {}
    failure_window = None
    for line in trace:
        row = json.loads(line)
        o = row.get('observation') or {}
        c = o.get('self') or {}
        if o.get('phase') != 'race' or c.get('status') != 'racing' or c.get('pit_state') or row.get('fault'):
            buffer.clear()
            continue
        if test_target and matches(o, test_target):
            target_ticks.add(o['tick'])
        if buffer and not 1 <= o['tick'] - buffer[-1]['observation']['tick'] <= 2:
            buffer.clear()
        buffer.append(row)
        if len(buffer) < 46:
            continue
        candidate = list(buffer)
        start = candidate[15]['observation']['tick']
        if o['tick'] - start != 60:
            continue
        cells = [r['observation'] for r in candidate[15:]]
        close = any(abs(r['gap_m']) < 10 and abs(r['dn']) < 3 for cell in cells for r in cell['rivals'])
        wetness = min(cell['weather']['track_wetness'] for cell in cells)
        peak = max(cell['weather']['track_wetness'] for cell in cells)
        in_band = wetness >= .5 if regime == 'wet' else peak <= .05 if regime == 'dry' else wetness > .05 and peak < .5
        if failure and 0 < failure - o['tick'] <= 2:
            failure_window = {'kind': 'damage_lead_in', 'rows': candidate, 'traffic': close}
        if not in_band or close or o['phase_tick'] % 120 not in (0, 1):
            continue
        states = [cell['self'] for cell in cells]
        edge = min(geometry.road_clearance(me['s'], me['n']) for me in states)
        slides = sum(bool(me['rear_sliding'] or me['front_sliding']) for me in states)
        if slides or edge < 1.5:
            risk_windows.append((edge, -slides, start, {'kind': 'corner_risk', 'rows': candidate, 'traffic': False}))
            risk_windows.sort(key=lambda item: item[:3])
            del risk_windows[5:]
        elif o['phase_tick'] >= 600:
            bucket = o['phase_tick'] // 7200
            quiet.setdefault(bucket, {'kind': 'clean_control', 'rows': candidate, 'traffic': False})
    options = [failure_window] if failure_window else []
    for _, _, _, window in risk_windows:
        start = window['rows'][15]['observation']['tick']
        if all(abs(start - prior['rows'][15]['observation']['tick']) >= 60 for prior in options):
            options.append(window)
        if len(options) >= 3:
            break
    return options + list(quiet.values())[:4]


def _commands(raw, windows, baseline, candidate, valid, *, target_ticks=(), exposure=None):
    needed = {row['observation']['tick'] for window in windows
              for row in window['rows'][15:-1]}
    if not needed and not target_ticks:
        return {}
    last_tick = max(needed.union(target_ticks))
    if target_ticks:
        from coach.racing_sector_screen import record
    commands = {}
    with raw.open() as trace:
        for line in trace:
            row = json.loads(line)
            if row.get('type') == 'metadata':
                agents = [_agent(baseline, Path('baseline'), 'screen_baseline', row),
                          _agent(candidate, Path('candidate'), 'screen_candidate', row)]
            o = row.get('observation')
            if not o:
                continue
            if o['tick'] > last_tick:
                break
            actions = [agent.act(deepcopy(o)) for agent, _ in agents]
            if o['tick'] in needed or o['tick'] in target_ticks:
                if any(valid(action) for action in actions) or any(errors for _, errors in agents):
                    raise ValueError('A packaged driver returned an invalid action or used an exception fallback.')
            if o['tick'] in target_ticks:
                record(exposure, o, *actions)
            if o['tick'] in needed:
                commands[o['tick']] = actions
    return commands


def _seed(state, track, o):
    car = o['self']
    state.x, state.y, state.yaw = (car[key] for key in ('x', 'y', 'yaw'))
    state.vx, state.vy, state.r = (car[key] for key in ('vx', 'vy', 'yaw_rate'))
    state.s, state.n, state.i_trk = track.project(state.x, state.y)
    state.delta, state.gear = car['steer'], car['gear']
    state.fuel, state.soc = car['fuel_kg'], car['ers_soc_mj']
    state.ts = np.asarray(car['tyre_temp_c'], dtype=float)
    state.wear = np.asarray(car['tyre_wear'], dtype=float)
    state.disc = np.asarray(car['brake_temp_c'], dtype=float)
    state.rh = np.asarray(car['ride_height_mm'], dtype=float) / 1000
    state.pu_t = car['pu_temp_c']
    state.ax_f, state.ay_f = car['g_long'] * 9.80665, car['g_lat'] * 9.80665


def _trajectory(track, design, rows, commands, slot=None):
    from coach import racing_simulator
    from model import LAUNCH_PHASE_TICKS
    from race_rules import RaceRules

    physics, tune = racing_simulator.load()
    entry = rows[0]['observation']['self']
    car = physics.Car(design, track_id=track.id, tune=tune)
    car.set_compound(entry['compound'])
    state = physics.new_state(car, entry['x'], entry['y'], entry['yaw'], entry['speed_mps'])
    state.ice, state.xpos = entry['throttle'], float(entry['aero_mode'] == 1)
    rules = RaceRules(track, physics_tick=physics.tick if tune is not None else None)
    distance = margin = None
    for i, (row, upcoming) in enumerate(zip(rows, rows[1:])):
        o, after = row['observation'], upcoming['observation']
        if i <= 15:
            _seed(state, track, o)
            if tune is not None:
                state.tick = o['phase_tick']
        if i == 15:
            distance = o['self']['distance']
            rules.observe(o['phase_tick'], state.x, state.y, state.yaw, distance=distance)
            margin = rules.geometry.road_clearance(state.s, state.n)
        action = commands[o['tick']][slot] if slot is not None and i >= 15 else row['applied_action']
        weather = o['weather']
        env = dict(wet=weather['track_wetness'], air=weather['air_temp_c'], trk_t=weather['track_temp_c'])
        if i >= 15 and action.get('pit_request'):
            return None  # No pit transit counterfactual in the Mac reference model.
        for step in range(after['tick'] - o['tick']):
            env['race_launch'] = o['phase'] == 'race' and 0 <= o['phase_tick']+step < LAUNCH_PHASE_TICKS
            if i < 15:
                physics.tick(car, track, state, action, env)
            else:
                active = rules.step(car, state, action, env)
                s, n, _ = track.project(state.x, state.y, state.i_trk)
                margin = min(margin, rules.geometry.road_clearance(s, n))
                if not active:
                    break
        if rules.status == 'retired':
            break
    station, lateral, _ = track.project(state.x, state.y, state.i_trk)
    fact = rows[-1]['observation']['self']
    speed = math.hypot(state.vx, state.vy)
    result = {'progress_m': rules.distance - distance, 'min_road_clearance_m': margin,
              'end_road_clearance_m': rules.geometry.road_clearance(station, lateral),
              'off_track': any(e['kind'] == 'off_track' for e in rules.events), 'retirement': rules.retirement_reason,
              'motion_error': {'lateral_m': abs(lateral - fact['n']),
                               'station_m': abs(math.remainder(station - fact['s'], track.L)),
                               'speed_mps': abs(speed - fact['speed_mps']),
                               'heading_rad': abs(math.remainder(state.yaw - fact['yaw'], 2 * math.pi))}}
    if not all(math.isfinite(x) for x in (result['progress_m'], margin, *result['motion_error'].values())):
        raise ValueError('The Mac CPU trajectory produced a non-finite state.')
    return result


def unresolved_damage_window(paired):
    return any(row['supported'] and row['kind'] == 'damage_lead_in'
               and (row.get('after') or {}).get('off_track') for row in paired)


def evaluate(paired, survival, *, damage_reported=False):
    """Only accept a directional signal beyond replay error and without new incidents."""
    supported = [row for row in paired if row['supported']]
    if not any(row['kind'] == 'clean_control' for row in supported):
        return False, 'inconclusive', 'No clean control window reproduced the observed motion.'
    if any(row['new_incident'] for row in supported):
        return False, 'regression', 'The candidate introduced an off-track or mapped wall event.'
    if unresolved_damage_window(supported):
        return False, 'inconclusive', 'The candidate still left the road in the damage lead-in.'
    if survival or damage_reported:
        damage = [row for row in paired if row['kind'] == 'damage_lead_in']
        if damage_reported and not damage:
            return False, 'inconclusive', 'The reported damage lead-in could not be tested in this circuit/weather replay.'
        if any(not row['supported'] for row in damage):
            return False, 'inconclusive', 'The recorded damage lead-in exceeds the supported motion model.'
    target = [row for row in supported if row['kind'] != 'clean_control'] if survival else supported
    metric = 'clearance_signal' if survival else 'progress_signal'
    if any(row[metric] < 0 for row in target):
        return False, 'regression', 'A paired target window worsened beyond the observed replay error.'
    if not any(row[metric] > 0 for row in target):
        return False, 'inconclusive', 'No improvement beyond replay error on a supported target window.'
    return True, 'screen_passed', 'Paired CPU motion supports an official one-change experiment.'


def run(sim_ref, scope, raw, played, baseline, candidate, failure, incident=None, test_target=None):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    sys.path.insert(0, sim_ref)
    from coach.replay_racing import action_error
    from race_rules import TrackGeometry
    from track import Track

    circuit, regime = scope.split(':')
    track = Track(circuit)
    target_ticks, exposure = set(), {}
    windows = _select(raw, TrackGeometry(track), failure, (incident or {}).get('target_regime', regime),
                      test_target, target_ticks)
    commands = _commands(raw, windows, baseline, candidate, action_error,
                         target_ticks=target_ticks, exposure=exposure)
    designs = [_design(path) for path in (played, baseline, candidate)]
    paired = []
    limits = dict(lateral_m=1.0, station_m=2.0, speed_mps=3.0, heading_rad=.15)
    for window in windows:
        rows = window['rows']
        recorded = _trajectory(track, designs[0], rows, commands)
        before = _trajectory(track, designs[1], rows, commands, 0)
        after = _trajectory(track, designs[2], rows, commands, 1)
        if not recorded or not before or not after:
            continue
        errors = recorded['motion_error']
        supported = not window['traffic'] and not recorded['retirement'] and all(errors[k] <= v for k, v in limits.items())
        clearance = after['min_road_clearance_m'] - before['min_road_clearance_m']
        if abs(clearance) < .001:
            clearance = after['end_road_clearance_m'] - before['end_road_clearance_m']
        progress = after['progress_m'] - before['progress_m']
        bound = lambda delta, tolerance: int(delta > tolerance) - int(delta < -tolerance)
        stations = [r['observation']['self']['s'] for r in rows[15:]]
        # Preserve a short window across the finish line in modular station coordinates.
        unwrapped = [stations[0] + math.remainder(s - stations[0], track.L) for s in stations]
        paired.append({'station_m': [min(unwrapped) % track.L, max(unwrapped) % track.L], 'kind': window['kind'], 'start_tick': rows[15]['observation']['tick'],
            'supported': supported, 'motion_error': errors, 'before': before, 'after': after,
            'new_incident': bool((after['off_track'] and not before['off_track']) or after['retirement']),
            'clearance_signal': bound(clearance, max(.1, errors['lateral_m'])),
            'progress_signal': bound(progress, max(.1, errors['station_m']))})
    survival = bool(failure) or circuit == 'crossover' or scope == 'highland:wet'
    ok, status, reason = evaluate(paired, survival, damage_reported=bool(failure))
    if incident:
        from coach.racing_incident import run_incident
        try:
            full = run_incident(track, raw, played, baseline, candidate, incident)
        except (ValueError, OSError) as exc:
            return {'ok':False, 'status':'inconclusive', 'reason':str(exc), 'windows':paired,
                    'incident_error':str(exc), 'objective':'damage_free_completion'}
        regression = any(w['supported'] and w['new_incident'] for w in paired)
        still_off_track = unresolved_damage_window(paired)
        ok = full['ok'] and not regression and not still_off_track
        status = 'screen_passed' if ok else 'regression' if regression else 'inconclusive'
        reason = ('The full incident reproduced and the changed driver cleared it.' if ok else
                  'A control regressed.' if regression else
                  'The candidate still left the road in the damage lead-in.' if still_off_track else
                  'The full incident did not demonstrate a supported clearance gain.')
    return {'ok': ok, 'status': status, 'reason': reason, 'windows': paired,
            **({'full_incident':full} if incident else {}),
            **({'target_replay': {'eligible_calls': len(target_ticks), 'laps': exposure,
                                  'exercised': any(lap['changed_calls'] for lap in exposure.values())}}
               if test_target else {}),
            'objective': 'damage_free_completion' if survival else 'equal_distance_pace',
            'limitation': ('Closed-loop incident replay from approach to endpoint or first geometric impact. Other controls use one-second windows. ' if incident else 'One-second recorded-context motion. ') + 'Official damage and finishing require a comparable race.'}


if __name__ == '__main__':
    sim_ref, scope, raw, played, baseline, candidate, failure, *extra = sys.argv[1:]
    result = run(sim_ref, scope, Path(raw), Path(played), Path(baseline), Path(candidate), int(failure),
                 *(json.loads(value) for value in extra))
    print(json.dumps(result, allow_nan=False))
