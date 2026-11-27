"""Fit oversized AGX source by removing leading zeroes from tabulated decimals."""
import argparse
import ast
from copy import copy
from pathlib import Path
import re
from zipfile import ZipFile

SOURCE_LIMIT = 256 * 1024
TABLE_LINE_MINIMUM = 400
DECIMAL = re.compile(rb'(?<![\w.])0\.(?=\d)')


def fit(content, name, limit):
    original = content
    into = []
    remaining = len(content) - limit
    for line in content.splitlines(keepends=True):
        if remaining > 0 and len(line) >= TABLE_LINE_MINIMUM:
            line, saved = DECIMAL.subn(b'.', line, count=remaining)
            remaining -= saved
        into.append(line)
    content = b''.join(into)
    assert len(content) <= limit, (name, len(content), limit)
    assert ast.dump(ast.parse(original, filename=name)) == ast.dump(ast.parse(content, filename=name)), name
    compile(content, name, 'exec')
    return content


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--headroom', type=int, default=0)
    args = parser.parse_args()
    assert args.source.resolve() != args.output.resolve()
    source_size = 0
    with ZipFile(args.source) as origin, ZipFile(args.output, 'w') as bundle:
        assert len(origin.infolist()) <= 64
        for entry in origin.infolist():
            content = origin.read(entry)
            if entry.filename.endswith('.py') or entry.filename == 'design.json':
                before = len(content)
                if before > SOURCE_LIMIT:
                    content = fit(content, entry.filename, SOURCE_LIMIT - args.headroom)
                    print(entry.filename, before, '→', len(content))
                source_size += len(content)
            bundle.writestr(copy(entry), content)
    assert source_size <= 1024 * 1024
    assert args.output.stat().st_size <= 64 * 1024 * 1024
