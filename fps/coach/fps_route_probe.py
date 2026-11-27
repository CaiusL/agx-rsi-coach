"""Ground-level site transit using kit floor candidates, never official physics."""
import copy
import hashlib
import json
import math
from pathlib import Path
import statistics
try:
    from .fps_tactics import base_observation
except ImportError:
    from fps_tactics import base_observation

LIMIT=1200
LIMITS=('Ground-level retake approximation at20Hz using the exact public map/nav and kit floor candidate cells, '
    'axis sliding and chosen0.2m clearance. Movement speed uses an observed own-command envelope. '
    'No inertia, dynamic bodies, enemies, jumps, ladders, higher-floor traversal, damage or predicted kills. '
    'Missing candidate cells are unknown; a timeout is a diagnostic, not proof a real route is impossible. '
    'Both origins are controlled defender-retake scenarios, not a claim about the recorded attacker objective. '
    'One variant reuses observed coarse-cue timing/categories; repeated relative directions are a response stress test, '
    'not reconstructed enemy positions or counterfactual sound physics.')


def prepare(trace):
    maps={};starts={};ratios=[];previous=None;live_starts={};cue_round=None;cues={}
    with Path(trace).open() as stream:
        for line in stream:
            row=json.loads(line);obs=row.get('observation')
            if not isinstance(obs,dict):continue
            me=obs.get('me') or {};side=obs.get('side');m=obs.get('map') or {}
            if m.get('id') and m.get('nav'):maps.setdefault(m['id'],m)
            if side in ('attack','defend') and me.get('alive'):
                starts.setdefault(side,[me.get(k,0) for k in ('x','y','z')])
            if obs.get('phase')=='live' and me.get('alive'):
                index=obs.get('round_index');start=live_starts.setdefault(index,obs['match_tick'])
                if side=='attack' and cue_round is None:cue_round=index
                step=(obs['match_tick']-start)//3
                if index==cue_round and step<400 and len(cues)<128:
                    sounds=[{k:s[k] for k in ('type','direction','distance_band') if k in s}
                            for s in (obs.get('sounds') or obs.get('heard') or []) if isinstance(s,dict)]
                    if sounds:cues[step]=sounds
            if previous and obs.get('phase')=='live' and me.get('grounded') and me.get('alive'):
                action=previous.get('action') or {};before=previous.get('observation') or {}
                norm=math.hypot(action.get('move_forward',0),action.get('move_right',0))
                speed=math.hypot(me.get('vx',0),me.get('vy',0))
                if (norm>.5 and speed>1 and not action.get('jump') and before.get('round_index')==obs.get('round_index') and
                        0<obs.get('match_tick',0)-before.get('match_tick',0)<=12 and 1<speed/norm<12):ratios.append(speed/norm)
            previous=row
    if len(maps)!=1:return {'status':'unavailable','reason':'Expected one public map in the verified trace'}
    m=next(iter(maps.values()));identifier=m['id'];kit=None
    for path in (Path(__file__).resolve().parents[2]/'fps/agx-fps-kit/data').glob('fps-*.mapdata.json'):
        value=json.loads(path.read_text())
        if value.get('map_id')==identifier:kit=value;break
    if not kit:return {'status':'unavailable','reason':'No exact kit map match'}
    if len(ratios)<50:return {'status':'unavailable','reason':'Insufficient own ground-motion calibration'}
    speed=sorted(ratios)[int((len(ratios)-1)*.75)]
    grid=kit['walkable_surface_candidates'];scenarios=[]
    for side,start in starts.items():
        sites=[s for s in m.get('sites',[]) if abs(s['center'][2]-start[2])<.35]
        if not sites:continue
        goal=next((s for s in sites if s['id']=='B'),sites[0])
        free={(int(x),int(y)) for x,y,z in grid['cells'] if abs(z-start[2])<.35}
        scenarios.append({'id':identifier+':'+side+'_origin:'+goal['id'],'origin_role':side,'start':start,
            'goal':goal,'map':m,'free':free,'grid':{k:grid[k] for k in ('cell_size_m','origin_xy')}})
        if side=='attack' and cues:
            scenarios.append({**scenarios[-1],'id':scenarios[-1]['id']+':recorded_coarse_cues','cues':cues})
    return {'status':'ready' if scenarios else 'unavailable','map_id':identifier,'scenarios':scenarios,
        'speed_mps':speed,'speed_samples':len(ratios),'speed_basis':'75th percentile observed ground speed / previous movement-command norm',
        'geometry_sha256':hashlib.sha256(json.dumps([maps,grid],sort_keys=True).encode()).hexdigest()}


def audit(policy,prepared):
    if prepared.get('status')!='ready':return {k:v for k,v in prepared.items() if k!='scenarios'}
    cases=[];speed=prepared['speed_mps']
    for case in prepared['scenarios']:
        obs=base_observation('defend');obs['map']=copy.deepcopy(case['map']);me=obs['me']
        x,y,z=case['start'];goal=case['goal']['center'];me.update(x=x,y=y,z=z,yaw=math.atan2(-(goal[1]-y),goal[0]-x))
        obs['bomb']={'state':'planted','position':goal,'site':case['goal']['id'],'fuse_end_tick':12000}
        origin=case['grid']['origin_xy'];cell=case['grid']['cell_size_m'];free=case['free']
        def clear(a,b):
            for dx,dy in ((0,0),(.2,0),(-.2,0),(0,.2),(0,-.2)):
                if (math.floor((a+dx-origin[0])/cell),math.floor((b+dy-origin[1])/cell)) not in free:return False
            return True
        arrived=False;steps=LIMIT;exit_s=None;error=None;travel=0.;samples=[]
        try:
            if not clear(x,y):raise ValueError('Start is unsupported by this ground-floor approximation')
            policy.init({'contract_id':'rsi-fps-5.5','seat':0,'role':0,'seed':1,
                'weights_dir':str(Path(policy.__file__).parent) if getattr(policy,'__file__',None) else ''})
            for index in range(LIMIT):
                obs['round_tick']=obs['match_tick']=1200+3*index
                obs['sounds']=case.get('cues',{}).get(index,[])
                action=policy.act(copy.deepcopy(obs));check=getattr(policy,'_comparison_action_error',None)
                if not isinstance(action,dict) or (check and check(action)):raise ValueError('Invalid route action')
                yaw,forward,right=[action.get(k,0) for k in ('yaw_rate','move_forward','move_right')]
                if any(type(v) not in (int,float) or not math.isfinite(v) or abs(v)>1 for v in (yaw,forward,right)):raise ValueError('Invalid route controls')
                me['yaw']+=yaw*.15;norm=max(1,math.hypot(forward,right));forward/=norm;right/=norm
                rate=speed*(.5 if action.get('crouch') else 1)
                dx=rate*(forward*math.cos(me['yaw'])+right*math.sin(me['yaw']))*.05
                dy=rate*(-forward*math.sin(me['yaw'])+right*math.cos(me['yaw']))*.05
                nx,ny=x+dx,y+dy
                if not clear(nx,y):nx=x
                if not clear(nx,ny):ny=y
                if not clear(nx,ny):nx,ny=x,y
                travel+=math.hypot(nx-x,ny-y);me.update(x=nx,y=ny,vx=(nx-x)/.05,vy=(ny-y)/.05)
                x,y=nx,ny
                if exit_s is None and math.dist([x,y],case['start'][:2])>15:exit_s=(index+1)*.05
                if index in (0,199,599,LIMIT-1):
                    mem=getattr(policy,'MEM',{});samples.append({'step':index+1,'position':[round(x,3),round(y,3),z],
                        'next_waypoint':(mem.get('route') or [None])[0],'goal':mem.get('goal'),
                        'move':[forward,right],'yaw_rate':yaw})
                if math.dist([x,y,z],goal)<=2.8 and math.hypot(me['vx'],me['vy'])<.5 and action.get('use')=='defuse':
                    arrived=True;steps=index+1;break
        except Exception as exc:error=type(exc).__name__+': '+str(exc)[:150]
        cases.append({'id':case['id'],'origin_role':case['origin_role'],'arrived':arrived,'steps':steps,
            'coarse_cue_events':len(case.get('cues') or {}),
            'first_exit15_s':exit_s,'travel_m':round(travel,3),'end_distance_m':round(math.dist([x,y,z],goal),3),
            'controller_samples':samples,**({'error':error} if error else {})})
    return {'status':'measured','map_id':prepared['map_id'],'geometry_sha256':prepared['geometry_sha256'],
        'speed_mps':prepared['speed_mps'],'speed_samples':prepared['speed_samples'],'speed_basis':prepared['speed_basis'],
        'cases':cases,'arrived':sum(c['arrived'] for c in cases),'arrival_steps':sum(c['steps'] for c in cases),
        'errors':sum(bool(c.get('error')) for c in cases),'timeout_steps':LIMIT,'step_seconds':.05,'limits':LIMITS}


def compare(before,after):
    if before.get('status')!='measured' or after.get('status')!='measured':return {'gain':False,'status':'unavailable'}
    old={c['id']:c for c in before['cases']};new={c['id']:c for c in after['cases']}
    lost=[k for k,c in old.items() if c['arrived'] and not new.get(k,{}).get('arrived')]
    delayed=[k for k,c in old.items() if c['arrived'] and new.get(k,{}).get('steps',LIMIT)>c['steps']+20]
    compatible=(old.keys()==new.keys() and before['geometry_sha256']==after['geometry_sha256'] and before['speed_mps']==after['speed_mps'])
    gain=bool(compatible and not lost and not delayed and not after['errors'] and
        after['arrived']>=before['arrived'] and after['arrival_steps']<before['arrival_steps']-2)
    return {'gain':gain,'compatible':compatible,'lost_cases':lost,'delayed_known_cases':delayed,
        'arrived':{k:r['arrived'] for k,r in (('baseline',before),('candidate',after))},
        'arrival_steps':{k:r['arrival_steps'] for k,r in (('baseline',before),('candidate',after))},'limits':LIMITS}
