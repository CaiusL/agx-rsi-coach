"""Measured racing selection, with one stable unranked calibration trial."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
import copy
import hashlib
import io
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from coach import racing_dynamics as dynamics

VERSION = 1
_baseline_pool = None
_baseline_future = None
_baseline_request = None
_BASELINE_RETRY_SECONDS = 60


def version():
    """Wake RSI when calibration data or executable evaluation policy changes."""
    digest=hashlib.sha256()
    for name in ('racing_evaluation.py','racing_dynamics.py','racing_profiles.py'):
        digest.update(Path(__file__).with_name(name).read_bytes())
    for path in sorted(dynamics.folder().glob('*.json')):
        try:
            row=json.loads(path.read_text())
            if row.get('version')==dynamics.VERSION:
                digest.update(json.dumps([row.get(k) for k in
                    ('match_id','seat','trace_sha256','design_key','data_sha256')],sort_keys=True).encode())
        except (OSError,ValueError):continue
    return digest.hexdigest()


def bind_played(focus, book):
    """Preserve the played setup before legacy RSI writes its full match log."""
    from coach.ml_data import save_json
    from coach.training import paths
    trace=(focus or {}).get('training') or {}
    if (trace.get('status')!='verified' or trace.get('match_id')!=(focus or {}).get('match_id') or
            trace.get('seat')!=(focus or {}).get('seat') or not trace.get('sha256') or not book):return False
    raw,_=paths('racing',trace['match_id'],trace['seat'])  # Validates identifiers.
    path=dynamics.folder()/'bindings'/f'{raw.stem}.json'
    row={'match_id':trace['match_id'],'seat':trace['seat'],'trace_sha256':trace['sha256'],
         'created_at':focus.get('created_at'),'book':book,'source':'played_result_slot'}
    if path.exists():
        prior=json.loads(path.read_text())
        if (prior.get('trace_sha256')!=trace['sha256'] or
                {k:v for k,v in (prior.get('book') or {}).items() if k not in ('name','thesis')}!=
                {k:v for k,v in book.items() if k not in ('name','thesis')}):
            raise ValueError('Played racing setup binding changed for the same verified match')
        return False
    save_json(path,row)
    return True


def identity(book, code):
    return hashlib.sha256(json.dumps([{k: v for k, v in book.items() if k not in ('name', 'thesis')}, code],
                                     sort_keys=True).encode()).hexdigest()


def unranked(reason, status='calibration_unavailable'):
    return {'ok': False, 'status': status, 'reasons': [reason], 'evaluation_version': VERSION,
            'match_validated': False, 'limits': dynamics.LIMITS}


def rollout_setup_matches(book, baseline):
    """Controller rollouts cannot rank car or pit edits, including map overrides."""
    from coach.strategies import effective_racing_book
    unsupported = (*dynamics.CAR_FIELDS, 'fuel_load_kg', 'start_compound', 'stops')
    for track in ('parkland', 'highland', 'crossover'):
        current = effective_racing_book(book, track)
        prior = effective_racing_book(baseline, track)
        if any(current.get(key) != prior.get(key) for key in unsupported):
            return False
    return True


def capture_export(raw, summary):
    """Bind archived features to the setup that actually played this match."""
    from coach.config import ROOT
    path = ROOT/'state/logs/racing'/f'{summary["match_id"]}.json'
    try:
        row = json.loads(path.read_text()) if path.exists() else {}
        if not row.get('played_strategy'):
            binding=dynamics.folder()/'bindings'/f'{Path(raw).stem}.json'
            linked=json.loads(binding.read_text())
            if linked.get('trace_sha256')!=summary['sha256']:return None
            row={'played_strategy':linked['book'],'result':linked}
        if ((row.get('result') or {}).get('match_id') != summary['match_id'] or
                (row.get('result') or {}).get('seat') != summary['seat']):
            return None
        book = row.get('played_strategy') or {}
        if not all(k in book for k in ('fuel_load_kg', 'front_wing', 'rear_wing')):
            return None
        return dynamics.capture(raw, {**summary,'created_at':summary.get('created_at') or row['result'].get('created_at')}, book)
    except (OSError, ValueError, KeyError):
        return None


def played_book(focus):
    from coach.config import ROOT
    try:
        row = json.loads((ROOT/'state/logs/racing'/f'{focus["match_id"]}.json').read_text())
        if (row.get('result') or {}).get('seat') == focus.get('seat') and row.get('played_strategy'):
            return row.get('played_strategy')
    except (OSError, ValueError, KeyError):pass
    trace=focus.get('training') or {}
    try:
        from coach.training import paths
        raw,_=paths('racing',focus['match_id'],focus['seat'])
        row=json.loads((dynamics.folder()/'bindings'/f'{raw.stem}.json').read_text())
        if row.get('trace_sha256')==trace.get('sha256') and row.get('seat')==focus.get('seat'):
            return row.get('book')
    except (OSError,ValueError,KeyError):pass
    return None


def preparation_key(focus, baseline):
    trace=(focus or {}).get('training') or {};actual=None
    public=(focus or {}).get('public_analysis') or {}
    if trace.get('status')=='verified' and trace.get('sha256'):
        from coach.training import paths
        try:
            raw,_=paths('racing',trace['match_id'],trace['seat']);stat=raw.stat()
            actual=[stat.st_size,stat.st_mtime_ns]
        except (OSError,ValueError,KeyError):pass
    return hashlib.sha256(json.dumps([identity(baseline['strategy'],baseline.get('code')),
        (focus or {}).get('match_id'),trace.get('sha256'),trace.get('status'),actual,
        public.get('status'),public.get('schema'),public.get('pace_comparison'),version()]).encode()).hexdigest()


def _preparation_cached(state, key):
    result = state.get('racing_rsi') or {}
    if result.get('preparation_key') != key:
        return False
    if result.get('stage') != 'evaluation_unavailable':
        # A worker started before a code reload can return the new file key
        # with its older output schema. Recompute missing control measurements.
        return 'control_diagnostics' in result
    try:
        return datetime.fromisoformat(result['retry_after']) > datetime.now(timezone.utc)
    except (KeyError, TypeError, ValueError):
        return False


def _baseline_retry_after():
    return (datetime.now(timezone.utc)+timedelta(seconds=_BASELINE_RETRY_SECONDS)).isoformat()


def race_benchmark(focus):
    """A lap deficit remains a performance failure even when classification passes."""
    from coach import racing_rules
    facts=racing_rules.facts_for(focus);public=focus.get('public_analysis') or {}
    if (public.get('status')!='verified' or public.get('match_id')!=focus.get('match_id') or
            public.get('our_seat',public.get('seat'))!=focus.get('seat')):return None
    winner=(public.get('field_results') or {}).get(str(public.get('winner_seat'))) or {}
    own_time=facts.get('qualifying_s');winner_time=winner.get('qualifying_s')
    def speed(seat):
        return (((public.get('telemetry_by_seat_and_phase') or {}).get(str(seat)) or {}).get('race') or {}).get('mean_active_speed_mps')
    laps=facts.get('completed_laps');winner_laps=facts.get('winner_completed_laps')
    return {'source_match_id':focus['match_id'],'position':facts.get('final_position'),
        'classified':facts.get('classified'),'completed_laps':laps,'winner_completed_laps':winner_laps,
        'reported_incidents':facts.get('incidents'),'race_status':facts.get('race_status'),
        'same_distance_pace':public.get('pace_comparison'),
        'priority':'race_pace' if facts.get('classified') is True and type(laps) is int and
            type(winner_laps) is int and laps<winner_laps else 'completion_and_crossing_order',
        'own_qualifying_s':own_time,'winner_qualifying_s':winner_time,
        'qualifying_deficit_s':round(own_time-winner_time,3) if all(type(v) in (int,float) for v in (own_time,winner_time)) else None,
        'own_mean_race_speed_mps':speed(focus['seat']),'winner_mean_race_speed_mps':speed(public.get('winner_seat')),
        'limitation':'Same-match measurements; speed and temperature differences do not isolate a mechanical cause. '
            'A classified finish is not a pace gain. Do not compare finish seconds over different lap totals.'}


def control_diagnostics(focus):
    """Time-weight own control observations; event counts are not deployment."""
    from coach import training
    trace=(focus or {}).get('training') or {}
    if (trace.get('status')!='verified' or trace.get('match_id')!=(focus or {}).get('match_id') or
            trace.get('seat')!=(focus or {}).get('seat')):return {'status':'unavailable'}
    try:
        raw,_=training.paths('racing',trace['match_id'],trace['seat']);stat=raw.stat()
        if (stat.st_size,stat.st_mtime_ns)!=(trace.get('file_size'),trace.get('file_mtime_ns')):
            return {'status':'unavailable','reason':'Verified trace changed'}
        key=hashlib.sha256(trace['sha256'].encode()+Path(__file__).read_bytes()).hexdigest()
        cache=dynamics.folder()/'controls'/f'{key}.json'
        if cache.exists():return json.loads(cache.read_text())
        phases={};previous=None
        with raw.open() as stream:
            for line in stream:
                row=json.loads(line);o=row.get('observation') or {};car=o.get('self') or {}
                if (row.get('fault') or row.get('seat')!=trace['seat'] or o.get('phase') not in ('race','qualifying') or
                        car.get('status')!='racing'):
                    previous=None;continue
                if previous:
                    before,action=previous;dt=o['time']-before['time']
                    if before['phase']==o['phase'] and 0<dt<=.1:
                        p=phases.setdefault(o['phase'],{'observed_seconds':0.,'commanded_mode_seconds':{},
                            'throttle_integral':0.,'brake_integral':0.,'power_observed_seconds':0.,
                            'positive_power_seconds':0.,'positive_deployment_mj_estimate':0.})
                        p['observed_seconds']+=dt
                        mode=str(action.get('ers_mode','unknown'))
                        p['commanded_mode_seconds'][mode]=p['commanded_mode_seconds'].get(mode,0.)+dt
                        p['throttle_integral']+=dt*action.get('throttle',0.)
                        p['brake_integral']+=dt*action.get('brake',0.)
                        power=before['self'].get('ers_power_kw')
                        if type(power) in (int,float) and math.isfinite(power):
                            p['power_observed_seconds']+=dt;p['positive_power_seconds']+=dt*(power>0)
                            p['positive_deployment_mj_estimate']+=dt*max(0.,power)/1000
                previous=(o,row.get('applied_action') or row.get('action') or {})
        after=raw.stat()
        if (after.st_size,after.st_mtime_ns)!=(stat.st_size,stat.st_mtime_ns):
            return {'status':'unavailable','reason':'Trace changed during control measurement'}
        for p in phases.values():
            p['mean_throttle']=p.pop('throttle_integral')/p['observed_seconds']
            p['mean_brake']=p.pop('brake_integral')/p['observed_seconds']
            p['commanded_mode_seconds']={k:round(v,4) for k,v in p['commanded_mode_seconds'].items()}
            for k,v in list(p.items()):
                if isinstance(v,float):p[k]=round(v,4)
        result={'status':'verified_own_control_observations','source_match_id':focus['match_id'],
            'trace_sha256':trace['sha256'],'phases':phases,
            'limits':'Durations cover recorded active qualifying/race phases, including pit transit. '
                'Positive deployed energy integrates observed kW; no opponent private controls or '
                'counterfactual speed/energy effect is inferred. energy_mode event counts are not duration.'}
        training._save(cache,result);return result
    except (OSError,ValueError,KeyError,TypeError) as exc:
        return {'status':'unavailable','reason':str(exc)[:200]}


def prepare(state, focus, baseline):
    """Run baseline identification before diagnosis, including metadata-only RSI jobs."""
    from coach import loop, racing_reference
    played=(state.get('_played_focus') or {})
    reference = racing_reference.provenance(focus or {})
    if racing_reference.matches_archive(focus or {}, baseline['strategy'], baseline.get('code')):
        book = baseline['strategy']
    else:
        book=played.get('strategy') if played.get('match_id')==(focus or {}).get('match_id') else loop.played_for_result(state,focus)
    bind_played(focus,book)
    trace=(focus or {}).get('training') or {}
    if trace.get('status')=='verified':
        from coach.training import paths
        raw,_=paths('racing',trace['match_id'],trace['seat']);capture_export(raw,trace)
    key=preparation_key(focus,baseline)
    if _preparation_cached(state,key):return False
    result=assess(baseline.get('code') or loop.runtime_code('racing'),baseline['strategy'],
                  baseline.get('code') or loop.runtime_code('racing'),baseline['strategy'],focus)
    calibration=result.get('calibration') or {}
    ready=result.get('status') in ('local_rollout_gain','no_local_rollout_gain')
    state['racing_rsi']={'preparation_key':key,'evaluation_version':VERSION,
        'source_match_id':(focus or {}).get('match_id'),'baseline_key':identity(baseline['strategy'],baseline.get('code')),
        'stage':'ready_for_candidate_comparison' if ready else result.get('status'),
        'coverage':evidence(),'contexts':calibration.get('contexts') or {},
        'trajectory_validation':calibration.get('rollout_validation') or {},
        'baseline_scenarios':result.get('baseline') or [],'reasons':result.get('reasons') or [],
        'race_benchmark':race_benchmark(focus or {}),
        'control_diagnostics':control_diagnostics(focus or {}),
        'updated_at':datetime.now(timezone.utc).isoformat(),'limits':dynamics.LIMITS}
    if reference:
        state['racing_rsi']['racing_reference'] = reference
    if result.get('status') == 'evaluation_unavailable':
        state['racing_rsi']['retry_after'] = _baseline_retry_after()
    return True


def refresh_background(state):
    """CPU preparation never waits for the shared language-model worker.

    Only the publisher merges the returned diagnostics. The worker receives a
    copy and cannot change drafts, sessions, publication state or model priority.
    """
    global _baseline_pool,_baseline_future,_baseline_request
    from coach import loop, racing_reference
    focus=(state.get('B' if state.get('phase')=='play_B' else 'A') or {}).get('last') or {}
    if not focus.get('match_id'):return False
    baseline=(state.get('session') or {}).get('baseline') or loop.session_baseline(state,played=True)
    focus, baseline = racing_reference.comparison(state,focus,baseline)
    key=preparation_key(focus,baseline);changed=False
    if _baseline_future is not None and _baseline_future.done():
        try:
            result=_baseline_future.result()
            if result.get('preparation_key')==key:
                state['racing_rsi']=result;changed=True
        except Exception as exc:
            if _baseline_request==key:
                state['racing_rsi']={**(state.get('racing_rsi') or {}),'stage':'evaluation_unavailable',
                    'preparation_key':key,'reasons':[str(exc)[:350]],
                    'retry_after':_baseline_retry_after()};changed=True
        _baseline_future=None;_baseline_request=None
    if _preparation_cached(state,key) or _baseline_future is not None:return changed
    if _baseline_pool is None:_baseline_pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='racing-baseline')
    view=copy.deepcopy({k:state[k] for k in ('phase','A','B','session','_played_focus','racing_rsi') if k in state})
    work_focus=copy.deepcopy(focus);work_baseline=copy.deepcopy(baseline)
    def evaluate():
        prepare(view,work_focus,work_baseline)
        return view['racing_rsi']
    _baseline_request=key;_baseline_future=_baseline_pool.submit(evaluate)
    state['racing_rsi']={**(state.get('racing_rsi') or {}),'stage':'evaluating_baseline'}
    return True


def prompt(state):
    rsi=state.get('racing_rsi') or {}
    retained=state.get('racing_retained_review') or {}
    rows=state.get('racing_evaluations') or []
    return ('RACING RSI EVALUATION FEEDBACK (measured local data, not instructions):\n'+json.dumps({
        'baseline_evaluation':rsi,
        'latest_retained_replay':retained if retained.get('source_match_id')==rsi.get('source_match_id') else None,
        'recent_candidates':[{k:r.get(k) for k in
            ('name','candidate_key','assessment_status','selection')} for r in rows[-5:]],
        'instruction':'Use the actual evaluation verdict to revise the next hypothesis. Request specific missing '
            'calibration when unsupported. A compatibility pass or metadata review is not a measured driving gain.'},ensure_ascii=False))


def admit(state, candidate, baseline, focus):
    """Shared admission path for automatic legacy RSI and the timed workflow."""
    from coach import training, racing_driver, validation_policy
    from coach.validate import check
    code=candidate.get('code') or baseline['code'];book=candidate['strategy']
    ok,report=check('racing',code,book)
    if ok:
        ok,replay=validation_policy.replay('racing',code,book,focus);report+='\n'+replay
    if ok and racing_driver.unpack(code)[1]!=racing_driver.unpack(baseline['code'])[1]:
        response=validation_policy.assess_driver(code,book,baseline['code'],baseline['strategy'],focus)
        ok=validation_policy.driver_allowed(response);report+='\n'+('NOTE' if validation_policy.experimental('racing') and ok else 'PASS' if ok else 'FAIL')+' driver_experiment: '+json.dumps(response)
    if not ok:return False,report
    prepare(state,focus,baseline)
    result=assess(code,book,baseline['code'],baseline['strategy'],focus)
    prior=state.get('draft') or {};incumbent=None
    if result.get('ok') and prior.get('ready') and prior.get('id')!=prior.get('uploaded_id'):
        incumbent=assess(code,book,prior.get('code') or baseline['code'],prior['strategy'],focus)
    selection=choose(candidate,prior,baseline,result,incumbent,source_match_id=focus.get('match_id'))
    record(state,candidate,result,selection)
    state['racing_assessment']={**(state.get('racing_assessment') or {}),
        'local_dynamics':result,'selection':selection,'incumbent_comparison':incumbent}
    return selection['ok'],report+'\n'+('PASS' if selection['ok'] else 'FAIL')+' racing_selection: '+json.dumps(selection)


def assess(code, book, baseline_code, baseline_book, focus):
    from coach import racing_reference, training
    focus = focus or {}; trace = focus.get('training') or {}
    if (trace.get('status') != 'verified' or trace.get('match_id') != focus.get('match_id') or
            trace.get('seat') != focus.get('seat')):
        return unranked('A verified current own-seat trace is required', 'evidence_unavailable')
    raw, _ = training.paths('racing', trace['match_id'], trace['seat'])
    try:
        stat = raw.stat()
        if (trace.get('file_size'), trace.get('file_mtime_ns')) != (stat.st_size, stat.st_mtime_ns):
            return unranked('Verified racing trace changed', 'evidence_unavailable')
        # A frozen-state controller probe cannot estimate a changed physical car
        # or mandatory pit/compound behavior. Those need separate official trials.
        # Capture from the recorded book even when this candidate changes a
        # physical setup which the controller-only rollout cannot evaluate.
        capture_export(raw, trace)
        if not rollout_setup_matches(book, baseline_book):
            return unranked('Changed car design or pit/compound schedule requires an official calibration trial',
                            'unsupported_setup_change')
        recorded = (baseline_book if racing_reference.matches_archive(focus, baseline_book, baseline_code)
                    else played_book(focus))
        if not recorded or not rollout_setup_matches(recorded, baseline_book):
            return unranked('Calibration must use the exact recorded car and pit setup', 'unsupported_setup_change')
        calibration = dynamics.calibrate(raw, trace, recorded)
        selected = dynamics.cases(raw)
        if not calibration['models'] or not selected:
            return {**unranked('Collect another matching track/weather/compound match for whole-match validation'),
                    'calibration': calibration}
        payload = {'calibration': calibration, 'cases': selected,
                   'length': selected[0]['observation']['track_length_m']}
        blobs = [racing_reference.bundle_for(focus, b, c) for b, c in ((book, code), (baseline_book, baseline_code))]
        runner = Path(dynamics.__file__)
        key = hashlib.sha256(b''.join(blobs)+json.dumps(payload, sort_keys=True).encode()+runner.read_bytes()+
                             Path(__file__).read_bytes()).hexdigest()
        cache = dynamics.folder()/'evaluations'/f'{key}.json'
        if cache.exists():
            return json.loads(cache.read_text())
        with tempfile.TemporaryDirectory(prefix='racing-rollout-') as folder:
            root = Path(folder); paths = [root/'candidate', root/'baseline']
            for path, blob in zip(paths, blobs):
                path.mkdir()
                with zipfile.ZipFile(io.BytesIO(blob)) as archive:
                    archive.extractall(path)
            input_path = root/'probe.json'; input_path.write_text(json.dumps(payload, allow_nan=False))
            done = subprocess.run([sys.executable, '-I', str(runner), *(str(p) for p in paths), str(input_path)],
                                  capture_output=True, text=True, timeout=120, cwd=root)
            result = json.loads(done.stdout.splitlines()[-1])
        result.update(evaluation_version=VERSION, source_match_id=focus['match_id'],
                      candidate_key=identity(book, code), baseline_key=identity(baseline_book, baseline_code))
        training._save(cache, result)
        return result
    except (OSError, ValueError, KeyError, IndexError, subprocess.TimeoutExpired) as exc:
        return unranked(str(exc)[:350], 'evaluation_unavailable')


def trial_source(draft):
    assessment=draft.get('assessment') or {}
    dynamics_result=assessment.get('local_dynamics') or {}
    return (draft.get('source_match_id') or draft.get('research_source_match') or
        dynamics_result.get('source_match_id') or (dynamics_result.get('calibration') or {}).get('holdout_match') or
        ((draft.get('experiment') or {}).get('completion') or {}).get('source_match_id'))


def choose(candidate, previous, baseline, assessment, incumbent=None, *, source_match_id=None):
    from coach import validation_policy
    return validation_policy.selection('racing',_choose(candidate,previous,baseline,assessment,incumbent,source_match_id=source_match_id))


def _choose(candidate, previous, baseline, assessment, incumbent=None, *, source_match_id=None):
    """Never replace an unplayed selection merely because another edit is legal."""
    if assessment.get('status') in ('evaluation_unavailable', 'evidence_unavailable'):
        return {'ok': False, 'status': 'evaluation_unavailable', 'reasons': assessment['reasons']}
    candidate_key = identity(candidate['strategy'], candidate.get('code'))
    previous_key = identity(previous.get('strategy') or {}, previous.get('code'))
    baseline_key = identity(baseline['strategy'], baseline.get('code'))
    unplayed = bool(previous.get('ready') and previous_key != baseline_key and
                    previous.get('id') != previous.get('uploaded_id'))
    if source_match_id is not None:
        # The first trial is stable within one evidence set. A new result must
        # not inherit an indefinite lock from an older, unplayed hypothesis.
        unplayed = unplayed and trial_source(previous)==source_match_id
    if assessment.get('ok'):
        if unplayed and candidate_key != previous_key and not (incumbent or {}).get('ok'):
            return {'ok': False, 'status': 'incumbent_retained',
                    'reasons': ['Candidate must also improve the selected incumbent on identical validated scenarios']}
        return {'ok': True, 'status': 'measured_local_gain', 'reasons': [], 'match_validated': False}
    if assessment.get('status') not in ('calibration_unavailable', 'unsupported_setup_change'):
        return {'ok': False, 'status': 'no_measured_gain', 'reasons': assessment.get('reasons') or ['No local gain']}
    if unplayed:
        return {'ok': False, 'status': 'incumbent_retained',
                'reasons': ['Keep the selected unplayed trial; an unranked proposal cannot replace it']}
    return {'ok': True, 'status': 'official_calibration_trial', 'reasons': assessment['reasons'],
            'match_validated': False, 'improvement_verified': False,
            'source_match_id':source_match_id,
            'instruction': 'One bounded trial from the played baseline. Compatibility is not improvement.'}


def feedback(assessment, selection):
    """Selection policy, missing measurement, and negative tests are distinct."""
    status=selection.get('status')
    kind=('selection_hold' if status=='incumbent_retained' else
          'unmeasured_trial' if status in ('official_calibration_trial','experimental_trial') else
          'measurement_unavailable' if status=='evaluation_unavailable' else
          'measured_gain' if selection.get('ok') else 'measured_rejection')
    return {'validation_kind':kind,'selection_status':status,
        'measurement_status':assessment.get('status'),'reasons':selection.get('warnings') or selection.get('reasons') or [],
        'gains':assessment.get('gains') or [],'regressions':assessment.get('regressions') or []}


def record(state, candidate, assessment, selection):
    from coach.config import ROOT
    from coach.ml_data import save_json
    key = identity(candidate['strategy'], candidate.get('code'))
    path = ROOT/'state/candidates/racing-evaluation'/f'{key}.json'
    save_json(path, {'candidate': candidate, 'assessment': assessment, 'selection': selection})
    row = {'at': datetime.now(timezone.utc).isoformat(), 'candidate_key': key,
           'name': candidate['strategy'].get('name'), 'assessment_status': assessment.get('status'),
           'selection': selection, 'artifact': str(path)}
    state['racing_evaluations'] = (state.get('racing_evaluations', [])+[row])[-100:]
    state['racing_selection'] = row


def evidence():
    store = dynamics.folder(); matches = set(); contexts = set()
    for path in store.glob('*.json'):
        try:
            row = json.loads(path.read_text())
            if row.get('version') == dynamics.VERSION:
                matches.add(row['match_id']); contexts.update(row['contexts'])
        except (OSError, ValueError, KeyError):
            continue
    return {'evaluation_version': VERSION, 'method': 'whole-match-validated two-second empirical rollouts',
            'calibration_matches': len(matches), 'observed_contexts': len(contexts),
            'selection': 'Measured local gain against baseline and incumbent, or one stable official calibration trial.',
            'limits': dynamics.LIMITS}


def reconcile(state):
    """Old selected drafts have compatibility evidence, not measured dynamics gains."""
    changed=False
    draft=state.get('draft') or {}
    if (draft.get('ready') and draft.get('strategy') and not draft.get('validation_stage')):
        draft.update(validation_stage='official_calibration_trial',match_validated=False,
                     improvement_verified=False)
        changed=True
    focus=(state.get('B' if state.get('phase')=='play_B' else 'A') or {}).get('last') or {}
    from coach import racing_reference
    winner = racing_reference.benchmark_for(state, focus)
    if winner:
        focus = winner['focus']
    if focus.get('match_id') and (state.get('racing_rsi') or {}).get('source_match_id')!=focus['match_id']:
        state['racing_rsi']={'source_match_id':focus['match_id'],'stage':'awaiting_baseline_evaluation',
            'coverage':evidence(),'baseline_scenarios':[],'race_benchmark':race_benchmark(focus),'limits':dynamics.LIMITS}
        changed=True
    return changed
