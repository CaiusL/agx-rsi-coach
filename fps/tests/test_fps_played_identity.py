"""Played attribution and monitored runtime adoption without model gameplay edits."""

import argparse
import copy
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from coach import (config, fps_ct_hold_baseline, fps_live_budget, fps_match_situation,
                   fps_navigation_assets, fps_obstruction_trial, fps_peek_preaim_baseline, fps_plan,
                   fps_plan_workflow, fps_runtime_identity, fps_top_frag, gate_fps, series, training)
from coach.strategies import render


@pytest.fixture
def played_release(tmp_path, monkeypatch):
    book = fps_plan.migrate_map_book({'name': 'Pinned', 'thesis': 'Fixture', 'map_profiles': {
        'borgo-r3-v54': {'default_site': 'A', 'expect_site': 'B'},
    }})
    members = {'agent.py': b'def init(context): pass\ndef act(observation): return {}\n',
               'strategy.py': render(book).encode(), 'nav_budget.py': b'# protected fixture\n'}
    archive = fps_plan._archive(members)
    provenance = {'agx_version_id': 'pinned-version', 'bundle_sha256': fps_plan._sha(archive)}
    reference = fps_plan.Reference(archive, members, book,
        fps_plan._identity(archive, members, book, provenance, fps_plan.TACTICAL_SCHEMA))
    monkeypatch.setattr(fps_plan, 'plan_reference', lambda schema, *, study=None: study or fps_plan._STUDY_REFERENCE or reference)
    candidate = fps_plan.apply_proposal(book, {'map_id': 'borgo-r3-v54', 'default_site': 'B'})
    candidate_zip = fps_plan.build(candidate)
    digest = fps_plan._sha(candidate_zip)
    release = {'version_id': 'played-version', 'bundle_sha256': digest,
               'draft_id': 'played-draft', 'name': 'Played'}
    focus = {'match_id': 'match', 'seat': 0, 'status': 'succeeded', 'round_wins': [13, 7],
             'training': {'status': 'verified', 'game': 'fps', 'match_id': 'match', 'seat': 0,
                          'version_id': release['version_id'], 'source_hash': digest, 'sha256': 'export'}}
    summary = {**focus['training'], 'rules_version': 'rsi-fps-5.5', 'counts': {},
               'examples': {}, 'calls': 2, 'behavior': {}, 'outcome': {'round_wins': [13, 7]}}
    state = {'phase': 'play_A', 'A': {'last': focus}, 'B': {},
             'counted_series': {'releases': [release]}}
    directory = tmp_path / 'state/releases/played'
    directory.mkdir(parents=True)
    path = directory / 'fps-v1.zip'
    path.write_bytes(candidate_zip)
    manifest = {'game': 'fps', 'bundle_sha256': digest, 'draft_id': release['draft_id'], 'local_version': 1}
    (directory / 'manifest.json').write_text(json.dumps(manifest))
    monkeypatch.setattr(config, 'ROOT', tmp_path)
    monkeypatch.setattr(fps_live_budget, '_verified_release_trace', lambda _: Path('verified.jsonl'))
    monkeypatch.setattr(training, 'summarize', lambda *_: summary)
    return SimpleNamespace(reference=reference, book=candidate, archive=candidate_zip, state=state,
                           focus=focus, summary=summary, release=release, path=path, manifest=manifest)


def test_counted_release_can_attribute_the_exact_same_foundation_archive(played_release):
    case = played_release
    before = copy.deepcopy(case.state)
    protected = copy.deepcopy(case.reference.identity)
    assert fps_plan_workflow.archive_dependency(case.state, case.focus)
    hosted = fps_plan_workflow.hosted_context(case.state, case.focus, case.reference)
    assert hosted['status'] == 'verified_runtime_observation'
    assert hosted['played_draft_id'] == 'played-draft'
    assert fps_plan_workflow.runtime_mismatch_reason(hosted, case.reference.identity['reference']) is None
    assert fps_plan_workflow._played_plan(case.state, case.focus, case.reference, hosted) == (
        case.book, case.archive)
    assert case.state == before
    assert case.reference.identity == protected


@pytest.mark.parametrize('change', ['missing', 'wrong_version', 'wrong_hash', 'fault', 'export_hash'])
def test_counted_identity_does_not_accept_unproven_or_unhealthy_exports(played_release, change):
    case = played_release
    if change == 'missing':
        case.state['counted_series']['releases'] = []
    elif change == 'wrong_version':
        case.release['version_id'] = 'different-version'
    elif change == 'wrong_hash':
        case.release['bundle_sha256'] = '0' * 64
    elif change == 'fault':
        case.summary['counts']['fault_calls'] = 1
    else:
        case.summary['sha256'] = 'different-export'
    hosted = fps_plan_workflow.hosted_context(case.state, case.focus, case.reference)
    expected = {'fault': 'faulted_export', 'export_hash': 'invalid_export'}.get(change, 'unattributed_export')
    assert hosted['status'] == expected
    assert fps_plan_workflow._played_plan(case.state, case.focus, case.reference, hosted) is None
    if expected == 'unattributed_export':
        assert fps_plan_workflow.runtime_mismatch_reason(hosted, case.reference.identity['reference'])


@pytest.mark.parametrize('changed_foundation', [False, True])
def test_attribution_does_not_replace_archive_or_protected_member_verification(played_release, changed_foundation):
    case = played_release
    if changed_foundation:
        members = fps_plan._members(case.archive, None)
        members['nav_budget.py'] = b'# different runtime\n'
        wrong_zip = fps_plan._archive(members)
        digest = fps_plan._sha(wrong_zip)
        case.release['bundle_sha256'] = digest
        case.focus['training']['source_hash'] = digest
        case.summary['source_hash'] = digest
        case.manifest['bundle_sha256'] = digest
        case.path.write_bytes(wrong_zip)
        case.path.with_name('manifest.json').write_text(json.dumps(case.manifest))
    else:
        case.path.write_bytes(b'corrupt archive')
    hosted = fps_plan_workflow.hosted_context(case.state, case.focus, case.reference)
    assert hosted['status'] == 'verified_runtime_observation'
    assert fps_plan_workflow._played_plan(case.state, case.focus, case.reference, hosted) is None


def test_counted_ledger_restoration_invalidates_the_planning_cache(played_release, monkeypatch):
    case = played_release
    monkeypatch.setattr(fps_plan_workflow, '_evaluator_key', lambda: 'evaluator')
    monkeypatch.setattr(fps_plan_workflow, '_fixture_key', lambda: 'fixture')
    monkeypatch.setattr(fps_plan_workflow, 'archive_dependency', lambda *_: [])
    monkeypatch.setattr(fps_plan, 'protected_runtime_pin', lambda _: case.reference.identity['reference'])
    monkeypatch.setattr(fps_top_frag, 'planning_evidence', lambda _: None)
    monkeypatch.setattr(fps_match_situation, 'evidence', lambda _: {'status': 'idle'})
    monkeypatch.setattr(fps_peek_preaim_baseline, 'identity', lambda: 'peek')
    monkeypatch.setattr(fps_ct_hold_baseline, 'identity', lambda _: 'ct')
    cfg = SimpleNamespace(llm_provider='omlx', omlx_model='test')
    case.state['counted_series']['releases'] = []
    before = fps_plan_workflow.planning_context(cfg, case.state)
    case.state['counted_series']['releases'] = [case.release]
    after = fps_plan_workflow.planning_context(cfg, case.state)
    assert before != after
    assert [index for index, pair in enumerate(zip(before, after)) if pair[0] != pair[1]] == [17]
    assert after == fps_plan_workflow.planning_context(cfg, json.loads(json.dumps(case.state)))


def test_monitored_manual_upload_requires_matching_local_archive(played_release, tmp_path, monkeypatch):
    from coach import release

    case = played_release
    case.state['counted_series']['releases'] = []
    case.state['fps_monitor_upload'] = {'latest': case.release}
    store = tmp_path / 'manual-releases'
    monkeypatch.setattr(release, 'STORE', store)
    path = store / 'by-sha256' / (case.release['bundle_sha256'] + '.zip')
    path.parent.mkdir(parents=True)
    hosted = fps_plan_workflow.hosted_context(case.state, case.focus, case.reference)
    assert hosted['status'] == 'verified_runtime_observation'
    assert fps_plan_workflow._played_plan(case.state, case.focus, case.reference, hosted) is None
    before = fps_plan_workflow.archive_dependency(case.state, case.focus)
    path.write_bytes(b'wrong ZIP')
    assert fps_plan_workflow._played_plan(case.state, case.focus, case.reference, hosted) is None
    path.write_bytes(case.archive)
    assert before != fps_plan_workflow.archive_dependency(case.state, case.focus)
    assert fps_plan_workflow._played_plan(case.state, case.focus, case.reference, hosted) == (case.book, case.archive)


@pytest.fixture
def monitored_runtime(played_release, tmp_path, monkeypatch):
    from coach import loop, release, upload_control

    case = played_release
    members = fps_plan._members(case.archive, None)
    members['agent.py'] += b'# monitored runtime\n'
    archive = fps_plan._archive(members)
    digest = fps_plan._sha(archive)
    protected = {name: fps_plan._sha(data) for name, data in members.items() if name != 'strategy.py'}
    account = 'a' * 64
    agent = 'agent-monitored'
    case.state['A']['agent_id'] = agent
    case.state['counted_series'] = {'id': 'monitored-series', 'releases': []}
    case.state['fps_monitor_upload'] = {'latest': {
        **case.release, 'number': 93, 'bundle_sha256': digest, 'contract_id': 'rsi-fps-5.5',
        'account_id': account, 'agent_id': agent, 'protected_sha256': protected,
    }}
    case.focus.update(team=1, account_id=account, agent_id=agent)
    case.focus['training']['source_hash'] = case.summary['source_hash'] = digest
    root = tmp_path / 'local'
    monkeypatch.setattr(loop, 'STATE', root)
    monkeypatch.setattr(release, 'STORE', root / 'releases')
    monkeypatch.setattr(upload_control, 'monitoring_only', lambda: False)
    monkeypatch.setattr(upload_control, 'local_rsi_enabled', lambda _: True)
    case.original = release.STORE / 'by-sha256' / (digest + '.zip')
    case.original.parent.mkdir(parents=True)
    case.original.write_bytes(archive)
    case.protected = protected
    case.monitored_archive = archive
    return case


def _stub_monitored_eval(case, monkeypatch, *, plan_calls=None, gate_calls=None):
    from coach import fps_engine_maps, fps_plan_evidence, fps_plan_guidance, loop

    map_id = 'borgo-r3-v54'
    monkeypatch.setattr(fps_plan_guidance, 'match_review', lambda *args: {
        'map_id': map_id, 'own_live_rounds': [
            {'round': 1, 'side': 'T', 'exposed_opening': True},
            {'round': 3, 'side': 'T', 'exposed_opening': True},
        ]})
    monkeypatch.setattr(fps_top_frag, 'planning_evidence', lambda _: None)
    monkeypatch.setattr(fps_match_situation, 'evidence', lambda _: {'status': 'idle'})
    monkeypatch.setattr(fps_peek_preaim_baseline, 'planning_evidence', lambda *args: None)
    monkeypatch.setattr(fps_engine_maps, 'maps', lambda: [])
    monkeypatch.setattr(fps_live_budget, 'release_check', lambda *args: (True, 'PASS runtime_callbacks'))
    monkeypatch.setattr(fps_obstruction_trial, 'plan_preservation_identity', lambda archive, *, study=None: {
        'bundle_sha256': fps_plan._sha(archive),
        'reference': study.identity['bundle_sha256'] if study else None,
    })

    def fake_gate(game, code, book, **kwargs):
        if gate_calls is not None:
            gate_calls.append(kwargs)
        assert kwargs.get('plan_only') is True
        study = kwargs.get('study')
        assert study is not None and study.identity['bundle_sha256'] == case.original_sha
        return True, 'PASS gate_fps'

    def fake_preservation(archive, output, *, study=None):
        if plan_calls is not None:
            plan_calls.append(study)
        assert study is not None and study.identity['bundle_sha256'] == case.original_sha
        return {
            'ok': True,
            'identity': {'bundle_sha256': fps_plan._sha(archive)},
            'routes': {
                'standard': {'cases': [1], 'baseline': {'arrivals': 1}, 'candidate': {'arrivals': 1}, 'ok': True},
                'held_out': {'cases': [1], 'baseline': {'arrivals': 1}, 'candidate': {'arrivals': 1}, 'ok': True},
            },
            'obstruction_challenges': {'ok': True, 'scenarios': []},
        }

    def compare(baseline, candidate, *, study, **kwargs):
        assert baseline == case.original.read_bytes()
        assert study.members['agent.py'] == fps_plan._members(candidate, None)['agent.py']
        return {'ok': True, 'admissible': True, 'gain': True}

    case.original_sha = case.state['fps_monitor_upload']['latest']['bundle_sha256']
    monkeypatch.setattr(loop, 'validate_candidate', fake_gate)
    monkeypatch.setattr(fps_obstruction_trial, 'plan_preservation', fake_preservation)
    monkeypatch.setattr(fps_plan_evidence, 'evaluate', compare)
    monkeypatch.setattr(fps_plan_workflow, '_bounded_raw', lambda *args: {
        'map_id': map_id, 'default_site': 'A', 'evidence_rounds': [1, 3],
        'name': 'Cover first', 'thesis': 'Try the covered opening.',
        'observed_weakness': 'Exposed opening', 'expected_improvement': 'Reach cover',
        'falsifier': 'Same first contact',
    })


@pytest.mark.parametrize('have_pin', [True, False])
def test_monitored_played_runtime_adopts_publishable_candidate_without_manual_pin(monitored_runtime, monkeypatch, have_pin):
    from coach import loop, release, ui

    case = monitored_runtime
    if have_pin:
        monkeypatch.setattr(fps_plan, 'research_reference', lambda *args, **kwargs: case.reference)
    else:
        def missing(*args, **kwargs):
            raise FileNotFoundError('approved runtime unavailable')
        monkeypatch.setattr(fps_plan, 'research_reference', missing)
    monkeypatch.setattr(fps_plan, 'protected_runtime_pin', lambda *_: (
        {**case.reference.identity['reference'], 'protected_sha256': case.reference.identity['protected_sha256']}
        if have_pin else None))

    gate_calls, plan_calls = [], []
    _stub_monitored_eval(case, monkeypatch, plan_calls=plan_calls, gate_calls=gate_calls)
    monkeypatch.setattr(fps_ct_hold_baseline, 'identity', lambda *_args: 'ct')
    monkeypatch.setattr(fps_peek_preaim_baseline, 'identity', lambda: 'peek')
    monkeypatch.setattr(loop, 'note_upload', Mock())

    old_draft = {
        'id': 'old-pin-draft', 'ready': True, 'strategy': case.book, 'code': case.reference.members['agent.py'].decode(),
        'fps_plan': {**fps_plan.verify(case.archive, book=case.book), 'lever': 'default_site'},
    }
    assert 'differs from active AGX version' in ui.fps_draft_release_blocker(case.state, old_draft)

    candidate, _, hosted, decision = fps_plan_workflow.propose(SimpleNamespace(), case.state, None, case.focus)
    assert decision == 'implemented' and candidate is not None
    assert len(gate_calls) == 1 and len(plan_calls) == 1
    assert hosted['monitored_played'] is True and 'research_only' not in hosted
    assert candidate['publication']['eligible'] is True
    assert candidate['fps_plan']['reference']['monitored_played'] is True
    assert 'research_only' not in candidate['fps_plan']['reference']
    assert candidate['fps_plan']['protected_sha256'] == case.protected
    assert candidate['release_files']['bundle_sha256'] == candidate['fps_plan']['bundle_sha256']

    assert ui.fps_draft_release_blocker(case.state, candidate) is None
    blocked, _ = loop.validate_fps_plan_release(case.state, candidate)
    assert blocked is None
    identities = fps_runtime_identity.view(case.state, case.focus, release.STORE.parent)
    assert identities['protected_runtime']['version_id'] == case.release['version_id']
    assert identities['protected_runtime']['source'] == 'monitored_played'

    built_archive, built_identity = fps_plan_workflow.scope(candidate)
    study = fps_plan_workflow.draft_study(case.state, candidate)
    client = Mock()
    client.post_zip.return_value = (201, {}, b'{"submission_id":"submission","admission":"passed"}')
    client.get.return_value = (200, {}, json.dumps({
        'id': 'submission', 'agent_id': case.state['A']['agent_id'], 'admission': 'passed',
        'bundle_sha256': built_identity['bundle_sha256'], 'contract_id': 'rsi-fps-5.5', 'version_id': 'v94',
    }).encode())
    client.post_json.return_value = (201, {}, json.dumps({
        'agent_id': case.state['A']['agent_id'], 'submission_id': 'submission', 'version_id': 'v94',
    }).encode())
    assert loop.upload(
        client, 'fps', case.state['A']['agent_id'], candidate['strategy'], candidate['code'],
        archive=built_archive, expected_sha=built_identity['bundle_sha256'], study=study,
    ) == ('submission', '')
    assert client.post_zip.call_args.args[1] == built_archive

    tampered = {**candidate, 'code': candidate['code'] + '# edited agent\n'}
    tampered_meta = {**candidate, 'fps_plan': {**candidate['fps_plan'], 'protected_sha256': {**case.protected, 'agent.py': '0' * 64}}}
    assert 'differs from active AGX version' in ui.fps_draft_release_blocker(case.state, tampered_meta)
    tampered_identity = {**built_identity, 'protected_sha256': {**case.protected, 'agent.py': '0' * 64}}
    with pytest.raises(ValueError, match='differs from active AGX version'):
        fps_plan.require_protected_runtime(
            case.state['A']['agent_id'], tampered_identity, expected=study.identity['protected_sha256'])
    assert 'changed' in loop.validate_fps_plan_release(case.state, tampered)[1].lower()

    case.state['fps_monitor_upload']['latest']['version_id'] = 'newer-manual-version'
    assert 'differs from monitored active' in ui.fps_draft_release_blocker(case.state, candidate)
    assert loop.validate_fps_plan_release(case.state, candidate)[0] == 'FPS plan package failed preflight.'


@pytest.mark.parametrize('fault', ['missing_zip', 'wrong_zip', 'faulted_replay'])
def test_dashboard_requires_exact_healthy_monitored_runtime(monitored_runtime, monkeypatch, fault):
    from coach import release

    case = monitored_runtime
    monkeypatch.setattr(fps_plan, 'protected_runtime_pin', lambda _: None)
    assert fps_runtime_identity.view(case.state, case.focus, release.STORE.parent)['protected_runtime']
    if fault == 'missing_zip':
        case.original.unlink()
    elif fault == 'wrong_zip':
        case.original.write_bytes(case.archive)
    else:
        case.focus['training']['counts'] = {'fault_calls': 1}
    report = fps_runtime_identity.view(case.state, case.focus, release.STORE.parent)
    assert report['latest_played']['version_id'] == case.release['version_id']
    assert report['protected_runtime'] is None


def test_monitored_played_runtime_keeps_local_review_and_uncorroborated_win_non_publishable(monitored_runtime, monkeypatch):
    from coach import loop, release, ui

    case = monitored_runtime
    monkeypatch.setattr(fps_plan, 'research_reference', lambda *args, **kwargs: case.reference)
    _stub_monitored_eval(case, monkeypatch)

    prepare = Mock()
    monkeypatch.setattr(release, 'prepare', prepare)
    snapshot, _, hosted, decision = fps_plan_workflow.propose(
        SimpleNamespace(), case.state, None, case.focus, local_review=True)
    assert snapshot is not None and decision == 'research_retained'
    assert snapshot['publication']['eligible'] is False
    assert fps_plan_workflow.is_played_research(snapshot) is True
    assert Path(hosted['local_trial']['archive']).is_file()
    assert loop.validate_fps_plan_release(case.state, snapshot)[0] == fps_plan_workflow.RESEARCH_ONLY_REASON
    assert ui.fps_draft_release_blocker(case.state, snapshot) == fps_plan_workflow.RESEARCH_ONLY_REASON
    prepare.assert_not_called()

    case.state.pop('fps_plan_attempts', None)
    case.focus.update(team=0, round_wins=[13, 7])
    case.summary['outcome']['round_wins'] = [13, 7]
    candidate, _, win_hosted, win_decision = fps_plan_workflow.propose(
        SimpleNamespace(), case.state, None, case.focus)
    assert candidate is None and win_decision == 'research_retained'
    assert 'corroboration' in win_hosted['reason']
    prepare.assert_not_called()


def test_validate_and_gate_study_archive_loads_monitored_reference_without_release_dir(monitored_runtime, tmp_path):
    from coach import validate

    case = monitored_runtime
    ref = fps_plan_workflow.monitored_reference(
        case.state, case.focus, fps_plan_workflow._verified_observation(case.focus))
    study_zip = tmp_path / 'study_reference.zip'
    study_zip.write_bytes(ref.bundle)
    parser = argparse.ArgumentParser()
    args = SimpleNamespace(
        study_release=None, study_archive=study_zip,
        study_bundle=ref.identity['bundle_sha256'],
        study_version=ref.identity['reference']['agx_version_id'],
        study_match=ref.identity['reference']['played_match_id'],
        study_contract=ref.identity['reference']['agx_contract_id'],
        study_research_only=False,
    )
    with gate_fps._study_scope(args, parser):
        verified = fps_plan.verify(ref.bundle)
        assert verified['bundle_sha256'] == ref.identity['bundle_sha256']
        assert verified['reference']['monitored_played'] is True

    # Tampered source against verified ZIP fails inside coach.validate.check before gate subprocess.
    ok, report = validate.check(
        'fps', '# edited agent\n', ref.book, archive=ref.bundle, preserve_peek=True, plan_only=True, study=ref)
    assert not ok and 'package_integrity' in report


@pytest.mark.parametrize('problem', [
    'missing_zip', 'wrong_zip', 'wrong_protected_sha256', 'fault', 'wrong_score', 'wrong_version', 'wrong_account',
])
def test_unapproved_runtime_waits_for_exact_healthy_evidence(monitored_runtime, monkeypatch, problem):
    case = monitored_runtime
    monkeypatch.setattr(fps_plan, 'research_reference', lambda *args, **kwargs: case.reference)
    if problem == 'missing_zip':
        case.original.unlink()
    elif problem == 'wrong_zip':
        case.original.write_bytes(b'another archive')
    elif problem == 'wrong_protected_sha256':
        case.state['fps_monitor_upload']['latest']['protected_sha256']['agent.py'] = '0' * 64
    elif problem == 'fault':
        case.summary['counts']['fault_calls'] = 1
    elif problem == 'wrong_score':
        case.summary['outcome']['round_wins'] = [7, 13]
    elif problem == 'wrong_account':
        case.focus['account_id'] = 'b' * 64
    else:
        case.summary['version_id'] = 'different-version'
    def reject_model(*args, **kwargs):
        pytest.fail('Unverified evidence reached inference')
    monkeypatch.setattr(fps_plan_workflow, '_bounded_raw', reject_model)
    candidate, _, hosted, decision = fps_plan_workflow.propose(SimpleNamespace(), case.state, None, case.focus)
    assert candidate is None
    assert decision == ('manual_review' if problem == 'fault' else 'need_evidence')
    if problem == 'missing_zip':
        assert case.original.name in hosted['reason']


def test_monitored_archives_discovers_local_audit_zip_and_register_archive_cli(monitored_runtime, tmp_path, capsys):
    from coach import __main__ as cli, release

    case = monitored_runtime
    blob = case.original.read_bytes()
    digest = fps_plan._sha(blob)
    case.original.unlink()

    # Non-matching ZIPs in local audit directories are ignored; exact SHA match is discovered.
    audit_dir = release.STORE.parent / 'fps-audits/midnight-fixture/release'
    audit_dir.mkdir(parents=True)
    (audit_dir / 'other.zip').write_bytes(b'not the played zip')
    assert list(fps_plan_workflow.monitored_archives(case.state, case.focus)) == []

    audit_zip = audit_dir / 'fps-midnight.zip'
    audit_zip.write_bytes(blob)
    found = list(fps_plan_workflow.monitored_archives(case.state, case.focus))
    assert found == [audit_zip]
    ref = fps_plan_workflow.played_research_reference(
        case.state, case.focus, fps_plan_workflow._verified_observation(case.focus))
    assert ref.identity['reference']['bundle_sha256'] == digest

    # register-archive CLI copies into by-sha256 atomically and stays idempotent.
    cli.main(['coach', 'register-archive', str(audit_zip)])
    first = json.loads(capsys.readouterr().out)
    assert first['bundle_sha256'] == digest and first['created'] is True
    assert Path(first['archive']) == case.original
    assert case.original.read_bytes() == blob

    # Once by-sha256 matches, monitored_archives takes the fast path without scanning siblings.
    assert list(fps_plan_workflow.monitored_archives(case.state, case.focus)) == [case.original]

    second = release.register_archive(audit_zip)
    assert second['bundle_sha256'] == digest and second['created'] is False

    bad = tmp_path / 'not-a-zip.zip'
    bad.write_bytes(b'plain text')
    with pytest.raises(ValueError, match='Not a valid ZIP'):
        release.register_archive(bad)
    with pytest.raises(ValueError, match='Archive not found'):
        release.register_archive(tmp_path / 'missing.zip')
