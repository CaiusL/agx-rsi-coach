import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from coach import awareness, loop
from coach.config import load


def focus(mid='match-1'):
    return {'match_id':mid,'created_at':'2026-11-16T04:10:00Z','recording':{'facts':{
        'our_kills':4,'our_deaths':12,'our_hp_damage':801.13,'our_deaths_without_firing':6}}}


def diagnosis():
    return {'decision':'implement','change':'Test recovery against recorded blocked approaches.',
        'function':'recover','hypothesis':'Blocked approaches reduce encounter opportunities.',
        'evidence':['12 rounds without contact'],'uncertainty':'No counterfactual win-rate estimate.',
        'awareness':[{'area':'Encounter access','hypothesis':'Routes stall before enemy contact.',
            'evidence':['12 rounds without contact'],'confidence':'medium'},
            {'area':'Engagement quality','hypothesis':'Aim may be losing visible opportunities.',
             'evidence':['4 kills / 12 deaths'],'confidence':'low'}],'selected_priority':1}


class AwarenessTests(unittest.TestCase):
    def test_racing_policy_hold_does_not_reject_the_physical_hypothesis(self):
        current=focus();awareness.plan('racing',diagnosis(),current,'test',self.store)
        result=awareness.validated('racing',False,{'validation_kind':'selection_hold',
            'selection_status':'incumbent_retained','measurement_status':'calibration_unavailable',
            'reasons':['Keep selected unplayed trial']},store=self.store)
        self.assertEqual(result['priorities'][0]['status'],'held_by_selection')
        self.assertEqual(result['validation']['measurement_status'],'calibration_unavailable')
        self.assertFalse(result['validation']['accepted_locally'])

    def test_racing_unmeasured_trial_is_not_local_support(self):
        awareness.plan('racing',diagnosis(),focus(),'test',self.store)
        result=awareness.validated('racing',True,{'validation_kind':'unmeasured_trial',
            'selection_status':'official_calibration_trial'},store=self.store)
        self.assertEqual(result['priorities'][0]['status'],'unmeasured_trial')

    def test_legacy_racing_policy_verdict_is_presented_without_rewriting_history(self):
        current=focus();awareness.plan('racing',diagnosis(),current,'test',self.store)
        awareness.validated('racing',False,reasons=['FAIL racing_selection: {"ok": false, "status": "incumbent_retained"}'],store=self.store)
        legacy=awareness.read('racing',self.store)
        legacy['validation'].pop('validation_kind',None)
        legacy['validation'].pop('selection_status',None)
        legacy['priorities'][0]['status']='not_supported'
        awareness._save('racing',legacy,self.store)
        before=awareness.read('racing',self.store)
        view=awareness.view('racing',{'phase':'play_B','B':{'last':current}},self.store)
        self.assertEqual(view['priorities'][0]['status'],'held_by_selection')
        self.assertEqual(awareness.read('racing',self.store),before)
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store=self.root/'awareness'
        self.enterContext(patch.object(loop,'STATE',self.root))

    def test_ranked_plan_and_actual_validation_feed_the_next_prompt_and_ui(self):
        current=focus();source=diagnosis();original=copy.deepcopy(source)
        awareness.begin('fps',current,'test-model',self.store)
        awareness.plan('fps',source,current,'test-model',self.store)
        before=awareness.view('fps',{'B':{'last':current}},self.store)
        self.assertEqual([r['area'] for r in before['priorities']],['Encounter access','Engagement quality'])
        self.assertEqual(before['phase'],'implementing')
        self.assertEqual(before['latest_metrics']['kd'],.333)
        awareness.validated('fps',False,{'gains':[],'regressions':['navigation'],
            'reasons':['Lost objective response']},store=self.store)
        prompt=awareness.prompt('fps',self.store)
        self.assertIn('Lost objective response',prompt)
        self.assertIn('Encounter access',prompt)
        after=awareness.view('fps',{'B':{'last':current}},self.store)
        self.assertEqual(after['priorities'][0]['status'],'not_supported')
        self.assertEqual(after['priorities'][1]['status'],'queued')
        self.assertFalse(after['validation']['match_validated'])
        self.assertEqual(source,original)

    def test_unrelated_gain_cannot_validate_a_utility_prediction(self):
        current=focus()
        source={**diagnosis(),'measurement':{'id':'utility:protected_entries','baseline':0,'expected':1}}
        awareness.plan('fps',source,current,'test',self.store)
        with patch('coach.validation_policy.experimental', return_value=False):
            record=awareness.validated('fps',True,{'gains':['navigation_recovery'],
                'utility_comparison':{'gain':False,'baseline':0,'candidate':0}},store=self.store)
        self.assertEqual(record['phase'],'selected')
        self.assertFalse(record['validation']['utility']['gain'])
        self.assertEqual(record['priorities'][0]['status'],'not_supported')

    def test_new_hypothesis_does_not_inherit_the_previous_hypotheses_verdict(self):
        current=focus();awareness.plan('fps',diagnosis(),current,'m',self.store)
        awareness.validated('fps',False,reasons=['No recovery gain'],store=self.store)
        revised=diagnosis();revised['selected_priority']=2
        awareness.plan('fps',revised,current,'m',self.store)
        saved=awareness.read('fps',self.store)
        self.assertNotIn('validation',saved)
        self.assertEqual(saved['previous_review']['selected_priority'],1)
        self.assertEqual(saved['previous_review']['validation']['reasons'],['No recovery gain'])
        self.assertEqual(saved['selected_priority'],2)

    def test_next_match_marks_old_ranking_stale_and_retains_an_attributed_review(self):
        old=focus();awareness.plan('fps',diagnosis(),old,'m',self.store)
        newer=focus('match-2');newer['recording']['facts'].update(our_kills=8,our_deaths=10)
        view=awareness.view('fps',{'B':{'last':newer}},self.store)
        self.assertTrue(view['stale']);self.assertEqual(view['phase'],'awaiting_diagnosis')
        self.assertEqual(view['latest_metrics']['kd'],.8)
        record=awareness.begin('fps',newer,'m',self.store)
        self.assertEqual(record['priorities'],[])
        self.assertEqual(record['previous_review']['source_match_id'],'match-1')

    def test_racing_podiums_and_earlier_research_target_are_visible_together(self):
        races=[dict(focus(str(i)),status='succeeded',created_at=f'2026-11-20T0{i}:00:00Z',rank=9)
               for i in range(3)]
        state={'session':{'enabled':True},'B':{'last':races[-1]},'match_outcomes':races,
               'counted_series':{'releases':[{'version_id':'live','bundle_sha256':'bundle','version':49}]},
               'racing_official_feedback':[{'match_id':r['match_id'],'position':p,'version_id':'live',
                                            'bundle_sha256':'bundle'} for r,p in zip(races,[10,1,2])]}
        awareness.plan('racing',diagnosis(),races[0],'m',self.store)
        with patch('coach.racing_cycle.research_focus',return_value=races[0]):
            view=awareness.view('racing',state,self.store)
        self.assertEqual((view['latest_match_id'],view['research_target_id'],view['stale']),('2','0',False))
        watch=view['performance_watch']
        self.assertTrue(watch['met'])
        self.assertEqual([(r['version'],r['position']) for r in watch['window']],[(49,10),(49,1),(49,2)])

    def test_games_are_separate_and_missing_data_does_not_invent_metrics_or_causes(self):
        awareness.plan('fps',diagnosis(),focus(),'m',self.store)
        racing=awareness.view('racing',{},self.store)
        self.assertEqual(racing['priorities'],[])
        self.assertIsNone(racing['latest_metrics']['finish_time_s'])
        self.assertIsNone(awareness.metrics('fps',{})['kills'])
        self.assertIsNone(awareness.metrics('fps',{'recording':{'facts':{'our_kills':3,'our_deaths':0}}})['kd'])
        self.assertIn('Completed laps come first',racing['objective'])
        self.assertIn('floor(0.9',racing['objective'])
        self.assertNotIn('four-lap finish first',racing['objective'])
        self.assertIn('K/D',awareness.prompt('fps',self.store))

    def test_diagnosis_request_receives_the_shared_record_and_ranking_contract(self):
        awareness.plan('fps',diagnosis(),focus(),'m',self.store)
        awareness.validated('fps',False,reasons=['Recorded navigation regressed'],store=self.store)
        answer={'decision':'need_evidence','reason':'Need a new legal obstacle observation.'}
        with patch.object(loop,'chat_text',return_value=json.dumps(answer)) as model:
            loop.diagnose(load(),'fps',[{'role':'user','content':'CURRENT SOURCE'}])
        request=json.dumps(model.call_args.args[2])
        self.assertIn('CURRENT SOURCE',request)
        self.assertIn('selected_priority',request)
        self.assertIn('Recorded navigation regressed',request)
        self.assertIn('Close the kill gap to the match top fragger',request)

    def test_legacy_plan_has_an_honest_single_hypothesis_fallback_without_a_new_blocker(self):
        source=diagnosis();source.pop('awareness');source.pop('selected_priority')
        result=awareness.plan('fps',source,focus(),'m',self.store)
        self.assertFalse(result['ranking_supplied'])
        self.assertEqual(len(result['priorities']),1)
        self.assertEqual(result['priorities'][0]['hypothesis'],source['hypothesis'])


if __name__=='__main__':unittest.main()
