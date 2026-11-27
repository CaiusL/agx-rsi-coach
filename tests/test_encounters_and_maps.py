import importlib.util
import math
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import coach
from coach import fps_encounters as encounters, fps_context, map_catalog, fps_code_quality
from coach.strategies import clamp,seed,caused_change
from coach.validate import check


class CuePolicy:
    def __init__(self,aware=True,fire=False):self.aware=aware;self.fire=fire
    def init(self,context):self.direction=0
    def act(self,obs):
        yaw=obs['me']['yaw']
        if self.aware and obs['sounds']:
            self.direction=-1 if obs['sounds'][0]['direction']=='right' else 1
        return {'yaw_rate':0 if obs['visible'] else self.direction,'fire':self.fire}


class EncounterAndMapTests(unittest.TestCase):
    def test_changing_encounter_fixtures_invalidates_planning_measurements(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            fixtures = ('fps_encounters.py', 'prompts.py', 'fps_navigation.py',
                        'fps_peek_seed.patch', 'fps_protected_baseline.json')
            for name in fixtures:
                shutil.copyfile(coach.source_file(name), folder / name)
            with patch.object(coach, '__path__', [str(folder), *coach.__path__]):
                before=fps_context.planning_key({},'def act(o):return {}',{})
                for name in fixtures:
                    (folder/name).write_text('changed fixture')
                    after=fps_context.planning_key({},'def act(o):return {}',{})
                    self.assertNotEqual(before,after,name)
                    before=after

    def test_synthetic_audio_exposes_stereo_without_front_rear_disambiguation(self):
        for angle in (0.,.7,-.7):
            self.assertEqual(encounters.positional_sound('footstep',angle,7.9),
                             encounters.positional_sound('footstep',math.pi-angle,7.9))
        self.assertEqual([encounters.positional_sound('footstep',0.,d)['distance_band']
                          for d in (7.99,8.,19.99,20.)],['near','mid','mid','far'])
        directions=set()
        class Recorder(CuePolicy):
            def act(self,obs):
                for cue in obs['sounds']:
                    directions.add(cue['direction'])
                    if set(cue)!= {'type','direction','distance_band'}:raise AssertionError(cue)
                return super().act(obs)
        agent=Recorder()
        encounters.audit(agent);encounters.refresh_audit(agent,.95,gap_ticks=36)
        self.assertEqual(directions,{'left','right','center'})

    def test_stereo_deadband_matches_updated_listener_and_keeps_turn_sign(self):
        angles=[math.asin(sine) for sine in (-.21,-.19,.19,.21)]
        self.assertEqual([encounters.positional_sound('footstep',a,6)['direction']
                          for a in angles],['right','center','center','left'])

    def test_acquisition_can_improve_without_firing_more(self):
        baseline=encounters.audit(CuePolicy(False));candidate=encounters.audit(CuePolicy(True))
        self.assertEqual(encounters.compare(baseline,candidate),(True,False))
        self.assertEqual(candidate['acquired'],18)
        self.assertEqual(encounters.audit(CuePolicy(False,True)),baseline)
        measurements=fps_context.development({'encounter_entry':{'baseline':baseline}})['measurements']
        self.assertEqual(measurements[0]['id'],'encounter:acquisition_steps')

    def test_a_blind_side_regression_cannot_hide_in_average_gain(self):
        baseline=encounters.audit(CuePolicy(False));candidate=encounters.audit(CuePolicy(True))
        baseline['cases'][0]['acquisition_steps']=0
        self.assertEqual(encounters.compare(baseline,candidate),(False,True))

    def test_profiles_are_clamped_and_sealed_racing_design_is_excluded(self):
        base=seed('racing');new=clamp('racing',{'map_profiles':{
            'highland':{'preview':9,'fuel_load_kg':1,'front_wing':1},'unknown':{'kv':2},'parkland-v2':{'kv':2}}},base)
        self.assertEqual(new['map_profiles'],{'highland':{'preview':.4}})
        self.assertEqual(new['fuel_load_kg'],base['fuel_load_kg'])
        fps=clamp('fps',{'map_profiles':{'borgo-r3-v54':{'expect_site':'A','buy_style':'invalid'},'unknown':{'expect_site':'B'}}},seed('fps'))
        self.assertEqual(fps['map_profiles']['borgo-r3-v54']['expect_site'],'A')
        self.assertEqual(fps['map_profiles']['borgo-r3-v54']['buy_style'],seed('fps')['buy_style'])
        self.assertNotIn('unknown',fps['map_profiles'])
        self.assertIn('map_profiles',caused_change('racing',new,base))
        ok,report=check('fps','def act(o):return {}',fps)
        self.assertFalse(ok);self.assertIn('map_profile_consumption',report)

    def test_racing_dispatch_applies_only_matched_profile(self):
        import sys,types
        strategy={**seed('racing'),'map_profiles':{'highland':{'preview':.15}}}
        spec=importlib.util.spec_from_file_location('racing_profile_probe',Path('racing/runtime/agent.py'))
        module=importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules,{'strategy':types.SimpleNamespace(STRATEGY=strategy),'formula_driver':types.SimpleNamespace()}):spec.loader.exec_module(module)
        for track in ('highland','parkland',None):
            control={};module._apply(control,track)
            self.assertEqual(control['preview'],.15 if track=='highland' else strategy['preview'])

    def test_catalog_keeps_map_facts_after_log_retention_without_duplicates(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(map_catalog,'ROOT',Path(folder)):
            (Path(folder)/'state').mkdir()
            focus={'match_id':'m','public_analysis':{'map':{'id':'borgo-r3-v54'}},'recording':{'facts':{'our_kills':2}}}
            map_catalog.record('fps',focus);map_catalog.record('fps',focus)
            data=map_catalog.evidence('fps',focus)
            self.assertEqual(data['maps']['borgo']['matches'],1)
            self.assertEqual(data['maps']['mirage']['matches'],0)
            self.assertIsNone(map_catalog.family('unknown','fps'))

    def test_one_bad_review_quote_does_not_discard_verified_findings(self):
        source='def act(o):\n    return {}\n'
        valid={'function':'act','evidence':'return {}','issue':'Inspect','suggestion':'Inspect callers','preserve':'all behaviors'}
        review=fps_code_quality.validate({'summary':'Hypotheses','findings':[valid,{**valid,'evidence':'invented'}]},source)
        self.assertEqual(review['findings'],[valid]);self.assertEqual(review['discarded_unverified_findings'],['act'])


if __name__=='__main__':unittest.main()
