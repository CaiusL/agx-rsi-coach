from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from coach import continuous, fps_plan_workflow, loop, outcomes, sessions
from tests.test_draft_upload import state_for


def result(match_id, minute, round_wins, *, status='succeeded'):
    start = datetime(2026, 11, 18, tzinfo=timezone.utc) + timedelta(minutes=minute)
    return {'match_id': match_id, 'created_at': start.isoformat(), 'status': status,
            'team': 1, 'round_wins': round_wins}


def test_latest_deciding_win_is_identifiable_through_draw_and_failed_match():
    state = state_for()
    win = result('win', 1, [3, 13])
    draw = result('draw', 2, [12, 12])
    failed = result('failed', 3, [0, 13], status='failed')
    loss = result('loss', 4, [13, 7])

    state['B']['last'] = failed
    assert fps_plan_workflow.winning_match(state) is None
    outcomes.sync(state, 'fps', [win, draw, failed])
    assert fps_plan_workflow.winning_match(state)['match_id'] == 'win'

    state['B']['last'] = loss
    assert fps_plan_workflow.winning_match(state) is None
    outcomes.sync(state, 'fps', [loss])
    state['B']['last'] = win
    assert fps_plan_workflow.winning_match(state) is None


def test_win_research_and_publication_are_independent(monkeypatch):
    state = state_for()
    focus = state['B']['last'] = result('win', 1, [3, 13])
    state['draft'] = {'id': 'retained', 'strategy': {'name': 'Reviewed plan'}, 'ready': True}
    draft = state['draft'].copy()
    propose = Mock(return_value=(None, 'NOTE FPS review found no actionable weakness.',
                                 {'match_id': 'win'}, 'no_change'))
    monkeypatch.setattr(fps_plan_workflow, 'propose', propose)
    monkeypatch.setattr(loop, 'save_state', Mock())

    loop.manual_improve(SimpleNamespace(), 'fps', state, None, request_id='manual')
    propose.assert_called_once()
    assert state['manual_result']['status'] == 'no_candidate'
    assert state['fps_planning']['hosted_context']['match_id'] == 'win'
    assert state['draft'] == draft
    assert fps_plan_workflow.publication_issue(state, draft, focus)


def session_dependencies(monkeypatch):
    monkeypatch.setattr(loop, 'save_state', Mock())
    monkeypatch.setattr(loop, 'load_state', Mock(return_value={}))
    monkeypatch.setattr(loop.training, 'read', Mock(return_value={}))
    monkeypatch.setattr(loop.fps_workflow, 'reconcile_observations', Mock())
    monkeypatch.setattr(loop.fps_evaluation, 'corpus', Mock(return_value=[]))
    monkeypatch.setattr(loop.improvement_queue, 'mark', Mock())
    monkeypatch.setattr('coach.fps_match_data.read', Mock(return_value={}))


def test_timed_session_polls_before_planning_after_either_result(monkeypatch):
    session_dependencies(monkeypatch)
    state = state_for()
    now = datetime.now(timezone.utc)
    state['session'] = sessions.new({'start_at': (now + timedelta(hours=1)).isoformat()}, now)
    state['B']['last'] = result('previous-loss', 1, [13, 3])
    fresh = iter([result('fresh-win', 2, [3, 13]), result('fresh-loss', 3, [13, 7])])

    def watch(*args):
        state['B']['last'] = next(fresh)
        outcomes.sync(state, 'fps', [state['B']['last']])

    planner = Mock()
    monkeypatch.setattr(loop, 'watch_manual_game', watch)
    monkeypatch.setattr(loop, 'manual_improve', planner)

    loop.session_step(SimpleNamespace(), 'fps', state, object())
    assert state['session']['source_match'] == 'fresh-win'
    planner.assert_called_once()

    state['session'].pop('evidence_poll_at')
    loop.session_step(SimpleNamespace(), 'fps', state, object())
    assert state['session']['source_match'] == 'fresh-loss'
    assert planner.call_count == 2


def test_automatic_publication_needs_additional_evidence_after_a_win():
    state = state_for()
    focus = state['B']['last'] = result('win', 1, [3, 13])
    draft = {'publication': {'eligible': True, 'caution': True, 'source_match_id': 'win',
                             'corroborated': False}, 'assessment': {'gain': True}}
    assert fps_plan_workflow.publication_issue(state, draft, focus)
    draft['publication']['corroborated'] = True
    assert fps_plan_workflow.publication_issue(state, draft, focus) is None
    draft['assessment']['gain'] = False
    assert fps_plan_workflow.publication_issue(state, draft, focus)


@pytest.mark.parametrize('authorized_revision', [True, False])
def test_win_preserves_an_explicit_round_reservation(monkeypatch, authorized_revision):
    session_dependencies(monkeypatch)
    state = state_for()
    now = datetime.now(timezone.utc)
    state['session'] = sessions.new({'start_at': (now + timedelta(minutes=11)).isoformat()}, now)
    state['B']['last'] = result('win', 1, [3, 13])
    state['draft'] = {'id': 'pinned', 'ready': True, 'author': 'codex'}
    if authorized_revision:
        state['draft']['harness_revision'] = {'user_authorized': True}
    state['round_authority'] = {'author': 'codex', 'round_at': state['session']['round_at'],
                                'draft_id': state['draft']['id']}
    upload = Mock(return_value=True)
    monkeypatch.setattr(loop, 'upload_draft', upload)

    loop.session_step(SimpleNamespace(), 'fps', state, object())
    if authorized_revision:
        upload.assert_called_once()
        assert state['session']['status'] == 'uploaded'
    else:
        upload.assert_not_called()
        assert state['session']['status'] == 'no_candidate'
    assert state['round_authority']['draft_id'] == 'pinned'


def test_worker_eligibility_queues_fps_after_a_win():
    state = state_for()
    now = datetime.now(timezone.utc)
    state['session'] = sessions.new({'start_at': (now + timedelta(hours=1)).isoformat()}, now)
    state['session']['continuous_work'] = True
    state['draft'] = {'strategy': {'name': 'Reviewed plan'}}
    state['B']['last'] = result('win', 1, [3, 13])
    assert continuous.eligible(state, now, game='fps', expedited_repair=True)
    assert continuous.eligible(state, now, game='racing')
    state['B']['last'] = result('loss', 2, [13, 3])
    assert continuous.eligible(state, now, game='fps')


def test_worker_waits_for_fps_match_poll_recovery():
    state = state_for()
    now = datetime.now(timezone.utc)
    state['session'] = sessions.new({'start_at': (now + timedelta(hours=1)).isoformat()}, now)
    state['session'].update(continuous_work=True, evidence_poll_error='temporary connection failure')
    state['draft'] = {'strategy': {'name': 'Reviewed plan'}}
    state['B']['last'] = result('loss', 1, [13, 7])

    assert not continuous.eligible(state, now, game='fps', expedited_repair=True)
    assert continuous.eligible(state, now, game='racing')
    state['session'].pop('evidence_poll_error')
    assert continuous.eligible(state, now, game='fps')
