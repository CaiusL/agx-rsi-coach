import copy
import math
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from coach import fps_context,fps_navigation


class Observer:
    def init(self,context):pass
    def act(self,obs):
        assert 'boxes' not in obs['map']
        assert set(obs['map'])=={'id','bounds','sites','nav'}
        assert len(obs['map']['nav']['nodes'])==2
        return {}


class GeometryOracle:
    """Privileged layout oracle ONLY to check feasibility, never a legal-policy reference."""
    def __init__(self):self.case=-1
    def init(self,context):self.case+=1;self.route=None
    def act(self,obs):
        me=obs['me'];goal=obs['bomb']['position'];rotation=math.atan2(-goal[1],goal[0])
        scale=math.hypot(*goal[:2])/8.;side=(0,-1,1)[self.case%3]
        def world(x,y):return (x*math.cos(rotation)+y*math.sin(rotation),-x*math.sin(rotation)+y*math.cos(rotation))
        if self.route is None:
            self.route=([world(0,side*2*scale),world(4*scale,side*2*scale)] if side else [])+[goal[:2]]
        while len(self.route)>1 and math.dist([me['x'],me['y']],self.route[0])<.2:self.route.pop(0)
        dx=self.route[0][0]-me['x'];dy=self.route[0][1]-me['y']
        if len(self.route)==1 and math.hypot(dx,dy)<2.4:return {'use':'defuse'}
        error=(math.atan2(-dy,dx)-me['yaw']+math.pi)%(2*math.pi)-math.pi
        return {'yaw_rate':max(-1,min(1,error/.15)),'move_forward':1. if abs(error)<.25 else 0.}


class NavigationRolloutTests(unittest.TestCase):
    def test_retry_credit_requires_the_returned_direction_and_unchanged_helpers(self):
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/'agent.py'
            source.write_text('def recover_navigation(*args): pass\ndef escape_action(*args): pass\n')
            memory={}
            def act(obs):
                memory['escape_flipped']=True
                return {'yaw_rate':1 if memory.get('escape_yaw',1)>0 else -1}
            policy=SimpleNamespace(__file__=str(source),MEM=memory,init=lambda _:memory.clear(),
                                   recover_navigation=lambda *a:None,escape_action=lambda *a:None,act=act)
            before=fps_navigation.retry_audit(policy)
            self.assertEqual(before['retried_cases'],0)
            def corrected(obs):
                action=act(obs);action['yaw_rate']*=-1
                return action
            policy.act=corrected
            after=fps_navigation.retry_audit(policy)
            self.assertTrue(fps_navigation.compare_retry(before,after)['gain'])
            source.write_text('def recover_navigation(*args): return 1\ndef escape_action(*args): pass\n')
            self.assertFalse(fps_navigation.compare_retry(before,fps_navigation.retry_audit(policy))['gain'])

    def test_cue_transit_uses_legal_stereo_and_delivers_map_once(self):
        seen=[]
        class Cues:
            def init(self,context):self.calls=0
            def act(self,obs):
                if self.calls:assert 'map' not in obs
                else:assert 'map' in obs
                seen.extend(obs.get('sounds') or [])
                self.calls+=1
                return {}
        result=fps_navigation.audit(Cues(),cues=True)
        self.assertEqual(result['errors'],0)
        self.assertEqual(len(seen),18*6)
        self.assertEqual({s['direction'] for s in seen},{'left','right'})

    def test_hidden_geometry_is_not_a_policy_input_and_parking_earns_no_arrival(self):
        result=fps_navigation.audit(Observer())
        self.assertEqual((len(result['cases']),result['arrived'],result['errors']),(18,0,0))
        self.assertEqual(result['arrival_steps'],18*fps_navigation.LIMIT)
        self.assertFalse(fps_navigation.compare(result,result)['gain'])
        feasible=fps_navigation.audit(GeometryOracle())
        self.assertEqual((feasible['arrived'],feasible['errors']),(18,0))

    def test_arrival_gain_preserves_previously_successful_cases(self):
        before=fps_navigation.audit(Observer());after=copy.deepcopy(before)
        after['cases'][1].update(arrived=True,steps=40);after.update(arrived=1,arrival_steps=before['arrival_steps']-200)
        self.assertTrue(fps_navigation.compare(before,after)['gain'])
        lost=copy.deepcopy(after);lost['cases'][1].update(arrived=False,steps=240);lost.update(arrived=0,arrival_steps=before['arrival_steps'])
        self.assertTrue(fps_navigation.compare(after,lost)['regression'])
        self.assertFalse(fps_navigation.compare(after,lost)['gain'])
        clear_only=copy.deepcopy(before);clear_only['cases'][0].update(arrived=True,steps=40)
        clear_only.update(arrived=1,arrival_steps=before['arrival_steps']-200)
        self.assertFalse(fps_navigation.compare(before,clear_only)['gain'])

    def test_planner_gets_real_arrival_measurement_without_a_new_mandatory_domain(self):
        result=fps_navigation.audit(Observer())
        rows=fps_context.development({'navigation_rollout':{'baseline':result}})['measurements']
        self.assertEqual(rows[0]['id'],'navigation:arrival_steps')
        self.assertEqual(rows[0]['baseline'],result['blocked_arrival_steps'])
        self.assertNotIn('priority_domain',rows[0])
