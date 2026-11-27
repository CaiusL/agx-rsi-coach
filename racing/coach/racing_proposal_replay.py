"""Retain the exact screened proposal and render a solo preview on request."""
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import tempfile
from uuid import UUID

from coach import public_match_data, racing_coverage, racing_ghost_tasks, racing_pace, racing_winner_ghosts, training
from coach.bundle import build
from coach.config import ROOT


def _folder(store):
    return Path(store)/'training'/'racing-pace-trials'/'proposal'


def remember(store, candidate, review, *parents, at=None):
    """Save only proposals with a digest from a real Mac screen and an exact parent."""
    sector = review.get('sector_screen') or {}
    parent_hash = (sector.get('baseline_sha256') or review.get('regression_baseline_sha256')
                   or review.get('baseline_sha256'))
    parent = next((p for p in parents if p and p.get('archive') and p.get('bundle_sha256') == parent_hash), None)
    digest = review.get('bundle_sha256')
    if not parent or not digest or not review.get('draft_id') or not review.get('scope'):
        return False
    match = str(UUID(sector.get('winner_match_id') or review['match_id']))
    snapshot = {
        'draft_id': review['draft_id'], 'bundle_sha256': digest, 'match_id': match,
        'name': candidate['strategy']['name'], 'scope': review['scope'],
        'verdict': {k: review[k] for k in ('status','reason','ok')},
        'target': review.get('test_target'), 'at': at or datetime.now(timezone.utc).isoformat(),
        'parent': {k:parent[k] for k in ('archive','bundle_sha256')},
        'candidate': {k:candidate[k] for k in ('strategy','code')},
    }
    training._save(_folder(store)/'latest.json', snapshot)
    return True


def _run(store, archive, digest, scenario, label):
    result = racing_ghost_tasks._baseline({'archive':str(archive), 'bundle_sha256':digest}, scenario, store=store)
    samples = result.pop('samples')
    if len(samples) < 2:
        raise ValueError('The simulator did not capture a playable proposal.')
    return {'label':label, 'samples':samples, 'result':result}


def _parent_label(parent):
    try:
        manifest = json.loads(Path(parent['archive']).with_name('manifest.json').read_text())
        if manifest.get('bundle_sha256') == parent['bundle_sha256'] and type(manifest.get('local_version')) is int:
            return f"v{manifest['local_version']} baseline"
    except (OSError, ValueError, TypeError):
        pass
    return 'Paired baseline'


def _capture(store, snapshot, winner, scenario):
    parent = snapshot['parent']
    source = snapshot['candidate']
    blob = build('racing', source['strategy'], source['code'])
    digest = snapshot['bundle_sha256']
    if hashlib.sha256(blob).hexdigest() != digest:
        raise ValueError('The proposal no longer rebuilds to the tested package.')
    baseline = _run(store, Path(parent['archive']), parent['bundle_sha256'], scenario, _parent_label(parent))
    with tempfile.TemporaryDirectory(prefix='racing-proposal-preview-') as folder:
        package = Path(folder)/'proposal.zip'
        package.write_bytes(blob)
        candidate = _run(store, package, digest, scenario, snapshot['name'])

    record = winner['record']
    result = winner['ghost']['result']
    track = record['track']
    kit = ROOT/'racing/agx_racing_gpusim/docs/kit_20261113'/f'racing-{track}.mapdata.json'
    geometry = json.loads(kit.read_text())
    target = snapshot['target'] or {}
    station = target.get('station_m')
    section = [[point['x_m'],point['y_m']] for point in geometry['centerline']
               if station and station[0] <= point['s_m'] <= station[1]]
    finish = (racing_pace.finish_target(result['elapsed_s'], result['completed_laps'])
              if candidate['result']['elapsed_s'] <= candidate['result']['recorded_weather_through_s'] else None)
    return {
        'track':track, 'track_length_m':geometry['length_m'], 'source_match_id':record['match_id'],
        'weather':f"Recorded AGX weather · {record['weather']} {track.capitalize()}",
        'centreline':winner['centreline'], 'record':record, 'ghost':winner['ghost'],
        'winner_flag_s':result['elapsed_s'], 'finish_target':finish,
        'baseline':baseline, 'candidate':candidate, 'same_sim_trace':baseline['samples'] == candidate['samples'],
        'comparison_lap':target['laps'][0] + 1 if target.get('laps') else None,
        'sector_m':station, 'sector':section, 'sector_label':f'{station[0]}–{station[1]} m' if station else '',
        'proposal':{'id':snapshot['draft_id'], 'name':snapshot['name'], 'at':snapshot['at'],
                    'verdict':snapshot['verdict'], 'target':target},
    }


def prepare(store):
    """Reuse an identical recorded-weather run. Opening a replay never changes a verdict."""
    folder = _folder(store)
    snapshot_path = folder/'latest.json'
    if not snapshot_path.is_file():
        raise FileNotFoundError('No Mac-screened harness proposal has been saved yet.')
    with (folder/'preview.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        snapshot = json.loads(snapshot_path.read_text())
        match = snapshot['match_id']
        winner = racing_winner_ghosts.replay(store, match)
        record = winner['record']
        path = racing_ghost_tasks.weather_path(store, match).resolve()
        weather = json.loads(path.read_text())
        track = snapshot['scope'].split(':')[0]
        if (weather['match_id'], weather['track'], weather['profile'], weather['official_finish_s']) != (
                match, track, record['weather'], record['elapsed_s']) or record['track'] != track:
            raise ValueError('The saved weather and winner do not match the proposal circuit.')
        if weather['columns'] != ['tick', *racing_ghost_tasks.WEATHER_COLUMNS] or not weather['rows']:
            raise ValueError('The proposal race has no verified weather trace.')
        scenario = {'track':track, 'profile':record['weather'], 'weather_file':str(path),
                    'weather_sha256':public_match_data.sha(path)}
        key = [snapshot['draft_id'], snapshot['at'], snapshot['bundle_sha256'], snapshot['parent']['bundle_sha256'],
               scenario['weather_sha256'], racing_coverage.fingerprint()]
        cached = folder/'preview.json'
        if cached.is_file():
            saved = json.loads(cached.read_text())
            if saved['key'] == key:
                return saved['replay']
        replay = _capture(store, snapshot, winner, scenario)
        training._save(cached, {'key':key, 'replay':replay})
        return replay
