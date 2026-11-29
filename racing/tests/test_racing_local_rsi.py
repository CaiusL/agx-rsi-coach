import json
from types import SimpleNamespace
from unittest.mock import Mock
import uuid

from coach import config, local_rsi, loop, racing_experiment, racing_reference, release, training, upload_control
from coach import racing_strategy, racing_validation


def test_local_racing_review_saves_qualified_zip_without_selecting_or_staging(tmp_path, monkeypatch):
    monkeypatch.setattr(loop, 'STATE', tmp_path)
    monkeypatch.setattr(upload_control, 'STORE', tmp_path)
    monkeypatch.setattr(training, 'STORE', tmp_path)
    upload_control.set_paused(True)
    for marker in ('monitoring-only', 'local-racing-rsi'):
        (tmp_path / marker).touch()
    mid = str(uuid.uuid4())
    raw, _ = training.paths('racing', mid, 0)
    raw.parent.mkdir()
    raw.write_text('fixture')
    stat = raw.stat()
    parent = {'id': 'parent', 'source_id': 'source', 'bundle_sha256': 'a' * 64, 'archive': 'parent.zip',
              'code': 'driver', 'strategy': {'name': 'Played'}}
    focus = {'status': 'succeeded', 'match_id': mid, 'seat': 0,
             'public_analysis': {'status': 'verified', 'match_id': mid, 'our_seat': 0},
             'training': {'game': 'racing', 'status': 'verified', 'match_id': mid, 'seat': 0,
                          'version_id': 'played', 'source_hash': parent['bundle_sha256'],
                          'file_size': stat.st_size, 'file_mtime_ns': stat.st_mtime_ns}}
    state = {'A': {'last': focus}, 'draft': {'id': 'existing'}}
    canonical = tmp_path / 'racing.json'
    canonical.write_text(json.dumps(state))
    monkeypatch.setattr(config, 'load', lambda: SimpleNamespace(
        llm_provider='omlx', omlx_model='test', omlx_url='http://127.0.0.1:8000/v1'))
    monkeypatch.setattr(racing_reference, 'played_parent', lambda *_: (focus, parent, {'version_id': 'played'}))
    monkeypatch.setattr(racing_experiment, 'official_record', lambda *_: None)
    monkeypatch.setattr(racing_experiment, '_propose_plan', lambda *_: {
        'decision': 'implement', 'objective': 'pace', 'methods': [], 'parameters': ['race_margin']})
    monkeypatch.setattr(racing_experiment, '_implementation', lambda *_: {'parameters': {'race_margin': 1}})
    candidate = {'strategy': {'name': 'Trial'}, 'code': 'candidate source'}
    monkeypatch.setattr(racing_strategy, 'apply', lambda *_: candidate)
    monkeypatch.setattr(racing_strategy, 'functional_identity', lambda *_: 'candidate-id')
    monkeypatch.setattr(racing_experiment, 'build', lambda *_: b'qualified bytes')
    digest = racing_validation.sha(b'qualified bytes')
    monkeypatch.setattr(racing_validation, 'functional', lambda *_: {'ok': True, 'bundle_sha256': digest})
    monkeypatch.setattr(racing_validation, 'performance', lambda *_, **__: {'status': 'measured'})
    publish = Mock()
    monkeypatch.setattr(release, 'prepare', publish)

    request = {'id': 'test', 'game': 'racing', 'cycle': 1}
    stage, result = local_rsi._run_cycle(tmp_path, request, loop.load_state('racing'), focus)

    folder = tmp_path / 'racing-local-rsi/test-1'
    assert (folder / 'candidate.zip').read_bytes() == b'qualified bytes'
    assert stage == 'review_ready'
    assert result['bundle_sha256'] == digest
    assert result['more_work']
    assert json.loads(canonical.read_text()) == state
    publish.assert_not_called()
