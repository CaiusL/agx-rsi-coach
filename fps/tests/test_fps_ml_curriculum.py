import copy
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from coach import fps_engine_env as env,fps_ml_curriculum as curriculum


class CurriculumTests(unittest.TestCase):
    def test_journeys_only_chain_original_train_edges_and_are_repeatable(self):
        points=[[i*7.,0.,0.] for i in range(4)]
        nodes=[{'id':str(i),'position':p} for i,p in enumerate(points)]
        edges=[{'from':str(i),'to':str(i+1),'kind':'walk'} for i in range(3)]
        world=SimpleNamespace(map={'id':'fixture','nav':{'nodes':nodes,'edges':edges}},identity='geometry',
            routes={'train':[(points[0],points[1],'a'*64),(points[1],points[2],'b'*64)]})
        geometry=SimpleNamespace(ready=True)
        checked={str(i):[{'to':str(i+1)}] for i in range(3)}
        def split(mid,a,b):
            i=int(min(a[0],b[0])/7)
            return ('train','ab'[i]*64) if i<2 else ('heldout','c'*64)
        with patch('coach.fps_ml_navigation.checked_graph',return_value=(geometry,nodes,{n['id']:n for n in nodes},checked)),\
             patch.object(env,'route_split',side_effect=split):
            first,_=curriculum.journey_book(world,count=1)
            second,_=curriculum.journey_book(world,count=1)
        self.assertEqual(first,second);self.assertEqual(first[0]['node_ids'],['0','1','2'])
        self.assertEqual(first[0]['route_groups'],['a'*64,'b'*64])
        self.assertEqual(first[0]['partition'],'train')

    def test_guard_rejects_one_map_regression_despite_overall_improvement(self):
        def row(name,strict,arrivals):
            return {'map':name,'strict_completions':strict,'arrivals':arrivals,'complete':True,
                'seed':419,'cases':[{'id':name+str(i)} for i in range(2)]}
        old=[row('dust2',0,1),row('mirage',2,2)]
        new=[row('dust2',2,2),row('mirage',1,2)]
        self.assertFalse(curriculum.nonregressing(old,new))
        new[1]['strict_completions']=2
        self.assertTrue(curriculum.nonregressing(old,new))
        new[1]['cases'][0]['id']='another-reset'
        self.assertFalse(curriculum.nonregressing(old,new))
        new=copy.deepcopy(old);new[0]['complete']=False
        self.assertFalse(curriculum.nonregressing(old,new))

    def test_calibration_keeps_global_trial_cap_and_reports_reusable_paths(self):
        from coach import fps_ml_traversal as traversal
        model={'weights':np.array([1.])}
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'model.npz';np.savez(path,**model)
            import hashlib
            sha=hashlib.sha256(path.read_bytes()).hexdigest()
            worlds=[SimpleNamespace(map={'id':n},identity=n) for n in ('a','b')]
            requests=[]
            def calibrate(world,policy,edges,**kwargs):
                requests.append(kwargs['max_trials'])
                return {'identity':{'map_id':world.map['id']},'entries':{},
                    'run':{'attempted_trials':kwargs['max_trials'],'cache_path':'/tmp/'+world.map['id']+'.json'}}
            book=[{'waypoints':[[0.,0.,0.],[7.,0.,0.],[14.,0.,0.]]}]
            with patch.object(curriculum,'journey_book',return_value=(book,None)),\
                 patch.object(traversal,'calibrate',side_effect=calibrate),\
                 patch.object(traversal,'cache_digest',return_value='cost-digest'):
                result=curriculum.prepare_navigation({'model_sha256':sha},model_path=path,
                    worlds=worlds,max_trials=5,max_wall_seconds=20)
            self.assertEqual(requests,[2,3]);self.assertEqual(sum(requests),5)
            self.assertEqual(result['summary']['cache_paths'],{'a':'/tmp/a.json','b':'/tmp/b.json'})
            self.assertEqual(result['summary']['cache_sha256'],{'a':'cost-digest','b':'cost-digest'})
            self.assertEqual(result['summary']['partition'],'train')
            with self.assertRaisesRegex(ValueError,'checkpoint'):
                curriculum.prepare_navigation({'model_sha256':'wrong'},model_path=path,worlds=[])

    def test_public_route_candidates_prioritize_shared_vertical_and_long_connections(self):
        from coach import fps_ml_navigation as navigation,fps_ml_traversal as traversal
        import hashlib
        common=([1.,0.,0.],[2.,0.,0.])
        vertical=([30.,0.,0.],[30.,0.,2.])
        long=([0.,100.,0.],[30.,100.,0.])
        ordinary=([50.,50.,0.],[50.1,50.,0.])
        starts=[];received=[]
        class Planned:
            def __init__(self,map_obj,start,goal,**kwargs):
                starts.append((tuple(start),tuple(goal)));self.segments=[common]
                if start==[0.,0.,0.] and goal==[10.,0.,0.]:self.segments.extend((vertical,ordinary))
                if start==[3.,0.,0.] and goal==[20.,0.,0.]:self.segments.append(long)
        world=SimpleNamespace(map={'id':'fixture','spawns':{'T':[{'position':[0.,0.,0.]},{'position':[0.,0.,0.]}],
            'CT':[{'position':[3.,0.,0.]}]},'sites':[{'id':'A','center':[10.,0.,0.]},{'id':'B','center':[20.,0.,0.]}]})
        def calibrate(world,policy,edges,**kwargs):
            received.extend(edges)
            return {'identity':{},'entries':{},'run':{'attempted_trials':1,'stop_reason':'complete'}}
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'model.npz';np.savez(path,weights=np.array([1.]))
            sha=hashlib.sha256(path.read_bytes()).hexdigest()
            with patch.object(curriculum,'journey_book',return_value=([],object())),\
                 patch.object(navigation,'Navigator',Planned),patch.object(traversal,'calibrate',side_effect=calibrate):
                result=curriculum.prepare_navigation({'model_sha256':sha},model_path=path,worlds=[world],max_trials=16)
        self.assertEqual(len(starts),6)  # Duplicate physical spawn was removed.
        self.assertIn(((10.,0.,0.),(20.,0.,0.)),starts)
        self.assertIn(((20.,0.,0.),(10.,0.,0.)),starts)
        keys=[traversal.edge_key(*e) for e in received]
        for candidate in (common,vertical,long):
            self.assertLess(keys.index(traversal.edge_key(*candidate)),keys.index(traversal.edge_key(*ordinary)))
        selected=result['summary']['maps'][0]['selection']
        self.assertEqual(selected['public_route_plans'],6)
        self.assertEqual(selected['highest_route_frequency'],6)
        self.assertEqual(selected['candidate_edges'],4)

    def test_round_robin_reaches_every_map_before_repeating_and_keeps_global_cap(self):
        from coach import fps_ml_traversal as traversal
        import hashlib
        calls=[];totals={}
        worlds=[SimpleNamespace(map={'id':name}) for name in ('a','b','c','d','e')]
        def calibrate(world,policy,edges,**kwargs):
            name=world.map['id'];quota=kwargs['max_trials'];calls.append(name);totals[name]=totals.get(name,0)+quota
            self.assertLessEqual(quota,8)
            return {'identity':{},'entries':{},'run':{'attempted_trials':quota,'stop_reason':'trial_budget'}}
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'model.npz';np.savez(path,weights=np.array([1.]))
            sha=hashlib.sha256(path.read_bytes()).hexdigest()
            with patch.object(curriculum,'journey_book',return_value=([{'waypoints':[[0,0,0],[7,0,0]]}],None)),\
                 patch.object(traversal,'calibrate',side_effect=calibrate):
                result=curriculum.prepare_navigation({'model_sha256':sha},model_path=path,worlds=worlds,max_trials=64)
        self.assertEqual(calls[:5],['a','b','c','d','e'])
        self.assertEqual(sum(totals.values()),64)
        self.assertLessEqual(max(totals.values())-min(totals.values()),1)
        self.assertEqual(result['summary']['attempted_trials'],64)
        self.assertEqual(sum(row['run']['attempted_trials'] for row in result['summary']['maps']),64)

    def test_model_is_hashed_and_loaded_from_one_immutable_read(self):
        import hashlib
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'model.npz';np.savez(path,weights=np.array([1.]))
            snapshot=path.read_bytes();sha=hashlib.sha256(snapshot).hexdigest()
            with patch.object(Path,'read_bytes',side_effect=[snapshot,b'invalid replacement']) as read:
                curriculum.prepare_navigation({'model_sha256':sha},model_path=path,worlds=[])
            self.assertEqual(read.call_count,1)


if __name__=='__main__':unittest.main()
