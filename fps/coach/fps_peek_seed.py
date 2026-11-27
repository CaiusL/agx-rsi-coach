"""Carry the checked peek change onto compatible FPS generation sources."""

from pathlib import Path


PATCH = Path(__file__).with_suffix('.patch')


def generation_base(source):
    """Apply the reviewed exact edits, or leave the existing source alone."""
    from coach.loop import apply_code_edits
    from coach.omlx import OmlxError

    edits = []
    for line in PATCH.read_text().splitlines(keepends=True)[2:]:
        if line.startswith('@@ '):
            edits.append({'old': '', 'new': ''})
            continue
        if line.startswith((' ', '-')):
            edits[-1]['old'] += line[1:]
        if line.startswith((' ', '+')):
            edits[-1]['new'] += line[1:]
    if 'NAV_OPTIONAL_CPU_SECONDS = ' not in source:
        # The older navigator has no shared callback clock. Start the same
        # bounded allowance when it initializes its per-decision state.
        for edit in edits:
            edit['new'] = edit['new'].replace('started + NAV_OPTIONAL_CPU_SECONDS', 'process_time() + .020')
    if 'from time import process_time\n' not in source:
        edits.append({'old': 'import math\n', 'new': 'import math\nfrom time import process_time\n'})
    try:
        return apply_code_edits(source, {'edits': edits})
    except (OmlxError, SyntaxError):
        return None
