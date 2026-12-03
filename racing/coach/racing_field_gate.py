"""Paired race simulations with locally verified official fields."""
from bisect import bisect_right
from copy import deepcopy
import hashlib
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import json
from pathlib import Path
from unittest.mock import patch
from coach import public_match_data as pub, racing_coverage as cov, racing_distance_runner as rr
from coach import racing_ghost_tasks as ghosts, racing_incident as inc, racing_traffic as tr, racing_sector_screen, training


def field_fingerprint():
    from coach import racing_field_timing
    return hashlib.sha256((cov.fingerprint() + hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
                           + hashlib.sha256(Path(racing_field_timing.__file__).read_bytes()).hexdigest()).encode()).hexdigest()


def observation_sample(obs):
    car = obs['self']
    return {'time_s': obs['phase_tick']/60, 'x_m': car['x'], 'y_m': car['y'],
            'speed_mps': car['speed_mps'], 'station_m': car['s'], 'n_m': car['n'],
            'lap': car['lap']+1,
            'peers': {str(r['seat']): {'gap_m': r['gap_m'], 'dn_m': r['dn']}
                      for r in obs.get('rivals', ())}}


def traffic_witness(observation, start_tick, target=None):
    """Count traffic controls only within the simulated race horizon."""
    return (observation.get('phase') == 'race'
            and observation.get('tick', -1) >= start_tick
            and (target is None or racing_sector_screen.matches(observation, target))
            and any(-25. < peer.get('gap_m', -1000.) < 65. and abs(peer.get('dn', 1000.)) < 8.
                    for peer in observation.get('rivals', ())))



TRAFFIC_CONTROLS = ('steer', 'throttle', 'brake', 'gear', 'aero_mode', 'ers_mode',
                    'pit_request', 'pit_compound')


def traffic_controls_changed(parent, candidate):
    return any(parent.get(key) != candidate.get(key) for key in TRAFFIC_CONTROLS)


def run(match, seat, package, source, checkpoint=None, compare=None, target=None):
    folder=source/'recordings/racing'/match
    src=source/'training/racing'/f'{match}-seat{seat}.jsonl'
    official=json.loads((folder/f'seat{seat}.summary.json').read_text())
    verified=json.loads(src.with_suffix('.summary.json').read_text())
    if verified.get('status') != 'verified' or verified.get('match_id') != match or official.get('status') != 'verified':
        raise ValueError('Field replay verification changed.')
    events=list(pub.rows(folder/'events.download'))
    start=next(e['tick'] for e in events if e['kind']=='lights_out' and e['phase']=='race')
    limit=official['last_tick']-start
    track=rr.Track(official['track']['id'])
    frame=inc.verified_path({'files':official['source_files']},'frames')
    scan=inc.rows
    metadata=next(scan(src))
    grid=next(r['observation'] for r in scan(src) if r.get('observation',{}).get('tick')==(checkpoint or start))
    if grid['phase'] != 'race' or grid['tick'] - grid['phase_tick'] != start:
        raise ValueError('Field checkpoint does not belong to the recorded race.')
    with ZipFile(package) as archive:
        designs = json.loads(archive.read('design.json'))
    effective_design = designs['design']
    if grid['forecast']['rain_probability'] > .4:
        effective_design = designs.get('rain_design') or effective_design
    design_sha = hashlib.sha256(json.dumps(effective_design, sort_keys=True).encode()).hexdigest()
    prior_wet=False
    prior_compounds=set()
    prior_car=None
    if checkpoint is not None:
        for row in scan(src):
            observation=row.get('observation') or {}
            if observation.get('phase')!='race':
                continue
            if observation['tick']>checkpoint:
                break
            prior_wet |= observation['weather']['track_wetness']>=.50
            car=observation['self']
            if (prior_car and not car['pit_state'] and not prior_car['pit_state']
                    and car['status']=='racing' and car['distance']>prior_car['distance']):
                prior_compounds.add(car['compound'])
            prior_car=car
    def padded(p):
        if p!=frame:yield from scan(p);return
        rows=(r for r in scan(p) if r['phase']=='race' and r['tick']>=start)
        first=next(rows)
        if not 0 <= first['tick']-start <= 3:
            raise ValueError('Public field frames do not cover lights-out.')
        if first['tick']>start:yield {**first,'tick':start,'phase_tick':0,'weather':grid['weather']}
        yield first
        yield from rows
    with cov.sim_slot():
        with patch.object(tr,'_checkpoint',return_value=(metadata,grid)),patch.object(inc,'rows',padded):
            road=tr.RaceTraffic(track,src,official,lap=0,station=grid['self']['s'],finish_tick=limit)
        path=ghosts.weather_path(source,match)
        if path.is_file():
            tape=json.loads(path.read_text());ticks=[r[0] for r in tape['rows']]
            if tape['match_id'] != match or tape['frame_sha256'] != official['source_files']['frames']['sha256']:
                raise ValueError('Recorded weather does not match the verified field.')
            road.weather=lambda tick: ({**grid['weather'],**dict(zip(tape['columns'][1:],tape['rows'][bisect_right(ticks,tick-start)-1][1:]))} if tick-start>=ticks[0] else grid['weather'].copy())
        first=road.weather(start)['track_wetness']
        profile='saturated' if first>=.5 else 'dry'
        exposure = {'eligible_calls': 0, 'changed_calls': 0}
        captured = []
        native = rr.cpu._agent
        with TemporaryDirectory(prefix='racing-field-shadow-') as tmp:
            def paired(*args, **kwargs):
                agent, errors = native(*args, **kwargs)
                shadow, shadow_errors = (native(compare, Path(tmp)/'shadow', 'field_shadow', metadata)
                                         if compare is not None else (None, []))
                act = agent.act
                def measured(obs):
                    if (obs.get('phase') == 'race' and obs['tick'] >= grid['tick']
                            and (obs['tick'] - grid['tick']) % 6 == 0
                            and (not captured or captured[-1]['time_s'] < obs['phase_tick']/60)):
                        captured.append(observation_sample(obs))
                    other = shadow.act(deepcopy(obs)) if shadow is not None else None
                    command = act(obs)
                    if shadow is not None and (shadow_errors or rr.action_error(other)):
                        raise ValueError('Paired traffic driver returned an invalid action.')
                    if traffic_witness(obs, grid['tick'], target):
                        exposure['eligible_calls'] += 1
                        if 'first_encounter' not in exposure:
                            car = obs['self']
                            exposure['first_encounter'] = {'phase': obs['phase'], 'tick': obs['tick'],
                                'self': {k: car[k] for k in ('status', 'pit_state', 'lap', 's')},
                                'weather': {'track_wetness': obs['weather']['track_wetness']},
                                'rivals': [{'seat': r['seat'], 'gap_m': r['gap_m'], 'dn': r['dn']} for r in obs['rivals']]}
                        if shadow is not None and traffic_controls_changed(command, other):
                            exposure['changed_calls'] += 1
                            if 'first_change' not in exposure:
                                car = obs['self']
                                keys = TRAFFIC_CONTROLS
                                exposure['first_change'] = {
                                    'observation': {'phase': obs['phase'], 'tick': obs['tick'],
                                        'self': {k: car[k] for k in ('status', 'pit_state', 'lap', 's')},
                                        'weather': {'track_wetness': obs['weather']['track_wetness']},
                                        'rivals': [{'seat': r['seat'], 'gap_m': r['gap_m'], 'dn': r['dn']}
                                                   for r in obs['rivals']]},
                                    'parent': {k: command.get(k) for k in keys},
                                    'candidate': {k: other.get(k) for k in keys}}
                    return command
                agent.act = measured
                return agent, errors
            with patch.object(rr.cpu, '_agent', paired):
                result=rr.simulate(package,track.id,profile,traffic=road,end_tick=limit,capture=False)
    field=official['field_results']
    p3seat,p3=next((int(k),v) for k,v in field.items() if v.get('final_position')==3)
    ours=official['our_result']
    final_frame=next((r for r in padded(frame) if r['tick']==start+limit),None)
    def slim(v):
        return {k:v.get(k) for k in ('final_position','completed_laps','control_line_crossing_s','race_status','classified','finish_time_s','pit_stops')}
    def key(laps,status,elapsed,progress):
        return (-laps,0 if status=='finished' else 1 if status=='running' else 2,elapsed if status=='finished' else -progress)
    rank=None; simulated_laps=result['completed_laps']; final_laps=p3['completed_laps']
    tyres_legal = result['dry_compound_rule_met'] or prior_wet or len((prior_compounds | set(result['compounds'])) & {'soft','medium','hard'})>=2
    if final_frame and result['clean'] and result['end'] in ('finished','time_limit','window_limit') and tyres_legal:
        peers={car['seat']:car for car in final_frame['cars']}
        if len(peers)==10:
            trial=key(simulated_laps,'finished' if result['end']=='finished' else 'running',
                      result['elapsed_s'],result['distance_m']%track.L)
            rank=1+sum(key(v['completed_laps'],v['race_status'],v['control_line_crossing_s'],peers[int(k)]['s'])<trial
                       for k,v in field.items() if int(k)!=seat)
    original=slim(ours)
    calibration = None
    package_sha = pub.sha(package)
    if package_sha == verified['source_hash']:
        official_time = ours.get('control_line_crossing_s')
        comparable_finish = (result['end'] == 'finished' and ours.get('race_status') == 'finished'
                             and simulated_laps == ours.get('completed_laps') and official_time is not None)
        calibration = {'match_id': match, 'official_position': ours.get('final_position'),
                       'predicted_position': rank,
                       'position_error': rank - ours['final_position']
                       if rank is not None and type(ours.get('final_position')) is int else None,
                       'lap_error': simulated_laps - ours['completed_laps']
                       if type(ours.get('completed_laps')) is int else None,
                       'finish_time_error_s': round(result['elapsed_s'] - official_time, 3) if comparable_finish else None}
    p3_progress=next((car['s'] for car in final_frame['cars'] if car['seat']==p3seat),None) if final_frame else None
    return dict(match=match,seat=seat,track=track.id,weather=official['weather_by_phase']['race'],official_deadline_s=limit/60,checkpoint_tick=grid['tick'],
                official=original,p3_seat=p3seat,p3=slim(p3),p3_terminal_station_m=p3_progress,forecast_rank=rank,
                p3_lap_delta=simulated_laps-final_laps,
                p3_timed_finish_gap_s=result['elapsed_s']-p3['control_line_crossing_s']
                if result['end']=='finished' and p3['race_status']=='finished' and simulated_laps==final_laps else None,
                evaluator=field_fingerprint(),bundle_sha256=package_sha,raced_sha256=verified['source_hash'],
                parent_calibration=calibration,
                field_assumptions='Recorded rivals, recorded weather, local ego dynamics and a fixed race deadline.',
                effective_design_sha256=design_sha,
                trace_sha256=verified['sha256'],
                frame_sha256=official['source_files']['frames']['sha256'],
                events_sha256=official['source_files']['events']['sha256'],
                checkpoint_prior_wet=prior_wet,checkpoint_prior_compounds=sorted(prior_compounds),tyres_legal=tyres_legal,
                weather_sha256=pub.sha(path) if path.is_file() else official['source_files']['frames']['sha256'],
                result=result|road.evidence(), exposure=exposure, timing_samples=captured)

def scenario(descriptor, *, store=None):
    """Resolve a match from the harness store and validate its own-seat export."""
    import re
    from coach.config import ROOT

    if not isinstance(descriptor, dict) or set(descriptor) - {'match_id', 'checkpoint_tick', 'timing', 'encounter'}:
        raise ValueError('Traffic scenario must contain a match ID and optional checkpoint tick.')
    match = descriptor.get('match_id')
    if not isinstance(match, str) or not re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', match):
        raise ValueError('Traffic scenario requires a canonical match ID.')
    checkpoint = descriptor.get('checkpoint_tick')
    if checkpoint is not None and (type(checkpoint) is not int or checkpoint < 0):
        raise ValueError('Invalid traffic checkpoint.')
    store = Path(store) if store is not None else ROOT / 'state'
    roots = [store, store/'training/racing-pace-trials/podium-all-maps/post-reactivation',
             store/'training/racing-pace-trials/podium-all-maps/inputs']
    for root in roots:
        for summary in (root/'recordings/racing'/match).glob('seat*.summary.json'):
            meta = json.loads(summary.read_text())
            if meta.get('status') != 'verified' or meta.get('match_id') != match:
                continue
            seat = meta.get('our_seat', meta.get('seat'))
            if type(seat) is not int:
                continue
            trace = root/'training/racing'/f'{match}-seat{seat}.jsonl'
            trace_summary = trace.with_suffix('.summary.json')
            if not trace.is_file() or not trace_summary.is_file():
                continue
            verified = json.loads(trace_summary.read_text())
            if (verified.get('status') != 'verified' or verified.get('match_id') != match
                    or verified.get('seat') != seat
                    or training.summarize(trace, 'racing', match, seat)['sha256'] != verified.get('sha256')):
                continue
            inc.verified_path({'files': meta['source_files']}, 'frames')
            inc.verified_path({'files': meta['source_files']}, 'events')
            return root, seat, match, checkpoint
    raise ValueError(f'No verified field and own-seat trace for {match}.')


def _bound_timing_spec(spec, track_id, parent_sha, raced_sha, before=None, after=None):
    track = rr.Track(track_id)
    post = spec['post_station_m']
    sector_ends = sorted(float(row['end_s']) for row in track.raw['sectors']
                         if float(row['end_s']) < track.L - 0.01)
    next_sector = next((end for end in sector_ends if end > post + 0.001), None)
    if next_sector is None:
        if (spec.get('next_line_kind') != 'lap_line' or spec.get('next_station_m') != 0
                or spec.get('next_lap') != spec.get('lap') + 1):
            raise ValueError('The next marker must be the published start/finish line.')
    elif (spec.get('next_line_kind') != 'control_line' or spec.get('next_lap') != spec.get('lap')
          or abs(spec.get('next_station_m', -1) - next_sector) > 0.001):
        raise ValueError('The next marker must be the first published sector line after the maneuver.')
    bound = dict(spec)
    bound.pop('trusted_finish_crossings', None)
    bound.update(parent_sha256=parent_sha, raced_sha256=raced_sha, track_length_m=track.L,
                 max_sample_interval_s=.25, caps={'clock_s': .5, 'position_m': 3., 'speed_mps': 3.,
                 'lateral_m': 1.5, 'peer_gap_m': 5., 'peer_lateral_m': 1.5},
                 rationale='Fixed conservative replay-fidelity caps; empirical clock residual plus sampling defines timing uncertainty.')
    if spec.get('lap') == 4 and spec.get('next_line_kind') == 'lap_line' and before and after:
        events = {}
        for name, run in (('parent', before), ('candidate', after)):
            result = run['result']
            crossings = result.get('lap_crossings_s') or []
            if len(crossings) >= 4:
                events[name] = {'time_s': crossings[3], 'completed_laps': result['completed_laps'], 'end': result['end']}
        if len(events) == 2:
            bound['trusted_finish_crossings'] = events
    return bound


def _marker_samples(samples, spec):
    """Keep every bracketing pair at the measured markers, including repeats."""
    length = spec['track_length_m']
    markers = {(spec['lap'], s) for s in spec['calibration_stations_m']}
    markers.update({(spec['lap'], spec['pre_station_m']), (spec['lap'], spec['post_station_m']),
                    (spec['next_lap'], spec['next_station_m'])})
    targets = {(lap - 1) * length + station for lap, station in markers}
    keep = set()
    for i, (a, b) in enumerate(zip(samples, samples[1:])):
        start = (a['lap'] - 1) * length + a['station_m']
        end = (b['lap'] - 1) * length + b['station_m']
        if any(start <= marker < end for marker in targets):
            keep.update((i, i + 1))
    if spec.get('trusted_finish_crossings') and samples:
        keep.add(len(samples) - 1)
    return [samples[i] for i in sorted(keep)]


def _official_samples(source, match, seat, checkpoint):
    trace = Path(source)/'training/racing'/f'{match}-seat{seat}.jsonl'
    samples = []
    for row in inc.rows(trace):
        obs = row.get('observation') or {}
        if obs.get('phase') == 'race' and (checkpoint is None or obs.get('tick', -1) >= checkpoint):
            samples.append(observation_sample(obs))
    return samples


def _witness_in_target(witness, target):
    if not target:
        return True
    return (target['station_m'][0] <= witness['station_m'][0] <= witness['station_m'][1] <= target['station_m'][1]
            and set(witness['laps']) and set(witness['laps']).issubset(target['laps'])
            and target['wetness'][0] <= witness['wetness'][0] <= witness['wetness'][1] <= target['wetness'][1])


def _clean_finish(run):
    result = run.get('result') or {}
    gaps = result.get('min_peer_clearance_m') or {}
    return (result.get('clean') is True and result.get('completed_laps') == 4
            and result.get('end') == 'finished' and run.get('tyres_legal') is True
            and not result.get('events') and not result.get('contact')
            and isinstance(result.get('min_road_m'), (int, float)) and result['min_road_m'] >= 0
            and all(isinstance(v, (int, float)) and v >= 0 for v in gaps.values()))


def screen(parent, candidate, assignment, target=None, setup=False):
    """Require two exercised clean paired field results before the solo matrix."""
    if not isinstance(assignment, dict) or set(assignment) - {'primary', 'holdout', 'missing_holdout'} or 'primary' not in assignment:
        raise ValueError('Traffic assignment needs primary and holdout scenarios.')
    if not assignment.get('primary') or not assignment.get('holdout'):
        missing = 'primary' if not assignment.get('primary') else 'independent holdout'
        return {'ok': False, 'status': 'field_not_validated',
                'reason': f'A verified {missing} traffic scenario is missing.', 'cases': []}
    try:
        primary = scenario(assignment['primary'])
        holdout = scenario(assignment['holdout'])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {'ok': False, 'status': 'field_not_validated',
                'reason': f'Traffic scenario verification failed: {exc}', 'cases': []}
    if primary[2] == holdout[2]:
        raise ValueError('Traffic holdout must use a different official match.')
    parent_sha, candidate_sha = pub.sha(parent), pub.sha(candidate)
    setup_changed = False
    if setup:
        with ZipFile(parent) as old, ZipFile(candidate) as new:
            setup_changed = json.loads(old.read('design.json')) != json.loads(new.read('design.json'))
    cases = []
    for index, (source, seat, match, checkpoint) in enumerate((primary, holdout)):
        spec = assignment['primary'].get('timing') if index == 0 else None
        descriptor = assignment['primary' if index == 0 else 'holdout']
        witness = descriptor.get('encounter')
        if not witness:
            raise ValueError('Each traffic replay requires its recorded encounter window.')
        if index == 0 and not _witness_in_target(witness, target):
            raise ValueError('The traffic witness does not match the assigned lap, station and wetness.')
        if index == 0 and spec and (witness.get('laps') != [spec['lap'] - 1]
                or witness['station_m'][0] < spec['pre_station_m'] or witness['station_m'][1] > spec['post_station_m']):
            raise ValueError('The primary changed-control witness must lie inside the calibrated encounter.')
        before = run(match, seat, parent, source, checkpoint=checkpoint, compare=candidate, target=witness)
        after = run(match, seat, candidate, source, checkpoint=checkpoint, target=witness)
        if before['evaluator'] != after['evaluator'] or before['weather_sha256'] != after['weather_sha256']:
            raise ValueError('Traffic comparison inputs changed between paired runs.')
        if (before['bundle_sha256'] != parent_sha or after['bundle_sha256'] != candidate_sha
                or pub.sha(parent) != parent_sha or pub.sha(candidate) != candidate_sha):
            raise ValueError('Traffic package changed during paired runs.')
        a, b = before['result'], after['result']
        changed = before['exposure']['changed_calls'] > 0
        clean = _clean_finish(after)
        timing = {'status': 'inconclusive', 'ok': False, 'reason': 'No calibrated timing specification supplied.'}
        if index == 0 and (spec := assignment['primary'].get('timing')):
            from coach import racing_field_timing
            recorded = _official_samples(source, match, seat, checkpoint)
            try:
                bound_spec = _bound_timing_spec(spec, before['track'], parent_sha, before['raced_sha256'], before, after)
                before['timing_samples'] = _marker_samples(before['timing_samples'], bound_spec)
                after['timing_samples'] = _marker_samples(after['timing_samples'], bound_spec)
                timing = racing_field_timing.evaluate_timing_case(before['timing_samples'], after['timing_samples'], recorded, bound_spec)
            except (KeyError, TypeError, ValueError) as exc:
                bound_spec = None
                timing = {'status': 'inconclusive', 'ok': False, 'reason': str(exc)}
        else:
            bound_spec = None
            before.pop('timing_samples', None)
            after.pop('timing_samples', None)
        cases.append({'match_id': match, 'checkpoint_tick': checkpoint,
                      'parent': before, 'candidate': after, 'controls_changed': changed,
                      'traffic_exercised': before['exposure']['eligible_calls'] > 0 and after['exposure']['eligible_calls'] > 0,
                      'timing': timing, 'timing_spec': bound_spec,
                      'rank_fidelity': 'fixed recorded opponents; projected only'})
    passed = (cases[0]['controls_changed'] and cases[0]['timing'].get('ok')
              and all(c['traffic_exercised'] and _clean_finish(c['candidate']) for c in cases))
    return {'ok': passed, 'status': 'field_passed' if passed else 'field_not_validated',
            'assignment': assignment, 'test_target': target, 'parent_sha256': parent_sha,
            'candidate_sha256': candidate_sha, 'evaluator': field_fingerprint(),
            'setup_changed': setup_changed,
            'reason': ('Primary gain persisted above calibrated error; independent traffic holdout finished clean.' if passed else
                       'Traffic evidence is inconclusive or lacks a persistent gain: ' + cases[0]['timing'].get('reason', 'verify both clean traffic runs.')),
            'cases': cases}


def release_valid(field, assignment, candidate_sha, parent_sha):
    """Recompute the evidence for the current bytes and verified official inputs."""
    from coach import racing_field_timing
    if (not isinstance(assignment, dict) or not assignment.get('primary') or not assignment.get('holdout')
            or not field.get('ok') or field.get('assignment') != assignment
            or field.get('candidate_sha256') != candidate_sha or field.get('parent_sha256') != parent_sha
            or field.get('evaluator') != field_fingerprint() or len(field.get('cases', [])) != 2):
        return False
    if (not assignment['primary'].get('encounter') or not assignment['holdout'].get('encounter')
            or not _witness_in_target(assignment['primary']['encounter'], field.get('test_target'))):
        return False
    resolved = [scenario(assignment[k]) for k in ('primary', 'holdout')]
    if resolved[0][2] == resolved[1][2]:
        return False
    for index, ((root, seat, match, checkpoint), case) in enumerate(zip(resolved, field['cases'])):
        before, after = case['parent'], case['candidate']
        if (case.get('match_id') != match or case.get('checkpoint_tick') != checkpoint
                or not case.get('traffic_exercised') or before.get('exposure', {}).get('eligible_calls', 0) <= 0
                or after.get('exposure', {}).get('eligible_calls', 0) <= 0
                or (index == 0 and before.get('exposure', {}).get('changed_calls', 0) <= 0)
                or not _clean_finish(after)):
            return False
        official = json.loads((root/'recordings/racing'/match/f'seat{seat}.summary.json').read_text())
        trace = json.loads((root/'training/racing'/f'{match}-seat{seat}.summary.json').read_text())
        weather = ghosts.weather_path(root, match)
        weather_sha = pub.sha(weather) if weather.is_file() else official['source_files']['frames']['sha256']
        for run, sha in ((before, parent_sha), (after, candidate_sha)):
            if (run.get('bundle_sha256') != sha or run.get('evaluator') != field['evaluator']
                    or run.get('trace_sha256') != trace['sha256'] or run.get('raced_sha256') != trace['source_hash']
                    or run.get('frame_sha256') != official['source_files']['frames']['sha256']
                    or run.get('events_sha256') != official['source_files']['events']['sha256']
                    or run.get('weather_sha256') != weather_sha):
                return False
        for run in (before, after):
            observed = (run.get('exposure') or {}).get('first_encounter')
            if not isinstance(observed, dict) or not traffic_witness(observed, checkpoint or 0, assignment['primary' if index == 0 else 'holdout']['encounter']):
                return False
        if index == 0:
            witness = (before.get('exposure') or {}).get('first_change') or {}
            observed, parent_action, candidate_action = (witness.get(k) for k in ('observation', 'parent', 'candidate'))
            if (not isinstance(observed, dict) or not isinstance(parent_action, dict) or not isinstance(candidate_action, dict)
                    or not traffic_witness(observed, checkpoint or 0, assignment['primary']['encounter'])
                    or not any(parent_action.get(k) != candidate_action.get(k) for k in
                               ('steer', 'throttle', 'brake', 'gear', 'aero_mode', 'ers_mode'))):
                return False
            spec = assignment['primary'].get('timing')
            if not spec:
                return False
            bound = _bound_timing_spec(spec, before['track'], parent_sha, trace['source_hash'], before, after)
            recorded = _official_samples(root, match, seat, checkpoint)
            if case.get('timing_spec') != bound:
                return False
            timing = racing_field_timing.evaluate_timing_case(before['timing_samples'], after['timing_samples'], recorded, bound)
            if not timing.get('ok') or timing != case.get('timing'):
                return False
    return True
