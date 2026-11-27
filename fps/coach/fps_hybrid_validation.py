"""Packaged FPS hybrid-controller interruption and latency acceptance checks.

Fixtures use published own observations and public maps. They test control
priority, not combat outcomes or physical route completion. Latency cases run
in fresh Python processes; all feature/geometry work inside act() is timed.
"""
import argparse
import ast
import copy
import hashlib
import importlib.util
import io
import json
import math
from pathlib import Path, PurePosixPath
import statistics
import subprocess
import sys
import tempfile
import time
import zipfile

VERSION=2
HELPERS=('strategy','nav_geometry','nav_budget','nav_ml')
PROTECTED=('move_forward','move_right','yaw_rate','pitch_rate','fire','reload','jump','crouch','walk',
           'weapon_slot','use','ladder','throw','throw_state','throw_mode','buy')


def validate_archive(path_or_bytes):
    """Preflight exact ZIP bytes against the distributed FPS kit packer.

    Python sources and optional root design.json are UTF-8. Numeric, unpickled
    arrays belong in weights/*.npz. Metadata can be encoded as uint8 arrays;
    arbitrary JSON assets are not admitted. This is local format evidence,
    independent of the platform's eventual admission response.
    """
    import numpy as np
    raw=bytes(path_or_bytes) if isinstance(path_or_bytes,(bytes,bytearray)) else Path(path_or_bytes).read_bytes()
    mib=1024**2;errors=[];files=[];source=weights=tensors=0
    if len(raw)>64*mib:errors.append('ZIP exceeds 64 MiB')
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            names=archive.namelist()
            if 'agent.py' not in names:errors.append('Missing root agent.py')
            if not 1<=len(names)<=64:errors.append('Need 1..64 ZIP entries')
            if len(set(names))!=len(names):errors.append('Duplicate ZIP member names')
            if sum(info.file_size for info in archive.infolist())>128*mib:
                errors.append('Total uncompressed members exceed 128 MiB')
                return {'ok':False,'errors':errors,'archive_sha256':hashlib.sha256(raw).hexdigest(),
                        'archive_bytes':len(raw),'files':[],'basis':'fps/agx-fps-kit/tools/pack.py'}
            for info in archive.infolist():
                name=info.filename;path=PurePosixPath(name)
                safe=not path.is_absolute() and '..' not in path.parts and '\\' not in name and not info.is_dir()
                kind=('source' if len(path.parts)==1 and (name.endswith('.py') or name=='design.json') else
                      'weights' if len(path.parts)==2 and path.parts[0]=='weights' and name.endswith('.npz') else None)
                row={'name':name,'bytes':info.file_size,'kind':kind};files.append(row)
                if not safe or kind is None:
                    errors.append('Unsupported ZIP member: '+name);continue
                content=archive.read(info)
                if kind=='source':
                    source+=len(content)
                    if len(content)>256*1024:errors.append('Source exceeds 256 KiB: '+name)
                    try:content.decode('utf-8')
                    except UnicodeDecodeError:errors.append('Source is not UTF-8: '+name)
                else:
                    weights+=len(content);row['arrays']=[]
                    try:
                        with np.load(io.BytesIO(content),allow_pickle=False) as arrays:
                            if len(arrays.files)>64:errors.append('More than 64 tensors: '+name)
                            for key in arrays.files:
                                array=arrays[key];tensors+=array.nbytes
                                row['arrays'].append({'name':key,'dtype':str(array.dtype),
                                                      'shape':list(array.shape),'bytes':array.nbytes})
                                if array.dtype.kind not in 'biuf' or array.dtype.fields or array.dtype.subdtype:
                                    errors.append('Only plain numeric arrays accepted: '+name+':'+key)
                    except (OSError,ValueError,TypeError,AttributeError,zipfile.BadZipFile) as exc:
                        errors.append('Invalid numeric NPZ '+name+': '+str(exc)[:150])
    except (OSError,ValueError,zipfile.BadZipFile,RuntimeError) as exc:
        errors.append('Invalid ZIP: '+str(exc)[:150])
    if source>mib:errors.append('Source total exceeds 1 MiB')
    if weights>64*mib:errors.append('Weight files exceed 64 MiB')
    if tensors>64*mib:errors.append('Tensor bytes exceed 64 MiB')
    return {'ok':not errors,'errors':errors,'archive_sha256':hashlib.sha256(raw).hexdigest(),
            'archive_bytes':len(raw),'entry_count':len(files),'source_bytes':source,'weights_bytes':weights,
            'tensor_bytes':tensors,'files':files,'basis':'fps/agx-fps-kit/tools/pack.py',
            'limits':{'entries':64,'source_file_bytes':256*1024,'source_total_bytes':mib,
                      'weights_bytes':64*mib,'tensor_bytes':64*mib,'uncompressed_total_bytes':128*mib,
                      'zip_bytes':64*mib,'arrays_per_npz':64}}


def package_identity(folder):
    folder=Path(folder)
    files={str(p.relative_to(folder)):hashlib.sha256(p.read_bytes()).hexdigest()
           for p in sorted(folder.rglob('*')) if p.is_file() and '__pycache__' not in p.parts
           and p.suffix!='.pyc'}
    return {'sha256':hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest(),'files':files}


def _load(folder,name,*,monitor=True):
    """Each actual package keeps its own strategy and imported runtime helpers."""
    folder=Path(folder);old_path=list(sys.path)
    for key in HELPERS:sys.modules.pop(key,None)
    sys.path.insert(0,str(folder))
    try:
        spec=importlib.util.spec_from_file_location('strategy',folder/'strategy.py')
        book=importlib.util.module_from_spec(spec);spec.loader.exec_module(book);sys.modules['strategy']=book
        started=time.perf_counter()
        spec=importlib.util.spec_from_file_location(name,folder/'agent.py')
        agent=importlib.util.module_from_spec(spec);spec.loader.exec_module(agent)
        elapsed=(time.perf_counter()-started)*1000
    finally:sys.path[:]=old_path
    agent._hybrid_strategy=book
    if monitor:
        from coach.gate_fps import monitor_empty_errors
        monitor_empty_errors(agent)
    return agent,elapsed


def _call(agent,observation):
    from coach.gate_fps import action_error
    sys.modules['strategy']=agent._hybrid_strategy
    payload=copy.deepcopy(observation)
    started=time.perf_counter()
    try:
        action=agent.act(payload);error=action_error(action)
    except Exception as exc:action={};error=type(exc).__name__+': '+str(exc)[:200]
    elapsed=(time.perf_counter()-started)*1000
    swallowed=getattr(agent,'_gate_empty_errors',[])
    if swallowed:error=error or 'Suppressed helper exception: '+str(swallowed[-1])[:200]
    return action,error,elapsed


def diagnostics(agent):
    memory=getattr(agent,'MEM',{})
    result={'runtime':copy.deepcopy(memory.get('nav_ml_stats') or {})}
    adapter=memory.get('nav_ml')
    if adapter is not None and callable(getattr(adapter,'report',None)):
        result['adapter']=copy.deepcopy(adapter.report())
    return result


def _applied(stats):return (stats.get('runtime') or {}).get('applied',0)


def _protected_fields(case):
    # Plant/defuse progress is governed by use, stationarity and no firing.
    # A different route's incidental yaw cannot cancel valid objective work.
    if case in ('plant','defuse'):
        return ('use','move_forward','move_right','fire')
    if case=='hold':
        return ('move_forward','move_right','fire','use')
    return PROTECTED


def _control(action,key,active_slot=0):
    """Compare effective controls, including the platform's neutral defaults."""
    value=action.get(key)
    if value is not None:return value
    if key in ('move_forward','move_right','yaw_rate','pitch_rate'):return 0.
    if key in ('fire','reload','jump','crouch','walk'):return False
    if key=='weapon_slot':return active_slot
    if key in ('use','ladder','throw','buy'):return 'none'
    if key=='throw_state':return 'idle'
    if key=='throw_mode':return 'full'
    return None


def protected_action_equal(case,baseline,candidate):
    fields=_protected_fields(case)
    return all(_control(baseline['action'],key,baseline.get('active_slot',0))==
               _control(candidate['action'],key,candidate.get('active_slot',0)) for key in fields)


def observation(public_map,*,side='attack',site=None,tick=1200):
    from coach.fps_tactics import base_observation
    obs=base_observation(side);obs['map']=copy.deepcopy(public_map)
    obs['map'].pop('render',None)
    obs['round_tick']=obs['match_tick']=tick;obs['seat']=0 if side=='attack' else 5
    spawn=(public_map.get('spawns') or {}).get('T' if side=='attack' else 'CT') or []
    pos=spawn[0]['position'] if spawn else (public_map.get('nav') or {}).get('nodes',[{'position':[0,0,0]}])[0]['position']
    obs['me'].update(zip(('x','y','z'),pos));obs['me'].update(vz=0.,crouch=False,movement_mode='walk',ladder_id=None,
        pitch=0.,yaw=(spawn[0].get('yaw',0.) if spawn else 0.),carrying_bomb=side=='attack',has_kit=True)
    obs['bomb']={'state':'carried','carrier_seat':0,'position':list(pos)} if side=='attack' else {'state':'held'}
    return obs


def _enemy(obs):
    me=obs['me'];yaw=me['yaw']
    return {'seat':9 if obs['side']=='attack' else 1,'alive':True,'hp':100.,
            'x':me['x']+10*math.cos(yaw),'y':me['y']-10*math.sin(yaw),'z':me['z'],
            'crouch':False,'parts':['chest']}


def _interrupt(folder,public_map,case_name,*,planning_pending=False):
    agent,_=_load(folder,'hybrid_interrupt_'+case_name)
    side='defend' if case_name in ('defuse','goal_change','hold') else 'attack'
    obs=observation(public_map,side=side)
    agent.init({'contract_id':'rsi-fps-5.5','seat':obs['seat'],'role':0,'seed':419,'weights_dir':str(folder)})
    errors=[]
    # Match the actual wire protocol: one map-bearing first BUY callback,
    # 119 further BUY callbacks, then LIVE. First LIVE is callback 121 and
    # never receives the runtime's one-second first-callback allowance.
    obs['phase']='buy'
    for i in range(120):
        obs['round_tick']=obs['match_tick']=i*3
        _,error,_=_call(agent,obs)
        if error:errors.append(error)
        obs.pop('map',None)
    obs['phase']='live';obs['round_tick']=obs['match_tick']=360
    _,error,_=_call(agent,obs)
    if error:errors.append(error)
    # An asynchronous planner may need more decisions before an established
    # route exists. Test ordinary priority preemption after that precondition;
    # pending-work preemption has separate, explicitly labelled fixtures.
    memory=getattr(agent,'MEM',{});geometry=memory.get('nav_geometry')
    asynchronous=callable(getattr(geometry,'begin_budget',None))
    extra=0
    while asynchronous and not memory.get('route') and extra<120:
        extra+=1;obs['round_tick']=obs['match_tick']=360+extra*3
        _,error,_=_call(agent,obs)
        if error:errors.append(error)
    warmup={'buy_calls':120,'live_calls':1+extra,'map_deliveries':1,
            'asynchronous_planner':asynchronous,'planning_ready':not asynchronous or bool(memory.get('route'))}
    obs['round_tick']+=3;obs['match_tick']+=3
    memory=getattr(agent,'MEM',{});old_goal=copy.deepcopy(memory.get('goal'))
    before=diagnostics(agent);expected_use=None;priority=True
    if case_name=='visible_enemy':obs['visible']=[_enemy(obs)]
    elif case_name=='buy':obs['phase']='buy';obs['me'].update(cash=10000)
    elif case_name=='death':obs['me']['alive']=False
    elif case_name=='hold':
        departure=getattr(agent,'seat_departure_tick',lambda seat:0)(obs['seat'])
        if departure>0:
            # A new round starts at zero while the match clock keeps increasing.
            obs['round_index']+=1;obs['round_tick']=0
        else:
            # Some shipped policies depart immediately. Their zero round tick
            # is travel, not a hold. Exercise their actual defensive setup hold.
            goal=memory.get('goal')
            if goal:obs['me'].update(zip(('x','y','z'),goal))
            obs['me'].update(vx=0.,vy=0.,vz=0.)
    elif case_name=='plant':
        goal=memory.get('goal')
        if not goal:goal=public_map['sites'][0]['center']
        obs['me'].update(zip(('x','y','z'),goal));obs['me'].update(vx=0.,vy=0.,vz=0.)
        obs['bomb']={'state':'carried','carrier_seat':0,'position':list(goal)};expected_use='plant'
    elif case_name=='defuse':
        site=public_map['sites'][0];goal=site['center']
        obs['me'].update(zip(('x','y','z'),goal));obs['me'].update(vx=0.,vy=0.,vz=0.)
        obs['bomb']={'state':'planted','site':site['id'],'position':list(goal),'fuse_end_tick':3612}
        expected_use='defuse'
    elif case_name=='sound_alert':
        obs['sounds']=[{'kind':'footstep','type':'footstep','direction':'left','distance_band':'near'}]
    elif case_name=='damage_alert':obs['me']['hp']=75.
    elif case_name=='last_enemy':
        obs['me']['carrying_bomb']=False;obs['visible']=[_enemy(obs)]
        _,error,_=_call(agent,obs)
        if error:errors.append(error)
        obs['visible']=[];obs['round_tick']+=3;obs['match_tick']+=3
        before=diagnostics(agent)
    elif case_name=='active_peek':
        # Own-memory fixture for an already active peek, never hidden world data.
        memory['peek']={'tick':0,'dir':1.,'key':(0.,0.),'reversals':0,'prev_dir':None}
        memory['peek_done']=False
    elif case_name=='goal_change':
        sites=public_map['sites']
        site=max(sites,key=lambda s:math.dist(s['center'],old_goal)) if old_goal else sites[-1]
        obs['bomb']={'state':'planted','site':site['id'],'position':list(site['center']),'fuse_end_tick':3612}
        expected_goal=list(site['center']);priority=False
    elif case_name=='retained_map':priority=False
    else:raise ValueError('Unknown interruption case: '+case_name)
    pending_before=memory.get('nav_planning_holds',0)
    if planning_pending and asynchronous:
        # Simulate exhausted query allowance on this exact decision through
        # the deployed planner's public resource API. Invalidating an own route
        # plus a small new pose ensures an uncached reconnect is requested;
        # no geometry result or policy output is mocked.
        memory['route']=[];obs['me']['x']+=.31
        token=(obs.get('round_index'),obs['match_tick'])
        geometry.begin_budget(0.,token=token)
    action,error,elapsed=_call(agent,obs)
    if error:errors.append(error)
    after=diagnostics(agent)
    invariants={
        'legal_action':not errors,
        'retained_map_available':bool(getattr(agent,'MEM',{}).get('map')),
        'no_ml_override_during_priority':not priority or _applied(after)<=_applied(before),
        'planning_ready_before_priority':warmup['planning_ready'],
    }
    if planning_pending and asynchronous:
        invariants['pending_path_exercised']=memory.get('nav_planning_holds',0)>pending_before
    if expected_use:
        invariants['objective_request_preserved']=action.get('use')==expected_use
        invariants['objective_stays_stationary']=not action.get('move_forward',0) and not action.get('move_right',0)
    if case_name=='death':invariants['dead_agent_inactive']=not action
    if case_name=='hold':invariants['intentional_hold']=not action.get('move_forward',0) and not action.get('move_right',0)
    if case_name=='goal_change':
        goal=getattr(agent,'MEM',{}).get('goal')
        invariants['new_goal_replaces_old']=bool(goal is not None and math.dist(goal,expected_goal)<.2 and goal!=old_goal)
    return {'case':case_name,'action':action,'invariants':invariants,'errors':errors,
            'before':before,'after':after,'wall_ms':round(elapsed,6),
            'active_slot':obs['me'].get('active_slot',0),'warmup':warmup,
            'pending_resource_fixture':planning_pending}


def _latency_case(folder,public_map,steady_calls):
    agent,import_ms=_load(folder,'hybrid_latency',monitor=False)
    obs=observation(public_map);context={'contract_id':'rsi-fps-5.5','seat':0,'role':0,'seed':419,'weights_dir':str(folder)}
    started=time.perf_counter();agent.init(context);init_ms=(time.perf_counter()-started)*1000
    _,error,first_ms=_call(agent,obs);errors=[error] if error else [];samples=[];obs.pop('map',None)
    for index in range(steady_calls):
        obs['round_tick']=obs['match_tick']=1203+index*3
        _,error,elapsed=_call(agent,obs);samples.append(elapsed)
        if error:errors.append(error)
    ordered=sorted(samples)
    return {'map_id':public_map.get('id'),'import_ms':round(import_ms,6),'init_ms':round(init_ms,6),
        'first_act_ms':round(first_ms,6),'steady_calls':steady_calls,
        'steady_median_ms':round(statistics.median(samples),6),
        'steady_p95_ms':round(ordered[max(0,math.ceil(.95*len(ordered))-1)],6),
        'steady_max_ms':round(max(samples),6),'samples_ms':[round(x,6) for x in samples],
        'errors':errors,'diagnostics':diagnostics(agent)}


def _dependencies(folder):
    found=[]
    for path in sorted(Path(folder).rglob('*.py')):
        for node in ast.walk(ast.parse(path.read_text())):
            names=([node.module or ''] if isinstance(node,ast.ImportFrom) else
                   [a.name for a in node.names] if isinstance(node,ast.Import) else [])
            for name in names:
                if name.split('.')[0] in ('coach','fpssim'):
                    found.append({'file':str(path.relative_to(folder)),'module':name})
    return found


def assessment_fields(report):
    """Keep behavioral compatibility separate from a requested timing target.

    These act-only wall timings omit wire JSON work, and the latency fixture
    starts directly in LIVE. They cannot certify the platform's CPU allowance:
    1s for only the first callback, then 50ms including JSON for callbacks 2+.
    The separate wire/buy-to-live CPU validator owns that budget evidence.
    """
    candidate_latency=[r for r in report['latency'] if r['policy']=='candidate']
    return {
        'functional_ok':bool(all(r['ok'] for r in report['interruptions']) and
            all(r['ok'] for r in report.get('pending_interruptions',[])) and
            all(not r['errors'] for r in candidate_latency) and
            not report['forbidden_runtime_dependencies']['candidate'] and
            all(report['package_inputs_unchanged'].values())),
        'nominal_latency_ok':bool(all(r['within_requested_budget'] for r in candidate_latency)),
    }


def validate_pair(baseline_folder,candidate_folder,*,records=None,latency_repeats=1,steady_calls=30,
                  max_act_ms=None,isolated_latency=True):
    if type(steady_calls) is not int or steady_calls<1 or type(latency_repeats) is not int or latency_repeats<1:
        raise ValueError('Positive integer latency sample counts required')
    if max_act_ms is not None and (not math.isfinite(max_act_ms) or max_act_ms<=0):raise ValueError('Positive act budget required')
    if records is None:
        from coach.fps_engine_maps import maps
        records=maps()
    records=list(records)
    if not records:raise ValueError('Verified public maps required')
    folders={'baseline':Path(baseline_folder).resolve(),'candidate':Path(candidate_folder).resolve()}
    identities={name:package_identity(folder) for name,folder in folders.items()}
    dependencies={name:_dependencies(folder) for name,folder in folders.items()}
    interruptions=[];pending_interruptions=[];latency=[]
    cases=('visible_enemy','buy','death','hold','plant','defuse','sound_alert','damage_alert',
           'last_enemy','active_peek','goal_change','retained_map')
    with tempfile.TemporaryDirectory(prefix='fps-hybrid-validation-') as directory:
        for record in records:
            public_map=record['map']
            for name in cases:
                pair={key:_interrupt(folder,public_map,name) for key,folder in folders.items()}
                old,new=pair['baseline'],pair['candidate']
                protected=name not in ('goal_change','retained_map')
                same=not protected or protected_action_equal(name,old,new)
                # A pre-existing fixture limitation is disclosed, not silently
                # converted into a candidate regression or a successful case.
                failures=[key for key,value in new['invariants'].items() if not value and old['invariants'].get(key,True)]
                interruptions.append({'map_id':public_map.get('id'),'case':name,'baseline':old,'candidate':new,
                    'protected_action_equal':same,'regressions':failures,
                    'ok':not new['errors'] and same and not failures})
            if (folders['candidate']/'nav_budget.py').is_file():
                for name in ('sound_alert','damage_alert','active_peek'):
                    pair={'baseline':_interrupt(folders['baseline'],public_map,name),
                          'candidate':_interrupt(folders['candidate'],public_map,name,planning_pending=True)}
                    old,new=pair['baseline'],pair['candidate'];same=protected_action_equal(name,old,new)
                    failures=[key for key,value in new['invariants'].items() if not value and old['invariants'].get(key,True)]
                    pending_interruptions.append({'map_id':public_map.get('id'),'case':name,'baseline':old,'candidate':new,
                        'protected_action_equal':same,'regressions':failures,'ok':not new['errors'] and same and not failures})
            for name,folder in folders.items():
                for repeat in range(latency_repeats):
                    if isolated_latency:
                        request=Path(directory)/'request.json'
                        request.write_text(json.dumps({'folder':str(folder),'map':public_map,'steady_calls':steady_calls}))
                        done=subprocess.run([sys.executable,'-m','coach.fps_hybrid_validation','--latency-case',str(request)],
                            capture_output=True,text=True,check=True,timeout=120)
                        row=json.loads(done.stdout.splitlines()[-1])
                    else:row=_latency_case(folder,public_map,steady_calls)
                    row.update(policy=name,repeat=repeat)
                    row['within_requested_budget']=(max_act_ms is None or max(row['first_act_ms'],row['steady_max_ms'])<=max_act_ms)
                    latency.append(row)
    unchanged={name:package_identity(folder)==identities[name] for name,folder in folders.items()}
    result={'version':VERSION,'identities':identities,'package_inputs_unchanged':unchanged,
            'forbidden_runtime_dependencies':dependencies,'interruptions':interruptions,
            'pending_interruptions':pending_interruptions,'latency':latency,
            'interruption_protocol':{'buy_calls':120,'first_live_callback':121,'map_delivery':'first BUY only',
                'established_route_precondition':'Incremental planner may finish up to120 further decisions before normal-priority injection',
                'pending_work_cases':'Separate sound/damage/peek fixtures invalidate own route and exhaust query allowance through begin_budget(0, token) before the priority decision.'},
            'latency_protocol':{'fresh_process_per_map_and_repeat':isolated_latency,'decision_hz':20,
                'steady_calls':steady_calls,'max_act_ms':max_act_ms,
                'note':'Import, init and first act separately timed; steady calls use retained public map and static own pose, advancing by three 60Hz ticks. '
                       'Observation copying and fixture setup are outside act timing. All runtime feature/geometry work inside act is included. '
                       'Static poses intentionally exercise stalled-state handling; this is not physical traversal or a match latency distribution.'},
            'limits':'Public-map own-observation interruption fixtures and packaged runtime timing only. Objective actions are requests; '
                     'successful plant/defuse and physical route completion require the separate movement-engine suite. '
                     'No opponents are physically simulated here and no kills/wins are inferred.'}
    result.update(assessment_fields(result));result['ok']=result['functional_ok'] and result['nominal_latency_ok']
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--latency-case',type=Path)
    args=parser.parse_args()
    if not args.latency_case:parser.error('--latency-case request.json required')
    request=json.loads(args.latency_case.read_text())
    print(json.dumps(_latency_case(Path(request['folder']),request['map'],request['steady_calls'])))
