"""Synthetic tests for the newly authored combat repair.

No retained implementation, match export, or recorded trajectory is used. The
source scaffold contains only required edit anchors, surrounded by authored test
logic. The trajectory model checks geometry, not engine damage or match outcomes.
"""
from __future__ import annotations

import ast
import math

import pytest

from coach.fps_loss_repair_combat import BODY_TRACKING, transform


# An authored edit target, not a retained executable. Exact anchor lines match
# the minimal snippets already present in the production patch.
SYNTHETIC_SOURCE = '''
def _settled_long_attack_shot(observation, me, enemy, action, previous_hp):
    return dict(action, fire=False)


def fight(me, enemy):
    part, tick = enemy['parts'][0], me['sample_tick']
    identity = (me['equipment'], enemy['identity'])
    distance = math.hypot(enemy['x'] - me['x'], enemy['y'] - me['y'])
    bearing = math.atan2(me['y'] - enemy['y'], enemy['x'] - me['x'])
    profile, conflict = True, me.get('blocked', False)
    pitch_error, aligned = 0., me.get('aligned', False)
    drift, fallback, head_pitch_error, head_aligned = .001, False, .002, False
    tracking_lead = 0.
    if enemy.get('select_head'):
        if enemy.get('long_head'):
            if enemy.get('parts'):
                if enemy.get('head_ready'):
                    tracking_lead = drift
        else:
            if enemy.get('parts'):
                if not fallback:
                    pitch_error, aligned = head_pitch_error, head_aligned
    # Contact reached with a visible part but still 0 shots: the gate must
    fire = bool(me.get('permit_fire') and aligned and not conflict)
    return {'fire': fire, 'steer': tracking_lead if not fire else 0.}


DUEL_AIM_MEMORY = ('combat_ammo', 'actual_burst', 'burst_until',
                   'combat_head_track', 'combat_head_attempt')


def synthetic_round_reset():
    for field in ('synthetic_round_value',
                  'bomb_rotation_route_seed', 'transition_threat'):
        MEM.pop(field, None)


def synthetic_action(observation):
    me = observation['me']
    if not me.get('alive', True) or observation.get('phase') in ('post', 'finished'):
        return {'ended': True}
    enemy, side = observation.get('enemy'), observation.get('side')
    previous_hp, bomb_target, bomb_located = None, None, False
    if enemy is not None:
        fight_action = fight(me, enemy)
        if side == 'attack':
            fight_action = _settled_long_attack_shot(observation, me, enemy, fight_action, previous_hp)
        return fight_action
    contact_hold = _recent_contact_hold(me, observation, bomb_target, bomb_located)
    return contact_hold
'''


def context(source=None):
    namespace = {
        'math': math, 'MEM': {'round': 2},
        'wrap': lambda value: math.atan2(math.sin(value), math.cos(value)),
        '_recent_contact_hold': lambda *args: {'held': True},
    }
    exec(compile(BODY_TRACKING if source is None else source, '<synthetic-combat>', 'exec'), namespace)
    return namespace


def poses(tick, *, radius=50., angular_step=-.006):
    """Invent a constant-radius crossing unrelated to a replay."""
    angle = .04 + angular_step * tick / 3.
    me = {'x': 0., 'y': 0., 'z': 0., 'vx': 0., 'vy': 0., 'grounded': True,
          'crouch': False, 'blind_ticks': 0, 'movement_mode': 'ground',
          'equipment': 'synthetic-smg', 'sample_tick': tick}
    enemy = {'x': radius * math.cos(angle), 'y': -radius * math.sin(angle),
             'z': 0., 'crouch': False, 'parts': ['chest', 'abdomen', 'head'],
             'identity': 'synthetic-target'}
    return me, enemy


def sample(namespace, tick, *, me_updates=None, enemy_updates=None,
           identity=('synthetic-smg', 'synthetic-target'), part='chest',
           bearing_override=None, distance_override=None, radius=50., angular_step=-.006):
    me, enemy = poses(tick, radius=radius, angular_step=angular_step)
    me.update(me_updates or {})
    enemy.update(enemy_updates or {})
    bearing = math.atan2(me['y'] - enemy['y'], enemy['x'] - me['x'])
    distance = math.hypot(enemy['x'] - me['x'], enemy['y'] - me['y'])
    return namespace['_visible_body_drift'](
        me, enemy, identity, tick,
        bearing if bearing_override is None else bearing_override,
        part, distance if distance_override is None else distance_override)


def warmed_tracker(source=None):
    namespace = context(source)
    assert sample(namespace, 0) == 0.
    assert sample(namespace, 3) == 0.
    assert sample(namespace, 6) == pytest.approx(-.006)
    return namespace


def test_three_samples_predict_exactly_one_decision_of_motion():
    namespace = warmed_tracker()
    for tick in (9, 12, 15):
        lead = sample(namespace, tick)
        assert lead == pytest.approx(-.006)
        _, enemy = poses(tick)
        _, future_enemy = poses(tick + 3)
        bearing = math.atan2(-enemy['y'], enemy['x'])
        future_bearing = math.atan2(-future_enemy['y'], future_enemy['x'])
        assert namespace['wrap'](bearing + lead - future_bearing) == pytest.approx(0., abs=1e-12)
        assert abs(lead) <= min(.012, math.atan2(.50, 50.))


def test_zero_motion_does_not_invent_prediction():
    namespace = context()
    for tick in range(0, 18, 3):
        assert sample(namespace, tick, angular_step=0.) == 0.


def test_synthetic_closed_loop_removes_sample_lag_without_widening_tolerance():
    def first_aligned_decision(with_predictor):
        namespace, yaw = context(), -.25
        # Invented geometry: .20 m aim envelope, .30 m crossing steps, and a
        # .15 rad maximum turn. This is a control model, not an engine replay.
        tolerance = math.atan2(.20, 50.)
        for tick in range(0, 24, 3):
            _, enemy = poses(tick)
            bearing = math.atan2(-enemy['y'], enemy['x'])
            error = namespace['wrap'](bearing - yaw)
            if abs(error) <= tolerance:
                return tick, error, tolerance
            lead = sample(namespace, tick) if with_predictor else 0.
            yaw += max(-.15, min(.15, error + lead))
        return None

    assert first_aligned_decision(False) is None
    tick, error, tolerance = first_aligned_decision(True)
    assert tick == 9
    assert abs(error) < 1e-12 < tolerance


@pytest.mark.parametrize('change', [
    {'tick': 12}, {'identity': ('synthetic-smg', 'different-target')},
    {'identity': ('different-equipment', 'synthetic-target')},
    {'part': 'abdomen'}, {'part': 'head'}, {'enemy_updates': {'parts': []}},
    {'enemy_updates': {'crouch': True}}, {'me_updates': {'crouch': True}},
    {'me_updates': {'blind_ticks': 1}}, {'me_updates': {'grounded': False}},
    {'me_updates': {'ladder_id': 'synthetic-ladder'}},
    {'me_updates': {'movement_mode': 'ladder'}},
    {'me_updates': {'vx': .51}}, {'me_updates': {'x': .031}},
    {'me_updates': {'z': .031}}, {'enemy_updates': {'z': .101}},
    {'enemy_updates': {'x': 60.}}, {'enemy_updates': {'y': 2.}},
    {'enemy_updates': {'z': float('nan')}}, {'bearing_override': float('inf')},
    {'distance_override': 19.9}, {'tick': 9.0},
])
def test_tracker_discards_unreliable_or_changed_observations(change):
    assert sample(warmed_tracker(), **{'tick': 9, **change}) == 0.


@pytest.mark.parametrize('step', [.006, -.009])
def test_reversal_and_abrupt_acceleration_reset_prediction(step):
    namespace = warmed_tracker()
    changed_angle = .04 - .006 * 2 + step
    enemy = {'x': 50. * math.cos(changed_angle), 'y': -50. * math.sin(changed_angle)}
    assert sample(namespace, 9, enemy_updates=enemy) == 0.


@pytest.mark.parametrize('radius,step', [(20., .013), (80., .007)])
def test_angular_and_spatial_prediction_caps_are_independent(radius, step):
    namespace = context()
    for tick in (0, 3, 6, 9):
        assert sample(namespace, tick, radius=radius, angular_step=step) == 0.


def test_tracker_rewarms_after_round_and_sample_gap():
    namespace = warmed_tracker()
    namespace['MEM']['round'] += 1
    assert sample(namespace, 9) == 0.
    assert sample(namespace, 12) == 0.
    assert sample(namespace, 15) == pytest.approx(-.006)
    assert sample(namespace, 21) == 0.
    assert sample(namespace, 24) == 0.
    assert sample(namespace, 27) == pytest.approx(-.006)


def test_stance_memory_supports_reentrant_calls_and_trial_restore():
    namespace = warmed_tracker(transform(SYNTHETIC_SOURCE))
    fields = namespace['DUEL_AIM_MEMORY']
    assert fields.count('combat_body_track') == 1
    snapshot = {field: namespace['MEM'].get(field) for field in fields}
    lead = sample(namespace, 6)
    assert lead == pytest.approx(-.006)
    assert sample(namespace, 6, me_updates={'crouch': True}) == 0.
    namespace['MEM'].update(snapshot)
    assert sample(namespace, 6) == lead
    assert sample(namespace, 9) == pytest.approx(-.006)


@pytest.mark.parametrize('boundary', ['round', 'occlusion', 'dead', 'post', 'finished'])
def test_transform_wires_resets_at_action_boundaries(boundary):
    namespace = warmed_tracker(transform(SYNTHETIC_SOURCE))
    if boundary == 'round':
        namespace['synthetic_round_reset']()
    else:
        me, _ = poses(9)
        observation = {'me': me, 'phase': 'live'}
        if boundary == 'dead':
            me['alive'] = False
        elif boundary in ('post', 'finished'):
            observation['phase'] = boundary
        namespace['synthetic_action'](observation)
    assert 'combat_body_track' not in namespace['MEM']
    assert sample(namespace, 9) == 0.


@pytest.mark.parametrize('head_mode', ['long', 'near'])
def test_transform_keeps_body_prediction_out_of_head_selection(head_mode):
    namespace = warmed_tracker(transform(SYNTHETIC_SOURCE))
    me, enemy = poses(9)
    enemy.update(select_head=True, long_head=head_mode == 'long', head_ready=True)
    action = namespace['fight'](me, enemy)
    assert 'combat_body_track' not in namespace['MEM']
    assert action['steer'] == (.001 if head_mode == 'long' else 0.)


def test_conflict_clears_prediction_and_firing_does_not_use_steering_lead():
    repaired = transform(SYNTHETIC_SOURCE)
    namespace = warmed_tracker(repaired)
    me, enemy = poses(9)
    me['blocked'] = True
    assert namespace['fight'](me, enemy) == {'fire': False, 'steer': 0.}
    assert 'combat_body_track' not in namespace['MEM']
    namespace = warmed_tracker(repaired)
    me, enemy = poses(9)
    me.update(permit_fire=True, aligned=True)
    assert namespace['fight'](me, enemy) == {'fire': True, 'steer': 0.}


def test_transform_removes_veto_and_preserves_existing_fire_predicate():
    before, after = context(SYNTHETIC_SOURCE), context(transform(SYNTHETIC_SOURCE))
    me, enemy = poses(0)
    me.update(permit_fire=True, aligned=True)
    observation = {'me': me, 'enemy': enemy, 'phase': 'live', 'side': 'attack'}
    assert before['synthetic_action'](observation)['fire'] is False
    assert after['synthetic_action'](observation)['fire'] is True
    assert '_settled_long_attack_shot' not in after
    for field in ('permit_fire', 'aligned'):
        assert after['synthetic_action']({**observation, 'me': {**me, field: False}})['fire'] is False

    def fire_expression(source):
        fight = next(node for node in ast.parse(source).body
                     if isinstance(node, ast.FunctionDef) and node.name == 'fight')
        statement = next(node for node in fight.body if isinstance(node, ast.Assign)
                         and any(isinstance(target, ast.Name) and target.id == 'fire'
                                 for target in node.targets))
        return ast.dump(statement, include_attributes=False)

    assert fire_expression(SYNTHETIC_SOURCE) == fire_expression(transform(SYNTHETIC_SOURCE))


def test_transform_is_deterministic_and_fails_closed_on_source_drift():
    candidate = transform(SYNTHETIC_SOURCE)
    assert transform(SYNTHETIC_SOURCE) == candidate
    compile(candidate, '<synthetic-combat>', 'exec')
    with pytest.raises(ValueError, match='veto call'):
        transform(candidate)
    with pytest.raises(ValueError, match='fight entry'):
        transform(SYNTHETIC_SOURCE.replace('def fight(me, enemy):', 'def changed_fight(me, enemy):'))
    with pytest.raises(ValueError, match='fight entry'):
        transform(SYNTHETIC_SOURCE + '\ndef fight(me, enemy):\n    return {}\n')
    with pytest.raises(ValueError, match='stance memory'):
        transform(SYNTHETIC_SOURCE.replace("'combat_head_track', 'combat_head_attempt')", "'combat_head_track',)"))
