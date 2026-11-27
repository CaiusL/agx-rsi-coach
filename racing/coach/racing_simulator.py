"""Load the locally installed Mac physics through the existing race runners."""

from functools import lru_cache
from importlib.util import module_from_spec, spec_from_file_location
import json

from coach.config import ROOT


INSTALLATION = ROOT / 'state/simulators/racing-mac'


def source_files():
    """Include the selected physics and tune in the Mac evaluator's cache key."""
    files = (INSTALLATION/'sim/ref/model.py', INSTALLATION/'sim/registry.json',
             INSTALLATION/'tune.json')
    return files if INSTALLATION.exists() else ()


@lru_cache(maxsize=1)
def _installed(files, file_versions):
    model, _, tune = files
    spec = spec_from_file_location('_coach_mac_racing_model', model)
    physics = module_from_spec(spec)
    spec.loader.exec_module(physics)
    return physics, json.loads(tune.read_text())


def load():
    files = source_files()
    if files:
        return _installed(files, tuple(path.stat().st_mtime_ns for path in files))
    import model

    return model, None
