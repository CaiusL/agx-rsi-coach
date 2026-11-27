import ast
from types import SimpleNamespace
import unittest

from coach import racing_driver, racing_pit_trial
from coach.config import ROOT
from coach.omlx import OmlxError
from racing.tests.test_racing_catalog import focus, reference


def evidence():
    race = focus(
        'parkland',
        our_result={'completed_laps': 4, 'wet_race': True},
        pit_timeline_by_seat={'3': [
            {'kind': 'pit_entry', 'tick': 100, 'elapsed_from_lights_out_s': 210.},
            {'kind': 'pit_exit', 'tick': 200, 'payload': {'pit_elapsed_s': 35.766}},
        ]},
        race_control_line_segments_by_seat={'3': [
            {'from_completed_laps': 0, 'elapsed_from_lights_out_bounds_s': [114., 114.1]},
            {'from_completed_laps': 1, 'elapsed_from_lights_out_bounds_s': [214., 214.1]},
        ]},
        winner_seat=2,
        field_results={'2': {'completed_laps': 4, 'control_line_crossing_s': 394.78}},
        pace_comparison=reference(pit_entries=0),
    )
    race['public_analysis']['track']['length_m'] = 5795.843
    return race


def car(lap=1, *, circuit=5795.843, elapsed=207.33):
    return SimpleNamespace(
        c={'pit_state': 0, 'pit_stops': 0, 'lap': lap, 'tyre_wear': [.08] * 4,
           'status': 'racing', 'speed_mps': 56., 'heading_error': 0.,
           'front_sliding': False, 'rear_sliding': False, 'compound': 'soft'},
        o={'phase': 'race', 'laps_total': 4, 'phase_tick': round(elapsed * 60),
           'track_length_m': circuit, 'weather': {'condition': 'damp'},
           'forecast': {'rain_probability': .99}},
        ctrl={'stops': [{'lap': 1, 'compound': 'medium', 'request_ahead_m': 180}]},
        p={'pit_entry_s': circuit - 80}, length=circuit, s=(lap + 1) * circuit - 150,
        compounds={'soft'}, wet_race=False, rivals=[], diagnostic={},
    )


class RacingPitTrialTests(unittest.TestCase):
    def setUp(self):
        source = (ROOT / 'racing/assets/template/agent.py').read_text()
        self.book = {'stops': [{'lap': 1, 'compound': 'medium', 'request_ahead_m': 180}],
                     'name': 'reviewed', 'start_compound': 'soft'}
        self.code = racing_driver.snapshot('wrapper', source)
        self.incumbent = racing_driver.methods(source)

    def trial(self):
        book, code, experiment = racing_pit_trial.propose(self.book, self.code, evidence())
        return book, racing_driver.methods(racing_driver.unpack(code)[1]), experiment

    def test_candidate_changes_only_pit_method_and_preserves_the_dry_fallback(self):
        book, methods, experiment = self.trial()
        self.assertEqual(book['stops'], self.book['stops'])
        self.assertEqual(experiment['catalog_scope'], {'track_id': 'parkland', 'stop_lap': 2})
        changed = [key for key in self.incumbent if ast.dump(methods[key]) != ast.dump(self.incumbent[key])]
        self.assertEqual(changed, ['pit'])
        namespace = {}
        exec(ast.unparse(methods['pit']), namespace)
        pit = namespace['pit']
        early = car()
        self.assertEqual(pit(early), (False, 'medium'))  # Same approach cap, no request.
        self.assertTrue(early.diagnostic['pit_timing_deferred'])
        self.assertEqual(pit(car(lap=2)), (True, 'medium'))  # Forecast does not waive the rule.
        wet = car(lap=2)
        wet.wet_race = True  # Actual wet was observed before the late opportunity.
        self.assertEqual(pit(wet), (False, None))

    def test_late_clock_worn_tyres_traffic_and_other_tracks_preserve_original_request(self):
        _, methods, _ = self.trial()
        namespace = {}
        exec(ast.unparse(methods['pit']), namespace)
        pit = namespace['pit']
        traffic = car()
        traffic.rivals = [{'gap_m': 20., 'lap': 1}]
        worn = car()
        worn.c['tyre_wear'] = [.85] * 4
        for case in (car(elapsed=320), worn, traffic, car(circuit=6999.367)):
            self.assertEqual(pit(case), (True, 'medium'))
            self.assertNotIn('pit_timing_deferred', case.diagnostic)

    def test_changed_source_or_missing_version_bound_evidence_cannot_construct_trial(self):
        wrapper, source = racing_driver.unpack(self.code)
        altered = source.replace("request_ahead_m', 150)", "request_ahead_m', 151)", 1)
        unrelated = racing_driver.snapshot(wrapper, altered)
        self.assertFalse(racing_pit_trial.supports(unrelated))
        with self.assertRaises(OmlxError):
            racing_pit_trial.propose(self.book, unrelated, evidence())
        race = evidence()
        race['training']['seat'] = 5
        with self.assertRaises(OmlxError):
            racing_pit_trial.propose(self.book, self.code, race)
