import copy
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from coach import fps_full_navigation as nav
from fps.tests.test_fps_full_navigation import fixture


class MLNavigationEvaluationTests(unittest.TestCase):
    def test_heldout_reset_book_is_repeatable_and_keeps_destinations_and_allowances(self):
        class World:
            mv=SimpleNamespace(max_speed=lambda weapon:5.,PlayerState=lambda **kw:SimpleNamespace(**kw,grounded=True))
            def advance(self,state,index,speed,decisions=1):return state
        cases=nav.scenarios(fixture())
        first=nav.varied_resets(World(),cases,731391)
        self.assertEqual(first,nav.varied_resets(World(),cases,731391))
        self.assertNotEqual(first,nav.varied_resets(World(),cases,731392))
        for old,new in zip(cases,first):
            for key in ('goal','graph_distance_m','mode','radius'):self.assertEqual(old[key],new[key])
            self.assertLess(np.linalg.norm(np.asarray(old['start'])-new['start']),.46)
            self.assertNotEqual(old['yaw'],new['yaw'])
        self.assertNotIn('reset_book_seed',cases[0])

    def test_checked_recovery_is_counted_and_does_not_relax_exact_arrival(self):
        targets=[]
        class World:
            map=fixture()
            mv=SimpleNamespace(max_speed=lambda weapon:5.,PlayerState=lambda **kw:SimpleNamespace(
                **kw,vx=0.,vy=0.,vz=0.,pitch=0.,grounded=True,crouch=False))
            def features(self,state,goal,*args):targets.append(list(goal));return np.zeros(43)
            def advance(self,state,index,speed,decisions=1,tick=0):
                if index==1:state.x=min(4.,state.x+.25)
                return state
        class Navigator:
            def __init__(self,*args,**kwargs):self.count=0
            def target(self,pos,**kwargs):return [2.,0.,0.] if pos[0]<1.5 else [4.,0.,0.]
            def recovery_action(self,state):self.count+=1;return 1 if state.x<4 else None
            def observe(self,*args,**kwargs):pass
            def report(self):return {'recovery_interventions':min(self.count,16),'replans':0}
        case={**nav.scenarios(fixture())[0],'goal':[4.,0.,0.],'graph_distance_m':4.,
              'waypoints':[[0.,0.,0.],[4.,0.,0.]]}
        with patch('coach.fps_ml_navigation.Navigator',Navigator):
            result=nav.run_case(World(),case,lambda x:np.eye(25)[[0]],learner=True,navigation='checked')
        self.assertTrue(result['arrived'])
        self.assertLess(result['end_distance_m'],.7)
        self.assertGreaterEqual(result['elapsed_s'],.5)
        self.assertEqual(result['navigation']['recovery_interventions'],16)
        self.assertIn([2.,0.,0.],targets);self.assertIn([4.,0.,0.],targets)
        self.assertIsNone(result['objective_completed'])

    def test_ml_stall_inside_site_zone_still_counts_outside_exact_endpoint(self):
        class World:
            map=fixture()
            mv=SimpleNamespace(max_speed=lambda weapon:5.,PlayerState=lambda **kw:SimpleNamespace(
                **kw,vx=0.,vy=0.,vz=0.,pitch=0.,grounded=True,crouch=False))
            def features(self,*args):return np.zeros(43)
            def advance(self,state,*args,**kwargs):return state
        case={**nav.scenarios(fixture())[0],'goal':[2.,0.,0.],'graph_distance_m':2.,
              'waypoints':[[0.,0.,0.],[2.,0.,0.]]}
        result=nav.run_case(World(),case,lambda x:np.eye(25)[[0]],learner=True)
        self.assertFalse(result['arrived'])
        self.assertGreater(result['longest_dwell_s'],59.)

    def test_learner_comparison_requires_identical_weights_and_finish_contract(self):
        cases=nav.scenarios(fixture())[:1]
        report={'version':3,'controller':'ml_with_navigation_planner','model_sha256':'frozen',
                'arrival_contract':'same','engine_archive_sha256':'engine','evaluator_sha256':'evaluator',
                'maps':{'test':'map'},'cases':[{**cases[0],'arrived':True,'prompt_completion':True}]}
        candidate=copy.deepcopy(report);candidate['navigation_mode']='learned'
        self.assertTrue(nav.compare_reports(report,candidate)['compatible'])
        candidate['model_sha256']='different'
        self.assertFalse(nav.compare_reports(report,candidate)['compatible'])
        candidate['model_sha256']='frozen';candidate['arrival_contract']='looser'
        self.assertFalse(nav.compare_reports(report,candidate)['compatible'])

    def test_experimental_raw_mode_cannot_replace_canonical_learner_evidence(self):
        with patch.object(nav,'identity',return_value={'maps':{}}):
            with self.assertRaisesRegex(ValueError,'isolated'):
                nav.measure(report={'model_sha256':'frozen'},learner_navigation='raw')

    def test_declared_calibration_cannot_silently_run_without_its_costs(self):
        with tempfile.TemporaryDirectory() as directory:
            model=Path(directory)/'model.npz';np.savez(model,x=np.zeros(1))
            report={'model_sha256':hashlib.sha256(model.read_bytes()).hexdigest(),
                    'navigation_calibration':{'cache_sha256':{'test':'missing'}}}
            with patch.object(nav,'identity',return_value={'maps':{}}),patch.object(nav.maps,'maps',return_value=[]):
                with self.assertRaisesRegex(ValueError,'Missing declared traversal'):
                    nav.measure(report=report,model_path=model,output_dir=Path(directory)/'out')


if __name__=='__main__':unittest.main()
