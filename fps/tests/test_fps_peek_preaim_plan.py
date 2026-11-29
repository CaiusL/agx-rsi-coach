"""Test the trace evidence and the fixed opening/engagement witness."""

from pathlib import Path

import pytest

from coach import fps_peek_preaim_baseline as preaim, fps_plan, fps_plan_guidance, loop, validation_policy
from coach.fps_mirage_seat2 import _package_folder


def test_first_contact_stops_when_target_is_lost():
    summary = {}
    me = {'x': 0., 'y': 0., 'yaw': 0., 'active_slot': 1,
          'weapons': [None, {'id': 'usp', 'ammo': 12, 'shot_ready': 0}]}
    enemy = {'seat': 5, 'x': 40., 'y': -40.}
    for tick, visible, fire in ((360, [], False), (363, [enemy], False), (366, [enemy], False),
                                (369, [], False), (372, [enemy], True)):
        fps_plan_guidance.contact_sample(summary, {'match_tick': tick, 'visible': visible},
                                         me, {'fire': fire}, (tick - 360) / 60)
    assert summary['weapon_at_contact'] == 'usp'
    assert summary['first_fire_request_s'] == .20
    assert summary['first_contact'] == {'horizontal_range_m': 56.6, 'yaw_error_deg': 45.,
                                       'weapon_ready_on_first_visible': True, 'continuous_visible_s': .05}


@pytest.mark.fps_archive
def test_fixed_contact_and_side_specific_planning_context_use_the_retained_trial_66_package():
    try:
        reference = fps_plan.plan_reference(fps_plan.MAP_SCHEMA)
    except FileNotFoundError as exc:
        pytest.skip(f'Local approved package unavailable: {exc.filename}')
    data = preaim.fixture()
    assert reference.identity['bundle_sha256'] == data['reference_bundle_sha256']
    map_id = 'borgo-r3-v54'
    review = preaim.planning_evidence(reference.identity, map_id)
    assert set(review['T_openings']) == set(review['CT_holds']) == {'A','B'}
    assert any(row['source_site'] == 'A' and row['angle'] == 'A-side ramp west'
               for row in review['T_openings']['B'])
    assert preaim.planning_evidence({**reference.identity, 'source_sha256': 'old'}, map_id) is None
    with _package_folder(Path('reference.zip'), reference.bundle) as folder:
        measured = preaim.check(folder, reference.identity)
    assert measured['ok'] and measured['first_fire_request_s'] == .35
    assert preaim.CHECK in validation_policy.HARD_FPS and preaim.CHECK in loop.FPS_PRESERVATION_CHECKS
