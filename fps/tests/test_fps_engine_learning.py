import copy
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from coach import fps_engine_env as env, fps_engine_learning as learning, fps_engine_sim, hybrid_ml, ml_data


class EngineLearningTests(unittest.TestCase):
    def test_compatible_migration_preserves_only_the_explicit_feature_physics_contract(self):
        worlds=[SimpleNamespace(name='mirage',identity='map')]
        prior={'schema':learning.SCHEMA,'environment_source_sha256':learning.LEGACY_COMPATIBLE_SOURCE,
            'engine_archive_sha256':'engine','environment_version':3,'feature_names':list(env.FEATURES),
            'network':{'actions':[list(a) for a in env.ACTIONS]},'geometry_sha256':{'mirage':'map'}}
        self.assertTrue(learning._compatible(prior,'new-contract',worlds,'engine'))
        self.assertFalse(learning._compatible(prior,'new-contract',worlds,'other-physics'))
        prior['network']['actions']=[]
        self.assertFalse(learning._compatible(prior,'new-contract',worlds,'engine'))

    def test_worker_calibrates_before_evaluation_and_records_separate_timings(self):
        from coach import __main__,fps_full_navigation,fps_ml_curriculum
        report={'status':'engine_navigation_model_trained','generation':2,'model_sha256':'frozen','wall_seconds':3.5}
        caches={'mirage':{'identity':{'model_sha256':'frozen'}}}
        prepared={'caches':caches,'summary':{'wall_seconds':2.,'cache_sha256':{'mirage':'cost'},'maps':[]}}
        with tempfile.TemporaryDirectory() as directory,patch.object(ml_data,'STORE',Path(directory)),\
             patch.object(os,'nice'),patch.object(learning,'train',return_value=report),\
             patch.object(fps_ml_curriculum,'prepare_navigation',return_value=prepared) as calibrate,\
             patch.object(fps_full_navigation,'measure',return_value={'status':'measured','case_count':60,'arrivals':40}) as measure:
            with redirect_stdout(io.StringIO()):__main__.main(['coach','engine-learning-worker'])
            calibrate.assert_called_once()
            self.assertEqual(measure.call_args.kwargs['traversal_cache'],caches)
            self.assertEqual(measure.call_args.kwargs['learner_navigation'],'learned')
            saved=json.loads((learning.folder()/'report.json').read_text())
            self.assertEqual(saved['pipeline_timings']['training_wall_seconds'],3.5)
            self.assertEqual(saved['pipeline_timings']['traversal_wall_seconds'],2.)
            self.assertIn('full_route_wall_seconds',saved['pipeline_timings'])
            self.assertEqual(saved['navigation_evaluation']['arrivals'],40)

    def test_worker_continues_when_optional_priority_change_is_denied(self):
        from coach import __main__
        with tempfile.TemporaryDirectory() as directory,patch.object(ml_data,'STORE',Path(directory)),\
             patch.object(os,'nice',side_effect=PermissionError('sandbox')),\
             patch.object(learning,'train',return_value={'status':'engine_navigation_model_trained','generation':2}) as fit:
            output=io.StringIO()
            with redirect_stdout(output):__main__.main(['coach','engine-learning-worker'])
            fit.assert_called_once();self.assertEqual(json.loads(output.getvalue())['generation'],2)

    def test_reverse_geometric_edges_cannot_leak_across_route_partitions(self):
        a,b=[1.,2.,3.],[4.,6.,3.]
        self.assertEqual(env.route_split('mirage',a,b),env.route_split('mirage',b,a))
        splits={env.route_split('mirage',[i,0.,0.],[i+2,1.,0.])[0] for i in range(100)}
        self.assertEqual(splits,{'train','heldout'})
        with self.assertRaisesRegex(ValueError,'Held-out'):
            env.rollouts(None,1,record=True,split='heldout')

    def test_action_uses_three_engine_ticks_and_features_do_not_query_futures_or_actors(self):
        calls=[]
        def step(state,action,speed,physics,tick):
            calls.append((copy.deepcopy(action),tick));state.x+=speed*action['move_forward']/60
        world=env.World.__new__(env.World);world.mover=SimpleNamespace(step=step);world.physics=object()
        world.geometry=SimpleNamespace(raycast=lambda a,b:(False,1.,None,None))
        state=SimpleNamespace(x=0.,y=0.,z=0.,vx=0.,vy=0.,vz=0.,yaw=0.,pitch=0.,grounded=True,crouch=False)
        world.advance(state,1,6.,tick=30)
        self.assertEqual([r[1] for r in calls],[30,31,32]);self.assertAlmostEqual(state.x,.3)
        with patch.object(world,'advance',side_effect=AssertionError('Physics futures leaked into features')):
            a=world.features(state,[4.,0.,1.],6.,1)
            world.hidden_opponents=[(1000.,-2000.,800.)]
            b=world.features(state,[4.,0.,1.],6.,1)
        np.testing.assert_array_equal(a,b);self.assertEqual(a.shape,(len(env.FEATURES),))
        self.assertTrue(np.isfinite(a).all())

    def test_resume_keeps_all_maps_in_training_and_excludes_heldout_replay(self):
        worlds=[SimpleNamespace(name=name,identity=name,coverage={},routes={
            'train':[(None,None,'a'*64)],'heldout':[(None,None,'b'*64)]}) for name in ('borgo','mirage')]
        calls=[]
        def rollout(world,seed,episodes=1,record=False,split='train',episode_offset=0,map_index=0,**kwargs):
            calls.append((world.name,record,split,episodes))
            result={'map':world.name,'episodes':episodes,'arrivals':0,'arrival_rate':0.,'mean_steps':2.,
                    'mean_final_distance_m':1.,'route_split':split}
            if not record:return result,None
            data={k:np.zeros(episodes,np.int64) for k in env.KEYS}
            data.update(x=np.zeros((episodes,len(env.FEATURES)),np.float32),
                next_x=np.zeros((episodes,len(env.FEATURES)),np.float32),
                target=np.eye(len(env.ACTIONS),dtype=np.float32)[np.zeros(episodes,dtype=int)],
                priority=np.ones(episodes,np.float32),reward=np.zeros(episodes,np.float32),
                episode=np.arange(episode_offset,episode_offset+episodes),map_index=np.full(episodes,map_index),
                route_group=np.full(episodes,int('a'*15,16),np.int64))
            return result,data
        with tempfile.TemporaryDirectory() as directory,patch.object(ml_data,'STORE',Path(directory)),\
             patch.object(fps_engine_sim,'manifest',return_value='engine'),patch.object(env,'rollouts',side_effect=rollout):
            options=dict(worlds=worlds,warmup_per_map=1,learner_per_map=1,cycles=1,epochs=1,
                         validation_episodes=1,test_episodes=1,horizon=2,max_rows=6)
            first=learning.train(**options);second=learning.train(**options)
            self.assertEqual(second['generation'],2);self.assertEqual(second['training_maps'],['borgo','mirage'])
            self.assertEqual(second['next_episode'],20);self.assertLessEqual(second['buffer_transitions'],6)
            self.assertFalse(second['may_promote']);self.assertEqual(second['heldout_protocol'],'routes_within_seen_maps')
            self.assertTrue(any(name=='mirage' and record and count==4 for name,record,split,count in calls))
            self.assertFalse(any(record and split=='heldout' for _,record,split,_ in calls))
            with np.load(learning.folder()/'dataset.npz',allow_pickle=False) as z:
                data={k:z[k].copy() for k in env.KEYS}
            learning._validate_data(data,worlds)
            data['route_group'][0]=int('b'*15,16)
            with self.assertRaisesRegex(ValueError,'Held-out'):learning._validate_data(data,worlds)
            self.assertEqual(second['total_generated_transitions'],first['new_transitions']+second['new_transitions'])

    def test_background_training_uses_engine_backend_and_interval(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(ml_data,'STORE',Path(directory)),\
             patch.object(hybrid_ml,'train_fps',return_value={'status':'collecting_matches'}),\
             patch.object(hybrid_ml,'train_racing',return_value={'status':'collecting_matches'}),\
             patch.object(hybrid_ml,'_train_engine',return_value={'status':'engine_navigation_model_trained'}) as fit:
            ml_data.save_json(Path(directory)/'config.json',{'enabled':True,'simulation_learning':False,
                'kit_simulation_learning':False,'engine_simulation_learning':True})
            hybrid_ml.train(force_engine=True);fit.assert_called_once()
            ml_data.save_json(learning.folder()/'report.json',{'trained_at':'2999-01-01T00:00:00+00:00'})
            hybrid_ml.train();self.assertEqual(fit.call_count,1)
            hybrid_ml.train(force_engine=True);self.assertEqual(fit.call_count,2)
            self.assertEqual(hybrid_ml.report('fps')['primary_learning'],'engine_simulation')

    def test_prompt_compaction_retains_outcomes_without_route_hash_bulk(self):
        data={'known_map_test':[{'map':'mirage','arrivals':4,'sampled_route_ids':['hidden-test-hash']}],
              'heldout_route_test':[{'map':'mirage','arrivals':5,'sampled_route_ids':['another-hash']}],
              'map_weights':{'mirage':4},'history':[{'large':'detail'}]}
        result=hybrid_ml.compact_engine_report(data)
        self.assertEqual(result['heldout_route_test'][0]['arrivals'],5)
        self.assertNotIn('sampled_route_ids',result['known_map_test'][0]);self.assertNotIn('history',result)
        self.assertIn('sampled_route_ids',data['known_map_test'][0])

    def test_prompt_compaction_bounds_journeys_and_costs_without_mutating_ui_report(self):
        row={'map':'mirage','episodes':2,'requested_episodes':2,'complete':True,'arrivals':2,
            'strict_completions':1,'wall_seconds':.75,'teacher_recovery_decisions':4,
            'cases':[{'id':'journey-'+str(i),'route_groups':['dense-route-group'*100],
                'path':['dense-route-path'*100]} for i in range(30)]}
        data={'journey_curriculum':{'enabled':True,'protocol_version':1,'validation_seed':419,
                'training':[row,row],'initial_validation':[row],'selected_validation':[row]},
            'navigation_calibration':{'status':'measured','partition':'train','wall_seconds':3.5,
                'cache_paths':{'mirage':'/private/cache/location'},'cache_sha256':{'mirage':'hash'*16},
                'maps':[{'map_id':'mirage','entries':8,'run':{'cache_path':'/private/cache/location',
                    'selected_edges':8,'new_measured_trials':16,'attempted_trials':16,'wall_seconds':3.,
                    'dense_cases':[row]}}]},
            'pipeline_timings':{'training_wall_seconds':24.,'traversal_wall_seconds':3.5,
                'full_route_wall_seconds':100.,'worker_wall_seconds':127.5},
            'history':[{'cycle':1,'selected':False,'per_map_nonregression':False}]}
        before=copy.deepcopy(data);result=hybrid_ml.compact_engine_report(data);text=json.dumps(result)
        self.assertEqual(data,before)
        self.assertLess(len(text),2200)
        self.assertNotIn('dense-route',text);self.assertNotIn('/private/cache/location',text)
        self.assertNotIn('cache_paths',text);self.assertNotIn('route_groups',text)
        journey=result['journey_curriculum']
        self.assertEqual(journey['selected_validation'][0]['strict_completions'],1)
        self.assertTrue(journey['selected_validation'][0]['complete'])
        self.assertEqual(journey['training_by_map'][0]['episodes'],4)
        self.assertEqual(journey['checkpoint_guards'][0]['per_map_nonregression'],False)
        self.assertEqual(result['navigation_calibration']['maps'][0]['new_measured_trials'],16)
        self.assertEqual(result['pipeline_timings']['worker_wall_seconds'],127.5)


if __name__=='__main__':unittest.main()
