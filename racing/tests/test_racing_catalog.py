import unittest

from coach import racing_catalog


def focus(track, **public):
    return {'match_id': 'race', 'seat': 3,
            'public_analysis': {'status': 'verified', 'match_id': 'race', 'our_seat': 3,
                                'track': {'id': track}, **public},
            'training': {'status': 'verified', 'match_id': 'race', 'seat': 3, 'sha256': 'trace'}}


def audit(**fields):
    return {'status': 'verified_replay', 'match_id': 'race', 'seat': 3,
            'trace_sha256': 'trace', 'action_mismatches': 0, **fields}


def reference(**fields):
    return {'references': [{'position': 2, 'seat': 8, 'completed_laps': 4,
                            'same_lap_crossings': [{'completed_laps': 4, 'deficit_s': 10.5}], **fields}]}


class RacingCatalogTests(unittest.TestCase):
    def test_parkland_keeps_pre_waiver_stop_separate_from_already_wet_stop(self):
        race = focus('parkland', our_result={'completed_laps': 4, 'wet_race': True},
                     pit_timeline_by_seat={'3': [{'kind': 'pit_entry', 'tick': 100, 'elapsed_from_lights_out_s': 210.},
                                                 {'kind': 'pit_exit', 'tick': 200}]},
                     race_control_line_segments_by_seat={'3': [
                         {'from_completed_laps': 0, 'elapsed_from_lights_out_bounds_s': [115., 115.1]},
                         {'from_completed_laps': 1, 'elapsed_from_lights_out_bounds_s': [214., 214.1]},
                     ]},
                     pace_comparison=reference(pit_entries=0))
        candidate = 'parkland_pit_timing'
        pre = racing_catalog.evidence(race, audit(first_wet_race_tick=150))
        self.assertEqual(pre['eligible'], [candidate])
        self.assertTrue(pre['entries'][candidate]['observations']['pit_before_observed_wet'])
        after = racing_catalog.evidence(race, audit(first_wet_race_tick=80))
        self.assertEqual(after['entries'][candidate]['status'], 'not_triggered')

    def test_crossover_uses_the_damage_location_rather_than_earlier_passage(self):
        window = {'phase': 'race', 'reported_reason': 'damage', 'preceding_public_samples': [{'s': 5240}, {'s': 5600}]}
        race = focus('crossover', our_incidents=[], retirement_windows=[window])
        candidate = 'crossover_corner_recovery'
        self.assertEqual(racing_catalog.evidence(race)['entries'][candidate]['status'], 'not_triggered')
        window['preceding_public_samples'].reverse()
        self.assertEqual(racing_catalog.evidence(race)['eligible'], [candidate])

    def test_highland_needs_same_trace_clean_calls_in_the_deficit_sector(self):
        sector = [2250, 2500]
        race = focus('highland', our_result={'classified': True}, pace_comparison=reference(
            largest_section_deficits=[{'station_m': sector, 'matched_laps': 2, 'median_deficit_s': 2.6}]))
        candidate = 'highland_clean_pace'
        row = {'phase': 'race', 'context': 'clean', 'station_m': sector, 'calls': 65,
               'speed_mean_mps': 31, 'target_mean_mps': 33}
        good = audit(sectors=[row])
        self.assertEqual(racing_catalog.evidence(race, good)['eligible'], [candidate])
        wrong_trace = {**good, 'trace_sha256': 'unrelated'}
        self.assertEqual(racing_catalog.evidence(race, wrong_trace)['entries'][candidate]['status'], 'waiting_evidence')
        row['context'] = 'traffic'
        self.assertEqual(racing_catalog.evidence(race, good)['entries'][candidate]['status'], 'waiting_evidence')

    def test_public_replay_for_another_seat_is_not_current_evidence(self):
        wrong = focus('parkland')
        wrong['public_analysis']['our_seat'] = 2
        packet = racing_catalog.evidence(wrong)
        self.assertIsNone(packet['track_id'])
        self.assertEqual(packet['eligible'], [])
        self.assertEqual(packet['entries']['parkland_pit_timing']['status'], 'waiting_evidence')
