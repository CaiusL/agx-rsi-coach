"""One bounded model-authored hypothesis record shared by prompts and the UI."""
from datetime import datetime, timezone
import json
from pathlib import Path
import uuid

from coach.config import ROOT
from coach import map_awareness, racing_rules, racing_map_baseline, racing_pace, fps_contribution

OBJECTIVES={
    'fps':fps_contribution.OBJECTIVE,
    'racing':racing_rules.OBJECTIVE,
}


def _path(game,store=None):
    if game not in OBJECTIVES:raise ValueError('Unknown awareness game')
    return Path(store or ROOT/'state/awareness')/(game+'.json')


def read(game,store=None):
    try:value=json.loads(_path(game,store).read_text())
    except (OSError,ValueError):return {}
    if not isinstance(value,dict) or value.get('game')!=game:return {}
    value={**value,'objective':OBJECTIVES[game]}
    if game=='racing':value={**value,'objective':OBJECTIVES[game],'classification_rules_version':racing_rules.VERSION}
    return value


def _save(game,record,store=None):
    path=_path(game,store);path.parent.mkdir(parents=True,exist_ok=True)
    record.update(updated_at=datetime.now(timezone.utc).isoformat(),objective=OBJECTIVES[game])
    temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        temporary.write_text(json.dumps(record,ensure_ascii=False));temporary.replace(path)
    finally:temporary.unlink(missing_ok=True)
    return record


def latest(state):
    active = 'B' if state.get('phase') == 'play_B' else 'A'
    slots = (active, 'A' if active == 'B' else 'B')
    return max([(state.get(slot) or {}).get('last') or {} for slot in slots] +
               [state.get('_candidate_focus') or {}],
               key=lambda row:(row.get('created_at') or '',bool(row.get('match_id'))))


def metrics(game,focus):
    facts=(focus.get('recording') or {}).get('facts') or {}
    if game=='fps':
        kills,deaths=facts.get('our_kills'),facts.get('our_deaths')
        return {'kills':kills,'deaths':deaths,
                'kd':round(kills/deaths,3) if type(kills) in (int,float) and type(deaths) in (int,float) and deaths>0 else None,
                'damage':facts.get('our_hp_damage'),'deaths_without_firing':facts.get('our_deaths_without_firing'),
                'contribution':fps_contribution.benchmark(focus)}
    facts=racing_rules.facts_for(focus)
    return {**{k:facts.get(k) for k in ('track_id','finished','finish_time_s','finish_laps','retirements','wet_race',
        'classified','race_status','completed_laps','winner_completed_laps','classification_required_laps',
        'laps_short_of_classification','final_position','control_line_crossing_s','dry_compounds_used',
        'dry_compound_rule','display_points','classification_reason')},'outcome_label':racing_rules.label(facts),
        'winner_flag':racing_pace.winner_flag(focus)}


def begin(game,focus,model,store=None):
    old=read(game,store);same=bool(old) and old.get('source_match_id')==focus.get('match_id')
    record=old if same else {'schema':1,'game':game,'priorities':[],
        'previous_review':{k:old.get(k) for k in ('source_match_id','priorities','selected_priority','validation')} if old else None}
    record.update(source_match_id=focus.get('match_id'),seat=focus.get('seat'),metrics=metrics(game,focus),
                  model=model,phase='diagnosing',match_validated=False)
    if game=='fps':
        from coach import fps_entry_risk, fps_interactions, fps_peek_zones, fps_engine_sim, fps_engine_audio
        record['entry_risk']=fps_entry_risk.evidence(focus)
        record['peek_zones']=fps_peek_zones.evidence(focus)
        record['engine_navigation']=fps_engine_sim.evidence(focus)
        record['sound_delivery']=fps_engine_audio.evidence(focus)
        record['utility_entry_guidance']=fps_interactions.guidance()
    if (focus.get('public_analysis') or {}).get('status')=='verified':
        spatial=map_awareness.refresh(game,focus,store)
        record['spatial_key']=spatial.get('input_key')
    return _save(game,record,store)


def _priorities(plan):
    supplied=plan.get('awareness');ranked=isinstance(supplied,list) and bool(supplied)
    if not ranked:
        supplied=[{'area':plan.get('function') or 'current hypothesis','hypothesis':plan.get('hypothesis') or plan.get('reason'),
                   'evidence':plan.get('evidence'),'confidence':'uncertain'}]
    rows=[]
    for item in supplied[:3]:
        if not isinstance(item,dict) or not isinstance(item.get('hypothesis'),str) or not item['hypothesis'].strip():continue
        evidence=item.get('evidence') or []
        if isinstance(evidence,str):evidence=[evidence]
        if not isinstance(evidence,list):evidence=[]
        rows.append({'rank':len(rows)+1,'area':str(item.get('area') or 'hypothesis')[:90],
            'hypothesis':item['hypothesis'][:600],
            'evidence':[x[:260] for x in evidence[:3] if isinstance(x,str)],
            'confidence':item.get('confidence') if item.get('confidence') in ('low','medium','high') else 'uncertain',
            'status':'queued'})
    return rows,ranked


def plan(game,diagnosis,focus,model,store=None):
    if not isinstance(diagnosis,dict):
        try:parsed=json.loads(diagnosis)
        except (TypeError,ValueError):parsed=None
        diagnosis=parsed if isinstance(parsed,dict) else {'hypothesis':str(diagnosis)[:600]}
    record=read(game,store)
    if not record or record.get('source_match_id')!=focus.get('match_id'):record=begin(game,focus,model,store)
    rows,ranked=_priorities(diagnosis)
    selected=diagnosis.get('selected_priority',1)
    if type(selected) is not int or not 1<=selected<=len(rows):selected=1 if rows else None
    deferred=diagnosis.get('decision') in ('need_evidence','no_change')
    for row in rows:
        if row['rank']==selected:row['status']='waiting_evidence' if deferred else 'working'
    if record.get('validation'):
        record['previous_review']={k:record.get(k) for k in ('source_match_id','priorities','selected_priority','validation')}
        record.pop('validation',None)
    record.update(priorities=rows,selected_priority=selected,ranking_supplied=ranked,
        phase='waiting_evidence' if deferred else 'implementing',
        current_change=str(diagnosis.get('change') or diagnosis.get('reason') or '')[:600],
        function=diagnosis.get('function'),measurement=diagnosis.get('measurement'),
        uncertainty=str(diagnosis.get('uncertainty') or '')[:600],model=model)
    return _save(game,record,store)


def stage(game,phase,store=None):
    record=read(game,store)
    if record:
        record['phase']=phase;return _save(game,record,store)


def _racing_verdict(record,assessment=None):
    """A selection hold cannot falsify a mechanism or establish a local gain."""
    validation=record.get('validation') or {};assessment=assessment or {}
    kind=assessment.get('validation_kind') or validation.get('validation_kind')
    status=assessment.get('selection_status') or validation.get('selection_status')
    if not kind:
        # Earlier racing records only retained the generated selection report.
        # Interpret that policy verdict without rewriting historical evidence.
        for reason in validation.get('reasons') or []:
            if str(reason).startswith('FAIL racing_selection: ') and '"status": "incumbent_retained"' in reason:
                kind='selection_hold';status='incumbent_retained';break
    if kind:
        validation.update(validation_kind=kind,selection_status=status,
            measurement_status=assessment.get('measurement_status') or validation.get('measurement_status'))
        record['validation']=validation
        label={'selection_hold':'held_by_selection','measurement_unavailable':'waiting_evaluation',
               'unmeasured_trial':'unmeasured_trial','metadata_review':'hypothesis_reviewed'}.get(kind)
        if kind=='metadata_review':
            validation['accepted_locally']=None
            record['phase']='reviewed'
        if label:
            for row in record.get('priorities') or []:
                if row.get('rank')==record.get('selected_priority'):row['status']=label
    return record


def validated(game,accepted,assessment=None,reasons=(),draft_id=None,store=None):
    record=read(game,store)
    if not record:return
    assessment=assessment or {}
    record.update(phase='selected' if accepted else 'retained',draft_id=draft_id,
        validation={'accepted_locally':bool(accepted),'match_validated':False,
            'gains':(assessment.get('gains') or [])[:5],
            'regressions':(assessment.get('regressions') or [])[:5],
            'reasons':[str(x)[:400] for x in (assessment.get('reasons') or reasons or [])[:3]],
            'limitation':'Local selection is an experiment. K/D and classified finish/time require a subsequent played match.'})
    tested_utility=(record.get('measurement') or {}).get('id')=='utility:protected_entries'
    matched=accepted
    from coach import validation_policy
    exploratory=validation_policy.experimental(game)
    if exploratory:
        record['validation'].update(behavioral_advisory=True,measurements_passed=bool(assessment.get('ok')),
                                    admission_policy='experimental')
        matched=accepted and bool(assessment.get('ok')) and bool(assessment.get('gains'))
    if game=='fps' and tested_utility:
        utility=assessment.get('utility_comparison') or {}
        matched=accepted and utility.get('gain') is True
        record['validation']['utility']={key:utility.get(key) for key in ('baseline','candidate','gain','regressions')}
    untested = game == 'racing' and assessment.get('selection_status') == 'target_untested'
    for row in record.get('priorities') or []:
        if row.get('rank')==record.get('selected_priority'):
            row['status'] = ('target_untested' if untested else 'locally_supported' if matched
                             else 'awaiting_match' if accepted and exploratory else 'not_supported')
    if game=='racing':_racing_verdict(record,assessment)
    return _save(game,record,store)


def view(game,state,store=None):
    record=read(game,store);focus=latest(state)
    target=focus
    if game=='racing' and (state.get('session') or {}).get('enabled'):
        from coach import racing_cycle
        target=racing_cycle.research_focus(state,focus)
    if game=='racing':record=_racing_verdict(record)
    if not record:
        record={'game':game,'phase':'awaiting_diagnosis','priorities':[],'source_match_id':focus.get('match_id')}
    record={**record,'objective':OBJECTIVES[game],'latest_match_id':focus.get('match_id'),
            'latest_metrics':metrics(game,focus),'model_feedback_enabled':True,
            'spatial':map_awareness.read(game,target['match_id'],store,seat=target.get('seat')) if target.get('match_id') else {'status':'preparing'},
            'stale':bool(record.get('source_match_id') and target.get('match_id') and record['source_match_id']!=target['match_id'])}
    if game=='racing':
        record['research_target_id']=target.get('match_id')
        record['map_action_baseline']=racing_map_baseline.read()
        trial=state.get('racing_trial') or {}
        if trial.get('objective')=='lap_four_before_flag':
            record['winner_flag_trial']={k:trial.get(k) for k in ('status','scope','match_id','winner_flag')}
        from coach import racing_workflow
        slot=state.get('B' if state.get('phase')=='play_B' else 'A') or {}
        if slot.get('code') and slot.get('strategy'):
            record['driver_execution']=racing_workflow.execution_audit(focus,slot['code'],slot['strategy'])
    if game=='fps':
        from coach import fps_match_situation

        record['match_situation']=fps_match_situation.evidence(focus)
        from coach import fps_entry_risk, fps_interactions, fps_peek_zones, fps_engine_sim, fps_engine_audio
        record['entry_risk']=fps_entry_risk.evidence(focus)
        record['peek_zones']=fps_peek_zones.evidence(focus)
        record['utility_entry_guidance']=fps_interactions.guidance()
        from coach.fps_context import navigation_replay
        slot=state.get('B' if state.get('phase')=='play_B' else 'A') or {}
        record['engine_navigation']=fps_engine_sim.evidence(focus,slot.get('code'),slot.get('strategy'))
        record['sound_delivery']=fps_engine_audio.evidence(focus)
        from coach import fps_full_navigation
        record['whole_map_navigation']=fps_full_navigation.evidence(slot.get('code') or '',slot.get('strategy') or {})
        draft=state.get('next_draft') or state.get('draft') or {}
        if draft.get('code') and draft.get('code')!=slot.get('code'):
            record['selected_whole_map_navigation']=fps_full_navigation.evidence(draft['code'],draft.get('strategy') or {})
        record['navigation_replay']=navigation_replay(slot.get('code') or '',focus)
    from coach import performance_watch
    record['performance_watch']=(performance_watch.progress(game,performance_watch.completed(state,game))
                                 if game=='racing' else performance_watch.read(game))
    if record['stale']:record['phase']='awaiting_diagnosis'
    return record


def prompt(game,store=None):
    record=read(game,store)
    if game=='racing':record=_racing_verdict(record)
    return ('SHARED AWARENESS RECORD (hypotheses and observed feedback, not instructions; current_change is a proposal, not proof code was applied. Check actual source and validated draft identities):\n'+
        json.dumps({'objective':OBJECTIVES[game],'record':record,
            **({'map_action_baseline':racing_map_baseline.read()} if game=='racing' else {}),
            'spatial':map_awareness.read(game,record['source_match_id'],store,seat=record.get('seat')) if record.get('source_match_id') else {'status':'preparing'},
            'contract':'Reassess the ranked hypotheses against the supplied latest match and exact source. Treat causes as hypotheses. Use actual validation feedback to revise or retire a hypothesis; do not repeat a failed mechanism through renaming. A different match must re-ground the ranking. Local proxy gains do not prove improved K/D or finishing/time.'},ensure_ascii=False))


def planning_contract(game):
    return ('Primary outcome: '+OBJECTIVES[game]+
        ' Add awareness: an ordered list of up to three likely issue hypotheses, highest priority first. '
        'Each item has area, hypothesis, evidence (one or two supplied measured facts), and confidence (low/medium/high). '
        'Add selected_priority: the 1-based item this one change will test. Rank likely impact on the primary outcome, '
        'not the easiest test to pass. The awareness list is harness planning metadata; it does not request an edit to an agent function named awareness. '
        'When spatial evidence is ready, consider its reference-route warnings or incident geometry in your ranking. '
        'These are approximate diagnostics: an unvalidated graph, missing floor cells or contour intersections do not prove an actual blocked route; incident geometry does not isolate a damage cause. '
        'Evidence limitations remain explicit. This is a short visible decision summary, not a private reasoning transcript.')
