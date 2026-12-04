"""Keep an official winning replay and its exact benchmark per racing circuit."""

from functools import lru_cache
import hashlib
import io
import json
from copy import deepcopy
from pathlib import Path
import zipfile

from coach import racing_driver, series


def _public(focus):
    public = focus.get('public_analysis') or {}
    if (public.get('status') == 'verified' and public.get('match_id') == focus.get('match_id')
            and public.get('our_seat', public.get('seat')) == focus.get('seat')):
        return public
    return {}


def _track(focus):
    return (_public(focus).get('track') or {}).get('id')


def context(focus):
    """Use the race phase and the platform's wetness bands."""
    public = _public(focus)
    track = (public.get('track') or {}).get('id')
    if track not in ('parkland', 'highland', 'crossover'):
        return None
    result = public.get('our_result') or {}
    weather = (public.get('weather_by_phase') or {}).get('race') or {}
    peak = weather.get('peak_wetness')
    if result.get('wet_race') is True or (type(peak) in (int, float) and peak >= .5):
        regime = 'wet'
    elif type(peak) in (int, float):
        regime = 'damp' if peak > .05 else 'dry'
    else:
        return None
    return f'{track}:{regime}'


def survival(scope):
    return bool(scope and (scope.startswith('crossover:') or scope == 'highland:wet'))


def _quality(focus):
    from coach import racing_rules
    result = _public(focus).get('our_result') or {}
    laps, target = result.get('completed_laps'), result.get('winner_completed_laps')
    if (focus.get('status') != 'succeeded'
            or result.get('classification_rules_version') != racing_rules.VERSION
            or type(laps) is not int or type(target) is not int or target <= 0
            or result.get('race_status') not in ('finished', 'retired', 'running')):
        return None
    finished = result['race_status'] == 'finished' and result.get('classified') is True
    full = finished and laps >= target
    clean = full and not result.get('incidents') and not result.get('retirements')
    return [int(clean), int(full), int(finished), laps]


def _saved_focus(focus):
    saved = {key: focus[key] for key in ('match_id', 'seat', 'created_at', 'status', 'training',
            'public_analysis', 'recording') if key in focus}
    trace = saved.get('training') or {}
    if trace.get('status') == 'verified' and not trace.get('sha256'):
        saved['training'] = {**trace, 'status': 'archived_summary'}
    return saved


def _damage_retirement(focus):
    public = _public(focus)
    result = public.get('our_result') or {}
    return any(row.get('phase', 'race') == 'race' and row.get('reason') == 'damage'
               for row in result.get('retirements') or []) or any(
        row.get('phase', 'race') == 'race' and row.get('reported_reason') == 'damage'
        for row in public.get('retirement_windows') or [])


def observe_baseline(state, focus):
    """Keep the first equivalent baseline and promote only on official reliability gains."""
    scope, quality = context(focus), _quality(focus)
    if not scope or quality is None:
        return False
    benchmarks = state.get('racing_baselines') or {}
    prior = benchmarks.get(scope)
    # Read the recorded outcome on both sides so archived four-field quality
    # scores continue to work without re-ranking or relabelling official races.
    if prior and (not _damage_retirement(focus), quality) <= (
            not _damage_retirement(prior['focus']), prior['quality']):
        trace = focus.get('training') or {}
        saved = prior['focus'].get('training') or {}
        if (prior['focus']['match_id'] == focus['match_id'] and trace.get('status') == 'verified'
                and trace.get('sha256') and not saved.get('sha256')
                and trace.get('source_hash') == prior['baseline'].get('bundle_sha256')):
            prior['focus'] = _saved_focus(focus)
            return True
        return False
    setup = _setup(state, focus)
    if not setup:
        return False
    state.setdefault('racing_baselines', {})[scope] = {
        'baseline': setup, 'focus': _saved_focus(focus), 'quality': quality}
    return True


def observe_priority(state, focus):
    scope, quality = context(focus), _quality(focus)
    if not survival(scope) or quality is None:
        return False
    history = state.setdefault('racing_completion', {})
    previous = history.get(scope)
    if previous and previous['created_at'] >= focus['created_at']:
        return False
    history[scope] = {'match_id': focus['match_id'], 'created_at': focus['created_at'],
                      'clean_full_distance': bool(quality[0]), 'laps': quality[-1]}
    return True


def pace_held(state, focus):
    scope = context(focus)
    if survival(scope):
        quality = _quality(focus)
        if not quality or not quality[0]:
            return False
    return any(other != scope and survival(other) and not row['clean_full_distance']
               for other, row in (state.get('racing_completion') or {}).items())


def backfill(state, folder):
    """Recover historical baselines from verified own-seat identities in public summaries."""
    if state.get('racing_baselines_initialized') and state.get('racing_damage_priority_applied'):
        return False
    since = (state.get('counted_series') or {}).get('starts_at')
    historical = []
    for path in Path(folder).glob('*.json'):
        try:
            focus = json.loads(path.read_text())['result']
            stamp = series.timestamp(focus['created_at'])
            if since and stamp < series.timestamp(since):
                continue
        except (OSError, ValueError, KeyError, TypeError):
            continue
        public = _public(focus)
        own = public.get('own_observed') or {}
        if context(focus) and own.get('status') == 'verified':
            focus['training'] = {**own, 'game': 'racing', 'match_id': focus['match_id'], 'seat': focus['seat']}
            historical.append((stamp, focus))
    for _, focus in sorted(historical, key=lambda item: item[0]):
        observe_baseline(state, focus)
        observe_priority(state, focus)
    state['racing_baselines_initialized'] = True
    state['racing_damage_priority_applied'] = True
    return True


def benchmark_for(state, focus):
    scope = context(focus)
    pinned_win = winner_for(state, focus)
    if pinned_win and (not scope or (scope.startswith('parkland:') and context(pinned_win['focus']) == scope)):
        return pinned_win
    return (state.get('racing_baselines') or {}).get(scope)


def protected_matches(state):
    from coach import racing_cycle, racing_mac
    damage = {row['match_id'] for row in racing_cycle.crossover_damage_cases(state, racing_mac.focus_for(state))}
    return (damage | {row['focus']['match_id'] for key in ('racing_winners', 'racing_baselines')
            for row in (state.get(key) or {}).values()} |
            {row['match_id'] for row in (state.get('racing_completion') or {}).values()
             if row.get('match_id') and not row.get('clean_full_distance')})


def _setup(state, focus):
    from coach import bundle as packager, loop, training
    trace = focus.get('training') or {}
    if not trace.get('version_id') or not trace.get('source_hash'):
        return None
    for archive, manifest in series.played_bundles(state, 'racing', focus):
        try:
            with zipfile.ZipFile(archive) as bundle:
                book = series.archive_book(bundle)
                if any(bundle.getinfo(name).file_size > racing_driver.MAX_SOURCE
                       for name in ('agent.py', 'formula_driver.py')):
                    continue
                wrapper = bundle.read('agent.py').decode()
                driver = bundle.read('formula_driver.py').decode()
                packaged = {name: bundle.read(name).decode() for name in bundle.namelist()
                            if name.endswith('.py') and name not in ('agent.py', 'strategy.py')}
            for code in (wrapper, racing_driver.snapshot(wrapper, driver), manifest.get('racing_source')):
                if code is None or loop.digest(book, code) != manifest['draft_id']:
                    continue
                source_wrapper, source_driver = racing_driver.unpack(code)
                snapshot = racing_driver.is_snapshot(code)
                direct_match = source_wrapper == wrapper and (
                    not snapshot or racing_driver.packaged_sources(source_driver, code=code) == packaged)
                if direct_match or packager.build('racing', book, code) == archive.read_bytes():
                    # Older releases referenced the then-current default driver by wrapper alone.
                    if not snapshot and source_driver != driver:
                        code = racing_driver.snapshot(wrapper, driver)
                    parent = {'strategy': book, 'code': code, 'source_id': loop.digest(book, code),
                              'archive': str(archive), 'bundle_sha256': manifest['bundle_sha256']}
                else:
                    # A historical packager may have compacted these sources differently.
                    stat = archive.stat()
                    parent = _restored_parent(archive, manifest['bundle_sha256'], stat.st_size, stat.st_mtime_ns)
                return {**parent, 'id': manifest['draft_id'], 'ready': True, 'series_version': manifest['local_version']}
        except (OSError, ValueError, KeyError, SyntaxError, TypeError, zipfile.BadZipFile, training.EvidenceUnavailable):
            continue
    return None


_DESIGN_FIELDS = {
    'front_wing': ('aero', 'front_wing'),
    'rear_wing': ('aero', 'rear_wing'),
    'fuel_load_kg': ('power_unit', 'fuel_load_kg'),
    'ballast_kg': ('mass', 'ballast_kg'),
    'gear_ratios': ('gearbox', 'ratios'),
    'brake_bias_front_pct': ('brakes', 'bias_front_pct'),
    'ers_harvest_level': ('power_unit', 'ers_harvest_level'),
    'radiator_opening': ('cooling', 'radiator_opening'),
    'start_compound': ('tyres', 'start_compound'),
    'pressure_front_psi': ('tyres', 'pressure_front_psi'),
    'pressure_rear_psi': ('tyres', 'pressure_rear_psi'),
}


def restore_parent(store, digest):
    from coach import training

    with_hash = store / 'releases/by-sha256' / f'{digest}.zip'
    for path in (with_hash, *sorted((store / 'experiments/racing').rglob('*.zip'))):
        if not path.is_file():
            continue
        with path.open('rb') as handle:
            if hashlib.file_digest(handle, 'sha256').hexdigest() == digest:
                break
    else:
        raise training.EvidenceUnavailable('Waiting for the exact ZIP of the latest verified Racing replay.')
    path = path.resolve()
    stat = path.stat()
    return deepcopy(_restored_parent(path, digest, stat.st_size, stat.st_mtime_ns))


@lru_cache(maxsize=4)
def _restored_parent(path, digest, size, mtime_ns):
    from coach import bundle, loop, racing_assets, racing_validation, training
    blob = racing_validation.archive({'archive': path, 'bundle_sha256': digest})
    racing_validation.package_integrity(blob)
    with zipfile.ZipFile(io.BytesIO(blob)) as played:
        book = series.archive_book(played)
        modules = {name: played.read(name).decode() for name in played.namelist()
                   if name.endswith('.py') and name not in ('agent.py', 'formula_driver.py', 'strategy.py')}
        standard_weights = set(racing_assets.bundled_files())
        extra_weights = {
            name: played.read(name) for name in sorted(played.namelist())
            if name.startswith('weights/') and name.endswith('.npz') and name not in standard_weights
        }
        code = racing_driver.snapshot(played.read('agent.py').decode(), played.read('formula_driver.py').decode(),
                                      modules=modules, extra_weights=extra_weights)
        design = json.loads(played.read('design.json'))
        with zipfile.ZipFile(io.BytesIO(bundle.build('racing', book, code))) as rebuilt:
            reconstructed = json.loads(rebuilt.read('design.json'))['design']
        # Some externally packaged trials changed the sealed car independently of strategy.py.
        for key, (section, field) in _DESIGN_FIELDS.items():
            actual = design['design'][section][field]
            if actual != reconstructed[section][field]:
                book[key] = actual
        with zipfile.ZipFile(io.BytesIO(bundle.build('racing', book, code))) as rebuilt:
            protected = set(played.namelist()) - {'strategy.py', 'design.json'}
            if (set(played.namelist()) != set(rebuilt.namelist())
                    or any(played.read(name) != rebuilt.read(name) for name in protected)
                    or design != json.loads(rebuilt.read('design.json'))):
                raise training.EvidenceUnavailable('The Racing ZIP was found, but its editable parent could not be reconstructed.')
    return {'id': digest, 'source_id': loop.digest(book, code), 'strategy': book, 'code': code,
            'archive': str(path), 'bundle_sha256': digest}


def observe(state, focus):
    """Promote only a verified, classified first-place result from the played ZIP."""
    from coach import racing_rules, training
    public = _public(focus)
    track = (public.get('track') or {}).get('id')
    result = public.get('our_result') or {}
    if (focus.get('status') != 'succeeded' or track not in ('parkland', 'highland', 'crossover')
            or result.get('classification_rules_version') != racing_rules.VERSION
            or result.get('final_position') != 1 or result.get('classified') is not True
            or result.get('race_status') != 'finished'):
        return False
    benchmarks = state.get('racing_winners') or {}
    prior = benchmarks.get(track) or {}
    try:
        stamp = series.timestamp(focus['created_at'])
        if prior and stamp <= series.timestamp(prior['focus']['created_at']):
            return False
        raw, _ = training.paths('racing', focus['match_id'], focus['seat'])
        stat = raw.stat()
        trace = focus.get('training') or {}
        if (trace.get('file_size'), trace.get('file_mtime_ns')) != (stat.st_size, stat.st_mtime_ns):
            return False
    except (OSError, ValueError, KeyError, TypeError):
        return False
    setup = _setup(state, focus)
    if not setup:
        return False
    state['racing_winners'] = {**benchmarks, track: {'baseline': setup, 'focus': _saved_focus(focus)}}
    return True


def winner_for(state, focus):
    """Use the circuit's winner for comparable wet/dry sessions."""
    winner = (state.get('racing_winners') or {}).get(_track(focus))
    if winner:
        latest = _public(focus).get('our_result') or {}
        previous = _public(winner['focus']).get('our_result') or {}
        if (winner['focus']['match_id'] == focus.get('match_id')
                or (type(latest.get('wet_race')) is bool and latest['wet_race'] == previous.get('wet_race'))):
            return winner
    return None


def comparison(state, focus, fallback, *, winner=True):
    """Choose a replay and the corresponding executable comparison baseline."""
    reference = benchmark_for(state, focus) if winner else None
    if reference:
        baseline = reference['baseline']
        if reference['focus']['match_id'] != focus.get('match_id'):
            focus = _saved_focus(reference['focus'])
    else:
        baseline = _setup(state, focus) or fallback
    if baseline.get('archive'):
        focus = {**focus, 'racing_archive': {key: baseline[key]
                for key in ('id', 'source_id', 'archive', 'bundle_sha256')}}
    return focus, baseline


def provenance(focus):
    archive = focus.get('racing_archive') or {}
    if archive:
        return {'match_id': focus['match_id'], 'draft_id': archive['id'], 'bundle_sha256': archive['bundle_sha256']}
    return None


def played_parent(state, focus):
    """Bind the edit parent to the completed race's own-seat AGX version and ZIP."""
    if focus.get('status') != 'succeeded' or type(focus.get('seat')) is not int:
        return focus, {}, None
    replay, baseline = comparison(state, focus, {}, winner=False)
    if not baseline and 'racing_monitor_upload' in state:
        from coach import monitor_accounts, training
        played = series.played_identity('racing', focus)
        if played and not monitor_accounts.baseline_issue(state, 'racing', played):
            try:
                newest = monitor_accounts.baseline(state, 'racing')
                baseline = {**restore_parent(training.STORE.parent, played['bundle_sha256']),
                            'series_version': newest['number'], 'ready': True}
                replay = {**focus, 'racing_archive': {key: baseline[key] for key in
                          ('id', 'source_id', 'archive', 'bundle_sha256')}}
            except (OSError, TypeError, SyntaxError, KeyError, ValueError, zipfile.BadZipFile, training.EvidenceUnavailable):
                pass
    if not baseline:
        return replay, baseline, None
    return replay, baseline, {**provenance(replay), 'version_id':focus['training']['version_id'],
                              'source_id':baseline['source_id'], 'seat': focus['seat'],
                              **{key: focus[key] for key in ('account_id', 'agent_id') if focus.get(key)}}


def release_issue(state, draft, focus):
    """Keep a stale trial from replacing the published release automatically."""
    if draft.get('racing_played_parent'):
        # The Mac release check verifies the exact played parent and coverage.
        return None
    from coach.racing_cycle import preserves_latest
    if preserves_latest(draft, focus) and (draft.get('racing_mac') or {}).get('match_id') != focus.get('match_id'):
        return None
    winners = state.get('racing_winners') or {}
    reference = next((row for row in winners.values()
                      if row['focus']['match_id'] == draft.get('source_match_id')), None)
    reference = reference or winner_for(state, focus)
    if not reference or draft.get('author') == 'codex':
        return None
    baseline = reference['baseline']
    expected = {'match_id': reference['focus']['match_id'], 'draft_id': baseline['id'],
                'bundle_sha256': baseline['bundle_sha256']}
    if draft.get('racing_reference') != expected and draft.get('id') != baseline['id']:
        return (f"Candidate needs validation against the verified winning v{baseline['series_version']} "
                f"replay for match {expected['match_id']}.")
    return None


def matches_archive(focus, book, code):
    from coach import loop
    archive = focus.get('racing_archive') or {}
    return bool(archive and loop.digest(book, code) == archive['source_id'])


@lru_cache(maxsize=2)
def _archive_bytes(path, digest, size, modified_at):
    blob = path.read_bytes()
    if len(blob) != size or hashlib.sha256(blob).hexdigest() != digest:
        raise ValueError('Archived racing baseline no longer matches its verified bundle hash')
    return blob


def bundle_for(focus, book, code):
    """Use the archived assets when replaying the exact played setup."""
    from coach.bundle import build
    archive = focus.get('racing_archive') or {}
    if matches_archive(focus, book, code):
        path = Path(archive['archive'])
        stat = path.stat()
        return _archive_bytes(path, archive['bundle_sha256'], stat.st_size, stat.st_mtime_ns)
    return build('racing', book, code)
