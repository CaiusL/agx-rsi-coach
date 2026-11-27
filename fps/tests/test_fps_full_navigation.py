import copy
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from coach import fps_full_navigation as nav
from coach import fps_navigation_experiment as experiment


def fixture():
    return {'id':'test','nav':{'nodes':[{'id':name,'position':pos} for name,pos in
            [('ts',[0,0,0]),('ct',[20,20,0]),('A',[20,0,0]),('B',[0,20,0]),('mid',[10,10,0])]],
        'edges':[{'from':a,'to':b,'kind':'walk'} for a,b in [('ts','mid'),('ct','mid'),('A','mid'),('B','mid')]]},
        'sites':[{'id':'A','center':[20,0,0],'radius':4},{'id':'B','center':[0,20,0],'radius':4}],
        'spawns':{'T':[{'position':[0,0,0],'yaw':0}],'CT':[{'position':[20,20,0],'yaw':math.pi}]}}


class FullNavigationTests(unittest.TestCase):
    def test_setup_distinguishes_a_settled_position_from_the_reviewed_watch(self):
        from coach.fps_ct_hold_baseline import describe_miss

        def spawn(**pose):
            return SimpleNamespace(**pose, vx=0., vy=0., vz=0., pitch=0., grounded=True,
                                   crouch=False, movement_mode='ground', ladder_id=None)

        world = SimpleNamespace(map=fixture(), physics=None,
                                mv=SimpleNamespace(PlayerState=spawn, max_speed=lambda _: 5.),
                                advance=lambda *_args, **_kwargs: None,
                                mover=SimpleNamespace(step=lambda *_args, **_kwargs: None),
                                geometry=SimpleNamespace(raycast=lambda *_: (False, 1.)))
        setup = nav.scenarios(world.map)[6]
        at_hold = tuple(setup['goal'])
        watch = (at_hold[0] + 5., at_hold[1], at_hold[2])
        setup = nav.ct_setup_case({**setup, 'start': at_hold, 'yaw': math.pi / 2,
                                   'max_setup_seconds': 1.2}, (at_hold, watch))
        passive = SimpleNamespace(act=lambda _: {})

        miss = nav.run_case(world, setup, passive)
        self.assertFalse(miss['arrived'])
        self.assertIsNone(miss['route_arrival_s'])
        self.assertEqual(miss['first_near_goal_s'], .05)
        self.assertEqual(miss['hold_readiness'], {'settled_position_s': 1., 'final_yaw_error_deg': 90.,
                                                 'final_watch_ray_clear': True})
        self.assertIn('watch not ready', describe_miss({'first_in_hold_area_s': .05, 'max_setup_s': 1.2,
                                                        'hold_readiness': miss['hold_readiness']}))
        on_target = nav.run_case(world, {**setup, 'yaw': 0.}, passive)
        self.assertTrue(on_target['arrived'])
        self.assertEqual(on_target['route_arrival_s'], 1.)

    def test_objective_work_requires_plant_volume_or_clear_stationary_defuse(self):
        state=SimpleNamespace(x=0.,y=0.,z=0.,vx=0.,vy=0.,grounded=True,crouch=False)
        world=SimpleNamespace(map={'plant_zones':{'A':{'min_z':-.2,'max_z':.2,
            'polygon':[[-1,-1],[1,-1],[1,1],[-1,1]]}}},geometry=SimpleNamespace(raycast=lambda a,b:(True,.5,None,None)))
        case={'mode':'plant','target':'A','goal':[0,0,0]}
        self.assertTrue(nav.objective_ready(world,state,case,0))
        state.z=-1;self.assertFalse(nav.objective_ready(world,state,case,0));state.z=0
        case['mode']='retake';self.assertFalse(nav.objective_ready(world,state,case,0))
        world.geometry.raycast=lambda a,b:(False,1,None,None)
        self.assertTrue(nav.objective_ready(world,state,case,0))
        state.vx=.2;self.assertFalse(nav.objective_ready(world,state,case,0))

    def test_missing_simulator_is_advisory_and_starts_no_worker(self):
        with patch.object(nav,'evidence',return_value={'status':'pending'}),\
             patch.object(nav,'identity',side_effect=FileNotFoundError('not installed')),\
             patch.object(nav.subprocess,'run') as run:
            self.assertEqual(nav.ensure('source',{})['status'],'unavailable')
            run.assert_not_called()

    def test_ab_cases_reload_the_actual_requested_book_without_bytecode_reuse(self):
        loaded=[];m=fixture()
        def exercise(world,case,policy,**kwargs):
            loaded.append((case['target'],policy._comparison_strategy.STRATEGY['default_site']))
            return {**{k:v for k,v in case.items() if k!='waypoints'},'status':'measured','arrived':True,'prompt_completion':True}
        with tempfile.TemporaryDirectory() as directory,patch.object(nav,'folder',return_value=Path(directory)/'results'),\
             patch.object(nav.maps,'maps',return_value=[{'map':m,'map_sha256':'map'}]),\
             patch.object(nav.env,'World',return_value=SimpleNamespace(map=m)),\
             patch.object(nav.sim,'manifest',return_value='engine'),patch.object(nav,'run_case',side_effect=exercise):
            nav.measure('from strategy import STRATEGY\ndef init(c):pass\ndef act(o):return {}',{'name':'test'})
        self.assertEqual(len(loaded),12)
        self.assertTrue(all(expected==actual for expected,actual in loaded),loaded)

    def test_partial_run_uses_isolated_output_and_never_overwrites_full_suite(self):
        m=fixture();selected=nav.scenarios(m)[0]['id'];loaded=[]
        def exercise(world,case,policy,**kwargs):
            loaded.append(case['id'])
            return {**{k:v for k,v in case.items() if k!='waypoints'},'status':'measured','arrived':True,'prompt_completion':True}
        with tempfile.TemporaryDirectory() as directory,patch.object(nav,'folder',return_value=Path(directory)/'canonical'),\
             patch.object(nav.maps,'maps',return_value=[{'map':m,'map_sha256':'map'}]),\
             patch.object(nav.env,'World',return_value=SimpleNamespace(map=m)),\
             patch.object(nav.sim,'manifest',return_value='engine'),patch.object(nav,'run_case',side_effect=exercise):
            source='from strategy import STRATEGY\ndef init(c):pass\ndef act(o):return {}'
            with self.assertRaisesRegex(ValueError,'isolated'):nav.measure(source,{},case_ids=[selected])
            result=nav.measure(source,{},case_ids=[selected],output_dir=Path(directory)/'experiment')
            self.assertEqual(loaded,[selected]);self.assertEqual(result['case_count'],1)
            self.assertFalse(result['selection']['complete_suite'])
            self.assertTrue((Path(directory)/'experiment/agent.json').exists())
            self.assertFalse((Path(directory)/'canonical').exists())
            with self.assertRaisesRegex(ValueError,'Unknown public map'):nav.measure(source,{},map_ids=['typo'],output_dir=directory)

    def test_helper_and_geometry_asset_changes_invalidate_source_identical_evidence(self):
        from coach import bundle
        with patch.object(nav.maps,'maps',return_value=[]),patch.object(nav.sim,'manifest',return_value='engine'),\
             patch.object(bundle,'fps_assets',side_effect=[{'navigation.py':b'first'},{'navigation.py':b'second'}]):
            before=nav.identity('source',{});after=nav.identity('source',{})
        self.assertEqual(before['source_sha256'],after['source_sha256'])
        self.assertNotEqual(before['packaged_assets_sha256'],after['packaged_assets_sha256'])

    def test_every_side_gets_spawn_both_rotations_and_mid_routes(self):
        cases=nav.scenarios(fixture())
        self.assertEqual(len(cases),12)
        for side in ('T','CT'):
            rows=[c for c in cases if c['side']==side]
            self.assertEqual({(r['origin'],r['target']) for r in rows},
                             {('spawn','A'),('spawn','B'),('A','B'),('B','A'),('mid','A'),('mid','B')})
            self.assertTrue(all(c['waypoints'] and c['graph_distance_m']>0 for c in rows))
        self.assertEqual(cases[0]['mode'],'plant');self.assertEqual(cases[6]['mode'],'setup')
        self.assertEqual(cases[8]['mode'],'retake')

    def test_mid_uses_published_coordinate_transform_and_no_invented_center(self):
        m=fixture();m['nav']['nodes']=[r for r in m['nav']['nodes'] if r['id']!='mid']
        m['labels']=[{'text':'MID','x':-100,'z':80}]
        m['collision']=[{'basis':[[0,0,-1],[1,0,0],[0,1,0]],'offset':[100,100,20]}]
        nodes,_=nav.graph(m)
        position,basis=nav.mid_position(m,nodes)
        self.assertEqual(position,[20,0,0]);self.assertIn('public_render',basis)
        m.pop('labels');self.assertEqual(nav.mid_position(m,nodes)[0],None)
        self.assertEqual(len([c for c in nav.scenarios(m) if c['origin']=='mid' and not c['waypoints']]),4)

    def test_directed_graph_and_ladder_exclusions_are_not_silently_bypassed(self):
        nodes={'a':[0,0,0],'b':[5,0,0]};adj={'a':[('b',5)],'b':[]}
        self.assertTrue(nav.route(nodes,adj,nodes['a'],nodes['b'])[0])
        self.assertEqual(nav.route(nodes,adj,nodes['b'],nodes['a']),( [],None))

    def test_eventual_arrival_after_long_idle_is_not_prompt_completion(self):
        case=nav.scenarios(fixture())[0];motion=nav.Motion(case['start'])
        state=SimpleNamespace(x=0,y=0,z=0)
        for index in range(200):motion.step(state,{'yaw_rate':1},index)
        result=nav.outcome(case,35,True,motion,12,case['goal'])
        self.assertTrue(result['arrived']);self.assertFalse(result['prompt_completion'])
        self.assertEqual(result['issues'],['over_time_allowance','prolonged_dwell'])
        self.assertAlmostEqual(result['longest_dwell_s'],10)
        self.assertEqual(result['blocked_motion_s'],0)  # zero commands cannot hide the idle

    def test_legitimate_stationary_objective_work_is_not_a_navigation_stall(self):
        motion=nav.Motion([0,0,0]);state=SimpleNamespace(x=0,y=0,z=0)
        for index in range(120):motion.step(state,{},index,objective_work=True)
        self.assertEqual(motion.max_dwell,0)

    def test_reaching_bomb_without_holding_defuse_never_finishes(self):
        class World:
            map=fixture()
            mv=SimpleNamespace(max_speed=lambda weapon:5.,PlayerState=lambda **kw:SimpleNamespace(
                **{'vx':0.,'vy':0.,'vz':0.,'pitch':0.,'grounded':True,'crouch':False,'movement_mode':'walk','ladder_id':None,**kw}))
            physics=None
            def advance(self,state,index,speed,decisions=1):return state
            def step(self,state,action,speed,physics,tick,objective_locked=False):
                state.vx=0.;state.vy=0.
            @property
            def mover(self):return self
        case=nav.scenarios(fixture())[8];case['start']=list(case['goal']);case['waypoints']=[case['start'],case['goal']]
        observations=[]
        def act(obs):observations.append(copy.deepcopy(obs));return {}
        policy=SimpleNamespace(act=act)
        result=nav.run_case(World(),case,policy)
        self.assertFalse(result['arrived']);self.assertEqual(result['objective_work_s'],0)
        self.assertEqual(result['elapsed_s'],40)
        self.assertIsNone(result.get('error'))
        self.assertEqual([o['bomb']['state'] for o in observations[:2]],['held','planted'])
        self.assertEqual(result['rotation_memory'],'setup_then_other_site_planted')
        self.assertTrue(result['route_arrived'])
        self.assertFalse(result['objective_completed'])

    def test_full_public_map_is_delivered_once_without_simulator_internals(self):
        class World:
            map={**fixture(),'boxes':[{'x':4,'y':5,'z':0,'w':1,'d':1,'h':3}],
                 'ramps':[{'id':'public-ramp'}],'collision':[{'positions':{'path':'public.f32','sha256':'hash'}}],
                 'bot_waypoints':{'mid':[10,10,0]},'render':{'presentation':'not in own observations'}}
            hidden_geometry=object()
            mv=SimpleNamespace(max_speed=lambda weapon:5.,PlayerState=lambda **kw:SimpleNamespace(
                **{'vx':0.,'vy':0.,'vz':0.,'pitch':0.,'grounded':True,'crouch':False,'movement_mode':'walk','ladder_id':None,**kw}))
            physics=None
            def advance(self,state,index,speed,decisions=1):return state
            def step(self,state,action,speed,physics,tick,objective_locked=False):pass
            @property
            def mover(self):return self
        observations=[];world=World();case=nav.scenarios(world.map)[6]
        def act(obs):
            observations.append(copy.deepcopy(obs))
            if 'map' in obs:obs['map']['boxes'].clear()
            return {}
        nav.run_case(world,case,SimpleNamespace(act=act))
        first=observations[0]['map']
        self.assertEqual(first,{k:v for k,v in world.map.items() if k!='render'})
        self.assertEqual(first['collision'][0]['positions']['path'],'public.f32')
        self.assertNotIn('hidden_geometry',first)
        self.assertNotIn('render',first)
        self.assertTrue(all('map' not in obs for obs in observations[1:]))
        self.assertTrue(world.map['boxes'])  # policy mutation cannot change the referee

    def test_pair_comparison_keeps_lost_routes_and_objectives_distinct(self):
        cases=nav.scenarios(fixture())[:2]
        def result(rows,source):
            return {'version':2,'engine_archive_sha256':'engine','evaluator_sha256':'evaluator',
                    'maps':{'test':'map'},'controller':'agent_act','source_sha256':source,'cases':rows}
        old=[{**case,'arrived':True,'route_arrived':True,'objective_completed':True,
              'prompt_completion':True,'elapsed_s':10,'blocked_motion_s':1,'travel_m':20} for case in cases]
        new=copy.deepcopy(old);new[0].update(arrived=False,route_arrived=False,objective_completed=False,prompt_completion=False)
        new[1].update(elapsed_s=8,blocked_motion_s=.5)
        comparison=nav.compare_reports(result(old,'baseline'),result(new,'candidate'))
        self.assertTrue(comparison['compatible']);self.assertFalse(comparison['may_promote'])
        self.assertEqual(comparison['arrival_change'],-1)
        self.assertEqual(comparison['lost_cases'],[cases[0]['id']])
        self.assertEqual(comparison['lost_route_arrivals'],[cases[0]['id']])
        self.assertEqual(comparison['common_completion_seconds_saved'],2)
        self.assertEqual(comparison['by_map'][0]['candidate']['objective_completions'],1)
        wrong=copy.deepcopy(new);wrong[1]['start']=[1,2,3]
        self.assertFalse(nav.compare_reports(result(old,'baseline'),result(wrong,'candidate'))['compatible'])
        wrong_report=result(new,'candidate');wrong_report['evaluator_sha256']='different'
        self.assertFalse(nav.compare_reports(result(old,'baseline'),wrong_report)['compatible'])

    def test_experiment_reuses_only_identity_matched_baseline_and_candidate_reports(self):
        case=nav.scenarios(fixture())[0];asset={'revision':1};ran=[]
        def identity(source,book):
            return {'version':2,'engine_archive_sha256':'engine','evaluator_sha256':'evaluator',
                    'maps':{'test':'map'},'source_sha256':source,'packaged_assets_sha256':dict(asset)}
        def measure(source,book,**kwargs):
            from coach.public_match_data import save
            ran.append(source)
            result={**identity(source,book),'status':'measured','controller':'agent_act',
                    'cases':[{**case,'arrived':True,'prompt_completion':True}],'case_count':1}
            save(Path(kwargs['output_dir'])/'agent.json',result)
            return result
        with tempfile.TemporaryDirectory() as directory,patch.object(nav,'identity',side_effect=identity),\
             patch.object(nav,'measure',side_effect=measure),patch('builtins.print'):
            experiment.run('base','candidate',{},directory,reuse=True)
            experiment.run('base','candidate',{},directory,reuse=True)
            self.assertEqual(ran,['base','candidate'])
            experiment.run('base','changed',{},directory,reuse=True)
            self.assertEqual(ran,['base','candidate','changed'])
            asset['revision']=2
            experiment.run('base','changed',{},directory,reuse=True)
            self.assertEqual(ran,['base','candidate','changed','base','changed'])


if __name__=='__main__':unittest.main()
