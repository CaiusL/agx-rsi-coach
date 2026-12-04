"""Build the FPS dashboard identities from independent evidence sources."""

from functools import lru_cache
import json

from coach import fps_foundation, fps_live_budget, fps_plan, fps_plan_workflow, monitor_accounts, outcomes, series


@lru_cache(maxsize=8)
def _checked_trial(directory, fingerprint):
    receipt, members = fps_foundation.approved_members(directory)
    book = fps_plan._literal_book(members['strategy.py'])
    return {
        'version_id': receipt['version_id'],
        'bundle_sha256': receipt['bundle_sha256'],
        'name': book.get('name'),
        'trial': directory.name.split('-', 1)[0],
        'at': receipt.get('updated_at'),
        'target_round_at': receipt.get('target_round_at'),
        'source': 'activation_receipt',
    }


def _trial_identity(path):
    directory = path.parent
    archive = next(p for p in (directory / 'qualified.zip', directory / 'candidate.zip') if p.is_file())
    stats = [(p.stat().st_mtime_ns, p.stat().st_size)
             for p in (path, archive, directory / 'qualification.json')]
    return _checked_trial(directory, tuple(stats))


def latest_activation(state, store, agent):
    attempt = state.get('release_attempt') or {}
    reply = attempt.get('activation_response') or {}
    current = None
    if (attempt.get('stage') == 'published' and agent and reply.get('agent_id') == agent
            and reply.get('submission_id') == attempt.get('submission_id')
            and reply.get('version_id') and attempt.get('bundle_sha256')):
        current = {'version_id': reply['version_id'], 'bundle_sha256': attempt['bundle_sha256'],
                   'at': attempt.get('confirmed_at'), 'target_round_at': attempt.get('active_from'),
                   'source': 'activation_receipt'}
    latest = outcomes._time({'created_at': (current or {}).get('at')})
    candidates = []
    for path in (store / 'fps-policy-trials').glob('*/agx-receipt.json') if agent else ():
        try:
            receipt = json.loads(path.read_bytes())
            if (receipt.get('state') == 'activated' and receipt.get('admission') == 'passed'
                    and receipt.get('agent_id') == agent):
                stamp = outcomes._time({'created_at': receipt.get('updated_at')})
                if stamp > latest:
                    candidates.append((stamp, path))
        except (OSError, ValueError, AttributeError):
            continue
    for _, path in sorted(candidates, reverse=True):
        try:
            return _trial_identity(path)
        except (OSError, ValueError, TypeError, KeyError, StopIteration):
            continue
    return current


def _monitored_runtime(state, focus):
    package = series.played_identity('fps', focus)
    faults = (focus.get('training') or {}).get('counts') or {}
    if (not package or focus.get('status') != 'succeeded'
            or any(faults.get(key) for key in ('fault_calls', 'empty_active_actions'))
            or monitor_accounts.baseline_issue(state, 'fps', package)
            or fps_live_budget._verified_release_trace(focus) is None):
        return None
    baseline = monitor_accounts.baseline(state, 'fps')
    for path in fps_plan_workflow.monitored_archives(state, focus):
        try:
            reference = fps_plan.played_research_reference(
                path.read_bytes(), version_id=package['version_id'], bundle_sha256=package['bundle_sha256'],
                match_id=focus['match_id'], contract_id=baseline.get('contract_id'),
                protected_sha256=baseline.get('protected_sha256'))
        except (OSError, ValueError, KeyError, TypeError, SyntaxError):
            continue
        return {'version_id': package['version_id'], 'bundle_sha256': package['bundle_sha256'],
                'schema': reference.identity['schema'], 'source': 'monitored_played'}
    return None


def view(state, latest, store):
    agent = fps_plan_workflow.shared_agent_id(state)
    try:
        pin = fps_plan.protected_runtime_pin(agent)
    except (OSError, ValueError):
        pin = None
    selected = state.get('next_draft') or state.get('draft') or {}
    selected_bundle = ((selected.get('fps_plan') or {}).get('bundle_sha256')
                       or (selected.get('release_files') or {}).get('bundle_sha256'))
    package = series.played_identity('fps', latest) or latest.get('played_package')
    if package is None and latest.get('match_id'):
        historical = next((row for row in state.get('match_outcomes', [])
                           if row.get('match_id') == latest['match_id'] and row.get('seat') == latest.get('seat')), {})
        package = historical.get('played_package')
    protected = _monitored_runtime(state, latest) if 'fps_monitor_upload' in state else None
    if protected is None and pin:
        protected = {'version_id': pin['agx_version_id'], 'bundle_sha256': pin['bundle_sha256'],
                     'schema': pin.get('plan_schema'), 'target_round_at': pin.get('target_round_at')}
    return {
        'latest_played': ({**package, 'match_id': latest['match_id']} if package else
                          {'match_id': latest['match_id'], 'status': 'awaiting_verified_own_seat'}
                          if latest.get('match_id') else None),
        'latest_activated': latest_activation(state, store, agent),
        'protected_runtime': protected,
        'selected_research_candidate': ({'draft_id': selected['id'],
                                         'name': (selected.get('strategy') or {}).get('name'),
                                         'bundle_sha256': selected_bundle,
                                         'ready': bool(selected.get('ready'))} if selected.get('id') else None),
    }
