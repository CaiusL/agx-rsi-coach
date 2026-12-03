"""Evaluate the latest verified Racing result in a local review workspace."""

import hashlib

from coach import continuous, monitor_accounts, racing_experiment, racing_reference, series, training


def evaluate(cfg, state, focus, store, folder, check_enabled, *, replan_basis=None):
    identity = series.played_identity('racing', focus)
    if issue := monitor_accounts.baseline_issue(state, 'racing', identity or {}):
        raise training.EvidenceUnavailable(issue)
    if not identity or focus.get('status') != 'succeeded' or not racing_reference._public(focus):
        raise training.EvidenceUnavailable('Waiting for a completed Racing result with a verified own-seat replay.')
    trace = focus['training']
    try:
        raw, _ = training.paths('racing', focus['match_id'], focus['seat'])
        stat = raw.stat()
    except FileNotFoundError as exc:
        raise training.EvidenceUnavailable('Waiting for the retained Racing replay file.') from exc
    if (trace.get('file_size'), trace.get('file_mtime_ns')) != (stat.st_size, stat.st_mtime_ns):
        raise training.EvidenceUnavailable('Racing replay file changed. Waiting for verified evidence.')
    focus, parent, binding = racing_reference.played_parent(state, focus)
    if not parent:
        parent = racing_reference.restore_parent(store, identity['bundle_sha256'])
        binding = {**identity, 'match_id': focus['match_id'], 'draft_id': parent['id'], 'source_id': parent['source_id']}
    check_enabled()

    memory = store / 'racing-local-rsi'
    if identity_key := state.get('racing_monitor_id'):
        memory = memory / identity_key
    history = memory / 'history.json'
    previous = continuous.read(history)
    research = racing_experiment.data(state)
    research['champion'] = parent  # This copy compares against the played package.
    if row := racing_experiment.official_record(focus, parent, binding):
        research['official'][focus['match_id']] = row
    experiments = research['experiments']
    original = set(experiments)
    experiments.update(previous.get('experiments') or {})
    research['plan_attempts'] = previous.get('plan_attempts') or {}
    state.pop('improvement_plan', None)
    if plan := previous.get('plan'):
        state['improvement_plan'] = plan

    grants = dict(previous.get('replan_grants') or {})
    key = racing_experiment.basis(cfg, state, focus, parent)
    if key in grants:
        state['_local_racing_replan_basis'] = key

    def persist():
        continuous.write(history, {'plan': state.get('improvement_plan'), 'plan_attempts': research['plan_attempts'],
                                    'experiments': {key: value for key, value in experiments.items() if key not in original},
                                    'replan_grants': grants})

    before = racing_experiment.local_research_status(cfg, state, focus, parent)
    if replan_basis == key and before['can_replan'] and key not in grants:
        check_enabled()
        grants[key] = {'at': racing_experiment.now(), 'match_id': focus['match_id'],
                       'parent_sha256': parent['bundle_sha256'], 'extra_plans': 1}
        state['_local_racing_replan_basis'] = key
        persist()

    verdict = {'match_id': focus['match_id'], 'parent_sha256': parent['bundle_sha256'],
               'version_id': identity['version_id']}

    def disposition(reason):
        details = racing_experiment.local_research_status(cfg, state, focus, parent)
        if details['wait_state'] == 'authorship_exhausted':
            reason = (f"Authorship allowance exhausted: {details['plans_used']}/{details['plan_limit']} plans, "
                      f"{details['authorship_failures']} rejected implementations; no functional report. "
                      + ('One bounded local replan is available.' if details['can_replan']
                         else 'Local replan already used; waiting for changed evidence or authoring contract.'))
        elif details['wait_state'] == 'research_budget_exhausted':
            reason = f"Research allowance exhausted: {details['plans_used']}/{details['plan_limit']} plans. " + reason
        return {**verdict, **details, 'reason': reason}

    try:
        racing_experiment.improve(cfg, state, None, request_id=folder.name, local_review=folder)
    except training.EvidenceUnavailable as exc:
        result = disposition(str(exc))
        result['more_work'] = False
        if result['wait_state'] == 'working':
            result['wait_state'] = 'waiting_evidence'
        stage = 'no_change' if result['wait_state'] == 'waiting_no_change' else 'need_evidence'
        return stage, result
    finally:
        persist()
    result = state['manual_result']
    verdict = disposition(result['reason'])
    if (folder / 'candidate.zip').is_file():
        candidate = continuous.read(folder / 'candidate.json')
        return 'review_ready', {**verdict,
                                'candidate_name': candidate['strategy']['name'],
                                'bundle_sha256': hashlib.sha256((folder / 'candidate.zip').read_bytes()).hexdigest()}
    return 'no_candidate', verdict
