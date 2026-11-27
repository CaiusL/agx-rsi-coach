"""Immutable track-profile experiments, separate from the reviewed baseline assets."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import tempfile

import numpy as np

from coach import racing_assets, racing_dynamics
from coach.config import ROOT

TRACKS = ('parkland', 'highland', 'crossover')


def profiles(code):
    if not isinstance(code, str) or not code.lstrip().startswith('{'):
        return {}
    result = json.loads(code).get('profiles') or {}
    if not isinstance(result, dict) or set(result)-set(TRACKS):
        raise ValueError('Track profile must name an exact supported circuit')
    return result


def apply(data, profile, base_sha256):
    """Validate the fixed grid and keep every stored baseline file untouched."""
    if set(profile) != {'base_sha256', 'offset_m', 'speed_scale', 'calibration'}:
        raise ValueError('Unknown racing profile fields')
    if profile['base_sha256'] != base_sha256:
        raise ValueError('Track profile belongs to a different baseline asset')
    result = copy.deepcopy(data); p = result['plan']; n = p['n_nodes']
    offset = np.asarray(profile['offset_m'], float); scale = np.asarray(profile['speed_scale'], float)
    if (offset.shape != (n,) or scale.shape != (n,) or not np.isfinite(offset).all() or
            not np.isfinite(scale).all() or (scale < .7).any() or (scale > 1.05).any()):
        raise ValueError('Profile arrays must match the plan grid and bounded speed scale')
    road = p['road']; left = np.minimum(road['left'], road['wall_left'])
    right = np.minimum(road['right'], road['wall_right'])
    if (offset > left-1.5).any() or (offset < -right+1.5).any():
        raise ValueError('Track profile exceeds the chosen 1.5 m geometric reserve')
    if (np.abs(offset-np.roll(offset, 1)) > .2*p['ds']).any():
        raise ValueError('Track profile changes lateral position too abruptly')
    # Existing paths can have a nonzero line. Recover the public road centre
    # before applying an absolute offset rather than stacking displacements.
    delta = offset-np.asarray(p['n_line'])
    x = np.asarray(p['line_x'])+np.asarray(road['nx'])*delta
    y = np.asarray(p['line_y'])+np.asarray(road['ny'])*delta
    ds = np.hypot(np.roll(x, -1)-x, np.roll(y, -1)-y)
    if not np.isfinite(ds).all() or (ds <= 0).any():
        raise ValueError('Degenerate racing line')
    p.update(line_x=x.tolist(), line_y=y.tolist(), n_line=offset.tolist(), line_ds=ds.tolist())
    for key in ('v_plan', 'wet_speeds'):
        p[key] = (np.asarray(p[key])*scale).tolist()
    for compound in p['compound_speeds']:
        p['compound_speeds'][compound] = (np.asarray(p['compound_speeds'][compound])*scale).tolist()
        p['cold_caps'][compound]['speeds'] = (np.asarray(p['cold_caps'][compound]['speeds'])*scale).tolist()
    return result


def bundled_overrides(code):
    overrides = profiles(code)
    if not overrides:
        return {}
    driver = racing_assets.module_at('racing_profile_loader', ROOT/'racing/assets/template/agent.py')
    result = {}
    for track, profile in sorted(overrides.items()):
        root = racing_assets.ASSETS/track; raw = (root/'plan.npz').read_bytes()
        data = apply(driver.load_plan(root), profile, hashlib.sha256(raw).hexdigest())
        with tempfile.TemporaryDirectory(prefix='racing-profile-') as folder:
            path = Path(folder)/'plan.npz'; racing_assets.write_plan(path, data)
            result[f'weights/{track}/plan.npz'] = path.read_bytes()
    return result


def propose(book, code, diagnosis, focus, ledger):
    """Search public geometry using supported own-log envelopes; still a hypothesis."""
    from coach import racing_driver, racing_workflow, training
    from coach.racing_evaluation import played_book, rollout_setup_matches
    from coach.sim import _kit
    track = diagnosis.get('track')
    if track not in TRACKS:
        raise ValueError('Track-profile diagnosis must name parkland, highland or crossover')
    trace = (focus or {}).get('training') or {}
    if trace.get('status') != 'verified' or trace.get('match_id') != (focus or {}).get('match_id'):
        raise racing_workflow.NoNewRacingExperiment('Track profile needs current verified own-seat observations')
    raw, _ = training.paths('racing', trace['match_id'], trace['seat'])
    recorded = played_book(focus)
    if not recorded or not rollout_setup_matches(book, recorded):
        raise racing_workflow.NoNewRacingExperiment('Path calibration requires the recorded car setup')
    calibration = racing_dynamics.calibrate(raw, trace, recorded)
    selected = racing_dynamics.cases(raw)
    if not selected:
        raise racing_workflow.NoNewRacingExperiment('Collect matched braking/corner windows before path optimization')
    circuit = racing_dynamics.Track(selected[0]['observation']['track_length_m'])
    if circuit.name != track:
        raise racing_workflow.NoNewRacingExperiment('Current observations do not identify the requested profile track')
    racing_dynamics.validate_rollouts(calibration, selected, circuit)
    if not calibration['models']:
        raise racing_workflow.NoNewRacingExperiment('Path optimization waits for a matching whole-match validated dynamics model')
    # Use observed demand rather than pretending to have identified the engine's
    # maximum grip. No guessed brake coefficient fills a missing sample cohort.
    values = [r for r in racing_dynamics.transitions(raw) if r[0] in calibration['models']]
    lateral = [abs(r[3]['self']['g_lat'])*9.81 for r in values]
    braking = [-r[2][0] for r in values if r[5].get('brake', 0) > .1 and r[2][0] < 0]
    acceleration = [r[2][0] for r in values if r[5].get('throttle', 0) > .5 and r[2][0] > 0]
    if min(len(lateral), len(braking), len(acceleration)) < 64:
        raise racing_workflow.NoNewRacingExperiment('Path search needs 64 supported lateral, braking and acceleration samples each')
    energy = [max(0., r[3]['self']['ers_soc_mj']-r[4]['self']['ers_soc_mj'])/r[6] for r in values]
    positive_energy = [v for v in energy if v > 0]
    if len(positive_energy) < 64:
        raise racing_workflow.NoNewRacingExperiment('Path search needs measured energy drain instead of a guessed coefficient')
    parameters = {'lateral': float(np.quantile(lateral, .8)), 'brake': float(np.quantile(braking, .8)),
                  'accel': float(np.quantile(acceleration, .8)),
                  'speed_cap': float(np.quantile([r[3]['self']['speed_mps'] for r in values], .95)),
                  'energy_mj_per_s': float(np.quantile(positive_energy, .8)), 'safety_margin_m': 1.5}
    result, arrays = _kit('racing').optimize(ROOT/f'racing/agx-racing-kit/data/racing-{track}.mapdata.npz', parameters)
    loader = racing_assets.module_at('racing_profile_reference', ROOT/'racing/assets/template/agent.py')
    root = racing_assets.ASSETS/track; data = loader.load_plan(root); p = data['plan']
    stations = np.arange(p['n_nodes'])*p['ds']
    offsets = np.interp(stations, arrays['stations'], arrays['offsets'], period=p['L'])
    speeds = np.interp(stations, arrays['stations'], arrays['speed'], period=p['L'])
    scale = np.clip(speeds/np.asarray(p['v_plan']), .7, 1.05)
    profile = {'base_sha256': hashlib.sha256((root/'plan.npz').read_bytes()).hexdigest(),
               'offset_m': offsets.tolist(), 'speed_scale': scale.tolist(),
               'calibration': {'holdout_match': trace['match_id'], 'contexts': calibration['contexts'],
                               'parameters': parameters, 'approximate_search_seconds': result['estimated_lap_seconds']}}
    apply(data, profile, profile['base_sha256'])
    wrapper, source = racing_driver.unpack(code)
    updated = {**profiles(code), track: profile}
    name = f'{track}-profile-{hashlib.sha256(json.dumps(profile,sort_keys=True).encode()).hexdigest()[:8]}'
    candidate = {**book, 'name': name, 'thesis': diagnosis.get('hypothesis') or 'Test a calibrated public-geometry path and speed profile.'}
    experiment = {'lever': 'track_profile', 'track': track, 'why_this_lever': candidate['thesis'],
                  'dry_hypothesis': 'Measure path tracking and progress; dry transfer remains unproven.',
                  'wet_hypothesis': 'Measure wet tracking with temperature/wetness-matched calibration.',
                  'uncertainty': racing_dynamics.LIMITS, 'simulation_effect_s': None,
                  'completion': diagnosis.get('completion')}
    issue = racing_workflow.completion_problem(experiment, ledger)
    if issue:
        raise racing_workflow.NoNewRacingExperiment(issue+' Supply this review in the track-profile diagnosis.')
    return candidate, racing_driver.snapshot(wrapper, source, updated,base=code), experiment
