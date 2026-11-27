import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from coach import fps_tactics,fps_context,prompts,fps_workflow,loop
from coach.omlx import OmlxError
from coach.config import load
from coach.strategies import seed


class HelperPolicy:
    MEM={}
    def init(self,context):self.MEM.clear()
    def build_nav(self,mapping):
        nav=mapping['nav'];return nav['nodes'],{n['id']:n for n in nav['nodes']},nav['edges']
    def pathfind(self,start,end,*args):return [end]


class NavigationRecoveryTests(unittest.TestCase):
    def test_a_verified_caller_repair_can_seed_the_next_independently_validated_job(self):
        before='def _act(o): return {}\n'
        after='def _act(o): return {"move_forward":0.1}\n'
        fixed={'id':'anchor','code':before,'strategy':{'name':'base'}}
        draft={'id':'repair','ready':True,'validation_stage':'offline_experiment','anchor_id':'anchor',
            'code':after,'strategy':{'name':'base'},'behavior_assessment':{'ok':True,
                'gains':['navigation_recovery'],'navigation_retry_comparison':{
                    'gain':True,'compatible':True,'baseline':0,'candidate':2}}}
        self.assertIs(fps_workflow.navigation_repair_base({'draft':draft},fixed,
            lambda *a:(True,'PASS navigation')),draft)

    def test_geometry_only_patch_preserves_outer_search_and_mask_logic(self):
        source='def pathfind(a,b):\n    def _segment_clear(a,b):\n        return True\n    penalty = 1000000\n    return _segment_clear(a,b)\n'
        reply='```python\ndef _segment_clear(a,b):\n    return a == b\n```'
        changed=loop.apply_function_replacements(source,reply,nested_owner='pathfind')
        self.assertIn('    penalty = 1000000\n    return _segment_clear(a,b)',changed)
        namespace={};exec(changed,namespace);self.assertFalse(namespace['pathfind'](1,2))
        with self.assertRaises(OmlxError):loop.apply_function_replacements(source,'```python\ndef pathfind(a,b):\n    return []\n```',nested_owner='pathfind')

    def test_source_finding_survives_unrelated_edits_but_expires_when_its_functions_change(self):
        source='def recover():\n    return 1\ndef navigate():\n    return 2\n'
        row={'agent_sha256':hashlib.sha256(source.encode()).hexdigest(),'status':'verified_source_contract',
             'findings':[{'finding':'A helper/caller timing defect','source_functions':{
                 'recover':fps_context.function_keys(source)['recover']}}]}
        with patch.object(fps_context.Path,'read_text',return_value=json.dumps(row)):
            carried=fps_context.source_review(source.replace('return 2','return 3'))
            self.assertEqual(carried['status'],'matched_function_sources');self.assertEqual(len(carried['findings']),1)
            self.assertEqual(fps_context.source_review(source.replace('return 1','return 4'))['status'],'different_source')

    def test_connector_probe_rejects_nearest_node_across_wall_but_accepts_clear_alternative(self):
        class Reference(HelperPolicy):
            def __init__(self,safe):self.safe=safe
            def pathfind(self,start,end,nodes,*args):
                if len(nodes)==3:return [nodes[0]['position'],nodes[-1]['position']] if self.safe else [n['position'] for n in nodes]
                return [n['position'] for n in nodes[2 if self.safe else 0:]]
        self.assertTrue(all(r['ok'] for r in fps_tactics.navigation_connectors(Reference(True))))
        self.assertTrue(all(not r['ok'] for r in fps_tactics.navigation_connectors(Reference(False))))

    def test_only_validated_navigation_contract_repairs_can_supply_the_next_generation(self):
        fixed={'id':'live','code':'def _act(o):\n    return {}\n','strategy':{'name':'live'}}
        draft={'id':'repair','anchor_id':'live','ready':True,'validation_stage':'offline_experiment',
               'strategy':{'name':'repair'},'code':'def _act(o):\n    return {"yaw_rate":1}\n',
               'behavior_assessment':{'ok':True,'gains':['navigation_recovery']}}
        check=lambda game,code,book:(code==draft['code'],'PASS navigation_view_alignment' if code==draft['code'] else 'FAIL navigation_view_alignment: stale entry')
        state={'draft':draft}
        self.assertIs(fps_workflow.navigation_repair_base(state,fixed,check),draft)
        for override in ({'anchor_id':'other'}, {'strategy':{'default_site':'B'}},
                         {'behavior_assessment':{'ok':False,'gains':['navigation_recovery']}},
                         {'code':'def fight(o):\n    return {"fire":True}\n'}):
            self.assertIsNone(fps_workflow.navigation_repair_base({'draft':{**draft,**override}},fixed,check))
        self.assertIsNone(fps_workflow.navigation_repair_base(state,fixed,lambda *a:(True,'PASS navigation')))
        def upgraded(game,code,book):
            report='FAIL navigation_masked_connectivity: connector'
            if code==fixed['code']:report+='\nFAIL navigation_view_alignment: stale view'
            return False,report
        self.assertIs(fps_workflow.navigation_repair_base(state,fixed,upgraded),draft)

    def test_direct_goal_shortcut_does_not_pass_connectivity_probe(self):
        results=[];fps_tactics.navigation_connectivity(HelperPolicy(),lambda *row:results.append(row))
        self.assertEqual(len(results),1);self.assertEqual(results[0][0],'navigation_masked_connectivity')
        self.assertFalse(results[0][1])

    def test_navigation_failure_is_visible_headroom_without_encounter_lock(self):
        result=fps_context.development({'tactical_fixtures':{'baseline':[
            {'name':'navigation_masked_connectivity','ok':False,'detail':'Masked corridor disconnected'}]}})
        row=result['measurements'][0]
        self.assertEqual(row['baseline'],0);self.assertEqual(row['minimum_gain'],1)
        self.assertEqual(row['priority_domain'],'navigation_recovery')

    def test_navigation_scope_retains_actual_pathfinding_source(self):
        source='def pathfind(*args):\n    return []\ndef fight(*args):\n    return {}\n'
        state={'fps_baseline_evidence':{'measurements':[{'priority_domain':'navigation_recovery'}]}}
        self.assertEqual(fps_context.generation_source(source,state),source)

    def test_navigation_experiment_rejects_combat_changes_before_running_candidate(self):
        source='def pathfind(*args):\n    return []\ndef fight(*args):\n    return {}\n'
        measurements=fps_context.development({'tactical_fixtures':{'baseline':[
            {'name':'navigation_masked_connectivity','ok':False,'detail':'Disconnected route'}]}})['measurements']
        plan={'decision':'implement','function':'pathfind','source_quote':'return []',
              'hypothesis':'Repair the disconnected route without changing combat behavior',
              'rejection_review':'Repair the observed navigation failure',
              'measurement':{'id':measurements[0]['id'],'baseline':0,'expected':1}}
        state={'A':{'code':source,'strategy':seed('fps')},'B':{'code':source,'strategy':seed('fps')},
               'fps_baseline_evidence':{'measurements':measurements}}
        reply='```python\ndef pathfind(*args):\n    return [1]\ndef fight(*args):\n    return {"fire":True}\n```'
        with tempfile.TemporaryDirectory() as directory,patch.object(loop,'STATE',Path(directory)),\
             patch('coach.validation_policy.mode',return_value='strict'),\
             patch.object(loop,'candidate_context',return_value='context'),patch.object(loop,'save_state'),\
             patch.object(loop,'log'),patch.object(loop,'diagnose',return_value=json.dumps(plan)),\
             patch.object(loop,'chat_json',side_effect=AssertionError('Unexpected planning correction in navigation scope test')) as correction,\
             patch.object(loop,'chat_text',return_value=reply),patch.object(loop,'check') as gate,\
             patch('coach.hybrid_ml.enabled',return_value=False):
            result=loop.improve_code(load(),'fps',state,'facts','PASS syntax: ok',force=True,max_attempts=1)
        self.assertEqual(result,(None,None))
        gate.assert_not_called()
        correction.assert_not_called()
        self.assertIn('protected fight',state['repair_feedback'])
        self.assertEqual(state['B']['code'],source)

    def test_repair_view_keeps_entire_helper_and_caller_without_unrelated_combat(self):
        source='def pathfind(*args):\n    return []\ndef fight(*args):\n    return {"fire":True}\ndef _act(obs):\n    route = pathfind(obs)\n    return route\n'
        view=prompts.repair_source(source,'FAIL navigation_masked_connectivity')
        self.assertIn('def pathfind(*args):\n    return []',view)
        self.assertIn('route = pathfind(obs)',view)
        # Small sources may include an adjacent function in caller context;
        # large real sources retain complete dependencies rather than combat.
        self.assertIn('Read-only caller context',view)

    def test_replay_diagnosis_cannot_be_attributed_to_another_source_or_match(self):
        source='def act(o): return {}';row={'match_id':'current','agent_sha256':hashlib.sha256(source.encode()).hexdigest(),
            'status':'verified_replay','failed_movement_routes':756}
        with patch.object(fps_context.Path,'read_text',return_value=json.dumps(row)):
            self.assertEqual(fps_context.navigation_replay(source,{'match_id':'current'})['failed_movement_routes'],756)
            self.assertEqual(fps_context.navigation_replay(source+'\n',{'match_id':'current'})['status'],'different_source_or_match')
            self.assertEqual(fps_context.navigation_replay(source,{'match_id':'other'})['status'],'different_source_or_match')


if __name__=='__main__':unittest.main()
