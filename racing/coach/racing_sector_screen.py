"""Paired Mac tests at a declared sector, race lap and physical wetness."""

import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys

from coach import racing_coverage, racing_resources, training
from coach.replay_racing import actions_differ

TARGET_INSTRUCTIONS = (
    'Supply test_target with station_m: [entry_m, exit_m], laps: a nonempty list of '
    'zero-based race laps (0 is the opening lap), and wetness: [minimum, maximum] '
    'as inclusive fractions between 0 and 1. Use the exact sector and conditions '
    'where the proposed source should change an applied control. For the driver guard use '
    "self.c['s'] for lap station, self.c['lap'] for the lap, and "
    "self.o['weather']['track_wetness'] for measured wetness. self.s is cumulative distance."
)
CONTROLS = ('throttle', 'brake', 'steer', 'gear', 'ers_mode', 'aero_mode',
            'override', 'aid', 'pit_request', 'pit_compound')
FIXED_WEATHER = {'dry': 0, 'damp': .25, 'wet': .75, 'saturated': 1}
PROBE = Path(__file__).with_name('racing_sector_probe.py')


def validate(target, length, laps_total=4):
    def bounds(values, limit):
        return (isinstance(values, (list, tuple)) and len(values) == 2
                and all(type(value) in (int, float) and math.isfinite(value)
                        and 0 <= value <= limit for value in values)
                and values[0] <= values[1])

    if not isinstance(target, dict) or set(target) != {'station_m', 'laps', 'wetness'}:
        raise ValueError(TARGET_INSTRUCTIONS)
    station, laps, wetness = (target[k] for k in ('station_m', 'laps', 'wetness'))
    if (not bounds(station, length) or station[0] == station[1]
            or not bounds(wetness, 1) or not isinstance(laps, list) or not laps
            or any(type(lap) is not int or not 0 <= lap < laps_total for lap in laps)
            or len(set(laps)) != len(laps)):
        raise ValueError(TARGET_INSTRUCTIONS)
    return {'station_m': list(station), 'laps': sorted(laps), 'wetness': list(wetness)}


def matches(observation, target):
    car = observation.get('self') or {}
    wet = (observation.get('weather') or {}).get('track_wetness')
    start, end = target['station_m']
    return (observation.get('phase') == 'race' and car.get('status') == 'racing'
            and not car.get('pit_state') and car.get('lap') in target['laps']
            and start <= car['s'] <= end and type(wet) in (int, float)
            and target['wetness'][0] <= wet <= target['wetness'][1])


def record(exposure, observation, parent, candidate):
    car = observation['self']
    lap = exposure.setdefault(car['lap'], {'eligible_calls': 0, 'changed_calls': 0})
    lap['eligible_calls'] += 1
    fields = {key: {'parent': parent.get(key), 'candidate': candidate.get(key)}
              for key in CONTROLS if actions_differ(
                  {key: parent[key]} if key in parent else {},
                  {key: candidate[key]} if key in candidate else {})}
    if fields:
        lap['changed_calls'] += 1
        changed = lap.setdefault('changed_controls', {})
        for key in fields:
            changed[key] = changed.get(key, 0) + 1
        if 'first_change' not in lap:
            lap['first_change'] = {'tick': observation['tick'], 'station_m': car['s'],
                                   'wetness': observation['weather']['track_wetness'],
                                   'controls': fields}


def verdict(track, target, cases):
    """Count only sector laps with a verified command change on paired inputs."""
    exercised = []
    for case in cases:
        before, after = case['parent'], case['candidate']
        prior = {row['lap'] - 1: row['elapsed_s'] for row in before['sector_passages']}
        updated = {row['lap'] - 1: row['elapsed_s'] for row in after['sector_passages']}
        for lap, evidence in before['target_exposure'].items():
            lap = int(lap)
            if not evidence['changed_calls']:
                continue
            gain = prior[lap] - updated[lap] if lap in prior and lap in updated else None
            exercised.append({'profile': before['profile'], 'lap': lap, **evidence,
                              'gain_s': round(gain, 4) if gain is not None else None})
    result = {'ok': False, 'track': track, 'test_target': target, 'exercised': bool(exercised),
              'passages': exercised, 'cases': cases}
    unsafe = [case['candidate']['profile'] for case in cases if not case['candidate']['clean']
              or case['candidate']['completed_laps'] < 4]
    if unsafe:
        reason = f"{track.capitalize()} failed four clean laps in {', '.join(unsafe)}."
        return {**result, 'status': 'sector_regression', 'reason': reason}
    if not exercised:
        return {**result, 'status': 'target_untested',
                'reason': 'Target untested. No applied controls changed in the specified sector, lap and wetness.'}
    gains = [row['gain_s'] for row in exercised if row['gain_s'] is not None]
    if len(gains) != len(exercised) or not gains or max(gains) <= .05 or min(gains) < -.05:
        return {**result, 'status': 'sector_not_improved',
                'reason': 'The target controls changed without a consistent sector-time gain beyond 0.05 s.'}
    return {**result, 'ok': True, 'status': 'sector_passed',
            'reason': 'The exact target changed applied controls, gained sector time and finished cleanly.'}


def preflight(parent, candidate, track, target, replay):
    if replay.get('exercised'):
        return {'exercised': True, 'source': 'verified_replay', **replay}
    low, high = target['wetness']
    fixed = [name for name, wetness in FIXED_WEATHER.items() if low <= wetness <= high]
    profiles = fixed + ['wetting', 'drying']
    cases = []
    for profile in profiles:
        with racing_coverage.sim_slot():
            process = subprocess.run([
                '/usr/bin/nice', '-n', '10', sys.executable, '-I', str(PROBE),
                str(parent.resolve()), str(candidate.resolve()), track, profile, json.dumps(target),
            ], capture_output=True, text=True, timeout=120, env=racing_resources.environment())
        if process.returncode:
            detail = (process.stderr or process.stdout).strip().splitlines()
            raise ValueError(detail[-1] if detail else 'The sector control probe stopped before returning evidence.')
        case = json.loads(process.stdout)
        cases.append(case)
        if case['exercised']:
            break
    return {'exercised': any(case['exercised'] for case in cases), 'source': 'mac_approach',
            'eligible_calls': sum(case['eligible_calls'] for case in cases), 'cases': cases}


def screen(parent, candidate, track, target):
    from coach.config import ROOT
    grid = json.loads((ROOT/f'racing/assets/grid/{track}.json').read_text())['observation']
    target = validate(target, grid['track_length_m'], grid['laps_total'])
    evaluator = racing_coverage.fingerprint()
    digests = [hashlib.sha256(package.read_bytes()).hexdigest() for package in (parent, candidate)]
    binding = json.dumps([evaluator, digests, track, target], sort_keys=True).encode()
    key = hashlib.sha256(binding + Path(__file__).read_bytes()).hexdigest()
    report = training.STORE/'racing-sectors'/f'{key}.json'
    if report.is_file():
        return json.loads(report.read_text())
    low, high = target['wetness']
    profiles = [p for p in racing_coverage.PROFILES
                if p not in FIXED_WEATHER or low <= FIXED_WEATHER[p] <= high]
    cases = []
    for profile in profiles:
        with racing_coverage.sim_slot():
            process = subprocess.run([
                '/usr/bin/nice', '-n', '10', sys.executable, '-I',
                str(racing_coverage.RUNNER), str(parent.resolve()), track, profile,
                *map(str, target['station_m']), str(candidate.resolve()), json.dumps(target),
            ], capture_output=True, text=True, timeout=240, env=racing_resources.environment())
        if process.returncode:
            detail = (process.stderr or process.stdout).strip().splitlines()
            raise ValueError(detail[-1] if detail else 'The sector simulation stopped before returning a verdict.')
        cases.append(json.loads(process.stdout))
    result = {**verdict(track, target, cases), 'evaluator': evaluator,
              'baseline_sha256': digests[0], 'bundle_sha256': digests[1], 'report': str(report)}
    training._save(report, result)
    return result
