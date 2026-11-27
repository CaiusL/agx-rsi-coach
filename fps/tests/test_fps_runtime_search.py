"""Deterministic work-budget checks for the packaged FPS search trial."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from coach.fps_live_budget import _load


PACKAGE = (Path(__file__).resolve().parents[2] / 'state' / 'fps-policy-trials'
           / '13-navigation-runtime' / 'submission.zip')


class WorkClock:
    def __init__(self):
        self.now = 0.

    def __call__(self):
        return self.now


class CheckedGeometry:
    ready = True
    kind = 'analytic'

    def __init__(self, clock):
        self.clock = clock
        self.connectors = set()
        self.body_checks = 0
        self.floor_cost = 0.
        self.budget_limits = []

    def floor(self, x, y, z, *limits, **bounds):
        self.clock.now += self.floor_cost
        return z

    def limit_budget(self, remaining):
        self.budget_limits.append(remaining)

    def clear(self, a, b):
        a, b = tuple(a), tuple(b)
        return a == b or (a, b) in self.connectors

    def _body_clear(self, position, radius, height):
        self.clock.now += 1.
        self.body_checks += 1
        return True


def checked_graph(points, paths):
    nodes = {name: {'id': name, 'position': list(pos)} for name, pos in points.items()}
    adj = {}
    for path in paths:
        for source, dest in zip(path, path[1:]):
            adj.setdefault(source, []).append({'to': dest, 'geometry_checked': True})
    return list(nodes.values()), nodes, adj


class RuntimeSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not PACKAGE.is_file():
            raise unittest.SkipTest('The local FPS runtime search trial has not been built')
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        with ZipFile(PACKAGE) as archive:
            archive.extractall(temp.name)
        with patch.dict(sys.modules), patch.object(sys, 'dont_write_bytecode', True):
            cls.agent = _load(temp.name)

    def setUp(self):
        self.clock = WorkClock()
        self.geometry = CheckedGeometry(self.clock)
        self.agent.MEM.clear()
        self.agent.MEM.update(nav_geometry=self.geometry, nav_graph_prechecked=True, tick=1)
        self.edges = []
        original = self.agent._nav_walk_eligible

        def visit(a, b, edge=None, **options):
            if edge is not None:
                self.clock.now += 1.
                self.edges.append(edge)
            return original(a, b, edge, **options)

        for name, replacement in (('process_time', self.clock), ('_nav_walk_eligible', visit)):
            patcher = patch.object(self.agent, name, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def try_route(self, start, goal, graph, allowance=4.):
        self.agent.MEM['nav_search_deadline'] = self.clock.now + allowance
        return self.agent._checked_pathfind(start, goal, *graph)

    def finish(self, start, goal, graph):
        for _ in range(40):
            try:
                return self.try_route(start, goal, graph)
            except self.agent.PlanningPending:
                pass
        self.fail('The checked route failed to finish after repeated work allowances')

    def test_large_graph_search_yields_and_finishes_without_rescanning_edges(self):
        path = [str(i) for i in range(101)]
        graph = checked_graph({name: (i, 0., 0.) for i, name in enumerate(path)}, [path])
        start, goal = (0., 0., 0.), (100., 0., 0.)

        with self.assertRaises(self.agent.PlanningPending):
            self.try_route(start, goal, graph)
        self.assertGreater(len(self.edges), 0)
        self.assertLess(len(self.edges), len(path) - 1)

        route = self.finish(start, goal, graph)
        self.assertEqual(route.node_ids, [None, *path, None])
        self.assertEqual(self.edges, list(zip(path, path[1:])))

    def test_new_directed_exclusion_invalidates_an_edge_already_accepted_in_search(self):
        start, goal = (0., 0., 0.), (100., 0., 0.)
        shortcut = [f'short-{i}' for i in range(1, 100)]
        alternate = [f'long-{i}' for i in range(101)]
        points = {'start': start, 'goal': goal}
        points.update({name: (i, 0., 0.) for i, name in enumerate(shortcut, 1)})
        points.update({name: (i, 2., 0.) for i, name in enumerate(alternate)})
        graph = checked_graph(points, [['start', *branch, 'goal'] for branch in (shortcut, alternate)])
        excluded = ('start', shortcut[0])

        with self.assertRaises(self.agent.PlanningPending):
            self.try_route(start, goal, graph)
        self.assertIn(excluded, self.edges)
        self.agent.MEM['nav_blocked_edges'] = {excluded}
        route = self.finish(start, goal, graph)

        self.assertEqual(route.node_ids, [None, 'start', *alternate, 'goal', None])
        self.assertTrue(self.agent._nav_walk_eligible(points[shortcut[0]], start, excluded[::-1]))

    def test_completed_route_can_be_consumed_and_cannot_bypass_an_exclusion(self):
        start, goal = (0., 0., 0.), (10., 0., 0.)
        points = {'start': start, 'short': (5., 0., 0.), 'detour': (5., 2., 0.), 'goal': goal}
        graph = checked_graph(points, [['start', via, 'goal'] for via in ('short', 'detour')])
        route = self.finish(start, goal, graph)
        route.advance()
        route[0][0] = 99.
        self.edges.clear()

        reused = self.finish(start, goal, graph)

        self.assertEqual(reused[1], list(start))
        self.assertEqual(reused.node_ids, [None, 'start', 'short', 'goal', None])
        self.assertEqual(self.edges, [])

        self.agent.MEM['nav_blocked_edges'] = {('start', 'short')}
        alternate = self.finish(start, goal, graph)

        self.assertEqual(alternate.node_ids, [None, 'start', 'detour', 'goal', None])

    def test_expired_contact_reopens_a_direct_path_during_a_paused_search(self):
        start, goal = (0., 0., 0.), (10., 0., 0.)
        graph = checked_graph({'start': start, 'goal': goal}, [['start', 'goal']])
        self.agent.MEM['nav_contacts'] = [
            {'contact': (5., 0., 0.), 'direction': (1., 0.), 'until': 2},
        ]

        def clear(a, b):
            if tuple(a) == tuple(b):
                raise self.agent.PlanningPending('The alternate connector is still being checked')
            return (tuple(a), tuple(b)) == (start, goal)

        with patch.object(self.geometry, 'clear', clear):
            with self.assertRaises(self.agent.PlanningPending):
                self.try_route(start, goal, graph)
            self.agent.MEM['tick'] = 2
            route = self.try_route(start, goal, graph)

        self.assertEqual(route, [list(start), list(goal)])
        self.assertEqual(route.node_ids, [None, None])

    def test_widened_contact_invalidates_a_completed_connector(self):
        start, goal = (0., 0., 0.), (10., 0., 0.)
        self.geometry.connectors.add((start, goal))
        contact = {'contact': (5., 1.1, 0.), 'direction': (1., 0.), 'until': 200}
        self.agent.MEM['nav_contacts'] = [contact]
        empty_graph = checked_graph({}, [])

        self.assertEqual(self.finish(start, goal, empty_graph).node_ids, [None, None])
        contact['radius'] = 1.35

        self.assertEqual(self.finish(start, goal, empty_graph), [])
        self.assertTrue(self.agent._nav_walk_eligible(goal, start))

    def test_geometry_sweep_is_limited_to_the_remaining_search_budget(self):
        start, goal = (0., 0., 0.), (10., 0., 0.)
        self.geometry.connectors.add((start, goal))
        self.geometry.floor_cost = 1.

        route = self.try_route(start, goal, checked_graph({}, []), allowance=4.)

        self.assertEqual(route.node_ids, [None, None])
        self.assertEqual(self.geometry.budget_limits, [2.])

    def test_rejoin_connector_probe_yields_and_resumes_hull_samples(self):
        start, connector, goal = (0., 0., 0.), (1., 0., 0.), (24., 0., 0.)
        graph = checked_graph({'connector': connector, 'goal': goal}, [['connector', 'goal']])
        self.geometry.connectors.add((start, connector))
        self.agent.MEM['nav_rejoining'] = True

        with self.assertRaises(self.agent.PlanningPending):
            self.try_route(start, goal, graph)
        self.assertGreater(self.geometry.body_checks, 0)
        self.assertLess(self.geometry.body_checks, 9)

        route = self.finish(start, goal, graph)
        self.assertEqual(route.node_ids, [None, 'connector', 'goal', None])
        self.assertEqual(self.geometry.body_checks, 9)
