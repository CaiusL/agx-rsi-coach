import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from coach import fps_route_learning as routes


class RouteLearningTests(unittest.TestCase):
    def study(self):
        events=[{'type':'round_start','round_index':0,'buy_freeze_end_tick':0,'attack_team':1},
            {'type':'round_end','round_index':0,'match_tick':60,'round_winner':1,'reason':'elimination'},
            {'type':'kill','round_index':0,'match_tick':30,'attackers':[8,9],'target':0},
            {'type':'kill','round_index':0,'match_tick':33,'attackers':[8],'target':1},
            {'type':'kill','round_index':0,'match_tick':36,'killer':8,'attackers':[7,8],'target':2},
            {'type':'kill','round_index':0,'match_tick':39,'attackers':[6],'target':3}]
        audit=routes.MovementAudit(events,{'id':'map-v1','sites':[{'id':'A','center':[30,0,0],'radius':1}]},6,8)
        previous=None
        for tick in range(0,61,3):
            frame={'phase':'live','round_index':0,'match_tick':tick,'players':[
                {'seat':6,'alive':True,'x':tick*.1,'y':0,'z':0,'vx':6,'vy':0},
                {'seat':8,'alive':True,'x':tick*.5,'y':0,'z':0,'vx':30,'vy':0}]}
            audit.step(frame,previous);previous=frame
        return audit.summary()

    def focus(self,mid='match',map_id='map-v1'):
        movement=self.study();movement['map_id']=map_id
        return {'match_id':mid,'seat':6,'created_at':mid,'public_analysis':{
            'status':'verified','match_id':mid,'our_seat':6,'map':{'id':map_id},'movement':movement,
            'source_files':{k:{'sha256':k+'-sha'} for k in ('frames','events','static')}}}

    def test_streamed_movement_tracks_progress_and_explicit_kills(self):
        result=self.study();role=result['by_role']['T']
        self.assertEqual(role['own']['kills'],1);self.assertEqual(role['leader']['kills'],2)
        self.assertAlmostEqual(role['own']['alive_seconds'],1.)
        self.assertEqual(role['own']['path_m'],6.);self.assertEqual(role['leader']['path_m'],30.)
        self.assertIsNone(role['own']['median_exit15_s']);self.assertEqual(role['leader']['median_exit15_s'],.55)
        self.assertEqual(role['leader']['site_radius_rounds'],1)
        self.assertAlmostEqual(result['paired_first30']['seconds'],1.)
        self.assertLessEqual(len(role['leader_examples'][0]['opening_path_txyz']),48)

    def test_profiles_deduplicate_bound_history_and_do_not_mix_maps_or_geometry(self):
        with tempfile.TemporaryDirectory() as folder:
            for mid in ('1','2','3','4'):self.assertTrue(routes.record(self.focus(mid),folder))
            self.assertFalse(routes.record(self.focus('4'),folder))
            latest=self.focus('4');profile=routes.evidence(latest,folder)
            self.assertEqual(profile['known_maps'],{'map-v1':3})
            self.assertEqual(profile['status'],'map_reference_ready')
            self.assertEqual(profile['recent_matches'][0]['match_id'],'4')
            changed=copy.deepcopy(latest);changed['public_analysis']['movement']['geometry_sha256']='different'
            self.assertEqual(routes.evidence(changed,folder)['status'],'awaiting_map_reference')
            self.assertEqual(routes.evidence(self.focus('5','map-v2'),folder)['recent_matches'],[])
            data=json.loads(Path(folder,'fps.json').read_text())
            self.assertEqual([r['match_id'] for r in data['maps']['map-v1']],['4','3','2'])

    def test_backfilled_profile_can_match_old_summary_only_by_exact_public_hashes(self):
        focus=self.focus()
        with tempfile.TemporaryDirectory() as folder:
            routes.record(focus,folder);focus['public_analysis'].pop('movement')
            self.assertEqual(routes.evidence(focus,folder)['status'],'map_reference_ready')
            focus['public_analysis']['source_files']['frames']['sha256']='changed'
            self.assertEqual(routes.evidence(focus,folder)['recent_matches'],[])

    def test_other_map_previews_are_labelled_and_never_become_current_map_evidence(self):
        current=self.focus('1','map-v1');other=self.focus('2','map-v2')
        with tempfile.TemporaryDirectory() as folder:
            routes.record(current,folder);routes.record(other,folder);result=routes.evidence(current,folder)
        self.assertEqual([r['match_id'] for r in result['recent_matches']],['1'])
        preview=result['other_exact_map_previews'][0]
        self.assertEqual(preview['map_id'],'map-v2');self.assertEqual(preview['match_id'],'2')
        self.assertTrue(preview['by_role']['T']['opening_example']['prefix_only'])
        current['public_analysis']['status']='preparing'
        with tempfile.TemporaryDirectory() as folder:
            routes.record(other,folder)
            self.assertEqual(routes.evidence(current,folder)['other_exact_map_previews'],[])

    def test_unverified_or_wrong_seat_data_cannot_enter_memory(self):
        for field,value in (('status','preparing'),('our_seat',7),('match_id','other')):
            focus=self.focus();focus['public_analysis'][field]=value
            with tempfile.TemporaryDirectory() as folder:
                self.assertFalse(routes.record(focus,folder));self.assertFalse(Path(folder,'fps.json').exists())

    def test_navigation_request_prioritizes_destination_over_recovery_gestures(self):
        state={'fps_baseline_evidence':{'measurements':[
            {'id':'cue','metric':'near_cue_acquisition_steps','priority_domain':'encounter_entry'},
            {'id':'blocked','metric':'blocked_sustained_responses'},
            {'id':'map','metric':'map_navigation_arrival_steps'}]}}
        with tempfile.TemporaryDirectory() as folder:
            Path(folder,'fps-navigation-focus.json').write_text('{"active":true,"goal":"navigation"}')
            routes.prioritize(state,folder)
            priority=[r['id'] for r in state['fps_baseline_evidence']['measurements'] if r.get('priority_domain')]
            self.assertEqual(priority,['map'])
            state['fps_baseline_evidence']['measurements'].append({'id':'contract','metric':'navigation_view_alignment'})
            routes.prioritize(state,folder)
            self.assertEqual([r['id'] for r in state['fps_baseline_evidence']['measurements'] if r.get('priority_domain')],['contract'])

    def test_impossible_flat_probe_is_diagnostic_and_does_not_force_another_proxy(self):
        state={'fps_baseline_evidence':{'measurements':[
            {'id':'blocked','metric':'blocked_sustained_responses'},
            {'id':'map','metric':'map_navigation_arrival_steps','geometry_sha256':'g','cases':[{'id':'case'}]}]}}
        audit={'status':'unsupported_ground_layer','geometry_sha256':'g','cases':[{'id':'case','ground_component_reaches_goal':False}]}
        with tempfile.TemporaryDirectory() as folder,patch.object(routes,'assess_probe_coverage',return_value=audit):
            Path(folder,'fps-navigation-focus.json').write_text('{"active":true}')
            routes.prioritize(state,folder)
            routes.prioritize(state,folder)
        self.assertEqual([r['id'] for r in state['fps_baseline_evidence']['measurements']],['blocked'])
        self.assertFalse(any(r.get('priority_domain') for r in state['fps_baseline_evidence']['measurements']))
        self.assertEqual(state['fps_navigation_request']['mode'],'strategy_review')
        self.assertEqual(state['fps_baseline_evidence']['unavailable_measurements'][0]['id'],'map')

    def test_flat_coverage_is_checked_once_and_bound_to_trace(self):
        from coach import fps_route_probe,training
        focus={'match_id':'match','seat':0,'training':{'status':'verified','match_id':'match','seat':0,'sha256':'trace'}}
        prepared={'status':'ready','map_id':'map','geometry_sha256':'g','scenarios':[
            {'id':'case','start':[.5,.5,0],'goal':{'center':[8.5,.5,0]},'free':{(0,0),(8,0)},
             'grid':{'cell_size_m':1,'origin_xy':[0,0]}}]}
        with tempfile.TemporaryDirectory() as folder,patch.object(training,'paths',return_value=(Path('unused'),Path('unused'))),\
             patch.object(fps_route_probe,'prepare',return_value=prepared) as prepare:
            result=routes.assess_probe_coverage(focus,folder)
            self.assertEqual(result['status'],'unsupported_ground_layer')
            self.assertEqual(result['cases'][0]['component_cells'],1)
            self.assertEqual(routes.assess_probe_coverage(focus,folder),result)
            prepare.assert_called_once()
            changed=copy.deepcopy(focus);changed['training']['sha256']='other'
            self.assertEqual(routes.probe_coverage(changed,folder)['status'],'different_match_or_trace')


if __name__=='__main__':unittest.main()
