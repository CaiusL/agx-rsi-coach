"""Isolated research worker; the singleton coach owns releases and live state.

The release snapshot is immutable for its round. Worker results after that
snapshot become next-round drafts, including when a model call spans upload.
"""
from datetime import datetime, timedelta, timezone
import copy
import fcntl
import hashlib
import json
from pathlib import Path
import subprocess
import shutil
import sys
import time
import uuid

from coach.config import ROOT
from coach import fps_plan_lifecycle, fps_plan_workflow, sessions, source_file

_child=None
SCIENCE=('code_best','code_log','gate','repair_diagnosis','repair_blockers','repair_feedback','decisions',
         'racing_pit_witness_failures','racing_experiments','racing_assessment','racing_experiment','racing_planning',
         'racing_evaluations','racing_selection','racing_rsi','racing_rsi_upload','racing_mac_result',
         'racing_sim_baseline','racing_sim_attempts','racing_ghost_attempts','fps_code_quality',
         'fps_planning','fps_plan_attempts','fps_plan_reviews','fps_plan_duplicates','fps_plan_resources','fps_baseline_evidence','fps_experiments','behavior_feedback','latest_behavior_rejection',
         'fps_retry_generation','fps_contract_base','replay_feedback','improvement_plan','improvement_plan_history')


def read(path):
    try:value=json.loads(Path(path).read_text())
    except (OSError,ValueError):return {}
    return value if isinstance(value,dict) else {}


def write(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:temp.write_text(json.dumps(value,ensure_ascii=False));temp.replace(path)
    finally:temp.unlink(missing_ok=True)


def job(store):return read(Path(store)/'research/job.json')


def evidence_version(state):
    from coach import monitor_accounts

    focus=(state.get('B' if state.get('phase')=='play_B' else 'A') or {}).get('last') or {}
    trace=focus.get('training') or {};public=focus.get('public_analysis') or {}
    result=[focus.get('match_id'),trace.get('status'),trace.get('sha256'),public.get('status'),public.get('schema')]
    if 'fps_monitor_upload' in state:
        from coach import fps_plan_workflow
        result.extend([monitor_accounts.baseline(state, 'fps'), monitor_accounts.baseline_issue(state, 'fps'),
                       fps_plan_workflow.archive_dependency(state, focus)])
    if 'racing_monitor_upload' in state:
        from coach import racing_experiment
        parent, issue = racing_experiment.research_parent(state, focus)
        result.extend([monitor_accounts.baseline(state, 'racing'), issue,
                       parent.get('bundle_sha256')])
    if 'stops' in ((state.get('B' if state.get('phase')=='play_B' else 'A') or {}).get('strategy') or {}):
        from coach import loop,racing_evaluation,racing_execution
        result.append(racing_evaluation.version())
        audit=racing_execution.current(focus,loop.STATE)
        result.append(audit.get('schema') if audit.get('status')=='verified_replay' else None)
    return result


def result_context(state,game):
    """Bind worker metadata to its exact played source, evidence and evaluator."""
    slot=state.get('B' if state.get('phase')=='play_B' else 'A') or {}
    focus=slot.get('last') or {}
    from coach import loop
    if game=='fps':
        from coach import fps_evaluation
        evaluation=[fps_evaluation.VERSION,fps_evaluation.evaluator_fingerprint(),
                    [(str(path),sha) for _,path,sha in fps_evaluation.corpus(focus)]]
    elif game == 'racing' and (state.get('racing_research') or {}).get('champion'):
        from coach import racing_experiment, racing_validation
        evidence = state['racing_research']
        evaluation = [racing_validation.fingerprint(), racing_experiment.champion(state).get('bundle_sha256'),
                      evidence.get('last_official_id'), (focus.get('training') or {}).get('sha256'),
                      (focus.get('public_analysis') or {}).get('schema')]
    else:
        from coach import racing_cycle,racing_evaluation,racing_execution,racing_reference
        retained=state.get('racing_retained_review') or {}
        audit=racing_execution.current(focus,loop.STATE)
        target = racing_cycle.research_focus(state,focus)
        evaluation=[racing_evaluation.version(),retained.get('key'),retained.get('status'),
                    target.get('match_id'), (target.get('training') or {}).get('sha256'),
                    [r['match_id'] for r in racing_cycle.crossover_damage_cases(state,focus)],
                    state.get('racing_official_feedback'),
                    audit.get('schema') if audit.get('status')=='verified_replay' else None,
                    state.get('racing_exposure'),
                    (racing_reference.benchmark_for(state, focus) or {}).get('baseline',{}).get('id')]
    session=state.get('session') or {}
    planning={key:session.get(key) for key in ('baseline','prompt_version','ml_adviser_version','corpus_version')}
    from coach import validation_policy
    planning['validation_policy']=validation_policy.view(game)
    if f'{game}_monitor_upload' in state:
        from coach import monitor_accounts
        planning['monitored_upload'] = monitor_accounts.baseline(state, game)
        planning['monitored_upload_issue'] = monitor_accounts.baseline_issue(state, game)
    if game=='fps':
        from coach.fps_workflow import navigation_base_identity
        planning['navigation_base']=navigation_base_identity(state)
        planning['protected_navigation']=loop.fps_navigation_baseline_identity()
    files=('prompts.py','improvement_plan.py')
    if game=='fps':files+=('fps_plan.py','fps_plan_workflow.py','fps_plan_evidence.py','fps_plan_guidance.py','fps_obstruction_trial.py')
    else:files+=('racing_workflow.py','racing_catalog.py','racing_execution.py','racing_exposure.py','racing_pit_trial.py',
                 'racing_trial_evidence.py','replay_racing.py','racing_mac.py','racing_mac_runner.py',
                 'racing_reference.py','racing_cycle.py','racing_damage_probe.py','racing_corner_screen.py',
                 'racing_distance_edit.py','racing_prompt.py','racing_experiment.py','omlx.py','config.py','racing_pit_witness.py','racing_pit_witness_runner.py','racing_sector_screen.py','racing_sector_probe.py','racing_ghost_tasks.py')
    policy=b''.join(source_file(name).read_bytes() for name in files)
    return hashlib.sha256(json.dumps([focus,slot.get('strategy'),slot.get('code') or loop.runtime_code(game),
        planning,evaluation],sort_keys=True).encode()+policy).hexdigest()


def active(store):
    """A file lock survives a coach restart and cannot mistake PID reuse for work."""
    folder=Path(store)/'research'
    if not folder.exists():return False
    with (folder/'worker.lock').open('a') as handle:
        try:fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return True
        finally:
            try:fcntl.flock(handle,fcntl.LOCK_UN)
            except OSError:pass
    current=job(store)
    # Cover process startup before the child has imported the worker module.
    return bool(current.get('status') in ('starting','running') and
                not (folder/current.get('id','')/'result.json').exists() and
                time.time()-current.get('started_epoch',0)<30)


def freeze(state,now=None,*,game=None,ready_at=None):
    session=state.get('session') or {};now=now or datetime.now(timezone.utc)
    if not session.get('enabled') or not session.get('continuous_work') or session.get('release_snapshot'):return False
    from coach import upload_control
    if upload_control.read()['paused']:return False
    published=bool(session.get('upload_started') or session.get('status') in ('uploaded','no_candidate','confirmation_required'))
    if not published:
        if session.get('status') == 'cadence_skipped' or sessions.matches_until_upload(state):
            return False
        cutoff=sessions.timestamp(session['model_stop_at'])
        if game=='racing':
            from coach import racing_retained
            review=racing_retained.current(state)
            if review and review['status']!='response_observed':
                cutoff=sessions.timestamp(session['upload_at'])
                # The publisher may collect a ready result on its first poll
                # after upload_at. Judge that result by when the worker wrote it.
                if ready_at is not None and ready_at<=cutoff and sessions.stage(session,now)!='missed':
                    return False
        if now<cutoff:return False
    draft=state.get('draft') or {}
    if game == 'racing' and not published:
        from coach import racing_experiment
        if racing_experiment.policy(state)['mode'] == 'exploit' and racing_experiment.champion(state):
            if not (draft.get('racing_research') or {}).get('restore'):
                if draft and draft.get('ready'):
                    state['next_draft'] = copy.deepcopy(draft)
                draft = racing_experiment.champion_draft(state)
                state['draft'] = draft
    if not draft.get('ready') or not draft.get('id'):
        from coach.loop import digest
        slot=state.get('B' if state.get('phase')=='play_B' else 'A') or {}
        if not slot.get('live_hash') or digest(slot.get('strategy') or {},slot.get('code'))!=slot['live_hash']:return False
        held = game == 'racing' and draft.get('id') == (state.get('racing_release_hold') or {}).get('draft_id')
        if draft and not held:state['next_draft']=copy.deepcopy(draft)
        draft={'strategy':copy.deepcopy(slot['strategy']),'code':slot.get('code'),'ready':True,
               'id':slot['live_hash'],'uploaded_id':slot['live_hash'],'active_from':slot.get('active_from')}
        state['draft']=draft
    session.update(release_snapshot=copy.deepcopy(draft),snapshot_at=now.isoformat(),selected_id=draft['id'])
    return True


def enable(state,now=None,*,game=None):
    session=state.get('session') or {}
    if not session.get('enabled'):return False
    changed=not session.get('continuous_work')
    session['continuous_work']=True
    return freeze(state,now,game=game) or changed


def working(state):
    return state.get('next_draft') or state.get('draft') or {}


def promote(state,game=None):
    """Move carry-forward work into the next session, never the released round."""
    candidate=state.pop('next_draft',None)
    if candidate:
        from coach import series
        prior=candidate.get('series_version');series.stamp(state,candidate)
        if (game and state.get('counted_series') and prior != candidate.get('series_version')
                and not (candidate.get('racing_research') or {}).get('restore')):
            from coach import release
            candidate['release_files']=release.prepare(game,state,candidate)
        state['draft']=candidate
    return bool(candidate)


def sync(store):
    from coach import loop, monitor_accounts, upload_control
    if upload_control.monitoring_only():
        return
    collect(store)
    registry = job(store)
    for game in ('fps','racing'):
        state=loop.load_state(game)
        changed=enable(state,game=game)
        changed=monitor_accounts.recover_retryable_wait(state, game) or changed
        research = state.get('research') or {}
        if research.get('status') == 'running' and (
                registry.get('id') != research.get('job_id')
                or registry.get('status') not in ('starting','running')):
            research.update(status='queued' if (state.get('session') or {}).get('enabled') else 'idle',
                            retry_at=None)
            changed = True
        if game=='racing':
            from coach.racing_evaluation import reconcile,refresh_background
            from coach import racing_execution,racing_experiment,racing_exposure,racing_mac,racing_reference,racing_retained
            focus=(state.get('B' if state.get('phase')=='play_B' else 'A') or {}).get('last') or {}
            logs = monitor_accounts.logs(store, game)
            changed=racing_experiment.backfill(state, logs) or changed
            changed=racing_experiment.observe(state, focus) or changed
            if 'racing_monitor_upload' not in state:
                changed=racing_experiment.recover_champion(state) or changed
            changed=racing_reference.backfill(state, logs) or changed
            changed=racing_reference.observe(state,focus) or changed
            changed=racing_reference.observe_baseline(state,focus) or changed
            changed=racing_reference.observe_priority(state,focus) or changed
            changed=racing_mac.observe_trial(state,focus) or changed
            from coach import racing_cycle
            changed=racing_cycle.official_result(state,focus) or changed
            current=state.get('draft') or {}
            session=state.get('session') or {}
            if (not racing_experiment.applies(current) and racing_reference.context(focus) and current.get('ready') and current.get('id')!=current.get('uploaded_id')
                    and not session.get('release_snapshot') and session.get('status')!='uploading'
                    and (issue:=racing_mac.release_issue(state,current,focus))):
                state['racing_release_hold']={'draft_id':current['id'],'reason':issue,'release_files':current.get('release_files')}
                current['ready']=False
                state.setdefault('research',{}).pop('retry_at',None)
                changed=True
            queued=state.get('next_draft')
            if queued and not racing_experiment.applies(queued) and queued.get('id') and (issue := racing_reference.release_issue(state,queued,focus)):
                state['racing_release_hold'] = {'draft_id':queued['id'],'reason':issue,
                    'release_files':queued.get('release_files')}
                state.pop('next_draft')
                manual = state.get('manual_result') or {}
                if manual.get('draft_id') == queued['id']:
                    manual.update(status='waiting_evidence',candidate_ready=False,reason=issue)
                state.setdefault('research',{}).pop('retry_at',None)
                changed=True
            if not racing_experiment.ready(state):
                changed=reconcile(state) or changed
                changed=refresh_background(state) or changed
            changed=racing_retained.refresh(state) or changed
            racing_execution.refresh_background(state,store)
            changed=racing_exposure.reconcile(state,focus,racing_execution.current(focus,store),
                                              logs=logs) or changed
        if changed:loop.save_state(game,state)


def collect(store):
    """Merge research fields only; publication and session ownership stay here."""
    global _child
    from coach import loop, monitor_accounts, series, release
    current=job(store)
    if _child is not None and _child.poll() is not None:_child=None
    if current.get('status') not in ('starting','running'):return
    if current.get('monitor_id') != monitor_accounts.read(store, current['game']).get('state_id'):
        current.update(status='merged', result_status='stale_monitor', stale=True)
        write(Path(store)/'research/job.json', current)
        return
    folder=Path(store)/'research'/current['id'];result_path=folder/'result.json';result=read(result_path)
    if not result:
        if active(store):return
        yielded=read(folder/'yield.json')
        result=({'status':'yielded','reason':yielded.get('reason')}
                if yielded.get('job_id')==current['id'] else
                {'status':'infrastructure_error','error':'Research worker stopped before completing its result.'})
    game=current['game'];state=loop.load_state(game);session=state.get('session') or {}
    research=state.setdefault('research',{})
    if research.get('last_applied_job')==current['id']:
        current.update(status='merged');write(Path(store)/'research/job.json',current);return
    same_source=(state.get('B' if state.get('phase')=='play_B' else 'A') or {}).get('last') or {}
    # A new result may arrive while a model call is running. Keep a passing
    # descendant if its selected parent is unchanged; release preflight must
    # still validate it against the new round's evidence.
    original_context=current.get('result_context')
    # A pre-upgrade job has no saved evaluator/corpus identity. Recomputing
    # its input with today's checks would falsely certify the old verdict.
    changed_context=(original_context is None or session.get('id')!=current.get('session_id') or
                     same_source.get('match_id')!=current.get('source_match_id') or
                     state.get('improvement_plan_generation',0)!=current.get('plan_generation',0) or
                     result_context(state,game)!=original_context)
    stale=(not session.get('enabled') or working(state).get('id')!=current.get('working_id'))
    if result.get('status') in ('prompt_budget', 'context_retrieval') and session.get('id') == current.get('session_id'):
        session['attempts'] = max(0, session.get('attempts', 0) - 1)
    research.update(last_applied_job=current['id'],last_finished_at=datetime.now(timezone.utc).isoformat(),
                    last_status='stale_result' if stale else result.get('status'))
    if stale and research.get('job_id') == current['id']:
        research.update(status='queued' if session.get('enabled') else 'idle', retry_at=None)
    output=read(folder/'output.json')
    if game == 'racing':
        from coach import racing_experiment
        checkpoint = output or read(folder/'state.json')
        racing_experiment.merge(state, checkpoint)
        if not stale and not changed_context and not output and racing_experiment.ready(state):
            if 'improvement_plan' in checkpoint:
                state['improvement_plan'] = checkpoint['improvement_plan']
    if not stale:
        retry_at_override = None
        elapsed=result.get('seconds',0);session['model_work_seconds']=round(session.get('model_work_seconds',0)+elapsed,2)
        session['cycle_durations_seconds']=(session.get('cycle_durations_seconds',[])+[elapsed])[-12:]
        session['last_cycle_finished_at']=research['last_finished_at']
        if output and not changed_context:
            for key in SCIENCE:
                if key in output:state[key]=output[key]
        if result.get('status')=='completed' and output:
            candidate=output.get('draft') or {};accepted=bool(candidate.get('ready') and candidate.get('id')!=current.get('working_id'))
            hosted = (output.get('fps_planning') or {}).get('hosted_context') or {}
            local_trial = (game == 'fps' and not changed_context
                           and hosted.get('research_only') is True and hosted.get('local_trial'))
            if accepted and changed_context and game == 'fps':
                if (monitor_accounts.baseline_issue(state, 'fps') or (fps_plan_workflow.winning_match(state)
                        and fps_plan_workflow.publication_issue(state, candidate, same_source))):
                    accepted = False
            if accepted and changed_context and game=='racing' and candidate.get('racing_mac'):
                accepted=False
            if accepted and game=='racing' and not racing_experiment.applies(candidate) and state.get('racing_baselines_initialized'):
                from coach import racing_mac
                if issue:=racing_mac.release_issue(state,candidate,same_source):
                    accepted=False
                    output['manual_result']={'game':game,'action':'improve','status':'waiting_evidence',
                                             'reason':issue,'draft_id':working(state).get('id')}
            if accepted and game == 'racing' and racing_experiment.applies(candidate):
                if issue := racing_experiment.publication_issue(state, candidate):
                    accepted = False
                    output['manual_result'] = {'game': game, 'action': 'improve', 'status': 'waiting_evidence',
                                               'reason': issue, 'draft_id': working(state).get('id')}
            if accepted and game=='fps':
                try:
                    if loop.draft_id(candidate) != candidate['id']:
                        raise ValueError('FPS plan draft identity changed in the worker result')
                    fps_plan_workflow.scope(candidate, state=state)
                except (ValueError, OSError, KeyError, TypeError) as exc:
                    accepted=False
                    scope='FAIL fps_plan_scope: '+str(exc)
                    state['repair_feedback']=scope
                    output['manual_result']={'game':game,'action':'improve','status':'no_candidate','reason':scope}
                    state['manual_result']=output['manual_result']
            seen=set(session.get('functional_keys') or [])|{loop.functional_draft_key(working(state))}
            if accepted and loop.functional_draft_key(candidate) in seen:
                accepted=False
                output['manual_result']={'game':game,'action':'improve','status':'duplicate_skipped',
                    'reason':'This functional candidate was already validated in the session.','draft_id':working(state).get('id')}
            if accepted:
                # Freeze before applying a result that completed after selection.
                ready_at=None
                if game=='racing':
                    from coach import racing_retained
                    candidate_review=racing_retained.current(state,candidate)
                    if candidate_review is None or candidate_review['status']=='response_observed':
                        ready_at=datetime.fromtimestamp(result_path.stat().st_mtime,timezone.utc)
                freeze(state,game=game,ready_at=ready_at)
                destination='next_draft' if session.get('release_snapshot') else 'draft'
                prior_version=candidate.get('series_version');series.stamp(state,candidate)
                if state.get('counted_series') and prior_version!=candidate.get('series_version'):
                    candidate['release_files']=release.prepare(game,state,candidate)
                if changed_context:
                    candidate['revalidation_required']=True
                    candidate['research_source_match']=current.get('source_match_id')
                state[destination]=candidate
                if game=='racing':
                    from coach import racing_map_baseline
                    try:racing_map_baseline.build(candidate['strategy'],code=candidate.get('code'))
                    except (OSError,ValueError,KeyError) as exc:research['map_baseline_error']=str(exc)[:400]
                session['accepted']=session.get('accepted',0)+1;session['no_progress']=0
                session['functional_keys']=sorted(set(session.get('functional_keys') or [])|{loop.functional_draft_key(candidate)})
                session['candidates']=(session.get('candidates',[])+[{'id':candidate['id'],
                    'name':candidate['strategy'].get('name'),'at':research['last_finished_at'],
                    'book':{k:v for k,v in candidate['strategy'].items() if k not in ('name','thesis')},
                    'experiment':candidate.get('experiment'),'selection':'next round' if destination=='next_draft' else 'current round contender'}])[-100:]
                research['candidate_scope']='next_round' if destination=='next_draft' else 'current_round'
            elif local_trial:
                session['no_progress'] = 0
                if sessions.stage(session) in ('improve', 'stalled'):
                    session['status'] = 'research_retained'
                research['candidate_scope'] = 'local_review'
            monitor_retry = (game == 'fps' and not accepted and not local_trial
                             and fps_plan_workflow.is_monitor_retry_plan(output.get('fps_planning')))
            if not accepted and not local_trial and not monitor_retry and not changed_context:
                session['no_progress']=session.get('no_progress',0)+1
            if output.get('manual_result') and (not changed_context or accepted):state['manual_result']=output['manual_result']
            # Accepted metadata reviews do not require a new artifact identity.
            if not changed_context and candidate.get('id')==current.get('working_id'):
                target=working(state)
                for key in ('experiment','assessment'):
                    if key in candidate:target[key]=candidate[key]
            research['last_error']=None
            research['infrastructure_errors']=0
            research.pop('context_recovery', None)
            research.pop('context_block', None)
            research.pop('waiting_evidence_version',None)
            delay=30 if accepted or local_trial else 0 if changed_context else min(600,60*2**min(session.get('no_progress',0),3))
            if monitor_retry:
                active_monitor = None if changed_context else monitor_accounts.retryable_issue(state, game)
                if active_monitor is None:
                    delay = 0
                    research.pop('monitor_retry_wait', None)
                else:
                    retry_at_override = active_monitor.get('retry_at')
                    delay = 60
                    research['monitor_retry_wait'] = True
            else:
                research.pop('monitor_retry_wait', None)
            plan = state.get('improvement_plan') or {}
            if game=='racing' and not accepted and not changed_context and not racing_experiment.ready(state):
                from coach import improvement_plan, racing_damage_probe, racing_ghost_tasks
                objective = (state.get('racing_sim_baseline') or {}).get('crossover_damage_target')
                ghost_task = (state.get('racing_sim_baseline') or {}).get('ghost_task')
                duplicate = (output.get('manual_result') or {}).get('status') == 'duplicate_skipped'
                skipped_failed_edit = duplicate and (output.get('racing_mac_result') or {}).get('status') == 'repeated_failed_edit'
                if (racing_damage_probe.next_probe(objective) or skipped_failed_edit
                        or (ghost_task and (racing_ghost_tasks.completed(state, ghost_task)
                                            or racing_ghost_tasks.retry_pending(state, ghost_task)))
                        or (duplicate and improvement_plan.current(plan))):
                    delay = 20
            exhausted = plan.get('status')=='waiting_result' and plan.get('jobs') and all(
                j.get('status')=='blocked' for j in plan['jobs'])
            simulation = state.get('racing_sim_baseline') or {}
            measured_deferral = plan.get('status') == 'waiting_evidence' and simulation.get('distance_cases')
            if (game=='racing' and not racing_experiment.ready(state) and not accepted and not changed_context
                    and not simulation.get('ghost_task') and (exhausted or measured_deferral)):
                from coach import improvement_plan
                improvement_plan.reopen(state,game)
            if current.get('provider_selection') and not accepted and not changed_context:
                from coach import improvement_plan
                if improvement_plan.current(state.get('improvement_plan')):
                    delay=0
        elif result.get('status')=='yielded':
            research.pop('monitor_retry_wait', None)
            research['last_error']=None
            research['yield_reason']=result.get('reason')
            delay=30
        elif result.get('status') == 'prompt_budget':
            research.pop('monitor_retry_wait', None)
            if changed_context:
                research.pop('prompt_budget_block', None)
                research.update(last_status='context_changed', last_error=None)
            else:
                research['last_error'] = result['error']
                research['prompt_budget_block'] = result['block']
            delay = 0
        elif result.get('status') == 'context_retrieval':
            research.pop('monitor_retry_wait', None)
            if changed_context:
                research.pop('context_recovery', None)
                research.pop('context_block', None)
                research.update(last_status='context_changed', last_error=None, status='queued')
                delay = 0
            else:
                delay = recover_racing_context(state, result)
        elif result.get('status')=='waiting_evidence':
            active_monitor = None if changed_context else monitor_accounts.retryable_issue(state, game)
            if changed_context:
                # Latest-only retention may remove an old job's trace while
                # the current match has complete evidence. Its wait is obsolete.
                research.update(last_status='context_changed',last_error=None)
                research.pop('waiting_evidence_version',None)
                research.pop('monitor_retry_wait', None)
                delay=0
            elif active_monitor is not None:
                research['last_error']=active_monitor['reason'][:1000]
                research['waiting_evidence_version']=evidence_version(read(folder/'input.json'))
                research['monitor_retry_wait']=True
                retry_at_override=active_monitor.get('retry_at')
                delay=60
            else:
                research['last_error']=str(result.get('error') or 'Waiting for verified evidence')[:1000]
                research['waiting_evidence_version']=evidence_version(read(folder/'input.json'))
                research.pop('monitor_retry_wait', None)
                delay=30
        else:
            research.pop('monitor_retry_wait', None)
            research['last_error']=str(result.get('error') or 'Research result unavailable')[:1000]
            research['infrastructure_errors']=research.get('infrastructure_errors',0)+1
            delay=min(300,30*2**min(research['infrastructure_errors']-1,4))
        research['retry_at']=(retry_at_override if retry_at_override is not None else
                              (datetime.now(timezone.utc)+timedelta(seconds=delay)).isoformat() if delay is not None else None)
        if result.get('status') == 'prompt_budget':
            research['status'] = 'blocked_prompt_budget' if not changed_context else 'queued'
        elif result.get('status') == 'context_retrieval':
            research.pop('prompt_budget_block', None)
        else:
            research.pop('prompt_budget_block', None)
            research['status']=('queued' if (result.get('status') in ('completed','yielded')
                                             and not research.get('monitor_retry_wait'))
                            or (changed_context and result.get('status')=='waiting_evidence') else
                            'waiting_evidence' if result.get('status')=='waiting_evidence'
                            or research.get('monitor_retry_wait') else 'retrying')
    loop.save_state(game,state)
    current.update(status='merged',result_status=result.get('status'),stale=stale,
                   changed_context=changed_context,finished_at=research['last_finished_at'])
    write(Path(store)/'research/job.json',current)
    # Retain one completed workspace per game, plus the current registry job.
    keep={current['id']}|{(loop.load_state(g).get('research') or {}).get('last_applied_job') for g in ('fps','racing')}
    for child in (Path(store)/'research').iterdir():
        if child.name not in keep and len(child.name)==32 and all(c in '0123456789abcdef' for c in child.name) and child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)


def eligible(state,now=None,game=None,*,expedited_repair=False):
    from coach import monitor_accounts
    from coach.round_control import reservation
    session=state.get('session') or {};now=now or datetime.now(timezone.utc)
    if not session.get('enabled') or not session.get('continuous_work') or reservation(state,now):return False
    if game and monitor_accounts.retryable_issue(state, game):
        return False
    if game == 'fps' and session.get('evidence_poll_error'):
        return False
    focus=(state.get('B' if state.get('phase')=='play_B' else 'A') or {}).get('last') or {}
    if not focus.get('match_id'):return False
    if game=='racing':
        from coach import racing_experiment, racing_mac
        if not racing_experiment.ready(state) and racing_mac.wait_reason(state,focus,working(state)):
            return False
    retry=(state.get('research') or {}).get('retry_at')
    research=state.get('research') or {}
    changed_evidence=(research.get('status')=='waiting_evidence' and
                      research.get('waiting_evidence_version')!=evidence_version(state))
    navigation_repair=(game=='fps' and research.get('last_status')=='completed' and
        (focus.get('training') or {}).get('status')=='verified' and (state.get('gate') or {}).get('ok') is False and
        any(str(b).startswith('navigation_') for b in (state.get('manual_result') or {}).get('blockers',[])))
    if retry and now<sessions.timestamp(retry) and not (changed_evidence or navigation_repair or expedited_repair):return False
    return f'{game}_monitor_upload' in state or bool(working(state).get('strategy'))


def prompt_budget_key(cfg, state):
    from coach.omlx import racing_budget_settings
    from coach.racing_experiment import AUTHORSHIP_CONTRACT
    return hashlib.sha256(json.dumps([
        result_context(state, 'racing'), state.get('improvement_plan_generation', 0),
        racing_budget_settings(cfg), AUTHORSHIP_CONTRACT
    ], sort_keys=True).encode()).hexdigest()


def context_recovery_key(state, block):
    """Bind retrieval recovery to the exact inputs and admitted job, not a timer."""
    from coach import improvement_plan
    plan = state.get('improvement_plan') or {}
    task = improvement_plan.current(plan) or {}
    return hashlib.sha256(json.dumps([block, plan.get('basis'), plan.get('created_at'),
        task.get('id'), task.get('attempts')], sort_keys=True).encode()).hexdigest()


def prepare_racing_recovery(state, block):
    """Drop obsolete operational holds without changing research evidence or budgets."""
    research = state.get('research') or {}
    key = context_recovery_key(state, block)
    if (research.get('context_recovery') or {}).get('block') != block:
        research.pop('context_recovery', None)
    if research.get('context_block') != key:
        research.pop('context_block', None)
    if research.get('prompt_budget_block') != block:
        research.pop('prompt_budget_block', None)


def recover_racing_context(state, result):
    """Retry once with feedback, then advance existing work without a false verdict."""
    from coach import improvement_plan, racing_experiment
    research = state.setdefault('research', {})
    key = context_recovery_key(state, result['block'])
    previous = research.get('context_recovery') or {}
    failures = previous.get('failures', 0) + 1 if previous.get('key') == key else 1
    plan = state.get('improvement_plan') or {}
    task = improvement_plan.current(plan)
    failure = {'key': key, 'block': result['block'], 'failures': failures, 'job_id': task.get('id') if task else None,
               'at': datetime.now(timezone.utc).isoformat(), 'error': str(result['error'])[:1000],
               'lookup_errors': (result.get('lookup_errors') or [])[:4],
               'available_references': (result.get('available_references') or [])[:8]}
    research.update(context_recovery=failure, last_error=failure['error'])
    research.pop('context_block', None)
    if failures < 2:
        research['status'] = 'retrying_context'
        return 30
    if task:
        task.update(status='blocked_context', stage='context', context_failure=failure)
        plan['updated_at'] = failure['at']
        if improvement_plan.current(plan):
            plan.update(status='working', reason=None)
            research['status'] = 'queued'
            return 0
        plan.update(status='waiting_result', reason='Source context could not be resolved; no candidate was evaluated.')
        ledger = (state.get('racing_research') or {}).get('plan_attempts', {})
        if admission := ledger.get(plan.get('racing_attempt_id')):
            admission.update(status='context_blocked', error=failure['error'])
        used = sum(row.get('basis') == plan.get('basis') for row in ledger.values())
        if (racing_experiment.ready(state) and plan.get('racing_attempt_id') in ledger
                and used < racing_experiment.plan_limit(state, plan.get('basis'))):
            research['status'] = 'queued'
            return 0
    research.update(status='blocked_context', context_block=context_recovery_key(state, result['block']))
    return None


def _cached_deferral(cfg,game,state):
    """Honor the same evidence-bound hold as the publisher, including next drafts."""
    from coach import loop, improvement_plan
    if game=='fps':
        plan=state.get('fps_planning') or {}
        return plan.get('decision') in fps_plan_workflow.DEFERRED and fps_plan_workflow.should_defer(plan, fps_plan_workflow.planning_context(cfg,state))
    from coach import racing_experiment
    research = state.get('research') or {}
    if research.get('prompt_budget_block') and research['prompt_budget_block'] == prompt_budget_key(cfg, state):
        return True
    if (research.get('context_block')
            and research['context_block'] == context_recovery_key(state, prompt_budget_key(cfg, state))):
        return True
    if racing_experiment.ready(state):
        return racing_experiment.holding(cfg, state)
    from coach import racing_cycle, racing_damage_probe, racing_ghost_tasks, racing_mac, racing_reference
    current = racing_mac.focus_for(state)
    target = racing_cycle.research_focus(state,current)
    damage = [r['match_id'] for r in racing_cycle.crossover_damage_cases(state,current)]
    saved_target = (state.get('racing_sim_baseline') or {}).get('crossover_damage_target') or {}
    if damage:
        if (damage != saved_target.get('match_ids')
                or saved_target.get('missing_match_ids', []) != [mid for mid in damage if not racing_cycle.verified_replay(mid)]
                or saved_target.get('evaluator') != racing_mac._fingerprint('crossover:wet')
                or saved_target.get('probe_inputs_version') != racing_damage_probe.INPUT_VERSION
                or any('last_racing_sample' not in row for row in saved_target['cases'])
                or racing_damage_probe.next_probe(saved_target)):
            return False
    if (state.get('racing_baselines_initialized') and racing_reference.context(target)
            and (state.get('racing_sim_baseline') or {}).get('match_id') != target.get('match_id')):
        return False
    if target.get('match_id') != current.get('match_id'):
        state = {**state, '_candidate_focus':target, '_draft_workspace':True}
    simulation = state.get('racing_sim_baseline') or {}
    progress = simulation.get('ghost_work') or {}
    current_ghost_evidence = (progress.get('status') == 'target_reached'
                              or (progress.get('status') == 'exhausted'
                                  and progress.get('control_reference_version') == racing_ghost_tasks.CONTROL_REFERENCE_VERSION))
    if (current_ghost_evidence and progress.get('source_match_id') == target.get('match_id')
            and progress.get('parent_sha256') == (current.get('training') or {}).get('source_hash')):
        reference = racing_ghost_tasks.reference(loop.STATE, target)
        if reference and reference['winner_match_id'] == progress['winner_match_id']:
            return True
    if (task := simulation.get('ghost_task')) and (
            racing_ghost_tasks.completed(state, task) or racing_ghost_tasks.retry_pending(state, task)):
        return False  # Resume the measured retry or select the next sector.
    planned_hold=improvement_plan.holding(cfg,game,state)
    if planned_hold is not None:return planned_hold
    if state.get('improvement_plan'):return False  # Changed basis supersedes legacy deferral metadata.
    plan=state.get('fps_planning' if game=='fps' else 'racing_planning') or {}
    if plan.get('decision') not in ('need_evidence','no_change'):return False
    focus=target
    view={**state,'draft':working(state),'_candidate_focus':focus}
    return plan.get('context')==loop.racing_evidence_key(cfg,view,focus) and not loop.racing_completion_review_needed(view)


def research_hold(cfg, game, state):
    """Read-only scheduler disposition, also used by the dashboard."""
    from coach import monitor_accounts
    if monitor_issue := monitor_accounts.retryable_issue(state, game):
        return {'state': 'waiting_evidence', 'reason': monitor_issue['reason'],
                'not_before_at': monitor_issue.get('retry_at')}
    if game == 'racing' and 'racing_monitor_upload' in state:
        from coach import racing_experiment
        _, issue = racing_experiment.research_parent(state)
        if issue:
            return {'state': 'waiting_evidence', 'reason': issue}
    if not _cached_deferral(cfg, game, state):
        return None
    if game == 'fps':
        plan = state.get('fps_planning') or {}
        decision = plan['decision']
        hosted = plan.get('hosted_context') or {}
        wait = hosted.get('research_status') or {}
        if decision == 'budget_exhausted' or (
                decision in ('duplicate', 'rejected', 'research_retained')
                and (wait.get('budget') or {}).get('exhausted')):
            return {'state': 'research_budget_exhausted', 'reason':
                    'Research used its allowance for the verified FPS replay. It resumes when new verified match evidence arrives.'}
        report_lines = (plan.get('report') or '').strip().splitlines()
        reason = (wait.get('reason') or hosted.get('reason') or plan.get('reason')
                  or (report_lines[-1] if report_lines else 'FPS research is on hold for the current replay.'))
        return {'state': wait.get('state') or fps_plan_lifecycle.WAIT_STATES[decision]['session'],
                'reason': reason[:500]}
    from coach import improvement_plan, racing_experiment
    research = state.get('research') or {}
    block = prompt_budget_key(cfg, state)
    if research.get('prompt_budget_block') == block:
        return {'state': 'blocked_prompt_budget', 'reason': research.get('last_error') or 'Required Racing context exceeds the prompt budget.'}
    if research.get('context_block') == context_recovery_key(state, block):
        return {'state': 'blocked_context', 'reason': research.get('last_error') or 'Required Racing context is unavailable.'}
    if racing_experiment.ready(state):
        parent, _ = racing_experiment.research_parent(state)
        key = racing_experiment.basis(cfg, state, improvement_plan.focus(state), parent)
        plan = improvement_plan.matching(state, key) or {}
        if plan.get('status') == 'waiting_evidence':
            return {'state': 'waiting_no_change' if plan.get('diagnosis', {}).get('decision') == 'no_change' else 'waiting_evidence',
                    'reason': plan.get('reason') or 'Waiting for new verified Racing evidence.'}
        return {'state': 'research_budget_exhausted', 'reason': 'The plan allowance for this Racing evidence is exhausted. New evidence or an explicit replan is required.'}
    plan = improvement_plan.view(state) or state.get('racing_planning') or {}
    return {'state': 'waiting_result' if plan.get('status') == 'waiting_result' else 'waiting_evidence',
            'reason': plan.get('reason') or 'Waiting for the current Racing experiment result or new evidence.'}


def cached_deferral(cfg, game, state):
    return research_hold(cfg, game, state) is not None


def experiment_provider(store,game,state):
    """An operator override expires on a new match or a new selected draft."""
    row=read(Path(store)/'research'/f'{game}-provider-experiment.json')
    match=evidence_version(state)[0]
    if not match or row.get('match_id')!=match or row.get('draft_id')!=working(state).get('id'):
        return None
    if row.get('profile')=='qwen' and str(row.get('model_slot')) in ('1','2'):
        return {'profile':'qwen','model_slot':str(row['model_slot'])}


def start_next(cfg,store):
    from coach import monitor_accounts, upload_control
    if upload_control.monitoring_only():
        return
    global _child
    from coach import loop
    if active(store) or cfg.llm_provider=='unavailable':return
    states={game:loop.load_state(game) for game in ('fps','racing')}
    from coach.config import load
    for game,state in states.items():
        selection=experiment_provider(store,game,state)
        from coach import improvement_plan
        expedited=bool(selection and (state.get('research') or {}).get('last_status')=='completed'
                       and (improvement_plan.current(state.get('improvement_plan')) or {}).get('status')=='repair')
        if not eligible(state,game=game,expedited_repair=expedited):continue
        try:worker_cfg=load(selection=selection) if selection else cfg
        except ValueError:continue
        if not cached_deferral(worker_cfg,game,state):break
    else:return
    # Preserve FPS priority while letting a waiting FPS cycle yield to racing.
    session=state['session'];draft=working(state)
    identifier=uuid.uuid4().hex;folder=Path(store)/'research'/identifier
    work=copy.deepcopy(state);work['draft']=copy.deepcopy(draft)
    work['_research_workspace']=str(folder/'state.json')
    focus=(state.get('B' if state.get('phase')=='play_B' else 'A') or {}).get('last') or {}
    target=focus
    if game == 'racing':
        from coach import racing_cycle, racing_experiment
        if not racing_experiment.ready(state):
            target = racing_cycle.research_focus(state, focus)
    work['_candidate_focus']=copy.deepcopy(target)
    request={'id':identifier,'game':game,'status':'starting','started_epoch':time.time(),
        'started_at':datetime.now(timezone.utc).isoformat(),'session_id':session['id'],
        'source_match_id':focus.get('match_id'),'working_id':draft.get('id'),
        'plan_generation':state.get('improvement_plan_generation',0),
        'result_context':result_context(state,game),
        'monitor_id': monitor_accounts.read(store, game).get('state_id')}
    if selection:request['provider_selection']=selection
    if game=='racing':
        request['target_match_id']=target.get('match_id')
        request['prompt_budget_key'] = prompt_budget_key(worker_cfg, state)
        for value in (state, work):
            prepare_racing_recovery(value, request['prompt_budget_key'])
    write(folder/'input.json',work);write(Path(store)/'research/job.json',request)
    output=(folder/'worker.out').open('ab',buffering=0)
    try:
        _child=subprocess.Popen([sys.executable,'-u','-m','coach','research-worker',str(folder)],
            cwd=ROOT,stdin=subprocess.DEVNULL,stdout=output,stderr=subprocess.STDOUT,start_new_session=True)
    except OSError as exc:
        write(folder/'result.json',{'status':'infrastructure_error','error':str(exc),'seconds':0})
        return
    finally:output.close()
    request['pid']=_child.pid;request['status']='running';write(Path(store)/'research/job.json',request)
    session['attempts']=session.get('attempts',0)+1
    state['research']={**state.get('research',{}),'status':'running','job_id':identifier,'started_at':request['started_at']}
    state['research'].pop('yield_reason', None)
    loop.save_state(game,state)


def run_worker(folder):
    """No canonical state writes, no scheduled upload and no release-time alarm."""
    from coach import loop, racing_experiment
    from coach import monitor_accounts, upload_control
    from coach.config import load, worker_provider
    from coach.agx import Agx
    from coach.omlx import OmlxPromptBudgetError
    if upload_control.monitoring_only():
        raise ValueError('Monitoring-only mode suspends research workers.')
    folder=Path(folder).resolve();store=loop.STATE
    if folder.parent!=(store/'research').resolve():raise ValueError('Invalid research workspace')
    state=read(folder/'input.json');current=job(store)
    if folder.name!=current.get('id'):raise ValueError('Research job identity mismatch')
    game=current['game'];started=time.monotonic();result={}
    with ((store/'research/worker.lock').open('a') as lock,
          worker_provider(current.get('provider_selection')),
          upload_control.publication_cycle(read_only=True)):
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        try:
            cfg=load()
            key = monitor_accounts.key(cfg, store, game)
            client=Agx(cfg.base_url,key)
            evidence_driven = game == 'racing' and racing_experiment.ready(state)
            if game=='racing' and not evidence_driven:
                from coach import racing_evaluation, racing_mac, racing_reference
                focus=state.get('_candidate_focus') or racing_mac.focus_for(state)
                baseline=(state.get('session') or {}).get('baseline') or loop.session_baseline(state,played=True)
                focus, baseline = racing_reference.comparison(state,focus,baseline)
                racing_evaluation.prepare(state,focus,baseline)
                loop.save_state(game,state)
            if game=='racing' and not evidence_driven and loop.review_selected_racing_completion(cfg,state):pass
            elif game=='racing' and not evidence_driven and loop.refresh_racing_draft(state):pass
            else:loop.manual_improve(cfg,game,state,client,request_id=current['id'],
                                    baseline_override=(state.get('session') or {}).get('baseline') if game=='racing' else None)
            result={'status':'completed'}
        except racing_experiment.RacingContextError as exc:
            result = {'status': 'context_retrieval', 'error': str(exc),
                      'lookup_errors': exc.lookup_errors, 'available_references': exc.available_references,
                      'block': current.get('prompt_budget_key') or prompt_budget_key(cfg, state)}
        except OmlxPromptBudgetError as exc:
            result = {'status': 'prompt_budget', 'error': str(exc),
                      'block': current.get('prompt_budget_key') or prompt_budget_key(cfg, state)}
        except loop.fps_evaluation.EvidenceUnavailable as exc:
            result={'status':'waiting_evidence','error':str(exc)}
        except Exception as exc:
            result={'status':'infrastructure_error','error':str(exc)}
        finally:
            write(folder/'output.json',state)
            result['seconds']=round(time.monotonic()-started,2);write(folder/'result.json',result)


def view(store):
    current=job(store)
    result={**{k:current.get(k) for k in ('game','pid','started_at','id','source_match_id','target_match_id')},'active':active(store)}
    identifier=current.get('id','')
    if result['active'] and len(identifier)==32 and all(c in '0123456789abcdef' for c in identifier):
        from coach import improvement_plan
        folder=Path(store)/'research'/identifier
        work=read(folder/'state.json') or read(folder/'input.json')
        result['plan']=improvement_plan.view(work)
    return result
