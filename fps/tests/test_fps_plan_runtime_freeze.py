"""Tactical publication cannot replace an active manual gameplay build."""

import hashlib
import json
from pathlib import Path
from shutil import copyfile
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from coach import fps_plan, fps_plan_workflow, loop, training
from coach.fps_tactics import base_observation
from coach.omlx import OmlxMalformedJsonError, OmlxOutputExhaustedError


AGENT_ID = '7e814cca-e78e-42ba-9fb3-4c351f591a5c'


@pytest.fixture
def old_plan(tmp_path):
    try:
        reference = fps_plan.plan_reference()
    except FileNotFoundError as exc:
        pytest.skip(f'Local admitted package inputs unavailable: {exc.filename}')
    lever = 'default_site'
    other = 'B' if reference.book[lever] == 'A' else 'A'
    book = fps_plan.apply_proposal(reference.book, {lever: other})
    source = reference.members['agent.py'].decode()
    archive = fps_plan.build(book, source=source)
    identity = fps_plan.verify(archive, book=book)
    file = tmp_path / 'old-plan.zip'
    file.write_bytes(archive)
    draft = {
        'ready': True, 'strategy': book, 'code': source,
        'fps_plan': {**identity, 'lever': lever, 'baseline': {
            'book': reference.book, 'bundle_sha256': reference.identity['bundle_sha256'],
            'plan_sha256': reference.identity['plan_sha256'],
        }},
        'release_files': {'archive': str(file), 'bundle_sha256': identity['bundle_sha256']},
    }
    draft['id'] = loop.draft_id(draft)
    assert fps_plan_workflow.scope(draft) == (archive, identity)
    return draft, archive, identity


def state_for(draft, *, won=False):
    focus = {'match_id': '452e52d1-d7b7-4df5-96c5-59a1b60458ff', 'status': 'succeeded',
             'seat': 1, 'team': 0, 'round_wins': [13, 10] if won else [10, 13],
             'created_at': '2026-11-19T05:00:00+00:00'}
    return {'phase': 'play_A', 'A': {'agent_id': AGENT_ID, 'last': focus},
            'B': {'agent_id': AGENT_ID}, 'draft': draft}, focus


def admitted(digest):
    return 200, {}, json.dumps({'id': 'submission', 'agent_id': AGENT_ID, 'admission': 'passed',
                                'bundle_sha256': digest, 'contract_id': 'rsi-fps-5.5',
                                'version_id': 'next-plan'}).encode()


def resume_for(identity):
    return {'agent_id': AGENT_ID, 'bundle_sha256': identity['bundle_sha256'],
            'idempotency_key': 'upload', 'publish_idempotency_key': 'publish',
            'submission_id': 'submission', 'admission_passed': True}


def test_runtime_lock_accepts_all_exact_protected_members():
    pin = fps_plan.protected_runtime_pin(AGENT_ID)
    protected = pin['protected_sha256']
    assert 'agent.py' in protected
    assert 'strategy.py' not in protected
    archive = Path(fps_plan.ROOT) / pin['qualified_archive']
    if archive.is_file():
        assert hashlib.sha256(archive.read_bytes()).hexdigest() == pin['bundle_sha256']
        with ZipFile(archive) as bundle:
            assert protected == {name: hashlib.sha256(bundle.read(name)).hexdigest()
                                 for name in bundle.namelist() if name != 'strategy.py'}
    fps_plan.require_protected_runtime(AGENT_ID, {'protected_sha256': dict(protected)})
    with pytest.raises(ValueError):
        fps_plan.require_protected_runtime(AGENT_ID, {'protected_sha256': {**protected, 'agent.py': '0' * 64}})
    asset = next(name for name in protected if name != 'agent.py')
    with pytest.raises(ValueError):
        fps_plan.require_protected_runtime(AGENT_ID, {'protected_sha256': {**protected, asset: '0' * 64}})


def test_manual_pin_rejects_mismatched_activation_and_keeps_previous_pin(monkeypatch, tmp_path):
    pin = fps_plan.protected_runtime_pin(AGENT_ID)
    if 'qualification_sha256' not in pin:
        pytest.skip('Active pin uses historical hold review')
    try:
        original = fps_plan.active_reference(AGENT_ID)
    except FileNotFoundError as exc:
        pytest.skip(f'Local approved package unavailable: {exc.filename}')
    trial = tmp_path / 'trial'
    trial.mkdir()
    receipts = (fps_plan.ROOT / pin['qualified_archive']).parent
    (trial / 'candidate.zip').write_bytes(original.bundle)
    (trial / 'qualification.json').write_bytes((receipts / 'qualification.json').read_bytes())
    receipt_path = trial / 'agx-receipt.json'
    receipt = json.loads((receipts / receipt_path.name).read_bytes())
    lock = tmp_path / 'pin.json'
    lock.write_text(json.dumps(pin))
    monkeypatch.setattr(fps_plan, 'ROOT', tmp_path)
    monkeypatch.setattr(fps_plan, '_RUNTIME_LOCK', lock)

    receipt_path.write_text(json.dumps({**receipt, 'activation_response': {**receipt['activation_response'],
                                                                            'version_id': 'different'}}))
    with pytest.raises(ValueError, match='confirmed AGX activation'):
        fps_plan.pin_manual_release(trial)
    assert json.loads(lock.read_bytes()) == pin

    receipt_path.write_text(json.dumps(receipt))
    if pin['bundle_sha256'] == fps_plan.CT_RAMP_REJOIN_SHA256:
        report = json.loads((receipts / 'qualification.json').read_bytes())
        for name in report['evidence_sha256']:
            destination = trial / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            copyfile(receipts / name, destination)
    verified = fps_plan.pin_manual_release(trial)
    assert verified['bundle_sha256'] == pin['bundle_sha256']
    assert verified['protected_sha256'] == pin['protected_sha256']
    assert fps_plan.active_reference(AGENT_ID).bundle == original.bundle


def test_proposal_holds_old_reference_before_requesting_a_model(old_plan, monkeypatch):
    state, focus = state_for(old_plan[0])
    client, model = Mock(), Mock()
    monkeypatch.setattr(loop, 'chat_json', model)
    monkeypatch.setattr(fps_plan, 'active_reference', lambda _: fps_plan.plan_reference())
    proposal, report, hosted, decision = fps_plan_workflow.propose(SimpleNamespace(), state, client, focus)
    assert proposal is None
    assert decision == 'no_change'
    assert hosted['status'] == 'held_for_manual_runtime'
    assert report
    model.assert_not_called()
    assert client.mock_calls == []


def record_played_loss(focus, reference, tmp_path, monkeypatch):
    monkeypatch.setattr(training, 'STORE', tmp_path)
    path, _ = training.paths('fps', focus['match_id'], focus['seat'])
    path.parent.mkdir()
    provenance = reference.identity['reference']
    metadata = {'type': 'metadata', 'job_id': focus['match_id'], 'game_id': 'fps',
                'rules_version': provenance['agx_contract_id'], 'participants': [
                    {'seat': focus['seat'], 'version_id': provenance['agx_version_id'],
                     'source_hash': provenance['bundle_sha256']}]}
    # The last two recorded rounds each add one to the other team's score.
    decisions = []
    for index, loss_score in ((21, 11), (22, 12)):
        obs = base_observation('defend')
        obs.update(seat=focus['seat'], map_id='borgo-r3-v54', round_index=index, phase='live',
                   match_tick=360 + index * 3000, round_wins=[10, loss_score])
        obs['me']['alive'] = True
        decisions.append({'seat': focus['seat'], 'observation': obs, 'action': {'move_forward': .75}})
        hurt = {**obs, 'match_tick': obs['match_tick'] + 3, 'me': {**obs['me'], 'hp': 70}}
        decisions.append({'seat': focus['seat'], 'observation': hurt, 'action': {'yaw_rate': .2}})
    payload = ''.join(json.dumps(row) + '\n' for row in decisions).encode()
    end = {'type': 'outcome', 'round_wins': focus['round_wins']}
    complete = {'type': 'export_complete', 'complete': True, 'raw_bytes': len(payload),
                'rows': len(decisions), 'seat_calls': {str(focus['seat']): len(decisions)},
                'sha256': hashlib.sha256(payload).hexdigest()}
    path.write_bytes((json.dumps(metadata) + '\n').encode() + payload +
                     (json.dumps(end) + '\n' + json.dumps(complete) + '\n').encode())
    summary = training.summarize(path, 'fps', focus['match_id'], focus['seat'])
    stat = path.stat()
    focus['training'] = {**summary, 'file_size': stat.st_size, 'file_mtime_ns': stat.st_mtime_ns}


def test_stale_draft_yields_to_the_approved_map_baseline(old_plan, monkeypatch, tmp_path):
    state, focus = state_for(old_plan[0])
    reference = fps_plan.active_reference(AGENT_ID)
    assert reference.identity['schema'] == fps_plan.MAP_SCHEMA
    record_played_loss(focus, reference, tmp_path, monkeypatch)
    map_id = 'borgo-r3-v54'
    good = {'map_id': map_id, 'expect_site': 'A', 'evidence_rounds': [22, 23],
            'name': 'Borgo A opening', 'thesis': 'Compare settling at A against the B opening in rounds 22 and 23.',
            'observed_weakness': 'Took damage after movement and before fire in both rounds.',
            'expected_improvement': 'Reach a settled position sooner.',
            'falsifier': 'Matched routes arrive later or lose objective access.'}
    model = Mock(side_effect=[{**good, 'map_id': 'dust2-cs2-v54'}, good, good])
    monkeypatch.setattr(loop, 'chat_json', model)

    def assess(snapshot, _focus, *, archive):
        _, identity = fps_plan_workflow.scope(snapshot, archive)
        assert identity['protected_sha256'] == reference.identity['protected_sha256']
        assert snapshot['fps_plan']['baseline']['bundle_sha256'] == reference.identity['bundle_sha256']
        return True, 'PASS paired fixture', {}

    from coach import release
    monkeypatch.setattr(fps_plan_workflow, 'assess', assess)
    monkeypatch.setattr(release, 'prepare', Mock(return_value={'reviewed': True}))
    cfg = SimpleNamespace(omlx_url='local', omlx_model='test', omlx_key='')
    candidate, _, _, decision = fps_plan_workflow.propose(cfg, state, None, focus)
    assert decision == 'implemented'
    assert candidate['fps_plan']['map_id'] == map_id
    expected = reference.book['map_profiles']
    assert candidate['strategy']['map_profiles'] == {**expected, map_id: {**expected[map_id], 'expect_site': 'A'}}
    packet = json.loads(model.call_args.args[2][1]['content'])
    assert packet['current_plan']['map_profiles'][map_id]['expect_site'] == 'B'
    assert set(packet['allowed_choices']) == {'expect_site'}
    assert packet['hosted_context']['match_review']['map_id'] == map_id
    from coach import fps_peek_preaim_baseline
    historical = fps_peek_preaim_baseline.planning_evidence(reference.identity, map_id)
    assert packet['hosted_context'].get('peek_preaim_plan') == json.loads(json.dumps(historical))
    assert 'recorded opening exposure' in model.call_args.args[2][0]['content']
    assert [row['round'] for row in packet['hosted_context']['match_review']['own_live_rounds']] == [22, 23]
    assert 'verified map_id' in packet['validation_feedback']
    with pytest.raises(ValueError, match='ct_rotate_support_seconds'):
        fps_plan_workflow._guided_target({**good, 'ct_rotate_support_seconds': 6},
                                         packet['hosted_context']['match_review'])
    assert candidate['experiment']['evidence_rounds'] == [22, 23]
    assert candidate['experiment']['played_evidence']['sha256'] == focus['training']['sha256']
    assert state['draft'] == old_plan[0]
    result, _, hosted, decision = fps_plan_workflow.propose(cfg, state, None, focus)
    assert result is None and decision == 'duplicate'
    assert hosted['research_status']['state'] == 'duplicate_hypothesis'

    state.pop('fps_plan_attempts')
    model.side_effect = None
    model.return_value = good
    monkeypatch.setattr(fps_plan_workflow, 'assess', Mock(return_value=(
        False, 'FAIL fps_mirage_seat2_obstruction: A not reached', {})))
    candidate, _, hosted, decision = fps_plan_workflow.propose(cfg, state, None, focus)
    assert candidate is None and decision == 'manual_review'
    assert hosted['protected_runtime_blockers'] == ['fps_mirage_seat2_obstruction']
    assert release.prepare.call_count == 1


def test_output_budget_falls_back_to_a_qualified_deterministic_candidate(old_plan, monkeypatch, tmp_path):
    state, focus = state_for(old_plan[0])
    reference = fps_plan.active_reference(AGENT_ID)
    record_played_loss(focus, reference, tmp_path, monkeypatch)
    exhausted = OmlxOutputExhaustedError(finish_reason='length', usage={'completion_tokens': 1000})
    model = Mock(side_effect=exhausted)
    monkeypatch.setattr(loop, 'chat_json', model)

    assess = Mock(side_effect=lambda snapshot, _focus, *, archive: (
        True, 'PASS paired fixture', {'selection': snapshot['experiment'].get('selection_source')}))
    monkeypatch.setattr(fps_plan_workflow, 'assess', assess)
    from coach import release
    monkeypatch.setattr(release, 'prepare', Mock(return_value={'reviewed': True}))
    cfg = SimpleNamespace(omlx_url='local', omlx_model='test', omlx_key='')

    candidate, _, hosted, decision = fps_plan_workflow.propose(cfg, state, None, focus)

    assert decision == 'implemented' and candidate is not None
    assert model.call_count == 2
    assert hosted['inference']['calls'] == 2
    assert hosted['inference']['fallback']['lever'] == 'expect_site'
    assert candidate['experiment']['selection_source'] == 'deterministic_fallback'
    assert candidate['ready'] is True
    assess.assert_called_once()
    assert state['fps_plan_attempts'][-1]['inference']['fallback']['lever'] == 'expect_site'
    assert candidate['upload_requested'] is False


def test_persistent_output_exhaustion_returns_a_truthful_blocked_status(old_plan, monkeypatch, tmp_path):
    state, focus = state_for(old_plan[0])
    reference = fps_plan.active_reference(AGENT_ID)
    record_played_loss(focus, reference, tmp_path, monkeypatch)
    model = Mock(side_effect=OmlxOutputExhaustedError(finish_reason='length'))
    monkeypatch.setattr(loop, 'chat_json', model)
    monkeypatch.setattr(fps_plan_workflow, '_fallback_target', Mock(return_value=None))
    from coach import release
    prepare = Mock()
    monkeypatch.setattr(release, 'prepare', prepare)
    cfg = SimpleNamespace(omlx_url='local', omlx_model='test', omlx_key='')

    candidate, report, hosted, decision = fps_plan_workflow.propose(cfg, state, None, focus)

    assert candidate is None and decision == 'inference_blocked'
    assert hosted['research_status']['state'] == 'inference_blocked'
    assert hosted['research_status']['operator_required'] is True
    assert hosted['inference']['blocked']['kinds'] == ['output_budget', 'output_budget']
    assert 'blocked' in report.lower()
    assert state['draft'] == old_plan[0]
    assert 'fps_plan_attempts' not in state
    prepare.assert_not_called()


def test_malformed_json_is_retried_once_with_feedback_on_the_normal_path(old_plan, monkeypatch, tmp_path):
    state, focus = state_for(old_plan[0])
    reference = fps_plan.active_reference(AGENT_ID)
    record_played_loss(focus, reference, tmp_path, monkeypatch)
    map_id = 'borgo-r3-v54'
    good = {'map_id': map_id, 'expect_site': 'A', 'evidence_rounds': [22, 23],
            'name': 'Borgo A opening',
            'thesis': 'Compare settling at A against the B opening in rounds 22 and 23.',
            'observed_weakness': 'Took damage after movement and before fire in both rounds.',
            'expected_improvement': 'Reach a settled position sooner.',
            'falsifier': 'Matched routes arrive later or lose objective access.'}
    model = Mock(side_effect=[OmlxMalformedJsonError('oMLX JSON failed: truncated object'),
                              good])
    monkeypatch.setattr(loop, 'chat_json', model)
    monkeypatch.setattr(fps_plan_workflow, 'assess', Mock(return_value=(True, 'PASS paired fixture', {})))
    from coach import release
    monkeypatch.setattr(release, 'prepare', Mock(return_value={'reviewed': True}))
    cfg = SimpleNamespace(omlx_url='local', omlx_model='test', omlx_key='')

    candidate, _, hosted, decision = fps_plan_workflow.propose(cfg, state, None, focus)

    assert decision == 'implemented' and candidate is not None
    assert model.call_count == 2
    retry_packet = json.loads(model.call_args_list[1].args[2][1]['content'])
    assert 'valid JSON object' in retry_packet['validation_feedback']
    assert hosted['inference']['calls'] == 2
    assert [row['stage'] for row in hosted['inference']['attempts']] == ['normal', 'normal']


@pytest.mark.parametrize('before_activation', [False, True])
def test_stale_played_version_cannot_request_a_map_draft(old_plan, monkeypatch, tmp_path, before_activation):
    state, focus = state_for(old_plan[0])
    current = fps_plan.active_reference(AGENT_ID)
    current.identity['reference']['target_round_at'] = (
        '2026-11-20T05:00:00+00:00' if before_activation else '2026-11-18T05:00:00+00:00')
    monkeypatch.setattr(fps_plan, 'active_reference', lambda _: current)
    old = fps_plan.plan_reference()
    record_played_loss(focus, old, tmp_path, monkeypatch)
    model = Mock()
    monkeypatch.setattr(loop, 'chat_json', model)

    result, report, hosted, decision = fps_plan_workflow.propose(SimpleNamespace(), state, None, focus)

    assert result is None
    if before_activation:
        assert decision == 'need_evidence'
        assert hosted['status'] == fps_plan_workflow.EVIDENCE_HOLD
        assert hosted['trace_status'] == 'previous_runtime_export'
        assert 'first verified match on pinned FPS version' in report
    else:
        assert decision == 'manual_review'
        assert hosted['status'] == fps_plan_workflow.RUNTIME_HOLD
        assert 'verified match played FPS version' in report
        assert 'local tactical runtime is pinned' in report
    model.assert_not_called()


def test_map_plan_accepts_only_one_consumed_setting_and_freezes_package_members():
    try:
        reference = fps_plan.active_reference(AGENT_ID)
    except FileNotFoundError as exc:
        pytest.skip(f'Local approved package unavailable: {exc.filename}')
    map_id = 'mirage-cs2-v54'
    for proposal in (
        {'map_id': 'unknown', 'expect_site': 'B'},
        {'map_id': map_id, 'expect_site': 'B', 'default_site': 'A'},
        {'map_id': map_id, 'hold': [0, 0, 0]},
        {'map_id': map_id, 'ct_primary': 'mp9'},
        {'map_id': map_id, 'ct_rotate_quiet_seconds': 18},
    ):
        with pytest.raises(ValueError):
            fps_plan.apply_proposal(reference.book, proposal)
    plan = fps_plan.apply_proposal(reference.book, {'map_id': map_id, 'ct_rotate_quiet_seconds': 14})
    assert fps_plan.changed_map_field(reference.book, plan) == (map_id, 'ct_rotate_quiet_seconds')
    archive = fps_plan.build(plan)
    fps_plan.require_protected_runtime(AGENT_ID, fps_plan.verify(archive, book=plan))
    with pytest.raises(ValueError, match='protected ZIP member'):
        fps_plan.build(plan, source=reference.members['agent.py'] + b'\n')


def test_win_still_requires_the_protected_runtime(old_plan, monkeypatch):
    state, focus = state_for(old_plan[0], won=True)
    lock = Mock(side_effect=ValueError('The current protected runtime needs review'))
    monkeypatch.setattr(fps_plan, 'protected_runtime_pin', lock)
    client, model = Mock(), Mock()
    monkeypatch.setattr(loop, 'chat_json', model)
    proposal, _, hosted, decision = fps_plan_workflow.propose(SimpleNamespace(), state, client, focus)
    assert proposal is None
    assert decision == 'no_change'
    assert hosted['status'] == fps_plan_workflow.RUNTIME_HOLD
    assert hosted['match_id'] == focus['match_id']
    lock.assert_called_once()
    model.assert_not_called()
    assert client.mock_calls == []


def test_old_ready_plan_is_rejected_before_cached_preflight(old_plan, monkeypatch):
    draft, _, identity = old_plan
    state, _ = state_for(draft)
    state['release_preflight'] = {'passed': True, 'key': 'before-manual-release',
                                  'runtime_bundle_sha256': identity['bundle_sha256'], 'report': 'PASS cached'}
    key = Mock(return_value='before-manual-release')
    assess = Mock(side_effect=AssertionError('Runtime qualification must not run for a stale plan'))
    monkeypatch.setattr(fps_plan_workflow, 'release_key', key)
    monkeypatch.setattr(fps_plan_workflow, 'assess', assess)
    blocked, report = loop.validate_release('fps', state, draft['id'])
    assert blocked
    assert 'FAIL fps_plan_runtime_freeze:' in report
    key.assert_not_called()
    assess.assert_not_called()


def test_old_local_live_hash_does_not_confirm_activation(old_plan, monkeypatch):
    draft, _, _ = old_plan
    state, _ = state_for(draft)
    state['A'].update(draft, live_hash=loop.digest(draft['strategy'], draft['code']))
    client = Mock()
    monkeypatch.setattr(loop, 'log', Mock())
    assert loop.ensure_live(None, 'fps', state, client, 'A', True) is False
    assert client.mock_calls == []


@pytest.mark.parametrize('resuming', [False, True])
def test_old_fps_archive_never_opens_agx_transport(old_plan, resuming, monkeypatch):
    draft, archive, identity = old_plan
    client = Mock()
    quota = Mock()
    monkeypatch.setattr(loop, 'note_upload', quota)
    with pytest.raises(ValueError):
        loop.upload(client, 'fps', AGENT_ID, draft['strategy'], draft['code'], archive=archive,
                    expected_sha=identity['bundle_sha256'], resume=resume_for(identity) if resuming else None)
    assert client.mock_calls == []
    quota.assert_not_called()


def test_runtime_lock_is_rechecked_after_admission_and_before_activation(old_plan, monkeypatch):
    draft, archive, identity = old_plan
    real_pin = fps_plan.protected_runtime_pin(AGENT_ID)
    matching_pin = {**real_pin, 'protected_sha256': identity['protected_sha256']}
    current_pin = Mock(return_value=matching_pin)
    monkeypatch.setattr(fps_plan, 'protected_runtime_pin', current_pin)

    def lookup(*_):
        current_pin.return_value = real_pin
        return admitted(identity['bundle_sha256'])

    client = Mock()
    client.get.side_effect = lookup
    with pytest.raises(ValueError):
        loop.upload(client, 'fps', AGENT_ID, draft['strategy'], draft['code'], archive=archive,
                    expected_sha=identity['bundle_sha256'], resume=resume_for(identity))
    client.post_zip.assert_not_called()
    client.get.assert_called_once()
    client.post_json.assert_not_called()


def test_fps_strategy_only_archive_activates_when_runtime_matches_pin(old_plan, monkeypatch):
    draft, archive, identity = old_plan
    real_pin = fps_plan.protected_runtime_pin(AGENT_ID)
    matching_pin = {**real_pin, 'protected_sha256': identity['protected_sha256']}
    monkeypatch.setattr(fps_plan, 'protected_runtime_pin', Mock(return_value=matching_pin))
    monkeypatch.setattr(loop, 'note_upload', Mock())
    client = Mock()
    client.post_zip.return_value = 201, {}, b'{"submission_id":"submission","admission":"passed"}'
    client.get.return_value = admitted(identity['bundle_sha256'])
    client.post_json.return_value = 201, {}, json.dumps({
        'agent_id': AGENT_ID, 'submission_id': 'submission', 'version_id': 'next-plan',
    }).encode()
    assert loop.upload(client, 'fps', AGENT_ID, draft['strategy'], draft['code'], archive=archive,
                       expected_sha=identity['bundle_sha256']) == ('submission', '')
    assert client.post_zip.call_args.args[1] == archive
    client.post_json.assert_called_once()
