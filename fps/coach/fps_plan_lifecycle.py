"""Reason-aware wait states, hypothesis budgets and dependency invalidation.

Development timing pilot (2026-11-29, this machine): one Schema 4 paired
evaluation costs 0.5-1.5 s (M1/M2 probes) and dominates local work; the
proposal model call dominates latency. The epoch budget therefore bounds
distinct hypotheses (3) and LLM proposal rounds (6 = 2 per hypothesis), with
two validation retries inside a round and at most six candidate evaluations
(one proposal assessment plus up to one constituent pair per hypothesis).
"""

import hashlib
import json

POLICY_VERSION = 'fps-plan-lifecycle-3'
RESEARCH_BUDGET = {'hypotheses': 3, 'llm_attempts': 6, 'evaluations': 6, 'validation_retries': 2}
MAX_PROPOSAL_ROUNDS = 2

WAIT_STATES = {
    'no_change': {'session': 'waiting_no_change', 'retry': 'new_evidence', 'operator': False},
    'manual_review': {'session': 'manual_review_required', 'retry': 'operator', 'operator': True},
    'need_evidence': {'session': 'waiting_evidence', 'retry': 'dependency', 'operator': False},
    'duplicate': {'session': 'duplicate_hypothesis', 'retry': 'new_hypothesis', 'operator': False},
    'rejected': {'session': 'hypothesis_rejected', 'retry': 'new_hypothesis', 'operator': False},
    'research_retained': {'session': 'research_retained', 'retry': 'new_hypothesis', 'operator': False},
    'budget_exhausted': {'session': 'research_budget_exhausted', 'retry': 'new_evidence', 'operator': False},
    'monitoring_only': {'session': 'monitoring_only', 'retry': 'operator', 'operator': True},
    'inference_blocked': {'session': 'inference_blocked', 'retry': 'operator', 'operator': True},
    'match_failed': {'session': 'match_failed_review', 'retry': 'operator', 'operator': True},
}


def evidence_epoch(hosted):
    """Identity of the official evidence an attempt belongs to."""
    hosted = hosted or {}
    keys = ('match_id', 'sha256', 'version_id', 'source_hash', 'round_wins')
    return hashlib.sha256(json.dumps({key: hosted.get(key) for key in keys},
                                     sort_keys=True, default=str).encode()).hexdigest()


def hypothesis_id(row):
    fields = row.get('fields') or ([row['lever']] if row.get('lever') else [])
    return json.dumps([row.get('lever'), sorted(fields), row.get('value')],
                      sort_keys=True, default=str)


def field_key(fields):
    fields = fields if isinstance(fields, (list, tuple)) else [fields]
    return tuple(sorted(fields))


def epoch_attempts(state, hosted, reference_sha):
    """Split this match's attempts into the current and stale evidence epochs."""
    epoch = evidence_epoch(hosted)
    current, stale = [], []
    match_id = (hosted or {}).get('match_id')
    for row in state.get('fps_plan_attempts') or []:
        if row.get('reference_sha256') != reference_sha or row.get('source_match_id') != match_id:
            continue
        stored = row.get('evidence_epoch')
        (current if stored in (None, epoch) else stale).append(row)
    return current, stale, epoch


def budget_status(rows, *, duplicates=0, resources=None):
    used = len({hypothesis_id(row) for row in rows if row.get('lever')})
    allowance = dict(RESEARCH_BUDGET)
    calls = sum(max(1, (row.get('inference') or {}).get('calls', 1)) for row in rows) + duplicates
    evaluations = sum(row.get('evaluation_reservation', 1 + len(row['fields']) if len(row.get('fields') or []) > 1 else 1)
                      for row in rows)
    if resources is not None:
        calls = max(calls, resources.get('llm_attempts', 0))
        evaluations = max(evaluations, resources.get('evaluations', 0))
    return {
        'policy': POLICY_VERSION, 'allowance': allowance,
        'used': {'hypotheses': used, 'attempts': calls, 'duplicates': duplicates, 'evaluations': evaluations},
        'remaining': {'hypotheses': max(0, allowance['hypotheses'] - used),
                      'attempts': max(0, allowance['llm_attempts'] - calls),
                      'evaluations': max(0, allowance['evaluations'] - evaluations)},
        'exhausted': (used >= allowance['hypotheses'] or calls >= allowance['llm_attempts']
                      or evaluations >= allowance['evaluations']),
    }


def retryable_deferral(plan):
    """A retryable hypothesis outcome is not a terminal cached evidence hold."""
    plan = plan or {}
    if plan.get('decision') not in ('duplicate', 'rejected', 'research_retained'):
        return False
    wait = (plan.get('hosted_context') or {}).get('research_status') or {}
    budget = wait.get('budget') or {}
    return bool(wait.get('another_hypothesis') and not budget.get('exhausted'))


def alternatives(choices, rows, duplicates=()):
    """Legal fields with supported signals that this epoch has not tried yet."""
    blocked = {field for row in rows if row.get('lever') for field in (row.get('fields') or [row['lever']])}
    blocked.update(field for item in duplicates for field in field_key(item))
    return sorted(field for field in choices if field not in blocked)


def wait_state(decision, hosted=None, *, budget=None, choices=None, rows=(), stale=0, duplicates=()):
    """Compact reason-aware status for a deferred research decision."""
    spec = WAIT_STATES.get(decision, {'session': 'waiting_evidence', 'retry': 'context', 'operator': False})
    hosted = hosted or {}
    last = rows[-1] if rows else {}
    available = alternatives(choices or {}, rows, duplicates) if choices is not None else []
    if budget and budget.get('exhausted'):
        available = []
    reason = hosted.get('reason') or last.get('result') or ''
    if decision == 'duplicate':
        reason = hosted.get('duplicate', {}).get('reason') or 'This effective plan was already evaluated.'
    dependency = None
    if decision in ('need_evidence', 'monitoring_only', 'match_failed'):
        dependency = hosted.get('trace_status') or hosted.get('status')
    return {
        'state': spec['session'], 'decision': decision, 'reason': str(reason)[:500],
        'retry': spec['retry'], 'operator_required': spec['operator'],
        'blocking_dependency': dependency,
        'last_experiment': ({key: last.get(key) for key in ('id', 'lever', 'fields', 'value', 'accepted')
                             if key in last} if last else None),
        'budget': budget,
        'another_hypothesis': bool(available), 'available_fields': available,
        'stale_attempts': stale,
        'next_recheck': ('when the missing dependency is restored' if spec['retry'] == 'dependency'
                         else 'when official evidence or the planning context changes' if spec['retry'] in
                         ('new_evidence', 'context') else
                         'when a supported untried hypothesis exists' if spec['retry'] == 'new_hypothesis'
                         else 'after operator action'),
    }


def duplicate_entry(target, identity, hosted, epoch, reason):
    return {'map_id': target.get('map_id'), 'lever': target.get('lever'),
            'fields': target.get('fields') or [target.get('lever')], 'value': target.get('value'),
            'plan_sha256': identity.get('plan_sha256'), 'match_id': (hosted or {}).get('match_id'),
            'evidence_epoch': epoch, 'reason': reason}


def summary(status):
    """One compact human-readable line for status/reporting paths."""
    status = status or {}
    parts = [f"{status.get('state') or 'unknown'}: {status.get('reason') or 'no reason recorded'}"]
    last = status.get('last_experiment') or {}
    if last:
        parts.append(f"last {last.get('lever')}={last.get('value')} "
                     f"({'accepted' if last.get('accepted') else 'not accepted'})")
    remaining = (status.get('budget') or {}).get('remaining') or {}
    if remaining:
        parts.append(f"budget {remaining.get('hypotheses')} hypotheses / "
                     f"{remaining.get('attempts')} attempts left")
    parts.append('another hypothesis available' if status.get('another_hypothesis')
                 else 'no untried supported hypothesis')
    if status.get('operator_required'):
        parts.append('operator action required')
    if status.get('blocking_dependency'):
        parts.append(f"blocking dependency {status['blocking_dependency']}")
    parts.append('next recheck ' + str(status.get('next_recheck') or 'unspecified'))
    return '; '.join(parts)
