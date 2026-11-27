"""Optional source coverage on an isolated repeat of a rejected utility experiment."""
import ast
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import types


MAX_SITES = 12
MAX_CASES = 12
CASE_FIELDS = ('name', 'side', 'objective_context', 'inventory_available', 'requires_purchase',
               'objective_checkpoints', 'arrived', 'elapsed_s', 'path_m', 'purchase_requests', 'purchases',
               'purchased_by_kind', 'primes', 'releases', 'released_by_kind', 'detonations', 'rejected_requests',
               'timeline', 'protected_progress_m', 'protected_task_s', 'protected_role_s',
               'unprotected_exposure_s', 'advantaged_contacts', 'self_blind_s', 'teammate_flash_events', 'errors')


def _tags(node):
    values = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            values.add(child.id.lower())
        elif isinstance(child, ast.Constant) and isinstance(child.value, str):
            values.add(child.value.lower())
    return values


def _sites(tree):
    """Choose action writes, then their controlling conditions and lifecycle guards."""
    ranked = {}
    def record(rank, owner, stmt):
        ranked[stmt] = min(ranked.get(stmt, (rank, owner)), (rank, owner))

    for function in tree.body:
        if not isinstance(function, ast.FunctionDef):
            continue
        parents = {child: node for node in ast.walk(function) for child in ast.iter_child_nodes(node)}
        for stmt in ast.walk(function):
            if isinstance(stmt, ast.If):
                tags = _tags(stmt.test)
                if any(word.startswith(('smoke', 'flash', 'throw', 'utility')) for word in tags):
                    record(2, function.name, stmt)
            elif isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.Return)):
                tags = _tags(stmt)
                if 'throw_state' in tags or 'buy' in tags and tags & {'flashbang', 'smokegrenade'}:
                    record(0, function.name, stmt)
                    nearest = parents.get(stmt)
                    while nearest is not None and not isinstance(nearest, ast.If):
                        nearest = parents.get(nearest)
                    if nearest is not None:
                        record(1, function.name, nearest)
    chosen = sorted(ranked, key=lambda n: (ranked[n][0], n.lineno, n.col_offset))[:MAX_SITES]
    return [(n, ranked[n][1]) for n in sorted(chosen, key=lambda n: (n.lineno, n.col_offset))]


def _instrument(source):
    tree = ast.parse(source)
    sites = _sites(tree)
    # A new global has no data or observation return value and cannot shadow
    # anything referenced in the submitted implementation.
    name = '_agx_coverage_hit'
    while name in source:
        name += '_'
    by_node = {node: i for i, (node, _) in enumerate(sites)}
    class Insert(ast.NodeTransformer):
        def visit(self, node):
            self.generic_visit(node)
            index = by_node.get(node)
            if index is None:
                return node
            def hit(taken):
                call = ast.Call(ast.Name(name, ast.Load()), [ast.Constant(index), ast.Constant(taken)], [])
                return ast.copy_location(ast.Expr(call), node)
            if isinstance(node, ast.If):
                node.body.insert(0, hit(True))
            return [hit(False), node]
    Insert().visit(tree)
    ast.fix_missing_locations(tree)
    locations = [{'line': n.lineno, 'function': owner, 'kind': 'if' if isinstance(n, ast.If) else 'statement'}
                 for n, owner in sites]
    return compile(tree, 'agent.py', 'exec'), name, locations


def _measure(folder, expected):
    from coach.fps_entry_sim import _run
    from coach.gate_fps import monitor_empty_errors

    source = (folder/'agent.py').read_text()
    executable, hook, sites = _instrument(source)
    result = {'schema': 1, 'source_sha256': hashlib.sha256(source.encode()).hexdigest(),
              'strategy_sha256': hashlib.sha256((folder/'strategy.py').read_bytes()).hexdigest(), 'sites': sites}
    if not sites:
        return {**result, 'status': 'no_matching_statements'}
    def hit(index, taken):
        counts[index][int(taken)] += 1

    sys.path.insert(0, str(folder))
    module = types.ModuleType('coverage_candidate')
    module.__file__ = str(folder/'agent.py')
    module.__dict__[hook] = hit
    counts = [[0, 0] for _ in sites]
    exec(executable, module.__dict__)
    monitor_empty_errors(module)
    rows = []
    for case in expected[:MAX_CASES]:
        match = re.fullmatch(r'entry-([0-9]+)', case.get('name', ''))
        if not match or int(match[1]) >= MAX_CASES:
            continue
        counts = [[0, 0] for _ in sites]
        measured = _run(module, int(match[1]))
        if any(measured.get(key) != case[key] for key in CASE_FIELDS if key in case):
            rows.append({'name': case['name'], 'status': 'outcome_mismatch'})
            continue
        rows.append({'name': case['name'], 'role': measured.get('objective_context'), 'counts': [
            [reached, entered if site['kind'] == 'if' else None] for site, (reached, entered) in zip(sites, counts)]})
    return {**result, 'status': 'measured' if any('counts' in r for r in rows) else 'unavailable',
            'cases': rows, 'meaning': 'Counts follow site order: [statement reached, if body entered]. Independent diagnostic rerun on primary cases only.'}


def attach(result, code, book, plan):
    """Enrich a failed, explicitly selected utility job without influencing its verdict."""
    comparison = result.get('utility_comparison') or {}
    measurement = (plan or {}).get('measurement') or {}
    rows = ((result.get('utility_entry') or {}).get('candidate') or {}).get('cases') or []
    if (result.get('ok') or measurement.get('id') != 'utility:protected_entries' or comparison.get('gain')
            or not rows or any(r.get('errors') for r in rows) or comparison.get('source_coverage')):
        return result
    from coach.strategies import render
    digest = hashlib.sha256(code.encode()).hexdigest()
    strategy = render(book)
    strategy_digest = hashlib.sha256(strategy.encode()).hexdigest()
    try:
        with tempfile.TemporaryDirectory(prefix='fps-utility-coverage-') as directory:
            root = Path(directory)
            from coach.bundle import write_fps_candidate
            write_fps_candidate(root,code,book)
            expected = [{k: r[k] for k in CASE_FIELDS if k in r} for r in rows[:MAX_CASES]]
            (root/'expected.json').write_text(json.dumps(expected))
            worker = subprocess.run([sys.executable, '-I', str(Path(__file__).resolve())],
                                    cwd=root, check=True, capture_output=True, text=True, timeout=8)
            coverage = json.loads(worker.stdout.splitlines()[-1])
            if coverage.get('source_sha256') != digest or coverage.get('strategy_sha256') != strategy_digest:
                raise ValueError('source identity mismatch')
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        coverage = {'schema': 1, 'status': 'unavailable', 'source_sha256': digest, 'strategy_sha256': strategy_digest}
    return {**result, 'utility_comparison': {**comparison, 'source_coverage': coverage}}


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    folder = Path.cwd()
    with open(os.devnull, 'w') as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        measured = _measure(folder, json.loads((folder/'expected.json').read_text()))
    print(json.dumps(measured))
