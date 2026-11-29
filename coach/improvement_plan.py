"""Durable model plans; implementation failures do not restart an investigation.

Jobs are independent experiments against the played baseline. Their results are
local evidence, never a claim that a strategy has won a match.
"""
import copy
from datetime import datetime, timezone
import hashlib
import json

from coach import source_file

VERSION = 1
ATTEMPTS_PER_JOB = 2  # Initial implementation and one repair, not a time budget.


def _now():
    return datetime.now(timezone.utc).isoformat()


def focus(state):
    slot=state.get('B' if state.get('phase')=='play_B' else 'A') or {}
    played=slot.get('last') or {}
    pinned=state.get('_candidate_focus') or {}
    if state.get('_draft_workspace') or state.get('_research_workspace'):
        return pinned or played
    return played or pinned


def basis(cfg, game, state):
    """Exclude trial selections, rejection counters and publication timestamps."""
    from coach import loop
    current = focus(state)
    view = {**state, '_candidate_focus': current}
    if game == 'fps':
        from coach import fps_context, fps_workflow
        anchor = fps_workflow.anchor(state)
        evidence = fps_context.planning_key(view, anchor.get('code') or loop.runtime_code(game),
                                            anchor.get('strategy') or {})
    else:
        from coach import racing_reference
        baseline = (state.get('session') or {}).get('baseline') or loop.session_baseline(state, played=True)
        slot = state.get('B' if state.get('phase') == 'play_B' else 'A') or {}
        _, exact, played_parent = racing_reference.played_parent(state, slot.get('last') or current)
        baseline = exact or baseline
        # racing_evidence_key also serves legacy per-proposal deferrals. Those
        # selected-draft/candidate-list fields must not invalidate a whole plan.
        view['draft'] = baseline
        view['session'] = {**(state.get('session') or {}), 'functional_keys': []}
        evidence = [loop.racing_evidence_key(cfg, view, current), played_parent]
        simulation = state.get('racing_sim_baseline') or {}
        parent = simulation.get('development_parent')
        if parent:
            target = simulation.get('distance_target') or {}
            evidence = [evidence, parent.get('draft_id'), target.get('track'), target.get('profile')]
        if damage := simulation.get('crossover_damage_target'):
            evidence = [evidence, damage['baseline_sha256'], damage['match_ids']]
        if task := simulation.get('ghost_task'):
            evidence = [evidence, task['id']]
    policy = hashlib.sha256(b''.join(source_file(name).read_bytes() for name in
        ('improvement_plan.py', 'validate.py', 'gate_fps.py' if game == 'fps' else 'gate_racing.py'))).hexdigest()
    return hashlib.sha256(json.dumps([VERSION, game, evidence, policy, state.get('improvement_plan_generation', 0),
        getattr(cfg, 'llm_provider', None), getattr(cfg, 'omlx_model', None)], sort_keys=True).encode()).hexdigest()


def matching(state, key):
    plan = state.get('improvement_plan') or {}
    return plan if plan.get('schema') == VERSION and plan.get('basis') == key else None


def current(plan):
    return next((job for job in (plan or {}).get('jobs', [])
                 if job.get('status') in ('queued', 'implementing', 'repair')), None)


def holding(cfg, game, state):
    """None means legacy/no plan, False means execute work, True means wait."""
    if not state.get('improvement_plan'):
        return None
    plan = matching(state, basis(cfg, game, state))
    return (not bool(current(plan)) and plan.get('status') != 'planning_retry') if plan else None


def archive(state):
    old = state.pop('improvement_plan', None)
    if old:
        # Keep the rationale and actual verdicts, not source files or raw data.
        state['improvement_plan_history'] = (state.get('improvement_plan_history', []) + [old])[-4:]


def install(state, game, key, diagnosis):
    archive(state)
    primary = {k: copy.deepcopy(v) for k, v in diagnosis.items() if k != 'next_jobs'}
    plan = {'schema': VERSION, 'basis': key, 'game': game,
            'source_match_id': focus(state).get('match_id'), 'created_at': _now(),
            'objective': diagnosis.get('objective') or diagnosis.get('hypothesis') or diagnosis.get('reason'),
            'diagnosis': primary, 'status': 'working', 'jobs': []}
    if primary.get('decision') in ('need_evidence', 'no_change'):
        plan.update(status='waiting_evidence', reason=primary.get('reason') or primary.get('uncertainty'))
    else:
        # The top-level intervention is job 1. Optional follow-ups must contain
        # their own source/measurement contract and are validated when executed.
        extra = diagnosis.get('next_jobs')
        extra = extra[:2] if isinstance(extra, list) else []
        seen = set()
        for artifact in [primary] + extra:
            if not isinstance(artifact, dict):
                continue
            artifact = {k: copy.deepcopy(v) for k, v in artifact.items() if k != 'next_jobs'}
            if artifact.get('decision') in ('need_evidence', 'no_change'):
                continue
            artifact['decision'] = 'implement'
            identity = json.dumps(artifact, sort_keys=True, ensure_ascii=False)
            if identity in seen:
                continue
            seen.add(identity)
            plan['jobs'].append({'id': str(len(plan['jobs']) + 1),
                'title': str(artifact.get('change') or artifact.get('function') or 'Implement hypothesis')[:300],
                'diagnosis': artifact, 'status': 'queued', 'attempts': 0, 'verdicts': []})
    if game == 'racing':
        from coach import racing_pit_witness, training
        focus_row = focus(state)
        trace = focus_row.get('training') or {}
        for job in plan['jobs']:
            artifact = job['diagnosis']
            if 'methods' in artifact and 'parameters' in artifact:
                continue  # Modern Racing uses the execution-level pit rules and optional witness evidence.
            intent = ' '.join(str(artifact.get(k) or '') for k in ('change', 'hypothesis', 'objective'))
            if not racing_pit_witness.cancellation({'strategy': {'thesis': intent}}):
                continue
            try:
                raw, _ = training.paths('racing', trace['match_id'], trace['seat'])
                anchor = racing_pit_witness.anchor(focus_row, raw)
            except (OSError, KeyError, ValueError, TypeError):
                anchor = {'status': 'unverified_official_trace'}
            artifact['pit_request_witness'] = anchor
            method = artifact.get('function') or artifact.get('method')
            if 'pit' in (artifact.get('methods') or []):
                method = 'Driver.pit'
            if anchor.get('status') != 'verified' or method != 'Driver.pit':
                reason = ('Official pit-request witness unavailable: ' + anchor['status'] if anchor.get('status') != 'verified'
                          else 'Stop cancellation requires Driver.pit, not the pit approach speed cap.')
                job.update(status='blocked', stage='planning', verdicts=[{'at': _now(), 'accepted': False,
                    'reasons': [reason], 'semantic_lever': 'pit_request_cancellation', 'witness': anchor}])
        if plan['jobs'] and not current(plan):
            plan.update(status='waiting_result', reason='Pit-request job blocked by its official witness or wrong lever; waiting for new evidence or a different plan.')
    state['improvement_plan'] = plan
    return plan


def planning_failed(state, game, key, error):
    old = matching(state, key) or {}
    errors = (old.get('planning_errors', []) + [str(error)[:800]])[-2:]
    if old.get('jobs'):
        return  # Implementation errors are attributed to the active job.
    state['improvement_plan'] = {'schema': VERSION, 'basis': key, 'game': game,
        'source_match_id': focus(state).get('match_id'), 'created_at': old.get('created_at') or _now(),
        'objective': 'Complete a usable model-authored plan', 'jobs': [], 'planning_errors': errors,
        'status': 'planning_retry' if len(errors) < 2 else 'waiting_evidence',
        'reason': 'Planning artifact invalid: '+errors[-1]+(
            '. Run sim + improve can retry; the selected draft remains scheduled.' if len(errors) == 2 else '')}


def begin(state, key):
    plan = matching(state, key)
    job = current(plan)
    if not job:
        return None
    job.update(status='implementing', stage='implementation', started_at=_now())
    state['_plan_job_id'] = job['id']
    return copy.deepcopy(job['diagnosis'])


def update_artifact(state, artifact):
    plan = state.get('improvement_plan') or {}
    job = next((j for j in plan.get('jobs', []) if j['id'] == state.get('_plan_job_id')), None)
    if job:
        job['diagnosis'] = {k: copy.deepcopy(v) for k, v in artifact.items() if k != 'next_jobs'}


def validating(state):
    job = current(state.get('improvement_plan'))
    if job and job['id'] == state.get('_plan_job_id'):
        job['stage'] = 'validation'


def finish(state, job_id, accepted, reasons=(), draft_id=None, tested_implementation=None, *, retry=True):
    plan = state.get('improvement_plan') or {}
    job = next((j for j in plan.get('jobs', []) if j['id'] == job_id), None)
    if not job:
        return
    job['attempts'] += 1
    job['verdicts'].append({'at': _now(), 'accepted': bool(accepted),
        'reasons': [str(x)[:600] for x in reasons][:4],
        'selected_draft_id': draft_id,
        **({'tested_implementation':tested_implementation} if tested_implementation else {})})
    job['stage'] = 'validated'
    job['status'] = 'passed' if accepted else 'repair' if retry and job['attempts'] < ATTEMPTS_PER_JOB else 'blocked'
    plan['updated_at'] = _now()
    if current(plan):
        plan.update(status='working', reason=None)
    else:
        passed = sum(j['status'] == 'passed' for j in plan['jobs'])
        plan.update(status='waiting_result', reason=(f'Plan finished: {passed}/{len(plan["jobs"])} jobs passed local selection. '
            'Waiting for new match evidence; Run sim + improve can request a revised plan.'))


def reopen(state, game):
    """An explicit improve request resumes work or requests a revised plan."""
    plan = state.get('improvement_plan') or {}
    if not plan or not current(plan):
        state['improvement_plan_generation'] = state.get('improvement_plan_generation', 0) + 1
    if plan and not current(plan):
        archive(state)
    if not state.get('improvement_plan'):
        state.pop(game + '_planning', None)
        state.pop('repair_diagnosis', None)


def view(state):
    plan = state.get('improvement_plan') or {}
    if not plan or plan.get('source_match_id') != focus(state).get('match_id'):
        return None
    job = current(plan)
    return {'status': plan['status'], 'reason': plan.get('reason'), 'objective': plan.get('objective'),
            'source_match_id': plan.get('source_match_id'), 'created_at': plan['created_at'],
            'current_job': job.get('id') if job else None,
            'jobs': [{k: j.get(k) for k in ('id', 'title', 'status', 'stage', 'attempts')} for j in plan['jobs']]}


def execution(state):
    plan = state.get('improvement_plan') or {}
    job = current(plan)
    return {'objective': plan.get('objective'), 'job': copy.deepcopy(job),
            'instruction': 'Implement this job, using its actual rejection feedback for a targeted repair. '
                'Preserve the accepted hypothesis and passing constraints. Do not invent a different '
                'strategy or claim a predicted gain was measured. Validation and selection run separately.'}


def prompt(game):
    from coach import validation_policy
    specific = ('Every next_jobs item needs decision implement, comparison, change, hypothesis, evidence, plan, '
        'uncertainty, function, exact source_quote, rejection_review and measurement {id,baseline,expected} '
        'using the same supplied source and measured opportunities.' if game == 'fps' else
        'Every next_jobs item needs comparison, change, hypothesis, evidence, plan, uncertainty and target '
        '(setup, driver or track_profile); a driver job also needs the exact existing Driver.method in function; '
        'a track_profile job needs the exact circuit ID in track and the same completion review required '
        'by the primary dispatch contract when recovering classification.')
    if validation_policy.experimental(game):
        specific=('Each job names its existing source function/lever, concrete hypothesis, evidence, coherent change and '
                  'a next-match falsifier. Existing local measurement IDs and numeric gain predictions are optional. '
                  'Treat adverse simulation results as evidence to explain, not mandatory thresholds to optimize.')
    return ('PERSISTENT PLAN: This is the comprehensive review for this game and evidence set. '
        'State an objective, prioritize supported causes, and describe the FIRST independent experiment '
        'in the usual top-level fields. Optionally add next_jobs: a list of up to TWO distinct follow-up '
        'experiments justified by these same facts. Do not invent extra jobs to fill the list. '
        'Jobs execute independently against the supplied played baseline; they do not stack unplayed tactics. '
        'Implementation and validation are separate stages for each job. Each job gets an initial '
        'implementation and one targeted repair using actual test feedback. After the planned work is '
        'exhausted, wait for new evidence rather than repeating the investigation. '
        'Only the primary artifact needs to fit the earlier word limit; keep each follow-up equally concise. '
        + specific)
