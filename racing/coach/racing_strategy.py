"""Racing experiment permissions and runtime-derived validation scope."""

import ast
import copy
import hashlib
import io
import json
import math
import re
from collections import Counter
from pathlib import Path
import textwrap
from zipfile import ZipFile

from coach import racing_coverage, racing_driver, racing_mac, racing_profiles, racing_workflow
from coach.config import ROOT
from coach.strategies import RACING_A, clamp, design_document

PARAMETERS = frozenset(RACING_A) - {'name', 'thesis'}
CONDITION_FIELDS = {*racing_workflow.CONTROL_FIELDS, 'stops'}
PROTECTED_METHODS = frozenset({
    '__init__', 'act', 'at', 'bounds', 'bracket', 'curvature', 'perceive', 'reset',
    'station_index', 'lookup_station', 'load_plan', 'load_mechanics',
})
PROTECTED_STATE = {
    'length', 'o', 'c', 'ctrl', 'p', 'mech', 'mechanics', 'station', 'ds', 's',
    'dt', 'wet', 'prev_fault', 'wet_race', 'compounds', 'last_lap', 'pit_stops',
    'road', 'tables', 'capabilities', 'left', 'right', 'x', 'y', 'nx', 'ny', 'reference_k',
}
FORBIDDEN_NAMES = {
    'exec', 'eval', 'compile', 'open', 'input', 'globals', 'locals', 'vars', '__import__',
    'setattr', 'delattr', 'breakpoint', 'getattr', 'builtins', 'sys', 'os',
    'pathlib', 'subprocess', 'inspect', 'importlib', 'socket', 'pickle',
    'load_plan', 'load_mechanics', 'STRATEGY', 'Driver', 'setflags', 'seterr',
}
ADAPTER = ROOT / 'racing/runtime/condition_policy.py'
ADAPTER_MARKER = '\n# COMP trusted condition policy\n'
LEGACY_ADAPTER_SHA256 = frozenset({
    '84dded6ef837bf3eaa253da4a1913908c65cbf73c457b6b35bc69e42e7647b3e',
    '48fd7747d5741554cb106694d2251b9ffceac559ec78efd7972a38074547f40f',
    'be856ba990d158e8935971d028c85d4b252286ac9476417aff084bc303c4af03',
})
MATRIX = tuple((track, weather) for track in racing_coverage.TRACKS for weather in racing_coverage.PROFILES)


def scope(track=None, weather=None):
    if track is not None and track not in racing_coverage.TRACKS:
        raise ValueError('Unknown experiment circuit')
    if weather is not None and weather not in racing_coverage.PROFILES:
        raise ValueError('Unknown experiment weather profile')
    return {'track': track, 'weather': weather}


def scope_cases(change_scope):
    return [(track, weather) for track, weather in MATRIX
            if change_scope['track'] in (None, track) and change_scope['weather'] in (None, weather)]


def available_methods(code):
    return sorted(name for name in racing_driver.methods(racing_driver.unpack(code)[1])
                  if name not in PROTECTED_METHODS and not name.startswith('_'))


def dispatcher(wrapper):
    base, marker, archived = wrapper.partition(ADAPTER_MARKER)
    source = ADAPTER.read_text()
    if not marker:
        # Older compacted packages lost the marker comment. Find the existing
        # adapter by its top-level binding before considering an append.
        roots = ast.parse(wrapper).body
        bindings = [node for node in roots if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == '_rsi_base_act'
            for targets in node.targets for target in ast.walk(targets))]
        if len(bindings) > 1:
            raise ValueError('Archived dispatcher contains multiple condition adapters')
        if bindings:
            lines = wrapper.splitlines(keepends=True)
            start = bindings[0].lineno - 1
            base, archived = ''.join(lines[:start]), ''.join(lines[start:])
    if marker or archived:
        compact = racing_driver.compact_source(archived)
        if archived == source or compact == racing_driver.compact_source(source):
            return wrapper
        if any(hashlib.sha256(text.encode()).hexdigest() in LEGACY_ADAPTER_SHA256 for text in (archived, compact)):
            return base.rstrip() + ADAPTER_MARKER + source
        raise ValueError('Archived weather adapter differs from the current trusted adapter')
    names = {node.name for node in ast.parse(base).body if isinstance(node, ast.FunctionDef)}
    if not {'_apply', 'init', 'act', 'select_track'} <= names:
        raise ValueError('This archived dispatcher requires an operator-reviewed weather adapter')
    return base.rstrip() + ADAPTER_MARKER + source


def compact_dispatcher(wrapper):
    base, marker, adapter = wrapper.partition(ADAPTER_MARKER)
    if not marker:
        return racing_driver.compact_source(wrapper)
    return racing_driver.compact_source(base).rstrip() + marker + racing_driver.compact_source(adapter)


def _written_attribute(node):
    while isinstance(node, (ast.Attribute, ast.Subscript)):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == 'self':
            return node.attr
        node = node.value
    return None


def _validate_body(node, previous):
    aliases = set()
    for item in ast.walk(node):
        if isinstance(item, ast.Assign):
            for target in item.targets:
                if isinstance(target, ast.Name) and (_written_attribute(item.value) in PROTECTED_STATE
                                                     or isinstance(item.value, ast.Name) and item.value.id in aliases):
                    aliases.add(target.id)

    def protected(expression):
        if _written_attribute(expression) in PROTECTED_STATE:
            return True
        while isinstance(expression, (ast.Attribute, ast.Subscript)):
            expression = expression.value
        return isinstance(expression, ast.Name) and expression.id in aliases

    inherited = Counter(ast.dump(item) for item in ast.walk(previous))
    for item in ast.walk(node):
        fingerprint = ast.dump(item)
        if inherited[fingerprint]:
            inherited[fingerprint] -= 1
            continue
        if isinstance(item, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.ClassDef, ast.AsyncFunctionDef)):
            raise ValueError('Strategy method cannot import modules or change global/class state')
        if isinstance(item, ast.Name) and (item.id in FORBIDDEN_NAMES or item.id.startswith('__')):
            raise ValueError(f'Protected dependency in strategy method: {item.id} '
                             f'({node.name}, line {item.lineno})')
        if isinstance(item, ast.Attribute) and (item.attr.startswith(('__', '_rsi_')) or
                item.attr in {'load', 'save', 'dump', 'dumps', 'fromfile', 'tofile', 'memmap', 'ctypeslib', 'lib', 'f2py'}):
            raise ValueError(f'Protected attribute in strategy method: {item.attr} '
                             f'({node.name}, line {item.lineno})')
        if isinstance(item, (ast.Attribute, ast.Subscript)) and isinstance(item.ctx, (ast.Store, ast.Del)):
            if protected(item) or _written_attribute(item) in PROTECTED_METHODS:
                raise ValueError('Strategy method writes protected vehicle or track state')
        if isinstance(item, ast.Call) and isinstance(item.func, ast.Name) and item.func.id in FORBIDDEN_NAMES:
            raise ValueError(f'Strategy method calls an unsupported dependency: {item.func.id} '
                             f'({node.name}, line {item.lineno}). Use only permitted dependencies.')
        if isinstance(item, ast.Call) and isinstance(item.func, ast.Attribute):
            if item.func.attr in {'update', 'pop', 'popitem', 'clear', 'setdefault', 'fill', 'resize', 'sort', 'put', 'itemset'}:
                if protected(item.func.value):
                    raise ValueError('Strategy method mutates protected vehicle or track state')
            if isinstance(item.func.value, ast.Name) and item.func.value.id == 'self' and item.func.attr in PROTECTED_METHODS - {'at', 'bounds', 'bracket', 'curvature', 'station_index', 'lookup_station'}:
                raise ValueError('Strategy method calls a protected lifecycle function')


def _without_docstring(nodes):
    if nodes and isinstance(nodes[0], ast.Expr) and isinstance(nodes[0].value, ast.Constant) and isinstance(nodes[0].value.value, str):
        return nodes[1:]
    return nodes


def _statement_dump(nodes):
    return [ast.dump(node) for node in _without_docstring(nodes)]


def _guard(change_scope, *, launch=False):
    clauses = []
    if change_scope['track']:
        clauses.append(f'self._rsi_track == {change_scope["track"]!r}')
    if change_scope['weather']:
        clauses.append(f'self._rsi_weather_profile == {change_scope["weather"]!r}')
    if launch:
        clauses.append('self._rsi_launch')
    # Methods used before the first observation must keep their old behavior.
    return "hasattr(self, '_rsi_track') and " + ' and '.join(clauses)


def scoped_branches(node):
    """Separate harness-generated condition branches from the editable shared fallback."""
    branches = []
    body = node.body
    while len(body) == 1 and isinstance(body[0], ast.If):
        branch = body[0]
        if not ast.unparse(branch.test).startswith("hasattr(self, '_rsi_track') and "):
            break
        branches.append(branch)
        body = branch.orelse
    return branches, body


def _parameters(original, parameters, change_scope):
    if not isinstance(parameters, dict):
        raise ValueError('Expected a parameter object')
    if not parameters:
        return copy.deepcopy(original)
    track, weather = change_scope.values()
    allowed = CONDITION_FIELDS if track or weather else PARAMETERS
    if set(parameters) - allowed:
        raise ValueError('Unknown parameters or a sealed car change with a live condition scope')
    if any(type(value) not in (int, float) or not math.isfinite(value)
           for key, value in parameters.items() if key not in {'stops', 'start_compound'}):
        raise ValueError('Numeric strategy parameters must be finite')
    if 'stops' in parameters:
        stops = parameters['stops']
        if (not isinstance(stops, list) or len(stops) != 1 or not isinstance(stops[0], dict)
                or set(stops[0]) - {'lap', 'compound', 'request_ahead_m'}):
            raise ValueError('Supply one dry stop using the standard strategy fields')
    result = copy.deepcopy(original)
    resolved = {**RACING_A, **original, **(original.get('map_profiles') or {}).get(track, {})}
    if weather:
        profiles = original.get('weather_profiles') or {}
        resolved.update(profiles.get(weather, {}))
        if track:
            resolved.update(profiles.get(f'{track}:{weather}', {}))
    normalized = clamp('racing', parameters, resolved)
    if 'start_compound' in parameters and 'stops' not in parameters and any(
            stop.get('compound') == normalized['start_compound'] for stop in resolved['stops']):
        raise ValueError('A new starting compound requires an explicit compatible stop')
    values = {key: normalized[key] for key in parameters}
    if values == {key: resolved.get(key) for key in values}:
        return result
    if weather:
        key = f'{track}:{weather}' if track else weather
        result.setdefault('weather_profiles', {}).setdefault(key, {}).update(values)
    elif track:
        result.setdefault('map_profiles', {}).setdefault(track, {}).update(values)
    else:
        result.update(values)
    return result


def extensions(code, plan):
    """Validate declared strategy names before composing any source."""
    wrapper, source = racing_driver.unpack(code)
    modules, _ = racing_driver.package_support(code)
    used = {node.id for text in (wrapper, source, *modules.values())
            for node in ast.walk(ast.parse(text)) if isinstance(node, ast.Name)}
    used.update(racing_driver.methods(source))
    for key in ('helpers', 'modules'):
        names = plan.get(key, [])
        if not isinstance(names, list) or any(not isinstance(name, str) or
                not re.fullmatch(r'rsi_[a-z][a-z0-9_]{0,47}', name) or name in used or
                f'{name}.py' in modules for name in names):
            raise ValueError(f'{key} must declare fresh rsi_ strategy names')
        used.update(names)
    return {key: list(dict.fromkeys(plan.get(key, []))) for key in ('helpers', 'modules')}


def _extension_function(node, *, method=False):
    if (not isinstance(node, ast.FunctionDef) or node.name.startswith('_') or node.decorator_list
            or node.returns is not None or any(isinstance(item, ast.arg) and item.annotation is not None
                                               for item in ast.walk(node.args))):
        raise ValueError('Strategy extensions must contain plain function definitions')
    args = node.args.posonlyargs + node.args.args
    if method and (not args or args[0].arg != 'self'):
        raise ValueError('New Driver helper methods need self as their first argument')
    for value in node.args.defaults + node.args.kw_defaults:
        if value is not None:
            ast.literal_eval(value)
    _validate_body(node, ast.Pass())


def _exact_mapping(artifact, key, names, message, *, source=False):
    """Report the exact contract violation; never invent or drop a source edit."""
    raw = artifact.get(key)
    # Historically empty lists were accepted for unused extension fields.
    supplied = {} if raw is None or raw == [] else raw
    if not isinstance(supplied, dict):
        raise ValueError(f'{message}: {key} must be an object keyed by {sorted(names)}; '
                         f'received {type(supplied).__name__}')
    expected, actual = set(names), set(supplied)
    if actual != expected:
        raise ValueError(f'{message}: {key} missing={sorted(expected - actual)}, '
                         f'unexpected={sorted(actual - expected)}')
    if source:
        for name, value in supplied.items():
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f'{key}.{name} must contain nonempty Python source')
    return supplied


def validate_artifact(plan, artifact):
    """Cheap exact-key preflight before parsing or composing candidate source."""
    if not isinstance(artifact, dict):
        raise ValueError('Implementation must return one JSON object')
    return {
        'methods': _exact_mapping(artifact, 'methods', plan.get('methods') or [],
                                  'Implementation must supply exactly the planned methods', source=True),
        'parameters': _exact_mapping(artifact, 'parameters', plan.get('parameters') or [],
                                     'Implementation must supply exactly the planned parameters'),
        **{key: _exact_mapping(artifact, key, plan.get(key) or [],
                               'Implementation must supply exactly the declared strategy extensions', source=True)
           for key in ('helpers', 'modules')},
    }


def _apply_extensions(parent, source, plan, artifact):
    declared = extensions(parent['code'], plan)
    modules, pace_imports = racing_driver.package_support(parent['code'])
    supplied = {key: _exact_mapping(artifact, key, names,
                'Implementation must supply exactly the declared strategy extensions', source=True)
                for key, names in declared.items()}
    if not any(declared.values()):
        return source, modules, pace_imports
    edits = list((artifact.get('methods') or {}).values())
    refs = {part.id if isinstance(part, ast.Name) else part.attr
            for text in (*edits, *(value for rows in supplied.values() for value in rows.values()))
            if isinstance(text, str) for part in ast.walk(ast.parse(textwrap.dedent(text)))
            if isinstance(part, (ast.Name, ast.Attribute))}
    for name, text in supplied['modules'].items():
        parts = ast.parse(textwrap.dedent(text)).body
        if not parts or name not in refs or len({getattr(part, 'name', None) for part in parts}) != len(parts):
            raise ValueError(f'Strategy module {name} needs referenced, distinct functions')
        for part in parts:
            _extension_function(part)
        # Only the packager supplies dependencies and imports the isolated module.
        modules[f'{name}.py'] = 'import math\nimport numpy as np\n\n' + '\n\n'.join(map(ast.unparse, parts)) + '\n'
    if supplied['helpers']:
        tree = ast.parse(source)
        driver = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'Driver')
        lines = source.splitlines(keepends=True)
        indent = racing_driver.indentation(lines[driver.body[0].lineno - 1])
        helpers = []
        for name, text in supplied['helpers'].items():
            parts = ast.parse(textwrap.dedent(text)).body
            if len(parts) != 1 or getattr(parts[0], 'name', None) != name or name not in refs:
                raise ValueError(f'Expected one referenced Driver helper named {name}')
            _extension_function(parts[0], method=True)
            helpers.append(textwrap.indent(ast.unparse(parts[0]), indent))
        lines[driver.end_lineno:driver.end_lineno] = ['\n' + '\n\n'.join(helpers) + '\n']
        source = ''.join(lines)
    imports = ''.join(f'import {name}\n' for name in declared['modules'])
    if imports:
        lines = source.splitlines(keepends=True)
        tree = ast.parse(source)
        header = next((node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'Driver'))
        lines[header.lineno-1:header.lineno-1] = [imports + '\n']
        source = ''.join(lines)
    return source, modules, pace_imports


def apply(parent, plan, artifact):
    """Construct exactly the planned methods and parameters from the archived parent."""
    wrapper, source = racing_driver.unpack(parent['code'])
    change_scope = scope(plan.get('track'), plan.get('weather'))
    launch = plan.get('measure') == 'launch'
    scoped = any(change_scope.values()) or launch
    requested = plan.get('methods') or []
    if scoped and 'plan_energy_windows' in requested:
        raise ValueError('Constructor-only energy planning needs a shared scope')
    mappings = validate_artifact(plan, artifact)
    edits = mappings['methods']
    source, modules, pace_imports = _apply_extensions(parent, source, plan, artifact)
    old = racing_driver.methods(source)
    for name, replacement in edits.items():
        if name not in available_methods(parent['code']):
            raise ValueError(f'Driver.{name} is protected or unavailable')
        if not isinstance(replacement, str):
            raise ValueError('A replacement needs complete method source')
        nodes = ast.parse(textwrap.dedent(replacement)).body
        if len(nodes) != 1 or not isinstance(nodes[0], ast.FunctionDef) or nodes[0].name != name:
            raise ValueError(f'Expected one complete Driver.{name} definition')
        node = nodes[0]
        branches, previous = ([], old[name].body) if scoped else scoped_branches(old[name])
        _validate_body(node, old[name])
        if _statement_dump(node.body) == _statement_dump(previous):
            raise ValueError(f'Driver.{name} did not change')
        # replace_method enforces the calling convention and symbol contract.
        try:
            racing_driver.replace_method(source, name, replacement)
        except (ValueError, RuntimeError) as exc:
            raise ValueError(f'Driver.{name}: {exc}') from exc
        if scoped:
            node.body = [ast.If(test=ast.parse(_guard(change_scope, launch=launch), mode='eval').body,
                              body=node.body, orelse=old[name].body)]
            replacement = ast.unparse(ast.fix_missing_locations(node))
        elif branches:
            for branch in reversed(branches):
                node.body = [ast.If(test=branch.test, body=branch.body, orelse=node.body)]
            replacement = ast.unparse(ast.fix_missing_locations(node))
        source = racing_driver.replace_method(source, name, replacement)
    parameters = mappings['parameters']
    book = _parameters(parent['strategy'], parameters, change_scope)
    if launch and parameters:
        raise ValueError('Launch-only coverage requires launch-scoped methods')
    if (edits and scoped) or (change_scope['weather'] and parameters):
        wrapper = dispatcher(wrapper)
    if book == parent['strategy'] and source == racing_driver.unpack(parent['code'])[1]:
        raise ValueError('The proposed strategies have the same effective source and parameters')
    code = racing_driver.snapshot(wrapper, source, racing_profiles.profiles(parent['code']),
                                  modules=modules, pace_imports=pace_imports,
                                  extra_weights=racing_driver.package_extra_weights(parent['code']))
    candidate = {'strategy': book, 'code': code}
    raw_name = artifact.get('name')
    base = raw_name.strip()[:48] if isinstance(raw_name, str) else ''
    parent_name = (parent['strategy'].get('name') or '').strip().casefold()
    if not base:
        digest = functional_identity(candidate)
        name = f'Racing {digest[:16]}'
        if name.casefold() == parent_name:
            name = f'Racing {digest[:24]}'
    elif base.casefold() == parent_name:
        digest = functional_identity(candidate)
        name = f'{base[:39]}-{digest[:8]}'
        if name.casefold() == parent_name:
            name = f'Racing {digest[:16]}'
    else:
        name = base
    book.update(name=name, thesis=plan['hypothesis'][:600])
    return candidate


def package_changes(parent_blob, candidate_blob, parent, candidate, plan, artifact):
    """Repeat source construction at the release boundary and compare every ZIP member."""
    steps = artifact.get('integration_steps')
    expected = integrate(parent, steps, artifact['name']) if steps else apply(parent, plan, artifact)
    if expected != {k: candidate[k] for k in ('strategy', 'code')}:
        raise ValueError('Candidate source or strategy differs from its authorized experiment')
    with ZipFile(io.BytesIO(parent_blob)) as before, ZipFile(io.BytesIO(candidate_blob)) as after:
        files = before.namelist(), after.namelist()
        if len(set(files[0])) != len(files[0]) or len(set(files[1])) != len(files[1]):
            raise ValueError('Duplicate package entries')
        allowed = {'agent.py', 'formula_driver.py', 'strategy.py', 'design.json'}
        if 'formula_pace.py' not in racing_driver.package_support(parent['code'])[0]:
            allowed.add('formula_pace.py')
        new_modules = {f'{name}.py' for row in (steps or [{'plan': plan}]) for name in row['plan'].get('modules', [])}
        expected_modules = racing_driver.package_support(expected['code'])[0]
        for name in new_modules:
            if name in files[0] or name not in files[1] or after.read(name) != expected_modules[name].encode():
                raise ValueError(f'Strategy module {name} differs from its authorized source')
        allowed.update(new_modules)
        for name in sorted(set(files[0]) | set(files[1])):
            if name not in allowed and (name not in files[0] or name not in files[1] or before.read(name) != after.read(name)):
                raise ValueError(f'Protected package member changed: {name}')
        old_design, new_design = (json.loads(bundle.read('design.json')) for bundle in (before, after))
        if old_design != new_design:
            modified_parameters = set(artifact.get('parameters') or {})
            for step in steps or []:
                modified_parameters.update(step['plan']['parameters'])
            if not (modified_parameters - CONDITION_FIELDS):
                raise ValueError('Unexpected sealed car design change')
            if design_document(old_design, candidate['strategy']) != new_design:
                raise ValueError('Protected sealed design fields changed')
    changes = racing_mac.changes(candidate, parent)
    added_modules = set(racing_driver.package_support(candidate['code'])[0]) - set(racing_driver.package_support(parent['code'])[0])
    return [name for name in changes if name != 'dispatcher'] + sorted(added_modules)


def repair_changes(parent_blob, candidate_blob):
    with ZipFile(io.BytesIO(parent_blob)) as before, ZipFile(io.BytesIO(candidate_blob)) as after:
        old, new = set(before.namelist()), set(after.namelist())
        changes = sorted((old ^ new) | {name for name in old & new if before.read(name) != after.read(name)})
    if not set(changes) - {'strategy.py'}:
        raise ValueError('Foundation repair needs a reproducible package change')
    return changes


def integrate(parent, steps, name):
    """Reapply independent, confirmed patches in order over their common ancestor."""
    candidate = parent
    methods = set()
    parameters = set()
    for step in steps:
        plan, artifact = step['plan'], step['artifact']
        method_edits = set(plan['methods'])
        slots = {(plan.get('track'), plan.get('weather'), key) for key in plan['parameters']}
        if methods & method_edits or parameters & slots:
            raise ValueError('Integrated experiments edit the same method or parameter slot')
        if any(key == prior_key and (track is None or prior_track is None or track == prior_track)
               and (weather is None or prior_weather is None or weather == prior_weather)
               for track, weather, key in slots for prior_track, prior_weather, prior_key in parameters):
            raise ValueError('Integrated parameter scopes overlap')
        methods.update(method_edits)
        parameters.update(slots)
        candidate = apply(candidate, plan, artifact)
    return {**candidate, 'strategy': {**candidate['strategy'], 'name': name,
                                    'thesis': 'Combine independently confirmed strategy changes.'}}


def functional_identity(candidate, *, legacy=False):
    """Ignore prose, comments and source formatting when checking repeated experiments."""
    wrapper, driver = racing_driver.unpack(candidate['code'])
    def source_key(source):
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                node.body = _without_docstring(node.body)
        return ast.dump(tree)

    book = {key: value for key, value in candidate['strategy'].items() if key not in ('name', 'thesis')}
    parts = [ast.dump(ast.parse(wrapper)), source_key(driver), book]
    if not legacy:
        modules, pace_imports = racing_driver.package_support(candidate['code'])
        if modules or pace_imports:
            parts.append([{name: source_key(body) for name, body in modules.items()}, pace_imports])
        extra_weights = racing_driver.package_extra_weights(candidate['code'])
        if extra_weights:
            parts.append({name: hashlib.sha256(data).hexdigest() for name, data in sorted(extra_weights.items())})
    key = json.dumps(parts, sort_keys=True)
    return hashlib.sha256(key.encode()).hexdigest()
