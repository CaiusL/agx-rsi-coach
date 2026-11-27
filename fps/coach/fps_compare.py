"""Isolated paired replay on real inputs. Scores responses, never counterfactual wins."""
import copy
import importlib.util
import json
import statistics
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from fps_signals import Contexts, Responses, action_key, SCORE_KEYS
from fps_quality import Audit, fit, comparison as quality_comparison
from gate_fps import combat_regressions
from fps_tactics import tactical_regressions
from fps_objectives import objective_regressions
from fps_encounters import calibrated_audit, compare_contact, compare_near_cue
from fps_navigation import audit as navigation_audit, compare as compare_navigation, retry_audit, compare_retry
from fps_route_probe import prepare as prepare_map_routes, audit as map_route_audit, compare as compare_map_routes
from fps_entry_sim import audit as utility_audit, compare as compare_utility
from coach import fps_corner_aim
from coach.fps_map_feature import audit as map_feature_audit


def load(folder,name):
    sys.path.insert(0,str(folder))
    # Each policy keeps its own imported geometry and learned adapter classes.
    # Reusing a helper from another ZIP invalidates source/asset attribution.
    for module_name in ('strategy','nav_geometry','nav_ml','nav_budget'):
        sys.modules.pop(module_name,None)
    book_spec=importlib.util.spec_from_file_location('strategy',folder/'strategy.py')
    book=importlib.util.module_from_spec(book_spec);book_spec.loader.exec_module(book);sys.modules['strategy']=book
    spec=importlib.util.spec_from_file_location(name,folder/'agent.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    module._comparison_strategy=book
    spec=importlib.util.spec_from_file_location('monitor',Path(__file__).with_name('gate_fps.py'))
    monitor=importlib.util.module_from_spec(spec);spec.loader.exec_module(monitor);monitor.monitor_empty_errors(module)
    module._comparison_action_error=monitor.action_error
    return module


def compare(base,candidate,traces,goal='balanced',holdout=()):
    policies=[load(base,'baseline'),load(candidate,'candidate')]
    calibrations={}
    for trace in traces:
        with trace.open() as calibration_stream:
            calibrations[trace.name]=fit(json.loads(line) for line in calibration_stream)
    # Use the same observed view bound in every production awareness fixture.
    observed=[c['visibility']['observed_half_angle_lower_bound'] for name,c in calibrations.items()
              if name not in holdout and (c.get('visibility') or {}).get('observed_half_angle_lower_bound') is not None]
    half_view=max(.95,max(observed)+.01) if observed else None
    closed_loop = []; tactics = []; navigation=[];map_navigation=[];utility=[];navigation_cues=[];navigation_retries=[]
    map_features=[map_feature_audit(folder,lambda path:load(path,'map_feature')) for folder in (base,candidate)]
    corner_aim=fps_corner_aim.compare(*(fps_corner_aim.audit(folder,load) for folder in (base,candidate)))
    development_trace=next((t for t in traces if t.name not in holdout),None)
    prepared=prepare_map_routes(development_trace) if development_trace else {'status':'unavailable'}
    for policy in policies:
        checks=[]; sys.modules['strategy']=policy._comparison_strategy
        try:
            book=getattr(policy._comparison_strategy,'STRATEGY',{}) or {}
            tactical_regressions(policy, lambda name,ok,detail: checks.append({'name':name,'ok':bool(ok),'detail':detail}),
                                 half_view=half_view if half_view is not None else .95,
                                 full_rifle=book.get('buy_style')=='full_rifle')
            objective_regressions(policy, lambda name,ok,detail: checks.append({'name':name,'ok':bool(ok),'detail':detail}))
        except Exception as exc:
            checks.append({'name':'runtime','ok':False,'detail':str(exc)[:200]})
        tactics.append(checks)
        navigation.append(navigation_audit(policy))
        navigation_cues.append(navigation_audit(policy,cues=True))
        navigation_retries.append(retry_audit(policy))
        map_navigation.append(map_route_audit(policy,prepared))
        utility.append(utility_audit(policy))
    if goal in ('combat_kda','quality'):
        for policy in policies:
            checks = []
            sys.modules['strategy'] = policy._comparison_strategy
            try:
                combat_regressions(policy, lambda name,ok,detail: checks.append({'name':name,'ok':bool(ok),'detail':detail}))
            except Exception as exc:
                checks.append({'name':'runtime','ok':False,'detail':type(exc).__name__+': '+str(exc)})
            closed_loop.append(checks)
    retargeting_validated = bool(closed_loop and closed_loop[1] and all(c['ok'] for c in closed_loop[1]))
    total=changes=0;errors=[0,0];facts=[]
    scores=[{k:0 for k in SCORE_KEYS} for _ in policies]
    encounters=[]
    for policy in policies:
        sys.modules['strategy']=policy._comparison_strategy
        try:encounters.append(calibrated_audit(policy,half_view) if half_view is not None else None)
        except Exception:encounters.append(None)
    # Sparse traces may lack pitch motion. Transfer only mechanics measured in
    # development matches under this same contract, recording that assumption.
    for trace in traces:
        calibration=calibrations[trace.name];calibration['transferred_axes']=[]
        for axis in ('dt','yaw','pitch'):
            if calibration.get(axis) is not None:continue
            known=[c[axis] for name,c in calibrations.items() if name not in holdout and c.get(axis) is not None and axis not in c.get('transferred_axes',[])]
            if known:
                calibration[axis]=statistics.median(known);calibration['transferred_axes'].append(axis)
    for trace in traces:
        contexts=Contexts();responses=[Responses(allow_defensive_guard=any(c['name']=='awareness_defensive_entry' and c['ok'] for c in checks)) for checks in tactics];calls=changed=0;combat_examples=[]
        calibration=calibrations[trace.name]
        audits=[Audit(calibration),Audit(calibration)]
        with trace.open() as stream:
            for line in stream:
                row=json.loads(line)
                if row.get('type')=='metadata':
                    p=row['participants'][0]
                    for folder,policy in zip((base,candidate),policies):
                        if policy._comparison_strategy is not None:sys.modules['strategy']=policy._comparison_strategy
                        policy.init({'contract_id':row['rules_version'],'seat':p['seat'],'role':p.get('role',0),'seed':row.get('seed',1),'weights_dir':str(folder)})
                if not isinstance(row.get('observation'),dict):continue
                context=contexts.step(row);actions=[]
                for i,policy in enumerate(policies):
                    try:
                        if policy._comparison_strategy is not None:sys.modules['strategy']=policy._comparison_strategy
                        action=policy.act(copy.deepcopy(row['observation']))
                        if policy._comparison_action_error(action):
                            errors[i]+=1;action={}
                    except Exception as exc:
                        action={'error':type(exc).__name__};errors[i]+=1
                    responses[i].step(action,context);audits[i].step(row['observation'],action);actions.append(action)
                if context['blocked'] is not None and contexts.examples:
                    example=contexts.examples[-1]
                    if example.get('episode')==context['blocked'] and 'baseline_next_waypoint' not in example:
                        memory=getattr(policies[0],'MEM',{})
                        route=memory.get('route') or []
                        if route:
                            example['baseline_next_waypoint']=route[0]
                            example['baseline_goal']=memory.get('goal')
                changed+=action_key(actions[0],row['observation']) != action_key(actions[1],row['observation']);calls+=1
                if context['ready_window'] is not None and len(combat_examples)<3 and not actions[0].get('fire') and not any(e['window']==context['ready_window'] for e in combat_examples):
                    combat_examples.append({'step':row.get('step'),'window':context['ready_window'],'weapon':context['weapon'],
                        'distance_m':context['distance_m'],'baseline_action':actions[0],'candidate_action':actions[1],
                        'note':'Visible, aligned, loaded, stationary, unblinded and recorded cooldown ready. A response opportunity, not a guaranteed hit.'})
        for i,policy in enumerate(policies):errors[i]+=len(getattr(policy,'_gate_empty_errors',[]));policy._gate_empty_errors=[]
        summary=[r.summary() for r in responses]
        for i in range(2):
            for key in SCORE_KEYS:scores[i][key]+=summary[i][key]
        quality=[a.summary() for a in audits]
        quality_gains,quality_regressions=quality_comparison(*quality,retargeting_validated=retargeting_validated)
        facts.append({'trace':trace.name,'split':'holdout' if trace.name in holdout else 'development',
            'calls':calls,'changed_actions':changed,'calibration':calibration,
            'quality':{'baseline':quality[0],'candidate':quality[1],'gains':quality_gains,'regressions':quality_regressions},
            'opportunities':{k:len(v) for k,v in contexts.opportunities.items()},'baseline':summary[0],'candidate':summary[1],
            'guard_substitutions':{k:len(responses[1].guards-responses[1].covered[k]) for k in ('blocked_responses','blocked_sustained_responses')},
            'blocked_examples':contexts.examples,'combat_examples':combat_examples,
            'recorded_motion':{**contexts.motion,'rounds_without_contact':len(contexts.live_rounds-contexts.contact_rounds),
                'live_rounds':len(contexts.live_rounds)}})
        total+=calls;changes+=changed
    # Engagement-count proxies remain diagnostic. More firing is not a promotion criterion.
    protected=('blocked_responses','blocked_sustained_responses','plant_responses','defuse_responses')
    regressions=[f'{trace["trace"]}:{k}' for trace in facts for k in protected
                 if trace['candidate'][k]+trace.get('guard_substitutions',{}).get(k,0)<trace['baseline'][k]]
    gains=[k for k in protected if scores[1][k]>scores[0][k]]
    gains+=sorted({k for trace in facts if trace['split']=='development' for k in trace['quality']['gains']})
    old_tactics={c['name']:c['ok'] for c in tactics[0]}
    for check in tactics[1]:
        name=check['name']
        if check['ok'] and not old_tactics.get(name,False):
            gains.append('navigation_recovery' if name.startswith('navigation_') else 'objective_execution' if name.startswith('objective_') else 'economy_selection' if name.startswith('economy_') else 'threat_awareness')
        if old_tactics.get(name) and not check['ok']: regressions.append('tactical:'+name)
    gains=list(dict.fromkeys(gains))
    navigation_comparison=compare_navigation(*navigation)
    if navigation_comparison['gain']:gains.append('navigation_recovery')
    navigation_cue_comparison=compare_navigation(*navigation_cues)
    if navigation_cue_comparison['gain'] and 'navigation_recovery' not in gains:gains.append('navigation_recovery')
    navigation_retry_comparison=compare_retry(*navigation_retries)
    map_navigation_comparison=compare_map_routes(*map_navigation)
    if corner_aim.get('gain'):
        gains.append('corner_aim')
    if corner_aim.get('regression'):
        regressions.append('corner_aim')
    if navigation_retry_comparison['gain']:
        if navigation_comparison.get('regression') or navigation_cue_comparison.get('regression') or map_navigation_comparison.get('lost_cases'):
            regressions.append('navigation_retry_lost_transit')
        else:gains.append('navigation_recovery')
    if map_navigation_comparison['gain'] and 'navigation_recovery' not in gains:gains.append('navigation_recovery')
    utility_comparison=compare_utility(*utility)
    if utility_comparison['gain']:
        gains.append('utility_entry')
        for label, probe in (('navigation',navigation_comparison),('map_navigation',map_navigation_comparison)):
            if probe.get('lost_cases'):regressions.append(label+':lost_arrival')
    regressions+=utility_comparison['regressions']
    near_comparison=None;entry_comparison=None
    if all(encounters):
        entry_comparison=compare_contact(*encounters)
        if entry_comparison['gain']:gains.append('encounter_entry')
        if entry_comparison['regression']:regressions.append('encounter_entry')
        near=[entry.get('near_cue') for entry in encounters]
        if all(near):
            near_comparison=compare_near_cue(*near)
            if near_comparison['gain']:gains.append('near_cue_acquisition')
            if near_comparison['regression']:regressions.append('near_cue_acquisition')
        elif near[0] and not near[1]:regressions.append('near_cue_runtime')
    elif encounters[0] and not encounters[1]:regressions.append('encounter_runtime')
    regressions += [f'{trace["trace"]}:{k}' for trace in facts for k in trace['quality']['regressions']]
    if errors[0]>errors[1]:gains.append('runtime_errors')
    reasons=[]
    if not total:reasons.append('No verified inputs')
    if errors[1]:reasons.append('Candidate runtime errors')
    fixture_gain=any(k in gains for k in ('navigation_recovery','objective_execution','economy_selection','threat_awareness','encounter_entry','near_cue_acquisition','utility_entry','corner_aim'))
    if not changes and not fixture_gain:reasons.append('No demonstrated behavior change: identical actions on the evaluation corpus and no improved closed-loop tactical response')
    if regressions:reasons.append('Response regressions: '+', '.join(regressions))
    if not gains:
        reasons.append('No measured gain in captured navigation/objective/engagement response checks')
        if utility_comparison['applicable']:
            cases=utility[1]['cases']
            reasons.append('Utility probe: '+str(sum(row['releases'] for row in cases))+' releases, '+
                str(sum(row['detonations'] for row in cases))+' detonations, protected entries '+
                str(utility_comparison['baseline'])+' → '+str(utility_comparison['candidate'])+
                '. See the per-case effect and objective results.')
    allowed_gains=('navigation_recovery','aim_control','fire_discipline','blocked_sustained_responses','economy_selection','threat_awareness','encounter_entry','near_cue_acquisition','utility_entry','corner_aim')
    if goal=='quality':allowed_gains+=('objective_execution','plant_responses','defuse_responses')
    if goal in ('combat_kda','quality') and not any(k in gains for k in allowed_gains):
        reasons.append('Combat-focused revision needs a measured aim, fire-discipline, acquisition, purchase, protected entry, recovery or (quality goal) objective gain; extra fire commands do not count')
    if goal in ('combat_kda','quality') and not any(t['quality']['candidate']['aim_samples'] for t in facts):
        reasons.append('Insufficient calibrated combat observations; quality is unknown')
    if goal in ('combat_kda','quality') and not any(t['quality']['candidate']['aligned_ready_fire'] for t in facts) and not retargeting_validated:
        reasons.append('No aligned ready firing response demonstrated on the corpus')
    if closed_loop and not retargeting_validated:
        reasons.append('Closed-loop stance, visible-part or firing-cadence regression fixtures failed')
    if holdout and not any(t['quality']['candidate']['aim_samples'] for t in facts if t['split']=='holdout'):
        reasons.append('No calibrated combat coverage in held-out matches')
    blocked_total=sum(t['opportunities']['blocked_responses'] for t in facts)
    if blocked_total>=3 and scores[0]['blocked_responses']<blocked_total*.5 and scores[1]['blocked_responses']<=scores[0]['blocked_responses'] and not (errors[0]>errors[1]) and not any(k in gains for k in ('navigation_recovery','objective_execution','threat_awareness','encounter_entry','near_cue_acquisition','utility_entry','corner_aim')):
        reasons.append('Captured blocked-motion bottleneck did not improve')
    return {'ok':not reasons,'goal':goal,'validation_stage':'offline_experiment','match_validated':False,
        'calls':total,'changed_actions':changes,'runtime_errors':errors,
        'baseline':scores[0],'candidate':scores[1],'gains':gains,'regressions':regressions,'reasons':reasons,'traces':facts,
        'closed_loop_combat': {'baseline':closed_loop[0], 'candidate':closed_loop[1]} if closed_loop else None,
        'retargeting_validated':retargeting_validated,
        'tactical_fixtures':{'baseline':tactics[0],'candidate':tactics[1]},
        'encounter_entry':{'baseline':encounters[0],'candidate':encounters[1]},
        'encounter_comparison':entry_comparison,
        'near_cue_comparison':near_comparison,
        'navigation_rollout':{'baseline':navigation[0],'candidate':navigation[1]},
        'navigation_comparison':navigation_comparison,
        'navigation_cues':{'baseline':navigation_cues[0],'candidate':navigation_cues[1]},
        'navigation_cue_comparison':navigation_cue_comparison,
        'navigation_retry':{'baseline':navigation_retries[0],'candidate':navigation_retries[1]},
        'navigation_retry_comparison':navigation_retry_comparison,
        'public_map_awareness':{'baseline':map_features[0],'candidate':map_features[1]},
        'corner_aim':corner_aim,
        'map_navigation':{'baseline':map_navigation[0],'candidate':map_navigation[1]},
        'map_navigation_comparison':map_navigation_comparison,
        'utility_entry':{'baseline':utility[0],'candidate':utility[1]},'utility_comparison':utility_comparison,
        'limitation':'Recorded-input control audits plus synthetic angular and rectangle-navigation rollouts. '
            'No changed-world engine mesh, ballistic, damage, survival or win-rate estimate. Navigation rollout '
            'regressions are diagnostic; claiming a navigation-rollout gain requires preserving its known arrivals and latency tolerance.'}


if __name__=='__main__':
    try:
        goal='combat_kda' if '--combat-kda' in sys.argv else 'quality' if '--quality' in sys.argv else 'balanced'
        holdout=[p.split('=',1)[1] for p in sys.argv[3:] if p.startswith('--holdout=')]
        result=compare(Path(sys.argv[1]),Path(sys.argv[2]),[Path(p) for p in sys.argv[3:] if not p.startswith('--')],goal,holdout)
    except Exception as exc:result={'ok':False,'reasons':[f'{type(exc).__name__}: {exc}']}
    print(json.dumps(result))
