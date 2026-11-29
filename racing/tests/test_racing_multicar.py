import math
import unittest
from collections import deque
from types import SimpleNamespace
from unittest.mock import Mock, patch

from coach.racing_multicar import NativeField, _following_cap


class MulticarReplayTests(unittest.TestCase):
    def test_closing_rival_can_brake_for_live_ego_without_blocking_an_open_lane(self):
        rival = (999., 0., 30.)
        self.assertLess(_following_cap(rival, [(8., 0., 21.)], 1000.), 21.)
        self.assertGreater(_following_cap(rival, [(8., 4., 21.)], 1000.), 30.)
        self.assertGreater(_following_cap(rival, [(990., 0., 21.)], 1000.), 30.)

    def test_rival_is_never_reanchored_to_or_from_egos_interaction_range(self):
        for live, recorded in ((35., 250.), (250., 35.), (250., 300.)):
            with self.subTest(live=live, recorded=recorded):
                replay = NativeField.__new__(NativeField)
                replay.track_length = 1000.
                replay.lines = {'6': Mock()}
                replay.lines['6'].observed.return_value = (599, {'lap':1, 's':recorded, 'x':recorded, 'y':0.})
                replay.field = SimpleNamespace(active={'6':True},
                                               sims={'6':SimpleNamespace(state=SimpleNamespace(s=live, x=live, y=0.))},
                                               reset_actor=Mock())
                replay.native = Mock()
                replay.anchors = {}
                replay.pending_pits = {'6': deque()}
                replay.last_pit_exit = {}
                replay._set_rival_progress = Mock()
                observation = {'phase_tick':600, 'self':{'s':0., 'x':0., 'y':0.}}
                with patch('coach.racing_multicar._actor_config', return_value='seed'):
                    replay._anchor_clear_air(observation)
                if min(live, recorded) > 180.:
                    replay.field.reset_actor.assert_called_once_with('seed')
                    self.assertEqual(replay.anchors['6']['min_ego_gap_m'], live)
                else:
                    replay.field.reset_actor.assert_not_called()

    def test_rivals_advance_during_a_scripted_ego_pit_tick(self):
        replay = NativeField.__new__(NativeField)
        replay.track = SimpleNamespace(id='crossover')
        replay.next_tick = 100
        replay.field_only_ticks = 0
        replay.checkpoint = {'tick':90}
        replay.continuous_field = True
        replay.near_calls = replay.slow_calls = 0
        replay.field = SimpleNamespace(unwrapped_s={})
        replay._positions = Mock(return_value={})
        advanced = []

        def step(tick, peers, ego):
            advanced.append((tick, peers, ego))
            replay.next_tick += 1

        replay._step_field = step
        observation = {'tick':102, 'self':{'s':0., 'n':0., 'speed_mps':0., 'distance':0.}, 'rivals':[]}
        replay.populate(observation)
        self.assertEqual(advanced, [(100, {}, None), (101, {}, None)])
        self.assertEqual(replay.field_only_ticks, 2)

    def test_parkland_grid_replay_reports_track_relative_yaw_after_two_turns(self):
        replay = NativeField.__new__(NativeField)
        replay.track = SimpleNamespace(id='parkland')
        replay._advance_while_ego_in_pit = Mock()
        replay.checkpoint = {'tick':0}
        replay.continuous_field = True
        replay._positions = Mock(return_value={})
        replay.field = SimpleNamespace(unwrapped_s={})
        own = {'s':5540., 'n':-2., 'speed_mps':58., 'distance':11336.,
               'yaw':-4.11-2*math.tau, 'heading_error':.02-2*math.tau}
        replay.populate({'tick':12390, 'self':own, 'rivals':[]})
        self.assertAlmostEqual(own['yaw'], -4.11)
        self.assertAlmostEqual(own['heading_error'], .02)

    def test_rival_uses_its_simulated_entry_clock_and_reappears_at_the_recorded_exit(self):
        replay = NativeField.__new__(NativeField)
        exit_car = {'s':50.}
        replay.pending_pits = {'3':deque([(900., 120, (500, exit_car))])}
        replay.pitting = {}
        replay.last_pit_exit = {}
        replay.rival_pit_transits = []
        replay.field = SimpleNamespace(active={'3':True}, unwrapped_s={'3':900.1}, reset_actor=Mock())
        replay.native = Mock()
        replay._set_rival_progress = Mock()
        self.assertEqual(replay._pit_lane(800, {'3':899.9}), [])
        self.assertFalse(replay.field.active['3'])
        self.assertEqual(replay._pit_lane(919, {}), [])
        with patch('coach.racing_multicar._actor_config', return_value='exit'):
            self.assertEqual(replay._pit_lane(920, {}), ['3'])
        replay.field.reset_actor.assert_called_once_with('exit')
        replay._set_rival_progress.assert_called_once_with('3', 500, exit_car)
        self.assertEqual(replay.rival_pit_transits, [{'seat':3,'entry_tick':800,'exit_tick':920}])
