import hashlib
import json
import unittest
from unittest.mock import patch

from coach import fps_context,hybrid_ml
from coach.omlx import OmlxError,_parse_json
from coach.prompts import behavior_messages
from coach.prompts import FPS_CODE_CARD,_FPS_BASELINE
from coach import loop
from coach.config import load


class ContextTests(unittest.TestCase):
    def test_utility_edit_uses_the_exact_prototype_and_its_own_effect_measurement(self):
        code=('MEM = {}\n'
              'def classify(x):\n    return x > 0\n'
              'def large_route(x):\n    return "unrelated path details"\n'
              'def inventory(snapshot):\n    return snapshot.get("throwables", [])\n'
              'def buy(obs):\n    return None\n'
              'def reset_round():\n    MEM.clear()\n'
              'def act(obs):\n    return large_route(0)\n')
        plan={'function':'act','change':'Use classify for the measured job',
              'measurement':{'id':'utility:protected_entries','baseline':0,'expected':1}}
        messages=behavior_messages({'utility':'flashbang'},code,'measured assertions','passed',json.dumps(plan))
        system,request=[m['content'] for m in messages]
        self.assertIn('same-source effect-disabled control',system)
        self.assertIn('replay actions remain identical',system)
        self.assertNotIn('select a different',system)
        self.assertIn(hashlib.sha256(code.encode()).hexdigest(),request)
        current=request.split('Current candidate:',1)[1]
        self.assertIn('large_route(x)',current)
        self.assertNotIn('unrelated path details',current)
        for body in ('return x > 0','return snapshot.get("throwables", [])',
                     'MEM.clear()','def buy(obs):','def act(obs):'):
            self.assertIn(body,current)
        changed=code.replace('return large_route(0)','return large_route(1)')
        repaired=behavior_messages({},changed,'case outcomes','passed',json.dumps(plan))[1]['content']
        self.assertIn(hashlib.sha256(changed.encode()).hexdigest(),repaired)
        self.assertIn('return large_route(1)',repaired)

    def test_prompt_does_not_invent_reverse_navigation_edges(self):
        self.assertIn("ONLY for kind='walk'",FPS_CODE_CARD)
        self.assertNotIn('Reverse only walk/crouch/jump',FPS_CODE_CARD)
        self.assertNotIn("e.kind==='walk'||e.kind==='crouch'",_FPS_BASELINE)
        self.assertIn('2*held.aim_punch.yaw/pitch',FPS_CODE_CARD)
        self.assertNotIn('compensates 2*held.recoil_yaw/pitch',FPS_CODE_CARD)
        self.assertIn('crouch bool',FPS_CODE_CARD)

    def test_attempt_memory_tracks_actual_function_changes_instead_of_book_name(self):
        before='def build_nav(m):return 1\ndef act(o):return {}\n'
        after='def build_nav(m):return 2\ndef act(o):return {}\n'
        self.assertEqual(fps_context.changed_functions(before,after),['build_nav'])
        self.assertEqual(fps_context.changed_functions(before,'# comment\n'+before),[])

    def test_diagnosis_has_its_own_output_contract(self):
        answer=json.dumps({'comparison':'12 kills versus 16 deaths','change':'Inspect fight',
                           'hypothesis':'unproven','evidence':['recorded facts'],'plan':['test'],'uncertainty':'not causal'})
        with patch.object(loop,'chat_text',return_value=answer) as model:
            loop.diagnose(load(),'fps',[{'role':'system','content':'write Python'},
                {'role':'user','content':'Current source and later-stage implementation task'}])
        system=model.call_args.args[2][0]['content']
        self.assertIn('DIAGNOSIS STAGE ONLY',system)
        self.assertIn('exactly ONE JSON object',system)
        self.assertNotIn('REFERENCE: published',system)

    def test_current_facts_and_rejection_memory_survive_without_old_blob(self):
        code='def act(o):\n    return {"fire": True}\n';book={'name':'live','buy_style':'full_rifle'}
        state={'_candidate_focus':{'match_id':'match','training':{'status':'verified','source_hash':'old-bundle'},
            'public_analysis':{'map':{'id':'dust2-cs2-v54','navigation_contract':{'compatibility_boxes':0,'validated':False},
                'bot_waypoints':{'attackRoutes':{'A_long':['long','A']}}}},
            'recording':{'facts':{'our_kills':12,'our_deaths':16,'our_shots':92,'large_unused_payload':'x'*100000}}},
            '_played_focus':{'strategy':{'name':'older-played'}},
            'behavior_feedback':'FAIL offline_experiment: '+json.dumps({'reasons':['No measured gain'],'changed_actions':10}),
            'fps_experiments':[{'name':'retry','accepted':False,'hypothesis':'Already tried','reasons':['No gain']}]}
        navigation={'status':'verified_replay','match_id':'match','counts':{'near_elevated_waypoint_calls':12}}
        with patch.object(hybrid_ml,'enabled',return_value=False),patch.object(fps_context,'navigation_replay',return_value=navigation):
            text=fps_context.evidence(state,code,book)
        data=json.loads(text.split('\n',1)[1]);self.assertEqual(data['latest_recorded_match']['facts']['our_kills'],12)
        self.assertEqual(data['latest_recorded_match']['played_strategy']['name'],'older-played')
        self.assertEqual(data['last_rejection']['reasons'],['No measured gain'])
        self.assertEqual(data['attempt_memory'][0]['hypothesis'],'Already tried');self.assertLess(len(text),14000)
        self.assertEqual(data['navigation_replay'],navigation)
        current_map=data['map_catalog']['latest_played_map']
        self.assertEqual(current_map['navigation_contract']['compatibility_boxes'],0)
        self.assertEqual(current_map['bot_waypoints']['attackRoutes']['A_long'],['long','A'])
        with patch.object(fps_context,'navigation_replay',return_value=navigation):
            before=fps_context.planning_key(state,code,book)
        with patch.object(fps_context,'navigation_replay',return_value={**navigation,'counts':{'near_elevated_waypoint_calls':13}}):
            self.assertNotEqual(fps_context.planning_key(state,code,book),before)
        messages=fps_context.lean(behavior_messages(book,code,text,'PASS syntax: ok','one measured change'))
        self.assertNotIn('REFERENCE: published',messages[0]['content'])
        self.assertEqual(sum(m['content'].count(code) for m in messages),1)
        reviewed={'phase':'play_B','B':{'last':{'match_id':'m','seat':2,
            'training':{'status':'verified','match_id':'m','seat':2,'sha256':'trace'}}}}
        identity=fps_context.review_identity(reviewed,code,book)
        self.assertIsNotNone(identity)
        reviewed['behavior_feedback']='New actual rejection';reviewed['fps_retry_generation']=3
        self.assertEqual(fps_context.review_identity(reviewed,code,book),identity)
        self.assertNotEqual(fps_context.review_identity(reviewed,code.replace('True','False'),book),identity)
        reviewed['B']['last']['training']['sha256']='new trace'
        self.assertNotEqual(fps_context.review_identity(reviewed,code,book),identity)
        reviewed['B']['last']['training']['status']='preparing'
        self.assertIsNone(fps_context.review_identity(reviewed,code,book))

    def test_gate_digest_keeps_failures_machine_readable(self):
        text=fps_context.gate_digest('PASS syntax: '+('x'*10000)+'\nFAIL objective_hidden_search: no movement\n')
        self.assertIn('\nFAIL objective_hidden_search: no movement',text)
        self.assertIn('syntax',text);self.assertLess(len(text),1000)

    def test_identical_rejected_candidate_is_blocked_only_in_same_context(self):
        self.enterContext(patch('coach.validation_policy.mode',return_value='strict'))
        code='def act(o):return {}';book={'name':'new-name','default_site':'A'}
        row={'source_sha256':hashlib.sha256(code.encode()).hexdigest(),'functional_book_sha256':fps_context.book_key(book),
             'accepted':False,'basis_match_id':'m1','anchor_id':'live1','reasons':['No measured gain']}
        state={'phase':'play_B','_candidate_focus':{'match_id':'m1'},'B':{'live_hash':'live1'},'fps_experiments':[row]}
        self.assertEqual(fps_context.previous_rejection(state,code,book),['No measured gain'])
        self.assertIsNone(fps_context.previous_rejection(state,code,{**book,'default_site':'B'}))
        state.update(phase='play_A',A={'live_hash':'live2'})
        self.assertIsNone(fps_context.previous_rejection(state,code,book))
        state.update(phase='play_B')
        state['_candidate_focus']['match_id']='m2';self.assertIsNone(fps_context.previous_rejection(state,code,book))

    def test_json_parser_accepts_trailing_prose_and_identical_repeat(self):
        self.assertEqual(_parse_json('{"change":"fight"}\nExplanation: retain tests.'),{'change':'fight'})
        self.assertEqual(_parse_json('{"change":"fight"}\n{"change":"fight"}'),{'change':'fight'})

    def test_json_parser_rejects_conflicting_plans_and_truncated_outer_object(self):
        with self.assertRaisesRegex(OmlxError,'conflicting'):_parse_json('{"change":"fight"}\n{"change":"_act"}')
        with self.assertRaises(OmlxError):_parse_json('{"edits":[{"old":"a","new":"b"}')


if __name__=='__main__':unittest.main()
