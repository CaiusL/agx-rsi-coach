import json
from datetime import datetime, timedelta, timezone
from io import BytesIO
from types import SimpleNamespace

import pytest

from coach import continuous, monitor_accounts, loop, manual_jobs, racing_experiment, ui, upload_control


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
                   else {'items': [version(7), version(9, admission='failed'), version(8)]})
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
