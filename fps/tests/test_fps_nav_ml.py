import copy
import hashlib
import json
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from coach import fps_engine_env as env, kit_policy
from fps.runtime import nav_ml as nav


def own(**values):
    return {'x':0.,'y':0.,'z':0.,'vx':0.,'vy':0.,'vz':0.,'yaw':0.,'pitch':0.,
            'grounded':True,'crouch':False,'movement_mode':'ground',**values}


class PublicGeometry:
    ready = True
    def __init__(self):self.calls=[]
    def raycast(self,a,b):
        self.calls.append((tuple(a),tuple(b)))
        # Two public surfaces make all training feature groups observable.
        if b[2]<a[2] and a[2]>=0>=b[2]:
            t=a[2]/(a[2]-b[2]);return True,t,(a[0],a[1],0.)
        if b[0]>a[0] and a[0]<4<=b[0]:
            t=(4-a[0])/(b[0]-a[0]);return True,t,tuple(x+(y-x)*t for x,y in zip(a,b))
        return False,1.,None


def write_model(root,model=None,**manifest_changes):
    model=kit_policy.initialize(43,419,actions=25) if model is None else model
    folder=Path(root)/'weights';folder.mkdir(exist_ok=True)
    target=folder/'fps_nav_ml.npz';np.savez_compressed(target,**model)
    digest=hashlib.sha256(target.read_bytes()).hexdigest()
    manifest={'schema':1,'model_sha256':digest,'features':43,'actions':25,
              'hidden_units':[64,64],'feature_contract':nav.FEATURE_CONTRACT,**manifest_changes}
    np.savez_compressed(folder/'fps_nav_ml_manifest.npz',
                        json_utf8=np.frombuffer(json.dumps(manifest).encode('utf8'),dtype=np.uint8))
    return digest,model


def constant_model(index=1):
    model=kit_policy.initialize(43,419,actions=25)
    for values in model.values():values[:]=0
    model['b2'][index]=1
    return model


class ShippedNavMLTests(unittest.TestCase):
    def test_public_features_and_logit_inference_match_training_exactly(self):
        self.assertEqual(nav.FEATURES,env.FEATURES);self.assertEqual(nav.ACTIONS,env.ACTIONS)
        geometry=PublicGeometry();world=env.World.__new__(env.World)
        class ReferenceRays:
            def raycast(self,a,b):return (*geometry.raycast(a,b),None)
        world.geometry=ReferenceRays();rng=np.random.default_rng(419)
        model=kit_policy.initialize(43,419,actions=25)
        for _ in range(30):
            me=own(**{key:float(rng.uniform(-2,2)) for key in ('x','y','z','vx','vy','vz','yaw','pitch')},
                   grounded=bool(rng.integers(2)),crouch=bool(rng.integers(2)))
            goal=rng.uniform(-8,8,3);previous=int(rng.integers(25));progress=float(rng.uniform(-2,2))
            stall=int(rng.integers(2));speed=float(rng.uniform(5,6.1))
            expected=world.features(SimpleNamespace(**me),goal,speed,previous,stall,progress)
            actual=nav.features(me,goal,speed,geometry,previous,stall,progress)
            np.testing.assert_array_equal(actual,expected)
            np.testing.assert_array_equal(nav.forward(model,actual[None,:]),kit_policy.forward(model,expected[None,:]))
        self.assertEqual(len(geometry.calls),30*20*2)

    def test_loading_binds_frozen_hash_manifest_shapes_and_finite_values(self):
        with tempfile.TemporaryDirectory() as directory:
            digest,model=write_model(directory)
            policy=nav.NavML(directory,digest)
            self.assertTrue(policy.ready,policy.reason)
            self.assertFalse(policy.model['w0'].flags.writeable)
            self.assertFalse(nav.NavML(directory,'a'*64).ready)
            write_model(directory,model,features=42)
            self.assertIn('manifest',nav.NavML(directory,digest).reason)
            bad=copy.deepcopy(model);bad['w0'][0,0]=np.nan
            sha,_=write_model(directory,bad)
            self.assertIn('tensor',nav.NavML(directory,sha).reason)
            bad=copy.deepcopy(model);bad['w2']=bad['w2'][:,:24]
            sha,_=write_model(directory,bad)
            self.assertIn('tensor',nav.NavML(directory,sha).reason)
            bad=copy.deepcopy(model);bad['w0']=bad['w0'].astype(np.float64)
            sha,_=write_model(directory,bad)
            self.assertIn('tensor',nav.NavML(directory,sha).reason)

    def test_manifest_rejects_changed_feature_or_action_order(self):
        with tempfile.TemporaryDirectory() as directory:
            names=list(nav.FEATURES);names[0],names[1]=names[1],names[0]
            digest,_=write_model(directory,feature_names=names)
            self.assertIn('feature order',nav.NavML(directory,digest).reason)
            actions=[list(a) for a in nav.ACTIONS];actions[0],actions[1]=actions[1],actions[0]
            digest,_=write_model(directory,action_space=actions)
            self.assertIn('action order',nav.NavML(directory,digest).reason)

    def test_manifest_npz_rejects_non_numeric_wrong_shape_fields_and_invalid_text(self):
        with tempfile.TemporaryDirectory() as directory:
            digest,_=write_model(directory)
            target=Path(directory)/nav.MANIFEST_FILE
            cases=[{'json_utf8':np.asarray(['bad'],dtype=object)},
                   {'json_utf8':np.zeros(3,dtype=np.int64)},
                   {'json_utf8':np.zeros((2,2),dtype=np.uint8)},
                   {'json_utf8':np.zeros(65537,dtype=np.uint8)},
                   {'json_utf8':np.asarray([255],dtype=np.uint8)},
                   {'unexpected':np.asarray([1],dtype=np.uint8)}]
            for arrays in cases:
                with self.subTest(arrays=list(arrays),dtype=next(iter(arrays.values())).dtype):
                    np.savez_compressed(target,**arrays)
                    policy=nav.NavML(directory,digest)
                    self.assertFalse(policy.ready)
                    self.assertIsNotNone(policy.reason)

    def test_inference_cadence_and_previous_features_follow_actual_returned_actions(self):
        with tempfile.TemporaryDirectory() as directory:
            digest,_=write_model(directory,constant_model());geometry=PublicGeometry()
            policy=nav.NavML(directory,digest,geometry)
            seen=[];original=nav.features
            def observe(*args,**kwargs):
                value=original(*args,**kwargs);seen.append(value.copy());return value
            with patch.object(nav,'features',side_effect=observe):
                for tick in range(4):
                    me=own(x=tick*.1);action=policy.propose(me,[5.,0.,0.],5.715,tick)
                    self.assertEqual(action,nav.decode(1));policy.record(me,action,tick)
            self.assertEqual(policy.inferences,2)
            self.assertEqual(seen[0][13],0);self.assertEqual(seen[0][14],0)
            self.assertEqual(seen[1][13],0);self.assertAlmostEqual(float(seen[1][14]),.3,6)
            np.testing.assert_array_equal(seen[1][-4:],np.array([1,0,0,0],np.float32))
            altered={**action,'move_forward':0.}
            policy.record(me,altered,3)
            self.assertEqual(policy.reason,'movement_overridden')
            self.assertIsNone(policy._origin)

    def test_unacknowledged_or_preempted_actions_do_not_enter_history(self):
        with tempfile.TemporaryDirectory() as directory:
            digest,_=write_model(directory,constant_model())
            policy=nav.NavML(directory,digest,PublicGeometry())
            policy.propose(own(),[5,0,0],5.715,0)
            self.assertIsNone(policy.propose(own(),[5,0,0],5.715,3))
            self.assertEqual(policy.reason,'unacknowledged_movement')
            action=policy.propose(own(),[5,0,0],5.715,6);policy.record(own(),action,6)
            policy.suspend('combat')
            self.assertEqual(policy.reason,'combat');self.assertEqual(policy._previous,0)
            seen=[];original=nav.features
            def observe(*args,**kwargs):
                value=original(*args,**kwargs);seen.append(value);return value
            with patch.object(nav,'features',side_effect=observe):
                policy.propose(own(x=2),[5,0,0],5.715,9)
            self.assertEqual(seen[0][14],0);self.assertEqual(seen[0][-4],0)

    def test_gap_or_target_change_clears_history_and_tick_rollback_clears_cooldown(self):
        with tempfile.TemporaryDirectory() as directory:
            digest,_=write_model(directory,constant_model())
            policy=nav.NavML(directory,digest,PublicGeometry(),max_burst_decisions=2)
            first=policy.propose(own(),[5,0,0],5.715,30);policy.record(own(),first,30)
            policy.propose(own(x=2),[5,0,0],5.715,60)
            self.assertEqual(policy._burst,1);self.assertEqual(policy._previous,0)
            policy.record(own(x=2),nav.decode(1),60)
            policy.propose(own(x=2.5),[6,0,0],5.715,63)
            self.assertEqual(policy._burst,2)
            policy.record(own(x=2.5),nav.decode(1),63)
            self.assertIsNone(policy.propose(own(x=3),[7,0,0],5.715,66))
            self.assertEqual(policy.reason,'movement_budget')
            self.assertIsNone(policy.propose(own(x=3),[7,0,0],5.715,69))
            self.assertEqual(policy.reason,'cooldown')
            self.assertEqual(policy.propose(own(),[5,0,0],5.715,0),nav.decode(1))

    def test_commanded_blockage_is_bounded_and_near_goal_idle_is_not_false_blockage(self):
        with tempfile.TemporaryDirectory() as directory:
            digest,_=write_model(directory,constant_model())
            policy=nav.NavML(directory,digest,PublicGeometry(),max_stalled_decisions=2)
            for tick in (0,3):
                action=policy.propose(own(),[5,0,0],5.715,tick);policy.record(own(),action,tick)
            self.assertIsNone(policy.propose(own(),[5,0,0],5.715,6))
            self.assertEqual(policy.reason,'movement_budget')
            digest,_=write_model(directory,constant_model(0))
            policy=nav.NavML(directory,digest,PublicGeometry(),max_stalled_decisions=2)
            for tick in (0,3,6):
                action=policy.propose(own(),[.2,0,0],5.715,tick);policy.record(own(),action,tick)
                self.assertEqual(action,nav.decode(0))
            self.assertEqual(policy._blocked,0)

    def test_invalid_inputs_request_rule_fallback_with_visible_reason(self):
        with tempfile.TemporaryDirectory() as directory:
            digest,_=write_model(directory,constant_model());geometry=PublicGeometry()
            policy=nav.NavML(directory,digest,geometry)
            self.assertIsNone(policy.propose(own(x=float('nan')),[5,0,0],5.715,0))
            self.assertIn('Non-finite',policy.reason)
            self.assertIsNone(policy.propose(own(),[5,0,0],float('inf'),3))
            self.assertIsNone(policy.propose(own(movement_mode='ladder'),[5,0,0],5.715,6))
            geometry.ready=False
            self.assertIsNone(policy.propose(own(),[5,0,0],5.715,9))
            self.assertEqual(policy.reason,'public_geometry_unavailable')
            self.assertGreaterEqual(policy.report()['fallbacks'],4)

    def test_all_proposals_are_legal_and_weapon_speed_uses_public_owned_slot(self):
        for i in range(25):
            action=nav.decode(i)
            self.assertTrue(all(math.isfinite(float(v)) and abs(v)<=1 for v in action.values()))
        me={'active_slot':0,'zoom_level':1,'weapons':[{'id':'awp'},{'id':'pistol'}]}
        self.assertAlmostEqual(nav.weapon_speed(me),2.54)
        self.assertAlmostEqual(nav.weapon_speed(me,1),6.096)
        me['weapons'][0]['id']='ak47';self.assertAlmostEqual(nav.weapon_speed(me,0),5.461)
        self.assertIsNone(nav.weapon_speed(me,5));me['weapons'][0]['id']='unknown'
        self.assertIsNone(nav.weapon_speed(me))


if __name__=='__main__':unittest.main()
