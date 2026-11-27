import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from coach.fps_navigation_release import _hybrid_proof


class HybridReleaseProofTests(unittest.TestCase):
    def proof(self,folder):
        source='pinned candidate';digest=lambda raw:hashlib.sha256(raw).hexdigest()
        acceptance={'functional_ok':True,'nominal_latency_ok':False,
            'package_inputs_unchanged':{'baseline':True,'candidate':True},
            'forbidden_runtime_dependencies':{'baseline':[],'candidate':[]},
            'identities':{'candidate':{'files':{'agent.py':digest(source.encode()),'model.npz':digest(b'model')}}},
            'interruptions':[{'ok':True} for _ in range(60)],'latency':[
                {'policy':policy,'map_id':str(i),'repeat':0,'first_act_ms':60 if policy=='baseline' else 61,
                 'steady_max_ms':2,'errors':[]} for i in range(5) for policy in ('baseline','candidate')]}
        comparison={'compatible':True,'candidate':{'cases':60,'errors':0},'lost_cases':[],'lost_route_arrivals':[],
            'prompt_completion_change':2,'by_map':[{'baseline':{'prompt_completions':8},'candidate':{'prompt_completions':10}}],
            'identities':{'baseline':{'source_sha256':'baseline'},'candidate':{'source_sha256':digest(source.encode())}}}
        path=folder/'acceptance.json';path.write_text(json.dumps(acceptance))
        varied=folder/'varied.json';varied.write_text(json.dumps(comparison))
        cpu={'ok':True,'identities':acceptance['identities'],
             'limits':{'subsequent_callback_cpu_ms':50,'first_callback_cpu_ms':1000},
             'summary':{'candidate':{'runs':33,'passed':33,'max_post_first_cpu_ms':13}},
             'actual_trace':{'recorded_fault_callbacks':[]},
             'runs':[{'policy':'candidate','scenario':'actual-own-trace','ok':True,
                      'first_callback':{'phase':'buy'},'first_live_callback':{'phase':'live'}}]}
        cpu_path=folder/'cpu.json';cpu_path.write_text(json.dumps(cpu))
        summary={'hybrid_acceptance':{'path':str(path),'sha256':digest(path.read_bytes())},'varied_comparison':str(varied),
                 'cpu_budget_acceptance':{'path':str(cpu_path),'sha256':digest(cpu_path.read_bytes())}}
        return source,acceptance,comparison,summary

    def test_preserves_nominal_cold_start_flag_but_accepts_bounded_relative_overhead(self):
        with tempfile.TemporaryDirectory() as d,patch('coach.bundle.fps_assets',return_value={'model.npz':b'model'}):
            root=Path(d);source,acceptance,comparison,summary=self.proof(root)
            result=_hybrid_proof(root,summary,comparison,source)
            self.assertTrue(result['functional_ok']);self.assertFalse(result['nominal_latency_ok'])

    def test_route_regression_cannot_qualify_from_an_overall_strict_gain(self):
        with tempfile.TemporaryDirectory() as d,patch('coach.bundle.fps_assets',return_value={'model.npz':b'model'}):
            root=Path(d);source,acceptance,comparison,summary=self.proof(root)
            comparison['lost_cases']=['lost-retake']
            with self.assertRaisesRegex(ValueError,'regressed'):_hybrid_proof(root,summary,comparison,source)

    def test_changed_assets_and_false_package_unchanged_flags_cannot_qualify(self):
        for kind in ('asset','package','latency','priority','foreign-varied','missing-live'):
            with self.subTest(kind=kind),tempfile.TemporaryDirectory() as d,patch('coach.bundle.fps_assets',return_value={'model.npz':b'model'}):
                root=Path(d);source,a,c,s=self.proof(root)
                if kind=='asset':a['identities']['candidate']['files']['model.npz']='wrong'
                elif kind=='package':a['package_inputs_unchanged']['candidate']=False
                elif kind=='latency':a['latency'][1]['steady_max_ms']=70
                elif kind=='priority':a['interruptions'][0]['ok']=False
                elif kind=='missing-live':
                    cpu=Path(s['cpu_budget_acceptance']['path']);values=json.loads(cpu.read_text())
                    values['runs'][0]['first_live_callback']=None
                    cpu.write_text(json.dumps(values));s['cpu_budget_acceptance']['sha256']=hashlib.sha256(cpu.read_bytes()).hexdigest()
                else:
                    bad=copy.deepcopy(c);bad['identities']['candidate']['source_sha256']='other'
                    Path(s['varied_comparison']).write_text(json.dumps(bad))
                path=Path(s['hybrid_acceptance']['path']);path.write_text(json.dumps(a));s['hybrid_acceptance']['sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
                with self.assertRaises(ValueError):_hybrid_proof(root,s,c,source)


if __name__=='__main__':unittest.main()
