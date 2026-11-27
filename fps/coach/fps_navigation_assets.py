"""Package only retained, identity-checked public geometry for the FPS navigator.

Triangle maps retain their public collision coordinates. Analytic maps retain
published boxes and stair support, excluding unmodelled visible-world trim.
No observations, players, actions, simulator states or learned oracle enter assets.
"""
from functools import lru_cache
import hashlib
import io
import json
from pathlib import Path
import zipfile

import numpy as np

from coach.config import ROOT

ASSET = "weights/fps_navigation.npz"
PATH = ROOT / "fps/assets/navigation.npz"
SCHEMA = 1


def nav_fingerprint(m):
    return hashlib.sha256(json.dumps({"id": m.get("id"), "nav": m.get("nav") or {}},
                                     sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def spatial_bins(triangles, cell=4.0):
    low=triangles.min(axis=1); high=triangles.max(axis=1)
    origin=low[:,:2].min(axis=0)-.01
    dimensions=np.ceil((high[:,:2].max(axis=0)-origin)/cell).astype(int)+1
    bins=[[] for _ in range(int(np.prod(dimensions)))]
    lo=np.floor((low[:,:2]-origin)/cell).astype(int)
    hi=np.floor((high[:,:2]-origin)/cell).astype(int)
    for index in range(len(triangles)):
        for x in range(lo[index,0],hi[index,0]+1):
            for y in range(lo[index,1],hi[index,1]+1):bins[x*dimensions[1]+y].append(index)
    starts=np.zeros(len(bins)+1,dtype=np.int32)
    starts[1:]=np.cumsum([len(b) for b in bins])
    flat=np.asarray([v for b in bins for v in b],dtype=np.int32)
    return origin.astype(np.float64),dimensions.astype(np.int32),starts,flat


def analytic_boxes(m):
    boxes=[]
    for b in m.get("boxes") or []:
        boxes.append([b['x']-b['w']/2,b['x']+b['w']/2,b['y']-b['d']/2,b['y']+b['d']/2,b['z'],b['z']+b['h']])
    stairs={s['ramp_id']:s for s in m.get('stairs') or []}
    for r in m.get('ramps') or []:
        count=int(stairs.get(r['id'],{}).get('steps',1))
        axis=r['axis'];width=r['w'] if axis=='x' else r['d']
        low=(r['x'] if axis=='x' else r['y'])-width/2
        for i in range(count):
            top=r['z0']+(i+.5)*(r['z1']-r['z0'])/count
            a,b=low+width*i/count,low+width*(i+1)/count
            boxes.append([a,b,r['y']-r['d']/2,r['y']+r['d']/2,min(r['z0'],r['z1'])-1,top] if axis=='x' else
                         [r['x']-r['w']/2,r['x']+r['w']/2,a,b,min(r['z0'],r['z1'])-1,top])
    return np.asarray(boxes,dtype=np.float64).reshape(-1,6)


GRAPH_PARAMETERS={'floor_max_up':.6,'floor_max_down':1.5,'neighbor_range_m':5.,'additional_neighbors':8,
                  'body_radius_m':.3,'body_height_m':1.8,'max_step_m':.46,'max_drop_m':1.}


def navigation_graph(m,geometry):
    """Offline static geometry work, identical to the runtime fallback graph.

    This uses only public node positions and geometry, no simulated transitions
    or scenario outcomes. Runtime still checks start/goal attachment and any
    shortcuts, and can penalize failed connections using its own observations.
    """
    import math
    nodes=[]
    for original in m.get('nav',{}).get('nodes',[]):
        position=original['position'];z=geometry.floor(*position,max_up=.6,max_down=1.5)
        if z is not None:nodes.append({'id':original['id'],'position':[position[0],position[1],z]})
    by_id={n['id']:n for n in nodes};adj={}
    for edge in m.get('nav',{}).get('edges',[]):
        a,b=edge.get('from'),edge.get('to')
        if edge.get('kind')=='ladder' or a not in by_id or b not in by_id:continue
        adj.setdefault(a,[]).append(dict(edge))
        if edge.get('kind')=='walk':adj.setdefault(b,[]).append({'from':b,'to':a,'kind':'walk'})
    buckets={}
    for node in nodes:
        p=node['position'];buckets.setdefault((int(p[0]//5),int(p[1]//5)),[]).append(node)
    for node in nodes:
        p=node['position'];cell=(int(p[0]//5),int(p[1]//5));linked={edge['to'] for edge in adj.get(node['id'],[])};near=[]
        for dx in (-1,0,1):
            for dy in (-1,0,1):
                for other in buckets.get((cell[0]+dx,cell[1]+dy),[]):
                    distance=math.dist(p,other['position'])
                    if other['id']!=node['id'] and other['id'] not in linked and distance<=5.:
                        near.append((distance,str(other['id']),other['id']))
        for _,_,target in sorted(near)[:8]:adj.setdefault(node['id'],[]).append({'from':node['id'],'to':target,'kind':'geometry_candidate'})
    node_ids=[n['id'] for n in nodes];indices={key:i for i,key in enumerate(node_ids)}
    edges=[];kinds=[];tested=0
    for source in node_ids:
        for edge in adj.get(source,[]):
            target=edge['to'];tested+=1
            if geometry.clear(by_id[source]['position'],by_id[target]['position']):
                edges.append([indices[source],indices[target]]);kinds.append(edge.get('kind','unknown'))
    info={'version':1,'parameters':dict(GRAPH_PARAMETERS),'node_ids':node_ids,'edge_kinds':kinds,
          'candidate_edges':tested,'accepted_edges':len(edges),'public_nodes':len(m.get('nav',{}).get('nodes',[])),
          'source':'Public node geometry, floor support and body-clearance sampling; not a simulator rollout or official traversal certificate'}
    return info,np.asarray([n['position'] for n in nodes],dtype=np.float64).reshape(-1,3),np.asarray(edges,dtype=np.int32).reshape(-1,2)


def encode(arrays):
    buffer=io.BytesIO()
    with zipfile.ZipFile(buffer,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
        for name,value in sorted(arrays.items()):
            value=np.asarray(value)
            if value.dtype.hasobject:raise ValueError('Object arrays cannot enter FPS navigation assets')
            raw=io.BytesIO();np.save(raw,value,allow_pickle=False)
            info=zipfile.ZipInfo(name+'.npy',date_time=(1980,1,1,0,0,0))
            info.compress_type=zipfile.ZIP_DEFLATED;info.create_system=3;info.external_attr=0o100644<<16
            archive.writestr(info,raw.getvalue())
    if sum(a.nbytes for a in arrays.values())>64*1024*1024:raise ValueError('Navigation tensor bytes exceed platform allowance')
    return buffer.getvalue()


def build(records=None,target=PATH):
    from coach import fps_engine_maps, fps_engine_sim
    from coach.public_match_data import sha
    records=fps_engine_maps.maps() if records is None else records
    metadata={'schema':SCHEMA,'maps':{},'limits':'Public collision geometry; body sweeps and floor sampling are approximate, not official collision certification. Analytic maps omit facade trim.'}
    arrays={}
    for index,record in enumerate(records):
        m=record['map']
        if record['map_sha256']!=fps_engine_maps.fingerprint(m):raise ValueError('Public map checksum mismatch')
        prefix=f'm{index}_';kind='analytic' if m.get('boxes') or m.get('ramps') else 'triangle'
        meta={'prefix':prefix,'kind':kind,'nav_sha256':nav_fingerprint(m),'map_sha256':record['map_sha256'],
              'public_static_sha256':record.get('public_static_sha256'),'bounds':m.get('bounds'),
              'ground_z':float((m.get('ground') or {}).get('z',0.0)),
              'field_sha256':{field:hashlib.sha256(json.dumps(m[field],sort_keys=True,separators=(',',':')).encode()).hexdigest()
                              for field in ('boxes','ramps','stairs','ground','collision') if field in m}}
        if kind=='triangle':
            collision=m.get('collision') or []
            if len(collision)!=1:raise ValueError('Exactly one public collision mesh required')
            c=collision[0];name=c['positions']['path']
            if Path(name).name!=name:raise ValueError('Unexpected public mesh path')
            path=fps_engine_sim.DATA/'assets'/name
            if sha(path)!=c['positions']['sha256']:raise ValueError('Public collision mesh checksum mismatch')
            raw=np.fromfile(path,dtype='<f4').reshape(-1,3,3)
            if len(raw)!=c['positions']['triangles']:raise ValueError('Public mesh triangle count mismatch')
            triangles=(np.einsum('ij,tkj->tki',np.asarray(c['basis'],np.float64),raw)+np.asarray(c['offset'])).astype(np.float32)
            origin,dimensions,starts,flat=spatial_bins(triangles)
            arrays.update({prefix+'triangles':triangles,prefix+'origin':origin,prefix+'dimensions':dimensions,
                           prefix+'starts':starts,prefix+'indices':flat})
            meta.update(mesh_sha256=c['positions']['sha256'],cell_size=4.0,triangles=len(triangles))
        else:arrays[prefix+'boxes']=analytic_boxes(m)
        metadata['maps'][m['id']]=meta
    # Build using the same shipped geometry implementation, before serializing.
    # Its transitive source hash binds precomputed checks to the actual helper.
    import importlib.util
    helper=ROOT/'fps/runtime/nav_geometry.py'
    spec=importlib.util.spec_from_file_location('_build_fps_nav_geometry',helper)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    metadata['geometry_helper_sha256']=hashlib.sha256(helper.read_bytes()).hexdigest()
    for record in records:
        m=record['map'];meta=metadata['maps'][m['id']];prefix=meta['prefix']
        geometry=module.Geometry(m,None,_catalog=(metadata,arrays))
        if not geometry.ready:raise ValueError('Cannot precompute public navigation: '+str(geometry.reason))
        graph,positions,edges=navigation_graph(m,geometry)
        meta['navigation_graph']=graph
        arrays[prefix+'nav_positions']=positions;arrays[prefix+'nav_edges']=edges
    arrays['metadata_utf8']=np.frombuffer(json.dumps(metadata,sort_keys=True,separators=(',',':')).encode(),dtype=np.uint8)
    content=encode(arrays);target=Path(target);target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(content)
    _asset_bytes.cache_clear()
    return {'path':str(target),'sha256':hashlib.sha256(content).hexdigest(),'bytes':len(content),
            'tensor_bytes':sum(a.nbytes for a in arrays.values()),'maps':metadata['maps'],'limits':metadata['limits']}


@lru_cache(maxsize=2)
def _asset_bytes(path,mtime_ns,size):
    return Path(path).read_bytes()


def asset_bytes():
    # The publisher can outlive an independently rebuilt numeric artifact.
    # Include file identity so packaging cannot silently reuse old geometry.
    path=PATH.resolve();stat=path.stat()
    return _asset_bytes(str(path),stat.st_mtime_ns,stat.st_size)


if __name__=='__main__':
    result=build()
    summary={key:result[key] for key in ('path','sha256','bytes','tensor_bytes','limits')}
    summary['maps']={key:{'kind':row['kind'],'nodes':len(row['navigation_graph']['node_ids']),
                          'candidate_edges':row['navigation_graph']['candidate_edges'],
                          'accepted_edges':row['navigation_graph']['accepted_edges']}
                     for key,row in result['maps'].items()}
    print(json.dumps(summary,indent=2))
