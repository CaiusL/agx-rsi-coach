"""Publisher intake must retain publication boundaries and exact artifact identity."""
import copy
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from coach import fps_navigation_release as intake, continuous, fps_workflow, loop
from coach.bundle import build
from coach.strategies import seed


class NavigationReleaseTests(unittest.TestCase):
    def fixture(self,directory,stack):
        root=Path(directory);experiment=root/'state/navigation-experiments/test';experiment.mkdir(parents=True)
        book=seed('fps');source='def init(c): pass\ndef act(o): return {}\n'
        blob=build('fps',book,source)
        sha=lambda data:hashlib.sha256(data).hexdigest()
        manifest={'source_sha256':sha(source.encode()),'bundle_sha256':sha(blob)}
        (experiment/'candidate.py').write_text(source);(experiment/'strategy.json').write_text(json.dumps(book))
        (experiment/'submission.zip').write_bytes(blob);(experiment/'manifest.json').write_text(json.dumps(manifest))
        comparison=experiment/'comparison.json';report=experiment/'candidate.json'
        identity={'source_sha256':sha(source.encode()),'book_sha256':'functional-book','maps':{'test':'geometry'}}
        report.write_text(json.dumps({**identity,'status':'measured','case_count':60,'selection':None,
            'cases':[{'id':str(i),'map_id':'test','arrived':True,'prompt_completion':True} for i in range(60)]}))
        comparison.write_text(json.dumps({'report_paths':{'candidate':str(report)}}))
        (experiment/'results.json').write_text(json.dumps({'comparison':str(comparison)}))
        old={'id':'published-v21','strategy':book,'code':'played','ready':True,'revision':30}
        state={'phase':'play_B','B':{'strategy':book,'code':'played','live_hash':'published-v21',
                'last':{'match_id':'played-match','training':{'status':'verified'}}},
            'draft':old,'session':{'enabled':True,'status':'no_candidate','selected_id':old['id'],
                'release_snapshot':copy.deepcopy(old)},
            'counted_series':{'id':'test','next_version':22,'releases':[]},
            'improvement_plan':{'objective':'old unrelated source'},'improvement_plan_generation':1}
        request={'request_id':'stage-test','game':'fps','user_authorized':True,'experiment':str(experiment),
            'manifest_sha256':sha((experiment/'manifest.json').read_bytes()),
            'expected_working_id':old['id'],'anchor_id':old['id']}
        stack.enter_context(patch.object(intake,'ROOT',root))
        stack.enter_context(patch('coach.fps_full_navigation.identity',return_value=identity))
        stack.enter_context(patch('coach.fps_full_navigation.path',return_value=root/'state/awareness/agent.json'))
        stack.enter_context(patch('coach.validate.check',return_value=(True,'PASS runtime')))
        stack.enter_context(patch('coach.training.check_replay',return_value=(True,'PASS recorded inputs')))
        stack.enter_context(patch.object(fps_workflow,'navigation_revision',return_value={'kind':'shared_navigation_repair'}))
        stack.enter_context(patch.object(fps_workflow,'navigation_repair_base',side_effect=lambda s,*a:s['fps_navigation_base']))
        stack.enter_context(patch('coach.release.prepare',return_value={'archive':'reviewed-v22.zip'}))
        return state,request,root

    def test_frozen_round_stages_next_draft_and_keeps_live_identity(self):
        with tempfile.TemporaryDirectory() as directory,ExitStack() as stack:
            state,request,_=self.fixture(directory,stack);before=copy.deepcopy(state)
            updated,draft,destination=intake.prepare(state,request)
            self.assertEqual(state,before)
            self.assertEqual(destination,'next_draft');self.assertEqual(draft['series_version'],22)
            self.assertEqual(updated['draft'],before['draft']);self.assertEqual(updated['B'],before['B'])
            self.assertEqual(updated['session'],before['session'])
            self.assertEqual(updated['fps_navigation_base']['id'],draft['id'])
            self.assertEqual(continuous.working(updated)['id'],draft['id'])
            self.assertNotEqual(continuous.working(updated)['id'],request['expected_working_id'])
            self.assertNotIn('uploaded_id',draft);self.assertFalse(draft['upload_requested'])
            self.assertNotIn('improvement_plan',updated)

    def test_unfrozen_session_selects_current_draft_without_enabling_upload(self):
        with tempfile.TemporaryDirectory() as directory,ExitStack() as stack:
            state,request,_=self.fixture(directory,stack)
            state['session']={'enabled':True,'status':'improving'}
            updated,draft,destination=intake.prepare(state,request)
            self.assertEqual(destination,'draft');self.assertEqual(updated['draft']['id'],draft['id'])
            self.assertEqual(updated['session'],state['session']);self.assertFalse(draft['upload_requested'])

    def test_changed_parent_and_changed_manifest_do_not_clobber_selection(self):
        with tempfile.TemporaryDirectory() as directory,ExitStack() as stack:
            state,request,_=self.fixture(directory,stack);before=copy.deepcopy(state)
            with self.assertRaisesRegex(ValueError,'selected draft changed'):
                intake.prepare(state,{**request,'expected_working_id':'stale-parent'})
            manifest=Path(request['experiment'])/'manifest.json';manifest.write_text('{}')
            with self.assertRaisesRegex(ValueError,'manifest changed'):
                intake.prepare(state,request)
            self.assertEqual(state,before)

    def test_current_replay_failure_keeps_original_state(self):
        with tempfile.TemporaryDirectory() as directory,ExitStack() as stack:
            state,request,_=self.fixture(directory,stack);before=copy.deepcopy(state)
            with patch('coach.training.check_replay',return_value=(False,'FAIL invalid return')):
                with self.assertRaisesRegex(ValueError,'recorded-input replay'):
                    intake.prepare(state,request)
            self.assertEqual(state,before)

    def test_failed_intake_is_recorded_once_without_replacing_draft(self):
        with tempfile.TemporaryDirectory() as directory,ExitStack() as stack:
            state,request,root=self.fixture(directory,stack);store=root/'state'
            continuous.write(store/intake.FLAG,request);old=copy.deepcopy(state['draft'])
            with patch.object(intake,'prepare',side_effect=ValueError('proof mismatch')),patch.object(loop,'save_state') as save:
                message=intake.consume(state,store)
            self.assertIn('proof mismatch',message);save.assert_called_once()
            self.assertEqual(state['draft'],old);self.assertFalse((store/intake.FLAG).exists())
            self.assertEqual(json.loads((store/'fps_navigation_stage.json').read_text())['status'],'failed')


if __name__=='__main__':unittest.main()
