"""Whole-map navigation diagnostics, kept separate from local ML drills.

Agent cases run normal act() with a declared site-selection book. Learner cases
use a separate checked public-geometry planner, optional simulation-calibrated
connection costs and explicitly counted rule recovery. A raw-graph baseline is
available for isolated experiments. None is injected into the submitted agent.
Neither runner simulates opponents.
"""
from datetime import datetime, timezone
import copy
import hashlib
import heapq
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import numpy as np
from coach import fps_engine_env as env, fps_engine_maps as maps, fps_engine_sim as sim, kit_policy, ml_data
from coach.public_match_data import save, sha

VERSION=4
DT=.05
MAX_SECONDS=60
CORNER_AIM_SAMPLE_STEPS=5
CORNER_AIM_NEAR_M=3.
CORNER_AIM_LANE_M=6.
CORNER_AIM_OFFSETS=(0.,-math.pi/8,math.pi/8,-math.pi/4,math.pi/4)
CORNER_AIM_LIMITS=(
    'Samples the applied camera once every five decisions during grounded, non-objective travel. '
    'The heading follows the next route waypoint, with public reference waypoints as fallback. '
    'A sample is eligible when the heading or one of four nearby directions meets cover within 3 m '
    'and another of those directions has a 6 m sightline. The applied view uses the simulated yaw, pitch and stance. '
    'A clear aim must stay within 45 degrees of the route heading and 20 degrees of level. Counts are sampled opportunities, '
    'and policy routes and coverage can differ between rollouts. Static public geometry approximates cover; '
    'these diagnostics do not establish native visibility or combat performance.'
)
LIMITS=('Whole-map, no-opponent movement diagnostics on the supplied simulator. Agent cases use normal act() '
        'with the requested A/B site in the strategy book; T carries the bomb, CT spawn cases test setup and CT '
        'rotation/mid cases test a known-site retake. Learner cases use a separate waypoint planner with checked '
        'geometry, optional simulation-calibrated costs and disclosed rule recovery; an isolated raw baseline is available. '
        'These weights/planner are not in the submitted agent. Agent objective work is timed; learners require exact-centre '
        'settled arrival. Combat, utility and dynamic player contact are omitted. '
        'Time allowances are disclosed diagnostic references, not official deadlines or release gates. '
        'A late or stalled arrival is reported separately from an arrival within allowance. '
        'One published spawn pose per side is sampled; these cases do not certify every corridor or spawn. '
        'The policy receives the retained public static map on its first decision, without simulator internals. '
        'Custom maps omit facade trim. No claim of match readiness, kills or wins.')


def folder():return sim.ROOT/'state/awareness/fps-full-navigation'


def graph(m):
    nodes={str(n['id']):list(n['position']) for n in m['nav']['nodes']};adj={n:[] for n in nodes}
    for e in m['nav']['edges']:
        a,b=str(e['from']),str(e['to'])
        if a not in nodes or b not in nodes or e.get('kind')=='ladder':continue
        distance=math.dist(nodes[a],nodes[b]);adj[a].append((b,distance))
        if e.get('kind')=='walk':adj[b].append((a,distance))
    return nodes,adj


def nearest(nodes,position):return min(nodes,key=lambda n:math.dist(nodes[n],position))


def route(nodes,adj,start,goal):
    a,b=nearest(nodes,start),nearest(nodes,goal);queue=[(0.,a)];cost={a:0.};parent={}
    while queue:
        value,node=heapq.heappop(queue)
        if value!=cost[node]:continue
        if node==b:
            ids=[b]
            while ids[-1]!=a:ids.append(parent[ids[-1]])
            points=[list(start)]+[nodes[n] for n in reversed(ids)]+[list(goal)]
            return points,sum(math.dist(x,y) for x,y in zip(points,points[1:]))
        for nxt,distance in adj[node]:
            new=value+distance
            if new<cost.get(nxt,math.inf):cost[nxt]=new;parent[nxt]=node;heapq.heappush(queue,(new,nxt))
    return [],None


def mid_position(m,nodes):
    if 'mid' in nodes:return nodes['mid'],'public_nav_mid'
    point=(m.get('bot_waypoints') or {}).get('mid')
    if point:return nodes[nearest(nodes,point)],'public_bot_mid_nearest_nav'
    label=next((r for r in m.get('labels',[]) if r.get('text','').upper()=='MID'),None)
    collision=(m.get('collision') or [{}])[0]
    if label and collision.get('basis') and collision.get('offset'):
        raw=[label['x'],0.,label['z']];basis=collision['basis'];offset=collision['offset']
        xy=[sum(row[i]*raw[i] for i in range(3))+offset[j] for j,row in enumerate(basis)][:2]
        # Render labels supply no floor height. Select a nearby public nav node,
        # disclose its exact position, and validate the reset against physics.
        key=min(nodes,key=lambda n:math.dist(nodes[n][:2],xy))
        return nodes[key],'public_render_mid_projected_to_nav'
    return None,'public_mid_unavailable'


def scenarios(m):
    nodes,adj=graph(m);mid,basis=mid_position(m,nodes)
    sites={s['id']:s for s in m['sites'] if s['id'] in ('A','B')};result=[]
    for side in ('T','CT'):
        spawn=(m.get('spawns') or {}).get(side,[None])[0]
        origins={'spawn':spawn['position'] if spawn else None,'A':sites.get('A',{}).get('center'),
                 'B':sites.get('B',{}).get('center'),'mid':mid}
        for origin,target in (('spawn','A'),('spawn','B'),('A','B'),('B','A'),('mid','A'),('mid','B')):
            start=origins[origin];goal=sites.get(target,{}).get('center')
            points,length=route(nodes,adj,start,goal) if start is not None and goal is not None else ([],None)
            result.append({'id':m['id']+':'+side+':'+origin+'_to_'+target,'map_id':m['id'],'side':side,
                'origin':origin,'target':target,'start':start,'goal':goal,'radius':sites.get(target,{}).get('radius',4),
                'yaw':spawn.get('yaw',0) if origin=='spawn' and spawn else 0.,'mid_basis':basis,
                'mode':'plant' if side=='T' else 'setup' if origin=='spawn' else 'retake',
                'waypoints':points,'graph_distance_m':length})
    return result


def varied_resets(world,cases,seed):
    """A frozen evaluation book with new supported poses and initial headings.

    Reset eligibility depends only on physical support, never policy outcome.
    The reference path length/allowance and exact destination remain fixed.
    These reset seeds must not be used for fitting or traversal calibration.
    """
    result=[]
    speed=world.mv.max_speed('m4a1')
    for case in cases:
        number=int(hashlib.sha256((str(seed)+case['id']).encode()).hexdigest()[:16],16)
        rng=np.random.default_rng(number);chosen=list(case['start'])
        for attempt in range(8):
            angle=float(rng.uniform(-math.pi,math.pi));radius=float(rng.uniform(.15,.45))
            position=[case['start'][0]+math.cos(angle)*radius,case['start'][1]+math.sin(angle)*radius,case['start'][2]]
            state=world.mv.PlayerState(x=position[0],y=position[1],z=position[2],yaw=case['yaw'])
            world.advance(state,0,speed,decisions=8)
            settled=[state.x,state.y,state.z]
            if state.grounded and math.dist(position,settled)<.45:
                chosen=settled;break
        result.append({**case,'id':case['id']+'@reset-'+str(seed),'start':chosen,
                       'yaw':float(rng.uniform(-math.pi,math.pi)),'reset_book_seed':seed,
                       'waypoints':[chosen,*case['waypoints'][1:]]})
    return result


class Motion:
    """A pause counts even when there is no movement command (spins/idle)."""
    def __init__(self,start):
        self.start=list(start);self.anchor=list(start);self.dwell=0.;self.max_dwell=0.;self.blocked=0
        self.travel=0.;self.turns=0.;self.jumps=0;self.first_exit=None;self.samples=[];self.previous=list(start)

    def step(self,state,action,index,objective_work=False):
        position=[state.x,state.y,state.z];delta=math.dist(position,self.previous);self.travel+=delta
        moving=math.hypot(action.get('move_forward',0),action.get('move_right',0))>.2
        self.blocked+=bool(moving and delta<.005)
        self.jumps+=bool(action.get('jump'));self.turns+=abs(action.get('yaw_rate',0))*.15
        if objective_work or math.dist(position,self.anchor)>=.5:
            self.anchor=list(position);self.dwell=0.
        else:self.dwell+=DT;self.max_dwell=max(self.max_dwell,self.dwell)
        if self.first_exit is None and math.dist(position,self.start)>=15:self.first_exit=round((index+1)*DT,3)
        if index%100==0:self.samples.append({'seconds':round((index+1)*DT,2),'position':[round(v,3) for v in position]})
        self.previous=position

    def report(self):
        return {'travel_m':round(self.travel,3),'blocked_motion_s':round(self.blocked*DT,3),
                'longest_dwell_s':round(self.max_dwell,3),'jump_requests':self.jumps,
                'absolute_camera_turn_rad':round(self.turns,3),'first_exit15_s':self.first_exit,'samples':self.samples}


def corner_aim_fractions(eligible, near, clear):
    return {'near_obstruction_fraction':round(near/eligible,4) if eligible else None,
            'clear_route_aim_fraction':round(clear/eligible,4) if eligible else None}


class CornerAim:
    def __init__(self,geometry,waypoints):
        self.geometry=geometry
        self.reference=waypoints
        self.sampled=0
        self.eligible=0
        self.near=0
        self.clear=0

    def clearance(self,eye,yaw,pitch,length):
        horizontal=length*math.cos(pitch)
        end=(eye[0]+horizontal*math.cos(yaw),eye[1]-horizontal*math.sin(yaw),eye[2]+length*math.sin(pitch))
        hit,fraction,*_=self.geometry.raycast(eye,end)
        return fraction*length if hit else math.inf

    def sample(self,state,route):
        self.sampled+=1
        if not route:
            nearest_index=min(range(len(self.reference)),key=lambda i:math.dist(
                self.reference[i],(state.x,state.y,state.z)))
            route=self.reference[nearest_index:]
        waypoint=next((p for p in route if math.hypot(p[0]-state.x,p[1]-state.y)>.75),None)
        if waypoint is None:return
        heading=math.atan2(state.y-waypoint[1],waypoint[0]-state.x)
        eye=(state.x,state.y,state.z+(.95 if state.crouch else 1.62))
        near=False
        open_lane=False
        for offset in CORNER_AIM_OFFSETS:
            clearance=self.clearance(eye,heading+offset,0.,CORNER_AIM_LANE_M)
            near|=clearance<=CORNER_AIM_NEAR_M
            open_lane|=clearance>CORNER_AIM_LANE_M
            if near and open_lane:break
        if not near or not open_lane:return
        self.eligible+=1
        angle=abs(math.remainder(state.yaw-heading,math.tau))
        route_facing=angle<=math.pi/4 and abs(state.pitch)<=math.pi/9
        length=CORNER_AIM_LANE_M if route_facing else CORNER_AIM_NEAR_M
        aim=self.clearance(eye,state.yaw,state.pitch,length)
        self.near+=aim<=CORNER_AIM_NEAR_M
        self.clear+=route_facing and aim>CORNER_AIM_LANE_M

    def report(self):
        return {'sampled_decisions':self.sampled,'eligible_samples':self.eligible,
                'near_obstruction_samples':self.near,'clear_route_aim_samples':self.clear,
                **corner_aim_fractions(self.eligible,self.near,self.clear)}


def corner_aim_summary(cases):
    recorded=[c for c in cases if 'corner_aim' in c]
    eligible=[c for c in recorded if c['corner_aim']['eligible_samples']]
    fields=('sampled_decisions','eligible_samples','near_obstruction_samples','clear_route_aim_samples')
    totals={key:sum(c['corner_aim'][key] for c in recorded) for key in fields}
    worst=max(eligible,key=lambda c:(c['corner_aim']['near_obstruction_fraction'],
                                     -c['corner_aim']['clear_route_aim_fraction'],
                                     c['corner_aim']['eligible_samples']),default=None)
    return {'status':'measured' if eligible else 'no_eligible_samples' if recorded else 'unavailable',
            'sampled_cases':len(recorded),'eligible_cases':len(eligible),**totals,
            'sampling_errors':sum('corner_aim_error' in c for c in cases),
            **corner_aim_fractions(totals['eligible_samples'],totals['near_obstruction_samples'],totals['clear_route_aim_samples']),
            'worst_case':{'id':worst['id'],**worst['corner_aim']} if worst else None}


def outcome(case,elapsed,arrived,motion,allowance,end,**extra):
    flags=[]
    if not arrived:flags.append('objective_incomplete')
    if elapsed>allowance:flags.append('over_time_allowance')
    if motion.max_dwell>2:flags.append('prolonged_dwell')
    if extra.get('fuse_expired'):flags.append('fuse_expired')
    return {**{k:v for k,v in case.items() if k!='waypoints'},'arrived':bool(arrived),
            'within_allowance':bool(arrived and elapsed<=allowance),
            'without_prolonged_dwell':motion.max_dwell<=2,
            'prompt_completion':bool(arrived and elapsed<=allowance and motion.max_dwell<=2 and not extra.get('error')),
            'elapsed_s':round(elapsed,3),'allowance_s':round(allowance,3),'issues':flags,
            'end_position':[round(v,3) for v in end],'end_distance_m':round(math.dist(end,case['goal']),3),
            **motion.report(),**extra}


def objective_ready(world,state,case,held):
    """Referee objective prerequisites; this never supplies policy controls."""
    if not state.grounded or math.hypot(state.vx,state.vy)>.1+1e-9:return False
    if case['mode']=='plant':
        zone=(world.map.get('plant_zones') or {}).get(case['target'])
        if not zone:return False
        if not zone.get('min_z',-math.inf)<=state.z<=zone.get('max_z',math.inf):return False
        polygon=zone.get('polygon') or [];inside=False
        for a,b in zip(polygon,polygon[1:]+polygon[:1]):
            if (a[1]>state.y)!=(b[1]>state.y) and state.x<(b[0]-a[0])*(state.y-a[1])/(b[1]-a[1])+a[0]:inside=not inside
        return inside
    if case['mode']=='retake' and not held:
        eye=(state.x,state.y,state.z+(.95 if state.crouch else 1.62))
        goal=(case['goal'][0],case['goal'][1],case['goal'][2]+.3)
        return not world.geometry.raycast(eye,goal)[0]
    return True


def observation_map(public_map):
    """Match the own-export contract: map.render is presentation-only.

    All geometry, route hints and collision references remain public inputs.
    This exclusion matches the recorded Dust2 own observation and supplied
    simulator's policy-map contract; no simulator World attributes enter it.
    """
    return {key:copy.deepcopy(value) for key,value in public_map.items() if key!='render'}


def ct_setup_case(case, hold):
    """Score a CT opening at its assigned feet position and watch target."""
    point, watch = hold
    return {**case, 'goal': point, 'hold_watch': watch,
            'waypoints': [case['start'], point],
            'graph_distance_m': math.dist(case['start'], point)}


def run_case(world,case,policy,*,learner=False,navigation='raw',traversal_costs=None,encounter=None):
    if not case['waypoints']:
        return {**{k:v for k,v in case.items() if k!='waypoints'},'status':'unavailable','reason':'Missing start/mid/site or no public graph route',
                'arrived':False,'prompt_completion':False}
    state=world.mv.PlayerState(x=case['start'][0],y=case['start'][1],z=case['start'][2],yaw=case['yaw'])
    speed=world.mv.max_speed('m4a1')
    world.advance(state,0,speed,decisions=8)
    reset_position=[state.x,state.y,state.z];reset_delta=math.dist(reset_position,case['start'])
    if not state.grounded or reset_delta>1.5:
        return {**{k:v for k,v in case.items() if k!='waypoints'},'status':'unavailable',
                'reason':'Published reset does not settle near its supplied floor in this simulator',
                'reset_position':reset_position,'reset_delta_m':reset_delta,'arrived':False,'prompt_completion':False}
    started=time.monotonic()
    motion=Motion(reset_position);held=0;max_held=0;settled=0;previous=0;progress=0.;stalled=0;start_tick=case.get('start_tick',360)
    hold_watch = case.get('hold_watch') if not learner and case['mode']=='setup' else None
    settled_position_steps = 0
    settled_position_s = None
    has_kit = case.get('has_kit', True)
    work_s=3 if case['mode']=='plant' else (5 if has_kit else 10) if case['mode']=='retake' else .5
    allowance=min(MAX_SECONDS,max(8,case['graph_distance_m']/speed*2+3+work_s))
    limit=min(MAX_SECONDS,40 if case['mode']=='retake' else MAX_SECONDS)
    if hold_watch is not None:
        limit = min(limit, case.get('max_setup_seconds', limit))
    waypoints=case['waypoints'][1:];waypoint=0;error=None;arrived=False;first_near=None;route_arrival=None
    navigator=None;target=case['goal'];previous_target=None
    geometry=getattr(world,'geometry',None)
    aim=CornerAim(geometry,case['waypoints']) if not learner and geometry is not None and hold_watch is None else None
    aim_error=None
    if learner and navigation!='raw':
        from coach.fps_ml_navigation import Navigator
        navigator=Navigator(world.map,reset_position,case['goal'],costs=traversal_costs,speed=speed)
    if not learner:
        from coach.fps_tactics import base_observation
        obs=base_observation('attack' if case['side']=='T' else 'defend');seat=case.get('seat',0 if case['side']=='T' else 5)
        obs.update(seat=seat,round_tick=start_tick,match_tick=start_tick)
        # This is the retained AGX public static map, not the simulator World.
        # Removing boxes/ramps/collision references made the old diagnostic
        # exercise a different observation contract from the submitted policy.
        obs['map']=observation_map(world.map)
        carrier=case.get('carrying_bomb',case['side']=='T')
        obs['me'].update(carrying_bomb=carrier,has_kit=has_kit)
        obs['bomb']=({'state':'planted','position':case['goal'],'site':case['target'],
                      'fuse_end_tick':start_tick+case.get('fuse_ticks',2400)}
                     if case['mode']=='retake' else {'state':'carried','carrier_seat':seat,'position':case['start']}
                     if carrier else {'state':'held'})
        if hold_watch is not None:
            # Include the same buy-to-live transition used to qualify these holds.
            buy = copy.deepcopy(obs)
            buy['phase'] = 'buy'
            obs['map_id'] = buy['map_id'] = world.map['id']
            buy['me'].update({k: getattr(state, k) for k in (
                'x','y','z','vx','vy','vz','yaw','pitch','grounded','crouch','movement_mode','ladder_id')})
            for tick in range(start_tick - 30, start_tick, 3):
                buy['match_tick'] = buy['round_tick'] = tick
                action = policy.act(copy.deepcopy(buy))
                from coach.gate_fps import action_error
                problem = action_error(action)
                if problem:
                    raise ValueError('Invalid CT opening buy action: '+problem)
                for k in range(3):
                    world.mover.step(state, action, speed, world.physics, tick=tick - start_tick + 30 + k)
                buy['me'].update({k: getattr(state, k) for k in (
                    'x','y','z','vx','vy','vz','yaw','pitch','grounded','crouch','movement_mode','ladder_id')})
                buy.pop('map', None)
            obs.pop('map', None)
        if case['mode']=='retake' and case['side']=='CT' and case['origin'] in ('A','B'):
            # A real objective change: preserve pre-plant setup memory, then
            # deliver the other site's planted-bomb observation to normal act.
            warm=copy.deepcopy(obs);warm['bomb']={'state':'held'}
            warm['me'].update({k:getattr(state,k) for k in ('x','y','z','vx','vy','vz','yaw','pitch','grounded')})
            action=policy.act(warm)
            from coach.gate_fps import action_error
            problem=action_error(action)
            if problem:raise ValueError('Invalid setup action: '+problem)
            for k in range(3):world.mover.step(state,action,speed,world.physics,tick=start_tick+k)
            obs.pop('map',None);start_tick+=3;obs['bomb']['fuse_end_tick']=start_tick+case.get('fuse_ticks',2400)
    fuse_ticks=case.get('fuse_ticks',2400) if case['mode']=='retake' else None
    fuse_end=start_tick+fuse_ticks if fuse_ticks is not None else None
    fuse_expired=False
    steps=int(limit/DT)
    if fuse_end is not None:
        steps=min(steps+1,int(MAX_SECONDS/DT))
    for index in range(steps):
        if fuse_end is not None and start_tick+index*3>=fuse_end:
            fuse_expired=True
            break
        before=[state.x,state.y,state.z];old_distance=math.dist(before,case['goal'])
        try:
            if learner:
                if navigator:
                    target=navigator.target(before,grounded=state.grounded)
                else:
                    while waypoint<len(waypoints)-1 and math.dist(before,waypoints[waypoint])<.8:waypoint+=1
                    target=waypoints[waypoint]
                if target!=previous_target:progress=0.
                previous_target=list(target)
                x=world.features(state,target,speed,previous,stalled,progress)
                action_index=int(np.argmax(policy(x[None,:])[0]))
                if navigator:
                    intervention=navigator.recovery_action(state)
                    if intervention is not None:action_index=intervention
                action=env.decode(action_index)
            else:
                obs['round_tick']=obs['match_tick']=start_tick+index*3
                obs['me'].update({k:getattr(state,k) for k in ('x','y','z','vx','vy','vz','yaw','pitch','grounded','crouch','movement_mode','ladder_id')})
                if carrier:obs['bomb']['position']=before
                if encounter is not None and not encounter.observe(obs):
                    break
                action=policy.act(copy.deepcopy(obs));obs.pop('map',None)
                from coach.gate_fps import action_error
                problem=action_error(action)
                if problem or getattr(policy,'_gate_empty_errors',[]):raise ValueError(problem or 'Suppressed policy exception')
                if encounter is not None:
                    encounter.act(action, obs['match_tick'])
            distance=math.dist(before,case['goal']);near=distance<(case['radius']-.5 if case['mode']=='plant' else 2.8)
            task=near and state.grounded and (learner or action.get('use')==('plant' if case['mode']=='plant' else 'defuse'))
            if task and not learner:task=objective_ready(world,state,case,held)
            lock=task and case['mode']!='setup'
            if learner:world.advance(state,action_index,speed,tick=360+index*3)
            else:
                physics_tick = (30 if hold_watch is not None else start_tick) + index * 3
                for k in range(3):world.mover.step(state,action,speed,world.physics,tick=physics_tick+k,objective_locked=lock)
            after=[state.x,state.y,state.z]
            if not np.isfinite(after).all():raise ValueError('Non-finite position')
            progress=(math.dist(before,target)-math.dist(after,target) if learner else
                      old_distance-math.dist(after,case['goal']))
            moved=math.dist(before,after)
            moving=math.hypot(action.get('move_forward',0),action.get('move_right',0))>.2
            stalled=int(moved<.005 and (moving or not learner))
            if navigator:navigator.observe(before,after,grounded=state.grounded)
            final_near=math.dist(after,case['goal'])<(
                .94 if hold_watch is not None else .7 if learner else case['radius']-.5 if case['mode']=='plant' else 2.8)
            if final_near and first_near is None:first_near=(index+1)*DT
            stationary=math.hypot(state.vx,state.vy)<(.5 if hold_watch is not None else .8)
            holding = final_near and stationary
            if hold_watch is not None:
                holding = holding and state.grounded
                settled_position_steps = settled_position_steps + 1 if holding else 0
                if settled_position_steps == 20 and settled_position_s is None:
                    settled_position_s = (index + 1) * DT
                if holding:
                    wx, wy, wz = hold_watch
                    yaw = math.atan2(state.y - wy, wx - state.x)
                    error_yaw = math.atan2(math.sin(state.yaw-yaw), math.cos(state.yaw-yaw))
                    eye = (state.x, state.y, state.z + (.95 if state.crouch else 1.62))
                    holding = abs(error_yaw) < .085 and not geometry.raycast(eye, (wx, wy, wz + 1.18))[0]
            settled=settled+1 if holding else 0
            settled_count = 20 if hold_watch is not None else 10
            if settled>=settled_count and route_arrival is None:route_arrival=(index+1)*DT
            # Learner is measured on settled physical arrival only; objective
            # work is performed exclusively by the agent's actual use commands.
            held=held+1 if task and math.hypot(state.vx,state.vy)<=.1+1e-9 else 0
            max_held=max(held,max_held)
            completed=settled>=settled_count if learner or case['mode']=='setup' else held*DT>=work_s
            arrived=completed or (encounter is not None and arrived)
            # ML has no plant/defuse work. Being inside the much wider site
            # zone must not hide a stall outside its exact-centre endpoint.
            motion.step(state,action,index,objective_work=(not learner and task and stationary) or (final_near and stationary))
            if aim is not None and index%CORNER_AIM_SAMPLE_STEPS==0 and state.grounded and not task and not final_near:
                try:aim.sample(state,(getattr(policy,'MEM',{}) or {}).get('route'))
                except (AttributeError,IndexError,KeyError,TypeError,ValueError) as exc:
                    aim_error=type(exc).__name__+': '+str(exc)[:150]
                    aim=None
            if learner:previous=action_index
            if arrived and (encounter is None or encounter.complete or encounter.contact is None):break
        except Exception as exc:error=type(exc).__name__+': '+str(exc)[:180];break
    elapsed_ticks=index if fuse_expired else index+1
    result=outcome(case,elapsed_ticks*DT,arrived,motion,allowance,[state.x,state.y,state.z],
                   status='measured',first_near_goal_s=first_near,objective_work_s=round(held*DT,3) if not learner else None,
                   fuse_expired=fuse_expired if fuse_end is not None else None,
                   fuse_margin_s=(round(fuse_ticks/60.-elapsed_ticks*DT,3) if fuse_end is not None else None),
                   max_consecutive_objective_work_s=round(max_held*DT,3) if not learner else None,
                   route_arrived=route_arrival is not None,route_arrival_s=route_arrival,
                   objective_completed=bool(arrived) if not learner and case['mode']!='setup' else None,
                   final_waypoint=(target if navigator else waypoints[waypoint]) if learner else None,reset_delta_m=round(reset_delta,3),
                   wall_seconds=round(time.monotonic()-started,6),
                   **({'navigation':navigator.report()} if navigator else {}),
                   **({'corner_aim':aim.report()} if aim is not None else {}),
                   **({'corner_aim_error':aim_error} if aim_error else {}),
                   rotation_memory='setup_then_other_site_planted' if not learner and start_tick==363 else 'fresh_origin',
                   **({'error':error} if error else {}))
    if hold_watch is not None:
        result['hold_readiness'] = {'settled_position_s': settled_position_s}
        if geometry is not None and not error and math.dist((state.x, state.y, state.z), case['goal']) < .94:
            wx, wy, wz = hold_watch
            yaw = math.atan2(state.y - wy, wx - state.x)
            eye = (state.x, state.y, state.z + (.95 if state.crouch else 1.62))
            result['hold_readiness'].update(
                final_yaw_error_deg=round(abs(math.degrees(math.remainder(state.yaw - yaw, 2 * math.pi))), 2),
                final_watch_ray_clear=not geometry.raycast(eye, (wx, wy, wz + 1.18))[0],
            )
    return result


def identity(source=None,book=None,report=None,*,agent_assets=None):
    from coach.fps_context import book_key
    result={'version':VERSION,'engine_archive_sha256':sim.manifest(),
            'evaluator_sha256':hashlib.sha256(Path(__file__).read_bytes()+Path(env.__file__).read_bytes()).hexdigest(),
            'maps':{r['map']['id']:r['map_sha256'] for r in maps.maps()}}
    if report:
        from coach import fps_navigation_assets
        modules=('fps_ml_navigation.py','fps_ml_traversal.py','fps_ml_curriculum.py')
        result.update(model_sha256=report['model_sha256'],generation=report['generation'],
            navigation_implementation_sha256=hashlib.sha256(b''.join(
                Path(__file__).with_name(name).read_bytes() for name in modules)+
                (sim.ROOT/'fps/runtime/nav_geometry.py').read_bytes()+Path(kit_policy.__file__).read_bytes()).hexdigest(),
            navigation_asset_sha256=hashlib.sha256(fps_navigation_assets.asset_bytes()).hexdigest(),
            traversal_cache_sha256=(report.get('navigation_calibration') or {}).get('cache_sha256',{}))
    else:
        from coach.bundle import fps_assets
        if agent_assets is None:agent_assets=fps_assets(source or '')
        result.update(source_sha256=hashlib.sha256((source or '').encode()).hexdigest(),book_sha256=book_key(book or {}),
                      packaged_assets_sha256={name:hashlib.sha256(data).hexdigest() for name,data in agent_assets.items()})
    return result


def path(source=None,book=None,*,learner=False):
    from coach.fps_context import book_key
    name='learner' if learner else 'agent-'+hashlib.sha256(((source or '')+book_key(book or {})).encode()).hexdigest()
    return folder()/(name+'.json')


def measure(source=None,book=None,*,report=None,map_ids=None,case_ids=None,output_dir=None,
            model_path=None,learner_navigation='learned',traversal_cache=None,reset_seed=None,agent_assets=None,
            ct_holds=None):
    """Run actual policies; optional filters/output keep development runs isolated.

    Unfiltered calls retain the normal sixty-case cache. A partial run is never
    saved as a complete diagnostic and cannot replace its planning evidence.
    """
    started=time.monotonic()
    learner=report is not None;key=identity(source,book,report,agent_assets=agent_assets);cases=[]
    if learner_navigation not in ('raw','checked','learned'):raise ValueError('Unknown learner navigation mode')
    if learner:
        key.update(navigation_mode=learner_navigation,arrival_contract='exact_site_0.7m_3d_settled_0.5s_v1')
        if traversal_cache is not None:
            from coach.fps_ml_traversal import cache_digest
            key['traversal_cache_sha256']={mid:cache_digest(cache) for mid,cache in traversal_cache.items()}
    # Freeze the submitted helper/data bytes for every case in this run.
    # A background asset rebuild must not change the treatment halfway through.
    from coach.bundle import fps_assets
    packaged_assets={} if learner else (fps_assets(source or '') if agent_assets is None else dict(agent_assets))
    if not learner and key['packaged_assets_sha256']!={name:hashlib.sha256(data).hexdigest() for name,data in packaged_assets.items()}:
        raise ValueError('Packaged navigation assets changed before measurement')
    map_ids=set(map_ids or ());case_ids=set(case_ids or ())
    filtered=bool(map_ids or case_ids or reset_seed is not None)
    if (filtered or (learner and learner_navigation!='learned')) and output_dir is None:
        raise ValueError('Filtered or experimental diagnostics require an isolated output_dir')
    destination=Path(output_dir) if output_dir is not None else folder()
    progress_path=destination/('learner-progress.json' if learner else 'agent-progress.json')
    records=maps.maps()
    unknown=map_ids-{record['map']['id'] for record in records}
    if unknown:raise ValueError('Unknown public map IDs: '+', '.join(sorted(unknown)))
    if learner:
        model_path=Path(model_path) if model_path is not None else ml_data.STORE/'fps/engine_policy/model.npz'
        if sha(model_path)!=report['model_sha256']:raise ValueError('Whole-map checkpoint identity changed')
        with np.load(model_path,allow_pickle=False) as archive:model={k:archive[k].copy() for k in archive.files}
        policy=lambda x:kit_policy.forward(model,x)
        calibration=report.get('navigation_calibration') or {}
        if learner_navigation=='learned' and traversal_cache is None and calibration.get('cache_paths'):
            from coach.fps_ml_traversal import cache_digest
            traversal_cache={mid:json.loads(Path(cache_path).read_text()) for mid,cache_path in calibration['cache_paths'].items()}
            actual={mid:cache_digest(cache) for mid,cache in traversal_cache.items()}
            if actual!=calibration.get('cache_sha256'):raise ValueError('Traversal calibration changed before measurement')
        if learner_navigation=='learned' and calibration.get('cache_sha256') and not traversal_cache:
            raise ValueError('Missing declared traversal calibration')
    with tempfile.TemporaryDirectory(prefix='fps-whole-map-agent-') as directory:
        for record in records:
            if map_ids and record['map']['id'] not in map_ids:continue
            world=env.World(record)
            selected_cases=scenarios(world.map)
            if reset_seed is not None:selected_cases=varied_resets(world,selected_cases,reset_seed)
            costs=None
            if learner and learner_navigation=='learned':
                from coach import fps_ml_traversal as traversal
                cache=(traversal_cache or {}).get(world.map['id'])
                if cache:
                    cache_identity=cache.get('identity') or {}
                    expected=traversal.identity(world,report['model_sha256'],
                        speed=world.mv.max_speed('m4a1'),max_sim_seconds=cache_identity.get('max_sim_seconds',20.),
                        seed=cache_identity.get('calibration_seed',419))
                    if cache_identity!=expected:raise ValueError('Stale or foreign traversal costs for '+world.map['id'])
                    costs=traversal.cost_provider(cache)
            for case in selected_cases:
                if case_ids and case['id'] not in case_ids:continue
                if ct_holds is not None and case['side']=='CT' and case['mode']=='setup':
                    case = ct_setup_case(case, ct_holds[world.map['id']][case['target']])
                if not learner:
                    from coach.bundle import write_fps_candidate
                    from coach.fps_compare import load
                    selected=copy.deepcopy(book or {});selected.update(default_site=case['target'],expect_site=case['target'])
                    if case['side']=='CT' and case['origin'] in ('A','B'):selected['expect_site']=case['origin']
                    for name,profile in selected.get('map_profiles',{}).items():
                        if world.map['id'].startswith(name):profile.update(default_site=selected['default_site'],expect_site=selected['expect_site'])
                    # Same-size A/B strategy edits in one second can reuse a
                    # timestamp-based .pyc. Each case gets its own import root.
                    case_root=Path(directory)/str(len(cases));case_root.mkdir()
                    write_fps_candidate(case_root,source,selected,assets=packaged_assets);policy=load(case_root,'full_navigation')
                    if policy._comparison_strategy.STRATEGY!=selected:raise ValueError('Loaded scenario strategy differs from requested site')
                    policy.init({'contract_id':'rsi-fps-5.5','seat':0 if case['side']=='T' else 5,'role':0,'seed':419,'weights_dir':str(case_root)})
                try:measured=run_case(world,case,policy,learner=learner,navigation=learner_navigation,traversal_costs=costs)
                except (OSError,ValueError,KeyError,TypeError,RuntimeError) as exc:
                    measured={**{k:v for k,v in case.items() if k!='waypoints'},'status':'measured',
                              'arrived':False,'prompt_completion':False,'error':type(exc).__name__+': '+str(exc)[:180]}
                cases.append(measured)
                save(progress_path,
                     {'phase':'testing','completed_cases':len(cases),'last_case':case['id'],'updated_at':datetime.now(timezone.utc).isoformat()})
    missing=case_ids-{case['id'] for case in cases}
    if missing:raise ValueError('Unmatched scenario IDs: '+', '.join(sorted(missing)))
    if not cases:raise ValueError('No whole-map scenarios selected')
    result={**key,'status':'measured','controller':'ml_with_navigation_planner' if learner else 'agent_act',
            'measured_at':datetime.now(timezone.utc).isoformat(),'cases':cases,'case_count':len(cases),
            'arrivals':sum(c.get('arrived',False) for c in cases),'prompt_completions':sum(c.get('prompt_completion',False) for c in cases),
            'unavailable_cases':sum(c.get('status')=='unavailable' for c in cases),
            'measured_case_count':sum(c.get('status')=='measured' for c in cases),
            'errors':sum(bool(c.get('error')) for c in cases),'may_promote':False,'limits':LIMITS,
            'wall_seconds':round(time.monotonic()-started,6),
            'learner_feature_contract':'local_waypoint_progress_commanded_blockage_v1' if learner else None,
            'navigation_summary':{'replans':sum(c.get('navigation',{}).get('replans',0) for c in cases),
                'recovery_interventions':sum(c.get('navigation',{}).get('recovery_interventions',0) for c in cases),
                'learned_cost_maps':sorted(traversal_cache or {}) if learner and learner_navigation=='learned' else []},
            'route_arrivals':sum(bool(c.get('route_arrived')) for c in cases),
            'objective_completions':sum(c.get('objective_completed') is True for c in cases),
            'route_arrival_definition':('Ten consecutive 20 Hz decisions within 0.7m 3D of the exact site centre and horizontal speed below 0.8m/s; no plant/defuse work.' if learner else
                'Ten consecutive 20 Hz decisions within the scenario destination radius and horizontal speed below 0.8 m/s; distinct from successful plant/defuse work.'),
            'observation_delivery':('Own state, local waypoint and public static geometry features; planner reads matching public geometry only. No opponents or simulator future states.' if learner else
                'Retained AGX public map excluding presentation-only render on first decision only; no simulator geometry objects, actors or future states.'),
            'scenario_book':('Same destination centres/reset poses as agent diagnostics; role affects allowance/timeout only. Learners perform physical arrival without objective actions.' if learner else
                'A/B site fields are set to the requested destination. CT rotations first receive the original setup site, then the other site planted. Remaining strategy settings are preserved.'),
            'allowance_rule':'min(60s, max(8s, 2 × public-graph length / M4 speed + 3s + objective-work allowance)); dwell warning >2s within 0.5m, excluding legitimate stationary objective work',
            'coverage':'Each map: both T/CT, spawn→A/B, A→B, B→A, mid→A/B. Public graph paths are reference hints, not certified corridors.'}
    if filtered:result['selection']={'map_ids':sorted(map_ids),'case_ids':sorted(case_ids),'complete_suite':not bool(map_ids or case_ids),
                                    'reset_seed':reset_seed,'canonical':False}
    if not learner:
        result['corner_aim']={**corner_aim_summary(cases),'sample_interval_s':CORNER_AIM_SAMPLE_STEPS*DT,
            'limits':CORNER_AIM_LIMITS,'by_map':[{'map_id':mid,**corner_aim_summary(rows)}
                for mid in dict.fromkeys(c['map_id'] for c in cases) for rows in [[c for c in cases if c['map_id']==mid]]]}
    result['by_map_side']=[{'map_id':mid,'side':side,'cases':len(rows),
        'arrivals':sum(c.get('arrived',False) for c in rows),
        'route_arrivals':sum(bool(c.get('route_arrived')) for c in rows),
        'objective_completions':sum(c.get('objective_completed') is True for c in rows),
        'prompt_completions':sum(c.get('prompt_completion',False) for c in rows),
        'prolonged_dwell_cases':sum(c.get('longest_dwell_s',0)>2 for c in rows)}
        for mid in key['maps'] for side in ('T','CT')
        for rows in [[c for c in cases if c['map_id']==mid and c['side']==side]] if rows]
    result_path=destination/('learner.json' if learner else 'agent.json') if output_dir is not None else path(source,book,learner=learner)
    save(result_path,result)
    save(progress_path,
         {'phase':'completed','completed_cases':len(cases),'updated_at':result['measured_at']})
    return result


def compare_reports(baseline,candidate):
    """Describe source-matched changes; this never authorizes a release.

    Different controller assets are an intended treatment, so both identities
    remain explicit. Map, evaluator and case reset/goal identities must match.
    """
    old={c['id']:c for c in baseline.get('cases',[])};new={c['id']:c for c in candidate.get('cases',[])}
    identity_keys=('version','engine_archive_sha256','evaluator_sha256','maps','controller','selection')
    if baseline.get('controller','').startswith('ml_'):
        identity_keys+=('model_sha256','arrival_contract')
    case_keys=('map_id','side','origin','target','start','goal','yaw','radius','mode')
    compatible=bool(old and old.keys()==new.keys() and
                    all(baseline.get(k)==candidate.get(k) for k in identity_keys) and
                    all(all(old[k].get(field)==new[k].get(field) for field in case_keys) for k in old))
    if not compatible:
        return {'status':'incompatible','compatible':False,'may_promote':False,
                'reason':'Compare identical evaluator, map geometry, case resets, goals, roles and controller kind.'}
    def summary(rows):
        return {'cases':len(rows),'arrivals':sum(bool(c.get('arrived')) for c in rows),
                'route_arrivals':sum(bool(c.get('route_arrived')) for c in rows),
                'objective_completions':sum(c.get('objective_completed') is True for c in rows),
                'prompt_completions':sum(bool(c.get('prompt_completion')) for c in rows),
                'errors':sum(bool(c.get('error')) for c in rows),
                'blocked_motion_s':round(sum(c.get('blocked_motion_s',0) for c in rows),3),
                'travel_m':round(sum(c.get('travel_m',0) for c in rows),3)}
    def delta(keys):
        a=summary([old[k] for k in keys]);b=summary([new[k] for k in keys])
        result={'baseline':a,'candidate':b,'arrival_change':b['arrivals']-a['arrivals'],
                'route_arrival_change':b['route_arrivals']-a['route_arrivals'],
                'prompt_completion_change':b['prompt_completions']-a['prompt_completions'],
                'lost_cases':[k for k in keys if old[k].get('arrived') and not new[k].get('arrived')],
                'gained_cases':[k for k in keys if new[k].get('arrived') and not old[k].get('arrived')],
                'lost_route_arrivals':[k for k in keys if old[k].get('route_arrived') and not new[k].get('route_arrived')],
                'common_completion_seconds_saved':round(sum(old[k].get('elapsed_s',0)-new[k].get('elapsed_s',0)
                    for k in keys if old[k].get('arrived') and new[k].get('arrived')),3)}
        if any('corner_aim' in data[k] or 'corner_aim_error' in data[k] for data in (old,new) for k in keys):
            matched=[k for k in keys if all(data[k].get('corner_aim',{}).get('eligible_samples') for data in (old,new))]
            result['corner_aim']={'baseline':corner_aim_summary([old[k] for k in keys]),
                'candidate':corner_aim_summary([new[k] for k in keys]),'common_eligible_cases':len(matched),
                'limits':CORNER_AIM_LIMITS}
            if matched:
                a=corner_aim_summary([old[k] for k in matched]);b=corner_aim_summary([new[k] for k in matched])
                result['corner_aim']['common_case_fraction_change']={key:round(b[key]-a[key],4)
                    for key in ('near_obstruction_fraction','clear_route_aim_fraction')}
        return result
    ordered=list(old);result={'status':'measured','compatible':True,'may_promote':False,**delta(ordered),
        'identities':{name:{k:report.get(k) for k in ('source_sha256','book_sha256','packaged_assets_sha256','model_sha256',
                      'navigation_mode','navigation_implementation_sha256','navigation_asset_sha256','traversal_cache_sha256','measured_at','wall_seconds')}
                      for name,report in (('baseline',baseline),('candidate',candidate))},
        'limits':LIMITS,'comparison_note':'Completion includes scenario objective work; physical route arrival is separate. Aggregate travel/no-progress includes failed timeouts and must not be used alone to rank policies.'}
    if baseline.get('controller','').startswith('ml_'):
        result['comparison_note']='Same frozen local ML weights and exact site-centre settled arrival; checked planner recovery interventions are counted explicitly. Development cases are not held-out map coverage. Aggregate travel/time includes failed timeouts.'
    result['by_map']=[{'map_id':mid,**delta([k for k in ordered if old[k]['map_id']==mid])}
                      for mid in dict.fromkeys(old[k]['map_id'] for k in ordered)]
    result['by_map_side']=[{'map_id':mid,'side':side,**delta(keys)}
                          for mid in dict.fromkeys(old[k]['map_id'] for k in ordered) for side in ('T','CT')
                          for keys in [[k for k in ordered if old[k]['map_id']==mid and old[k]['side']==side]] if keys]
    result['cases']=[{'id':k,**{name:{field:row.get(field) for field in ('arrived','route_arrived','objective_completed','prompt_completion',
                    'elapsed_s','route_arrival_s','blocked_motion_s','travel_m','end_distance_m','longest_dwell_s','error','corner_aim','corner_aim_error')}
                    for name,row in (('baseline',old[k]),('candidate',new[k]))}} for k in ordered]
    return result


def evidence(source,book):
    try:
        key=identity(source,book);result=json.loads(path(source,book).read_text())
        if any(result.get(k)!=v for k,v in key.items()):return {'status':'pending','reason':'Whole-map diagnostic identity changed'}
        return result
    except (OSError,ValueError,KeyError,TypeError) as exc:return {'status':'pending','reason':str(exc)[:160]}


def learner_evidence(report):
    try:
        result=json.loads(path(learner=True).read_text());key=identity(report=report)
        key.update(navigation_mode='learned',arrival_contract='exact_site_0.7m_3d_settled_0.5s_v1')
        if any(result.get(k)!=v for k,v in key.items()):return {'status':'pending','reason':'Whole-map tests pending for current checkpoint'}
        return result
    except (OSError,ValueError,KeyError,TypeError):return {'status':'pending','reason':'No completed whole-map checkpoint test'}


def compact(report):
    if report.get('status')!='measured':return report
    rows=sorted(report['cases'],key=lambda c:(bool(c.get('prompt_completion')),bool(c.get('arrived')),-c.get('longest_dwell_s',0)))
    chosen=[]
    for mid in report['maps']:
        worst=next((c for c in rows if c['map_id']==mid),None)
        if worst:chosen.append(worst)
    chosen.extend(c for c in rows if c not in chosen)
    keys=('id','status','mode','arrived','prompt_completion','elapsed_s','allowance_s','longest_dwell_s',
          'blocked_motion_s','end_position','end_distance_m','first_exit15_s','issues','error','reason','corner_aim','corner_aim_error')
    return {**{k:v for k,v in report.items() if k!='cases'},'cases':[{k:c[k] for k in keys if k in c} for c in chosen[:8]],
            'case_sampling':'Up to eight cases, including the worst from each map. Complete results retained locally. Eventual arrival alone is not prompt completion.'}


def ensure(source,book):
    current=evidence(source,book)
    if current.get('status')=='measured':return current
    try:
        if not identity(source,book)['maps']:return {'status':'unavailable','reason':'No retained public map geometry'}
    except (OSError,ValueError,KeyError,TypeError) as exc:return {'status':'unavailable','reason':str(exc)[:160]}
    with tempfile.TemporaryDirectory(prefix='fps-whole-map-request-') as directory:
        request=Path(directory)/'request.json';request.write_text(json.dumps({'source':source,'book':book}))
        try:
            subprocess.run([sys.executable,'-m','coach.fps_full_navigation',str(request)],cwd=sim.ROOT,
                           env={**os.environ,'OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1','VECLIB_MAXIMUM_THREADS':'1'},
                           capture_output=True,text=True,timeout=1200,check=True)
        except (OSError,subprocess.SubprocessError) as exc:return {'status':'unavailable','reason':str(exc)[:200]}
    return evidence(source,book)


if __name__=='__main__':
    try:os.nice(5)
    except OSError:pass
    request=json.loads(Path(sys.argv[1]).read_text())
    if request.get('learner'):
        import fcntl
        with (ml_data.STORE/'engine_train.lock').open('a') as handle:
            fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
            report=json.loads((ml_data.STORE/'fps/engine_policy/report.json').read_text())
            result=measure(report=report)
    else:result=measure(request.get('source'),request.get('book'),report=request.get('report'))
    print(json.dumps({k:result[k] for k in ('controller','case_count','arrivals','prompt_completions','errors')}))
