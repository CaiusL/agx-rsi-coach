"""Small map-indexed evidence, with no cross-map performance inference."""
import json
from coach.config import ROOT

FPS_MAPS=('borgo','dust2','molo','nevaio','mirage')
RACING_MAPS=('parkland','highland','crossover')


def family(value,game):
    value=str(value or '').lower()
    choices=FPS_MAPS if game=='fps' else RACING_MAPS
    return next((m for m in choices if value==m or value.startswith(m+'-') or value=='de_'+m),None)


def evidence(game,focus=None):
    maps={m:{'matches':0,'recent':[]} for m in (FPS_MAPS if game=='fps' else RACING_MAPS)}
    records=[]
    for path in (ROOT/'state/logs'/game).glob('*.json'):
        try:data=json.loads(path.read_text())
        except (OSError,ValueError):continue
        records.append(data.get('result') or {})
    try:records+=list(json.loads((ROOT/'state'/f'{game}-map-catalog.json').read_text()).values())
    except (OSError,ValueError):pass
    if focus:records.append(focus)
    known={}
    for result in records:
        facts=(result.get('recording') or {}).get('facts') or {}
        exact=((result.get('public_analysis') or {}).get('map') or {}).get('id') if game=='fps' else facts.get('track_id')
        key=family(exact,game)
        if not key:continue
        known[result.get('match_id')]=(key,result,facts,exact)
    for key,result,facts,exact in known.values():
        row={'match_id':result.get('match_id'),'map_id':exact,'at':result.get('created_at'),
             'facts':{k:facts[k] for k in ('our_kills','our_deaths','our_opening_deaths','our_deaths_without_firing',
                'finished','retirements','max_track_wetness') if k in facts}}
        maps[key]['matches']+=1;maps[key]['recent'].append(row)
    for record in maps.values():record['recent']=sorted(record['recent'],key=lambda r:r.get('at') or '',reverse=True)[:3]
    return {'maps':maps,'latest_played_map':((focus or {}).get('public_analysis') or {}).get('map') if game=='fps' else
            (((focus or {}).get('recording') or {}).get('facts') or {}).get('track_id'),
            'rules':'Latest played map is not the next map. Match exact public map IDs when geometry matters; families are evidence categories only. '
            'Unknown maps retain global fallback. Profiles are hypotheses until evaluated on their own map. No win-rate prediction from pooled maps.'}


def record(game,focus):
    """Retain compact map facts after public analysis resolves, without raw replay."""
    if not focus.get('match_id'):return
    if game=='fps':
        from coach import fps_route_learning
        fps_route_learning.record(focus,ROOT/'state/route-learning')
    path=ROOT/'state'/f'{game}-map-catalog.json'
    try:rows=json.loads(path.read_text())
    except (OSError,ValueError):rows={}
    facts=(focus.get('recording') or {}).get('facts') or {}
    rows[focus['match_id']]={'match_id':focus['match_id'],'created_at':focus.get('created_at'),
        'public_analysis':{'map':(focus.get('public_analysis') or {}).get('map')},
        'recording':{'facts':{k:facts[k] for k in ('track_id','our_kills','our_deaths','our_opening_deaths',
            'our_deaths_without_firing','finished','retirements','max_track_wetness') if k in facts}}}
    temporary=path.with_suffix('.tmp');temporary.write_text(json.dumps(rows,ensure_ascii=False));temporary.replace(path)
