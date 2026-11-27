import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np

from coach import racing_distance_runner as runner
from coach.racing_distance_runner import Track
from coach.racing_winner_playback import RecordedControls
from model import Car, G, REG, STARTER_DESIGN, new_state, substep, traffic_aero_factors


class MacRacingPhysicsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.track = Track('crossover')

    def test_recorded_controls_hold_pedals_and_interpolate_wheel_angle(self):
        columns = ['tick', 'steering_angle_rad', 'throttle', 'brake', 'ers_mode',
                   'aero_mode', 'override_active', 'aid_active']
        rows = [[100, .03, .25, 0., 1, 0, False, False],
                [104, -.01, 0., .10, 1, 0, False, False]]
        controls = RecordedControls(columns, rows, {}, 100, [])
        first, angle = controls.action(1)
        later, later_angle = controls.action(4)
        self.assertEqual(first['throttle'], .25)
        self.assertAlmostEqual(angle, .02)
        self.assertEqual(later['brake'], .10)
        self.assertAlmostEqual(later_angle, -.01)

    def test_missing_pedals_interpolate_between_observed_driver_decisions(self):
        columns = ['tick', 'steering_angle_rad', 'throttle', 'brake', 'ers_mode',
                   'aero_mode', 'override_active', 'aid_active']
        samples = ((1, .6, 0.), (4, 0., .6), (7, .4, 0.), (16, .7, 0.))
        rows = [[100 + tick, 0., throttle, brake, 3, 0, False, False]
                for tick, throttle, brake in samples]
        replay = RecordedControls(columns, rows, {}, 100, [])
        self.assertEqual(replay.pedals(1), (.6, 0.))
        self.assertEqual(replay.pedals(2), (0., .6))
        self.assertEqual(replay.pedals(4), (.2, .3))
        self.assertEqual(replay.pedals(5), (.2, .3))
        self.assertEqual(replay.pedals(6), (.4, 0.))
        self.assertEqual(replay.pedals(10), (.4, 0.))

    def test_recorded_aero_mode_uses_half_travel_clock(self):
        columns = ['tick', 'steering_angle_rad', 'throttle', 'brake', 'ers_mode',
                   'aero_mode', 'override_active', 'aid_active']
        rows = [[100 + t, 0., .7, 0., 3, mode, False, False]
                for t, mode in ((0, 0), (12, 0), (22, 0), (24, 1), (39, 1), (48, 1), (50, 0))]
        replay = RecordedControls(columns, rows, {}, 100, [])
        observed = [replay.action(t)[0]['aero_mode'] for t in (10, 11, 36, 37)]
        self.assertEqual(observed, [0, 1, 1, 0])

    def test_replay_starts_at_first_recorded_pose_tick(self):
        fixture = json.loads((runner.ROOT/'racing/assets/grid/crossover.json').read_text())
        initial = fixture['observation']['self']
        columns = ['tick', 'steering_angle_rad', 'throttle', 'brake', 'ers_mode',
                   'aero_mode', 'override_active', 'aid_active']
        replay = RecordedControls(columns, [[101, 0., .25, 0., 2, 0, False, False],
                                             [103, .02, .50, 0., 2, 0, False, False]],
                                  initial, 100, [])
        weather = dict(columns=['tick', 'track_wetness'],
                       rows=[[0, 0.], [1, .25]])
        seen = []
        step = runner.RaceRules.step

        def stop_after_first_tick(rules, car, state, action, environment):
            seen.append((rules.tick, state.tick, action['throttle'], environment['wet']))
            step(rules, car, state, action, environment)
            seen.append(state.delta)
            return False

        with TemporaryDirectory() as folder:
            file = Path(folder)/'bundle.zip'
            with ZipFile(file, 'w') as bundle:
                bundle.writestr('design.json', json.dumps({'design':STARTER_DESIGN}))
            with patch.object(runner.RaceRules, 'step', stop_after_first_tick):
                result = runner.simulate(file, 'crossover', 'damp', replay=replay,
                                         recorded_weather=weather, capture=True)
        self.assertEqual(seen[0], (1, 1, .25, .25))
        self.assertAlmostEqual(seen[1], .01)
        self.assertAlmostEqual(result['elapsed_s'], 2/60)
        self.assertAlmostEqual(result['samples'][0][0], .0167)

    def forces(self, *, wetness, lateral_g, throttle, brake, nominal=False, speed=35., race_launch=False, regen_fraction=None):
        track = self.track
        tune = {'mux_wet_drive': .90} if nominal else {}
        if regen_fraction is not None:
            tune['brake_regen_force_fraction'] = regen_fraction
        car = Car(track_id=track.id, tune=tune)
        index = 180
        state = new_state(car, track.x[index], track.y[index], track.hdg[index], speed,
                          gear=1 if speed < 30. else 3, t_surf=61.)
        state.ay_f = lateral_g * G
        state.ice = throttle
        action = dict(throttle=throttle, brake=brake, ers_mode=3, aero_mode=0)
        environment = dict(wet=wetness, air=24., trk_t=22., race_launch=race_launch)
        substep(car, track, state, action, environment, 1 / 120)
        return state.out['fx'], state.out['fy']

    def test_wet_traction_calibration_acts_on_driven_wheels(self):
        scenario = dict(wetness=.86, lateral_g=0., throttle=.68, brake=0.)
        baseline_x, baseline_y = self.forces(**scenario, nominal=True)
        actual_x, actual_y = self.forces(**scenario)
        np.testing.assert_array_equal(actual_x[:2], baseline_x[:2])
        np.testing.assert_array_equal(actual_y, baseline_y)
        self.assertTrue(np.all(actual_x[2:] > baseline_x[2:]))

    def test_race_launch_limits_part_pedal_torque_and_retains_full_wet_traction(self):
        partial = dict(wetness=0., lateral_g=0., throttle=.32, brake=0., speed=8.)
        full = dict(wetness=.86, lateral_g=0., throttle=1., brake=0., speed=8.)
        untuned_partial, _ = self.forces(**partial)
        launch_partial, _ = self.forces(**partial, race_launch=True)
        untuned_full, _ = self.forces(**full)
        launch_full, _ = self.forces(**full, race_launch=True)
        self.assertTrue(np.all(launch_partial[2:] < untuned_partial[2:]))
        self.assertTrue(np.all(launch_full[2:] > untuned_full[2:]))

    def test_regeneration_adds_rear_braking_force_at_speed(self):
        braking = dict(wetness=0., lateral_g=0., throttle=0., brake=.12, speed=50.)
        hydraulic, _ = self.forces(**braking, regen_fraction=0.)
        regenerated, _ = self.forces(**braking)
        np.testing.assert_array_equal(regenerated[:2], hydraulic[:2])
        self.assertTrue(np.all(regenerated[2:] < hydraulic[2:]))

    def test_off_throttle_recovery_applies_in_all_ers_modes(self):
        track = self.track
        car = Car(track_id=track.id)
        index = 180
        environment = dict(wet=.4, air=24., trk_t=26.)
        for mode in range(4):
            with self.subTest(mode=mode):
                state = new_state(car, track.x[index], track.y[index], track.hdg[index], 35.)
                state.ice = .7
                action = dict(throttle=.015, brake=.012, ers_mode=mode)
                substep(car, track, state, action, environment, 1/120)
                self.assertEqual(state.out['p_e'], 0.)
                self.assertAlmostEqual(state.out['p_regen'], .04 * car.level * G * state.out['m'] * 35.)
                self.assertAlmostEqual(state.out['f_drive'], -.16 * state.out['m'] * G)
                self.assertGreater(state.soc, 3.)
        state = new_state(car, track.x[index], track.y[index], track.hdg[index], 35.)
        substep(car, track, state, dict(throttle=.02, brake=0., ers_mode=3), environment, 1/120)
        self.assertEqual(state.out['p_regen'], 0.)
        self.assertGreater(state.out['p_e'], 0.)

    def test_launch_preserves_charge_below_ers_deployment_speed(self):
        track = self.track
        car = Car(track_id=track.id)
        index = 180
        environment = dict(wet=.65, air=24., trk_t=22., race_launch=True)
        for mode, power in ((2, 175_000.), (3, 350_000.)):
            action = dict(throttle=1., brake=0., ers_mode=mode)
            for speed, expected in ((13., 0.), (15., power)):
                with self.subTest(mode=mode, speed=speed):
                    state = new_state(car, track.x[index], track.y[index], track.hdg[index], speed)
                    substep(car, track, state, action, environment, 1 / 120)
                    self.assertEqual(state.out['p_e'], expected)
                    self.assertEqual(state.soc < 3., expected > 0.)

    def test_shift_pauses_fuel_and_ers_for_exactly_three_ticks(self):
        track = self.track
        car = Car(track_id=track.id)
        index = 180
        state = new_state(car, track.x[index], track.y[index], track.hdg[index], 35., gear=3)
        state.cut = REG['pu.shift_torque_cut_s']
        fuel, charge = state.fuel, state.soc
        action = dict(throttle=1., brake=0., ers_mode=3)
        environment = dict(wet=0., air=24., trk_t=26.)
        for _ in range(6):
            substep(car, track, state, action, environment, 1/120)
            self.assertEqual(state.out['p_e'], 0.)
            self.assertEqual((state.fuel, state.soc), (fuel, charge))
        self.assertEqual(state.cut, 0.)
        substep(car, track, state, action, environment, 1/120)
        self.assertAlmostEqual(fuel - state.fuel, (75/3600)/120)
        self.assertLess(state.soc, charge)

    def test_launch_observation_reports_the_available_force_envelope(self):
        observations = []
        deployment = []
        step = runner.RaceRules.step

        class Agent:
            _track_id = 'crossover'

            def act(self, observation):
                observations.append(observation['self'])
                return dict(throttle=.7, brake=0., steer=0., ers_mode=3, aero_mode=0)

        def record_step(rules, car, state, action, environment):
            active = step(rules, car, state, action, environment)
            deployment.append(state.out['p_e'])
            return active and len(deployment) < 4

        with TemporaryDirectory() as folder:
            file = Path(folder)/'bundle.zip'
            with ZipFile(file, 'w') as bundle:
                bundle.writestr('design.json', json.dumps({'design':STARTER_DESIGN}))
            with patch.object(runner.racing_simulator, 'INSTALLATION', Path(folder)/'uninstalled'), \
                    patch.object(runner.cpu, '_agent', return_value=(Agent(), [])), \
                    patch.object(runner.RaceRules, 'step', record_step):
                runner.simulate(file, 'crossover', 'dry')
        own = observations[1]
        economy, neutral, balanced, performance = own['drive_force_n']
        self.assertEqual(own['rpm'], REG['pu.ice_rpm_min_engaged'])
        self.assertAlmostEqual(economy, 20099.930975646774, places=3)
        self.assertEqual(economy, neutral)
        self.assertAlmostEqual(balanced - neutral, (performance - neutral) / 2)
        self.assertGreater(performance, neutral)
        self.assertEqual(deployment, [0.] * 4)

    def test_bank_acceleration_supports_the_signed_turn(self):
        track = self.track
        car = Car(track_id=track.id)
        index = 180
        action = dict(throttle=0., brake=0., ers_mode=1, aero_mode=0)
        environment = dict(wet=0., air=24., trk_t=22.)

        def lateral_velocity(bank):
            state = new_state(car, track.x[index], track.y[index], track.hdg[index], 35.)
            with patch.object(track, 'bank', np.full_like(track.bank, bank)):
                substep(car, track, state, action, environment, 1 / 120)
            return state.vy

        self.assertGreater(lateral_velocity(.05), lateral_velocity(0.))
        self.assertLess(lateral_velocity(-.05), lateral_velocity(0.))

    def test_dry_braking_and_high_lateral_load_keep_nominal_forces(self):
        for scenario in (dict(wetness=0., lateral_g=0., throttle=.68, brake=0.),
                         dict(wetness=.86, lateral_g=0., throttle=0., brake=.21),
                         dict(wetness=.86, lateral_g=1.3, throttle=.68, brake=0.)):
            with self.subTest(**scenario):
                np.testing.assert_array_equal(self.forces(**scenario), self.forces(**scenario, nominal=True))

    def test_traffic_aero_uses_forward_overlap_across_the_finish_line(self):
        start = (5000., 4995., 0., 0., 0.)
        clear = traffic_aero_factors(*start, [(4985., -10., 0.)], .13)
        close = traffic_aero_factors(*start, [(5., 10., 0.)], .13)
        outside = traffic_aero_factors(*start, [(5., 10., 3.)], .13)
        self.assertEqual(clear, (1., 1.))
        self.assertTrue(all(.9 < aligned < offset < 1. for aligned, offset in zip(close, outside)))

    def test_odd_tick_weather_reaches_physics_and_compound_rule(self):
        recorded = dict(columns=['tick', 'track_wetness', 'rain_intensity', 'air_temp_c', 'track_temp_c', 'condition'],
                        rows=[[0,.499972,0.,24.,26.,'damp'], [3,.50,.50,24.,26.,'wet'],
                              [4,.499972,0.,24.,26.,'damp']], weather_event_ticks=[3,4])
        action = dict(throttle=0., brake=1., steer=0., ers_mode=0, aero_mode=0)
        seen = []
        advance = runner.RaceRules.step

        def capture(rules, car, state, control, weather):
            seen.append((weather['wet'], weather.get('traffic')))
            return advance(rules, car, state, control, weather) and len(seen) < 6

        class Agent:
            _track_id = 'crossover'

            def act(self, observation):
                return action

        with TemporaryDirectory() as folder:
            file = Path(folder)/'bundle.zip'
            with ZipFile(file, 'w') as bundle:
                bundle.writestr('design.json', json.dumps({'design':STARTER_DESIGN}))
            with patch.object(runner.cpu, '_agent', return_value=(Agent(), [])), patch.object(runner.RaceRules, 'step', capture):
                result = runner.simulate(file, 'crossover', 'wetting', recorded_weather=recorded,
                                         recorded_traffic=[[3, [[5., 10., 0.]]]])
        self.assertEqual([wetness for wetness, _ in seen], [.499972,.499972,.499972,.50,.499972,.499972])
        self.assertEqual([traffic for _,traffic in seen], [None]*3+[[[5.,10.,0.]]]*3)
        self.assertTrue(result['wet_race'])
        self.assertTrue(result['dry_compound_rule_met'])

    def test_driver_observation_keeps_agx_unwrapped_heading_error(self):
        headings = []
        track = runner.Track('crossover')

        class Agent:
            _track_id = 'crossover'

            def act(self, observation):
                car = observation['self']
                _, _, index = track.project(car['x'], car['y'])
                headings.append((car['heading_error'], car['yaw']-track.hdg[index]))
                return dict(throttle=0., brake=1., steer=0., ers_mode=0, aero_mode=0)

        seed = runner.cpu._seed

        def seed_with_full_turn(state, track, observation):
            seed(state, track, observation)
            state.yaw = track.hdg[state.i_trk]-2*np.pi+.05

        with TemporaryDirectory() as folder:
            file = Path(folder)/'bundle.zip'
            with ZipFile(file, 'w') as bundle:
                bundle.writestr('design.json', json.dumps({'design':STARTER_DESIGN}))
            with patch.object(runner.cpu, '_agent', return_value=(Agent(), [])), \
                    patch.object(runner.cpu, '_seed', side_effect=seed_with_full_turn):
                runner.simulate(file, 'crossover', 'dry', end_tick=2)

        self.assertEqual(len(headings), 1)
        reported, expected = headings[0]
        self.assertAlmostEqual(reported, expected)
        self.assertAlmostEqual(reported, -2*np.pi+.05)

    def test_pit_compound_requires_forward_on_track_use(self):
        class Agent:
            _track_id = 'crossover'

            def act(self, observation):
                return dict(throttle=0., brake=1., steer=0., ers_mode=0, aero_mode=0,
                            pit_request=True, pit_compound='medium')

        with TemporaryDirectory() as folder:
            file = Path(folder)/'bundle.zip'
            with ZipFile(file, 'w') as bundle:
                bundle.writestr('design.json', json.dumps({'design':STARTER_DESIGN}))
            for progress, off_track in ((0., False), (-1., False), (1., True), (1., False)):
                with self.subTest(progress=progress, off_track=off_track):
                    steps = 0

                    def step(rules, car, state, action, weather):
                        nonlocal steps
                        steps += 1
                        rules.tick += 1
                        entry = rules.geometry.track.pit['entry_s']
                        if steps <= 2:
                            rules._station = entry + (-1 if steps == 1 else 1)
                            rules.distance += 1.
                        elif steps == 3:
                            rules.distance += progress
                            rules.off_track = off_track
                        return steps <= 3

                    with patch.object(runner.cpu, '_agent', return_value=(Agent(), [])), \
                            patch.object(runner.RaceRules, 'step', step):
                        result = runner.simulate(file, 'crossover', 'dry')
                    counted = progress > 0. and not off_track
                    self.assertEqual(result['pit_stops'], 1)
                    self.assertEqual(result['compounds'], ['medium', 'soft'] if counted else ['soft'])
                    self.assertEqual(result['dry_compound_rule_met'], counted)
