"""Provenance-bound retention of the shared navigator in model generation."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch

from coach import fps_workflow,loop
from coach.fps_context import book_key
from coach.strategies import seed


LIVE='''def fight(me, enemy):
    return {"fire": False}
def buy(obs, me, side):
    return None
def bomb_objective(obs, pos):
    return None, False
def awareness(obs, me):
    return None
def build_nav(mapping):
    return []
def _act(obs):
    return {"move_forward": 0.}
'''
REPAIR=LIVE.replace('return []','return ["checked-navigation"]')


class NavigationWorkflowTests(unittest.TestCase):
    def fixture(self,directory,*,source=REPAIR):
        root=Path(directory);book=seed('fps')
        fixed={'id':loop.digest(book,LIVE),'code':LIVE,'strategy':book,'match_id':'played-dust2'}
        selected={**book,'name':'shared-navigation-repair','thesis':'One shared geometry-aware navigator.'}
        digest=lambda text:hashlib.sha256(text.encode()).hexdigest()
        rows=[{'id':'route-one','baseline':{'arrived':True,'route_arrived':True},
                'candidate':{'arrived':True,'route_arrived':True}},
              {'id':'route-two','baseline':{'arrived':False,'route_arrived':False},
                'candidate':{'arrived':True,'route_arrived':True}}]
        comparison={'status':'measured','compatible':True,'may_promote':False,
            'baseline':{'cases':2,'arrivals':1,'route_arrivals':1,'errors':0},
            'candidate':{'cases':2,'arrivals':2,'route_arrivals':2,'errors':0},
            'route_arrival_change':1,'lost_cases':[],'lost_route_arrivals':[],'cases':rows,
            'identities':{'baseline':{'source_sha256':digest(LIVE),'book_sha256':book_key(book)},
                          'candidate':{'source_sha256':digest(source),'book_sha256':book_key(selected),
                                       'packaged_assets_sha256':{}}}}
        path=root/'state/navigation-experiments/shared/comparison.json';path.parent.mkdir(parents=True)
        path.write_text(json.dumps(comparison))
        base={'code':source,'strategy':selected,'anchor_id':fixed['id'],'ready':True,
              'validation_stage':'offline_experiment'}
        base['id']=loop.draft_id(base)
        with patch.object(fps_workflow,'ROOT',root):
            base['harness_revision']=fps_workflow.navigation_revision(source,selected,fixed,path,user_authorized=True)
        state={'fps_navigation_base':base,'draft':{'id':fixed['id'],'code':LIVE,'strategy':book}}
        return state,fixed,path,comparison

    def test_retained_repair_is_used_when_the_old_functional_gate_also_passes(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(fps_workflow,'ROOT',Path(directory)):
            state,fixed,_,_=self.fixture(directory);before=copy.deepcopy(state);check=Mock(return_value=(True,'PASS runtime'))
            self.assertIs(fps_workflow.navigation_repair_base(state,fixed,check),state['fps_navigation_base'])
            check.assert_called_once_with('fps',REPAIR,state['fps_navigation_base']['strategy'])
            self.assertEqual(state,before)

    def test_stable_approved_base_survives_another_match_on_the_same_live_source(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(fps_workflow,'ROOT',Path(directory)):
            state,fixed,_,_=self.fixture(directory)
            fixed['match_id']='newer-played-dust2'
            state['next_draft']={'id':'following-tactic','code':'unrelated-policy'}
            self.assertIs(fps_workflow.navigation_repair_base(state,fixed,lambda *a:(True,'PASS runtime')),
                          state['fps_navigation_base'])
            self.assertEqual(state['next_draft']['id'],'following-tactic')

    def test_source_anchor_book_and_approval_changes_cannot_reuse_the_receipt(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(fps_workflow,'ROOT',Path(directory)):
            state,fixed,_,_=self.fixture(directory)
            for change in ('code','anchor','book','id','approval','ready'):
                with self.subTest(change=change):
                    changed=copy.deepcopy(state);base=changed['fps_navigation_base']
                    if change=='code':base['code']=base['code'].replace('checked-navigation','untested-navigation')
                    elif change=='anchor':base['anchor_id']='another-live-anchor'
                    elif change=='book':base['strategy']['default_site']='B' if base['strategy']['default_site']=='A' else 'A'
                    elif change=='id':base['id']='unverified-id'
                    elif change=='approval':base['harness_revision']['user_authorized']=False
                    else:base['ready']=False
                    check=Mock(return_value=(True,'PASS runtime'))
                    self.assertIsNone(fps_workflow.navigation_repair_base(changed,fixed,check))
                    check.assert_not_called()

    def test_changed_comparison_and_external_paths_are_not_trusted(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(fps_workflow,'ROOT',Path(directory)):
            state,fixed,path,comparison=self.fixture(directory)
            path.write_text(json.dumps({**comparison,'route_arrival_change':100}))
            self.assertIsNone(fps_workflow.navigation_repair_base(state,fixed,lambda *a:(True,'PASS runtime')))
            outside=Path(directory)/'other.json';outside.write_text(json.dumps(comparison))
            state['fps_navigation_base']['harness_revision'].update(
                comparison_path=str(outside),comparison_sha256=hashlib.sha256(outside.read_bytes()).hexdigest())
            self.assertIsNone(fps_workflow.navigation_repair_base(state,fixed,lambda *a:(True,'PASS runtime')))

    def test_changed_packaged_assets_invalidate_the_generation_base(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(fps_workflow,'ROOT',Path(directory)):
            state,fixed,_,_=self.fixture(directory)
            with patch('coach.bundle.fps_assets',return_value={'weights/new.npz':b'changed-public-geometry'}):
                self.assertIsNone(fps_workflow.navigation_repair_base(state,fixed,lambda *a:(True,'PASS runtime')))

    def test_comparison_counts_and_route_losses_are_checked_from_cases(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(fps_workflow,'ROOT',Path(directory)):
            state,fixed,path,comparison=self.fixture(directory)
            for kind in ('counts','lost','duplicate','source','book'):
                with self.subTest(kind=kind):
                    record=copy.deepcopy(comparison)
                    if kind=='counts':record['candidate']['arrivals']=200
                    elif kind=='lost':record['cases'][0]['candidate']['route_arrived']=False
                    elif kind=='duplicate':record['cases'][1]['id']=record['cases'][0]['id']
                    elif kind=='source':record['identities']['candidate']['source_sha256']='different-source'
                    else:record['identities']['candidate']['book_sha256']='different-book'
                    path.write_text(json.dumps(record))
                    state['fps_navigation_base']['harness_revision']['comparison_sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
                    self.assertIsNone(fps_workflow.navigation_repair_base(state,fixed,lambda *a:(True,'PASS runtime')))

    def test_unrelated_combat_changes_cannot_be_hidden_in_a_navigation_base(self):
        source=REPAIR.replace('"fire": False','"fire": True')
        with tempfile.TemporaryDirectory() as directory,patch.object(fps_workflow,'ROOT',Path(directory)):
            state,fixed,_,_=self.fixture(directory,source=source)
            self.assertIsNone(fps_workflow.navigation_repair_base(state,fixed,lambda *a:(True,'PASS runtime')))

    def test_current_runtime_failure_expires_the_retained_base(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(fps_workflow,'ROOT',Path(directory)):
            state,fixed,_,_=self.fixture(directory)
            self.assertIsNone(fps_workflow.navigation_repair_base(state,fixed,lambda *a:(False,'FAIL import: unavailable')))

    def hybrid_fixture(self,directory):
        from coach import bundle
        model_sha='f'*64
        source=('from nav_ml import NavML\nNAV_ML_MODEL_SHA256='+repr(model_sha)+'\n'+REPAIR)
        files={'weights/fps_nav_ml.npz':b'frozen checkpoint','nav_ml.py':b'frozen adapter',
               'weights/fps_nav_ml_manifest.npz':b'frozen manifest'}
        patcher=patch.object(bundle,'_fps_nav_ml_files',return_value=files)
        patcher.start();self.addCleanup(patcher.stop)
        state,fixed,path,comparison=self.fixture(directory,source=source)
        for index,row in enumerate(comparison['cases']):
            row['id']='dust2:T:'+str(index)
            for side in ('baseline','candidate'):
                row[side].update(arrived=True,route_arrived=True,prompt_completion=side=='candidate' or index==0)
        comparison['baseline'].update(arrivals=2,route_arrivals=2,prompt_completions=1)
        comparison['candidate'].update(arrivals=2,route_arrivals=2,prompt_completions=2)
        comparison.update(route_arrival_change=0,prompt_completion_change=1)
        comparison['identities']['candidate']['packaged_assets_sha256']={name:hashlib.sha256(data).hexdigest()
            for name,data in files.items()}
        path.write_text(json.dumps(comparison))
        state['fps_navigation_base']['harness_revision']['comparison_sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
        return state,fixed,path,comparison

    def test_hybrid_can_retain_equal_arrivals_with_a_verified_strict_completion_gain(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(fps_workflow,'ROOT',Path(directory)):
            state,fixed,_,_=self.hybrid_fixture(directory)
            self.assertIs(fps_workflow.navigation_repair_base(state,fixed,lambda *a:(True,'PASS runtime')),
                          state['fps_navigation_base'])
            self.assertEqual(fps_workflow.navigation_base_identity(state)['ml_model_sha256'],'f'*64)

    def test_hybrid_cannot_qualify_with_aggregate_strict_claims_or_model_identity_changes(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(fps_workflow,'ROOT',Path(directory)):
            state,fixed,path,comparison=self.hybrid_fixture(directory)
            original=copy.deepcopy(comparison)
            for kind in ('counts','no_gain','flag','model_identity'):
                with self.subTest(kind=kind):
                    record=copy.deepcopy(original);selected=copy.deepcopy(state)
                    if kind=='counts':record['candidate']['prompt_completions']=99
                    elif kind=='no_gain':
                        record['cases'][1]['candidate']['prompt_completion']=False
                        record['candidate']['prompt_completions']=1;record['prompt_completion_change']=0
                    elif kind=='flag':record['cases'][0]['candidate']['prompt_completion']=1
                    else:selected['fps_navigation_base']['harness_revision']['ml_navigation']['model_sha256']='0'*64
                    path.write_text(json.dumps(record))
                    selected['fps_navigation_base']['harness_revision']['comparison_sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
                    self.assertIsNone(fps_workflow.navigation_repair_base(selected,fixed,lambda *a:(True,'PASS runtime')))

    def test_hybrid_does_not_trade_one_maps_strict_completions_for_another(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(fps_workflow,'ROOT',Path(directory)):
            state,fixed,path,comparison=self.hybrid_fixture(directory)
            rows=[]
            for index,(mid,old,new) in enumerate([('dust2',True,True),('dust2',True,False),
                                                ('mirage',False,True),('mirage',False,True)]):
                rows.append({'id':mid+':T:'+str(index),
                    'baseline':{'arrived':True,'route_arrived':True,'prompt_completion':old},
                    'candidate':{'arrived':True,'route_arrived':True,'prompt_completion':new}})
            comparison['cases']=rows
            comparison['baseline'].update(cases=4,arrivals=4,route_arrivals=4,prompt_completions=2)
            comparison['candidate'].update(cases=4,arrivals=4,route_arrivals=4,prompt_completions=3)
            path.write_text(json.dumps(comparison))
            state['fps_navigation_base']['harness_revision']['comparison_sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertIsNone(fps_workflow.navigation_repair_base(state,fixed,lambda *a:(True,'PASS runtime')))


if __name__=='__main__':unittest.main()
