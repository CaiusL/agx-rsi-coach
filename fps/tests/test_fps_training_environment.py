import json
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
import numpy as np

from coach import fps_context, fps_entry_risk, fps_entry_sim, fps_nav_env, fps_route_learning, gate_fps, hybrid_ml, sim_env
from unittest.mock import patch
from coach.fps_interactions import Utilities
from coach.fps_training_geometry import Cover, body_overlap, flash_exposure, smoke_blocks


def world(root,cells,contours=()):
    path=root/'fps-reference.mapdata.json'
    path.write_text(json.dumps({'walkable_surface_candidates':{'cells':cells,'cell_size_m':1.,'origin_xy':[0.,0.]},
        'wall_cover_contours':list(contours)}))
    return fps_nav_env.MapWorld(path)


class TrainingGeometryTests(unittest.TestCase):
    def test_training_counters_do_not_restart_full_planning_but_environment_changes_do(self):
        report={'status':'validated_advisory','model_sha256':'risk','matches':23,
            'kit_learning':{'generation':1,'environment_version':2,'world_identity':'layered'}}
        with patch.object(hybrid_ml,'report',return_value=report):
            before=hybrid_ml.planning_version('fps');report['kit_learning']['generation']=2
            self.assertEqual(before,hybrid_ml.planning_version('fps'))
            report['kit_learning']['world_identity']='new-reference-physics'
            self.assertNotEqual(before,hybrid_ml.planning_version('fps'))

    def test_user_can_plan_utility_alongside_navigation_but_contract_repairs_remain_first(self):
        request={'active':True,'allow_utility_entry':True}
        measurements=[{'id':'route','metric':'navigation_arrival_steps'},
                      {'id':'utility','metric':'protected_entries','priority_domain':'encounter_entry'}]
        state={'fps_baseline_evidence':{'measurements':measurements}}
        with patch.object(fps_route_learning,'navigation_focus',return_value=request), \
             patch.object(fps_route_learning,'assess_probe_coverage',return_value={}):
            fps_route_learning.prioritize(state)
            self.assertEqual(state['fps_navigation_request']['mode'],'navigation_and_utility_entry')
            self.assertTrue(all('priority_domain' not in r for r in measurements))
            state['phase']='play_B';state['B']={'last':{'match_id':'current'}}
            request['utility_entry_match_id']='current'
            fps_route_learning.prioritize(state)
            self.assertEqual(measurements[1]['priority_domain'],'utility_entry')
            measurements.append({'id':'mapped','metric':'map_navigation_arrival_steps',
                'geometry_sha256':'g','cases':[{'id':'unreachable'}]})
            coverage={'status':'unsupported_ground_layer','geometry_sha256':'g',
                'cases':[{'id':'unreachable','ground_component_reaches_goal':False}]}
            with patch.object(fps_route_learning,'assess_probe_coverage',return_value=coverage):
                fps_route_learning.prioritize(state)
            self.assertEqual(state['fps_navigation_request']['mode'],'utility_entry')
            self.assertEqual([m['id'] for m in measurements],['route','utility'])
            measurements.append({'id':'contract','metric':'navigation_view_alignment'})
            fps_route_learning.prioritize(state)
            self.assertEqual(measurements[-1]['priority_domain'],'navigation_recovery')

    def test_stacked_floors_do_not_merge_or_create_an_upward_teleport(self):
        with tempfile.TemporaryDirectory() as folder:
            w=world(Path(folder),[[x,0,z] for x in range(3) for z in (0.,3.)])
            self.assertEqual(len(w.free),6);self.assertEqual(w.coverage['stacked_xy_cells'],3)
            self.assertNotIn((0,0,0.),w.distances((2,0,3.)))
            d=fps_nav_env.LayeredDuel(w,[(0,0,0.),(2,0,3.)])
            d.step([fps_nav_env.ACTIONS[1],fps_nav_env.ACTIONS[0]])
            self.assertEqual(d.positions[0][2],0.)

    def test_height_steps_are_directed_and_reverse_search_respects_drop(self):
        with tempfile.TemporaryDirectory() as folder:
            w=world(Path(folder),[[0,0,0.],[1,0,.9]])
            self.assertNotIn((1,0,.9),w.adjacency[(0,0,0.)])
            self.assertIn((0,0,0.),w.adjacency[(1,0,.9)])
            self.assertNotIn((0,0,0.),w.distances((1,0,.9)))

    def test_capsule_sweep_blocks_a_thin_wall_and_respects_cover_height(self):
        cover=Cover([{'polygon_xy':[[1.,0.],[1.05,0.],[1.05,2.],[1.,2.]],'height_range_m':[0.,1.2]}])
        self.assertFalse(cover.sweep((.5,1.,0.),(1.5,1.,0.)))
        self.assertTrue(cover.sweep((.5,1.,2.),(1.5,1.,2.)))
        self.assertFalse(cover.visible((0.,1.,.8),(2.,1.,.8)))
        self.assertTrue(cover.visible((0.,1.,1.8),(2.,1.,1.8)))

    def test_body_collision_blocks_swaps_but_separate_floors_do_not_collide(self):
        with tempfile.TemporaryDirectory() as folder:
            w=world(Path(folder),[[x,y,0.] for x in range(4) for y in range(3)])
            d=fps_nav_env.LayeredDuel(w,[(0,1,0.),(1,1,0.)],speed=20.,yaws=[0.,math.pi])
            before=list(d.positions);d.step([fps_nav_env.ACTIONS[1],fps_nav_env.ACTIONS[1]])
            self.assertEqual(d.positions,before);self.assertEqual(d.last_collisions,['body','body'])
        self.assertTrue(body_overlap((0.,0.,1.2),(0.,0.,0.),height=1.05))
        self.assertFalse(body_overlap((0.,0.,3.),(0.,0.,0.),height=1.05))

    def test_hidden_actor_cannot_change_features_or_legal_action_mask(self):
        with tempfile.TemporaryDirectory() as folder:
            w=world(Path(folder),[[x,y,0.] for x in range(5) for y in range(5)])
            d=fps_nav_env.LayeredDuel(w,[(2,2,0.),(1,2,0.)],yaws=[0.,0.]);goal=(4,4,0.)
            self.assertFalse(d.visible())
            before=fps_nav_env.features(w,d,goal,False,0);mask=fps_nav_env.mask(w,d,goal)
            d.positions[1]=(1.1,2.5,0.)
            np.testing.assert_array_equal(before,fps_nav_env.features(w,d,goal,False,0))
            np.testing.assert_array_equal(mask,fps_nav_env.mask(w,d,goal))


class UtilityAndCombatTests(unittest.TestCase):
    def test_user_requested_utility_prototype_binds_a_real_function_without_inventing_a_quote(self):
        self.enterContext(patch('coach.validation_policy.mode',return_value='strict'))
        source='def _act(o):\n    return {}\n'
        plan={'decision':'implement','function':'_act','source_quote':'There is no throwable branch yet.',
            'rejection_review':'Test the missing utility behavior privately.',
            'measurement':{'id':'utility','baseline':0,'expected':1}}
        rows=[{'id':'utility','baseline':0,'direction':'increase','minimum_gain':1,'priority_domain':'utility_entry'}]
        self.assertEqual(fps_context.validate_plan(plan,source,rows),'implement')
        self.assertNotIn('source_quote',plan)
        self.assertEqual(plan['source_reference_status'],'prototype_function_only')
        self.assertEqual(len(plan['source_function_sha256']),64)
        with self.assertRaises(Exception):fps_context.validate_plan({**plan,'function':'invented'},source,rows)

    def test_a_plan_can_quote_a_unique_direct_helper_without_changing_its_edit_target(self):
        self.enterContext(patch('coach.validation_policy.mode',return_value='strict'))
        source='def buy(o):\n    return "armor"\ndef _act(o):\n    item = buy(o)\n    return {}\n'
        plan={'decision':'implement','function':'_act','source_quote':'return "armor"',
            'rejection_review':'Prototype missing utility behavior at this caller.',
            'measurement':{'id':'utility','baseline':0,'expected':1}}
        rows=[{'id':'utility','baseline':0,'direction':'increase','minimum_gain':1}]
        self.assertEqual(fps_context.validate_plan(plan,source,rows),'implement')
        self.assertEqual(plan['function'],'_act');self.assertEqual(plan['source_quote_function'],'buy')
        with self.assertRaises(Exception):
            fps_context.validate_plan({**plan,'function':'buy','source_quote':'item = buy(o)'},source,rows)

    def test_current_canonical_utility_fields_are_legal_and_aliases_are_rejected(self):
        self.assertIsNone(gate_fps.action_error({'throw':'flashbang','throw_state':'prime','throw_mode':'lob','walk':True,'weapon_slot':2}))
        for action in ({'throw':'flash'},{'throw_state':'explode'},{'throw_mode':'fast'},{'walk':1}):
            self.assertIsNotNone(gate_fps.action_error(action))

    def test_throw_needs_inventory_prime_and_a_later_release(self):
        utility=Utilities();inventory={'flashbang':1};pose=(0.,0.,0.)
        utility.command({'throw':'flashbang','throw_state':'release'},0.,pose,0.,0.,inventory)
        self.assertEqual(utility.counts['released'],0)
        utility.command({'throw':'flashbang','throw_state':'prime'},0.,pose,0.,0.,inventory)
        self.assertEqual(len(utility.projectiles),0)
        utility.command({'throw':'flashbang','throw_state':'release'},0.,pose,0.,0.,inventory)
        self.assertEqual(utility.counts['released'],0)
        utility.command({'throw':'flashbang','throw_state':'release'},.05,pose,0.,0.,inventory)
        self.assertEqual(utility.counts['released'],1);self.assertEqual(inventory['flashbang'],0)
        for i in range(1,40):utility.advance(i*.05)
        self.assertEqual(len(utility.flashes),1)

    def test_smoke_blocks_both_sides_after_bloom_and_not_before(self):
        utility=Utilities();utility.smokes=[{'position':[0.,0.,1.],'at':2.,'until':20.}]
        a,b=(-5.,0.,1.),(5.,0.,1.)
        self.assertFalse(utility.obscured(a,b,1.9))
        self.assertTrue(utility.obscured(a,b,2.7));self.assertTrue(utility.obscured(b,a,2.7))

    def test_smoke_can_land_on_cover_instead_of_getting_stuck_airborne(self):
        cover=Cover([{'polygon_xy':[[1.,-2.],[4.,-2.],[4.,2.],[1.,2.]],'height_range_m':[0.,1.]}])
        utility=Utilities(cover);utility.projectiles=[{'kind':'smokegrenade','position':[2.,0.,2.],
            'velocity':[0.,0.,0.],'detonate_at':2.,'settled':False}]
        for i in range(1,121):utility.advance(i*.05)
        self.assertEqual(utility.counts['detonated'],1)
        self.assertAlmostEqual(utility.smokes[0]['position'][2],1.05)

    def test_flash_effect_uses_height_cover_distance_and_facing(self):
        eye=(0.,0.,1.62);flash=(5.,0.,1.62)
        self.assertGreater(flash_exposure(eye,0.,flash),flash_exposure(eye,math.pi,flash)*5)
        self.assertEqual(flash_exposure(eye,0.,(40.,0.,1.62)),0.)
        wall=Cover([{'polygon_xy':[[2.,-2.],[3.,-2.],[3.,2.],[2.,2.]],'height_range_m':[0.,4.]}])
        self.assertEqual(flash_exposure(eye,0.,flash,wall),0.)
        utility=Utilities();utility.flashes=[{'position':list(flash),'at':1.}]
        duration=utility.pending_blindness(eye,0.,1.)
        self.assertGreater(duration,0.);self.assertEqual(utility.pending_blindness(eye,0.,1.05),0.)

    def test_throw_spam_or_hiding_alone_cannot_earn_a_protected_entry(self):
        agent=SimpleNamespace(init=lambda _:None,act=lambda o:{'throw':'flashbang','throw_state':'release'})
        audit=fps_entry_sim.audit(agent)
        self.assertEqual(audit['protected_entries'],0);self.assertEqual(audit['arrivals'],0)
        self.assertTrue(any(r['rejected_requests'] for r in audit['cases']))
        compared=fps_entry_sim.compare(audit,audit)
        self.assertFalse(compared['gain'])

    def test_a_released_bloomed_smoke_can_protect_real_entry_progress_in_the_reference(self):
        # Test-only controller demonstrates reachable measurement headroom;
        # it is never installed in a submitted game agent.
        class Reference:
            def init(self,_):self.count=0;self.wait=False;self.round=None
            def act(self,o):
                if o.get('map'):self.template=[list(n['position']) for n in o['map']['nav']['nodes']]
                if self.round!=o['round_index']:
                    self.round=o['round_index'];self.count=0;self.wait=False;self.release_tick=None;self.primed=False;self.route=None
                if o['phase']=='buy':
                    if 'smokegrenade' not in o['me']['throwable_kinds'] and o['me']['cash']>=300:return {'buy':'smokegrenade'}
                    return {}
                self.count+=1;owned='smokegrenade' in o['me']['throwable_kinds']
                if self.route is None:self.route=[p[:] for p in self.template[1:]]
                if owned and self.release_tick is None:
                    if o['me']['pitch']<.55:return {'pitch_rate':1.}
                    if not self.primed:self.primed=True;return {'throw':'smokegrenade','throw_state':'prime','throw_mode':'lob'}
                    self.release_tick=o['match_tick'];return {'throw':'smokegrenade','throw_state':'release','throw_mode':'lob'}
                if self.release_tick is not None and o['match_tick']-self.release_tick<210:return {}
                me=o['me'];pos=[me['x'],me['y'],me['z']]
                while len(self.route)>1 and math.dist(pos,self.route[0])<.4:self.route.pop(0)
                if len(self.route)==1 and math.dist(pos,self.route[0])<2.4:return {'use':'plant' if o['side']=='attack' else 'defuse'}
                dx,dy=self.route[0][0]-me['x'],self.route[0][1]-me['y'];error=math.atan2(math.sin(math.atan2(-dy,dx)-me['yaw']),math.cos(math.atan2(-dy,dx)-me['yaw']))
                return {'yaw_rate':max(-1.,min(1.,error/.15)),'move_forward':1. if abs(error)<.25 else 0.}
        result=fps_entry_sim.audit(Reference())
        self.assertGreater(result['protected_entries'],0)
        self.assertEqual(result['runtime_errors'],0)
        self.assertTrue(all(r.get('round_reset',{}).get('protected_entry') for r in result['cases'] if r['protected_entry']))

    def test_movement_spread_ammo_blindness_and_height_are_observed_without_hidden_targets(self):
        w=sim_env.world(7,8,{'dt':.05,'yaw':3.,'pitch':2.})
        w['family'][:]=6
        state={'speed':np.full(8,5.),'ammo':np.zeros(8),'punch_yaw':np.zeros(8),'punch_pitch':np.zeros(8)}
        x,c=sim_env.observe(w,np.zeros(8),np.zeros(8),np.full(8,-100),0,state)
        self.assertTrue((x[:,0]==0).all());self.assertTrue((x[:,14]==1).all());self.assertTrue((x[:,13]==0).all())
        self.assertTrue((x[:,16]==0).all());self.assertFalse(c['ready'].any())
        self.assertFalse(sim_env.teacher(w,c)[:,2].any())
        self.assertTrue(np.all(c['spread']>w['weapon']['spread']))

    def test_danger_areas_keep_height_role_and_exposure_denominators(self):
        events=[{'type':'round_start','round_index':0,'attack_team':0},
            {'type':'hit','target':0,'player':5,'round_index':0,'match_tick':6},
            {'type':'kill','target':0,'round_index':0,'match_tick':9}]
        audit=fps_entry_risk.PeekAudit(events,'map',0)
        def frame(t,alive=True):return {'round_index':0,'match_tick':t,'phase':'live','players':[
            {'seat':0,'x':2.,'y':2.,'z':3.,'yaw':0.,'alive':alive},
            {'seat':5,'x':-5.,'y':2.,'z':3.,'yaw':0.,'alive':True}]}
        old=frame(0)
        for t in (3,6,9):new=frame(t,t<9);audit.step(new,old);old=new
        result=audit.summary();row=result['areas'][0]
        self.assertEqual(row['side'],'T');self.assertEqual(row['deaths'],1)
        self.assertEqual(row['incoming_behind_view'],1);self.assertGreater(row['alive_exposure_seconds'],0.)
        self.assertEqual(row['confidence'],'limited');self.assertGreater(row['center'][2],3.)


if __name__=='__main__':unittest.main()
