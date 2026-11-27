from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

from coach import continuous, fps_plan, fps_plan_workflow, loop, outcomes, sessions
from tests.test_draft_upload import state_for


def result(match_id, minute, round_wins, *, status='succeeded'):
    start = datetime(2026, 11, 18, tzinfo=timezone.utc) + timedelta(minutes=minute)
    return {'match_id': match_id, 'created_at': start.isoformat(), 'status': status,
            'team': 1, 'round_wins': round_wins}


def test_win_holds_through_draw_and_failed_match_until_a_decisive_loss():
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


def test_wins_skip_model_and_keep_the_working_plan(monkeypatch):
    state = state_for()
    state['B']['last'] = result('win', 1, [3, 13])
    state['draft'] = {'id': 'retained', 'strategy': {'name': 'Reviewed plan'}, 'ready': True}
    state['plan_ready'] = True
    draft = state['draft'].copy()
    reference = Mock(side_effect=AssertionError('A win should hold before opening a package'))
    model = Mock(side_effect=AssertionError('A win should hold before a model request'))
    monkeypatch.setattr(fps_plan, 'plan_reference', reference)
    monkeypatch.setattr(loop, 'chat_json', model)
    monkeypatch.setattr(loop, 'save_state', Mock())

    loop.manual_improve(SimpleNamespace(), 'fps', state, None, request_id='manual')
    assert state['manual_result']['reason'] == fps_plan_workflow.WIN_HOLD_REASON
    assert state['fps_planning']['hosted_context']['match_id'] == 'win'
    assert loop.write_plan(SimpleNamespace(), 'fps', state, None, 'loss', {}) == (
        'NOTE fps_plan_tactics: ' + fps_plan_workflow.WIN_HOLD_REASON)
    assert state['draft'] == draft
    assert state['plan_ready']
    reference.assert_not_called()
    model.assert_not_called()


def session_dependencies(monkeypatch):
    monkeypatch.setattr(loop, 'save_state', Mock())
    monkeypatch.setattr(loop, 'load_state', Mock(return_value={}))
    monkeypatch.setattr(loop.training, 'read', Mock(return_value={}))
    monkeypatch.setattr(loop.fps_workflow, 'reconcile_observations', Mock())
    monkeypatch.setattr(loop.fps_evaluation, 'corpus', Mock(return_value=[]))
    monkeypatch.setattr(loop.improvement_queue, 'mark', Mock())
    monkeypatch.setattr('coach.fps_match_data.read', Mock(return_value={}))


def test_timed_session_polls_before_planning_and_reopens_after_a_loss(monkeypatch):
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

    assert loop.session_step(SimpleNamespace(), 'fps', state, object()) == fps_plan_workflow.WIN_HOLD_REASON
    assert state['session']['attempts'] == 0
    assert state['session']['no_progress'] == 0
    planner.assert_not_called()

    state['session'].pop('evidence_poll_at')
    loop.session_step(SimpleNamespace(), 'fps', state, object())
    assert state['session']['source_match'] == 'fresh-loss'
    assert state['session']['attempts'] == 1
    planner.assert_called_once()


def test_automatic_release_holds_a_pending_draft_after_a_win(monkeypatch):
    session_dependencies(monkeypatch)
    state = state_for()
    now = datetime.now(timezone.utc)
    state['session'] = sessions.new({'start_at': (now + timedelta(minutes=11)).isoformat()}, now)
    state['B']['last'] = result('win', 1, [3, 13])
    state['draft'] = {'id': 'pending', 'ready': True, 'strategy': {'name': 'Pending plan'}}
    upload = Mock()
    monkeypatch.setattr(loop, 'upload_draft', upload)
    monkeypatch.setattr(loop, 'stage_plan_b', upload)

    assert loop.session_step(SimpleNamespace(), 'fps', state, object()) == fps_plan_workflow.WIN_HOLD_REASON
    upload.assert_not_called()
    assert state['draft']['id'] == 'pending'
    assert sessions.stage(state['session'], now) == 'complete'

    state.update(phase='refine', plan_ready=True, refine={'focus': state['B']['last']})
    assert loop.refine_step(SimpleNamespace(), 'fps', state, None) == fps_plan_workflow.WIN_HOLD_REASON
    upload.assert_not_called()


def test_win_hold_preserves_an_explicit_round_reservation(monkeypatch):
    session_dependencies(monkeypatch)
    state = state_for()
    now = datetime.now(timezone.utc)
    state['session'] = sessions.new({'start_at': (now + timedelta(minutes=11)).isoformat()}, now)
    state['B']['last'] = result('win', 1, [3, 13])
    state['draft'] = {'id': 'pinned', 'ready': True, 'author': 'codex'}
    state['round_authority'] = {'author': 'codex', 'round_at': state['session']['round_at'],
                                'draft_id': state['draft']['id']}
    upload = Mock(return_value=True)
    monkeypatch.setattr(loop, 'upload_draft', upload)

    loop.session_step(SimpleNamespace(), 'fps', state, object())
    upload.assert_called_once()
    assert state['session']['status'] == 'uploaded'


def test_worker_eligibility_does_not_queue_fps_after_a_win():
    state = state_for()
    now = datetime.now(timezone.utc)
    state['session'] = sessions.new({'start_at': (now + timedelta(hours=1)).isoformat()}, now)
    state['session']['continuous_work'] = True
    state['draft'] = {'strategy': {'name': 'Reviewed plan'}}
    state['B']['last'] = result('win', 1, [3, 13])
    assert not continuous.eligible(state, now, game='fps', expedited_repair=True)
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
