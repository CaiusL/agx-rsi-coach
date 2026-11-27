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


def traffic_witness(observation, start_tick, target=None):
    """Count traffic controls only within the simulated race horizon."""
    return (observation.get('phase') == 'race'
            and observation.get('tick', -1) >= start_tick
            and (target is None or racing_sector_screen.matches(observation, target))
            and any(-25. < peer['gap_m'] < 100. for peer in observation.get('rivals', ())))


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
        native = rr.cpu._agent
        with TemporaryDirectory(prefix='racing-field-shadow-') as tmp:
            def paired(*args, **kwargs):
                agent, errors = native(*args, **kwargs)
                if compare is None:
                    return agent, errors
                shadow, shadow_errors = native(compare, Path(tmp)/'shadow', 'field_shadow', metadata)
                act = agent.act
                def measured(obs):
                    other = shadow.act(deepcopy(obs))
                    command = act(obs)
                    if shadow_errors or rr.action_error(other):
                        raise ValueError('Paired traffic driver returned an invalid action.')
                    if traffic_witness(obs, grid['tick'], target):
                        exposure['eligible_calls'] += 1
                        if any(command.get(key) != other.get(key) for key in
                               ('steer', 'throttle', 'brake', 'gear', 'aero_mode', 'ers_mode')):
                            exposure['changed_calls'] += 1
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
    p3_progress=next((car['s'] for car in final_frame['cars'] if car['seat']==p3seat),None) if final_frame else None
    return dict(match=match,seat=seat,track=track.id,weather=official['weather_by_phase']['race'],official_deadline_s=limit/60,checkpoint_tick=grid['tick'],
                official=original,p3_seat=p3seat,p3=slim(p3),p3_terminal_station_m=p3_progress,forecast_rank=rank,
                p3_lap_delta=simulated_laps-final_laps,
                p3_timed_finish_gap_s=result['elapsed_s']-p3['control_line_crossing_s']
                if result['end']=='finished' and p3['race_status']=='finished' and simulated_laps==final_laps else None,
                evaluator=cov.fingerprint(),bundle_sha256=pub.sha(package),raced_sha256=verified['source_hash'],
                effective_design_sha256=design_sha,
                trace_sha256=verified['sha256'],
                frame_sha256=official['source_files']['frames']['sha256'],
                events_sha256=official['source_files']['events']['sha256'],
                checkpoint_prior_wet=prior_wet,checkpoint_prior_compounds=sorted(prior_compounds),tyres_legal=tyres_legal,
                weather_sha256=pub.sha(path) if path.is_file() else official['source_files']['frames']['sha256'],
                result=result|road.evidence(), exposure=exposure)

def scenario(descriptor, *, store=None):
    """Resolve a match from the harness store and validate its own-seat export."""
    import re
    from coach.config import ROOT

    if not isinstance(descriptor, dict) or set(descriptor) - {'match_id', 'checkpoint_tick'}:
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
        witness = target if index == 0 else None
        before = run(match, seat, parent, source, checkpoint=checkpoint, compare=candidate, target=witness)
        after = run(match, seat, candidate, source, checkpoint=checkpoint)
        if before['evaluator'] != after['evaluator'] or before['weather_sha256'] != after['weather_sha256']:
            raise ValueError('Traffic comparison inputs changed between paired runs.')
        if (before['bundle_sha256'] != parent_sha or after['bundle_sha256'] != candidate_sha
                or pub.sha(parent) != parent_sha or pub.sha(candidate) != candidate_sha):
            raise ValueError('Traffic package changed during paired runs.')
        a, b = before['result'], after['result']
        changed = before['exposure']['changed_calls'] > 0
        clean = b['clean'] and b['completed_laps'] == 4 and b['end'] == 'finished' and after['tyres_legal']
        baseline_safe = a['clean'] and not a.get('events')
        before_finished = a['clean'] and a['completed_laps'] == 4 and a['end'] == 'finished' and before['tyres_legal']
        improved = baseline_safe and clean and (not before_finished or b['elapsed_s'] < a['elapsed_s'] - .05)
        preserved = baseline_safe and clean and (not before_finished or b['elapsed_s'] <= a['elapsed_s'])
        cases.append({'match_id': match, 'checkpoint_tick': checkpoint,
                      'parent': before, 'candidate': after, 'controls_changed': changed,
                      'effective_setup_changed': setup_changed and
                          before.get('effective_design_sha256') != after.get('effective_design_sha256'),
                      'traffic_exercised': before['exposure']['eligible_calls'] > 0,
                      'improved': improved, 'preserved': preserved,
                      'rank_fidelity': 'fixed recorded opponents; projected only',
                      'timing_uncertainty': 'No verified local replay-error bound supplied; timing resolution is 0.05 s.'})
    passed = (cases[0]['improved'] and cases[1]['preserved']
              and all((c['controls_changed'] or c['effective_setup_changed']) and c['traffic_exercised'] for c in cases))
    return {'ok': passed, 'status': 'field_passed' if passed else 'field_not_validated',
            'assignment': assignment, 'parent_sha256': parent_sha,
            'candidate_sha256': candidate_sha, 'evaluator': cov.fingerprint(),
            'setup_changed': setup_changed,
            'reason': ('Primary field improved and the independent holdout stayed clean without a regression.' if passed else
                       'Both field scenarios need exercised controls, traffic, and a clean four-lap improvement.'),
            'cases': cases}


def release_valid(field, assignment, candidate_sha, parent_sha):
    """Recheck the reviewed package and recorded field before publication."""
    if (not field.get('ok') or field.get('assignment') != assignment
            or field.get('candidate_sha256') != candidate_sha
            or field.get('parent_sha256') != parent_sha
            or field.get('evaluator') != cov.fingerprint()
            or len(field.get('cases', [])) != 2):
        return False
    for index, (descriptor, case) in enumerate(zip((assignment['primary'], assignment['holdout']), field['cases'])):
        root, seat, match, checkpoint = scenario(descriptor)
        before = case['parent']
        if (case.get('match_id') != match or case.get('checkpoint_tick') != checkpoint
                or not (case.get('controls_changed') or case.get('effective_setup_changed'))
                or not case.get('traffic_exercised')
                or not case.get('improved' if index == 0 else 'preserved')
                or before.get('bundle_sha256') != parent_sha
                or case['candidate'].get('bundle_sha256') != candidate_sha
                or before.get('evaluator') != field['evaluator']
                or case['candidate'].get('evaluator') != field['evaluator']):
            return False
        official = json.loads((root/'recordings/racing'/match/f'seat{seat}.summary.json').read_text())
        trace = json.loads((root/'training/racing'/f'{match}-seat{seat}.summary.json').read_text())
        if (before.get('trace_sha256') != trace['sha256']
                or before.get('frame_sha256') != official['source_files']['frames']['sha256']
                or before.get('events_sha256') != official['source_files']['events']['sha256']):
            return False
        weather = ghosts.weather_path(root, match)
        digest = pub.sha(weather) if weather.is_file() else official['source_files']['frames']['sha256']
        if before.get('weather_sha256') != digest:
            return False
    return True
