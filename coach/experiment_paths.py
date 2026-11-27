"""Paths for retained local experiments."""

from pathlib import Path
from tempfile import mkdtemp

from coach.config import ROOT


def new_fps_run(label):
    folder = ROOT / 'state/experiments/fps'
    folder.mkdir(parents=True, exist_ok=True)
    return Path(mkdtemp(prefix=f'{label}-', dir=folder))


def is_fps_navigation_path(path, state):
    """Check a resolved path against both generations of the FPS store."""
    return any(path.is_relative_to((state / directory).resolve())
               for directory in ('experiments/fps', 'navigation-experiments'))
