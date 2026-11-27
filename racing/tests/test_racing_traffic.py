import unittest
from unittest.mock import patch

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
