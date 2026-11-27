import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from coach import fps_route_probe as probe,fps_context
from coach import hybrid_ml,fps_code_quality,map_catalog,fps_route_learning


class DirectPolicy:
    def __init__(self,stop=True):self.stop=stop
    def init(self,context):pass
    def act(self,obs):
        close=obs['me']['x']>=5.5
        return {'move_forward':0. if close and self.stop else 1.,'use':'defuse' if close and self.stop else None}


class MapRouteProbeTests(unittest.TestCase):
    def prepared(self):
        return {'status':'ready','map_id':'map-v1','speed_mps':5.,'speed_samples':100,'speed_basis':'test envelope',
            'geometry_sha256':'geometry','scenarios':[{'id':'route','origin_role':'defend','start':[0,0,0],
                'goal':{'id':'B','center':[8,0,0]},'map':{'id':'map-v1','sites':[{'id':'B','center':[8,0,0],'radius':4}],
                    'nav':{'nodes':[],'edges':[]}},'free':{(x,y) for x in range(-2,12) for y in range(-2,3)},
                'grid':{'cell_size_m':1,'origin_xy':[0,0]}}]}

    def test_arrival_requires_settling_and_defusing_not_moving_past_the_site(self):
        with patch.object(probe,'LIMIT',40):
            good=probe.audit(DirectPolicy(),self.prepared());busy=probe.audit(DirectPolicy(False),self.prepared())
        self.assertEqual(good['arrived'],1);self.assertEqual(busy['arrived'],0)
        self.assertTrue(probe.compare(busy,good)['gain'])
        self.assertFalse(probe.compare(good,busy)['gain'])

    def test_comparison_rejects_incompatible_geometry_lost_arrivals_or_runtime_errors(self):
        before={'status':'measured','geometry_sha256':'g','speed_mps':5.,'errors':0,'arrived':1,'arrival_steps':100,
                'cases':[{'id':'a','arrived':True,'steps':100}]}
        after={**before,'arrival_steps':90,'cases':[{'id':'a','arrived':True,'steps':90}]}
        self.assertTrue(probe.compare(before,after)['gain'])
        for change in ({'geometry_sha256':'other'},{'speed_mps':6.},{'errors':1},
                       {'arrived':0,'cases':[{'id':'a','arrived':False,'steps':90}]}):
            self.assertFalse(probe.compare(before,{**after,**change})['gain'])

    def test_initial_map_persists_across_side_switch_and_observed_cues_are_bounded(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);maps=root/'fps/agx-fps-kit/data';maps.mkdir(parents=True)
            grid={'cell_size_m':1,'origin_xy':[0,0],'cells':[[x,y,0] for x in range(-2,12) for y in range(-2,3)]}
            (maps/'fps-test.mapdata.json').write_text(json.dumps({'map_id':'test-v1','walkable_surface_candidates':grid}))
            m={'id':'test-v1','nav':{'nodes':[{'id':'start','position':[0,0,0]}]},'sites':[{'id':'B','center':[8,0,0],'radius':4}]}
            rows=[]
            for i in range(70):
                obs={'side':'defend' if i<40 else 'attack','phase':'live','round_index':0 if i<40 else 1,
                    'match_tick':i*3,'me':{'alive':True,'grounded':True,'x':0,'y':0,'z':0,'vx':2,'vy':0},
                    'sounds':[{'type':'footstep','direction':'left','distance_band':'near','private_extra':'drop'}] if i==42 else []}
                if i==0:obs['map']=m
                rows.append({'observation':obs,'action':{'move_forward':1.}})
            trace=root/'trace.jsonl';trace.write_text('\n'.join(json.dumps(r) for r in rows))
            with patch.object(probe,'__file__',str(root/'fps/coach/fps_route_probe.py')):result=probe.prepare(trace)
        self.assertEqual(result['status'],'ready');self.assertEqual(len(result['scenarios']),3)
        self.assertEqual(result['speed_mps'],2.)
        noisy=next(s for s in result['scenarios'] if s.get('cues'))
        self.assertEqual(noisy['cues'][2],[{'type':'footstep','direction':'left','distance_band':'near'}])

    def test_map_measurement_keeps_real_baseline_and_explicit_limits(self):
        mapped={'status':'measured','errors':0,'map_id':'nevaio','geometry_sha256':'g','speed_mps':5.,'speed_samples':100,
            'arrived':3,'arrival_steps':1740,'cases':[{'id':'noisy','steps':950,'arrived':True}],'limits':probe.LIMITS}
        development=fps_context.development({'map_navigation':{'baseline':mapped}})
        measured=next(m for m in development['measurements'] if m['id']=='map_navigation:arrival_steps')
        self.assertEqual(measured['baseline'],1740);self.assertEqual(measured['minimum_gain'],2)
        self.assertIn('optional',measured['preserve']);self.assertEqual(measured['limits'],probe.LIMITS)

    def test_navigation_prompt_leads_with_destination_metric_and_bounds_unrelated_history(self):
        measured={'id':'map_navigation:arrival_steps','metric':'map_navigation_arrival_steps',
            'priority_domain':'navigation_recovery','baseline':1740,'minimum_gain':2}
        state={'fps_baseline_evidence':{'measurements':[measured]}}
        original=copy.deepcopy(state)
        with patch.object(hybrid_ml,'enabled',return_value=False),\
             patch.object(fps_code_quality,'evidence',return_value={}),\
             patch.object(map_catalog,'evidence',return_value={}),\
             patch.object(fps_route_learning,'evidence',return_value={'status':'awaiting_map_reference'}),\
             patch.object(fps_context,'feedback',return_value={'reasons':['Last real verdict'],
                 'encounter_entry':{'unused_cases':['x'*60000]}}):
            text=fps_context.evidence(state,'def _act(o): return {}',{'name':'live'})
        packet=json.loads(text.split('\n',1)[1])
        self.assertTrue(text.startswith('FPS FOCUSED NAVIGATION'))
        self.assertLess(text.index('map_navigation:arrival_steps'),2000)
        self.assertEqual(packet['current_evaluation']['measurements'][0]['baseline'],1740)
        self.assertEqual(packet['last_rejection']['reasons'],['Last real verdict'])
        self.assertNotIn('encounter_entry',packet['last_rejection'])
        self.assertLess(len(text),14000);self.assertEqual(state,original)


if __name__=='__main__':unittest.main()
