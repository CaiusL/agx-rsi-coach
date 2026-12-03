"""Select and measure one winner-ghost pace task at a time."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
from uuid import UUID

from coach import public_match_data, racing_coverage, racing_pace, racing_resources
from coach import racing_section_gaps, racing_winner_ghosts, training


WEATHER_COLUMNS = ('track_wetness', 'rain_intensity', 'air_temp_c', 'track_temp_c', 'condition')
CONTROL_REFERENCE_VERSION = 1
MIN_GAIN_S = .05
MAX_WETNESS_SPREAD = .08
TESTED = {'target_untested', 'sector_regression', 'sector_not_improved', 'ghost_distance_regression',
          'ghost_finish_not_improved', 'coverage_failed', 'regression', 'repeated_failed_edit', 'sector_passed'}


def _weather_path(store, match, directory):
    return Path(store)/'training'/'racing-winner-ghosts'/directory/f'{UUID(match)}.json'


def weather_path(store, match):
    verified = _weather_path(store, match, 'weather-with-events')
    return verified if verified.is_file() else _weather_path(store, match, 'weather')


def retain_weather(store, record, files, sources):
    path = _weather_path(store, record['match_id'], 'weather-with-events')
    if not path.is_file():
        training._save(path, recorded_weather(record, files, sources))


def recorded_weather(record, files, sources):
    for name in ('frames', 'events'):
        if public_match_data.sha(files[name]) != sources[name]['sha256']:
            raise ValueError('Public weather sources changed after verification.')
    events = [row for row in public_match_data.rows(files['events']) if row.get('phase') == 'race']
    starts = {row['kind']: row['tick'] for row in events if row.get('kind') in ('phase_start', 'lights_out')}
    start = starts.get('lights_out', starts.get('phase_start'))
    if type(start) is not int:
        raise ValueError('The race start tick is missing from the weather recording.')
    rows = [[row['tick'] - start, *(row['weather'][name] for name in WEATHER_COLUMNS)]
            for row in public_match_data.rows(files['frames'])
            if row.get('phase') == 'race' and row['tick'] >= start]
    finish_s = record.get('elapsed_s')
    # A proposal can use a complete weather tape even if nobody finished the race.
    required_s = finish_s
    if required_s is None:
        ends = [row['tick'] for row in events if row.get('kind') == 'race_closed']
        if len(ends) != 1 or ends[0] <= start:
            raise ValueError('The race end tick is missing from the weather recording.')
        required_s = (ends[0] - start - 18)/60
    if (not rows or rows[0][0] > 12 or rows[-1][0]/60 < required_s
            or any(not 0 < b[0] - a[0] <= 18 for a, b in zip(rows, rows[1:]))):
        raise ValueError('Recorded weather does not cover the race.')
    by_tick = {row[0]: row for row in rows}
    weather_event_ticks = set()
    for event in events:
        if event.get('kind') != 'weather_change':
            continue
        tick = event['tick'] - start
        if not 0 <= tick <= rows[-1][0]:
            continue
        payload = event['payload']
        observation = [tick, *(payload[name] for name in WEATHER_COLUMNS)]
        if tick in by_tick and by_tick[tick][-1] != observation[-1]:
            raise ValueError('Public weather frame and event disagree on the condition.')
        by_tick[tick] = observation
        weather_event_ticks.add(tick)
    return {'match_id':record['match_id'], 'track':record['track'], 'profile':record['weather'],
            'official_finish_s':finish_s, 'frame_sha256':sources['frames']['sha256'],
            'event_sha256':sources['events']['sha256'], 'weather_event_ticks':sorted(weather_event_ticks),
            'columns':['tick', *WEATHER_COLUMNS], 'rows':[by_tick[tick] for tick in sorted(by_tick)]}


def reference(store, focus):
    flag = racing_pace.winner_flag(focus)
    if not flag:
        return None
    track = flag['track']
    profile = racing_winner_ghosts.weather_profile(focus.get('public_analysis') or {})
    if not profile or flag['finish_target']['laps'] != 4:
        return None
    best = next((row['match_id'] for row in racing_winner_ghosts.catalog(store)['best']
                 if (row['track'], row['weather'], row['laps']) == (track, profile, 4)), None)
    for match in dict.fromkeys((best, focus['match_id'])):
        if not match:
            continue
        try:
            path = weather_path(store, match)
            weather = json.loads(path.read_text())
            saved = racing_winner_ghosts.replay(store, match)
            record = saved['record']
            if ((record['track'], record['weather'], record['laps']) == (track, profile, 4)
                    and (weather['match_id'], weather['track'], weather['profile'], weather['official_finish_s'])
                    == (match, track, profile, record['elapsed_s'])
                    and weather['columns'] == ['tick', *WEATHER_COLUMNS] and weather['rows']):
                return {'track':track, 'profile':profile, 'winner_match_id':match, 'winner_s':record['elapsed_s'],
                        'weather_file':str(path.resolve()), 'weather_sha256':public_match_data.sha(path),
                        'ghost':saved['ghost']}
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return None


def _simulate(bundle, scenario, **options):
    path = Path(scenario['weather_file'])
    if public_match_data.sha(path) != scenario['weather_sha256']:
        raise ValueError('The recorded weather changed after selecting the pace task.')
    payload = json.dumps({'weather_file':str(path), **options})
    with racing_coverage.sim_slot():
        process = subprocess.run(['/usr/bin/nice', '-n', '10', sys.executable, '-I', str(racing_coverage.RUNNER),
                                  str(Path(bundle).resolve()), scenario['track'], scenario['profile'],
                                  '--recorded', payload], capture_output=True, text=True, timeout=240,
                                 env=racing_resources.environment())
    if process.returncode:
        lines = (process.stderr or process.stdout).strip().splitlines()
        raise ValueError(lines[-1] if lines else 'The recorded-weather simulator stopped.')
    return json.loads(process.stdout)


def _baseline(parent, scenario, *, store=None):
    archive = Path(parent['archive'])
    digest = public_match_data.sha(archive)
    if digest != parent['bundle_sha256']:
        raise ValueError('The exact parent archive changed.')
    training_root = Path(store)/'training' if store is not None else training.STORE
    path = (training_root/'racing-ghost-tasks'/racing_coverage.fingerprint()/scenario['weather_sha256']
            /f'{digest}.json')
    if not path.is_file():
        training._save(path, _simulate(archive, scenario, capture=True))
    return json.loads(path.read_text())


def _task_key(task):
    fields = ('track', 'profile', 'winner_match_id', 'weather_sha256', 'parent_sha256',
              'evaluator', 'test_target', 'method', 'control')
    return hashlib.sha256(json.dumps([task[k] for k in fields], sort_keys=True).encode()).hexdigest()[:20]


def _wetness_span(values):
    low, high = min(values), max(values)
    return high - low <= MAX_WETNESS_SPREAD and racing_pace.wet_band(low) == racing_pace.wet_band(high)


def _passage_wetness(row):
    return [row[key][1] for key in ('own_entry', 'own_exit', 'winner_entry', 'winner_exit')]


def _corner_target(section, witness, passages):
    """Use the biggest loss to pick conditions and include every comparable lap."""
    wetness = _passage_wetness(witness)
    laps = [witness['lap'] - 1]
    anchor = wetness[:]
    ordered = sorted(passages, key=lambda row: max(anchor + _passage_wetness(row)) - min(anchor + _passage_wetness(row)))
    for other in ordered:
        if other is witness:
            continue
        combined = wetness + _passage_wetness(other)
        if _wetness_span(combined):
            wetness = combined
            laps.append(other['lap'] - 1)
    return {'station_m':section['station_m'], 'laps':sorted(laps),
            'wetness':[max(0., round(min(wetness)-.025, 4)), min(1., round(max(wetness)+.025, 4))]}


def select(state, focus, parent):
    public_track = (focus.get('public_analysis') or {}).get('track') or {}
    length = public_track.get('length_m')
    if not racing_pace.number(length):
        return {'status':'missing_weather'}, None
    scenario = reference(training.STORE.parent, focus)
    if not scenario:
        return {'status':'missing_weather'}, None
    return select_scenario(state, parent, scenario, length, focus['match_id'])


def select_scenario(state, parent, scenario, length, source_match_id, *, baseline=None,
                    tolerance=racing_pace.WINNER_FINISH_TOLERANCE_S):
    if baseline is None:
        baseline = _baseline(parent, scenario)
    info = {k:v for k,v in scenario.items() if k != 'ghost'}
    status = {'winner_match_id':info['winner_match_id'], 'track':info['track'], 'profile':info['profile'],
              'source_match_id':source_match_id, 'parent_sha256':parent['bundle_sha256'],
              'winner_s':info['winner_s'], 'parent_s':baseline['elapsed_s'],
              'parent_laps':baseline['completed_laps'],
              'weather_through_s':baseline['recorded_weather_through_s'],
              'control_reference_version':CONTROL_REFERENCE_VERSION}
    if baseline['clean'] and baseline['completed_laps'] == 4 and baseline['elapsed_s'] <= info['winner_s'] + tolerance:
        return {**status, 'status':'target_reached'}, None
    if not baseline['clean'] or baseline['completed_laps'] != 4:
        return {**status, 'status':'baseline_unsafe'}, None
    run = {'samples':baseline['samples'], 'result':baseline}
    audit = racing_section_gaps.compare(run, scenario['ghost'], length, control_reference=True) or {}
    attempts = {row['id']:row for row in state.get('racing_ghost_attempts', [])}
    tasks = {}
    common = {**info, 'track_length_m':length, 'parent_id':parent['id'], 'parent_sha256':parent['bundle_sha256'],
              'evaluator':racing_coverage.fingerprint(), 'baseline_finish_s':baseline['elapsed_s']}
    for section in audit.get('sections', []):
        passages = [row for row in section['laps'] if racing_section_gaps.comparison_status(
            row, baseline['recorded_weather_through_s']) == 'matched']
        for row in passages:
            if row['gap_s'] <= MIN_GAIN_S:
                continue
            entry, exit_, winner_entry, winner_exit = (row[k] for k in ('own_entry', 'own_exit', 'winner_entry', 'winner_exit'))
            test_target = _corner_target(section, row, passages)
            samples = row['control_reference']
            pairs = [(entry, winner_entry), (exit_, winner_exit), *((p['baseline'], p['winner']) for p in samples)]
            braking = any(a[3] is not None and b[3] is not None and a[3] - b[3] >= .05
                          for a,b in pairs)
            controls = [('prepare_pace', 'brake')] if braking else []
            if any(a[2] is not None and b[2] is not None and b[2] - a[2] >= .08 for a,b in pairs):
                flat_speed = abs(exit_[0] - entry[0]) < .5
                needs_pace_method = flat_speed or 0 in test_target['laps']
                controls.append(('prepare_pace' if needs_pace_method else 'trajectory_acceleration', 'throttle'))
            line_gaps = [*row['line_gap_m'], *(p['line_gap_m'] for p in samples)]
            if max((v for v in line_gaps if v is not None), default=0.) >= 1.5:
                controls.append(('prepare_pace', 'steer'))
            for method, control in controls:
                task = {**common, 'test_target':test_target, 'method':method, 'control':control, 'loss_s':round(row['gap_s'], 3),
                        'baseline_entry':entry, 'baseline_exit':exit_, 'winner_entry':winner_entry, 'winner_exit':winner_exit,
                        'line_gap_m':row['line_gap_m'], 'witness_lap':row['lap'], 'control_reference':samples,
                        'lap_losses_s':{r['lap']:round(r['gap_s'], 3) for r in passages if r['lap']-1 in test_target['laps']}}
                task['id'] = _task_key(task)
                key = (*section['station_m'], control)
                if key not in tasks or task['loss_s'] > tasks[key]['loss_s']:
                    tasks[key] = task
    remaining = []
    for task in tasks.values():
        attempt = attempts.get(task['id'])
        if not attempt:
            remaining.append(task)
        elif _can_retry(attempt):
            remaining.append({**task, 'retry_feedback':attempt['target_diagnostic']})
    task = max(remaining, key=lambda t:('retry_feedback' in t, t['loss_s']), default=None)
    stage = 'queued' if task else 'exhausted' if tasks else 'no_comparable_loss'
    return {**status, 'status':stage, 'remaining':len(remaining)}, task


def _matched_passages(run, target):
    low, high = target['wetness']
    return {row['lap'] - 1:row for row in run['sector_passages']
            if row['lap'] - 1 in target['laps'] and row['exit_s'] <= run['recorded_weather_through_s']
            and low <= row['wetness'][0] <= row['wetness'][1] <= high}


def screen(parent, candidate, task, control):
    target = task['test_target']
    sector = {'sector':target['station_m'], 'stop_after_lap':max(target['laps'])}
    before = _simulate(parent, task, compare=str(Path(candidate).resolve()), target=target, **sector)
    prior = _matched_passages(before, target)
    exposure = {lap:before['target_exposure'].get(str(lap), {}) for lap in prior}
    changed = {lap:(evidence.get('changed_controls') or {}).get(control, 0) for lap,evidence in exposure.items()}
    result = {'ok':False, 'track':task['track'], 'task_id':task['id'], 'test_target':target,
              'baseline_sha256':task['parent_sha256'], 'bundle_sha256':public_match_data.sha(candidate),
              'winner_match_id':task['winner_match_id'], 'weather_sha256':task['weather_sha256'],
              'winner_s':task['winner_s'], 'profile':task['profile'], 'control':control,
              'exercised':False, 'passages':[], 'cases':[]}
    if not before['clean'] or not any(changed.values()):
        calls = sum(row.get('eligible_calls', 0) for row in exposure.values())
        if not before['clean']:
            code, reason = 'baseline_unsafe', 'The baseline encountered an unsafe event before the target exit.'
        elif not calls:
            code = 'target_not_reached'
            reason = 'The baseline did not provide a clean, weather-matched passage with eligible control calls.'
        else:
            code = 'target_control_unchanged'
            reason = f'The car reached the test window, but {control} stayed unchanged in {calls} matched calls.'
        return {**result, 'status':'target_untested',
                'reason':reason, 'target_diagnostic':{'code':code,'control':control,'eligible_calls':calls,
                    'matched_laps':[lap + 1 for lap in prior],
                    'changed_controls':{str(lap + 1): row.get('changed_controls', {}) for lap, row in exposure.items()}}}
    result['exercised'] = True
    after = _simulate(candidate, task, **sector)
    if not after['clean']:
        return {**result, 'status':'sector_regression', 'reason':'The candidate caused an unsafe event before the target exit.'}
    updated = _matched_passages(after, target)
    result['passages'] = [{'profile':task['profile'], 'lap':lap, 'gain_s':round(a['elapsed_s'] - updated[lap]['elapsed_s'], 4),
                           'eligible_calls':exposure[lap].get('eligible_calls', 0), 'changed_calls':changed[lap]}
                          for lap,a in prior.items() if lap in updated and _wetness_span(a['wetness'] + updated[lap]['wetness'])]
    gains = [row['gain_s'] for row in result['passages'] if row['changed_calls']]
    if len(result['passages']) != len(prior):
        return {**result, 'status':'sector_not_improved', 'reason':'The candidate did not complete every baseline passage at comparable wetness.'}
    if any(row['gain_s'] < -MIN_GAIN_S for row in result['passages']):
        return {**result, 'status':'sector_not_improved', 'reason':'The corner lost more than 0.05 s on a comparable lap.'}
    if not gains or max(gains) <= MIN_GAIN_S or sum(gains) <= MIN_GAIN_S:
        return {**result, 'status':'sector_not_improved', 'reason':'The intended control changed without a comparable sector gain above 0.05 s.'}
    race = _simulate(candidate, task)
    held_tail = race['elapsed_s'] > race['recorded_weather_through_s']
    result['recorded_finish'] = {'elapsed_s':race['elapsed_s'], 'completed_laps':race['completed_laps'], 'clean':race['clean'],
                                 'baseline_s':task['baseline_finish_s'], 'weather_through_s':race['recorded_weather_through_s'],
                                 'held_weather_tail':held_tail,
                                 **racing_pace.finish_comparison(racing_pace.finish_target(task['winner_s'], 4),
                                     race['completed_laps'], race['elapsed_s'], race['clean'] and race['end'] == 'finished')}
    if held_tail:
        result['recorded_finish']['within_target'] = False
    if not race['clean'] or race['completed_laps'] != 4 or race['end'] != 'finished':
        return {**result, 'status':'ghost_distance_regression', 'reason':'The sector gained time, but the recorded-weather race failed four clean laps.'}
    if task['baseline_finish_s'] - race['elapsed_s'] <= MIN_GAIN_S:
        return {**result, 'status':'ghost_finish_not_improved', 'reason':'The sector gained time, but the full race did not get faster.'}
    return {**result, 'ok':True, 'status':'sector_passed', 'reason':'The target control changed, the sector got faster and the four-lap race improved cleanly.'}


def record(state, task, review, *, limit=256):
    if not task or review.get('status') not in TESTED | {'proposal_failed'}:
        return
    attempts = state.get('racing_ghost_attempts', [])
    last = next((row for row in attempts if row['id'] == task['id']), {})
    previous = [row for row in attempts if row['id'] != task['id']]
    row = {k:task[k] for k in ('id', 'winner_match_id', 'parent_sha256', 'track', 'profile', 'test_target', 'method')}
    sector = review.get('sector_screen') or {}
    row.update(status=review['status'], reason=review.get('reason'), exercised=bool(sector.get('exercised')),
               recorded_finish=sector.get('recorded_finish'), attempts=last.get('attempts', 0) + 1,
               target_diagnostic=sector.get('target_diagnostic'))
    attempts = previous + [row]
    state['racing_ghost_attempts'] = attempts[-limit:] if limit else attempts


def _can_retry(row):
    return (row.get('status') == 'target_untested' and row.get('attempts') == 1 and
            (row.get('target_diagnostic') or {}).get('code') == 'target_control_unchanged')


def retry_pending(state, task):
    return any(row['id'] == task['id'] and _can_retry(row)
               for row in state.get('racing_ghost_attempts', []))


def completed(state, task):
    return any(row['id'] == task['id'] and not _can_retry(row)
               for row in state.get('racing_ghost_attempts', []))


def diagnosis(task):
    start, end = task['test_target']['station_m']
    laps = ', '.join(str(lap + 1) for lap in task['test_target']['laps'])
    return {'decision':'implement', 'target':'driver', 'function':f"Driver.{task['method']}",
            'change':f"Test {task['control']} at {start}–{end} m (validation laps {laps})",
            'objective':f"Reduce the {task['loss_s']:.2f} s sector loss and improve the clean four-lap finish.",
            'evidence':['The same physical corner is checked on all comparable recorded laps.']}


def model_task(task):
    source_hint = {'steer':'reference lane road_geometry curvature safe_line',
                   'brake':'braking brake_margin decel budget reachable envelope',
                   'throttle':'acceleration drive_force demand target available grip'}[task['control']]
    if (task['control'], task['method']) == ('throttle', 'prepare_pace'):
        source_hint = 'approach speed limit cap squared curvature exit'

    def movement(values):
        return [round(v, 3) if racing_pace.number(v) else None for v in values]

    return {**{k:task[k] for k in ('track', 'profile', 'parent_id', 'track_length_m', 'winner_match_id',
                                   'winner_s', 'baseline_finish_s', 'control', 'loss_s')},
            'task_id':task['id'], 'locked_test_target':task['test_target'],
            'movement_witness_lap':task['witness_lap'], 'lap_losses_s':task['lap_losses_s'],
            'movement_columns':['speed_mps', 'wetness', 'throttle', 'brake', 'steer'],
            'steering_units':{'baseline':'normalized request', 'winner':'recorded wheel angle in radians'},
            'movement':{k:movement(task[k])
                        for k in ('baseline_entry', 'baseline_exit', 'winner_entry', 'winner_exit')},
            'control_reference':[{'station_m':round(p['station_m'], 1), 'baseline':movement(p['baseline']),
                                  'winner':movement(p['winner']), 'line_gap_m':round(p['line_gap_m'], 2)}
                                 for p in task.get('control_reference', [])],
            'line_gap_m':[round(v, 2) if v is not None else None for v in task['line_gap_m']],
            **({'previous_screen':task['retry_feedback']} if 'retry_feedback' in task else {}),
            'diagnosis':{'change':f"Measure {task['control']} at the assigned sector", 'source_hint':source_hint, 'objective':
                         'Preserve the original guards and validate the exact sector before full races.'}}
