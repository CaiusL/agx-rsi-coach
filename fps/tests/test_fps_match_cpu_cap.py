"""Regression checks for the packaged FPS match CPU guard."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from coach.fps_live_budget import _load
from fps.tests.test_fps_runtime_search import WorkClock


PACKAGE = (Path(__file__).resolve().parents[2] / 'state' / 'fps-policy-trials'
           / '14-dust2-budget' / 'submission.zip')


class MatchCPUCapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not PACKAGE.is_file():
            raise unittest.SkipTest('The local match CPU trial has not been built')
        directory = cls.enterClassContext(TemporaryDirectory())
        with ZipFile(PACKAGE) as archive:
            archive.extractall(directory)
        with patch.dict(sys.modules), patch.object(sys, 'dont_write_bytecode', True):
            cls.agent = _load(directory)

    def setUp(self):
        self.agent.MEM.clear()
        self.clock = WorkClock()
        self.enterContext(patch.object(self.agent, 'process_time', self.clock))
        self.geometry = Mock(ready=True)
        self.agent.MEM.update(nav_geometry=self.geometry, tick=1, round=0, nav_own_grounded=True)

    def test_cap_carries_through_halftime_and_preserves_core_actions(self):
        start = 125.
        self.agent.MEM['nav_match_cpu_started'] = start
        self.clock.now = start + 47.995
        allowances = []

        def dispatch(observation):
            self.agent.reset_round(observation)
            allowances.append(self.agent.MEM['nav_search_deadline'] - self.clock.now)
            return {'fire': True, 'move_forward': .5}

        with patch.object(self.agent, '_act', side_effect=dispatch):
            self.assertEqual(self.agent.act({'round_index': 11, 'phase': 'live', 'side': 'attack'}),
                             {'fire': True, 'move_forward': .5})
            self.clock.now = start + 48.001
            self.assertEqual(self.agent.act({'round_index': 12, 'phase': 'live', 'side': 'defend'}),
                             {'fire': True, 'move_forward': .5})
        self.assertAlmostEqual(allowances[0], .005)
        self.assertEqual(allowances[1], 0.)
        self.assertEqual(self.geometry.begin_budget.call_args.args[0], 0.)
        self.assertEqual(self.agent.MEM['nav_match_cpu_started'], start)

    def test_cutoff_keeps_a_cached_route_and_never_starts_a_new_search(self):
        start, goal = (1., 0., 0.), (2., 0., 0.)
        memo = self.agent.MEM
        key = (start, goal, *self.agent._nav_search_context())
        memo.update(nav_cpu_headroom=0., nav_completed_searches={key: ([start, goal], [None, None], 'direct')})
        with patch.object(self.agent, '_search_checked_path') as search:
            self.assertEqual(self.agent._checked_pathfind(start, goal, [], {}, {}), [list(start), list(goal)])
            memo['nav_blocked_edges'] = {('a', 'b')}
            with self.assertRaises(self.agent.PlanningPending):
                self.agent._checked_pathfind(start, goal, [], {}, {})
        search.assert_not_called()

    def test_drift_resumes_the_same_search_and_checks_the_live_attachment(self):
        start, drift, goal = (1., 0., 0.), (1.15, 0., 0.), (2., 0., 0.)
        memo = self.agent.MEM
        memo['nav_current_pose'] = start
        route = self.agent._NavRoute([start, goal], [None, None])
        with (patch.object(self.agent, '_checked_pathfind',
                           side_effect=[self.agent.PlanningPending(), route]) as search,
              patch.object(self.agent._SharedGeometry, 'clear', return_value=True) as clear):
            with self.assertRaises(self.agent.PlanningPending):
                self.agent.pathfind(start, goal, [], {}, {})
            memo['nav_current_pose'] = drift
            result = self.agent.pathfind(drift, goal, [], {}, {})
        self.assertEqual([call.args[0] for call in search.call_args_list], [start, start])
        clear.assert_called_once_with(self.geometry, drift, start)
        self.assertEqual(result.precise, 1)

    def test_failed_attachment_discards_plan_and_empty_result_reuses_context(self):
        start, goal = (1., 0., 0.), (2., 0., 0.)
        memo = self.agent.MEM
        memo['nav_current_pose'] = start
        route = self.agent._NavRoute([start, goal], [None, None])
        with (patch.object(self.agent, '_checked_pathfind', side_effect=[route, [], []]) as search,
              patch.object(self.agent._SharedGeometry, 'clear', return_value=False)):
            self.assertEqual(self.agent.pathfind(start, goal, [], {}, {}), [])
            self.assertNotIn('nav_plan_request', memo)
            self.assertEqual(self.agent.pathfind(start, goal, [], {}, {}), [])
            self.assertEqual(self.agent.pathfind(start, goal, [], {}, {}), [])
            memo['nav_blocked_edges'] = {('a', 'b')}
            self.assertEqual(self.agent.pathfind(start, goal, [], {}, {}), [])
        self.assertEqual(search.call_count, 3)


class MatchCPUPacingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        package = PACKAGE.parents[1] / '15-paced-match-budget' / 'submission.zip'
        if not package.is_file():
            raise unittest.SkipTest('The local paced match CPU trial has not been built')
        directory = cls.enterClassContext(TemporaryDirectory())
        with ZipFile(package) as archive:
            archive.extractall(directory)
        with patch.dict(sys.modules), patch.object(sys, 'dont_write_bytecode', True):
            cls.agent = _load(directory)

    def test_pacing_limits_early_spending_and_preserves_a_routing_reserve(self):
        allowance = self.agent._nav_cpu_allowance
        opening = {'round_index': 0, 'match_tick': 18}
        halftime = {'round_index': 12, 'match_tick': 90720}
        self.assertEqual(allowance(opening, 18.), ('paced', .003))
        self.assertEqual(allowance({**opening, 'match_tick': 21}, 18.), ('paced', 0.))
        self.assertGreater(allowance(halftime, 18.)[1], .006)
        self.assertEqual(allowance(halftime, 48.1), ('reserve', .008))
        self.assertEqual(allowance({**halftime, 'match_tick': 90723}, 48.1), ('reserve', .008))
        retake = {**halftime, 'side': 'defend', 'bomb': {'state': 'planted'}}
        self.assertEqual(allowance(retake, 48.1), ('reserve', .020))
        self.assertAlmostEqual(allowance(halftime, 53.999)[1], .001)
        self.assertEqual(allowance(halftime, 54.), ('exhausted', 0.))

    def test_reserve_uses_cached_site_gaze_without_starting_optional_search(self):
        agent = self.agent
        site = (1., 0., 0.)
        cached = (2., 1., 0.)
        obs = {'side': 'defend'}
        with patch.dict(agent.MEM, {'nav_cpu_tier': 'reserve'}, clear=True), patch.object(agent, 'pathfind') as find:
            self.assertIsNone(agent.opposition_entry(obs, site))
            agent.MEM['entry_points'][('defend', site)] = cached
            self.assertEqual(agent.opposition_entry(obs, site), cached)
        find.assert_not_called()
