"""Bounded simulator calibration of directed connections for a frozen ML policy.

These are empirical local-controller costs, not traversal certificates. Calibration
never fits network weights. It excludes held-out geometric edge groups, keeps
controller-specific evidence separate, and can be frozen before route evaluation.
"""
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import time

import numpy as np
from coach import fps_engine_env as env, fps_engine_sim as sim, kit_policy

SCHEMA = 1
PROTOCOL = {
    'version': 1, 'controller': 'frozen_local_ml_before_route_recovery',
    'capture': 'navigator_intermediate_floor_body_capture',
    'decision_hz': 20, 'weapon': 'm4a1', 'reset_jitter_m': .18,
    'heading_offsets_rad': [0., math.pi/2, -math.pi/2, math.pi],
    'split': 'train_geometric_groups_only', 'initial_velocity_m_s': 0., 'settle_decisions': 8,
}


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _sha(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _point(value):
    result = [float(v) for v in value]
    if len(result) != 3 or not all(math.isfinite(v) for v in result):
        raise ValueError('Finite 3D endpoints required')
    return result


def edge_key(a, b):
    """Direction is significant. Millimetre rounding tolerates JSON round trips."""
    return _sha([[round(v, 3) for v in _point(p)] for p in (a, b)])


def folder():
    return sim.ROOT / 'state/ml/fps/engine_policy/traversal'


def identity(world, model_sha256, *, speed=None, max_sim_seconds=20., seed=419):
    if not isinstance(model_sha256, str) or not model_sha256:
        raise ValueError('Frozen model identity required')
    speed = world.mv.max_speed('m4a1') if speed is None else float(speed)
    if not math.isfinite(speed) or speed <= 0 or not math.isfinite(max_sim_seconds) or max_sim_seconds <= 0:
        raise ValueError('Positive speed and simulator horizon required')
    from coach import fps_ml_navigation
    source = b''.join(Path(p).read_bytes() for p in
                     (__file__, env.__file__, sim.__file__, kit_policy.__file__, fps_ml_navigation.__file__,
                      sim.ROOT/'fps/runtime/nav_geometry.py'))
    return {
        'schema': SCHEMA, 'map_id': world.map['id'], 'map_sha256': world.identity,
        'engine_archive_sha256': sim.manifest(), 'model_sha256': model_sha256,
        'adapter_sha256': hashlib.sha256(source).hexdigest(),
        'features_sha256': _sha(env.FEATURES), 'actions_sha256': _sha(env.ACTIONS),
        'speed_m_s': speed, 'max_sim_seconds': float(max_sim_seconds), 'calibration_seed': seed, 'protocol': PROTOCOL,
    }


def cache_digest(cache):
    """Stable read-only evaluation identity; run timings are not route inputs."""
    return _sha({'identity': cache.get('identity'), 'entries': cache.get('entries', {})})


def load(path, expected_identity):
    """Return only identity-matched observations. Stale evidence cannot guide a new policy."""
    empty = {'identity': expected_identity, 'entries': {}}
    try:
        result = json.loads(Path(path).read_text())
        if result.get('identity') != expected_identity or not isinstance(result.get('entries'), dict):
            return empty
        for key, entry in result['entries'].items():
            if key != edge_key(entry['a'], entry['b']) or not isinstance(entry.get('trials'), list):
                return empty
            for trial in entry['trials']:
                if (type(trial.get('arrived')) is not bool or
                        not all(math.isfinite(float(trial[k])) and float(trial[k]) >= 0
                                for k in ('elapsed_s', 'longest_dwell_s', 'blocked_motion_s'))):
                    return empty
        return result
    except (OSError, ValueError, KeyError, TypeError):
        return empty


def _save(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, prefix=path.name+'.', suffix='.tmp', delete=False) as handle:
        temporary = handle.name
        try:
            json.dump(value, handle, sort_keys=True, indent=2, allow_nan=False)
            handle.write('\n'); handle.flush(); os.fsync(handle.fileno())
        except BaseException:
            os.unlink(temporary); raise
    try:
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary): os.unlink(temporary)


def _matching_groups(world, a, b):
    """Match floor-snapped endpoints to original edge groups before hashing new links.

    Public graph endpoints can lie a few centimetres above their floor. Rehashing
    snapped endpoints alone would silently reshuffle the existing held-out split.
    """
    def near(p, q):
        # The checked graph snaps a source waypoint up to .6 m up / 1.5 m down.
        return math.dist(p[:2], q[:2]) <= .35 and abs(p[2]-q[2]) <= 1.6
    def on_segment(p, x, y):
        dx, dy = y[0]-x[0], y[1]-x[1]; norm = dx*dx+dy*dy
        if norm < .01: return near(p, x)
        t = ((p[0]-x[0])*dx+(p[1]-x[1])*dy)/norm
        margin = .35/math.sqrt(norm)
        if not -margin <= t <= 1+margin: return False
        expected = [x[i]+t*(y[i]-x[i]) for i in range(3)]
        return near(p, expected)
    found = []
    for split, rows in world.routes.items():
        for x, y, key in rows:
            if ((near(a, x) and near(b, y)) or (near(a, y) and near(b, x)) or
                    (on_segment(a, x, y) and on_segment(b, x, y))):
                found.append((split, key))
    return found or [env.route_split(world.map['id'], a, b)]


def training_group(world, a, b):
    groups = _matching_groups(world, a, b)
    # A duplicate train/heldout classification is conservatively held out.
    return ('heldout' if any(split == 'heldout' for split, _ in groups) else 'train',
            sorted({key for _, key in groups}))


def _reset(world, geometry, a, b, speed, trial, rng, deadline):
    bearing = math.atan2(-(b[1]-a[1]), b[0]-a[0])
    angle = PROTOCOL['heading_offsets_rad'][trial % 4]
    for attempt in range(4):
        if time.monotonic() >= deadline: return None
        jitter = 0. if trial == 0 and attempt == 0 else float(rng.uniform(0, PROTOCOL['reset_jitter_m']))
        theta = float(rng.uniform(-math.pi, math.pi)); x = a[0]+jitter*math.cos(theta); y = a[1]+jitter*math.sin(theta)
        z = geometry.floor(x, y, a[2], max_up=.5, max_down=.6)
        if z is None: continue
        position = [x, y, z]
        if not geometry.clear(a, position): continue
        state = world.mv.PlayerState(x=x, y=y, z=z, yaw=bearing+angle+float(rng.uniform(-.15, .15)))
        world.advance(state, 0, speed, decisions=8)
        settled = [state.x, state.y, state.z]
        if state.grounded and math.dist(settled, position) < .6 and geometry.clear(position, settled):
            return state
    return None


def probe(world, policy, a, b, *, geometry, speed, trial=0, seed=419,
          max_sim_seconds=20., deadline=math.inf):
    """Run a real simulator trajectory, returning no training labels or future features.

    The local network sees exactly World.features() and uses argmax like the route
    evaluator. Recovery/replanning is deliberately outside this local edge assay.
    Invalid resets and interrupted probes are unavailable, never counted failures.
    """
    from coach.fps_ml_navigation import waypoint_captured
    a, b = _point(a), _point(b)
    trial_seed = int(_sha([seed, edge_key(a, b), trial])[:16], 16)
    rng = np.random.default_rng(trial_seed)
    state = _reset(world, geometry, a, b, speed, trial, rng, deadline)
    if state is None:
        return {'status': 'budget' if time.monotonic() >= deadline else 'invalid_reset'}
    horizon_s = min(max_sim_seconds, max(3., math.dist(a, b)/speed*2.5+2))
    horizon = max(1, math.ceil(horizon_s/env.DT)); previous = 0; stalled = 0; progress = 0.
    reset_position = [state.x, state.y, state.z]
    anchor = list(reset_position); dwell = longest = blocked = 0.; jumps = 0
    for tick in range(horizon):
        if time.monotonic() >= deadline:
            return {'status': 'budget'}
        before = [state.x, state.y, state.z]
        x = world.features(state, b, speed, previous, stalled, progress)
        prediction = np.asarray(policy(x[None, :]))
        if prediction.shape != (1, len(env.ACTIONS)) or not np.isfinite(prediction).all():
            raise ValueError('Invalid local ML policy prediction')
        index = int(np.argmax(prediction[0])); world.advance(state, index, speed, tick=360+tick*3)
        after = [state.x, state.y, state.z]
        if not np.isfinite(after).all(): raise ValueError('Non-finite simulator trajectory')
        delta = math.dist(before, after); progress = math.dist(before, b)-math.dist(after, b)
        moving = math.hypot(env.ACTIONS[index][0], env.ACTIONS[index][1]) > .2
        stalled = int(moving and delta < .005); blocked += stalled*env.DT
        jumps += bool(env.ACTIONS[index][5])
        if math.dist(after, anchor) >= .5:
            anchor = after; dwell = 0.
        else:
            dwell += env.DT; longest = max(longest, dwell)
        previous = index
        arrived = waypoint_captured(after, b, geometry, grounded=state.grounded)
        if arrived: break
    return {
        'status': 'measured', 'trial': trial, 'seed': trial_seed,
        'arrived': bool(arrived), 'elapsed_s': round((tick+1)*env.DT, 4),
        'longest_dwell_s': round(longest, 4), 'blocked_motion_s': round(blocked, 4),
        'jump_requests': jumps, 'end_distance_m': round(math.dist(after, b), 4),
        'reset': {'position': [round(v, 4) for v in reset_position],
                  'heading_profile': trial % 4},
    }


def calibrate(world, policy, edges, *, model_sha256, cache_path=None, max_wall_seconds=90.,
              max_trials=64, trials_per_edge=3, seed=419, speed=None, geometry=None,
              max_sim_seconds=20.):
    """Probe selected checked connections under hard trial and cooperative wall caps.

    The wall cap includes preparation and is checked each simulated decision.
    Identity/JSON I/O has separately measured overhead; one indivisible physics,
    feature or final JSON call can overrun the cap. Geometry evidence is cached separately
    by the checked planner. No full-route result is consumed as a training label.
    """
    started = time.monotonic()
    if (not math.isfinite(max_wall_seconds) or max_wall_seconds < 0 or
            type(max_trials) is not int or max_trials < 0 or
            type(trials_per_edge) is not int or trials_per_edge < 1):
        raise ValueError('Nonnegative wall/trial budget and positive repeats required')
    key = identity(world, model_sha256, speed=speed, max_sim_seconds=max_sim_seconds, seed=seed)
    speed = key['speed_m_s']; cache_path = Path(cache_path) if cache_path is not None else folder()/(_sha(key)+'.json')
    cache = load(cache_path, key)
    if geometry is None:
        from coach.fps_ml_navigation import checked_graph
        geometry = checked_graph(world.map)[0]
    chosen = []; seen = set(); skipped = 0
    for a, b in edges:
        a, b = _point(a), _point(b); edge = edge_key(a, b)
        if edge in seen or math.dist(a, b) < .05: continue
        seen.add(edge); split, groups = training_group(world, a, b)
        if split != 'train': skipped += 1; continue
        chosen.append((edge, a, b, groups))
    prepared = time.monotonic(); deadline = started+max_wall_seconds
    attempted = measured = interrupted = invalid = reused = 0; stop = 'complete'
    for repeat in range(trials_per_edge):
        # Breadth before repeats keeps a small budget from only covering one route.
        for edge, a, b, groups in chosen:
            entry = cache['entries'].setdefault(edge, {'a': a, 'b': b, 'split': 'train', 'route_groups': groups, 'trials': []})
            if len(entry['trials']) > repeat: reused += 1; continue
            if attempted >= max_trials or time.monotonic() >= deadline:
                stop = 'trial_budget' if attempted >= max_trials else 'wall_budget'; break
            attempted += 1
            result = probe(world, policy, a, b, geometry=geometry, speed=speed,
                           trial=len(entry['trials']), seed=seed, max_sim_seconds=max_sim_seconds, deadline=deadline)
            if result['status'] == 'measured': entry['trials'].append(result); measured += 1
            elif result['status'] == 'invalid_reset': invalid += 1
            else: interrupted += 1; stop = 'wall_budget'; break
        if stop != 'complete': break
    cache['entries'] = {k: e for k, e in cache['entries'].items() if e['trials']}
    simulated_s = sum(t['elapsed_s'] for e in cache['entries'].values() for t in e['trials'])
    run = {
        'measured_at': datetime.now(timezone.utc).isoformat(), 'cache_path': str(cache_path),
        'selection': 'supplied_development_route_connections; training geometric groups only',
        'selected_edges': len(chosen), 'excluded_heldout_edges': skipped,
        'attempted_trials': attempted, 'new_measured_trials': measured, 'reused_trials': reused,
        'invalid_resets': invalid, 'interrupted_trials': interrupted, 'stop_reason': stop,
        'max_wall_seconds': max_wall_seconds, 'max_trials': max_trials, 'trials_per_edge': trials_per_edge,
        'preparation_wall_seconds': round(prepared-started, 6),
        'simulation_wall_seconds': round(time.monotonic()-prepared, 6),
        'total_cached_simulated_seconds': round(simulated_s, 4),
    }
    cache['run'] = run
    _save(cache_path, cache)
    run['wall_seconds'] = round(time.monotonic()-started, 6)
    run['write_wall_seconds'] = round(run['wall_seconds']-run['preparation_wall_seconds']-run['simulation_wall_seconds'], 6)
    # Persist the final timing; the second small write is outside generation cost.
    _save(cache_path, cache)
    return cache


def cost_provider(cache):
    """Finite Bayesian-smoothed traversal costs in seconds.

    Two prior successes and one failure prevent a single failed trial from
    deleting a connection. Unknown connections retain the same prior. Successful
    travel time and observed dwell refine the prior; failed attempts add expected
    retry delay. These are routing heuristics, not calibrated probabilities of
    complete-route success. More data is required before trusting a connection.
    """
    # Freeze input: later calibration cannot mutate an evaluation in progress.
    entries = json.loads(json.dumps(cache.get('entries', {})))
    def cost(a, b, base_time):
        base_time = float(base_time)
        if not math.isfinite(base_time) or base_time < 0:
            raise ValueError('Nonnegative finite base time required')
        trials = (entries.get(edge_key(a, b)) or {}).get('trials') or []
        if not trials: return base_time*1.5
        successes = [float(t['elapsed_s']) for t in trials if t['arrived']]
        probability = (len(successes)+2)/(len(trials)+3)
        travel = max(base_time, sum(successes)/len(successes) if successes else base_time)
        dwell = sum(min(10., float(t['longest_dwell_s'])) for t in trials)/len(trials)
        failure_delay = sum(float(t['elapsed_s']) for t in trials if not t['arrived'])/len(trials)
        return travel/probability + failure_delay + .5*dwell
    return cost
