"""Paired navigation responses in a small kinematic approximation, never engine wins."""
import copy
import ast
import hashlib
import math
from pathlib import Path
try:
    from .fps_tactics import base_observation
except ImportError:
    from fps_tactics import base_observation


LIMIT = 240
LIMITATION = ('Synthetic full-height rectangles and axis sliding at 20Hz, chosen 0.3m clearance and 5m/s speed. '
    'No engine mesh, inertia, jumps, enemies, damage or win prediction. Collision geometry is hidden from the policy; '
    'only ordinary map hints and observed own motion are supplied. This does not validate real multilevel traversal.')


def audit(policy,*,cues=False):
    cases=[]
    for rotation in (0.,math.pi/2,-math.pi/2):
        for scale in (1.,1.5):
            for side in (0,-1,1):
                def point(x,y=0.):
                    return [x*math.cos(rotation)+y*math.sin(rotation),-x*math.sin(rotation)+y*math.cos(rotation),0.]
                key=f'{rotation:.3f}:{scale}:{side}'
                obs=base_observation();goal=point(8.*scale);me=obs['me'];me['yaw']=rotation
                obs['map']={'id':'synthetic-navigation-v1',
                    'bounds':{'min':[-20.*scale,-20.*scale,-.25],'max':[20.*scale,20.*scale,8.]},
                    'sites':[{'id':'A','center':goal,'radius':4.}],
                    'nav':{'validated':False,'nodes':[{'id':'0','position':point(0.)},{'id':'1','position':goal}],
                           'edges':[{'from':'0','to':'1','kind':'source-adjacency'}]}}
                obs['bomb']={'state':'planted','position':goal,'site':'A','fuse_end_tick':6000}
                x=y=travel=0.;arrived=False;steps=LIMIT;error=None;samples=[]
                try:
                    source=getattr(policy,'__file__',None)
                    policy.init({'contract_id':'rsi-fps-5.5','seat':0,'role':0,'seed':1,
                        'weights_dir':str(Path(source).parent) if source else ''})
                    for index in range(LIMIT):
                        obs['round_tick']=obs['match_tick']=1200+3*index
                        if cues:
                            obs['sounds']=[{'type':'footstep','direction':'left' if index%30==0 else 'right',
                                'distance_band':'near'}] if index in (0,15,30,45,60,75) else []
                        action=policy.act(copy.deepcopy(obs))
                        if cues:obs.pop('map',None)
                        check=getattr(policy,'_comparison_action_error',None)
                        if not isinstance(action,dict) or (check and check(action)):
                            raise ValueError('Invalid navigation action')
                        values=[action.get(k,0) for k in ('yaw_rate','move_forward','move_right')]
                        if any(type(v) not in (int,float) or not math.isfinite(v) or abs(v)>1 for v in values):
                            raise ValueError('Invalid navigation controls')
                        yaw,forward,right=values;me['yaw']+=yaw*.15
                        speed=2.5 if action.get('crouch') else 5.
                        magnitude=max(1.,math.hypot(forward,right));forward/=magnitude;right/=magnitude
                        vx=speed*(forward*math.cos(me['yaw'])+right*math.sin(me['yaw']))
                        vy=speed*(-forward*math.sin(me['yaw'])+right*math.cos(me['yaw']))
                        nx=x+(vx*math.cos(rotation)-vy*math.sin(rotation))*.05
                        ny=y+(vx*math.sin(rotation)+vy*math.cos(rotation))*.05
                        if side:
                            if min(x,nx)<3.3*scale and max(x,nx)>.7*scale and side*y<1.3*scale:nx=x
                            if side*ny<0:ny=0.
                            if .7*scale<nx<3.3*scale and side*ny<1.3*scale:ny=y
                        before=point(x,y);x,y=nx,ny;position=point(x,y)
                        travel+=math.dist(before,position)
                        me.update(x=position[0],y=position[1],vx=(position[0]-before[0])/.05,vy=(position[1]-before[1])/.05)
                        if index in (0,30,120,LIMIT-1):
                            memory=getattr(policy,'MEM',{})
                            samples.append({'step':index+1,'position_before':before,'position_after':position,
                                'action':{k:action.get(k,0) for k in ('yaw_rate','move_forward','move_right')},
                                'next_waypoint':(memory.get('route') or [None])[0]})
                        if math.dist(position,goal)<=2.8 and math.hypot(me['vx'],me['vy'])<.5 and action.get('use')=='defuse':
                            arrived=True;steps=index+1;break
                except Exception as exc:error=type(exc).__name__+': '+str(exc)[:150]
                cases.append({'id':key,'layout':'clear' if not side else 'blocked_corridor',
                    'rotation':round(rotation,3),'scale':scale,'arrived':arrived,'steps':steps,
                    'travel_m':round(travel,3),'end_distance_m':round(math.dist(point(x,y),goal),3),
                    'controller_samples':samples,
                    **({'error':error} if error else {})})
    return {'cases':cases,'arrived':sum(c['arrived'] for c in cases),
        'arrival_steps':sum(c['steps'] for c in cases),'errors':sum(bool(c.get('error')) for c in cases),
        'blocked_arrival_steps':sum(c['steps'] for c in cases if c['layout']=='blocked_corridor'),
        'timeout_steps':LIMIT,'step_seconds':.05,'coarse_cue_stress':cues,'limits':LIMITATION+
            (' Six legal stereo cues stress camera/navigation interaction during transit; no enemy location is supplied.' if cues else '')}


def compare(before,after):
    old={c['id']:c for c in before['cases']};new={c['id']:c for c in after['cases']}
    lost=[key for key,row in old.items() if row['arrived'] and not new.get(key,{}).get('arrived')]
    delayed=[key for key,row in old.items() if row['arrived'] and new.get(key,{}).get('steps',LIMIT)>row['steps']+3]
    regression=bool(lost or delayed or after['errors'] or old.keys()!=new.keys())
    target_steps={name:sum(c['steps'] for c in result['cases'] if c['layout']=='blocked_corridor')
                  for name,result in (('baseline',before),('candidate',after))}
    gain=bool(not regression and after['arrived']>=before['arrived'] and
              target_steps['candidate']<target_steps['baseline']-2)
    return {'gain':gain,'regression':regression,'lost_cases':lost,'delayed_known_cases':delayed,
        'arrived':{'baseline':before['arrived'],'candidate':after['arrived']},
        'arrival_steps':{'baseline':before['arrival_steps'],'candidate':after['arrival_steps']},
        'blocked_arrival_steps':target_steps,
        'limits':LIMITATION}


def retry_audit(policy):
    """Exercise an existing recovery controller through its normal act caller."""
    names=('recover_navigation','escape_action')
    if not all(hasattr(policy,k) for k in (*names,'MEM')) or not isinstance(policy.MEM,dict):
        return {'applicable':False,'reason':'Different controller representation'}
    try:
        source=Path(policy.__file__).read_text();tree=ast.parse(source)
        bodies={n.name:ast.dump(n) for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names}
        identity=hashlib.sha256(repr(sorted(bodies.items())).encode()).hexdigest()
        rows=[]
        for sign in (-1,1):
            policy.init({'contract_id':'rsi-fps-5.5','seat':0,'role':0,'seed':1,
                         'weights_dir':str(Path(policy.__file__).parent)})
            obs=base_observation();obs['map']['sites'][0]['center']=[20.,0.,0.]
            policy.act(copy.deepcopy(obs));obs.pop('map',None)
            policy.MEM.update(tick=1200,escape_until=1230,escape_flip_tick=1197,
                escape_flipped=False,escape_start_pos=(0.,0.,0.),escape_yaw=sign*math.pi/2,
                progress_anchor=(0.,0.,0.),progress_tick=1180)
            action=policy.act(copy.deepcopy(obs))
            rows.append({'initial_side':sign,'returned_yaw_rate':action.get('yaw_rate',0),
                'retried':bool(policy.MEM.get('escape_flipped')) and action.get('yaw_rate',0)*sign<-.5})
        return {'applicable':True,'helper_identity':identity,'cases':rows,
            'retried_cases':sum(r['retried'] for r in rows),'errors':[],
            'limits':'A controller regression test initializes an already due, stationary escape retry and calls act. '
                'Internal state is a test fixture. It is not a policy observation, a route-success test or a win estimate.'}
    except Exception as exc:
        return {'applicable':False,'errors':[type(exc).__name__+': '+str(exc)[:200]]}


def compare_retry(before,after):
    compatible=bool(before.get('applicable') and after.get('applicable') and
                    before.get('helper_identity')==after.get('helper_identity'))
    return {'compatible':compatible,'baseline':before.get('retried_cases'),
            'candidate':after.get('retried_cases'),
            'gain':compatible and after['retried_cases']>before['retried_cases'] and not after.get('errors'),
            'limits':'Measures caller wiring of the unchanged recovery helpers; ordinary navigation, objective and combat checks remain independent.'}
