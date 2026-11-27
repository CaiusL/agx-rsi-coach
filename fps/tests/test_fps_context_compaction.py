"""Model context sampling must preserve verdicts, timing evidence and identity."""
import copy
import json
import unittest
from unittest.mock import patch

from coach import fps_context, fps_evaluation, hybrid_ml, fps_code_quality, map_catalog, fps_workflow, fps_engine_audio


def suite(count, near=False):
    cases=[{'cue':'refresh_left' if near else 'left','bearing':1.2,
            'initial_yaw':i/10,'acquired':False,'acquisition_steps':30,
            **({'cue_gap_ticks':(33,39,42,45,48,51,54)[i%7]} if near else {})}
           for i in range(count)]
    samples=[{'step':step,'match_tick':1233+step*3,'observed_coarse_cues':[
        {'type':'footstep','direction':'right','distance_band':'near'}],
        'controller_before':{'tick':1230,'alert_until':1230,'sound_check_after':1260},
        'controller_after':{'tick':1233,'alert_until':1230,'sound_check_after':1260},
        'yaw_rate':0} for step in (0,10,20,29)]
    result={'cases':cases,'acquired':0,'acquisition_steps':count*30,'half_view_rad':.95,
            'diagnostic_examples':[{**cases[0],'controller_samples':samples}],
            'limits':'Synthetic angular acquisition, not race or match outcomes.'}
    if near:result['basis']={'match_id':'owned-match','trace_sha256':'owned-trace',
                             'changed_near_cue_observations_by_gap':{33:1,39:5}}
    return result


def assessment():
    baseline=suite(26);baseline['lower_bound_steps']=100
    baseline['information_reference_admissible']=False
    baseline['information_reference_gain']=False
    baseline['near_cue']=suite(56,True)
    baseline['view_sensitivity']=[suite(26) for _ in range(2)]
    baseline['near_cue']['view_sensitivity']=[suite(56,True) for _ in range(2)]
    candidate=copy.deepcopy(baseline)
    for audit in (candidate,candidate['near_cue'],*candidate['view_sensitivity'],
                  *candidate['near_cue']['view_sensitivity']):
        audit['cases'][0]['acquisition_steps']+=7
        audit['cases'][1]['acquisition_steps']-=3
        audit['acquisition_steps']+=4
    return {'ok':False,'reasons':['Per-case acquisition regression'],
            'gains':[],'regressions':['encounter_entry','near_cue_acquisition'],
            'encounter_entry':{'baseline':baseline,'candidate':candidate},'traces':[]}


class ContextCompactionTests(unittest.TestCase):
    def test_utility_packet_keeps_case_deltas_and_current_nonzero_baseline(self):
        baseline={'protected_entries':1,'limits':'reference only','cases':[
            {'name':'case-'+str(i),'inventory_available':i<4,'protected_entry':i==0,'arrived':True} for i in range(6)]}
        measured=fps_context.development({'utility_entry':{'baseline':baseline}})
        measured['measurements'][0]['priority_domain']='utility_entry'
        delta=[{'name':'case-0','stage':'released','exposure_saved_s':None}]
        coverage={'status':'measured','source_sha256':'tested','sites':[],'cases':[]}
        assessment={'ok':False,'evaluation_version':fps_evaluation.VERSION-1,'reasons':['No measured gain'],'utility_entry':{'baseline':baseline,'candidate':baseline},
            'utility_comparison':{'baseline':1,'candidate':1,'gain':False,'case_deltas':delta,'source_coverage':coverage}}
        source='def act(o):return {}'; book={'name':'test'}
        state={'phase':'play_A','A':{'code':source,'strategy':book,'last':{'match_id':'correct'}},
            'B':{'last':{'match_id':'stale'}},'fps_baseline_evidence':measured,
            'fps_navigation_request':{'goal':'Finish the utility study using the supplied effect measurements.',
                'utility_entry_match_id':'correct'},
            'fps_planning':{'measurement':{'id':'utility:protected_entries','baseline':1,'expected':2}},
            'behavior_feedback':fps_evaluation.report(assessment)}
        fps_workflow.record(state,{'code':source,'strategy':book},assessment,False)
        self.assertEqual(state['fps_experiments'][-1]['observed_utility']['case_deltas'],delta)
        sound={'status':'measured','match_id':'correct','counts':{'exact_decisions':100},
               'rules':{'center_sine_threshold':.2},'emitter_timing_validated':False}
        with patch.object(hybrid_ml,'enabled',return_value=False),patch.object(fps_engine_audio,'evidence',return_value=sound):
            packet=json.loads(fps_context.evidence(state,source,book).split('\n',1)[1])
        self.assertEqual(packet['sound_delivery'],sound)
        self.assertEqual(packet['latest_match']['id'],'correct')
        self.assertEqual(packet['operator_request']['goal'],state['fps_navigation_request']['goal'])
        self.assertEqual(packet['operator_request']['source_match_id'],'correct')
        self.assertEqual(packet['reference_dynamics']['fuse_seconds']['flashbang'],1.5)
        self.assertEqual(packet['current_evaluation']['measurements'][0]['baseline'],1)
        self.assertEqual(len(packet['current_evaluation']['measurements'][0]['cases']),6)
        self.assertEqual(packet['last_rejection']['utility_outcome']['case_deltas'],delta)
        self.assertEqual(packet['last_rejection']['utility_outcome']['source_coverage'],coverage)
        self.assertEqual(packet['attempt_memory'][-1]['observed']['candidate'],1)
        self.assertEqual(packet['attempt_memory'][-1]['evaluation_scope'],'historical_version')
        self.assertEqual(packet['last_rejection']['evaluation_version'],fps_evaluation.VERSION-1)
        self.assertEqual(packet['current_evaluation']['evaluation_version'],fps_evaluation.VERSION)
        self.assertNotIn('map_catalog',packet)

    def test_operator_rerun_needs_current_match_evaluator_source_and_book(self):
        import hashlib
        source='def act(o):return {}'
        rerun={'match_id':'m','evaluation_version':fps_evaluation.VERSION,'evaluator_sha256':'evaluator',
               'source_sha256':hashlib.sha256(source.encode()).hexdigest(),'functional_book_sha256':fps_context.book_key({}),
               'summary':'Independent local rerun recorded zero effects.'}
        bad=[{**rerun,k:v} for k,v in [('match_id','other'),('evaluator_sha256','older'),('source_sha256','f'*64),
             ('evaluation_version',fps_evaluation.VERSION-1),('functional_book_sha256','0'*64)]]
        with patch.object(fps_context,'evaluator_fingerprint',return_value='evaluator'):
            self.assertEqual(fps_context._utility_reruns([*bad,rerun],'m',source,{},[]),[rerun])
            old={**rerun,'source_sha256':'c'*64}
            history=[{'basis_match_id':'m','source_sha256':old['source_sha256'],'functional_book_sha256':old['functional_book_sha256']}]
            self.assertEqual(fps_context._utility_reruns([old],'m',source,{},history),[old])

    def test_utility_headroom_follows_role_coverage_and_control_count(self):
        contexts=('attacker_carrier','defender_retake','attacker_support','defender_preplant')
        cases=[{'name':f'{context}-{i}','objective_context':context,'starting_bomb_state':'unknown',
            'objective_checkpoints':{'followup_access':False},'inventory_available':i<2,'protected_entry':i==0}
            for context in contexts for i in range(3)]
        evidence=fps_context.development({'utility_entry':{'baseline':{
            'protected_entries':4,'cases':cases,'limits':'surrogate'}}})
        measure=evidence['measurements'][0]
        self.assertEqual((measure['opportunities'],measure['remaining_eligible_cases'],measure['case_count']),(8,4,12))
        self.assertEqual(measure['role_coverage']['defender_preplant'],{'eligible':2,'protected':1,'controls':1})

    def test_evaluator_only_change_invalidates_rejection_and_planning_on_same_match(self):
        state={'phase':'play_A','A':{'last':{'match_id':'current'}}};source='def act(o):return {}'
        with patch.object(fps_context,'evaluator_fingerprint',return_value='old'):
            before=[key(state,source,{}) for key in (fps_context.rejection_key,fps_context.planning_key)]
        with patch.object(fps_context,'evaluator_fingerprint',return_value='new'):
            self.assertTrue(all(key(state,source,{})!=old for key,old in
                zip((fps_context.rejection_key,fps_context.planning_key),before)))

    def test_retry_memory_pairs_prediction_with_named_map_and_rectangle_results(self):
        source='def act(o): return {}';book={'name':'live'}
        prediction={'id':'map_navigation:arrival_steps','baseline':2400,'expected':2200}
        state={'phase':'play_B','B':{'code':source,'strategy':book,'live_hash':'live','last':{'match_id':'m'}},
               'fps_planning':{'measurement':prediction}}
        mapped={'gain':False,'arrival_steps':{'baseline':2400,'candidate':2400}}
        rectangular={'gain':False,'arrival_steps':{'baseline':3105,'candidate':3105}}
        with patch.object(fps_context,'rejection_key',return_value='rejection'):
            fps_workflow.record(state,{'id':'candidate','code':source,'strategy':book},
                {'ok':False,'changed_actions':0,'map_navigation_comparison':mapped,'navigation_comparison':rectangular},False)
        row=state['fps_experiments'][-1]
        self.assertEqual(row['prediction'],prediction);self.assertEqual(row['changed_actions'],0)
        self.assertEqual(row['observed_map_navigation'],mapped);self.assertEqual(row['observed_navigation'],rectangular)

    def test_map_prediction_receives_map_verdict_instead_of_rectangle_score(self):
        comparison={'gain':False,'compatible':True,'arrived':{'baseline':0,'candidate':0},
                    'arrival_steps':{'baseline':2400,'candidate':2400},'lost_cases':[]}
        before={'status':'measured','map_id':'mirage','geometry_sha256':'map-geometry',
                'arrived':0,'arrival_steps':2400,'errors':0,'cases':[{'id':'map-case','arrived':False,
                'steps':1200,'end_distance_m':85.,'controller_samples':[{'step':1},{'step':600},{'step':1200}]}]}
        result={'ok':False,'changed_actions':0,'reasons':['No measured gain'],
                'navigation_comparison':{'arrival_steps':{'baseline':3105,'candidate':3105}},
                'map_navigation_comparison':comparison,'map_navigation':{'baseline':before,'candidate':copy.deepcopy(before)}}
        original=copy.deepcopy(result);compact=fps_context.feedback(fps_evaluation.report(result))
        self.assertEqual(compact['map_navigation_comparison'],comparison)
        self.assertEqual(compact['navigation_comparison']['arrival_steps']['baseline'],3105)
        self.assertEqual(compact['map_navigation']['candidate']['arrival_steps'],2400)
        self.assertEqual(compact['map_navigation']['candidate']['map_id'],'mirage')
        self.assertEqual(compact['map_navigation']['candidate']['cases'][0]['controller_samples'],[{'step':1},{'step':1200}])
        self.assertEqual(result,original)

    def test_paired_feedback_keeps_each_suite_and_wider_view_regressions(self):
        full=assessment();before=copy.deepcopy(full)
        feedback=fps_context.feedback(fps_evaluation.report(full))
        entry=feedback['encounter_entry']
        self.assertEqual(full,before)
        self.assertEqual(entry['baseline']['acquisition_steps'],780)
        self.assertEqual(entry['candidate']['near_cue']['acquisition_steps'],1684)
        self.assertEqual(feedback['regressions'],full['regressions'])
        for comparison in entry['suite_comparisons']:
            self.assertEqual(comparison['regressed_cases'],1)
            self.assertEqual(comparison['improved_cases'],1)
            self.assertEqual(comparison['worst_changed_cases'][0]['delta_steps'],7)
            for wider in comparison['wider_views']:
                self.assertEqual(wider['regressed_cases'],1)
                self.assertEqual(wider['improved_cases'],1)
        near=entry['suite_comparisons'][1]
        self.assertEqual(near['baseline_cases'],56)
        self.assertEqual(near['cue_gap_ticks'],[33,39,42,45,48,51,54])
        self.assertEqual(near['basis']['trace_sha256'],'owned-trace')

    def test_measurement_sampling_preserves_gate_values_and_cue_arrival_state(self):
        development=fps_context.development(assessment());original=copy.deepcopy(development)
        packet=fps_context._development_packet(development)
        self.assertEqual(development,original)
        near=next(r for r in packet['measurements'] if r['id']=='encounter:near_cue_acquisition_steps')
        full=next(r for r in original['measurements'] if r['id']==near['id'])
        for key in ('baseline','minimum_gain','strict','direction','preserve','basis','limits'):
            self.assertEqual(near[key],full[key])
        self.assertEqual(near['case_count'],56)
        self.assertLessEqual(len(near['cases']),3)
        self.assertEqual(near['cue_gap_ticks'],[33,39,42,45,48,51,54])
        first=near['diagnostic_examples'][0]['controller_samples'][0]
        self.assertEqual(first,full['diagnostic_examples'][0]['controller_samples'][0])
        self.assertLess(first['match_tick'],first['controller_before']['sound_check_after'])
        self.assertEqual(near['diagnostic_examples'][0]['controller_sample_count'],4)

    def test_small_development_packet_is_unchanged(self):
        tiny={'measurements':[{'id':'aim','baseline':.04,'minimum_gain':.001}],
              'quality_audits':[{'trace':'development'}]}
        self.assertEqual(fps_context._development_packet(tiny),tiny)

    def test_changed_case_keeps_relative_world_and_rear_offset_frames(self):
        before={'cue':'refresh_left','bearing':1.94,'initial_yaw':.7,'cue_gap_ticks':33,
                'offset_from_rear':-1.2,'target_yaw':2.64,'bearing_frame':'Relative to initial_yaw; target_yaw is world.',
                'acquired':False,'acquisition_steps':30}
        after={**before,'acquired':True,'acquisition_steps':12}
        sample=fps_context._case_comparison([before],[after])['worst_changed_cases'][0]
        for key in ('bearing','offset_from_rear','target_yaw','bearing_frame','initial_yaw'):
            self.assertEqual(sample[key],before[key])

    def test_coverage_first_risk_and_cohorts_survive_report_round_trip(self):
        from fps.tests.test_fps_near_cue_acceptance import NearCueAcceptanceTests
        from coach import fps_encounters
        NearCueAcceptanceTests.setUpClass()
        before,after=[audit['near_cue'] for audit in NearCueAcceptanceTests.audits]
        # Add one controlled delay to an otherwise improving measured pair,
        # so this test exercises the risk body as well as the cohort counts.
        after=copy.deepcopy(after)
        index=next(i for i,r in enumerate(before['cases']) if r['acquired'] and r['acquisition_steps']<10)
        NearCueAcceptanceTests.set_steps(after,index,before['cases'][index]['acquisition_steps']+20)
        decision=fps_encounters.compare_near_cue(before,after)
        original=copy.deepcopy(decision)
        feedback=fps_context.feedback(fps_evaluation.report({'ok':True,'near_cue_comparison':decision}))
        retained=feedback['near_cue_comparison']
        self.assertEqual(retained,decision)
        self.assertEqual(decision,original)
        self.assertTrue(retained['latency_tradeoff_accepted'])
        self.assertEqual(retained['worst_delay_seconds'],1.)
        self.assertEqual(len(retained['views'][0]['gap_cohorts']),7)
        self.assertTrue(retained['risks'])

    def test_large_policy_diagnostics_bound_cohorts_without_hiding_decision_or_risk(self):
        comparison={'selection_status':'rejected','coverage_first_eligible':False,
                    'worst_delay_seconds':1.5,'risks':['Delay matters.'],'evidence_errors':['Incomplete cohorts'],
                    'policy':'Near-only policy','limitation':'No win-rate estimate.',
                    'views':[{'gap_cohorts':[{'cue_gap_ticks':i,'delayed_cases':i} for i in range(20)],
                              'direction_cohorts':[]} for _ in range(5)]}
        original=copy.deepcopy(comparison)
        compact=fps_context._near_policy_feedback(comparison)
        self.assertEqual(comparison,original)
        self.assertEqual(compact['view_count'],5)
        self.assertEqual(len(compact['views']),3)
        self.assertEqual(compact['views'][0]['gap_cohorts_count'],20)
        self.assertEqual(compact['views'][0]['gap_cohorts'][0]['delayed_cases'],19)
        for key in ('selection_status','coverage_first_eligible','worst_delay_seconds','risks','evidence_errors','policy','limitation'):
            self.assertEqual(compact[key],comparison[key])

    def test_generation_packet_keeps_full_state_and_named_near_history(self):
        full=assessment();development=fps_context.development(full)
        history={'name':'previous','observed_acquisition':{'baseline':{'acquisition_steps':780}},
                 'observed_near_cue_acquisition':{'baseline':{'acquisition_steps':1680},
                                                  'candidate':{'acquisition_steps':1684}}}
        state={'fps_baseline_evidence':development,'behavior_feedback':fps_evaluation.report(full),
               'fps_experiments':[history]}
        original=copy.deepcopy(state)
        with patch.object(hybrid_ml,'enabled',return_value=False),\
             patch.object(fps_code_quality,'evidence',return_value={}),\
             patch.object(map_catalog,'evidence',return_value={}):
            text=fps_context.evidence(state,'def act(o): return {}',{'name':'live'})
        packet=json.loads(text.split('\n',1)[1])
        self.assertEqual(state,original)
        self.assertEqual(packet['attempt_memory'][0]['observed_near_cue_acquisition'],history['observed_near_cue_acquisition'])
        self.assertEqual(packet['current_source']['name'],'live')
        self.assertEqual(len(packet['current_source']['sha256']),64)
        self.assertLess(len(text),25000)
        self.assertTrue(any('Preserve objective, runtime and calibrated aim protections' in r
                            for r in packet['selection_contract']))


if __name__=='__main__':unittest.main()
