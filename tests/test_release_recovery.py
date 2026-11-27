import copy
from contextlib import ExitStack
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from coach import fps_evaluation, fps_plan, fps_plan_workflow, loop, manual_jobs, match_retention, release, sessions, training
from coach.agx import AgxError
from tests.test_draft_upload import state_for


class ReleaseRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack()
        self.addCleanup(self.stack.close)
        tmp=self.stack.enter_context(tempfile.TemporaryDirectory())
        self.root=Path(tmp)
        self.stack.enter_context(patch.object(loop,'STATE',self.root))
        self.stack.enter_context(patch.object(manual_jobs,'STATE',self.root))
        self.stack.enter_context(patch.object(training,'STORE',self.root/'training'))
        self.stack.enter_context(patch.object(loop.improvement_queue,'mark'))
        self.stack.enter_context(patch.object(loop,'log'))
        self.stack.enter_context(patch.object(release,'STORE',self.root/'releases'))
        self.stack.enter_context(patch('coach.fps_obstruction_trial.plan_preservation_identity',return_value={'fixture':'v1'}))
        self.assess=self.stack.enter_context(patch.object(fps_plan_workflow,'assess',
            return_value=(True,'PASS fps_plan_tactics: fixture',{'ok':True})))
        self.state=state_for()
        try:
            reference=fps_plan.reference()
        except FileNotFoundError as exc:
            self.skipTest(f'Local admitted package inputs unavailable: {exc.filename}')
        book=fps_plan.apply_proposal(reference.book,{'expect_site':'B','name':'reviewed'})
        archive=fps_plan.build(book)
        draft={'strategy':book,'code':reference.members['agent.py'].decode(),'ready':True,
               'fps_plan':{**fps_plan.verify(archive),'lever':'expect_site'}}
        self.selected=draft['id']=loop.draft_id(draft)
        draft['release_files']=release.prepare('fps',self.state,draft,archive=archive)
        now=datetime.now(timezone.utc)
        self.session=sessions.new({'start_at':(now+timedelta(minutes=11,seconds=59)).isoformat()},now)
        self.state.update(draft=draft,session=self.session)

    def test_preflight_deadline_retries_selected_draft_after_restart(self):
        self.assess.side_effect=sessions.Deadline()
        with patch.object(loop,'ensure_live') as remote:
            loop.session_step(None,'fps',self.state,None)
        remote.assert_not_called()
        restarted=loop.load_state('fps')
        self.assertEqual(restarted['session']['status'],'retrying_preflight')
        self.assertNotIn('upload_started',restarted['session'])
        self.assertEqual(sessions.stage(restarted['session']),'upload')
        with patch.object(loop,'upload_draft',return_value=True) as upload:
            loop.session_step(None,'fps',restarted,None)
        self.assertEqual(upload.call_args.args[4],self.selected)
        self.assertEqual(restarted['session']['status'],'uploaded')

    def test_settling_preflights_and_restart_reuses_the_success(self):
        now=datetime.now(timezone.utc)
        self.session.update(upload_at=(now+timedelta(seconds=40)).isoformat(),
                            model_stop_at=(now-timedelta(seconds=20)).isoformat())
        with patch.object(loop,'ensure_live',return_value=True) as remote,patch.object(loop,'manual_improve') as model:
            loop.session_step(None,'fps',self.state,None)
            remote.assert_not_called()
            model.assert_not_called()
            self.assertEqual(self.state['release_preflight']['draft_id'],self.selected)
            restarted=loop.load_state('fps')
            restarted['session']['upload_at']=(now-timedelta(seconds=1)).isoformat()
            loop.session_step(None,'fps',restarted,None)
            self.assertEqual(restarted['session']['status'],'uploaded')
            remote.assert_called_once()
            self.assertEqual(self.assess.call_count,1)

    def test_preflight_cache_requires_identical_inputs_and_current_authority(self):
        def validate():
            self.assertIsNone(loop.validate_release('fps',self.state,self.selected)[0])
        with patch('coach.fps_obstruction_trial.plan_preservation_identity',return_value='fixture-one') as fixture:
            validate()
            validate()
            self.assertEqual(self.assess.call_count,1)
            fixture.return_value='fixture-two'
            validate()
            self.assertEqual(self.assess.call_count,2)
            self.state['round_authority']={'author':'codex','draft_id':'pinned',
                'round_at':self.session['round_at']}
            with self.assertRaises(ValueError):
                loop.validate_release('fps',self.state,self.selected)
            self.assertEqual(self.assess.call_count,2)

    def test_settling_leaves_a_due_peer_or_already_uploaded_draft_alone(self):
        now=datetime.now(timezone.utc)
        self.session.update(upload_at=(now+timedelta(seconds=40)).isoformat(),
                            model_stop_at=(now-timedelta(seconds=20)).isoformat())
        due=sessions.new({'start_at':(now+timedelta(minutes=11)).isoformat()},now)
        with patch.object(loop,'load_state',return_value={'session':due}),patch.object(loop,'validate_release') as validate:
            loop.session_step(None,'fps',self.state,None)
            validate.assert_not_called()
            self.assertNotIn('settling_preflight_draft',self.session)
        self.state['draft']['uploaded_id']=self.selected
        with patch.object(loop,'validate_release') as validate:
            loop.session_step(None,'fps',self.state,None)
            validate.assert_not_called()

    def test_racing_preflight_retry_cannot_substitute_a_new_draft(self):
        self.session.update(status='retrying_preflight',selected_id='earlier-draft')
        with patch.object(loop,'upload_draft') as upload:
            loop.session_step(None,'racing',self.state,None)
        upload.assert_not_called()
        self.assertEqual(self.session['status'],'upload_failed')

    def test_failed_manual_upload_preserves_active_session(self):
        manual_jobs.enqueue('fps',True,'stale-click',action='upload',draft_id='stale')
        cfg=SimpleNamespace(account_key=lambda *_:'test',base_url='http://unused')
        with patch.object(loop,'load_state',return_value=self.state),patch.object(match_retention,'latest_only',return_value=False),patch.object(loop,'Agx'):
            loop.tick(cfg,'fps')
        self.assertTrue(self.state['session']['enabled'])
        self.assertEqual(self.state['manual_result']['status'],'upload_failed')

    def test_successful_manual_upload_waits_for_next_result_without_disabling_auto_session(self):
        manual_jobs.enqueue('fps',action='upload',draft_id=self.selected)
        cfg=SimpleNamespace(account_key=lambda *_:'test',base_url='http://unused')
        with patch.object(loop,'load_state',return_value=self.state),patch.object(match_retention,'latest_only',return_value=False),\
             patch.object(loop,'Agx'),patch.object(loop,'upload_draft',return_value=True):
            loop.tick(cfg,'fps')
        self.assertTrue(self.session['enabled'])
        self.assertEqual(self.session['status'],'uploaded')
        self.assertEqual(self.session['selected_id'],self.selected)
        self.assertEqual(sessions.stage(self.session),'complete')

    def test_manual_upload_does_not_restart_a_deliberately_stopped_session(self):
        self.session.update(enabled=False,status='stopped')
        manual_jobs.enqueue('fps',action='upload',draft_id=self.selected)
        cfg=SimpleNamespace(account_key=lambda *_:'test',base_url='http://unused')
        with patch.object(loop,'load_state',return_value=self.state),patch.object(match_retention,'latest_only',return_value=False),\
             patch.object(loop,'Agx'),patch.object(loop,'upload_draft',return_value=True):
            loop.tick(cfg,'fps')
        self.assertFalse(self.session['enabled'])

    def test_rearmed_late_session_recognizes_existing_publication_for_its_round(self):
        self.session.update(round_at=(datetime.now(timezone.utc)+timedelta(minutes=5)).isoformat(),
                            upload_at=(datetime.now(timezone.utc)-timedelta(minutes=7)).isoformat(),
                            model_stop_at=(datetime.now(timezone.utc)-timedelta(minutes=8)).isoformat())
        self.state['draft']['uploaded_id']=self.selected
        self.state['B']['live_hash']=self.selected
        self.state['release_attempt']={'stage':'published','outcome':'complete','draft_id':self.selected,
            'active_from':self.session['round_at'],'activation_response':{'version_id':'confirmed'}}
        with patch.object(loop,'round_payload') as remote:
            loop.session_step(None,'fps',self.state,None)
        remote.assert_not_called()
        self.assertEqual(self.session['status'],'uploaded')
        self.assertEqual(sessions.stage(self.session),'complete')

    def test_publication_for_another_round_does_not_hide_a_missed_window(self):
        self.session.update(round_at=(datetime.now(timezone.utc)+timedelta(minutes=5)).isoformat(),
                            upload_at=(datetime.now(timezone.utc)-timedelta(minutes=7)).isoformat(),
                            model_stop_at=(datetime.now(timezone.utc)-timedelta(minutes=8)).isoformat())
        self.state['draft']['uploaded_id']=self.selected
        self.state['B']['live_hash']=self.selected
        self.state['release_attempt']={'stage':'published','outcome':'complete','draft_id':self.selected,
            'active_from':(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat(),
            'activation_response':{'version_id':'other-round'}}
        with patch.object(loop,'round_payload',return_value={'round_state':'running'}):
            loop.session_step(None,'fps',self.state,None)
        self.assertEqual(self.session['status'],'missed_window')

    def test_already_cached_missed_marker_is_recovered_from_matching_receipt(self):
        self.session.update(status='missed_window')
        self.state['draft']['uploaded_id']=self.selected
        self.state['B']['live_hash']=self.selected
        self.state['release_attempt']={'stage':'published','outcome':'complete','draft_id':self.selected,
            'active_from':self.session['round_at'],'activation_response':{'version_id':'confirmed'}}
        with patch.object(loop,'watch_manual_game',return_value='waiting'),patch.object(loop,'round_payload') as remote:
            loop.session_step(None,'fps',self.state,None)
        remote.assert_not_called()
        self.assertEqual(self.session['status'],'uploaded')

    def test_missing_evaluation_evidence_preserves_draft_and_retries(self):
        draft_before=copy.deepcopy(self.state['draft'])
        self.assess.side_effect=fps_evaluation.EvidenceUnavailable('timeout')
        with patch.object(loop,'ensure_live') as remote:
            loop.session_step(None,'fps',self.state,None)
        remote.assert_not_called()
        self.assertEqual(self.state['draft'],draft_before)
        self.assertEqual(self.session['status'],'retrying_preflight')
        self.assertEqual(sessions.stage(self.session),'upload')

    def trace(self, mid, seat):
        raw,summary=training.paths('fps',mid,seat)
        raw.parent.mkdir(parents=True,exist_ok=True)
        raw.write_text('{}\n')
        data={'status':'verified','match_id':mid,'seat':seat,'sha256':'s','file_size':raw.stat().st_size,'file_mtime_ns':raw.stat().st_mtime_ns}
        summary.write_text(json.dumps(data))
        return data

    def test_latest_only_corpus_waits_for_current_match_and_seat(self):
        old,new=str(uuid4()),str(uuid4())
        old_data=self.trace(old,2)
        self.trace(new,3)
        (self.root/'retention.json').write_text('{"mode":"latest_per_game"}')
        focus={'match_id':new,'seat':2,'training':old_data}
        self.assertEqual(fps_evaluation.corpus(focus),[])
        self.assertEqual(fps_evaluation.assess('src',{},'src',{},focus)['status'],'evidence_unavailable')
        with self.assertRaises(training.EvidenceUnavailable):training.check_replay('fps','src',{},focus)
        self.trace(new,2)
        self.assertEqual(fps_evaluation.corpus(focus)[0][1],training.paths('fps',new,2)[0])

    def test_timeout_retries_both_replay_workers(self):
        data=self.trace(str(uuid4()),1)
        focus={'training':data,'seat':1,'match_id':data['match_id']}
        recovered=SimpleNamespace(stdout='{"ok":true,"facts":{"calls":1}}')
        with patch('subprocess.run',side_effect=[subprocess.TimeoutExpired('run',90),recovered]) as runner:
            with self.assertRaises(training.EvidenceUnavailable):
                training.check_replay('fps','src',{},focus)
            self.assertTrue(training.check_replay('fps','src',{},focus)[0])
            self.assertEqual(runner.call_count,2)
        completed=SimpleNamespace(stdout='{"ok":false,"reasons":["measured regression"]}')
        with patch('subprocess.run',side_effect=[subprocess.TimeoutExpired('run',180),completed]) as runner:
            first=fps_evaluation.assess('src',{},'base',{},focus)
            second=fps_evaluation.assess('src',{},'base',{},focus)
            self.assertEqual(first['status'],'evaluation_unavailable')
            self.assertEqual(second['reasons'],['measured regression'])
            self.assertEqual(runner.call_count,2)

    def test_publication_timeout_resumes_with_original_idempotency_key(self):
        client=Mock(api_key='synthetic')
        sha=self.state['draft']['fps_plan']['bundle_sha256']
        client.post_zip.return_value=(200,{},b'{"submission_id":"bundle","admission":"passed"}')
        client.get.return_value=(200,{},json.dumps({'id':'bundle','agent_id':'agent','bundle_sha256':sha,
            'contract_id':'rsi-fps-5.5','version_id':'admitted','admission':'passed'}).encode())
        client.post_json.side_effect=[AgxError('timeout'),(200,{},b'{"version_id":"admitted","agent_id":"agent","submission_id":"bundle"}')]
        live_before=copy.deepcopy(self.state['B'])
        for target,value in [('check',(True,'PASS fixture')),('quota_open',True),('round_payload',{}),
                             ('ensure_agent','agent'),('register',None),('note_upload',None)]:
            self.stack.enter_context(patch.object(loop,target,return_value=value))
        loop.session_step(None,'fps',self.state,client)
        restarted=loop.load_state('fps')
        self.assertEqual(restarted['session']['status'],'confirmation_required')
        self.assertEqual(restarted['B'],live_before)
        self.assertEqual(sessions.stage(restarted['session']),'complete')
        self.assertTrue(loop.upload_draft(None,'fps',restarted,client,self.selected,'explicit-retry'))
        self.assertEqual(client.post_zip.call_count,1)
        self.assertEqual(client.post_json.call_count,2)
        self.assertEqual(*(call.kwargs['idempotency'] for call in client.post_json.call_args_list))
        self.assertEqual(restarted['draft']['uploaded_id'],self.selected)

    def test_restart_recovers_recorded_publication_without_resubmitting(self):
        sha=self.state['draft']['fps_plan']['bundle_sha256']
        self.state['release_attempt']={'stage':'published','game':'fps','draft_id':self.selected,
            'confirmed_at':'2026-11-16T00:00:00Z','active_from':self.session['round_at'],
            'agent_id':'agent','submission_id':'submission','bundle_sha256':sha,'remote_bundle_sha256':sha,
            'admitted_version_id':'version',
            'activation_response':{'agent_id':'agent','submission_id':'submission','version_id':'version'}}
        self.session.update(upload_started='now',status='uploading',selected_id=self.selected,
                            next_watch_at=(datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat())
        with patch.object(loop,'ensure_live') as remote:
            loop.session_step(None,'fps',self.state,None)
        remote.assert_not_called()
        self.assertEqual(self.session['status'],'uploaded')
        self.assertEqual(self.state['draft']['uploaded_id'],self.selected)
        self.assertEqual(self.state['B']['submission_id'],'submission')
