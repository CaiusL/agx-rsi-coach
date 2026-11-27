import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from coach import fps_plan, fps_plan_workflow, loop, racing_evaluation, release, validation_policy
from coach.strategies import seed


def state_for(game='fps'):
    book=seed(game)
    return {'phase':'play_B','A':{'strategy':copy.deepcopy(book),'code':'def act(o): return {}\n','last':{}},
            'B':{'strategy':copy.deepcopy(book),'code':'def act(o): return {}\n','last':{},'live_hash':'live-version','seen':[]},
            'code_best':{},'generation':1,'history':[]}

class DraftUploadTests(unittest.TestCase):
    def setUp(self):
        self.cfg=SimpleNamespace(omlx_url='local',omlx_model='test',omlx_key='')
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(loop,'STATE',root))
        self.enterContext(patch.object(release,'STORE',root/'releases'))

    def local_reference(self):
        try:
            return fps_plan.reference()
        except FileNotFoundError as exc:
            self.skipTest(f'Local admitted package inputs unavailable: {exc.filename}')

    def selected_plan(self,state):
        reference=self.local_reference()
        book=fps_plan.apply_proposal(reference.book,{'default_site':'B','name':'selected'})
        archive=fps_plan.build(book)
        draft={'strategy':book,'code':reference.members['agent.py'].decode(),'ready':True,
               'validation_stage':fps_plan_workflow.STAGE,
               'fps_plan':{**fps_plan.verify(archive,book=book),'lever':'default_site'}}
        draft['id']=loop.draft_id(draft)
        draft['release_files']=release.prepare('fps',state,draft,archive=archive)
        state['draft']=draft
        return draft,archive

    def test_improve_never_uploads_even_if_legacy_upload_argument_is_true(self):
        self.local_reference()
        reference=fps_plan.plan_reference()
        s=state_for();before=copy.deepcopy(s['B'])
        proposal={'default_site':'B','name':'draft-one','thesis':'Compare paired arrivals from the same start.'}
        with patch.object(loop,'chat_json',return_value=proposal),\
             patch.object(fps_plan_workflow,'assess',return_value=(True,'PASS fps_plan_tactics: paired decision',{})),\
             patch.object(loop,'ensure_live') as upload,patch.object(loop,'save_state'),patch.object(loop,'log'):
            result=loop.manual_improve(self.cfg,'fps',s,None,upload=True)
        self.assertFalse(result);upload.assert_not_called()
        self.assertEqual(s['B'],before)
        self.assertEqual(s['draft']['strategy']['name'],'draft-one')
        self.assertEqual(fps_plan_workflow.scope(s['draft'])[1]['source_sha256'],
                         reference.identity['source_sha256'])
        self.assertEqual(s['manual_result']['status'],'no_upload')
        self.assertTrue(s['manual_review'])
    def test_repeated_racing_trials_use_played_baseline_and_retain_unranked_incumbent(self):
        s=state_for('racing');before=copy.deepcopy(s['A']);bases=[]
        def generate(cfg,game,work,*args):
            bases.append(work['A']['strategy']['kv'])
            work['B']['strategy']={**work['A']['strategy'],'kv':round(work['A']['strategy']['kv']+.1,1),'name':f'draft-{len(bases)}'}
            work['plan_ready']=True
        with patch.object(loop,'write_plan',side_effect=generate) as model,patch.object(loop,'check',return_value=(True,'validated book')),patch.object(loop,'ensure_live') as upload,patch.object(loop,'save_state'),patch.object(loop,'log'),patch.object(racing_evaluation,'record'),patch.object(racing_evaluation,'assess',return_value=racing_evaluation.unranked('Matching second match needed')),patch.object(validation_policy,'mode',return_value='strict'):
            loop.manual_improve(self.cfg,'racing',s,None)
            loop.manual_improve(self.cfg,'racing',s,None)
        self.assertEqual(bases,[1.6,1.6]);self.assertEqual(model.call_count,2)
        self.assertEqual(s['draft']['revision'],1);self.assertEqual(s['A'],before)
        upload.assert_not_called()
    def test_failed_improvement_keeps_previous_ready_draft(self):
        s=state_for();self.selected_plan(s)
        before=copy.deepcopy(s['draft'])
        with patch.object(loop,'chat_json',return_value={'decision':'no_change','reason':'Need paired evidence.'}),\
             patch.object(fps_plan_workflow,'assess') as assess,patch.object(loop,'save_state'),patch.object(loop,'log'):
            loop.manual_improve(self.cfg,'fps',s,None)
        assess.assert_not_called()
        self.assertEqual(s['draft'],before)
        self.assertEqual(s['manual_result']['status'],'no_candidate')
    def test_upload_uses_exact_draft_without_generating(self):
        s=state_for();draft, archive=self.selected_plan(s);selected=draft['id']
        def submit(cfg,game,state,client,slot,**kwargs):
            self.assertEqual(state['B']['code'],draft['code'])
            self.assertEqual(fps_plan_workflow.scope(state['B'])[0],archive)
            self.assertFalse(kwargs['regenerate_on_rejection'])
            state['B']['live_hash']=selected;state['B']['active_from']='next-round';return True
        with patch.object(fps_plan_workflow,'assess',return_value=(True,'PASS fps_plan_tactics: paired decision',{})),\
             patch.object(fps_plan_workflow,'release_key',return_value='fixture'),\
             patch.object(loop,'ensure_live',side_effect=submit) as upload,patch.object(loop,'write_plan') as generate,\
             patch.object(loop,'chat_json') as model,patch.object(loop,'save_state'),patch.object(loop,'log'):
            self.assertTrue(loop.upload_draft(self.cfg,'fps',s,None,selected))
        generate.assert_not_called();model.assert_not_called();upload.assert_called_once()
        self.assertEqual(s['draft']['uploaded_id'],selected)
    def test_changed_draft_id_never_uploads(self):
        s=state_for();s['draft']={'strategy':seed('fps'),'code':'draft','ready':True};before=copy.deepcopy(s['B'])
        with patch.object(loop,'ensure_live') as upload,patch.object(loop,'save_state'),patch.object(loop,'log'):
            self.assertFalse(loop.upload_draft(self.cfg,'fps',s,None,'old-id'))
        upload.assert_not_called();self.assertEqual(s['B'],before)

    def test_behavior_rejection_retains_selected_draft_and_best_code(self):
        s=state_for();self.selected_plan(s);before=copy.deepcopy(s['draft']);best=copy.deepcopy(s['code_best'])
        failure='FAIL fps_plan_tactics: identical actions'
        with patch.object(loop,'chat_json',return_value={'expect_site':'B','name':'new CT setup'}),\
             patch.object(fps_plan_workflow,'assess',return_value=(False,failure,{'reason':'identical actions'})),\
             patch.object(loop,'save_state'),patch.object(loop,'log'):
            loop.manual_improve(self.cfg,'fps',s,None)
        self.assertEqual(s['draft'],before);self.assertEqual(s['code_best'],best)
        self.assertEqual(s['manual_result']['rejection_reasons'],[failure])
        self.assertEqual(s['fps_plan_attempts'][-1]['result'],'identical actions')

    def test_model_failure_never_reuses_a_gate_passing_body(self):
        self.local_reference()
        s=state_for();before=copy.deepcopy(s['B'])
        s['code_best']={'code':'passing body','ok':True,'score':1.}
        with patch.object(loop,'chat_json',side_effect=loop.OmlxError('model unavailable')),\
             patch.object(loop,'save_state'),patch.object(loop,'ensure_live') as upload:
            with self.assertRaises(loop.OmlxError):loop.manual_improve(self.cfg,'fps',s,None)
        self.assertEqual(s['code_best']['code'],'passing body');self.assertEqual(s['B'],before)
        self.assertNotIn('draft',s);upload.assert_not_called()

    def test_upload_rechecks_behavior_and_holds_a_previously_ready_noop(self):
        s=state_for();draft,archive=self.selected_plan(s);before=copy.deepcopy(s['B'])
        with patch.object(fps_plan_workflow,'assess',return_value=(False,'FAIL fps_plan_tactics: identical actions',{})) as assess,\
             patch.object(fps_plan_workflow,'release_key',return_value='fixture'),\
             patch.object(loop,'ensure_live') as upload,patch.object(loop,'save_state'),patch.object(loop,'log'):
            self.assertFalse(loop.upload_draft(self.cfg,'fps',s,None,draft['id']))
        assess.assert_called_once_with(draft,{},archive=archive)
        upload.assert_not_called()
        self.assertEqual(s['B'],before)
        self.assertNotIn('uploaded_id',draft)
        self.assertIn('fps_plan_tactics',s['manual_result']['blockers'])

    def test_unready_plan_never_reaches_publication(self):
        s=state_for();draft,_=self.selected_plan(s);draft['ready']=False
        with patch.object(fps_plan_workflow,'assess') as assess,patch.object(loop,'ensure_live') as upload,\
             patch.object(loop,'save_state'),patch.object(loop,'log'):
            self.assertFalse(loop.upload_draft(self.cfg,'fps',s,None,draft['id']))
        assess.assert_not_called();upload.assert_not_called()

    def test_rejected_upload_preserves_live_slot_and_draft(self):
        s=state_for();draft,_=self.selected_plan(s);before=copy.deepcopy(s['B'])
        def reject(cfg,game,work,*args,**kwargs):
            work['B']['live_hash']='unadmitted';work['B']['strategy']['name']='unadmitted'
            return False
        with patch.object(fps_plan_workflow,'assess',return_value=(True,'PASS fps_plan_tactics: paired decision',{})),\
             patch.object(fps_plan_workflow,'release_key',return_value='fixture'),\
             patch.object(loop,'ensure_live',side_effect=reject) as upload,patch.object(loop,'save_state'),patch.object(loop,'log'):
            self.assertFalse(loop.upload_draft(self.cfg,'fps',s,None,draft['id']))
        upload.assert_called_once()
        self.assertEqual(s['B'],before);self.assertTrue(draft['ready'])
        self.assertNotIn('uploaded_id',draft)
    def test_draft_workspace_cannot_overwrite_live_state(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(loop,'STATE',Path(folder)):
            s=state_for();loop.save_state('fps',s)
            work=copy.deepcopy(s);work['_draft_workspace']=True;work['A']['strategy']['name']='unpublished'
            loop.save_state('fps',work)
            self.assertNotEqual(json.loads((Path(folder)/'fps.json').read_text())['A']['strategy']['name'],'unpublished')
            self.assertTrue((Path(folder)/'draft_work_fps.json').exists())
    def test_manual_control_polls_without_automatic_generation(self):
        s=state_for();s['manual_review']=True
        cfg=SimpleNamespace(account_key=lambda g,slot:'test' if slot=='A' else '',base_url='http://unused')
        with tempfile.TemporaryDirectory() as folder,patch.object(loop,'STATE',Path(folder)),patch.object(loop,'load_state',return_value=s),patch.object(loop,'watch_manual_game',return_value='watching') as watch,patch.object(loop,'tick_single') as automatic,patch.object(loop,'Agx'):
            self.assertEqual(loop.tick(cfg,'fps'),'watching')
        watch.assert_called_once();automatic.assert_not_called()

if __name__=='__main__':unittest.main()
