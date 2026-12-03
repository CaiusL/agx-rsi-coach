"""Compare two driver ZIPs against the installed native Mac multicar field."""

from argparse import ArgumentParser
from bisect import bisect_left, bisect_right
from collections import defaultdict, deque
import hashlib
import json
import math
from pathlib import Path
import sys
from unittest.mock import patch

import numpy as np

from coach import racing_incident, racing_simulator
from coach.racing_traffic import RaceTraffic


ANCHOR_INTERVAL_TICKS = 300
ANCHOR_CLEARANCE_M = 180.


def _native_backend():
    root = racing_simulator.INSTALLATION
    original = sys.path.copy()
    # Both distributions use bare module names for their reference physics.
    with patch.dict(sys.modules):
        for name in ('model', 'track', 'race_rules'):
            sys.modules.pop(name, None)
        sys.path[:0] = [str(root), str(root / 'sim/ref')]
        try:
            import multi_car_env
            import ref_env
        finally:
            sys.path[:] = original
    return multi_car_env, ref_env.MD.REG


def _distance(car, length, phase_tick):
    distance = car['lap'] * length + car['s']
    if car['lap'] == 0 and phase_tick < 600 and car['s'] > length - 200:
        distance -= length
    return distance


def _actor_config(native, seat, car, build=None):
    return native.ActorConfig(str(seat), int(seat), build=build, x=car['x'], y=car['y'],
                              yaw=car['yaw'], speed=car['speed_mps'], delta=car['steer'], gear=car['gear'],
                              pre_spool_ice=car['throttle'], fuel=car['fuel_kg'], soc=car['ers_soc_mj'],
                              wear=car['tyre_wear'], ts=car['tyre_temp_c'],
                              tc=[temp - 6.3 for temp in car['tyre_temp_c']])


class RivalLine:
    """Spatial feedforward and feedback from an official rival's public trace."""

    def __init__(self, frames, length):
        self.frames = frames
        self.ticks = [tick for tick, _ in frames]
        self.distances = np.maximum.accumulate(
            [_distance(car, length, tick) for tick, car in frames])

    def observed(self, phase_tick):
        i = bisect_right(self.ticks, phase_tick) - 1
        if i >= 0 and phase_tick - self.ticks[i] <= 3:
            return self.frames[i]
        return None

    def action(self, distance, car, speed_cap, steering_limit):
        i = min(len(self.distances) - 1, bisect_left(self.distances, distance))
        reference = self.frames[i][1]
        speed = math.hypot(car.vx, car.vy)
        error = min(reference['speed_mps'], speed_cap) - speed
        yaw = reference['yaw']
        lateral = -math.sin(yaw) * (car.x - reference['x']) + math.cos(yaw) * (car.y - reference['y'])
        heading = math.remainder(yaw - car.yaw, math.tau)
        steer = reference['steer'] + .55 * heading - math.atan2(lateral, speed + 8)
        brake = max(0., min(1., reference['brake'] - .20 * error))
        throttle = 0. if brake > .05 else max(0., min(1., reference['throttle'] + .18 * error))
        return dict(throttle=throttle, brake=brake, steer=max(-1., min(1., steer / steering_limit)),
                    ers_mode=int(reference['ers_mode']), aero_mode=int(reference['aero_mode']))


def _recorded_pit(track, entry, exit_frame):
    entry_tick, entry_car = entry
    exit_tick, _ = exit_frame
    distance = _distance(entry_car, track.L, entry_tick)
    entry_s = track.pit['entry_s']
    entry_distance = distance + math.remainder(entry_s - entry_car['s'], track.L)
    return entry_distance, exit_tick - entry_tick, exit_frame


def _following_cap(car, rivals, length):
    """Allow a faster simulated rival to brake for any road user in its path."""
    s, n, speed = car
    limit = math.inf
    for station, offset, other_speed in rivals:
        gap = math.remainder(station - s, length)
        if not (0. < gap < 55. and abs(offset - n) < 2.5):
            continue
        # Leave one car length plus a time gap; retain room to brake.
        available = max(0., gap - 6.5 - .35 * speed)
        limit = min(limit, math.sqrt(other_speed ** 2 + 9. * available),
                    max(0., other_speed + (gap - 6.5 - .45 * speed) / .8))
    return limit


class NativeField(RaceTraffic):
    """Live rival dynamics with the standard harness driver and race rules."""

    def __init__(self, track, trace, public, *, grid, metadata, finish_tick, native, steering_limit,
                 continuous_field=False):
        lights = grid['tick'] - grid['phase_tick']
        frame_path = racing_incident.verified_path({'files': public['source_files']}, 'frames')
        static = racing_incident.verified_path({'files': public['source_files']}, 'static')
        scene = next(racing_incident.rows(static))
        builds = {c['seat']: c['design_summary'] for c in scene['metadata']['cars']}
        by_seat = {seat: [] for seat in builds if seat != public['our_seat']}
        pit_in = {}
        pit_stops = defaultdict(deque)
        seeds = {}
        weather = {}
        for frame in racing_incident.rows(frame_path):
            t = frame['tick']
            if frame['phase'] != 'race':
                continue
            if t > lights + finish_tick + 5:
                break
            if t < grid['tick'] - 4:
                continue
            weather[t] = frame['weather']
            for car in frame['cars']:
                seat = car['seat']
                if seat not in by_seat or car['status'] != 'racing':
                    continue
                row = frame['phase_tick'], car
                if car['in_pit']:
                    pit_in.setdefault(seat, row)
                    continue
                if seat in pit_in:
                    pit_stops[str(seat)].append(_recorded_pit(track, pit_in.pop(seat), row))
                by_seat[seat].append(row)
                if t <= grid['tick'] + (1 if grid['phase_tick'] == 0 else 0):
                    seeds[seat] = frame['phase_tick'], car
        if not weather or max(weather) < lights + finish_tick:
            raise ValueError('The verified weather does not span the grid comparison.')
        if not seeds:
            raise ValueError('The verified field has no active rivals at the requested checkpoint.')
        if min(weather) > grid['tick']:
            if grid['phase_tick'] or min(weather) != grid['tick'] + 1:
                raise ValueError('No verified weather at the requested checkpoint.')
            weather[grid['tick']] = grid['weather']
        self.track, self.trace, self.seat = track, trace, public['our_seat']
        self.metadata, self.checkpoint = metadata, grid
        self.frames, self.ticks = weather, tuple(sorted(weather))
        self.native, self.steering_limit = native, steering_limit
        self.track_length = track.L
        self.lines = {str(seat): RivalLine(by_seat[seat], track.L) for seat in seeds}
        self.pending_pits = {actor: pit_stops[actor] for actor in self.lines}
        self.pitting = {}
        self.last_pit_exit = {}
        self.rival_pit_transits = []
        self.finished = set()
        actors = [_actor_config(native, seat, car, builds[seat]) for seat, (_, car) in seeds.items()]
        self.field = native.MultiCarRaceSim(track.id, actors, dt_ctrl=1/60, enable_wake=False,
                                             contact_mode='report')
        for seat, (phase_tick, car) in seeds.items():
            self._set_rival_progress(str(seat), phase_tick, car)
        self.gaps = {}
        self.wall = math.inf
        self.near_calls = self.slow_calls = 0
        self.contact = None
        self.rival_incidents = {}
        self.ego = None
        self.next_tick = grid['tick']
        self.field_only_ticks = 0
        self.continuous_field = continuous_field
        self.anchors = {}

    def _set_rival_progress(self, actor, phase_tick, car):
        self.field.sims[actor].car.set_compound(car['compound'])
        self.field.unwrapped_s[actor] = _distance(car, self.track_length, phase_tick)
        self.field.laps[actor] = car['lap']

    def _pit_lane(self, tick, previous):
        """Keep a scheduled rival off the racing surface for its verified pit duration."""
        for actor, before in previous.items():
            stops = self.pending_pits[actor]
            if not stops:
                continue
            entry_distance, duration, exit_frame = stops[0]
            if before < entry_distance <= self.field.unwrapped_s[actor]:
                stops.popleft()
                self.field.active[actor] = False
                self.pitting[actor] = tick + duration, exit_frame
                self.rival_pit_transits.append(dict(seat=int(actor), entry_tick=tick,
                                                     exit_tick=tick+duration))
        exited = []
        for actor, (exit_at, (phase_tick, car)) in tuple(self.pitting.items()):
            if tick < exit_at:
                continue
            self.field.reset_actor(_actor_config(self.native, actor, car))
            self._set_rival_progress(actor, phase_tick, car)
            self.last_pit_exit[actor] = self.field.unwrapped_s[actor]
            del self.pitting[actor]
            exited.append(actor)
        return exited

    def _anchor_clear_air(self, obs):
        """Bound tape drift only while both rival poses are outside interaction range."""
        own = obs['self']
        for actor, line in self.lines.items():
            if not self.field.active[actor]:
                continue
            observed = line.observed(obs['phase_tick'])
            if observed is None:
                continue
            tick, public = observed
            distance = _distance(public, self.track_length, tick)
            stops = self.pending_pits[actor]
            # Keep the same pit sequence across clear-air position corrections.
            if (stops and distance >= stops[0][0]) or distance < self.last_pit_exit.get(actor, -math.inf):
                continue
            st = self.field.sims[actor].state
            gaps = [min(math.hypot(x-own['x'], y-own['y']),
                        abs(math.remainder(s-own['s'], self.track_length)))
                    for x, y, s in ((st.x, st.y, st.s), (public['x'], public['y'], public['s']))]
            if min(gaps) <= ANCHOR_CLEARANCE_M:
                continue
            if any(other != actor and self.field.active[other]
                   and math.hypot(sim.state.x-public['x'], sim.state.y-public['y']) < 10.
                   for other, sim in self.field.sims.items()):
                continue
            self.field.reset_actor(_actor_config(self.native, actor, public))
            self._set_rival_progress(actor, tick, public)
            previous = self.anchors.get(actor, {'count':0, 'min_ego_gap_m':math.inf})
            self.anchors[actor] = {'count':previous['count']+1, 'min_ego_gap_m':min(*gaps, previous['min_ego_gap_m'])}

    def _advance_while_ego_in_pit(self, tick):
        # The shared distance runner scripts the ego pit transit and skips
        # contact calls there. Rivals must keep advancing on the race clock.
        while self.next_tick < tick:
            self._step_field(self.next_tick, self._positions(), None)
            self.field_only_ticks += 1

    def populate(self, obs):
        own = obs['self']
        if self.track.id == 'parkland':
            # The Parkland recording expresses yaw in the local track turn.
            # The integrator's accumulated revolutions are not a heading error.
            raw_error = own['heading_error']
            heading_error = math.remainder(raw_error, math.tau)
            own['yaw'] += heading_error - raw_error
            own['heading_error'] = heading_error
        self._advance_while_ego_in_pit(obs['tick'])
        since_seed = obs['tick'] - self.checkpoint['tick']
        if not self.continuous_field and since_seed > 0 and since_seed % ANCHOR_INTERVAL_TICKS == 0:
            self._anchor_clear_air(obs)
        self.ego = (own['s'], own['n'], own['speed_mps'])
        peers = self._positions()
        obs['position'] = 1 + sum(self.field.unwrapped_s[actor] > own['distance'] for actor in peers)
        for actor, (station, offset, speed) in peers.items():
            gap = math.remainder(station-own['s'], self.track_length)
            if abs(gap) <= 400:
                obs['rivals'].append(dict(seat=int(actor), status='racing', lap=self.field.laps[actor],
                                         speed_mps=speed, gap_m=gap, dn=offset-own['n']))
        if any(0 < r['gap_m'] < 40 and abs(r['dn']) < 2.7 for r in obs['rivals']):
            self.near_calls += 1
            self.slow_calls += own['speed_mps'] < 2

    def _positions(self):
        return {actor:(st.s, st.n, math.hypot(st.vx, st.vy))
                for actor, sim in self.field.sims.items() if self.field.active[actor]
                for st in (sim.state,)}

    @staticmethod
    def _pose(st):
        return st.x, st.y, st.yaw

    def _step_field(self, tick, peers, ego):
        if tick != self.next_tick:
            raise ValueError('The native field and race-rule clocks are out of sync.')
        actions = {}
        prior_progress = {actor: self.field.unwrapped_s[actor] for actor in peers
                          if self.pending_pits[actor]}
        for actor, position in peers.items():
            rivals = [other for key, other in peers.items() if key != actor]
            if ego is not None:
                rivals.append(ego)
            cap = _following_cap(position, rivals, self.track_length)
            actions[actor] = self.lines[actor].action(self.field.unwrapped_s[actor],
                                                       self.field.sims[actor].state, cap, self.steering_limit)
        weather = self.weather(tick)
        self.field.step_all(actions, weather['track_wetness'], weather['air_temp_c'], weather['track_temp_c'],
                            check_collisions=False)
        self.next_tick += 1
        for actor in peers:
            st = self.field.sims[actor].state
            if self.field.hit_wall_flag[actor] and actor not in self.rival_incidents:
                self.rival_incidents[actor] = {'tick':tick+1, 'kind':'native_rival_wall', 'station_m':float(st.s)}
            if self.field.unwrapped_s[actor] >= self.checkpoint['laps_total'] * self.track_length:
                self.field.active[actor] = False
                self.finished.add(actor)
        return self._pit_lane(self.next_tick, prior_progress)

    def check_step(self, rules, tick, previous, state):
        self._advance_while_ego_in_pit(tick)
        peers = self._positions()
        after = self._pose(state)
        prior = {actor: (self._pose(self.field.sims[actor].state), station)
                 for actor, (station, _, _) in peers.items()}
        for actor in self._step_field(tick, peers, self.ego):
            # The first exit pose is collidable. The transit itself runs in
            # the pit lane, so no on-track sweep starts at the pit entrance.
            exit_state = self.field.sims[actor].state
            prior[actor] = (self._pose(exit_state), exit_state.s)
        self.wall = min(self.wall, rules.geometry.wall_clearance(*after, station=rules._station)[0])
        for actor, (before, station) in prior.items():
            if math.hypot(previous[0]-before[0], previous[1]-before[1]) > 15.:
                continue
            other_state = self.field.sims[actor].state
            if self._opposite_decks(previous, state, station, other_state.s):
                continue
            _, gap = self.native.swept_obb_check(previous, after, before, self._pose(other_state))
            seat = int(actor)
            self.gaps[seat] = min(self.gaps.get(seat, math.inf), gap)
            if gap <= 0. and self.contact is None:
                self.contact = dict(kind='traffic_contact', tick=tick+1, seat=seat,
                                    clearance_m=gap, station_m=float(rules._station))
        if self.contact:
            rules.events.append(self.contact)
        self.ego = (state.s, state.n, math.hypot(state.vx, state.vy))
        return self.contact is not None

    def evidence(self):
        return dict(contact=self.contact, min_peer_clearance_m=self.gaps, min_wall_clearance_m=self.wall,
                    close_ahead_s=self.near_calls/30, queued_below_2_mps_s=self.slow_calls/30,
                    simulated_rivals=sorted(int(a) for a in self.lines),
                    rival_incidents=self.rival_incidents, rivals_finished=sorted(self.finished),
                    rival_pit_transits=self.rival_pit_transits, clear_air_anchors=self.anchors,
                    field_only_ticks=self.field_only_ticks)


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('summary', type=Path)
    parser.add_argument('trace', type=Path)
    parser.add_argument('parent', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--checkpoint', type=int, help='Official absolute tick. Defaults to lights-out.')
    parser.add_argument('--through', type=float, help='Optional elapsed race seconds for a short check.')
    parser.add_argument('--continuous-field', action='store_true', help='Disable far-field replay anchoring.')
    args = parser.parse_args(argv)
    from coach import public_match_data, racing_coverage, racing_distance_runner, training

    native, reg = _native_backend()
    public = json.loads(args.summary.read_text())
    verified = training.summarize(args.trace, 'racing', public['match_id'], public['our_seat'])
    parent_sha = public_match_data.sha(args.parent)
    if parent_sha != verified['source_hash']:
        raise ValueError('The parent ZIP differs from the build verified in the official race.')
    records = racing_incident.rows(args.trace)
    metadata = next(records)
    initial = next(o for row in records if (o := row.get('observation')) and o['phase']=='race'
                   and (o['tick']==args.checkpoint if args.checkpoint is not None else o['phase_tick']==0))
    lights = initial['tick'] - initial['phase_tick']
    limit = public['last_tick'] - lights
    if args.through is not None:
        limit = min(limit, round(args.through*60))
    track = racing_distance_runner.Track(public['track']['id'])
    report = {'match':public['match_id'], 'seat':public['our_seat'], 'checkpoint_tick':initial['tick'],
              'through_tick':lights+limit, 'wake':False, 'model':'native multicar with spatially guided rivals',
              'clear_air_anchor_m':None if args.continuous_field else ANCHOR_CLEARANCE_M,
              'runner_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), 'arms':{}}
    for name, bundle in [('parent', args.parent), ('candidate', args.candidate)]:
        with racing_coverage.sim_slot():
            scenario = NativeField(track, args.trace, public, grid=initial, metadata=metadata,
                                   finish_tick=limit, native=native, steering_limit=reg['chassis.steer_max_rad'],
                                   continuous_field=args.continuous_field)
            result = racing_distance_runner.simulate(bundle, track.id, 'saturated', traffic=scenario,
                                                      end_tick=limit, capture=True)
        report['arms'][name] = {'sha256':public_match_data.sha(bundle), **result, **scenario.evidence()}
        training._save(args.output, report)
        print(name, result['end'], result['completed_laps'], result['elapsed_s'],
              scenario.contact, scenario.evidence()['rival_incidents'], flush=True)


if __name__ == '__main__':
    main()
