"""Recheck carried controller drafts against the latest verified racing inputs."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json

from coach import racing_driver, racing_evaluation, racing_workflow, training

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='racing-retained')
_pending = None


def inputs(state, draft=None):
    from coach import loop, outcomes, racing_reference
    from coach.round_control import reservation

    watched = state.get('B' if state.get('phase') == 'play_B' else 'A') or {}
    focus = watched.get('last') or {}
    if draft is None:
        draft = state.get('draft') or {}
    from coach import racing_experiment
    if racing_experiment.applies(draft):
        return None
    from coach.racing_cycle import preserves_latest
    if preserves_latest(draft, focus):
        return None
    match = focus.get('match_id')
    if (not match or not draft.get('ready') or not draft.get('id')
            or draft.get('uploaded_id') == draft['id'] or not draft.get('strategy')
            or racing_evaluation.trial_source(draft) == match or reservation(state)):
        return None
    focus, compared = racing_reference.comparison(state, focus, watched, winner=False)
    baseline = compared.get('strategy') or {}
    # Physical setup is applied by AGX before the first callback. Replaying the
    # old car's inputs cannot rule out a change to that setup.
    if not baseline or any(draft['strategy'].get(k) != baseline.get(k)
                           for k in (*racing_workflow.CAR_FIELDS, 'start_compound')):
        return None
    code = compared.get('code') or loop.runtime_code('racing')
    valid_baseline = bool(compared.get('archive')) or outcomes._time(focus) >= outcomes._time({'created_at': watched.get('active_from')})
    trace = focus.get('training') or {}
    key = hashlib.sha256(json.dumps([match, focus.get('seat'), trace.get('status'), trace.get('sha256'),
        trace.get('file_size'), trace.get('file_mtime_ns'),
        racing_evaluation.identity(baseline, code), loop.draft_id(draft), valid_baseline]).encode()).hexdigest()
    return key, focus, draft, baseline, code, valid_baseline


def measure(key, focus, draft, baseline, code, valid_baseline):
    row = {'key': key, 'source_match_id': focus['match_id'], 'draft_id': draft['id'],
           'draft_name': draft['strategy'].get('name'), 'origin_match_id': racing_evaluation.trial_source(draft)}
    lever = (draft.get('experiment') or {}).get('lever')
    if isinstance(lever, str) and lever.startswith('Driver.'):
        row['driver_method'] = lever
    try:
        if not valid_baseline:
            raise training.EvidenceUnavailable('The published baseline changed after this race.')
        result = racing_driver.assess(draft.get('code') or code, draft['strategy'], code, baseline, focus)
        facts = result.get('facts') or {}
        active = sum(p.get('active_calls', 0) for p in (facts.get('phases') or {}).values())
        if (not active or facts.get('recorded_active_actions') != active
                or facts.get('baseline_action_mismatches') != 0 or facts.get('baseline_errors')):
            raise training.EvidenceUnavailable('The baseline did not reproduce the recorded active commands.')
        if any(facts.get(k) for k in ('exceptions', 'invalid_returns', 'unbound_active_calls',
                                     'wrong_track_calls', 'swallowed_errors', 'error')):
            return {**row, 'status': 'invalid_replay', 'reason': 'The carried draft failed recorded-input compatibility.'}
        changed = facts['changed_active_actions']
        return {**row, 'status': 'response_observed' if changed else 'no_effect',
                'active_calls': active, 'changed_active_actions': changed,
                'race_calls': facts.get('phases', {}).get('race', {}).get('active_calls', 0),
                'changed_race_actions': facts.get('phases', {}).get('race', {}).get('changed_active_actions', 0),
                'reason': ('The draft changed recorded commands. Lap pace and damage remain unmeasured.' if changed else
                           'The retained draft changed zero active commands on the latest race inputs. Keep the played version and replan from the measured pace gap.')}
    except (training.EvidenceUnavailable, OSError, ValueError, KeyError, TypeError) as exc:
        return {**row, 'status': 'unavailable', 'reason': str(exc)[:350],
                'retry_at': (datetime.now(timezone.utc) + timedelta(seconds=60)).isoformat()}


def current(state, draft=None):
    check = inputs(state, draft)
    if check is None:
        return None
    review = state.get('racing_retained_review') or {}
    if review.get('key') == check[0]:
        return review
    return {'status': 'pending', 'source_match_id': check[1]['match_id'],
            'draft_id': check[2]['id'], 'reason': 'Waiting for paired replay on the latest race.'}


def refresh(state):
    """Keep the publisher and shared model worker free while replay runs."""
    global _pending
    check = inputs(state) if (state.get('session') or {}).get('enabled') else None
    changed = False
    if _pending is not None and _pending.done():
        result = _pending.result()
        _pending = None
        if check and result['key'] == check[0]:
            previous = state.get('racing_retained_review') or {}
            state['racing_retained_review'] = result
            if result['status'] == 'no_effect' and previous.get('key') != result['key']:
                state.setdefault('research', {}).pop('retry_at', None)
            changed = True
    if check and _pending is None:
        review = current(state)
        due = review['status'] == 'unavailable' and review['retry_at'] <= datetime.now(timezone.utc).isoformat()
        if review['status'] == 'pending' or due:
            _pending = _executor.submit(measure, *check)
    return changed
