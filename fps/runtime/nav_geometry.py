"""Public geometry queries used by the shipped FPS navigation controller.

All queries use packaged public geometry and ordinary own positions. The body
sweep samples floor support and AABB/triangle overlap; it is an approximate
planner check, not a port of the official movement engine.
"""
from functools import lru_cache
import hashlib
import io
import json
import math
import os
import numpy as np

ASSET = "weights/fps_navigation.npz"
with open(__file__,'rb') as _source_handle:
    _GEOMETRY_HELPER_SHA256=hashlib.sha256(_source_handle.read()).hexdigest()


def nav_fingerprint(m):
    value={"id":m.get("id"),"nav":m.get("nav") or {}}
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":")).encode()).hexdigest()


_BY_DIGEST = {}
_PREPARED = {}


@lru_cache(maxsize=4)
def _load(path,size,mtime_ns):
    # Different test/package directories can contain the identical immutable
    # artifact. Reuse its arrays without trusting a stale path-only cache.
    with open(path,'rb') as handle:content=handle.read()
    digest=hashlib.sha256(content).hexdigest()
    if digest in _BY_DIGEST:return _BY_DIGEST[digest]
    with np.load(io.BytesIO(content),allow_pickle=False) as archive:
        arrays={name:archive[name] for name in archive.files}
    if sum(a.nbytes for a in arrays.values())>64*1024*1024:raise ValueError('Geometry tensor budget exceeded')
    metadata=json.loads(arrays.pop('metadata_utf8').tobytes().decode('utf-8'))
    if metadata.get('schema')!=1:raise ValueError('Unknown public geometry schema')
    if any(a.dtype.kind not in 'bifu' or not np.isfinite(a).all() for a in arrays.values()):
        raise ValueError('Invalid numeric geometry')
    for value in arrays.values():value.flags.writeable=False
    if len(_BY_DIGEST)>=2:_BY_DIGEST.clear()
    _BY_DIGEST[digest]=(metadata,arrays)
    return metadata,arrays


class Geometry:
    @staticmethod
    def preload(weights_dir):
        """Load numeric public assets during init; map binding still waits for act."""
        try:
            path=os.path.realpath(os.path.join(str(weights_dir or '.'),ASSET));stat=os.stat(path)
            _load(path,stat.st_size,stat.st_mtime_ns)
            return True
        except (OSError,ValueError,KeyError,TypeError,IndexError):return False

    def __init__(self,map_obj,weights_dir,*,_catalog=None):
        self.map_obj=map_obj;self.validated_graph=False;self._navigation=None
        self.ready=False;self.reason='No matching public geometry';self.identity=None;self._clear_cache={};self._floor_cache={};self._candidate_cache={}
        try:
            if _catalog is None:
                path=os.path.realpath(os.path.join(str(weights_dir or '.'),ASSET));stat=os.stat(path)
                metadata,arrays=_load(path,stat.st_size,stat.st_mtime_ns)
            else:metadata,arrays=_catalog
            record=metadata['maps'].get(map_obj.get('id'))
            if not record:return
            if record['nav_sha256']!=nav_fingerprint(map_obj):
                self.reason='Public navigation identity differs';return
            for field,expected in record.get('field_sha256',{}).items():
                if field in map_obj and hashlib.sha256(json.dumps(map_obj[field],sort_keys=True,separators=(',',':')).encode()).hexdigest()!=expected:
                    self.reason='Public geometry field differs: '+field;return
            # Nav identity is present in ordinary observations. If a collision
            # identity is supplied too, it must agree; absence never asserts
            # that the world is empty.
            observed=[c.get('positions',{}).get('sha256') for c in map_obj.get('collision') or []]
            if record.get('mesh_sha256') and observed and record['mesh_sha256'] not in observed:return
            self.identity=record['map_sha256'];self.record=record;self.kind=record['kind'];prefix=record['prefix']
            if self.kind=='analytic':self.boxes=arrays[prefix+'boxes']
            else:
                self.triangles=arrays[prefix+'triangles'];self.origin=arrays[prefix+'origin'];self.dimensions=arrays[prefix+'dimensions']
                self.starts=arrays[prefix+'starts'];self.indices=arrays[prefix+'indices'];self.cell=float(record['cell_size'])
                key=(self.identity,id(self.triangles))
                prepared=_PREPARED.get(key)
                if prepared is None:
                    v0=self.triangles[:,0];e1=self.triangles[:,1]-v0;e2=self.triangles[:,2]-v0
                    det=e1[:,0]*e2[:,1]-e1[:,1]*e2[:,0]
                    inv=np.divide(1.,det,out=np.zeros(len(det)),where=np.abs(det)>1e-8)
                    normal=np.cross(e1,e2)
                    support=(np.abs(det)>1e-8)&(np.abs(normal[:,2])>=.6*np.linalg.norm(normal,axis=1))
                    # Float64 plane coefficients avoid adding float32 rounding
                    # beyond the original public float32 vertices/determinant.
                    a=e1.astype(np.float64);b=e2.astype(np.float64)
                    plane_x=(b[:,1]*a[:,2]-a[:,1]*b[:,2])*inv
                    plane_y=(a[:,0]*b[:,2]-b[:,0]*a[:,2])*inv
                    prepared=(v0,e1,e2,self.triangles.min(axis=1),self.triangles.max(axis=1),inv,support,plane_x,plane_y)
                    if len(_PREPARED)>=4:_PREPARED.pop(next(iter(_PREPARED)))
                    _PREPARED[key]=prepared
                self.v0,self.e1,self.e2,self.low,self.high,self._floor_inv,self._floor_support,self._plane_x,self._plane_y=prepared
            self.arrays=arrays
            graph=record.get('navigation_graph') or {}
            self.validated_graph=bool(metadata.get('geometry_helper_sha256')==_GEOMETRY_HELPER_SHA256 and graph.get('version')==1 and
                graph.get('parameters')=={'floor_max_up':.6,'floor_max_down':1.5,'neighbor_range_m':5.,'additional_neighbors':8,
                                         'body_radius_m':.3,'body_height_m':1.8,'max_step_m':.46,'max_drop_m':1.} and
                prefix+'nav_positions' in arrays and prefix+'nav_edges' in arrays)
            self.ready=True;self.reason=None
        except (OSError,ValueError,KeyError,TypeError,IndexError) as exc:self.reason=type(exc).__name__+': '+str(exc)[:160]

    def navigation(self):
        """Geometry-checked static graph; dynamic connectors remain runtime work.

        Only the source directions and independently checked walk reversals are
        retained. Added nearby links were checked in their traversal direction.
        Return fresh ordinary node/edge objects, never mutable asset arrays.
        """
        if not self.ready or not self.validated_graph:return None
        if self._navigation is None:
            graph=self.record['navigation_graph'];prefix=self.record['prefix']
            positions=self.arrays[prefix+'nav_positions'];edges=self.arrays[prefix+'nav_edges']
            ids=graph['node_ids'];kinds=graph['edge_kinds']
            if (positions.shape!=(len(ids),3) or edges.shape!=(len(kinds),2) or edges.dtype.kind not in 'iu' or
                    (len(edges) and (edges.min()<0 or edges.max()>=len(ids)))):
                self.validated_graph=False;return None
            originals={n['id']:n for n in self.map_obj.get('nav',{}).get('nodes',[])}
            nodes=[dict(originals.get(key,{}),id=key,position=positions[i].tolist()) for i,key in enumerate(ids)]
            by_id={n['id']:n for n in nodes};adj={}
            for (a,b),kind in zip(edges,kinds):
                source,target=ids[int(a)],ids[int(b)]
                adj.setdefault(source,[]).append({'from':source,'to':target,'kind':kind,'geometry_checked':True})
            self._navigation=nodes,by_id,adj
        return self._navigation

    def _candidates(self,a,b,margin=0.):
        # The bin set depends only on this exact inclusive cell rectangle.
        # Floor/body queries on adjacent samples share it without changing
        # the conservative candidate set or any intersection arithmetic.
        nx,ny=self.dimensions
        x0=max(0,math.floor((min(a[0],b[0])-margin-self.origin[0])/self.cell))
        y0=max(0,math.floor((min(a[1],b[1])-margin-self.origin[1])/self.cell))
        x1=min(int(nx)-1,math.floor((max(a[0],b[0])+margin-self.origin[0])/self.cell))
        y1=min(int(ny)-1,math.floor((max(a[1],b[1])+margin-self.origin[1])/self.cell))
        key=x0,y0,x1,y1
        if key in self._candidate_cache:return self._candidate_cache[key]
        parts=[]
        for x in range(x0,x1+1):
            for y in range(y0,y1+1):
                cell=x*ny+y;start,end=self.starts[cell:cell+2]
                if end>start:parts.append(self.indices[start:end])
        result=np.unique(np.concatenate(parts)) if parts else np.empty(0,np.int32)
        result.flags.writeable=False
        if len(self._candidate_cache)>32768:self._candidate_cache.clear()
        self._candidate_cache[key]=result;return result

    def raycast(self,a,b):
        if not self.ready:return False,1.,None
        a=np.asarray(a,float);b=np.asarray(b,float);d=b-a
        if self.kind=='analytic':
            boxes=self.boxes;low=boxes[:,[0,2,4]];high=boxes[:,[1,3,5]]
            inv=np.divide(1.,d,out=np.zeros(3),where=np.abs(d)>1e-12)
            t0=(low-a)*inv;t1=(high-a)*inv
            near=np.minimum(t0,t1);far=np.maximum(t0,t1)
            for axis in np.where(abs(d)<1e-12)[0]:
                inside=(a[axis]>=low[:,axis])&(a[axis]<=high[:,axis])
                near[:,axis]=np.where(inside,-np.inf,np.inf);far[:,axis]=np.where(inside,np.inf,-np.inf)
            start=np.maximum(0,near.max(axis=1));end=np.minimum(1,far.min(axis=1))
            values=start[start<=end]
            ground=self.record['ground_z']
            if abs(d[2])>1e-12 and 0<=(ground-a[2])/d[2]<=1:values=np.append(values,(ground-a[2])/d[2])
        else:
            idx=self._candidates(a,b)
            if not len(idx):return False,1.,None
            e1=self.e1[idx];e2=self.e2[idx];h=np.cross(d,e2);det=np.einsum('ij,ij->i',e1,h)
            valid=abs(det)>1e-10;inv=np.divide(1.,det,out=np.zeros(len(idx)),where=valid)
            s=a-self.v0[idx];u=inv*np.einsum('ij,ij->i',s,h);q=np.cross(s,e1)
            v=inv*(q@d);t=inv*np.einsum('ij,ij->i',e2,q)
            values=t[valid&(u>=-1e-8)&(v>=-1e-8)&(u+v<=1+1e-8)&(t>=0)&(t<=1)]
        if not len(values):return False,1.,None
        value=float(values.min());return True,value,tuple(a+d*value)

    def floor(self,x,y,near_z,max_up=.5,max_down=1.0):
        if not self.ready:return None
        key=(float(x),float(y),float(near_z),float(max_up),float(max_down))
        if key in self._floor_cache:return self._floor_cache[key]
        low_z=near_z-max_down;high_z=near_z+max_up
        if self.kind=='analytic':
            boxes=self.boxes
            mask=(boxes[:,0]-1e-7<=x)&(boxes[:,1]+1e-7>=x)&(boxes[:,2]-1e-7<=y)&(boxes[:,3]+1e-7>=y)
            values=boxes[mask,5];ground=self.record['ground_z'];bounds=self.record.get('bounds') or {}
            if all((bounds.get('min') or [-math.inf]*3)[i]<=(x,y)[i]<=(bounds.get('max') or [math.inf]*3)[i] for i in (0,1)):
                values=np.append(values,ground)
            values=values[(values>=low_z-1e-5)&(values<=high_z+1e-5)]
        else:
            pos=np.asarray([x,y,near_z]);idx=self._candidates(pos,pos)
            e1=self.e1[idx];e2=self.e2[idx];dx=x-self.v0[idx,0];dy=y-self.v0[idx,1];inv=self._floor_inv[idx]
            u=(dx*e2[:,1]-dy*e2[:,0])*inv;v=(dy*e1[:,0]-dx*e1[:,1])*inv
            z=self.v0[idx,2]+dx*self._plane_x[idx]+dy*self._plane_y[idx]
            # Support/slope validity and plane coefficients are static.
            values=z[self._floor_support[idx]&(u>=-1e-6)&(v>=-1e-6)&(u+v<=1+1e-6)&(z>=low_z-1e-5)&(z<=high_z+1e-5)]
        result=float(values.max()) if len(values) else None
        if len(self._floor_cache)>65536:self._floor_cache.clear()
        self._floor_cache[key]=result;return result

    def _body_clear(self,p,radius,height):
        low=np.asarray([p[0]-radius,p[1]-radius,p[2]+.065]);high=np.asarray([p[0]+radius,p[1]+radius,p[2]+height])
        if self.kind=='analytic':
            b=self.boxes
            return not bool(np.any((b[:,0]<high[0]-1e-6)&(b[:,1]>low[0]+1e-6)&(b[:,2]<high[1]-1e-6)&
                                   (b[:,3]>low[1]+1e-6)&(b[:,4]<high[2]-1e-6)&(b[:,5]>low[2]+1e-6)))
        idx=self._candidates(np.asarray(p),np.asarray(p),radius)
        if not len(idx):return True
        idx=idx[np.all(self.low[idx]<high-1e-5,axis=1)&np.all(self.high[idx]>low+1e-5,axis=1)]
        if not len(idx):return True
        # Triangle/AABB separating axes: three box axes (above), triangle
        # normal, and nine edge x box axes. No simulator code or futures.
        centre=(low+high)/2;half=(high-low)/2;tri=self.triangles[idx]-centre
        edges=(tri[:,1]-tri[:,0],tri[:,2]-tri[:,1],tri[:,0]-tri[:,2]);normal=np.cross(edges[0],edges[1])
        axes=[normal]
        for edge in edges:
            for unit in np.eye(3):axes.append(np.cross(edge,unit))
        overlap=np.ones(len(idx),dtype=bool)
        for axis in axes:
            projection=np.einsum('tvi,ti->tv',tri,axis);extent=np.abs(axis)@half
            overlap&=(projection.min(axis=1)<=extent+1e-6)&(projection.max(axis=1)>=-extent-1e-6)
            if not overlap.any():return True
        return not bool(overlap.any())

    def clear(self,a,b,radius=.3,height=1.8,max_step=.46,max_drop=1.0):
        if not self.ready:return False
        a=tuple(map(float,a));b=tuple(map(float,b));key=(a,b,radius,height,max_step,max_drop)
        if key in self._clear_cache:return self._clear_cache[key]
        length=math.hypot(b[0]-a[0],b[1]-a[1]);count=max(1,int(math.ceil(length/.4)))
        z=self.floor(a[0],a[1],a[2],max_up=max_step,max_down=max_drop)
        result=z is not None
        if result:
            end=self.floor(b[0],b[1],b[2],max_up=max_step,max_down=max_drop)
            if end is None:result=False
        if result:
            for i in range(count+1):
                t=i/count;x=a[0]+(b[0]-a[0])*t;y=a[1]+(b[1]-a[1])*t
                floor=self.floor(x,y,z,max_up=max_step,max_down=max_drop)
                if floor is None:result=False;break
                # A square hull needs room at knee/chest as well as centre.
                # Match the support chosen by the footprint on short steps.
                support=[floor]
                for dx,dy in ((radius,0),(-radius,0),(0,radius),(0,-radius),
                              (radius,radius),(radius,-radius),(-radius,radius),(-radius,-radius)):
                    f=self.floor(x+dx,y+dy,floor,max_up=max_step,max_down=.15)
                    if f is not None:support.append(f)
                z=max(support)
                if not self._body_clear((x,y,z),radius,height):result=False;break
            if result and abs(z-end)>max_step+.1:result=False
        if len(self._clear_cache)>65536:self._clear_cache.clear()
        self._clear_cache[key]=bool(result);return bool(result)
