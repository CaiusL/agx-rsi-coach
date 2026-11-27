"""Published race classification rules, separate from finish-event arrival order."""
import math
import json
from pathlib import Path
import uuid

RULES_URL='https://agx.cool/#/competitions/1eb91364-950b-5725-aa4b-3501b16860ec/rules'
ORDER=('Completed laps come first. At a normal finish, equal laps are ordered by last actual control-line crossing. '
       'At the absolute deadline on equal laps, finishers retain crossing order ahead of running cars, '
       'then retirees. Running and retired cars are ordered by progress into their lap, '
       'with later retirement breaking equal-progress retirement ties.')
OBJECTIVE=(ORDER+' '
           'Classification requires floor(0.9 × winner completed laps); after the flag finish the current lap. '
           'Unclassified cars receive zero display points. Dry finishers must use two different dry compounds. '
           'Eligible retirees retain their lap-based rank; a car still running at the absolute deadline is unfinished, not retired. '
           'Display points are separate from the platform rating.')
DRY_COMPOUNDS={'soft','medium','hard'}
VERSION=1


def count(value):
    return value if type(value) is int and value>=0 else None


def threshold(winner_laps):
    laps=count(winner_laps)
    return laps*9//10 if laps is not None else None


def classify(car,winner_laps,wet_race,compounds,closure_reason=None):
    """Use a complete terminal replay; never derive retirement from non-classification."""
    laps=count(car.get('lap'));required=threshold(winner_laps)
    dry=sorted(DRY_COMPOUNDS.intersection(compounds))
    operational=car.get('classification_status') or car.get('status')
    if operational=='unclassified':operational=None
    terminal=car.get('status');reason=None
    compound_status=('waived_wet' if wet_race is True else
                     'not_applicable_nonfinisher' if operational in ('retired','running') else
                     'met' if wet_race is False and len(dry)>=2 else 'not_met' if wet_race is False else 'unknown')
    if terminal=='disqualified' or operational=='disqualified':classified=False;reason='disqualified'
    elif terminal=='unclassified':classified=False;reason='platform_unclassified'
    elif type(car.get('classified')) is bool:classified=car['classified']
    elif required is None or laps is None:classified=None
    elif laps<required:classified=False;reason='below_lap_threshold'
    elif compound_status=='not_met':classified=False;reason='dry_compound_rule'
    elif compound_status=='unknown':classified=None
    else:classified=True
    if classified is False and reason=='platform_unclassified':
        if required is not None and laps is not None and laps<required:reason='below_lap_threshold'
        elif compound_status=='not_met':reason='dry_compound_rule'
    crossing=car.get('classification_crossing_s')
    if type(crossing) not in (int,float) or not math.isfinite(crossing):crossing=None
    return {'classification_rules_version':VERSION,'classification_basis':'terminal_public_replay',
            'classified':classified,'classification_reason':reason,'race_status':operational,
            'completed_laps':laps,'winner_completed_laps':winner_laps,'classification_required_laps':required,
            'laps_short_of_classification':max(0,required-laps) if required is not None and laps is not None else None,
            'final_position':car.get('position'),'control_line_crossing_s':crossing,
            'dry_compounds_used':dry,'dry_compound_rule':compound_status,'race_closure_reason':closure_reason,
            'display_points':0 if classified is False else None}


def facts_for(focus):
    """Prefer verified matching final replay data; retain unknown historical fields."""
    facts=dict((focus.get('recording') or {}).get('facts') or {})
    public=focus.get('public_analysis') or {}
    if (public.get('status')=='verified' and public.get('match_id')==focus.get('match_id') and
            public.get('our_seat',public.get('seat'))==focus.get('seat')):
        result=public.get('our_result') or {}
        if result.get('classification_rules_version')==VERSION:
            facts.update(result)
    if 'completed_laps' not in facts:facts['completed_laps']=facts.get('finish_laps')
    if 'race_status' not in facts:
        retired=any(row.get('phase')=='race' for row in facts.get('retirements') or [])
        facts['race_status']='retired' if retired else 'finished' if facts.get('finished') is True else None
    facts.setdefault('classified',None)
    facts.setdefault('classification_required_laps',threshold(facts.get('winner_completed_laps')))
    return facts


def needs_recovery(facts):
    if type(facts.get('classified')) is bool:return not facts['classified']
    return facts.get('finished') is False


def reconcile(focus,logs=None):
    """Persist a verified final replay's derived facts, retaining the played book."""
    facts=facts_for(focus)
    if facts.get('classification_rules_version')!=VERSION:return False
    from coach import recording
    rec=focus.setdefault('recording',{})
    if rec.get('facts')==facts:return False
    rec.update(facts=facts,text=recording._racing_text(facts))
    if logs is not None:
        mid=str(uuid.UUID(focus['match_id']));path=Path(logs)/(mid+'.json')
        try:logged=json.loads(path.read_text())
        except (OSError,ValueError):return True
        if (logged.get('result') or {}).get('match_id')==mid:
            logged['result'].update(recording=rec,public_analysis=focus.get('public_analysis'))
            temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
            try:temp.write_text(json.dumps(logged,ensure_ascii=False));temp.replace(path)
            finally:temp.unlink(missing_ok=True)
    return True


def label(facts):
    classified=facts.get('classified');status=facts.get('race_status')
    if classified is False:return 'Unclassified'+(' · retired' if status=='retired' else ' · running at deadline' if status=='running' else '')
    if classified is True:return 'Classified'+(' · retired' if status=='retired' else ' · running at deadline' if status=='running' else ' finish' if status=='finished' else '')
    return 'Retired · classification unknown' if status=='retired' else 'Finished · classification unverified' if facts.get('finished') is True else 'Classification unknown'
