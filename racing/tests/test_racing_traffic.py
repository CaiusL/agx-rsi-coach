import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from coach import racing_distance_runner, racing_incident, racing_traffic


class RecordedRivalStationTests(unittest.TestCase):
    def car(self, track, index, *, seat=1, lap=0, in_pit=False):
        return dict(seat=seat, lap=lap, status='racing', in_pit=in_pit,
                    x=track.x[index], y=track.y[index], yaw=track.hdg[index],
                    s=track.s[index], speed_mps=40.)

    def traffic(self, track, cars_by_tick, *, first_phase_tick=1000):
        frames = [dict(phase='race', tick=2000 + i * 3,
                       phase_tick=first_phase_tick + i * 3, weather={}, cars=cars)
                  for i, cars in enumerate(cars_by_tick)]
        checkpoint = {'tick': 2000, 'phase_tick': first_phase_tick}
        with (patch.object(racing_traffic, '_checkpoint', return_value=({}, checkpoint)),
              patch.object(racing_incident, 'verified_path'),
              patch.object(racing_incident, 'rows', return_value=iter(frames))):
            return racing_traffic.RaceTraffic(
                track, None, {'our_seat': 0, 'source_files': {}}, lap=0,
                station=0., finish_tick=frames[-1]['phase_tick'])

    def rivals(self, traffic, tick, distance):
        obs = dict(tick=tick, self={'distance': distance, 'n': 0., 'speed_mps': 35.}, rivals=[])
        traffic.populate(obs)
        return obs['rivals']

    def test_rival_reappearing_after_pit_is_ahead_at_its_official_station(self):
        track = racing_distance_runner.Track('highland')
        before = self.car(track, 3325, lap=2)
        in_pit = self.car(track, 3330, lap=2, in_pit=True)
        after = self.car(track, 600, lap=2)
        traffic = self.traffic(track, [[before], [in_pit], [after]])
        distance = 2 * track.L + after['s']
        self.assertFalse(self.rivals(traffic, 2003, distance - 20.))
        rival, = self.rivals(traffic, 2006, distance - 20.)
        self.assertAlmostEqual(rival['gap_m'], 20.)
        self.assertAlmostEqual(rival['dn'], 0.)

    def test_crossover_projects_each_rival_on_its_own_bridge_deck(self):
        track = racing_distance_runner.Track('crossover')
        lower = self.car(track, 1189)
        upper = self.car(track, 2378, seat=2)
        # At the crossing both decks can have the same horizontal footprint.
        upper['x'], upper['y'] = lower['x'], lower['y']
        traffic = self.traffic(track, [[lower, upper], [lower, upper]])
        for car in (lower, upper):
            with self.subTest(seat=car['seat']):
                rival, = self.rivals(traffic, 2000, car['s'] - 15.)
                self.assertEqual(rival['seat'], car['seat'])
                self.assertAlmostEqual(rival['gap_m'], 15.)
                self.assertLess(abs(rival['dn']), .5)

    def test_recorded_collision_distinguishes_crossover_levels(self):
        track = racing_distance_runner.Track('crossover')
        bridge = next(z for z in track.raw['structures'] if z['kind'] == 'bridge')
        tunnel = next(z for z in track.raw['structures'] if z['kind'] == 'tunnel')
        bridge_s = (bridge['s_start'] + bridge['s_end']) / 2
        tunnel_s = (tunnel['s_start'] + tunnel['s_end']) / 2
        previous = (0., 0., 0.)
        state = SimpleNamespace(x=1., y=0., yaw=0., s=bridge_s, i_trk=0)
        for peer_s, own_before, collision in ((tunnel_s, bridge_s, False), (bridge_s, bridge_s, True),
                                               (tunnel_s, bridge['s_start'] - .01, True)):
            with self.subTest(peer=peer_s, own_before=own_before):
                traffic = racing_traffic.RaceTraffic.__new__(racing_traffic.RaceTraffic)
                traffic.track, traffic.traffic_until = track, 104
                traffic.contact, traffic.wall, traffic.gaps = None, 3., {}
                peers = {101: {1: (.5, -2., 0., peer_s, 0., 0.)},
                         102: {1: (.5, 2., 0., peer_s, 0., 0.)}}
                traffic._peers = peers.__getitem__
                rules = SimpleNamespace(geometry=Mock(), _station=bridge_s, events=[])
                rules.geometry.wall_clearance.return_value = (2., None)
                with patch.object(track, 'project', return_value=(own_before, 0., 0)):
                    self.assertEqual(traffic.check_step(rules, 101, previous, state), collision)
                if collision:
                    self.assertLess(traffic.contact['clearance_m'], 0.)
                else:
                    self.assertEqual(traffic.gaps, {})
                    traffic.ticks, traffic.hold, traffic.blocker = (101, 102), {}, None
                    traffic.contact = {'seat': 1, 'tick': 102}
                    traffic.own_poses = {101: (*previous, bridge_s), 102: (1., 0., 0., bridge_s)}
                    traffic.peer_rows = {1: {tick: rows[1] for tick, rows in peers.items()}}
                    self.assertGreater(traffic.recorded_contact_clearance(), 5.)

    def test_crossing_wrap_preserves_a_continuous_gap(self):
        track = racing_distance_runner.Track('parkland')
        before = self.car(track, -1)
        after = self.car(track, 0, lap=1)
        traffic = self.traffic(track, [[before], [after]])
        rival, = self.rivals(traffic, 2001, track.L - 10.)
        expected = (2 * before['s'] + track.L) / 3
        self.assertAlmostEqual(rival['gap_m'], expected - (track.L - 10.))
        grid = self.traffic(track, [[before], [before]], first_phase_tick=0)
        self.assertLess(grid._peers(2000)[1][3], 0.)
