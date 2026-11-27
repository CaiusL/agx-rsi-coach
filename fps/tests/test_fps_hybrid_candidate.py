import ast
import copy
import math
from pathlib import Path
from types import SimpleNamespace
import unittest

from coach.fps_hybrid_candidate import build, HOOK, PLAN_CONTINUATION


class HybridCandidateTests(unittest.TestCase):
    def test_builder_pins_weights_and_preserves_protected_functions(self):
        source=(Path(__file__).with_name('fixtures')/'fps_v22_navigation.py').read_text();candidate=build(source,'a'*64)
        funcs=lambda text:{n.name:ast.dump(n,include_attributes=False) for n in ast.parse(text).body if isinstance(n,ast.FunctionDef)}
        old,new=funcs(source),funcs(candidate)
        for name in ('fight','buy','awareness','bomb_objective'):self.assertEqual(old[name],new[name])
        # The rule decision function only exposes its in-flight action for a
        # planning yield; all existing decision statements remain unchanged.
        patched=next(n for n in ast.parse(candidate).body if isinstance(n,ast.FunctionDef) and n.name=='_act')
        patched.body=[n for n in patched.body if not (isinstance(n,ast.Assign) and any(
            isinstance(t,ast.Subscript) and isinstance(t.slice,ast.Constant) and t.slice.value=='nav_partial_action'
            for t in n.targets))]
        self.assertEqual(old['_act'],ast.dump(patched,include_attributes=False))
        self.assertIn("NAV_ML_MODEL_SHA256 = '"+'a'*64+"'",candidate)
        self.assertNotIn('from coach',candidate);self.assertNotIn('import fpssim',candidate)
        with self.assertRaises(ValueError):build(candidate,'a'*64)
        with self.assertRaises(ValueError):build(source,'mutable-model-path')

    def setup_hook(self):
        calls=[]
        controller=SimpleNamespace(ready=True,suspend=lambda reason:calls.append(('suspend',reason)),
            bind_geometry=lambda geometry:None,propose=lambda *args:(calls.append(('propose',args)) or
                {'move_forward':1.,'move_right':0.,'yaw_rate':.3,'pitch_rate':0.,'crouch':False,'jump':False}),
            record=lambda *args,**kw:calls.append(('record',kw)))
        mem={'nav_ml':controller,'map':{'id':'test'},'goal':(12.,0.,0.),'route':[(6.,0.,0.)],
             'nav_geometry':SimpleNamespace(ready=True,validated_graph=True,clear=lambda a,b:True)}
        namespace={'MEM':mem,'math':math,'NAV_ML_MAPS':(),'NAV_ML_MIN_RANGE':1.4,'NAV_ML_MODE':'travel',
                   'dist3':math.dist,'seat_departure_tick':lambda seat:360,'weapon_speed':lambda *args:5.715}
        exec(HOOK,namespace)
        obs={'phase':'live','side':'attack','round_tick':600,'match_tick':600,'round_index':1,'seat':0,
             'me':{'alive':True,'x':0.,'y':0.,'z':0.,'grounded':True},'visible':[],'sounds':[],
             'bomb':{'state':'carried'}}
        return namespace,obs,calls

    def test_safe_travel_applies_only_motion_and_records_actual_action(self):
        ns,obs,calls=self.setup_hook();rule={'move_forward':.7,'move_right':0.,'weapon_slot':0,'reload':True}
        result=ns['_hybrid_travel'](obs,rule)
        self.assertEqual(result['move_forward'],1.);self.assertEqual(result['weapon_slot'],0)
        self.assertTrue(result['reload']);self.assertEqual(rule['move_forward'],.7)
        self.assertEqual(ns['MEM']['nav_ml_stats']['applied'],1)
        self.assertTrue(next(v for k,v in calls if k=='record')['active'])

    def test_combat_objectives_hold_cues_and_modifiers_preempt_ml(self):
        for kind in ('visible','fire','plant','retake','departure','stationary','cue','peek','ladder','escape','walk'):
            with self.subTest(kind=kind):
                ns,obs,calls=self.setup_hook();rule={'move_forward':1.,'move_right':0.}
                if kind=='visible':obs['visible']=[{'alive':True}]
                elif kind=='fire':rule['fire']=True
                elif kind=='plant':rule['use']='plant'
                elif kind=='retake':obs.update(side='defend',bomb={'state':'planted'})
                elif kind=='departure':obs['round_tick']=0
                elif kind=='stationary':rule['move_forward']=0.
                elif kind=='cue':obs['sounds']=[{'type':'footstep'}]
                elif kind=='peek':ns['MEM']['peek']={'tick':1}
                elif kind=='ladder':obs['me']['ladder_id']='ladder'
                elif kind=='escape':ns['MEM']['escape_until']=800
                elif kind=='walk':rule['walk']=True
                original=copy.deepcopy(rule);self.assertEqual(ns['_hybrid_travel'](obs,rule),original)
                self.assertFalse(any(k=='propose' for k,_ in calls))

    def test_pending_route_resumes_despite_physical_microdrift(self):
        class Pending(Exception):pass
        starts=[]
        def checked(start,goal,*args):
            starts.append(tuple(start))
            if len(starts)<3:raise Pending()
            return [list(start),list(goal)]
        geometry=SimpleNamespace(ready=True)
        ns={'MEM':{'nav_geometry':geometry,'nav_current_pose':(0.,0.,0.),'nav_own_grounded':True,'round':1},
            '_checked_pathfind':checked,'_SharedGeometry':SimpleNamespace(clear=lambda *args:True),
            'dist3':math.dist,'dist2':lambda a,b:math.dist(a[:2],b[:2])}
        exec(PLAN_CONTINUATION,ns)
        for index in range(2):
            pos=(index*.0001,0.,0.);ns['MEM']['nav_current_pose']=pos
            with self.assertRaises(Pending):ns['pathfind'](pos,(2.,0.,0.),[],{}, {})
        pos=(.0002,0.,0.);ns['MEM']['nav_current_pose']=pos
        self.assertTrue(ns['pathfind'](pos,(2.,0.,0.),[],{}, {}))
        self.assertEqual(starts,[(0.,0.,0.)]*3)

    def test_supported_floor_snap_uses_geometry_certificate(self):
        geometry=SimpleNamespace(ready=True)
        checks=[]
        ns={'MEM':{'nav_geometry':geometry,'nav_current_pose':(0.,0.,.4),'nav_own_grounded':True,'round':1},
            '_checked_pathfind':lambda *args:[[0.,0.,0.],[2.,0.,0.]],
            '_SharedGeometry':SimpleNamespace(clear=lambda *args:checks.append(args) or True),
            'dist3':math.dist,'dist2':lambda a,b:math.dist(a[:2],b[:2])}
        exec(PLAN_CONTINUATION,ns)
        self.assertTrue(ns['pathfind']((0.,0.,.4),(2.,0.,0.),[],{},{}))
        self.assertEqual(len(checks),1)
        ns['_SharedGeometry'].clear=lambda *args:False
        self.assertEqual(ns['pathfind']((0.,0.,.4),(2.,0.,0.),[],{},{}),[])


if __name__=='__main__':unittest.main()
