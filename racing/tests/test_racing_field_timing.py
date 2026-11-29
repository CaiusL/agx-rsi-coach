import copy
import unittest
from coach.racing_field_timing import evaluate_timing_case


def sample(t, station, lap=1, *, peer=True):
    return {'time_s': t, 'x_m': station, 'y_m': 0., 'speed_mps': 10.,
            'station_m': station, 'lap': lap, 'n_m': 0.,
            'peers': {'2': {'gap_m': 20., 'dn_m': 3.}} if peer else {}}


def path(times):
    return [sample(times[0], 9), sample(times[1], 11), sample(times[2], 19),
            sample(times[3], 21), sample(times[4], 99), sample(times[5], 1, 2)]


def spec():
    return {'track_length_m': 100, 'lap': 1, 'pre_station_m': 10, 'post_station_m': 20,
            'next_lap': 2, 'next_station_m': 0, 'next_line_kind': 'lap_line',
            'calibration_stations_m': [10, 20], 'max_sample_interval_s': 20,
            'caps': {'clock_s': 1, 'position_m': 1, 'speed_mps': 1, 'lateral_m': 1,
                     'peer_gap_m': 1, 'peer_lateral_m': 1},
            'rationale': 'Provisional test caps', 'parent_sha256': 'abc', 'raced_sha256': 'abc'}


class TimingTests(unittest.TestCase):
    def setUp(self):
        self.parent = path([0, .1, 5, 5.1, 20, 20.1])
        self.recorded = copy.deepcopy(self.parent)
        self.candidate = path([0, .1, 4, 4.1, 18, 18.1])
        self.spec = spec()

    def evaluate(self):
        return evaluate_timing_case(self.parent, self.candidate, self.recorded, self.spec)

    def test_sustained_gain(self):
        result = self.evaluate()
        self.assertEqual(result['status'], 'gain_supported', result)
        self.assertAlmostEqual(result['crossings']['post_conflict']['gain_s'], 1)
        self.assertAlmostEqual(result['crossings']['next_line']['gain_s'], 2)

    def test_temporary_gain_does_not_pass(self):
        self.candidate[-2:] = self.parent[-2:]
        self.assertEqual(self.evaluate()['status'], 'gain_not_demonstrated')

    def test_recorded_drift_is_inconclusive(self):
        self.recorded[2]['time_s'] += 1.1
        self.recorded[3]['time_s'] += 1.1
        self.assertEqual(self.evaluate()['status'], 'inconclusive')

    def test_missing_peer_and_unmatched_parent(self):
        for row in self.recorded:
            row['peers'] = {}
        self.assertEqual(self.evaluate()['status'], 'inconclusive')
        self.recorded = copy.deepcopy(self.parent)
        self.spec['raced_sha256'] = 'other'
        self.assertEqual(self.evaluate()['status'], 'inconclusive')

    def test_missing_marker_or_misaligned_next_line(self):
        self.candidate = self.candidate[:-2]
        self.assertEqual(self.evaluate()['status'], 'inconclusive')
        self.candidate = copy.deepcopy(self.parent)
        self.spec['next_lap'] = 1
        self.assertEqual(self.evaluate()['status'], 'inconclusive')

    def test_repeated_crossing_is_ambiguous(self):
        # A car returning across the same station cannot get warmup credit.
        self.candidate[2:2] = [sample(.2, 9), sample(.3, 11)]
        self.assertEqual(self.evaluate()['status'], 'inconclusive')

    def test_remote_peer_visibility_does_not_invalidate_calibration(self):
        for row in self.parent:
            row['peers']['remote'] = {'gap_m': 400., 'dn_m': 2.}
        self.assertEqual(self.evaluate()['status'], 'gain_supported')

    def test_near_peer_missing_in_either_arm_fails_closed(self):
        for row in self.parent:
            row['peers']['near'] = {'gap_m': 99., 'dn_m': 2.}
        self.assertEqual(self.evaluate()['status'], 'inconclusive')

    def test_peer_disappearing_within_crossing_bracket_fails_closed(self):
        self.parent[0]['peers']['near'] = {'gap_m': 99., 'dn_m': 2.}
        self.assertEqual(self.evaluate()['status'], 'inconclusive')

    def test_lap_four_finish_requires_after_line_sample(self):
        # A finish time scalar, without established provenance, is not enough.
        self.spec.update(lap=4, next_lap=5)
        for rows in (self.parent, self.candidate, self.recorded):
            for row in rows:
                row['lap'] += 3
            rows.pop()
        self.assertEqual(self.evaluate()['status'], 'inconclusive')

    def test_trusted_finish_event_is_bounded_to_final_sample(self):
        self.spec.update(lap=4, next_lap=5, max_sample_interval_s=.2)
        for rows in (self.parent, self.candidate, self.recorded):
            for row in rows:
                row['lap'] += 3
            rows.pop()
        self.spec['trusted_finish_crossings'] = {
            'parent': {'time_s': 20.1, 'completed_laps': 4, 'end': 'finished'},
            'candidate': {'time_s': 18.1, 'completed_laps': 4, 'end': 'finished'}}
        result = self.evaluate()
        self.assertEqual(result['status'], 'gain_supported', result)
        self.assertEqual(result['crossings']['next_line']['parent']['source'], 'simulator_lap_crossing')
        self.spec['trusted_finish_crossings']['candidate']['time_s'] = 18.3
        self.assertEqual(self.evaluate()['status'], 'inconclusive')

    def test_finish_requires_actual_finish_and_near_line_sample(self):
        self.spec.update(lap=4, next_lap=5)
        for rows in (self.parent, self.candidate, self.recorded):
            for row in rows:
                row['lap'] += 3
            rows.pop()
        event = {'time_s': 20.1, 'completed_laps': 4, 'end': 'finished'}
        self.spec['trusted_finish_crossings'] = {'parent': event, 'candidate': dict(event, time_s=18.1)}
        self.parent[-1]['station_m'] = 50
        self.assertEqual(self.evaluate()['status'], 'inconclusive')
        self.parent[-1]['station_m'] = 99
        event['end'] = 'time_limit'
        self.assertEqual(self.evaluate()['status'], 'inconclusive')

    def test_large_bracketing_interval_cannot_prove_crossing(self):
        self.spec['max_sample_interval_s'] = .05
        self.assertEqual(self.evaluate()['status'], 'inconclusive')

    def test_distinct_lap_line_does_not_use_prior_lap(self):
        self.spec['next_lap'] = 3
        self.assertEqual(self.evaluate()['status'], 'inconclusive')


if __name__ == '__main__':
    unittest.main()
