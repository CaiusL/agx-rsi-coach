"""Select each game’s evidence account independently of the publication account."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re

from coach import continuous, upload_control
from coach.agx import AgxError, loads

DEFAULT = 'configured'
GAMES = ('fps', 'racing')
DIGEST = re.compile(r'[a-f0-9]{64}')
RETRYABLE_STATUS = 'monitor_unavailable'


def account_id(key):
    return hashlib.sha256(key.encode()).hexdigest()


def control_path(store, game):
    if game not in GAMES:
        raise ValueError('Choose FPS or Racing.')
    return Path(store) / f'{game}_monitor.json'


def read(store, game):
    return continuous.read(control_path(store, game))


def label(game):
    return 'FPS' if game == 'fps' else 'Racing'


def key(cfg, store, game):
    selection = read(store, game)
    account = selection.get('account', DEFAULT)
    if account == DEFAULT:
        return cfg.account_key(game, 'A')
    selected = upload_control.account_key(account)
    if selection.get('account_id') != account_id(selected):
        raise ValueError(f'The {label(game)} monitoring credential changed. Select the account again.')
    return selected


def _state_path(store, game, identity):
    store = Path(store)
    if isinstance(identity, str) and DIGEST.fullmatch(identity):
        return store / f'{game}-monitor' / identity / 'state.json'
    return store / f'{game}.json'


def state_path(store, game):
    return _state_path(store, game, read(store, game).get('state_id'))


def logs(store, game):
    directory = Path(store) / 'logs' / game
    state = state_path(store, game)
    return state.parent / 'logs' if state.name == 'state.json' else directory


def view(cfg, state, store, game):
    selection = read(store, game)
    pending = selection.get('pending')
    default_key = cfg.account_key(game, 'A')
    accounts = upload_control.accounts()
    default = next((row for row in accounts if row['configured']
                    and upload_control.account_key(row['id']) == default_key), None)
    latest = (state.get(f'{game}_monitor_upload') or {}).get('latest')
    releases = []
    for label_key, release in (state.get('target_uploads') or {}).items():
        identity = release.get('publication')
        if not identity:
            continue  # Older receipts lack a verified account binding.
        path = _state_path(store, game, None if default_key and identity['account_id'] == account_id(default_key)
                           else identity['account_id'])
        try:
            destination = json.loads(path.read_text())
        except (OSError, ValueError):
            destination = {}
        name = next((row['label'] for row in accounts if row['id'] == label_key), label_key)
        releases.append({**identity, 'label': name, 'parent': release.get('parent'),
                         **played_matches(destination, identity)})
    return {
        'account': selection.get('account', DEFAULT), 'pending': {'account': pending['account']} if pending else None,
        'accounts': [{'id': DEFAULT, 'label': default['label'] if default else f'Configured {label(game)} account',
                      'configured': bool(default_key)},
                     *(row for row in accounts if row != default or row['id'] == selection.get('account'))],
        'latest': {**latest, **played_matches(state, latest)} if latest else None,
        'baseline': baseline(state, game),
        'played': latest_played(state, game),
        'destination_releases': releases,
        'reason': baseline_issue(state, game),
    }


def request(cfg, store, game, account):
    from coach import manual_jobs

    selected = cfg.account_key(game, 'A') if account == DEFAULT else upload_control.account_key(account)
    if not selected:
        raise ValueError(f'Choose a configured {label(game)} monitoring account.')
    with manual_jobs.guard():
        current = read(store, game)
        state_id = None if selected == cfg.account_key(game, 'A') else account_id(selected)
        account = DEFAULT if state_id is None else account
        if current.get('account_id') == account_id(selected) or (account == DEFAULT and not current.get('state_id')):
            current.pop('pending', None)
        else:
            current['pending'] = {'account': account, 'account_id': account_id(selected), 'state_id': state_id}
        continuous.write(control_path(store, game), current)
    return current.get('pending')


def apply_pending(cfg, store, game):
    """Called by the coach between cycles, after collecting the previous worker."""
    from coach import manual_jobs
    from coach.fps_navigation_release import FLAG

    store = Path(store)
    if not read(store, game).get('pending'):
        return
    with manual_jobs.guard():
        current = read(store, game)
        pending = current.get('pending')
        if (not pending or (game == 'fps' and (store / FLAG).exists())
                or any((store / f'manual_{kind}_{game}.json').exists() for kind in ('improve', 'running'))):
            return
        job = continuous.job(store)
        if job.get('game') in (None, game) and continuous.active(store):
            return
        if job.get('game') == game and job.get('status') in ('starting', 'running') and not upload_control.monitoring_only():
            return
        account = pending['account']
        selected = cfg.account_key(game, 'A') if account == DEFAULT else upload_control.account_key(account)
        if pending['account_id'] != account_id(selected):
            raise ValueError(f'The queued {label(game)} monitoring credential changed. Select the account again.')
        identity = pending.get('state_id')
        path = _state_path(store, game, identity)
        if path.exists():
            state = json.loads(path.read_text())
            state['manual_review'] = True
            if (state.get('session') or {}).get('enabled'):
                state['session'].update(enabled=False, status='stopped')
            continuous.write(path, state)
        continuous.write(control_path(store, game), pending)
    return account


def publication_state(cfg, store, game, destination_key):
    """Read any account-specific round reservation at the upload destination."""
    store = Path(store)
    path = _state_path(store, game, account_id(destination_key))
    if read(store, game).get('state_id') and destination_key == cfg.account_key(game, 'A'):
        path = _state_path(store, game, None)
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {}


def refresh(state, client, game, competition, now=None):
    """Read admission and select the baseline using activation or play evidence."""
    from coach import sessions

    now = now or datetime.now(timezone.utc)
    previous = state.get(f'{game}_monitor_upload') or {}
    if ('baseline' in previous and previous.get('retry_at')
            and now < datetime.fromisoformat(previous['retry_at'])):
        return False
    observation = {'retry_at': (now + timedelta(seconds=60)).isoformat(), 'baseline': None}
    try:
        with sessions.until((datetime.now(timezone.utc) + timedelta(seconds=8)).isoformat()):
            observation.update(_read_latest(state, client, game, competition))
    except (sessions.Deadline, AgxError, OSError, AttributeError, KeyError, TypeError, ValueError):
        observation['status'] = RETRYABLE_STATUS
        observation['retryable'] = True
        observation['reason'] = f'Could not check the monitored account’s latest {label(game)} upload. Retrying shortly.'
    state[f'{game}_monitor_upload'] = observation
    return True


def retryable_issue(state, game):
    """Return structured retry metadata only for transient monitor fetch failures."""
    observation = (state or {}).get(f'{game}_monitor_upload')
    if not isinstance(observation, dict):
        return None
    if observation.get('retryable') is True or observation.get('status') == RETRYABLE_STATUS:
        return {
            'status': observation.get('status') or RETRYABLE_STATUS,
            'reason': observation.get('reason')
            or f'Could not check the monitored account’s latest {label(game)} upload. Retrying shortly.',
            'retry_at': observation.get('retry_at'),
        }
    return None


def recover_retryable_wait(state, game, now=None):
    """Clear only monitor-timeout waits and stage stalls after refresh recovers."""
    if not isinstance(state, dict) or retryable_issue(state, game) is not None:
        return False
    from coach import sessions

    changed = False
    if game == 'fps':
        from coach import fps_plan_workflow

        if fps_plan_workflow.is_monitor_retry_plan(state.get('fps_planning')):
            state.pop('fps_planning', None)
            changed = True
    research = state.get('research')
    if isinstance(research, dict) and research.get('monitor_retry_wait'):
        research.pop('monitor_retry_wait', None)
        research['retry_at'] = None
        if research.get('status') == 'waiting_evidence':
            research['status'] = 'queued'
        changed = True
    session = state.get('session')
    if isinstance(session, dict):
        if session.get('monitor_retry_wait'):
            session.pop('monitor_retry_wait', None)
            session.pop('retry_at', None)
            changed = True
        timeout_np = session.pop('monitor_timeout_no_progress', 0)
        if type(timeout_np) is int and timeout_np > 0:
            session['no_progress'] = max(0, int(session.get('no_progress') or 0) - timeout_np)
            changed = True
        if changed and session.get('enabled') and session.get('status') in ('waiting_evidence', 'stalled'):
            try:
                if sessions.stage(session, now) == 'improve':
                    session['status'] = 'improving'
            except (KeyError, TypeError, ValueError):
                pass
    return changed


def _read_latest(state, client, game, competition):
    from coach import outcomes, series, upload_target
    from coach.loop import admission_of

    registration = loads(client.get(
        f'/api/v1/python-submissions/competitions/{competition}/registration')[2])
    agent = registration.get('agent_id')
    if registration.get('registered') is not True or not isinstance(agent, str) or not agent:
        return {'reason': f'The monitored account has no registered {label(game)} agent.'}
    if (state.get('A') or {}).get('agent_id') not in (None, agent):
        return {'reason': f'The registered {label(game)} agent changed. Review this account’s local state.'}
    state.setdefault('A', {})['agent_id'] = agent
    items = loads(client.get(f'/api/v1/python-submissions/agents/{agent}/bundles', {'limit': 100})[2])['items']
    versions = [row for row in items if row.get('agent_id') == agent and row.get('game_id') == game
                and admission_of(row)[0] == 'passed' and type(row.get('number')) is int
                and isinstance(row.get('version_id'), str) and row['version_id']
                and DIGEST.fullmatch(str(row.get('bundle_sha256')))]
    if not versions:
        return {'reason': f'The monitored account has no admitted {label(game)} upload yet.'}
    credential = getattr(client, 'api_key', None)
    owner = account_id(credential) if isinstance(credential, str) and credential else None

    def identity(row):
        protected = {name: entry['sha256'] for name, entry in (row.get('files') or {}).items()
                     if name != 'strategy.py' and isinstance(entry, dict)
                     and DIGEST.fullmatch(str(entry.get('sha256')))}
        return {**{name: row[name] for name in ('version_id', 'bundle_sha256', 'number')},
                'contract_id': row.get('contract_id'), 'account_id': owner, 'agent_id': agent,
                **({'protected_sha256': protected} if protected else {})}

    def matches(evidence, row):
        return bool(evidence and series.matches_publication(evidence, {
            'account_id': owner, 'agent_id': agent, 'version_id': row['version_id'],
            'bundle_sha256': row['bundle_sha256'],
        }))

    latest = max(versions, key=lambda row: row['number'])
    active = next((row for row in versions if row.get('activation_state') == 'active'), None)
    if active is None:
        played = latest_played(state, game)
        # A receipt may precede the first replay. A subsequent own-seat replay
        # takes precedence, including when an older version was reactivated.
        attempts = [state.get('release_attempt') or {}]
        for account in upload_control.ACCOUNT_VARIABLES:
            try:
                attempts.append(upload_target.read(game, account).get('attempt') or {})
            except ValueError:
                continue
        receipts = [series.publication_identity(attempt) for attempt in attempts
                    if isinstance(attempt, dict) and attempt.get('account_id') == owner]
        observed = [(outcomes._time({'created_at': receipt['activated_at']}), row)
                    for receipt in receipts for row in versions if matches(receipt, row)]
        observed.extend((outcomes._time(_focus(state)), row) for row in versions if matches(played, row))
        if observed:
            active = max(observed, key=lambda pair: pair[0])[1]
    return {'latest': identity(latest), 'baseline': identity(active) if active else None}


def baseline(state, game):
    observation = state.get(f'{game}_monitor_upload') or {}
    return observation.get('baseline', observation.get('latest'))


def _focus(state):
    return (state.get('B' if state.get('phase') == 'play_B' else 'A') or {}).get('last') or {}


def latest_played(state, game):
    from coach import series

    return series.played_identity(game, _focus(state))


def played_matches(state, publication):
    from coach import outcomes, series
    rows = {row['match_id']: row for row in state.get('match_outcomes', [])
            if series.matches_publication(row.get('played_package') or {}, publication)}
    first = min(rows.values(), key=lambda row: (outcomes._time(row), row['match_id']), default=None)
    return {'played_count': len(rows), 'first_played_match_id': first['match_id'] if first else None}


def baseline_issue(state, game, played=None):
    from coach import series

    observation = state.get(f'{game}_monitor_upload')
    if observation is None:
        return None
    if observation.get('reason'):
        return observation['reason']
    target = baseline(state, game)
    if not target:
        return f'Waiting for activation or verified play of a monitored {label(game)} version.'
    played = latest_played(state, game) if played is None else played
    if (not played or any(played.get(field) != target.get(field) for field in ('version_id', 'bundle_sha256'))
            or (target.get('account_id') and not series.matches_publication(played, target))):
        return f"Waiting for a verified own-seat replay of the monitored account’s {label(game)} v{target['number']}."
    return None
