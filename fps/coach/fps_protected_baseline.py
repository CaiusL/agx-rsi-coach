"""Retain the operator's exact checked FPS navigation and peek reference."""

import hashlib
import io
import json
from pathlib import Path
import tempfile
from zipfile import BadZipFile, ZipFile


RETAINED = Path('fps-policy-trials') / '06-protected-navigation-peek'
PIN = Path(__file__).with_suffix('.json')
RUNTIME = Path(__file__).resolve().parents[2] / 'fps/runtime/agent.py'


class BaselineError(ValueError):
    """The pinned reference or its retained bytes could not be verified."""


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _pin():
    try:
        pin = json.loads(PIN.read_text())
        if (pin['schema'] != 1 or not isinstance(pin['asset_sha256'], dict)
                or not isinstance(pin['strategy'], dict)
                or not all(isinstance(pin[key], str) and len(pin[key]) == 64 for key in
                           ('bundle_sha256', 'source_sha256', 'strategy_sha256', 'book_sha256'))):
            raise ValueError('Invalid baseline identity fields')
        return pin
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise BaselineError('Could not read the pinned FPS baseline identity.') from exc


def identity(store):
    """Return a cache identity without opening the ZIP. Use load for validation."""
    folder = Path(store) / RETAINED
    if not folder.exists():
        return None
    manifest = _pin()
    try:
        stats = [(folder / name).stat() for name in ('manifest.json', 'submission.zip')]
    except OSError as exc:
        raise BaselineError('The retained FPS baseline is incomplete.') from exc
    return {
        'bundle_sha256': manifest['bundle_sha256'],
        'manifest_sha256': _sha(json.dumps(manifest, sort_keys=True).encode()),
        'files': [(s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns) for s in stats],
    }


def _load(folder, pin):
    try:
        manifest = json.loads((folder / 'manifest.json').read_text())
        archive = (folder / 'submission.zip').read_bytes()
        if manifest != pin or _sha(archive) != pin['bundle_sha256']:
            raise BaselineError('Retained FPS baseline identity differs from the pin.')
        expected = {**pin['asset_sha256'], 'agent.py': pin['source_sha256'],
                    'strategy.py': pin['strategy_sha256']}
        with ZipFile(io.BytesIO(archive)) as bundle:
            if (sorted(bundle.namelist()) != sorted(expected)
                    or any(_sha(bundle.read(name)) != sha for name, sha in expected.items())):
                raise BaselineError('Retained FPS baseline contains unexpected package members.')
            source = bundle.read('agent.py').decode()
    except BaselineError:
        raise
    except (OSError, BadZipFile, KeyError, ValueError) as exc:
        raise BaselineError('Could not verify the retained FPS baseline.') from exc
    return {'source': source, 'strategy': manifest['strategy'], 'manifest': manifest,
            'archive': archive, 'path': folder}


def load(store):
    """Read the retained source, original ZIP, strategy and verified metadata."""
    folder = Path(store) / RETAINED
    return _load(folder, _pin()) if folder.exists() else None


def freeze(store, source=None):
    """Install the known checked reference once. A second call verifies it."""
    pin = _pin()
    folder = Path(store) / RETAINED
    if source is not None and _sha(source.encode()) != pin['source_sha256']:
        raise BaselineError('FPS source does not match the checked baseline.')
    if folder.exists():
        return _load(folder, pin)

    from coach.bundle import build

    try:
        source = RUNTIME.read_text() if source is None else source
        if _sha(source.encode()) != pin['source_sha256']:
            raise BaselineError('Workspace FPS source does not match the checked baseline.')
        archive = build('fps', pin['strategy'], source)
    except BaselineError:
        raise
    except (OSError, ValueError, SyntaxError) as exc:
        raise BaselineError('Could not build the checked FPS baseline package.') from exc
    if _sha(archive) != pin['bundle_sha256']:
        raise BaselineError('Built FPS package does not match the checked baseline.')
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.fps-baseline-', dir=folder.parent) as directory:
        staged = Path(directory) / folder.name
        staged.mkdir()
        (staged / 'manifest.json').write_text(json.dumps(pin, indent=2)+'\n')
        (staged / 'submission.zip').write_bytes(archive)
        _load(staged, pin)
        try:
            staged.rename(folder)
        except OSError:
            # A concurrent freeze may already have installed this exact pin.
            if not folder.exists():
                raise
    return _load(folder, pin)
