import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from coach import loop, racing_workflow as workflow
from coach.strategies import seed
from racing.tests.test_racing_workflow import experiment


def completion():
    return {'source_match_id':'latest','hypothesis':'A bounded change may reduce the measured off-track instability.',
            'pace_tradeoff':'Potentially slower qualifying; classification has priority.',
            'falsifier':'Another damage retirement under comparable track and weather refutes completion recovery.',
            'cross_track_risk':'A global controller change also affects the other two tracks; transfer is uncertain.'}


class RacingCompletionTests(unittest.TestCase):
    def setUp(self):
        self.folder=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.base=seed('racing')

    def record(self,mid,created,track,finished,wet=True,finishers=0):
        data={'played_strategy':self.base,'result':{'match_id':mid,'created_at':created,
            'recording':{'facts':{'track_id':track,'finished':finished,'wet_race':wet,
                'finishers':finishers,'retirements':[] if finished else [{'phase':'race','reason':'damage','lap':3}],
                'incidents':[{'reason':'off_track','s':2880.}]}}}}
        (self.folder/(mid+'.json')).write_text(json.dumps(data))

    def ledger(self):
        self.record('latest','2026-11-16T04:10:00Z','highland',False)
        self.record('previous','2026-11-16T02:10:00Z','crossover',False)
        self.record('finisher','2026-11-16T00:10:00Z','parkland',True,finishers=4)
        return workflow.coverage({},self.folder)

    def test_archived_research_replay_keeps_its_completion_objective_after_a_clean_finish(self):
        self.record('contact','2026-11-16T02:10:00Z','crossover',False)
        self.record('recent','2026-11-16T04:10:00Z','highland',True)
        state={'_candidate_focus':{'match_id':'contact','_racing_research_replay':True}}
        result=workflow.coverage(state,self.folder)
        self.assertTrue(result['survival_priority'])
        self.assertEqual(result['latest_failure']['match_id'],'contact')
        self.assertFalse(workflow.coverage({},self.folder)['survival_priority'])

    def test_repeated_nonfinishes_take_priority_without_inventing_a_matched_finisher(self):
        ledger=self.ledger();aware=ledger['completion_awareness']
        self.assertTrue(ledger['survival_priority'])
        self.assertFalse(ledger['car_exploration_due'])
        self.assertEqual(aware['consecutive_nonfinishes'],2)
        self.assertEqual(ledger['latest_failure']['field_finishers'],0)
        self.assertIsNone(aware['same_track_weather_finisher'])
        self.assertIn('comparison is unavailable',workflow.coverage_text(ledger))
        self.record('dry-highland','2026-11-15T22:10:00Z','highland',True,wet=False,finishers=3)
        self.assertIsNone(workflow.coverage({},self.folder)['completion_awareness']['same_track_weather_finisher'])

    def test_completion_review_rejects_stale_or_missing_evidence_but_allows_uncertain_bounded_experiments(self):
        ledger=self.ledger();raw=experiment('preview');candidate={**self.base,'preview':.22}
        self.assertIn('source_match_id',workflow.experiment_problem(raw,candidate,self.base,ledger))
        raw['experiment']['completion']=completion()
        self.assertEqual(workflow.experiment_problem(raw,candidate,self.base,ledger),'')
        for mutation in ('source_match_id','falsifier','pace_tradeoff','cross_track_risk'):
            invalid=copy.deepcopy(raw);invalid['experiment']['completion'][mutation]=''
            self.assertIn(mutation,workflow.experiment_problem(invalid,candidate,self.base,ledger))

    def test_late_public_analysis_uses_only_verified_matching_match_telemetry(self):
        self.ledger()
        analysis={'status':'verified','match_id':'latest','own_observed':{'status':'verified',
            'last_recorded_decisions':[{'self':{'fuel_kg':7.24,'front_sliding':True}}]}}
        state={'B':{'last':{'match_id':'latest','public_analysis':analysis}}}
        result=workflow.coverage(state,self.folder)
        self.assertEqual(result['latest_failure']['last_recorded_decisions'][0]['self']['fuel_kg'],7.24)
        analysis['match_id']='different-match'
        self.assertIsNone(workflow.coverage(state,self.folder)['latest_failure']['last_recorded_decisions'])

    def test_unrelated_map_change_cannot_satisfy_completion_recovery_for_the_failed_track(self):
        raw=experiment('map_profiles');raw['experiment']['completion']=completion()
        candidate={**self.base,'map_profiles':{'parkland':{'preview':.22}}}
        self.assertIn('no effective lever',workflow.experiment_problem(raw,candidate,self.base,self.ledger()))
        candidate['map_profiles']={'highland':{'preview':.22}}
        self.assertEqual(workflow.experiment_problem(raw,candidate,self.base,self.ledger()),'')
        result=workflow.completion_assessment(raw['experiment'],self.base,candidate,self.ledger())
        self.assertEqual(result['affected_tracks'],{'highland':['preview']})
        self.assertFalse(result['completion_verified'])

    def test_release_cannot_bypass_the_completion_review_after_replay_passes(self):
        self.ledger();draft={'strategy':self.base,'code':'wrapper','ready':True,'experiment':{}}
        identity=loop.draft_id(draft)
        state={'draft':draft,'A':{'strategy':self.base},'B':{'strategy':self.base},'phase':'play_B'}
        with patch.object(loop,'STATE',self.folder.parent),\
             patch.object(workflow,'coverage',return_value=workflow.coverage({},self.folder)),\
             patch.object(loop,'runtime_code',return_value='wrapper'),patch.object(loop,'check') as gate:
            issue,report=loop.validate_release('racing',state,identity)
        self.assertIn('completion review required',issue)
        self.assertIn('FAIL completion_review',report)
        gate.assert_not_called()

    def test_pending_legacy_draft_can_gain_model_review_without_changing_its_version_or_setup(self):
        ledger=self.ledger();candidate={**self.base,'preview':.22}
        draft={'strategy':candidate,'code':'wrapper','ready':True,'experiment':experiment('preview')['experiment'],
               'revision':8,'series_version':18,'report':'PASS compatibility'}
        draft['id']=loop.draft_id(draft);before=copy.deepcopy(draft)
        state={'draft':draft,'A':{'strategy':self.base},'B':{'last':{
            'match_id':'latest','created_at':'2026-11-16T04:10:00Z'}},'session':{'baseline':{'strategy':self.base}}}
        answer={'hypothesis':completion()['hypothesis'],'change':'Review the selected preview experiment.',
                'completion':completion(),'evidence':['Reported damage lap 3'],'uncertainty':'Completion remains unproven.'}
        from coach.config import load
        with patch.object(loop,'STATE',self.folder),patch.object(workflow,'coverage',return_value=ledger),\
             patch.object(loop,'chat_json',return_value=answer) as model,patch.object(loop,'save_state'),\
             patch.object(loop.release,'prepare') as package:
            self.assertTrue(loop.review_selected_racing_completion(load(),state))
            self.assertFalse(loop.racing_completion_review_needed(state))
        self.assertEqual(draft['id'],before['id']);self.assertEqual(draft['strategy'],before['strategy'])
        self.assertEqual(draft['code'],before['code']);self.assertEqual(draft['series_version'],18)
        self.assertEqual(draft['revision'],8);self.assertEqual(draft['report'],before['report'])
        self.assertEqual(draft['experiment']['completion'],completion())
        self.assertFalse(draft['assessment']['completion']['completion_verified'])
        record=loop.awareness.read('racing',self.folder/'awareness')
        self.assertEqual(record['priorities'][0]['status'],'hypothesis_reviewed')
        self.assertIsNone(record['validation']['accepted_locally'])
        model.assert_called_once();package.assert_not_called()


if __name__=='__main__':unittest.main()
