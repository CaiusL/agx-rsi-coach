"""Qualify the directed-obstruction change with paired packaged policies."""
import argparse
import ast
import copy
import hashlib
import importlib
import io
import json
import math
from pathlib import Path
import tempfile
from zipfile import ZipFile

from coach import fps_engine_maps, fps_engine_sim, fps_full_navigation, fps_navigation_assets, fps_preservation_plan
from coach.strategies import render
from coach.fps_tactics import base_observation
from coach.public_match_data import save, sha


V47_SHA256 = '622725b68fe3'
HELD_OUT_RESET_SEED = 731391
MAPS = {'mirage', 'borgo', 'dust2', 'molo', 'nevaio'}
SCENARIOS = ('fixed_low_obstruction', 'walkable_ramp', 'timed_player')
DECISIONS = 20
START = (0., 0., 0.)
GOAL = (8., 0., 0.)
PASSAGE_X = 3.
COLLIDER_REMOVAL_S = 3.4
PLAYER_RECOVERY_LIMIT_S = 1.0
LIP_WIDTH = .25
LIP_DEPTH = 1.6
PLAYER_HALF_WIDTH = .30
LIP_CONTACT_X = PASSAGE_X - LIP_WIDTH/2 - PLAYER_HALF_WIDTH


class Package:
    def __init__(self, path):
        contents = path if isinstance(path, bytes) else path.read_bytes()
        self.sha256 = hashlib.sha256(contents).hexdigest()
        with ZipFile(io.BytesIO(contents)) as archive:
            files = [row for row in archive.infolist() if not row.is_dir()]
            names = [row.filename for row in files]
            # Extract only package-relative files. In particular, no archive
            # member may escape a temporary directory into the harness.
            if len(set(names)) != len(names) or any(
                p.is_absolute() or '..' in p.parts or str(p) != name
                for name in names for p in (Path(name),)
            ):
                raise ValueError('Invalid obstruction trial package paths')
            self.source = archive.read('agent.py').decode()
            strategy = ast.parse(archive.read('strategy.py'))
            self.book = ast.literal_eval(next(
                row.value for row in strategy.body if isinstance(row, ast.Assign)
                and any(isinstance(target, ast.Name) and target.id == 'STRATEGY' for target in row.targets)
            ))
            self.assets = {row.filename: archive.read(row) for row in files
                           if row.filename not in {'agent.py', 'strategy.py'}}


def route_report(package, output, reset_seed=None, reuse=False, *, fixture_book=None, ct_holds=None):
    book = package.book if fixture_book is None else fixture_book
    expected = fps_full_navigation.identity(package.source, book, agent_assets=package.assets)
    selection = (None if reset_seed is None else
                 {'map_ids': [], 'case_ids': [], 'complete_suite': True, 'reset_seed': reset_seed, 'canonical': False})
    if reuse:
        try:
            cached = json.loads((output / 'agent.json').read_text())
            if (cached.get('case_count') == 60 and cached.get('selection') == selection
                    and cached.get('package_sha256') == package.sha256
                    and cached.get('ct_hold_fixture') == (ct_holds is not None)
                    and all(cached.get(key) == value for key, value in expected.items())):
                return cached
        except (OSError, ValueError):
            pass
    report = fps_full_navigation.measure(
        package.source, book, agent_assets=package.assets, output_dir=output, reset_seed=reset_seed, ct_holds=ct_holds)
    report['package_sha256'] = package.sha256
    report['ct_hold_fixture'] = ct_holds is not None
    # Hash each fixture assignment independently of the original package plan.
    if fixture_book is not None:
        for case in report['cases']:
            site = case['target']
            origin = case['origin']
            opening = origin if case['side'] == 'CT' and origin in ('A', 'B') else site
            selected = {**book, 'default_site': site, 'expect_site': opening}
            case['fixture_strategy_sha256'] = hashlib.sha256(render(selected).encode()).hexdigest()
        report['fixture_strategy_sha256'] = hashlib.sha256(render(book).encode()).hexdigest()
    save(output / 'agent.json', report)
    return report


def compare_routes(baseline, candidate):
    report = fps_full_navigation.compare_reports(baseline, candidate)
    report['comparison_evaluator_sha256'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    report['packages'] = {name: data['package_sha256'] for name, data in
                          (('baseline', baseline), ('candidate', candidate))}
    report['inputs'] = {key: baseline.get(key) for key in
                        ('engine_archive_sha256', 'evaluator_sha256', 'maps', 'selection')}
    coverage_ok = all(
        data['case_count'] == 60 and len({case['id'] for case in data['cases']}) == 60
        and {case['map_id'].split('-')[0] for case in data['cases']} == MAPS
        and data['unavailable_cases'] == data['errors'] == 0 for data in (baseline, candidate)
    )
    regressions = []
    if report['compatible']:
        baseline_cases = {case['id']: case for case in baseline['cases']}
        candidate_cases = {case['id']: case for case in candidate['cases']}
        for row in report['cases']:
            old, new = baseline_cases[row['id']], candidate_cases[row['id']]
            for key in ('arrived', 'route_arrived', 'objective_completed'):
                if old.get(key) is True and new.get(key) is not True:
                    regressions.append({'id': row['id'], 'lost': key})
            for key, data in (('baseline', old), ('candidate', new)):
                row[key]['objective_work_s'] = data.get('objective_work_s')
                row[key]['first_near_goal_s'] = data.get('first_near_goal_s')
                if 'fixture_strategy_sha256' in data:
                    row[key]['fixture_strategy_sha256'] = data['fixture_strategy_sha256']
            row['reset'] = {key: old.get(key) for key in ('map_id', 'side', 'mode', 'origin', 'target', 'start', 'goal', 'yaw')}
            if old.get('objective_completed') and new.get('objective_completed'):
                if new['objective_work_s'] < old['objective_work_s']:
                    regressions.append({'id': row['id'], 'lost': 'settled_objective_work'})
            for metric, condition in (('elapsed_s', 'arrived'), ('route_arrival_s', 'route_arrived')):
                row[metric + '_delta'] = (round(new[metric] - old[metric], 3)
                                         if old.get(condition) and new.get(condition) else None)
    report['regressions'] = regressions
    report['coverage_ok'] = coverage_ok
    report['ok'] = report['compatible'] and coverage_ok and not regressions
    return report


def _box(identifier, x, y, width, depth, height):
    return {'id': identifier, 'x': x, 'y': y, 'z': 0., 'w': width, 'd': depth, 'h': height}


def scenario_map(name):
    points = {'start': START, 'goal': GOAL}
    if name == 'timed_player':
        boxes = [_box('wall-' + str(side), 3., side*.9, 12., .6, 3.) for side in (-1, 1)]
        links = [('start', 'goal')]
    else:
        boxes = [_box('outer-wall', 3., -2., 12., .6, 3.)]
        points.update(alt_start=(1., 2., 0.), alt_end=(5., 2., 0.))
        links = [('start', 'goal'), ('start', 'alt_start'), ('alt_start', 'alt_end'), ('alt_end', 'goal')]
    m = {
        'id': 'walk-check-' + name, 'bounds': {'min': [-4., -4., -1.], 'max': [12., 4., 4.]},
        'ground': {'z': 0.}, 'boxes': boxes, 'ramps': [],
        'sites': [{'id': 'A', 'center': GOAL, 'radius': 1.5}],
        'spawns': {'T': [{'position': START, 'yaw': 0.}]},
        'nav': {'nodes': [{'id': key, 'position': pos} for key, pos in points.items()],
                'edges': [{'from': a, 'to': b, 'kind': 'walk'} for a, b in links]},
    }
    if name == 'fixed_low_obstruction':
        # Legacy checks admit a 0.46 m step. The installed mover is limited to
        # 0.45 m, so this public barrier must be distinguished at contact.
        boxes.append(_box('low-lip', PASSAGE_X, 0., LIP_WIDTH, LIP_DEPTH, .455))
    if name == 'walkable_ramp':
        # This support intersects a low horizontal ray, yet the step sequence
        # has a real grounded crossing. It shares the alternate approach.
        m['ramps'] = [{'id': key, 'x': x, 'y': 0., 'w': 2., 'd': 1.6, 'axis': 'x', 'z0': z0, 'z1': z1}
                      for key, x, z0, z1 in (('rise', 2.5, 0., .48), ('fall', 4.5, .48, 0.))]
        m['stairs'] = [{'ramp_id': ramp['id'], 'steps': 16} for ramp in m['ramps']]
    return m


def _xy(state):
    return state.x, state.y


def _advance(mover, physics, state, action, speed, index, others=()):
    for step in range(3):
        mover.step(state, action, speed, physics, others=others, tick=360 + index*3 + step)


def _teacher(mv, mover, physics, end_tick, collider=()):
    state = mv.PlayerState(*START)
    speed = mv.max_speed('m4a1')
    for index in range(end_tick):
        _advance(mover, physics, state, {'move_forward': 1.}, speed, index, collider)
    return [float(state.x), float(state.y), float(state.z)]


def _scenario(package, name, directory, fixture_book):
    from coach.bundle import write_fps_candidate
    from coach.fps_compare import load

    m = scenario_map(name)
    map_sha = fps_engine_maps.fingerprint(m)
    _, mv, mover, physics = fps_engine_sim.runtime_map(m)
    directory.mkdir()
    asset = directory / fps_navigation_assets.ASSET
    fps_navigation_assets.build(records=[{'map': m, 'map_sha256': map_sha}], target=asset)
    asset_sha = hashlib.sha256(asset.read_bytes()).hexdigest()
    # Keep the package's actual implementation and replace only its map data
    # with the harness-authored public challenge map.
    strategy = {**fixture_book, 'default_site': 'A'}
    write_fps_candidate(directory, package.source, strategy,
                        assets={**package.assets, fps_navigation_assets.ASSET: asset.read_bytes()})
    policy = load(directory, 'obstruction_challenge')
    policy.init({'contract_id': 'rsi-fps-5.5', 'seat': 0, 'role': 0, 'seed': 419, 'weights_dir': str(directory)})

    speed = mv.max_speed('m4a1')
    state = mv.PlayerState(*START)
    obs = base_observation('attack')
    obs['map'] = m
    obs['me']['carrying_bomb'] = True
    obs['bomb'] = {'state': 'carried', 'carrier_seat': 0, 'position': START}
    collider = ((PASSAGE_X, 0., 0.),)
    removed_at = int(COLLIDER_REMOVAL_S * DECISIONS)
    unobstructed = _teacher(mv, mover, physics, 60)
    held = _teacher(mv, mover, physics, removed_at, collider) if name == 'timed_player' else None
    geometry = importlib.import_module('fpssim.geometry').MapGeom.from_static(m)
    low_ray_hit = geometry.raycast((START[0], START[1], .10), (GOAL[0], GOAL[1], .10))[0]
    crossed_control = unobstructed[0] > PASSAGE_X
    valid_fixture = (
        low_ray_hit == (name != 'timed_player')
        and crossed_control == (name != 'fixed_low_obstruction')
        and (held is None or held[0] < PASSAGE_X)
    )
    trace = []
    first_crossing = first_entry = None
    ordinary_jumps = contact_ticks = renewed = 0
    episodes = []
    episode = None
    disengaged_ticks = 0
    static_contacts = {}
    for index in range(12 * DECISIONS):
        seconds = index / DECISIONS
        obs['round_tick'] = obs['match_tick'] = 360 + index*3
        obs['bomb']['position'] = [state.x, state.y, state.z]
        obs['me'].update({key: getattr(state, key) for key in (
            'x', 'y', 'z', 'vx', 'vy', 'vz', 'yaw', 'pitch', 'grounded', 'crouch', 'movement_mode', 'ladder_id')})
        action = policy.act(copy.deepcopy(obs))
        obs.pop('map', None)
        problem = policy._comparison_action_error(action)
        if problem or getattr(policy, '_gate_empty_errors', []):
            raise ValueError(problem or 'Suppressed policy exception during obstruction challenge')
        # Retain voluntary classification telemetry for diagnosis. Physical
        # progress, obstruction episodes and verdicts do not use this field.
        exclusion = getattr(policy, 'MEM', {}).get('nav_last_exclusion')
        if exclusion:
            static_contacts[exclusion['tick']] = {key: exclusion[key] for key in ('contact', 'direction', 'target')}
        before = _xy(state)
        floor_before = state.z
        pinned = name == 'timed_player' and index < removed_at
        command_x = (action.get('move_forward', 0.)*math.cos(state.yaw) +
                     action.get('move_right', 0.)*math.sin(state.yaw))
        command_y = (-action.get('move_forward', 0.)*math.sin(state.yaw) +
                     action.get('move_right', 0.)*math.cos(state.yaw))
        _advance(mover, physics, state, action, speed, index, collider if pinned else ())
        after = _xy(state)
        displacement = math.dist(before, after)
        ordinary_jumps += bool(action.get('jump'))
        at_lip = (name == 'fixed_low_obstruction' and abs(LIP_CONTACT_X - before[0]) < .02
                  and abs(before[1]) < LIP_DEPTH/2 + PLAYER_HALF_WIDTH - .015)
        blocked = at_lip and command_x > .2 and after[0] - before[0] < .005
        if pinned and state.pinned and abs(command_x) > .2 and displacement < .005:
            contact_ticks += 1
        if blocked:
            if episode is None:
                if any(row['confirmed_s'] is not None for row in episodes):
                    renewed += 1
                norm = math.hypot(command_x, command_y)
                episode = {'start_s': seconds, 'confirmed_s': None, 'blocked_decisions': 0,
                           'contact': [float(before[0]), float(before[1])], 'floor': float(floor_before),
                           'direction': [command_x/norm, command_y/norm],
                           'selected_leg': copy.deepcopy(getattr(policy, 'MEM', {}).get('nav_leg'))}
                episodes.append(episode)
            disengaged_ticks = 0
            episode['blocked_decisions'] += 1
            if episode['blocked_decisions'] >= 8 and episode['confirmed_s'] is None:
                episode['confirmed_s'] = round(seconds + 1/DECISIONS, 2)
        elif episode is not None:
            disengaged_ticks += 1
            if disengaged_ticks >= 3 or not at_lip:
                episode = None
        if before[0] < PASSAGE_X <= after[0] and first_crossing is None:
            first_crossing = {'s': round(seconds + 1/DECISIONS, 2), 'y': round(after[1], 4), 'z': round(state.z, 4)}
        if index % 4 == 0 or blocked or pinned and state.pinned:
            trace.append({'s': seconds, 'feet': [round(float(coord), 4) for coord in (state.x, state.y, state.z)],
                          'command_x': round(command_x, 3), 'player_pinned': bool(state.pinned)})
        if math.dist((state.x, state.y, state.z), GOAL) < 1.:
            first_entry = round(seconds + 1/DECISIONS, 2)
            break
    crossed_expected = False
    if first_crossing and name == 'fixed_low_obstruction':
        crossed_expected = abs(first_crossing['y']) >= LIP_DEPTH/2 + PLAYER_HALF_WIDTH - .001
    elif first_crossing and name == 'walkable_ramp':
        crossed_expected = abs(first_crossing['y']) < .6 and first_crossing['z'] > .2
    elif first_crossing:
        # The always-commanding control above proves the player blocks passage.
        # The policy must witness contact and resume promptly after release.
        # Counting a minimum number of repeated pushes rewards staying stuck.
        crossed_expected = (contact_ticks > 0
                            and COLLIDER_REMOVAL_S < first_crossing['s']
                            <= COLLIDER_REMOVAL_S + PLAYER_RECOVERY_LIMIT_S)
    return {'scenario': name, 'ok': bool(valid_fixture and crossed_expected and first_entry is not None
                                       and not ordinary_jumps and not renewed),
            'map_sha256': map_sha, 'challenge_asset_sha256': asset_sha, 'fixture_valid': valid_fixture,
            'fixture_strategy_sha256': hashlib.sha256(render(strategy).encode()).hexdigest(),
            'low_static_ray_hit': low_ray_hit, 'straight_control_end': unobstructed, 'player_held_control_end': held,
            'player_blocked_decisions': contact_ticks, 'player_removed_s': COLLIDER_REMOVAL_S if held else None,
            'player_recovery_limit_s': PLAYER_RECOVERY_LIMIT_S if held else None,
            'first_crossing': first_crossing, 'first_goal_entry_s': first_entry, 'jump_requests': ordinary_jumps,
            'static_approaches': episodes, 'renewed_static_attempts': renewed,
            'reported_static_contacts': list(static_contacts.values()), 'trace': trace}


def challenge_report(package, output, *, fixture_book=None):
    book = package.book if fixture_book is None else fixture_book
    with tempfile.TemporaryDirectory(prefix='fps-obstruction-') as root:
        scenarios = [_scenario(package, name, Path(root) / name, book) for name in SCENARIOS]
    report = {'ok': all(row['ok'] for row in scenarios), 'package_sha256': package.sha256,
              'engine_archive_sha256': fps_engine_sim.manifest(),
              'evaluator_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              'scenarios': scenarios}
    save(output / 'challenges.json', report)
    return report


def plan_preservation_identity(archive, *, study=None):
    """Identify the candidate ZIP and deterministic preservation replay inputs."""
    from coach import fps_ct_hold_baseline, fps_plan

    candidate_identity = fps_plan.verify(archive, study=study)
    candidate = Package(archive)
    reference = fps_plan.plan_reference(schema=candidate_identity['schema'], study=study)
    fixture_book = fps_preservation_plan.BOOK
    mesh_hashes = {}
    for record in fps_engine_maps.maps():
        mapping = record['map']
        if mapping.get('boxes'):
            continue
        positions = mapping['collision'][0]['positions']
        mesh = fps_engine_sim.DATA / 'assets' / positions['path']
        if mesh.name != positions['path'] or sha(mesh) != positions['sha256']:
            raise ValueError('Retained collision mesh changed for ' + mapping['id'])
        mesh_hashes[mapping['id']] = positions['sha256']
    evaluator = ('fps_obstruction_trial.py', 'fps_preservation_plan.py', 'fps_engine_sim.py',
                 'fps_engine_maps.py', 'fps_navigation_assets.py', 'fps_compare.py', 'fps_tactics.py',
                 'gate_fps.py')
    common = {
        **fps_full_navigation.identity(candidate.source, fixture_book, agent_assets=candidate.assets),
        'fixture_strategy_sha256': fps_preservation_plan.STRATEGY_SHA256,
        'preservation_evaluator_sha256': hashlib.sha256(b''.join(
            Path(__file__).with_name(name).read_bytes() for name in evaluator)).hexdigest(),
        'simulator_manifest_sha256': sha(fps_engine_sim.ENGINE / 'install-manifest.json'),
        'mesh_hashes': mesh_hashes,
        'reset_seeds': {'standard': None, 'held_out': HELD_OUT_RESET_SEED},
        'challenge_maps': {name: fps_engine_maps.fingerprint(scenario_map(name)) for name in SCENARIOS},
    }
    if fps_plan.is_map_schema(candidate_identity['schema']):
        common['ct_hold_fixture'] = fps_ct_hold_baseline.identity(reference.identity['bundle_sha256'],
                                                                 candidate_identity['schema'])
    return {'candidate': candidate_identity,
            'reference_package_sha256': reference.identity['bundle_sha256'],
            'uploaded_reference_package_sha256': candidate_identity['reference']['bundle_sha256'],
            'fixture_sha256': hashlib.sha256(json.dumps(common, sort_keys=True).encode()).hexdigest(),
            'fixture_inputs': common}


def plan_preservation(archive, output, *, study=None):
    """Compare each fixed route and challenge for an exact plan-only package."""
    from coach import fps_ct_hold_baseline, fps_plan

    identity = plan_preservation_identity(archive, study=study)
    baseline = Package(fps_plan.plan_reference(schema=identity['candidate']['schema'], study=study).bundle)
    # Both executions use the same fixture strategy and verified runtime bytes.
    # Memoize the measurements by those inputs, independently of the submitted plans.
    common = identity['fixture_inputs']
    fixture_book = fps_preservation_plan.BOOK
    hold_options = {'ct_holds': fps_ct_hold_baseline.anchors(identity['reference_package_sha256'],
                                                           identity['candidate']['schema'])} \
        if 'ct_hold_fixture' in common else {}
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    cache_path = output / (identity['fixture_sha256'] + '.json')
    try:
        measured = json.loads(cache_path.read_bytes())
        if measured['inputs'] != common:
            raise ValueError('Preservation cache inputs changed')
    except (OSError, KeyError, ValueError, TypeError):
        with tempfile.TemporaryDirectory(prefix='fps-route-pair-', dir=output) as temporary:
            staged = Path(temporary)
            measured = {'inputs': common, 'routes': {
                split: route_report(baseline, staged / split, seed, fixture_book=fixture_book, **hold_options)
                for split, seed in common['reset_seeds'].items()
            }, 'challenges': challenge_report(baseline, staged, fixture_book=fixture_book)}
            if measured['challenges']['ok'] and all(
                report['case_count'] == 60 and not report['errors'] and not report['unavailable_cases']
                for report in measured['routes'].values()
            ):
                save(staged / 'fixture-runs.json', measured)
                (staged / 'fixture-runs.json').replace(cache_path)

    package_sha = identity['candidate']['bundle_sha256']
    routes = {split: compare_routes(report, {**report, 'package_sha256': package_sha})
              for split, report in measured['routes'].items()}
    challenges = {**measured['challenges'], 'package_sha256': package_sha,
                  'reference_package_sha256': baseline.sha256}
    return {
        'ok': all(report['ok'] for report in routes.values()) and challenges['ok'],
        'identity': identity,
        'execution': 'Shared replay inputs verified byte-for-byte after applying the same fixed fixture plans.',
        'routes': routes, 'obstruction_challenges': challenges,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--candidate', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--stage', choices=('canonical', 'held-out', 'challenges'), required=True)
    parser.add_argument('--reuse', action='store_true')
    args = parser.parse_args()
    output = args.output / args.stage
    baseline = Package(args.baseline) if args.baseline else None
    candidate = Package(args.candidate) if args.candidate else None
    if baseline and not baseline.sha256.startswith(V47_SHA256):
        parser.error('The route control must be the exact v47 ZIP')
    if args.stage == 'challenges':
        if candidate is None:
            parser.error('Supply the candidate ZIP for classifier challenges')
        result = challenge_report(candidate, output)
        print(json.dumps({'ok': result['ok'], 'scenarios': {row['scenario']: row['ok'] for row in result['scenarios']}}))
    else:
        if baseline is None:
            parser.error('Supply the v47 control ZIP for route comparison')
        seed = HELD_OUT_RESET_SEED if args.stage == 'held-out' else None
        baseline_report = route_report(baseline, output / 'baseline', seed, args.reuse)
        result = {'ok': baseline_report['case_count'] == 60 and baseline_report['errors'] == 0}
        if candidate is not None:
            candidate_report = route_report(candidate, output / 'candidate', seed, args.reuse)
            result = compare_routes(baseline_report, candidate_report)
            save(output / 'comparison.json', result)
        print(json.dumps({'ok': result['ok'], 'regressions': result.get('regressions', [])}))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
