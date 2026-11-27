"""Exercise budget and fallback behavior through the FPS runtime entry point."""

import math
import unittest
from unittest.mock import patch

from coach.fps_tactics import base_observation
from coach.gate_fps import action_error
from fps.tests.test_fps_runtime_navigation import policy


class RuntimeReliabilityTests(unittest.TestCase):
    def test_first_public_map_survives_transient_bind_error_and_buy(self):
        agent = policy()
        obs = base_observation('attack')
        obs['phase'] = 'buy'
        obs['me'].update(armor=0, helmet=True, cash=1000)
        public_map = obs['map']
        with patch.object(agent, 'build_nav', side_effect=[RuntimeError('bind failed'), ([], {}, {})]) as build:
            self.assertEqual(agent.act(obs).get('buy'), 'armor')
            self.assertTrue(agent.MEM['nav_map_pending'])
            self.assertIs(agent.MEM['map'], public_map)
            obs.pop('map')
            obs['match_tick'] += 3
            agent.act(obs)
            self.assertEqual(build.call_count, 1)
            obs['match_tick'] += 27
            agent.act(obs)
            self.assertEqual(build.call_count, 2)
            self.assertEqual(build.call_args.args, (public_map,))
            self.assertFalse(agent.MEM['nav_map_pending'])

    def test_failed_planning_still_engages_a_visible_opponent(self):
        agent = policy()
        obs = base_observation('attack')
        obs['me']['pitch'] = math.atan2(1.18 - 1.62, 10.)
        obs['visible'] = [{'seat': 5, 'alive': True, 'x': 10., 'y': 0., 'z': 0., 'parts': ['chest']}]
        with patch.object(agent, '_act', side_effect=RuntimeError('planner failed')):
            action = agent.act(obs)
        self.assertTrue(action['fire'])
        self.assertEqual(action['move_forward'], 0.)
        self.assertIsNone(action_error(action))
        self.assertEqual(agent.MEM['nav_fallback_errors'], {'rule': 1})

    def test_failed_planning_still_defuses_a_known_bomb_in_range(self):
        agent = policy()
        obs = base_observation('defend')
        obs['bomb'] = {'state': 'planted', 'position': [1., 0., 0.]}
        with patch.object(agent, '_act', side_effect=RuntimeError('planner failed')):
            action = agent.act(obs)
        self.assertEqual(action['use'], 'defuse')
        self.assertEqual(action['move_forward'], 0.)
        self.assertIsNone(action_error(action))

    def test_optional_exception_keeps_rule_controls_and_backs_off(self):
        agent = policy()
        obs = base_observation()
        rule = {'move_forward': .5, 'yaw_rate': .3}
        with patch.object(agent, '_act', return_value=rule), patch.object(
                agent, '_hybrid_travel', side_effect=RuntimeError('optional policy failed')) as hybrid:
            self.assertEqual(agent.act(obs), rule)
            obs['match_tick'] += 3
            self.assertEqual(agent.act(obs), rule)
            self.assertEqual(hybrid.call_count, 1)
            obs['match_tick'] += 57
            self.assertEqual(agent.act(obs), rule)
            self.assertEqual(hybrid.call_count, 2)
        self.assertEqual(agent.MEM['nav_fallback_errors'], {'ml': 2})

    def test_callback_headroom_keeps_rule_controls_without_running_optional_policy(self):
        agent = policy()
        obs = base_observation()
        rule = {'move_forward': .5, 'yaw_rate': .3}
        with patch.object(agent, 'process_time', side_effect=[0., .021]), patch.object(
                agent, '_act', return_value=rule), patch.object(agent, '_hybrid_travel') as hybrid:
            self.assertEqual(agent.act(obs), rule)
        hybrid.assert_not_called()
        self.assertEqual(agent.MEM['nav_optional_budget_skips'], 1)

    def test_safe_stop_remains_legal_when_recovery_also_fails(self):
        agent = policy()
        with patch.object(agent, '_act', side_effect=RuntimeError('rule error')), patch.object(
                agent, '_pending_navigation_action', side_effect=RuntimeError('recovery error')):
            action = agent.act(base_observation())
        self.assertEqual(action, {'move_forward': 0., 'move_right': 0.})
        self.assertIsNone(action_error(action))
        self.assertEqual(agent.MEM['nav_fallback_errors'], {'rule': 1, 'safe_action': 1})


if __name__ == '__main__':
    unittest.main()
