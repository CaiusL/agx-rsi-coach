import copy
import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from coach import loop, racing_match_data, racing_pace, racing_workflow
from coach.config import load
from coach.omlx import OmlxError

MID='24a0fa67-86c1-4f32-be26-afd5d4039a48'


def fixture():
    metadata={'game_id':'racing','rules_version':'rsi-racing-4.4','track':{'id':'test','length_m':1000},
              'cars':[{'seat':s,'design_summary':{'fuel_load_kg':12,'front_wing':23}} for s in (0,3)]}
    scene=[{'type':'initial_metadata','metadata':metadata},{'type':'terminal_metadata','metadata':metadata}]
    events=[{'tick':64,'phase':'race','kind':'retired','seats':[3],'payload':{'reason':'damage','lap':0}},
            {'tick':66,'phase':'race','kind':'finished','seats':[0],'payload':{'position':1,'total_time_s':1,'lap':4}},
            {'tick':66,'phase':'race','kind':'race_closed','seats':[],'payload':{}}]
    frames=[]
    for tick,phase,wet,status,fuel in [(0,'qualifying',0.,'racing',12.),(3,'qualifying',1.,'racing',11.),
        (60,'race',0.,'racing',12.),(63,'race',0.,'racing',11.7),(66,'race',1.,'retired',11.7)]:
        frames.append({'game_id':'racing','tick':tick,'time':tick/60,'phase':phase,
            'weather':{'condition':'wet' if wet else 'dry','track_wetness':wet},
            'cars':[{'seat':3,'status':status,'speed_mps':22.,'fuel_kg':fuel,'ers_soc_mj':2.,
                     'tyre_wear':[.01]*4,'compound':'soft','lap':0}]})
    return {'static':scene,'events':events,'frames':frames}


class RacingDataTests(unittest.TestCase):
    def test_section_comparison_matches_lap_compound_and_weather(self):
        passages = racing_pace.Passages(1500)
        for seat, step in ((3, 2), (0, 4)):
            for lap, wet in ((1, .30), (2, .51 if seat == 0 else .45)):
                car = {'seat':seat, 'lap':lap, 'status':'racing', 'in_pit':False, 'compound':'soft'}
                for i, station in enumerate(range(240, 530, step)):
                    passages.observe({**car, 's':station}, {**car, 's':station+step}, i*.05, (i+1)*.05, wet)
        result = passages.compare(3, {'0':{'final_position':1,'classified':True,'completed_laps':4}},
            {'3':[{'to_completed_laps':1,'elapsed_from_lights_out_bounds_s':[150.,150.1]}],
             '0':[{'to_completed_laps':1,'elapsed_from_lights_out_bounds_s':[120.,120.1]}]}, {}, [])
        reference = result['references'][0]
        self.assertEqual(reference['same_lap_crossings'][0]['deficit_s'], 30.)
        self.assertEqual(reference['matched_section_passages'], 1)
        self.assertEqual(reference['largest_section_deficits'],
                         [{'station_m':[250,500], 'matched_laps':1, 'median_deficit_s':3.12}])

    def analyze(self,payload):
        with tempfile.TemporaryDirectory() as tmp:
            files={k:Path(tmp)/k for k in payload}
            for kind,records in payload.items():
                raw=''.join(json.dumps(r)+'\n' for r in records).encode()
                files[kind].write_bytes(gzip.compress(raw) if kind=='frames' else raw)
            with patch.object(racing_match_data.training,'paths',return_value=(Path(tmp)/'absent',Path(tmp)/'absent-summary')):
                return racing_match_data.analyze(files,{'match_id':MID,'seat':3})

    def test_retirement_uses_own_weather_and_fuel_before_global_weather_changes(self):
        result=self.analyze(fixture());window=result['retirement_windows'][0]
        self.assertEqual(window['reported_reason'],'damage')
        self.assertTrue(all(p['wetness']==0 for p in window['preceding_public_samples']))
        self.assertEqual(window['preceding_public_samples'][-1]['fuel_kg'],11.7)
        self.assertEqual(result['winner_seat'],0)
        self.assertEqual(result['telemetry_by_seat_and_phase']['3']['race']['weather_seconds'],{'dry':.05})
        self.assertEqual(result['weather_by_phase']['race']['end'],'wet')
        self.assertIsNone(result['telemetry_by_seat_and_phase']['3']['race']['min_tyre_temp_c_mean'])

    def test_qualifying_and_race_fuel_are_not_mixed(self):
        data=fixture()
        for frame in data['frames']:
            frame['cars'][0]['tyre_temp_c']=[40.,50.] if frame['phase']=='qualifying' else [70.,80.]
        result=self.analyze(data);phases=result['telemetry_by_seat_and_phase']['3']
        self.assertEqual(phases['qualifying']['fuel_min_kg'],11.)
        self.assertEqual(phases['race']['fuel_min_kg'],11.7)
        self.assertEqual(phases['qualifying']['min_tyre_temp_c_mean'],40.)
        self.assertEqual(phases['race']['min_tyre_temp_c_mean'],70.)
        self.assertEqual(phases['race']['max_tyre_temp_c_mean'],80.)

    def test_missing_terminal_scene_and_incomplete_frames_fail(self):
        data=fixture();data['static'].pop()
        with self.assertRaisesRegex(ValueError,'Incomplete'):self.analyze(data)
        data=fixture();data['frames'].pop()
        with self.assertRaisesRegex(ValueError,'Incomplete'):self.analyze(data)

    def test_non_fastest_laps_get_crossing_ranges_and_public_pit_timing(self):
        data=fixture();race=copy.deepcopy(data['frames'][2]);data['frames']=data['frames'][:2]
        for tick,lap in [(60,0),(63,1),(66,1),(69,2),(72,2)]:
            row=copy.deepcopy(race);row.update(tick=tick,time=tick/60)
            row['cars'][0]['lap']=lap;data['frames'].append(row)
        data['events']=[{'tick':3,'time':.05,'phase':'qualifying','kind':'qualifying_lap','seats':[3],
            'payload':{'valid':True,'lap_time_s':.05}},
            {'tick':60,'time':1.,'phase':'race','kind':'lights_out','seats':[],'payload':{}},
            {'tick':66,'time':1.1,'phase':'race','kind':'pit_exit','seats':[3],
             'payload':{'old_compound':'soft','new_compound':'medium'}},*data['events'][1:]]
        data['events'][-1]['tick']=72
        result=self.analyze(data);segments=result['race_control_line_segments_by_seat']['3']
        self.assertEqual(result['our_result']['race_laps_seen'],[])
        self.assertEqual(segments[0]['segment_duration_bounds_s'],[0.,.05])
        self.assertEqual(segments[1]['segment_duration_bounds_s'],[.05,.15])
        self.assertEqual(segments[1]['to_completed_laps'],2)
        self.assertEqual(result['pit_timeline_by_seat']['3'][0]['elapsed_from_lights_out_s'],.1)

    def test_crossing_gaps_and_missing_start_do_not_invent_lap_durations(self):
        data=fixture();race=copy.deepcopy(data['frames'][2]);data['frames']=data['frames'][:2]
        for tick,lap in [(60,0),(120,1),(123,2),(126,3)]:
            row=copy.deepcopy(race);row.update(tick=tick,time=tick/60)
            row['cars'][0]['lap']=lap;data['frames'].append(row)
        data['events'][-1]['tick']=126
        result=self.analyze(data);segments=result['race_control_line_segments_by_seat']['3']
        self.assertIsNone(segments[0]['crossing_time_bounds_s'])
        self.assertIsNone(segments[1]['segment_duration_bounds_s'])
        self.assertEqual(segments[2]['segment_duration_bounds_s'],[0.,.1])
        self.assertTrue(all(row['elapsed_from_lights_out_bounds_s'] is None for row in segments))

    def test_backwards_frame_clock_is_rejected(self):
        data=fixture();data['frames'][2]['tick']=1
        with self.assertRaisesRegex(ValueError,'Non-monotonic'):self.analyze(data)

    def test_qualifying_brake_stall_is_reported_separately_from_race_controls(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);files={kind:folder/kind for kind in fixture()}
            for kind,records in fixture().items():
                files[kind].write_text(''.join(json.dumps(row)+'\n' for row in records))
            raw=folder/'own.jsonl'
            raw.write_text(''.join(json.dumps(row)+'\n' for row in [
                {'observation':{'phase':'qualifying','self':{'speed_mps':0.002},
                    'preview':{'columns':['distance_m','grade'],'rows':[[15.,-.1],[30.,-.05]]}},
                 'action':{'throttle':0,'brake':1}},
                {'observation':{'phase':'race','self':{'speed_mps':30}},
                 'action':{'throttle':.5,'brake':0}}]))
            verified={'status':'verified','version_id':'version','source_hash':'source',
                      'calls':2,'counts':{},'phases':{'qualifying':1,'race':1}}
            with patch.object(racing_match_data.training,'paths',return_value=(raw,folder/'summary')),\
                 patch.object(racing_match_data.training,'summarize',return_value=verified):
                result=racing_match_data.analyze(files,{'match_id':MID,'seat':3})
            controls=result['own_observed']['phase_controls']
            self.assertEqual(controls['qualifying']['full_brake_no_throttle_calls'],1)
            self.assertEqual(controls['qualifying']['stationary_calls'],1)
            self.assertEqual(controls['race']['full_brake_no_throttle_calls'],0)
            contract=result['own_observed']['observation_contract_by_phase']
            self.assertEqual(contract['qualifying']['preview_sample_count'],2)
            self.assertEqual(contract['qualifying']['ahead_distance_range_m'],[15.,30.])
            self.assertIsNone(contract['race']['preview_sample_count'])

    def test_racing_diagnosis_cannot_omit_evidence_plan_and_uncertainty(self):
        answer=json.dumps({'comparison':'row A vs B','change':'one field','hypothesis':'unproven'})
        with patch.object(loop,'chat_text',return_value=answer):
            with self.assertRaisesRegex(OmlxError,'validation plan'):
                loop.diagnose(load(),'racing',[{'role':'user','content':'race evidence'}])

    def test_history_uses_actual_values_instead_of_strategy_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);record={'played_strategy':{'name':'fuel7-front20','fuel_load_kg':12,'front_wing':23},
                'result':{'match_id':MID,'created_at':'2026-11-15T04:00:00Z',
                          'recording':{'facts':{'track_id':'crossover','finished':False,
                          'retirements':[{'phase':'race','reason':'damage'}]}}}}
            (folder/(MID+'.json')).write_text(json.dumps(record));facts=racing_workflow.survival_evidence(folder)
            self.assertEqual(facts['tracks']['crossover']['not_finished'],1)
            self.assertEqual(facts['tracks']['crossover']['recent_runs'][0]['played_fields']['fuel_load_kg'],12)
            ledger=racing_workflow.coverage({},folder)
            self.assertTrue(ledger['survival_priority'])
            self.assertFalse(ledger['car_exploration_due'])
