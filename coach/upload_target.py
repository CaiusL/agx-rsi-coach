"""Publish an existing validated draft to a separately selected AGX account.

The coach's observed account and live A/B records remain unchanged. Account
release receipts are kept separately so an alternate account can never reuse
another account's agent or an interrupted submission's idempotency key.
"""
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
import uuid
from coach import monitor_accounts, round_control, series, upload_control
from coach.agx import Agx, loads, new_key


def _path(game, account):
    if game not in ('fps', 'racing') or account not in upload_control.ACCOUNT_VARIABLES:
        raise ValueError('Invalid upload destination.')
    return upload_control.STORE / ('target-release-' + game + '-' + account + '.json')


def read(game, account):
    try:
        value = json.loads(_path(game, account).read_text())
        return value if isinstance(value, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise ValueError('The selected account release record cannot be read; check it before uploading.') from None


def write(game, account, value):
    path = _path(game, account)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name('.' + path.name + '.' + uuid.uuid4().hex + '.tmp')
    tmp.write_text(json.dumps(value))
    os.replace(tmp, path)


@upload_control.publication_cycle()
def submit(cfg, game, state, selected_id, account, request_id=None, *, validation_report=None):
    from coach import loop
    upload_control.require_allowed()
    if upload_control.target() != account:
        raise ValueError('The upload account changed after this request was queued. Submit it again.')
    prior = read(game, account)
    if prior.get('status') in ('in_progress', 'uncertain'):
        raise ValueError('An earlier upload for this account needs AGX confirmation before another can start.')
    draft = state.get('draft') or {}
    destination_key = upload_control.account_key(account)
    round_control.require_upload_allowed(
        monitor_accounts.publication_state(cfg, loop.STATE, game, destination_key), draft)
    if validation_report is None:
        error, report = loop.validate_release(game, state, selected_id)
        if error:
            raise ValueError(error)
    else:
        report = validation_report
    client = Agx(cfg.base_url, destination_key)
    competition = loop.GAMES[game]['competition_id']
    _, _, raw = client.get(f'/api/v1/python-submissions/competitions/{competition}/registration')
    registration = loads(raw)
    agent_id = registration.get('agent_id')
    if registration.get('registered') is not True or not isinstance(agent_id, str) or not agent_id:
        raise ValueError('This account has no registered agent for the selected game. Register it on AGX first.')
    # Bind only the target's registered agent. Keep the observed account's
    # release evidence in this isolated copy for the existing validation gates;
    # progress and remote receipts are written to the target's own record.
    work = deepcopy(state)
    work['_target_release_parent'] = (state.get('B') or {}).get('live_hash')
    for slot in ('A', 'B'):
        work.setdefault(slot, {})['agent_id'] = agent_id
    work['B'].update(strategy=deepcopy(draft['strategy']), code=draft.get('code'),
                     live_hash=None, blocked_hash=None, reject_count=0, seen=[])
    if game == 'fps':
        work['B']['peek_preservation_required'] = loop._fps_peek_required(draft)
        for name in ('fps_plan', 'release_files', 'validation_stage', 'author'):
            work['B'].pop(name, None)
            if name in draft:
                work['B'][name] = deepcopy(draft[name])
    release_id = new_key()
    receipt = {'status':'in_progress', 'game':game, 'account':account, 'agent_id':agent_id,
               'draft_id':selected_id, 'request_id':request_id, 'release_id':release_id,
               'account_id': monitor_accounts.account_id(destination_key),
               'parent': draft.get('played_parent') or {'match_id': draft.get('source_match_id'),
                   'bundle_sha256': (draft.get('racing_research') or {}).get('parent_sha256')},
               'started_at':datetime.now(timezone.utc).isoformat()}
    write(game, account, receipt)
    session = state.get('session') or {}
    scheduled = bool(request_id and request_id == session.get('id'))
    def persist(_game, working):
        attempt = working.get('release_attempt') or {}
        if attempt.get('release_id') == release_id:
            receipt['attempt'] = deepcopy(attempt)
            write(game, account, receipt)
            if scheduled and attempt.get('stage') == 'uploading_bundle':
                session.setdefault('upload_started', attempt.get('started_at'))
                session['status'] = 'uploading'
                loop.save_state(game, state)
    try:
        ok = loop.ensure_live(cfg, game, work, client, 'B', shared=True,
                              regenerate_on_rejection=False, release_id=release_id, persist=persist)
    except BaseException:
        receipt['status'] = 'uncertain' if receipt.get('attempt') else 'failed'
        write(game, account, receipt)
        raise
    receipt.update(status='published' if ok else 'failed',
                   finished_at=datetime.now(timezone.utc).isoformat())
    write(game, account, receipt)
    if ok:
        publication = series.publication_identity(receipt.get('attempt') or {})
        state.setdefault('target_uploads', {})[account] = {'started_at':receipt['started_at'],
            'draft_id':selected_id, 'release_id':release_id, 'publication': publication, 'parent': receipt['parent']}
        if game == 'racing' and publication:
            from coach import racing_experiment
            racing_experiment.record_publication(state, draft, publication)
    if scheduled and ok:
        session['target_receipt'] = {'account':account, 'draft_id':selected_id, 'release_id':release_id}
    label = next((a['label'] for a in upload_control.accounts() if a['id'] == account), 'selected account')
    state['manual_result'] = {'game':game, 'action':'upload', 'request_id':request_id,
        'status':'uploaded' if ok else 'upload_failed', 'draft_id':selected_id,
        'name':(draft.get('strategy') or {}).get('name'),
        'error':None if ok else 'AGX did not confirm the upload to the selected account.',
        'target_account':label, 'candidate_passed':report.count('PASS'),
        'candidate_total':report.count('PASS') + report.count('FAIL'),
        'at':datetime.now(timezone.utc).isoformat()}
    loop.save_state(game, state)
    return ok
