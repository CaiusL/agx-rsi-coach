"""Closed-loop angular contact probes. No fire-command or kill reward."""
import copy
import math
try:from .fps_tactics import base_observation
except ImportError:from fps_tactics import base_observation


# Independent of the planner's requested 30/36-tick development probes. These
# changed first-near-cue observations arrived after the current source's alert
# expired but before it accepted another cue in a verified own-seat trace.
NEAR_CUE_GAPS=(33,39,42,45,48,51,54)
NEAR_CUE_BASIS={
    'match_id':'78cf2105-8417-455d-81e0-b187adb9c1bc','seat':9,
    'trace_sha256':'3476af12566a5325337dc81bc76c44c1a66e5cbe6545470d6e648945fcbc4150',
    'source_sha256':'387dde0e2e49aa5c10ff603dafb4915f9993031eddf2d43eda84d21067262d1a',
    'changed_near_cue_observations_by_gap':{33:1,39:5,42:3,45:4,48:1,51:1,54:2}}


def positional_sound(kind, relative_bearing, distance_m):
    """Encode positional stereo using the replay-verified simulator deadband."""
    lateral = math.sin(relative_bearing)
    direction = 'center' if abs(lateral) < .20 else 'left' if lateral > 0 else 'right'
    distance_band = 'near' if distance_m < 8 else 'mid' if distance_m < 20 else 'far'
    return {'type': kind, 'direction': direction, 'distance_band': distance_band}


def audit(agent,half_view=.45,turn_step=.15):
    cases=[]
    for direction,bearing in [('left',b) for b in (.7,1.2,2.)]+[('right',b) for b in (-.7,-1.2,-2.)]+[('back',b) for b in (2.5,math.pi,-2.5)]:
        for initial in (0.,.7):
            agent.init({'contract_id':'rsi-fps-5.5','seat':0})
            obs=base_observation();obs['me']['yaw']=initial
            target=initial+bearing;acquired=None;facing=0;samples=[]
            for step in range(50):
                obs['match_tick']=obs['round_tick']=1200+3*step
                error=(target-obs['me']['yaw']+math.pi)%(2*math.pi)-math.pi
                # A hidden fixture target is never supplied until inside the view cone.
                obs['visible']=[{'seat':1,'alive':True,'x':6*math.cos(target),'y':-6*math.sin(target),
                    'z':0.,'crouch':False,'parts':['chest']}] if abs(error)<half_view else []
                obs['sounds']=[positional_sound('footstep',error,6.)] if step==0 else []
                if obs['visible'] and acquired is None:acquired=step
                if acquired is None and abs(error)<.65:facing+=1
                action=agent.act(copy.deepcopy(obs))
                if step in (0,9,19,29,39,49):
                    memory=getattr(agent,'MEM',{})
                    samples.append({'step':step,'match_tick':obs['match_tick'],'yaw':obs['me']['yaw'],
                        'yaw_rate':action.get('yaw_rate',0),'visible':bool(obs['visible']),
                        'controller_tick':memory.get('tick'),'alert_until':memory.get('alert_until'),
                        'alert_yaw':memory.get('alert_yaw'),'alert_sweep_until':memory.get('alert_sweep_until'),
                        'alert_sweep_dir':memory.get('alert_sweep_dir'),'escape_until':memory.get('escape_until')})
                obs['me']['yaw']+=max(-1,min(1,action.get('yaw_rate',0)))*turn_step
                obs['me']['pitch']+=max(-1,min(1,action.get('pitch_rate',0)))*.1
            # 'cue' is the historical scenario key; 'back' is a geometry cohort only.
            cases.append({'cue':direction,'observed_initial_direction':positional_sound('footstep',bearing,6.)['direction'],
                          'bearing':bearing,'initial_yaw':initial,'acquired':acquired is not None,
                          'acquisition_steps':acquired if acquired is not None else 50,'precontact_facing_steps':facing,'_samples':samples})
    examples=[{k:v for k,v in r.items() if k!='_samples'}|{'controller_samples':r['_samples']}
              for r in sorted(cases,key=lambda r:r['acquisition_steps'],reverse=True)[:3]]
    for r in cases:r.pop('_samples')
    return {'cases':cases,'acquired':sum(r['acquired'] for r in cases),
            'acquisition_steps':sum(r['acquisition_steps'] for r in cases),
            'lower_bound_steps':sum(max(0,math.ceil((abs(r['bearing'])-half_view)/turn_step-1e-9)) for r in cases),
            'half_view_rad':half_view,'yaw_step_rad':turn_step,
            'diagnostic_examples':examples,
            'limits':'Synthetic open-space angular acquisition. The agent hears coarse stereo (left/right/center); front and rear can sound identical. Scenario labels and target bearings are evaluator-only. The 0.2 center deadband follows the verified listener replay. No route, firing or win-rate measurement.'}


def compare(before,after):
    # Each mirrored/rotated cue must be non-worse; average gains cannot hide a blind side.
    regressions=any(b['acquisition_steps']>a['acquisition_steps'] for a,b in zip(before['cases'],after['cases']))
    gain=after['acquired']>before['acquired'] or after['acquisition_steps']<before['acquisition_steps']-2
    for a,b in zip(before.get('view_sensitivity',[]),after.get('view_sensitivity',[])):
        _,regressed=compare(a,b)
        regressions=regressions or regressed
    return gain and not regressions,regressions


def compare_near_cue(before,after):
    return _compare_acquisition(before,after,near=True)


def compare_contact(before,after):
    """Production selection; the legal-reference proof deliberately stays strict."""
    return _compare_acquisition(before,after,near=False)


def _compare_acquisition(before,after,*,near):
    """Pair scenarios by identity, then distinguish coverage from bounded latency."""
    identity=('cue_gap_ticks','cue','offset_from_rear','initial_yaw','bearing','target_yaw')
    expected={}
    wrap=lambda value:(value+math.pi)%(2*math.pi)-math.pi
    for gap in (NEAR_CUE_GAPS if near else (69,)):
        for cue in ('left','right'):
            for side in (-1,1):
                for yaw in (0.,.7):
                    bearing=wrap(math.pi+side*1.2)
                    expected[(gap,'refresh_'+cue,side*1.2,yaw,bearing,wrap(yaw+math.pi+side*1.2))]=30
    if not near:
        for cue,bearings in (('left',(.7,1.2,2.)),('right',(-.7,-1.2,-2.)),('back',(2.5,math.pi,-2.5))):
            for bearing in bearings:
                for yaw in (0.,.7):expected[(None,cue,None,yaw,bearing,None)]=50
    errors=[];views=[]
    half_view=before.get('half_view_rad')
    if type(half_view) not in (int,float) or not math.isfinite(half_view) or not 0<half_view<=math.pi:
        errors.append('Missing or invalid primary view calibration')
    cones=(sorted({max(half_view,math.pi/3),max(half_view,math.pi/2)}-{half_view})
           if type(half_view) in (int,float) and math.isfinite(half_view) else [])
    wider=[audit.get('view_sensitivity',[]) for audit in (before,after)]
    if any(sorted(r.get('half_view_rad',-1) for r in rows)!=cones for rows in wider):
        errors.append('Missing or mismatched wider-view coverage')
    groups=[(before,after)]+[(a,b) for a in wider[0] for b in wider[1]
                           if a.get('half_view_rad')==b.get('half_view_rad')]
    def cohorts(pairs,key):
        result=[]
        for value in sorted({a[key] for a,b in pairs}):
            rows=[(a,b) for a,b in pairs if a[key]==value]
            result.append({key:value,'cases':len(rows),
                'baseline':{'acquired':sum(a['acquired'] for a,b in rows),'acquisition_steps':sum(a['acquisition_steps'] for a,b in rows)},
                'candidate':{'acquired':sum(b['acquired'] for a,b in rows),'acquisition_steps':sum(b['acquisition_steps'] for a,b in rows)},
                'baseline_acquired_tail_steps':max([0]+[a['acquisition_steps'] for a,b in rows if a['acquired']]),
                'candidate_previously_acquired_tail_steps':max([0]+[b['acquisition_steps'] for a,b in rows if a['acquired']]),
                'lost_acquired':sum(a['acquired'] and not b['acquired'] for a,b in rows),
                'delayed_cases':sum(b['acquisition_steps']>a['acquisition_steps'] for a,b in rows)})
        return result
    for index,(a,b) in enumerate(groups):
        ca=a.get('cases') or [];cb=b.get('cases') or []
        if a.get('half_view_rad')!=b.get('half_view_rad'):
            errors.append(f'View {index}: mismatched view angle')
        valid=True
        for side,audit,cases in (('baseline',a,ca),('candidate',b,cb)):
            ids=[tuple(r.get(k) for k in identity) for r in cases]
            if len(cases)!=len(expected) or set(ids)!=set(expected) or len(set(ids))!=len(ids):
                errors.append(f'View {index} {side}: incomplete or duplicate case/cohort identities');valid=False
                continue
            if any(type(r.get('acquired')) is not bool or type(r.get('acquisition_steps')) is not int or
                   not 0<=r['acquisition_steps']<=expected[key] or
                   (not r['acquired'] and r['acquisition_steps']!=expected[key]) or
                   (r['acquired'] and r['acquisition_steps']==expected[key]) for r,key in zip(cases,ids)):
                errors.append(f'View {index} {side}: invalid acquisition evidence');valid=False
            elif (audit.get('acquired')!=sum(r['acquired'] for r in cases) or
                  audit.get('acquisition_steps')!=sum(r['acquisition_steps'] for r in cases)):
                errors.append(f'View {index} {side}: aggregate does not match cases');valid=False
        if not valid:continue
        candidate_cases={tuple(r.get(k) for k in identity):r for r in cb}
        pairs=[(r,candidate_cases[tuple(r.get(k) for k in identity)]) for r in ca]
        deltas=[y['acquisition_steps']-x['acquisition_steps'] for x,y in pairs]
        views.append({'half_view_rad':a['half_view_rad'],'case_count':len(pairs),
            'baseline':{k:a[k] for k in ('acquired','acquisition_steps')},
            'candidate':{k:b[k] for k in ('acquired','acquisition_steps')},
            'lost_acquired':sum(x['acquired'] and not y['acquired'] for x,y in pairs),
            'delayed_cases':sum(delta>0 for delta in deltas),'improved_cases':sum(delta<0 for delta in deltas),
            'worst_delay_steps':max([0]+deltas),'worst_delay_seconds':max([0]+deltas)*3/60,
            'gap_cohorts':cohorts(pairs,'cue_gap_ticks') if near else [],'direction_cohorts':cohorts(pairs,'cue')})
    lost=any(v['lost_acquired'] or v['candidate']['acquired']<v['baseline']['acquired'] for v in views)
    aggregate_worse=any(v['candidate']['acquisition_steps']>v['baseline']['acquisition_steps'] for v in views)
    protected=not errors and bool(views) and not lost and not aggregate_worse
    primary=views[0] if views else None
    coverage_first=bool(protected and primary['candidate']['acquired']>primary['baseline']['acquired'] and
                        primary['candidate']['acquisition_steps']<primary['baseline']['acquisition_steps'])
    # At a coverage ceiling, judge latency within each semantic cohort. A faster
    # average cannot hide a slower blind side or extend the existing slow tail.
    bounded=bool(protected and all(
        c['candidate']['acquisition_steps']<=c['baseline']['acquisition_steps'] and
        c['candidate_previously_acquired_tail_steps']<=c['baseline_acquired_tail_steps']
        for v in views for c in v['direction_cohorts']+v['gap_cohorts']))
    delayed=any(v['delayed_cases'] for v in views)
    regression=bool(not protected or (delayed and not (coverage_first or bounded)))
    gain=bool(not regression and (coverage_first or primary['candidate']['acquisition_steps']<primary['baseline']['acquisition_steps']-2))
    tradeoff=bool(not regression and delayed)
    status=('rejected' if regression else
            'coverage_gain_with_latency_tradeoffs' if coverage_first and tradeoff else
            'coverage_gain' if coverage_first else
            'bounded_latency_gain' if gain and tradeoff else
            'strict_non_regressing_gain' if gain else 'no_measured_gain')
    return {'gain':gain,'regression':regression,
        'selection_status':status,
        'coverage_first_eligible':coverage_first,'latency_tradeoff_accepted':tradeoff,
        'decision_ticks':3,'physics_ticks_per_second':60,
        'worst_delay_seconds':max([0]+[v['worst_delay_seconds'] for v in views]),
        'views':views,'evidence_errors':errors,
        'risks':['Some previously acquired cases take longer; this can matter in combat.'] if tradeoff else [],
        'policy':'Primary-view coverage gain with lower total latency; wider views preserve coverage and total latency, including ties at a coverage ceiling. No previously acquired target may be lost. Latency-only tradeoffs must preserve each direction/gap cohort total and its previously acquired slow tail. A latency gain needs more than two saved decision steps. Legal-reference priority proof stays strict.',
        'limitation':'Open-space synthetic angular acquisition. Cohorts identify historical scenario labels; back denotes target geometry, never a sound field delivered to a policy. Individual cases can be delayed. Match survival and win rates are unmeasured.'}


def calibrated_audit(agent,half_view,turn_step=.15):
    class CueReference:
        def init(self,context):self.direction=0
        def act(self,obs):
            if obs.get('sounds'):self.direction=-1 if obs['sounds'][0]['direction']=='right' else 1
            return {'yaw_rate':0 if obs.get('visible') else self.direction}
    def combined(policy,cone):
        result=audit(policy,cone,turn_step);refreshed=refresh_audit(policy,cone,turn_step)
        result['cases']+=refreshed['cases'];result['acquired']+=refreshed['acquired'];result['acquisition_steps']+=refreshed['acquisition_steps']
        result['diagnostic_examples']+=refreshed['diagnostic_examples'][:2]
        return result
    result=combined(agent,half_view);reference=combined(CueReference(),half_view)
    result['information_reference_steps']=reference['acquisition_steps']
    result['visibility_basis']='Empirical lower bound from legal development observations, with wider-cone sensitivity checks. Not an exact engine FOV.'
    result['view_sensitivity']=[];reference['view_sensitivity']=[]
    for cone in sorted({max(half_view,math.pi/3),max(half_view,math.pi/2)}-{half_view}):
        wider=combined(agent,cone)
        result['view_sensitivity'].append({k:wider[k] for k in ('half_view_rad','acquired','acquisition_steps','cases')})
        reference['view_sensitivity'].append(combined(CueReference(),cone))
    gain,regressed=compare(result,reference)
    result['information_reference_admissible']=not regressed
    result['information_reference_gain']=gain
    result['information_reference_regressions']=[
        {'half_view_rad':before['half_view_rad'],'cue':a['cue'],'bearing':a['bearing'],
         'initial_yaw':a['initial_yaw'],'baseline_steps':a['acquisition_steps'],
         'reference_steps':b['acquisition_steps']}
        for before,after in zip([result]+result['view_sensitivity'],[reference]+reference['view_sensitivity'])
        for a,b in zip(before['cases'],after['cases']) if b['acquisition_steps']>a['acquisition_steps']]
    result['information_reference_limitation']='One legal coarse-cue policy, not an achievable lower bound. Aggregate improvement does not establish headroom when any mirrored/rotated or wider-view case regresses.'
    result['near_cue']=near_cue_audit(agent,half_view,turn_step)
    return result


def near_cue_audit(agent,half_view,turn_step=.15):
    """Measure actual reacquisition across independently observed cue gaps."""
    def combined(cone):
        cases=[];examples=[]
        for gap in NEAR_CUE_GAPS:
            measured=refresh_audit(agent,cone,turn_step,gap_ticks=gap)
            cases+=measured['cases'];examples+=measured['diagnostic_examples']
        return {'half_view_rad':cone,'cases':cases,'acquired':sum(r['acquired'] for r in cases),
                'acquisition_steps':sum(r['acquisition_steps'] for r in cases),
                'diagnostic_examples':examples[:3]}
    result=combined(half_view)
    result['view_sensitivity']=[combined(cone) for cone in
        sorted({max(half_view,math.pi/3),max(half_view,math.pi/2)}-{half_view})]
    result['basis']=NEAR_CUE_BASIS
    result['limits']='Synthetic open-space reacquisition after legal coarse cues, with mirrored bearings, initial-yaw rotations and wider-view checks. No score for a cooldown value, firing or memory state. Cue changes do not prove an enemy was present in the recorded match. No win-rate estimate.'
    return result


def refresh_audit(agent,half_view,turn_step=.15,*,gap_ticks=69):
    """Change the nearby cue after the specified number of physics ticks."""
    cue_step = gap_ticks // 3
    def controller_state():
        memory=getattr(agent,'MEM',None)
        return {key:copy.deepcopy(memory[key]) for key in
                ('tick','alert_until','sound_check_after','alert_yaw') if key in memory} if isinstance(memory,dict) else {}
    cases=[];examples=[]
    for first in ('left','right'):
        for side in (-1,1):
            for initial in (0.,.7):
                agent.init({'contract_id':'rsi-fps-5.5','seat':0})
                obs=base_observation();obs['me']['yaw']=initial;target=initial+math.pi+side*1.2
                acquired=None;samples=[]
                for step in range(cue_step + 30):
                    obs['match_tick']=obs['round_tick']=1200+3*step
                    error=(target-obs['me']['yaw']+math.pi)%(2*math.pi)-math.pi
                    obs['visible']=[{'seat':1,'alive':True,'x':6*math.cos(target),'y':-6*math.sin(target),
                        'z':0.,'parts':['chest']}] if step>=cue_step and abs(error)<half_view else []
                    obs['sounds']=[]
                    if step==0:
                        obs['sounds']=[{'type':'footstep','direction':first,'distance_band':'near'}]
                    elif step==cue_step:
                        obs['sounds']=[positional_sound('footstep',error,6.)]
                    if obs['visible'] and acquired is None:acquired=step-cue_step
                    captured=step-cue_step in (0,10,20,29)
                    before=controller_state() if captured else None
                    action=agent.act(copy.deepcopy(obs))
                    if captured:samples.append({'step':step,'match_tick':obs['match_tick'],'yaw':obs['me']['yaw'],
                        'yaw_rate':action.get('yaw_rate',0),'visible':bool(obs['visible']),
                        'target_relative_error_rad':error,
                        'observed_coarse_cues':copy.deepcopy(obs['sounds']),
                        'controller_before':before,'controller_after':controller_state()})
                    obs['me']['yaw']+=max(-1,min(1,action.get('yaw_rate',0)))*turn_step
                    obs['me']['pitch']+=max(-1,min(1,action.get('pitch_rate',0)))*.1
                row={'cue':'refresh_'+first,'bearing':(math.pi+side*1.2+math.pi)%(2*math.pi)-math.pi,
                     'offset_from_rear':side*1.2,'target_yaw':(target+math.pi)%(2*math.pi)-math.pi,
                     'bearing_frame':'bearing is relative to initial_yaw; target_yaw and sampled yaw are world angles; target_relative_error_rad is target minus sampled yaw, wrapped to [-pi, pi).',
                     'initial_yaw':initial,'acquired':acquired is not None,
                     'acquisition_steps':acquired if acquired is not None else 30,'cue_gap_ticks':gap_ticks}
                cases.append(row)
                if acquired is None and len(examples)<2:examples.append({**row,'controller_samples':samples})
    return {'cases':cases,'acquired':sum(r['acquired'] for r in cases),'acquisition_steps':sum(r['acquisition_steps'] for r in cases),'diagnostic_examples':examples}
