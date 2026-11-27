import json
from pathlib import Path
import tempfile
import unittest
from datetime import datetime,timedelta,timezone
from unittest.mock import patch

from coach import fps_context, fps_evaluation, loop, hybrid_ml,ui
from coach import improvement_queue
from coach.config import load
from coach.omlx import OmlxError
from coach.strategies import seed
from tests.support import fps_state

SOURCE='def awareness(o):\n    return 1\n\ndef fight(o):\n    return True\n'


def measurement():
    return fps_context.development({'encounter_entry':{'baseline':{
        'acquisition_steps':213,'lower_bound_steps':164,'cases':[],
        'information_reference_steps':180,'information_reference_admissible':True,
        'information_reference_gain':True}}})['measurements']


def plan():
    return {'decision':'implement','function':'awareness','source_quote':'return 1',
        'rejection_review':'Moving-fire relaxation had no acquisition gain and added unsafe requests.',
        'measurement':{'id':'encounter:acquisition_steps','baseline':213,'expected':209}}


class EncounterScopeTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('coach.validation_policy.mode',return_value='strict'))

    def test_focused_evidence_keeps_metric_and_failure_without_unrelated_payloads(self):
        state={'fps_baseline_evidence':{'measurements':measurement()},'_candidate_focus':{'match_id':'m'},
            'behavior_feedback':fps_evaluation.report({'ok':False,'reasons':['encounter regression'],'traces':[],
                'encounter_entry':{'baseline':{'acquired':17,'acquisition_steps':213},'candidate':{'acquired':15,'acquisition_steps':272}}})}
        navigation={'status':'verified_replay','match_id':'m','counts':{'near_elevated_waypoint_calls':12}}
        state['_candidate_focus']['public_analysis']={'our_seat':0,'top_killer_seat':1,
            'players':[{'seat':0,'kills':3},{'seat':1,'kills':23}]}
        with patch.object(hybrid_ml,'enabled',return_value=False),patch.object(fps_context,'navigation_replay',return_value=navigation):
            packet=fps_context.evidence(state,SOURCE,seed('fps'))
        data=json.loads(packet.split('\n',1)[1])
        self.assertEqual(data['current_evaluation']['measurements'][0]['baseline'],213)
        self.assertEqual(data['last_rejection']['acquisition']['candidate']['acquisition_steps'],272)
        self.assertIn('30-tick alert lasts 10 decisions',data['physics'])
        self.assertNotIn('ml_diagnostics',data);self.assertLess(len(packet),9000)
        self.assertEqual(data['navigation_replay'],navigation)
        self.assertEqual(data['public_comparison'][1]['kills'],23)

    def test_behavioral_rejection_retries_before_naming_a_candidate(self):
        book=seed('fps');state={'phase':'play_B','A':{'strategy':book,'code':SOURCE},
            'B':{'strategy':book,'code':SOURCE,'live_hash':'live','last':{'match_id':'m'}},
            '_candidate_focus':{'match_id':'m','training':{'status':'verified'}},
            'fps_baseline_evidence':{'measurements':measurement()}}
        bad={'ok':False,'status':'rejected','calls':10,'gains':[],'reasons':['No measured gain'],'traces':[]}
        good={'ok':True,'status':'offline_tested_experiment','calls':10,'gains':['encounter_entry'],'traces':[]}
        replies=['```python\ndef awareness(o):\n    return 2\n```','```python\ndef awareness(o):\n    return 3\n```']
        with tempfile.TemporaryDirectory() as directory,patch.object(loop,'STATE',Path(directory)),patch.object(loop,'ROOT',Path(directory)),\
             patch.object(loop,'candidate_context',return_value='context'),patch.object(loop,'save_state'),patch.object(loop,'log'),\
             patch.object(loop,'diagnose',return_value=json.dumps(plan())),patch.object(loop,'_passed_book',return_value=book) as name,\
             patch.object(loop,'chat_text',side_effect=replies) as generate,patch.object(loop,'check',return_value=(True,'PASS syntax: ok')),\
             patch.object(fps_evaluation,'assess',side_effect=[bad,good]),patch.object(fps_evaluation,'corpus',return_value=[]),\
             patch.object(hybrid_ml,'enabled',return_value=False):
            _,candidate=loop.improve_code(load(),'fps',state,'facts','PASS syntax: ok',force=True,max_attempts=2)
        self.assertIn('return 3',candidate)
        self.assertEqual(generate.call_count,2);name.assert_called_once()
        self.assertIn('No measured gain',str(generate.call_args.args[2]))
        self.assertEqual(state['B']['code'],SOURCE)
        self.assertFalse(state['fps_experiments'][0]['accepted'])
        self.assertFalse(state['code_log'][0]['behavior_ok'])

    def test_inner_behavioral_failure_is_reported_without_replacing_selected_draft(self):
        from coach import fps_plan_workflow

        state=fps_state();state['draft']={'id':'selected','strategy':seed('fps'),'code':SOURCE,'ready':True}
        report='PASS fps_plan_scope: verified ZIP\nFAIL fps_plan_tactics: No emitted decision change'
        with patch.object(fps_plan_workflow,'propose',return_value=(None,report,{},'rejected')),\
             patch.object(loop,'save_state'):
            loop.manual_improve(load(),'fps',state,None)
        self.assertEqual(state['draft']['id'],'selected')
        self.assertIn('fps_plan_tactics',state['manual_result']['blockers'])
        self.assertIn('No emitted decision change',state['manual_result']['rejection_reasons'][0])

    def test_duplicate_rejection_survives_prompt_and_docstring_changes(self):
        book=seed('fps');state={'phase':'play_B','B':{'code':SOURCE,'strategy':book,'live_hash':'live','last':{'match_id':'m'}},
            '_candidate_focus':{'match_id':'m'}}
        rejected=SOURCE.replace('return 1','return 2')
        state['fps_experiments']=[{'accepted':False,'semantic_source_sha256':fps_context.source_key(rejected),
            'functional_book_sha256':fps_context.book_key(book),'basis_match_id':'m','anchor_id':'live',
            'rejection_key':fps_context.rejection_key(state,SOURCE,book),'reasons':['No gain']}]
        with patch.object(fps_context,'planning_key',return_value='new-prompt'):
            self.assertEqual(fps_context.previous_rejection(state,'"""new claim"""\n'+rejected,book),['No gain'])
        with patch.object(fps_evaluation,'VERSION',fps_evaluation.VERSION+1):
            self.assertIsNone(fps_context.previous_rejection(state,rejected,book))
        self.assertNotEqual(fps_context.source_key(SOURCE),fps_context.source_key(rejected))

    def test_malformed_diagnosis_records_error_without_discarding_live_source(self):
        book=seed('fps');state={'A':{'code':SOURCE,'strategy':book},'B':{'code':SOURCE,'strategy':book}}
        with tempfile.TemporaryDirectory() as folder,patch.object(loop,'STATE',Path(folder)),\
             patch.object(loop,'candidate_context',return_value='ctx'),patch.object(loop,'save_state'),patch.object(loop,'log'),\
             patch.object(loop,'diagnose',side_effect=OmlxError('no actionable diagnosis')),patch.object(loop,'chat_text') as generate:
            self.assertEqual(loop.improve_code(load(),'fps',state,'facts','PASS syntax: ok',force=True),(None,None))
        generate.assert_not_called();self.assertIn('no actionable diagnosis',state['generation_error'])
        self.assertEqual(state['B']['code'],SOURCE)

    def test_temporary_model_reservation_expires_after_full_candidate_acceptance(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(improvement_queue,'STORE',Path(folder)/'scheduler.json'):
            (Path(folder)/'fps_watch_priority.json').write_text(json.dumps({'enabled':True,'baseline_id':'old'}))
            self.assertTrue(improvement_queue.fps_focus_active({'draft':{'id':'new','ready':True}}))
            self.assertTrue(improvement_queue.fps_focus_active({'draft':{'id':'old','ready':True,'validation_stage':'offline_experiment'}}))
            self.assertFalse(improvement_queue.fps_focus_active({'draft':{'id':'new','ready':True,'validation_stage':'offline_experiment'}}))

    def test_racing_does_not_block_an_imminent_fps_retry_or_its_own_release(self):
        now=datetime.now(timezone.utc)
        window={'enabled':True,'status':'improving','round_at':(now+timedelta(hours=2)).isoformat(),
            'upload_at':(now+timedelta(minutes=108)).isoformat(),'model_stop_at':(now+timedelta(minutes=107)).isoformat(),
            'attempts':0,'accepted':0,'no_progress':0}
        state={'phase':'play_A','A':{},'B':{},'session':dict(window)}
        peer={'session':{**window,'no_progress':3,'strategy_retry_at':(now+timedelta(seconds=120)).isoformat()}}
        with patch.object(loop,'load_state',return_value=peer),patch.object(loop,'save_state'),patch.object(loop,'manual_improve') as improve,patch.object(improvement_queue,'fps_focus_active',return_value=False):
            message=loop.session_step(load(),'racing',state,None)
            improve.assert_not_called()
        self.assertIn('yields shared model',message);self.assertEqual(state['session']['attempts'],0)
        state['session']['upload_at']=(now-timedelta(seconds=1)).isoformat()
        state['session']['round_at']=(now+timedelta(minutes=12)).isoformat()
        with patch.object(loop,'load_state',return_value=peer),patch.object(loop,'save_state'):
            message=loop.session_step(load(),'racing',state,None)
        self.assertEqual(state['session']['status'],'no_candidate')
        self.assertIn('no new validated draft',message)

    def test_precontact_name_mismatch_reaches_gate_without_promoting_any_live_code(self):
        source=SOURCE+'\ndef _act(o):\n    return 1\n'
        book=seed('fps');state={'phase':'play_B','A':{'strategy':book,'code':source},
            'B':{'strategy':book,'code':source,'live_hash':'live'},'fps_baseline_evidence':{'measurements':measurement()}}
        with tempfile.TemporaryDirectory() as directory,patch.object(loop,'STATE',Path(directory)),patch.object(loop,'ROOT',Path(directory)),\
             patch.object(loop,'candidate_context',return_value='context'),patch.object(loop,'save_state'),patch.object(loop,'log'),\
             patch.object(loop,'diagnose',return_value=json.dumps(plan())),patch.object(loop,'_passed_book',return_value=book),\
             patch.object(loop,'chat_text',return_value='```python\ndef _act(o):\n    return 2\n```'),\
             patch.object(loop,'check',return_value=(True,'PASS syntax: ok')) as gate,patch.object(hybrid_ml,'enabled',return_value=False):
            _,candidate=loop.improve_code(load(),'fps',state,'facts','PASS syntax: ok',force=True,max_attempts=1)
        gate.assert_called()
        self.assertIn('return 2',candidate)
        self.assertTrue(state['fps_planning']['function_reference_mismatch'])
        self.assertEqual(state['B']['code'],source)

    def test_encounter_context_keeps_complete_callers_and_omits_protected_fight_body(self):
        source=SOURCE+'\ndef _act(o):\n    awareness(o)\n    return fight(o)\n'
        state={'fps_baseline_evidence':{'measurements':measurement()}}
        excerpt=fps_context.generation_source(source,state)
        self.assertIn('def awareness(o):\n    return 1',excerpt)
        self.assertIn('def _act(o):\n    awareness(o)\n    return fight(o)',excerpt)
        self.assertNotIn('def fight(',excerpt)
        self.assertIn('protected',excerpt)
        self.assertEqual(fps_context.generation_source(source,{}),source)

    def test_plan_source_reference_accepts_quote_style_but_not_different_code(self):
        source='def awareness(o):\n    delta = {"back": math.pi, "front": 0}[direction]\n    return delta\n'
        quote="delta={'back':math.pi,'front':0}[direction]"
        actual=fps_context.source_reference(source,quote)
        self.assertEqual(actual,'delta = {"back": math.pi, "front": 0}[direction]')
        self.assertIsNone(fps_context.source_reference(source,quote.replace('math.pi','-math.pi')))
        self.assertIsNone(fps_context.source_reference(source,quote.replace("'back'","'left'")))
        self.assertEqual(fps_context.source_reference('x = error / .15','x=error/0.15'),'x = error / .15')
        proposed={**plan(),'source_quote':quote}
        self.assertEqual(fps_context.validate_plan(proposed,source,measurement()),'implement')
        self.assertEqual(proposed['source_quote'],actual)

    def test_pre_generation_failure_has_a_visible_reason(self):
        from coach import fps_plan_workflow

        state=fps_state()
        with patch.object(fps_plan_workflow,'propose',side_effect=loop.OmlxError('FPS plan field is unavailable')),\
             patch.object(loop,'save_state'):
            with self.assertRaisesRegex(loop.OmlxError,'FPS plan field is unavailable'):
                loop.manual_improve(load(),'fps',state,None)
        self.assertNotIn('draft',state)

    def test_rejection_memory_shows_actual_code_not_the_docstring_claim(self):
        before='def awareness(yaw):\n    """Old claim."""\n    return yaw + math.pi\n'
        after='def awareness(yaw):\n    """Improves sector edges."""\n    return yaw - math.pi\n'
        delta=fps_context.source_delta(before,after)
        self.assertIn('-    return yaw + math.pi',delta)
        self.assertIn('+    return yaw - math.pi',delta)
        self.assertNotIn('Improves sector edges',delta)
        self.assertEqual(fps_context.source_delta(before,before.replace('Old claim.','New claim.')),'')

    def test_encounter_priority_cannot_be_substituted_with_a_shooting_lever(self):
        targets=measurement()+[{'id':'aim','baseline':.04,'direction':'decrease','minimum_gain':.001}]
        self.assertEqual(fps_context.validate_plan(plan(),SOURCE,targets),'implement')
        for bad in ({**plan(),'function':'fight','source_quote':'return True'},
                    {**plan(),'measurement':{'id':'aim','baseline':.04,'expected':.038}}):
            with self.assertRaisesRegex(OmlxError,'Encounter-first'):fps_context.validate_plan(bad,SOURCE,targets)

    def test_impossible_acquisition_prediction_is_rejected(self):
        bad={**plan(),'measurement':{'id':'encounter:acquisition_steps','baseline':213,'expected':100}}
        with self.assertRaisesRegex(OmlxError,'lower bound'):fps_context.validate_plan(bad,SOURCE,measurement())
        self.assertFalse(fps_context.development({'encounter_entry':{'baseline':{
            'acquisition_steps':164,'lower_bound_steps':164}}})['measurements'])

    def test_patch_cannot_claim_awareness_then_also_modify_fight(self):
        book=seed('fps');state={'phase':'play_B','A':{'strategy':book,'code':SOURCE},
            'B':{'strategy':book,'code':SOURCE,'live_hash':'live'},'fps_baseline_evidence':{'measurements':measurement()}}
        reply='```python\ndef awareness(o):\n    return 2\n\ndef fight(o):\n    return False\n```'
        with tempfile.TemporaryDirectory() as directory,patch.object(loop,'STATE',Path(directory)),\
             patch.object(loop,'candidate_context',return_value='context'),patch.object(loop,'save_state'),\
             patch.object(loop,'log'),patch.object(loop,'diagnose',return_value=json.dumps(plan())),\
             patch.object(loop,'chat_text',return_value=reply),patch.object(loop,'check') as gate,\
             patch.object(hybrid_ml,'enabled',return_value=False):
            loop.improve_code(load(),'fps',state,'facts','PASS syntax: ok',force=True,max_attempts=1)
        gate.assert_not_called();self.assertIn('protected fight',state['repair_feedback'])
        self.assertEqual(state['B']['code'],SOURCE)

    def test_validation_summary_separates_correctness_from_useful_change(self):
        result={'ok':False,'traces':[{'quality':{'baseline':{'fire_requests':49,'aligned_ready_fire':49,'unsafe_fire':0},
            'candidate':{'fire_requests':61,'aligned_ready_fire':49,'unsafe_fire':12}}}],
            'encounter_entry':{'baseline':{'acquisition_steps':213},'candidate':{'acquisition_steps':213}}}
        summary=fps_evaluation.validation_breakdown(result,'PASS syntax: ok\nPASS runtime: ok')
        self.assertEqual(summary['functional_passed'],summary['functional_total'])
        self.assertFalse(summary['offline_passed'])
        self.assertEqual(summary['combat']['candidate']['unsafe_fire'],12)
        self.assertEqual(summary['acquisition_steps'],{'baseline':213,'candidate':213})

    def test_old_dashboard_result_is_enriched_only_for_its_matching_candidate(self):
        state={'manual_result':{'game':'fps','blockers':['offline_experiment'],'candidate_source':'latest.py'},
            'code_log':[{'source':'latest.py','report':'PASS syntax: ok'}],
            'behavior_feedback':fps_evaluation.report({'ok':False,'traces':[{'trace':'dev','quality':{
                'baseline':{'unsafe_fire':0},'candidate':{'unsafe_fire':12}}}]})}
        self.assertEqual(ui.manual_result_view(state,'fps')['validation_breakdown']['combat']['candidate']['unsafe_fire'],12)
        self.assertNotIn('validation_breakdown',state['manual_result'])
        state['code_log'][-1]['source']='another-candidate.py'
        self.assertNotIn('validation_breakdown',ui.manual_result_view(state,'fps'))


if __name__=='__main__':unittest.main()
