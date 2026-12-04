"""Read-only queue projection plus the coach's durable execution cursor."""
from datetime import datetime, timedelta, timezone
from contextlib import suppress
import json
import os
from pathlib import Path
import uuid

from coach.config import ROOT
from coach import sessions, round_control, improvement_plan

STORE = ROOT/'state/scheduler.json'
GAMES = ('fps', 'racing')


def fps_focus_active(state):
    """Temporary operator watch; expires logically when a new validated draft passes."""
    try:focus=json.loads((STORE.parent/'fps_watch_priority.json').read_text())
    except (OSError,ValueError):return False
    if not focus.get('enabled'):return False
    draft=state.get('draft') or {}
    passed=draft.get('ready') and draft.get('validation_stage')=='offline_experiment' and draft.get('id')!=focus.get('baseline_id')
    return not passed


def read():
    try:return json.loads(STORE.read_text())
    except (OSError,ValueError):return {}


def mark(kind, game=None, **fields):
    """Only the singleton coach writes this cursor; the dashboard never does."""
    try:
        if (STORE.parent/'coach.pid').read_text().strip()!=str(os.getpid()):return
    except OSError:return
    current=read()
    if current.get('pid')!=os.getpid():current={}
    current.update(pid=os.getpid(),kind=kind,game=game,updated_at=datetime.now(timezone.utc).isoformat(),**fields)
    temporary=STORE.with_name(STORE.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        STORE.parent.mkdir(parents=True,exist_ok=True)
        temporary.write_text(json.dumps(current));temporary.replace(STORE)
    except OSError:
        with suppress(OSError):temporary.unlink(missing_ok=True)


def order(states,requested=(),now=None):
    due=[game for game in GAMES if (states.get(game,{}).get('session') or {}).get('enabled') and
         not sessions.matches_until_upload(states[game]) and
         sessions.stage(states[game]['session'],now) in ('upload','settling')]
    games=list(dict.fromkeys(due+list(requested or GAMES)))
    def priority(game):
        session=states.get(game,{}).get('session') or {}
        return (game not in due,session.get('upload_at','9999') if game in due else '',
                0 if game=='fps' else 1,session.get('model_work_seconds',0),session.get('last_cycle_finished_at',''))
    return sorted(games,key=priority)


def _date(value):
    try:return sessions.timestamp(value)
    except (TypeError,ValueError):return None


def _research_hold(cfg,game,state):
    """Use the worker's effective provider and evidence-bound disposition."""
    from coach import continuous
    from coach.config import load
    if cfg.llm_provider == 'unavailable':
        return {'state':'inference_blocked','reason':'Configure an available model provider to resume research.'}
    selection=continuous.experiment_provider(STORE.parent,game,state)
    try:worker_cfg=load(selection=selection) if selection else cfg
    except ValueError as exc:
        return {'state':'inference_blocked','reason':str(exc)}
    return continuous.research_hold(worker_cfg,game,state)


def _legacy_context_hold(cfg,game,state,now):
    """Project only the operational holds honored by the legacy session loop."""
    if cfg is None or game!='racing':return None
    session=state.get('session') or {};research=state.get('research') or {}
    statuses={'blocked_prompt_budget','blocked_context','retrying_context'}
    if session.get('status') not in statuses and research.get('status') not in statuses:return None
    from coach import continuous
    block=continuous.prompt_budget_key(cfg,state)
    if session.get('prompt_budget_block')==block:
        return {'state':'blocked_prompt_budget','reason':session.get('last_error') or 'Required Racing context exceeds the prompt budget.'}
    context_key=continuous.context_recovery_key(state,block)
    if research.get('context_block')==context_key:
        return {'state':'blocked_context','reason':research.get('last_error') or 'Required Racing context is unavailable.'}
    retry=_date(session.get('retry_at'))
    if (session.get('status')=='retrying_context' and retry and retry>now
            and (research.get('context_recovery') or {}).get('key')==context_key):
        return {'state':'retrying_context','not_before_at':retry.isoformat(),
                'reason':session.get('last_error') or 'Retrying source context before implementation.'}
    return None


def view(states,activity,pending,coach_pid,now=None,research=None,cfg=None):
    now=now or datetime.now(timezone.utc)
    live=activity if coach_pid and activity.get('pid')==coach_pid else {}
    owner=live.get('game') if live.get('kind') in ('improvement','upload') else None
    if research and research.get('active'):
        owner=research.get('game')
        live={**live,'game':owner,'kind':'improvement','started_at':research.get('started_at')}
        live.pop('remaining_games',None)
    requested=[g for g in GAMES if pending.get(g)]
    dispatch=order(states,requested,now)
    rows={}
    for game in GAMES:
        state=states.get(game) or {};session=state.get('session') or {};request=pending.get(game) or {}
        matches_remaining = sessions.matches_until_upload(state) if session.get('enabled') else 0
        row={'game':game,'state':'waiting','reason':'','position':None,'not_before_at':None,
             'estimated_start_window':None,'started_at':None,
             'upload_at':None if matches_remaining else session.get('upload_at'),
             'cutoff_at':None if matches_remaining else session.get('model_stop_at'),
             'round_at':session.get('round_at'),'matches_until_upload':matches_remaining,
             'uncapped':True}
        row['plan']=improvement_plan.view(state)
        active_research = research if research and research.get('active') and research.get('game') == game else {}
        worker_plan = active_research.get('plan') or {}
        worker_match = (active_research.get('target_match_id') or active_research.get('source_match_id')
                        or improvement_plan.focus(state).get('match_id'))
        if worker_plan and worker_plan.get('source_match_id') == worker_match:
            row['plan'] = worker_plan
            job = next((job for job in worker_plan['jobs'] if job['id'] == worker_plan['current_job']), None)
            if game == 'racing' and job and job['stage'] == 'validation':
                row['research_stage'] = 'mac_validation'
        if game == 'racing':
            coverage = (state.get('racing_mac_result') or {}).get('coverage') or {}
            if coverage.get('cases') and 'failures' in coverage:
                row['last_full_distance'] = {'passed': coverage['cases'] - len(coverage['failures']),
                                             'total': coverage['cases']}
        continuous=session.get('continuous_work')
        if continuous:
            row.update(continuous_work=True,release_state=session.get('status'),
                       snapshot_id=(session.get('release_snapshot') or {}).get('id'),
                       next_draft_id=(state.get('next_draft') or {}).get('id'))
        try:stage=sessions.stage(session,now) if session.get('enabled') else 'off'
        except (KeyError,ValueError):stage='off'
        pinned=round_control.reservation(state,now)
        if owner==game and live.get('kind')=='improvement':
            row.update(state='running',started_at=live.get('started_at'),reason='Improvement cycle is running independently of submission.' if continuous else 'Improvement cycle is running.')
            if row.get('research_stage') == 'mac_validation':
                row['reason'] = 'Validating the candidate in the Mac simulator.'
        elif continuous and session.get('enabled') and not pinned:
            hold=_research_hold(cfg,game,state) if cfg is not None else None
            if hold:
                row.update(state=hold['state'],reason=hold['reason'],
                           **({'not_before_at': hold['not_before_at']} if hold.get('not_before_at') else {}))
            elif cfg is None and row['plan'] and row['plan']['status'] in ('waiting_evidence','waiting_result'):
                row.update(state=row['plan']['status'],reason=row['plan']['reason'] or 'Planned work is complete; waiting for new evidence.')
            else:
                research_status=state.get('research') or {}
                retry=_date(research_status.get('retry_at'))
                if retry and retry>now:
                    if research_status.get('status')=='retrying_context':
                        row.update(state='retrying_context',not_before_at=retry.isoformat(),
                                   reason=research_status.get('last_error') or 'Retrying source context before implementation.')
                    else:
                        row.update(state='scheduled',not_before_at=retry.isoformat(),reason='Research retry backoff; scheduled submission runs independently.')
                else:
                    row.update(state='queued',reason='Ready for research; the submission cutoff does not stop improvement.')
        elif owner==game and live.get('kind')=='upload':
            row.update(state='uploading',reason='Publishing the selected draft; improvement is paused.')
        elif request.get('action')=='upload' or (stage=='upload' and not matches_remaining):
            row.update(state='release',reason='Upload takes priority over generation.')
        elif matches_remaining and stage in ('settling', 'upload', 'missed'):
            row.update(state='waiting_result',reason='Automatic upload waits for completed matches.')
        elif pinned:
            row.update(state='pinned',reason='Direct-authored draft protected until the target round starts.')
        elif stage in ('settling','missed','ready'):
            row.update(state='cutoff' if stage!='ready' else 'ready',reason='Selected draft retained for release; no further model work before this round.')
        elif request.get('action','improve')=='improve' and request:
            row.update(state='queued',reason='Manual improvement requested.')
        elif stage=='off':
            row.update(state='stopped',reason='Improvement session is stopped.')
        elif stage=='complete':
            row.update(state='waiting_result',reason='Next improvement starts after a new played result is recorded.')
        elif hold := _legacy_context_hold(cfg,game,state,now):
            row.update(hold)
        elif session.get('status') == 'waiting_evidence':
            planning = state.get('racing_planning' if game == 'racing' else 'fps_planning') or {}
            row.update(state='waiting_evidence',reason=planning.get('reason') or
                       'Waiting for new evidence. Scheduled release remains enabled.')
        elif stage=='stalled' and game=='racing':
            row.update(state='waiting_evidence',reason='No progress; waiting for new evidence. Scheduled release remains enabled.')
        elif session.get('status')=='yielding_to_fps_pass':
            row.update(state='waiting_fps',after_game='fps',reason='Temporary FPS watch: shared model reserved until a new FPS candidate passes. Racing release remains enabled.')
        elif session.get('status')=='yielding_to_fps' and _date(session.get('fps_retry_at')) and _date(session['fps_retry_at'])>now:
            row.update(state='waiting_fps',after_game='fps',reason='Shared model reserved for an upcoming FPS retry. Racing release remains enabled.')
        else:
            retry_times=[d for d in (_date(session.get('retry_at')),
                _date(session.get('strategy_retry_at')) if stage=='stalled' else None) if d and d>now]
            if retry_times:
                row.update(state='scheduled',not_before_at=max(retry_times).isoformat(),reason='Waiting for retry backoff to expire.')
            elif stage=='stalled' and not session.get('strategy_retry_at'):
                row.update(state='waiting_retry',reason='The next coach check will schedule a fresh diagnosis.')
            else:row.update(state='queued',reason='Ready for the next improvement cycle.')
        if not coach_pid and row['state'] in ('queued','scheduled','retrying_context','running','release','uploading'):
            row.update(state='offline',reason='Coach is stopped; no start time is available.')
        rows[game]=row
    eligible=[g for g in dispatch if rows[g]['state']=='queued']
    # Preserve the current loop's remaining turns rather than inventing a new order mid-cycle.
    remaining=[g for g in live.get('remaining_games',[]) if g in eligible]
    eligible=remaining+[g for g in eligible if g not in remaining]
    for position,game in enumerate(eligible,1):
        row=rows[game];row['position']=position
        if owner and 'remaining_games' in live and game not in live['remaining_games']:
            row.update(position=None,after_game=owner,reason='Eligible next loop; FPS priority is reassessed after the current cycle.')
            continue
        if owner and owner!=game:
            row['after_game']=owner
            row['reason']=f'After the current {owner.upper() if owner=="fps" else "racing"} cycle; submission does not stop research.' if row.get('continuous_work') else f'After the current {owner.upper() if owner=="fps" else "racing"} cycle, if time remains before cutoff.'
            samples=(states.get(owner,{}).get('session') or {}).get('cycle_durations_seconds') or []
            samples=[v for v in samples if isinstance(v,(int,float)) and v>0]
            started=_date(live.get('started_at'))
            if started and len(samples)>=2:
                first=max(now,started+timedelta(seconds=min(samples)))
                last=started+timedelta(seconds=max(samples))
                if last>now:
                    row['estimated_start_window']=[first.isoformat(),last.isoformat()]
                    row['estimate_basis']=f'Observed range of {len(samples)} completed {owner} cycles; approximate, not a reservation.'
        elif not owner and position==1 and coach_pid:
            poll=_date(live.get('next_poll_at'))
            row['estimated_start_window']=[max(now,poll or now).isoformat(),(max(now,poll or now)+timedelta(seconds=10)).isoformat()]
            row['estimate_basis']='Next coach check; data retrieval can delay the actual model start.'
        elif position>1:
            row['after_game']=eligible[position-2]
            row['reason']='After the preceding eligible improvement cycle; start time is conditional.'
    return {'at':now.isoformat(),'active_game':owner,'activity':live.get('kind','unknown'),
            'policy':'FPS priority; research continues independently of submission. One selected version per round.',
            'items':[rows[g] for g in sorted(GAMES,key=lambda g:(rows[g]['state']!='running',rows[g]['position'] or 99,0 if g=='fps' else 1))]}
