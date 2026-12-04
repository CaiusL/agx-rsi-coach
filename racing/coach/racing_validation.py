"""Mandatory Racing compatibility and confidence-aware performance evidence."""

from datetime import datetime, timezone
from bisect import bisect_left
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tempfile
import time
from zipfile import BadZipFile, ZipFile

from coach import racing_coverage, racing_driver, racing_pace, racing_strategy, training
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
        raise racing_driver.PackageBudgetError('Racing ZIP exceeds the kit limit')
    with ZipFile(io.BytesIO(blob)) as bundle:
        entries = bundle.infolist()
        names = {entry.filename for entry in entries}
        if len(entries) > 64:
            raise racing_driver.PackageBudgetError('Racing ZIP exceeds the kit file count limit')
        if len(names) != len(entries) or not {'agent.py', 'strategy.py', 'formula_driver.py', 'design.json'} <= names:
            raise ValueError('Racing ZIP has missing or duplicate required entries')
        sizes = {'source': 0, 'weights': 0, 'tensors': 0}
        for entry in entries:
            path = PurePosixPath(entry.filename)
            if path.is_absolute() or '..' in path.parts or entry.is_dir() or path.as_posix() != entry.filename:
                raise ValueError(f'Invalid Racing ZIP path {entry.filename}')
            if len(path.parts) == 1 and (path.suffix == '.py' or path.name == 'design.json'):
                if entry.file_size > 256 * 1024:
                    raise racing_driver.PackageBudgetError(f'{entry.filename} exceeds the source size limit')
                sizes['source'] += entry.file_size
                if path.suffix == '.py':
                    compile(bundle.read(entry), entry.filename, 'exec')
                else:
                    json.loads(bundle.read(entry))
            elif path.suffix == '.npz' and (path.parts[0] == 'weights' or path.name in ('plan.npz', 'mechanics.npz') and len(path.parts) == 1):
                sizes['weights'] += entry.file_size
                if sizes['weights'] > 64 * mib:
                    raise racing_driver.PackageBudgetError('Racing numeric assets exceed the kit weight limit')
                raw = bundle.read(entry)
                with ZipFile(io.BytesIO(raw)) as tensors:
                    if len(tensors.namelist()) > 64 or sum(item.file_size for item in tensors.infolist()) > 64 * mib:
                        raise racing_driver.PackageBudgetError('Racing numeric tensors exceed kit limits')
                with np.load(io.BytesIO(raw), allow_pickle=False) as arrays:
                    for key in arrays.files:
                        array = arrays[key]
                        if array.dtype.kind not in 'biuf':
                            raise ValueError('Racing weights must be numeric')
                        sizes['tensors'] += array.nbytes
            else:
                raise ValueError(f'Unsupported Racing ZIP member {entry.filename}')
        if sizes['source'] > mib:
            raise racing_driver.PackageBudgetError(
                f"Racing ZIP source size ({sizes['source']} B) exceeds the kit source budget ({mib} B, over by {sizes['source'] - mib} B)"
            )
        if sizes['weights'] > 64 * mib or sizes['tensors'] > 64 * mib:
            raise racing_driver.PackageBudgetError(
                f"Racing ZIP exceeds the kit tensor budget (weights={sizes['weights']} B, tensors={sizes['tensors']} B)"
            )


def source_budget(parent, *, scoped=False, methods=()):
    """Report exact AGX 1 MiB total-source and 256 KiB driver headroom for a parent."""
    import ast
    from coach.strategies import design_document, render

    mib = 1024 ** 2
    wrapper, driver = racing_driver.unpack(parent['code'])
    modules, _ = racing_driver.package_support(parent['code'])
    strategy_bytes = len(render(parent['strategy']).encode()) if parent.get('strategy') else 0
    wrapper_bytes = len(wrapper.encode())
    driver_bytes = len(driver.encode())
    modules_bytes = sum(len(body.encode()) for body in modules.values())
    design_bytes, extra_source_bytes = 0, 0
    design_doc = None
    blob = None
    if parent.get('archive') and parent.get('bundle_sha256') and Path(parent['archive']).is_file():
        try:
            blob = archive(parent)
        except (OSError, ValueError):
            blob = None
    if blob is not None:
        with ZipFile(io.BytesIO(blob)) as package:
            for entry in package.infolist():
                path = PurePosixPath(entry.filename)
                if len(path.parts) == 1 and (path.suffix == '.py' or path.name == 'design.json'):
                    if entry.filename == 'design.json':
                        design_bytes = entry.file_size
                        design_doc = json.loads(package.read('design.json'))
                    elif entry.filename not in ('agent.py', 'strategy.py', 'formula_driver.py', *modules):
                        extra_source_bytes += entry.file_size
    else:
        from coach.bundle import ensure_racing_template
        base_design = json.loads((ensure_racing_template() / 'design.json').read_text())
        design_doc = design_document(base_design, parent.get('strategy') or {})
        design_bytes = len(json.dumps(design_doc, indent=2, sort_keys=True).encode())
    compact_design_bytes = (len(json.dumps(design_doc, separators=(',', ':'), sort_keys=True).encode())
                            if design_doc is not None else design_bytes)
    total_source = wrapper_bytes + driver_bytes + modules_bytes + strategy_bytes + design_bytes + extra_source_bytes
    try:
        adapter_overhead = len(racing_strategy.dispatcher(wrapper).encode()) - wrapper_bytes
    except ValueError:
        adapter_overhead = 0
    nodes = racing_driver.methods(driver)
    scoped_dup = sum(len(ast.unparse(nodes[name]).encode()) for name in methods if name in nodes) if scoped else 0
    headroom = mib - total_source
    compactable_bytes = (
        max(0, wrapper_bytes - len(racing_strategy.compact_dispatcher(wrapper).encode()))
        + max(0, driver_bytes - len(racing_driver.compact_source(driver).encode()))
        + max(0, design_bytes - compact_design_bytes)
    )
    compacted_headroom = headroom + compactable_bytes
    available = compacted_headroom - (adapter_overhead + scoped_dup if scoped else 0)
    return {
        'source_bytes': total_source,
        'source_limit_bytes': mib,
        'source_headroom_bytes': headroom,
        'compactable_bytes': compactable_bytes,
        'compacted_headroom_bytes': compacted_headroom,
        'driver_bytes': driver_bytes,
        'driver_limit_bytes': racing_driver.AGX_SOURCE_LIMIT,
        'driver_headroom_bytes': racing_driver.AGX_SOURCE_LIMIT - driver_bytes,
        'scoped_adapter_overhead_bytes': adapter_overhead,
        'available_edit_bytes': available,
    }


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
    except racing_driver.PackageBudgetError as exc:
        return {'ok': False, 'category': 'package_budget', 'report': f'FAIL racing_functional: {exc}'}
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
            errors = [abs(official - simulated) for official, simulated in pairs
                      if racing_pace.number(official) and racing_pace.number(simulated)]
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


def _at_distance(samples, distance):
    index = bisect_left(samples, distance, key=lambda point: point[0])
    right, end = samples[index]
    if right == distance or index == 0:
        return end
    left, start = samples[index - 1]
    return start + (end - start) * (distance - left) / (right - left)


def _grid_projection(before, after, official, profile, parent_sha):
    field = [row['qualifying_s'] for row in (official or {}).get('field', [])
             if row['seat'] != official.get('seat') and racing_pace.number(row.get('qualifying_s'))]
    parent = (official or {}).get('package') or {}
    if not (field and parent.get('bundle_sha256') == parent_sha):
        return None
    from coach.racing_experiment import weather_profile
    if weather_profile(official.get('qual_weather') or {}) != profile:
        return None
    original, new = before.get('qualifying_s'), after.get('qualifying_s')
    def grid(seconds):
        return 1 + sum(value < seconds for value in field) if seconds is not None and seconds not in field else None

    own_time = official.get('qualifying_s')
    calibrated = own_time + (new - original) if None not in (original, new) and racing_pace.number(own_time) else None
    return {'before': grid(own_time), 'after': grid(calibrated), 'rival_times_s': sorted(field),
            'estimated_time_s': round(calibrated, 3) if calibrated is not None else None,
            'uncalibrated_grid': {'before': grid(original), 'after': grid(new)},
            'match_id': official.get('match_id'), 'official_grid': official.get('starting_position'),
            'parent_time_error_s': round(original - own_time, 3)
            if original is not None and racing_pace.number(own_time) else None,
            'field_assumption': 'Fixed official rival times. Applies the paired local time delta to the official parent lap.',
            'authority': 'advisory'}


def paired_result(pair, confidence_record, *, short=False, official=None):
    """Interpret controls and outcomes against the same scenario and distance."""
    before, after = ({key: value for key, value in pair[arm].items() if key != 'distance_trace'}
                     for arm in ('before', 'after'))
    phase = after['phase']
    first = before.get('first_control_change')
    calls = after.get('method_calls') or {}
    samples = [pair[arm].get('distance_trace', []) for arm in ('before', 'after')]
    segment = None
    if all(samples):
        shared = min(track[-1][0] for track in samples)
        start = max(track[0][0] for track in samples)
        if shared > start:
            gap = _at_distance(samples[1], shared) - _at_distance(samples[0], shared)
            segment = {'common_distance_m': round(shared, 3), 'gap_s': round(gap, 3)}
        if first and segment:
            start = max(first['distance_m'], start)
            end = min(start + 300, shared)
            if end > start:
                times = [_at_distance(track, end) - _at_distance(track, start) for track in samples]
                segment['after_first_change'] = {'from_m': round(start, 3), 'to_m': round(end, 3),
                                                'gap_s': round(times[1] - times[0], 3)}
    if phase == 'qualifying':
        a, b = (row.get('qualifying_s') for row in (before, after))
        delta = round(b - a, 3) if None not in (a, b) else None
        gain = b is not None and (a is None or delta < -.05)
        regression = a is not None and (b is None or delta > .05)
        record = {'track': after['track'], 'weather': after['profile'], 'before': before, 'after': after,
                  'qualifying_time_delta_s': delta, 'simulated_regression': regression, 'investigate': regression,
                  'warnings': ['Qualifying time regressed or the timed lap became invalid.'] if regression else [],
                  'estimated_grid': _grid_projection(before, after, official, after['profile'], pair['parent_sha256'])}
    else:
        record = interpret(before, after, confidence_record, short=short)
        improved_completion = (after['clean'], after['completed_laps']) > (before['clean'], before['completed_laps'])
        pace_gain = (segment is not None and segment['gap_s'] < -.05 and after['clean'] and before['clean']
                     and after['completed_laps'] >= before['completed_laps'] and not record['investigate'])
        gain = improved_completion or pace_gain
    exposure = ('controls_changed' if first else 'scope_not_exercised' if calls and not any(
        row['in_scope'] for row in calls.values()) else 'controls_unchanged')
    changed_setup = pair.get('configuration_changed') is True
    status = ('measured_gain' if gain and (first or changed_setup) else 'changed_controls_no_gain' if first
              else 'absent_exposure' if exposure == 'scope_not_exercised' else 'unchanged_controls')
    return {**record, 'phase': phase, 'comparison_status': status, 'control_exposure': exposure,
            'first_control_change': first, 'method_calls': calls, 'configuration_changed': changed_setup,
            'equal_distance': segment, 'traffic': 'solo', 'grid': 'public fixture'}


def performance(parent, candidate, plan, calibration=(), focus=None, *, budget_s=None):
    """Measure paired exact-package commands and outcomes before interpreting a gain."""
    scope = racing_strategy.scope(plan.get('track'), plan.get('weather'))
    scenarios = racing_strategy.scope_cases(scope)
    deadline = time.monotonic() + budget_s if budget_s is not None else None
    official = None
    if focus:
        from coach import racing_experiment, racing_reference
        from coach.series import played_identity
        reference = racing_reference._public(focus)
        current = (reference.get('track') or {}).get('id'), racing_experiment.weather_profile(
            (reference.get('weather_by_phase') or {}).get('race') or {})
        scenarios.sort(key=lambda case: case != current)
        official = racing_experiment.official_record(focus, identity=played_identity('racing', focus))
    short = plan.get('measure') == 'launch'
    phases = ('qualifying', 'race') if plan.get('objective', '').lower() in ('qualifying', 'qualifying pace') else ('race',)
    cases = [(track, weather, phase) for track, weather in scenarios for phase in phases]
    probe = {'methods': plan.get('methods') or [],
             'scope': {'_rsi_track': scope['track'], '_rsi_weather_profile': scope['weather'],
                       '_rsi_launch': True if short else None}}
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
            changed_setup = configuration(blob) != configuration_key
            if changed_setup:
                configuration_key = None
            for track, weather, phase in cases:
                if deadline is not None and time.monotonic() >= deadline:
                    failures.append({'track': track, 'weather': weather, 'phase': phase, 'category': 'budget_exhausted',
                                     'reason': 'Simulation evaluation budget exhausted'})
                    break
                try:
                    pair = racing_coverage.measure_pair(Path(parent['archive']), package, track, weather, phase,
                                                        probe, short=short, deadline=deadline)
                    if pair['parent_sha256'] != parent['bundle_sha256'] or pair['candidate_sha256'] != sha(blob):
                        raise ValueError('Simulation package identity changed during evaluation.')
                    pair['configuration_changed'] = changed_setup
                    record = confidence(calibration, evaluator=pair['evaluator'], track=track, weather=weather,
                                        configuration=configuration_key, window='launch' if short else 'full_distance')
                    evaluated.append(paired_result(pair, record, short=short,
                                                   official=official if (official or {}).get('track') == track else None))
                except subprocess.CalledProcessError as exc:
                    detail = exc.stderr or str(exc)
                    candidate_fault |= ('Candidate returned an invalid action' in detail
                                        or 'Paired driver returned an invalid action' in detail)
                    failures.append({'track': track, 'weather': weather, 'phase': phase, 'reason': detail[-600:]})
                    if candidate_fault:
                        break
                except (TimeoutError, subprocess.TimeoutExpired) as exc:
                    failures.append({'track': track, 'weather': weather, 'phase': phase,
                                     'category': 'budget_exhausted' if deadline is not None else 'timeout',
                                     'reason': str(exc)[-600:]})
                except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError) as exc:
                    failures.append({'track': track, 'weather': weather, 'phase': phase, 'reason': str(exc)[-600:]})
            field = None
            if not candidate_fault:
                if deadline is None:
                    field = traffic(parent, package, plan, focus)
                else:
                    field = bounded_traffic(parent, package, plan, focus, deadline)
        status = ('functional_failure' if candidate_fault else 'investigate' if any(row['investigate'] for row in evaluated)
                  else 'incomplete' if evaluated and failures else 'unavailable' if failures else 'measured')
        return {'status': status, 'cases': evaluated, 'failures': failures, 'evaluator': evaluator,
                'budget_exhausted': any(row.get('category') == 'budget_exhausted' for row in failures),
                'window': 'launch' if short else 'full_distance', 'planned_cases': len(cases), 'evaluated_at': datetime.now(timezone.utc).isoformat(),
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
