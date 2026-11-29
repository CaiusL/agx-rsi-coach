"""Race replay diagnostics with qualifying and race phases kept separate."""
from collections import Counter, deque
import math

from coach import public_match_data, racing_pace, recording, training, racing_rules
from coach.config import ROOT
from coach.public_match_data import InvalidExport, rows

SCHEMA = 10
STORE = ROOT/'state/recordings/racing'


def read(client,focus,background=True):
    return public_match_data.read(client,'racing',focus,STORE,SCHEMA,analyze,background)


def number(value):
    return type(value) in (int,float) and math.isfinite(value)


def analyze(files,focus):
    events=list(rows(files['events']));scene=list(rows(files['static']))
    initial=next((r.get('metadata') for r in scene if r.get('type')=='initial_metadata'),None)
    terminal=next((r.get('metadata') for r in scene if r.get('type')=='terminal_metadata'),None)
    closed=[e for e in events if e.get('kind')=='race_closed']
    if not initial or not terminal: raise InvalidExport(files['static'], 'Incomplete racing scene')
    if len(closed)!=1: raise InvalidExport(files['events'], 'Incomplete racing events')
    if initial.get('game_id')!='racing':raise InvalidExport(files['static'], 'Public scene belongs to another game')
    starts=[e for e in events if e.get('phase')=='race' and e.get('kind')=='lights_out' and number(e.get('time'))]
    if not starts:starts=[e for e in events if e.get('phase')=='race' and e.get('kind')=='phase_start' and number(e.get('time'))]
    race_start=starts[0]['time'] if starts else None
    passages=racing_pace.Passages((initial.get('track') or {}).get('length_m'))
    crossing_bounds={};segments={};pit_timeline={}
    for event in events:
        if event.get('phase')!='race' or event.get('kind') not in ('pit_entry','pit_exit'):continue
        for seat in event.get('seats') or []:
            stamp=event.get('time')
            pit_timeline.setdefault(str(seat),[]).append({'kind':event['kind'],'tick':event.get('tick'),
                'elapsed_from_lights_out_s':round(stamp-race_start,4) if number(stamp) and race_start is not None else None,
                'payload':event.get('payload') or {}})
    own=focus['seat'];states={};weather={};previous=None;first_tick=last_tick=None;frames=0
    track_length = (initial.get('track') or {}).get('length_m')
    traffic_seconds = traffic_observed = 0.0
    retirements=[e for e in events if e.get('kind')=='retired' and own in (e.get('seats') or [])]
    incident_events=[e for e in events if e.get('kind')=='incident' and own in (e.get('seats') or [])]
    history=deque(maxlen=61);retirement_windows=[];pending=iter(sorted(retirements,key=lambda e:e['tick']));next_retire=next(pending,None)
    for frame in rows(files['frames']):
        tick=frame.get('tick');phase=frame.get('phase');stamp=frame.get('time')
        if frame.get('game_id')!='racing' or not number(tick) or not number(stamp) or not isinstance(frame.get('cars'),list):
            raise InvalidExport(files['frames'], 'Invalid racing frame')
        if first_tick is None:first_tick=tick
        if last_tick is not None and tick<last_tick:raise InvalidExport(files['frames'], 'Non-monotonic racing frames')
        last_tick=tick;frames+=1;wet=(frame.get('weather') or {}).get('track_wetness')
        condition=(frame.get('weather') or {}).get('condition') or 'unknown'
        phase_weather=weather.setdefault(phase,{'start':condition,'end':condition,'peak_wetness':None,'observed_conditions':set()})
        phase_weather['end']=condition;phase_weather['observed_conditions'].add(condition)
        if number(wet):
            phase_weather.setdefault('start_wetness', wet)
            phase_weather['end_wetness'] = wet
            phase_weather['peak_wetness'] = max(phase_weather['peak_wetness'] or 0, wet)
        dt=stamp-previous['time'] if previous and previous['phase']==phase else 0
        old={c['seat']:c for c in previous['cars']} if previous else {}
        for car in frame['cars']:
            seat=car['seat'];key=(seat,phase)
            if phase=='race':
                passages.observe(old.get(seat,{}),car,stamp-dt,stamp,wet)
            if phase=='race' and type(car.get('lap')) is int and car['lap']>=0:
                lap=car['lap'];prior=old.get(seat) if previous and previous['phase']=='race' else None
                anchor=crossing_bounds.get(seat)
                if anchor is None:
                    # The first interval is launch-to-crossing, not an official flying lap.
                    launch=(race_start is not None and lap==0 and 0<=stamp-race_start<=.2)
                    crossing_bounds[seat]=(lap,(race_start,race_start) if launch else None)
                elif lap!=anchor[0]:
                    bracket=((previous['time'],stamp) if prior and prior.get('lap')==lap-1
                             and prior.get('status')=='racing' and 0<dt<=.2 and lap==anchor[0]+1 else None)
                    duration=([round(max(0,bracket[0]-anchor[1][1]),4),round(bracket[1]-anchor[1][0],4)]
                              if bracket and anchor[1] else None)
                    segments.setdefault(str(seat),[]).append({'from_completed_laps':anchor[0],
                        'to_completed_laps':lap,'crossing_time_bounds_s':list(bracket) if bracket else None,
                        'segment_duration_bounds_s':duration,
                        'elapsed_from_lights_out_bounds_s':[round(v-race_start,4) for v in bracket]
                            if bracket and race_start is not None else None,
                        'end_compound':car.get('compound'),'end_in_pit':car.get('in_pit')})
                    crossing_bounds[seat]=(lap,bracket)
            state=states.setdefault(key,{'active_seconds':0.,'speed_time':0.,'stationary_seconds':0.,
                'peak_speed_mps':None,'fuel_min_kg':None,'fuel_max_kg':None,'ers_min_mj':None,
                'peak_abs_g_lat':None,'max_tyre_wear':None,'compounds':set(),'weather_seconds':Counter(),
                'peak_ers_deployed_mj': None, 'peak_ers_harvested_mj': None,
                'tyre_temp_seconds':0.,'min_tyre_temp_time':0.,'max_tyre_temp_time':0.,
                'last_status':None,'last_lap':None})
            state['last_status']=car.get('status');state['last_lap']=car.get('lap')
            if car.get('status')=='racing':
                for source,target,op in [('speed_mps','peak_speed_mps',max),('fuel_kg','fuel_min_kg',min),
                    ('fuel_kg','fuel_max_kg',max),('ers_soc_mj','ers_min_mj',min),
                    ('ers_deployed_mj','peak_ers_deployed_mj',max),('ers_harvested_mj','peak_ers_harvested_mj',max)]:
                    value=car.get(source)
                    if number(value):state[target]=value if state[target] is None else op(state[target],value)
                if number(car.get('g_lat')):state['peak_abs_g_lat']=max(state['peak_abs_g_lat'] or 0,abs(car['g_lat']))
                wear=[v for v in car.get('tyre_wear') or [] if number(v)]
                if wear:state['max_tyre_wear']=max(state['max_tyre_wear'] or 0,max(wear))
                if car.get('compound'):state['compounds'].add(car['compound'])
                if 0<dt<=.2 and (old.get(seat) or {}).get('status')=='racing' and number(car.get('speed_mps')):
                    state['active_seconds']+=dt;state['speed_time']+=dt*car['speed_mps']
                    state['stationary_seconds']+=dt*(car['speed_mps']<.5 and not car.get('in_pit'))
                    state['weather_seconds'][condition]+=dt
                    temperatures=[v for v in car.get('tyre_temp_c') or [] if number(v)]
                    if temperatures:
                        state['tyre_temp_seconds']+=dt
                        state['min_tyre_temp_time']+=dt*min(temperatures)
                        state['max_tyre_temp_time']+=dt*max(temperatures)
            if seat==own:
                if (phase == 'race' and 0 < dt <= .2 and number(track_length) and track_length > 130
                        and car.get('status') == 'racing' and not car.get('in_pit') and number(car.get('s'))):
                    peers = [other for other in frame['cars'] if other['seat'] != own
                             and other.get('status') == 'racing' and not other.get('in_pit')]
                    if all(number(other.get('s')) for other in peers):
                        traffic_observed += dt
                        if any(abs((other['s'] - car['s'] + track_length / 2) % track_length - track_length / 2) <= 65
                               for other in peers):
                            traffic_seconds += dt
                history.append({'tick':tick,'phase':phase,'time_s':stamp,'wetness':wet,
                    **{k:car.get(k) for k in ('status','lap','s','speed_mps','fuel_kg','compound','tyre_temp_c','tyre_wear','g_long','g_lat','steer','throttle','brake','in_pit')}})
        while next_retire is not None and next_retire['tick']<=tick:
            before=[r for r in history if r['phase']==next_retire.get('phase') and r['tick']<=next_retire['tick']]
            samples=[before[i] for i in sorted({0,len(before)//2,len(before)-1})] if before else []
            retirement_windows.append({'phase':next_retire.get('phase'),'tick':next_retire['tick'],
                'reported_reason':(next_retire.get('payload') or {}).get('reason'),
                'reported_lap':(next_retire.get('payload') or {}).get('lap'),'preceding_public_samples':samples})
            next_retire=next(pending,None)
        previous=frame
    if not frames or first_tick!=0 or last_tick<closed[0]['tick']:raise InvalidExport(files['frames'], 'Incomplete racing frame stream')
    cars=initial.get('cars') or [];seats=sorted({c['seat'] for c in cars})
    if own not in seats:raise InvalidExport(files['static'], 'Own seat missing from racing scene')
    results={str(seat):recording._racing(events,seat) for seat in seats}
    finishers=[e for e in events if e.get('kind')=='finished' and e.get('phase')=='race' and (e.get('payload') or {}).get('position') is not None]
    winner=min(finishers,key=lambda e:e['payload']['position'],default=None)
    final_cars={c['seat']:c for c in (previous or {}).get('cars') or []}
    champion=next((c for c in final_cars.values() if c.get('position')==1),None)
    leader_laps=max((c['lap'] for c in final_cars.values() if racing_rules.count(c.get('lap')) is not None and
                     c.get('status')!='disqualified'),default=None)
    winner_laps=champion.get('lap') if champion else (winner.get('payload') or {}).get('lap') if winner else leader_laps
    race_weather=weather.get('race') or {}
    # A single wet physics tick can fall between recorded frames. The published
    # weather-change event still activates the waiver and the driver's latch.
    race_conditions={((e.get('payload') or {}).get('condition')) for e in events
                     if e.get('kind')=='weather_change' and e.get('phase')=='race'}
    wet_race=('wet' in race_weather.get('observed_conditions',set())|race_conditions) if race_weather or race_conditions else None
    for seat,car in final_cars.items():
        if str(seat) not in results:continue
        compounds=(states.get((seat,'race')) or {}).get('compounds') or set()
        result=results[str(seat)]
        result.update(racing_rules.classify(car,winner_laps,wet_race,compounds,(closed[0].get('payload') or {}).get('reason')))
        result['wet_race']=wet_race
        result['finish_event_position']=result.get('finish_position')
        result['finish_position']=car.get('position') if result['classified'] is True else None
        # Different lap totals make a seconds-to-winner comparison misleading.
        if result.get('completed_laps')!=winner_laps:result['gap_to_winner_s']=None
    summaries={}
    for (seat,phase),state in states.items():
        active=state.pop('active_seconds');speed_time=state.pop('speed_time')
        thermal_seconds=state.pop('tyre_temp_seconds')
        minimum_time=state.pop('min_tyre_temp_time');maximum_time=state.pop('max_tyre_temp_time')
        summaries.setdefault(str(seat),{})[phase]={
            **{k:round(v,4) if number(v) else v for k,v in state.items() if k not in ('compounds','weather_seconds')},
            'active_seconds':round(active,3),'mean_active_speed_mps':round(speed_time/active,3) if active else None,
            'min_tyre_temp_c_mean':round(minimum_time/thermal_seconds,3) if thermal_seconds else None,
            'max_tyre_temp_c_mean':round(maximum_time/thermal_seconds,3) if thermal_seconds else None,
            'compounds':sorted(state['compounds']),'weather_seconds':{k:round(v,3) for k,v in state['weather_seconds'].items()}}
    designs=recording.static_cars(None,None,initial)
    winner_seat=champion.get('seat') if champion else (winner.get('seats') or [None])[0] if winner else None
    result={'track':{k:(initial.get('track') or {}).get(k) for k in ('id','length_m')},
        'rules_version':initial.get('rules_version'),'frame_rows':frames,'first_tick':first_tick,'last_tick':last_tick,
        'our_seat':own,'winner_seat':winner_seat,
        'winner_name':next((car.get('display_name') for car in cars if car['seat']==winner_seat), None),
        'our_result':results.get(str(own)),'field_results':results,'telemetry_by_seat_and_phase':summaries,
        'race_control_line_segments_by_seat':segments,'pit_timeline_by_seat':pit_timeline,
        'pace_comparison':passages.compare(own,results,segments,pit_timeline,designs),
        'weather_by_phase':{p:{**v,'observed_conditions':sorted(v['observed_conditions'])} for p,v in weather.items()},
        'public_designs':designs,'retirement_windows':retirement_windows,
        'traffic_exposure': {'station_proximity_s': round(traffic_seconds, 3),
                             'observed_s': round(traffic_observed, 3), 'distance_m': 65} if traffic_observed else None,
        'our_incidents':[{'tick':e['tick'],'phase':e.get('phase'),'payload':e.get('payload')} for e in incident_events],
        'limitations':'Published replay telemetry is post-match evidence, not live inputs or opponent controller code. '
            'Qualifying and race conditions are separate. Mean speed and field setups are confounded by traffic, '
            'pit stops, controller behavior and weather; they do not prove causal effects of fuel or wings. '
            'Tyre temperature means use the per-frame minimum/maximum wheel temperature, weighted by valid active time; missing temperatures remain unknown. '
            'Control-line segments bracket changes in completed lap count between adjacent public frames, not official lap times. '
            'The legacy race_laps_seen list contains fastest_lap events only, not the complete lap history. '
            'The first segment includes grid launch; frame gaps over0.2s or skipped laps leave crossing/duration unknown. '
            'Pit timelines use published event times relative to lights_out, without inventing a lap or private strategy. '
            'A reported damage retirement is a measured failure mode, not proof of its mechanical cause. '
            'Traffic exposure measures longitudinal station proximity in public frames, without assigning incident or pace causality.'}
    grid = next(((event.get('payload') or {}).get('order') for event in reversed(events)
                 if event.get('kind') == 'grid'), None)
    starters = grid if isinstance(grid, list) and all(type(seat) is int for seat in grid) else []
    own_result = result['our_result'] or {}
    qualifying = own_result.get('qualifying_s')
    field_qualifying = [row['qualifying_s'] for seat, row in results.items()
                       if seat != str(own) and number(row.get('qualifying_s'))]
    own_result.update(starting_position=starters.index(own) + 1 if own in starters else None,
                      qualifying_position=(1 + sum(value < qualifying for value in field_qualifying)
                                           if number(qualifying) and qualifying not in field_qualifying else None))
    raw,_=training.paths('racing',focus['match_id'],own)
    if raw.exists():
        verified=training.summarize(raw,'racing',focus['match_id'],own)
        result['own_observed']={k:verified[k] for k in ('status','version_id','source_hash','calls','counts','phases')}
        controls={};contracts={};previous_row=None;tail=deque(maxlen=3)
        for row in rows(raw):
            obs=row.get('observation')
            if not isinstance(obs,dict):continue
            phase=obs.get('phase');me=obs.get('self') or {};action=row.get('applied_action') or row.get('action') or {}
            if phase not in contracts:
                preview=obs.get('preview');preview=preview if isinstance(preview,dict) else {}
                columns=preview.get('columns');samples=preview.get('rows')
                columns=columns if isinstance(columns,list) and all(isinstance(v,str) for v in columns) else None
                distance_index=columns.index('distance_m') if columns and 'distance_m' in columns else None
                distances=[v[distance_index] for v in samples if isinstance(v,list) and len(v)>distance_index
                           and number(v[distance_index])] if isinstance(samples,list) and distance_index is not None else []
                contracts[phase]={'sample_tick':obs.get('tick'),'preview_columns':columns,
                    'preview_sample_count':len(samples) if isinstance(samples,list) else None,
                    'ahead_distance_range_m':[min(distances),max(distances)] if distances else None,
                    'note':'One recorded schema sample. Preview rows are sparse distances ahead of this pose; '
                           'they are not one row per full-circuit planning node, and the first row is not current grade.'}
            stats=controls.setdefault(phase,{'calls':0,'full_brake_no_throttle_calls':0,'stationary_calls':0,
                                            'max_abs_lateral_offset_m':None,'max_abs_heading_error_rad':None,
                                            'max_steer_command_step':0.,'sliding_calls':0})
            stats['calls'] += 1
            stats['full_brake_no_throttle_calls'] += action.get('brake') == 1 and action.get('throttle') == 0
            stats['stationary_calls'] += number(me.get('speed_mps')) and me['speed_mps'] < 1
            for source,target in [('n','max_abs_lateral_offset_m'),('heading_error','max_abs_heading_error_rad')]:
                value=me.get(source)
                if number(value):stats[target]=max(stats[target] or 0,abs(value))
            stats['sliding_calls']+=bool(me.get('front_sliding') or me.get('rear_sliding'))
            if previous_row and previous_row['phase']==phase and number(action.get('steer')) and number(previous_row['steer']):
                stats['max_steer_command_step']=max(stats['max_steer_command_step'],abs(action['steer']-previous_row['steer']))
            previous_row={'phase':phase,'steer':action.get('steer')}
            tail.append({'tick':obs.get('tick'),'phase':phase,'weather':obs.get('weather'),
                'self':{k:me.get(k) for k in ('lap','s','n','heading_error','speed_mps','fuel_kg','front_sliding','rear_sliding')},
                'own_action':{k:action.get(k) for k in ('steer','throttle','brake')}})
        result['own_observed'].update(phase_controls=controls,observation_contract_by_phase=contracts,
                                      last_recorded_decisions=list(tail))
    return result
