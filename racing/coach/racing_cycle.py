"""Durable feedback for the racing coach's simulate, revise and publish cycle."""
from functools import lru_cache
import json
from pathlib import Path

from coach import monitor_accounts, racing_reference, training


@lru_cache(maxsize=20)
def _load(path, mtime_ns):
    return json.loads(path.read_text())


def _cached(path):
    return _load(path, path.stat().st_mtime_ns)


def traffic_assignment(focus, target=None, *, store=None):
    """Find a measured close encounter and an independently verified holdout."""
    from coach import public_match_data, racing_field_gate, racing_distance_runner
    root = Path(store) if store else training.STORE.parent
    primary_id = focus.get('match_id')
    track = ((focus.get('public_analysis') or {}).get('track') or {}).get('id')
    if not primary_id or not track:
        return None
    target = target or {}
    stations = target.get('station_m')
    laps = target.get('laps')
    wetness = target.get('wetness')
    course = racing_distance_runner.Track(track)
    lines = sorted(float(row['end_s']) for row in course.raw['sectors'] if float(row['end_s']) < course.L - .01)

    def encounter(mid, *, primary=False):
        try:
            source, seat, _, _ = racing_field_gate.scenario({'match_id': mid}, **({'store': root} if store else {}))
            summary = json.loads((source/'recordings/racing'/mid/f'seat{seat}.summary.json').read_text())
            if (summary.get('track') or {}).get('id') != track:
                return None
            trace = source/'training/racing'/f'{mid}-seat{seat}.jsonl'
            from collections import deque
            prior = deque()
            pending = None
            for row in public_match_data.rows(trace):
                o = row.get('observation') or {}
                c = o.get('self') or {}
                if o.get('phase') == 'race' and type(o.get('tick')) is int:
                    prior.append((o['tick'], c.get('s'), c.get('lap')))
                    while len(prior) > 1 and prior[1][0] <= o['tick'] - 300:
                        prior.popleft()
                water = (o.get('weather') or {}).get('track_wetness')
                if (o.get('phase') != 'race' or c.get('status') != 'racing' or c.get('pit_state')
                        or type(water) not in (int, float) or type(c.get('s')) not in (int, float)):
                    continue
                if pending:
                    if c.get('lap') != pending['lap']:
                        return None
                    if c['s'] >= pending['post'] + 5.:
                        return pending
                    continue
                if stations and not stations[0] <= c['s'] <= stations[1]:
                    continue
                if primary and laps and c.get('lap') not in laps:
                    continue
                if wetness and not wetness[0] <= water <= wetness[1]:
                    continue
                if any(abs(r.get('dn', 100)) < 3.5 and
                       ((0 < r.get('gap_m', -1000) < 65 and c.get('speed_mps', 0) > r.get('speed_mps', 100) + 2)
                        or (-65 < r.get('gap_m', 1000) < 0 and r.get('speed_mps', 0) > c.get('speed_mps', 100) + 2))
                       for r in o.get('rivals', [])):
                    start = prior[0]
                    if (type(start[1]) not in (int, float) or start[2] != c.get('lap')
                            or c['s'] - start[1] < 20):
                        continue
                    following = next((line for line in lines if line > c['s'] + 20), course.L)
                    post = min(c['s'] + 100., following - 10.)
                    pending = {'tick': o['tick'], 'checkpoint_tick': start[0], 'pre': start[1] + 5,
                               'station': c['s'], 'post': post, 'lap': c['lap'], 'wetness': water}
        except (OSError, ValueError, KeyError, TypeError, StopIteration):
            return None
        return None

    observed = encounter(primary_id, primary=True)
    if not observed:
        return None
    roots = (root/'recordings/racing', root/'training/racing-pace-trials/podium-all-maps/post-reactivation/recordings/racing',
             root/'training/racing-pace-trials/podium-all-maps/inputs/recordings/racing')
    candidates = sorted({p.parent.name for folder in roots for p in folder.glob('*/seat*.summary.json')} - {primary_id})
    def descriptor(mid, event, primary=False):
        post = event['post']
        if post <= event['station'] or event['pre'] >= event['station']:
            return None
        window = {'station_m': [event['pre'], post], 'laps': [event['lap']], 'wetness': [0., 1.]}
        if primary and target:
            lo, hi = target['station_m']
            window['station_m'] = [max(event['pre'], lo), min(post, hi)]
            window['laps'] = [event['lap']] if event['lap'] in target['laps'] else []
            window['wetness'] = target['wetness']
        item = {'match_id': mid, 'checkpoint_tick': event['checkpoint_tick'], 'encounter': window}
        if primary:
            line = next((v for v in lines if v > post + .001), None)
            item['timing'] = {'lap': event['lap'] + 1, 'pre_station_m': event['pre'], 'post_station_m': post,
                              'next_lap': event['lap'] + (1 if line is None else 0) + 1,
                              'next_station_m': line if line is not None else 0,
                              'next_line_kind': 'control_line' if line is not None else 'lap_line',
                              'control_line_description': 'First published sector line after the encounter.',
                              'calibration_stations_m': [event['pre'], post]}
        return item
    primary = descriptor(primary_id, observed, True)
    holdout = None
    for mid in candidates:
        other = encounter(mid)
        if other and abs(other['wetness']-observed['wetness']) <= .15:
            holdout = descriptor(mid, other)
            if holdout:
                break
    return {'primary': primary, 'holdout': holdout,
            **({'missing_holdout': True} if holdout is None else {})}


def attach_traffic_assignment(work, focus):
    """Bind measured traffic scenarios to the proposal before validation."""
    experiment = work.get('racing_experiment') or {}
    plan = work.get('improvement_plan') or {}
    diagnosis = plan.get('diagnosis') or {}
    intent = ' '.join(str(experiment.get(k, '')) for k in ('lever', 'why_this_lever', 'hypothesis'))
    intent += ' ' + ' '.join(str(diagnosis.get(k, '')) for k in ('change', 'objective', 'hypothesis'))
    if not any(word in intent.lower() for word in ('traffic', 'overtak', 'passing', 'slower car', 'queue', 'rival')):
        return experiment
    assignment = traffic_assignment(focus, experiment.get('test_target'))
    experiment['traffic_assignment'] = assignment or {'primary': None, 'holdout': None, 'missing_holdout': True}
    work['racing_experiment'] = experiment
    work['B']['experiment'] = experiment
    return experiment


def unresolved(state, exclude_scope=None):
    return sorted(((scope,case) for scope,case in (state.get('racing_completion') or {}).items()
                   if scope != exclude_scope and not case.get('clean_full_distance') and racing_reference.survival(scope)),
                  key=lambda item: item[1].get('created_at',''), reverse=True)


def crossover_damage_cases(state, latest):
    """Keep damage on the deployed Crossover package ahead of solo distance research."""
    slot = state.get('B' if state.get('phase') == 'play_B' else 'A') or {}
    receipt = state.get('release_attempt') or {}
    published = slot.get('live_hash')
    digest = (receipt.get('bundle_sha256') if receipt.get('outcome') == 'complete'
              and published and receipt.get('draft_id') == published else None)
    digest = digest or (latest.get('training') or {}).get('source_hash')
    if not digest or not (state.get('session') or {}).get('continuous_work'):
        return []
    unresolved_scopes = {scope for scope, _ in unresolved(state) if scope.startswith('crossover:')}
    cases = [row for row in reversed(state.get('racing_official_feedback', []))
             if (row.get('scope') or '').startswith('crossover:') and row.get('damage_retirement')
             and row.get('bundle_sha256') == digest]
    saved = (state.get('racing_sim_baseline') or {}).get('crossover_damage_target') or {}
    seen = {row['match_id'] for row in cases}
    if saved.get('baseline_sha256') == digest:
        cases.extend(row for row in saved.get('cases', []) if row['match_id'] not in seen)
    primary = next((row for row in cases if row.get('scope') in unresolved_scopes), None)
    return ([primary] + [row for row in cases if row != primary])[:3] if primary else []


def record_calibration(review, focus):
    """Only a factual replay, independent of a proposed driver, can park an incident."""
    from coach import racing_incident
    full = review.get('full_incident') or {}
    if review.get('status') != 'baseline_measured' or not full.get('calibration'):
        return
    result = {k:review[k] for k in ('match_id','scope','evaluator','baseline_sha256','trace_sha256')}
    result.update(reproduced=full['observed_reproduced'], incident=racing_incident.incident_spec(focus['public_analysis']))
    result['verdict'] = full.get('verdict')
    result['left_edge_advisory'] = (full.get('observed') or {}).get('left_edge_advisory')
    path = training.STORE/'racing-calibration'/f"{result['match_id']}.json"
    if not path.exists() or _cached(path) != result:
        training._save(path, result)


def uncalibrated(state, focus):
    from coach import racing_incident, racing_mac
    mid = focus.get('match_id')
    path = training.STORE/'racing-calibration'/f'{mid}.json'
    if not path.is_file():
        return False
    report = _cached(path)
    scope = racing_reference.context(focus)
    baseline = (racing_reference.benchmark_for(state,focus) or {}).get('baseline') or {}
    trace = focus.get('training') or {}
    if not trace.get('sha256'):
        _, summary = training.paths('racing',mid,focus['seat'])
        trace = _cached(summary) if summary.is_file() else {}
    return (report.get('reproduced') is False and report['scope']==scope and report['match_id']==mid
            and report['baseline_sha256']==baseline.get('bundle_sha256')
            and (not trace.get('sha256') or report['trace_sha256']==trace['sha256'])
            and report['incident']==racing_incident.incident_spec(focus['public_analysis'])
            and report['evaluator']==racing_mac._fingerprint(scope))


@lru_cache(maxsize=256)
def _linked_incident(path, mtime_ns):
    from coach import racing_incident
    focus = json.loads(path.read_text())['result']
    public = racing_reference._public(focus)
    spec = racing_incident.incident_spec(public)
    if spec and spec['damage_tick'] and spec['reason'] in ('contact','off_track'):
        return racing_reference.context(focus),focus['match_id'],focus['created_at']


def _priority_cases(state, latest):
    from coach import loop, racing_incident, racing_mac
    damage = crossover_damage_cases(state, latest)
    scope = racing_reference.context(latest)
    if not (scope or damage) or not (state.get('session') or {}).get('continuous_work'):
        return
    if not damage and racing_mac.independent_trial_research(state, latest):
        return
    parked = bool(scope and uncalibrated(state,latest))
    if not damage and not racing_reference.pace_held(state,latest) and not parked:
        return
    targets = [(damage[0]['scope'], damage[0])] if damage else unresolved(state, None if parked else scope)
    for target,case in targets:
        path = monitor_accounts.logs(loop.STATE, 'racing')/f"{case['match_id']}.json"
        try:
            focus = _cached(path)['result']
        except (KeyError,OSError,ValueError):
            continue
        spec = racing_incident.incident_spec(racing_reference._public(focus))
        unexplained = damage and spec and spec['reason'] == 'damage'
        if not unexplained and not uncalibrated(state,focus):
            yield target,case
            continue
        # Prefer a documented incident in the same unresolved track/weather.
        # A new verdict can only support a change for the race actually tested.
        alternatives = []
        for archive in path.parent.glob('*.json'):
            try:
                row = _linked_incident(archive,archive.stat().st_mtime_ns)
                if row and row[0]==target and row[1]!=case['match_id'] and row[2]<=focus.get('created_at',''):
                    alternatives.append(row)
            except (KeyError,OSError,ValueError):
                continue
        for _,mid,_ in sorted(alternatives,key=lambda r:r[2],reverse=True):
            other = _cached(path.with_name(mid+'.json'))['result']
            if not uncalibrated(state,other):
                yield target,{'match_id':mid}


def priority_match(state,latest):
    first = next(_priority_cases(state,latest), None)
    return first[1]['match_id'] if first else None


def restore_priority_replay(client,state,latest):
    from coach import loop,racing_match_data
    ids = [priority_match(state,latest)] + [row['match_id'] for row in crossover_damage_cases(state, latest)]
    for mid in dict.fromkeys(ids):
        if not mid:
            continue
        if verified_replay(mid):
            continue
        focus = {**_cached(monitor_accounts.logs(loop.STATE, 'racing')/f'{mid}.json')['result'], '_racing_research_replay':True}
        focus['training'] = training.read(client,'racing',focus,background=True)
        if (focus['training'] or {}).get('status') == 'verified':
            racing_match_data.read(client,focus,background=True)


def verified_replay(mid):
    from coach import loop, racing_incident
    try:
        focus = _cached(monitor_accounts.logs(loop.STATE, 'racing')/f'{mid}.json')['result']
        raw, summary = training.paths('racing', mid, focus['seat'])
        trace = _cached(summary)
        stat = raw.stat()
        if (trace.get('status'), trace.get('match_id'), trace.get('seat'), trace.get('file_size'),
            trace.get('file_mtime_ns')) != ('verified', mid, focus['seat'], stat.st_size, stat.st_mtime_ns):
            return None
        summary_path = loop.STATE/'recordings/racing'/mid/f"seat{focus['seat']}.summary.json"
        public = _cached(summary_path) if summary_path.is_file() else {}
        if not racing_reference._public({**focus, 'public_analysis':public}):
            # Retention keeps bound official facts even when the raw public replay expires.
            public = racing_reference._public(focus)
            observed = public.get('own_observed') or {}
            if (not trace.get('source_hash') or not trace.get('version_id') or
                    (observed.get('status'), observed.get('source_hash'), observed.get('version_id')) !=
                    ('verified', trace['source_hash'], trace['version_id'])):
                return None
        if spec := racing_incident.incident_spec(public):
            if any(not row or Path(row['path']).stat().st_size != row['bytes'] for row in spec['files'].values()):
                return None
        return {**focus, 'training': trace, 'public_analysis': public, '_racing_research_replay':True}
    except (KeyError, OSError, TypeError, ValueError):
        return None


def research_focus(state, latest):
    """Prefer an outstanding incident that the current simulator can test."""
    for scope, case in _priority_cases(state, latest):
        replay = verified_replay(case['match_id'])
        if (replay and racing_reference.context(replay) == scope and racing_reference.benchmark_for(state, replay)
                and not uncalibrated(state,replay)):
            return replay
    return latest


def measurement(review):
    packet = {k:review.get(k) for k in ('match_id', 'scope', 'target_regime', 'draft_id', 'baseline_id', 'baseline_sha256',
                                        'regression_baseline_sha256', 'change_parent_sha256', 'bundle_sha256',
                                        'trace_sha256', 'evaluator', 'change', 'status', 'reason')}
    packet['windows'] = [
        {'kind': w['kind'], 's_m': w.get('station_m'), 'supported': w['supported'],
         'off_track': w['after']['off_track'], 'road_gap_m': w['after']['min_road_clearance_m'],
         'progress_m': w['after']['progress_m'], 'clearance_signal': w['clearance_signal'],
         'progress_signal': w['progress_signal']} for w in review.get('windows', [])]
    if full := review.get('full_incident'):
        packet['incident_reproduced'] = full['observed_reproduced']
        packet['incident_verdict'] = full.get('verdict')
        packet['left_edge_advisory'] = (full.get('observed') or {}).get('left_edge_advisory')
        packet['calibration'] = full.get('calibration', [])
        packet['stress'] = [{'start_tick':r['start_tick'],'weather':r['weather'],'traffic':r['traffic'],
                             'clear':r['clear'],'events':r['candidate']['events'],
                             'min_wall_gap_m':r['candidate']['min_wall_gap_m'],
                             'first_overlap':r['candidate']['first_overlap']} for r in full.get('stress', [])]
        packet['incident'] = {name: {k:r['candidate'].get(k) for k in
            ('first_overlap','min_wall_gap_m','min_road_gap_m','min_car_gap_m','reached_incident_distance','left_edge_advisory')}
            for name,r in full['variants'].items()}
    if review.get('incident_error'):
        packet['incident_error'] = review['incident_error']
    if advisory := review.get('recorded_contact_advisory'):
        packet['recorded_contact_advisory'] = advisory
    if target := review.get('test_target'):
        sector = review.get('sector_screen') or {}
        replay = review.get('target_replay') or {}
        preflight = review.get('sector_preflight') or {}
        packet.update(test_target=target, edit_key=review.get('edit_key'),
                      exercised=bool(sector.get('exercised') or preflight.get('exercised')),
                      sector_preflight={k:preflight[k] for k in ('source','eligible_calls','exercised') if k in preflight},
                      replay_exercised=bool(replay.get('exercised')),
                      sector_passages=[{k:r[k] for k in ('profile','lap','changed_calls','gain_s')}
                                       for r in sector.get('passages', [])],
                      sector_failures=[{'weather':case['candidate']['profile'],
                                        'event':next(iter(case['candidate'].get('events', [])), None)}
                                       for case in sector.get('cases', []) if not case['candidate']['clean']],
                      test_report=sector.get('report'))
    if coverage := review.get('coverage'):
        packet['full_distance'] = {k:coverage[k] for k in ('ok','cases','failures')}
    if winner_flag := (review.get('coverage') or {}).get('winner_flag') or review.get('winner_flag'):
        packet['winner_flag'] = winner_flag
    if crossover := review.get('crossover_damage'):
        packet['crossover_damage'] = crossover
    if field := review.get('traffic_field'):
        packet['traffic_field'] = field
    return packet


def screen_crossover_damage(state, candidate, live, targets, regression, *, change_parent=None):
    """Compare one exact revision with the deployed car on each required replay."""
    from coach import racing_mac
    result = {'baseline_sha256': live['bundle_sha256'], 'match_ids': [f['match_id'] for f in targets],
              'replays': [], 'ok': False}
    reduced = False
    for focus in [*targets, regression]:
        report = racing_mac.assess(state, candidate, live, focus,
                                   **({'change_parent':change_parent} if change_parent else {}))
        full = report.get('full_incident') or {}
        variants = full.get('variants') or {}
        entry = {'match_id': focus['match_id'], 'verdict': full.get('verdict'), 'variants': {}}
        result['replays'].append(entry)
        if not variants:
            result['reason'] = report['reason']
            return result
        is_target = focus is not regression
        result['bundle_sha256'] = report['bundle_sha256']
        reduced = reduced or (is_target and report['ok'])
        for mode, pair in variants.items():
            before, after = pair['baseline'], pair['candidate']
            old_edge = before.get('left_edge_advisory') or {}
            new_edge = after.get('left_edge_advisory') or {}
            old_n, new_n = old_edge.get('peak_projected_n_m'), new_edge.get('peak_projected_n_m')
            change_tick = pair['first_changed_tick']
            old_gap = min(before['min_car_gap_m'].values(), default=None)
            new_gap = min(after['min_car_gap_m'].values(), default=None)
            entry['variants'][mode] = {'first_changed_tick': change_tick, 'peak_projected_left_m': [old_n,new_n],
                                       'min_car_gap_m': [old_gap,new_gap], 'overlap': after['first_overlap'],
                                       'events': after['events'],
                                       'reached_station':after['reached_incident_distance'],
                                       'extension_ticks':after.get('extension_ticks',0)}
            if change_tick is not None and change_tick < full['incident_tick']:
                if (is_target and after['reached_incident_distance'] is not False
                        and old_n is not None and new_n is not None and new_n < old_n):
                    reduced = True
            new_overlap = after['first_overlap'] and not before['first_overlap']
            events_before = {e['kind'] for e in before['events']}
            new_event = any(e['kind'] not in events_before for e in after['events'])
            if before['reached_incident_distance'] and not after['reached_incident_distance']:
                entry['incomplete'] = True
            error_m = full['observed'].get('max_preincident_position_error_m')
            lost_clearance = (error_m is not None and old_gap is not None and new_gap is not None
                              and old_gap > error_m >= new_gap)
            if new_overlap or new_event or lost_clearance:
                entry['regression'] = True
    if any(row.get('regression') for row in result['replays']):
        result['reason'] = 'Crossover replay regressed against the deployed car.'
    elif any(row.get('incomplete') for row in result['replays']):
        result['reason'] = 'The candidate did not reach the measured incident station within the supported replay.'
    elif not reduced:
        result['reason'] = 'No steering or drive change reduced the measured left-edge exposure on a Crossover damage replay.'
    else:
        result.update(ok=True, reason='Reduced Crossover left-edge exposure with recorded traffic preservation.')
    return result


def preserves_latest(draft, latest):
    review = draft.get('racing_mac') or {}
    proof = review.get('other_track_replay') or {}
    trace = latest.get('training') or {}
    bound = (review.get('ok') and proof.get('ok') and trace.get('sha256') and review.get('bundle_sha256')
             and review.get('bundle_sha256') == (draft.get('release_files') or {}).get('bundle_sha256')
             and proof.get('match_id') == latest.get('match_id') and proof.get('trace_sha256') == trace['sha256'])
    if not bound:
        return False
    if checkpoint := proof.get('checkpoint_sha256'):
        return bool((review.get('coverage') or {}).get('ok') and _clean_checkpoint_circuit(checkpoint, latest))
    return True


def _clean_checkpoint_circuit(digest, latest):
    """Bind a repair checkpoint to every tested condition on the protected circuit."""
    from coach import racing_coverage
    scope = racing_reference.context(latest)
    if not scope or not isinstance(digest, str) or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
        return False
    track = scope.split(':', 1)[0]
    try:
        evaluator = racing_coverage.fingerprint()
        report = _cached(training.STORE/'racing-coverage'/evaluator/digest/'report.json')
        if (report['bundle_sha256'], report['evaluator']) != (digest, evaluator):
            return False
        rows = [row for row in report['cases'] if row['track'] == track]
        return len(rows) == len(racing_coverage.PROFILES) and {row['profile'] for row in rows} == set(racing_coverage.PROFILES) and all(
            not racing_coverage.case_failures(row) for row in rows)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def distance_target(state, latest, parent, cases, *, damage_checkpoint=False):
    """Choose a measured failure and move on when repeated trials leave it unchanged."""
    if (not damage_checkpoint and crossover_damage_cases(state, latest)) or not parent or not parent['failing']:
        return None
    failures = {(r['track'], r['profile']) for r in parent['failing']}
    hosted_digest = (latest.get('training') or {}).get('source_hash')
    completions = state.get('racing_completion') or {}
    priority = next((r['scope'].split(':', 1)[0] for r in reversed(state.get('racing_official_feedback', []))
                     if r.get('damage_retirement') and r.get('bundle_sha256') == hosted_digest
                     and (completions.get(r['scope']) or {}).get('match_id') == r['match_id']), None)
    official_track = 'crossover' if damage_checkpoint else priority or racing_reference._track(latest)
    misses = {}
    for attempt in state.get('racing_sim_attempts', []):
        trial = attempt.get('distance_trial') or {}
        if trial.get('parent_id') == parent['draft_id'] and not trial.get('passed') and trial.get('exercised') is not False:
            key = trial['track'], trial['profile']
            misses[key] = misses.get(key, 0) + 1
    ordered = sorted(failures, key=lambda key: (
        misses.get(key, 0) // 2, key[0] != official_track, misses.get(key, 0), key))
    track, profile = ordered[0]
    case = next(r for r in cases if (r['track'], r['profile']) == (track, profile))
    target = {**case, 'parent_id': parent['draft_id'],
              'prior_unsuccessful_attempts': misses.get((track, profile), 0)}
    if (wetness := _distance_incident_wetness(case)) is not None:
        target['estimated_wetness_at_first_event'] = wetness
    return target


def _distance_incident_wetness(case):
    """Estimate wetness from the full-distance runner's synthetic weather schedule."""
    event = case.get('first_event') or {}
    tick, clock = event.get('tick'), case.get('clock_s')
    if type(tick) is not int or tick < 0 or type(clock) not in (int, float) or clock <= 0:
        return None
    fixed = {'dry':0.0, 'damp':0.25, 'wet':0.75, 'saturated':1.0}
    profile = case['profile']
    if profile in fixed:
        return fixed[profile]
    if profile in ('drying', 'wetting'):
        # The transition spans 80% of the race clock at 60 ticks per second.
        fraction = min(1.0, tick/(60*clock*.8))
        return round(1.0-fraction if profile == 'drying' else fraction, 4)


def cross_track_distance(simulation, replay):
    target = simulation.get('distance_target') or {}
    replay_track = racing_reference._track(replay)
    if target.get('track') and replay_track and target['track'] != replay_track:
        return target


def official_failure(state, latest):
    """Keep the current retirement visible when planning uses a historical replay."""
    if not racing_reference._damage_retirement(latest):
        return None
    public = racing_reference._public(latest)
    trace = latest.get('training') or {}
    if (trace.get('status'), trace.get('match_id'), trace.get('seat')) != (
            'verified', latest.get('match_id'), latest.get('seat')):
        return None
    failure = next((w for w in reversed(public.get('retirement_windows', []))
                    if w.get('phase') == 'race' and w.get('reported_reason') == 'damage'), {})
    sample = next((r for r in reversed(failure.get('preceding_public_samples', []))
                   if r.get('status') == 'racing'), {})
    packet = {'match_id': latest['match_id'], 'scope': racing_reference.context(latest),
            'laps': public['our_result'].get('completed_laps'), 'damage_tick': failure.get('tick'),
            'last_racing_sample': {k: sample[k] for k in ('s', 'speed_mps', 'wetness', 'compound') if k in sample},
            'mac_reproduction': 'failed' if uncalibrated(state, latest) else 'see matched incident diagnosis'}
    if packet['mac_reproduction'] == 'failed':
        calibration = _cached(training.STORE/'racing-calibration'/f"{latest['match_id']}.json")
        packet.update(incident_verdict=calibration.get('verdict'),
                      left_edge_advisory=calibration.get('left_edge_advisory'))
    return packet


def record_test(state, review, hypothesis, target=None):
    row = {**measurement(review), 'hypothesis': str(hypothesis or '')[:600]}
    change = review.get('change') or ''
    status = review.get('status') or 'unavailable'
    outcomes = {
        'target_untested': 'control_unchanged', 'corner_no_control_effect': 'control_unchanged',
        'sector_not_improved': 'gain_not_retained', 'ghost_finish_not_improved': 'gain_not_retained',
        'regression': 'safety_or_performance_regression', 'coverage_failed': 'safety_or_performance_regression',
        'traffic_regression': 'safety_or_performance_regression', 'unavailable': 'evidence_unavailable',
        'field_not_validated': 'evidence_unavailable', 'field_passed': 'validated',
        'screen_passed': 'validated', 'sector_passed': 'validated',
    }
    row['review_decision'] = {
        'kind': 'driver' if str(change).startswith('Driver.') else 'setup',
        'outcome': outcomes.get(status, status),
        'reason': str(review.get('reason') or '')[:600],
        'parent_sha256': review.get('change_parent_sha256') or review.get('baseline_sha256'),
        'candidate_sha256': review.get('bundle_sha256'),
        'next_step': ('Investigate a different supported intervention.' if status in outcomes and status not in ('screen_passed', 'sector_passed')
                      else 'Continue validation.' if review.get('ok') else 'Acquire the missing evidence.'),
    }
    coverage = review.get('coverage') or {}
    if target:
        track, profile = target['track'], target['profile']
        fields = ('end', 'completed_laps', 'clean', 'elapsed_s', 'distance_m', 'min_road_m', 'pit_stops')
        row['distance_trial'] = {
            'track': track, 'profile': profile, 'parent_id': target['parent_id'],
            'before': {k: target[k] for k in fields}, 'passed': None,
        }
        if corner := review.get('corner_screen'):
            before = corner.get('before') or {}
            row['distance_trial'].update(
                exercised=bool(before.get('reached') and before.get('changed_calls')
                               and corner['status'] in ('corner_passed', 'corner_not_improved')),
                corner_status=corner['status'], approach_calls=before.get('compared_calls'),
                changed_calls=before.get('changed_calls'), first_control_change=before.get('first_control_change'),
                corner_after=corner.get('after'))
        if coverage:
            report = _cached(Path(coverage['folder']) / 'report.json')
            case = next(r for r in report['cases'] if (r['track'], r['profile']) == (track, profile))
            trial = row['distance_trial']
            after = {k: case[k] for k in fields}
            first_event = next(iter(case['events']), None)
            passed = not any((r['track'], r['weather']) == (track, profile) for r in coverage['failures'])
            unchanged = not passed and after == trial['before'] and first_event == target.get('first_event')
            trial.update(after=after, passed=passed, first_event=first_event,
                         outcome_unchanged=unchanged)
            if review.get('status') == 'coverage_failed':
                count = coverage['cases'] - len(coverage['failures'])
                outcome = ('matched the parent outcome' if unchanged else
                           'passed' if passed else 'still failed')
                review['reason'] = row['reason'] = (f'{count}/{coverage["cases"]} full-race tests passed. '
                                                    f'{track.capitalize()} {profile} {outcome}.')
    history = state.setdefault('racing_sim_attempts', [])
    if row not in history:
        state['racing_sim_attempts'] = (history + [row])[-16:]


def keep_incident_repair(candidate, review, baseline):
    """Keep a reconstructible local revision after replay passes but the matrix fails."""
    import hashlib
    import tempfile
    from coach.bundle import build
    full = review.get('full_incident') or {}
    coverage = review.get('coverage') or {}
    if (review.get('status') != 'coverage_failed' or not (full.get('ok') or review.get('distance_regression_ok'))
            or not coverage.get('failures')):
        return
    blob = build('racing',candidate['strategy'],candidate['code'])
    digest = hashlib.sha256(blob).hexdigest()
    if digest != review.get('bundle_sha256') or digest != coverage.get('bundle_sha256'):
        raise ValueError('Incident repair package differs from the screened bytes')
    folder = training.STORE/'racing-repairs'/review['match_id']/digest
    folder.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder,delete=False) as dest:
        tmp = Path(dest.name)
    try:
        tmp.write_bytes(blob)
        tmp.replace(folder/'candidate.zip')
    finally:
        tmp.unlink(missing_ok=True)
    from coach import racing_driver
    from coach.fps_context import source_delta
    method = str(review.get('change','')).removeprefix('Driver.')
    before = racing_driver.methods(racing_driver.unpack(baseline['code'])[1]).get(method)
    after = racing_driver.methods(racing_driver.unpack(candidate['code'])[1]).get(method)
    delta = None
    if before and after:
        import ast
        if (len(after.body)==1 and isinstance(after.body[0],ast.If) and
                [ast.dump(x) for x in after.body[0].orelse]==[ast.dump(x) for x in before.body]):
            after.body=after.body[0].body
        delta = source_delta(ast.unparse(before),ast.unparse(after))
    training._save(folder/'review.json',{**review,'tested_method_delta':delta})
    training._save(folder/'revision.json',{k:candidate[k] for k in ('strategy','code')})
    return folder


def _timeout_gain(before, after, failing):
    """Keep more clean distance at the deadline while preserving the other cases."""
    if not before or before.keys() != after.keys():
        return 0.0
    gain = 0.0
    for key, old in before.items():
        new = after[key]
        if key not in failing:
            if new['elapsed_s'] > old['elapsed_s'] + 1/60:
                return 0.0
            continue
        if old['clean'] and old['end'] == 'time_limit' and new['clean'] and new['end'] == 'time_limit':
            extra = new['distance_m'] - old['distance_m']
            if extra < 0 or new['completed_laps'] < old['completed_laps']:
                return 0.0
            gain += extra
        elif any(old[field] != new[field] for field in ('end', 'elapsed_s', 'distance_m', 'events', 'min_road_m')):
            return 0.0
    return gain


def development_parent(state, focus, latest, benchmark, diagnostic, *, damage_ids=(), played_only=False):
    """Build on the deployed car or an exact, screened descendant of it."""
    import hashlib
    from coach import loop, racing_coverage
    from coach.bundle import build
    live = benchmark if played_only else racing_reference._setup(state,latest)
    published = (state.get('B' if state.get('phase')=='play_B' else 'A') or {}).get('live_hash')
    if not live or (not played_only and live['id'] != published):
        return benchmark, None
    parent = live
    screen = racing_coverage.screen(Path(live['archive']),Path(live['archive']))
    def distance_cases(digest):
        path = training.STORE/'racing-coverage'/screen['evaluator']/digest/'report.json'
        if not path.is_file():
            return {}
        report = _cached(path)
        if report.get('bundle_sha256') != digest or report.get('evaluator') != screen['evaluator']:
            return {}
        return {(row['track'],row['profile']):row for row in report['cases']}

    parent_cases = distance_cases(live['bundle_sha256'])
    failing = {(r['track'],r['weather']) for r in screen['failures']}
    paths = (training.STORE/'racing-repairs'/focus['match_id']).glob('*/review.json')
    reviews = [(path,_cached(path)) for path in paths]
    while failing and not played_only:
        options = []
        for path,review in reviews:
            if not all(review.get(k)==diagnostic.get(k) for k in
                       ('match_id','baseline_sha256','trace_sha256','evaluator')):
                continue
            previous = review.get('change_parent_sha256', review.get('baseline_sha256'))
            coverage = review.get('coverage') or {}
            replay_passed = (review.get('full_incident') or {}).get('ok') or review.get('distance_regression_ok')
            if (previous != parent['bundle_sha256'] or not replay_passed
                    or coverage.get('cases') != screen['cases'] or coverage.get('evaluator') != screen['evaluator']
                    or coverage.get('bundle_sha256') != review.get('bundle_sha256')):
                continue
            if damage_ids:
                paired = review.get('crossover_damage') or {}
                if (not paired.get('ok') or paired.get('match_ids') != list(damage_ids)
                        or paired.get('baseline_sha256') != live['bundle_sha256']
                        or paired.get('bundle_sha256') != review['bundle_sha256']):
                    continue
            remaining = {(r['track'],r['weather']) for r in coverage['failures']}
            if not remaining <= failing:
                continue
            candidate_cases = distance_cases(review['bundle_sha256'])
            gain = _timeout_gain(parent_cases, candidate_cases, failing) if remaining == failing else 0.0
            # One initial checkpoint may add a measured damage-approach gain
            # while the solo tests stay equal. Further steps need distance gain.
            incident_gain = (damage_ids and parent is live and parent_cases and parent_cases.keys() == candidate_cases.keys()
                             and all(candidate_cases[key]['elapsed_s'] <= row['elapsed_s'] + 1/60
                                     for key, row in parent_cases.items() if key not in failing))
            if remaining == failing and gain < 1 and not incident_gain:
                continue
            times = [row['elapsed_s']/row['clock_s'] for key,row in candidate_cases.items()
                     if key not in remaining and row['clock_s'] > 0]
            pace = sum(times)/len(times) if times and len(times) == screen['cases']-len(remaining) else float('inf')
            options.append((len(remaining),-gain,pace,path,review,remaining,candidate_cases))
        for _,_,_,path,review,remaining,candidate_cases in sorted(options):
            try:
                revision=_cached(path.with_name('revision.json'))
                archive=path.with_name('candidate.zip')
                blob=archive.read_bytes()
                if (hashlib.sha256(blob).hexdigest()!=review['bundle_sha256']
                        or loop.draft_id(revision)!=review['draft_id']
                        or build('racing',revision['strategy'],revision['code'])!=blob):
                    continue
            except (ValueError,KeyError,OSError):
                continue
            parent={**revision,'archive':str(archive),'bundle_sha256':review['bundle_sha256'],'id':review['draft_id']}
            parent_cases = candidate_cases
            failing=remaining
            break
        else:
            break
    return parent, {'draft_id':parent['id'],'bundle_sha256':parent['bundle_sha256'],'published_version':live['series_version'],
                    'published_draft_id':live['id'],'passed':screen['cases']-len(failing),'total':screen['cases'],
                    'failing':[{'track':track,'profile':profile} for track,profile in sorted(failing)]}


def official_result(state, focus):
    from coach import racing_pace, racing_winner_ghosts

    public = racing_reference._public(focus)
    result = public.get('our_result') or {}
    trace = focus.get('training') or {}
    if (not result or focus.get('status') != 'succeeded' or trace.get('status') != 'verified'
            or trace.get('match_id') != focus.get('match_id') or trace.get('seat') != focus.get('seat')):
        return False
    trial = state.get('racing_trial') or {}
    same_build = bool(trace.get('version_id') and trace.get('source_hash') and
                      (trace['version_id'], trace['source_hash']) == (trial.get('version_id'), trial.get('bundle_sha256')))
    exposure = trial.get('exposure') or {}
    row = dict(match_id=focus['match_id'], scope=racing_reference.context(focus), version_id=trace.get('version_id'),
               bundle_sha256=trace.get('source_hash'), position=result.get('final_position'), laps=result.get('completed_laps'),
               race_status=result.get('race_status'), classified=result.get('classified'),
               damage_retirement=racing_reference._damage_retirement(focus), incidents=result.get('incidents'),
               trial_exercised=bool(same_build and exposure.get('match_id')==focus['match_id'] and exposure.get('witness')))
    if flag := racing_pace.winner_flag(focus):
        row['winner_flag'] = flag
    ghost = trial.get('ghost_benchmark') or {}
    if same_build and ghost and racing_winner_ghosts.weather_profile(public) == ghost['profile']:
        row['ghost_pace'] = {'benchmark_match_id':ghost['winner_match_id'], **racing_pace.finish_comparison(
            racing_pace.finish_target(ghost['winner_s'], 4), result.get('completed_laps'),
            result.get('control_line_crossing_s'), result.get('classified') is True and result.get('race_status') == 'finished')}
    history = state.get('racing_official_feedback') or []
    if row in history:
        return False
    state['racing_official_feedback'] = ([old for old in history if old['match_id']!=row['match_id']] + [row])[-16:]
    return True


def prompt(state, focus):
    from coach import racing_pace, racing_winner_ghosts

    baseline = state.get('racing_sim_baseline') or {}
    pace_benchmark = racing_pace.winner_flag(focus)
    if (damage := baseline.get('crossover_damage_target')) and not baseline.get('distance_target'):
        from coach import racing_damage_probe
        history = [r['crossover_damage'] for r in state.get('racing_sim_attempts', [])
                   if r.get('crossover_damage', {}).get('baseline_sha256') == damage['baseline_sha256']]
        evidence_path = training.STORE/'racing-launch-tests'/damage['match_ids'][0]/'summary.json'
        prior = _cached(evidence_path) if evidence_path.is_file() else {}
        return ('Priority Crossover damage on the deployed car. Test one control against the supplied exact live source. '
                'Choose a change exercised before at least one of the three recorded retirements. '
                'Name that match and the observed values that satisfy the changed branch, including relevant lap, phase, wetness and slip. '
                'Check early returns against those values. The separate confirmed contact replay is a regression control and cannot supply a damage cause for the other races. '
                'Reduce the measured damage approach risk while keeping clearance in the other damage replays '
                'and the confirmed rear-contact replay. Unexplained damage and the left-edge warning are distinct. '
                'The warning measures geometry and cannot establish a repair. Highland pace and solo lap-time work are deferred. '
                'Use the verified pre-retirement samples and completed probes to choose an untested intervention for local screening. '
                'The release still requires all 18 clean finishes and the rear-contact regression.\n'
                + json.dumps({'damage_target':damage, 'recent_paired_tests':history[-3:],
                              'completed_probes':racing_damage_probe.completed(damage),
                              'prior_launch_tests': prior.get('left_edge_steering_trials', []),
                              'confirmed_contact_regression':baseline.get('match_id')}, separators=(',', ':')))
    if target := baseline.get('distance_target'):
        trials = [r for r in state.get('racing_sim_attempts', [])
                  if (r.get('distance_trial') or {}).get('parent_id') == target['parent_id']]
        launch_trials = None
        for official in reversed(state.get('racing_official_feedback', [])[-10:]):
            if not official.get('damage_retirement'):
                continue
            path = training.STORE/'racing-launch-tests'/official['match_id']/'summary.json'
            if path.is_file():
                row = _cached(path)
                if (row.get('match_id'), row.get('baseline_sha256')) == (
                        official['match_id'], official['bundle_sha256']):
                    launch_trials = row
                    break
        return ('Use distance_target to choose one change against the executable development parent. '
                'Read prior trials to avoid repeating a control that left the target unchanged. '
                'Wetting and drying describe the direction of change. Use estimated_wetness_at_first_event '
                'and the approach station to choose a guard that can activate in the measured incident. '
                'For a Parkland incident, the first screen requires changed commands on the matched approach '
                'and a clean exit in a closed-loop Mac simulation. It precedes the full-distance sweep. '
                'Use the recorded replay as a regression test. If it is on another circuit, implement the '
                'selected distance objective in one existing Driver method with target set to driver, '
                'function set to the exact Driver method, and the body scoped to the relevant condition. '
                'A global setup or race-margin change cannot implement that objective. '
                'If Mac reproduction of the latest official '
                'damage failed, the cause is unresolved. Treat a left_edge_advisory as trajectory evidence only. '
                'Do not transfer the archived incident cause. '
                'Compare pace at equal lap counts using winner_crossings_s and winner_pace_gaps_s. '
                'Keep the published car as the paired safety control. The full circuit/weather screen and incident replay still apply.\n'
                + json.dumps({
                    'development_parent': baseline['development_parent'],
                    'distance_target': target,
                    'winner_flag': baseline.get('winner_flag') or pace_benchmark,
                    'latest_official_damage': baseline.get('latest_official_damage'),
                    'protected_damage_replays': (damage or {}).get('match_ids'),
                    'official_results': state.get('racing_official_feedback', [])[-10:],
                    'launch_replay_trials': launch_trials,
                    'regression_replay': {k: baseline.get(k) for k in ('match_id','scope','incident_reproduced')},
                    'recent_trials': [{k:r.get(k) for k in ('hypothesis','change','reason','distance_trial')}
                                      for r in trials[-4:]],
                }, separators=(',', ':')))
    prior = [r for r in state.get('racing_sim_attempts', []) if r.get('match_id') == focus.get('match_id')]
    # Local setup tests can also originate outside the current worker. Only use
    # reports bound to the replay, benchmark and evaluator used by this diagnosis.
    local_tests = []
    if baseline.get('match_id') == focus.get('match_id') and baseline.get('evaluator'):
        for path in (training.STORE/'racing-mac').glob('*.json'):
            try:
                report = _cached(path)
                if report.get('setup_change') and all(report.get(k)==baseline.get(k) for k in
                        ('match_id','trace_sha256','baseline_sha256','evaluator')):
                    local_tests.append((path.stat().st_mtime_ns,{k:report.get(k) for k in
                        ('draft_id','setup_change','status','reason')}))
            except (OSError,ValueError):
                continue
    repairs = []
    parent_id = (baseline.get('development_parent') or {}).get('draft_id')
    if focus.get('match_id') and baseline.get('match_id') == focus['match_id']:
        paths = (training.STORE/'racing-repairs'/focus['match_id']).glob('*/review.json')
        for path in sorted(paths,key=lambda p:p.stat().st_mtime_ns):
            report = _cached(path)
            if ((not parent_id or report.get('draft_id') == parent_id)
                    and all(report.get(k)==baseline.get(k) for k in ('trace_sha256','baseline_sha256','evaluator'))):
                repairs.append({'draft_id':report['draft_id'],'change':report['change'],
                                'tested_method_delta':report.get('tested_method_delta'),
                                'coverage_failures':[{k:r.get(k) for k in ('track','weather','end','candidate_laps','reasons')}
                                                     for r in report['coverage']['failures']],
                                'release_status':'local_only'})
    latest_upload = state.get('release_attempt') or {}
    hosted_cases = None
    digest = latest_upload.get('bundle_sha256') or ''
    if latest_upload.get('outcome') == 'complete' and len(digest)==64 and all(c in '0123456789abcdef' for c in digest):
        from coach import racing_coverage
        path = training.STORE/'racing-coverage'/racing_coverage.fingerprint()/digest/'report.json'
        if path.is_file():
            report = _cached(path)
            if report.get('bundle_sha256') == digest:
                hosted_cases = {'bundle_sha256':digest, 'failures':[
                    {'track':r['track'],'weather':r['profile'],'laps':r['completed_laps'],'first_event':next(iter(r['events']),None)}
                    for r in report['cases'] if not r['clean'] or r['completed_laps']<4]}
    try:
        saved_ghost = racing_winner_ghosts.pace_benchmark(training.STORE.parent, focus, pace_benchmark)
    except (OSError, KeyError, ValueError, TypeError):
        saved_ghost = None
    public = racing_reference._public(focus)
    references = (public.get('pace_comparison') or {}).get('references') or []
    same_race_sections = next((row.get('largest_section_deficits', [])[:3] for row in references
                               if row.get('position') == 1), [])
    return ('Mac baseline and prior experiments, followed by official race outcomes. Identify the first observed '
            'failure, explain the previous test, then propose one different change against the same baseline. '
            'If two or more circuits show the same measured mechanism, the diagnosis can set shared_race_rule=true '
            'and explain why a single grip-dependent race control addresses both. The full matrix still applies. '
            'If incident_repairs contains a revision, it already cleared this traffic test. Use its remaining full-distance failures '
            'to choose the next one-change experiment. Keep the incident as a regression test. '
            'Use winner_ghost for the track, weather and distance pace benchmark when available. '
            'Use its recorded_weather_sections or same_race_sections to choose one observed section loss '
            'and a specific line, braking or throttle change. '
            'Replay that section at matching wetness and confirm that controls change before running full races. '
            'winner_pace_gaps_s compares equal lap counts, gap_s measures reaching lap four before the same race flag, '
            'and finish_target is the winner’s final time ±5 seconds at the same lap count. '
            'A local run must finish cleanly to meet this target. Treat solo pace as local evidence. '
            'An official finish measures the build. Attribute the targeted rule only when trial_exercised is true.\n'
            + json.dumps({'baseline': state.get('racing_sim_baseline'), 'last_upload_simulation':hosted_cases,'recent_tests':prior[-4:],
                          'winner_flag':pace_benchmark, 'winner_ghost':saved_ghost, 'same_race_sections':same_race_sections,
                          'incident_repairs':repairs[-3:],
                          'local_setup_tests':[row for _,row in sorted(local_tests,key=lambda item:item[0])[-5:]],
                          'official_results':state.get('racing_official_feedback', [])[-5:]}, separators=(',', ':')))


def protect_other_track(state, proposed, latest, *, checkpoint=None):
    """Replay the exact candidate on the latest official car's recorded inputs."""
    import zipfile
    from coach import racing_driver
    played_focus, played = racing_reference.comparison(state, latest, {}, winner=False)
    trace = latest.get('training') or {}
    proof = dict(match_id=latest['match_id'], trace_sha256=trace.get('sha256'), ok=False)
    if not played.get('archive') or not trace.get('sha256'):
        return {**proof, 'reason':'Waiting for the latest official trace and played car.'}
    try:
        import hashlib
        import io
        from coach.bundle import build
        with zipfile.ZipFile(played['archive']) as original, zipfile.ZipFile(
                io.BytesIO(build('racing', proposed['strategy'], proposed['code']))) as candidate:
            if json.loads(original.read('design.json')) != json.loads(candidate.read('design.json')):
                return {**proof, 'reason':'A different physical design would affect the latest circuit.'}
        control = checkpoint or played
        if checkpoint:
            digest = hashlib.sha256(build('racing', checkpoint['strategy'], checkpoint['code'])).hexdigest()
            if not _clean_checkpoint_circuit(digest, latest):
                return {**proof, 'reason':'The repair checkpoint needs six clean tests on the latest circuit.'}
            proof['checkpoint_sha256'] = digest
        report = racing_driver.assess(proposed['code'], proposed['strategy'], control['code'], control['strategy'], played_focus)
        facts = report['facts']
        active = sum(v.get('active_calls',0) for v in facts.get('phases',{}).values())
        errors = ['baseline_errors','exceptions','invalid_returns','unbound_active_calls','wrong_track_calls','swallowed_errors']
        if not checkpoint:
            errors.append('baseline_action_mismatches')
        ok = (active > 0 and facts.get('recorded_active_actions') == active and facts.get('changed_active_actions') == 0
              and all(facts.get(k) == 0 for k in errors))
        return {**proof, 'ok':ok,'active_calls':active,'changed_actions':facts.get('changed_active_actions'),
                'reason':('Verified checkpoint controls preserved on the latest official inputs.' if checkpoint
                          else 'Latest official controls preserved.') if ok else 'The candidate changed or failed to reproduce the comparison controls.'}
    except (training.EvidenceUnavailable, OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        return {**proof,'reason':str(exc)[:400]}
