"""Layered reference navigation; public floor/cover candidates are not native physics."""
from collections import OrderedDict, defaultdict, deque
import hashlib
import json
import math
from pathlib import Path
import numpy as np
from coach.config import ROOT
from coach.fps_training_geometry import Cover, body_overlap

# forward, right, yaw_rate, crouch; reference assumptions, not engine constants.
ACTIONS=((0,0,0,False),(1,0,0,False),(0,1,0,False),(0,-1,0,False),
         (0,0,1,False),(0,0,-1,False),(1,0,.5,False),(1,0,-.5,False),
         (1,0,0,True),(-1,0,0,False),(.707,.707,0,False),(.707,-.707,0,False),
         (0,0,1,True),(0,0,-1,True),(0,0,0,True),(0,1,0,True),(0,-1,0,True))
DT=.05
BODY_RADIUS=.24
BODY_HEIGHT=1.72
MAX_RISE=.6
MAX_DROP=1.
PATCH=[(x,y) for x in range(-3,4) for y in range(-3,4)]
FEATURES=tuple(f'{kind}_{x}_{y}' for x,y in PATCH for kind in ('support','height_delta','body'))+(
    'goal_forward','goal_right','goal_dz','goal_range','waypoint_forward','waypoint_right','waypoint_dz',
    'camera_sin','camera_cos','speed','enemy_visible','visible_enemy_forward','visible_enemy_right',
    'visible_enemy_dz','blocked_last')+tuple(f'previous_{i}' for i in range(len(ACTIONS)))


def angle(x):return math.atan2(math.sin(x),math.cos(x))


class MapWorld:
    def __init__(self,path):
        self.path=Path(path);raw=self.path.read_bytes();self.identity=hashlib.sha256(raw).hexdigest()
        self.name=self.path.stem.removeprefix('fps-').removesuffix('.mapdata');self.data=json.loads(raw)
        self.grid=self.data['walkable_surface_candidates'];self.spacing=float(self.grid['cell_size_m'])
        self.origin=self.grid['origin_xy'];self.cover=Cover(self.data.get('wall_cover_contours') or [])
        supplied={(int(x),int(y),round(float(z),3)) for x,y,z in self.grid['cells']}
        self.free={p for p in supplied if self.cover.clear_body(self.point(p),BODY_RADIUS,1.05)}
        self.cells=sorted(self.free);self.layers=defaultdict(list)
        for p in self.cells:self.layers[p[:2]].append(p)
        self.adjacency={p:[] for p in self.cells};self.reverse={p:[] for p in self.cells}
        for p in self.cells:
            for dx,dy in ((1,0),(-1,0),(0,1),(0,-1)):
                for q in self.layers.get((p[0]+dx,p[1]+dy),()):
                    if -MAX_DROP<=q[2]-p[2]<=MAX_RISE and self.cover.sweep(self.point(p),self.point(q),BODY_RADIUS,1.05):
                        self.adjacency[p].append(q);self.reverse[q].append(p)
        self._distances=OrderedDict()
        self.height_nodes=[p for p in self.cells if any(abs(p[2]-q[2])>.05 for q in self.adjacency[p])]
        self.coverage={'floor_nodes':len(self.cells),'supplied_floor_candidates':len(supplied),
            'stacked_xy_cells':sum(len(v)>1 for v in self.layers.values()),
            'directed_edges':sum(map(len,self.adjacency.values())),
            'height_transition_edges':sum(abs(p[2]-q[2])>.05 for p,qs in self.adjacency.items() for q in qs)}

    def point(self,p):return (self.origin[0]+(p[0]+.5)*self.spacing,self.origin[1]+(p[1]+.5)*self.spacing,p[2])

    def locate(self,point,previous=None):
        xy=(math.floor((point[0]-self.origin[0])/self.spacing),math.floor((point[1]-self.origin[1])/self.spacing))
        options=self.layers.get(xy,())
        if previous is not None:options=[p for p in options if p==previous or p in self.adjacency.get(previous,())]
        return min(options,key=lambda p:abs(p[2]-point[2]),default=None)

    def height_at(self,point,cell):
        center=self.point(cell);options=[]
        for q in self.adjacency[cell]:
            other=self.point(q);dx,dy=other[0]-center[0],other[1]-center[1]
            t=((point[0]-center[0])*dx+(point[1]-center[1])*dy)/(self.spacing*self.spacing)
            if t>0:options.append((t,cell[2]+min(1.,t)*(q[2]-cell[2])))
        return max(options,default=(0.,cell[2]))[1]

    def distances(self,goal):
        if goal not in self._distances:
            if goal not in self.free:raise ValueError('Unknown goal floor')
            distances={goal:0};queue=deque([goal])
            while queue:
                here=queue.popleft()
                for there in self.reverse[here]:
                    if there not in distances:distances[there]=distances[here]+1;queue.append(there)
            self._distances[goal]=distances
            if len(self._distances)>8:self._distances.popitem(last=False)
        self._distances.move_to_end(goal);return self._distances[goal]

    def waypoint(self,duel,goal,distances):
        cell=duel.cells[0]
        if cell==goal:return self.point(goal)
        center=self.point(cell)
        if duel.centering==cell and math.dist(duel.positions[0],center)>.18:return center
        duel.centering=None
        options=[q for q in self.adjacency[cell] if distances.get(q,10**9)<distances.get(cell,10**9)]
        if not options:return duel.positions[0]
        target=self.point(min(options,key=lambda q:(distances[q],math.dist(duel.positions[0],self.point(q)))))
        if not self.cover.sweep(duel.positions[0],target,BODY_RADIUS,BODY_HEIGHT):
            duel.centering=cell;return center
        return target

    def episode(self,rng,parameters):
        for _ in range(60):
            pool=self.height_nodes if self.height_nodes and rng.random()<.5 else self.cells
            if not pool:raise ValueError(f'No clear floor candidates in {self.name}')
            goal=pool[int(rng.integers(len(pool)))];distances=self.distances(goal)
            starts=[p for p,d in distances.items() if 8<=d<=32]
            elevated=[p for p in starts if abs(p[2]-goal[2])>.35]
            if elevated and rng.random()<.5:starts=elevated
            if starts:break
        else:raise ValueError(f'No connected reference routes in {self.name}')
        start=starts[int(rng.integers(len(starts)))];opponents=[p for p in self.cells if math.dist(self.point(p),self.point(start))>4]
        other=opponents[int(rng.integers(len(opponents)))] if opponents else goal
        return LayeredDuel(self,[start,other],parameters['move_speed_mps']*rng.uniform(.85,1.15),
            [rng.uniform(-math.pi,math.pi),rng.uniform(-math.pi,math.pi)]),goal,distances


class LayeredDuel:
    def __init__(self,world,cells,speed=5.,yaws=None):
        self.world=world;self.cells=list(cells);self.positions=[world.point(p) for p in cells]
        self.yaws=list(yaws or [0.,math.pi]);self.speed=float(speed);self.velocities=[0.,0.]
        self.blocked=[False,False];self.last_collisions=['','']
        self.centering=None

    def preview(self,index,action,bodies=True):
        forward,right,turn,crouch=action;yaw=self.yaws[index]+turn*3.*DT
        scale=self.speed*DT*(.55 if crouch else 1.)
        dx=(math.cos(yaw)*forward+math.sin(yaw)*right)*scale
        dy=(-math.sin(yaw)*forward+math.cos(yaw)*right)*scale
        old=self.positions[index];point=(old[0]+dx,old[1]+dy,old[2]);cell=self.world.locate(point,self.cells[index])
        if cell is None:return old,self.cells[index],yaw,'unknown_floor'
        point=(point[0],point[1],self.world.height_at(point,cell));height=1.05 if crouch else BODY_HEIGHT
        if not self.world.cover.sweep(old,point,BODY_RADIUS,height):return old,self.cells[index],yaw,'cover'
        if bodies and (dx or dy) and body_overlap(point,self.positions[1-index],BODY_RADIUS,height):return old,self.cells[index],yaw,'body'
        return point,cell,yaw,''

    def step(self,actions):
        proposals=[self.preview(i,a) for i,a in enumerate(actions)];a,b=proposals
        swept=min(math.dist(tuple(self.positions[0][k]+t*(a[0][k]-self.positions[0][k]) for k in range(2)),
            tuple(self.positions[1][k]+t*(b[0][k]-self.positions[1][k]) for k in range(2))) for t in (0.,.25,.5,.75,1.))
        simultaneous=swept<2*BODY_RADIUS and abs(a[0][2]-b[0][2])<BODY_HEIGHT
        for i,(point,cell,yaw,collision) in enumerate(proposals):
            old=self.positions[i]
            if simultaneous and point!=old:point=old;cell=self.cells[i];collision='body'
            self.velocities[i]=math.dist(point[:2],old[:2])/DT
            self.positions[i]=point;self.cells[i]=cell;self.yaws[i]=angle(yaw)
            self.blocked[i]=bool(collision);self.last_collisions[i]=collision
        return {'visible':self.visible(),'collisions':list(self.last_collisions)}

    def visible(self):
        a,b=self.positions;bearing=math.atan2(-(b[1]-a[1]),b[0]-a[0])
        return abs(angle(bearing-self.yaws[0]))<math.pi/3 and self.world.cover.visible((a[0],a[1],a[2]+1.62),(b[0],b[1],b[2]+1.18))


def mask(world,duel,goal):
    # Public geometry is known. Hidden actors cannot become an oracle mask.
    legal=np.asarray([not duel.preview(0,a,bodies=duel.visible())[3] for a in ACTIONS])
    legal[0]=duel.cells[0]==goal or not any(legal[i] for i,a in enumerate(ACTIONS) if a[0] or a[1])
    return legal


def teacher(world,duel,goal,distances):
    waypoint=world.waypoint(duel,goal,distances);old=duel.positions[0]
    bearing=math.atan2(-(waypoint[1]-old[1]),waypoint[0]-old[0]);visible=duel.visible()
    if math.dist(old,world.point(goal))<.45:return np.eye(len(ACTIONS),dtype=np.float32)[0]
    values=[]
    for action in ACTIONS:
        point,_,yaw,collision=duel.preview(0,action,bodies=visible)
        progress=math.dist(old,waypoint)-math.dist(point,waypoint);facing=abs(angle(bearing-yaw))
        rear=(action[0]<0 or abs(action[1])>.1) and facing>math.pi/2
        values.append(8*progress-.7*facing-2*rear-4*bool(collision)-.03*action[3])
    index=int(np.argmax(np.where(mask(world,duel,goal),values,-np.inf)))
    return np.eye(len(ACTIONS),dtype=np.float32)[index]


def features(world,duel,goal,visible,previous):
    cell=duel.cells[0];me=duel.positions[0];yaw=duel.yaws[0];patch=[]
    for x,y in PATCH:
        layers=world.layers.get((cell[0]+x,cell[1]+y),())
        floor=min(layers,key=lambda q:abs(q[2]-cell[2]),default=None);delta=floor[2]-cell[2] if floor else 0.
        body=bool(visible and floor and body_overlap(world.point(floor),duel.positions[1]))
        patch.extend((float(floor is not None),max(-1.,min(1.,delta/3)),float(body)))
    def relative(point):
        dx,dy,dz=(point[i]-me[i] for i in range(3))
        return ((math.cos(yaw)*dx-math.sin(yaw)*dy)/16,(math.sin(yaw)*dx+math.cos(yaw)*dy)/16,dz/4)
    target=relative(world.point(goal));waypoint=relative(world.waypoint(duel,goal,world.distances(goal)))
    enemy=relative(duel.positions[1]) if visible else (0.,0.,0.)
    values=patch+list(target)+[min(math.dist(me,world.point(goal))/64,2)]+list(waypoint)+[
        math.sin(yaw),math.cos(yaw),duel.velocities[0]/6,float(visible),*enemy,float(duel.blocked[0])]
    return np.asarray(values+[float(previous==i) for i in range(len(ACTIONS))],dtype=np.float32)


def step(world,duel,actions):return duel.step(actions)


def rollouts(world,parameters,seed,episodes=32,horizon=320,policy=None,record=False,episode_offset=0,map_index=0):
    rng=np.random.default_rng(seed);keys=('x','target','action','reward','next_x','done','episode','priority','map_index')
    data={k:[] for k in keys};success=steps_total=stalls=exposure=rear=height=body=wall=0;returns=[]
    for episode in range(episodes):
        duel,goal,distances=world.episode(rng,parameters);previous=0;reward_sum=0.;arrived=False
        for tick in range(horizon):
            visible=duel.visible();x=features(world,duel,goal,visible,previous);target=teacher(world,duel,goal,distances)
            if policy is None:action=int(np.argmax(target))
            else:
                logits=np.asarray(policy(x[None,:]))[0]
                if logits.shape!=(len(ACTIONS),) or not np.isfinite(logits).all():raise ValueError('Invalid layered navigation policy')
                action=int(np.argmax(np.where(mask(world,duel,goal),logits,-np.inf)))
            old=duel.positions[0];old_distance=distances.get(duel.cells[0],10**6)
            result=step(world,duel,[ACTIONS[action],ACTIONS[0]])
            new=duel.positions[0];arrived=math.dist(new,world.point(goal))<.45
            progress=(old_distance-distances.get(duel.cells[0],10**6))*world.spacing
            progress+=min(world.spacing,math.dist(old,world.point(goal))-math.dist(new,world.point(goal)))*.1
            moved=math.dist(old[:2],new[:2]);backward=moved>.001 and (
                math.cos(duel.yaws[0])*(new[0]-old[0])-math.sin(duel.yaws[0])*(new[1]-old[1]))/moved<-.25
            stalled=duel.blocked[0];collision=result['collisions'][0]
            reward=float(progress-.01-stalled-.15*backward+5.*arrived)
            reward_sum+=reward;stalls+=stalled;exposure+=visible;rear+=backward
            height+=abs(new[2]-old[2])>.05;body+=collision=='body';wall+=collision in ('cover','unknown_floor');steps_total+=1
            done=arrived or tick==horizon-1
            if record:
                values=(x,target,action,reward,features(world,duel,goal,duel.visible(),action),done,
                    episode_offset+episode,1.+3.*(target[action]==0)+2.*stalled+2.*backward,map_index)
                for key,value in zip(keys,values):data[key].append(value)
            previous=action
            if done:break
        success+=arrived;returns.append(reward_sum)
    arrays={k:np.asarray(v,dtype=np.float32 if k in ('x','target','reward','next_x','priority') else np.int64) for k,v in data.items()} if record else None
    return {'map':world.name,'episodes':episodes,'arrivals':int(success),'arrival_rate':success/episodes,
        'mean_return':float(np.mean(returns)),'mean_steps':steps_total/episodes,'stationary_steps':int(stalls),
        'visible_fraction':exposure/max(1,steps_total),'rear_facing_travel_seconds':rear*DT,
        'height_transition_steps':int(height),'body_collision_attempts':int(body),'wall_or_unknown_floor_attempts':int(wall)},arrays


def maps():return [MapWorld(p) for p in sorted((ROOT/'fps/agx-fps-kit/data').glob('fps-*.mapdata.json'))]
