"""Local RSI loop for the two AGX competitions."""

from pathlib import Path

# Preserve coach.<module> imports and commands across the game directories.
_root = Path(__file__).resolve().parent.parent
__path__.extend(str(_root / game / 'coach') for game in ('fps', 'racing'))


def source_file(name: str) -> Path:
    """Find a coach source file for runners and evaluator fingerprints."""
    for directory in __path__:
        path = Path(directory) / name
        if path.is_file():
            return path
    raise FileNotFoundError(f'Coach source file not found: {name}')
