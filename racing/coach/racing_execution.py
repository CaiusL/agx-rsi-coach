"""Source-bound diagnostics from the exact bundle that ran each race."""

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
from uuid import UUID
import zipfile

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from coach import replay_racing, training
from coach.config import ROOT

SCHEMA = 4
SECTOR_M = 250
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='racing-execution')
_pending = None

# These are successive reported target values. The first traffic_cap value
# also includes preview and path limits, so it cannot isolate traffic.
LIMITERS = (
    ('preview_or_path', 'free', 'traffic_cap'),
    ('following', 'traffic_cap', 'follow_cap'),
    ('stopping', 'follow_cap', 'stopping_cap'),
    ('merge', 'stopping_cap', 'merge_cap'),
    ('entry_or_tracking', 'merge_cap', 'pit_entry_cap'),
)


def _number(value):
    return type(value) in (float, int) and math.isfinite(value)


def _add(counts, car, diagnostic, limits):
    counts['calls'] += 1
    if _number(car.get('speed_mps')) and _number(diagnostic.get('target')):
        counts['target_calls'] += 1
        counts['speed_total'] += car['speed_mps']
        counts['target_total'] += diagnostic['target']
    for limit in limits:
        counts[limit] += 1
    if diagnostic.get('pit_timing_deferred') is True:
        counts['pit_timing_deferred_calls'] += 1


def _summary(counts):
    measured = counts['target_calls']
    speed = round(counts['speed_total']/measured, 3) if measured else None
    target = round(counts['target_total']/measured, 3) if measured else None
    return {'calls': counts['calls'], 'target_calls': measured,
            'speed_mean_mps': speed, 'target_mean_mps': target,
            'actual_speed_mean': speed, 'target_mean': target,
            'following_limited_calls': counts['following'],
            'pit_timing_deferred_calls': counts['pit_timing_deferred_calls'],
            'limiter_calls': {name: counts[name] for name, _, _ in LIMITERS}}


def replay(folder, raw):
    phases, sectors = defaultdict(Counter), defaultdict(Counter)
    sector_weather = {}
    sector_laps = defaultdict(Counter)
    checked = mismatches = 0
    first_race_time = first_wet_time = first_wet_tick = None

    def inspect(o, action, driver, row):
        nonlocal checked, mismatches, first_race_time, first_wet_time, first_wet_tick
        recorded = row.get('action')
        if isinstance(recorded, dict) and not row.get('fault'):
            checked += 1
            mismatches += replay_racing.actions_differ(action, recorded)
        car, phase = o['self'], o['phase']
        weather = o.get('weather') or {}
        if phase == 'race':
            if first_race_time is None and _number(o.get('time')):
                first_race_time = o['time']
            if first_wet_tick is None and weather.get('condition') == 'wet' and type(o.get('tick')) is int:
                first_wet_tick, first_wet_time = o['tick'], o.get('time')
        diagnostic = getattr(driver, 'diagnostic', None) or {}
        limits = [name for name, before, after in LIMITERS
                  if _number(diagnostic.get(before)) and _number(diagnostic.get(after))
                  and diagnostic[before]-diagnostic[after] > .1]
        _add(phases[phase], car, diagnostic, limits)
        station, length = car.get('s'), o.get('track_length_m')
        regime = weather.get('condition')
        if not (_number(station) and _number(length) and length > 0 and regime in ('dry', 'damp', 'wet')):
            return
        near = any(r.get('status') == 'racing' and _number(r.get('gap_m')) and abs(r['gap_m']) < 80
                   for r in o.get('rivals') or [])
        if car.get('pit_state') or (action or {}).get('pit_request'):
            context = 'pit'
        elif car.get('front_sliding') or car.get('rear_sliding') or abs(car.get('heading_error') or 0) > .25:
            context = 'recovery'
        elif near or any(name in limits for name in ('following', 'stopping', 'merge')):
            context = 'traffic'
        else:
            context = 'clean'
        start = int((station % length)//SECTOR_M)*SECTOR_M
        _add(sectors[phase, regime, context, start], car, diagnostic, limits)
        wetness, lap = weather.get('track_wetness'), car.get('lap')
        if phase == 'race' and not car.get('pit_state') and _number(wetness) and type(lap) is int:
            bounds = sector_weather.setdefault((start, lap), [wetness, wetness])
            bounds[:] = min(bounds[0], wetness), max(bounds[1], wetness)
            counts = sector_laps[start, lap]
            _add(counts, car, diagnostic, limits)
            counts['brake_calls'] += (action or {}).get('brake', 0) > .02

    ok, facts = replay_racing.run(folder, raw, inspect=inspect)
    active = sum(p['active_calls'] for p in facts['phases'].values())
    verified = ok and active > 0 and checked == active and mismatches == 0
    return {
        'status': 'verified_replay' if verified else 'reconstruction_mismatch',
        'calls': facts['calls'], 'recorded_active_calls': checked, 'action_mismatches': mismatches,
        'first_wet_race_tick': first_wet_tick,
        'first_wet_race_elapsed_s': round(first_wet_time-first_race_time, 3)
            if _number(first_wet_time) and _number(first_race_time) else None,
        'phases': {phase: _summary(counts) for phase, counts in phases.items()} if verified else {},
        'sectors': [{'phase': phase, 'regime': regime, 'context': context, 'station_m': [start, start+SECTOR_M],
                     **_summary(counts)} for (phase, regime, context, start), counts in sorted(sectors.items())] if verified else [],
        'sector_weather': [{'station_m': [s, s+SECTOR_M], 'lap': lap, 'wetness': bounds,
                            'calls': sector_laps[s, lap]['calls'], 'brake_calls': sector_laps[s, lap]['brake_calls'],
                            'limiter_calls': {name: sector_laps[s, lap][name] for name, _, _ in LIMITERS}}
                           for (s, lap), bounds in sorted(sector_weather.items())] if verified else [],
        'limits': 'Exact packaged actions on recorded poses. Limiter counts can overlap. Clean air uses observed '
                  'nearby cars and active traffic guards. Replay provides no counterfactual lap time or damage result.',
    }


def _played_archive(state, focus, store):
    from coach import series
    bundles = list(series.played_bundles(state, 'racing', focus, store / 'releases'))
    if bundles:
        if len({m['bundle_sha256'] for _, m in bundles}) != 1:
            raise ValueError('No unique immutable archive matches the verified played version.')
        return bundles[0]
    source_hash = (focus.get('training') or {}).get('source_hash')
    if isinstance(source_hash, str) and len(source_hash) == 64:
        candidates = (store / 'releases/by-sha256' / f'{source_hash}.zip',
                      *sorted((store / 'experiments/racing').rglob('*.zip')))
        for path in candidates:
            if not path.is_file():
                continue
            try:
                with path.open('rb') as handle:
                    if hashlib.file_digest(handle, 'sha256').hexdigest() == source_hash:
                        return path.resolve(), {'bundle_sha256': source_hash}
            except OSError:
                continue
    raise ValueError('No unique immutable archive matches the verified played version.')


def _measure(state, focus, store):
    from coach import training
    from coach.fps_context import book_key
    import ast

    trace = focus['training']
    binding = {'schema': SCHEMA, 'match_id': focus['match_id'], 'seat': focus['seat'],
               'trace_sha256': trace['sha256']}
    try:
        archive, meta = _played_archive(state, focus, store)
        blob = archive.read_bytes()
        if hashlib.sha256(blob).hexdigest() != meta['bundle_sha256']:
            raise ValueError('The matched archive changed before replay.')
        raw,_ = training.paths('racing', trace['match_id'], trace['seat'])
        stat = raw.stat()
        if (stat.st_size, stat.st_mtime_ns) != (trace['file_size'], trace['file_mtime_ns']):
            raise ValueError('The verified trace changed before replay.')
        verified = training.summarize(raw,'racing',trace['match_id'],trace['seat'])
        if any(verified.get(key)!=trace.get(key) for key in ('sha256','source_hash','version_id')):
            raise ValueError('The trace digest or played version differs from the verified export.')
        with tempfile.TemporaryDirectory(prefix='racing-execution-') as folder:
            with zipfile.ZipFile(io.BytesIO(blob)) as bundle:
                driver = bundle.read('formula_driver.py')
                if 'formula_pace.py' in bundle.namelist():
                    source = meta.get('racing_source')
                    if source:
                        from coach import racing_driver
                        _, unified = racing_driver.unpack(source)
                        files = racing_driver.packaged_sources(unified, code=source)
                        packaged = {name for name in bundle.namelist()
                                    if name.endswith('.py') and name not in ('agent.py', 'strategy.py')}
                        if set(files) != packaged or any(
                                bundle.read(name) != source.encode() for name, source in files.items()):
                            raise ValueError('The packaged driver modules differ from the editable source.')
                        driver = unified.encode()
                    else:
                        driver = driver + bundle.read('formula_pace.py')
                tree = ast.parse(bundle.read('strategy.py').decode())
                book = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                            and any(isinstance(t, ast.Name) and t.id == 'STRATEGY' for t in node.targets))
                bundle.extractall(folder)
            run = subprocess.run([sys.executable, '-I', str(Path(__file__).resolve()), folder, str(raw.resolve())],
                                 cwd=folder, capture_output=True, text=True, timeout=180, check=True)
            result = json.loads(run.stdout.splitlines()[-1])
        after = raw.stat()
        if (after.st_size, after.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
            raise ValueError('The verified trace changed during replay.')
        return {**binding, **result, 'driver_sha256': hashlib.sha256(driver).hexdigest(), 'book_sha256': book_key(book),
                'bundle_sha256': meta['bundle_sha256'], 'version_id': trace.get('version_id')}
    except (OSError, ValueError, KeyError, IndexError, SyntaxError, StopIteration, zipfile.BadZipFile,
            subprocess.SubprocessError) as exc:
        return {**binding, 'status': 'unavailable', 'reason': str(exc)[:300],
                'retry_at': (datetime.now(timezone.utc)+timedelta(minutes=2)).isoformat()}


def _key(focus):
    trace = focus.get('training') or {}
    if (trace.get('status') == 'verified' and trace.get('match_id') == focus.get('match_id')
            and trace.get('seat') == focus.get('seat') and trace.get('sha256')):
        try:
            return str(UUID(focus['match_id'])), focus['seat'], trace['sha256']
        except (KeyError, TypeError, ValueError):
            pass
    return None


def current(focus, store=None):
    key = _key(focus)
    if key is None:
        return {}
    try:
        row = json.loads((Path(store or ROOT/'state')/'awareness/racing-execution'/f'{key[0]}-auto.json').read_text())
    except (OSError, ValueError):
        return {}
    if (row.get('schema') == SCHEMA and (row.get('match_id'), row.get('seat'), row.get('trace_sha256')) == key):
        return row
    return {}


def ensure(state, focus, store):
    """Measure the selected replay even when it is an earlier race."""
    prior = current(focus, store)
    if (_key(focus) is None or (prior and (prior.get('status') != 'unavailable'
            or prior['retry_at'] > datetime.now(timezone.utc).isoformat()))):
        return
    result = _measure(state, focus, store)
    training._save(store/'awareness/racing-execution'/f"{result['match_id']}-auto.json", result)


def refresh_background(state, store):
    """Queue a replay independently of model calls. Only the publisher saves it."""
    from coach.continuous import write
    global _pending
    store = Path(store)
    focus = (state.get('B' if state.get('phase') == 'play_B' else 'A') or {}).get('last') or {}
    key = _key(focus)
    if _pending is not None and _pending.done():
        future, _pending = _pending, None
        result = future.result()
        finished = (result['match_id'], result['seat'], result['trace_sha256'])
        write(store/'awareness/racing-execution'/f'{UUID(finished[0])}-auto.json', result)
    if key is None or _pending is not None:
        return
    prior = current(focus, store)
    if not prior or (prior.get('status') == 'unavailable'
                     and prior['retry_at'] <= datetime.now(timezone.utc).isoformat()):
        identities = {key: copy.deepcopy(state.get(key)) for key in ('counted_series', 'release_identities')}
        _pending = _executor.submit(_measure, identities, copy.deepcopy(focus), store)


def compact(audit, focus):
    """Send phase totals and sector evidence for the repeatable pace deficits."""
    result = {k: v for k, v in audit.items() if k not in ('sectors','sector_weather')}
    pace = (focus.get('public_analysis') or {}).get('pace_comparison') or {}
    stations = {section['station_m'][0] for ref in pace.get('references', [])
                for section in ref.get('largest_section_deficits', [])}
    rows = [r for r in audit.get('sectors', []) if r['phase'] == 'race' and r['station_m'][0] in stations]
    result['sectors'] = sorted(rows, key=lambda r: -r['calls'])[:24]
    result['sector_weather'] = [r for r in audit.get('sector_weather', []) if r['station_m'][0] in stations][:24]
    return result


if __name__ == '__main__':
    print(json.dumps(replay(Path(sys.argv[1]), Path(sys.argv[2]))))
