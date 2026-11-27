import math
from types import SimpleNamespace
import unittest

from coach.fps_ml_navigation import Navigator, waypoint_captured


def point(x, y=0., z=0.):
    return [float(x), float(y), float(z)]


class PublicGeometry:
    ready = True

    def __init__(self, positions, edges, *, clear=None):
        self.nodes = [{'id': key, 'position': pos} for key, pos in positions.items()]
        self.by_id = {node['id']: node for node in self.nodes}
        self.adj = {}
        self.links = set()
        for source, target in edges:
            self.adj.setdefault(source, []).append({'from': source, 'to': target, 'geometry_checked': True})
            self.links.add((tuple(positions[source]), tuple(positions[target])))
        self._clear = clear

    def navigation(self):
        return self.nodes, self.by_id, self.adj

    def floor(self, x, y, near_z, **kwargs):
        return near_z

    def clear(self, a, b):
        if self._clear:
            return self._clear(a, b)
        return math.dist(a, b) < .01 or (tuple(a), tuple(b)) in self.links


class CheckedMLNavigationTests(unittest.TestCase):
    def test_wrong_floor_airborne_and_wall_do_not_capture_a_waypoint(self):
        geometry = PublicGeometry({}, [], clear=lambda a, b: True)
        self.assertTrue(waypoint_captured(point(.7), point(0), geometry))
        self.assertFalse(waypoint_captured(point(.1, z=-1), point(0), geometry))
        self.assertFalse(waypoint_captured(point(.1), point(0), geometry, grounded=False))
        geometry._clear = lambda a, b: False
        self.assertFalse(waypoint_captured(point(.1), point(0), geometry))
        # The whole-route endpoint criterion remains the original exact 3D radius.
        self.assertFalse(waypoint_captured(point(.71), point(0), geometry, final=True))
        self.assertFalse(waypoint_captured(point(.1,z=.8), point(0), geometry, final=True))

    def test_nearest_node_across_wall_is_not_a_start_connector(self):
        points = {'wrong': point(.1), 'safe': point(0,2), 'goal': point(8,2)}
        geometry = PublicGeometry(points, [('safe','goal')])
        geometry.links.add((tuple(point(0)), tuple(points['safe'])))
        nav = Navigator({}, point(0), points['goal'], geometry=geometry)
        self.assertEqual(nav.status, 'geometry_graph')
        self.assertEqual(nav.target(point(0)), points['safe'])
        self.assertNotIn(points['wrong'], nav.path)

    def test_goal_connector_is_checked_in_traversal_direction(self):
        points = {'start': point(0), 'bridge': point(3)}
        geometry = PublicGeometry(points, [('start','bridge')])
        goal = point(5)
        geometry.links.add((tuple(goal),tuple(points['bridge'])))
        nav = Navigator({}, points['start'], goal, geometry=geometry)
        self.assertEqual(nav.status, 'no_supported_route')
        self.assertEqual(nav.path, [])
        # Missing route stays at the current supported pose; never raw-goal pushing.
        self.assertEqual(nav.target(points['start']), points['start'])
        geometry.links.add((tuple(points['bridge']),tuple(goal)))
        nav = Navigator({}, points['start'], goal, geometry=geometry)
        self.assertEqual(nav.status, 'geometry_graph')
        self.assertEqual(nav.path[-1], goal)

    def test_advance_does_not_cut_a_wall_after_near_capture(self):
        points = {'a': point(0), 'b': point(2), 'c': point(2,2)}
        geometry = PublicGeometry(points, [('a','b'),('b','c')])
        nav = Navigator({}, points['a'], points['c'], geometry=geometry)
        near = point(1.2)
        geometry.links.add((tuple(near), tuple(points['b'])))
        self.assertEqual(nav.target(near), points['b'])
        self.assertEqual(nav.target(points['b']), points['c'])

    def test_directed_simulated_cost_selects_the_more_reliable_connection(self):
        points = {'a': point(0), 'b': point(3), 'c': point(0,4), 'd': point(6)}
        geometry = PublicGeometry(points, [('a','b'),('b','d'),('a','c'),('c','d')])
        baseline = Navigator({}, points['a'], points['d'], geometry=geometry)
        self.assertIn(points['b'], baseline.path)
        costs_seen = []
        def learned(a,b,seconds):
            costs_seen.append((list(a),list(b),seconds))
            return seconds+(20 if list(a)==points['b'] and list(b)==points['d'] else 0)
        learned_nav = Navigator({}, points['a'], points['d'], geometry=geometry, costs=learned, speed=6)
        self.assertIn(points['c'], learned_nav.path)
        self.assertNotIn(points['b'], learned_nav.path)
        self.assertIn((points['a'],points['b'],.5),costs_seen)
        with self.assertRaisesRegex(ValueError,'nonnegative seconds'):
            Navigator({}, points['a'],points['d'],geometry=geometry,costs=lambda *a:float('nan'))

    def test_failure_replans_without_deleting_an_unreached_waypoint(self):
        points = {'a': point(0), 'b': point(3), 'c': point(0,4), 'd': point(6)}
        geometry = PublicGeometry(points, [('a','b'),('b','d'),('a','c'),('c','d')])
        nav = Navigator({}, points['a'], points['d'], geometry=geometry)
        self.assertEqual(nav.target(points['a']), points['b'])
        for _ in range(26):
            nav.observe(points['a'], points['a'])
        self.assertEqual(nav.replans, 1)
        self.assertEqual(nav.target(points['a']), points['c'])
        self.assertEqual(nav.report()['failed_connections'], 1)
        self.assertEqual(nav.report()['failed_connection_details'][0]['to'], points['b'])
        self.assertEqual(nav.report()['current_leg'][1], points['c'])

    def test_moving_in_a_circle_triggers_progress_recovery(self):
        points = {'a': point(0), 'b': point(10)}
        geometry = PublicGeometry(points, [('a','b')], clear=lambda a,b:True)
        nav = Navigator({},points['a'],points['b'],geometry=geometry)
        before = points['a']
        for i in range(100):
            after = point(-.7+.4*math.cos(i*.7), .4*math.sin(i*.7))
            nav.observe(before, after)
            before = after
        self.assertGreaterEqual(nav.replans, 1)

    def test_precision_option_aligns_a_checked_corner_approach_without_skipping(self):
        points = {'a': point(0), 'b': point(2), 'c': point(2,2)}
        geometry = PublicGeometry(points, [('a','b'),('b','c')])
        nav = Navigator({}, points['a'], points['c'], geometry=geometry)
        near = point(1.8)
        geometry.links.add((tuple(near),tuple(points['b'])))
        self.assertEqual(nav.target(near), points['b'])
        state = SimpleNamespace(x=1.8,y=0.,z=0.,yaw=0.,grounded=True)
        self.assertEqual(nav.recovery_action(state),24)
        self.assertEqual(nav.report()['precision_interventions'],1)
        for _ in range(40):
            nav.recovery_action(state)
        self.assertEqual(nav.report()['precision_interventions'],30)
        self.assertIsNone(nav.recovery_action(state))
        self.assertEqual(nav.target(points['b']),points['c'])

    def test_unsupported_centre_recovers_only_toward_recent_grounded_history(self):
        points = {'a': point(0), 'b': point(10)}
        geometry = PublicGeometry(points, [('a','b')],clear=lambda a,b:a[0]<.55 and b[0]<.55)
        nav = Navigator({},points['a'],points['b'],geometry=geometry)
        before = points['a']
        for x in [.2,.4,.6,.9]:
            after = point(x)
            nav.observe(before,after)
            before=after
        for _ in range(25):
            nav.observe(before,before)
        self.assertEqual(nav.status,'no_supported_route')
        self.assertEqual(nav.report()['backtrack_events'],1)
        self.assertEqual(nav._escape_target,point(.4))
        self.assertEqual(nav.target(before),before)
        state=SimpleNamespace(x=.9,y=0.,z=0.,yaw=0.,grounded=True)
        self.assertIsNotNone(nav.recovery_action(state))

    def test_history_backtracking_does_not_reverse_a_drop_or_use_airborne_positions(self):
        points = {'a': point(0), 'b': point(10)}
        geometry = PublicGeometry(points, [('a','b')],clear=lambda a,b:a[0]<.55 and b[0]<.55)
        nav = Navigator({},points['a'],points['b'],geometry=geometry)
        nav._breadcrumbs.clear()
        nav._breadcrumbs.append((point(0,z=0),True))
        nav._breadcrumbs.append((point(.4,z=1),False))
        nav._begin_escape(point(.9,z=1))
        self.assertIsNone(nav._escape_target)
        self.assertEqual(nav.report()['backtrack_events'],0)

    def test_recovery_actions_are_bounded_and_reported_separately(self):
        points = {'a': point(0), 'b': point(10)}
        geometry = PublicGeometry(points, [('a','b')], clear=lambda a,b:True)
        nav = Navigator({},points['a'],points['b'],geometry=geometry)
        for _ in range(26):
            nav.observe(points['a'], points['a'])
        state = SimpleNamespace(x=0., y=0., z=0., yaw=0.)
        action = nav.recovery_action(state)
        self.assertIn(action,(1,4,5,6,7))
        self.assertEqual(nav.report()['recovery_interventions'],1)
        for _ in range(20):
            nav.observe(points['a'], points['a'])
        self.assertIsNone(nav.recovery_action(state))


if __name__ == '__main__':
    unittest.main()
