"""Advisory spatial evidence from exact public maps and verified own-match data.

No policy edits, simulation reward, acceptance gate or opponent live-state input.
"""
from bisect import bisect_right
from collections import defaultdict
from functools import lru_cache
import hashlib
import heapq
import json
import math
from pathlib import Path
import uuid

from coach.config import ROOT
from coach import map_catalog
from coach.public_match_data import rows

VERSION=1
POLICY_SHA=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def number(value):
    return type(value) in (int,float) and math.isfinite(value)


def point(value):
    return isinstance(value,(list,tuple)) and len(value)>=3 and all(number(v) for v in value[:3])


def _path(game,store=None):
    if game not in ('fps','racing'):raise ValueError('Unknown map-awareness game')
    return Path(store or ROOT/'state/awareness')/'maps'/(game+'.json')


def read(game,match_id=None,store=None,*,seat=None):
    try:report=json.loads(_path(game,store).read_text())
    except (OSError,ValueError):report={}
    if not isinstance(report,dict) or report.get('game')!=game:report={}
    if match_id and report.get('source_match_id')!=match_id:report={}
    if seat is not None and report.get('seat')!=seat:report={}
    return report or {'status':'preparing','game':game,'source_match_id':match_id,'advisory':True}


@lru_cache(maxsize=8)
def _load(path,mtime,size):
    raw=Path(path).read_bytes()
    return json.loads(raw),hashlib.sha256(raw).hexdigest()


def geometry(game,exact):
    family=map_catalog.family(exact,game)
    if not family:raise ValueError('Unknown public map ID; no family geometry fallback')
    path=ROOT/game/f'agx-{game}-kit'/'data'/f'{game}-{family}.mapdata.json'
    stat=path.stat();data,sha=_load(str(path),stat.st_mtime_ns,stat.st_size)
    if data.get('map_id' if game=='fps' else 'track_id')!=exact:
        raise ValueError('Map version mismatch; geometry must match the exact public ID')
    return data,sha


def refresh(game,focus,store=None):
    """Compute once per evidence/asset version; readers never run route searches."""
    public=focus.get('public_analysis') or {};mid=focus.get('match_id')
    report={'game':game,'source_match_id':mid,'seat':focus.get('seat'),'advisory':True,'schema':VERSION}
    try:
        if (not mid or public.get('status')!='verified' or public.get('match_id')!=mid
                or public.get('seat')!=focus.get('seat') or public.get('game')!=game):
            raise ValueError('Waiting for verified public analysis of this exact match and seat')
        facts=(focus.get('recording') or {}).get('facts') or {}
        exact=(public.get('map') or {}).get('id') if game=='fps' else facts.get('track_id')
        data,sha=geometry(game,exact)
        report.update(map_id=exact,map_sha256=sha,map_schema=data.get('schema_version'))
        signature=[VERSION,POLICY_SHA,game,mid,focus.get('seat'),sha,public.get('source_files'),
                   public.get('retirement_windows'),public.get('our_incidents'),public.get('own_observed'),
                   focus.get('training'),facts.get('retirements')]
        key=hashlib.sha256(json.dumps(signature,sort_keys=True).encode()).hexdigest()
        cached=read(game,mid,store)
        if cached.get('input_key')==key and cached.get('status')=='ready':return cached
        report['input_key']=key
        report.update(fps_checks(data,load_nav(public,focus),focus) if game=='fps' else racing_incidents(data,public))
        report['status']='ready'
    except (OSError,ValueError,KeyError,TypeError) as exc:
        report.update(status='unavailable',reason=str(exc)[:240])
    path=_path(game,store);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        temporary.write_text(json.dumps(report,ensure_ascii=False));temporary.replace(path)
    finally:temporary.unlink(missing_ok=True)
    return report


def load_nav(public,focus):
    """Only read the already-verified export at its canonical local location."""
    mid=str(uuid.UUID(focus['match_id']))
    meta=(public.get('source_files') or {}).get('static') or {}
    path=ROOT/'state/recordings/fps'/mid/'static.download'
    if Path(meta.get('path','')).resolve()!=path.resolve():raise ValueError('Static export path mismatch')
    raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=meta.get('sha256'):raise ValueError('Static export checksum mismatch')
    result=next((r['map'] for r in rows(path) if isinstance(r.get('map'),dict)),None)
    if not result or result.get('id')!=(public.get('map') or {}).get('id'):raise ValueError('Public navigation map mismatch')
    return result


class Cover:
    """Height-aware centre-ray intersections, not a player collision model."""
    def __init__(self,contours):
        self.polygons=[];self.buckets=defaultdict(list);self.cache={}
        for row in contours:
            polygon=row.get('polygon_xy') or [];height=row.get('height_range_m') or []
            if len(polygon)<3 or len(height)!=2 or not all(number(v) for v in height):continue
            if not all(len(p)==2 and all(number(v) for v in p) for p in polygon):continue
            index=len(self.polygons);self.polygons.append((row.get('id'),polygon,height))
            for bucket in self.box(min(p[0] for p in polygon),min(p[1] for p in polygon),
                                   max(p[0] for p in polygon),max(p[1] for p in polygon)):
                self.buckets[bucket].append(index)

    @staticmethod
    def box(x0,y0,x1,y1):
        return ((x,y) for x in range(math.floor(x0/5),math.floor(x1/5)+1)
                for y in range(math.floor(y0/5),math.floor(y1/5)+1))

    @staticmethod
    def inside(x,y,polygon):
        inside=False
        for a,b in zip(polygon,polygon[1:]+polygon[:1]):
            cross=(x-a[0])*(b[1]-a[1])-(y-a[1])*(b[0]-a[0])
            if abs(cross)<1e-8 and min(a[0],b[0])-1e-8<=x<=max(a[0],b[0])+1e-8 and min(a[1],b[1])-1e-8<=y<=max(a[1],b[1])+1e-8:return True
            if (a[1]>y)!=(b[1]>y) and x<(b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0]:inside=not inside
        return inside

    def hits(self,a,b):
        key=tuple(sorted((tuple(a),tuple(b))))
        if key in self.cache:return self.cache[key]
        candidates=set()
        for bucket in self.box(min(a[0],b[0]),min(a[1],b[1]),max(a[0],b[0]),max(a[1],b[1])):
            candidates.update(self.buckets.get(bucket,()))
        dx,dy,dz=(b[i]-a[i] for i in range(3));found=[]
        for index in sorted(candidates):
            name,polygon,height=self.polygons[index];times=[0.,1.]
            for p,q in zip(polygon,polygon[1:]+polygon[:1]):
                ex,ey=q[0]-p[0],q[1]-p[1];denom=dx*ey-dy*ex
                if abs(denom)<1e-12:continue
                t=((p[0]-a[0])*ey-(p[1]-a[1])*ex)/denom
                u=((p[0]-a[0])*dy-(p[1]-a[1])*dx)/denom
                if 0<=t<=1 and 0<=u<=1:times.append(t)
            # The 0.9m ray is an explicit diagnostic assumption, not eye height.
            if abs(dz)>1e-12:times.extend((z-a[2]-.9)/dz for z in height)
            if any(0<=t<=1 and height[0]-1e-8<=a[2]+.9+dz*t<=height[1]+1e-8 and
                   self.inside(a[0]+dx*t,a[1]+dy*t,polygon) for t in times):found.append(name)
        self.cache[key]=found
        return found


def graph(map_data):
    nav=map_data.get('nav') or {};nodes={r['id']:r['position'] for r in nav.get('nodes',[]) if point(r.get('position'))}
    adj=defaultdict(list)
    for edge in nav.get('edges',[]):
        a,b=edge.get('from'),edge.get('to');kind=edge.get('kind','unknown')
        if a not in nodes or b not in nodes:continue
        adj[a].append((b,kind))
        if kind=='walk':adj[b].append((a,kind))
    return nodes,adj


def route(start,goal,nodes,adj):
    first=min(nodes,key=lambda key:math.dist(start,nodes[key]));last=min(nodes,key=lambda key:math.dist(goal,nodes[key]))
    queue=[(0.,0,first)];costs={first:0.};parents={};serial=0
    while queue:
        cost,_,here=heapq.heappop(queue)
        if cost!=costs[here]:continue
        if here==last:break
        for there,kind in adj.get(here,[]):
            new=cost+math.dist(nodes[here],nodes[there])
            if new<costs.get(there,math.inf):
                costs[there]=new;parents[there]=(here,kind);serial+=1;heapq.heappush(queue,(new,serial,there))
    if last not in costs:return None
    ids=[last];kinds=[]
    while ids[-1]!=first:
        parent,kind=parents[ids[-1]];ids.append(parent);kinds.append(kind)
    points=[list(start)]+[nodes[key] for key in reversed(ids)]+[list(goal)]
    return points,kinds


def fps_checks(data,nav_map,focus):
    nodes,adj=graph(nav_map)
    if not nodes:raise ValueError('Public navigation graph has no located nodes')
    cover=Cover(data.get('wall_cover_contours') or [])
    counts={'routes_checked':0,'graph_unreachable':0,'approx_intersection_routes':0,'ladder_routes':0}
    samples=[];blocked=[]
    def check(start,site):
        result=route(start,site['center'],nodes,adj)
        if result is None:return {'site':site['id'],'graph_reachable':False,'approx_intersection_segments':None}
        points,kinds=result;warnings=[];hits=0
        for index,(a,b) in enumerate(zip(points,points[1:])):
            obstacles=cover.hits(a,b)
            if obstacles:
                hits+=1
                if len(warnings)<2:warnings.append({'from':a,'to':b,'contour_ids':obstacles[:3],
                    'scope':'goal_connector' if index==len(points)-2 else 'spawn_connector' if index==0 else 'public_nav_edge'})
        return {'site':site['id'],'graph_reachable':True,'distance_m':round(sum(math.dist(a,b) for a,b in zip(points,points[1:])),2),
                'approx_intersection_segments':hits,'ladder_steps':kinds.count('ladder'),'warnings':warnings}
    sites=[r for r in nav_map.get('sites',[]) if point(r.get('center'))]
    for side,pads in (nav_map.get('spawns') or {}).items():
        for site in sites:
            group=[]
            for index,pad in enumerate(pads):
                if not point(pad.get('position')):continue
                row={'side':side,'spawn_index':index,**check(pad['position'],site)};group.append(row)
                counts['routes_checked']+=1;counts['graph_unreachable']+=not row['graph_reachable']
                counts['approx_intersection_routes']+=bool(row.get('approx_intersection_segments'))
                counts['ladder_routes']+=bool(row.get('ladder_steps'))
            if group:samples.append(max(group,key=lambda r:(not r['graph_reachable'],r.get('approx_intersection_segments') or 0)))
    own=focus.get('training') or {}
    own_verified=own.get('status')=='verified' and own.get('match_id')==focus.get('match_id') and own.get('seat')==focus.get('seat')
    if own_verified:
        for example in ((own.get('behavior') or {}).get('blocked_examples') or [])[:4]:
            position=example.get('position')
            if not point(position):continue
            nearest=min(nodes,key=lambda key:math.dist(position,nodes[key]))
            blocked.append({'step':example.get('step'),'episode':example.get('episode'),'position':position,
                'recorded_action':example.get('action'),'nearest_nav_node':nearest,
                'nearest_node_distance_m':round(math.dist(position,nodes[nearest]),3),
                'nearby_floor_heights':floor_heights(data,position),
                'reference_routes':[check(position,site) for site in sites],
                'cause':'Unknown. These are reference routes, not the recorded policy memory or proof of a collision.'})
    return {'route_checks':{**counts,'nav_validated':(nav_map.get('nav') or {}).get('validated'),
                'own_stall_status':'verified' if own_verified else 'unavailable',
                'node_count':len(nodes),'route_samples':samples[:4],'blocked_examples':blocked},
            'limits':'Reference routes on public directed adjacency, with reverse walk edges only. Approximate contour intersections use a 0.9m-above-foot centre ray, no player radius, jumping or collision physics. Source adjacency may be unvalidated. Floor gaps are unknown; multiple heights can share XY. No actual route, escape, enemy presence, K/D or win-rate gain is established.'}


def floor_heights(data,position):
    floor=data.get('walkable_surface_candidates') or {};origin=floor.get('origin_xy');size=floor.get('cell_size_m')
    if not origin or not number(size) or size<=0:return []
    x,y=(math.floor((position[i]-origin[i])/size) for i in (0,1))
    return sorted({c[2] for c in floor.get('cells',[]) if len(c)>=3 and c[0]==x and c[1]==y and number(c[2])})[:6]


def station(data,s):
    length=data.get('length_m');line=data.get('centerline') or []
    if not number(length) or length<=0 or not line or not number(s):raise ValueError('Missing circuit geometry/station')
    normalized=s%length;index=bisect_right([r['s_m'] for r in line],normalized)-1
    a=line[index];b=line[(index+1)%len(line)];left=a['s_m'];right=b['s_m']
    if index<0:left-=length
    if right<=left:right+=length
    ratio=(normalized-left)/(right-left) if right>left else 0.
    fields=('half_width_left_m','half_width_right_m','curvature_1pm','grade_dz_ds','bank_rad','z_m')
    return {'s_m':round(normalized,3),**{k:round(a[k]+ratio*(b[k]-a[k]),6) if number(a.get(k)) and number(b.get(k)) else None for k in fields}}


def racing_incidents(data,public):
    if (public.get('track') or {}).get('id')!=data.get('track_id'):raise ValueError('Track geometry does not match public recording')
    own=public.get('own_observed') or {};tail=(own.get('last_recorded_decisions') or []) if own.get('status')=='verified' else []
    windows=public.get('retirement_windows') or [];events=[]
    for row in windows:events.append({'kind':'retirement','phase':row.get('phase'),'tick':row.get('tick'),
        'reason':row.get('reported_reason'),'lap':row.get('reported_lap')})
    for row in sorted(public.get('our_incidents') or [],key=lambda r:r.get('tick',0),reverse=True):
        payload=row.get('payload') or {};events.append({'kind':'incident','phase':row.get('phase'),
            'tick':row.get('tick'),'reason':payload.get('reason'),'s_m':payload.get('s')})
    cards=[]
    for event in events[:6]:
        candidates=[]
        for row in tail:
            if row.get('phase')==event['phase'] and number(row.get('tick')) and number(event['tick']) and 0<=event['tick']-row['tick']<=180:
                me=row.get('self') or {};action=row.get('own_action') or {};weather=row.get('weather') or {}
                candidates.append({'tick':row['tick'],'source':'own_recorded_decision',**me,
                    'steer':action.get('steer'),'throttle':action.get('throttle'),'brake':action.get('brake'),
                    'wetness':weather.get('track_wetness')})
        for window in windows:
            for row in window.get('preceding_public_samples') or []:
                if (row.get('phase')==event['phase'] and row.get('status') not in ('retired','finished') and
                    number(row.get('tick')) and number(event['tick']) and 0<=event['tick']-row['tick']<=180):
                    candidates.append({**row,'source':'preceding_public_sample'})
        sample=max(candidates,key=lambda r:r['tick'],default=None)
        s=event.get('s_m') if number(event.get('s_m')) else (sample or {}).get('s')
        card={**event,'geometry':station(data,s) if number(s) else None,'pre_event':sample,
              'station_basis':'reported_event' if number(event.get('s_m')) else 'pre_event_sample',
              'sample_age_ticks':event['tick']-sample['tick'] if sample else None}
        # Offset must be compared at the sampled car station, not at a later incident station.
        if sample and number(sample.get('n')) and number(sample.get('s')):
            local=station(data,sample['s']);width=local['half_width_left_m' if sample['n']>=0 else 'half_width_right_m']
            card['geometric_edge_margin_m']=round(width-abs(sample['n']),3) if number(width) else None
        cards.append(card)
    return {'incident_analysis':{'events':cards,'phase_controls':own.get('phase_controls') if own.get('status')=='verified' else None,
                'reported_finished':(public.get('our_result') or {}).get('finished')},
            'limits':'Static geometry and telemetry preceding each event only; qualifying/race remain separate. Observation station wraps at map length_m, not official length. Geometric edge margin is not the platform penalty threshold. Reported damage/off-track/contact and sliding do not isolate a mechanical cause or prove a setup can finish.'}
