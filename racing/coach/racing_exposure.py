"""Record where a released racing experiment actually encountered its scope."""

from datetime import datetime
import json

from pathlib import Path

from coach.config import ROOT
from coach.racing_catalog import RECOVERY_STATION_M
from coach.racing_pace import number


LOGS = ROOT / 'state/logs/racing'
TRACKS = {
    'parkland_pit_timing': 'parkland',
    'crossover_corner_recovery': 'crossover',
    'highland_clean_pace': 'highland',
}
HISTORY_LIMIT = 36
LEGACY_NAME = 'parkland-overcut-lap2-01'
STATUSES = ('exercised', 'eligible_unmeasured', 'untested', 'unknown')


def _own(row, focus):
    seat = focus.get('seat')
    return (type(seat) is int and bool(focus.get('match_id'))
            and row.get('match_id') == focus['match_id']
            and row.get('seat', row.get('our_seat')) == seat)


def _public(focus):
    replay = focus.get('public_analysis') or {}
    if replay.get('status') == 'verified' and _own(replay, focus):
        return replay
    return {}


def _releases(state):
    return (list(state.get('release_identities') or [])
            + list((state.get('counted_series') or {}).get('releases') or []))


def _played_release(state, focus):
    trace = focus.get('training') or {}
    version, source = trace.get('version_id'), trace.get('source_hash')
    if trace.get('status') != 'verified' or not _own(trace, focus) or not version:
        return None
    matches = [
        row for row in _releases(state)
        if row.get('version_id') == version and (not source or row.get('bundle_sha256') == source)
        and row.get('catalog_id') in TRACKS
    ]
    if not matches:
        return None
    first = matches[0]
    if any((row.get('catalog_id'), row.get('catalog_scope')) !=
           (first.get('catalog_id'), first.get('catalog_scope')) for row in matches):
        return None
    return first


def _bound_audit(audit, focus):
    trace = focus.get('training') or {}
    if (not isinstance(audit, dict) or audit.get('status') != 'verified_replay'
            or audit.get('action_mismatches') != 0 or not _own(audit, focus)):
        return {}
    if not trace.get('sha256') or audit.get('trace_sha256') != trace['sha256']:
        return {}
    return audit


def _pit_lap(event, replay, seat):
    """Infer the lap only when a stop is unambiguously between control crossings."""
    payload = event.get('payload') or {}
    lap = payload.get('lap', event.get('lap'))
    if type(lap) is int and lap >= 0:
        return lap
    elapsed = event.get('elapsed_from_lights_out_s')
    if not number(elapsed) or elapsed < 0:
        return None
    segments = (replay.get('race_control_line_segments_by_seat') or {}).get(str(seat)) or []
    own = replay.get('our_result') or {}
    completed = own.get('completed_laps')
    if type(completed) is not int or completed < 0:
        return None
    by_lap = {row.get('to_completed_laps'): row.get('elapsed_from_lights_out_bounds_s')
              for row in segments}
    for lap in range(1, completed + 1):
        bounds = by_lap.get(lap)
        if not bounds or len(bounds) != 2 or not all(map(number, bounds)):
            return None
        if elapsed < bounds[0]:
            return lap - 1
        if elapsed <= bounds[1]:
            return None
    return completed


def _pit_exposure(replay, seat, scope, audit):
    lap = scope.get('stop_lap', 2)
    timeline = replay.get('pit_timeline_by_seat')
    if type(lap) is not int or lap < 0:
        return 'unknown', 'The released intervention has no usable stop-lap scope.', {}
    if not isinstance(timeline, dict):
        return 'unknown', 'The verified replay has no pit timeline.', {}
    entries = [row for row in timeline.get(str(seat), []) if row.get('kind') == 'pit_entry']
    observed = [_pit_lap(row, replay, seat) for row in entries]
    details = {'stop_lap': lap, 'pit_entry_laps': observed}
    deferred = ((audit.get('phases') or {}).get('race') or {}).get('pit_timing_deferred_calls')
    if type(deferred) is int and deferred > 0:
        details['pit_timing_deferred_calls'] = deferred
    if lap in observed:
        entry = entries[observed.index(lap)]
        details['pit_entry_elapsed_s'] = entry.get('elapsed_from_lights_out_s')
        return 'exercised', 'Own verified pit entry occurred on the scoped lap.', details
    if None in observed:
        return 'unknown', 'One or more pit entries could not be assigned a lap.', details
    if details.get('pit_timing_deferred_calls'):
        return 'exercised', 'The exact played driver deferred an eligible early request. No later pit entry was recorded.', details
    return 'untested', 'The verified pit timeline has no own entry on the scoped lap.', details


def _interval(value):
    if isinstance(value, (list, tuple)) and len(value) == 2 and all(map(number, value)) and value[0] < value[1]:
        return list(value)
    return None


def _sector_exposure(catalog_id, scope, audit):
    sectors = audit.get('sectors')
    if not isinstance(sectors, list) or not sectors:
        return 'unknown', 'A match-bound own decision audit is needed for sector exposure.', {}
    recovering = catalog_id == 'crossover_corner_recovery'
    context = 'recovery' if recovering else 'clean'
    bounds = _interval(scope.get('station_m')) or (list(RECOVERY_STATION_M) if recovering else None)
    regime = scope.get('regime')
    regimes = (regime,) if regime in ('dry', 'damp', 'wet') else (('damp', 'wet') if recovering else ())
    details = {'context': context}
    if bounds:
        details['station_m'] = bounds
    if regimes:
        details['regimes'] = list(regimes)
    calls = 0
    usable_rows = 0
    for row in sectors:
        station = _interval(row.get('station_m'))
        if row.get('phase') != 'race' or not station:
            continue
        usable_rows += 1
        if row.get('context') != context or (regimes and row.get('regime') not in regimes):
            continue
        if bounds and (station[0] >= bounds[1] or station[1] <= bounds[0]):
            continue
        count = row.get('calls')
        if type(count) is int and count > 0:
            calls += count
    if not usable_rows:
        return 'unknown', 'No audited race sectors were available.', details
    details['applicable_calls'] = calls
    if calls:
        return 'eligible_unmeasured', 'The target conditions appeared in audited sectors. Branch activation remains unmeasured.', details
    return 'untested', 'The target conditions did not appear in the audited race sectors.', details


def _observation(focus, release, audit=None):
    catalog_id = release['catalog_id']
    default_track = TRACKS[catalog_id]
    scope = release.get('catalog_scope')
    scope = scope if isinstance(scope, dict) else {}
    target = scope.get('track_id') or default_track
    replay = _public(focus)
    track = replay.get('track') or {}
    track_id = track.get('id') if isinstance(track, dict) else track
    row = {
        'catalog_id': catalog_id, 'match_id': focus['match_id'], 'created_at': focus.get('created_at'),
        'target_track': target, 'track_id': track_id,
        'release_version_id': release.get('version_id'), 'draft_id': release.get('draft_id'),
    }
    if release.get('attribution'):
        row['attribution'] = release['attribution']
    wet_race = (replay.get('our_result') or {}).get('wet_race')
    if type(wet_race) is bool:
        row['wet_race'] = wet_race
    audit = _bound_audit(audit, focus)
    if target != default_track or not track_id:
        status, reason, detail = 'unknown', 'The verified circuit or declared scope is unavailable.', {}
    elif track_id != target:
        status, reason, detail = 'untested', f'The trial targeted {target} and played on {track_id}.', {}
    elif catalog_id == 'parkland_pit_timing':
        status, reason, detail = _pit_exposure(replay, focus['seat'], scope, audit)
        for key in ('first_wet_race_elapsed_s', 'first_wet_race_tick'):
            if number(audit.get(key)):
                detail[key] = audit[key]
    else:
        status, reason, detail = _sector_exposure(catalog_id, scope, audit)
    return {**row, 'status': status, 'reason': reason, **detail}


def _newer_or_equal(match_at, active_from):
    try:
        return datetime.fromisoformat(match_at) >= datetime.fromisoformat(active_from)
    except (TypeError, ValueError):
        return False


def _legacy_observations(state, directory):
    # Bootstrap one known legacy experiment from a matched recorded deployment.
    # It predates catalog IDs and its own decision trace was not retained.
    releases = [
        row for row in _releases(state)
        if row.get('name') == LEGACY_NAME and row.get('submission_id') and row.get('active_from')
    ]
    if not releases:
        return []
    try:
        logs = sorted(directory.glob('*.json'), key=lambda path: path.stat().st_mtime, reverse=True)[:40]
    except OSError:
        return []
    results = []
    for path in logs:
        try:
            record = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        book = record.get('played_strategy') or {}
        focus = record.get('result') or {}
        slot = record.get('next_plan_b') or {}
        thesis = str(book.get('thesis') or '').lower()
        stops = book.get('stops') or []
        if (book.get('name') != LEGACY_NAME or book.get('start_compound') != 'soft'
                or len(stops) != 1 or stops[0].get('lap') != 2 or stops[0].get('compound') != 'medium'
                or not all(word in thesis for word in ('parkland', 'overcut', 'lap 1', 'lap 2'))
                or focus.get('match_id') != path.stem or record.get('slot') != 'B'
                or slot.get('strategy') != book or (slot.get('last') or {}).get('match_id') != path.stem):
            continue
        matched = next((row for row in releases if row['submission_id'] == slot.get('submission_id')
                        and _newer_or_equal(focus.get('created_at'), row['active_from'])), None)
        track = (_public(focus).get('track') or {}).get('id')
        # Do not infer an on-target result from a legacy strategy name.
        if matched and track and track != 'parkland':
            results.append(_observation(focus, {**matched, 'catalog_id': 'parkland_pit_timing',
                                               'attribution': 'legacy_played_book_and_submission',
                                               'catalog_scope': {'track_id': 'parkland', 'stop_lap': 2}}))
    return results


def reconcile(state, focus, audit=None, *, logs=None):
    """Persist compact match-bound exposure, upgrading unknown rows when data arrives."""
    focus = focus or {}
    before = state.get('racing_exposure') or {}
    rows = {(row['catalog_id'], row['match_id']): row for row in before.get('history', [])}
    if not before.get('legacy_checked'):
        for row in _legacy_observations(state, Path(logs) if logs is not None else LOGS):
            rows.setdefault((row['catalog_id'], row['match_id']), row)
    release = _played_release(state, focus) if focus.get('match_id') else None
    if release:
        row = _observation(focus, release, audit)
        key = (row['catalog_id'], row['match_id'])
        if row['status'] != 'unknown' or key not in rows:
            rows[key] = row
    history = sorted(rows.values(), key=lambda row: (row.get('created_at') or '', row['match_id']))
    updated = {'legacy_checked': True, 'history': history[-HISTORY_LIMIT:]}
    if before == updated:
        return False
    state['racing_exposure'] = updated
    return True


def evidence(state):
    """Small planner view. A scoped action or hit never proves a pace or safety gain."""
    history = (state.get('racing_exposure') or {}).get('history') or []
    summary = {}
    for catalog_id in TRACKS:
        rows = [row for row in history if row['catalog_id'] == catalog_id]
        summary[catalog_id] = {
            'counts': {status: sum(row['status'] == status for row in rows) for status in STATUSES},
            'recent': rows[-3:],
        }
    return {
        'experiments': summary,
        'limits': 'Exposure is distinct from improvement. Out-of-scope races do not test a scoped intervention. '
                  'A matching sector establishes opportunity, while observed pit entry establishes only that action.',
    }
