import math
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from coach.fps_quality import fit
from coach.fps_encounters import calibrated_audit,compare
from coach import fps_context, fps_encounters
from coach.fps_tactics import tactical_regressions
from tests.test_encounters_and_maps import CuePolicy


class VisibilityCalibrationTests(unittest.TestCase):
    def test_awareness_uses_the_requested_view_bound_and_respects_purchase_style(self):
        class Recorder:
            def init(self,context):self.yaws=[];observations.append(self.yaws)
            def act(self,observation):
                self.yaws.append(observation)
                return {'yaw_rate':1.}
        for cone in (.95,1.2):
            with self.subTest(cone=cone), patch('coach.fps_tactics.navigation_view_alignment'):
                observations=[];checks=[]
                tactical_regressions(Recorder(),lambda n,ok,d:checks.append((n,d)),half_view=cone,full_rifle=False)
                self.assertEqual(len(checks),3)
                self.assertTrue(all(name.startswith('awareness_') for name,_ in checks))
                for episode in observations:
                    for obs in episode:
                        if obs['visible']:
                            target=obs['visible'][0];me=obs['me']
                            bearing=math.atan2(-(target['y']-me['y']),target['x']-me['x'])
                            error=(bearing-me['yaw']+math.pi)%(2*math.pi)-math.pi
                            self.assertLess(abs(error),cone)
                first=next(obs for obs in observations[1] if obs['visible'])
                first_error=abs(math.pi/2-first['me']['yaw'])
                self.assertGreater(first_error,.5)
                if cone>1:self.assertGreater(first_error,.95)
                self.assertTrue(all(f'half-angle={cone}' in detail for _,detail in checks))

    def test_legal_observation_contradicts_the_old_narrow_view_assumption(self):
        angle=.94
        obs={'phase':'live','me':{'alive':True,'x':0.,'y':0.,'yaw':0.},
             'visible':[{'alive':True,'x':10*math.cos(angle),'y':-10*math.sin(angle)}]}
        result=fit([{'observation':obs}])['visibility']
        self.assertAlmostEqual(result['observed_half_angle_lower_bound'],angle)
        self.assertEqual(result['samples'],1)
        self.assertGreater(result['observed_half_angle_lower_bound'],.45)

    def test_reference_uses_coarse_cues_not_oracle_bearings(self):
        result=calibrated_audit(CuePolicy(True),.96)
        self.assertEqual(result['information_reference_steps'],result['acquisition_steps'])
        self.assertTrue(result['information_reference_admissible'])
        self.assertFalse(result['information_reference_gain'])
        evidence=fps_context.development({'encounter_entry':{'baseline':result}})
        self.assertFalse(any(r.get('priority_domain') for r in evidence['measurements']))

    def test_current_source_reference_trades_cases_and_does_not_force_encounter_priority(self):
        self.enterContext(patch('coach.validation_policy.mode',return_value='strict'))
        # Captured from the exact counted FPS v8 source, not an invented policy.
        packet=json.loads(Path(__file__).with_name('fixtures').joinpath('fps_v8_encounter_audit.json').read_text())
        baseline=packet['audit']
        self.assertEqual(packet['source_sha256'],'387dde0e2e49aa5c10ff603dafb4915f9993031eddf2d43eda84d21067262d1a')
        self.assertEqual((baseline['acquisition_steps'],baseline['information_reference_steps']),(149,146))
        self.assertFalse(baseline['information_reference_admissible'])
        self.assertTrue(baseline['information_reference_regressions'])
        evidence=fps_context.development({'encounter_entry':{'baseline':baseline},'traces':[{
            'trace':'development','split':'development',
            'quality':{'baseline':{'aim_samples':524,'mean_aim_error_rad':.039899491714729306}}}]})
        encounter=next(r for r in evidence['measurements'] if r['id']=='encounter:acquisition_steps')
        self.assertEqual(encounter['physical_lower_bound_steps'],110)
        self.assertEqual(encounter['information_reference_steps'],146)
        self.assertNotIn('priority_domain',encounter)
        code='def fight(o):\n    return True\n'
        plan={'decision':'implement','function':'fight','source_quote':'return True',
            'rejection_review':'The reference aggregate gain regresses individual cases; inspect measured aim error.',
            'measurement':{'id':'development:mean_aim_error_rad','baseline':.039899491714729306,'expected':.038}}
        self.assertEqual(fps_context.validate_plan(plan,code,evidence['measurements']),'implement')
        self.assertEqual(fps_context.generation_source(code,{'fps_baseline_evidence':evidence}),code)

    def test_legacy_audit_needs_positive_reference_proof_for_priority(self):
        baseline={'acquisition_steps':149,'lower_bound_steps':110,'information_reference_steps':142}
        measurement=fps_context.development({'encounter_entry':{'baseline':baseline}})['measurements'][0]
        self.assertNotIn('priority_domain',measurement)
        self.assertFalse(measurement['information_reference_admissible'])

    def test_reference_gain_must_pass_wider_view_per_case_comparison(self):
        before={'half_view_rad':.95,'acquired':1,'acquisition_steps':10,'cases':[{'cue':'back','bearing':2.5,'initial_yaw':0.,'acquisition_steps':10}],
            'lower_bound_steps':1,'diagnostic_examples':[]}
        after={**copy.deepcopy(before),'acquisition_steps':5,'cases':[{**before['cases'][0],'acquisition_steps':5}]}
        wider_before={**copy.deepcopy(before),'acquisition_steps':4,'cases':[{**before['cases'][0],'acquisition_steps':4}]}
        wider_after={**copy.deepcopy(before),'acquisition_steps':6,'cases':[{**before['cases'][0],'acquisition_steps':6}]}
        empty={'cases':[],'acquired':0,'acquisition_steps':0,'diagnostic_examples':[]}
        with patch.object(fps_encounters,'audit',side_effect=[before,after,wider_before,wider_after,wider_before,wider_after]),\
             patch.object(fps_encounters,'refresh_audit',return_value=empty):
            result=calibrated_audit(CuePolicy(True),.95)
        self.assertEqual(result['information_reference_steps'],5)
        self.assertFalse(result['information_reference_admissible'])
        self.assertFalse(result['information_reference_gain'])
        self.assertEqual(len(result['information_reference_regressions']),2)
        self.assertFalse(any(r.get('priority_domain') for r in fps_context.development({'encounter_entry':{'baseline':result}})['measurements']))

    def test_non_regressing_reference_gain_retains_encounter_priority(self):
        result=calibrated_audit(CuePolicy(False),.96)
        self.assertTrue(result['information_reference_admissible'])
        self.assertTrue(result['information_reference_gain'])
        measurements=fps_context.development({'encounter_entry':{'baseline':result}})['measurements']
        self.assertEqual(measurements[0]['priority_domain'],'encounter_entry')

    def test_gain_cannot_hide_regression_under_a_wider_plausible_view(self):
        before=calibrated_audit(CuePolicy(False),.96)
        after=calibrated_audit(CuePolicy(True),.96)
        self.assertTrue(compare(before,after)[0])
        self.assertEqual(len(before['view_sensitivity']),2)
        after['view_sensitivity'][0]['cases'][0]['acquisition_steps']=50
        self.assertTrue(compare(before,after)[1])


if __name__=='__main__':unittest.main()
