"""Replay archived public AGX winner controls through the Mac physics model."""

import argparse
from bisect import bisect_right
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from coach import public_match_data, racing_coverage, racing_distance_runner, racing_ghost_tasks, training
from coach.replay_racing import action_error
from model import REG, check_design


FIELD_NAMES = {
    'aero': {'front_wing': 'front_wing', 'rear_wing': 'rear_wing'},
    'mass': {'ballast_kg': 'ballast_kg', 'weight_front_pct': 'weight_front_pct'},
    'gearbox': {'gear_ratios': 'ratios', 'final_drive': 'final_drive'},
    'brakes': {'brake_bias_front_pct': 'bias_front_pct'},
    'cooling': {'radiator_opening': 'radiator_opening'},
    'power_unit': {'fuel_load_kg': 'fuel_load_kg', 'ers_harvest_level': 'ers_harvest_level'},
    'tyres': {'start_compound': 'start_compound'},
}
START_COLUMNS = ('x', 'y', 'yaw', 'speed_mps', 'gear', 'steer', 'tyre_temp_c', 'ride_height_mm',
                 'tyre_wear', 'fuel_kg', 'ers_soc_mj', 'g_lat', 'g_long', 'throttle', 'aero_mode')
CONTROL_SOURCE = {'steering_angle_rad': 'steer', **{name:name for name in ('throttle', 'brake',
                  'ers_mode', 'aero_mode', 'override_active', 'aid_active')}}
MAX_ERROR_S = 3.0


class RecordedControls:
    def __init__(self, columns, rows, initial, race_start, pit_events):
        sampled = [dict(zip(columns, row, strict=True)) for row in rows]
        self.ticks = [row['tick'] - race_start for row in sampled]
        if not self.ticks or not 0 <= self.ticks[0] <= 4 or any(
                not 0 < b - a <= 18 for a, b in zip(self.ticks, self.ticks[1:])):
            raise ValueError('Winner control samples are missing at race start or have a gap.')
        self.last_tick = self.ticks[-1]
        self.initial = initial
        self.wheels = [row['steering_angle_rad'] for row in sampled]
        scale = REG['chassis.steer_max_rad']
        self.commands = [dict(throttle=row['throttle'], brake=row['brake'],
                              steer=max(-1., min(1., wheel / scale)), ers_mode=row['ers_mode'],
                              aero_mode=row['aero_mode'], override=bool(row['override_active']),
                              aid=bool(row['aid_active'])) for row, wheel in zip(sampled, self.wheels)]
        if any(action_error(action) for action in self.commands):
            raise ValueError('Winner recording contains an invalid command.')
        # A frame reports the pedals used to reach it. Anchor those values to
        # the preceding 30 Hz driver decision, shared by two physics ticks.
        pedals = {max(0, (tick - 1) // 2 * 2): (action['throttle'], action['brake'])
                  for tick, action in zip(self.ticks, self.commands, strict=True)}
        self.pedal_ticks = sorted(pedals)
        self.pedal_values = [pedals[tick] for tick in self.pedal_ticks]
        # The public mode flips when the wing passes half travel. Replay the
        # inferred command early enough for the actuator to reach that midpoint.
        half_switch_ticks = REG['aero.xmode_switch_time_s'] / (2 * REG['engine.tick_s'])
        modes = [action['aero_mode'] for action in self.commands]
        self.aero_command_ticks = []
        self.aero_command_modes = modes[:1]
        for begin, end, previous, current in zip(self.ticks, self.ticks[1:], modes, modes[1:]):
            if previous != current:
                self.aero_command_ticks.append((begin + end) / 2 - half_switch_ticks)
                self.aero_command_modes.append(current)
        entries = [e for e in pit_events if e['kind'] == 'pit_entry']
        exits = [e for e in pit_events if e['kind'] == 'pit_exit']
        self.stops = [(a['tick'] - race_start - 120, b['tick'] - race_start, a['payload']['requested_compound'])
                      for a, b in zip(entries, exits, strict=True)]

    def initial_state(self, track, fixture):
        state = {**fixture, **{k:self.initial[k] for k in START_COLUMNS}}
        station = float(track.project(state['x'], state['y'])[0])
        distance = station - track.L if station > track.L / 2 else station
        return dict(state, s=station, distance=distance, vx=state['speed_mps'], vy=0.0, yaw_rate=0.0)

    def pedals(self, tick):
        decision = tick // 2 * 2
        index = max(0, bisect_right(self.pedal_ticks, decision) - 1)
        throttle, brake = self.pedal_values[index]
        if (decision == self.pedal_ticks[index] + 2 and index + 1 < len(self.pedal_ticks)
                and self.pedal_ticks[index + 1] == decision + 2):
            next_throttle, next_brake = self.pedal_values[index + 1]
            throttle = (throttle + next_throttle) / 2
            brake = (brake + next_brake) / 2
        return throttle, brake

    def action(self, tick):
        index = max(0, bisect_right(self.ticks, tick) - 1)
        wheel = self.wheels[index]
        if self.ticks[index] < tick and index + 1 < len(self.ticks):
            fraction = (tick - self.ticks[index]) / (self.ticks[index + 1] - self.ticks[index])
            wheel += fraction * (self.wheels[index + 1] - wheel)
        compound = next((compound for begin, end, compound in self.stops if begin <= tick <= end), None)
        aero = self.aero_command_modes[bisect_right(self.aero_command_ticks, tick)]
        throttle, brake = self.pedals(tick)
        return {**self.commands[index], 'throttle':throttle, 'brake':brake, 'aero_mode':aero,
                'pit_request':compound is not None, 'pit_compound':compound}, wheel


def _load(path):
    return json.loads(Path(path).read_bytes())


def _verified_source(roots, mid, name, expected):
    for root in roots:
        for path in (root/mid/f'{name}.download', root/f'{mid}.{name}.jsonl'):
            if path.is_file() and public_match_data.sha(path) == expected:
                return path
    raise FileNotFoundError(f'No hash-verified public {name} file for {mid}.')


def _winner_design(template, public_build, track):
    design = deepcopy(template)
    expected = {'ride_height_mm'} | {name for fields in FIELD_NAMES.values() for name in fields}
    if set(public_build) != expected:
        raise ValueError('Public car build fields differ from the archive schema.')
    for group, names in FIELD_NAMES.items():
        for official, local in names.items():
            design[group][local] = public_build[official]
    design['ride_height_mm'] = dict(zip(('front', 'rear'), public_build['ride_height_mm'], strict=True))
    if errors := check_design(design, track):
        raise ValueError(f'Public winner design violates local track checks: {errors}')
    return design


def _prepare_replay(store, roots, columns, winner):
    mid = winner['match_id']
    seat = winner['winner_seat']
    digests = winner['source_hashes_sha256']
    files = {name:_verified_source(roots, mid, name, digests[name]) for name in ('static', 'frames', 'events')}
    metadata = next(r['metadata'] for r in public_match_data.rows(files['static']) if r['type'] == 'initial_metadata')
    official_car = next(car for car in metadata['cars'] if car['seat'] == seat)
    if (metadata['game_id'], metadata['track']['id'], metadata['race_laps'], official_car['design_summary']) != (
            'racing', winner['track'], 4, winner['build']):
        raise ValueError('Winner build or track differs from the verified public setup.')
    events = [r for r in public_match_data.rows(files['events']) if r.get('phase') == 'race']
    start_event = next((r for r in events if r['kind'] == 'lights_out'), None)
    start = (start_event or next(r for r in events if r['kind'] == 'phase_start'))['tick']
    finish = next(r for r in events if r['kind'] == 'finished' and seat in r['seats'])
    result = finish['payload']
    if ((result['position'], result['lap']) != (1, 4)
            or abs(result['total_time_s'] - winner['official_finish_s']) > .002):
        raise ValueError('Winner benchmark time differs from the verified race result.')
    pit_keys = ('tick', 'kind', 'payload')
    official_pits = [{k:r[k] for k in pit_keys} for r in events
                     if r['kind'] in ('pit_request', 'pit_entry', 'pit_exit') and seat in r['seats']]
    if official_pits != [{k:r[k] for k in pit_keys} for r in winner['pit_events']]:
        raise ValueError('Winner pit commands differ from the verified events.')
    trace = winner['control_trace']
    tick_column = columns.index('tick')
    control_indices = [(columns.index(k), raw) for k, raw in CONTROL_SOURCE.items()]
    traffic = []
    initial = None
    for frame in public_match_data.rows(files['frames']):
        stamp = frame.get('tick', -1)
        if frame.get('phase') != 'race' or stamp < start:
            continue
        if stamp > finish['tick']:
            break
        car = next(c for c in frame['cars'] if c['seat'] == seat)
        index = len(traffic)
        if index >= len(trace) or trace[index][tick_column] != stamp or any(
                trace[index][i] != car[raw] for i, raw in control_indices):
            raise ValueError('Winner command tape differs from the verified public frames.')
        if initial is None:
            initial = car
        neighbours = [[c['s'], c['x'], c['y']] for c in frame['cars']
                      if c['seat'] != seat and c['status'] == 'racing' and not c['in_pit']]
        traffic.append([stamp-start, neighbours])
    if initial is None or len(traffic) != len(trace):
        raise ValueError('Winner command tape is incomplete.')
    identity = dict(match_id=mid, track=winner['track'], weather=winner['weather_profile'],
                    elapsed_s=winner['official_finish_s'])
    racing_ghost_tasks.retain_weather(store, identity, files, {k:{'sha256':digests[k]} for k in files})
    weather_path = racing_ghost_tasks.weather_path(store, mid)
    weather = _load(weather_path)
    if (weather['frame_sha256'] != digests['frames'] or weather['event_sha256'] != digests['events']):
        raise ValueError('Winner weather tape does not match the verified public sources.')
    return RecordedControls(columns, trace, initial, start, winner['pit_events']), weather, traffic


def benchmark(store, catalogue_path, bundle_path, raw_roots, output):
    catalogue = _load(catalogue_path)
    controls = catalogue['control_trace_columns']
    winners = catalogue['winners']
    if not winners or any(w['completed_laps'] != 4 for w in winners.values()):
        raise ValueError('The current benchmark must contain four-lap winners.')
    with ZipFile(bundle_path) as archive:
        template = json.loads(archive.read('design.json'))['design']
    report = dict(evaluator=racing_coverage.fingerprint(), protocol_sha256=public_match_data.sha(Path(__file__)),
                  catalogue_sha256=public_match_data.sha(catalogue_path),
                  base_design_bundle_sha256=public_match_data.sha(bundle_path), tolerance_s=MAX_ERROR_S,
                  complete=False, accepted=0, total_benchmarks=len(winners), cases=[])
    for slot, winner in sorted(winners.items()):
        track, profile = winner['track'], winner['weather_profile']
        if slot != f'{track}:{profile}:4':
            raise ValueError('Winner case identity does not match its archived slot.')
        replay, weather, traffic = _prepare_replay(store, raw_roots, controls, winner)
        design = _winner_design(template, winner['build'], track)
        with TemporaryDirectory() as folder:
            design_book = Path(folder)/'winner.zip'
            with ZipFile(design_book, 'w') as archive:
                archive.writestr('design.json', json.dumps({'design':design}))
            with racing_coverage.sim_slot():
                result = racing_distance_runner.simulate(design_book, track, profile, replay=replay,
                                                         recorded_weather=weather, recorded_traffic=traffic)
        official_s = winner['official_finish_s']
        clean_finish = (result['end'] == 'finished' and result['completed_laps'] == 4
                        and result['clean'] and result['dry_compound_rule_met'])
        error = result['elapsed_s'] - official_s if clean_finish else None
        passed = error is not None and abs(error) <= MAX_ERROR_S
        report['cases'].append(dict(slot=slot, match_id=winner['match_id'], official_s=official_s,
                                   source_hashes=winner['source_hashes_sha256'], public_build=winner['build'],
                                   sim=result, error_s=error, passed=passed))
        report['accepted'] += int(passed)
        training._save(output, report)
        print(slot, result['end'], result['completed_laps'], error, flush=True)
    report['complete'] = True
    training._save(output, report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalogue', type=Path, required=True)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--recordings', type=Path, action='append', default=[])
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    store = training.STORE.parent
    roots = [store/'recordings'/'racing', *args.recordings]
    report = benchmark(store, args.catalogue, args.bundle, roots, args.output)
    print(f"{report['accepted']}/{report['total_benchmarks']} within {MAX_ERROR_S:g} seconds", flush=True)


if __name__ == '__main__':
    main()
