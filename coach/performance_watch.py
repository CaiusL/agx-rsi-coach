"""Durable progress for the user's live match-monitoring task.

Run explicitly while monitoring; this module schedules nothing and submits nothing.
"""
from datetime import datetime,timezone
import json
from pathlib import Path
from coach.config import ROOT
from coach import outcomes,racing_rules

STORE=ROOT/'state/performance-watch.json'


def read(game=None):
    try:row=json.loads(STORE.read_text())
    except (OSError,ValueError):row={}
    return (row.get('games') or {}).get(game,{}) if game else row


def completed(state,game,logs=None):
    rows={r['match_id']:dict(r) for r in state.get('match_outcomes',[]) if r.get('match_id') and r.get('status')=='succeeded'}
    feedback={r['match_id']:r for r in state.get('racing_official_feedback',[]) if r.get('match_id')}
    versions={(r['version_id'],r['bundle_sha256']):r.get('version')
              for r in (state.get('counted_series') or {}).get('releases',[])
              if r.get('version_id') and r.get('bundle_sha256')}
    if game=='racing' and logs is not None:
        for mid in list(rows)[-8:]:
            try:result=json.loads((Path(logs)/(mid+'.json')).read_text()).get('result') or {}
            except (OSError,ValueError):continue
            if result.get('match_id')==mid:rows[mid].update(result)
    for slot in ('A','B'):
        result=(state.get(slot) or {}).get('last') or {};mid=result.get('match_id')
        if mid and result.get('status')=='succeeded':rows.setdefault(mid,{}).update(result)
    result=[]
    for mid,row in rows.items():
        item={'match_id':mid,'created_at':row.get('created_at') or row.get('finished_at'),'outcome':outcomes.outcome(game,row)}
        if game=='racing':
            facts=racing_rules.facts_for(row);position=facts.get('final_position') or facts.get('finish_position')
            if type(position) is not int and type(row.get('rank')) is int:position=row['rank']+1
            item.update(position=position,classified=facts.get('classified'),race_status=facts.get('race_status'),
                        position_basis=facts.get('classification_basis') or 'published_result')
            if official:=feedback.get(mid):
                for key in ('position','scope','laps','race_status','classified','damage_retirement'):
                    if official.get(key) is not None:item[key]=official[key]
                item['version']=versions.get((official.get('version_id'),official.get('bundle_sha256')))
                if official.get('position') is not None:item['position_basis']='official_feedback'
        result.append(item)
    return sorted(result,key=lambda r:(r.get('created_at') or '',r['match_id']))


def progress(game,rows):
    if game=='fps':
        streak=0
        for row in reversed(rows):
            if row['outcome']!='win':break
            streak+=1
        return {'target':'Two consecutive completed match wins','current':min(2,streak),'required':2,
            'met':streak>=2,'window':rows[-2:],'witness_matches':[r['match_id'] for r in rows[-2:]] if streak>=2 else []}
    window=rows[-4:];top=[r for r in window if type(r.get('position')) is int and 1<=r['position']<=3]
    return {'target':'Two official top-three finishes within four completed races','current':len(top),'required':2,
        'met':len(top)>=2,'window':window,'witness_matches':[r['match_id'] for r in top] if len(top)>=2 else []}


def refresh(states=None,store=None):
    from coach.continuous import write
    target=Path(store or STORE);previous={}
    try:previous=json.loads(target.read_text())
    except (OSError,ValueError):pass
    now=datetime.now(timezone.utc).isoformat();report={'schema':1,'started_at':previous.get('started_at',now),'updated_at':now,'games':{}}
    for game in ('fps','racing'):
        old=(previous.get('games') or {}).get(game) or {}
        if old.get('achieved_at'):
            report['games'][game]=old
            continue
        state=(states or {}).get(game)
        if state is None:
            try:state=json.loads((ROOT/'state'/f'{game}.json').read_text())
            except (OSError,ValueError):state={}
        current=progress(game,completed(state,game,ROOT/'state/logs/racing' if game=='racing' else None))
        if current['met']:current['achieved_at']=now
        report['games'][game]=current
    report['complete']=all(g['met'] for g in report['games'].values())
    write(target,report)
    return report


if __name__=='__main__':
    report=refresh()
    print(json.dumps({'complete':report['complete'],'games':{g:{k:v.get(k) for k in ('target','current','required','met','achieved_at','window')} for g,v in report['games'].items()}}))
