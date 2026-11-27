"""Generated-map checks for pre-aim near cover using packaged final commands."""

import copy
from functools import lru_cache
import hashlib
import math
from pathlib import Path
import shutil
import tempfile
from typing import NamedTuple

from coach import fps_engine_maps, fps_navigation_assets
from coach.fps_corner_aim import DT, _cover, _ground_step, _target
from coach.fps_tactics import base_observation
from coach.gate_fps import action_error


EYE_HEIGHT = 1.62
LIMITS = (
    "Generated static cover with fixed movement speed and swept box collision. "
    "A lane marker measures geometric sightlines and is omitted from agent observations. "
    "No opponents or utility are simulated."
)


class Sample(NamedTuple):
    forward_m: float
    lateral_m: float
    lane_error_rad: float
    course_error_rad: float
    lane_open: bool
    camera_clear: bool


def _layout(name, heading, mirror, floor, wall_end):
    cosine, sine = round(math.cos(heading)), round(math.sin(heading))

    def point(forward, side):
        side *= mirror
        return [forward * cosine + side * sine, -forward * sine + side * cosine, floor]

    def box(name, x0, x1, y0, y1):
        a, b = point(x0, y0), point(x1, y1)
        return {'id': name, 'x': (a[0] + b[0]) / 2, 'y': (a[1] + b[1]) / 2,
                'z': floor, 'w': abs(a[0] - b[0]), 'd': abs(a[1] - b[1]), 'h': 3.5}

    boxes = [box('distant-prop', -8., 8., -23., -22.)]
    if wall_end is not None:
        boxes.append(box('side-wall', -10., wall_end, 1.1, 12.))
    start, goal = point(0., 0.), point(16., 0.)
    public_map = {
        'id': 'generated-side-peek-' + name,
        'bounds': {'min': [-24., -24., floor], 'max': [24., 24., floor + 4.]},
        'ground': {'z': floor}, 'boxes': boxes,
        'spawns': {'T': [{'position': start}], 'CT': [{'position': goal}]},
        'sites': [{'id': 'A', 'center': goal, 'radius': 1.}],
        'nav': {'nodes': [{'id': 'start', 'position': start}, {'id': 'goal', 'position': goal}],
                'edges': [{'from': 'start', 'to': 'goal', 'kind': 'walk'}]},
    }
    marker = point(5.8, 7.)
    marker[2] += EYE_HEIGHT
    return public_map, start, marker, heading


OPENINGS = (
    _layout('right', 0., 1., 0., 4.),
    _layout('left', 0., -1., 0., 4.),
    _layout('raised-rotated-right', math.pi / 2, 1., 3., 4.),
    _layout('lower-rotated-left', math.pi, -1., -1.5, 4.),
)
CONTROLS = (_layout('continuous-wall', 0., 1., 0., 20.), _layout('open-space', 0., 1., 0., None))


def _long_turn():
    public_map, start, _, heading = _layout('long-turn', 0., 1., 0., 4.)
    corner, goal = [12., 0., 0.], [12., 16., 0.]
    public_map['spawns']['CT'][0]['position'] = goal
    public_map['sites'][0]['center'] = goal
    public_map['nav']['nodes'].append({'id': 'corner', 'position': corner})
    public_map['nav']['nodes'][1]['position'] = goal
    public_map['nav']['edges'] = [{'from': 'start', 'to': 'corner', 'kind': 'walk'},
                                  {'from': 'corner', 'to': 'goal', 'kind': 'walk'}]
    return public_map, start, (12., 12., EYE_HEIGHT), heading


LONG_TURN = _long_turn()


def simulate(policy, folder, case):
    """Measure camera and travel after each final action in one generated layout."""
    public_map, start, marker, heading = case
    policy.init({'contract_id': 'rsi-fps-5.5', 'seat': 0, 'role': 0, 'seed': 1, 'weights_dir': str(folder)})
    earlier_errors = len(getattr(policy, "_gate_empty_errors", ()))
    obs = base_observation('attack')
    obs['map'] = public_map
    me = obs['me']
    me.update(zip(('x', 'y', 'z'), start))
    me.update(yaw=heading, crouch=False)
    me['weapons'][0]['id'] = 'ak47'
    cover = _cover(public_map)
    samples = []
    for decision in range(80):
        obs['match_tick'] = obs['round_tick'] = 1200 + decision * 3
        action = policy.act(copy.deepcopy(obs))
        obs.pop('map', None)
        error = action_error(action)
        if error:
            raise ValueError(error)
        if len(getattr(policy, '_gate_empty_errors', ())) != earlier_errors:
            raise ValueError(f'Suppressed action error: {policy._gate_empty_errors[-1]}')
        me['yaw'] = math.remainder(me['yaw'] + .15 * action.get('yaw_rate', 0.), math.tau)
        pitch = me['pitch'] + .10 * action.get('pitch_rate', 0.)
        me['pitch'] = max(-math.pi / 2, min(math.pi / 2, pitch))
        me['crouch'] = action.get('crouch', False)
        _ground_step(me, action, cover)
        eye = (me['x'], me['y'], me['z'] + (.95 if me['crouch'] else EYE_HEIGHT))
        forward = eye[0] * math.cos(heading) - eye[1] * math.sin(heading)
        lateral = eye[0] * math.sin(heading) + eye[1] * math.cos(heading)
        yaw_to_marker = math.atan2(eye[1] - marker[1], marker[0] - eye[0])
        error = abs(math.remainder(yaw_to_marker - me['yaw'], math.tau))
        heading_change = abs(math.remainder(me['yaw'] - heading, math.tau))
        camera_target = _target(eye, me['yaw'], me['pitch'], 4.5)
        samples.append(Sample(forward, lateral, error, heading_change, cover.visible(eye, marker),
                              cover.visible(eye, camera_target)))
        if forward > 6.:
            break
    faults = (getattr(policy, 'MEM', None) or {}).get('nav_fallback_errors')
    if faults:
        raise ValueError(f'Navigation fallback errors: {faults}')
    return samples


@lru_cache(maxsize=1)
def _geometry_asset():
    maps = [case[0] for case in (*OPENINGS, *CONTROLS, LONG_TURN)]
    records = [{'map': data, 'map_sha256': fps_engine_maps.fingerprint(data)} for data in maps]
    with tempfile.TemporaryDirectory(prefix='fps-side-peek-geometry-') as directory:
        target = Path(directory) / 'fixture.npz'
        fps_navigation_assets.build(records, target=target)
        return target.read_bytes()


def _opening_checks(samples):
    first_visible = next((i for i, frame in enumerate(samples) if frame.lane_open), None)
    result = {'first_lane_visible_s': None, 'aim_error_before_deg': None, 'aim_error_at_deg': None}
    if first_visible is None or first_visible == 0:
        return result, ['The rollout did not cross from covered to visible.']
    before, at = samples[first_visible - 1:first_visible + 1]
    result.update(first_lane_visible_s=round((first_visible + 1) * DT, 3),
                  aim_error_before_deg=round(math.degrees(before.lane_error_rad), 1),
                  aim_error_at_deg=round(math.degrees(at.lane_error_rad), 1))
    failures = []
    if max(before.lane_error_rad, at.lane_error_rad) >= .6:
        failures.append('Aim must be within 34.4° of the lane marker before and at first exposure.')
    if not (before.camera_clear and at.camera_clear):
        failures.append('The 4.5 m camera sightline must stay clear before and at exposure.')
    if samples[-1].course_error_rad >= .35:
        failures.append('Aim must return within 20.1° of travel after crossing.')
    return result, failures


def _control_checks(samples):
    max_turn = max(frame.course_error_rad for frame in samples)
    failures = [] if max_turn < .25 else ['Control aim deviated at least 14.3° from travel.']
    return {'max_course_error_deg': round(math.degrees(max_turn), 1)}, failures


def _bend_checks(samples):
    early = [frame for frame in samples if 2. <= frame.forward_m <= 5.]
    best = min((frame.lane_error_rad for frame in early), default=math.inf)
    failures = [] if best < .35 else ['The camera must aim within 20.1° of the long outgoing lane before the close turn range.']
    return {'early_aim_error_deg': round(math.degrees(best), 1) if math.isfinite(best) else None}, failures


def _case_result(policy, folder, case, category, check):
    result = {'id': case[0]['id'], 'category': category}
    try:
        samples = simulate(policy, folder, case)
    except Exception as exc:
        return {**result, 'ok': False, 'failures': [f'{type(exc).__name__}: {str(exc)[:160]}']}
    metrics, failures = check(samples)
    progress = samples[-1].forward_m
    drift = max(abs(frame.lateral_m) for frame in samples)
    if progress <= 6.:
        failures.append('The agent must travel past 6 m in 4 s.')
    if category != 'control' and drift >= .4:
        failures.append('The agent must stay within 0.4 m of the straight approach path while turning its camera.')
    return {**result, **metrics, 'ok': not failures, 'failures': failures,
            'progress_m': round(progress, 3), 'max_lateral_drift_m': round(drift, 3)}


def audit(folder, loader):
    """Run the final packaged policy on generated public side openings and controls."""
    checks = (('side_opening', OPENINGS, _opening_checks), ('control', CONTROLS, _control_checks),
              ('long_bend', (LONG_TURN,), _bend_checks))
    total = sum(len(cases) for _, cases, _ in checks)
    identity = {
        'maps': {case[0]['id']: fps_engine_maps.fingerprint(case[0])
                 for _, cases, _ in checks for case in cases},
        'fixture_evaluator_sha256': hashlib.sha256(
            Path(__file__).read_bytes() + Path(__file__).with_name('fps_corner_aim.py').read_bytes()
        ).hexdigest(),
    }
    with tempfile.TemporaryDirectory(prefix='fps-side-peek-') as directory:
        staged = Path(directory) / 'policy'
        try:
            shutil.copytree(folder, staged, ignore=shutil.ignore_patterns('__pycache__'))
            geometry = staged / fps_navigation_assets.ASSET
            if not geometry.is_file():
                raise ValueError('Public navigation geometry is absent from the package.')
            fixture_geometry = _geometry_asset()
            geometry.write_bytes(fixture_geometry)
            identity['fixture_geometry_sha256'] = hashlib.sha256(fixture_geometry).hexdigest()
            policy = loader(staged, 'side_peek')
        except Exception as exc:
            return {'status': 'unavailable', 'ok': False, 'passed': 0, 'total': total, 'cases': [],
                    'identity': identity,
                    'reason': f'{type(exc).__name__}: {str(exc)[:160]}', 'limits': LIMITS}
        results = [_case_result(policy, staged, case, category, check)
                   for category, cases, check in checks for case in cases]
    passed = sum(result['ok'] for result in results)
    return {'status': 'measured', 'ok': passed == total, 'passed': passed, 'total': total,
            'identity': identity, 'cases': results, 'limits': LIMITS}
