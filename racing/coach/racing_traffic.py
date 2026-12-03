"""Run a packaged driver in recorded race traffic with live Mac physics."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from coach import racing_incident


CHECKPOINT_TOLERANCE_M = 5
NEARBY_M = 60
# The shared three-disc footprint extends 1.80 + 0.95 m from the car centre.
DECK_BODY_EXTENT_M = 2.75


def _other_crossover_level(track, own_station, peer_start, peer_end):
    if track.id != 'crossover':
        return None
    levels = {part['kind']: (part['s_start'] + DECK_BODY_EXTENT_M, part['s_end'] - DECK_BODY_EXTENT_M)
              for part in track.raw.get('structures', ()) if part['kind'] in ('bridge', 'tunnel')}
    for own_kind, peer_kind in (('bridge', 'tunnel'), ('tunnel', 'bridge')):
        own = levels.get(own_kind)
        peer = levels.get(peer_kind)
        if (own is not None and peer is not None and own[0] <= own_station <= own[1]
                and peer[0] <= min(peer_start, peer_end) <= max(peer_start, peer_end) <= peer[1]):
            return own
    return None


def _checkpoint(trace, seat, lap, station):
    with trace.open() as stream:
        for line in stream:
            row = json.loads(line)
            if row.get('type') == 'metadata':
                metadata = row
                continue
            obs = row.get('observation') or {}
            if obs.get('phase') != 'race':
                continue
            car = obs['self']
            if (row.get('seat') == seat and not row.get('fault') and car['status'] == 'racing'
                    and not car['pit_state'] and car['lap'] == lap
                    and station <= car['s'] < station + CHECKPOINT_TOLERANCE_M):
                return metadata, obs
    raise ValueError('The verified trace has no on-track observation at this checkpoint.')


class RaceTraffic:
    def __init__(self, track, trace, summary, *, lap, station, finish_tick,
                 hold=(), blocker=None, omit=(), traffic_through_tick=None):
        self.track = track
        self.trace = trace
        self.seat = summary['our_seat']
        self.metadata, self.checkpoint = _checkpoint(trace, self.seat, lap, station)
        self.lights = self.checkpoint['tick'] - self.checkpoint['phase_tick']
        first = self.checkpoint['tick']
        last = self.lights + finish_tick
        frames = racing_incident.verified_path({'files': summary['source_files']}, 'frames')
        self.traffic_until = (last if traffic_through_tick is None
                              else self.lights + traffic_through_tick)
        self.hold = {seat: (self.lights+tick, delay) for seat, tick, delay in hold}
        self.blocker = None
        if blocker is not None:
            seat, distance, offset = blocker
            station = distance % track.L
            x, y = (np.interp(station, track.s, values) for values in (track.x, track.y))
            yaw = float(np.interp(station, track.s, np.unwrap(track.hdg)))
            self.blocker = (seat, (x-math.sin(yaw)*offset, y+math.cos(yaw)*offset, yaw, distance, offset, 0.))
        excluded = set(omit) | {self.seat}
        self.peer_rows = defaultdict(dict)
        self.own_poses = {}
        self.frames = {}
        for frame in racing_incident.rows(frames):
            tick = frame['tick']
            if tick > last + 5:
                break
            if frame['phase'] != 'race' or tick < first - 5:
                continue
            self.frames[tick] = frame['weather']
            if tick > self.traffic_until + 5:
                continue
            for car in frame['cars']:
                seat = car['seat']
                if seat == self.seat and car['status'] == 'racing' and not car['in_pit']:
                    self.own_poses[tick] = (car['x'], car['y'], car['yaw'], car['s'] % track.L)
                if seat in excluded or car['status'] != 'racing' or car['in_pit']:
                    continue
                x, y, yaw = (car[key] for key in ('x', 'y', 'yaw'))
                # A rival can reappear far from its previous on-track pose after
                # a pit stop. The official station also identifies its deck at
                # the Crossover bridge, where XY alone is ambiguous.
                s = car['s'] % track.L
                hint = bisect_left(track.s, s) % len(track.s)
                _, n, _ = track.project(x, y, hint)
                distance = car['lap']*track.L + s
                if car['lap'] == 0 and frame['phase_tick'] < 600 and s > track.L-200:
                    distance -= track.L
                self.peer_rows[seat][tick] = (x, y, yaw, distance, n, car['speed_mps'])
        self.ticks = tuple(self.frames)
        if (not self.ticks or self.ticks[0] > first or self.ticks[-1] < last
                or any(b-a > 5 for a, b in zip(self.ticks, self.ticks[1:]))):
            raise ValueError('Recorded traffic and weather do not cover the requested race interval.')
        self.peer_rows = dict(self.peer_rows)
        self.gaps = {}
        self.wall = math.inf
        self.near_calls = 0
        self.slow_calls = 0
        self.contact = None
        self.last_tick = None
        self.last_peers = {}

    def warm_driver(self, agent, errors):
        """Restore the driver's accumulated state from calls before the checkpoint."""
        from coach.replay_racing import action_error

        for row in racing_incident.rows(self.trace):
            observation = row.get('observation')
            if not observation or row.get('seat') != self.seat:
                continue
            if observation['tick'] >= self.checkpoint['tick']:
                break
            action = agent.act(observation)
            problem = errors[0] if errors else action_error(action)
            if problem:
                raise ValueError(f"Driver warm-up failed at recorded tick {observation['tick']}: {problem}")

    def weather(self, tick):
        return self.frames[self.ticks[bisect_right(self.ticks, tick)-1]].copy()

    def _peer(self, seat, rows, tick):
        if seat in self.hold:
            start, delay = self.hold[seat]
            if tick > start:
                tick = max(start, tick-delay)
        right = bisect_left(self.ticks, tick)
        end = self.ticks[right]
        if end == tick:
            return rows.get(end)
        start = self.ticks[right-1]
        before, after = rows.get(start), rows.get(end)
        if before is None or after is None:
            return before
        fraction = (tick-start)/(end-start)
        return (*[a+(b-a)*fraction for a,b in zip(before[:2], after[:2])],
                before[2]+math.remainder(after[2]-before[2], 2*math.pi)*fraction,
                *[a+(b-a)*fraction for a,b in zip(before[3:], after[3:])])

    def _peers(self, tick):
        if tick == self.last_tick:
            return self.last_peers
        peers = {}
        if tick <= self.traffic_until:
            for seat, rows in self.peer_rows.items():
                pose = self._peer(seat, rows, tick)
                if pose is not None:
                    peers[seat] = pose
            if self.blocker is not None:
                seat, pose = self.blocker
                peers[seat] = pose
        self.last_tick, self.last_peers = tick, peers
        return peers

    def populate(self, obs):
        car, peers = obs['self'], self._peers(obs['tick'])
        obs['position'] = 1 + sum(peer[3] > car['distance'] for peer in peers.values())
        for seat, (_, _, _, distance, n, speed) in peers.items():
            gap = math.remainder(distance-car['distance'], self.track.L)
            if abs(gap) <= 400:
                obs['rivals'].append(dict(seat=seat, status='racing', lap=max(0, int(distance//self.track.L)),
                                          speed_mps=speed, gap_m=gap, dn=n-car['n']))
        if any(0 < r['gap_m'] < 40 and abs(r['dn']) < 2.7 for r in obs['rivals']):
            self.near_calls += 1
            self.slow_calls += car['speed_mps'] < 2

    def _opposite_decks(self, previous, state, peer_start, peer_end):
        """Keep the planar sweep unless both footprints stay within separate levels."""
        level = _other_crossover_level(self.track, state.s, peer_start, peer_end)
        if level is None:
            return False
        before, _, _ = self.track.project(previous[0], previous[1], state.i_trk)
        return level[0] <= before <= level[1]

    def check_step(self, rules, tick, previous, state):
        start, end = self._peers(tick), self._peers(tick+1)
        after = (state.x, state.y, state.yaw)
        if tick <= self.traffic_until:
            self.wall = min(self.wall, rules.geometry.wall_clearance(*after, station=rules._station)[0])
        for seat, before in start.items():
            if math.hypot(previous[0]-before[0], previous[1]-before[1]) > NEARBY_M:
                continue
            finish = end.get(seat, before)
            if self._opposite_decks(previous, state, before[3] % self.track.L, finish[3] % self.track.L):
                continue
            gap = racing_incident.swept_gap(previous, after, before[:3], finish[:3])
            self.gaps[seat] = min(self.gaps.get(seat, math.inf), gap)
            if gap <= 0 and self.contact is None:
                self.contact = dict(kind='traffic_contact', tick=tick+1, seat=seat, clearance_m=gap)
        if self.contact:
            rules.events.append(self.contact)
        return self.contact is not None

    def recorded_contact_clearance(self):
        """Compare a simulated overlap to the two official footprints at that time."""
        if not self.contact or self.hold or self.blocker:
            return None
        index = bisect_left(self.ticks, self.contact['tick'])
        if not 0 < index < len(self.ticks):
            return None
        before, after = self.ticks[index-1:index+1]
        peer = self.peer_rows.get(self.contact['seat'], {})
        if any(tick not in poses for tick in (before, after) for poses in (self.own_poses, peer)):
            return None
        own_start, own_end = self.own_poses[before], self.own_poses[after]
        peer_start, peer_end = peer[before], peer[after]
        if self.track.id == 'crossover':
            peer_stations = [pose[3] % self.track.L for pose in (peer_start, peer_end)]
            own_stations = [own_start[3], own_end[3]]
            level = _other_crossover_level(self.track, own_stations[1], *peer_stations)
            if level is not None and level[0] <= own_stations[0] <= level[1]:
                # Both official footprints stayed on different road levels.
                own_z = np.interp(own_stations, self.track.s, self.track.z)
                peer_z = np.interp(peer_stations, self.track.s, self.track.z)
                return float(np.min(np.abs(own_z-peer_z)))
        return racing_incident.swept_gap(own_start[:3], own_end[:3], peer_start[:3], peer_end[:3])

    def evidence(self):
        return dict(min_peer_clearance_m=self.gaps,
                    min_wall_clearance_m=self.wall if math.isfinite(self.wall) else None,
                    close_ahead_s=self.near_calls/30, queued_below_2_mps_s=self.slow_calls/30,
                    contact=self.contact, recorded_contact_clearance_m=self.recorded_contact_clearance())


def evaluate(parent, candidate, trace, public_summary, *, lap, checkpoint, sector, finish_tick,
             hold=(), blocker=None, omit=(), full=False, traffic_through_tick=None, wetness=(0, 1)):
    from coach import racing_coverage, racing_distance_runner as runner, racing_sector_screen, training

    summary = json.loads(public_summary.read_text())
    track_id = summary['track']['id']
    track = runner.Track(track_id)
    private_summary = training.summarize(trace, 'racing', summary['match_id'], summary['our_seat'])
    with parent.open('rb') as stream:
        parent_hash = hashlib.file_digest(stream, 'sha256').hexdigest()
    if parent_hash != private_summary['source_hash']:
        raise ValueError('The local parent and recordings must match the official race and seat.')
    target = racing_sector_screen.validate(dict(station_m=sector, laps=[lap], wetness=wetness), track.L)
    if not 0 <= checkpoint < sector[0]:
        raise ValueError('The checkpoint must precede the target sector within the same lap.')
    results = {}
    for name, package in (('parent', parent), ('candidate', candidate)):
        with racing_coverage.sim_slot():
            traffic = RaceTraffic(track, trace, summary, lap=lap, station=checkpoint,
                                  finish_tick=finish_tick, hold=hold, blocker=blocker, omit=omit,
                                  traffic_through_tick=traffic_through_tick)
            answer = runner.simulate(package, track_id, 'saturated', sector, traffic=traffic,
                                     end_tick=finish_tick, stop_after_lap=None if full else lap,
                                     compare=candidate if name == 'parent' else None, target=target)
        results[name] = {**answer, **traffic.evidence()}
    passes = [next((row['elapsed_s'] for row in case['sector_passages'] if row['lap'] == lap+1), None)
              for case in results.values()]
    after = results['candidate']
    recorded_clearance = results['parent']['recorded_contact_clearance_m']
    reference_supported = bool(omit) or recorded_clearance is None or recorded_clearance <= 0
    comparison = dict(
        sector_gain_s=passes[0]-passes[1] if reference_supported and None not in passes else None,
        changed_calls=results['parent']['target_exposure'].get(lap, {}).get('changed_calls', 0),
        candidate_clean=after['clean'],
        completed=reference_supported and after['end'] == ('finished' if full else 'sector_reached'),
        reference_supported=reference_supported,
    )
    with candidate.open('rb') as stream:
        candidate_hash = hashlib.file_digest(stream, 'sha256').hexdigest()
    return dict(match_id=summary['match_id'], version_id=private_summary['version_id'],
                parent_sha256=parent_hash, candidate_sha256=candidate_hash, track=track_id,
                target=target, checkpoint_m=checkpoint, finish_tick=finish_tick,
                traffic_through_tick=traffic_through_tick, hold=hold, blocker=blocker, omit=omit,
                comparison=comparison, cases=results)


def command(argv):
    from argparse import ArgumentParser

    from coach import training

    parser = ArgumentParser(description=__doc__, prog='python -m coach racing-traffic')
    parser.add_argument('scenario', type=Path, help='JSON containing trace, public_summary and scenario parameters')
    parser.add_argument('parent', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args(argv)
    site = args.scenario.parent
    options = json.loads(args.scenario.read_text())
    trace = site / options.pop('trace')
    summary = site / options.pop('public_summary')
    result = evaluate(args.parent, args.candidate, trace, summary, **options)
    if args.output:
        training._save(args.output, result)
    print(json.dumps(result, indent=2, allow_nan=False))
