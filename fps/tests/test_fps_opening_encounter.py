"""Opening evaluation fixtures with declared, deterministic geometry and damage rules."""

from types import SimpleNamespace

from coach import fps_engine_maps, fps_engine_sim, fps_opening_encounter, fps_plan, fps_plan_evidence, fps_plan_workflow
from coach.fps_tactics import base_observation


def _route_evaluation(monkeypatch, deltas, prediction):
    variant = {'before': 'A', 'after': 'B'}
    monkeypatch.setattr(fps_plan, 'verify', lambda *_args, **_kw: {'schema': 1})
    monkeypatch.setattr(fps_plan, 'is_map_schema', lambda _: False)
    monkeypatch.setattr(fps_plan, 'read_book', lambda archive, **_: {'default_site': variant[archive]})
    monkeypatch.setattr(fps_plan, 'validate_book', lambda book, **_: book)
    monkeypatch.setattr(fps_plan, 'changed_lever', lambda *_args, **_kw: 'default_site')
    monkeypatch.setattr(fps_plan_evidence, '_load_policy', lambda *_: object())
    monkeypatch.setattr(fps_engine_sim, 'manifest', lambda: 'fixture-engine')
    monkeypatch.setattr(fps_engine_maps, 'fingerprint', lambda _: 'fixture-map')
    pairs = [{'id': f'nevaio:{i}', 'decision_changed': True,
              'reference': {'arrived': True, 'elapsed_s': 10., 'objective_completed': True},
              'candidate': {'arrived': True, 'elapsed_s': 10. + delta, 'objective_completed': True}}
             for i, delta in enumerate(deltas)]
    monkeypatch.setattr(fps_plan_evidence, '_opening_cases', lambda *_args, **_kw: (pairs, []))
    return fps_plan_evidence.evaluate('before', 'after', lever='default_site',
        records=[{'map': {'id': 'nevaio-fixture'}, 'map_sha256': 'fixture-map'}],
        predicted_outcome=prediction)


def test_nevaio_style_route_slowdown_leaves_opening_survival_unmeasured(monkeypatch):
    result = _route_evaluation(monkeypatch, (2.5, 2.9, 3., 3.2), 'opening_survival')
    assert result['ok'] and not result['gain']
    assert result['summary']['median_completed_pair_time_delta_s'] == 2.95
    assert result['opening_survival']['status'] == 'unmeasured'


def test_dominating_objective_gain_qualifies_for_experimental_caution_exception(monkeypatch):
    result = _route_evaluation(monkeypatch, (-3., -2., -2., -1.), 'objective_progress')
    assert result['admissible'] and result['gain']
    assert result['summary']['opponent_free_objective_gain'] is True
    assert 'opening_survival' not in result['summary']
    receipt = {'caution': True, 'corroborated': False}
    assert fps_plan_workflow.publication_policy_issue(receipt, result, experimental=True) is None
    assert fps_plan_workflow.publication_policy_issue(receipt, result, experimental=False)


def test_first_contact_observation_reports_absolute_weapon_ready_tick():
    world = SimpleNamespace(geometry=SimpleNamespace(raycast=lambda *_: (False,)))
    probe = fps_opening_encounter.Encounter(world, {'position': (15, 0, 0), 'reaction_ticks': 18}, 'T')
    obs = base_observation('attack')
    obs['me']['crouch'] = False
    obs['match_tick'] = 360
    assert probe.observe(obs)
    probe.act({'fire': True}, 360)
    for tick in (363, 366, 369):
        obs['match_tick'] = tick
        assert probe.observe(obs)
        ready_at = obs['me']['weapons'][0]['shot_ready']
        assert ready_at == 369
        assert (ready_at <= tick) == (tick == 369)


def test_first_contact_credits_earlier_response_only_with_objective_progress():
    world = SimpleNamespace(geometry=SimpleNamespace(raycast=lambda own, _: (own[0] < 4,)))
    fixture = {'position': (15, 0, 0), 'reaction_ticks': 6}

    def arm(fire_after, move=True):
        probe = fps_opening_encounter.Encounter(world, fixture, 'T')
        obs = base_observation('attack')
        for tick in range(0, 220, 3):
            obs['match_tick'] = tick
            obs['me'].update(x=min(12, tick / 3) if move else 0, crouch=False)
            if not probe.observe(obs):
                break
            probe.act({'fire': tick >= fire_after}, tick)
        return {**probe.metrics(), 'arrived': move and obs['me']['x'] == 12,
                'progress_fraction': obs['me']['x'] / 12}

    reference = arm(36)
    improved = arm(12)
    assert reference['damage_before_first_action'] == 20
    assert improved['damage_before_first_action'] == 0
    def pair(candidate):
        return {'map_id': 'nevaio-fixture', 'side': 'T', 'role': 'carrier', 'split': 'held_out',
                'reference': reference, 'candidate': candidate}
    assert fps_opening_encounter.summarize([pair(improved)])['gain']
    unchanged = fps_opening_encounter.summarize([pair(reference)])
    assert unchanged['cohorts'][0]['matched'] == 1 and not unchanged['gain']
    spawn = fps_opening_encounter.summarize([pair(arm(12, move=False))])
    assert spawn['cohorts'][0]['regressions'] == 1 and not spawn['gain']


def test_fixtures_avoid_spawn_los_and_fall_back_to_per_route_on_separated_maps():
    # Spawn at (0, 0, 0); A lane goes east (+x), B lane goes north (+y) > 80 m apart.
    lane_a = {'target': 'A', 'start': (0.0, 0.0, 0.0), 'waypoints': [(0.0, 0.0, 0.0), (40.0, 0.0, 0.0), (70.0, 0.0, 0.0)]}
    lane_b = {'target': 'B', 'start': (0.0, 0.0, 0.0), 'waypoints': [(0.0, 0.0, 0.0), (0.0, 40.0, 0.0), (0.0, 70.0, 0.0)]}

    # (15, 0, 0) has direct spawn LOS; (55, 10, 0) and (60, 10, 0) only see lane A (spawn blocked).
    # (10, 55, 0) and (10, 60, 0) only see lane B (spawn blocked).
    def raycast(src, dst):
        if dst[:2] == (0.0, 0.0):
            return (src[:2] != (15.0, 0.0),)
        return (False,)

    world = SimpleNamespace(
        geometry=SimpleNamespace(raycast=raycast),
        routes={
            'train': [((15.0, 0.0, 0.0), (55.0, 10.0, 0.0), 1), ((10.0, 55.0, 0.0), (10.0, 56.0, 0.0), 1)],
            'heldout': [((60.0, 10.0, 0.0), (61.0, 10.0, 0.0), 1), ((10.0, 60.0, 0.0), (10.0, 61.0, 0.0), 1)],
        },
    )

    # Single-lane fixture skips the closer spawn-LOS point (15, 0, 0) and picks (55, 10, 0).
    single = fps_opening_encounter.fixtures(world, [lane_a])
    assert single['standard']['placement'] == 'shared'
    assert single['standard']['spawn_los'] is False
    assert single['standard']['position'] == (55.0, 10.0, 0.0)
    assert single['held_out']['position'] == (61.0, 10.0, 0.0)

    # Separated A/B lanes cannot share one <=32m point -> deterministic per-route fixtures.
    separated = fps_opening_encounter.fixtures(world, [lane_a, lane_b])
    assert separated['standard']['placement'] == 'per_route'
    assert separated['held_out']['placement'] == 'per_route'
    assert fps_opening_encounter.resolve_fixture(separated['standard'], 'A')['position'] == (55.0, 10.0, 0.0)
    assert fps_opening_encounter.resolve_fixture(separated['standard'], 'B')['position'] == (10.0, 56.0, 0.0)
    assert fps_opening_encounter.resolve_fixture(separated['held_out'], 'A')['position'] == (61.0, 10.0, 0.0)
    assert fps_opening_encounter.resolve_fixture(separated['held_out'], 'B')['position'] == (10.0, 61.0, 0.0)

    summary = fps_opening_encounter.summarize([{
        'map_id': 'separated-fixture', 'side': 'T', 'role': 'carrier', 'split': 'held_out',
        'fixture': separated['held_out'],
        'reference': {'contact_tick': 500, 'damage_before_first_action': 20, 'survived_opening': True, 'arrived': True, 'progress_fraction': 1.0},
        'candidate': {'contact_tick': 500, 'damage_before_first_action': 0, 'survived_opening': True, 'arrived': True, 'progress_fraction': 1.0},
    }])
    assert summary['status'] == 'unmeasured' and summary['gain'] is False
    assert summary['cohorts'][0]['matched'] == 0
    assert summary['placements'] == ['per_route']


def test_same_site_delay_trial_passes_only_active_lane_to_encounter_fixtures(monkeypatch):
    seen_targets = []
    monkeypatch.setattr(fps_opening_encounter, 'fixtures', lambda _world, lanes: (
        seen_targets.append([lane['target'] for lane in lanes]) or {}
    ))
    world = SimpleNamespace(map={'id': 'molo-fixture'})
    lanes = [
        {'id': 'T-A', 'side': 'T', 'origin': 'spawn', 'target': 'A', 'start': (0, 0, 0), 'yaw': 0.0, 'waypoints': [(0, 0, 0), (30, 0, 0)]},
        {'id': 'T-B', 'side': 'T', 'origin': 'spawn', 'target': 'B', 'start': (0, 0, 0), 'yaw': 0.0, 'waypoints': [(0, 0, 0), (0, 30, 0)]},
    ]
    nav = SimpleNamespace(
        scenarios=lambda _m: lanes,
        varied_resets=lambda _w, items, _s: items,
    )
    env = SimpleNamespace(World=lambda _r: world)
    monkeypatch.setattr(fps_plan_evidence, '_opening_run', lambda *_a, **_kw: {
        'emitted_decision': {'site': 'B'}, 'selected_site': 'B', 'first_objective_command': {'tick': 400}, 'status': 'measured',
    })
    policies = {'reference': object(), 'candidate': object()}
    plans = {'reference': {'default_site': 'B', 't_departure_delay_ticks': 0},
             'candidate': {'default_site': 'B', 't_departure_delay_ticks': 60}}
    encounter_rows = []
    fps_plan_evidence._opening_cases(policies, plans, 'default_site', [{}], nav, env,
                                     delay_field='t_departure_delay_ticks', splits=('standard',),
                                     encounter_rows=encounter_rows)
    assert seen_targets and all(targets == ['B'] for targets in seen_targets)
