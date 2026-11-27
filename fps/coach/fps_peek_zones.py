"""Public map exposure candidates and camera projection for FPS evidence."""
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import uuid

from coach.config import ROOT
from coach.fps_training_geometry import Cover

ASSET='fps_peek_zones.json'
BUNDLE_ASSET='weights/fps_peek_zones.npz'
LIMITS=('Candidate cover boundaries derived from the public one-metre floor/cover approximation. '
        'Cells carry floor height and adjacent blocked directions. They do not establish enemy presence, '
        'native collision or line of sight. Camera projection uses the stated angular envelope. '
        'Unknown floors and maps require fallback; a danger region is not a navigation obstacle.')


def build_map(data, identity):
    grid=data['walkable_surface_candidates'];step=grid['cell_size_m'];origin=grid['origin_xy']
    cover=Cover(data.get('wall_cover_contours') or [])
    cells=[];seen=set()
    for gx,gy,z in grid['cells']:
        key=(gx,gy,round(z,1))
        if key in seen:continue
        seen.add(key)
        p=(origin[0]+(gx+.5)*step,origin[1]+(gy+.5)*step,float(z))
        if not cover.clear_body(p,.18,1.05):continue
        mask=0
        for bit,(dx,dy) in enumerate(((1,0),(-1,0),(0,1),(0,-1))):
            neighbor=(p[0]+dx*step,p[1]+dy*step,p[2])
            if not cover.clear_body(neighbor,.08,1.5):mask|=1<<bit
        if mask:cells.append([round(v,3) for v in p]+[mask])
    return {'map_id':data['map_id'],'geometry_sha256':identity,'cell_size_m':step,
            'cell_columns':['x','y','floor_z','blocked_direction_bits'],
            'blocked_directions':['+x','-x','+y','-y'],
            'potential_body_height_above_floor_m':[.5,1.75],
            'cells':sorted(cells),'landmarks':data.get('landmarks') or [],
            'passages':data.get('passages') or []}


def catalog():
    signature=tuple((str(p),p.stat().st_mtime_ns,p.stat().st_size)
                    for p in sorted((ROOT/'fps/agx-fps-kit/data').glob('fps-*.mapdata.json')))
    return _catalog(signature)


@lru_cache(maxsize=1)
def _catalog(signature):
    maps={}
    for name,_,_ in signature:
        path=Path(name)
        raw=path.read_bytes();data=json.loads(raw)
        maps[data['map_id']]=build_map(data,hashlib.sha256(raw).hexdigest())
    return {'schema':1,'limits':LIMITS,'maps':maps}


def asset_bytes():
    return json.dumps(catalog(),sort_keys=True,separators=(',',':')).encode()


def encode_npz(value=None):
    """AGX permits numeric NPZ weights; standalone JSON assets are rejected."""
    import io
    import numpy as np
    import zipfile
    from coach.bundle import _write
    raw=asset_bytes() if value is None else json.dumps(value,sort_keys=True,separators=(',',':')).encode()
    array=io.BytesIO();np.save(array,np.frombuffer(raw,dtype=np.uint8),allow_pickle=False)
    output=io.BytesIO()
    with zipfile.ZipFile(output,'w') as archive:_write(archive,'json_utf8.npy',array.getvalue())
    return output.getvalue()


def write_catalog(root,value,numeric=False):
    target=Path(root)/(BUNDLE_ASSET if numeric else ASSET);target.parent.mkdir(parents=True,exist_ok=True)
    target.write_bytes(encode_npz(value) if numeric else json.dumps(value).encode())


def migrate_source(source):
    """Migrate only the known data loader; all region-selection logic is retained."""
    if ASSET not in source:return source
    import ast
    import copy
    tree=ast.parse(source)
    function=next((n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='_peek_zone_look'),None)
    if function is None or not any(isinstance(n,ast.Constant) and n.value==ASSET for n in ast.walk(function)):return source
    changes={'path':0,'reader':0}
    class Reader(ast.NodeTransformer):
        def visit_Constant(self,node):
            if node.value==ASSET:changes['path']+=1;return ast.copy_location(ast.Constant(BUNDLE_ASSET),node)
            return node
        def visit_With(self,node):
            pattern="with open(path, 'r') as handle:\n    catalog = json.load(handle)"
            if ast.dump(node,include_attributes=False)==ast.dump(ast.parse(pattern).body[0],include_attributes=False):
                changes['reader']+=1
                return ast.parse("import numpy as np\nwith np.load(path, allow_pickle=False) as catalog_npz:\n    catalog = json.loads(catalog_npz['json_utf8'].tobytes().decode('utf-8'))").body
            return self.generic_visit(node)
    updated=Reader().visit(copy.deepcopy(function))
    if changes!={'path':1,'reader':1}:raise ValueError('Legacy FPS catalog loader requires a source-specific migration')
    lines=source.splitlines(keepends=True)
    lines[function.lineno-1:function.end_lineno]=[ast.unparse(ast.fix_missing_locations(updated))+'\n']
    result=''.join(lines);compile(result,'agent.py','exec');return result


def project(row,me,half_view=math.pi/3,max_range=35.):
    eye=(me['x'],me['y'],me.get('z',0)+(.95 if me.get('crouch') else 1.62))
    yaw=me.get('yaw',0);pitch=me.get('pitch',0);step=row['cell_size_m'];regions=[]
    for index,(x,y,z,mask) in enumerate(row['cells']):
        distance=math.hypot(x-eye[0],y-eye[1])
        if not .5<distance<=max_range:continue
        relative=math.atan2(math.sin(math.atan2(-(y-eye[1]),x-eye[0])-yaw),
                            math.cos(math.atan2(-(y-eye[1]),x-eye[0])-yaw))
        elevation=math.atan2(z+1.1-eye[2],distance)-pitch
        if abs(relative)>half_view or abs(elevation)>math.pi/4:continue
        regions.append({'id':index,'center':[x,y,z],'bounds_xy':[x-step/2,y-step/2,x+step/2,y+step/2],
            'body_z_range':[round(z+.5,3),round(z+1.75,3)],'blocked_direction_bits':mask,
            'distance_m':round(distance,2),'camera_yaw_offset_deg':round(math.degrees(relative),1),
            'camera_pitch_offset_deg':round(math.degrees(elevation),1)})
    return sorted(regions,key=lambda r:r['distance_m'])


def evidence(focus):
    public=focus.get('public_analysis') or {};exact=(public.get('map') or {}).get('id')
    if public.get('status')!='verified' or public.get('match_id')!=focus.get('match_id') or public.get('our_seat')!=focus.get('seat'):
        return {'status':'unavailable'}
    data=catalog();row=data['maps'].get(exact)
    if row is None:return {'status':'unknown_map','map_id':exact,'limits':LIMITS}
    snapshots=[]
    for example in ((focus.get('training') or {}).get('behavior') or {}).get('blocked_examples',[])[:4]:
        p=example.get('position')
        if not p:continue
        # Position-only examples lack the actual camera. Return nearby cells,
        # and keep the directional view unmeasured until an own observation is supplied.
        near=sorted(enumerate(row['cells']),key=lambda item:math.dist(item[1][:3],p))[:12]
        snapshots.append({'step':example.get('step'),'position':p,'camera_status':'own observation required',
                          'nearby_regions':[{'id':i,'center':c[:3],'blocked_direction_bits':c[3]} for i,c in near]})
    report={'status':'public_geometry','map_id':exact,'asset_name':BUNDLE_ASSET,
        'asset_encoding':'Numeric NPZ array json_utf8 (uint8). Load with numpy.load(...,allow_pickle=False), then json.loads(array.tobytes().decode("utf-8")). Standalone JSON files are not admitted in FPS bundles.',
        'asset_example':{'schema':1,'maps':{exact:{'map_id':exact,'cells':row['cells'][:2],
            'cell_columns':row['cell_columns']}}},
        'asset_sha256':hashlib.sha256(asset_bytes()).hexdigest(),
        'maps':[{k:r[k] for k in ('map_id','geometry_sha256','cell_size_m')}|{'regions':len(r['cells'])}
                for r in data['maps'].values()],
        'cell_columns':row['cell_columns'],'blocked_directions':row['blocked_directions'],
        'potential_body_height_above_floor_m':row['potential_body_height_above_floor_m'],
        'stall_regions':snapshots,'limits':LIMITS,
        'runtime_contract':'The catalog is bundled when agent source reads weights/fps_peek_zones.npz. '
            'Load the numeric json_utf8 array with numpy.load(...,allow_pickle=False) relative to context.weights_dir, '
            'then decode its bytes as UTF-8 JSON; select map by observation.map.id exactly. '
            'Project public cells using own yaw/pitch/height, retain a bounded nearby set, and fall back on unknown maps. '
            'The model authors how this informs look direction and recovery. Risk alone must not trigger jumps, '
            'spins, route deletion or stopping. Actual lack of progress and legal threats have separate evidence.'}
    report['control_frame']='Move commands are camera-local. The local navigation fixture applies yaw_rate*0.15 radians before movement at each 0.05s decision. Preserve coherent world-space translation when look yaw changes. Native integration remains an approximation.'
    trace=focus.get('training') or {}
    if trace.get('status')=='verified' and trace.get('match_id')==focus.get('match_id') and trace.get('seat')==focus.get('seat'):
        report['camera_samples']=[{**s,'regions':s['regions'][:12],
            'sampling':'Nearest twelve projected regions; the local camera-zones report retains all regions.'}
            for s in camera_samples(focus,row,report['asset_sha256'])]
    return report


def camera_samples(focus,row,asset_sha):
    from coach import training
    trace=focus['training'];key=[focus['match_id'],focus['seat'],trace['sha256'],asset_sha]
    target=ROOT/'state/awareness/fps-camera-zones.json'
    try:
        old=json.loads(target.read_text())
        if old.get('key')==key:return old['samples']
    except (OSError,ValueError):pass
    raw,_=training.paths('fps',focus['match_id'],focus['seat'])
    try:stat=raw.stat()
    except OSError:return []
    if (stat.st_size,stat.st_mtime_ns)!=(trace.get('file_size'),trace.get('file_mtime_ns')):return []
    wanted={e['step'] for e in (trace.get('behavior') or {}).get('blocked_examples',[]) if 'step' in e}
    samples=[]
    with raw.open() as stream:
        for line in stream:
            value=json.loads(line);step=value.get('step')
            if step not in wanted:continue
            obs=value.get('observation') or {};me=obs.get('me') or {}
            if not all(k in me for k in ('x','y','z','yaw')):continue
            regions=project(row,me)
            samples.append({'step':step,'round':obs.get('round_index'),
                'pose':{k:me.get(k) for k in ('x','y','z','yaw','pitch')},
                'horizontal_half_angle_rad':math.pi/3,'vertical_half_angle_rad':math.pi/4,
                'visibility':'Camera envelope projection; cover occlusion and actual enemy presence remain unverified.',
                'region_count':len(regions),'regions':regions})
            if len(samples)==len(wanted):break
    target.parent.mkdir(parents=True,exist_ok=True);temp=target.with_name(target.name+'.'+uuid.uuid4().hex+'.tmp')
    try:temp.write_text(json.dumps({'key':key,'map_id':row['map_id'],'samples':samples}));temp.replace(target)
    finally:temp.unlink(missing_ok=True)
    return samples
