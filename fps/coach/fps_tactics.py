"""Closed-loop response fixtures for observed economy and surprise-contact failures.

These use legal seat inputs. They establish responses, never engine kills or wins.
"""
import copy
import math

PRICES = {'ak47':2700, 'm4a1':2900, 'm4a4':2900, 'galilar':1800, 'mp9':1250,
          'armor':650, 'helmet':1000, 'defusekit':400}


def base_observation(side='defend'):
    return {'phase':'live', 'round_index':0, 'round_tick':1200, 'match_tick':1200,
            'seat':0, 'side':side, 'me':{'alive':True, 'hp':100., 'x':0., 'y':0., 'z':0.,
                'yaw':0., 'pitch':0., 'vx':0., 'vy':0., 'grounded':True, 'armor':100,
                'cash':0, 'ammo':30, 'active_slot':0,
                'weapons':[{'id':'m4a1', 'ammo':30, 'reserve':90, 'shot_ready':0}, None, None]},
            'visible':[], 'sounds':[], 'bomb':{'state':'held'},
            'map':{'sites':[{'id':'A','center':[0.,0.,0.],'radius':6.}],
                   'spawns':{'T':[{'position':[-25.,0.,0.]}], 'CT':[{'position':[25.,0.,0.]}]},
                   'nav':{'nodes':[], 'edges':[]}}}


def tactical_regressions(agent, record, *, half_view=.95, full_rifle=True):
    navigation_connectivity(agent,record)
    navigation_view_alignment(agent,record)
    full_buy_rifles = (('attack', ('ak47',)), ('defend', ('m4a1', 'm4a4')))
    for side, primaries in full_buy_rifles if full_rifle else ():
        agent.init({'contract_id':'rsi-fps-5.5','seat':0})
        obs = base_observation(side); obs['phase']='buy'; me=obs['me']
        me.update(cash=10000, armor=0, helmet=False, weapons=[None,{'id':'pistol','ammo':20},None], active_slot=1)
        bought=[]
        for i in range(20):
            obs['round_tick']=obs['match_tick']=i*3
            action=agent.act(copy.deepcopy(obs)); item=action.get('buy')
            price = 350 if item == 'helmet' and me['armor'] >= 100 else PRICES.get(item)
            if price is None or me['cash'] < price: continue
            me['cash']-=price; bought.append(item)
            if item in ('ak47','m4a1','m4a4','galilar','mp9'):
                me['weapons'][0]={'id':item,'ammo':30,'reserve':90}; me['active_slot']=0
            elif item=='armor': me['armor']=100
            elif item=='helmet': me['armor'], me['helmet'] = 100, True
            elif item=='defusekit': me['has_kit']=True
        held=(me['weapons'][0] or {}).get('id')
        helmet = me.get('helmet', False)
        kit = me.get('has_kit', False)
        equipped = helmet or (side == 'defend' and kit)
        record('economy_full_buy_'+side, held in primaries and me['armor']>=50 and equipped,
               f'$10000 {side}: bought={bought}, primary={held}, armor={me["armor"]}, helmet={helmet}, kit={kit}. '
               'A declared full-rifle strategy must execute its affordable buy; no predicted duel outcome.')
    for name, target_yaw, damage, sound in (
        ('rear_damage', math.pi, True, None),
        ('near_left_sound', math.pi/2, False, {'type':'footstep','direction':'left','distance_band':'near'}),
        ('defensive_entry', math.pi, False, None),
    ):
        agent.init({'contract_id':'rsi-fps-5.5','seat':0})
        obs=base_observation(); acquired=None; fired=None
        enemy={'seat':1,'alive':True,'x':12*math.cos(target_yaw),'y':-12*math.sin(target_yaw),
               'z':0., 'crouch':False, 'parts':['chest']}
        for i in range(40):
            tick=1200+3*i; obs['round_tick']=obs['match_tick']=tick
            if damage and i==1: obs['me']['hp']=75.
            obs['sounds']=[sound] if sound and i==1 else []
            error=(target_yaw-obs['me']['yaw']+math.pi)%(2*math.pi)-math.pi
            obs['visible']=[enemy] if abs(error)<half_view else []
            if obs['visible'] and acquired is None: acquired=round(i*.05,3)
            action=agent.act(copy.deepcopy(obs))
            obs['me']['yaw']+=max(-1,min(1,action.get('yaw_rate',0)))*.15
            obs['me']['pitch']+=max(-1,min(1,action.get('pitch_rate',0)))*.1
            if action.get('fire') and obs['visible'] and abs(error)<.05 and fired is None:
                fired=round(i*.05,3)
        record('awareness_'+name, acquired is not None and acquired<=1.25 and fired is not None and fired<=1.5,
               f'Acquired={acquired}s, first aimed fire={fired}s after {name}; visibility half-angle={half_view} rad. '
               'Open-space angular response only; no inferred hidden coordinates, damage, cover or win-rate model.')


def navigation_connectivity(agent,record):
    """One paired helper contract for the reproduced temporary-node-mask failure.

    This is a known-clear toy graph, not proof public source adjacency is safe.
    A mask may prefer a detour; it must not silently destroy the only route.
    """
    if not all(hasattr(agent,k) for k in ('pathfind','build_nav','MEM')):return
    def query(edges,blocked):
        agent.init({'contract_id':'rsi-fps-5.5','seat':0})
        nodes=[{'id':str(i),'position':p} for i,p in enumerate([[0.,0.,0.],[4.,0.,0.],[8.,0.,0.],[4.,4.,0.]])]
        mapping={'nav':{'nodes':nodes,'edges':[{'from':str(a),'to':str(b),'kind':'walk'} for a,b in edges]}}
        ns,by,adj=agent.build_nav(mapping)
        agent.MEM.update(tick=1200,blocked_waypoints={tuple(nodes[i]['position']):1800 for i in blocked})
        route=agent.pathfind(nodes[0]['position'],nodes[2]['position'],ns,by,adj)
        return route
    chain=query([(0,1),(1,2)],[1]);detour=query([(0,1),(1,2),(0,3),(3,2)],[1]);disconnected=query([(0,1)],[])
    good_chain=bool(chain and [4.,0.,0.] in chain and chain[-1]==[8.,0.,0.])
    good_detour=bool(detour and [4.,4.,0.] in detour and [4.,0.,0.] not in detour and detour[-1]==[8.,0.,0.])
    connectors=navigation_connectors(agent)
    record('navigation_masked_connectivity',good_chain and good_detour and not disconnected and all(r['ok'] for r in connectors),
           f'Known-clear graph: masked-only-corridor recovered={good_chain}, available detour preferred={good_detour}, '
           f'genuinely disconnected stays empty={not disconnected}. Returned corridor={chain}, detour={detour}, disconnected={disconnected}. '
           'Temporary masks are soft planning evidence, not physical wall proof. '
           'Keep valid graph waypoints; a direct [goal] list does not recover graph connectivity. '
           'Known-clear alternate start connectors around an explicit tall wall: '+str(connectors)+'. '
           'Euclidean nearest-node distance does not establish that its connector is traversable. '
           'The route must remain nonempty and its connectors must avoid this supplied box. '
           'These explicit flat boxes are not triangle-mesh collision or real traversal certification.')


def navigation_connectors(agent):
    """Reproduce a recorded Nevaio connector crossing a published eight-metre wall."""
    cases=[]
    for rotate,floor,offset in ((r,z,o) for r in (False,True) for z,o in ((0.,0.),(0.,-.00189),(3.,0.))):
        def point(x,y):return [-y,x,floor] if rotate else [x,y,floor]
        start=point(78.3,27.699);start[2]+=offset;goal=point(52.,26.)
        nodes=[{'id':str(i),'position':point(x,y)} for i,(x,y) in enumerate(((76.,34.),(64.,34.),(64.,24.),(52.,26.)))]
        box={'id':'connector-wall','x':-28.5 if rotate else 81.,'y':81. if rotate else 28.5,
             'z':floor,'w':1. if rotate else 30.,'d':30. if rotate else 1.,'h':8.}
        mapping={'boxes':[box],'nav':{'nodes':nodes,'edges':[
            {'from':str(a),'to':str(b),'kind':'walk'} for a,b in ((0,1),(1,2),(2,3))]}}
        agent.init({'contract_id':'rsi-fps-5.5','seat':0})
        ns,by,adj=agent.build_nav(mapping);agent.MEM.update(map=mapping,tick=1200,blocked_waypoints={})
        route=agent.pathfind(start,goal,ns,by,adj)
        def intersects(a,b):
            lo,hi=0.,1.
            for axis,center,width in ((0,box['x'],box['w']),(1,box['y'],box['d'])):
                low,high=center-width/2-.3,center+width/2+.3;delta=b[axis]-a[axis]
                if abs(delta)<1e-12:
                    if a[axis]<low or a[axis]>high:return False
                else:
                    t1,t2=sorted(((low-a[axis])/delta,(high-a[axis])/delta));lo=max(lo,t1);hi=min(hi,t2)
                    if lo>hi:return False
            return True
        points=[start]+list(route or [])
        hits=sum(intersects(a,b) for a,b in zip(points,points[1:]))
        cases.append({'scenario':'blocked_connector','rotated':rotate,'floor_z':floor,'foot_offset':offset,'route':route,'box_crossings':hits,
            'ok':bool(route) and route[-1]==goal and not hits})
        if floor==offset==0.:
            # A parallel segment outside the box is clear; a slab test must
            # not turn its unrelated axis into a false obstacle/detour.
            a,c,b=point(60.,24.),point(50.,26.),point(60.,34.)
            parallel={'boxes':[box],'nav':{'nodes':[{'id':str(i),'position':p} for i,p in enumerate((a,c,b))],
                'edges':[{'from':str(x),'to':str(y),'kind':'walk'} for x,y in ((0,2),(0,1),(1,2))]}}
            agent.init({'contract_id':'rsi-fps-5.5','seat':0});ns,by,adj=agent.build_nav(parallel)
            agent.MEM.update(map=parallel,tick=1200,blocked_waypoints={});clear=agent.pathfind(a,b,ns,by,adj)
            length=sum(math.dist(x,y) for x,y in zip([a]+list(clear or []),list(clear or [])))
            cases.append({'scenario':'clear_parallel','rotated':rotate,'route':clear,'distance_m':round(length,3),
                'ok':bool(clear) and clear[-1]==b and length<=11.})
            # The connector's existing 0.3m body-clearance contract also applies
            # when the center line misses the original wall. Keep a clear detour
            # available so conservative expansion cannot pass by returning [] .
            a,near,c,b=point(64.,29.1),point(80.,29.1),point(64.,34.),point(98.,29.1)
            grazing={'boxes':[box],'nav':{'nodes':[{'id':str(i),'position':p} for i,p in enumerate((a,near,c,b))],
                'edges':[{'from':str(x),'to':str(y),'kind':'walk'} for x,y in ((0,1),(1,3),(0,2),(2,3))]}}
            agent.init({'contract_id':'rsi-fps-5.5','seat':0});ns,by,adj=agent.build_nav(grazing)
            agent.MEM.update(map=grazing,tick=1200,blocked_waypoints={});route=agent.pathfind(a,b,ns,by,adj)
            points=[a]+list(route or []);hits=sum(intersects(x,y) for x,y in zip(points,points[1:]))
            cases.append({'scenario':'clearance_graze','rotated':rotate,'route':route,'box_crossings':hits,
                'ok':bool(route) and route[-1]==b and not hits})
    return cases


def navigation_view_alignment(agent,record):
    """Known-clear retake transit must progress without prolonged rear-facing travel.

    This permits a turn-in-place, strafing and brief rear checks. No enemy,
    damage or near threat cue justifies watching a stale map entry throughout.
    """
    cases=[]
    for rotation,layout,phase in ((r,k,p) for r in (0.,math.pi/2,-math.pi/2)
            for k,p in (('straight','retake'),('detour','retake'),('straight','defense_transit'),
                        ('corner','corner_entry'))):
        def point(x,y=0.):return [x*math.cos(rotation)+y*math.sin(rotation),-x*math.sin(rotation)+y*math.cos(rotation),0.]
        agent.init({'contract_id':'rsi-fps-5.5','seat':0})
        obs=base_observation();me=obs['me'];me['yaw']=rotation+math.pi
        coordinates=[(0.,0.),(8.,0.),(16.,0.),(24.,0.)] if layout=='straight' else [(0.,0.),(0.,12.),(16.,12.),(24.,12.)]
        if layout=='corner':
            coordinates=[(0.,0.),(4.,0.),(4.,16.),(4.,24.)]
            me['yaw']=rotation+math.pi/2
        nodes=[{'id':str(i),'position':point(x,y)} for i,(x,y) in enumerate(coordinates)]
        target=nodes[-1]['position']
        obs['map']={'sites':[{'id':'A','center':target,'radius':4.}],
            'spawns':{'T':[{'position':point(-24.) if layout=='straight' else point(40.,0.)}],'CT':[{'position':point(0.)}]},
            'nav':{'nodes':nodes,'edges':[{'from':str(i),'to':str(i+1),'kind':'walk'} for i in range(3)]}}
        worst_away=away=0.;rear_distance=travel=0.;closest=24.;defuse_ticks=0;entry_away=0.
        for i in range(320):
            tick=1200+i*3;obs['match_tick']=obs['round_tick']=tick
            obs['bomb']=({'state':'planted','position':target,'site':'A','fuse_end_tick':3900}
                         if phase=='retake' else {'state':'held'})
            distance=math.hypot(me['x']-target[0],me['y']-target[1]);closest=min(closest,distance)
            action=agent.act(copy.deepcopy(obs));action=action if isinstance(action,dict) else {}
            me['yaw']+=max(-1,min(1,action.get('yaw_rate',0)))*.15
            forward=max(-1,min(1,action.get('move_forward',0)));right=max(-1,min(1,action.get('move_right',0)))
            speed=2.5 if action.get('crouch') else 5.
            vx=speed*(forward*math.cos(me['yaw'])+right*math.sin(me['yaw']))
            vy=speed*(-forward*math.sin(me['yaw'])+right*math.cos(me['yaw']))
            displacement=math.hypot(vx,vy)*.05
            if phase=='corner_entry' and math.dist([me['x'],me['y']],nodes[1]['position'][:2])<6. and displacement>.02:
                ahead=nodes[2]['position']
                view_error=abs((math.atan2(-(ahead[1]-me['y']),ahead[0]-me['x'])-me['yaw']+math.pi)%(2*math.pi)-math.pi)
                if view_error>math.pi/2:entry_away+=.05
            if distance>5. and displacement>.02:
                travel+=displacement
                error=abs((math.atan2(-vy,vx)-me['yaw']+math.pi)%(2*math.pi)-math.pi)
                if error>math.pi/2:
                    rear_distance+=displacement;away+=.05;worst_away=max(worst_away,away)
                else:away=0.
            else:away=0.
            me['x']+=vx*.05;me['y']+=vy*.05;me['vx']=vx;me['vy']=vy
            if action.get('use')=='defuse' and distance<=2.8 and math.hypot(vx,vy)<.5:defuse_ticks+=1
        ratio=rear_distance/max(.01,travel)
        arrived=closest<=2.8 and defuse_ticks>=20 if phase=='retake' else closest<=8.
        cases.append({'phase':phase,'layout':layout,'rotation':round(rotation,3),'closest_m':round(closest,3),'defuse_ticks':defuse_ticks,
            'rear_travel_fraction':round(ratio,3),'longest_rear_travel_s':round(worst_away,3),
            'entry_moving_away_view_s':round(entry_away,3),
            'ok':arrived and worst_away<=1. and ratio<=.25 and (phase!='corner_entry' or entry_away<=.15+1e-9)})
    failures=[c for c in cases if not c['ok']]
    record('navigation_view_alignment',not failures,
           f'{len(cases)-len(failures)}/{len(cases)} known-clear retake/transit/corner cases passed. '
           'Failing cases first: '+str(failures)+
           '. entry_moving_away_view_s means translation while the camera points >90deg away from the next leg, not motion away from a point. '+
           '. Reach the located bomb and settle to defuse, or progress to the defended site vicinity (8m tolerance for positioning). '
           'Keep prolonged travel oriented along movement; a static spawn/entry estimate alone does not justify sustained backwards transit. '
           'At a known-clear corner with no threat cue, allow a brief rear check (0.15s moving) but orient toward the next leg before sustained exposure; stopping forever fails arrival. '
           'Brief rear checks, strafing and orienting before moving are allowed. No prescribed peek count. '
           'Flat response fixture only; no real collision, damage or win prediction.')
