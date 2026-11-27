"""Local-waypoint learning on the supplied 60 Hz movement simulator.

Public static geometry supplies rays and route hypotheses. The policy sees own
state, its goal and that public geometry; no actors or simulator futures enter
its features. Physics lookahead is used only by the training teacher.
"""
import copy
import hashlib
import importlib
import json
import math
from pathlib import Path

import numpy as np
from coach import fps_engine_maps,fps_engine_sim

DT=.05
# forward, right, yaw rate, pitch rate, crouch, jump
ACTIONS=((0,0,0,0,False,False),(1,0,0,0,False,False),(0,1,0,0,False,False),
 (0,-1,0,0,False,False),(0,0,1,0,False,False),(0,0,-1,0,False,False),
 (1,0,1,0,False,False),(1,0,-1,0,False,False),(1,0,.5,0,False,False),
 (1,0,-.5,0,False,False),(1,0,0,0,True,False),(1,0,0,0,False,True),
 (.707,.707,0,0,False,False),(.707,-.707,0,0,False,False),(-1,0,0,0,False,False),
 (0,0,0,0,True,False),(0,0,0,.5,False,False),(0,0,0,-.5,False,False),
 (1,0,0,.5,False,False),(1,0,0,-.5,False,False),(1,0,.5,0,False,True),
 (1,0,-.5,0,False,True),(.707,.707,0,0,True,False),(.707,-.707,0,0,True,False),
 (.35,0,0,0,False,False))
ANGLES=tuple(i*math.pi/4 for i in range(8))
FEATURES=('goal_forward','goal_right','goal_up','goal_range','velocity_forward','velocity_right','velocity_up',
          'camera_sin','camera_cos','camera_pitch','grounded','crouch','max_speed','last_stall','last_progress')+tuple(
          f'public_ray_{height}_{i}' for height in ('knee','chest') for i in range(8))+tuple(
          f'floor_{kind}_{i}' for i in range(4) for kind in ('support','height'))+(
          'previous_forward','previous_right','previous_turn','jump_was_pressed')
KEYS=('x','target','action','reward','next_x','done','terminated','truncated','episode','priority','map_index','route_group')


def wrap(x):return math.atan2(math.sin(x),math.cos(x))


def decode(index):
    forward,right,yaw,pitch,crouch,jump=ACTIONS[index]
    return {'move_forward':forward,'move_right':right,'yaw_rate':yaw,'pitch_rate':pitch,'crouch':crouch,'jump':jump}


def route_split(map_id,a,b):
    # Reversed edges and duplicate geometric edges stay in the same partition.
    ends=sorted(tuple(round(float(v),4) for v in p) for p in (a,b))
    key=hashlib.sha256(repr((map_id,ends)).encode()).hexdigest()
    return ('heldout' if int(key[:8],16)%5==0 else 'train'),key


class World:
    def __init__(self,record):
        self.record=record;self.map=record['map'];self.name=self.map['id'].split('-')[0]
        self.identity=record['map_sha256'];_,self.mv,self.mover,self.physics=fps_engine_sim.runtime_map(self.map)
        if self.map.get('boxes'):
            self.geometry=importlib.import_module('fpssim.geometry').MapGeom.from_static(self.map)
        else:
            c=self.map['collision'][0]
            self.geometry=importlib.import_module('fpssim.trimesh').TriMesh(
                str(fps_engine_sim.DATA/'assets'/c['positions']['path']),c['basis'],c['offset'])
        nodes={str(n['id']):n['position'] for n in self.map['nav']['nodes']};self.routes={'train':[],'heldout':[]}
        seen=set();skipped=0
        for edge in self.map['nav'].get('edges',[]):
            a,b=nodes.get(str(edge.get('from'))),nodes.get(str(edge.get('to')))
            if not a or not b or edge.get('kind')=='ladder' or not 2<=math.dist(a,b)<=80 or abs(a[2]-b[2])>2:
                skipped+=1;continue
            split,key=route_split(self.map['id'],a,b)
            direction=(tuple(a),tuple(b))
            if direction in seen:continue
            seen.add(direction);self.routes[split].append((a,b,key))
            if edge.get('kind')=='walk' and (tuple(b),tuple(a)) not in seen:
                seen.add((tuple(b),tuple(a)));self.routes[split].append((b,a,key))
        if not all(self.routes.values()):raise ValueError('Separate training and held-out public segments required: '+self.name)
        self.focus_points=[]
        try:
            audit=json.loads((fps_engine_sim.ROOT/'state/awareness/fps-navigation-audit.json').read_text())
            if audit.get('status')=='verified_replay' and audit.get('map_id')==self.map['id']:
                self.focus_points=list({tuple(round(float(v),3) for v in r['position'])
                    for values in (audit.get('examples') or {}).values() if isinstance(values,list)
                    for r in values if isinstance(r,dict) and len(r.get('position') or [])==3})
        except (OSError,ValueError,TypeError,KeyError):pass
        self.focus_routes=[r for r in self.routes['train'] if any(
            min(math.dist(p,r[0]),math.dist(p,r[1]))<8 for p in self.focus_points)]
        self.coverage={'training_segments':len({r[2] for r in self.routes['train']}),
            'heldout_segments':len({r[2] for r in self.routes['heldout']}),'excluded_edges':skipped,
            'historical_stall_points':len(self.focus_points),'focused_training_segments':len({r[2] for r in self.focus_routes}),
            'geometry_kind':'public_analytic_boxes' if self.map.get('boxes') else 'verified_triangle_mesh'}

    def advance(self,state,index,speed,decisions=1,tick=0):
        action=decode(index)
        for k in range(3*decisions):self.mover.step(state,action,speed,self.physics,tick=tick+k)
        return state

    def episode(self,rng,split):
        choices=self.focus_routes if split=='train' and self.focus_routes and rng.random()<.5 else self.routes[split]
        for _ in range(80):
            a,b,key=choices[int(rng.integers(len(choices)))];length=math.dist(a,b)
            # Local controller curriculum; the public route planner remains separate.
            distance=float(rng.uniform(2,min(10,length)));start_t=float(rng.uniform(0,max(0,1-distance/length)))
            start=np.asarray(a)+(np.asarray(b)-a)*start_t;goal=np.asarray(a)+(np.asarray(b)-a)*(start_t+distance/length)
            state=self.mv.PlayerState(x=float(start[0]),y=float(start[1]),z=float(start[2]),
                                      yaw=float(rng.uniform(-math.pi,math.pi)),pitch=float(rng.uniform(-.35,.35)))
            speed=self.mv.max_speed(('m4a1','mp9','pistol')[int(rng.integers(3))])
            self.advance(state,0,speed,decisions=8)
            # Reject invalid reset geometry, never filter by a policy's success.
            if math.dist(start,[state.x,state.y,state.z])<1.5 and state.grounded:
                return state,goal,speed,key
        raise ValueError('Could not find supported reset geometry: '+self.name)

    def features(self,state,goal,speed,previous,stall=0,progress=0):
        dx,dy,dz=np.asarray(goal)-[state.x,state.y,state.z];c,s=math.cos(state.yaw),math.sin(state.yaw)
        distance=max(.5,math.hypot(dx,dy))
        values=[(dx*c-dy*s)/distance,(dx*s+dy*c)/distance,dz/3,min(math.hypot(dx,dy)/10,2),
                (state.vx*c-state.vy*s)/7,(state.vx*s+state.vy*c)/7,state.vz/8,
                s,c,state.pitch/1.5,float(state.grounded),float(state.crouch),speed/7,float(stall),np.clip(progress,-1,1)]
        for height in (.35,1.3):
            origin=(state.x,state.y,state.z+height)
            for offset in ANGLES:
                angle=state.yaw+offset;end=(state.x+3*math.cos(angle),state.y-3*math.sin(angle),origin[2])
                hit,t,_,_=self.geometry.raycast(origin,end);values.append(float(t) if hit else 1.)
        for offset in ANGLES[::2]:
            angle=state.yaw+offset;x=state.x+.8*math.cos(angle);y=state.y-.8*math.sin(angle)
            hit,t,p,_=self.geometry.raycast((x,y,state.z+.6),(x,y,state.z-2))
            values.extend((float(hit),np.clip((p[2]-state.z)/2,-1,1) if hit else -1.))
        prior=ACTIONS[previous];values.extend((prior[0],prior[1],prior[2],float(prior[5])))
        return np.asarray(values,dtype=np.float32)

    def teacher(self,state,goal,speed,x):
        dx,dy,dz=np.asarray(goal)-[state.x,state.y,state.z];distance=math.hypot(dx,dy)
        bearing=math.atan2(-dy,dx);pitch=math.atan2(dz,max(distance,.1))
        desired=0 if distance<.65 else .35 if distance<1.2 else 1.
        proposals=[]
        for index,(forward,right,yaw,tilt,crouch,jump) in enumerate(ACTIONS):
            heading=state.yaw+yaw*.3
            along=forward*math.cos(heading-bearing)+right*math.sin(heading-bearing)
            rank=along*desired-.3*abs(wrap(heading-bearing))-.15*abs(state.pitch+tilt*.2-pitch)
            rank-=.08*abs(math.hypot(forward,right)-desired)+.02*jump+.01*crouch
            proposals.append((rank,index))
        choices={i for _,i in sorted(proposals,reverse=True)[:2]}
        if x[13] or min(x[15:23])<.3:choices.update((2,3,10,11,20,21))
        if distance<1.2:choices.add(0)
        old_distance=math.dist([state.x,state.y,state.z],goal);scores=[]
        for index in sorted(choices):
            predicted=self.advance(copy.copy(state),index,speed,decisions=2)
            d=math.dist([predicted.x,predicted.y,predicted.z],goal)
            score=3*(old_distance-d)-.08*abs(wrap(bearing-predicted.yaw))-.08*abs(pitch-predicted.pitch)
            score-=.015*ACTIONS[index][5]+.008*ACTIONS[index][4]
            if d<.65:score+=.15*(1-min(1,math.hypot(predicted.vx,predicted.vy)))
            scores.append((score,index))
        target=np.zeros(len(ACTIONS),np.float32);best=max(v for v,_ in scores)
        for value,index in scores:
            if value>=best-.015:target[index]=1
        return target/target.sum()


def rollouts(world,seed,episodes=8,horizon=160,policy=None,record=False,split='train',episode_offset=0,map_index=0):
    if split not in ('train','heldout') or (record and split!='train'):raise ValueError('Held-out routes cannot enter replay')
    rng=np.random.default_rng(seed);data={k:[] for k in KEYS};arrivals=steps=stalls=jumps=heights=rear=0;returns=[];route_ids=set();final_distances=[]
    for episode in range(episodes):
        state,goal,speed,route=world.episode(rng,split);route_ids.add(route);previous=0;stalled=0;progress=0.;total=0.;arrived=False
        for tick in range(horizon):
            x=world.features(state,goal,speed,previous,stalled,progress)
            target=world.teacher(state,goal,speed,x) if record or policy is None else None
            index=int(np.argmax(target if policy is None else policy(x[None,:])[0]))
            if not 0<=index<len(ACTIONS):raise ValueError('Invalid learned movement action')
            before=[state.x,state.y,state.z];old_distance=math.dist(before,goal)
            world.advance(state,index,speed,tick=tick*3)
            after=[state.x,state.y,state.z];progress=old_distance-math.dist(after,goal)
            moving=math.hypot(ACTIONS[index][0],ACTIONS[index][1])>.2
            stalled=int(moving and math.dist(before,after)<.005)
            arrived=math.dist(after,goal)<.7 and math.hypot(state.vx,state.vy)<.8
            backward=moving and ACTIONS[index][0]<0
            reward=float(progress-.005-.1*stalled-.01*backward+5*arrived);total+=reward
            if not np.isfinite(after).all():raise ValueError('Non-finite simulator movement')
            truncated=tick==horizon-1 and not arrived;done=arrived or truncated
            if record:
                values=(x,target,index,reward,world.features(state,goal,speed,index,stalled,progress),done,arrived,truncated,
                        episode_offset+episode,1+2*stalled+2*(target[index]==0)+4*(old_distance<1.5),map_index,int(route[:15],16))
                for key,value in zip(KEYS,values):data[key].append(value)
            steps+=1;stalls+=stalled;jumps+=ACTIONS[index][5];heights+=abs(after[2]-before[2])>.05;rear+=backward
            previous=index
            if done:break
        arrivals+=arrived;returns.append(total);final_distances.append(math.dist([state.x,state.y,state.z],goal))
    arrays={k:np.asarray(v,dtype=np.float32 if k in ('x','target','reward','next_x','priority') else np.int64) for k,v in data.items()} if record else None
    return {'map':world.name,'episodes':episodes,'arrivals':int(arrivals),'arrival_rate':arrivals/episodes,
        'mean_steps':steps/episodes,'mean_return':float(np.mean(returns)),'stationary_steps':stalls,
        'jump_requests':int(jumps),'height_transition_steps':int(heights),'rear_facing_travel_seconds':rear*DT,
        'mean_final_distance_m':float(np.mean(final_distances)),
        'route_split':split,'sampled_route_ids':sorted(route_ids)},arrays


def maps():return [World(record) for record in fps_engine_maps.maps()]
