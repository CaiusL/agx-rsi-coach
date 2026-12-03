"""Control exposure and phase-specific outcome regressions from compact paired fixtures."""

import pytest

from coach import racing_validation


def make_pair(phase='race', *, changed=False, exposed=True, qualifying=(None, None)):
    old, new = qualifying
    common = {'track': 'highland', 'profile': 'dry', 'phase': phase, 'clean': True,
              'end': 'finished', 'completed_laps': 4, 'dry_compound_rule_met': True,
              'distance_trace': [[0., 0.], [100., 5.], [400., 20.]]}
    return {'parent_sha256': 'a' * 64,
            'before': {**common, 'qualifying_s': old,
                       'first_control_change': {'distance_m': 100., 'tick': 300, 'station_m': 100.,
                                                'controls': {'throttle': {'parent': .5, 'candidate': .7}}}
                       if changed else None},
            'after': {**common, 'qualifying_s': new,
                      'method_calls': {'straight_attack': {'calls': 10, 'in_scope': 10 if exposed else 0}}}}


def test_qualifying_gain_is_separate_from_tied_race_and_grid_calibration():
    official = {'match_id': 'fixture-highland', 'package': {'bundle_sha256': 'a' * 64}, 'seat': 0,
                'qualifying_s': 139., 'starting_position': 3, 'qual_weather': {'peak_wetness': 0},
                'field': [{'seat': 0, 'qualifying_s': 139.}, {'seat': 1, 'qualifying_s': 127.},
                          {'seat': 2, 'qualifying_s': 125.}]}
    trial = racing_validation.paired_result(make_pair('qualifying', changed=True, qualifying=(140., 130.)),
                                             {}, official=official)
    assert trial['phase'] == 'qualifying' and trial['comparison_status'] == 'measured_gain'
    assert trial['qualifying_time_delta_s'] == -10.
    assert trial['estimated_grid']['before'] == trial['estimated_grid']['after'] == 3
    assert trial['estimated_grid']['parent_time_error_s'] == 1.
    race = racing_validation.paired_result(make_pair(), {})
    assert race['phase'] == 'race' and race['comparison_status'] == 'unchanged_controls'
    assert race['equal_distance']['gap_s'] == 0


@pytest.mark.parametrize(('changed', 'exposed', 'status'), [
    (False, False, 'absent_exposure'), (True, True, 'changed_controls_no_gain'),
])
def test_weather_never_triggered_and_changed_controls_with_same_finish_are_distinct(changed, exposed, status):
    outcome = racing_validation.paired_result(make_pair(changed=changed, exposed=exposed), {})
    assert outcome['comparison_status'] == status
    assert outcome['before']['completed_laps'] == outcome['after']['completed_laps'] == 4
    assert outcome['after']['method_calls']['straight_attack']['calls'] == 10
    if changed:
        assert outcome['first_control_change']['tick'] == 300
        assert outcome['equal_distance']['after_first_change']['gap_s'] == 0
