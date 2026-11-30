"""The local review runner must not turn context holds into transport retries."""
from types import SimpleNamespace

import pytest

from coach import config, local_rsi, racing_experiment, racing_local_rsi
from coach.omlx import OmlxConnectionError, OmlxPromptBudgetError


@pytest.mark.parametrize('failure,expected', [
    (racing_experiment.RacingContextError('Exact source unavailable'), 'context_blocked'),
    (OmlxConnectionError('Provider unavailable'), 'retrying'),
])
def test_local_review_keeps_context_and_provider_statuses_distinct(tmp_path, monkeypatch, failure, expected):
    monkeypatch.setattr(local_rsi, '_check_enabled', lambda game: None)
    monkeypatch.setattr(config, 'load', lambda: SimpleNamespace(llm_provider='omlx', omlx_url='http://127.0.0.1:8000/v1'))

    def evaluate(*args, **kwargs):
        raise failure

    monkeypatch.setattr(racing_local_rsi, 'evaluate', evaluate)
    stage, result = local_rsi._run_cycle(tmp_path, {'game': 'racing', 'id': 'test', 'cycle': 1}, {}, {'match_id': 'fixture'})
    assert stage == expected
    assert str(failure) in result['reason']
    if expected == 'context_blocked':
        assert result['more_work'] is False


def test_local_review_preserves_real_prompt_overflow(tmp_path, monkeypatch):
    monkeypatch.setattr(local_rsi, '_check_enabled', lambda game: None)
    monkeypatch.setattr(config, 'load', lambda: SimpleNamespace(llm_provider='omlx', omlx_url='http://127.0.0.1:8000/v1'))

    def evaluate(*args, **kwargs):
        raise OmlxPromptBudgetError('Mandatory context does not fit')

    monkeypatch.setattr(racing_local_rsi, 'evaluate', evaluate)
    with pytest.raises(OmlxPromptBudgetError, match='Mandatory context'):
        local_rsi._run_cycle(tmp_path, {'game': 'racing', 'id': 'test', 'cycle': 1}, {}, {'match_id': 'fixture'})
