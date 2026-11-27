"""Mac CPU incident checks using the public AGX circuit geometry."""

from collections import deque
from math import cos, floor, remainder, sin

import numpy as np

from model import tick

PHYSICS_HZ = 60
STALL_EXEMPT_TICKS = 10 * PHYSICS_HZ
STALL_WINDOW_TICKS = 30 * PHYSICS_HZ
STALL_PROGRESS_M = 10.0

# Use the same three-disc footprint approximation as the GPU contact kernel.
BODY_OFFSETS_M = (-1.8, 0.0, 1.8)
BODY_RADIUS_M = 0.95


def _point_segment_distance_sq(point, start, end):
    delta = end - start
    length_sq = np.sum(delta * delta, axis=-1)
    projection = np.sum((point - start) * delta, axis=-1)
    fraction = np.divide(projection, length_sq, out=np.zeros_like(projection), where=length_sq > 0)
    residual = point - (start + np.clip(fraction, 0, 1)[..., None] * delta)
    return np.sum(residual * residual, axis=-1)


def _cross(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def _segment_distance_sq(start, end, walls_start, walls_end):
    movement = end - start
    wall = walls_end - walls_start
    relative = walls_start - start
    denominator = _cross(movement, wall)
    with np.errstate(divide='ignore', invalid='ignore'):
        along_car = _cross(relative, wall) / denominator
        along_wall = _cross(relative, movement) / denominator
    crosses = (along_car >= 0) & (along_car <= 1) & (along_wall >= 0) & (along_wall <= 1)
    distances = np.minimum.reduce((
        _point_segment_distance_sq(start, walls_start, walls_end),
        _point_segment_distance_sq(end, walls_start, walls_end),
        _point_segment_distance_sq(walls_start, start, end),
        _point_segment_distance_sq(walls_end, start, end),
    ))
    return np.where(crosses, 0.0, distances)


class TrackGeometry:
    """Interpolate public road edges and test swept body discs against wall polylines."""

    def __init__(self, track):
        self.track = track
        self._road_stations = np.append(track.s, track.L)
        if track.kit:
            edges = track.kit['boundaries']
            self._left = np.array([point['n_m'] for point in edges['left']])
            self._right = -np.array([point['n_m'] for point in edges['right']])
        else:
            self._left, self._right = track.wl, track.wr
        self._left = np.append(self._left, self._left[0])
        self._right = np.append(self._right, self._right[0])
        if len(self._left) != len(self._road_stations) or len(self._right) != len(self._road_stations):
            raise ValueError('Public road edge samples do not match the circuit centerline.')

        data = [(wall['id'], (a['x'], a['y']), (b['x'], b['y']), a.get('s'), b.get('s'))
                for wall in track.raw.get('walls', []) if wall.get('collidable')
                for a, b in zip(wall['points'], wall['points'][1:])]
        self._ids = tuple(row[0] for row in data)
        self._start = np.array([row[1] for row in data], dtype=float).reshape(-1, 2)
        self._end = np.array([row[2] for row in data], dtype=float).reshape(-1, 2)
        self._low = np.minimum(self._start, self._end)
        self._high = np.maximum(self._start, self._end)

        # The two mapped levels cross in XY. A segment belongs to the level
        # containing its published route stations, even when its XY overlaps both.
        self._deck_masks = []
        if getattr(track, 'id', None) == 'crossover':
            structures = {part['kind']: part for part in track.raw.get('structures', [])}
            if 'bridge' in structures and 'tunnel' in structures:
                for level, other in (('bridge', 'tunnel'), ('tunnel', 'bridge')):
                    own, opposite = structures[level], structures[other]
                    def on_other_deck(a, b):
                        if a is None or b is None or abs(b - a) >= track.L / 2:
                            return False
                        return min(a, b) <= opposite['s_end'] and max(a, b) >= opposite['s_start']
                    visible = np.array([not on_other_deck(a, b) for _, _, _, a, b in data], dtype=bool)
                    self._deck_masks.append((own['s_start'], own['s_end'], visible))

    def _visible_walls(self, station):
        if station is not None:
            for start, end, mask in self._deck_masks:
                if start <= station <= end:
                    return mask
        return None

    def road_clearance(self, station, offset):
        edges = self._left if offset >= 0 else self._right
        return float(np.interp(station % self.track.L, self._road_stations, edges) - abs(offset))

    @staticmethod
    def _body(pose):
        x, y, yaw = pose
        forward = np.array((cos(yaw), sin(yaw)))
        return np.array((x, y)) + np.array(BODY_OFFSETS_M)[:, None] * forward

    def wall_clearance(self, x, y, yaw, station=None):
        """Smallest clearance and mapped wall ID at a pose. None means no wall data."""
        if not self._ids:
            return None, None
        distances = np.minimum.reduce([
            _point_segment_distance_sq(center, self._start, self._end)
            for center in self._body((x, y, yaw))
        ])
        visible = self._visible_walls(station)
        if visible is not None:
            if not visible.any():
                return None, None
            distances[~visible] = np.inf
        index = int(np.argmin(distances))
        return float(np.sqrt(distances[index]) - BODY_RADIUS_M), self._ids[index]

    def wall_contacts(self, before, after, station=None):
        """Check each disc's swept path so a crossing between samples still counts."""
        start, end = self._body(before), self._body(after)
        low = np.minimum(start.min(axis=0), end.min(axis=0)) - BODY_RADIUS_M
        high = np.maximum(start.max(axis=0), end.max(axis=0)) + BODY_RADIUS_M
        nearby = np.flatnonzero(np.all((self._low <= high) & (self._high >= low), axis=1))
        visible = self._visible_walls(station)
        if visible is not None:
            nearby = nearby[visible[nearby]]
        if not nearby.size:
            return ()
        a, b = self._start[nearby], self._end[nearby]
        distances = np.minimum.reduce([_segment_distance_sq(p, q, a, b) for p, q in zip(start, end)])
        return tuple(dict.fromkeys(self._ids[i] for i in nearby[distances <= BODY_RADIUS_M ** 2]))


class RaceRules:
    """Observe chronological poses or step the CPU car with local incident rules.

    Mapped wall contact stops the local run as a conservative proxy. AGX does
    not publish a wall-impact damage threshold. The road check uses the car
    center and published edges, which is also a geometric approximation.
    """

    def __init__(self, track, *, phase='race', physics_tick=None):
        if phase not in ('race', 'qualifying'):
            raise ValueError('Expected a race or qualifying phase.')
        self.geometry = TrackGeometry(track)
        self._physics_tick = physics_tick
        self.phase = phase
        self.status = 'racing'
        self.retirement_reason = None
        self.events = []
        self.invalid_laps = set()
        self.completed_laps = 0
        self.off_track = False
        self.distance = 0.0
        self.tick = None
        self._pose = None
        self._station = None
        self._track_index = None
        self._progress = deque()

    @property
    def lap_valid(self):
        return self.completed_laps not in self.invalid_laps

    def _retire(self, reason, event):
        self.status = 'retired'
        self.retirement_reason = reason
        self.events.append(event)

    def _check_stall(self, tick, event):
        self._progress.append((tick, self.distance))
        cutoff = tick - STALL_WINDOW_TICKS
        while len(self._progress) > 1 and self._progress[1][0] <= cutoff:
            self._progress.popleft()
        first_tick, first_distance = self._progress[0]
        if first_tick > cutoff:
            return
        if first_tick < cutoff:
            next_tick, next_distance = self._progress[1]
            fraction = (cutoff - first_tick) / (next_tick - first_tick)
            first_distance += fraction * (next_distance - first_distance)
        progress = self.distance - first_distance
        if progress < STALL_PROGRESS_M:
            self._retire('stalled', dict(event, kind='stalled', net_progress_m=progress))

    def observe(self, tick, x, y, yaw, *, in_pit=False, distance=None):
        """Update rules from a phase-relative 60 Hz tick and observed pose."""
        if self.status == 'retired':
            return
        if tick < 0 or (self.tick is not None and tick <= self.tick):
            raise ValueError('Race-rule observations require strictly increasing phase ticks.')
        track = self.geometry.track
        station, offset, self._track_index = track.project(x, y, self._track_index)
        if distance is not None:
            self.distance = distance
        elif self._station is not None:
            self.distance += remainder(station - self._station, track.L)
        self._station, self.tick = station, tick
        self.completed_laps = max(self.completed_laps, floor(self.distance / track.L))
        if in_pit:
            self._progress.clear()
            self._pose = None
            self.off_track = False
            self._track_index = None
            return
        pose = (x, y, yaw)
        event = {'tick': tick, 's_m': float(station), 'n_m': float(offset), 'lap': self.completed_laps}
        margin = self.geometry.road_clearance(station, offset)
        if margin < 0:
            if not self.off_track:
                self.events.append(dict(event, kind='off_track', road_clearance_m=margin))
            self.invalid_laps.add(self.completed_laps)
        self.off_track = margin < 0
        walls = self.geometry.wall_contacts(self._pose or pose, pose, station)
        self._pose = pose
        if walls:
            self._retire('wall_contact', dict(event, kind='wall_contact', wall_ids=walls))
        elif self.phase == 'race' and tick >= STALL_EXEMPT_TICKS:
            self._check_stall(tick, event)

    def step(self, car, state, action, environment, *, delta_override=None):
        """Advance one on-track CPU physics tick and return whether the car is active."""
        if self.tick is None:
            self.observe(0, state.x, state.y, state.yaw)
        if self.status == 'retired':
            return False
        physics_tick = self._physics_tick or tick
        physics_tick(car, self.geometry.track, state, action, environment, delta_override=delta_override)
        self.observe(self.tick + 1, state.x, state.y, state.yaw)
        return self.status == 'racing'
