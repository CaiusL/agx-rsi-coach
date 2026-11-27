"""Closed-loop incident replay with swept car clearances and mapped walls."""
from bisect import bisect_left
from copy import deepcopy
import gzip
import hashlib
import json
import math
from pathlib import Path
import tempfile

import numpy as np

LEFT_EDGE_WARNING_M = 4.0
LEFT_EDGE_LOOKAHEAD_S = 0.4
STATION_EXTENSION_TICKS = 90


def projected_left_offset(n, heading_error, vx, vy):
    lateral_mps = vx * math.sin(heading_error) + vy * math.cos(heading_error)
    return n + LEFT_EDGE_LOOKAHEAD_S * max(0.0, lateral_mps)


def reproduces_event(spec, peers, rollout):
    if spec['reason'] == 'contact':
        contact = rollout['first_overlap'] or {}
        return contact.get('seat') in peers and abs(contact['tick'] - spec['tick']) <= 5
    if spec['reason'] in ('off_track', 'wall_contact'):
        return any(event['kind'] == spec['reason'] for event in rollout['events'])
    return False


def incident_spec(public):
    failures = [w for w in public.get('retirement_windows', []) if w.get('phase') == 'race'
                and w.get('reported_reason') == 'damage' and type(w.get('tick')) is int]
    incidents = [i for i in public.get('our_incidents', []) if i.get('phase') == 'race' and type(i.get('tick')) is int]
    damage_events = [e for e in (public.get('our_result') or {}).get('retirements', [])
                     if e.get('reason') == 'damage' and e.get('phase') == 'race' and type(e.get('tick')) is int]
    if not (failures or incidents or damage_events):
        return None
    failure = max((w['tick'] for w in failures + damage_events), default=None)
    # The export can also contain unrelated incidents from earlier laps.
    relevant = [i for i in incidents if failure is None or 0 <= failure-i['tick'] <= 360]
    event = max(relevant, key=lambda i:i['tick']) if relevant else {}
    tick = event.get('tick', failure)
    spec = dict(tick=tick, end=failure or tick+60, damage_tick=failure,
                reason=(event.get('payload') or {}).get('reason') or 'damage',
                seat=public.get('our_seat', public.get('seat')), match_id=public.get('match_id'),
                files={k:(public.get('source_files') or {}).get(k) for k in ('frames','events')})
    samples = [s for w in failures if w['tick'] == failure for s in w.get('preceding_public_samples', [])
               if s.get('phase') == 'race' and s.get('status') == 'racing'
               and type(s.get('tick')) is int and 0 <= tick - s['tick'] <= 2
               and type(s.get('wetness')) in (int, float) and 0 <= s['wetness'] <= 1]
    if samples:
        sample = max(samples, key=lambda s: s['tick'])
        wet = sample['wetness']
        spec['target_regime'] = 'dry' if wet <= .05 else 'wet' if wet >= .5 else 'damp'
    return spec


def verified_path(spec, key):
    record = spec['files'].get(key) or {}
    path = Path(record.get('path') or '')
    if not path.is_file() or path.stat().st_size != record.get('bytes'):
        raise ValueError(f'Missing verified public {key} for the incident.')
    with path.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != record.get('sha256'):
            raise ValueError(f'Public {key} digest differs from the verified replay.')
    return path


def rows(path):
    with path.open('rb') as stream:
        compressed = stream.read(2) == b'\x1f\x8b'
    with (gzip.open(path,'rt') if compressed else path.open()) as stream:
        for line in stream:
            yield json.loads(line)


def swept_gap(old, new, before, after):
    from race_rules import TrackGeometry, BODY_RADIUS_M
    d0 = TrackGeometry._body(old)[:,None,:] - TrackGeometry._body(before)[None,:,:]
    delta = TrackGeometry._body(new)[:,None,:] - TrackGeometry._body(after)[None,:,:] - d0
    f = np.clip(-np.sum(d0*delta, axis=2)/np.maximum(np.sum(delta*delta,axis=2),1e-16),0,1)
    return float(np.min(np.linalg.norm(d0+f[:,:,None]*delta,axis=2))-2*BODY_RADIUS_M)


class Traffic:
    def __init__(self,spec,start,through):
        self.tick = spec['tick']
        self.seat = spec['seat']
        self.peers = set()
        if spec['reason'] == 'contact':
            for e in rows(verified_path(spec,'events')):
                if e.get('tick') == self.tick and e.get('phase')=='race' and e.get('kind')=='incident' and self.seat in e.get('seats',[]) and (e.get('payload') or {}).get('reason')=='contact':
                    self.peers.update(set(e['seats'])-{self.seat})
        self.frames = {}
        self.observations = {}
        for f in rows(verified_path(spec,'frames')):
            t = f['tick']
            if t > through+5: break
            if t >= start-5 and f.get('phase')=='race':
                self.frames[t] = {c['seat']:np.array([c['x'],c['y'],c['yaw']]) for c in f['cars']}
                if t >= spec['end']-5:
                    self.observations[t] = f
        self.stamps = sorted(self.frames)
        pre = [t for t in self.stamps if t < self.tick]
        if (len(pre)<2 or self.stamps[0]>start or self.stamps[-1]<spec['end']
                or any(b-a>5 for a,b in zip(self.stamps,self.stamps[1:]))):
            raise ValueError('Incomplete public poses across the incident.')
        self.pre = pre[-1]
        self.prev = pre[-2]

    def pose(self,t,seat,projected):
        if projected and t>self.pre and seat in self.peers:
            a,b = self.prev,self.pre
        else:
            i=bisect_left(self.stamps,t)
            b=self.stamps[i]
            if b==t:return self.frames[b][seat]
            a=self.stamps[i-1]
        p,q=self.frames[a][seat],self.frames[b][seat]
        delta=q-p
        delta[2] = 0. if t>b else math.remainder(delta[2],2*math.pi)
        return p+delta*((t-a)/(b-a))


def continuation_observation(out, track, traffic, t):
    """Extend local geometry using the public map and opponents' recorded motion."""
    stamp = traffic.stamps[bisect_left(traffic.stamps, t+1)-1]
    frame = traffic.observations[stamp]
    out['weather'] = {**out['weather'], **frame['weather']}
    c = out['self']
    columns = out['preview']['columns']
    columns_by_name = {
        'curvature_1pm':track.kappa, 'grade':track.grade,
        'half_width_left_m':track.wl, 'half_width_right_m':track.wr,
    }
    for row in out['preview']['rows']:
        ahead = (c['s'] + row[0]) % track.L
        index = min(len(track.s)-1, int(np.searchsorted(track.s,ahead)))
        for j, key in enumerate(columns):
            if key in columns_by_name:
                row[j] = float(columns_by_name[key][index])
            elif key == 'aero_zone':
                row[j] = int(track.in_aero_zone(ahead))
    out['rivals'] = []
    for car in frame['cars']:
        if car['seat'] == traffic.seat or car['status'] != 'racing':
            continue
        x, y, _ = traffic.pose(t, car['seat'], False)
        station, offset, _ = track.project(x, y)
        gap = math.remainder(station-c['s'],track.L)
        if abs(gap) <= 400:
            out['rivals'].append({**{k:car[k] for k in ('seat','status','lap','speed_mps')},
                                  'gap_m':gap,'dn':offset-c['n']})
    return out


def feedback(o, st, track, traffic, t, projected, last):
    out=deepcopy(o)
    c=out['self']
    s,n,i=track.project(st.x,st.y,st.i_trk)
    ref=track.project(c['x'],c['y'])[2]
    c.update(heading_error=math.remainder(c['heading_error']+st.yaw-c['yaw']-track.hdg[i]+track.hdg[ref],2*math.pi),
             distance=c['distance']+math.remainder(s-c['s'],track.L),s=s,n=n,x=st.x,y=st.y,yaw=st.yaw,
             vx=st.vx,vy=st.vy,speed_mps=math.hypot(st.vx,st.vy),yaw_rate=st.r,gear=st.gear,
             steer=st.delta,throttle=last['throttle'],brake=last['brake'],g_lat=st.ay_f/9.80665,g_long=st.ax_f/9.80665,
             tyre_temp_c=st.ts.tolist(),tyre_wear=st.wear.tolist(),fuel_kg=st.fuel,ers_soc_mj=st.soc,
             brake_temp_c=st.disc.tolist(),ride_height_mm=(st.rh*1000).tolist(),pu_temp_c=st.pu_t)
    for r in out['rivals']:
        seat=r['seat']
        p=traffic.pose(t,seat,projected)
        rs,rn,_=track.project(p[0],p[1])
        r.update(gap_m=math.remainder(rs-s,track.L),dn=rn-n)
        if projected and t>traffic.pre and seat in traffic.peers:
            prev=traffic.pose(t-1,seat,True)
            r['speed_mps']=float(np.linalg.norm(p[:2]-prev[:2])*60)
    out.update(tick=t,phase_tick=o['phase_tick']+t-o['tick'],time=o['time']+(t-o['tick'])/60)
    return out


def run_incident(track, raw, played, baseline, candidate, spec):
    from coach import racing_mac_runner as cpu, racing_simulator
    from coach.replay_racing import action_error, actions_differ
    from race_rules import RaceRules
    data={}
    for row in rows(raw):
        if row.get('type')=='metadata': meta=row
        o=row.get('observation') or {}
        if o.get('phase')=='race' and spec['tick']-390 <= o['tick'] <= spec['end'] and o['self']['status']=='racing':
            data[o['tick']]=row
    if not data or meta.get('job_id')!=spec['match_id'] or meta['participants'][0]['seat']!=spec['seat']:
        raise ValueError('Own-seat trace does not cover the target incident.')
    ticks=sorted(data)
    lights=ticks[0]-data[ticks[0]]['observation']['phase_tick']
    start=next(t for t in ticks if t>=max(lights,spec['tick']-360))
    if (start>=spec['tick'] or ticks[-1]<spec['end']-2 or any(b-a!=2 for a,b in zip(ticks,ticks[1:]))
            or any(r.get('fault') or r['observation']['self']['pit_state'] for r in data.values())):
        raise ValueError('Incomplete or unsupported driver telemetry through the incident.')
    through = spec['end'] + STATION_EXTENSION_TICKS if spec['reason'] == 'damage' else spec['end']
    traffic=Traffic(spec,start,through)
    if spec['reason']=='contact' and not traffic.peers:
        raise ValueError('Contact counterpart is unavailable.')
    physics, tune = racing_simulator.load()
    geo=RaceRules(track).geometry
    # For stationary hazards the complete factual approach has a distance endpoint.
    # Passing the impact timestamp while still upstream cannot clear the corner.
    target_distance=None
    if spec['reason']!='contact':
        own=data[ticks[-1]]['observation']['self']
        x,y,_=traffic.pose(spec['end'],spec['seat'],False)
        hint=track.project(own['x'],own['y'])[2]
        station=track.project(x,y,hint)[0]
        target_distance=max(own['distance']+math.remainder(station-own['s'],track.L),
                            max(data[t]['observation']['self']['distance'] for t in ticks if t>=start))
    # Track all cars near the factual path, including cars alongside and the car in front.
    seats=set(traffic.peers)
    for t in traffic.stamps:
        own=traffic.frames[t][spec['seat']]
        seats.update(k for k,p in traffic.frames[t].items() if k!=spec['seat'] and np.linalg.norm(p[:2]-own[:2])<=60)
    seats=sorted(seats)
    def rollout(bundle,mode,projected,weather_shift=0):
        with tempfile.TemporaryDirectory() as tmp:
            errors = []
            if mode == 'driver':
                agent,errors=cpu._agent(bundle,Path(tmp)/'driver','incident_driver',meta)
            first=data[ticks[0]]['observation']['self']
            car=physics.Car(cpu._design(bundle),track_id=track.id,tune=tune)
            car.set_compound(first['compound'])
            st=physics.new_state(car,first['x'],first['y'],first['yaw'],first['speed_mps'])
            st.ice=first['throttle'];st.xpos=float(first['aero_mode']==1)
            history = rows(raw) if mode == 'driver' else (data[t] for t in ticks)
            for row in history:
                o=row.get('observation')
                if not o:continue
                t=o['tick']
                if t>=start:break
                if mode == 'driver':
                    agent.act(o)
                if t in data:
                    cpu._seed(st,track,o)
                    if tune is not None:
                        st.tick = o['phase_tick']
                    env={'wet':o['weather']['track_wetness'],'air':o['weather']['air_temp_c'],'trk_t':o['weather']['track_temp_c']}
                    for _ in range(2):physics.tick(car,track,st,row['applied_action'],env)
            first=data[start]['observation']
            cpu._seed(st,track,first)
            if tune is not None:
                st.tick = first['phase_tick']
            rules=RaceRules(track,physics_tick=physics.tick if tune is not None else None)
            rules.observe(first['phase_tick'],st.x,st.y,st.yaw,distance=first['self']['distance'])
            minima={seat:math.inf for seat in seats};wall=geo.wall_clearance(st.x,st.y,st.yaw,st.s)[0]
            road=geo.road_clearance(st.s,st.n); closest={};contact=None;motion=[];commands={}
            left_edge = None
            if track.id == 'crossover':
                left_edge = {'warning_n_m': LEFT_EDGE_WARNING_M, 'lookahead_s': LEFT_EDGE_LOOKAHEAD_S,
                             'first_warning_tick': None, 'peak_n_m': st.n,
                             'peak_projected_n_m': projected_left_offset(
                                 st.n, st.yaw-track.hdg[st.i_trk], st.vx, st.vy)}
                if left_edge['peak_projected_n_m'] >= LEFT_EDGE_WARNING_M:
                    left_edge['first_warning_tick'] = start
            last=data.get(start-2,data[start])['applied_action']
            limit = min(through, traffic.stamps[-1]) if mode == 'driver' else spec['end']
            for t in range(start,limit):
                if t >= spec['end'] and target_distance is not None and rules.distance >= target_distance:
                    break
                extension = t > ticks[-1] and t >= spec['end']
                if t in data or (extension and (t-ticks[-1]) % 2 == 0):
                    o=data[t if not extension else ticks[-1]]['observation']
                    # Impact-induced sensor values cannot describe a car that avoided impact.
                    if t>=traffic.tick and traffic.peers:
                        pre=data[max(k for k in data if k<traffic.tick)]['observation']
                        o={**pre,'weather':o['weather'],'rivals':o['rivals']}
                    obs=feedback(o,st,track,traffic,t,projected,last)
                    if extension:
                        obs['decision'] = o['decision'] + (t-o['tick'])//2
                        continuation_observation(obs,track,traffic,t)
                    if weather_shift:
                        weather = obs['weather']
                        fraction = (t - start) / max(1, spec['end'] - start)
                        wet = min(1., max(0., weather['track_wetness'] + weather_shift * fraction))
                        obs['weather'] = {**weather, 'track_wetness':wet, 'condition':
                                          'wet' if wet >= .5 else 'damp' if wet > .05 else 'dry'}
                    a=data[t]['applied_action'] if mode=='recorded' else agent.act(obs)
                    if action_error(a) or errors or a.get('pit_request'):
                        raise ValueError('Invalid or unsupported incident action.')
                    env={'wet':obs['weather']['track_wetness'],'air':obs['weather']['air_temp_c'],'trk_t':obs['weather']['track_temp_c']}
                    commands[t]=a.copy();last=a
                old=(st.x,st.y,st.yaw)
                active=rules.step(car,st,a,env)
                new=(st.x,st.y,st.yaw)
                for seat in seats:
                    gap=swept_gap(old,new,traffic.pose(t,seat,projected),traffic.pose(t+1,seat,projected))
                    if gap<minima[seat]:minima[seat]=gap;closest[seat]=t+1
                    if gap<=0 and contact is None:contact={'seat':seat,'tick':t+1}
                s,n,index=track.project(st.x,st.y,st.i_trk)
                wall=min(wall,geo.wall_clearance(*new,station=s)[0])
                road=min(road,geo.road_clearance(s,n))
                if left_edge is not None:
                    projected_n = projected_left_offset(n, st.yaw-track.hdg[index], st.vx, st.vy)
                    left_edge['peak_n_m'] = max(left_edge['peak_n_m'], n)
                    left_edge['peak_projected_n_m'] = max(left_edge['peak_projected_n_m'], projected_n)
                    if projected_n >= LEFT_EDGE_WARNING_M and left_edge['first_warning_tick'] is None:
                        left_edge['first_warning_tick'] = t+1
                if t+1<=traffic.pre and t+1 in traffic.frames:
                    motion.append(float(np.linalg.norm(np.array(new[:2])-traffic.frames[t+1][spec['seat']][:2])))
                if not active or contact:break
            end_tick = rules.tick - first['phase_tick'] + start
            return dict(end_tick=end_tick,end_distance_m=rules.distance,
                        extension_ticks=max(0,end_tick-spec['end']),
                        reached_incident_distance=(None if target_distance is None else rules.distance>=target_distance),
                        min_car_gap_m=minima,closest_ticks=closest,first_overlap=contact,
                        min_wall_gap_m=wall,min_road_gap_m=road,events=rules.events,left_edge_advisory=left_edge,
                        max_preincident_position_error_m=max(motion,default=None)),commands
    def hit(r):
        return bool(r['first_overlap'] or r['events'])
    # Choose the longest approach that reproduces the factual event using
    # recorded controls. Candidate outcomes never influence seed selection.
    approaches = []
    starts = sorted({next(t for t in ticks if t >= max(lights, spec['tick'] - lead))
                     for lead in (360, 240, 120, 60)})
    for start in starts:
        observed,_ = rollout(played, 'recorded', False)
        err = observed['max_preincident_position_error_m']
        observed_ok = err is not None and err <= 1 and reproduces_event(spec, traffic.peers, observed)
        approaches.append(dict(start_tick=start,position_error_m=err,reproduced=observed_ok,
                               min_road_gap_m=observed['min_road_gap_m'],events=observed['events']))
        if observed_ok:
            break
    variants={}
    for name,projected in [('recorded_traffic',False),('unimpeded_contact_peer',True)] if traffic.peers else [('recorded_traffic',False)]:
        b,ba=rollout(baseline,'driver',projected);c,ca=rollout(candidate,'driver',projected)
        first=next((t for t in ba if t in ca and actions_differ(ba[t],ca[t])),None)
        variants[name]=dict(baseline=b,candidate=c,first_changed_tick=first)
    ok=observed_ok and all(reproduces_event(spec, traffic.peers, r['baseline']) and r['first_changed_tick'] is not None
        and r['first_changed_tick']<spec['tick'] and not hit(r['candidate']) and r['candidate']['end_tick']==spec['end']
        and (target_distance is None or r['candidate']['reached_incident_distance'])
        and min(r['candidate']['min_wall_gap_m'],r['candidate']['min_road_gap_m'],*r['candidate']['min_car_gap_m'].values())>err
        for r in variants.values())
    stress = []
    if ok:
        # A locally passing repair must survive a longer approach and evolving
        # grip before it can become an official experiment.
        calibrated_start = start
        for start, label, shift in [(starts[0], 'recorded', 0), (calibrated_start, 'wetting', .1),
                                    (calibrated_start, 'drying', -.1)]:
            if start == calibrated_start and not shift:
                continue
            for name in variants:
                projected = name == 'unimpeded_contact_peer'
                b,_ = rollout(baseline, 'driver', projected, shift)
                c,_ = rollout(candidate, 'driver', projected, shift)
                clear = (not hit(c) and c['end_tick'] == spec['end']
                         and c['reached_incident_distance'] is not False and
                         min(c['min_wall_gap_m'],c['min_road_gap_m'],*c['min_car_gap_m'].values()) > 0)
                stress.append(dict(start_tick=start, weather=label, traffic=name, clear=clear,
                                   baseline=b, candidate=c))
                ok = ok and clear
        start = calibrated_start
    corner_start = max(start, max(t for t in ticks if t <= spec['tick']) - 12)
    corner_start = next(t for t in ticks if t >= corner_start)
    # Allow the next decision sample to cross the incident station, including
    # contact followed by retirement on the same tick.
    end_station = (data[ticks[-1]]['observation']['self']['s'] + 2.) % track.L
    target = {'approach':[data[start]['observation']['self']['s'],end_station],
              'corner':[data[corner_start]['observation']['self']['s'],end_station]}
    verdict = 'unexplained_damage' if spec['reason'] == 'damage' else 'reproduced' if observed_ok else 'not_reproduced'
    return dict(ok=ok,verdict=verdict,start_tick=start,incident_tick=spec['tick'],end_tick=spec['end'],contact_seats=sorted(traffic.peers),
                exposure_target=target,calibration=approaches,stress=stress,
                observed=observed,variants=variants,observed_reproduced=observed_ok,target_distance_m=target_distance,
                limitation='Recorded opponents and a pre-impact constant-velocity sensitivity for contact peers; no interactive rivals or impact response.')
