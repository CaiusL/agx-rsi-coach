"""Shared upload accounting across FPS/Racing, optional caps, and idempotent retries."""
import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from coach import loop


def test_direct_bundle_upload_uses_current_limit_and_counts_both_games(tmp_path, monkeypatch):
    monkeypatch.setattr(loop, 'LEDGER', tmp_path / 'uploads.json')
    settings = SimpleNamespace(max_uploads=0)
    monkeypatch.setattr(loop, 'load_service', lambda: settings)
    blob = b'local-test-bundle'
    digest = hashlib.sha256(blob).hexdigest()
    monkeypatch.setattr(loop, 'build', lambda *args: blob)
    client = Mock(api_key='fixture-key')
    client.post_zip.return_value = 200, {}, b'{"id":"s","admission":"rejected"}'
    for game in ('fps', 'racing') * 4:
        assert loop.upload(client, game, 'agent', {}) == (None, 'rejected')
    day = datetime.now(timezone.utc).date().isoformat()
    bucket = lambda: loop._ledger()[day][loop._ident(client.api_key)]
    assert client.post_zip.call_count == bucket() == 8
    assert loop.quota_open(settings, client.api_key)
    assert loop.uploads_remaining(settings, client.api_key) is None

    settings.max_uploads = 8
    assert not loop.quota_open(settings, client.api_key)
    assert 'quota' in loop.upload(client, 'fps', 'agent', {})[1]
    assert bucket() == client.post_zip.call_count == 8
    saved = {'bundle_sha256': digest, 'agent_id': 'agent', 'idempotency_key': 'same-request'}
    assert loop.upload(client, 'fps', 'agent', {}, resume=saved) == (None, 'rejected')
    assert bucket() == 8
    assert client.post_zip.call_args.args[-1] == 'same-request'


@pytest.mark.parametrize(('limit', 'expected'), [(0, 16), (9, 9)])
def test_accounting_is_atomic_across_simultaneous_attempts(tmp_path, monkeypatch, limit, expected):
    monkeypatch.setattr(loop, 'LEDGER', tmp_path / 'uploads.json')
    with ThreadPoolExecutor(max_workers=8) as pool:
        accepted = list(pool.map(lambda _: loop.note_upload('shared', limit=limit), range(16)))
    assert sum(accepted) == expected
    day = datetime.now(timezone.utc).date().isoformat()
    assert loop._ledger()[day] == {loop._ident('shared'): expected}
