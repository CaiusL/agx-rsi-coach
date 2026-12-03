"""On-demand Schema 4 evaluation and exact local artifacts.

The operator-started local path shares measured research for a verified inactive
study reference or an exact pinned package with verified supporting match
signals. Both remain local-only; live publication behavior is unchanged.
"""

import hashlib
from pathlib import Path

from coach import continuous, monitor_accounts

MEASURED_BUDGET = 6


def _map_id(state, focus):
    from coach import fps_top_frag

    review = (state.get('fps_plan_reviews') or {}).get(focus.get('match_id')) or {}
    for row in (review, fps_top_frag.planning_evidence(focus) or {}, focus):
        map_id = row.get('map_id') if isinstance(row, dict) else None
        if map_id:
            return map_id
    return None


def _measured(cfg, state, focus, map_id, store=None, *, budget=MEASURED_BUDGET, evaluate_fn=None,
              map_record=None, memory_path=None, frozen=None):
    from coach import fps_experiment_memory, fps_plan, fps_plan_workflow

    try:
        reference = fps_plan.active_reference(fps_plan_workflow.shared_agent_id(state))
    except (OSError, ValueError):
        if 'fps_monitor_upload' in state:
            return None  # The replay-bound planner can use its exact local ZIP.
        raise
    provenance = reference.identity.get('reference') or {}
    if not fps_plan.is_map_schema(reference.identity['schema']):
        return None
    is_study = provenance.get('study_reference') is True
    if is_study:
        fps_plan.require_study_reference(reference, reference.identity['bundle_sha256'])
        kwargs = {}
    else:
        choices = fps_plan_workflow.active_measured_choices(state, focus, reference, map_id)
        if not choices:
            return None
        kwargs = {'levers': list(choices), 'evidence': {'levers': list(choices), 'source': 'verified_exact_pin_match'}}
    store_path = memory_path if memory_path is not None else (
        store / 'fps-local-rsi/experiments.jsonl' if store is not None else None)
    with fps_experiment_memory.run_lock(store_path):
        rows = fps_experiment_memory.load(store_path) if store_path is not None else []
        # Do not persist a retained result until the full assessment returns.
        run = fps_experiment_memory.run_measured(
            reference, map_id, memory_path=None, rows=rows, budget=budget, evaluate_fn=evaluate_fn,
            map_record=map_record, frozen=frozen, source='local-rsi', sequence=focus.get('match_id'), **kwargs)
        def persist():
            if store_path is not None:
                fps_experiment_memory.record_run(reference, run, memory_path=store_path, rows=rows,
                                                source='local-rsi', sequence=focus.get('match_id'))
        if run.get('status') != 'selected':
            persist()
            status = run.get('status') or 'no_change'
            reason = (run.get('selection') or {}).get('reason') or 'Measured research ended: ' + status
            return None, 'NOTE fps_plan_tactics: ' + reason, {'reason': reason}, status
        picked = ((run.get('selection') or {}).get('item') or {}).get('record')
        measured = {'source_hash': reference.identity['bundle_sha256'], 'evidence_id': focus.get('match_id'),
                    'candidates': [picked] if picked is not None else run['measurements']}
        try:
            result = fps_plan_workflow.research_measured(cfg, state, focus, measured, map_id, selection='greedy',
                                                         **({} if is_study else {'allow_active': True}))
        except Exception as exc:
            run['qualification'] = {'status': 'error', 'reason': str(exc)[:500]}
            run['status'] = 'qualification_error'
            persist()
            raise
        candidate, report, hosted, decision = result
        run['qualification'] = {'status': 'passed' if candidate is not None else 'rejected',
                                'reason': report.splitlines()[-1][:500], 'decision': decision}
        if candidate is None:
            run['status'] = 'qualification_rejected'
        persist()
        return result


def evaluate(cfg, state, focus, store, folder, check_enabled):
    from coach import fps_plan, fps_plan_workflow

    monitor_id = state.get('fps_monitor_id')
    memory = store / 'fps-local-rsi'
    if monitor_id:
        memory = memory / monitor_id
    previous = continuous.read(memory / 'history.json')
    history_keys = ('fps_plan_attempts', 'fps_plan_reviews', 'fps_plan_duplicates', 'fps_plan_resources', 'fps_planning')
    for key in history_keys:
        if key in previous:
            state[key] = previous[key]
    map_id = _map_id(state, focus)
    result = (_measured(cfg, state, focus, map_id, store, memory_path=memory / 'experiments.jsonl')
              if map_id and not monitor_accounts.baseline_issue(state, 'fps') else None)
    candidate, report, hosted, decision = result or fps_plan_workflow.propose(
        cfg, state, None, focus, local_review=True)
    (folder / 'validation.log').write_text(report + '\n')
    check_enabled()
    identity = None
    name = None
    if candidate:
        provenance = (candidate.get('fps_plan') or {}).get('reference') or {}
        if fps_plan_workflow.is_played_research(candidate):
            archive = Path(hosted['local_trial']['archive']).read_bytes()
            identity = candidate['fps_plan']
            if hashlib.sha256(archive).hexdigest() != identity['bundle_sha256']:
                raise ValueError('Retained local FPS research ZIP changed')
        elif provenance.get('study_reference') is True:
            study = fps_plan.active_reference(fps_plan_workflow.shared_agent_id(state))
            fps_plan.require_study_reference(study, provenance['bundle_sha256'])
            if candidate.get('upload_requested') is not False or (candidate.get('publication') or {}).get('eligible') is not False:
                raise ValueError('Study candidates must remain explicitly publication-ineligible')
            archive = fps_plan.build(candidate['strategy'], source=candidate['code'], study=study)
            _, identity = fps_plan_workflow.scope(candidate, archive, study=study)
        else:
            archive = fps_plan.build(candidate['strategy'], source=candidate['code'])
            _, identity = fps_plan_workflow.scope(candidate, archive)
            fps_plan.require_protected_runtime(fps_plan_workflow.shared_agent_id(state), identity)
        (folder / 'candidate.zip').write_bytes(archive)
        continuous.write(folder / 'candidate.json', candidate)
        name = candidate['strategy'].get('name')
    continuous.write(memory / 'history.json',
                     {k: state[k] for k in history_keys if k in state})
    verdict = {'match_id': focus.get('match_id'), 'decision': decision, 'candidate_name': name,
               'bundle_sha256': (identity or {}).get('bundle_sha256'),
               'reason': (hosted.get('reason') or ('Qualified Schema 4 experiment saved for local review.'
                                                  if candidate else report.splitlines()[-1][:360]))}
    if hosted.get('research_only'):
        verdict['more_work'] = fps_plan_workflow.fps_plan_lifecycle.retryable_deferral(
            {'decision': decision, 'hosted_context': hosted})
    return 'review_ready' if candidate else decision, verdict
