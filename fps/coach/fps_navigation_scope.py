"""Protected navigation and peek source shared by ordinary FPS experiments."""

import ast
from collections import defaultdict

from coach.fps_context import behavior_tree


FUNCTIONS = frozenset({
    'clip', 'wrap', 'dist2', 'dist3', 'build_nav', 'find_nearest_node', '_hint_pathfind',
    '_checked_pathfind', '_search_checked_path', '_hint_segment_clear', 'pathfind',
    'steer_to', 'escape_action', 'recover_navigation', '_NavRoute',
    'opposition_entry', 'corner_ahead', 'jiggle_peek', '_peek_zone_look', '_side_peek_look',
    '_side_opening', '_nav_remaining', '_nav_record', '_hybrid_travel', '_warm_navigation',
})
IMPORTS = frozenset({'math', 'process_time', '_SharedGeometry', 'Geometry', 'PlanningPending', 'NavML', 'weapon_speed'})
MIXED_CALLBACKS = frozenset({'init', 'reset_round', '_act', 'act'})
RESET_KEYS = frozenset({'round', 'map', 'nodes', 'by_id', 'adj', 'weights_dir', 'goal', 'route',
                       'peek', 'peek_done', 'peeked', 'blocked_edges', 'blocked_waypoints', 'escape_until'})
ROUTE_LOCALS = frozenset({'goal_key', 'route', 'geometry', 'next_point', 'corner_distance', 'corner_approach', 'corner_near', 'peeking'})
ROUTE_CALLS = frozenset({'pathfind', '_nav_route', 'jiggle_peek', '_peek_zone_look', '_side_peek_look'})
CALLBACK_DISPATCH = frozenset({'_act', '_warm_navigation', '_hybrid_travel', '_nav_record'})
CALLBACK_STATE = frozenset({'nav_corner_approach', 'nav_leg', 'nav_search_deadline'})


def _key(node):
    return ast.dump(node, include_attributes=False)


def _statement(source):
    return _key(ast.parse(source).body[0])


# Runtime hardening changed budget setup and how a received map survives a
# callback retry. Compare the two reviewed forms alike while retaining their
# writes/calls as mandatory parts of the protected decision path.
BASE_BUDGET = 'geometry.begin_budget(NAV_PLANNING_SECONDS, token=MEM.get("nav_frame_token"))'
HARDENED_BUDGET = _statement("geometry.begin_budget(_navigation_allowance(geometry, MEM.get('nav_phase')), token=MEM.get('nav_frame_token'))")
BASE_MAP = _statement("MEM['nodes'], MEM['by_id'], MEM['adj'] = build_nav(observation['map'])")
HARDENED_MAP = _statement("MEM['nodes'], MEM['by_id'], MEM['adj'] = build_nav(MEM['map'])")
BASE_DEADLINE = _statement("MEM['side_peek_deadline'] = process_time() + .020")
HARDENED_DEADLINE = _statement("MEM['side_peek_deadline'] = started + NAV_OPTIONAL_CPU_SECONDS")
SEARCH_DEADLINE_CLEANUP = _statement("MEM.pop('nav_search_deadline', None)")
DEFAULT_OPTIONAL_BUDGET = _statement('NAV_OPTIONAL_CPU_SECONDS = .020')
MEMORY_INIT = frozenset({_statement('MEM.clear()'), _statement('Geometry.preload(context.get("weights_dir") or ".")')})
SAME_ROUND = _statement("if MEM.get('round') == index: return")
NO_CHECKED_ROUTE = _key(ast.parse('not route and geometry and geometry.ready and not planting and not defusing', mode='eval').body)


def _named_targets(node):
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
        targets = (node.target,)
    else:
        return set()
    return {target.id for expression in targets for target in ast.walk(expression)
            if isinstance(target, ast.Name) and isinstance(target.ctx, ast.Store)}


def _call_name(call):
    return call.func.id if isinstance(call.func, ast.Name) else None


def _calls(node, names):
    return any(isinstance(item, ast.Call) and _call_name(item) in names for item in ast.walk(node))


def _state_writes(node):
    return {item.slice.value for item in ast.walk(node) if isinstance(item, ast.Subscript)
            and isinstance(item.ctx, ast.Store) and isinstance(item.value, ast.Name) and item.value.id == 'MEM'
            and isinstance(item.slice, ast.Constant) and isinstance(item.slice.value, str)}


def _memory_body(function):
    for statement in function.body:
        keys = _state_writes(statement)
        protected = keys & RESET_KEYS or any(key.startswith(('nav_', 'side_peek')) for key in keys)
        key = _key(statement)
        if (protected or key in MEMORY_INIT or function.name == 'reset_round'
                and (key == SAME_ROUND or 'index' in _named_targets(statement))):
            yield key


def _controller_wiring(function):
    for branch in function.body:
        if not isinstance(branch, ast.If):
            continue
        if _calls(branch, {'pathfind', '_nav_route'}):
            yield _key(branch.test)
            for statement in branch.body:
                if (ROUTE_LOCALS & _named_targets(statement) or _calls(statement, ROUTE_CALLS)
                        or 'nav_leg' in _state_writes(statement)
                        or isinstance(statement, ast.If) and _key(statement.test) == NO_CHECKED_ROUTE):
                    yield _key(statement)
        elif _calls(branch, {'escape_action', 'recover_navigation'}) or {'goal', 'route', 'side_peek'} <= _state_writes(branch):
            yield _key(branch)


def _callback_wiring(function):
    statements = sorted((node for node in ast.walk(function) if isinstance(node, ast.stmt)),
                        key=lambda node: (node.lineno, node.col_offset))
    for statement in statements:
        if not isinstance(statement, (ast.Expr, ast.Assign)):
            continue
        if (CALLBACK_STATE & _state_writes(statement) or _key(statement) == SEARCH_DEADLINE_CLEANUP or
                isinstance(statement.value, ast.Call) and _call_name(statement.value) in CALLBACK_DISPATCH):
            yield _key(statement)
        elif 'side_peek_deadline' in _state_writes(statement):
            key = _key(statement)
            yield BASE_DEADLINE if key == HARDENED_DEADLINE else key


def _walk_wiring(function):
    """Record crossing checks, their local effect and the guards that can bypass them."""
    parents = {child: parent for parent in ast.walk(function) for child in ast.iter_child_nodes(parent)}
    for call in ast.walk(function):
        name = _call_name(call) if isinstance(call, ast.Call) else None
        if not name or not name.startswith('_nav_') or name in {'_nav_remaining', '_nav_record'}:
            continue
        current = call
        statement = None
        guards = []
        while (parent := parents.get(current)) is not function:
            if isinstance(parent, (ast.If, ast.While)):
                branch = 'body' if current in parent.body else 'else' if current in parent.orelse else 'test'
                guards.append((branch, _key(parent.test)))
            if statement is None and isinstance(parent, ast.stmt):
                statement = parent
            current = parent
        yield _key(statement or call), tuple(reversed(guards))


def protects_function(name):
    return name in FUNCTIONS or name.startswith('_nav_')


def _protected_name(name):
    return (protects_function(name) or name in IMPORTS or name in {'PEEK', 'PEEK_LOOKAHEAD'}
            or name.startswith('NAV_') and name != 'NAV_MESH_PLANNING_SECONDS')


def _scope(source):
    scope = defaultdict(list)
    legacy_clock = False
    for node in behavior_tree(source).body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                name = alias.asname or alias.name.split('.')[0]
                if _protected_name(name) or name in MIXED_CALLBACKS:
                    scope[name].append((getattr(node, 'module', None), getattr(node, 'level', 0), _key(alias)))
        elif isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name == 'build_nav':
                node.body = [ast.parse(BASE_BUDGET).body[0] if _key(statement) == HARDENED_BUDGET else statement
                             for statement in node.body]
            if _protected_name(node.name) or node.name in MIXED_CALLBACKS and isinstance(node, ast.ClassDef):
                scope[node.name].append(_key(node))
            if node.name in MIXED_CALLBACKS:
                wiring = tuple(_walk_wiring(node))
                if wiring:
                    scope[node.name + ' walk eligibility'].append(wiring)
            if node.name in {'init', 'reset_round'}:
                scope[node.name + ' navigation state'].append(tuple(_memory_body(node)))
            elif node.name == '_act':
                scope['_act navigation and peek'].append(tuple(_controller_wiring(node)))
                maps = [_key(statement) for statement in ast.walk(node) if isinstance(statement, ast.Assign)
                        and isinstance(statement.value, ast.Call) and _call_name(statement.value) == 'build_nav']
                scope['_act map binding'].append(tuple(BASE_MAP if key == HARDENED_MAP else key for key in maps))
            elif node.name == 'act':
                scope['act navigation and peek'].append(tuple(_callback_wiring(node)))
                legacy_clock = any(_key(statement) == BASE_DEADLINE for statement in node.body)
        else:
            for name in _named_targets(node):
                if _protected_name(name) or name in MIXED_CALLBACKS:
                    scope[name].append(_key(node))
    if legacy_clock:
        scope.setdefault('NAV_OPTIONAL_CPU_SECONDS', [DEFAULT_OPTIONAL_BUDGET])
    return scope


def changes(reference, candidate):
    """Return protected definitions and call sites changed by a source draft."""
    try:
        before = _scope(reference)
        after = _scope(candidate)
    except (SyntaxError, TypeError, ValueError):
        return ['unparseable FPS source']
    return sorted(label for label in before.keys() | after.keys() if before.get(label) != after.get(label))
