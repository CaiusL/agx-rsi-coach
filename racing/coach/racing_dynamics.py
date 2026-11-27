"""Own-log identification and short, isolated racing rollouts.

This is an empirical local model, not the AGX engine. Whole matches are held
out, contexts are never extrapolated, and unvalidated models cannot rank agents.
Only derived transitions survive raw-log retention; policy observations are
read from the current verified export when an experiment is evaluated.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import sys

import numpy as np

VERSION = 2
HORIZON = 2.0
CAR_FIELDS = ('front_wing', 'rear_wing', 'ballast_kg', 'radiator_opening',
              'ers_harvest_level', 'pressure_front_psi', 'pressure_rear_psi')
FEATURES = ('constant', 'throttle', 'negative_brake', 'speed', 'speed_squared',
            'yaw_rate', 'speed_steer', 'speed_command', 'steer', 'steer_command', 'grade')
LIMITS = ('No damage, tyre evolution, opponents, pits or complete-race simulation. '
          'Weather, tyre/sliding state and force sensors are frozen for two seconds; drivers start with fresh memory. '
          'Local gains require official match confirmation.')


def folder():
    from coach.config import ROOT
    return ROOT / 'state/ml/racing/dynamics'


def design_key(book):
    return hashlib.sha256(json.dumps({k: book.get(k) for k in CAR_FIELDS}, sort_keys=True).encode()).hexdigest()


def context(o):
    c = o['self']; wet = float(o['weather']['track_wetness'])
    # Compound keys have different event mappings, so the exact circuit is part
    # of every fit. Temperature is also bounded by the training support below.
    return json.dumps([round(float(o['track_length_m']), 3), c['compound'],
                       'dry' if wet <= .05 else 'damp' if wet < .5 else 'wet',
                       bool(c.get('front_sliding')), bool(c.get('rear_sliding'))])


def state(o):
    c = o['self']
    return np.asarray([c[k] for k in ('s', 'n', 'heading_error', 'speed_mps', 'yaw_rate', 'steer')], float)


def grade(o):
    preview = o.get('preview') or {}; columns = preview.get('columns') or []
    rows = preview.get('rows') or []
    return float(rows[0][columns.index('grade')]) if rows and 'grade' in columns else 0.


def features(o, action):
    c = o['self']; v = c['speed_mps']; steer = c['steer']; command = action.get('steer', 0.)
    return np.asarray([1., action.get('throttle', 0.), -action.get('brake', 0.), v/60., (v/60.)**2,
                       c['yaw_rate'], v*steer/20., v*command/20., steer, command, grade(o)], float)


def usable(row):
    o = row.get('observation') or {}; c = o.get('self') or {}
    try:
        return (not row.get('fault') and o['phase'] in ('race', 'qualifying') and
                c['status'] == 'racing' and not c['pit_state'] and c['speed_mps'] >= 5 and
                np.isfinite(state(o)).all() and 0 <= o['weather']['track_wetness'] <= 1 and
                not any(abs(r.get('gap_m', 100)) < 8 for r in o.get('rivals') or []))
    except (KeyError, TypeError, ValueError):
        return False


def transitions(raw):
    previous = None
    with Path(raw).open() as stream:
        for line in stream:
            row = json.loads(line)
            if not usable(row):
                previous = None
                continue
            o = row['observation']
            if previous is not None:
                before = previous['observation']; dt = o['time']-before['time']
                if (0 < dt <= .1 and before['phase'] == o['phase'] and
                        before['self']['lap'] == o['self']['lap'] and context(before) == context(o)):
                    action = previous.get('applied_action') or previous.get('action') or {}
                    x = features(before, action)
                    y = (state(o)[3:]-state(before)[3:])/dt
                    if np.isfinite(x).all() and np.isfinite(y).all():
                        yield context(before), x, y, before, o, action, dt
            previous = row


def capture(raw, summary, book, store=None):
    """Persist bounded derived features, never complete observations or actions."""
    from coach.ml_data import save_json, save_npz
    store = Path(store) if store is not None else folder()
    if summary.get('status') != 'verified':
        raise ValueError('Racing dynamics require a verified own-seat trace')
    stat = Path(raw).stat()
    if (summary.get('file_size'), summary.get('file_mtime_ns')) != (stat.st_size, stat.st_mtime_ns):
        raise ValueError('Racing trace changed before calibration capture')
    identity = hashlib.sha256(json.dumps([VERSION, summary['match_id'], summary['seat'],
                                         summary['sha256'], design_key(book)]).encode()).hexdigest()
    meta_path = store / (identity+'.json'); data_path = store / (identity+'.npz')
    if meta_path.exists() and data_path.exists():
        return json.loads(meta_path.read_text())
    groups = {}
    for key, x, y, before, _, _, _ in transitions(raw):
        temp = float(np.mean(before['self']['tyre_temp_c']))
        groups.setdefault(key, []).append((x, y, temp, before['weather']['track_wetness']))
    after = Path(raw).stat()
    if (after.st_size, after.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
        raise ValueError('Racing trace changed during calibration capture')
    arrays = {}; counts = {}
    for i, (key, rows) in enumerate(sorted(groups.items())):
        # Uniform deterministic sampling avoids an ever-growing correlated log.
        rows = [rows[j] for j in np.linspace(0, len(rows)-1, min(4000, len(rows)), dtype=int)]
        arrays[f'x{i}'] = np.asarray([r[0] for r in rows])
        arrays[f'y{i}'] = np.asarray([r[1] for r in rows])
        arrays[f'conditions{i}'] = np.asarray([[r[2], r[3]] for r in rows])
        counts[key] = {'index': i, 'rows': len(rows)}
    created_at = summary.get('created_at')
    if not created_at:
        from coach.config import ROOT
        try:
            logged = json.loads((ROOT/'state/logs/racing'/f'{summary["match_id"]}.json').read_text())
            created_at = logged['result']['created_at']
        except (OSError, ValueError, KeyError):
            created_at = None
    meta = {'version': VERSION, 'match_id': summary['match_id'], 'seat': summary['seat'],
            'created_at': created_at,
            'trace_sha256': summary['sha256'], 'design_key': design_key(book), 'contexts': counts,
            'features': FEATURES, 'data_file': data_path.name,
            'retention': 'Derived transition features only; no complete policy observations.'}
    save_npz(data_path, **arrays)
    meta['data_sha256'] = hashlib.sha256(data_path.read_bytes()).hexdigest()
    save_json(meta_path, meta)
    return meta


def fit(x, y):
    """Ridge identification; validation, rather than coefficient claims, admits a fit."""
    x = np.asarray(x, float); y = np.asarray(y, float)
    scale = np.maximum(x.std(axis=0), .05); scale[0] = 1.
    z = x/scale
    penalty = np.eye(z.shape[1])*.5; penalty[0, 0] = .0001
    weights = np.linalg.solve(z.T@z+penalty, z.T@y)/scale[:, None]
    return {'weights': weights.tolist(), 'rate_bounds': np.quantile(y, [.005, .995], axis=0).tolist(),
            'feature_min': x.min(axis=0).tolist(), 'feature_max': x.max(axis=0).tolist(),
            'speed_range': [float(x[:, 3].min()*60), float(x[:, 3].max()*60)]}


def predict(model, o, action):
    value = features(o, action) @ np.asarray(model['weights'])
    bounds = np.asarray(model['rate_bounds'])
    return np.clip(value, bounds[0], bounds[1])


def calibrate(raw, summary, book, store=None):
    """Train on older matches and validate exclusively on the current match."""
    store = Path(store) if store is not None else folder()
    captured = capture(raw, summary, book, store)
    training = {}; ids = {}
    for path in sorted(store.glob('*.json')):
        try:
            meta = json.loads(path.read_text())
            if (meta.get('version') != VERSION or meta.get('match_id') == summary['match_id'] or
                    meta.get('design_key') != design_key(book) or not captured.get('created_at') or
                    not meta.get('created_at') or meta['created_at'] >= captured['created_at']):
                continue
            data_path = store/meta['data_file']
            if hashlib.sha256(data_path.read_bytes()).hexdigest() != meta['data_sha256']:
                continue
            with np.load(data_path, allow_pickle=False) as data:
                for key, record in meta['contexts'].items():
                    i = record['index']
                    training.setdefault(key, []).append((data[f'x{i}'], data[f'y{i}'], data[f'conditions{i}']))
                    ids.setdefault(key, set()).add(meta['match_id'])
        except (OSError, ValueError, KeyError):
            continue
    models = {}; reports = {}
    with np.load(store/captured['data_file'], allow_pickle=False) as heldout:
        for key, record in captured['contexts'].items():
            groups = training.get(key, []); index = record['index']
            stats = {'training_matches': sorted(ids.get(key, [])), 'holdout_match': summary['match_id'],
                     'status': 'collecting_calibration', 'validation_rows': record['rows']}
            reports[key] = stats
            if not groups or sum(len(g[0]) for g in groups) < 256 or record['rows'] < 128:
                continue
            x, y, conditions = [np.concatenate([g[i] for g in groups]) for i in range(3)]
            model = fit(x, y); vx, vy = heldout[f'x{index}'], heldout[f'y{index}']
            predicted = vx@np.asarray(model['weights'])
            mse = np.mean((predicted-vy)**2, axis=0)
            constant = np.mean((y.mean(axis=0)-vy)**2, axis=0)
            stats.update(derivative_rmse=np.sqrt(mse).tolist(), constant_rmse=np.sqrt(constant).tolist())
            # Require speed and yaw identification to beat a constant, with
            # absolute error bounds as well. Steering can be exactly stationary.
            valid = bool(np.all(mse[:2] < constant[:2]) and
                         np.all(np.sqrt(mse) <= [4., 1.5, 1.5]))
            stats['status'] = 'transition_validated' if valid else 'no_validated_transition_gain'
            if valid:
                model.update(temperature_range=[float(conditions[:, 0].min()), float(conditions[:, 0].max())],
                             wetness_range=[float(conditions[:, 1].min()), float(conditions[:, 1].max())])
                models[key] = model
    return {'version': VERSION, 'models': models, 'contexts': reports,
            'holdout_match': summary['match_id'], 'design_key': design_key(book), 'limits': LIMITS}


class Track:
    def __init__(self, length):
        from coach.config import ROOT
        self.length = float(length)
        for name in ('parkland', 'highland', 'crossover'):
            data = json.loads((ROOT/f'racing/agx-racing-kit/data/racing-{name}.mapdata.json').read_text())
            if abs(data['length_m']-length) < .1:
                self.name = name
                self.columns = list(data['centerline'][0])
                self.rows = np.asarray([[row[key] for key in self.columns] for row in data['centerline']], float)
                return
        raise ValueError('No exact public circuit for local rollout')

    def at(self, field, s):
        return np.interp(np.asarray(s) % self.length, self.rows[:, self.columns.index('s_m')],
                         self.rows[:, self.columns.index(field)], period=self.length)


def advance(o, action, dt, model, track):
    """Integrate identified actuator response and public Frenet geometry."""
    c = o['self']; s, n, heading, v, yaw, steer = state(o)
    acceleration, yaw_change, steer_change = predict(model, o, action)
    curve = float(track.at('curvature_1pm', s))
    station_rate = v*math.cos(heading)/max(.25, 1-curve*n)
    c.update(s=float((s+dt*station_rate) % track.length), n=float(n+dt*v*math.sin(heading)),
             heading_error=float((heading+dt*(yaw-curve*station_rate)+math.pi) % (2*math.pi)-math.pi),
             speed_mps=float(max(0., v+dt*acceleration)), yaw_rate=float(yaw+dt*yaw_change),
             steer=float(np.clip(steer+dt*steer_change, -.5, .5)))
    road_heading = math.atan2(float(track.at('y_m', c['s']+1)-track.at('y_m', c['s']-1)),
                              float(track.at('x_m', c['s']+1)-track.at('x_m', c['s']-1)))
    c.update(x=float(track.at('x_m', c['s'])-math.sin(road_heading)*c['n']),
             y=float(track.at('y_m', c['s'])+math.cos(road_heading)*c['n']), yaw=road_heading+c['heading_error'],
             vx=c['speed_mps']*math.cos(road_heading+c['heading_error']),
             vy=c['speed_mps']*math.sin(road_heading+c['heading_error']),
             distance=c.get('distance', 0.)+dt*station_rate, g_lat=c['speed_mps']*c['yaw_rate']/9.81,
             throttle=action.get('throttle', 0.), brake=action.get('brake', 0.))
    if 'z_m' in track.columns:
        c['z'] = float(track.at('z_m', c['s']))
    o['time'] += dt; o['tick'] += max(1, round(dt*60)); o['phase_tick'] += max(1, round(dt*60))
    preview = o['preview']; columns = preview['columns']
    for row in preview['rows']:
        station = c['s']+row[columns.index('distance_m')]
        for field in ('curvature_1pm', 'half_width_left_m', 'half_width_right_m'):
            if field in columns:
                row[columns.index(field)] = float(track.at(field, station))
        if 'grade' in columns and 'grade_dz_ds' in track.columns:
            slope = float(track.at('grade_dz_ds', station))
            row[columns.index('grade')] = slope/math.sqrt(1+slope*slope)
    return dt*station_rate


def cases(raw, maximum=12):
    """Independent windows; recorded future actions are for model QA only."""
    windows = []; current = []; start = None
    for _, _, _, before, after, action, dt in transitions(raw):
        if start is None or current and abs(current[-1][0]['time']-before['time']) > .001:
            current = []; start = before
        current.append((after, action, dt))
        if after['time']-start['time'] < HORIZON:
            continue
        c = start['self']; family = ('recovery' if abs(c['n']) > .8 or abs(c['heading_error']) > .12 else
                                    'braking' if max(a.get('brake', 0) for _, a, _ in current) > .1 else 'cornering')
        if (abs(after['weather']['track_wetness']-start['weather']['track_wetness']) <= .04 and
                abs(np.mean(after['self']['tyre_temp_c'])-np.mean(c['tyre_temp_c'])) <= 5):
            windows.append({'id': f"{start['phase']}:{start['tick']}", 'context': context(start), 'family': family,
                            'observation': copy.deepcopy(start), 'steps': [(a, dt) for _, a, dt in current],
                            'expected': state(after).tolist()})
        current = []; start = None
    # Stratify by condition and family; choose across the match rather than
    # repeatedly optimizing the first corner. Never overlap windows.
    groups = {}
    for case in windows:
        groups.setdefault((case['context'], case['family']), []).append(case)
    selected = []
    for fraction in (0., 1.):
        for group in groups.values():
            case = group[round(fraction*(len(group)-1))]
            if not any(r['id'] == case['id'] for r in selected):
                selected.append(case)
    return selected[:maximum]


def validate_rollouts(calibration, selected, track):
    models = calibration['models']; results = {}
    for key, model in list(models.items()):
        errors = []
        for case in selected:
            if case['context'] != key:
                continue
            o = copy.deepcopy(case['observation'])
            for action, dt in case['steps']:
                advance(o, action, dt, model, track)
            expected = np.asarray(case['expected']); actual = state(o)
            errors.append([abs(actual[3]-expected[3]), abs(actual[1]-expected[1]),
                           abs((actual[2]-expected[2]+math.pi) % (2*math.pi)-math.pi),
                           abs((actual[0]-expected[0]+track.length/2) % track.length-track.length/2)])
        error = np.max(errors, axis=0) if errors else np.asarray([1e6]*4)
        supported = len(errors) >= 2 and bool(np.all(error <= [3., 1., .15, 2.]))
        results[key] = {'windows': len(errors), 'max_errors': dict(zip(('speed_mps', 'lateral_m', 'heading_rad','station_m'), error.tolist())),
                        'status': 'heldout_rollout_validated' if supported else 'rollout_not_validated'}
        if not supported:
            del models[key]
    calibration['rollout_validation'] = results
    return calibration


def load_agent(root, name):
    for key in ('strategy', 'formula_driver', 'formula_pace'):
        sys.modules.pop(key, None)
    sys.path.insert(0, str(root))
    try:
        spec = importlib.util.spec_from_file_location(name, root/'agent.py')
        agent = importlib.util.module_from_spec(spec); spec.loader.exec_module(agent)
        agent._rollout_errors = []
        driver = sys.modules.get('formula_driver')
        if driver is not None and hasattr(driver, 'Driver'):
            original = driver.Driver.act
            def checked(instance, observation):
                try:
                    return original(instance, observation)
                except Exception as exc:
                    agent._rollout_errors.append(f'{type(exc).__name__}: {exc}')
                    raise
            driver.Driver.act = checked
        return agent
    finally:
        sys.path.pop(0)


def rollout(agent, root, case, model, track):
    from coach.replay_racing import action_error
    o = copy.deepcopy(case['observation']); o['rivals'] = []
    agent.init({'contract_id': o['rules_version'], 'seat': o['seat'], 'role': o['seat'],
                'seed': 1, 'weights_dir': str(root)})
    agent._rollout_errors.clear()
    progress = lateral = heading = offroad = 0.; outside = False
    for _, dt in case['steps']:
        action = agent.act(copy.deepcopy(o))
        if agent._rollout_errors:
            raise ValueError('Driver exception hidden by dispatcher: '+agent._rollout_errors[0])
        if action_error(action):
            raise ValueError('Invalid action in local racing rollout')
        if action.get('pit_request'):
            raise ValueError('Pit behavior needs an official calibration trial')
        if 'feature_min' in model:
            x = features(o, action); low = np.asarray(model['feature_min']); high = np.asarray(model['feature_max'])
            tolerance = np.maximum(.01, (high-low)*.02)
            outside |= bool(np.any(x < low-tolerance) or np.any(x > high+tolerance))
        progress += advance(o, action, dt, model, track)
        c = o['self']; left = float(track.at('half_width_left_m', c['s'])); right = float(track.at('half_width_right_m', c['s']))
        offroad += dt*max(0., c['n']-left+.5, -right-c['n']+.5)
        lateral += dt*abs(c['n']); heading += dt*abs(c['heading_error'])
        outside |= not model['speed_range'][0] <= c['speed_mps'] <= model['speed_range'][1]
    return {'progress_m': progress, 'offroad_exposure_ms': offroad, 'lateral_integral_ms': lateral,
            'heading_integral_rad_s': heading, 'outside_model_support': bool(outside)}


def compare(candidate, baseline, track):
    """Require a material gain and preserve every paired case's safety and pace."""
    gains = []; reasons = []; unsupported = False
    for row in candidate:
        prior = next((r for r in baseline if r['id'] == row['id']), None)
        if prior is None:
            reasons.append('Missing paired scenario'); continue
        a, b = row['metrics'], prior['metrics']
        if (a.get('outside_model_support') or b.get('outside_model_support') or
                a.get('outside_speed_support') or b.get('outside_speed_support')):
            reasons.append('Rollout left observed state/action support')
            unsupported = True
            continue
        if a['offroad_exposure_ms'] > b['offroad_exposure_ms']+.001:
            reasons.append('Road-edge exposure increased in '+row['id'])
        if a['heading_integral_rad_s'] > b['heading_integral_rad_s']+.03:
            reasons.append('Heading error regressed in '+row['id'])
        if a['progress_m'] < b['progress_m']-max(.5, .01*b['progress_m']):
            reasons.append('Progress regressed in '+row['id'])
        if (a['offroad_exposure_ms'] < b['offroad_exposure_ms']-.05 or
                a['heading_integral_rad_s'] < b['heading_integral_rad_s']-.05 or
                a['progress_m'] > b['progress_m']+max(.5, .01*b['progress_m'])):
            gains.append(row['id'])
    if not gains:
        reasons.append('No material paired rollout gain')
    if len(candidate) != len(baseline) or len(candidate) < 2:
        reasons.append('Insufficient paired scenario coverage')
    status = 'local_rollout_gain' if not reasons else 'no_local_rollout_gain'
    if unsupported and all(r in ('Rollout left observed state/action support', 'No material paired rollout gain') for r in reasons):
        status = 'calibration_unavailable'
    return {'ok': not reasons, 'status': status,
            'gains': gains, 'reasons': sorted(set(reasons)), 'track': track,
            'candidate': candidate, 'baseline': baseline, 'match_validated': False, 'limits': LIMITS}


def run(candidate_root, baseline_root, payload):
    track = Track(payload['length']); selected = payload['cases']; calibration = payload['calibration']
    validate_rollouts(calibration, selected, track)
    candidate = load_agent(candidate_root, 'micro_candidate'); baseline = load_agent(baseline_root, 'micro_baseline')
    rows = [[], []]
    for case in selected:
        model = calibration['models'].get(case['context'])
        if model is None:
            continue
        temperature = float(np.mean(case['observation']['self']['tyre_temp_c']))
        wetness = case['observation']['weather']['track_wetness']
        if (not model['temperature_range'][0] <= temperature <= model['temperature_range'][1] or
                not model['wetness_range'][0] <= wetness <= model['wetness_range'][1]):
            continue
        for index, (agent, root) in enumerate(((candidate, candidate_root), (baseline, baseline_root))):
            rows[index].append({'id': case['id'], 'family': case['family'],
                                'metrics': rollout(agent, root, case, model, track)})
    if not selected or len(rows[0]) != len(selected):
        return {'ok': False, 'status': 'calibration_unavailable', 'reasons': ['No validated matching whole-match holdout model'],
                'calibration': calibration, 'supported_windows':len(rows[0]),'requested_windows':len(selected),
                'match_validated': False, 'limits': LIMITS}
    return {**compare(*rows, track.name), 'calibration': calibration}


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    try:
        result = run(Path(sys.argv[1]), Path(sys.argv[2]), json.loads(Path(sys.argv[3]).read_text()))
    except Exception as exc:
        result = {'ok': False, 'status': 'unsupported_setup_change' if str(exc).startswith('Pit behavior') else
                  'evaluation_unavailable', 'reasons': [f'{type(exc).__name__}: {exc}']}
    print(json.dumps(result, allow_nan=False))
