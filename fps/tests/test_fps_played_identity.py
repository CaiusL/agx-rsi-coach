"""Played attribution uses both retained release ledgers without changing the pin."""

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from coach import (config, fps_ct_hold_baseline, fps_live_budget, fps_match_situation,
                   fps_peek_preaim_baseline, fps_plan, fps_plan_workflow, fps_top_frag,
                   series, training)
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
    monkeypatch.setattr(fps_plan, 'plan_reference', lambda schema, *, study=None: reference)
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
