"""Behavior checks for the navigator shipped in the FPS submission."""
import ast
import importlib.util
import io
import json
import math
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch
import zipfile

import numpy as np

ROOT = Path(__file__).resolve().parents[2]


class FlatGeometry:
    ready = True

    def __init__(self, wall=False):
        self.wall = wall

    def floor(self, x, y, near_z, **kwargs):
        return near_z

    def clear(self, a, b):
        if abs(a[2]-b[2]) > .5:
            return False
        if not self.wall:
            return True
        count = max(1, math.ceil(math.dist(a, b)/.1))
        for i in range(count+1):
            p = [a[k]+(b[k]-a[k])*i/count for k in range(3)]
            if 4 <= p[0] <= 6 and p[1] < 4:
                return False
        return True


def policy():
    spec = importlib.util.spec_from_file_location('shipped_navigation', ROOT/'fps/runtime/agent.py')
    module = importlib.util.module_from_spec(spec)
    geometry_spec=importlib.util.spec_from_file_location('nav_geometry', ROOT/'fps/runtime/nav_geometry.py')
    geometry=importlib.util.module_from_spec(geometry_spec);geometry_spec.loader.exec_module(geometry)
    with patch.dict(sys.modules, {'strategy': types.SimpleNamespace(STRATEGY={}), 'nav_geometry': geometry}):
        helpers={}
        for name in ('nav_budget','nav_ml'):
            helper_spec=importlib.util.spec_from_file_location(name,ROOT/'fps/runtime'/f'{name}.py')
            helper=importlib.util.module_from_spec(helper_spec);helper_spec.loader.exec_module(helper)
            helpers[name]=helper
        with patch.dict(sys.modules,helpers):
            spec.loader.exec_module(module)
    module.init({'contract_id': 'rsi-fps-5.5', 'seat': 0})
    return module


def graph(points, links):
    nodes = [{'id': str(i), 'position': list(p)} for i, p in enumerate(points)]
    by_id = {n['id']: n for n in nodes}
    adj = {}
    for a, b in links:
        adj.setdefault(str(a), []).append({'to': str(b), 'kind': 'walk'})
    return nodes, by_id, adj


class RuntimeNavigationTests(unittest.TestCase):
    def test_observed_stall_on_an_upward_leg_gets_one_bounded_jump_retry(self):
        p=policy();pos=(0.,0.,0.);goal=(2.,0.,.6);remaining=math.dist(pos,goal)
        p.MEM.update(tick=30,goal=goal,route=[goal],nav_geometry=FlatGeometry(),
                     nav_leg=(pos,goal),nav_previous={'tick':27,'pos':pos,'moving':True,'goal':goal,
                         'remaining':remaining,'leg':(pos,goal)},
                     nav_progress={'tick':0,'pos':pos,'goal':goal,'best':remaining,'travel':0.,'leg':(pos,goal)})
        action={'move_forward':1.}
        p.recover_navigation({'yaw':0.,'grounded':True},pos,action)
        self.assertTrue(action.get('jump'))
        self.assertEqual(p.MEM['escape_until'],60)
        self.assertEqual(p.MEM['escape_yaw'],0.)
        p.MEM['tick']=33;next_action={'move_forward':1.}
        p.recover_navigation({'yaw':0.,'grounded':False},pos,next_action)
        self.assertFalse(next_action.get('jump',False))

    def test_recent_stationary_contact_is_not_hidden_by_earlier_approach_travel(self):
        p=policy();pos=(0.,0.,0.);goal=(2.,0.,.6);remaining=math.dist(pos,goal)
        p.MEM.update(tick=60,goal=goal,route=[goal],nav_geometry=FlatGeometry(),nav_leg=(pos,goal),
                     nav_previous={'tick':57,'pos':pos,'moving':True,'goal':goal,
                         'remaining':remaining,'leg':(pos,goal)},
                     nav_still={'tick':30,'pos':pos},
                     nav_progress={'tick':0,'pos':(-.8,0.,0.),'goal':goal,
                         'best':remaining,'travel':.95,'leg':(pos,goal)})
        action={'move_forward':1.}
        p.recover_navigation({'yaw':0.,'grounded':True},pos,action)
        self.assertTrue(action.get('jump'))
        self.assertEqual(p.MEM['nav_recovery_events'],1)

    def test_an_obstructed_formation_offset_keeps_a_feasible_site_destination(self):
        from coach.fps_tactics import base_observation
        p=policy();p.STRATEGY.update(default_site='A',expect_site='A')
        obs=base_observation('defend');obs.pop('map',None)
        obs.update(phase='live',round_tick=400,match_tick=400,seat=5)
        obs['me'].update(x=-10.,y=0.,z=0.)
        geometry=FlatGeometry();geometry.clear=lambda a,b: tuple(a)!=(1.5,-.5,0.)
        p.MEM.update(map={'sites':[{'id':'A','center':[0.,0.,0.],'radius':4.}]},
                     nav_geometry=geometry,nodes=[],by_id={},adj={})
        targets=[]
        def find(start,end,*args):
            targets.append(tuple(end));return [list(start),list(end)]
        p.pathfind=find;p.act(obs)
        self.assertEqual(targets,[(0.,0.,0.)])

    def test_each_package_keeps_its_own_geometry_helper(self):
        import tempfile
        from coach.fps_compare import load
        with tempfile.TemporaryDirectory() as directory:
            policies=[]
            for version in (1, 22):
                root=Path(directory)/str(version);root.mkdir()
                (root/'strategy.py').write_text('STRATEGY = {}\n')
                (root/'nav_geometry.py').write_text(f'class Geometry:\n    version = {version}\n')
                (root/'agent.py').write_text('from nav_geometry import Geometry\ndef init(c):pass\ndef act(o):return {}\n')
                policies.append(load(root, 'geometry_'+str(version)))
            self.assertEqual([p.Geometry.version for p in policies], [1, 22])

    def test_in_range_objectives_survive_missing_supported_route(self):
        from coach.fps_tactics import base_observation
        from coach.strategies import seed
        for side in ('attack','defend'):
            with self.subTest(side=side):
                p=policy();p.STRATEGY.update(seed('fps'));p.STRATEGY.update(default_site='A',expect_site='A')
                obs=base_observation(side);obs.pop('map',None)
                obs.update(phase='live',round_tick=400,match_tick=400,seat=0)
                obs['me'].update(x=1.,y=0.,z=0.,vx=0.,vy=0.,grounded=True,carrying_bomb=side=='attack')
                obs['bomb']=({'state':'carried','carrier_seat':0} if side=='attack' else
                             {'state':'planted','position':[0.,0.,0.],'site':'A'})
                geometry=FlatGeometry();geometry.clear=lambda *args:False
                p.MEM.update(map={'sites':[{'id':'A','center':[0.,0.,0.],'radius':4.}]},
                             nav_geometry=geometry,nodes=[],by_id={},adj={})
                self.assertEqual(p.act(obs).get('use'),'plant' if side=='attack' else 'defuse')

    def test_connectors_and_graph_edges_cannot_cross_a_known_wall(self):
        p = policy();geometry = FlatGeometry(wall=True)
        p.MEM.update(nav_geometry=geometry, tick=1)
        nodes, by_id, adj = graph([(0, 0, 0), (10, 0, 0), (0, 5, 0), (10, 5, 0)],
                                  [(0, 1), (0, 2), (2, 3), (3, 1)])
        route = p.pathfind((0, 0, 0), (10, 0, 0), nodes, by_id, adj)
        self.assertTrue(route)
        self.assertTrue(all(geometry.clear(a, b) for a, b in zip(route, route[1:])))
        self.assertTrue(any(point[1] >= 4 for point in route))

    def test_same_xy_on_another_floor_does_not_supply_a_connector(self):
        p = policy();p.MEM.update(nav_geometry=FlatGeometry(), tick=1)
        nodes, by_id, adj = graph([(0, 0, 5), (10, 0, 5)], [(0, 1)])
        self.assertEqual(p.pathfind((0, 0, 0), (10, 0, 5), nodes, by_id, adj), [])

    def test_failed_compressed_connection_is_not_reintroduced_by_smoothing(self):
        p = policy();start=(0., 0., 0.);goal=(10., 0., 0.)
        p.MEM.update(nav_geometry=FlatGeometry(), tick=10, blocked_edges={(start, goal): 600})
        nodes, by_id, adj = graph([start, goal, (0, 5, 0), (10, 5, 0)],
                                  [(0, 1), (0, 2), (2, 3), (3, 1)])
        route = p.pathfind(start, goal, nodes, by_id, adj)
        self.assertGreater(len(route), 2)
        self.assertTrue(any(point[1] > 1 for point in route))

    def test_packaged_helper_and_numeric_geometry_match_the_tested_files(self):
        from coach.bundle import build
        source=(ROOT/'fps/runtime/agent.py').read_text()
        with zipfile.ZipFile(io.BytesIO(build('fps', {'name':'navigation-test'}, source))) as archive:
            self.assertEqual(archive.read('nav_geometry.py'), (ROOT/'fps/runtime/nav_geometry.py').read_bytes())
            self.assertEqual(archive.read('weights/fps_navigation.npz'), (ROOT/'fps/assets/navigation.npz').read_bytes())
            self.assertFalse(any(name.endswith('.json') for name in archive.namelist()))
            with np.load(io.BytesIO(archive.read('weights/fps_navigation.npz')), allow_pickle=False) as arrays:
                self.assertTrue(all(arrays[key].dtype.kind in 'biuf' for key in arrays.files))
                metadata=json.loads(arrays['metadata_utf8'].tobytes())
                self.assertEqual(len(metadata['maps']), 5)


if __name__ == '__main__':
    unittest.main()
