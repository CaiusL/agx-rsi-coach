"""Generate one bounded source edit for a measured full-distance racing case."""

import ast
from collections import Counter
import hashlib
import json
import re

from coach import racing_driver, racing_workflow, training
from coach.omlx import OmlxError, chat_json


INCIDENT_METHODS = ('steering', 'longitudinal_guard', 'trajectory_acceleration', 'prepare_pace')
DISTANCE_METHODS = ('open_road_speed', 'straight_attack', 'budget_deployment', 'trajectory_acceleration')
CONTROLS = ('steer', 'throttle', 'brake', 'gear', 'aero_mode', 'ers_mode')
UNPRODUCTIVE = {'regression', 'older_comparison', 'corner_no_control_effect', 'corner_not_improved', 'coverage_failed',
                'target_untested', 'sector_not_improved', 'ghost_finish_not_improved', 'traffic_regression',
                'field_not_validated'}


def _scope(target):
    return target['track'], target['profile']


def _trial(row, passed=None):
    verdict = {'method':row.get('change'), 'status':row.get('status'), 'reason':row.get('reason'),
               'passed':passed, 'bundle_sha256':row.get('bundle_sha256'),
               'review_decision':row.get('review_decision')}
    if (verdict['status'] == 'regression' and not row.get('regression_baseline_sha256')
            and row.get('change_parent_sha256') and row.get('baseline_sha256')
            and row['change_parent_sha256'] != row['baseline_sha256']):
        verdict.update(status='older_comparison', reason='Earlier replay used a different reference car. The edit itself has no measured regression verdict.')
    return verdict


def _recent_trials(state, target, parent_sha):
    """Include completed screens even if a newer official replay superseded their worker."""
    cases = []
    for row in reversed(state.get('racing_sim_attempts', [])):
        trial = row.get('distance_trial') or {}
        if (trial.get('track'), trial.get('profile'), trial.get('parent_id')) == (*_scope(target), target['parent_id']):
            cases.append(_trial(row, trial.get('passed')))
    seen = {row['bundle_sha256'] for row in cases if row['bundle_sha256']}
    paths = []
    for name in ('racing-corners', 'racing-mac') if parent_sha else ():
        for path in (training.STORE/name).glob('*.json'):
            try:
                paths.append((path.stat().st_mtime_ns, path))
            except OSError:
                continue
    for _, path in sorted(paths, reverse=True):
        try:
            row = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        scope = row.get('distance_target') or row
        if ((scope.get('track'), scope.get('profile')) != _scope(target)
                or (row.get('change_parent_sha256') or row.get('baseline_sha256')) != parent_sha
                or row.get('bundle_sha256') in seen):
            continue
        seen.add(row.get('bundle_sha256'))
        cases.append(_trial(row))
        if len(cases) >= 8:
            break
    return cases[:8]


def _apply(source, method, before, after):
    if not all(isinstance(block, str) and block.strip() for block in (before, after)):
        raise OmlxError('The distance edit needs one exact before and after block.')
    if len(before) > 900 or len(after) > 1600 or len(before.splitlines()) > 8 or len(after.splitlines()) > 12:
        raise OmlxError('Keep the distance edit within eight original lines and twelve replacement lines.')
    name = method.removeprefix('Driver.')
    original = '\n' + ast.unparse(racing_driver.methods(source)[name]) + '\n'
    anchor, replacement = ('\n'+block.rstrip('\n')+'\n' for block in (before, after))
    if original.count(anchor) != 1 or original.startswith(anchor) or anchor == replacement:
        raise OmlxError('The original lines must match exactly one location and change its behavior.')
    return racing_driver.replace_method(source, method, original.replace(anchor, replacement, 1))


def _lap_position_refs(method):
    """Count uses of lap identity and cumulative distance in an edit."""
    keys = {'lap', 'laps', 'lap_index', 'lap_number', 'completed_laps', 'distance'}
    return Counter(ast.dump(node) for node in ast.walk(method) if (
        (isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant)
         and isinstance(node.slice.value, str) and node.slice.value in keys)
        or (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
            and node.value.id == 'self' and node.attr in keys | {'s'})
        or (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in keys)))


def _sector_anchor(source, lines, track_length, stations):
    """Prefer editable station bounds in the target circuit's branches."""
    tree = ast.parse(source)
    allowed, excluded = set(), set()
    bounds = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.If):
            lengths = [part.right.value for part in ast.walk(node.test)
                       if isinstance(part, ast.BinOp) and isinstance(part.op, ast.Sub)
                       and isinstance(part.left, ast.Attribute) and part.left.attr == 'length'
                       and isinstance(part.left.value, ast.Name) and part.left.value.id == 'self'
                       and isinstance(part.right, ast.Constant) and type(part.right.value) in (int, float)
                       and 5000 <= part.right.value <= 8000]
            if lengths:
                area = allowed if any(abs(length - track_length) < 1. for length in lengths) else excluded
                area.update(range(node.lineno - 1, node.body[-1].end_lineno))
        if isinstance(node, ast.Compare):
            operands = [node.left, *node.comparators]
            is_station = any((isinstance(part, ast.Name) and part.id in {'station', 'nodes', 'position', 'station_on_lap'})
                             or (isinstance(part, ast.Subscript) and isinstance(part.slice, ast.Constant)
                                 and part.slice.value == 's') for part in operands)
            if is_station:
                values = [part.value for part in operands if isinstance(part, ast.Constant)
                          and type(part.value) in (int, float) and 100 <= part.value <= track_length]
                bounds.setdefault(node.lineno - 1, []).extend(values)

    matching = [i for i, values in bounds.items() if values and i not in excluded
                and not lines[i].lstrip().startswith('#')
                and min(values) <= stations[1] and max(values) >= stations[0]]
    if matching:
        return max(matching, key=lambda i: (i in allowed, len(bounds[i]), -i)), excluded
    owned = allowed - excluded
    anchor = min(owned, key=lambda i: ('road_geometry' not in lines[i], i)) if owned else None
    return anchor, excluded


def method_context(node, hint='', *, track_length=None, stations=None):
    source = ast.unparse(node)
    lines = [line if len(line) <= 800 else ' ' * (len(line)-len(line.lstrip())) + '# Long data literal omitted.'
             for line in source.splitlines()]
    body = '\n'.join(lines)
    anchor, excluded = _sector_anchor(source, lines, track_length, stations) if track_length and stations else (None, set())
    if len(body.encode()) <= 3_000 and not excluded:
        return body
    omitted = '    # Other source lines omitted.'

    def window(start, end):
        excerpt = []
        for i in range(start, min(end, len(lines))):
            line = omitted if i in excluded else lines[i]
            if line != omitted or not excerpt or excerpt[-1] != omitted:
                excerpt.append(line)
        return excerpt

    # Keep the calculation identified by the measured limiter visible even
    # when the nearest station branch only selects a reference line.
    terms = set(re.findall(r'[a-zA-Z_][a-zA-Z_0-9]{3,}', hint.lower()))
    if terms and anchor is not None:
        choices = (i for i in range(1, len(lines)) if i not in excluded
                   and not lines[i].lstrip().startswith('#'))
        causal = max(choices, key=lambda i:len(terms.intersection(re.findall(r'\w+', lines[i].lower()))), default=anchor)
        if causal != anchor and terms.intersection(re.findall(r'\w+', lines[causal].lower())):
            pieces = [lines[0], omitted, *window(max(1, anchor-4), anchor+6), omitted,
                      *window(max(1, causal-5), causal+7)]
            combined = '\n'.join(pieces)
            if len(combined.encode()) <= 4_800:
                return combined

    if anchor is None and node.name == 'open_road_speed':
        anchor = next((i for i,line in enumerate(lines) if line.startswith('    requested = ')), 16)
        anchor = min(anchor, len(lines) - 1)
        start, end = max(4,anchor-12), min(anchor+10,len(lines)-8)
        excerpt = '\n'.join(window(0, 4)+[omitted]+window(start, end)+[omitted]+window(max(1, len(lines)-8), len(lines)))
        if len(excerpt.encode()) <= 4_800:
            return excerpt
    elif anchor is None:
        terms = set(re.findall(r'[a-zA-Z_][a-zA-Z_0-9]{4,}', hint.lower()))
        choices = (i for i in range(1, len(lines)) if i not in excluded)
        anchor = max(choices, key=lambda i:len(terms.intersection(re.findall(r'\w+',lines[i].lower()))), default=1)
    start = max(1,anchor-10)
    excerpt = lines[:1]
    if start > 1:
        excerpt.append(omitted)
    excerpt.extend(window(start, anchor+9))
    if anchor+9 < len(lines) and excerpt[-1] != omitted:
        excerpt.append(omitted)
    if len('\n'.join(excerpt).encode()) > 4_800:
        excerpt = [lines[0], omitted, *window(max(1,anchor-2), anchor+4)]
    return '\n'.join(excerpt)


def propose(cfg, state, book, code, target, ledger, sampling, *, selected_method=None):
    from coach import racing_sector_screen

    wrapper, source = racing_driver.unpack(code)
    methods = racing_driver.methods(source)
    choices = INCIDENT_METHODS if target.get('first_event') else DISTANCE_METHODS
    if selected_method:
        choices = (selected_method,)
    parent = (state.get('racing_sim_baseline') or {}).get('development_parent') or {}
    played = state.get('_racing_played_parent') or {}
    recent = _recent_trials(state, target, played.get('bundle_sha256') or parent.get('bundle_sha256'))
    tried = {r['method'] for r in recent if r['status'] in UNPRODUCTIVE and r.get('passed') is not True}
    diagnosis = target.get('diagnosis') or {}
    hint = ' '.join(str(value) for value in diagnosis.values() if value)
    locked_sector = target.get('locked_test_target')
    stations = locked_sector.get('station_m') if locked_sector else None
    options = {'Driver.'+name:method_context(methods[name], hint, track_length=target.get('track_length_m'), stations=stations)
               for name in choices if name in methods}
    options = {name:body for name,body in options.items() if len(body) <= 5500}
    remaining = {name:body for name,body in options.items() if name not in tried}
    options = dict(list((remaining or options).items())[:2])
    if not options:
        raise OmlxError('The measured distance case has no bounded driver method to edit.')

    task = {'case':target, 'editable_methods':options, 'recent_attempts':recent[:5],
            'assignment': {'kind':'driver', 'parent_sha256':played.get('bundle_sha256') or parent.get('bundle_sha256'),
                           'target':locked_sector, 'expected_control':target.get('control'),
                           'success':'Changed controls improve the matched encounter and retain the gain through the race.',
                           'falsifier':'No control change, no retained gain, or an unsafe event.'}}
    require_sector = selected_method is not None and bool(target.get('track_length_m')) and not locked_sector
    if played:
        task['played_parent'] = played
    if ((state.get('improvement_plan') or {}).get('basis') == state.get('_improvement_basis')
            and state.get('repair_feedback')):
        task['last_protocol_error'] = str(state['repair_feedback'])[:400]
    proposal = chat_json(cfg.omlx_url, cfg.omlx_model, [
        {'role':'system','content':
            'Write one local Python edit for the supplied Mac racing case and exact parent. The harness owns the circuit and race-phase scope. '
            'Use the supplied physical weather observation or profile and preserve passing conditions. The other-track replays are regression checks. '
            'Return exactly one JSON object with method, before, after, control, hypothesis and falsifier. '
            + (racing_sector_screen.TARGET_INSTRUCTIONS + ' ' if require_sector else '')
            + ('The supplied locked_test_target and control are assigned by the harness. Use them exactly. '
               'Its laps are validation witnesses for the same physical corner. Apply the rule by physical track station '
               "(self.c['s']) and current conditions such as wetness, grip, slip or traffic. "
               'Do not add a lap-number or cumulative-distance dependency. Keep existing safety and strategy guards. '
               'Read control_reference in station order using movement_columns. Compare the winner pedal and steering changes '
               'with the baseline speed and local wetness. For steering, compare direction and timing using the supplied units. '
               'Use the difference to choose one condition-based edit. '
               'Preserve live grip and traffic feedback. Do not replay a fixed control sequence or include a new test_target. '
               if locked_sector else '') +
            'Choose one editable method. Copy before as exact, indented, contiguous complete lines within its body, at most eight lines. '
            'Copy the edit anchor from one visible excerpt. Leave omitted lines and data literals in place. '
            'Supply at most twelve replacement lines in after, retaining the original indentation and all unrelated logic. '
            'Name the final command that should change in control: steer, throttle, brake, gear, aero_mode or ers_mode. '
            + ('For the assigned pit-request witness use pit_request as the control. ' if target.get('pit_request_witness') else '') +
            'Explain one testable causal effect in hypothesis and one measured failure in falsifier. Keep each under 400 characters. '
            'A timeout establishes a lap and distance deficit. Its cause needs evidence from the selected code and case. '
            'When previous_screen reports unchanged controls, follow the assigned command through the visible code '
            'and edit the calculation that can reach the final command on these observations. '
            'Preserve setup, pit rules and safety checks. Use only the supplied source and measurements. '
            'If they cannot support an edit, return decision need_evidence with a concrete reason instead.'},
        {'role':'user','content':json.dumps(task, ensure_ascii=False, separators=(',', ':'))},
    ], cfg.omlx_key, timeout=180, max_tokens=2300, sampling=sampling, think=False,
        label='racing · scoped distance edit', repair_format=True)
    racing_workflow.deferred(proposal)
    fields = {'method', 'before', 'after', 'control', 'hypothesis', 'falsifier'}
    if require_sector:
        fields.add('test_target')
    if set(proposal) != fields:
        raise OmlxError('The distance proposal must contain exactly one method, one edit and its test criteria.')
    method = proposal['method']
    if not isinstance(method, str) or method not in options or proposal['control'] not in (CONTROLS + (('pit_request',) if target.get('pit_request_witness') and method == 'Driver.pit' else ())):
        raise OmlxError('Use an offered method and name one driving control for the measured case.')
    if locked_sector and proposal['control'] != target['control']:
        raise OmlxError('Use the driving control assigned to this pace task.')
    before = proposal['before']
    if (not isinstance(before,str) or '# Long data literal omitted.' in before or '# Other source lines omitted.' in before
            or '\n'+before.rstrip('\n')+'\n' not in '\n'+options[method]+'\n'):
        raise OmlxError('Copy the exact edit anchor from one visible source excerpt.')
    hypothesis, falsifier = proposal['hypothesis'], proposal['falsifier']
    if any(not isinstance(value, str) or not 0 < len(value.strip()) <= 400 for value in (hypothesis, falsifier)):
        raise OmlxError('Provide a short hypothesis and measurable falsifier for the distance edit.')
    driver = _apply(source, method, proposal['before'], proposal['after'])
    if locked_sector:
        name = method.removeprefix('Driver.')
        if _lap_position_refs(racing_driver.methods(driver)[name]) - _lap_position_refs(methods[name]):
            raise OmlxError('Use physical corner position and current grip for the edit. Lap numbers describe the test evidence.')
    digest = hashlib.sha256(driver.encode()).hexdigest()[:8]
    track, profile = _scope(target)
    candidate = {**book, 'name':f'{track}-{profile}-{method.removeprefix("Driver.")}-{digest}', 'thesis':hypothesis}
    experiment = {'lever':method, 'why_this_lever':hypothesis, 'falsifier':falsifier,
                  'dry_hypothesis':'Preserve the passing dry controls and completion checks.',
                  'wet_hypothesis':f'Measure the proposed {proposal["control"]} response on {track} {profile}.',
                  'uncertainty':'Effect size and clean completion require Mac simulation.', 'simulation_effect_s':None}
    if method == 'Driver.pit' and (target.get('pit_request_witness') or {}).get('status') == 'verified':
        experiment['semantic_lever'] = 'pit_request_cancellation'
    if target.get('traffic_assignment'):
        experiment['traffic_assignment'] = target['traffic_assignment']
    if locked_sector:
        experiment['test_target'] = racing_sector_screen.validate(locked_sector, target['track_length_m'])
        experiment['ghost_task_id'] = target['task_id']
        experiment['ghost_control'] = target['control']
    elif require_sector:
        try:
            if method == 'Driver.pit' and target.get('pit_request_witness'):
                from coach import racing_pit_witness
                experiment['test_target'] = racing_pit_witness.canonical_target(target['pit_request_witness'], target['track_length_m'])
            else:
                experiment['test_target'] = racing_sector_screen.validate(proposal['test_target'], target['track_length_m'])
        except ValueError as exc:
            raise OmlxError(str(exc)) from exc
    if ledger.get('survival_priority'):
        experiment['completion'] = {
            'source_match_id':(ledger.get('latest_failure') or {}).get('match_id'),
            'hypothesis':hypothesis, 'falsifier':falsifier,
            'pace_tradeoff':'Measure time and completed laps on the same case.',
            'cross_track_risk':'Recheck all circuits before release.',
        }
    if issue := racing_workflow.experiment_problem({'experiment':experiment},candidate,book,ledger,driver_method=method):
        raise OmlxError(issue)
    from coach.racing_profiles import profiles
    diagnosis = {'decision':'implement', 'target':'driver', 'function':method, 'change':f'{method} on {track} {profile}',
                 'hypothesis':hypothesis, 'objective':f'Test {proposal["control"]} on {track} {profile}',
                 'uncertainty':experiment['uncertainty']}
    return candidate, racing_driver.snapshot(wrapper,driver,profiles(code),base=code), experiment, diagnosis
