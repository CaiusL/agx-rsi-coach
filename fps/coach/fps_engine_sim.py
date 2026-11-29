"""Optional diagnostics using the user-supplied fpssim and hash-verified meshes.

The engine stays in ignored local state. Its geometry can match AGX exactly;
the supplied referee reimplementation still needs independent validation.
"""
import copy
import hashlib
import importlib
import json
import math
from pathlib import Path
import sys

from coach.config import ROOT
from coach.public_match_data import rows, sha, save

ENGINE = ROOT / 'state/simulators/fpssim-release'
DATA = ROOT / 'state/simulators/fpssim-data'
MESH_CACHE = DATA / 'meshcache'
_loaded_archive = None
LIMITS = ('User-supplied independent referee reimplementation. Triangle geometry is checked against the '
          'exact AGX public static export; custom maps use published analytic boxes/ramps, with visible-world trim unmodelled. '
          'Recorded-input alignment measures one-decision movement error. '
          'Route probes omit opponents, combat, live sound and dynamic player collisions; they measure '
          'physical traversal under this simulator, not match kills or wins. Penetration materials are not loaded.')


def install_archive(path):
    """Install the supplied source archive as local data; execute no archive code."""
    import tarfile
    import tempfile
    import uuid
    package_sha=sha(Path(path));ENGINE.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='fpssim-install-',dir=ENGINE.parent) as folder:
        target=Path(folder)/'fpssim-release';target.mkdir();files=[];seen=set()
        with tarfile.open(path,'r:gz') as archive:
            for member in archive.getmembers():
                parts=Path(member.name).parts
                if (not parts or parts[0]!='fpssim-release' or '..' in parts or
                        not (member.isdir() or member.isfile())):
                    raise ValueError('Unsupported simulator archive member: '+member.name)
                destination=target.joinpath(*parts[1:])
                if member.isdir():destination.mkdir(parents=True,exist_ok=True);continue
                if destination.name=='install-manifest.json':raise ValueError('Archive cannot supply its own install manifest')
                if destination in seen:raise ValueError('Duplicate simulator archive file: '+member.name)
                seen.add(destination)
                content=archive.extractfile(member).read();destination.parent.mkdir(parents=True,exist_ok=True)
                destination.write_bytes(content);files.append({'path':str(destination.relative_to(target)),
                    'sha256':hashlib.sha256(content).hexdigest()})
        for required in ('fpssim/movement.py','fpssim/meshmove.py','fpssim/collision.py','NOTICE'):
            if not (target/required).is_file():raise ValueError('Simulator archive is missing '+required)
        (target/'install-manifest.json').write_text(json.dumps({'archive_sha256':package_sha,'files':files},indent=2)+'\n')
        previous=None
        if ENGINE.exists():
            previous=ENGINE.with_name(ENGINE.name+'.previous-'+uuid.uuid4().hex[:8]);ENGINE.rename(previous)
        try:target.rename(ENGINE)
        except OSError:
            if previous:previous.rename(ENGINE)
            raise
    return {'status':'installed','engine_archive_sha256':package_sha,'path':str(ENGINE),'files':len(files)}


def manifest():
    data=json.loads((ENGINE/'install-manifest.json').read_text())
    for item in data['files']:
        path=ENGINE/item['path']
        if not path.resolve().is_relative_to(ENGINE.resolve()) or sha(path)!=item['sha256']:
            raise ValueError('Installed simulator source changed; reinstall or explicitly review its manifest')
    return data['archive_sha256']


def reference(focus):
    """Use the same verified static export as the current map-awareness report."""
    from coach.map_awareness import load_nav
    public=focus.get('public_analysis') or {}
    if public.get('status')!='verified' or public.get('match_id')!=focus.get('match_id') or public.get('seat')!=focus.get('seat'):
        raise ValueError('Waiting for verified public data for this match and seat')
    m=load_nav(public,focus)
    engine_sha=manifest()
    if m.get('boxes'):
        return m,None,engine_sha
    collisions=m.get('collision') or []
    if len(collisions)!=1:raise ValueError('Exact single-mesh movement is available only for matching triangle maps')
    col=collisions[0];meta=col['positions'];name=Path(meta['path']).name
    if name!=meta['path']:raise ValueError('Unexpected collision asset path')
    path=DATA/'assets'/name
    if sha(path)!=meta['sha256']:raise ValueError('Collision mesh checksum does not match AGX')
    if path.stat().st_size!=meta['triangles']*9*4:raise ValueError('Collision triangle count mismatch')
    return m,path,engine_sha


def identity(focus):
    try:
        m,path,engine_sha=reference(focus)
        return {'status':'ready','map_id':m['id'],
                'geometry_kind':'verified_triangle_mesh' if path else 'public_analytic_boxes',
                'mesh_sha256':m['collision'][0]['positions']['sha256'] if path else None,
                'triangles':m['collision'][0]['positions']['triangles'] if path else None,
                'box_count':len(m.get('boxes') or []),'engine_archive_sha256':engine_sha,
                'static_sha256':focus['public_analysis']['source_files']['static']['sha256'],
                'adapter_sha256':sha(Path(__file__)),
                'mesh_path':str(path) if path else None,'physics_hz':60,'decision_hz':20,'limits':LIMITS}
    except (OSError,ValueError,KeyError,TypeError) as exc:
        return {'status':'unavailable','reason':str(exc)[:240],'limits':LIMITS}


def runtime(focus):
    m,_,_=reference(focus)
    return runtime_map(m)


def runtime_map(m):
    """Load a retained public map for diagnostics or simulation learning."""
    global _loaded_archive
    engine_sha=manifest();path=None
    if not m.get('boxes'):
        collisions=m.get('collision') or []
        if len(collisions)!=1:raise ValueError('Exact triangle map required')
        positions=collisions[0]['positions'];name=Path(positions['path']).name
        if name!=positions['path']:raise ValueError('Unexpected collision asset path')
        path=DATA/'assets'/name
        if sha(path)!=positions['sha256'] or path.stat().st_size!=positions['triangles']*36:
            raise ValueError('Collision mesh does not match the retained public map')
    if _loaded_archive is not None and _loaded_archive!=engine_sha:
        raise RuntimeError('Simulator installation changed; restart this diagnostic worker')
    sys.path.insert(0,str(ENGINE))
    movement=importlib.import_module('fpssim.movement')
    meshmove=importlib.import_module('fpssim.meshmove')
    if any(not Path(module.__file__).resolve().is_relative_to(ENGINE.resolve()) for module in (movement,meshmove)):
        raise RuntimeError('A different fpssim package is already loaded; restart this diagnostic worker')
    _loaded_archive=engine_sha
    cache=MESH_CACHE;cache.mkdir(parents=True,exist_ok=True)
    if path:
        col=m['collision'][0]
        world=meshmove.MeshWorld(str(path),col['basis'],col['offset'],ladders=m.get('ladders',[]),
                                vertical=m.get('vertical_rules'),cache_dir=str(cache))
        return m,movement,meshmove.MeshMover(),world
    collision=importlib.import_module('fpssim.collision')
    return m,movement,movement.Mover(),collision.make_world(m)


def player(movement,me,frame=None):
    frame=frame or {}
    names=('x','y','z','vx','vy','vz','yaw','pitch','crouch','grounded','alive','movement_mode','ladder_id')
    state=movement.PlayerState(**{key:me[key] for key in names if key in me})
    state.last_jump=bool(frame.get('last_jump',False))
    state.jump_buffer=float(frame.get('jump_buffer_remaining',0))
    return state


def _path(kind,source=None,book=None):
    from coach.fps_context import book_key
    suffix=''
    if kind=='navigation':
        suffix='-'+hashlib.sha256(((source or '')+book_key(book or {})).encode()).hexdigest()
    return ROOT/'state/awareness/fps-engine'/(kind+suffix+'.json')


def calibrate(focus,maximum=256):
    """Teacher-force actual applied actions over three physics ticks; no fitting."""
    # Caller supplies the identity-verified trace already attached to this match.
    trace=focus.get('training') or {}
    if type(maximum) is not int or maximum<2:raise ValueError('At least two calibration samples required')
    if (trace.get('status')!='verified' or trace.get('match_id')!=focus['match_id'] or
            trace.get('seat')!=focus['seat']):raise ValueError('Verified own-seat trace required')
    from coach.training import paths, summarize
    raw,_=paths('fps',focus['match_id'],focus['seat'])
    if summarize(raw,'fps',focus['match_id'],focus['seat'])['sha256']!=trace['sha256']:
        raise ValueError('Training decision-stream checksum mismatch')
    m,mv,mover,world=runtime(focus);pairs=[];previous=None
    for row in rows(raw):
        obs=row.get('observation')
        if not isinstance(obs,dict):continue
        if previous:
            before=previous['observation'];a=before.get('me') or {};b=obs.get('me') or {}
            if (before.get('phase')==obs.get('phase')=='live' and a.get('alive') and b.get('alive') and
                    before.get('round_index')==obs.get('round_index') and
                    obs.get('match_tick',0)-before.get('match_tick',0)==3 and before['match_tick']%90==0):
                pairs.append((previous,row))
        previous=row
    # Spread the bounded sample across the whole match, including later rounds.
    if len(pairs)>maximum:pairs=[pairs[int(i*(len(pairs)-1)/(maximum-1))] for i in range(maximum)]
    ticks={r['observation']['match_tick'] for pair in pairs for r in pair}
    frames_path=ROOT/'state/recordings/fps'/focus['match_id']/'frames.download'
    frame_meta=((focus.get('public_analysis') or {}).get('source_files') or {}).get('frames') or {}
    if sha(frames_path)!=frame_meta.get('sha256'):raise ValueError('Public frames checksum mismatch')
    frames={r.get('match_tick',r.get('tick')):r for r in rows(frames_path) if r.get('match_tick',r.get('tick')) in ticks}
    errors=[];skip={};examples=[];categories={}
    for before,after in pairs:
        obs=before['observation'];target=after['observation']['me'];me=obs['me'];tick=obs['match_tick']
        frame=frames.get(tick);next_frame=frames.get(tick+3)
        own=next((p for p in (frame or {}).get('players',[]) if p.get('seat',p.get('id'))==focus['seat']),None)
        reason=None
        if not own or not next_frame:reason='missing_public_frame'
        elif math.dist([own[k] for k in ('x','y','z')],[me[k] for k in ('x','y','z')])>1e-4:reason='frame_trace_disagreement'
        elif own.get('objective_locked') or me.get('movement_mode')=='ladder':reason='objective_or_ladder'
        elif any(p.get('alive') and p.get('seat',p.get('id'))!=focus['seat'] and
                 math.dist([p[k] for k in ('x','y','z')],[q[k] for k in ('x','y','z')])<1.4
                 for frame_row,q in ((frame,me),(next_frame,target)) for p in frame_row.get('players',[])):
            reason='player_contact_possible'
        weapons=me.get('weapons') or [];slot=me.get('active_slot',0)
        weapon=weapons[slot] if type(slot) is int and 0<=slot<len(weapons) else None
        if not weapon:reason=reason or 'unknown_active_weapon'
        if reason:skip[reason]=skip.get(reason,0)+1;continue
        state=player(mv,me,own);action=before.get('applied_action') or before.get('action') or {}
        speed=mv.max_speed(weapon['id'],me.get('zoom_level',0),mover.p)
        for k in range(3):mover.step(state,action,speed,world,tick=tick+k)
        error=math.dist([state.x,state.y,state.z],[target[k] for k in ('x','y','z')]);errors.append(error)
        kind='air_or_jump' if not me.get('grounded') or action.get('jump') else 'crouched' if action.get('crouch') or action.get('duck') else 'ground'
        categories.setdefault(kind,[]).append(error)
        if error>.1 and len(examples)<5:examples.append({'tick':tick,'error_m':round(error,4),'category':kind,'action':action})
    def stats(values):
        ordered=sorted(values)
        return {'samples':len(values),'p50_error_m':ordered[len(ordered)//2] if ordered else None,
                'p90_error_m':ordered[int((len(ordered)-1)*.9)] if ordered else None,
                'within_1cm':sum(v<.01 for v in values),'within_10cm':sum(v<.1 for v in values)}
    result={'status':'measured','source_match_id':focus['match_id'],'seat':focus['seat'],
            'training_sha256':trace['sha256'],'frames_sha256':frame_meta['sha256'],**identity(focus),
            'status':'measured','alignment':stats(errors),'categories':{k:stats(v) for k,v in categories.items()},
            'skipped':skip,'examples':examples,'sampling':'Up to 256 evenly distributed decision blocks, no parameter fitting; possible player contacts and ladders excluded.'}
    save(_path('calibration'),result);return result


def probe(focus,source,book,limit=1200):
    """Run normal policy entrypoints on verified 3D movement, never hidden actors."""
    import tempfile
    from coach.bundle import write_fps_candidate
    from coach.fps_compare import load
    from coach.fps_tactics import base_observation
    from coach.gate_fps import action_error
    from coach.fps_context import book_key
    m,mv,mover,world=runtime(focus);cases=[]
    with tempfile.TemporaryDirectory(prefix='fps-engine-route-') as folder:
        root=Path(folder);write_fps_candidate(root,source,book)
        for side in ('T','CT'):
            starts=(m.get('spawns') or {}).get(side) or []
            if not starts:continue
            for site in m.get('sites',[]):
                policy=load(root,'engine_route');policy.init({'contract_id':'rsi-fps-5.5','seat':0,'role':0,'seed':1,'weights_dir':folder})
                position=starts[0]['position'];goal=site['center'];obs=base_observation('defend')
                obs['map']={k:copy.deepcopy(m[k]) for k in ('id','bounds','sites','spawns','nav','ladders') if k in m}
                obs['me'].update(x=position[0],y=position[1],z=position[2],yaw=starts[0].get('yaw',0))
                obs['bomb']={'state':'planted','position':goal,'site':site['id'],'fuse_end_tick':12000}
                state=player(mv,obs['me']);arrived=False;error=None;travel=0.;stalls=jumps=turns=0;samples=[]
                for index in range(limit):
                    tick=1200+index*3;obs['round_tick']=obs['match_tick']=tick
                    obs['me'].update({k:getattr(state,k) for k in ('x','y','z','vx','vy','vz','yaw','pitch','grounded','crouch','movement_mode','ladder_id')})
                    try:
                        action=policy.act(copy.deepcopy(obs));problem=action_error(action)
                        if problem or getattr(policy,'_gate_empty_errors',[]):raise ValueError(problem or 'Suppressed policy exception')
                        before=[state.x,state.y,state.z]
                        lock=action.get('use')=='defuse' and math.dist(before,goal)<=2.8
                        for k in range(3):mover.step(state,action,mv.max_speed('m4a1'),world,tick=tick+k,objective_locked=lock)
                    except Exception as exc:error=type(exc).__name__+': '+str(exc)[:160];break
                    obs.pop('map',None);distance=math.dist(before,[state.x,state.y,state.z]);travel+=distance
                    stalls+=bool(math.hypot(action.get('move_forward',0),action.get('move_right',0))>.25 and distance<.005)
                    jumps+=bool(action.get('jump'));turns+=abs(action.get('yaw_rate',0))*.15
                    if index in (0,199,599,limit-1):
                        memory=getattr(policy,'MEM',{}) or {};samples.append({'step':index+1,'position':[round(v,3) for v in (state.x,state.y,state.z)],
                            'next_waypoint':(memory.get('route') or [None])[0],'action':action})
                    if lock:arrived=True;break
                cases.append({'id':m['id']+':'+side+'_origin:'+site['id'],'arrived':arrived,'steps':index+1,
                    'travel_m':round(travel,3),'end_distance_m':round(math.dist([state.x,state.y,state.z],goal),3),
                    'stationary_motion_decisions':stalls,'jump_requests':jumps,'absolute_camera_turn_rad':round(turns,3),
                    'samples':samples,**({'error':error} if error else {})})
    result={**identity(focus),'status':'measured','source_match_id':focus['match_id'],'seat':focus['seat'],
            'source_sha256':hashlib.sha256(source.encode()).hexdigest(),'book_sha256':book_key(book),
            'cases':cases,'arrived':sum(c['arrived'] for c in cases),'case_count':len(cases),'timeout_steps':limit,
            'scenario':'No-opponent defender-retake transit from public T/CT origins to both sites; fixed M4A1 movement speed and extended fuse isolate navigation.'}
    save(_path('navigation',source,book),result);return result


def evidence(focus,source=None,book=None):
    result=dict(identity(focus))
    if result['status']!='ready':return result
    from coach.fps_context import book_key
    for kind in ('calibration','navigation'):
        try:record=json.loads(_path(kind,source,book).read_text())
        except (OSError,ValueError):continue
        if (record.get('source_match_id')!=focus.get('match_id') or record.get('seat')!=focus.get('seat') or
                any(record.get(k)!=result.get(k) for k in ('mesh_sha256','static_sha256','engine_archive_sha256','adapter_sha256'))):continue
        if kind=='navigation' and (source is None or record.get('source_sha256')!=hashlib.sha256(source.encode()).hexdigest() or
                                    record.get('book_sha256')!=book_key(book or {})):continue
        result[kind]={k:v for k,v in record.items() if k not in ('mesh_path','limits')}
    return result


def ensure(focus,source,book):
    """Refresh diagnostics once per exact local engine/evidence/source identity.

    Called by the isolated improvement worker, never the dashboard refresh loop.
    Failures remain advisory and do not prevent ordinary candidate validation.
    """
    result=evidence(focus,source,book)
    if result['status']!='ready':return result
    errors={}
    for kind,operation in (('calibration',lambda:calibrate(focus)),('navigation',lambda:probe(focus,source,book))):
        if kind in result:continue
        try:operation()
        except (OSError,ValueError,KeyError,TypeError,ImportError,RuntimeError) as exc:
            errors[kind]=type(exc).__name__+': '+str(exc)[:240]
    return {**evidence(focus,source,book),**({'diagnostic_errors':errors} if errors else {})}
