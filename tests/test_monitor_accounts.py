import json
from datetime import datetime, timedelta, timezone
from io import BytesIO
from types import SimpleNamespace

import pytest

from coach import continuous, monitor_accounts, loop, manual_jobs, racing_experiment, ui, upload_control, upload_target


@pytest.fixture
def accounts(tmp_path, monkeypatch):
    monkeypatch.setattr(loop, 'STATE', tmp_path)
    monkeypatch.setattr(manual_jobs, 'STATE', tmp_path)
    monkeypatch.setattr(upload_control, 'STORE', tmp_path)
    secrets = {'AGX_API_KEY': 'fixture-c', 'AGX_API_KEY_2': 'fixture-j'}
    monkeypatch.setattr(upload_control, 'account_key', secrets.__getitem__)
    cfg = SimpleNamespace(account_key=lambda _game, _slot: secrets['AGX_API_KEY'])
    return cfg, secrets


@pytest.mark.parametrize('game, other', [('fps', 'racing'), ('racing', 'fps')])
def test_monitor_switch_keeps_upload_destination_and_account_states(accounts, tmp_path, game, other):
    cfg, secrets = accounts
    upload_control.select_account('AGX_API_KEY_2')
    loop.save_state(game, {'A': {'last': {'match_id': 'c-match'}}, 'session': {'enabled': True},
                            'round_authority': {'draft_id': 'c-draft'}})
    loop.save_state(other, {'A': {'last': {'match_id': 'race'}}})

    monitor_accounts.request(cfg, tmp_path, game, 'AGX_API_KEY_2')
    assert monitor_accounts.key(cfg, tmp_path, game) == secrets['AGX_API_KEY']
    assert monitor_accounts.apply_pending(cfg, tmp_path, game) == 'AGX_API_KEY_2'
    assert monitor_accounts.key(cfg, tmp_path, game) == secrets['AGX_API_KEY_2']
    assert not loop.load_state(game)['A'].get('last')
    assert monitor_accounts.logs(tmp_path, game) != tmp_path / 'logs' / game
    assert monitor_accounts.publication_state(cfg, tmp_path, game, secrets['AGX_API_KEY'])['round_authority']['draft_id'] == 'c-draft'
    loop.save_state(game, {'A': {'last': {'match_id': 'j-match'}}})
    assert loop.load_state(other)['A']['last']['match_id'] == 'race'
    assert upload_control.target() == 'AGX_API_KEY_2'

    monitor_accounts.request(cfg, tmp_path, game, monitor_accounts.DEFAULT)
    assert monitor_accounts.apply_pending(cfg, tmp_path, game) == monitor_accounts.DEFAULT
    c_state = loop.load_state(game)
    assert c_state['A']['last']['match_id'] == 'c-match'
    assert c_state['session']['enabled'] is False
    monitor_accounts.request(cfg, tmp_path, game, 'AGX_API_KEY_2')
    monitor_accounts.apply_pending(cfg, tmp_path, game)
    assert loop.load_state(game)['A']['last']['match_id'] == 'j-match'


@pytest.mark.parametrize('game, other', [('fps', 'racing'), ('racing', 'fps')])
def test_monitor_switch_waits_for_bound_requests(accounts, tmp_path, monkeypatch, game, other):
    cfg, _ = accounts
    monitor_accounts.request(cfg, tmp_path, game, 'AGX_API_KEY_2')
    queued = tmp_path / f'manual_improve_{game}.json'
    queued.write_text('{}')
    assert monitor_accounts.apply_pending(cfg, tmp_path, game) is None
    queued.unlink()
    monkeypatch.setattr(continuous, 'active', lambda _: True)
    assert monitor_accounts.apply_pending(cfg, tmp_path, game) is None
    assert monitor_accounts.key(cfg, tmp_path, game) == 'fixture-c'
    monkeypatch.setattr(continuous, 'job', lambda _: {'game': other, 'status': 'running'})
    assert monitor_accounts.apply_pending(cfg, tmp_path, game) == 'AGX_API_KEY_2'


@pytest.mark.parametrize('game', ['fps', 'racing'])
def test_dashboard_monitor_switch_is_available_in_monitoring_only_mode(accounts, tmp_path, monkeypatch, game):
    cfg, _ = accounts
    monkeypatch.setattr(ui, 'STATE', tmp_path)
    monkeypatch.setattr(ui, '_ui_cfg', cfg)
    monkeypatch.setattr(ui, '_token_ok', lambda _: True)
    (tmp_path / 'monitoring-only').touch()
    upload_control.select_account('AGX_API_KEY')
    original = (tmp_path / 'upload_control.json').read_bytes()
    body = b'{"account":"AGX_API_KEY_2"}'
    response = []
    handler = SimpleNamespace(path=f'/api/{game}-monitor', headers={'Content-Length': str(len(body))},
                              rfile=BytesIO(body), _json=lambda data, status: response.append((data, status)))
    ui.Handler.do_POST(handler)
    assert response == [({'ok': True, 'pending': True}, 202)]
    assert monitor_accounts.key(cfg, tmp_path, game) == 'fixture-c'
    assert (tmp_path / 'upload_control.json').read_bytes() == original


@pytest.mark.parametrize('game', ['fps', 'racing'])
def test_latest_monitor_version_requires_its_verified_own_seat_replay(game):
    def version(n, **overrides):
        row = {'agent_id': 'fps-agent', 'game_id': game, 'admission': 'passed',
               'number': n, 'version_id': f'v{n}', 'bundle_sha256': str(n) * 64,
               'files': {'agent.py': {'sha256': 'a' * 64}}}
        return {**row, **overrides}

    calls = []

    def get(path, params=None):
        calls.append(path)
        payload = ({'registered': True, 'agent_id': 'fps-agent'} if path.endswith('/registration')
                   else {'items': [version(7), version(9, admission='failed'), version(8, activation_state='active')]})
        return 200, {}, json.dumps(payload).encode()

    state = {'A': {'last': {'match_id': 'match', 'seat': 0, 'training': {
        'game': game, 'match_id': 'match', 'seat': 0, 'status': 'verified',
        'version_id': 'v7', 'source_hash': '7' * 64}}}}
    client = SimpleNamespace(get=get)
    now = datetime.now(timezone.utc)
    monitor_accounts.refresh(state, client, game, 'competition', now)
    assert state['A']['agent_id'] == 'fps-agent'
    assert state[f'{game}_monitor_upload']['latest']['number'] == 8
    assert 'v8' in monitor_accounts.baseline_issue(state, game)
    state['A']['last']['training'].update(version_id='v8', source_hash='8' * 64)
    assert monitor_accounts.baseline_issue(state, game) is None
    monitor_accounts.refresh(state, client, game, 'competition', now + timedelta(seconds=2))
    assert len(calls) == 2


@pytest.mark.parametrize('game', ['fps', 'racing'])
def test_admission_only_upload_keeps_played_baseline_until_confirmed_activation(accounts, game):
    credential = 'fixture-monitor'
    owner = monitor_accounts.account_id(credential)
    agent = 'fixture-agent'
    seen_at = datetime(2026, 12, 4, tzinfo=timezone.utc)
    versions = [{'agent_id': agent, 'game_id': game, 'admission': 'passed',
                 'number': n, 'version_id': f'v{n}', 'bundle_sha256': str(n) * 64}
                for n in (7, 8)]

    def get(path, params=None):
        payload = ({'registered': True, 'agent_id': agent} if path.endswith('/registration')
                   else {'items': versions})
        return 200, {}, json.dumps(payload).encode()

    client = SimpleNamespace(api_key=credential, get=get)
    focus = {'match_id': 'own-match', 'seat': 0, 'account_id': owner, 'agent_id': agent,
             'created_at': seen_at.isoformat(), 'training': {'game': game, 'status': 'verified',
                'match_id': 'own-match', 'seat': 0, 'version_id': 'v7', 'source_hash': '7' * 64}}
    activated_at = seen_at + timedelta(seconds=30)
    receipt = {'stage': 'published', 'account_id': 'another-owner', 'agent_id': agent,
               'admitted_version_id': 'v8', 'bundle_sha256': '8' * 64, 'remote_bundle_sha256': '8' * 64,
               'activation_response': {'version_id': 'v8'}, 'confirmed_at': activated_at.isoformat()}
    state = {'A': {'last': focus}, 'release_attempt': receipt, f'{game}_monitor_upload': {
        'latest': versions[1], 'retry_at': (seen_at + timedelta(minutes=5)).isoformat()}}
    parent = {'version_id': 'v7', 'bundle_sha256': '7' * 64}
    draft = ({'fps_plan': {'reference': {**parent, 'agx_version_id': 'v7', 'monitored_played': True}}}
             if game == 'fps' else {'played_parent': parent})

    monitor_accounts.refresh(state, client, game, 'competition', seen_at)
    assert state[f'{game}_monitor_upload']['latest']['version_id'] == 'v8'
    assert monitor_accounts.baseline(state, game)['version_id'] == 'v7'
    assert monitor_accounts.baseline_issue(state, game) is None
    assert loop._draft_superseded_by_monitored(state, game, draft) is None

    if game == 'fps':
        receipt['account_id'] = owner
    else:
        upload_target.write(game, 'AGX_API_KEY_2', {'attempt': {**receipt, 'account_id': owner}})
    monitor_accounts.refresh(state, client, game, 'competition', seen_at + timedelta(minutes=1))
    assert monitor_accounts.baseline(state, game)['version_id'] == 'v8'
    assert 'verified own-seat replay' in monitor_accounts.baseline_issue(state, game)
    assert 'superseded' in loop._draft_superseded_by_monitored(state, game, draft)

    focus['training'].update(version_id='v8', source_hash='8' * 64)
    assert monitor_accounts.baseline_issue(state, game) is None


@pytest.mark.parametrize('destination', ['AGX_API_KEY', 'AGX_API_KEY_2'])
def test_activated_package_waits_for_exact_played_match_on_destination(accounts, tmp_path, monkeypatch, destination):
    cfg, keys = accounts
    monkeypatch.setattr(upload_control, 'accounts', lambda: [
        {'id': key, 'label': key, 'configured': True} for key in keys])
    c = monitor_accounts.account_id(keys['AGX_API_KEY'])
    target = monitor_accounts.account_id(keys[destination])
    publication = {'version_id': 'challenger', 'bundle_sha256': 'a' * 64,
                   'agent_id': 'target-agent', 'account_id': target}
    incumbent = {'version_id': 'incumbent', 'bundle_sha256': 'b' * 64, 'account_id': c}
    experiment = {'id': 'trial', 'parent_sha256': incumbent['bundle_sha256'],
                  'bundle_sha256': publication['bundle_sha256'], 'functional': {'ok': True},
                  'scope': {'track': 'highland', 'weather': 'dry'}, 'plan': {'objective': 'race pace'},
                  'played_parent': incumbent, 'publications': {'activation': publication}}
    state = {'target_uploads': {destination: {'publication': publication}},
             'racing_research': {'champion': {}, 'official': {}, 'experiments': {'trial': experiment}}}

    def result(mid, identity):
        return {'status': 'succeeded', 'match_id': mid, 'seat': 0, 'rank': 2, 'account_id': identity['account_id'],
                'agent_id': identity.get('agent_id'),
                'training': {'game': 'racing', 'status': 'verified', 'match_id': mid, 'seat': 0,
                             'version_id': identity['version_id'], 'source_hash': identity['bundle_sha256']}}

    loop.record_played_package('racing', state, result('incumbent-race', incumbent))
    state['racing_research']['official']['wrong-owner'] = {
        'match_id': 'wrong-owner', 'package': {**publication, 'account_id': 'other-account'}}
    racing_experiment._evaluate_outcomes(state, publication['bundle_sha256'])
    assert not experiment.get('official_matches')
    loop.save_state('racing', state)
    def release():
        return monitor_accounts.view(cfg, state, tmp_path, 'racing')['destination_releases'][0]
    assert release()['played_count'] == 0
    destination_state = state if c == target else {}
    destination_ledger = state['racing_research']['official']
    for _ in range(2):
        loop.record_played_package('racing', destination_state, result('first-played', publication))
        destination_ledger['first-played'] = {'match_id': 'first-played', 'package': publication,
            'track': 'highland', 'weather': 'dry', 'winner_laps': 4, 'rules_version': 'fixture', 'complete': True}
        racing_experiment._evaluate_outcomes(state, publication['bundle_sha256'])
    continuous.write(monitor_accounts._state_path(tmp_path, 'racing', None if c == target else target), destination_state)
    assert release()['played_count'] == 1
    assert release()['first_played_match_id'] == 'first-played'
    if c != target:
        assert len(state['match_outcomes']) == 1
        assert not experiment.get('official_matches')
    else:
        assert experiment['official_matches'] == ['first-played']


def test_rank_outside_observed_leaderboard_page_is_explicitly_missing(monkeypatch):
    client = SimpleNamespace(get=lambda *_: (200, {}, b'{"items":[{"rank":1}],"total":245}'))
    monkeypatch.setattr(loop, 'latest_public_result', lambda *_: {'order': [{'rank': 3}]})
    board = loop.field_snapshot(client, 'racing')
    assert board['own_rank_observation'] == 'missing_from_returned_page'
    assert board['ours'] is None and board['field_size'] == 245
    assert board['latest_public_result']['order'] == [{'rank': 3}]


def test_monitored_version_supersedes_old_draft_without_upload_failure(monkeypatch):
    from unittest.mock import Mock
    from coach import sessions

    now = datetime.now(timezone.utc)
    upload_mock = Mock()
    monkeypatch.setattr(loop, 'upload_draft', upload_mock)
    monkeypatch.setattr(loop, 'save_state', Mock())

    fps_draft = {
        'id': 'fps-old', 'ready': True, 'strategy': {'name': 'old-fps', 'map_profiles': {}},
        'fps_plan': {'schema': 4, 'reference': {
            'monitored_played': True, 'agx_version_id': '73af1e66-old', 'bundle_sha256': '1' * 64}},
    }
    fps_state = {
        'phase': 'play_B', 'A': {}, 'B': {'last': {'match_id': 'm1', 'status': 'succeeded'}},
        'draft': fps_draft,
        'fps_monitor_upload': {'latest': {'version_id': '7a814f11-new', 'bundle_sha256': '2' * 64}},
        'session': {'id': 's1', 'enabled': True, 'status': 'improving', 'baseline': {'matches': 0},
                    'round_at': (now + timedelta(minutes=11)).isoformat(),
                    'upload_at': (now - timedelta(minutes=1)).isoformat(),
                    'model_stop_at': (now - timedelta(minutes=2)).isoformat()},
    }
    msg = loop.session_step(SimpleNamespace(), 'fps', fps_state, object())
    assert 'superseded' in msg and '73af1e66' in msg and '7a814f11' in msg
    assert fps_state['session']['status'] == 'no_candidate'
    upload_mock.assert_not_called()
    fps_view = ui.draft_view(fps_state)
    assert fps_view['superseded'] and 'superseded' in fps_view['superseded']

    racing_draft = {
        'id': 'rac-old', 'ready': True, 'strategy': {'name': 'old-rac', 'stops': [{'lap': 1, 'compound': 'medium'}]},
        'played_parent': {'version_id': '35dfe1d7-old', 'bundle_sha256': '3' * 64},
    }
    racing_state = {
        'phase': 'play_B', 'A': {}, 'B': {'last': {'match_id': 'm2', 'status': 'succeeded'}},
        'draft': racing_draft,
        'racing_monitor_upload': {'latest': {'version_id': '53bf1c50-new', 'bundle_sha256': '4' * 64}},
        'session': {'id': 's2', 'enabled': True, 'status': 'improving', 'baseline': {'matches': 0},
                    'round_at': (now + timedelta(minutes=11)).isoformat(),
                    'upload_at': (now - timedelta(minutes=1)).isoformat(),
                    'model_stop_at': (now - timedelta(minutes=2)).isoformat()},
    }
    rmsg = loop.session_step(SimpleNamespace(), 'racing', racing_state, object())
    assert 'superseded' in rmsg and '35dfe1d7' in rmsg and '53bf1c50' in rmsg
    assert racing_state['session']['status'] == 'no_candidate'
    upload_mock.assert_not_called()
    rac_view = ui.draft_view(racing_state)
    assert rac_view['superseded'] == rac_view['release_blocker'] and 'superseded' in rac_view['superseded']


@pytest.mark.parametrize('game', ['fps', 'racing'])
def test_transient_monitor_refresh_failure_sets_structured_retry_status_and_recovers(game):
    from coach.agx import AgxError

    now = datetime(2026, 12, 4, 14, 0, tzinfo=timezone.utc)
    state = {}
    failing_client = SimpleNamespace(get=lambda *_a, **_kw: (_ for _ in ()).throw(AgxError('timed out')))
    assert monitor_accounts.refresh(state, failing_client, game, 'competition', now) is True
    issue = monitor_accounts.retryable_issue(state, game)
    assert issue is not None
    assert issue['status'] == monitor_accounts.RETRYABLE_STATUS
    assert issue['retry_at'] == (now + timedelta(seconds=60)).isoformat()
    assert state[f'{game}_monitor_upload']['retryable'] is True
    assert 'Retrying shortly.' in monitor_accounts.baseline_issue(state, game)

    def ok_get(path, params=None):
        payload = ({'registered': True, 'agent_id': 'agent-1'} if path.endswith('/registration')
                   else {'items': [{'agent_id': 'agent-1', 'game_id': game, 'admission': 'passed',
                                    'number': 8, 'version_id': 'v8', 'bundle_sha256': '8' * 64,
                                    'activation_state': 'active'}]})
        return 200, {}, json.dumps(payload).encode()

    assert monitor_accounts.refresh(state, SimpleNamespace(get=ok_get), game, 'competition', now + timedelta(seconds=61)) is True
    assert monitor_accounts.retryable_issue(state, game) is None


def test_monitor_timeout_collect_preserves_no_progress_and_uses_monitor_retry_deadline(accounts, tmp_path, monkeypatch):
    from coach import fps_plan_workflow, improvement_queue

    cfg, _ = accounts
    cfg.llm_provider = 'omlx'
    now = datetime(2026, 12, 4, 14, 0, tzinfo=timezone.utc)
    retry_at = (now + timedelta(seconds=60)).isoformat()
    state = {
        'phase': 'play_A',
        'A': {'last': {'match_id': 'm1', 'seat': 0, 'status': 'succeeded',
                       'training': {'game': 'fps', 'match_id': 'm1', 'seat': 0, 'status': 'verified',
                                    'version_id': 'v7', 'source_hash': '7' * 64}}},
        'draft': {'id': 'draft-0', 'strategy': {'name': 'base'}, 'code': 'pass'},
        'fps_monitor_upload': {
            'status': monitor_accounts.RETRYABLE_STATUS, 'retryable': True,
            'retry_at': retry_at, 'baseline': None,
            'reason': 'Could not check the monitored account’s latest FPS upload. Retrying shortly.',
        },
        'session': {
            'id': 's1', 'enabled': True, 'continuous_work': True, 'status': 'improving',
            'attempts': 2, 'accepted': 0, 'no_progress': 2,
            'round_at': (now + timedelta(minutes=30)).isoformat(),
            'upload_at': (now + timedelta(minutes=18)).isoformat(),
            'model_stop_at': (now + timedelta(minutes=17)).isoformat(),
        },
    }
    monkeypatch.setattr(continuous, 'result_context', lambda _s, _g: ['ctx'])
    monkeypatch.setattr(loop, 'load_state', lambda game: state if game == 'fps' else {'session': {'enabled': False}})
    saved = {}
    monkeypatch.setattr(loop, 'save_state', lambda game, data: saved.__setitem__(game, data))
    monkeypatch.setattr(monitor_accounts, 'read', lambda _store, _game: {'state_id': 'mon-1'})
    monkeypatch.setattr(improvement_queue, 'STORE', tmp_path / 'store')

    job_id = 'a' * 32
    folder = tmp_path / 'research' / job_id
    continuous.write(tmp_path / 'research/job.json', {
        'id': job_id, 'game': 'fps', 'status': 'running', 'monitor_id': 'mon-1',
        'session_id': 's1', 'source_match_id': 'm1', 'working_id': 'draft-0',
        'plan_generation': 0, 'result_context': ['ctx'],
    })
    _, report, hosted, decision = fps_plan_workflow.propose(cfg, state, None, state['A']['last'])
    assert decision == 'need_evidence'
    assert hosted['monitor_retryable'] is True
    assert hosted['monitor_status'] == monitor_accounts.RETRYABLE_STATUS
    assert hosted['retry_at'] == retry_at
    worker_plan = {'decision': decision, 'report': report, 'hosted_context': hosted, 'context': ['p']}
    assert fps_plan_workflow.is_monitor_retry_plan(worker_plan) is True
    continuous.write(folder / 'output.json', {'fps_planning': worker_plan})
    continuous.write(folder / 'result.json', {'status': 'completed', 'seconds': 0.1})

    continuous.collect(tmp_path)
    collected = saved['fps']
    assert collected['session']['no_progress'] == 2
    assert collected['research']['monitor_retry_wait'] is True
    assert collected['research']['retry_at'] == retry_at
    assert collected['research']['status'] == 'waiting_evidence'
    assert continuous.eligible(collected, now, game='fps') is False
    hold = continuous.research_hold(cfg, 'fps', collected)
    assert hold == {'state': 'waiting_evidence', 'reason': state['fps_monitor_upload']['reason'], 'not_before_at': retry_at}


def test_monitor_recovery_clears_only_monitor_wait_preserves_genuine_stall_and_cutoff(monkeypatch):
    from unittest.mock import Mock
    from coach import fps_plan_workflow

    now = datetime.now(timezone.utc)
    monitor_plan = {
        'decision': 'need_evidence',
        'hosted_context': {'status': fps_plan_workflow.EVIDENCE_HOLD, 'monitor_retryable': True,
                           'monitor_status': monitor_accounts.RETRYABLE_STATUS},
        'report': 'NOTE fps_plan_tactics: Could not check.',
    }

    # Case 1: timeout-induced stall recovers cleanly once monitor_upload succeeds
    import hashlib
    from pathlib import Path
    prompt_version = hashlib.sha256(Path(loop.__file__).with_name('prompts.py').read_bytes()).hexdigest()[:16]
    stalled_state = {
        'phase': 'play_A',
        'A': {'last': {'match_id': 'm1', 'seat': 0, 'status': 'succeeded',
                       'training': {'game': 'fps', 'status': 'verified', 'version_id': 'v8', 'source_hash': '8' * 64}}},
        'fps_monitor_upload': {'latest': {'version_id': 'v8', 'bundle_sha256': '8' * 64, 'number': 8},
                               'baseline': {'version_id': 'v8', 'bundle_sha256': '8' * 64, 'number': 8}},
        'fps_planning': dict(monitor_plan),
        'research': {'status': 'waiting_evidence', 'monitor_retry_wait': True,
                     'retry_at': (now + timedelta(minutes=8)).isoformat()},
        'session': {'id': 's1', 'enabled': True, 'continuous_work': True, 'status': 'stalled',
                    'prompt_version': prompt_version,
                    'no_progress': 3, 'monitor_timeout_no_progress': 1, 'monitor_retry_wait': True,
                    'retry_at': (now + timedelta(minutes=8)).isoformat(),
                    'round_at': (now + timedelta(minutes=30)).isoformat(),
                    'upload_at': (now + timedelta(minutes=18)).isoformat(),
                    'model_stop_at': (now + timedelta(minutes=17)).isoformat()},
    }
    monkeypatch.setattr(loop, 'save_state', Mock())
    monkeypatch.setattr(loop, 'refresh_match_evidence', Mock())
    msg = loop.session_step(SimpleNamespace(omlx_model='m', llm_provider='omlx'), 'fps', stalled_state, None)
    assert 'fps_planning' not in stalled_state
    assert 'monitor_retry_wait' not in stalled_state['research']
    assert stalled_state['research']['status'] == 'queued'
    assert stalled_state['research']['retry_at'] is None
    assert stalled_state['session']['no_progress'] == 2
    assert stalled_state['session']['status'] == 'improving'
    assert 'research worker' in msg

    # Case 2: genuine strategy stall (no_progress >= 3 unrelated to timeout) stays stalled
    genuine_stall = {
        'fps_monitor_upload': {'latest': {'version_id': 'v8', 'bundle_sha256': '8' * 64, 'number': 8}},
        'fps_planning': dict(monitor_plan),
        'research': {'status': 'waiting_evidence', 'monitor_retry_wait': True, 'retry_at': '2026-12-04T14:08:00+00:00'},
        'session': {'id': 's2', 'enabled': True, 'continuous_work': True, 'status': 'stalled',
                    'no_progress': 3,
                    'round_at': (now + timedelta(minutes=30)).isoformat(),
                    'upload_at': (now + timedelta(minutes=18)).isoformat(),
                    'model_stop_at': (now + timedelta(minutes=17)).isoformat()},
    }
    assert monitor_accounts.recover_retryable_wait(genuine_stall, 'fps', now=now) is True
    assert genuine_stall['session']['no_progress'] == 3
    assert genuine_stall['session']['status'] == 'stalled'

    # Case 3: release cutoff ('settling') is never flipped back to 'improving'
    cutoff_state = {
        'fps_monitor_upload': {'latest': {'version_id': 'v8', 'bundle_sha256': '8' * 64, 'number': 8}},
        'fps_planning': dict(monitor_plan),
        'session': {'id': 's3', 'enabled': True, 'continuous_work': True, 'status': 'waiting_evidence',
                    'no_progress': 1, 'monitor_retry_wait': True,
                    'round_at': (now + timedelta(minutes=12)).isoformat(),
                    'upload_at': (now + timedelta(seconds=30)).isoformat(),
                    'model_stop_at': (now - timedelta(seconds=30)).isoformat()},
    }
    assert monitor_accounts.recover_retryable_wait(cutoff_state, 'fps', now=now) is True
    assert cutoff_state['session']['status'] == 'waiting_evidence'

    # Case 4: recovery reveals a newly activated version (v8) -> transitions cleanly to waiting for its replay
    def get_v8(path, params=None):
        payload = ({'registered': True, 'agent_id': 'agent-1'} if path.endswith('/registration')
                   else {'items': [{'agent_id': 'agent-1', 'game_id': 'fps', 'admission': 'passed',
                                    'number': 8, 'version_id': 'v8', 'bundle_sha256': '8' * 64,
                                    'activation_state': 'active'}]})
        return 200, {}, json.dumps(payload).encode()

    activated_state = {
        'phase': 'play_A',
        'A': {'last': {'match_id': 'm1', 'seat': 0, 'status': 'succeeded',
                       'training': {'game': 'fps', 'status': 'verified', 'match_id': 'm1', 'seat': 0,
                                    'version_id': 'v7', 'source_hash': '7' * 64}}},
        'fps_monitor_upload': {'status': monitor_accounts.RETRYABLE_STATUS, 'retryable': True,
                               'retry_at': (now - timedelta(seconds=1)).isoformat(), 'baseline': None},
        'fps_planning': dict(monitor_plan),
        'research': {'status': 'waiting_evidence', 'monitor_retry_wait': True, 'retry_at': '2026-12-04T14:08:00+00:00'},
        'session': {'id': 's4', 'enabled': True, 'continuous_work': True, 'status': 'waiting_evidence',
                    'no_progress': 0, 'round_at': (now + timedelta(minutes=30)).isoformat(),
                    'upload_at': (now + timedelta(minutes=18)).isoformat(),
                    'model_stop_at': (now + timedelta(minutes=17)).isoformat()},
    }
    monitor_accounts.refresh(activated_state, SimpleNamespace(get=get_v8), 'fps', 'competition', now)
    assert monitor_accounts.recover_retryable_wait(activated_state, 'fps', now=now) is True
    assert activated_state['session']['status'] == 'improving'
    assert 'v8' in monitor_accounts.baseline_issue(activated_state, 'fps')
    _, report, hosted, decision = fps_plan_workflow.propose(SimpleNamespace(omlx_model='m'), activated_state, None, activated_state['A']['last'])
    assert decision == 'need_evidence'
    assert 'v8' in report
    assert hosted.get('monitor_retryable') is None
