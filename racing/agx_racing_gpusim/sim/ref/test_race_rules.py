import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from race_rules import RaceRules, TrackGeometry
from track import Track


def straight(walls=()):
    return SimpleNamespace(
        s=np.array([0, 50, 99]), L=100, wl=np.full(3, 6), wr=np.full(3, 6),
        kit=None, raw={'walls': walls}, project=lambda x, y, index: (x % 100, y, 0),
    )


def wall(identity, y, collidable=True):
    return {'id': identity, 'collidable': collidable,
            'points': [{'x': -20, 'y': y}, {'x': 30, 'y': y}]}


class RaceRuleTests(unittest.TestCase):
    def test_geometric_road_exit_invalidates_lap_but_keeps_distance_and_crossing(self):
        rules = RaceRules(straight())
        rules.observe(0, 95, 0, 0, distance=95)
        rules.observe(1, 96, 6.2, 0)
        rules.observe(2, 97, 7, 0)
        self.assertFalse(rules.lap_valid)
        rules.observe(3, 1, 0, 0)
        self.assertEqual(rules.events[0]['kind'], 'off_track')
        self.assertEqual(len(rules.events), 1)
        self.assertEqual(rules.invalid_laps, {0})
        self.assertEqual((rules.completed_laps, rules.distance), (1, 101))
        self.assertTrue(rules.lap_valid)
        self.assertEqual(rules.status, 'racing')

    def test_body_wall_sweep_detects_a_crossing_between_samples(self):
        rules = RaceRules(straight([wall(3, 10), wall(4, 4, collidable=False)]))
        rules.observe(0, 0, 0, 0)
        rules.observe(1, 1, 14, 0)
        self.assertEqual([event['kind'] for event in rules.events], ['off_track', 'wall_contact'])
        self.assertEqual(rules.events[-1]['wall_ids'], (3,))
        self.assertEqual(rules.status, 'retired')
        self.assertEqual(rules.retirement_reason, 'wall_contact')

    def test_body_radius_reports_contact_while_the_center_is_clear(self):
        geometry = TrackGeometry(straight([wall(7, 8)]))
        clearance, identity = geometry.wall_clearance(0, 7.2, 0)
        self.assertEqual(identity, 7)
        self.assertAlmostEqual(clearance, -.15)
        self.assertEqual(geometry.wall_contacts((0, 7.2, 0), (0, 7.2, 0)), (7,))

    def test_physics_loop_stops_after_mapped_contact(self):
        rules = RaceRules(straight([wall(2, 8)]))
        state = SimpleNamespace(x=0, y=6, yaw=0)

        def drive_into_wall(car, track, model_state, action, environment, *, delta_override=None):
            model_state.y = 8

        with patch('race_rules.tick', side_effect=drive_into_wall) as physics:
            self.assertFalse(rules.step(None, state, {}, {}))
            self.assertFalse(rules.step(None, state, {}, {}))
        physics.assert_called_once()
        self.assertEqual(rules.events[-1]['tick'], 1)
        self.assertEqual(rules.retirement_reason, 'wall_contact')

    def test_stall_rule_is_strict_and_uses_a_rolling_window(self):
        rules = RaceRules(straight())
        for tick in range(2401):
            distance = max(0, (tick - 600) / 180)
            rules.observe(tick, 0, 0, 0, distance=distance)
        self.assertEqual(rules.status, 'racing')  # Exactly ten metres at 40 s.
        rules.observe(2401, 0, 0, 0, distance=10)
        self.assertEqual(rules.retirement_reason, 'stalled')
        self.assertLess(rules.events[-1]['net_progress_m'], 10)

    def test_stall_exempts_first_ten_seconds_and_restarts_after_pit(self):
        rules = RaceRules(straight([wall(8, 10)]))
        for tick in range(600):
            rules.observe(tick, 0, 0, 0)
        self.assertEqual(rules.status, 'racing')
        for tick in range(600, 2800):
            rules.observe(tick, 0, 14, 0, in_pit=True)
        for tick in range(2800, 4600):
            rules.observe(tick, 0, 0, 0)
        self.assertEqual(rules.events, [])
        rules.observe(4600, 0, 0, 0)
        self.assertEqual(rules.retirement_reason, 'stalled')

    def test_qualifying_off_track_invalidates_lap_without_stall(self):
        rules = RaceRules(straight(), phase='qualifying')
        for tick in range(2401):
            rules.observe(tick, 0, 7, 0)
        self.assertFalse(rules.lap_valid)
        self.assertEqual(rules.status, 'racing')

    def test_crossover_tunnel_passes_below_bridge_fence(self):
        track = Track('crossover')
        geometry = TrackGeometry(track)
        station = 2386.0
        point = (np.interp(station, track.s, track.x), np.interp(station, track.s, track.y),
                 track.hdg[np.searchsorted(track.s, station)])
        self.assertEqual(geometry.wall_contacts(point, point), (74,))
        self.assertEqual(geometry.wall_contacts(point, point, station), ())
        self.assertGreater(geometry.wall_clearance(*point, station=station)[0], 0)
        fence = next(w for w in track.raw['walls'] if w['id'] == 74)
        panel = next(p for p in fence['points'] if 4738 < p['s'] < 4773)
        on_bridge = (panel['x'], panel['y'], 0)
        self.assertIn(74, geometry.wall_contacts(on_bridge, on_bridge, panel['s']))
        self.assertLess(geometry.wall_clearance(*on_bridge, station=panel['s'])[0], 0)

    def test_real_highland_public_road_and_wall_are_distinct(self):
        geometry = TrackGeometry(Track('highland'))
        margin = geometry.road_clearance(6594.135, 6.426)
        clearance, identity = geometry.wall_clearance(-172.96860185934509, 784.6758139028833, -6.2426364763672515)
        self.assertLess(margin, 0)
        self.assertGreater(clearance, 20)
        self.assertIsNotNone(identity)


if __name__ == '__main__':
    unittest.main()
