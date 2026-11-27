"""Harness-owned objective assignments for fixed FPS mechanics fixtures."""
from contextlib import contextmanager
import hashlib
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from coach.strategies import render


BOOK = {
    "name": "fixed-mechanics-fixtures",
    "thesis": "Retain the admitted opening sites and equipment for fixed mechanics checks.",
    "default_site": "A",
    "expect_site": "A",
    "buy_style": "full_rifle",
    "utility": "flashbang",
    "post_plant": "hunt",
    "ct_setup": "mid",
    "execute_live_seconds": 12,
}
STRATEGY = render(BOOK).encode()
STRATEGY_SHA256 = hashlib.sha256(STRATEGY).hexdigest()


@contextmanager
def workspace(folder):
    """Apply the fixture plan to a temporary copy of the packaged implementation."""
    with TemporaryDirectory(prefix="fps-preservation-") as temporary:
        staged = Path(temporary) / "policy"
        shutil.copytree(folder, staged, ignore=shutil.ignore_patterns("__pycache__"))
        (staged / "strategy.py").write_bytes(STRATEGY)
        yield staged
