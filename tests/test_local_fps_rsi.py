import json
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from coach import config, fps_plan, fps_plan_workflow, local_rsi, loop, upload_control


def test_local_review_retains_the_qualified_zip_without_changing_the_draft(tmp_path, monkeypatch):
    monkeypatch.setattr(upload_control, 'STORE', tmp_path)
    upload_control.set_paused(True)
    (tmp_path / 'monitoring-only').touch()
    (tmp_path / 'local-fps-rsi').touch()
    focus = {'match_id': 'verified', 'status': 'succeeded'}
    state = {'draft': {'id': 'existing'}, 'A': {'last': focus}}
    state_file = tmp_path / 'fps.json'
    state_file.write_text(json.dumps(state))
    monkeypatch.setattr(loop, 'STATE', tmp_path)
    monkeypatch.setattr(config, 'load', lambda: SimpleNamespace(
        llm_provider='omlx', omlx_url='http://127.0.0.1:8000/v1'))
    candidate = {'strategy': {'name': 'Experiment'}, 'code': 'protected'}

    def propose(cfg, work, client, evidence, *, local_review):
        assert local_review and client is None
        assert evidence == focus
        with pytest.raises(upload_control.UploadsPaused):
            upload_control.require_allowed()
        work['fps_plan_attempts'] = [{'selection': 'research_only'}]
        return candidate, 'PASS qualification', {}, 'local_review'

    monkeypatch.setattr(fps_plan_workflow, 'propose', propose)
    monkeypatch.setattr(fps_plan_workflow, 'shared_agent_id', lambda state: 'protected-agent')
    monkeypatch.setattr(fps_plan, 'build', lambda *args, **kwargs: b'qualified zip')
    identity = {'bundle_sha256': 'qualified-hash'}
    monkeypatch.setattr(fps_plan_workflow, 'scope', lambda draft, archive: (archive, identity))
    require_protected = Mock()
    monkeypatch.setattr(fps_plan, 'require_protected_runtime', require_protected)

    request = {'id': 'test-review', 'game': 'fps', 'cycle': 1}
    stage, result = local_rsi._run_cycle(tmp_path, request, loop.load_state('fps'), focus)

    folder = tmp_path / 'fps-local-rsi/test-review-1'
    assert (folder / 'candidate.zip').read_bytes() == b'qualified zip'
    assert stage == 'review_ready'
    assert result['bundle_sha256'] == 'qualified-hash'
    assert json.loads(state_file.read_text()) == state
    require_protected.assert_called_once_with('protected-agent', identity)


@pytest.mark.parametrize('game', local_rsi.GAMES)
def test_local_loop_continues_pending_work_and_waits_for_changed_evidence(tmp_path, monkeypatch, game):
    monkeypatch.setattr(upload_control, 'STORE', tmp_path)
    upload_control.set_paused(True)
    (tmp_path / 'monitoring-only').touch()
    (tmp_path / f'local-{game}-rsi').touch()

    focus = {'match_id': 'first', 'status': 'succeeded'}
    monkeypatch.setattr(loop, 'load_state', lambda game: {'A': {'last': focus}})
    cycles = []

    def evaluate(store, request, state, evidence):
        cycles.append((request['cycle'], evidence['match_id']))
        return 'no_candidate', {'match_id': evidence['match_id'], 'more_work': len(cycles) == 1}

    monkeypatch.setattr(local_rsi, '_run_cycle', evaluate)
    stop_event = Event()
    monkeypatch.setitem(local_rsi._active, game, stop_event)
    waits = []

    def wait(seconds):
        waits.append(seconds)
        assert local_rsi.status(tmp_path, game)['status'] == 'waiting_evidence'
        if len(waits) == 2:
            focus['match_id'] = 'second'
        if len(waits) == 3:
            assert local_rsi.stop(tmp_path, game)['status'] == 'stopping'

    monkeypatch.setattr(stop_event, 'wait', wait)
    local_rsi._run(tmp_path, {'id': 'test-loop', 'game': game}, stop_event)

    assert cycles == [(1, 'first'), (2, 'first'), (3, 'second')]
    result = local_rsi.status(tmp_path, game)
    assert not result['active']
    assert result['status'] == 'stopped'
    assert result['cycle'] == 3
