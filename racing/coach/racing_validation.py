"""Mandatory Racing compatibility and confidence-aware performance evidence."""

from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tempfile
import time
from zipfile import BadZipFile, ZipFile

from coach import racing_coverage, racing_driver, racing_strategy, training
from coach.bundle import build
from coach.config import ROOT
from coach.validate import _payload

GATE = Path(__file__).with_name('gate_racing.py')
PARKLAND_P9 = {'case': 'Parkland P9', 'track': 'parkland', 'weather': None,
               'official_laps': 4, 'simulated_laps': 2, 'status': 'evaluator_mismatch'}


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def fingerprint():
    inputs = (Path(__file__), GATE, Path(racing_strategy.__file__), Path(racing_driver.__file__),
              racing_strategy.ADAPTER, Path(training.__file__), Path(__file__).with_name('replay_racing.py'))
    return sha(b''.join(path.read_bytes() for path in inputs))


def archive(record):
    blob = Path(record['archive']).read_bytes()
    if sha(blob) != record['bundle_sha256']:
        raise ValueError('The exact archived Racing package changed')
    return blob


def configuration(blob):
    with ZipFile(io.BytesIO(blob)) as package:
        return sha(json.dumps(json.loads(package.read('design.json')), sort_keys=True).encode())


def package_integrity(blob):
    """Apply the shipped AGX kit package limits to the entire deployment ZIP."""
    import numpy as np
    mib = 1024 ** 2
    if len(blob) > 64 * mib:
        raise ValueError('Racing ZIP exceeds the kit limit')
    with ZipFile(io.BytesIO(blob)) as bundle:
        entries = bundle.infolist()
        names = {entry.filename for entry in entries}
        if (len(names) != len(entries) or len(names) > 64
                or not {'agent.py', 'strategy.py', 'formula_driver.py', 'design.json'} <= names):
            raise ValueError('Racing ZIP has missing or duplicate required entries')
        sizes = {'source': 0, 'weights': 0, 'tensors': 0}
        for entry in entries:
            path = PurePosixPath(entry.filename)
            if path.is_absolute() or '..' in path.parts or entry.is_dir() or path.as_posix() != entry.filename:
                raise ValueError(f'Invalid Racing ZIP path {entry.filename}')
            if len(path.parts) == 1 and (path.suffix == '.py' or path.name == 'design.json'):
                if entry.file_size > 256 * 1024:
                    raise ValueError(f'{entry.filename} exceeds the source size limit')
                sizes['source'] += entry.file_size
                if path.suffix == '.py':
                    compile(bundle.read(entry), entry.filename, 'exec')
                else:
                    json.loads(bundle.read(entry))
            elif path.suffix == '.npz' and (path.parts[0] == 'weights' or path.name in ('plan.npz', 'mechanics.npz') and len(path.parts) == 1):
                sizes['weights'] += entry.file_size
                if sizes['weights'] > 64 * mib:
                    raise ValueError('Racing numeric assets exceed the kit weight limit')
                raw = bundle.read(entry)
                with ZipFile(io.BytesIO(raw)) as tensors:
                    if len(tensors.namelist()) > 64 or sum(item.file_size for item in tensors.infolist()) > 64 * mib:
                        raise ValueError('Racing numeric tensors exceed kit limits')
                with np.load(io.BytesIO(raw), allow_pickle=False) as arrays:
                    for key in arrays.files:
                        array = arrays[key]
                        if array.dtype.kind not in 'biuf':
                            raise ValueError('Racing weights must be numeric')
                        sizes['tensors'] += array.nbytes
            else:
                raise ValueError(f'Unsupported Racing ZIP member {entry.filename}')
        if sizes['source'] > mib or sizes['weights'] > 64 * mib or sizes['tensors'] > 64 * mib:
            raise ValueError('Racing ZIP exceeds the kit source or tensor budget')


def functional(parent, candidate, focus, plan, artifact, *, candidate_blob=None, operator_repair=False):
    """Validate the actual candidate ZIP, which will also be used by publication."""
    try:
        parent_blob = archive(parent)
        built = build('racing', candidate['strategy'], candidate['code'])
        if candidate_blob is not None and candidate_blob != built:
            raise ValueError('Pinned archive differs from the reviewed candidate')
        if operator_repair:
            changes = racing_strategy.repair_changes(parent_blob, built)
        else:
            changes = racing_strategy.package_changes(parent_blob, built, parent, candidate, plan, artifact)
        package_integrity(built)
        budget = plan.get('callback_budget_ms')
        scope = racing_strategy.scope(plan.get('track'), plan.get('weather'))
        scope['launch'] = plan.get('measure') == 'launch'
        with tempfile.TemporaryDirectory(prefix='racing-experiment-') as folder:
            root = Path(folder)
            for name, blob in (('candidate', built), ('parent', parent_blob)):
                with ZipFile(io.BytesIO(blob)) as zipped:
                    zipped.extractall(root / name)
            done = subprocess.run([sys.executable, '-I', str(GATE), str(root / 'candidate'),
                                   str(root / 'parent'), str(ROOT / 'racing/assets/grid'), json.dumps(scope),
                                   json.dumps(budget)],
                                  capture_output=True, text=True, timeout=90, cwd=root)
            result = _payload(done.stdout)
        if done.returncode or not result or result.get('ok') is not True:
            return {'ok': False, 'report': (result or {}).get('report') or
                    'FAIL compatibility: ' + (done.stderr or done.stdout)[-700:], 'changes': changes}
        ok, replay = training.check_replay('racing', candidate['code'], candidate['strategy'], focus)
        return {'ok': ok, 'report': 'PASS protected_foundation\n' + result['report'] + '\n' + replay,
                'checks': result['checks'], 'changes': changes, 'bundle_sha256': sha(built),
                'source_sha256': sha(candidate['code'].encode()), 'validator': fingerprint(),
                'replay_sha256': (focus.get('training') or {}).get('sha256')}
    except (OSError, ValueError, SyntaxError, KeyError, TypeError, BadZipFile, subprocess.SubprocessError) as exc:
        return {'ok': False, 'report': f'FAIL racing_functional: {exc}'}


def confidence(rows, *, evaluator, track, weather, configuration=None, window='full_distance'):
    """Compute metric-specific agreement from independent, like-for-like official races."""
    unique = {row['match_id']: row for row in rows
              if row.get('match_id') and row.get('evaluator') == evaluator
              and (row.get('track'), row.get('weather')) == (track, weather)
              and row.get('window', 'full_distance') == window
              and configuration is not None and row.get('configuration') == configuration
              and row.get('official_bundle_sha256') and row.get('official_bundle_sha256') == row.get('simulated_bundle_sha256')
              and row.get('matching_conditions') is True}
    result = {'status': 'unknown' if not unique else 'insufficient_evidence',
              'evaluator': evaluator, 'track': track, 'weather': weather, 'window': window,
              'comparisons': len(unique), 'supported_configuration': configuration if unique else None,
              'calibration_date': max((str(row.get('date') or '') for row in unique.values()), default='') or None,
              'completion': None, 'lap_time': None, 'sector_time': None,
              'incident': None, 'damage': None, 'ranking': {'status': 'unknown', 'comparisons': 0}}
    for metric in ('completion', 'incident', 'damage', 'lap_time', 'sector_time'):
        pairs = [(row.get('official_' + metric), row.get('simulated_' + metric)) for row in unique.values()]
        if metric in ('lap_time', 'sector_time'):
            from coach.racing_pace import number
            errors = [abs(official - simulated) for official, simulated in pairs if number(official) and number(simulated)]
            if errors:
                result[metric] = {'comparisons': len(errors), 'mean_absolute_error_s': sum(errors) / len(errors)}
        else:
            agreements = [official == simulated for official, simulated in pairs
                          if type(official) is bool and type(simulated) is bool]
            if agreements:
                result[metric] = {'comparisons': len(agreements), 'agreements': sum(agreements),
                                  'status': 'supported' if len(agreements) >= 3 and all(agreements)
                                            else 'insufficient_evidence' if all(agreements) else 'mismatch'}
    if any((result[metric] or {}).get('status') == 'mismatch' for metric in ('completion', 'incident', 'damage')):
        result['status'] = 'evaluator_mismatch'
    elif (result['completion'] or {}).get('status') == 'supported':
        result['status'] = 'completion_supported'
    return result


def interpret(before, after, record, *, short=False):
    """Retain adverse predictions and preserve the difference between risk and proof."""
    if short:
        adverse = [key for key in ('damage, road exit or retirement',)
                   if not after['clean'] or after['end'] not in ('window_limit', 'finished')]
    else:
        adverse = racing_coverage.case_failures(after)
    regression = bool(adverse and (after['clean'], after['completed_laps']) < (before['clean'], before['completed_laps']))
    # Completion agreement can inform a review decision. It does not establish
    # ranking accuracy or a competitive result for the new intervention.
    supported_completion_risk = (not short and (record.get('completion') or {}).get('status') == 'supported'
                                 and before['completed_laps'] >= 4 and after['completed_laps'] < 4)
    return {'track': after['track'], 'weather': after['profile'], 'before': before, 'after': after,
            'confidence': record, 'warnings': adverse, 'simulated_regression': regression,
            'investigate': bool(adverse), 'supported_completion_risk': supported_completion_risk,
            'authority': 'conditional_performance'}


def performance(parent, candidate, plan, calibration=(), focus=None, *, budget_s=None):
    """Use the same case cache as the broad release matrix."""
    scope = racing_strategy.scope(plan.get('track'), plan.get('weather'))
    scenarios = racing_strategy.scope_cases(scope)
    deadline = time.monotonic() + budget_s if budget_s is not None else None
    if focus:
        from coach import racing_experiment, racing_reference
        reference = racing_reference._public(focus)
        current = (reference.get('track') or {}).get('id'), racing_experiment.weather_profile(
            (reference.get('weather_by_phase') or {}).get('race') or {})
        scenarios.sort(key=lambda case: case != current)
    short = plan.get('measure') == 'launch'
    evaluated = []
    failures = []
    evaluator = racing_coverage.fingerprint()
    candidate_fault = False
    try:
        with tempfile.TemporaryDirectory(prefix='racing-performance-') as folder:
            package = Path(folder) / 'candidate.zip'
            blob = build('racing', candidate['strategy'], candidate['code'])
            package.write_bytes(blob)
            configuration_key = configuration(archive(parent))
            if configuration(blob) != configuration_key:
                configuration_key = None
            for track, weather in scenarios:
                if deadline is not None and time.monotonic() >= deadline:
                    failures.append({'track': track, 'weather': weather, 'reason': 'Simulation evaluation budget exhausted'})
                    break
                running_candidate = False
                try:
                    args = {'scenarios': [(track, weather)], 'short': short}
                    if deadline is not None:
                        args['deadline'] = deadline
                    before = racing_coverage.measure(Path(parent['archive']), **args)
                    running_candidate = True
                    after = racing_coverage.measure(package, **args)
                    record = confidence(calibration, evaluator=after['evaluator'], track=track, weather=weather,
                                        configuration=configuration_key, window='launch' if short else 'full_distance')
                    evaluated.append(interpret(before['cases'][0], after['cases'][0], record, short=short))
                except subprocess.CalledProcessError as exc:
                    detail = exc.stderr or str(exc)
                    candidate_fault |= running_candidate and 'Driver returned an invalid action' in detail
                    failures.append({'track': track, 'weather': weather, 'reason': detail[-600:]})
                    if candidate_fault:
                        break
                except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError) as exc:
                    failures.append({'track': track, 'weather': weather, 'reason': str(exc)[-600:]})
            field = None
            if not candidate_fault:
                if deadline is None:
                    field = traffic(parent, package, plan, focus)
                else:
                    field = bounded_traffic(parent, package, plan, focus, deadline)
        status = ('functional_failure' if candidate_fault else 'investigate' if any(row['investigate'] for row in evaluated)
                  else 'incomplete' if evaluated and failures else 'unavailable' if failures else 'measured')
        return {'status': status, 'cases': evaluated, 'failures': failures, 'evaluator': evaluator,
                'window': 'launch' if short else 'full_distance', 'planned_cases': len(scenarios), 'evaluated_at': datetime.now(timezone.utc).isoformat(),
                'historical_discrepancy': PARKLAND_P9, 'traffic': field,
                **({'reason': failures[-1]['reason']} if failures else {})}
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        return {'status': 'unavailable', 'reason': str(exc)[-600:], 'cases': evaluated,
                'historical_discrepancy': PARKLAND_P9}


def traffic(parent, package, plan, focus):
    if plan.get('objective', '').lower() not in ('traffic', 'launch', 'collision avoidance'):
        return None
    from coach import racing_cycle, racing_field_gate, racing_reference
    public = racing_reference._public(focus or {})
    track = (public.get('track') or {}).get('id')
    if track not in racing_coverage.TRACKS or plan.get('track') not in (None, track):
        return {'status': 'unavailable', 'reason': 'No applicable official traffic replay.'}
    try:
        length = float(public['track']['length_m'])
        target = {'station_m': [0., min(350., length)], 'laps': [0],
                  'wetness': {'dry': [0., .05], 'damp': [.05, .5], 'wet': [.5, .95],
                              'saturated': [.95, 1.]}.get(plan.get('weather'), [0., 1.])} if plan.get('measure') == 'launch' else None
        assignment = racing_cycle.traffic_assignment(focus, target)
        if not assignment:
            return {'status': 'unavailable', 'reason': 'No verified close encounter in the applicable replay.'}
        result = racing_field_gate.screen(Path(parent['archive']), package, assignment, target=target)
        return {**result, 'authority': 'conditional_performance', 'ranking_authority': 'advisory'}
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        return {'status': 'unavailable', 'reason': str(exc)[-300:]}


def bounded_traffic(parent, package, plan, focus, deadline):
    if plan.get('objective', '').lower() not in ('traffic', 'launch', 'collision avoidance'):
        return None
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return {'status': 'unavailable', 'reason': 'Simulation evaluation budget exhausted'}
    from coach import racing_resources
    # Keep optional field reconstruction outside the publisher and enforce the remaining worker budget.
    script = ('import json,sys; from pathlib import Path; from coach.racing_validation import traffic; '
              'p,b,z,f=json.load(sys.stdin); print(json.dumps(traffic(p,Path(b),z,f)))')
    try:
        proc = subprocess.run([sys.executable, '-c', script], cwd=ROOT, env=racing_resources.environment(),
                              capture_output=True, text=True, timeout=remaining, check=True,
                              input=json.dumps([parent, str(package), plan, focus]))
        return json.loads(proc.stdout.splitlines()[-1])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError) as exc:
        return {'status': 'unavailable', 'reason': str(exc)[:300]}
