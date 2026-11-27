"""Build and qualify a local FPS smoke plan against native grenade physics."""

import argparse
import copy
from hashlib import sha256
from io import BytesIO
from itertools import product
import json
from math import dist, hypot
from pathlib import Path
from time import process_time
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from coach import fps_engine_env, fps_engine_maps, fps_engine_sim, fps_full_navigation, fps_mirage_seat2
from coach.config import ROOT
from coach.fps_tactics import base_observation
from coach.gate_fps import action_error
from coach.public_match_data import save, sha

FIXTURE = ROOT / 'fps/tests/fixtures/fps_smoke_plan.json'
ADAPTER = Path(__file__).with_name('fps_smoke_runtime.py')
HOOK = '        _nav_record(observation, action)\n'
SMOKE = 'smokegrenade'
BLOOM_TICKS = 108
POSE = ('x', 'y', 'z', 'yaw', 'pitch', 'vx', 'vy', 'vz', 'crouch', 'grounded', 'ladder_id', 'movement_mode')


def fixtures():
    return json.loads(FIXTURE.read_bytes())


def build(parent, lineups):
    """One opt-in tactical hook. All original movement and aim source stays byte-for-byte."""
    with ZipFile(BytesIO(parent)) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    source = files['agent.py'].decode()
    if source.count(HOOK) != 1 or '_apply_smoke_plan' in source:
        raise ValueError('Unexpected smoke trial parent')
    hook = '        action = _apply_smoke_plan(observation, action)\n' + HOOK
    adapter = ADAPTER.read_text()
    source = source.replace(HOOK, hook)
    by_map = {}
    for key, lineup in lineups.items():
        map_id, side = (key, 'attack') if isinstance(key, str) else key[:2]
        by_map.setdefault(map_id, {}).setdefault(side, {})[lineup['site']] = lineup
    files['agent.py'] = (source + '\n\nSMOKE_LINEUPS = ' + repr(by_map) + '\n\n' + adapter).encode()
    output = BytesIO()
    with ZipFile(output, 'w', compression=ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
    return output.getvalue()


def grenade_system(world):
    from fpssim.grenades import GrenadeSystem

    return GrenadeSystem(world.map) if world.map.get('boxes') else GrenadeSystem(world.geometry)


def raised(point, height):
    return (*point[:2], point[2] + height)


def sightlines(world, entry, lane):
    return [(a, b) for start, end, height in product(entry['crossing_samples'], entry[lane], (.95, 1.18, 1.64))
            if dist(a := raised(start, 1.62), b := raised(end, height)) >= 2
            and not world.geometry.raycast(a, b)[0]]


def coverage(system, target_rays, open_rays, bloom_tick):
    return (sum(system.smoke_blocks(a, b, bloom_tick) for a, b in target_rays),
            sum(not system.smoke_blocks(a, b, bloom_tick) for a, b in open_rays))


def detonation(system, launch, yaw, pitch, mode, velocity=(0., 0.)):
    system.clear()
    x, y, z = launch
    system.throw(dict(x=x, y=y, z=z, seat=5, team=1, crouch=False, vx=velocity[0], vy=velocity[1]),
                 SMOKE, mode, 1, yaw=yaw, pitch=pitch)
    for tick in range(1, 361):
        for event in system.step(tick):
            if event['type'] == 'detonate' and system.smokes:
                return tick, event['position']
    return None, None


def qualify_lineup(world, entry, lineup):
    """Check the permissible release footprint before any plan can use it."""
    system = grenade_system(world)
    target_rays = sightlines(world, entry, 'threat_samples')
    open_rays = sightlines(world, entry, 'alternate_samples')
    if len(target_rays) < 3 or len(open_rays) < 3:
        raise ValueError(f'{world.name}: the checked crossing needs both threat and alternate sightlines')
    x, y, z = lineup['launch']
    radius = lineup['launch_radius']
    diagonal = radius / 2**.5
    offsets = ((0., 0.), (radius, 0.), (-radius, 0.), (0., radius), (0., -radius),
               (diagonal, diagonal), (-diagonal, diagonal), (diagonal, -diagonal), (-diagonal, -diagonal))
    angles = ((0., 0.), (-.003, .003), (.003, -.003))
    trials = []
    for offset, angle in product(offsets, angles):
        dx, dy = offset
        dyaw, dpitch = angle
        first, point = detonation(system, (x+dx, y+dy, z), lineup['yaw']+dyaw, lineup['pitch']+dpitch,
                                  lineup['mode'])
        if first is None:
            trials.append({'ok': False, 'reason': 'no detonation within six seconds'})
            continue
        blocked, intact = coverage(system, target_rays, open_rays, first+BLOOM_TICKS)
        error = dist(point, entry['target'])
        safe = blocked / len(target_rays) >= entry['minimum_threat_fraction']
        safe &= intact / len(open_rays) >= entry['minimum_alternate_fraction']
        safe &= error <= entry['max_landing_error_m']
        trials.append({'ok': bool(safe), 'landing': point, 'error_m': error, 'detonate_ticks': first-1,
                       'blocked': [blocked, len(target_rays)], 'alternate_open': [intact, len(open_rays)]})
    passing = all(trial['ok'] for trial in trials)
    guard = max((case.get('detonate_ticks', 0) for case in trials)) + BLOOM_TICKS + 12
    return {'ok': passing, 'bloom_guard_ticks': guard, 'trials': trials}


def compare_witnesses(world, lineup, pilot):
    """Use the latest game's actual first-hit rays as independent smoke controls."""
    system = grenade_system(world)
    tick, _ = detonation(system, lineup['launch'], lineup['yaw'], lineup['pitch'], lineup['mode'])
    if tick is None:
        return {'ok': False, 'rounds': []}
    results = []
    for row in pilot['rounds']:
        attacker = raised(row['attacker_position'], 1.62)
        blocked = sum(system.smoke_blocks(attacker, raised(row['own_position'], h), tick+BLOOM_TICKS)
                      for h in (.95, 1.18, 1.62))
        expect_screen = row['expected_screen']
        results.append({**row, 'screened_samples': [blocked, 3],
                        'ok': blocked == (3 if expect_screen else 0)})
    return {'ok': all(row['ok'] for row in results), 'rounds': results}


def _accept_buy(me, owns, name):
    price = {'ak47': 2700, 'm4a1': 2900, 'armor': 650, 'helmet': 1000, 'defusekit': 400, SMOKE: 300}.get(name)
    if price is None or price > me['cash'] or (name == SMOKE and owns):
        raise ValueError(f'Illegal or duplicate test purchase {name!r}')
    me['cash'] -= price
    if name in ('ak47', 'm4a1'):
        me.update(weapons=[{'id': name, 'ammo': 30}, me['weapons'][1], None], ammo=30, active_slot=0)
    elif name == 'armor':
        me['armor'] = 100
    elif name == 'helmet':
        me.update(armor=100, helmet=True)
    elif name == 'defusekit':
        me['has_kit'] = True
    else:
        owns[SMOKE] = 1


def run_entry(world, entry, agent, folder, spawn_index, *, cash=None, interrupt=False, carrier=False,
              trace=None, fuse_deadline=None, unknown_site=False):
    """Run a packaged T entry or CT retake with native movement and private smoke state."""
    system = grenade_system(world)
    target_rays = sightlines(world, entry, 'threat_samples')
    open_rays = sightlines(world, entry, 'alternate_samples')
    side = entry.get('side', 'attack')
    defending = side == 'defend'
    if cash is None:
        cash = 4300 if defending else 4000
    spawn = entry.get('reset') or world.map['spawns']['CT' if defending else 'T'][spawn_index]
    x, y, z = spawn['position']
    state = world.mv.PlayerState(x=x, y=y, z=z, yaw=spawn.get('yaw', 0.))
    seat = spawn_index if defending else 5 + spawn_index
    team = seat // 5
    who = {'seat': seat, 'team': team, 'nades': {}, 'throw_ready': 0}
    start = process_time()
    agent.init({'contract_id': 'rsi-fps-5.5', 'seat': seat, 'role': 0, 'weights_dir': str(folder)})
    init_ms = (process_time()-start)*1000
    obs = base_observation(side)
    obs.update(map=fps_full_navigation.observation_map(world.map), map_id=world.map['id'], seat=seat,
               team=team, phase='buy', buy_deadline_tick=359, bomb={'state':'held'})
    me = obs['me']
    me.update(weapons=[None, {'id': 'pistol', 'ammo': 20}, None], cash=cash, armor=0, helmet=False,
              active_slot=1, ammo=20, carrying_bomb=carrier, has_kit=False)
    throws = []
    buys = []
    primes = []
    cancels = []
    restored_contact_action = False
    first_crossing = first_site = landed = None
    bloom_coverage = None
    crossing_position = None
    pause_started = None
    callback_ms = []
    flight_data = []
    cx, cy, cz = entry['crossing']
    dx, dy = entry['crossing_direction']
    site = next(site for site in world.map['sites'] if site['id'] == entry['site'])
    if entry.get('teammate_execute') and not carrier:
        # The existing support policy favors a teammate's two repeated plants.
        # Warm it with legal post-round snapshots and exercise normal act.
        for index in (0, 1):
            previous = {**obs, 'round_index': index, 'phase': 'post',
                        'bomb': {'state': 'planted', 'site': entry['site'], 'position': site['center']}}
            agent.act(copy.deepcopy(previous))
        obs['round_index'] = 2
        obs['bomb'] = {'state': 'held', 'carrier': 5 + (spawn_index+1)%5, 'position': list(spawn['position'])}
    planted = {'state': 'planted', 'site': None if unknown_site else entry['site'],
               'position': site['center'], 'fuse_end_tick': fuse_deadline or 360 + 40*60}
    objective = {'mode': 'retake', 'goal': site['center']}
    defuse_ticks = 0
    defuse_completed = None
    prev_projection = (x-cx)*dx + (y-cy)*dy
    for tick in range(0, 360 + 60*48, 3):
        obs['round_tick'] = obs['match_tick'] = tick
        if tick >= 360:
            obs['phase'] = 'live'
            if defending:
                if tick >= planted['fuse_end_tick']:
                    break
                obs['bomb'] = planted
        me.update({key: getattr(state, key) for key in POSE})
        me.update(throw_ready=who['throw_ready'], throwable_kinds=list(who['nades']))
        if interrupt and primes and tick - primes[0] == 3:
            obs['visible'] = [{'seat': 7 if defending else 2, 'x': me['x']+3, 'y': me['y'], 'z': me['z'],
                               'alive': True, 'parts': ['head', 'chest']}]
        else:
            obs['visible'] = []
        clock = process_time()
        action = agent.act(copy.deepcopy(obs))
        callback_ms.append((process_time()-clock)*1000)
        obs.pop('map', None)
        error = action_error(action)
        if error or getattr(agent, '_gate_empty_errors', []):
            raise ValueError(error or 'Packaged agent suppressed an exception')
        if action.get('throw_state') == 'prime':
            primes.append(tick)
        if action.get('throw_state') == 'cancel':
            cancels.append(tick)
        if obs['visible'] and action.get('throw_state') == 'cancel':
            restored_contact_action = bool(action.get('fire') or action.get('yaw_rate') or action.get('pitch_rate'))
        if action.get('buy'):
            if tick > obs['buy_deadline_tick']:
                raise ValueError('Buy requested after published deadline')
            buys.append(action['buy'])
            _accept_buy(me, who['nades'], action['buy'])
        if obs['phase'] == 'buy':
            continue
        if (pause_started is None and first_crossing is None
                and (agent.MEM.get('smoke_attempt') or {}).get('phase') == 'align'):
            pause_started = tick
        speed = world.mv.max_speed((me['weapons'][me['active_slot']] or {})['id'])
        defusing = (defending and action.get('use') == 'defuse' and
                    dist((state.x,state.y,state.z), site['center']) < 2.5 and
                    fps_full_navigation.objective_ready(world, state, objective, defuse_ticks))
        if trace is not None:
            trace.append((tick,me['x'],me['y'],me['z'],me['vx'],me['vy'],me['vz'],me['grounded'],
                          bool(agent.MEM.get('peek')), bool(action.get('jump') or action.get('crouch')),
                          bool(action.get('move_forward') or action.get('move_right'))))
        for sub in (1, 2, 3):
            now = tick + sub
            world.mover.step(state, action, speed, world.physics, tick=now, objective_locked=defusing)
            who.update({key: getattr(state, key) for key in POSE})
            for release in system.handle_throw(who, action, now):
                throws.append(release)
                flight_data.append({'position': [state.x, state.y, state.z], 'yaw': state.yaw, 'pitch': state.pitch,
                                    'vx': state.vx, 'vy': state.vy, 'vz': state.vz})
            for event in system.step(now):
                if event['type'] == 'detonate' and event['kind'] == SMOKE and system.smokes:
                    landed = event
            if landed and now == landed['match_tick'] + BLOOM_TICKS:
                # Early utility can expire before the agent reaches its objective.
                bloom_coverage = coverage(system, target_rays, open_rays, now)
            projection = (state.x-cx)*dx + (state.y-cy)*dy
            lateral = abs((state.x-cx)*dy - (state.y-cy)*dx)
            if (first_crossing is None and prev_projection < 0 <= projection and lateral < entry['crossing_width_m']
                    and abs(state.z-cz) < .75):
                first_crossing = now
                crossing_position = [state.x, state.y, state.z]
            prev_projection = projection
            if first_site is None and dist([state.x, state.y, state.z], site['center']) < site['radius']:
                first_site = now
            defuse_ticks = defuse_ticks + 1 if defusing else 0
            if defending and defuse_ticks >= (300 if me['has_kit'] else 600):
                defuse_completed = now
        if (defuse_completed if defending else first_site is not None) and (not throws or landed):
            break
    timing = {'buy': buys, 'primes': primes, 'cancels': cancels, 'throw_ticks': [e['match_tick'] for e in throws],
              'stage_tick': pause_started, 'detonate_tick': landed['match_tick'] if landed else None,
              'crossing_tick': first_crossing, 'site_tick': first_site, 'defuse_tick': defuse_completed,
              'crossing_position': crossing_position, 'release_state': flight_data,
              'returned_to_contact_action': restored_contact_action, 'init_cpu_ms': init_ms,
              'first_callback_cpu_ms': callback_ms[0],
              'callback_max_cpu_ms': max(callback_ms[1:], default=0.),
              'callback_max_tick': 3 * max(range(1, len(callback_ms)), key=callback_ms.__getitem__, default=0),
              'callback_total_cpu_ms': sum(callback_ms)}
    if landed:
        bloom = landed['match_tick'] + BLOOM_TICKS
        screened, intact = bloom_coverage or (0, 0)
        timing.update(landing=landed['position'], full_bloom_tick=bloom,
                      blocked=[screened, len(target_rays)], alternate_open=[intact, len(open_rays)],
                      crossing_after_full_bloom=first_crossing is not None and first_crossing >= bloom,
                      crossing_while_active=first_crossing is not None and first_crossing < landed['match_tick']+1080)
    return timing


def passing_entry(entry, run):
    if not run.get('crossing_after_full_bloom') or not run.get('crossing_while_active'):
        return False
    blocked, target = run.get('blocked', (0, 1))
    intact, alternate = run.get('alternate_open', (0, 1))
    defending = entry.get('side') == 'defend'
    purchases = ['m4a1', 'armor', 'defusekit'] if defending else ['ak47', 'helmet']
    return (run['buy'] == [*purchases, SMOKE] and len(run['primes']) == len(run['throw_ticks']) == 1
            and run['site_tick'] is not None
            and (not defending or run['defuse_tick'] is not None and run['defuse_tick'] < 360+40*60)
            and dist(run['landing'], entry['target']) <= entry['max_landing_error_m']
            and blocked / target >= entry['minimum_threat_fraction']
            and intact / alternate >= entry['minimum_alternate_fraction']
            and run['callback_max_cpu_ms'] < 50 and run['first_callback_cpu_ms'] < 1000
            and run['init_cpu_ms'] < 2000)


def run_matrix(parent_path, fixture_path, output, selected):
    """Evaluate each map, side and objective separately in one compiled ZIP."""
    fixture = json.loads(fixture_path.read_bytes())
    parent = parent_path.read_bytes()
    if sha256(parent).hexdigest() != fixture['parent_sha256']:
        raise ValueError('The parent ZIP differs from the smoke matrix fixture')
    records = {r['map']['id']: r for r in fps_engine_maps.maps()}
    expected = {(map_id, side, site) for map_id in records
                for side, site in product(('attack', 'defend'), ('A', 'B'))
                if not selected or map_id.split('-')[0] in selected}
    entries = {(row['map_id'], row['side'], row['site']): row for row in fixture['entries']
               if (row['map_id'], row['side'], row['site']) in expected}
    if len(entries) != len(expected):
        raise ValueError(f'Smoke matrix is missing {sorted(expected - entries.keys())}')
    worlds = {}
    for map_id, _, _ in entries:
        if map_id not in worlds:
            worlds[map_id] = fps_engine_env.World(records[map_id])
    lineups, cases = {}, {}
    for key, entry in entries.items():
        map_id, side, site = key
        if records[map_id]['map_sha256'] != entry['map_sha256']:
            raise ValueError(f'{map_id}: map geometry differs from the smoke matrix')
        lineup = {**entry['lineup'], 'map_sha256': entry['map_sha256'], 'site': site}
        calibration = qualify_lineup(worlds[map_id], entry, lineup)
        if side == 'attack' and map_id.startswith('molo-') and site == 'B':
            witness = compare_witnesses(worlds[map_id], lineup, fixture['pilot'])
            calibration['hosted_first_hit_rays'] = witness
            calibration['ok'] &= witness['ok']
        cases[key] = {'calibration': calibration}
        if calibration['ok']:
            lineups[key] = {**lineup, 'bloom_guard_ticks': calibration['bloom_guard_ticks']}
        print(map_id, side, site, 'lineup passed' if key in lineups else 'lineup rejected', flush=True)

    package = output / 'candidate.zip'
    package.write_bytes(build(parent, lineups))
    for archive, label in ((parent_path, 'control'), (package, 'candidate')):
        with fps_mirage_seat2._package_folder(archive) as folder, fps_mirage_seat2._policy(folder) as agent:
            for key, entry in entries.items():
                world = worlds[key[0]]
                defending = key[1] == 'defend'
                trace = [] if label == 'candidate' else None
                runs = [
                    run_entry(world, entry, agent, folder, n, trace=trace if index == 0 else None)
                    for index, n in enumerate(entry['spawn_indices'] * entry.get('repeats', 1))
                ]
                report = cases[key]
                report[label] = runs
                if label == 'control':
                    continue
                if runs[0]['stage_tick'] is not None:
                    begin = runs[0]['stage_tick'] - 120
                    end = runs[0]['site_tick'] or float('inf')
                    report['example_route'] = [row[:4] for row in trace[::5] if begin <= row[0] <= end]
                if key not in lineups:
                    report['passed'] = False
                    continue
                spawn = entry['spawn_indices'][0]
                extra = {'economy': run_entry(world, entry, agent, folder, spawn, cash=800),
                         'contact': run_entry(world, entry, agent, folder, spawn, interrupt=True)}
                protected = (not extra['economy']['buy'] and not extra['economy']['throw_ticks']
                             and len(extra['contact']['cancels']) == 1 and not extra['contact']['throw_ticks']
                             and extra['contact']['returned_to_contact_action'])
                if defending:
                    finish = report['control'][0]['defuse_tick']
                    if finish:
                        deadline = min(finish + 120, 360 + 40*60)
                        extra['short_fuse'] = run_entry(world, entry, agent, folder, spawn, fuse_deadline=deadline)
                        extra['unknown_site'] = run_entry(world, entry, agent, folder, spawn, unknown_site=True)
                        late = extra['short_fuse']
                        protected &= (not late['primes'] and bool(late['defuse_tick'])
                                      and late['defuse_tick'] <= deadline and not extra['unknown_site']['primes'])
                    else:
                        protected = False
                else:
                    extra['carrier'] = run_entry(world, entry, agent, folder, spawn, carrier=True)
                    protected &= SMOKE not in extra['carrier']['buy'] and not extra['carrier']['throw_ticks']
                report['guards'] = extra
                outcome = 'defuse_tick' if defending else 'site_tick'
                report['passed'] = bool(protected and all(
                    control[outcome] and candidate[outcome]
                    and candidate[outcome] - control[outcome] <= 9*60
                    and passing_entry(entry, candidate)
                    for control, candidate in zip(report['control'], runs, strict=True)))
                print(*key, 'closed loop', report['passed'], flush=True)

    engine = Path(__import__('fpssim.grenades', fromlist=['__file__']).__file__)
    report = {'schema': 2, 'ok': all(case['passed'] for case in cases.values()),
              'cases': {':'.join(key): value for key, value in cases.items()},
              'identity': {'parent_sha256': sha(parent_path), 'bundle_sha256': sha(package),
                           'fixture_sha256': sha(fixture_path), 'adapter_sha256': sha(ADAPTER),
                           'simulator_manifest_sha256': sha(fps_engine_sim.ENGINE / 'install-manifest.json'),
                           'grenade_engine_sha256': sha(engine), 'evaluator_sha256': sha(Path(__file__)),
                           'maps': {mid: records[mid]['map_sha256'] for mid in worlds}}}
    save(output / 'smoke-qualification.json', report)
    return int(not report['ok'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('parent', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--maps', nargs='+')
    parser.add_argument('--site-matrix', type=Path, help='versioned 20-case map, side and site fixture')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.site_matrix:
        return run_matrix(args.parent, args.site_matrix, args.output, args.maps)
    fixture = fixtures()
    parent = args.parent.read_bytes()
    if sha256(parent).hexdigest() != fixture['parent_sha256']:
        parser.error('Parent ZIP differs from the versioned trial')
    entries = {row['map_id']: row for row in fixture['entries']}
    records = {row['map']['id']: row for row in fps_engine_maps.maps()}
    worlds = {}
    lineups = {}
    reports = {}
    for map_id, entry in entries.items():
        short = map_id.split('-')[0]
        if args.maps and short not in args.maps:
            continue
        record = records[map_id]
        if record['map_sha256'] != entry['map_sha256']:
            raise ValueError(f'{map_id}: map geometry differs from smoke fixture')
        world = worlds[map_id] = fps_engine_env.World(record)
        lineup = {**entry['lineup'], 'map_sha256': entry['map_sha256'], 'site': entry['site']}
        calibration = qualify_lineup(world, entry, lineup)
        reports[map_id] = {'calibration': calibration}
        witness = compare_witnesses(world, lineup, fixture['pilot']) if short == 'molo' and calibration['ok'] else None
        if witness:
            reports[map_id]['hosted_first_hit_rays'] = witness
        if calibration['ok'] and (witness is None or witness['ok']):
            lineups[map_id] = {**lineup, 'bloom_guard_ticks': calibration['bloom_guard_ticks']}
        print(map_id, 'lineup pass' if map_id in lineups else 'lineup rejected', flush=True)
    package = args.output / 'candidate.zip'
    package.write_bytes(build(parent, lineups))
    for archive in (args.parent, package):
        with fps_mirage_seat2._package_folder(archive) as folder, fps_mirage_seat2._policy(folder) as agent:
            for map_id, world in worlds.items():
                entry = entries[map_id]
                runs = [run_entry(world, entry, agent, folder, n) for n in entry['spawn_indices']]
                control = archive == args.parent
                report = reports[map_id]
                report['control' if control else 'candidate'] = runs
                if not control:
                    if map_id in lineups:
                        spawn = entry['spawn_indices'][0]
                        eco = run_entry(world, entry, agent, folder, spawn, cash=800)
                        carrier = run_entry(world, entry, agent, folder, spawn, carrier=True)
                        contact = run_entry(world, entry, agent, folder, spawn, interrupt=True)
                        report['guards'] = {'eco': eco, 'carrier': carrier, 'contact': contact}
                        checks = (not eco['buy'] and not eco['throw_ticks']
                                  and carrier['buy'] == ['ak47', 'helmet'] and not carrier['throw_ticks']
                                  and len(contact['cancels']) == 1 and not contact['throw_ticks']
                                  and contact['returned_to_contact_action'])
                        report['entry_passed'] = bool(checks and all(
                            control['site_tick'] and candidate['site_tick']
                            and 0 <= candidate['site_tick']-control['site_tick'] <= 9*60
                            and passing_entry(entry, candidate)
                            for control, candidate in zip(report['control'], runs, strict=True)))
                    else:
                        report['entry_passed'] = False
                    print(map_id, 'entry', report['entry_passed'], [r.get('crossing_tick') for r in runs],
                          [r.get('landing') for r in runs], flush=True)
    native = Path(__import__('fpssim.grenades', fromlist=['__file__']).__file__)
    verdict = {'schema': 1, 'ok': all(row.get('entry_passed') for row in reports.values()), 'maps': reports,
               'identity': {'parent_sha256': sha(args.parent), 'bundle_sha256': sha(package),
                            'fixture_sha256': sha(FIXTURE), 'adapter_sha256': sha(ADAPTER),
                            'simulator_manifest_sha256': sha(fps_engine_sim.ENGINE / 'install-manifest.json'),
                            'grenade_engine_sha256': sha(native), 'evaluator_sha256': sha(Path(__file__)),
                            'maps': {map_id: entries[map_id]['map_sha256'] for map_id in worlds}}}
    save(args.output / 'smoke-qualification.json', verdict)
    return int(not verdict['ok'])


if __name__ == '__main__':
    raise SystemExit(main())
