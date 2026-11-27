"""Bounded, map-specific movement references from completed public FPS replays."""
from collections import Counter,deque
from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
from pathlib import Path
import statistics
import uuid

from coach.config import ROOT

VERSION=1
LIMITS=('Observed post-match routes, not opponent intentions, visibility or causal win estimates. '
    'References are map/geometry/side specific. Compressed opening paths are examples, not certified '
    'walkable shortcuts or timed scripts. Check height/connectors and current threats/objectives. '
    'More distance, fewer deaths or earlier fire alone do not demonstrate useful contact.')


def _simplify(points,tolerance=.75):
    if len(points)<=2:return points
    a,b=points[0][1:],points[-1][1:];v=[y-x for x,y in zip(a,b)];norm=sum(x*x for x in v)
    distances=[]
    for point in points[1:-1]:
        u=[y-x for x,y in zip(a,point[1:])]
        t=max(0,min(1,sum(x*y for x,y in zip(u,v))/norm)) if norm else 0
        distances.append(math.sqrt(sum((u[i]-t*v[i])**2 for i in range(3))))
    largest=max(distances,default=0)
    if largest<=tolerance:return [points[0],points[-1]]
    index=distances.index(largest)+1
    return _simplify(points[:index+1],tolerance)[:-1]+_simplify(points[index:],tolerance)


class MovementAudit:
    def __init__(self,events,map_row,own,leader):
        self.map=map_row;self.own=own;self.leader=leader;self.seats=list(dict.fromkeys((own,leader)))
        self.rounds={};self.paired={str(s):Counter() for s in self.seats};self.paired_seconds=0.
        ends={e.get('round_index'):e for e in events if e.get('type')=='round_end'}
        for e in events:
            if e.get('type')!='round_start' or not isinstance(e.get('buy_freeze_end_tick'),(int,float)):continue
            index=e.get('round_index');end=ends.get(index)
            if end is None:continue
            self.rounds[index]={'start':e['buy_freeze_end_tick'],'end':end.get('match_tick',0),
                'winner_team':end.get('round_winner'),'end_reason':end.get('reason'),'players':{}}
            for seat in self.seats:
                self.rounds[index]['players'][seat]={'side':'T' if seat//5==e.get('attack_team') else 'CT',
                    'alive_seconds':0.,'path_m':0.,'moving_seconds':0.,'near15_seconds':0.,'near20_seconds':0.,
                    'first_exit15_s':None,'first_fire_s':None,'kills':0,'deaths':0,'sites':{},
                    'spawn':None,'path':[],'holds':[],'hold':None}
        for e in events:
            r=self.rounds.get(e.get('round_index'))
            if not r or not r['start']<=e.get('match_tick',-1)<=r['end']:continue
            if e.get('type')=='fire' and e.get('player') in r['players']:
                p=r['players'][e['player']]
                if p['first_fire_s'] is None:p['first_fire_s']=(e['match_tick']-r['start'])/60
            if e.get('type')=='kill':
                killer=e.get('killer',e.get('killer_seat'))
                if type(killer) is not int:
                    attackers=e.get('attackers') or [];killer=attackers[0] if len(attackers)==1 else None
                if killer in r['players'] and killer!=e.get('target'):r['players'][killer]['kills']+=1
                if e.get('target') in r['players']:r['players'][e['target']]['deaths']+=1

    def step(self,frame,previous):
        index=frame.get('round_index');r=self.rounds.get(index)
        if not r:return
        seats={p['seat']:p for p in frame['players']};tick=frame['match_tick'];t=(tick-r['start'])/60
        old={p['seat']:p for p in (previous or {}).get('players',[])}
        dt=(tick-previous['match_tick'])/60 if previous and previous.get('round_index')==index and previous.get('phase')=='live' else 0
        live=frame.get('phase')=='live' and 0<=t<=(r['end']-r['start'])/60
        paired=(live and 0<dt<=.2 and t<=30 and self.own//5==self.leader//5 and
                all(seats.get(s,{}).get('alive') and old.get(s,{}).get('alive') for s in self.seats))
        if paired:self.paired_seconds+=dt
        for seat,p in r['players'].items():
            me=seats.get(seat)
            if not me:continue
            pos=[me.get(k,0) for k in ('x','y','z')]
            if p['spawn'] is None and frame.get('phase') in ('buy','live'):p['spawn']=pos
            if not live or not me.get('alive') or p['spawn'] is None:continue
            distance=math.dist(pos[:2],p['spawn'][:2]);speed=math.hypot(me.get('vx',0),me.get('vy',0))
            if p['first_exit15_s'] is None and distance>15:p['first_exit15_s']=t
            if t<=45 and (not p['path'] or t-p['path'][-1][0]>=.499):p['path'].append([t,*pos])
            for site in self.map.get('sites') or []:
                if math.dist(pos,site['center'])<=site.get('radius',0):p['sites'].setdefault(site['id'],t)
            before=old.get(seat)
            if not before or not before.get('alive') or not 0<dt<=.2:continue
            travel=math.dist(pos[:2],[before.get('x',0),before.get('y',0)])
            radius=math.dist([(pos[0]+before.get('x',0))/2,(pos[1]+before.get('y',0))/2],p['spawn'][:2])
            interval_speed=math.hypot(before.get('vx',0),before.get('vy',0))
            for key,value in (('alive_seconds',dt),('path_m',travel),('moving_seconds',dt*(interval_speed>.5)),
                    ('near15_seconds',dt*(radius<=15)),('near20_seconds',dt*(radius<=20))):p[key]+=value
            if paired:
                self.paired[str(seat)].update(path_m=travel,near15_seconds=dt*(radius<=15))
            hold=p['hold']
            if speed<=.5:
                if hold and math.dist(pos,hold['position'])<=.75:hold['seconds']+=dt
                else:
                    if hold and hold['seconds']>=1:p['holds'].append(hold)
                    p['hold']={'at_s':t,'position':pos,'seconds':dt}
            elif hold:
                if hold['seconds']>=1:p['holds'].append(hold)
                p['hold']=None

    def summary(self):
        if not self.rounds:return {'status':'unavailable','reason':'No complete round boundaries'}
        roles={}
        for side in ('T','CT'):
            record={}
            for label,seat in (('own',self.own),('leader',self.leader)):
                rounds=[p for r in self.rounds.values() for s,p in r['players'].items() if s==seat and p['side']==side]
                alive=sum(p['alive_seconds'] for p in rounds);exits=[p['first_exit15_s'] for p in rounds if p['first_exit15_s'] is not None]
                record[label]={'seat':seat,'rounds':len(rounds),'alive_seconds':round(alive,3),
                    'kills':sum(p['kills'] for p in rounds),'deaths':sum(p['deaths'] for p in rounds),
                    'path_m':round(sum(p['path_m'] for p in rounds),3),
                    'near15_fraction':round(sum(p['near15_seconds'] for p in rounds)/alive,4) if alive else None,
                    'near20_fraction':round(sum(p['near20_seconds'] for p in rounds)/alive,4) if alive else None,
                    'moving_fraction':round(sum(p['moving_seconds'] for p in rounds)/alive,4) if alive else None,
                    'median_exit15_s':round(statistics.median(exits),3) if exits else None,
                    'never_exit15_rounds':sum(p['first_exit15_s'] is None for p in rounds),
                    'site_radius_rounds':sum(bool(p['sites']) for p in rounds)}
            candidates=[(i,r,r['players'][self.leader]) for i,r in self.rounds.items() if r['players'][self.leader]['side']==side]
            candidates.sort(key=lambda item:(-item[2]['kills'],item[2]['deaths'],item[2]['first_exit15_s'] or float('inf')))
            examples=[]
            for index,r,p in candidates[:2]:
                route=_simplify(p['path']);holds=p['holds']+([p['hold']] if p['hold'] and p['hold']['seconds']>=1 else [])
                examples.append({'round':index+1,'seat':self.leader,'kills':p['kills'],'deaths':p['deaths'],
                    'team_won':r['winner_team']==self.leader//5,'end_reason':r['end_reason'],
                    'spawn':p['spawn'],'exit15_s':p['first_exit15_s'],'first_fire_s':p['first_fire_s'],
                    'sites':p['sites'],'opening_path_txyz':[[round(v,3) for v in point] for point in route[:48]],
                    'path_truncated':len(route)>48,'holds':sorted(holds,key=lambda h:-h['seconds'])[:3]})
            record['leader_examples']=examples;roles[side]=record
        paired={'seconds':round(self.paired_seconds,3),'players':{s:{**{k:round(v,3) for k,v in p.items()},
            'near15_fraction':round(p['near15_seconds']/self.paired_seconds,4) if self.paired_seconds else None} for s,p in self.paired.items()}}
        return {'schema':VERSION,'status':'observed_public_routes','map_id':self.map.get('id'),
            'geometry_sha256':hashlib.sha256(json.dumps(self.map,sort_keys=True,separators=(',',':')).encode()).hexdigest(),
            'own_seat':self.own,'leader_seat':self.leader,'same_team':self.own//5==self.leader//5,
            'rounds':len(self.rounds),'by_role':roles,'paired_first30':paired,
            'definitions':'Alive live-phase consecutive endpoints <=0.2s; moving uses previous reported velocity>0.5m/s; spawn radii15/20m use interval midpoint from own start; '
                'opening paths sample at0.5s through45s and simplify with0.75m 3D tolerance. Holds need1s within0.75m. '
                'Site proximity uses public3D radius, not proof of interaction. Opposing-team role summaries are unpaired.',
            'limits':LIMITS}


@contextmanager
def _lock(folder):
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/'routes.lock').open('a') as f:
        fcntl.flock(f,fcntl.LOCK_EX)
        try:yield
        finally:fcntl.flock(f,fcntl.LOCK_UN)


def record(focus,store=None):
    public=focus.get('public_analysis') or {};movement=public.get('movement') or {};mid=focus.get('match_id')
    sources=public.get('source_files') or {}
    if (public.get('status')!='verified' or public.get('match_id')!=mid or public.get('our_seat')!=focus.get('seat') or
            movement.get('status')!='observed_public_routes' or movement.get('map_id')!=(public.get('map') or {}).get('id') or
            movement.get('own_seat')!=focus.get('seat') or not movement.get('geometry_sha256') or
            any(not sources.get(k,{}).get('sha256') for k in ('frames','events','static'))):return False
    folder=Path(store or ROOT/'state/route-learning');path=folder/'fps.json'
    entry={'match_id':mid,'created_at':focus.get('created_at'),'source_hashes':{k:v['sha256'] for k,v in sources.items()},'movement':movement}
    with _lock(folder):
        try:data=json.loads(path.read_text())
        except (OSError,ValueError):data={'schema':VERSION,'maps':{}}
        rows=data.setdefault('maps',{}).get(movement['map_id'],[])
        if next((r for r in rows if r.get('match_id')==mid),None)==entry:return False
        rows=[r for r in rows if r.get('match_id')!=mid]+[entry]
        data['maps'][movement['map_id']]=sorted(rows,key=lambda r:r.get('created_at') or '',reverse=True)[:3]
        temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
        try:temp.write_text(json.dumps(data,separators=(',',':'))+'\n');temp.replace(path)
        finally:temp.unlink(missing_ok=True)
    return True


def evidence(focus,store=None):
    public=focus.get('public_analysis') or {};map_id=(public.get('map') or {}).get('id')
    try:data=json.loads((Path(store or ROOT/'state/route-learning')/'fps.json').read_text())
    except (OSError,ValueError):data={}
    maps=data.get('maps') or {};current=public.get('movement') or {};geometry=current.get('geometry_sha256')
    verified=(public.get('status')=='verified' and public.get('match_id')==focus.get('match_id') and
              public.get('our_seat')==focus.get('seat'))
    if verified and not geometry:
        hashes={k:(public.get('source_files') or {}).get(k,{}).get('sha256') for k in ('frames','events','static')}
        for r in maps.get(map_id,[]):
            if (r.get('match_id')==focus.get('match_id') and all(hashes.values()) and r.get('source_hashes')==hashes and
                    (r.get('movement') or {}).get('own_seat')==focus.get('seat')):
                geometry=r['movement'].get('geometry_sha256');break
    rows=[r for r in maps.get(map_id,[]) if verified and geometry and
          (r.get('movement') or {}).get('geometry_sha256')==geometry]
    previews=[]
    for other,history in sorted(maps.items()):
        if not verified:break
        if other==map_id or not history:continue
        entry=history[0];movement=entry.get('movement') or {};roles={}
        for role,values in (movement.get('by_role') or {}).items():
            leader=values.get('leader') or {};examples=values.get('leader_examples') or []
            roles[role]={'leader':{k:leader.get(k) for k in ('kills','deaths','median_exit15_s','near20_fraction','moving_fraction')},
                'opening_example':{k:examples[0].get(k) for k in ('round','seat','spawn','exit15_s','first_fire_s','sites','holds')} if examples else None}
            if examples:
                roles[role]['opening_example']['path_prefix_txyz']=examples[0].get('opening_path_txyz',[])[:16]
                roles[role]['opening_example']['prefix_only']=True
        previews.append({'map_id':other,'geometry_sha256':movement.get('geometry_sha256'),
            'match_id':entry.get('match_id'),'leader_seat':movement.get('leader_seat'),'by_role':roles})
    return {'status':'map_reference_ready' if rows else 'awaiting_map_reference','exact_map_id':map_id,
        'known_maps':{k:len(v) for k,v in maps.items()},'recent_matches':rows[:2],'other_exact_map_previews':previews,
        'instruction':'Study leaders by exact map and T/CT role: compare exits, useful lanes, holds and site/contact access. '
            'Author one compact map-aware hypothesis from these references, then compare the real policy with its baseline. '
            'Detect the live public map id before selecting a map-specific action; other-map previews apply only to their labelled exact map, '
            'and unknown maps use a generic fallback. A path prefix is not a complete route. '
            'Imitate useful spatial patterns, not recorded times or enemy positions. Preserve current objectives, threat checks and fight.',
        'limits':LIMITS}


def navigation_focus(store=None):
    try:value=json.loads((Path(store or ROOT/'state/awareness')/'fps-navigation-focus.json').read_text())
    except (OSError,ValueError):return {}
    return value if isinstance(value,dict) and value.get('active') is True else {}


def probe_coverage(focus,store=None):
    """A supported-route audit concerns the exact trace/environment, not a policy."""
    try:value=json.loads((Path(store or ROOT/'state/awareness')/'fps-map-probe-coverage.json').read_text())
    except (OSError,ValueError):return {'status':'unavailable'}
    trace=focus.get('training') or {}
    if (not focus.get('match_id') or value.get('match_id')!=focus['match_id'] or
            trace.get('status')!='verified' or trace.get('match_id')!=focus['match_id'] or
            value.get('seat')!=focus.get('seat') or trace.get('seat')!=focus.get('seat') or
            not value.get('trace_sha256') or value['trace_sha256']!=trace.get('sha256') or
            value.get('probe_source_sha256')!=hashlib.sha256(Path(__file__).with_name('fps_route_probe.py').read_bytes()).hexdigest()):
        return {'status':'different_match_or_trace'}
    return value


def assess_probe_coverage(focus,store=None):
    """Do not ask a policy to solve a disconnected constant-height surrogate."""
    cached=probe_coverage(focus,store)
    if cached.get('status') in ('unsupported_ground_layer','ground_route_available'):return cached
    trace=focus.get('training') or {}
    if (trace.get('status')!='verified' or trace.get('match_id')!=focus.get('match_id') or
            type(focus.get('seat')) is not int or trace.get('seat')!=focus['seat']):return cached
    from coach import training,fps_route_probe
    raw,_=training.paths('fps',focus['match_id'],focus['seat'])
    try:prepared=fps_route_probe.prepare(raw)
    except (OSError,ValueError):return {'status':'unavailable'}
    if prepared.get('status')!='ready':return prepared
    cases=[]
    for case in prepared['scenarios']:
        free=case['free'];origin=case['grid']['origin_xy'];scale=case['grid']['cell_size_m']
        start=tuple(math.floor((case['start'][i]-origin[i])/scale) for i in (0,1))
        seen={start} if start in free else set();queue=deque(seen)
        while queue:
            x,y=queue.popleft()
            for point in ((x+1,y),(x-1,y),(x,y+1),(x,y-1)):
                if point in free and point not in seen:seen.add(point);queue.append(point)
        nearest=min((math.dist([origin[0]+(x+.5)*scale,origin[1]+(y+.5)*scale,case['start'][2]],case['goal']['center'])
                     for x,y in seen),default=None)
        cases.append({'id':case['id'],'ground_component_reaches_goal':nearest is not None and nearest<=2.8,
            'component_cells':len(seen),'nearest_goal_distance_m':round(nearest,3) if nearest is not None else None})
    result={'status':'ground_route_available' if any(c['ground_component_reaches_goal'] for c in cases) else 'unsupported_ground_layer',
        'match_id':focus['match_id'],'seat':focus['seat'],'trace_sha256':trace['sha256'],'map_id':prepared['map_id'],
        'geometry_sha256':prepared['geometry_sha256'],
        'probe_source_sha256':hashlib.sha256(Path(__file__).with_name('fps_route_probe.py').read_bytes()).hexdigest(),'cases':cases,
        'scope':'Optimistic four-neighbour connectivity in the constant-height candidate layer, without body clearance. '
            'Disconnection is a limitation of this surrogate, not proof of a real blocked route. '
            'Do not offer an impossible surrogate destination as policy-improvement headroom; use a suitable height/connector reproducer or other measurements.'}
    folder=Path(store or ROOT/'state/awareness');folder.mkdir(parents=True,exist_ok=True)
    path=folder/'fps-map-probe-coverage.json';temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:temp.write_text(json.dumps(result,separators=(',',':'))+'\n');temp.replace(path)
    finally:temp.unlink(missing_ok=True)
    return result


def prioritize(state,store=None):
    """Honor the user's navigation request using existing measured opportunities."""
    request=navigation_focus(store)
    if not request:return
    measurements=(state.get('fps_baseline_evidence') or {}).get('measurements') or []
    contract=[r for r in measurements if r.get('metric') in ('navigation_masked_connectivity','navigation_view_alignment')]
    mapped=[r for r in measurements if r.get('metric')=='map_navigation_arrival_steps']
    focus=(state.get('B' if state.get('phase')=='play_B' else 'A') or {}).get('last') or {}
    coverage=assess_probe_coverage(focus,store)
    disabled=False
    unavailable=(state.get('fps_baseline_evidence') or {}).get('unavailable_measurements') or []
    for row in mapped[:]+[r for r in unavailable if r.get('metric')=='map_navigation_arrival_steps']:
        if (coverage.get('status')=='unsupported_ground_layer' and
                coverage.get('geometry_sha256')==row.get('geometry_sha256') and
                {c['id'] for c in coverage.get('cases',[])}=={c['id'] for c in row.get('cases',[])} and
                coverage.get('cases') and all(not c.get('ground_component_reaches_goal') for c in coverage['cases'])):
            row['coverage_note']='Ground-layer model has no route to this goal. Keep as diagnostic, not actionable policy headroom.'
            if row in measurements:
                state['fps_baseline_evidence'].setdefault('unavailable_measurements',[]).append(dict(row))
                measurements.remove(row)
            if row in mapped:mapped.remove(row)
            disabled=True
    utility=[r for r in measurements if r.get('metric')=='protected_entries']
    requested=[r for r in measurements if r.get('metric') in (request.get('navigation_metrics') or [])]
    if requested and not contract:
        for row in measurements:row.pop('priority_domain',None)
        for row in requested:row['priority_domain']='navigation_recovery'
        state['fps_navigation_request']={**request,'mode':'navigation_recovery',
            'reason':'Use the requested controller response measurement alongside exact-map and own-match evidence.'}
        return
    if disabled and not contract and not (request.get('allow_utility_entry') and utility):
        for row in measurements:
            if row.get('priority_domain')=='navigation_recovery':row.pop('priority_domain',None)
        state['fps_navigation_request']={**request,'mode':'strategy_review',
            'reason':'The current exact-map surrogate cannot reach the goal. Do not force an unrelated proxy; '
                'consider other supported strategies or request an evaluation that matches the proposed plan.'}
        return
    if request.get('allow_utility_entry') and not contract:
        # A later user request can broaden the experiment without weakening a
        # failing navigation contract or suppressing the other measured jobs.
        for row in measurements:row.pop('priority_domain',None)
        state['fps_navigation_request']={**request,'mode':'navigation_and_utility_entry',
            'reason':'Evaluate navigation and utility-assisted entry as independent planned jobs; '
                'preserve functional movement, combat and objectives. No forced navigation proxy.'}
        if utility and request.get('utility_entry_match_id') and request['utility_entry_match_id']==focus.get('match_id'):
            for row in utility:row['priority_domain']='utility_entry'
            state['fps_navigation_request']['mode']='utility_entry'
        elif request.get('utility_entry_match_id'):
            state['fps_navigation_request']['goal']='Improve useful contact access through measured height-aware navigation or utility-assisted entry. The earlier match-specific utility request has expired; use current evidence and baselines.'
        return
    targets=contract or mapped or [r for r in measurements if r.get('metric') in ('navigation_arrival_steps','blocked_sustained_responses')]
    if not targets:return
    for row in measurements:row.pop('priority_domain',None)
    for row in targets:row['priority_domain']='navigation_recovery'
    state['fps_navigation_request']=request
