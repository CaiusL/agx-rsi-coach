"""On-demand Schema 4 evaluation and exact local artifacts."""

from coach import continuous


def evaluate(cfg, state, focus, store, folder, check_enabled):
    from coach import fps_plan, fps_plan_workflow

    previous = continuous.read(store / 'fps-local-rsi/history.json')
    for key in ('fps_plan_attempts', 'fps_plan_reviews'):
        if key in previous:
            state[key] = previous[key]
    candidate, report, hosted, decision = fps_plan_workflow.propose(cfg, state, None, focus, local_review=True)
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
