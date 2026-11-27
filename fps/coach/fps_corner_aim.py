"""Paired, opponent-free corner approaches using the agent's final actions."""

import copy
from functools import lru_cache
import math
from pathlib import Path
import shutil
import tempfile

from coach import fps_engine_maps, fps_navigation_assets, fps_peek_zones
from coach.fps_tactics import base_observation
from coach.fps_training_geometry import Cover
from coach.gate_fps import action_error

DT = .05
NEAR_COVER_M = 3.
LIMITS = (
    "Generated corners with flat floors at different elevations, fixed movement speed and swept box collision. "
    "Sight tests use static cover at the returned camera yaw and pitch. Results are advisory offline measurements."
)


def _layout(name, split, rotation, mirror, floor, width, *, occluded=False, geometry=True):
    def point(x, y):
        x, y = ((x, y * mirror), (-y * mirror, x), (-x, -y * mirror), (y * mirror, -x))[rotation]
        return [x + 20., y + 20., floor]

    def box(name, x0, x1, y0, y1):
        a, b = point(x0, y0), point(x1, y1)
        return {'id': name, 'x': (a[0]+b[0])/2, 'y': (a[1]+b[1])/2, 'z': floor,
                'w': abs(a[0]-b[0]), 'd': abs(a[1]-b[1]), 'h': 3.5}

    corner = 1.8 if occluded else 3.6
    lower = -.8 if occluded else -width
    inner = .72 if occluded else width
    boxes = [
        box('inside-wall', -3., .9 if occluded else 2.1, inner, 9.),
        box('approach-cover', 1.2, corner + (.3 if occluded else 2.4), lower - 2., lower),
    ]
    if occluded:
        boxes.append(box('end-wall', corner + .55, corner + 2., -2., 9.))
    path = [point(0., 0.), point(corner, 0.), point(corner, 7.8)]
    cover_lengths = (1.55,) if occluded else (1.55, 2.1, 2.65, 3.2, 3.75, 4.3, 4.85)
    decoys = [point(x, lower + .31) for x in cover_lengths]
    look_yaw = math.atan2(path[0][1] - decoys[0][1], decoys[0][0] - path[0][0])
    layout_id = 'generated-corner-' + name
    m = {
        'id': layout_id, 'bounds': {'min': [5., 5., floor], 'max': [35., 35., floor+4.]},
        'ground': {'z': floor}, 'boxes': boxes,
        'spawns': {'T': [{'position': path[0]}], 'CT': [{'position': path[-1]}]},
        'sites': [{'id': 'A', 'center': path[-1], 'radius': 1.}],
        'nav': {'nodes': [{'id': str(i), 'position': p} for i, p in enumerate(path)],
                'edges': [{'from': str(i), 'to': str(i+1), 'kind': 'walk'} for i in range(2)]},
    }
    cover = _cover(m)
    cells = []
    for p in (*decoys, point(corner - .6, 2.6)):
        mask = sum(1 << i for i, (dx, dy) in enumerate(((1, 0), (-1, 0), (0, 1), (0, -1)))
                   if not cover.clear_body((p[0]+dx, p[1]+dy, p[2]), radius=.08))
        if mask:
            cells.append([*p, mask])
    return {
        'id': layout_id, 'split': split, 'map': m, 'rotation_quarters': rotation, 'mirrored': mirror < 0,
        'floor_z': floor, 'approach_half_width_m': width, 'geometry_available': geometry, 'occluded_layout': occluded,
        'start': path[0], 'corner': path[1], 'goal': path[-1], 'yaw': look_yaw,
        'lane_markers': [point(corner, offset) for offset in (.8, 1.6, 2.6, 4.2, 5.8)],
        'cells': cells,
    }


def _layouts():
    return [
        _layout('right', 'development', 0, 1, 0., .85),
        _layout('left', 'development', 0, -1, 0., .85),
        _layout('raised-left', 'development', 1, -1, 2.4, .72),
        _layout('occluded', 'development', 1, 1, 0., .8, occluded=True),
        _layout('wide-right', 'validation', 2, 1, 4., 1.08),
        _layout('wide-left', 'validation', 3, -1, -1.5, 1.08),
        _layout('narrow', 'validation', 2, -1, 0., .66),
        _layout('missing-geometry', 'validation', 3, 1, 2.4, .85, geometry=False),
    ]


@lru_cache(maxsize=1)
def _geometry_asset():
    maps = [case['map'] for case in _layouts() if case['geometry_available']]
    records = [{'map': m, 'map_sha256': fps_engine_maps.fingerprint(m)} for m in maps]
    with tempfile.TemporaryDirectory(prefix='fps-corner-geometry-') as directory:
        asset = Path(directory) / 'fixture.npz'
        fps_navigation_assets.build(records, target=asset)
        return asset.read_bytes()


def _stage(bundle, folder, cases):
    shutil.copytree(bundle, folder, ignore=shutil.ignore_patterns('__pycache__'))
    asset = folder / fps_navigation_assets.ASSET
    packaged_geometry = asset.is_file()
    numeric = (folder / fps_peek_zones.BUNDLE_ASSET).is_file()
    has_catalog = numeric or (folder / fps_peek_zones.ASSET).is_file()
    if not packaged_geometry and not has_catalog:
        raise ValueError('Bundle supplies neither a public geometry asset nor a peek-zone catalog for generated maps.')
    if packaged_geometry:
        asset.write_bytes(_geometry_asset())
    if has_catalog:
        catalog = {'schema': 1, 'maps': {
            case['id']: {'map_id': case['id'], 'cells': case['cells']}
            for case in cases if case['geometry_available']
        }}
        fps_peek_zones.write_catalog(folder, catalog, numeric=numeric)


def _cover(map_obj):
    return Cover([
        {'height_range_m': [low_z, high_z], 'polygon_xy': [(x0, y0), (x0, y1), (x1, y1), (x1, y0)]}
        for x0, x1, y0, y1, low_z, high_z in fps_navigation_assets.analytic_boxes(map_obj)
    ])


def _yaw(point, eye):
    return math.atan2(eye[1]-point[1], point[0]-eye[0])


def _target(eye, yaw, pitch, distance):
    horizontal = distance * math.cos(pitch)
    return (eye[0] + horizontal*math.cos(yaw), eye[1] - horizontal*math.sin(yaw),
            eye[2] + distance*math.sin(pitch))


def _near_openings(eye, case, cover):
    approach_yaw = _yaw(case['corner'], eye)
    openings = []
    for marker in case['lane_markers']:
        distance = math.dist(eye[:2], marker[:2])
        bearing = _yaw(marker, eye)
        if distance < .4 or abs(math.remainder(bearing-approach_yaw, math.tau)) > 1.0:
            continue
        if cover.visible(eye, _target(eye, bearing, 0., max(NEAR_COVER_M, distance))):
            openings.append(bearing)
    return openings


def _ground_step(me, action, cover):
    speed = 2.5 if me['crouch'] else 5.
    forward, right = action.get('move_forward', 0.), action.get('move_right', 0.)
    cosine, sine = math.cos(me['yaw']), math.sin(me['yaw'])
    vx, vy = speed*(forward*cosine+right*sine), speed*(-forward*sine+right*cosine)
    start = me['x'], me['y'], me['z']
    end = (start[0] + DT*vx, start[1] + DT*vy, start[2])
    clear = cover.sweep(start, end, radius=.30, height=1.1 if me['crouch'] else 1.8)
    if clear:
        me['x'], me['y'], me['z'] = end
    me['vx'], me['vy'] = (vx, vy) if clear else (0., 0.)


def _run(policy, folder, case):
    policy.init({'contract_id': 'rsi-fps-5.5', 'seat': 0, 'role': 0, 'seed': 1, 'weights_dir': str(folder)})
    earlier_errors = len(getattr(policy, '_gate_empty_errors', []))
    obs = base_observation('attack')
    obs['map'] = case['map']
    me = obs['me']
    me.update(zip(('x', 'y', 'z'), case['start']))
    me.update(yaw=case['yaw'], crouch=False)
    cover = _cover(case['map'])
    first_opening, first_opportunity, error = None, None, None
    eligible = covers = streak = longest = missing_opening = ml_decisions = 0
    arrived = False
    for step in range(160):
        obs['match_tick'] = obs['round_tick'] = 1200 + step * 3
        try:
            action = policy.act(copy.deepcopy(obs))
            problem = action_error(action)
            if problem or len(getattr(policy, '_gate_empty_errors', [])) > earlier_errors:
                raise ValueError(problem or 'Suppressed policy error')
        except Exception as exc:
            error = f'{type(exc).__name__}: {str(exc)[:140]}'
            break
        obs.pop('map', None)
        me['yaw'] = math.remainder(me['yaw'] + .15*action.get('yaw_rate', 0.), math.tau)
        me['pitch'] = max(-math.pi/2, min(math.pi/2, me['pitch'] + .10*action.get('pitch_rate', 0.)))
        me['crouch'] = action.get('crouch', False)
        eye = (me['x'], me['y'], me['z'] + (.95 if me['crouch'] else 1.62))
        # Include stationary decisions before the corner. Short of the bend, compare
        # the rendered aim with the reference rays from the same camera position.
        approach = math.dist(eye[:2], case['start'][:2]) < math.dist(case['start'], case['corner'])
        if approach:
            bearings = _near_openings(eye, case, cover)
            if bearings:
                elapsed = round((step+1)*DT, 3)
                if first_opportunity is None:
                    first_opportunity = elapsed
                eligible += 1
                near = not cover.visible(eye, _target(eye, me['yaw'], me['pitch'], NEAR_COVER_M))
                covers += near
                streak = streak + 1 if near else 0
                longest = max(longest, streak)
                aligned = any(abs(math.remainder(me['yaw']-yaw, math.tau)) <= .22 for yaw in bearings)
                if first_opening is None and not near and aligned and abs(me['pitch']) <= .26:
                    first_opening = elapsed
            else:
                missing_opening += 1
                streak = 0
            ml_decisions += bool((getattr(policy, 'MEM', {}) or {}).get('nav_ml_active'))
        _ground_step(me, action, cover)
        if math.dist((me['x'], me['y'], me['z']), case['goal']) <= .9:
            arrived = True
            break
    return {
        **{key: case[key] for key in ('id', 'split', 'rotation_quarters', 'mirrored', 'floor_z',
                                     'approach_half_width_m', 'geometry_available', 'occluded_layout')},
        'eligible_decisions': eligible, 'cover_facing_decisions': covers,
        'cover_facing_fraction': round(covers / eligible, 4) if eligible else None,
        'longest_cover_facing_s': round(longest * DT, 3), 'no_clear_angle_decisions': missing_opening,
        'opening_available_s': first_opportunity, 'first_opening_s': first_opening,
        'elapsed_s': round((step+1)*DT, 3), 'arrived': arrived, 'ml_decisions': ml_decisions,
        'end_distance_m': round(math.dist((me['x'], me['y'], me['z']), case['goal']), 3), 'error': error,
    }


def audit(folder, loader):
    """Run complete policy packages with a generated public map and assets."""
    cases = _layouts()
    with tempfile.TemporaryDirectory(prefix='fps-corner-aim-') as directory:
        staged = Path(directory) / 'policy'
        try:
            _stage(Path(folder), staged, cases)
            policy = loader(staged, 'corner_aim')
            results = [_run(policy, staged, case) for case in cases]
        except (OSError, ImportError, ValueError, AttributeError, KeyError, TypeError) as exc:
            return {'status': 'unavailable', 'cases': [], 'reason': f'{type(exc).__name__}: {str(exc)[:150]}',
                    'limits': LIMITS}
    return {'status': 'measured', 'cases': results, 'limits': LIMITS}


def _summary(cases):
    eligible = sum(row['eligible_decisions'] for row in cases)
    covers = sum(row['cover_facing_decisions'] for row in cases)
    return {'case_count': len(cases), 'eligible_decisions': eligible, 'cover_facing_decisions': covers,
            'cover_facing_fraction': round(covers / eligible, 4) if eligible else None,
            'longest_cover_facing_s': max((row['longest_cover_facing_s'] for row in cases), default=0.),
            'cases_with_opening': sum(row['first_opening_s'] is not None for row in cases),
            'arrivals': sum(row['arrived'] for row in cases)}


def compare(baseline, candidate):
    """Compare each generated case as well as the development and validation splits."""
    if baseline.get('status') != 'measured' or candidate.get('status') != 'measured':
        missing = {side: result.get('reason') for side, result in (('baseline', baseline), ('candidate', candidate))
                   if result.get('status') != 'measured'}
        return {'status': 'unavailable', 'gain': False, 'regression': False, 'unavailable': missing, 'limits': LIMITS}
    a = baseline['cases']
    b = candidate['cases']
    if not a or [row['id'] for row in a] != [row['id'] for row in b]:
        return {'status': 'unavailable', 'gain': False, 'regression': False,
                'reason': 'The compared cases differ.', 'limits': LIMITS}
    deltas = []
    for old, new in zip(a, b):
        both = old['eligible_decisions'] > 0 and new['eligible_decisions'] > 0
        delta = round(new['cover_facing_fraction'] - old['cover_facing_fraction'], 4) if both else None
        deltas.append({'id': old['id'], 'split': old['split'], 'cover_facing_fraction_delta': delta,
                       'baseline_opening_s': old['first_opening_s'], 'candidate_opening_s': new['first_opening_s'],
                       'baseline_arrived': old['arrived'], 'candidate_arrived': new['arrived'],
                       'baseline_elapsed_s': old['elapsed_s'], 'candidate_elapsed_s': new['elapsed_s'],
                       'lost_opportunity': old['eligible_decisions'] > 0 and not new['eligible_decisions'],
                       'candidate_error': new['error']})
    if not any(row['cover_facing_fraction_delta'] is not None for row in deltas):
        return {'status': 'unavailable', 'gain': False, 'regression': False,
                'reason': 'The two policies had no matched cases with a clear approach angle.', 'limits': LIMITS}
    regressions = [row['id'] for row in deltas if row['candidate_error'] or row['lost_opportunity']
                   or row['baseline_arrived'] and not row['candidate_arrived']
                   or row['baseline_opening_s'] is not None and row['candidate_opening_s'] is None
                   or row['cover_facing_fraction_delta'] is not None and row['cover_facing_fraction_delta'] > 0.]
    summaries = {split: {side: _summary([case for case in rows if case['split'] == split])
                         for side, rows in (('baseline', a), ('candidate', b))}
                 for split in ('development', 'validation')}
    gain = (not regressions and all(any(
        row['split'] == split and row['cover_facing_fraction_delta'] is not None
        and row['cover_facing_fraction_delta'] < 0. for row in deltas) for split in summaries))
    return {'status': 'measured', 'baseline': _summary(a), 'candidate': _summary(b), 'splits': summaries,
            'gain': gain, 'regression': bool(regressions), 'regression_cases': regressions,
            'case_deltas': deltas, 'limits': LIMITS}
