"""Independent cue-gap coverage from an actual model-authored rejected patch."""
import copy
import hashlib
import json
import math
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from coach import fps_context, fps_encounters, fps_evaluation, fps_compare
from coach.loop import apply_function_replacements
from coach.fps_tactics import base_observation


class NearCueAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture=json.loads(Path(__file__).with_name('fixtures').joinpath('fps_near_cue_model_change.json').read_text())
        baseline=fixture['baseline_source']
        candidate=apply_function_replacements(baseline,'```python\n'+'\n\n'.join(fixture['model_authored_replacements'])+'\n```')
        assert hashlib.sha256(baseline.encode()).hexdigest()==fixture['baseline_sha256']
        assert hashlib.sha256(candidate.encode()).hexdigest()==fixture['candidate_sha256']
        strategy=types.ModuleType('strategy');strategy.STRATEGY=fixture['book']
        cls.audits=[]
        with patch.dict(sys.modules,{'strategy':strategy}):
            for source in (baseline,candidate):
                module=types.ModuleType('model_authored_policy')
                exec(compile(source,'captured-model-authored-policy','exec'),module.__dict__)
                if not cls.audits:cls.baseline_policy=module
                cls.audits.append(fps_encounters.calibrated_audit(module,.95))

    def test_independent_timings_preserve_original_suite_and_reveal_real_gap(self):
        before,after=self.audits
        self.assertEqual([len(a['cases']) for a in self.audits],[26,26])
        self.assertEqual([a['acquisition_steps'] for a in self.audits],[133,133])
        self.assertEqual(fps_encounters.compare(before,after),(False,False))
        near=before['near_cue']
        self.assertEqual(len(near['cases']),56)
        self.assertEqual(len(near['view_sensitivity']),2)
        self.assertEqual({r['cue_gap_ticks'] for r in near['cases']},{33,39,42,45,48,51,54})
        self.assertNotIn(30,fps_encounters.NEAR_CUE_GAPS);self.assertNotIn(36,fps_encounters.NEAR_CUE_GAPS)
        self.assertEqual((near['acquisition_steps'],near['acquired']),(687,35))
        self.assertEqual(sum(near['basis']['changed_near_cue_observations_by_gap'].values()),17)

    def test_actual_model_patch_gains_coverage_under_legal_stereo_inputs(self):
        before,after=[a['near_cue'] for a in self.audits]
        self.assertEqual((after['acquisition_steps'],after['acquired']),(285,53))
        self.assertLess(after['acquisition_steps'],before['acquisition_steps'])
        self.assertEqual(fps_encounters.compare(before,after),(True,False))
        decision=fps_encounters.compare_near_cue(before,after)
        self.assertTrue(decision['gain']);self.assertFalse(decision['regression'])
        self.assertFalse(decision['latency_tradeoff_accepted'])
        self.assertEqual(decision['selection_status'],'coverage_gain')
        self.assertEqual(decision['worst_delay_seconds'],0.)
        self.assertEqual([v['lost_acquired'] for v in decision['views']],[0,0,0])
        self.assertEqual([v['delayed_cases'] for v in decision['views']],[0,0,0])
        self.assertEqual(len(decision['views'][0]['gap_cohorts']),7)
        self.assertEqual(len(decision['views'][0]['direction_cohorts']),2)
        self.assertFalse(decision['risks'])
        # A named measurement exists without claiming proven reference priority.
        measurement=next(r for r in fps_context.development({'encounter_entry':{'baseline':self.audits[0]}})['measurements']
                         if r['id']=='encounter:near_cue_acquisition_steps')
        self.assertEqual(measurement['baseline'],687)
        self.assertNotIn('priority_domain',measurement)

    def test_current_source_refresh_snapshot_locates_cue_between_alert_and_cooldown(self):
        example=self.audits[0]['near_cue']['diagnostic_examples'][0]
        self.assertEqual(example['cue_gap_ticks'],33)
        sample=example['controller_samples'][0]
        self.assertEqual(sample['match_tick'],1233)
        before,after=sample['controller_before'],sample['controller_after']
        self.assertEqual(before['tick'],1230)
        self.assertEqual(after['tick'],1233)
        self.assertEqual(before['alert_until'],1230)
        self.assertEqual(before['sound_check_after'],1260)
        self.assertGreaterEqual(sample['match_tick'],before['alert_until'])
        self.assertLess(sample['match_tick'],before['sound_check_after'])
        self.assertEqual(after['alert_until'],before['alert_until'])
        self.assertEqual(after['sound_check_after'],before['sound_check_after'])
        self.assertEqual(after['alert_yaw'],before['alert_yaw'])
        self.assertFalse(sample['visible'])
        self.assertEqual(sample['observed_coarse_cues'][0]['distance_band'],'near')
        self.assertIn(sample['observed_coarse_cues'][0]['direction'],('left','right','center'))

    def test_refresh_metadata_uses_actual_target_bearing_in_each_rotation(self):
        # Exact live-source scenarios include both rear offsets and both yaw
        # rotations. The old +/-1.2 label was an offset from the rear axis.
        audit=self.audits[0]['near_cue']
        cases=[r for r in audit['cases'] if r['cue_gap_ticks']==33]
        self.assertEqual({(r['offset_from_rear'],r['initial_yaw']) for r in cases},
                         {(-1.2,0.),(-1.2,.7),(1.2,0.),(1.2,.7)})
        wrap=lambda value:(value+math.pi)%(2*math.pi)-math.pi
        for row in cases:
            self.assertAlmostEqual(row['bearing'],wrap(math.pi+row['offset_from_rear']))
            self.assertAlmostEqual(row['target_yaw'],wrap(row['initial_yaw']+row['bearing']))
            self.assertNotAlmostEqual(row['bearing'],row['offset_from_rear'])
        observed=[];policy=self.baseline_policy
        class Observe:
            def init(self,context):
                observed.append([]);policy.init(context)
            def act(self,observation):
                if observation.get('visible'):
                    target=observation['visible'][0];me=observation['me']
                    observed[-1].append(math.atan2(-(target['y']-me['y']),target['x']-me['x']))
                return policy.act(observation)
        replay=fps_encounters.refresh_audit(Observe(),.95,gap_ticks=33)
        covered=set()
        for row,world_angles in zip(replay['cases'],observed):
            for world_angle in world_angles:
                self.assertAlmostEqual(wrap(row['target_yaw']-world_angle),0.)
                self.assertAlmostEqual(row['bearing'],wrap(world_angle-row['initial_yaw']))
                covered.add((row['offset_from_rear'],row['initial_yaw']))
        self.assertEqual(covered,{(-1.2,0.),(-1.2,.7),(1.2,0.),(1.2,.7)})
        for example in audit['diagnostic_examples']:
            for sample in example['controller_samples']:
                self.assertAlmostEqual(sample['target_relative_error_rad'],
                                       wrap(example['target_yaw']-sample['yaw']))
                self.assertEqual(sample['visible'],abs(sample['target_relative_error_rad'])<audit['half_view_rad'])
        self.assertEqual((self.audits[0]['acquisition_steps'],audit['acquisition_steps']),(133,687))

    def compare_with_audits(self,before,after):
        def policy(*args):
            return types.SimpleNamespace(_comparison_strategy=None,_comparison_action_error=lambda action:None,
                init=lambda context:None,act=lambda observation:{},_gate_empty_errors=[])
        def combat(agent,record):record('combat',True,'unit fixture')
        with tempfile.TemporaryDirectory() as directory:
            trace=Path(directory)/'development.jsonl'
            trace.write_text(json.dumps({'type':'metadata','participants':[{'seat':0}],'rules_version':'rsi-fps-5.5'})+'\n'+
                             json.dumps({'step':0,'observation':base_observation(),'action':{}})+'\n')
            with patch.object(fps_compare,'load',side_effect=policy),\
                 patch.object(fps_compare,'calibrated_audit',side_effect=[before,after]),\
                 patch.object(fps_compare,'fit',return_value={'visibility':{'observed_half_angle_lower_bound':.94},'dt':.05,'yaw':3.,'pitch':2.}),\
                 patch.object(fps_compare,'combat_regressions',side_effect=combat),\
                 patch.object(fps_compare,'tactical_regressions'),patch.object(fps_compare,'objective_regressions'):
                return fps_compare.compare(Path(directory),Path(directory),[trace],goal='quality')

    def test_full_comparator_reports_coverage_gain_and_separate_risk_telemetry(self):
        result=self.compare_with_audits(*self.audits)
        self.assertNotIn('near_cue_acquisition',result['regressions'])
        self.assertIn('near_cue_acquisition',result['gains'])
        self.assertFalse(result['near_cue_comparison']['latency_tradeoff_accepted'])
        summary=fps_evaluation.validation_breakdown(result,'PASS syntax: ok')
        self.assertEqual(summary['acquisition_steps'],{'baseline':133,'candidate':133})
        self.assertEqual(summary['near_cue_acquisition_steps'],{'baseline':687,'candidate':285})
        self.assertEqual(summary['near_cue_acquired'],{'baseline':35,'candidate':53})
        self.assertEqual(summary['near_cue_selection']['worst_delay_seconds'],0.)

    def test_coverage_first_rejects_lost_acquisition_in_any_cone(self):
        before,after=[a['near_cue'] for a in self.audits]
        for index in range(3):
            candidate=copy.deepcopy(after)
            a=([before]+before['view_sensitivity'])[index]
            b=([candidate]+candidate['view_sensitivity'])[index]
            old,new=next((x,y) for x,y in zip(a['cases'],b['cases']) if x['acquired'])
            b['acquisition_steps']+=30-new['acquisition_steps'];new.update(acquired=False,acquisition_steps=30);b['acquired']-=1
            with self.subTest(view=index):
                decision=fps_encounters.compare_near_cue(before,candidate)
                self.assertFalse(decision['gain']);self.assertTrue(decision['regression'])

    def test_primary_coverage_gain_cannot_hide_wider_view_regressions(self):
        before,after=[a['near_cue'] for a in self.audits]
        # Lose coverage in a wider cone while the primary view improves.
        candidate=copy.deepcopy(after);a=before['view_sensitivity'][-1];b=candidate['view_sensitivity'][-1]
        for old,new in zip(a['cases'],b['cases']):
            if not old['acquired'] and new['acquired']:
                b['acquisition_steps']+=30-new['acquisition_steps'];new.update(acquired=False,acquisition_steps=30);b['acquired']-=1
        index=next(i for i,r in enumerate(a['cases']) if r['acquired'])
        self.set_steps(b,index,30,False)
        decision=fps_encounters.compare_near_cue(before,candidate)
        self.assertFalse(decision['coverage_first_eligible']);self.assertTrue(decision['regression'])
        # Keep coverage higher but make one cone's total latency worse.
        candidate=copy.deepcopy(after);b=candidate['view_sensitivity'][-1]
        for row in b['cases']:
            if row['acquired']:
                b['acquisition_steps']+=29-row['acquisition_steps'];row['acquisition_steps']=29
        decision=fps_encounters.compare_near_cue(before,candidate)
        self.assertFalse(decision['coverage_first_eligible']);self.assertTrue(decision['regression'])

    def test_near_cue_identity_and_complete_cohort_checks_cannot_be_bypassed(self):
        before,after=[a['near_cue'] for a in self.audits]
        for mutation in ('truncate','duplicate','mismatch','wider_missing','wrong_total'):
            candidate=copy.deepcopy(after)
            if mutation=='truncate':candidate['cases'].pop()
            if mutation=='duplicate':candidate['cases'][0]=copy.deepcopy(candidate['cases'][1])
            if mutation=='mismatch':candidate['cases'][0]['bearing']+=.1
            if mutation=='wider_missing':candidate['view_sensitivity'].pop()
            if mutation=='wrong_total':candidate['acquired']+=1
            with self.subTest(mutation=mutation):
                decision=fps_encounters.compare_near_cue(before,candidate)
                self.assertFalse(decision['gain']);self.assertTrue(decision['regression'])
                self.assertTrue(decision['evidence_errors'])

    @staticmethod
    def complete_coverage(audit):
        result=copy.deepcopy(audit)
        for view in [result]+result['view_sensitivity']:
            for case in view['cases']:case.update(acquired=True,acquisition_steps=10)
            view['acquired']=len(view['cases']);view['acquisition_steps']=10*len(view['cases'])
        return result

    @staticmethod
    def set_steps(view,index,steps,acquired=True):
        case=view['cases'][index]
        view['acquisition_steps']+=steps-case['acquisition_steps']
        view['acquired']+=int(acquired)-int(case['acquired'])
        case.update(acquisition_steps=steps,acquired=acquired)

    def test_primary_coverage_gain_passes_when_wider_views_are_at_ceiling(self):
        for near in (False,True):
            with self.subTest(near=near):
                source=self.audits[0]['near_cue'] if near else self.audits[0]
                after=self.complete_coverage(source);before=copy.deepcopy(after)
                self.set_steps(before,0,30 if near else 50,False)
                select=fps_encounters.compare_near_cue if near else fps_encounters.compare_contact
                decision=select(before,after)
                self.assertTrue(decision['gain']);self.assertFalse(decision['regression'])
                self.assertTrue(decision['coverage_first_eligible'])
                self.assertTrue(all(v['baseline']==v['candidate'] for v in decision['views'][1:]))

    def test_scenario_and_wider_view_order_does_not_change_the_verdict(self):
        for near in (False,True):
            with self.subTest(near=near):
                before=self.audits[0]['near_cue'] if near else self.audits[0]
                after=copy.deepcopy(self.audits[1]['near_cue'] if near else self.audits[1])
                select=fps_encounters.compare_near_cue if near else fps_encounters.compare_contact
                expected=select(before,after)
                after['view_sensitivity'].reverse()
                for view in [after]+after['view_sensitivity']:view['cases'].reverse()
                self.assertEqual(select(before,after),expected)

    def test_small_latency_tradeoff_can_pass_within_existing_direction_and_tail_bounds(self):
        for near in (False,True):
            with self.subTest(near=near):
                before=self.complete_coverage(self.audits[0]['near_cue'] if near else self.audits[0])
                self.set_steps(before,0,4)
                after=copy.deepcopy(before)
                self.set_steps(after,0,5);self.set_steps(after,1,6)
                select=fps_encounters.compare_near_cue if near else fps_encounters.compare_contact
                # Same coverage, three saved decisions, one 50ms slowdown.
                self.assertEqual(fps_encounters.compare(before,after),(False,True))
                decision=select(before,after)
                self.assertTrue(decision['gain']);self.assertFalse(decision['regression'])
                self.assertEqual(decision['selection_status'],'bounded_latency_gain')
                self.assertEqual(decision['worst_delay_seconds'],.05)
                result=self.compare_with_audits(
                    {**self.audits[0],'near_cue':before} if near else before,
                    {**self.audits[0],'near_cue':after} if near else after)
                domain='near_cue_acquisition' if near else 'encounter_entry'
                self.assertIn(domain,result['gains']);self.assertNotIn(domain,result['regressions'])

    def test_latency_average_cannot_hide_a_slower_direction_or_extended_tail(self):
        for near in (False,True):
            before=self.complete_coverage(self.audits[0]['near_cue'] if near else self.audits[0])
            select=fps_encounters.compare_near_cue if near else fps_encounters.compare_contact
            for failure in ('tail','direction','wider','lost'):
                with self.subTest(near=near,failure=failure):
                    after=copy.deepcopy(before)
                    if failure=='tail':
                        self.set_steps(after,0,11);self.set_steps(after,1,6)
                    elif failure=='direction':
                        self.set_steps(after,0,9);self.set_steps(after,1,9);self.set_steps(after,2,9)
                        # A different direction becomes slower even though the total improves.
                        index=next(i for i,r in enumerate(after['cases']) if r['cue']!=after['cases'][0]['cue'])
                        self.set_steps(after,index,11)
                    elif failure=='wider':
                        self.set_steps(after,0,6);self.set_steps(after['view_sensitivity'][0],0,11)
                    else:self.set_steps(after,0,30 if near else 50,False)
                    decision=select(before,after)
                    self.assertFalse(decision['gain']);self.assertTrue(decision['regression'])

    def test_unchanged_or_tiny_changes_do_not_manufacture_a_gain(self):
        for near in (False,True):
            before=self.complete_coverage(self.audits[0]['near_cue'] if near else self.audits[0])
            select=fps_encounters.compare_near_cue if near else fps_encounters.compare_contact
            for saved in (0,1,2):
                with self.subTest(near=near,saved=saved):
                    after=copy.deepcopy(before);self.set_steps(after,0,10-saved)
                    decision=select(before,after)
                    self.assertFalse(decision['gain']);self.assertFalse(decision['regression'])

    def test_full_comparator_recognizes_non_regressing_acquisition_gain(self):
        before=copy.deepcopy(self.audits[0]);after=copy.deepcopy(before)
        near=after['near_cue']
        case=next(r for r in near['cases'] if r['acquired'] and r['acquisition_steps']>=3)
        case['acquisition_steps']-=3;near['acquisition_steps']-=3
        result=self.compare_with_audits(before,after)
        self.assertIn('near_cue_acquisition',result['gains'])
        self.assertNotIn('near_cue_acquisition',result['regressions'])
        # Existing and wider-cone protections still veto a candidate with gain.
        after['cases'][0]['acquisition_steps']+=1
        after['near_cue']['view_sensitivity'][0]['cases'][0]['acquisition_steps']+=1
        regressed=self.compare_with_audits(before,after)
        self.assertIn('encounter_entry',regressed['regressions'])
        self.assertIn('near_cue_acquisition',regressed['regressions'])


if __name__=='__main__':unittest.main()
