"""Persistent AGX winner records and fastest playable ghosts."""

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
from functools import lru_cache
import json
import logging
from pathlib import Path
from uuid import UUID

from coach import training
from coach.config import ROOT
from coach.racing_match_data import number


TRACKS = ('crossover', 'highland', 'parkland')
WEATHER = ('dry', 'damp', 'wet', 'saturated', 'wetting', 'drying', 'variable')


def weather_profile(summary):
    """Give each recorded race phase one weather profile."""
    weather = (summary.get('weather_by_phase') or {}).get('race') or {}
    start, end = weather.get('start'), weather.get('end')
    conditions = set(weather.get('observed_conditions') or ())
    order = ('dry', 'damp', 'wet')
    if start not in conditions or end not in conditions or conditions - set(order):
        return None
    if start != end:
        return 'wetting' if order.index(start) < order.index(end) else 'drying'
    if conditions != {start}:
        return 'variable'
    peak = weather.get('peak_wetness')
    return 'saturated' if start == 'wet' and number(peak) and peak >= .975 else start


def _timestamp(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone(timezone.utc).isoformat() if stamp.tzinfo is not None else ''
    except (TypeError, ValueError):
        return ''


def describe(summary, match=None):
    """Identify a classified first-place finish and its comparable distance."""
    track = (summary.get('track') or {}).get('id')
    seat = summary.get('winner_seat')
    result = (summary.get('field_results') or {}).get(str(seat)) or {}
    laps = result.get('completed_laps')
    elapsed = result.get('control_line_crossing_s')
    if (summary.get('status') != 'verified' or summary.get('game') != 'racing'
            or track not in TRACKS or type(seat) is not int or not 0 <= seat < 10
            or result.get('final_position') != 1 or result.get('finish_event_position') != 1
            or result.get('race_status') != 'finished' or result.get('classified') is not True
            or type(laps) is not int or laps < 1 or not number(elapsed) or elapsed <= 0):
        return None
    try:
        match_id = str(UUID(summary['match_id']))
    except (ValueError, TypeError, KeyError, AttributeError):
        return None
    match = match or {}
    if match.get('id') != match_id:
        match = {}
    ranks = (match.get('result') or {}).get('ranks') or []
    if ranks and (len(ranks) <= seat or ranks[seat] != 0):
        return None
    label = summary.get('winner_name')
    label = next((p.get('display_name') for p in match.get('participants') or []
                  if p.get('seat') == seat and p.get('display_name')), label)
    return {'match_id':match_id, 'track':track, 'weather':weather_profile(summary), 'seat':seat,
            'label':label if isinstance(label, str) and label.strip() else f'Car {seat + 1}',
            'laps':laps, 'elapsed_s':elapsed,
            'created_at':_timestamp(match.get('created_at') or summary.get('created_at')),
            'finished_at':_timestamp(match.get('finished_at'))}


def _index_path(store):
    return Path(store)/'training'/'racing-winner-ghosts'/'index.json'


def _index(store):
    try:
        return json.loads(_index_path(store).read_text())
    except FileNotFoundError:
        return {'winners':{}, 'best':{}, 'latest':None}


@contextmanager
def _locked_index(store):
    path = _index_path(store)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield _index(store)


def _slot(record):
    return f"{record['track']}:{record['weather']}:{record['laps']}"


def _identity(record):
    return _slot(record), record['seat'], record['elapsed_s']


def _date(record):
    return record['created_at'] or record['finished_at'], record['match_id']


def remember(store, records, *, owned=False):
    """Save winner facts even when the archived replay still needs fetching."""
    with _locked_index(store) as index:
        changed = False
        for record in records:
            mid = record['match_id']
            old = index['winners'].get(mid) or {}
            if old.get('playable') and _identity(record) != _identity(old):
                continue
            updated = {**record, 'owned':owned or old.get('owned', False), 'playable':old.get('playable', False)}
            for key in ('created_at', 'finished_at'):
                updated[key] = updated[key] or old.get(key, '')
            if record['label'] == f"Car {record['seat'] + 1}" and old.get('label'):
                updated['label'] = old['label']
            if old != updated:
                index['winners'][mid] = updated
                changed = True
        if changed:
            training._save(_index_path(store), index)


def _publish(store, record):
    with _locked_index(store) as index:
        mid = record['match_id']
        saved = index['winners'][mid]
        if _identity(saved) != _identity(record):
            raise ValueError('Winner metadata changed during capture.')
        changed = not saved['playable']
        saved['playable'] = True
        latest = index['winners'].get(index['latest'])
        if saved['owned'] and (latest is None or _date(saved) > _date(latest)):
            index['latest'] = mid
            changed = True
        if saved['weather']:
            slot = _slot(saved)
            current = index['winners'].get(index['best'].get(slot))
            if current is None or saved['elapsed_s'] < current['elapsed_s']:
                index['best'][slot] = mid
                changed = True
        if changed:
            training._save(_index_path(store), index)


def _saved_ghost(store, record):
    from coach import racing_sim_replay

    data = json.loads(racing_sim_replay._reference_path(store, record['match_id']).read_text())
    ghost = data['ghost']
    if (data['track'], ghost['match_id'], ghost['kind'], ghost['result']['elapsed_s'],
            ghost['result']['completed_laps']) != (
                record['track'], record['match_id'], 'official_winner', record['elapsed_s'], record['laps']):
        raise ValueError('Saved winner replay does not match the official result.')
    return {**ghost, 'label':record['label']}


def capture(store, summary_path, *, owned=True, match=None):
    """Save the public trace before the raw replay can rotate out."""
    from coach import racing_sim_replay

    store, summary_path = Path(store), Path(summary_path)
    summary = json.loads(summary_path.read_text())
    if match is None:
        try:
            match = json.loads((store/'logs'/'racing'/f"{UUID(summary['match_id'])}.json").read_text()).get('match')
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            match = {}
    record = describe(summary, match)
    if not record:
        return None
    remember(store, [record], owned=owned)
    if _identity(_index(store)['winners'][record['match_id']]) != _identity(record):
        raise ValueError('Winner metadata differs from an already captured race.')
    try:
        _saved_ghost(store, record)
    except (OSError, ValueError, KeyError, TypeError):
        racing_sim_replay.retain_reference(store, summary_path, label=record['label'])
    _publish(store, record)
    if record['weather']:
        from coach import racing_ghost_tasks
        try:
            racing_ghost_tasks.retain_weather(store, record, {
                kind:summary_path.parent/f'{kind}.download' for kind in ('events', 'frames')}, summary['source_files'])
        except (OSError, ValueError, KeyError, TypeError):
            pass  # Older compact ghosts can still be played while weather evidence is pending.
    return record


def capture_recording(store, summary_path):
    """Keep reporting and cleanup independent of an unavailable ghost."""
    try:
        capture(store, summary_path)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        logging.getLogger(__name__).warning('Racing winner ghost %s: %s', summary_path.parent.name, exc)


def collect_new_results(client, store, matches):
    """Catch up completed rounds between coach polls using the existing collector."""
    from coach import racing_match_data

    index = _index(store)
    for match in sorted(matches, key=lambda row:_timestamp(row.get('created_at'))):
        mid, seat = match.get('id'), match.get('_seat')
        created = _timestamp(match.get('created_at'))
        saved = index['winners'].get(mid) or {}
        if (match.get('status') != 'succeeded' or type(seat) is not int or not 0 <= seat < 10
                or not created or not mid or (saved.get('owned') and saved.get('playable'))):
            continue
        try:
            result = racing_match_data.read(client, {'match_id':mid, 'status':'succeeded', 'seat':seat,
                                                      'created_at':created}, background=True) or {}
            if result.get('status') == 'verified':
                summary_path = Path(store)/'recordings'/'racing'/str(UUID(mid))/f'seat{seat}.summary.json'
                capture(store, summary_path, match=match)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            logging.getLogger(__name__).warning('Racing ghost collection %s: %s', mid, exc)


def catalog(store):
    index = _index(store)
    winners = index['winners']
    records = [winners[mid] for mid in index['best'].values()]
    known = {}
    for record in winners.values():
        if record['weather']:
            slot = _slot(record)
            if slot not in known or record['elapsed_s'] < known[slot]['elapsed_s']:
                known[slot] = record
    return {'tracks':TRACKS, 'weather':WEATHER, 'latest':winners.get(index['latest']),
            'best':sorted(records, key=lambda r:(r['track'], WEATHER.index(r['weather']), r['laps'])),
            'known_best':list(known.values()), 'matches_checked':len(winners)}


def pace_benchmark(store, focus, race_flag):
    """Give the planner the saved winner for the official race's conditions."""
    from coach import racing_pace, racing_section_gaps

    if not race_flag:
        return None
    conditions = {'track':race_flag['track'], 'laps':race_flag['finish_target']['laps'],
                  'weather':weather_profile(focus.get('public_analysis') or {})}
    if not conditions['weather']:
        return None
    index = _index(store)
    winner = index['winners'].get(index['best'].get(_slot(conditions)))
    if not winner:
        return None
    packet = {**conditions, 'match_id':winner['match_id'], 'winner':winner['label'],
              'finish_target':racing_pace.finish_target(winner['elapsed_s'], winner['laps'])}
    try:
        path = Path(store)/'training'/'racing-pace-trials'/'latest-sim-replay.json'
        replay = json.loads(path.read_text())
        if (replay.get('source_match_id') == winner['match_id']
                and replay.get('weather_basis') == 'recorded_public_race_weather'):
            live = replay['baseline']
            ghost = _saved_ghost(store, winner)
            stations = replay.get('gap_sections') or []
            boundaries = sorted({s for row in stations for s in row['station_m']}) or None
            audit = racing_section_gaps.compare(live, ghost, replay['track_length_m'], boundaries) or {}
            losses = []
            for section in audit.get('largest_sections', ()):
                matched = [row for row in section['laps'] if row['matched_wetness'] and row['gap_s'] > 0]
                if not matched:
                    continue
                sample = max(matched, key=lambda row: row['gap_s'])
                losses.append({'station_m':section['station_m'], 'lap':sample['lap'],
                               'loss_s':round(sample['gap_s'], 2),
                               'wetness':round(sample['winner_exit'][1], 2),
                               'baseline_exit_mps':round(sample['own_exit'][0], 1),
                               'winner_exit_mps':round(sample['winner_exit'][0], 1),
                               'baseline_exit_throttle':sample['own_exit'][2],
                               'winner_exit_throttle':sample['winner_exit'][2]})
                if len(losses) == 3:
                    break
            if losses:
                packet['recorded_weather_sections'] = {'baseline_sha256':live['sha256'], 'examples':losses}
    except (OSError, KeyError, TypeError, ValueError):
        pass  # The finish target remains usable without a paired replay.
    return packet


@lru_cache(maxsize=len(TRACKS))
def _centreline(track):
    path = ROOT/'racing'/'agx_racing_gpusim'/'tracks_public'/f'{track}.json'
    return [(p['x'], p['y']) for p in json.loads(path.read_text())['centerline']]


def replay(store, selection):
    index = _index(store)
    match = index['latest'] if selection == 'latest' else str(UUID(selection))
    record = index['winners'].get(match) or {}
    if not record.get('playable'):
        raise FileNotFoundError('No saved winner replay for this race.')
    track = record['track']
    return {'mode':'winner', 'track':track, 'record':record,
            'ghost':_saved_ghost(store, record), 'centreline':_centreline(track)}
