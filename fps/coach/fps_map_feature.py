"""Exercise public map-data consumption through ordinary FPS observations."""
import copy
import json
import math
from pathlib import Path
import shutil
import tempfile

from coach import fps_peek_zones
from coach.fps_tactics import base_observation
from coach.gate_fps import action_error


def audit(folder,loader):
    asset=Path(folder)/fps_peek_zones.ASSET
    numeric=Path(folder)/fps_peek_zones.BUNDLE_ASSET
    if not asset.exists() and not numeric.exists():return {'applicable':False,'covered_maps':0,'cases':[]}
    if numeric.exists():
        import numpy as np
        with np.load(numeric,allow_pickle=False) as archive:catalog=json.loads(archive['json_utf8'].tobytes().decode('utf-8'))
    else:catalog=json.loads(asset.read_text())
    cases=[];errors=[]
    with tempfile.TemporaryDirectory(prefix='fps-map-feature-') as temporary:
        root=Path(temporary);folders=[]
        for mode in ('public','empty'):
            target=root/mode
            shutil.copytree(folder,target,ignore=shutil.ignore_patterns('__pycache__'))
            folders.append(target)
        for map_id,row in list(catalog['maps'].items())+[("unknown-map-reference",next(iter(catalog['maps'].values())))]:
            anchor=next((r['position'] for r in row['landmarks'] if r.get('id')=='A'),row['cells'][0][:3])
            pair=None
            for cell in sorted(row['cells'],key=lambda p:(p[0]-anchor[0])**2+(p[1]-anchor[1])**2):
                possible=[p for p in row['cells'] if 2.<math.dist(p[:2],cell[:2])<5. and abs(p[2]-cell[2])<.4]
                if possible:
                    pair=cell,min(possible,key=lambda p:math.dist(p[:2],cell[:2]));break
            if pair is None:
                cases.append({'map_id':map_id,'aligned_camera_responses':0,'changed_camera_responses':0,'reason':'No supported close region'});continue
            cell,region=pair;position=cell[:3];opposition=[position[0]-25.,position[1],position[2]]
            bearing=math.atan2(-(region[1]-position[1]),region[0]-position[0]);changed=aligned=used=0
            for offset,pitch in ((-.4,-.4),(-.4,.4),(.4,-.4),(.4,.4)):
                poses=[]
                for index,target in enumerate(folders):
                    sample={**row,'cells':[region]}
                    data={'schema':1,'maps':{row['map_id']:sample}} if index==0 else {'schema':1,'maps':{}}
                    fps_peek_zones.write_catalog(target,data,numeric=numeric.exists())
                    policy=loader(target)
                    policy.init({'contract_id':'rsi-fps-5.5','seat':0,'role':0,'seed':1,'weights_dir':str(target)})
                    obs=base_observation();obs['me'].update(x=position[0],y=position[1],z=position[2],yaw=bearing-offset,pitch=pitch)
                    obs['map'].update(id=map_id,sites=[{'id':'A','center':opposition,'radius':6.}],
                        spawns={'T':[{'position':opposition}],'CT':[{'position':position}]})
                    obs['bomb']={'state':'planted','position':opposition,'site':'A','fuse_end_tick':6000}
                    for step in range(8):
                        obs['round_tick']=obs['match_tick']=1200+step*3
                        obs['sounds']=[]
                        try:
                            action=policy.act(copy.deepcopy(obs));problem=action_error(action)
                            if problem or getattr(policy,'_gate_empty_errors',[]):raise ValueError(problem or 'Suppressed policy error')
                        except Exception as exc:
                            errors.append(type(exc).__name__+': '+str(exc)[:150]);action={}
                        obs.pop('map',None)
                        obs['me']['yaw']+=action.get('yaw_rate',0)*.15
                        obs['me']['pitch']+=action.get('pitch_rate',0)*.1
                    poses.append((obs['me']['yaw'],obs['me']['pitch']))
                influenced=any(abs(a-b)>.05 for a,b in zip(*poses));changed+=influenced
                error=abs(math.atan2(math.sin(bearing-poses[0][0]),math.cos(bearing-poses[0][0])))
                distance=math.dist(region[:2],position[:2]);eye=position[2]+1.62
                low=math.atan2(region[2]+.5-eye,distance);high=math.atan2(region[2]+1.75-eye,distance)
                in_view=error<.2 and low<=poses[0][1]+math.pi/4 and high>=poses[0][1]-math.pi/4
                aligned+=in_view;used+=influenced and in_view
            cases.append({'map_id':map_id,'changed_camera_responses':changed,'aligned_camera_responses':aligned,
                          'influenced_aligned_responses':used,'views':4,'decisions_per_view':8})
    known=[r for r in cases if r['map_id']!='unknown-map-reference'];fallback=cases[-1].get('views')==4 and cases[-1]['changed_camera_responses']==0
    covered=sum(r.get('influenced_aligned_responses',0)>0 for r in known)
    return {'applicable':True,'covered_maps':covered,
        'map_count':len(known),'fallback_preserved':fallback,'errors':errors[:3],'cases':cases,
        'ok':covered==len(known) and fallback and not errors,
        'limits':'Capability test compares the same agent with a single public-region subset and an empty catalog through act. '
            'A map is covered when public data changes at least one quiet-transit response toward its supplied region, with its body-height band in vertical view. '
            'All four tested camera-pose outcomes are disclosed; a policy may conservatively decline some poses. '
            'A held position isolates camera response over 0.4s; it does not test traversal or active threats, which have separate checks. Public map IDs and candidate floors are reference observations. '
            'This establishes map-data influence and unknown-map fallback; enemy presence, native visibility and improved match results remain unmeasured.'}
