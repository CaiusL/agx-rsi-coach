import json
from pathlib import Path
import tempfile
import unittest

from coach import racing_rules as rules,awareness,loop,racing_pace,racing_workflow
from racing.tests import test_racing_match_data as replay_fixture


class RacingClassificationTests(unittest.TestCase):
    def test_threshold_is_floored_and_retirement_is_separate_from_classification(self):
        self.assertEqual([rules.threshold(n) for n in (0,1,3,4,10)],[0,0,2,3,9])
        result=rules.classify({'status':'retired','classification_status':'retired','lap':3,'position':2},4,True,{'soft'})
        self.assertTrue(result['classified']);self.assertEqual(result['race_status'],'retired')
        self.assertEqual(result['classification_required_laps'],3)
        self.assertIn('Classified · retired',rules.label(result))

    def test_deadline_running_is_not_a_retirement_and_lap_shortfall_has_no_display_points(self):
        result=rules.classify({'status':'unclassified','classification_status':'running','lap':2,'position':4},4,True,{'soft'},'absolute_time_limit')
        self.assertFalse(result['classified']);self.assertEqual(result['race_status'],'running')
        self.assertEqual(result['laps_short_of_classification'],1);self.assertEqual(result['display_points'],0)
        self.assertEqual(result['classification_reason'],'below_lap_threshold')
        self.assertTrue(rules.classify({'status':'running','lap':3},4,True,{'soft'})['classified'])

    def test_two_distinct_dry_compounds_or_wet_waiver_are_required(self):
        car={'status':'finished','lap':4}
        self.assertFalse(rules.classify(car,4,False,['soft','soft'])['classified'])
        self.assertTrue(rules.classify(car,4,False,{'soft','medium'})['classified'])
        self.assertTrue(rules.classify(car,4,True,{'soft'})['classified'])
        self.assertIsNone(rules.classify(car,None,False,{'soft','hard'})['classified'])

    def test_final_lap_order_overrides_finished_event_arrival_position(self):
        payload=replay_fixture.fixture();payload['static'][0]['metadata']['cars'].append({'seat':4,'design_summary':{}})
        payload['events'].extend([
            {'tick':66,'phase':'race','kind':'finished','seats':[4],'payload':{'lap':3,'position':2,'total_time_s':550}},
            {'tick':66,'phase':'race','kind':'finished','seats':[3],'payload':{'lap':4,'position':3,'total_time_s':600}}])
        payload['frames'][-1]['cars']=[
            {'seat':0,'status':'finished','lap':4,'position':1,'classification_crossing_s':500},
            {'seat':3,'status':'finished','lap':4,'position':2,'classification_crossing_s':600},
            {'seat':4,'status':'finished','lap':3,'position':3,'classification_crossing_s':550}]
        result=replay_fixture.RacingDataTests().analyze(payload);ours=result['our_result'];lapped=result['field_results']['4']
        self.assertTrue(ours['classified']);self.assertEqual(ours['finish_event_position'],3)
        self.assertEqual(ours['finish_position'],2);self.assertEqual(ours['final_position'],2)
        self.assertEqual(lapped['finish_position'],3);self.assertTrue(lapped['classified'])
        self.assertIsNone(lapped['gap_to_winner_s'])

    def test_verified_classification_feeds_awareness_and_retiree_placement(self):
        facts=rules.classify({'status':'retired','lap':3,'position':2},4,True,{'soft'})
        focus={'seat':3,'match_id':'current','recording':{'facts':{'finished':False}},
               'public_analysis':{'status':'verified','match_id':'current','our_seat':3,'our_result':facts}}
        metrics=awareness.metrics('racing',focus)
        self.assertTrue(metrics['classified']);self.assertEqual(metrics['completed_laps'],3)
        self.assertEqual(loop._finish_place(focus),2)
        focus['public_analysis']['our_seat']=7
        self.assertIsNone(awareness.metrics('racing',focus)['classified'])

    def test_lap_four_benchmark_uses_verified_winner_and_third_crossing(self):
        public={'status':'verified','match_id':'wet-highland','our_seat':6,'winner_seat':0,
                'track':{'id':'highland'},'field_results':{'0':{'final_position':1,'finish_event_position':1,
                    'completed_laps':4,'control_line_crossing_s':609.971}},
                'our_result':{'completed_laps':3,'race_status':'finished','control_line_crossing_s':621.289},
                'race_control_line_segments_by_seat':{'0':[
                    {'to_completed_laps':1,'elapsed_from_lights_out_bounds_s':[150,150.02]},
                    {'to_completed_laps':3,'elapsed_from_lights_out_bounds_s':[450,450.02]}]},
                'weather_by_phase':{'race':{'start':'wet','end':'wet','observed_conditions':['wet'],'peak_wetness':1.0}}}
        focus={'match_id':'wet-highland','seat':6,'public_analysis':public}
        flag=awareness.metrics('racing',focus)['winner_flag']
        self.assertEqual(flag['profiles'],['wet','saturated'])
        self.assertEqual(flag['official']['status'],'at_or_after_flag')
        self.assertEqual(flag['official']['gap_s'],11.318)
        self.assertEqual(flag['winner_crossings_s'],[150.01,None,450.01,609.971])
        self.assertEqual(flag['official']['winner_pace_gaps_s'],[None,None,171.279])
        self.assertEqual(flag['finish_target']['bounds_s'],[604.971,614.971])
        public['our_result']['control_line_crossing_s']=609.971
        self.assertFalse(racing_pace.winner_flag(focus)['official']['finish_comparison']['within_target'])

        simulated={'track':'highland','profile':'wet','completed_laps':4,
                   'lap_crossings_s':[185,370,560,744]}
        timing=racing_pace.simulated_flag(simulated,flag)
        self.assertEqual(timing['status'],'before_flag')
        self.assertEqual(timing['winner_pace_gaps_s'],[34.99,None,109.99,134.029])
        clean={**simulated,'elapsed_s':614.971,'end':'finished','clean':True}
        self.assertTrue(racing_pace.simulated_flag(clean,flag)['finish_comparison']['within_target'])
        self.assertFalse(racing_pace.simulated_flag({**clean,'elapsed_s':614.972},flag)['finish_comparison']['within_target'])
        self.assertFalse(racing_pace.simulated_flag({**clean,'clean':False},flag)['finish_comparison']['within_target'])
        self.assertIsNone(racing_pace.simulated_flag({**simulated,'profile':'dry'},flag))
        self.assertEqual(racing_pace.simulated_flag({**simulated,'lap_crossings_s':[]},flag)['status'],'unmeasured')
        self.assertEqual(racing_pace.flag_timing([609.971,609.971],flag['finish_s'])['status'],'at_or_after_flag')
        self.assertEqual(racing_pace.flag_timing([609.9,610.0],flag['finish_s'])['status'],'overlaps_flag')

        public['our_result']={'completed_laps':2,'race_status':'retired'}
        self.assertEqual(racing_pace.winner_flag(focus)['official']['status'],'did_not_reach')
        self.assertIsNone(racing_pace.winner_flag({**focus,'seat':7}))

    def test_one_wet_event_between_frames_keeps_the_race_waiver(self):
        payload=replay_fixture.fixture()
        for frame in payload['frames']:
            if frame['phase']=='race':frame['weather']={'condition':'damp','track_wetness':.49997}
        payload['events'].append({'tick':64,'phase':'race','kind':'weather_change','seats':[],
                                  'payload':{'condition':'wet','track_wetness':.5}})
        result=replay_fixture.RacingDataTests().analyze(payload)
        self.assertTrue(result['our_result']['wet_race'])
        self.assertEqual(result['our_result']['dry_compound_rule'],'waived_wet')

    def test_classified_retiree_does_not_trigger_unclassified_recovery_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            facts={**rules.classify({'status':'retired','lap':3,'position':2},4,True,{'soft'}),
                   'track_id':'highland','wet_race':True,'finished':False,
                   'retirements':[{'phase':'race','reason':'damage'}]}
            Path(tmp,'match.json').write_text(json.dumps({'played_strategy':{},'result':{'match_id':'match',
                'created_at':'2026-11-16T06:00:00Z','recording':{'facts':facts}}}))
            result=racing_workflow.coverage({},Path(tmp))
            self.assertFalse(result['survival_priority'])
            managed=racing_workflow.coverage({'racing_baselines_initialized':True},Path(tmp))
            self.assertTrue(managed['survival_priority'])
            self.assertIn('laps_then_crossing_order',result['completion_awareness']['objective'])


if __name__=='__main__':unittest.main()
