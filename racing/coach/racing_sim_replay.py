"""Add the comparable official winner to a captured Mac simulation."""

from collections import deque
from datetime import datetime, timezone
from functools import lru_cache
from itertools import chain
import json
import logging
from pathlib import Path
import re
from subprocess import TimeoutExpired
from threading import Lock, Thread
from uuid import UUID

from coach import public_match_data, racing_pace, training
from coach.racing_match_data import number

_SAMPLE_TICKS = 6
_comparison_lock = Lock()
_comparison_failed = deque(maxlen=64)
_comparison_running = None
_log = logging.getLogger(__name__)


@lru_cache(maxsize=8)
def _saved_json(path, revision):
    return json.loads(path.read_text())


@lru_cache(maxsize=80)
def _run_summary(path, revision):
    result = json.loads(path.read_text())
    return result if result.pop('samples', None) else None


@lru_cache(maxsize=80)
def _saved_sha(path, revision):
    return public_match_data.sha(path)


def _revision(path):
    stat = path.stat()
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


def _optional_json(path):
    try:
        return _saved_json(path, _revision(path))
    except (OSError, ValueError):
        return None


def _digest(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None


def _date(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.timestamp() if stamp.tzinfo else 0.
    except (ValueError, TypeError):
        return 0.


def _live_release(state):
    attempt = state.get('release_attempt') or {}
    cutoff = datetime.now(timezone.utc).timestamp()
    known = (state.get('counted_series') or {}).get('releases', [])
    active = [row for row in known if _digest(row.get('bundle_sha256'))
              and 0 < _date(row.get('active_from')) <= cutoff]
    if (attempt.get('stage') == 'published' and (attempt.get('activation_response') or {}).get('version_id')
            and _digest(attempt.get('bundle_sha256')) and 0 < _date(attempt.get('active_from')) <= cutoff):
        active.append({**attempt, 'version_id':attempt['activation_response']['version_id']})
    return max(reversed(active), key=lambda row:_date(row['active_from']), default={})


def _strict_coverage(store, evaluator, digest):
    from coach import racing_coverage

    if not _digest(digest):
        return None
    report = _optional_json(store/'training'/'racing-coverage'/evaluator/digest/'report.json') or {}
    cases = report.get('cases') or []
    if ((report.get('bundle_sha256'), report.get('evaluator')) != (digest, evaluator)
            or len(cases) != len(racing_coverage.TRACKS) * len(racing_coverage.PROFILES)
            or {(row['track'], row['profile']) for row in cases}
            != {(t, p) for t in racing_coverage.TRACKS for p in racing_coverage.PROFILES}):
        return None
    return sum(not racing_coverage.case_failures(row) for row in cases)


def _latest_local(store, state, release, evaluator):
    since = _date(release.get('active_from'))
    published = {row.get('bundle_sha256') for row in (state.get('counted_series') or {}).get('releases', [])}
    published.add(release.get('bundle_sha256'))
    attempt = state.get('release_attempt') or {}
    if attempt.get('stage') == 'published':
        published.add(attempt.get('bundle_sha256'))

    def eligible(draft):
        files = draft.get('release_files') or {}
        digest = files.get('bundle_sha256')
        if (not draft.get('ready') or draft.get('uploaded_id') or digest in published
                or _date(draft.get('at')) <= since or _strict_coverage(store, evaluator, digest) != 18):
            return False
        try:
            archive = Path(files['archive']).resolve()
            return (archive.is_relative_to((store/'releases').resolve())
                    and _saved_sha(archive, _revision(archive)) == digest)
        except (OSError, TypeError, KeyError):
            return False

    current = state.get('draft') or {}
    latest = current if eligible(current) else None
    since = max(since, _date(latest.get('at')) if latest else 0.)
    for path in (store/'releases').glob('*/racing-*/operator-draft.json'):
        try:
            if path.stat().st_mtime <= since:
                continue
        except OSError:
            continue
        draft = _optional_json(path) or {}
        if _date(draft.get('at')) > since and eligible(draft):
            latest = draft
            since = _date(draft['at'])
    return latest


def _official_matches(state, date_key):
    for match in sorted(state.get('match_outcomes', []), key=lambda row:_date(row.get(date_key)), reverse=True):
        seat = match.get('seat')
        if match.get('status') != 'succeeded' or type(seat) is not int or not 0 <= seat < 10:
            continue
        try:
            yield str(UUID(match['match_id'])), seat, match
        except (KeyError, TypeError, ValueError, AttributeError):
            continue


def _live_official(store, state):
    from coach import racing_winner_ghosts

    for identity, seat, match in _official_matches(state, 'finished_at'):
        result = {'match_id':identity, 'position':match['rank'] + 1 if type(match.get('rank')) is int else None,
                  'finished_at':match.get('finished_at')}
        summary = _optional_json(store/'recordings'/'racing'/identity/f'seat{seat}.summary.json') or {}
        if (summary.get('status'), summary.get('match_id'), summary.get('seat')) != ('verified', identity, seat):
            return result
        own = summary.get('our_result') or {}
        winner = (summary.get('field_results') or {}).get(str(summary.get('winner_seat'))) or {}
        elapsed, winner_s = own.get('control_line_crossing_s'), winner.get('control_line_crossing_s')
        laps = own.get('completed_laps')
        return {**result, 'track':(summary.get('track') or {}).get('id'),
                'weather':racing_winner_ghosts.weather_profile(summary), 'laps':laps,
                'gap_s':elapsed - winner_s if laps and laps == winner.get('completed_laps')
                and number(elapsed) and number(winner_s) else None}
    return None


def _comparison_release(store, state):
    release = _live_release(state)
    active_since = _date(release.get('active_from'))
    known = state.get('release_identities') or []
    for identity, seat, match in _official_matches(state, 'created_at'):
        started = _date(match.get('created_at'))
        if not started or started < active_since:
            break
        trace = _optional_json(store/'training'/'racing'/f'{identity}-seat{seat}.summary.json') or {}
        if (trace.get('status'), trace.get('game'), trace.get('match_id'), trace.get('seat')) != ('verified', 'racing', identity, seat):
            continue
        digest = trace.get('source_hash')
        if not _digest(digest):
            continue
        try:
            version_id = str(UUID(trace['version_id']))
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
        if any(row.get('version_id') == version_id and row.get('bundle_sha256') != digest for row in known):
            continue
        if digest == release.get('bundle_sha256'):
            return release
        return {'bundle_sha256':digest, 'version_id':version_id, 'active_from':match['created_at'], 'last_raced':True}
    return release


def _comparison_archive(store, release, local, digest):
    from coach import release_preview

    if local:
        return Path(local['release_files']['archive'])
    root = store/'releases'
    exact = root/'by-sha256'/f'{digest}.zip'
    archives = (exact,)
    if release.get('draft_id') and root.resolve() == release_preview.release.STORE.resolve():
        archives += tuple(archive for archive, _, _ in release_preview._archived_locations(
            'racing', release['draft_id'], digest))
    # Operator-prepared builds can be raced before their archive enters the release ledger.
    experiments = store/'experiments'/'racing'
    roots = (root.resolve(), experiments.resolve())
    for path in chain(archives, experiments.rglob('*.zip')):
        try:
            resolved = path.resolve()
            if any(resolved.is_relative_to(location) for location in roots) and _saved_sha(resolved, _revision(resolved)) == digest:
                return resolved
        except OSError:
            continue
    return None


def _measure_comparison(store, parent, scenario, key):
    from coach import racing_ghost_tasks

    global _comparison_running
    try:
        racing_ghost_tasks._baseline(parent, scenario, store=store)
    except (OSError, RuntimeError, ValueError, TimeoutExpired):
        with _comparison_lock:
            _comparison_failed.append(key)
        _log.exception('Winner comparison simulation failed for %s', scenario['winner_match_id'])
    finally:
        with _comparison_lock:
            _comparison_running = None


def _refresh_comparison(store, evaluator, digest, archive, pending):
    """On dashboard polls, fill one recorded replay at a time using the shared Mac sim slot."""
    global _comparison_running
    with _comparison_lock:
        for row, scenario in pending:
            key = (store.resolve(), evaluator, digest, scenario['weather_sha256'])
            if key == _comparison_running:
                row['state'] = 'running'
            elif key in _comparison_failed:
                row['state'] = 'unavailable'
            elif archive is None:
                row['state'] = 'no_archive'
            elif _comparison_running is None:
                _comparison_running = key
                row['state'] = 'running'
                parent = {'archive':str(archive), 'bundle_sha256':digest}
                Thread(target=_measure_comparison, args=(store, parent, scenario, key),
                       name='winner-comparison', daemon=True).start()


def _live_comparison(store, match_id, refresh=False):
    from coach import monitor_accounts, racing_coverage, racing_ghost_tasks, racing_winner_ghosts

    state = _optional_json(monitor_accounts.state_path(store, 'racing')) or {}
    official = _live_official(store, state)
    release = _comparison_release(store, state)
    evaluator = racing_coverage.fingerprint()
    local = _latest_local(store, state, release, evaluator)
    live_sha = release.get('bundle_sha256')
    platform = release.get('platform_number')
    version = f'v{platform}' if type(platform) is int else None
    release_label = (f'Latest AGX-raced build · {live_sha[:8]}' if release.get('last_raced')
                     else f'AGX {version}' if version else 'Published build')
    digest = local['release_files']['bundle_sha256'] if local else live_sha
    if not digest:
        raise FileNotFoundError('No current racing build is saved.')
    local_proof = (local or {}).get('recorded_weather_validation') or {}
    local_coverage = (local or {}).get('publication_coverage') or ((local or {}).get('racing_mac') or {}).get('coverage') or {}
    reference_sha = local_proof.get('parent_sha256') or local_coverage.get('baseline_sha256') or live_sha
    if not _digest(reference_sha) or reference_sha == digest:
        reference_sha = None
    reference_label = release_label if reference_sha == live_sha else 'previous tested build'
    target = 30.
    if match_id is not None:
        match_id = str(UUID(match_id))
    rows = []
    pending = []
    for winner in racing_winner_ghosts.catalog(store)['best']:
        if winner['laps'] != 4 or (match_id and winner['match_id'] != match_id):
            continue
        track, profile, match = (winner[key] for key in ('track', 'weather', 'match_id'))
        row = {'track':track, 'weather':profile, 'winner':winner, 'sim':None, 'gain_s':None, 'state':'no_weather'}
        rows.append(row)
        path = racing_ghost_tasks.weather_path(store, match)
        try:
            weather_sha = _saved_sha(path, _revision(path))
        except OSError:
            continue
        cache = store/'training'/'racing-ghost-tasks'/evaluator/weather_sha

        def run(checksum, label):
            if not checksum:
                return None
            trace = cache/f'{checksum}.json'
            try:
                result = _saved_json(trace, _revision(trace)) if match_id else _run_summary(trace, _revision(trace))
            except (OSError, ValueError):
                return None
            if (not result or (result.get('track'), result.get('profile')) != (track, profile)
                    or (match_id and not result.get('samples')) or not number(result.get('elapsed_s'))):
                return None
            return {'label':label, 'sha256':checksum, 'samples':result.get('samples'),
                    'result':{key:value for key,value in result.items() if key != 'samples'}}

        candidate = run(digest, 'Current local build' if local else release_label)
        if not candidate:
            row['state'] = 'queued'
            pending.append((row, {'track':track, 'profile':profile, 'winner_match_id':match,
                                  'weather_file':str(path.resolve()), 'weather_sha256':weather_sha}))
            continue
        baseline = run(reference_sha, reference_label)
        if match_id:
            return _comparison_replay(store, match, track, profile, winner['elapsed_s'], target, baseline, candidate)
        result = candidate['result']
        elapsed = result['elapsed_s']
        four_laps = result['completed_laps'] == winner['laps'] and result['end'] == 'finished'
        row.update(state='measured', sim={**result,
                      'gap_s':elapsed - winner['elapsed_s'] if four_laps else None,
                   'held_weather_tail_s':max(0., elapsed - result['recorded_weather_through_s'])})
        if four_laps and baseline and baseline['result']['completed_laps'] == winner['laps'] and baseline['result']['end'] == 'finished':
            row['gain_s'] = baseline['result']['elapsed_s'] - elapsed
    if match_id:
        raise FileNotFoundError('No current Mac replay was saved for this winner.')
    if refresh and pending:
        _refresh_comparison(store, evaluator, digest, _comparison_archive(store, release, local, digest), pending)
    measured = [row['sim'] for row in rows if row['sim']]
    clean = [sim for sim in measured if sim['clean'] and sim['gap_s'] is not None]
    return {'version':version, 'bundle_sha256':digest, 'build_name':(local['strategy'].get('name') if local else release.get('name')),
            'reference_label':reference_label if reference_sha else None,
            'matrix_clean':_strict_coverage(store, evaluator, digest), 'recorded_clean':len(clean),
            'target_gap_s':target, 'local_candidate':local is not None, 'release_label':release_label,
            'within_target':sum(abs(sim['gap_s']) <= target for sim in clean), 'cases':rows,
            'official':official}


def current_comparison(store, *, match_id=None, dashboard=False, refresh=False):
    """Read the gated research build and its exact recorded-weather replays."""
    from coach import racing_winner_ghosts

    store = Path(store)
    if dashboard:
        return _live_comparison(store, match_id, refresh)
    folder = store/'training'/'racing-pace-trials'/'within-30'
    progress = json.loads((folder/'progress.json').read_text())
    head = progress['verified_research_candidate']
    report = json.loads((folder/Path(head['proof']['all-winners']).name).read_text())
    live_reference = json.loads((folder/'v54-canonical-winner-benchmark.json').read_text())
    coverage = json.loads((folder/Path(head['proof']['coverage']).name).read_text())
    digest = head['bundle_sha256']
    version = progress['live']['version']
    target = progress['target_gap_s']
    evaluator = report['evaluator']
    if (not report['complete'] or report['bundle_sha256'] != digest
            or not coverage['ok'] or coverage['strict_passed'] != 18 or coverage['strict_failures']
            or (coverage['bundle_sha256'], coverage['evaluator']) != (digest, evaluator)):
        raise ValueError('The research build needs a complete matching validation report.')

    reference = {row['match_id']: row for row in live_reference['cases']}
    cases = {row['match_id']: row for row in report['cases']}
    winners = racing_winner_ghosts._index(store)['winners']

    def reference_case(case):
        row = reference.get(case['match_id'])
        if row and live_reference['evaluator'] == evaluator and row['weather_sha256'] == case['weather_sha256']:
            return row
        return None

    if match_id is None:
        rows = []
        for match in report['best'].values():
            case, winner = cases[match], winners[match]
            baseline = reference_case(case)
            elapsed = case['candidate']['elapsed_s']
            sim = {**case['candidate'], 'gap_s': case['gap_s'],
                   'held_weather_tail_s': max(0., elapsed-case['candidate']['recorded_weather_through_s'])}
            rows.append({'track': case['track'], 'weather': case['profile'], 'winner': winner, 'sim': sim,
                         'gain_s': baseline['candidate']['elapsed_s']-elapsed if baseline else None})
        return {'version': f'v{version}', 'bundle_sha256': digest,
                'reference_version': live_reference['version'], 'matrix_clean': coverage['strict_passed'],
                'recorded_clean': report['clean_finishes'], 'target_gap_s': target,
                'local_candidate': False,
                'within_target': sum(row['sim']['clean'] and row['sim']['completed_laps'] == 4
                                     and abs(row['sim']['gap_s']) <= target for row in rows),
                'cases': rows, 'traffic': [], 'gap_improvements': {}}

    match = str(UUID(match_id))
    if match not in report['best'].values():
        raise ValueError('This winner is outside the current comparison.')
    case = cases[match]
    baseline = reference_case(case)
    if baseline is None:
        raise FileNotFoundError('The baseline replay is unavailable.')
    def sim_run(label, checksum, expected):
        keys = (evaluator, case['weather_sha256'], checksum)
        if not all(re.fullmatch('[0-9a-f]{64}', key) for key in keys):
            raise ValueError('Invalid replay identity.')
        path = store/'training'/'racing-ghost-tasks'/keys[0]/keys[1]/f'{keys[2]}.json'
        result = json.loads(path.read_text())
        samples = result.pop('samples')
        if not samples or any(result[field] != expected[field] for field in ('elapsed_s', 'end', 'completed_laps', 'clean')):
            raise ValueError('Cached replay differs from its recorded result.')
        return {'label': label, 'sha256': checksum, 'samples': samples, 'result': result}

    base_run = sim_run(f'AGX v{live_reference["version"]} in Mac sim', live_reference['bundle_sha256'], baseline['candidate'])
    candidate = sim_run('Current local build', digest, case['candidate'])
    return _comparison_replay(store, match, case['track'], case['profile'], case['winner_s'], target, base_run, candidate)


def _comparison_replay(store, match, track, profile, winner_s, target, baseline, candidate):
    from coach import racing_section_gaps
    from coach import racing_winner_ghosts
    from coach.racing_distance_runner import Track

    winner = racing_winner_ghosts.replay(store, match)
    record = winner['record']
    if (winner['track'], record['weather'], record['elapsed_s'], record['laps']) != (track, profile, winner_s, 4):
        raise ValueError('The winner replay differs from the tested scenario.')
    length = Track(track).L
    through = candidate['result']['recorded_weather_through_s']
    audit = racing_section_gaps.compare(candidate, winner['ghost'], length) or {}
    sections = []
    for section in audit.get('largest_sections', []):
        laps = [{'lap':passage['lap'], 'gap_s':passage['gap_s'],
                 'comparison':racing_section_gaps.comparison_status(passage, through)}
                for passage in section['laps']]
        matched = [row['gap_s'] for row in laps if row['comparison'] == 'matched']
        sections.append({'station_m':section['station_m'], 'gap_s':section['gap_s'],
                         'matched_gap_s':sum(matched) if matched else None, 'laps':laps})
    accounted = sum(row['gap_s'] for row in sections)
    gap = candidate['result']['elapsed_s'] - winner_s
    return {**winner, 'mode': 'comparison', 'current_comparison': True, 'source_match_id': match,
            'weather': profile.capitalize(), 'winner_flag_s': winner_s,
            'finish_target': {'winner_s': winner_s, 'laps': 4,
                              'bounds_s': [max(0., winner_s-target), winner_s+target]},
            'same_sim_trace': bool(baseline and baseline['samples'] == candidate['samples']),
            'baseline': baseline, 'candidate': candidate,
            'track_length_m':length, 'section_audit':{'sections':sections, 'accounted_s':accounted,
                                                     'unallocated_s':gap-accounted}}


def read(store, *, match_id=None):
    store = Path(store)
    folder = store/'training'/'racing-pace-trials'
    latest = folder/'latest-sim-replay.json'
    if match_id is None:
        data = json.loads(latest.read_text())
    else:
        match_id = str(UUID(match_id))
        try:
            data = json.loads((folder/'match-replays'/f'{match_id}.json').read_text())
        except FileNotFoundError:
            data = json.loads(latest.read_text())
        if data.get('source_match_id') != match_id:
            raise FileNotFoundError('No Mac sim replay was captured for this race.')
    try:
        match = str(UUID(data['source_match_id']))
        track = data['track'].lower()
        try:
            saved = json.loads(_reference_path(store, match).read_text())
            ghost = saved['ghost']
            if (saved.get('track'), ghost['kind'], ghost['match_id'], ghost['result']['elapsed_s']) != (
                    track, 'official_winner', match, data['winner_flag_s']):
                raise ValueError('Saved winner does not match this race.')
        except (OSError, ValueError, KeyError, TypeError):
            directory = store/'recordings'/'racing'/match
            summary_path = next(iter(sorted(directory.glob('seat*.summary.json'))))
            ghost = _read_reference(store, summary_path, match, track)
    except (OSError, ValueError, KeyError, TypeError, StopIteration, AttributeError):
        ghost = None
    if ghost:
        data['ghost'] = ghost
        result = ghost['result']
        data['finish_target'] = racing_pace.finish_target(result['elapsed_s'], result['completed_laps'])
    return data


def _reference_path(store, match):
    return store/'training'/'racing-pace-trials'/'winner-references'/f'{match}.json'


def _read_reference(store, summary_path, match, track, label=None):
    files = [summary_path, summary_path.parent/'frames.download', summary_path.parent/'events.download']
    stamp = tuple((p.stat().st_size, p.stat().st_mtime_ns) for p in files)
    return _ghost(summary_path, store/'logs'/'racing'/f'{match}.json', match, track, stamp, label)


def retain_reference(store, summary_path, label=None):
    """Save only the public winner trace used in this experiment."""
    store = Path(store)
    summary_path = Path(summary_path)
    summary = json.loads(summary_path.read_text())
    match = str(UUID(summary['match_id']))
    track = summary['track']['id']
    ghost = _read_reference(store, summary_path, match, track, label)
    training._save(_reference_path(store, match), {'track':track, 'ghost':ghost})
    return ghost


@lru_cache(maxsize=3)
def _ghost(summary_path, log_path, match, track, stamp, label=None):
    summary = json.loads(summary_path.read_text())
    if (summary.get('status'), summary.get('match_id'), summary.get('track', {}).get('id')) != ('verified', match, track):
        raise ValueError('Replay must match the simulation circuit and source race.')
    seat = summary['winner_seat']
    if type(seat) is not int:
        raise ValueError('Winner seat is unavailable.')
    winner = summary['field_results'][str(seat)]
    finish = winner['control_line_crossing_s']
    laps = winner['completed_laps']
    if winner['final_position'] != 1 or winner['race_status'] != 'finished' or not number(finish) or finish <= 0:
        raise ValueError('Winner finish could not be confirmed.')

    sources = {}
    for kind in ('events', 'frames'):
        source = summary['source_files'][kind]
        path = summary_path.parent/f'{kind}.download'
        if path.stat().st_size != source['bytes'] or public_match_data.sha(path) != source['sha256']:
            raise ValueError(f'Public {kind} differ from the verified race recording.')
        sources[kind] = path
    starts = {row['kind']:row['time'] for row in public_match_data.rows(sources['events'])
              if row.get('phase') == 'race' and row.get('kind') in ('lights_out', 'phase_start')
              and number(row.get('time'))}
    start = starts.get('lights_out', starts.get('phase_start'))
    if start is None:
        raise ValueError('Race start is unavailable.')
    samples = _samples(sources['frames'], seat, start, finish)
    crossings = racing_pace.elapsed_by_lap(summary['race_control_line_segments_by_seat'].get(str(seat), []))
    crossings[laps] = finish
    name = label or _winner_name(log_path, match, seat)
    return {'kind':'official_winner', 'seat':seat, 'label':name or f'Car {seat+1}',
            'match_id':match, 'samples':samples,
            'result':{'elapsed_s':finish, 'completed_laps':laps,
                      'lap_crossings_s':[crossings[lap] for lap in sorted(crossings)]}}


def _winner_name(path, match_id, seat):
    try:
        match = json.loads(path.read_text())['match']
        ranks = match['result']['ranks']
        if (match['id'], match['game_id']) == (match_id, 'racing') and ranks[seat] == 0:
            return next(row['display_name'] for row in match['participants'] if row['seat'] == seat
                        and isinstance(row.get('display_name'), str) and row['display_name'].strip())
    except (OSError, ValueError, KeyError, TypeError, IndexError, StopIteration):
        pass
    return None


def _samples(path, seat, start, finish):
    result = []
    sampled = -_SAMPLE_TICKS
    last = None
    for frame in public_match_data.rows(path):
        if frame.get('phase') != 'race':
            continue
        elapsed = frame['time'] - start
        if elapsed < 0:
            continue
        if elapsed > finish + .2:
            break
        car = next((car for car in frame['cars'] if car['seat'] == seat), None)
        if car is None:
            continue
        values = [elapsed, car['x'], car['y'], car['speed_mps'], car['s'], car['lap']+1,
                  (frame.get('weather') or {}).get('track_wetness'),
                  car.get('throttle'), car.get('brake'), car.get('steer')]
        if not all(number(v) for v in values[:6]):
            continue
        if elapsed >= finish and last:
            fraction = (finish - last[0]) / (elapsed - last[0])
            values[0] = finish
            values[1:3] = [last[i] + fraction*(values[i] - last[i]) for i in (1, 2)]
            result.append(values)
            break
        if frame['tick'] >= sampled + _SAMPLE_TICKS:
            result.append(values)
            sampled = frame['tick']
        last = values
    if len(result) < 2 or result[0][0] > .2 or result[-1][0] != finish:
        raise ValueError('Public winner frames do not cover the whole race.')
    return [[round(v, 4) if number(v) else None for v in row] for row in result]
