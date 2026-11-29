"""On-demand Schema 4 evaluation and exact local artifacts.

The measured branch exists so the normal operator-started local RSI path can
exercise the shared research engine when it runs against a verified inactive
study reference (offline/isolated state). The pinned production reference never
matches that branch, so live behavior is unchanged.
"""

from coach import continuous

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

    reference = fps_plan.active_reference(fps_plan_workflow.shared_agent_id(state))
    provenance = reference.identity.get('reference') or {}
    if provenance.get('study_reference') is not True or not fps_plan.is_map_schema(reference.identity['schema']):
        return None
    store_path = memory_path if memory_path is not None else (
        store / 'fps-local-rsi/experiments.jsonl' if store is not None else None)
    run = fps_experiment_memory.run_measured(
        reference, map_id, memory_path=store_path, budget=budget, evaluate_fn=evaluate_fn,
        map_record=map_record, frozen=frozen, source='local-rsi', sequence=focus.get('match_id'))
    if run.get('status') != 'selected':
        return None
    measured = {'source_hash': reference.identity['bundle_sha256'], 'evidence_id': focus.get('match_id'),
                'candidates': run['measurements']}
    return fps_plan_workflow.research_measured(cfg, state, focus, measured, map_id, selection='greedy')


def evaluate(cfg, state, focus, store, folder, check_enabled):
    from coach import fps_plan, fps_plan_workflow

    previous = continuous.read(store / 'fps-local-rsi/history.json')
    for key in ('fps_plan_attempts', 'fps_plan_reviews'):
        if key in previous:
            state[key] = previous[key]
    map_id = _map_id(state, focus)
    result = _measured(cfg, state, focus, map_id, store) if map_id else None
    candidate, report, hosted, decision = result or fps_plan_workflow.propose(
        cfg, state, None, focus, local_review=True)
    (folder / 'validation.log').write_text(report + '\n')
    check_enabled()
    identity = None
    name = None
    if candidate:
        archive = fps_plan.build(candidate['strategy'], source=candidate['code'])
        _, identity = fps_plan_workflow.scope(candidate, archive)
        fps_plan.require_protected_runtime(fps_plan_workflow.shared_agent_id(state), identity)
        (folder / 'candidate.zip').write_bytes(archive)
        continuous.write(folder / 'candidate.json', candidate)
        name = candidate['strategy'].get('name')
    continuous.write(store / 'fps-local-rsi/history.json',
                     {k: state[k] for k in ('fps_plan_attempts', 'fps_plan_reviews') if k in state})
    verdict = {'match_id': focus.get('match_id'), 'decision': decision, 'candidate_name': name,
               'bundle_sha256': (identity or {}).get('bundle_sha256'),
               'reason': ('Qualified Schema 4 experiment saved for local review.' if candidate else
                          hosted.get('reason') or report.splitlines()[-1][:360])}
    return 'review_ready' if candidate else decision, verdict
