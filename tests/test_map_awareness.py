import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from coach import awareness, fps_context, map_awareness as maps

MID='d0ab58d1-584c-4dd9-b0a6-caa9e024d623'


def fps_geometry():
    return {'schema_version':'agx.fps.mapdata.v1','map_id':'mirage-test',
        'wall_cover_contours':[{'id':'wall','polygon_xy':[[5,-1],[5.5,-1],[5.5,1],[5,1]],'height_range_m':[0,2]}],
        'walkable_surface_candidates':{'origin_xy':[0,0],'cell_size_m':1,'cells':[[0,0,0],[0,0,3]]}}


def nav():
    return {'id':'mirage-test','nav':{'validated':False,'nodes':[
        {'id':'a','position':[0,0,0]},{'id':'b','position':[4,0,0]}],
        'edges':[{'from':'a','to':'b','kind':'source-adjacency'}]},
        'spawns':{'T':[{'position':[0,0,0]}]},'sites':[{'id':'A','center':[6,0,0]}]}


def circuit():
    return {'schema_version':'agx-racing-mapdata-1','track_id':'highland','length_m':100.,'official_length_m':120.,
        'centerline':[{'s_m':s,'half_width_left_m':width,'half_width_right_m':width,
            'curvature_1pm':.02,'grade_dz_ds':-.08,'bank_rad':-.05,'z_m':10.} for s,width in [(0.,2.),(50.,10.),(90.,2.)]]}


class MapAwarenessTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(maps,'ROOT',self.root))
        self.store=self.root/'state/awareness'

    def test_contour_intersection_checks_the_segment_and_respects_height(self):
        cover=maps.Cover(fps_geometry()['wall_cover_contours'])
        self.assertEqual(cover.hits([0,0,0],[6,0,0]),['wall'])
        self.assertEqual(cover.hits([6,0,0],[0,0,0]),['wall'])
        self.assertEqual(cover.hits([0,0,3],[6,0,3]),[])
        self.assertEqual(cover.hits([0,3,0],[6,3,0]),[])
        # A sloping ray can enter the vertical volume between its XY endpoints.
        self.assertEqual(cover.hits([5.2,0,-2],[5.2,0,3]),['wall'])

    def test_goal_connector_warning_does_not_claim_the_actual_route_is_blocked(self):
        focus={'match_id':MID,'seat':5,'training':{'status':'verified','match_id':MID,'seat':5,
            'behavior':{'blocked_examples':[{'step':813,'position':[.5,.5,0],'action':{'move_forward':1}}]}}}
        result=maps.fps_checks(fps_geometry(),nav(),focus);checks=result['route_checks']
        self.assertEqual(checks['routes_checked'],1)
        self.assertEqual(checks['graph_unreachable'],0)
        self.assertEqual(checks['approx_intersection_routes'],1)
        self.assertFalse(checks['nav_validated'])
        self.assertEqual(checks['route_samples'][0]['warnings'][0]['scope'],'goal_connector')
        self.assertEqual(checks['blocked_examples'][0]['nearby_floor_heights'],[0,3])
        self.assertIn('not the recorded policy',checks['blocked_examples'][0]['cause'])
        self.assertIn('Floor gaps are unknown',result['limits'])
        focus['training']['seat']=4
        mismatch=maps.fps_checks(fps_geometry(),nav(),focus)['route_checks']
        self.assertEqual(mismatch['blocked_examples'],[])
        self.assertEqual(mismatch['own_stall_status'],'unavailable')

    def test_source_adjacency_stays_directed_and_explicit_ladders_are_preserved(self):
        data=nav();data['spawns']['T'][0]['position']=[4,0,0];data['sites'][0]['center']=[0,0,0]
        result=maps.fps_checks(fps_geometry(),data,{})['route_checks']
        self.assertEqual(result['graph_unreachable'],1)
        data['nav']['edges'][0]['kind']='walk'
        self.assertEqual(maps.fps_checks(fps_geometry(),data,{})['route_checks']['graph_unreachable'],0)
        data['nav']['edges'][0].update(kind='ladder',**{'from':'b','to':'a'})
        self.assertEqual(maps.fps_checks(fps_geometry(),data,{})['route_checks']['ladder_routes'],1)

    def test_map_identity_checks_exact_versions_and_checksums(self):
        folder=self.root/'fps/agx-fps-kit/data';folder.mkdir(parents=True)
        (folder/'fps-mirage.mapdata.json').write_text(json.dumps(fps_geometry()))
        self.assertEqual(maps.geometry('fps','mirage-test')[0]['map_id'],'mirage-test')
        with self.assertRaisesRegex(ValueError,'version mismatch'):maps.geometry('fps','mirage-other')
        with self.assertRaisesRegex(ValueError,'Unknown'):maps.geometry('fps','../../mirage')
        path=self.root/'state/recordings/fps'/MID/'static.download';path.parent.mkdir(parents=True)
        path.write_text(json.dumps({'map':nav()})+'\n')
        public={'map':{'id':'mirage-test'},'source_files':{'static':{'path':str(path),
            'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}}}
        self.assertEqual(maps.load_nav(public,{'match_id':MID})['id'],'mirage-test')
        public['source_files']['static']['path']=str(self.root/'other.json')
        with self.assertRaisesRegex(ValueError,'path mismatch'):maps.load_nav(public,{'match_id':MID})
        public['source_files']['static']['path']=str(path);path.write_text('{}\n')
        with self.assertRaisesRegex(ValueError,'checksum'):maps.load_nav(public,{'match_id':MID})

    def test_station_interpolation_uses_observation_period_and_wraps_both_ways(self):
        data=circuit()
        self.assertEqual(maps.station(data,105.),maps.station(data,5.))
        self.assertEqual(maps.station(data,-5.),maps.station(data,95.))
        self.assertAlmostEqual(maps.station(data,25.)['half_width_left_m'],6.)
        self.assertEqual(maps.station(data,105.)['s_m'],5.)

    def test_incident_uses_pre_event_same_phase_telemetry_and_margin_at_sampled_station(self):
        public={'track':{'id':'highland'},'retirement_windows':[{'phase':'race','tick':100,
            'reported_reason':'damage','preceding_public_samples':[
                {'phase':'race','tick':95,'s':1.,'n':3.,'speed_mps':20.,'fuel_kg':7.,'status':'racing'},
                {'phase':'race','tick':100,'s':50.,'speed_mps':0.,'fuel_kg':7.,'status':'retired'}]}],
            'our_incidents':[{'phase':'race','tick':99,'payload':{'reason':'off_track','s':50.}}],
            'own_observed':{'status':'verified','last_recorded_decisions':[
                {'phase':'qualifying','tick':99,'self':{'s':99.,'fuel_kg':1.}},
                {'phase':'race','tick':101,'self':{'s':90.,'fuel_kg':0.}}]}}
        cards=maps.racing_incidents(circuit(),public)['incident_analysis']['events']
        retirement,incident=cards
        self.assertEqual(retirement['pre_event']['tick'],95)
        self.assertEqual(retirement['pre_event']['fuel_kg'],7.)
        self.assertEqual(retirement['sample_age_ticks'],5)
        self.assertEqual(incident['geometry']['s_m'],50.)
        self.assertAlmostEqual(incident['geometric_edge_margin_m'],-.84)
        self.assertEqual(incident['station_basis'],'reported_event')

    def test_missing_incident_telemetry_stays_unknown_and_other_tracks_are_rejected(self):
        public={'track':{'id':'highland'},'retirement_windows':[],
            'our_incidents':[{'phase':'race','tick':100,'payload':{'reason':'contact','s':70.}}]}
        card=maps.racing_incidents(circuit(),public)['incident_analysis']['events'][0]
        self.assertIsNone(card['pre_event']);self.assertIsNone(card['sample_age_ticks'])
        self.assertEqual(card['geometry']['s_m'],70.)
        public['track']['id']='parkland'
        with self.assertRaisesRegex(ValueError,'does not match'):maps.racing_incidents(circuit(),public)

    def test_cache_refreshes_for_changed_evidence_and_ui_and_model_receive_the_same_cards(self):
        folder=self.root/'racing/agx-racing-kit/data';folder.mkdir(parents=True)
        (folder/'racing-highland.mapdata.json').write_text(json.dumps(circuit()))
        public={'status':'verified','game':'racing','match_id':MID,'seat':3,'track':{'id':'highland'},
            'our_incidents':[{'phase':'race','tick':100,'payload':{'reason':'off_track','s':50.}}]}
        focus={'match_id':MID,'seat':3,'public_analysis':public,'recording':{'facts':{'track_id':'highland'}}}
        original=copy.deepcopy(focus)
        first=maps.refresh('racing',focus,self.store)
        self.assertEqual(first['status'],'ready')
        with patch.object(maps,'racing_incidents',side_effect=AssertionError('should reuse cache')):
            self.assertEqual(maps.refresh('racing',focus,self.store),first)
        awareness.begin('racing',focus,'test-model',self.store)
        shown=awareness.view('racing',{'B':{'last':focus}},self.store)['spatial']
        sent=json.loads(awareness.prompt('racing',self.store).split('\n',1)[1])['spatial']
        self.assertEqual(shown,sent);self.assertEqual(sent['input_key'],first['input_key'])
        self.assertEqual(focus,original)
        public['our_incidents'][0]['payload']['s']=60.
        updated=maps.refresh('racing',focus,self.store)
        self.assertNotEqual(updated['input_key'],first['input_key'])
        self.assertEqual(updated['incident_analysis']['events'][0]['geometry']['s_m'],60.)
        self.assertEqual(maps.read('racing','different-match',self.store)['status'],'preparing')
        self.assertEqual(maps.read('racing',MID,self.store,seat=2)['status'],'preparing')

    def test_unverified_cross_seat_evidence_cannot_create_a_ready_card(self):
        focus={'match_id':MID,'seat':3,'public_analysis':{'game':'racing','status':'verified','match_id':MID,'seat':2}}
        result=maps.refresh('racing',focus,self.store)
        self.assertEqual(result['status'],'unavailable')
        self.assertNotIn('incident_analysis',result)

    def test_new_map_evidence_reopens_planning_without_erasing_behavioral_rejection_identity(self):
        focus={'match_id':MID,'training':{'sha256':'trace'},'spatial_awareness':{'input_key':'map-v1'}}
        state={'_candidate_focus':focus};code='def act(o): return {}';book={'name':'current'}
        before=fps_context.planning_key(state,code,book)
        rejected=fps_context.rejection_key(state,code,book)
        focus['spatial_awareness']['input_key']='map-v2'
        self.assertNotEqual(fps_context.planning_key(state,code,book),before)
        self.assertEqual(fps_context.rejection_key(state,code,book),rejected)


if __name__=='__main__':unittest.main()
