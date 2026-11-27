import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from fps.tests.test_fps_navigation_assets import geom, scene, write, triangles, quad


spec=importlib.util.spec_from_file_location('budget_geometry_test',Path(__file__).resolve().parents[2]/'fps/runtime/nav_budget.py')
budget=importlib.util.module_from_spec(spec)
with patch.dict(sys.modules,{'nav_geometry':geom}):spec.loader.exec_module(budget)


class Clock:
    def __init__(self):self.now=0.
    def __call__(self):self.now+=.00005;return self.now


class NavigationBudgetTests(unittest.TestCase):
    def finish(self,geometry,a,b,**kwargs):
        pending=0
        with patch.object(budget,'perf_counter',Clock()):
            for tick in range(2000):
                geometry.begin_budget(.0003,token=tick)
                try:return geometry.clear(a,b,**kwargs),pending
                except budget.PlanningPending:pending+=1
                finally:geometry.end_budget()
        self.fail('Resumable sweep failed to finish')

    def test_budgeted_results_match_original_walls_clearances_and_unknown_floors(self):
        with tempfile.TemporaryDirectory() as directory:
            m=scene();original=write(directory,m);g=budget.Geometry(m,directory)
            self.assertEqual(g.validated_graph,original.validated_graph)
            for a,b,parameters in [([-2,0,0],[2,0,0],{}),([-2,3,0],[2,3,0],{}),
                ([-2,1.6,0],[2,1.6,0],{}),([-2,1.6,0],[2,1.6,0],{'radius':.05}),
                ([-2,0,5],[2,0,5],{}),([-2,0,0],[20,0,0],{})]:
                with self.subTest(a=a,b=b,parameters=parameters):
                    result,pending=self.finish(g,a,b,**parameters)
                    self.assertEqual(result,original.clear(a,b,**parameters))
            self.assertGreater(g.planning_report()['yielded_queries'],0)
            self.assertEqual(g.planning_report()['pending_queries'],0)

    def test_incomplete_sweep_does_not_certify_or_reject_a_connection(self):
        with tempfile.TemporaryDirectory() as directory:
            m=scene();write(directory,m);g=budget.Geometry(m,directory)
            a,b=[-2,3,0],[2,3,0]
            g.begin_budget(0)
            with self.assertRaises(budget.PlanningPending):g.clear(a,b)
            self.assertFalse(g._clear_cache)
            self.assertEqual(len(g._clear_pending),0)  # Zero allowance starts no work.
            g.end_budget()
            result,pending=self.finish(g,a,b)
            self.assertTrue(result);self.assertGreater(pending,0)
            g.begin_budget(0)
            self.assertTrue(g.clear(a,b))  # Completed evidence needs no new work.

    def test_same_frame_token_cannot_renew_the_query_allowance(self):
        with tempfile.TemporaryDirectory() as directory:
            m=scene();write(directory,m);g=budget.Geometry(m,directory)
            with patch.object(budget,'perf_counter',Clock()):
                g.begin_budget(0,token=360);remaining=g._planning_remaining
                g.begin_budget(100,token=360)
                self.assertEqual(g._planning_remaining,remaining)
                with self.assertRaises(budget.PlanningPending):g.clear([-2,3,0],[2,3,0])
                g.begin_budget(1,token=363)
                self.assertTrue(g.clear([-2,3,0],[2,3,0]))

    def test_slow_route_search_prefix_cannot_starve_resumable_geometry(self):
        with tempfile.TemporaryDirectory() as directory:
            m=scene();write(directory,m);g=budget.Geometry(m,directory)
            clock=Clock();pending=0
            with patch.object(budget,'perf_counter',clock):
                for tick in range(2000):
                    g.begin_budget(.0003,token=tick)
                    # Model a route-search prefix that takes far longer than
                    # the geometry allowance before asking its first question.
                    clock.now+=1.
                    try:
                        result=g.clear([-2,3,0],[2,3,0]);break
                    except budget.PlanningPending:pending+=1
                    finally:g.end_budget()
                else:self.fail('Outside-prefix time starved a cold geometry query')
            self.assertTrue(result);self.assertGreater(pending,0)

    def test_optional_budget_can_only_tighten_the_existing_allowance(self):
        with tempfile.TemporaryDirectory() as directory:
            m=scene();write(directory,m);g=budget.Geometry(m,directory)
            g.begin_budget(.008,token=360)
            g.limit_budget(.002)
            self.assertEqual(g._planning_remaining,.002)
            g.limit_budget(.1)
            self.assertEqual(g._planning_remaining,.002)
            g.limit_budget(0)
            with self.assertRaises(budget.PlanningPending):g.clear([-2,3,0],[2,3,0])

    def test_query_cost_is_shared_across_multiple_cold_sweeps_in_one_frame(self):
        with tempfile.TemporaryDirectory() as directory:
            m=scene();write(directory,m);g=budget.Geometry(m,directory)
            with patch.object(budget,'perf_counter',Clock()):
                g.begin_budget(.0003,token=360)
                with self.assertRaises(budget.PlanningPending):g.clear([-2,3,0],[2,3,0])
                self.assertEqual(g._planning_remaining,0)
                g.begin_budget(100,token=360)
                with self.assertRaises(budget.PlanningPending):g.clear([-2,4,0],[2,4,0])
                self.assertEqual(g._planning_remaining,0)

    def test_triangle_sweeps_preserve_floor_and_wall_results(self):
        with tempfile.TemporaryDirectory() as directory:
            m=scene();m.pop('boxes');m.pop('ramps');m.pop('stairs')
            mesh=quad([-5,-5,0],[5,-5,0],[5,5,0],[-5,5,0])+quad([-5,-5,3],[5,-5,3],[5,5,3],[-5,5,3])
            mesh+=quad([0,-2,0],[0,2,0],[0,2,2.8],[0,-2,2.8])
            original=triangles(directory,m,mesh);g=budget.Geometry(m,directory)
            for a,b in [([-2,0,0],[2,0,0]),([-2,3,0],[2,3,0]),([-2,0,3],[2,0,3]),([-2,0,0],[2,0,3])]:
                result,_=self.finish(g,a,b);self.assertEqual(result,original.clear(a,b))

    def test_pending_queries_and_input_budget_are_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            m=scene();write(directory,m);g=budget.Geometry(m,directory)
            with patch.object(budget,'perf_counter',Clock()):
                for i in range(300):
                    g.begin_budget(.000001,token=i)
                    with self.assertRaises(budget.PlanningPending):g.clear([-2+i*.00001,3,0],[2,3,0])
            self.assertEqual(len(g._clear_pending),256)
            for value in (-1,float('nan'),float('inf')):
                with self.assertRaises(ValueError):g.begin_budget(value)


if __name__=='__main__':unittest.main()
