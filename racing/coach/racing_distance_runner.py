"""Drive one packaged agent from a public circuit grid under a synthetic weather profile.

Uses the Mac CPU physics and retirement rules. The default matrix is solo.
An optional traffic scenario supplies rivals, weather and a race checkpoint.
The pit transit and race clock are approximations.
"""
from copy import deepcopy
import json
import math
from bisect import bisect_right
import resource
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT/'racing/agx_racing_gpusim/sim/ref')]
from coach import racing_mac_runner as cpu, racing_resources, racing_sector_screen, racing_simulator
from coach.racing_rules import DRY_COMPOUNDS
from coach.replay_racing import action_error, actions_differ
from model import LAUNCH_PHASE_TICKS
from race_rules import RaceRules
from track import Track

PROFILES = {'dry':(0.,0.), 'damp':(.25,0.), 'wet':(.75,0.), 'saturated':(1.,0.),
            'wetting':(0.,1.), 'drying':(1.,-1.)}


def simulate(bundle, track_id, profile, sector=None, *, compare=None, target=None,
             recorded_weather=None, recorded_traffic=None, capture=False, stop_after_lap=None,
             replay=None, traffic=None, end_tick=None, phase=None, probe=None):
    physics, tune = racing_simulator.load()
    reg = physics.REG
    fixture = json.loads((ROOT/'racing/assets/grid'/f'{track_id}.json').read_text())
    meta,orig = fixture['metadata'],fixture['observation']
    is_race = orig['phase'] == 'race'
    track = Track(track_id)
    first_tick = 0
    if traffic is not None:
        if replay is not None or recorded_weather is not None or recorded_traffic is not None:
            raise ValueError('A traffic scenario supplies its own checkpoint and weather.')
        meta, orig = traffic.metadata, traffic.checkpoint
        first_tick = orig['phase_tick']
    if phase == 'qualifying':
        orig = {**orig, 'phase': phase, 'laps_total': 2,
                'self': {**orig['self'], 'status': 'racing'}}
        is_race = False
    phase_offset = orig['phase_tick'] - first_tick if traffic is not None else orig['phase_tick']
    if replay is not None:
        if compare is not None or recorded_weather is None:
            raise ValueError('A control replay needs recorded weather and a single car design.')
        first_tick = replay.ticks[0]
        orig = {**orig, 'self':replay.initial_state(track, orig['self'])}
    c = orig['self']
    checkpoint_tick = first_tick if traffic is not None else 0
    start = orig['tick'] - checkpoint_tick
    start_time = orig['time'] - checkpoint_tick/60
    with zipfile.ZipFile(bundle) as archive:
        designs = json.loads(archive.read('design.json'))
    design = designs['design']
    if replay is None and orig['forecast']['rain_probability'] > .4:
        design = designs.get('rain_design') or design
    initial, change = PROFILES[profile] if recorded_weather is None else (0., 0.)
    if recorded_weather is not None:
        columns = recorded_weather['columns'][1:]
        weather_rows = recorded_weather['rows']
        weather_ticks = [row[0] for row in weather_rows]
        weather_event_ticks = frozenset(recorded_weather.get('weather_event_ticks', ()))
    else:
        weather_event_ticks = frozenset()
    traffic_ticks = [row[0] for row in recorded_traffic] if recorded_traffic else []
    # Published four-lap absolute deadline. No synthetic opponent triggers an early flag.
    time_limit = math.ceil(60*(120+7200*4/(math.floor(305000/track.kit['official_length_m'])+1)))
    run_limit = min(time_limit, end_tick) if end_tick is not None else time_limit
    if run_limit <= first_tick:
        raise ValueError('The race deadline must be after the checkpoint.')
    distances=np.array([r[0] for r in orig['preview']['rows']])
    zones=np.array([int(track.in_aero_zone(s)) for s in track.s])
    car=physics.Car(design,track_id=track.id,tune=tune)
    compound = c['compound'] if traffic is not None else design['tyres']['start_compound']
    car.set_compound(compound)
    st=physics.new_state(car,c['x'],c['y'],c['yaw'],c['speed_mps'])
    cpu._seed(st,track,orig)
    if replay is None and traffic is None:
        st.fuel=car.fuel0
    else:
        st.tc = st.ts - 6.3
        st.ice, st.xpos = c['throttle'], float(c['aero_mode'] == 1)
        st.tick = first_tick
    rules=RaceRules(track, phase=phase or 'race', physics_tick=physics.tick if tune is not None else None)
    rules.observe(phase_offset+first_tick,st.x,st.y,st.yaw,distance=c['distance'])
    pit_ticks=0; pit_stops=c['pit_stops'] if traffic is not None else 0; pit_target=None
    last_check = 0.
    compounds = set()
    wet_race = False
    # A checkpoint supplies the completed count. Only subsequent crossings are timed here.
    laps=[None]*rules.completed_laps;min_road=math.inf
    sector_passages = []
    sector_started = None
    target_exposure = {}
    method_calls = {name: {'calls': 0, 'in_scope': 0} for name in (probe or {}).get('methods', [])}
    first_change = None
    distance_trace = []
    samples = []
    sector_wetness = None
    sector_arrived = False
    last = fixture['last_action'] if traffic is None else {
        key:c[key] for key in ('throttle', 'brake', 'ers_mode', 'aero_mode')}
    with tempfile.TemporaryDirectory() as tmp:
        if replay is None:
            options = {'watched': method_calls, 'scope': probe['scope']} if method_calls else {}
            agent,errors=cpu._agent(bundle,Path(tmp)/'driver','solo_driver',meta,**options)
            if traffic is not None:
                traffic.warm_driver(agent, errors)
        if compare is not None:
            paired, paired_errors = cpu._agent(compare, Path(tmp)/'paired', 'paired_driver', meta)
            if traffic is not None:
                traffic.warm_driver(paired, paired_errors)
        for t in range(first_tick, run_limit, 2):
            if replay is not None and t > replay.last_tick + 180:
                end = 'control_log_exhausted'
                break
            if (t-first_tick) % 600 == 0 and time.monotonic()-last_check >= 5:
                racing_resources.wait_for_capacity()
                last_check=time.monotonic()
            wet=min(1.,max(0.,initial+change*t/(time_limit*.8)))
            w={**orig['weather'],'track_wetness':wet,'rain_intensity':1. if change>0 else 0. if change<0 else wet,
               'condition':'wet' if wet>=.5 else 'damp' if wet>.05 else 'dry','track_temp_c':30.-8.*wet}
            if recorded_weather is not None:
                w.update(zip(columns, weather_rows[max(0, bisect_right(weather_ticks, t) - 1)][1:]))
            if traffic is not None:
                w = traffic.weather(start+t)
            s,n,i=track.project(st.x,st.y,st.i_trk)
            ahead=(s+distances)%track.L
            indices=np.searchsorted(track.s,ahead).clip(0,len(track.s)-1)
            preview=dict(columns=orig['preview']['columns'],rows=np.column_stack((distances,track.kappa[indices],
                         track.grade[indices],track.wl[indices],track.wr[indices],zones[indices])).tolist())
            # AGX reports the raw difference, including full rotations.
            heading=st.yaw-track.hdg[i]
            own=dict(c,x=st.x,y=st.y,z=float(track.z[i]),yaw=st.yaw,s=s,n=n,heading_error=heading,
                     distance=rules.distance,lap=rules.completed_laps,pit_state=int(pit_ticks>0),pit_stops=pit_stops,compound=compound,vx=st.vx,vy=st.vy,yaw_rate=st.r,
                     steer=st.delta,gear=st.gear,speed_mps=math.hypot(st.vx,st.vy),throttle=last['throttle'],brake=last['brake'],
                     tyre_temp_c=st.ts.tolist(),tyre_wear=st.wear.tolist(),pu_temp_c=st.pu_t,
                     brake_temp_c=st.disc.tolist(),ride_height_mm=(st.rh*1000).tolist(),
                     fuel_kg=st.fuel,ers_soc_mj=st.soc,g_long=st.ax_f/9.80665,g_lat=st.ay_f/9.80665,
                     aid_available=False,override_available=False,aid_zone=bool(zones[i]),aero_mode=last['aero_mode'],ers_mode=last['ers_mode'])
            if st.out:
                d=st.out
                slide=d['sat_x'] | (d['lat_use']>.98)
                rpm = d['rpm_e']
                shaft_speed = rpm * 2 * math.pi / 60 * car.r_roll / car.gears[st.gear-1]
                derate=min(reg['pu.derate_max'],max(0.,(st.pu_t-reg['pu.derate_onset_c'])*reg['pu.derate_per_k']))
                # The observed force vector reports the available torque
                # envelope. Its launch curve is measured from AGX telemetry.
                engagement = min(1., (rpm - reg['pu.ice_rpm_min_engaged']) / 3000.)
                ice = (3000e6 / 3600 * physics.eta_ice(rpm) * (.73 + .27 * engagement)
                       * (1 - derate) * reg['pu.driveline_efficiency'] / shaft_speed)
                electric = 0.
                if st.soc > 0:
                    electric = np.interp(st.vx * 3.6, physics.TAPER_KPH, physics.TAPER_NORMAL) * .93605 / shaft_speed
                own.update(front_sliding=bool(any(slide[:2])),rear_sliding=bool(any(slide[2:])),effective_mass_kg=d['meff'],
                         drive_force_n=[ice,ice,ice+electric/2,ice+electric],downforce_n=d['df'],drag_n=d['drag'],rpm=rpm,
                         rolling_resistance_n=reg['chassis.rolling_resistance']*(d['m']*9.80665+d['df']))
            obs=dict(orig,tick=start+t,decision=orig['decision']+(t-checkpoint_tick)//2,
                     phase_tick=phase_offset+t,time=start_time+t/60,
                     self=own,rivals=[],position=1,preview=preview,weather=w)
            if traffic is not None:
                traffic.populate(obs)
            active_comparison = compare is not None and (target is not None or first_change is None)
            if active_comparison:
                paired_act = paired.act(deepcopy(obs))
                if paired_errors or paired._track_id != track.id or action_error(paired_act):
                    raise ValueError(f'Paired driver returned an invalid action on {track.id} at tick {t}')
            act = agent.act(obs) if replay is None else replay.action(t)[0]
            if (replay is None and (errors or agent._track_id != track.id)) or action_error(act):
                raise ValueError(f'Driver returned an invalid action on {track.id} at tick {t}')
            if compare is not None and target is not None and racing_sector_screen.matches(obs, target):
                racing_sector_screen.record(target_exposure, obs, act, paired_act)
            if active_comparison and first_change is None and actions_differ(act, paired_act):
                first_change = {'tick': obs['phase_tick'], 'distance_m': own['distance'], 'station_m': own['s'],
                                'lap': own['lap'], 'wetness': w['track_wetness'],
                                'controls': {key: {'parent': act.get(key), 'candidate': paired_act.get(key)}
                                             for key in racing_sector_screen.CONTROLS
                                             if actions_differ({key: act[key]} if key in act else {},
                                                               {key: paired_act[key]} if key in paired_act else {})}}
            if probe is not None and (not distance_trace or ((t - first_tick) % 30 == 0
                                     and rules.distance > distance_trace[-1][0])):
                distance_trace.append([rules.distance, (rules.tick - phase_offset) / 60])
            if capture and (t-first_tick) % 6 == 0:
                samples.append([round(float(v), 4) for v in (t/60, st.x, st.y, own['speed_mps'], s,
                    rules.completed_laps+1, w['track_wetness'], act['throttle'], act['brake'], act['steer'])])
            last=act
            env=dict(wet=w['track_wetness'],air=w['air_temp_c'],trk_t=w['track_temp_c'])
            for sub in range(2):
                if t+sub >= run_limit:
                    break
                step_env = env
                if sub and traffic is not None:
                    step_weather = traffic.weather(start+t+sub)
                    step_env = dict(wet=step_weather['track_wetness'], air=step_weather['air_temp_c'],
                                    trk_t=step_weather['track_temp_c'])
                if sub and (t in weather_event_ticks or t+sub in weather_event_ticks):
                    row = weather_rows[max(0, bisect_right(weather_ticks, t+sub) - 1)]
                    step_weather = dict(zip(columns, row[1:]))
                    step_env = dict(wet=step_weather['track_wetness'], air=step_weather['air_temp_c'],
                                    trk_t=step_weather['track_temp_c'])
                if traffic_ticks:
                    traffic_index = bisect_right(traffic_ticks, t+sub) - 1
                    if traffic_index >= 0 and t+sub-traffic_ticks[traffic_index] <= 6:
                        step_env = {**step_env, 'traffic':recorded_traffic[traffic_index][1]}
                if is_race and 0 <= phase_offset+t+sub < LAUNCH_PHASE_TICKS:
                    step_env = {**step_env, 'race_launch':True}
                wet_race = wet_race or (is_race and step_env['wet'] >= .50)
                if sector:
                    previous_station, previous_lap = rules._station, rules.completed_laps
                    on_road = pit_ticks == 0
                if pit_ticks:
                    # Port the GPU reference's scripted transit and fresh-tyre exit.
                    pit_ticks-=1; st.tick+=1
                    exit_s=track.pit['exit_s'];entry_s=track.pit['entry_s']
                    span=(exit_s-entry_s)%track.L
                    next_distance=pit_distance+span*(1-pit_ticks/pit_duration)
                    if pit_ticks==0:
                        idx=int(np.argmin(abs(track.s-exit_s)))
                        st.x,st.y,st.yaw=track.x[idx],track.y[idx],track.hdg[idx]
                        st.i_trk=idx;st.s=track.s[idx];st.n=0.
                        st.vx=track.pit['speed_limit_kph']/3.6;st.vy=st.r=0.
                        compound=pit_target or compound
                        car.set_compound(compound)
                        st.ts[:]=72.;st.tc[:]=68.;st.wear[:]=0.;pit_stops+=1
                    rules.observe(rules.tick+1,st.x,st.y,st.yaw,in_pit=True,distance=next_distance)
                    active=True
                else:
                    prev=rules._station
                    prior_distance = rules.distance
                    was_on_track = not rules.off_track
                    if traffic is not None:
                        previous_pose = (st.x, st.y, st.yaw)
                    if replay is None:
                        step_action = act
                    else:
                        step_action, _ = replay.action(t+sub)
                        _, end_angle = replay.action(t+sub+1)
                        # A frame reports the wheel at the end of a tick. Let
                        # the physics move toward that angle over both substeps.
                        scale = reg['chassis.steer_max_rad']
                        step_action['steer'] = max(-1.0, min(1.0, end_angle / scale))
                    active=rules.step(car,st,step_action,step_env)
                    if traffic is not None:
                        traffic_contact = traffic.check_step(rules, start+t+sub, previous_pose, st)
                        active = active and not traffic_contact
                    if (is_race and active and was_on_track and not rules.off_track
                            and rules.distance > prior_distance):
                        compounds.add(compound)
                    if (active and step_action.get('pit_request') and
                            0 < (track.pit['entry_s']-prev)%track.L <= (rules._station-prev)%track.L < 5):
                        transit_s = track.pit['lane_length_m'] / (track.pit['speed_limit_kph']/3.6)
                        pit_duration=math.ceil((transit_s + 2.4)*60);pit_ticks=pit_duration
                        pit_distance=rules.distance;pit_target=step_action.get('pit_compound')

                min_road=min(min_road,rules.geometry.road_clearance(*track.project(st.x,st.y,st.i_trk)[:2]))
                elapsed = (rules.tick-phase_offset)/60
                if sector and on_road and previous_lap == rules.completed_laps:
                    station = rules._station
                    if previous_station < sector[0] <= station:
                        sector_started = elapsed - (station-sector[0])/(station-previous_station)/60
                        sector_wetness = [step_env['wet']] * 2
                    if sector_started is not None:
                        sector_wetness = [min(sector_wetness[0], step_env['wet']),
                                          max(sector_wetness[1], step_env['wet'])]
                    if sector_started is not None and previous_station < sector[1] <= station:
                        crossing = elapsed - (station-sector[1])/(station-previous_station)/60
                        row = {'lap':previous_lap+1,'elapsed_s':crossing-sector_started}
                        if recorded_weather is not None or traffic is not None:
                            row.update(exit_s=crossing, wetness=sector_wetness)
                        sector_passages.append(row)
                        sector_arrived = previous_lap == stop_after_lap
                        sector_started = None
                elif sector:
                    sector_started = None
                if len(laps)<rules.completed_laps:
                    laps.append(elapsed)
                    st.lap_harvest=0.
                if not active or sector_arrived or len(laps)>=orig['laps_total']:break
            if not active or len(laps)>=orig['laps_total']:
                end=rules.retirement_reason or ('traffic_contact' if not active else 'finished');break
            if sector_arrived or (stop_after_lap is not None and len(laps) > stop_after_lap):
                end = 'sector_reached' if sector_arrived else 'sector_missed'
                break
        else:end='window_limit' if run_limit < time_limit else 'time_limit'
    elapsed = (rules.tick - phase_offset) / 60
    if distance_trace and rules.distance > distance_trace[-1][0]:
        distance_trace.append([rules.distance, elapsed])
    qualifying = (laps[1] - laps[0] if phase == 'qualifying' and len(laps) == 2
                  and 1 not in rules.invalid_laps else None)
    return dict(track=track_id, profile=profile, end=end, completed_laps=len(laps),
                clean=not rules.events and min_road>=0, elapsed_s=(rules.tick-phase_offset)/60,
                lap_crossings_s=laps,
                distance_m=rules.distance, min_road_m=min_road, pit_stops=pit_stops,
                compounds=sorted(compounds), wet_race=wet_race,
                dry_compound_rule_met=wet_race or len(compounds & DRY_COMPOUNDS)>=2,
                events=rules.events[:8], incident_count=len(rules.events), clock_s=time_limit/60,
                **({'phase': phase or 'race', 'qualifying_s': qualifying, 'method_calls': method_calls,
                    'first_control_change': first_change, 'distance_trace': distance_trace} if probe is not None else {}),
                **({'samples':samples} if capture else {}),
                **({'recorded_weather_through_s':weather_ticks[-1]/60} if recorded_weather is not None else {}),
                **({'sector_m':sector, 'sector_passages':sector_passages} if sector else {}),
                **({'target_exposure':target_exposure} if compare is not None else {}))


if __name__=='__main__':
    started=time.monotonic()
    base, track_id, profile, *args = sys.argv[1:]
    if len(args) == 2 and args[0] == '--recorded':
        options = json.loads(args[1])
        weather = json.loads(Path(options.pop('weather_file')).read_text())
        compare = options.pop('compare', None)
        data = simulate(Path(base), track_id, profile, options.pop('sector', None),
                        recorded_weather=weather, compare=Path(compare) if compare else None, **options)
    elif len(args) == 2 and args[0] == '--paired':
        options = json.loads(args[1])
        candidate = Path(options.pop('candidate'))
        before = simulate(Path(base), track_id, profile, compare=candidate, **options)
        try:
            after = simulate(candidate, track_id, profile, **options)
        except ValueError as exc:
            if str(exc).startswith('Driver returned an invalid action'):
                raise ValueError(f'Candidate returned an invalid action: {exc}') from exc
            raise
        data = {'before': before, 'after': after}
    elif args == ['--launch']:
        data = simulate(Path(base), track_id, profile, end_tick=900)
    elif len(args) == 4:
        sector = tuple(map(float, args[:2]))
        candidate, target = Path(args[2]), json.loads(args[3])
        data = {'parent': simulate(Path(base), track_id, profile, sector, compare=candidate, target=target),
                'candidate': simulate(candidate, track_id, profile, sector)}
    else:
        data=simulate(Path(base),track_id,profile,tuple(map(float, args[:2])) or None)
    data['wall_seconds']=round(time.monotonic()-started,3)
    rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    data['peak_rss_mib']=round(rss/(1024**2 if sys.platform=='darwin' else 1024),1)
    print(json.dumps(data,allow_nan=False))
