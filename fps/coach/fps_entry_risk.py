"""Exposure-normalized historical entry danger; never a live enemy location feed."""
from collections import Counter
import math


class PeekAudit:
    def __init__(self,events,map_id,seat):
        self.map_id=map_id;self.seat=seat;self.cells={};self.cursor=0
        self.damage=sorted([e for e in events if (e.get('type')=='hit' and e.get('target')==seat) or
            (e.get('type')=='kill' and e.get('target')==seat)],key=lambda e:e['match_tick'])
        self.attack={e['round_index']:e.get('attack_team') for e in events if e.get('type')=='round_start'}
        self.utility=Counter(e.get('kind') for e in events if e.get('type')=='throw' and e.get('player')==seat)
        self.self_flashes=sum(e.get('type')=='flash' and e.get('target')==seat for e in events)

    def cell(self,player,index):
        side='T' if self.attack.get(index)==self.seat//5 else 'CT'
        key=(side,math.floor(player['x']/4),math.floor(player['y']/4),math.floor(player.get('z',0)/1.5))
        if key not in self.cells:self.cells[key]={'side':side,'center':[key[1]*4+2,key[2]*4+2,key[3]*1.5+.75],
            'rounds':set(),'seconds':0.,'deaths':0,'hit_events':0,'incoming_behind_view':0}
        return self.cells[key]

    def step(self,frame,previous):
        current={p['seat']:p for p in frame['players']};me=current.get(self.seat)
        if not me:return
        old={p['seat']:p for p in (previous or {}).get('players',[])}
        before=old.get(self.seat);idx=frame.get('round_index');tick=frame['match_tick']
        if previous and idx==previous.get('round_index') and previous.get('phase')==frame.get('phase')=='live':
            dt=(tick-previous['match_tick'])/60
            if before and before.get('alive') and me.get('alive') and 0<dt<=.2:
                cell=self.cell(before,idx);cell['seconds']+=dt;cell['rounds'].add(idx)
        while self.cursor<len(self.damage) and self.damage[self.cursor]['match_tick']<=tick:
            event=self.damage[self.cursor];self.cursor+=1
            if event.get('round_index')!=idx:continue
            pose=before if before and previous.get('round_index')==idx else me
            cell=self.cell(pose,idx);cell['rounds'].add(idx)
            if event['type']=='kill':cell['deaths']+=1
            else:
                cell['hit_events']+=1;attacker=old.get(event.get('player')) or current.get(event.get('player'))
                if attacker:
                    bearing=math.atan2(-(attacker['y']-pose['y']),attacker['x']-pose['x'])
                    cell['incoming_behind_view']+=abs(math.atan2(math.sin(bearing-pose['yaw']),math.cos(bearing-pose['yaw'])))>math.pi/2

    def summary(self):
        areas=[]
        for cell in self.cells.values():
            if not cell['deaths'] and not cell['hit_events']:continue
            rounds=len(cell['rounds']);seconds=cell['seconds']
            areas.append({**{k:v for k,v in cell.items() if k not in ('rounds','seconds')},
                'observed_rounds':rounds,'alive_exposure_seconds':round(seconds,3),
                'deaths_per_observed_round':round(cell['deaths']/rounds,4) if rounds else None,
                'deaths_per_alive_minute':round(cell['deaths']*60/seconds,3) if seconds>=1 else None,
                'confidence':'limited' if rounds<3 else 'repeated_observation'})
        areas.sort(key=lambda r:(r['observed_rounds']>=3,r['deaths'],r['hit_events']),reverse=True)
        return {'status':'observed_entry_risk','map_id':self.map_id,'own_seat':self.seat,
            'bin_size_xyz_m':[4,4,1.5],'areas':areas,'actual_own_throws':dict(self.utility),
            'flash_events_affecting_us':self.self_flashes,
            'limits':'Own-seat historical damage/death areas, separated by role and height. Rates use observed rounds/exposure, '
                'not a causal enemy advantage or calibrated probability. Hit events confirm past attacks, not current enemy sight. '
                'No enemy private observations or inferred coordinates enter live inputs. Sparse areas remain uncertain. '
                'Use as an exact-map prior for a legal-cue entry/utility experiment; avoid self/team flash and loss of objective progress.'}


def evidence(focus):
    public=focus.get('public_analysis') or {};risk=public.get('entry_risk') or {}
    if (public.get('status')=='verified' and public.get('match_id')==focus.get('match_id') and
            public.get('our_seat')==focus.get('seat') and risk.get('map_id')==(public.get('map') or {}).get('id') and
            risk.get('own_seat')==focus.get('seat')):
        return risk
    return {'status':'unavailable','reason':'Verified exact-map own-seat entry analysis is not ready.'}
