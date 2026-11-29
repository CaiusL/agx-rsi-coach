"""Persistent operator controls for AGX uploads; never store credentials here."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import uuid
from coach.config import ROOT

STORE = ROOT / 'state'
INITIAL_GENERATION = 'initial'
_generation = ContextVar('publication_generation', default=None)
_read_only = ContextVar('publication_read_only', default=False)

class UploadsPaused(RuntimeError):
    pass


def monitoring_only():
    """The operator's local monitoring hold persists across process restarts."""
    try:
        (STORE / 'monitoring-only').stat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True


def local_rsi_enabled(game):
    """A separate opt-in permits manual, local research for one game."""
    if game not in ('fps', 'racing') or not monitoring_only() or not (STORE / f'local-{game}-rsi').is_file():
        return False
    control = read()
    return control['paused'] and not control.get('error')


@contextmanager
def guard():
    STORE.mkdir(parents=True, exist_ok=True)
    with (STORE / 'upload_control.lock').open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)

def read():
    path = STORE / 'upload_control.json'
    try:
        data = json.loads(path.read_text())
        if not isinstance(data, dict) or type(data.get('paused')) is not bool:
            raise ValueError('Invalid upload controls')
        return data
    except FileNotFoundError:
        return {'paused': False}
    except (OSError, ValueError):
        # An unreadable or corrupt control must never silently enable uploads.
        return {'paused': True, 'error': 'Upload controls could not be read.'}

def set_paused(value):
    if type(value) is not bool:
        raise ValueError('Choose whether uploads are paused.')
    with guard():
        if not value and monitoring_only():
            raise ValueError('Monitoring-only mode requires publication to stay paused.')
        current = read()
        if current['paused'] != value or current.get('error'):
            current['publication_generation'] = uuid.uuid4().hex
        current.update(paused=value, updated_at=datetime.now(timezone.utc).isoformat())
        current.pop('error', None)
        path = STORE / 'upload_control.json'
        tmp = STORE / ('.upload_control.' + uuid.uuid4().hex + '.tmp')
        tmp.write_text(json.dumps(current))
        os.replace(tmp, path)
    return current

def generation(control=None):
    control = read() if control is None else control
    return control.get('publication_generation') or INITIAL_GENERATION


@contextmanager
def publication_cycle(*, read_only=False):
    epoch = _generation.set(_generation.get() or generation())
    restricted = _read_only.set(_read_only.get() or read_only)
    try:
        yield
    finally:
        _read_only.reset(restricted)
        _generation.reset(epoch)


def require_allowed(expected_generation=None):
    control = read()
    if monitoring_only():
        raise UploadsPaused('Monitoring-only mode allows AGX reads only.')
    if _read_only.get():
        raise UploadsPaused('Research workers cannot publish to AGX.')
    if control['paused']:
        raise UploadsPaused('All uploads are paused in the dashboard.')
    current = generation(control)
    if any(expected is not None and expected != current
           for expected in (expected_generation, _generation.get())):
        raise UploadsPaused('Publication controls changed. Revalidate and submit a new request.')

def protects(method, path):
    """AGX writes which create/register agents or upload/publish bundles."""
    return method == 'POST' and path.startswith('/api/v1/python-submissions/') and (
        path == '/api/v1/python-submissions/agents' or
        path.endswith('/registration') or path.endswith('/bundles') or path.endswith('/versions'))


def mark_runtime(pid):
    STORE.mkdir(parents=True, exist_ok=True)
    path = STORE / 'upload_control_runtime.json'
    tmp = STORE / ('.upload_runtime.' + uuid.uuid4().hex + '.tmp')
    tmp.write_text(json.dumps({'pid': pid, 'version': 2}))
    os.replace(tmp, path)

def runtime_ready(pid):
    try:
        data = json.loads((STORE / 'upload_control_runtime.json').read_text())
        return bool(pid and data.get('pid') == pid and data.get('version') == 2)
    except (OSError, ValueError, AttributeError):
        return False


ACCOUNT_VARIABLES = ('AGX_API_KEY', 'AGX_API_KEY_2', 'AGX_API_KEY_3')

def accounts():
    """Labels are short comments immediately preceding keys; secrets stay local."""
    from coach.config import _environment
    values = _environment(None)
    labels = {}
    try:
        previous = ''
        for raw in (ROOT / '.env').read_text().splitlines():
            line = raw.strip()
            if line.startswith('#'):
                previous = line[1:].strip()
            elif '=' in line:
                name = line.split('=', 1)[0].strip()
                if name in ACCOUNT_VARIABLES and previous and len(previous) <= 24 and all(c.isalnum() or c in ' _-' for c in previous):
                    labels[name] = previous
                previous = ''
            elif line:
                previous = ''
    except OSError:
        pass
    return [{'id': name, 'label': labels.get(name, 'Account ' + str(i + 1)),
             'configured': bool(values.get(name))} for i, name in enumerate(ACCOUNT_VARIABLES)]

def target():
    return read().get('account', 'AGX_API_KEY')

def account_key(name):
    from coach.config import _environment
    if name not in ACCOUNT_VARIABLES:
        raise ValueError('Choose a configured upload account.')
    key = _environment(None).get(name, '')
    if not key:
        raise ValueError('This upload account has no configured API key.')
    return key

def select_account(name):
    account_key(name)
    with guard():
        current = read()
        if current.get('error'):
            raise ValueError(current['error'])
        current.update(account=name, updated_at=datetime.now(timezone.utc).isoformat())
        path = STORE / 'upload_control.json'
        tmp = STORE / ('.upload_control.' + uuid.uuid4().hex + '.tmp')
        tmp.write_text(json.dumps(current))
        os.replace(tmp, path)
    return current
