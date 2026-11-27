"""Bounded TRAIN-only connected journeys and simulator-calibrated routing.

The public 60-case diagnostic and its failures are never inputs here. Journey
edges must belong to the existing training partition, including reverse-edge
grouping. Fixed validation resets stay identical across checkpoints.
"""
import hashlib
import json
import math
from pathlib import Path
import time

import numpy as np

from coach import fps_engine_env as env, kit_policy, ml_data

VERSION=1
VALIDATION_SEED=713419


def journey_book(world,count=2,seed=VALIDATION_SEED):
    """Build simple multi-edge journeys from checked TRAIN edges only."""
    from coach.fps_ml_navigation import checked_graph
    geometry,nodes,by_id,checked=checked_graph(world.map)
    if not geometry.ready:return [],geometry
    originals={str(n['id']):n['position'] for n in world.map['nav']['nodes']}
    allowed={r[2] for r in world.routes['train']}
    groups={}
    for edge in world.map['nav'].get('edges',[]):
        a,b=str(edge['from']),str(edge['to'])
        if a not in originals or b not in originals or edge.get('kind')=='ladder':continue
        split,key=env.route_split(world.map['id'],originals[a],originals[b])
        if split!='train' or key not in allowed:continue
        groups[a,b]=key
        if edge.get('kind')=='walk':groups[b,a]=key
    positions={str(k):n['position'] for k,n in by_id.items()}
    adj={}
    for raw,edges in checked.items():
        a=str(raw)
        for edge in edges:
            b=str(edge['to'])
            if (a,b) in groups:adj.setdefault(a,[]).append(b)
    # Hash order is independent of dictionary/insertion order and generation.
    rank=lambda value:hashlib.sha256(repr((VERSION,seed,world.identity,value)).encode()).digest()
    result=[];seen=set()
    for start in sorted(adj,key=rank):
        path=[start];distance=0.
        for _ in range(5):
            choices=[n for n in adj.get(path[-1],[]) if n not in path]
            if not choices:break
            choices.sort(key=lambda n:rank((tuple(path),n)))
            nxt=choices[0];distance+=math.dist(positions[path[-1]],positions[nxt]);path.append(nxt)
            if distance>=12 and len(path)>=3:break
        if len(path)<3 or not 12<=distance<=80:continue
        signature=tuple(path)
        if signature in seen:continue
        seen.add(signature)
        yaw_seed=int.from_bytes(rank(signature)[:8],'big')/(2**64)
        result.append({'id':hashlib.sha256(repr((world.identity,signature)).encode()).hexdigest(),
            'node_ids':path,'waypoints':[list(positions[n]) for n in path],
            'route_groups':[groups[a,b] for a,b in zip(path,path[1:])],
            'length_m':distance,'yaw':yaw_seed*2*math.pi-math.pi,'partition':'train'})
        if len(result)>=count:break
    return result,geometry


def rollouts(world,model,*,count=2,seed=VALIDATION_SEED,horizon=600,record=False,
             episode_offset=0,map_index=0,max_wall_seconds=30):
    """Follow a fixed checked TRAIN chain; collect on-policy recovery labels."""
    from coach.fps_ml_navigation import waypoint_captured
    started=time.monotonic();book,geometry=journey_book(world,count,seed)
    data={k:[] for k in env.KEYS};cases=[];steps=0;interventions=0
    for journey in book:
        if time.monotonic()-started>=max_wall_seconds:break
        points=journey['waypoints'];start=points[0];speed=world.mv.max_speed('m4a1')
        state=world.mv.PlayerState(x=start[0],y=start[1],z=start[2],yaw=journey['yaw'])
        world.advance(state,0,speed,decisions=8)
        valid=state.grounded and math.dist(start,[state.x,state.y,state.z])<=1.5
        waypoint=1;previous=0;stalled=0;progress=0.;settled=0;max_dwell=0.;dwell=0.;anchor=[state.x,state.y,state.z]
        arrived=False;truncated=False;tick=-1
        if valid:
            for tick in range(horizon):
                if time.monotonic()-started>=max_wall_seconds:truncated=True;break
                position=[state.x,state.y,state.z]
                while (waypoint<len(points)-1 and waypoint_captured(position,points[waypoint],geometry,grounded=state.grounded)
                       and geometry.clear(position,points[waypoint+1])):
                    waypoint+=1
                goal=points[waypoint];x=world.features(state,goal,speed,previous,stalled,progress)
                target=world.teacher(state,goal,speed,x) if record or model is None else None
                index=int(np.argmax(target if model is None else kit_policy.forward(model,x[None,:])[0]))
                # Training-only teacher rescue after learner-visited dwell. The
                # action remains recorded and labelled; validation never rescues.
                if record and model is not None and dwell>=1.:
                    index=int(np.argmax(target));interventions+=1
                before=[state.x,state.y,state.z];old=math.dist(before,goal)
                world.advance(state,index,speed,tick=tick*3);after=[state.x,state.y,state.z]
                progress=old-math.dist(after,goal)
                moving=math.hypot(env.ACTIONS[index][0],env.ACTIONS[index][1])>.2
                stalled=int(moving and math.dist(before,after)<.005)
                if math.dist(after,anchor)>=.5:anchor=after;dwell=0.
                else:dwell+=env.DT
                max_dwell=max(max_dwell,dwell)
                near=waypoint==len(points)-1 and math.dist(after,points[-1])<.7 and math.hypot(state.vx,state.vy)<.8
                settled=settled+1 if near else 0;arrived=settled>=10
                truncated=tick==horizon-1 and not arrived
                reward=progress-.005-.1*stalled+5*arrived
                if record:
                    values=(x,target,index,reward,world.features(state,goal,speed,index,stalled,progress),arrived or truncated,
                        arrived,truncated,episode_offset+len(cases),1+3*stalled+4*(dwell>.5)+4*(old<1.5),
                        map_index,int(journey['route_groups'][waypoint-1][:15],16))
                    for key,value in zip(env.KEYS,values):data[key].append(value)
                steps+=1;previous=index
                if arrived:break
            # A wall budget or horizon is truncation, never task termination.
            if record and truncated and data['episode'] and data['episode'][-1]==episode_offset+len(cases):
                data['done'][-1]=1;data['truncated'][-1]=1
        elapsed=max(0,tick+1)*env.DT;allowance=max(8,2*journey['length_m']/speed+3)
        cases.append({'id':journey['id'],'partition':'train','arrived':bool(arrived),
            'strict_completion':bool(arrived and elapsed<=allowance and max_dwell<=2),
            'elapsed_s':round(elapsed,3),'allowance_s':round(allowance,3),'longest_dwell_s':round(max_dwell,3),
            'valid_reset':bool(valid),'truncated':bool(truncated),'waypoint_index':waypoint,
            'route_groups':journey['route_groups']})
    complete=len(cases)==count and all(c['valid_reset'] and not (c['truncated'] and c['elapsed_s']<horizon*env.DT-.05) for c in cases)
    summary={'map':world.name,'partition':'train','protocol_version':VERSION,'seed':seed,'episodes':len(cases),
        'requested_episodes':count,'complete':complete,'arrivals':sum(c['arrived'] for c in cases),
        'strict_completions':sum(c['strict_completion'] for c in cases),'steps':steps,'cases':cases,
        'teacher_recovery_decisions':interventions,'wall_seconds':round(time.monotonic()-started,3)}
    arrays=None
    if record and data['x']:
        arrays={k:np.asarray(v,dtype=np.float32 if k in ('x','target','reward','next_x','priority') else np.int64)
                for k,v in data.items()}
    return summary,arrays


def validate(worlds,model,*,count=2,horizon=600,max_wall_seconds=60):
    started=time.monotonic();rows=[]
    for index,world in enumerate(worlds):
        remaining=max(0,max_wall_seconds-(time.monotonic()-started))
        row,_=rollouts(world,model,count=count,seed=VALIDATION_SEED+index,horizon=horizon,
            max_wall_seconds=min(remaining,max_wall_seconds/max(1,len(worlds))))
        rows.append(row)
    return rows


def nonregressing(previous,candidate):
    """Each map must retain strict completions AND arrivals on the fixed book."""
    old={r['map']:r for r in previous};new={r['map']:r for r in candidate}
    return bool(old and old.keys()==new.keys() and all(
        old[k].get('complete') and new[k].get('complete') and
        old[k].get('seed')==new[k].get('seed') and
        [c['id'] for c in old[k].get('cases',[])]==[c['id'] for c in new[k].get('cases',[])] and
        new[k]['strict_completions']>=old[k]['strict_completions'] and
        new[k]['arrivals']>=old[k]['arrivals'] for k in old))


def prepare_navigation(report,*,model_path=None,max_wall_seconds=90,max_trials=256,worlds=None):
    """Calibrate TRAIN connections from journeys and public route candidates.

    Public spawn/site coordinates and checked graph paths choose candidates;
    no diagnostic outcomes or evaluation seeds enter selection. Frequent route
    connections, changes of floor and longer links are probed first. Calibration
    still enforces geometric TRAIN groups. Small per-map batches share the
    global budget in round-robin order instead of exhausting it on one map.
    """
    import io
    from coach import fps_ml_traversal as traversal
    from coach.fps_ml_navigation import Navigator
    from coach.fps_engine_learning import folder
    if (not math.isfinite(max_wall_seconds) or max_wall_seconds<0 or
            type(max_trials) is not int or max_trials<0):
        raise ValueError('Nonnegative finite calibration budgets required')
    started=time.monotonic();deadline=started+max_wall_seconds
    model_path=Path(model_path or folder()/'model.npz');content=model_path.read_bytes()
    digest=hashlib.sha256(content).hexdigest()
    if digest!=report.get('model_sha256'):raise ValueError('Calibration model differs from report checkpoint')
    # One immutable read: a concurrent checkpoint replacement cannot change
    # weights between hashing and calibration.
    with np.load(io.BytesIO(content),allow_pickle=False) as z:model={k:z[k].copy() for k in z.files}
    policy=lambda x:kit_policy.forward(model,x)
    worlds=list(env.maps() if worlds is None else worlds);caches={};details=[];jobs=[]
    requested_trials=max_trials;remaining_trials=max_trials
    for index,world in enumerate(worlds):
        if time.monotonic()>=deadline or remaining_trials<=0:break
        selection_started=time.monotonic();book,geometry=journey_book(world,count=8)
        edges={};frequency={};route_count=0;unavailable=0
        def add_path(segments):
            seen=set()
            for a,b in segments:
                if math.dist(a,b)<.05:continue
                key=traversal.edge_key(a,b)
                edges.setdefault(key,(list(a),list(b)))
                if key not in seen:frequency[key]=frequency.get(key,0)+1;seen.add(key)
        for journey in book:
            add_path(zip(journey['waypoints'],journey['waypoints'][1:]))
        # Calibrating every published spawn is cheap enough to cover distinct
        # approaches; duplicate physical origins add no artificial frequency.
        origins={};sites={}
        def point(value):
            return (list(value) if isinstance(value,(list,tuple)) and len(value)==3 and
                    all(isinstance(v,(float,int)) and math.isfinite(v) for v in value) else None)
        for site in world.map.get('sites',[]):
            position=point(site.get('center'))
            if position is not None:sites[str(site['id'])]=position
        for side,spawns in sorted(world.map.get('spawns',{}).items()):
            for spawn in spawns:
                position=point(spawn.get('position'))
                if position is not None:origins.setdefault(tuple(position),position)
        for position in sites.values():origins.setdefault(tuple(position),position)
        # Bound route preparation as well as simulation, retaining a share for
        # every later map. Geometry checks remain conservative and directed.
        prep_deadline=min(deadline,selection_started+max_wall_seconds/max(1,len(worlds)))
        for start in origins.values():
            for goal in sites.values():
                if time.monotonic()>=prep_deadline:break
                if math.dist(start,goal)<.05:continue
                route_count+=1
                try:
                    planned=Navigator(world.map,start,goal,geometry=geometry)
                except ValueError:
                    unavailable+=1;continue
                add_path(planned.segments)
            if time.monotonic()>=prep_deadline:break
        def priority(key):
            a,b=edges[key];height=abs(a[2]-b[2]);length=math.dist(a,b)
            score=2*math.log1p(frequency[key])+1.5*min(2.,height)+.08*min(25.,length)
            return (-score,-frequency[key],-height,-length,key)
        ordered=[edges[key] for key in sorted(edges,key=priority)]
        jobs.append({'index':index,'world':world,'geometry':geometry,'edges':ordered,
            'selection':{'train_journeys':len(book),'public_route_plans':route_count,
                'unavailable_public_plans':unavailable,'candidate_edges':len(ordered),
                'highest_route_frequency':max(frequency.values(),default=0),
                'wall_seconds':round(time.monotonic()-selection_started,6)},'aggregate':{},'calls':0})
    active=list(jobs)
    counters=('attempted_trials','new_measured_trials','invalid_resets','interrupted_trials',
        'simulation_wall_seconds','preparation_wall_seconds','write_wall_seconds','wall_seconds')
    while active and remaining_trials>0 and time.monotonic()<deadline:
        next_round=[]
        for offset,job in enumerate(active):
            left=max(0,deadline-time.monotonic());maps_left=len(active)-offset
            if left<=0 or remaining_trials<=0:break
            # Eight fresh trials is a round, not an exhaustive per-map sweep.
            quota=min(8,max(1,remaining_trials//max(1,maps_left)))
            cache=traversal.calibrate(job['world'],policy,job['edges'],model_sha256=digest,
                geometry=job['geometry'],max_wall_seconds=left/max(1,maps_left),max_trials=quota,
                trials_per_edge=3,seed=VALIDATION_SEED+job['index'])
            mid=job['world'].map['id'];caches[mid]=cache;run=cache.get('run',{})
            attempted=int(run.get('attempted_trials',0));remaining_trials-=attempted
            job['calls']+=1
            for name in counters:job['aggregate'][name]=job['aggregate'].get(name,0)+run.get(name,0)
            job['aggregate']['stop_reason']=run.get('stop_reason','complete')
            if attempted and run.get('stop_reason')=='trial_budget':next_round.append(job)
        active=next_round
    for job in jobs:
        mid=job['world'].map['id'];cache=caches.get(mid)
        if cache is None:continue
        run={**cache.get('run',{}),**job['aggregate'],'calibration_calls':job['calls']}
        for name in counters:
            if 'seconds' in name:run[name]=round(run[name],6)
        details.append({'map_id':mid,'run':run,'entries':len(cache.get('entries',{})),
            'selection':job['selection']})
    return {'caches':caches,'summary':{'protocol_version':VERSION,'partition':'train',
        'cache_sha256':{mid:traversal.cache_digest(cache) for mid,cache in caches.items()},
        'cache_paths':{mid:cache['run']['cache_path'] for mid,cache in caches.items() if cache.get('run',{}).get('cache_path')},
        'wall_seconds':round(time.monotonic()-started,3),'maps':details,'max_wall_seconds':max_wall_seconds,
        'max_trials':requested_trials,'attempted_trials':requested_trials-remaining_trials,
        'selection':'Fixed TRAIN journeys plus checked public spawn/site route candidates; frequent, vertical and long connections first; round-robin map batches. No diagnostic or held-out outcomes consumed'}}
