"""Checked public-geometry routing around a local learned movement controller.

The neural policy still chooses movement. This module supplies floor-aware
waypoints, directed route costs and explicitly reported bounded rule recovery.
No simulator futures or hidden actors are consulted while navigating.
"""
from collections import deque
from functools import lru_cache
import heapq
import importlib.util
import io
import math
from pathlib import Path

import numpy as np

from coach import fps_navigation_assets as assets
from coach.config import ROOT

VERSION = 2
DT = .05
CAPTURE_RADIUS = 1.05
CAPTURE_HEIGHT = .5


@lru_cache(maxsize=1)
def _geometry_module():
    spec = importlib.util.spec_from_file_location('_ml_public_nav_geometry', ROOT/'fps/runtime/nav_geometry.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@lru_cache(maxsize=2)
def _catalog(content):
    import json
    with np.load(io.BytesIO(content), allow_pickle=False) as archive:
        arrays = {name: archive[name].copy() for name in archive.files}
    metadata = json.loads(arrays.pop('metadata_utf8').tobytes().decode('utf8'))
    for value in arrays.values():
        value.flags.writeable = False
    return metadata, arrays


def public_geometry(map_obj):
    """Bind the same identity-checked public assets used by the actual agent."""
    geometry = _geometry_module().Geometry(map_obj, None, _catalog=_catalog(assets.asset_bytes()))
    if not geometry.ready:
        raise ValueError('ML public geometry unavailable: '+str(geometry.reason))
    return geometry


def checked_graph(map_obj, geometry=None):
    geometry = public_geometry(map_obj) if geometry is None else geometry
    if not geometry.ready:
        raise ValueError('Checked navigation requires matching public geometry')
    prepared = geometry.navigation()
    if prepared is None:
        # This fallback does checks in memory, never quietly uses raw adjacency.
        info, positions, edges = assets.navigation_graph(map_obj, geometry)
        nodes = [{'id': key, 'position': positions[i].tolist()} for i, key in enumerate(info['node_ids'])]
        by_id = {node['id']: node for node in nodes}
        adj = {}
        for (a, b), kind in zip(edges, info['edge_kinds']):
            source, target = info['node_ids'][int(a)], info['node_ids'][int(b)]
            adj.setdefault(source, []).append({'from': source, 'to': target, 'kind': kind, 'geometry_checked': True})
    else:
        original_nodes, _, original_adj = prepared
        nodes = [dict(node, position=list(node['position'])) for node in original_nodes]
        by_id = {node['id']: node for node in nodes}
        adj = {key: [dict(edge) for edge in edges] for key, edges in original_adj.items()}
    return geometry, nodes, by_id, adj


def waypoint_captured(position, target, geometry, *, grounded=True, final=False):
    """Near a supported intermediate waypoint, without accepting another floor.

    Whole-journey exact-centre arrival and settling are evaluated separately.
    The caller also validates the live connection to the next waypoint before
    advancing, so this radius cannot authorize cutting through a corner.
    """
    if final:
        return math.dist(position, target) < .7
    if (not grounded or math.hypot(position[0]-target[0], position[1]-target[1]) > CAPTURE_RADIUS
            or abs(position[2]-target[2]) > CAPTURE_HEIGHT):
        return False
    return bool(geometry.clear(position, target))


def _pair(a, b):
    return tuple(a), tuple(b)


class Navigator:
    def __init__(self, map_obj, start, goal, *, costs=None, geometry=None, speed=5.7, allowed_edges=None):
        if not math.isfinite(speed) or speed <= 0:
            raise ValueError('Positive finite movement speed required')
        self.geometry, self.nodes, self.by_id, self.adj = checked_graph(map_obj, geometry)
        if allowed_edges is not None:
            allowed_edges = set(allowed_edges)
            self.adj = {source: [edge for edge in values if (source, edge['to']) in allowed_edges]
                        for source, values in self.adj.items()}
        self.goal = list(map(float, goal))  # The final requested centre is never silently moved.
        self.costs, self.speed = costs, speed
        self.path, self.cursor = [], 0
        self.failed = {}
        self.steps = 0
        self.replans = self.recovery_interventions = self.recovery_events = 0
        self.precision_interventions = self.backtrack_events = 0
        self._precision_target = None
        self._precision_steps = {}
        self._breadcrumbs = deque([(list(start), True)], maxlen=120)
        self.status = 'initializing'
        self._best = None
        self._progress_step = self._still_step = 0
        self._anchor = list(start)
        self._escape_target = None
        self._escape_until = 0
        self._plan(start)

    @property
    def segments(self):
        return [(list(a), list(b)) for a, b in zip(self.path, self.path[1:]) if math.dist(a, b) > .01]

    @property
    def current_leg(self):
        if not self.path:
            return None
        return (self.path[max(0, self.cursor-1)], self.path[self.cursor])

    def _snap(self, position):
        result = list(map(float, position))
        floor = self.geometry.floor(*result, max_up=.6, max_down=1.5)
        if floor is None:
            return None
        result[2] = floor
        return result

    def _cost(self, a, b):
        baseline = math.dist(a, b)/self.speed
        callback = self.costs.cost if hasattr(self.costs, 'cost') else self.costs
        value = baseline if callback is None else float(callback(a, b, baseline))
        if not math.isfinite(value) or value < 0:
            raise ValueError('Traversal costs must be finite nonnegative seconds')
        penalty = 0.
        for (u, v), (count, expiry) in self.failed.items():
            if expiry <= self.steps:
                continue
            if _pair(a, b) == (u, v):
                penalty += 12.*count
                continue
            # Replanning starts at a new pose; remember the directed corridor
            # as well as its exact previous start/target pair.
            dx, dy = v[0]-u[0], v[1]-u[1]
            size = dx*dx+dy*dy
            if size < .01:
                continue
            mid = [(a[i]+b[i])/2 for i in range(3)]
            t = ((mid[0]-u[0])*dx+(mid[1]-u[1])*dy)/size
            along = (b[0]-a[0])*dx+(b[1]-a[1])*dy
            if along > 0 and -.05 <= t <= 1.05 and abs(mid[2]-(u[2]+t*(v[2]-u[2]))) < .6:
                if math.hypot(mid[0]-u[0]-t*dx, mid[1]-u[1]-t*dy) < .5:
                    penalty += 12.*count
        return value+penalty

    def _connectors(self, position, *, outgoing):
        accepted = []
        for node in sorted(self.nodes, key=lambda n: math.dist(position, n['position']))[:32]:
            point = node['position']
            distance = math.dist(position, point)
            if distance > 16.:
                break
            a, b = (position, point) if outgoing else (point, position)
            if self.geometry.clear(a, b):
                accepted.append((node['id'], self._cost(a, b)))
                if len(accepted) >= 3:
                    break
        return accepted

    def _plan(self, position):
        start, goal = self._snap(position), self._snap(self.goal)
        self.path = []
        self.cursor = 0
        if start is None or goal is None:
            self.status = 'no_supported_connector'
            return
        # Retain the exact goal at the end; the supported point is for planning.
        tail = [self.goal] if math.dist(goal, self.goal) > .001 else []
        direct = self.geometry.clear(start, goal)
        starts = self._connectors(start, outgoing=True)
        targets = dict(self._connectors(goal, outgoing=False))
        serial = 0
        queue, values, parents = [], {}, {}
        for key, value in starts:
            if value < values.get(key, math.inf):
                values[key], parents[key] = value, None
                heapq.heappush(queue, (value, serial, key)); serial += 1
        best = self._cost(start, goal) if direct else math.inf
        last = None
        while queue:
            value, _, here = heapq.heappop(queue)
            if value != values[here]:
                continue
            if value >= best:
                break
            if here in targets and value+targets[here] < best:
                best, last = value+targets[here], here
            a = self.by_id[here]['position']
            for edge in self.adj.get(here, ()):
                there = edge['to']
                if there not in self.by_id:
                    continue
                b = self.by_id[there]['position']
                if not edge.get('geometry_checked') and not self.geometry.clear(a, b):
                    continue
                cost = value+self._cost(a, b)
                if cost < values.get(there, math.inf):
                    values[there], parents[there] = cost, here
                    heapq.heappush(queue, (cost, serial, there)); serial += 1
        if last is None:
            if direct:
                self.path, self.status = [start, goal]+tail, 'geometry_direct'
            else:
                self.status = 'no_supported_route'
        else:
            ids = [last]
            while parents[ids[-1]] is not None:
                ids.append(parents[ids[-1]])
            self.path = [start]+[list(self.by_id[key]['position']) for key in reversed(ids)]+[goal]+tail
            self.status = 'geometry_graph'
        # Consecutive duplicate points create no local movement task.
        self.path = [point for i, point in enumerate(self.path)
                     if i == len(self.path)-1 or math.dist(point, self.path[i+1]) > .01]
        self.cursor = min(1, len(self.path)-1) if self.path else 0
        self._best = None
        self._progress_step = self._still_step = self.steps
        self._anchor = list(position)

    def target(self, position, grounded=True):
        self._precision_target = None
        if not self.path:
            # A missing checked route must not become raw-goal wall pushing.
            return list(position)
        while self.cursor < len(self.path)-1:
            target, following = self.path[self.cursor:self.cursor+2]
            if not waypoint_captured(position, target, self.geometry, grounded=grounded):
                break
            if not self.geometry.clear(position, following):
                # The learned stop radius can leave the player just short of
                # the exact approach needed to clear a corner or stair lip.
                # Preserve this waypoint; a bounded precision option aligns it.
                if math.dist(position, target) > .03:
                    self._precision_target = list(target)
                break
            self.cursor += 1
        return list(self.path[self.cursor])

    def remaining(self, position):
        if not self.path:
            return math.inf
        return math.dist(position, self.path[self.cursor])+sum(
            math.dist(a, b) for a, b in zip(self.path[self.cursor:], self.path[self.cursor+1:]))

    def observe(self, before, after, *, grounded=True):
        self.steps += 1
        if not self._breadcrumbs or math.dist(after, self._breadcrumbs[-1][0]) >= .15:
            self._breadcrumbs.append((list(after), bool(grounded)))
        if math.dist(after, self.goal) < .7:
            self._progress_step = self._still_step = self.steps
            self._anchor = list(after)
            return
        remaining = self.remaining(after)
        if self._best is None or remaining < self._best-.25:
            self._best, self._progress_step = remaining, self.steps
        if math.dist(after, self._anchor) >= .25:
            self._anchor, self._still_step = list(after), self.steps
        stationary = self.steps-self._still_step >= 25
        unproductive = self.steps-self._progress_step >= 65
        if self.steps < self._escape_until or not (stationary or unproductive):
            return
        leg = self.current_leg
        if leg is not None:
            key = _pair(*leg)
            count, _ = self.failed.get(key, (0, 0))
            self.failed[key] = min(count+1, 4), self.steps+600
        self.failed = {key: value for key, value in self.failed.items() if value[1] > self.steps}
        self.replans += 1
        self.recovery_events += 1
        self._plan(after)
        if stationary and grounded:
            self._begin_escape(after)

    def _begin_escape(self, position):
        target = self.path[self.cursor] if self.path else self.goal
        bearing = math.atan2(target[1]-position[1], target[0]-position[0])
        side = 1 if self.recovery_events % 2 else -1
        candidates = []
        for index, turn in enumerate((side*math.pi/2, -side*math.pi/2, math.pi, 0.)):
            angle = bearing+turn
            point = [position[0]+.9*math.cos(angle), position[1]+.9*math.sin(angle), position[2]]
            snapped = self._snap(point)
            if snapped is not None and self.geometry.clear(position, snapped):
                candidates.append((index, snapped))
        self._escape_target = candidates[0][1] if candidates else None
        if self._escape_target is None and not self.geometry.clear(position, position):
            # Centre-floor queries can reject a physically supported ledge pose.
            # Only retrace recent own grounded motion, with bounded reverse rise;
            # never substitute an unchecked segment toward the distant goal.
            for point, grounded in reversed(self._breadcrumbs):
                distance = math.dist(position, point)
                if (grounded and .3 <= distance <= 1.8 and abs(point[2]-position[2]) <= .46
                        and self.geometry.clear(point, point)):
                    self._escape_target = list(point)
                    self.backtrack_events += 1
                    break
        self._escape_until = self.steps+20 if self._escape_target is not None else self.steps

    def recovery_action(self, state):
        """A bounded public-geometry steering option, counted apart from ML."""
        position = [state.x, state.y, state.z]
        if self.steps >= self._escape_until or self._escape_target is None:
            if self._precision_target is None or not state.grounded:
                return None
            key = tuple(self._precision_target)
            used = self._precision_steps.get(key, 0)
            if used >= 30:
                return None
            self._precision_steps[key] = used+1
            target = self._precision_target
            bearing = math.atan2(-(target[1]-state.y), target[0]-state.x)
            error = math.atan2(math.sin(bearing-state.yaw), math.cos(bearing-state.yaw))
            self.precision_interventions += 1
            self.recovery_interventions += 1
            return (4 if error > 0 else 5) if abs(error) > .12 else 24
        if math.dist(position, self._escape_target) < .25:
            self._escape_until = self.steps
            return None
        dx, dy = self._escape_target[0]-state.x, self._escape_target[1]-state.y
        bearing = math.atan2(-dy, dx)
        error = math.atan2(math.sin(bearing-state.yaw), math.cos(bearing-state.yaw))
        # env.ACTIONS indices: rotate left/right; forward; forward+turn.
        index = (4 if error > 0 else 5) if abs(error) > .65 else (6 if error > 0 else 7) if abs(error) > .2 else 1
        self.recovery_interventions += 1
        return index

    def report(self):
        return {'planner_version': VERSION, 'planner_status': self.status, 'replans': self.replans,
                'recovery_events': self.recovery_events, 'recovery_interventions': self.recovery_interventions,
                'precision_interventions': self.precision_interventions, 'backtrack_events': self.backtrack_events,
                'failed_connections': len(self.failed), 'checked_graph_nodes': len(self.nodes),
                'checked_graph_edges': sum(map(len, self.adj.values())),
                'path_points': [list(p) for p in self.path], 'waypoint_index': self.cursor,
                'current_leg': [list(p) for p in self.current_leg] if self.current_leg else None,
                'failed_connection_details': [{'from': list(a), 'to': list(b), 'count': count,
                                               'remaining_s': round(max(0,expiry-self.steps)*DT,2)}
                                              for (a,b),(count,expiry) in self.failed.items()]}
