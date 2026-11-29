"""Use disposable harness state and mock network transport in regression tests."""

import fcntl
import os
from pathlib import Path
import shutil
import socket
import sys
import urllib.request

import pytest

from coach import bundle, config, fps_plan, improvement_queue, loop, manual_jobs
from coach import map_catalog, match_retention, model_switch, release, upload_control


ROOT = Path(__file__).resolve().parent
_LIVE_STATE = ROOT / 'state'
_LIVE_PIN = ROOT / 'fps/coach/fps_plan_runtime_lock.json'


def _forbid_live_state_writes(event, args):
    if event == 'open' and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
        paths = [(args[0], -1)]
    elif event in ('os.rename', 'os.link'):
        paths = list(zip(args[:2], args[2:]))
    elif event == 'os.symlink':
        paths = [(args[1], args[2])]
    elif event in ('os.mkdir', 'os.remove', 'os.rmdir', 'os.chmod', 'os.utime', 'os.truncate'):
        paths = [(args[0], args[-1] if event != 'os.truncate' else -1)]
    elif event == 'socket.connect' and isinstance(args[1], tuple):
        raise AssertionError('Regression tests must mock external network transport')
    else:
        return
    for path, directory_fd in paths:
        if isinstance(path, (str, bytes, os.PathLike)):
            resolved = Path(os.fsdecode(path))
            if not resolved.is_absolute() and directory_fd >= 0:
                if sys.platform == 'darwin':
                    directory = fcntl.fcntl(directory_fd, fcntl.F_GETPATH, bytes(1024)).split(b'\0', 1)[0]
                else:
                    directory = os.readlink(f'/proc/self/fd/{directory_fd}')
                resolved = Path(os.fsdecode(directory)) / resolved
            resolved = resolved.resolve()
            if resolved in (_LIVE_PIN, ROOT / '.env') or resolved.is_relative_to(_LIVE_STATE):
                raise AssertionError(f'Regression test tried to write live harness state: {resolved}')


sys.addaudithook(_forbid_live_state_writes)


def _unmocked_transport(*args, **kwargs):
    raise AssertionError('Unit tests must mock model transport and all external network transport')


@pytest.fixture(autouse=True)
def isolated_harness(tmp_path, monkeypatch):
    """Keep operational controls writable and retained integration assets read-only."""
    from coach import fps_engine_sim, racing_map_baseline, ui

    store = tmp_path / 'state'
    store.mkdir()
    for module in (map_catalog, upload_control):
        monkeypatch.setattr(module, 'ROOT', tmp_path)
    environment = config._environment
    monkeypatch.setattr(config, '_environment',
                        lambda path: environment(path if path is not None
                                                 else (tmp_path if config.ROOT == ROOT else config.ROOT) / '.env'))
    monkeypatch.setattr(config, '_model_selection_path',
                        lambda: (tmp_path if config.ROOT == ROOT else config.ROOT) / 'state/model_provider.json')
    for module in (loop, manual_jobs, ui):
        monkeypatch.setattr(module, 'STATE', store)
    for module in (model_switch, upload_control):
        monkeypatch.setattr(module, 'STORE', store)
    monkeypatch.setattr(release, 'STORE', store / 'releases')
    monkeypatch.setattr(racing_map_baseline, 'STORE', store / 'awareness/racing-map-baseline.json')
    monkeypatch.setattr(improvement_queue, 'STORE', store / 'scheduler.json')
    monkeypatch.setattr(match_retention, 'POLICY', store / 'retention.json')
    for attr in ('TRAINING', 'RECORDINGS', 'LOGS', 'HISTORY'):
        path = getattr(match_retention, attr)
        monkeypatch.setattr(match_retention, attr, store / path.name)
    for module, attr in ((loop, 'LOG'), (loop, 'DECISIONS'), (loop, 'LEDGER'), (ui, 'DECISIONS')):
        if hasattr(module, attr):
            monkeypatch.setattr(module, attr, store / getattr(module, attr).name)
    # Template/package assets can be read from the workspace. Newly cached
    # templates are written to this test's disposable directory.
    monkeypatch.setattr(bundle, 'CACHE', store / 'templates')
    monkeypatch.setattr(fps_engine_sim, 'MESH_CACHE', store / 'fps-meshes')
    fixture = ROOT / 'tests/fixtures/fps_trial_66_runtime_lock.json'
    pin = tmp_path / fixture.name
    shutil.copyfile(fixture, pin)
    monkeypatch.setattr(fps_plan, '_RUNTIME_LOCK', pin)

    for key in config._KEYS.intersection(os.environ):
        monkeypatch.delenv(key)
    monkeypatch.setattr(urllib.request, 'urlopen', _unmocked_transport)
    monkeypatch.setattr(socket, 'create_connection', _unmocked_transport)
