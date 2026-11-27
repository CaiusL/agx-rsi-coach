import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import numpy as np

from coach import fps_hybrid_validation as validation
from fps.tests.test_fps_full_navigation import fixture


SOURCE='''import math
MEM={}
ML=False
BAD=False
def seat_departure_tick(seat):return 360
def init(c):
    MEM.clear();MEM.update(goal=None,last=None,hp=100,history=[],nav_ml_stats={'applied':0})
def act(o):
    MEM['history'].append((o['phase'],o['match_tick'],'map' in o))
    if 'map' in o:MEM['map']=o['map']
    me=o['me'];tick=o['match_tick'];m=MEM['map'];sites=m['sites']
    MEM['goal']=tuple(sites[0]['center'])
    if not me.get('alive',True):return {}
    if o['phase']=='buy':return {'buy':'armor'}
    if o['round_tick']<seat_departure_tick(o['seat']):return {'move_forward':0.,'move_right':0.}
    if o.get('visible'):
        MEM['last']=o['visible'][0]
        if BAD:MEM['nav_ml_stats']['applied']+=1
        return {'fire':not BAD,'move_forward':0.,'yaw_rate':0.}
    bomb=o.get('bomb',{})
    if o['side']=='defend' and bomb.get('state')=='planted':
        MEM['goal']=tuple(bomb['position'])
        if math.dist([me[k] for k in ('x','y','z')],bomb['position'])<2.8:
            return {'use':'defuse','move_forward':0.,'move_right':0.}
    if me.get('carrying_bomb') and math.dist([me[k] for k in ('x','y','z')],MEM['goal'])<3:
        return {'use':'plant','move_forward':0.,'move_right':0.}
    if o['side']=='defend' and bomb.get('state')!='planted' and math.dist([me[k] for k in ('x','y','z')],MEM['goal'])<.9:
        return {'move_forward':0.,'move_right':0.}
    if o.get('sounds'):return {'move_forward':0.,'yaw_rate':1.}
    if me.get('hp',100)<MEM['hp']:
        MEM['hp']=me['hp'];return {'move_forward':0.,'yaw_rate':1.}
    if MEM['last'] and not me.get('carrying_bomb'):return {'move_forward':1.,'yaw_rate':.3}
    if MEM.get('peek'):return {'move_right':1.,'yaw_rate':.6}
    if ML:MEM['nav_ml_stats']['applied']+=1
    return {'move_forward':1.,'move_right':0.,'yaw_rate':0.}
'''


def packages(root,*,bad=False,helper=False,departure=360,budgeted=False,pending_bad=False):
    result=[]
    for name,enabled in [('baseline',False),('candidate',True)]:
        folder=root/name;folder.mkdir()
        source=SOURCE.replace('ML=False','ML='+str(enabled)).replace('BAD=False','BAD='+str(bad and enabled))
        source=source.replace('def seat_departure_tick(seat):return 360','def seat_departure_tick(seat):return '+str(departure))
        if helper:
            (folder/'nav_ml.py').write_text('FLAG='+str(int(enabled))+'\n')
            source='import nav_ml\n'+source
            source=source.replace("'applied':0}","'applied':0,'marker':nav_ml.FLAG}")
        if budgeted:
            budget='''class TestBudget:
    ready=True
    remaining=None
    def begin_budget(self,seconds,token=None):self.remaining=seconds
'''
            source=budget+source
            source=source.replace("nav_ml_stats={'applied':0})",
                "nav_ml_stats={'applied':0},route=[],nav_geometry=TestBudget())")
            source=source.replace("if o['phase']=='buy':return {'buy':'armor'}",
                "if o['phase']=='buy':return {'buy':'armor'}\n"
                "    if not MEM['route']:\n"
                "        if MEM['nav_geometry'].remaining == 0:\n"
                "            MEM['nav_planning_holds']=MEM.get('nav_planning_holds',0)+1\n"+
                ("            return {'move_forward':0.,'move_right':0.,'yaw_rate':0.}\n" if pending_bad and enabled else "")+
                "        else:MEM['route']=[MEM['goal']]\n")
            (folder/'nav_budget.py').write_text('# resource-interface fixture\n')
        (folder/'agent.py').write_text(source);(folder/'strategy.py').write_text('STRATEGY={}\n')
        result.append(folder)
    return result


class HybridAcceptanceTests(unittest.TestCase):
    def archive(self,files):
        buffer=io.BytesIO()
        with zipfile.ZipFile(buffer,'w') as archive:
            for name,content in files.items():archive.writestr(name,content)
        return buffer.getvalue()

    def tensor(self,**arrays):
        buffer=io.BytesIO();np.savez_compressed(buffer,**arrays);return buffer.getvalue()

    def test_platform_format_accepts_numeric_manifest_and_rejects_loose_json(self):
        manifest=self.tensor(manifest_utf8=np.frombuffer(b'{"version":1}',np.uint8))
        source=b'def init(c):pass\ndef act(o):return {}\n'
        good=validation.validate_archive(self.archive({'agent.py':source,'nav_ml.py':b'import numpy\n',
            'weights/fps_nav_ml_manifest.npz':manifest}))
        self.assertTrue(good['ok'],good['errors'])
        self.assertEqual(good['files'][-1]['arrays'][0]['dtype'],'uint8')
        bad=validation.validate_archive(self.archive({'agent.py':source,'weights/fps_nav_ml_manifest.json':b'{}'}))
        self.assertFalse(bad['ok']);self.assertTrue(any('Unsupported ZIP member' in x for x in bad['errors']))

    def test_platform_format_rejects_object_tensors_and_nested_source_paths(self):
        files={'agent.py':b'pass\n','weights/data.npz':self.tensor(objects=np.asarray([{}],dtype=object))}
        bad=validation.validate_archive(self.archive(files));self.assertFalse(bad['ok'])
        self.assertTrue(any('Invalid numeric NPZ' in x for x in bad['errors']))
        bad=validation.validate_archive(self.archive({'agent.py':b'pass\n','nested/helper.py':b'pass\n'}))
        self.assertFalse(bad['ok'])

    def test_platform_format_enforces_source_and_tensor_count_limits(self):
        bad=validation.validate_archive(self.archive({'agent.py':b'#'+b'x'*(256*1024)}))
        self.assertFalse(bad['ok']);self.assertTrue(any('256 KiB' in x for x in bad['errors']))
        arrays={'a'+str(i):np.asarray([1],np.float32) for i in range(65)}
        bad=validation.validate_archive(self.archive({'agent.py':b'pass\n','weights/many.npz':self.tensor(**arrays)}))
        self.assertFalse(bad['ok']);self.assertTrue(any('64 tensors' in x for x in bad['errors']))

    def test_packaged_candidate_preserves_priority_and_keeps_map_after_first_call(self):
        with tempfile.TemporaryDirectory() as directory:
            baseline,candidate=packages(Path(directory))
            result=validation.validate_pair(baseline,candidate,records=[{'map':fixture()}],
                isolated_latency=False,steady_calls=2)
        self.assertTrue(result['ok'],[(r['case'],r['regressions']) for r in result['interruptions'] if not r['ok']])
        self.assertEqual(len(result['interruptions']),12)
        self.assertTrue(all(r['protected_action_equal'] for r in result['interruptions']))
        retained=next(r for r in result['interruptions'] if r['case']=='retained_map')
        self.assertGreater(retained['candidate']['after']['runtime']['applied'],0)
        self.assertTrue(all(result['package_inputs_unchanged'].values()))
        self.assertEqual(result['latency'][1]['steady_calls'],2)
        self.assertTrue(result['functional_ok']);self.assertTrue(result['nominal_latency_ok'])

    def test_interruption_warmup_uses_real_buy_to_live_and_single_map_delivery(self):
        with tempfile.TemporaryDirectory() as directory:
            _,candidate=packages(Path(directory));loaded=[];original=validation._load
            def remember(*args,**kwargs):
                agent,elapsed=original(*args,**kwargs);loaded.append(agent);return agent,elapsed
            with patch.object(validation,'_load',side_effect=remember):
                row=validation._interrupt(candidate,fixture(),'retained_map')
            history=loaded[0].MEM['history']
        self.assertEqual([entry[0] for entry in history[:120]],['buy']*120)
        self.assertEqual([entry[1] for entry in history[:120]],list(range(0,360,3)))
        self.assertEqual(history[120][:2],('live',360))
        self.assertEqual(sum(entry[2] for entry in history),1)
        self.assertTrue(history[0][2]);self.assertFalse(history[120][2])
        self.assertEqual(row['warmup']['buy_calls'],120)
        self.assertTrue(row['warmup']['planning_ready'])

    def test_effective_neutral_controls_match_but_cue_and_peek_actions_stay_protected(self):
        neutral={'action':{'move_forward':0.,'move_right':0.},'active_slot':0}
        explicit={'action':{'move_forward':0.,'move_right':0.,'yaw_rate':0.,'pitch_rate':0.,'weapon_slot':0},'active_slot':0}
        self.assertTrue(validation.protected_action_equal('last_enemy',neutral,explicit))
        left={'action':{'use':'plant','move_forward':0.,'move_right':0.,'yaw_rate':1.}}
        right={'action':{'use':'plant','move_forward':0.,'move_right':0.,'yaw_rate':-1.}}
        self.assertTrue(validation.protected_action_equal('plant',left,right))
        right['action']['fire']=True
        self.assertFalse(validation.protected_action_equal('plant',left,right))
        self.assertFalse(validation.protected_action_equal('sound_alert',{'action':{'yaw_rate':1.}},neutral))
        self.assertFalse(validation.protected_action_equal('damage_alert',{'action':{'yaw_rate':1.}},neutral))
        self.assertFalse(validation.protected_action_equal('active_peek',{'action':{'move_right':1.,'yaw_rate':.6}},neutral))

    def test_pending_work_cannot_mask_cue_or_peek_preemption(self):
        with tempfile.TemporaryDirectory() as directory:
            baseline,candidate=packages(Path(directory),budgeted=True,pending_bad=True)
            result=validation.validate_pair(baseline,candidate,records=[{'map':fixture()}],
                isolated_latency=False,steady_calls=1)
        self.assertTrue(all(row['ok'] for row in result['interruptions']))
        self.assertEqual(len(result['pending_interruptions']),3)
        self.assertFalse(result['functional_ok'])
        for row in result['pending_interruptions']:
            self.assertTrue(row['candidate']['invariants']['pending_path_exercised'])
            self.assertFalse(row['protected_action_equal'])
            self.assertTrue(row['candidate']['invariants']['no_ml_override_during_priority'])

    def test_pending_resource_fixture_accepts_preserved_priorities(self):
        with tempfile.TemporaryDirectory() as directory:
            baseline,candidate=packages(Path(directory),budgeted=True)
            result=validation.validate_pair(baseline,candidate,records=[{'map':fixture()}],
                isolated_latency=False,steady_calls=1)
        self.assertTrue(result['functional_ok'])
        self.assertTrue(all(row['candidate']['invariants']['pending_path_exercised']
                            for row in result['pending_interruptions']))

    def test_ml_override_of_visible_combat_fails_even_when_action_is_legal(self):
        with tempfile.TemporaryDirectory() as directory:
            baseline,candidate=packages(Path(directory),bad=True)
            result=validation.validate_pair(baseline,candidate,records=[{'map':fixture()}],
                isolated_latency=False,steady_calls=1)
        self.assertFalse(result['ok'])
        visible=next(r for r in result['interruptions'] if r['case']=='visible_enemy')
        self.assertFalse(visible['protected_action_equal'])
        self.assertIn('no_ml_override_during_priority',visible['regressions'])
        self.assertTrue(visible['candidate']['invariants']['legal_action'])

    def test_immediate_departure_policy_uses_its_real_defensive_hold_fixture(self):
        with tempfile.TemporaryDirectory() as directory:
            baseline,candidate=packages(Path(directory),departure=0)
            result=validation.validate_pair(baseline,candidate,records=[{'map':fixture()}],
                isolated_latency=False,steady_calls=1)
        self.assertTrue(result['ok'])
        hold=next(r for r in result['interruptions'] if r['case']=='hold')
        self.assertTrue(hold['candidate']['invariants']['intentional_hold'])
        self.assertTrue(hold['protected_action_equal'])

    def test_helpers_are_isolated_between_actual_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            baseline,candidate=packages(Path(directory),helper=True)
            result=validation.validate_pair(baseline,candidate,records=[{'map':fixture()}],
                isolated_latency=False,steady_calls=1)
        for row in result['interruptions']:
            self.assertEqual(row['baseline']['before']['runtime']['marker'],0)
            self.assertEqual(row['candidate']['before']['runtime']['marker'],1)
        self.assertTrue(result['ok'])

    def test_offline_simulator_dependency_is_rejected_without_importing_it(self):
        with tempfile.TemporaryDirectory() as directory:
            baseline,candidate=packages(Path(directory))
            (candidate/'unused_helper.py').write_text('from fpssim import movement\n')
            result=validation.validate_pair(baseline,candidate,records=[{'map':fixture()}],
                isolated_latency=False,steady_calls=1)
        self.assertFalse(result['ok'])
        self.assertEqual(result['forbidden_runtime_dependencies']['candidate'],
                         [{'file':'unused_helper.py','module':'fpssim'}])

    def test_latency_uses_fresh_process_and_reports_all_runtime_work(self):
        with tempfile.TemporaryDirectory() as directory:
            baseline,candidate=packages(Path(directory))
            result=validation.validate_pair(baseline,candidate,records=[{'map':fixture()}],steady_calls=2)
        self.assertTrue(result['ok'])
        self.assertTrue(result['latency_protocol']['fresh_process_per_map_and_repeat'])
        self.assertEqual(len(result['latency']),2)
        for row in result['latency']:
            for key in ('import_ms','init_ms','first_act_ms','steady_median_ms','steady_p95_ms','steady_max_ms'):
                self.assertGreaterEqual(row[key],0)
            self.assertEqual(len(row['samples_ms']),2)

    def test_map_book_and_sample_counts_cannot_silently_be_empty(self):
        with self.assertRaisesRegex(ValueError,'maps'):validation.validate_pair('.', '.',records=[])
        with self.assertRaisesRegex(ValueError,'Positive'):validation.validate_pair('.', '.',records=[],steady_calls=0)

    def test_nominal_timing_failure_does_not_relabel_protected_runtime_behavior(self):
        report={'interruptions':[{'ok':True}],
                'latency':[{'policy':'candidate','errors':[],'within_requested_budget':False}],
                'forbidden_runtime_dependencies':{'candidate':[]},'package_inputs_unchanged':{'candidate':True}}
        fields=validation.assessment_fields(report)
        self.assertTrue(fields['functional_ok']);self.assertFalse(fields['nominal_latency_ok'])


if __name__=='__main__':unittest.main()
