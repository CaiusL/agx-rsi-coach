"""Geometry-first racing action estimates; advisory, never engine rollouts."""
import hashlib
import json
import math
from pathlib import Path
import numpy as np

from coach.config import ROOT
from coach import racing_assets

STORE=ROOT/'state/awareness/racing-map-baseline.json'
VERSION=1
LIMITS=('Map/NPZ reference estimates, not AGX engine simulation or an optimal racing line. '
        'Warm soft-tyre reference, constant fuel and isolated car. Steering is geometric feedforward only; '
        'feedback, slip, traffic, damage, load transfer, tyre evolution, energy and pit entry are not simulated. '
        'Acceleration demand is not a throttle/brake pedal command. Lap time and finishing remain unvalidated.')


def estimate(data,plan,book,wetness):
    """Interpolate the existing speed envelope; do not invent a grip coefficient."""
    if not 0<=wetness<=1:raise ValueError('Invalid wetness')
    length=float(data['length_m']);n=int(plan['n_nodes']);ds=float(plan['ds'])
    if n<3 or abs(plan['L']-length)>.1 or abs(ds*n-length)>.1:raise ValueError('Map and plan station coordinates disagree')
    points=data['centerline'];stations=np.asarray([p['s_m'] for p in points])
    if len(points)<3 or np.any(np.diff(stations)<=0):raise ValueError('Invalid map station ordering')
    sample=np.arange(n)*ds
    def interp(key):
        values=np.asarray([p[key] for p in points],dtype=float)
        if not np.isfinite(values).all():raise ValueError('Invalid map geometry')
        return np.interp(sample,np.r_[stations,stations[0]+length],np.r_[values,values[0]])
    curvature,grade=interp('curvature_1pm'),interp('grade_dz_ds')
    left,right=interp('half_width_left_m'),interp('half_width_right_m')
    if np.any(left<=0) or np.any(right<=0):raise ValueError('Invalid road width')
    speeds=np.asarray(plan['compound_speeds']['soft'],dtype=float)
    if speeds.shape!=(5,n) or not np.isfinite(speeds).all() or np.any(speeds<=0):raise ValueError('Invalid reference speed envelope')
    u=wetness*4;band=min(3,int(u));fraction=u-band
    fuel=book.get('fuel_load_kg',plan['reference_fuel'])
    load=math.sqrt((plan['dry_mass']+plan['reference_fuel'])/(plan['dry_mass']+fuel))
    reference=(speeds[band]*(1-fraction)+speeds[band+1]*fraction)*load*book.get('race_margin',1.)
    # Forward envelope derivative gives net longitudinal demand; gravity is
    # shown separately. Neither is a simulated response or a pedal setting.
    acceleration=(np.roll(reference,-1)**2-reference**2)/(2*ds)
    gravity=9.81*grade/np.sqrt(1+grade**2)
    steer=np.arctan(plan['wheelbase']*curvature)/plan['steer_max']
    rows=[{'s_m':round(float(sample[i]),2),'target_speed_mps':round(float(reference[i]),3),
        'geometric_steer_ff':round(float(np.clip(steer[i],-1,1)),5),
        'net_acceleration_demand_mps2':round(float(acceleration[i]),3),
        'grade_compensation_mps2':round(float(gravity[i]),3),
        'lateral_demand_mps2':round(float(reference[i]**2*abs(curvature[i])),3),
        'curvature_1pm':round(float(curvature[i]),6),'grade':round(float(grade[i]),5),
        'half_width_left_m':round(float(left[i]),2),'half_width_right_m':round(float(right[i]),2)} for i in range(n)]
    selected=[]
    for i in np.argsort(acceleration)[:min(40,n)]:
        if any(min(abs(sample[i]-sample[j]),length-abs(sample[i]-sample[j]))<80 for j in selected):continue
        selected.append(int(i))
        if len(selected)==5:break
    return {'samples':n,'speed_range_mps':[round(float(reference.min()),2),round(float(reference.max()),2)],
        'max_abs_geometric_steer':round(float(np.max(abs(steer))),4),
        'braking_reference_samples':[rows[i] for i in selected if acceleration[i]<0],
        'reference_samples':rows}


def build(book,store=None,code=None):
    from coach.bundle import ensure_racing_template
    from coach.racing_driver import unpack
    from coach.strategies import effective_racing_book
    template=ensure_racing_template();driver=racing_assets.module_at('map_estimate_driver',template/'agent.py')
    report={'schema':VERSION,'method':'map geometry + existing warm reference envelope',
            'strategy_name':book.get('name'),'used_setup_fields':['race_margin','fuel_load_kg'],
            'driver_sha256':hashlib.sha256(unpack(code)[1].encode() if code else (template/'agent.py').read_bytes()).hexdigest(),
            'book_sha256':hashlib.sha256(json.dumps({k:v for k,v in book.items() if k not in ('name','thesis')},sort_keys=True).encode()).hexdigest(),
            'limits':LIMITS,'tracks':{}}
    for track in racing_assets.TRACKS:
        path=ROOT/'racing/agx-racing-kit/data'/f'racing-{track}.mapdata.json'
        raw=path.read_bytes();data=json.loads(raw)
        plan=driver.load_plan(racing_assets.ASSETS/track)['plan'];effective=effective_racing_book(book,track)
        report['tracks'][track]={'map_sha256':hashlib.sha256(raw).hexdigest(),'length_m':data['length_m'],
            'conditions':{name:estimate(data,plan,effective,wet) for name,wet in [('dry',0.),('damp',.25),('wet',.75)]}}
    from coach.continuous import write
    write(Path(store or STORE),report)
    return report


def read():
    try:
        result=json.loads(STORE.read_text())
        if result.get('schema')!=VERSION:return {'status':'preparing'}
        # Full arrays stay local; the model and UI receive the same summary.
        return {'status':'ready',**{k:v for k,v in result.items() if k!='tracks'},
            'tracks':{track:{**{k:v for k,v in item.items() if k!='conditions'},
                'conditions':{name:{k:v for k,v in value.items() if k!='reference_samples'}
                    for name,value in item['conditions'].items()}} for track,item in result['tracks'].items()}}
    except (OSError,ValueError,KeyError,TypeError):return {'status':'preparing'}
