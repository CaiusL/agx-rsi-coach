import io
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from coach import loop, manual_jobs, ui

class ManualJobTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.patchers=[patch.object(manual_jobs,'STATE',self.root),patch.object(loop,'STATE',self.root),patch.object(ui,'STATE',self.root)]
        for p in self.patchers:p.start()
    def tearDown(self):
        for p in reversed(self.patchers):p.stop()
        self.tmp.cleanup()
    def handler(self,path,payload):
        h=object.__new__(ui.Handler);h.path=path
        raw=json.dumps(payload).encode();h.rfile=io.BytesIO(raw)
        h.headers={'Content-Length':str(len(raw))};responses=[]
        h._json=lambda body,status=200:responses.append((status,body))
        with patch.object(ui,'_token_ok',return_value=True):ui.Handler.do_POST(h)
        return responses[-1]
    def test_fps_route_only_creates_fps_request(self):
        status,result=self.handler('/api/games/fps/improve',{'game':'fps','upload':False,'request_id':'fps-only'})
        self.assertEqual(status,200)
        self.assertEqual(result['game'],'fps')
        self.assertTrue((self.root/'manual_improve_fps.json').exists())
        self.assertFalse((self.root/'manual_improve_racing.json').exists())
    def test_conflicting_url_and_payload_never_queue_either_game(self):
        status,_=self.handler('/api/games/fps/improve',{'game':'racing','upload':True})
        self.assertEqual(status,400)
        self.assertEqual(list(self.root.glob('manual_improve_*.json')),[])
    def test_monitoring_hold_only_allows_each_opted_in_local_rsi(self):
        from coach import local_rsi, upload_control

        with patch.object(upload_control, 'STORE', self.root), patch.object(local_rsi, 'start',
                side_effect=lambda store, game: {'status': 'queued', 'game': game}) as start:
            upload_control.set_paused(True)
            (self.root / 'monitoring-only').touch()
            path = '/api/games/fps/local-rsi'
            self.assertEqual(self.handler(path, {'game': 'fps'})[0], 409)
            (self.root / 'local-fps-rsi').touch()
            self.assertEqual(self.handler(path, {'game': 'racing'})[0], 400)
            for restricted in ('/api/games/fps/session', '/api/games/fps/upload',
                               '/api/games/racing/session', '/api/upload-control'):
                with self.subTest(path=restricted):
                    self.assertEqual(self.handler(restricted, {'game': 'fps', 'paused': False})[0], 409)
            start.assert_not_called()
            self.assertEqual(self.handler(path, {'game': 'fps'}),
                             (202, {'ok': True, 'status': 'queued', 'game': 'fps'}))
            start.assert_called_once_with(self.root, 'fps')
            racing = '/api/games/racing/local-rsi'
            self.assertEqual(self.handler(racing, {'game': 'racing'})[0], 409)
            (self.root / 'local-racing-rsi').touch()
            self.assertEqual(self.handler(racing, {'game': 'fps'})[0], 400)
            self.assertEqual(self.handler(racing, {'game': 'racing'}),
                             (202, {'ok': True, 'status': 'queued', 'game': 'racing'}))
            start.assert_called_with(self.root, 'racing')
            with self.assertRaises(upload_control.UploadsPaused):
                upload_control.require_allowed()
            (self.root / 'upload_control.json').write_text('{"paused": false}')
            self.assertEqual(self.handler(path, {'game': 'fps'})[0], 409)
            self.assertEqual(self.handler(racing, {'game': 'racing'})[0], 409)
            with patch.object(local_rsi, 'stop', return_value={'status': 'stopping'}) as stop:
                self.assertEqual(self.handler('/api/games/fps/stop-local-rsi', {'game': 'fps'}),
                                 (202, {'ok': True, 'status': 'stopping'}))
                stop.assert_called_once_with(self.root, 'fps')

    def test_monitoring_hold_allows_saving_an_account_but_blocks_publication(self):
        from coach import upload_control

        (self.root / 'monitoring-only').touch()
        with patch.object(upload_control, 'STORE', self.root), \
             patch.object(upload_control, 'account_key', return_value='test-only'), \
             patch.object(upload_control, 'runtime_ready', return_value=False):
            upload_control.set_paused(True)
            status, result = self.handler('/api/upload-control', {'account': 'AGX_API_KEY_3'})
            self.assertEqual(status, 200)
            self.assertEqual(result['account'], 'AGX_API_KEY_3')
            self.assertTrue(result['paused'])
            self.assertEqual(upload_control.target(), 'AGX_API_KEY_3')
            self.assertEqual(self.handler('/api/upload-control', {'paused': False})[0], 409)
            with self.assertRaises(upload_control.UploadsPaused):
                upload_control.require_allowed()

    def test_repeated_click_does_not_replace_pending_job(self):
        first=manual_jobs.enqueue('fps',False,'first')
        second=manual_jobs.enqueue('fps',True,'second')
        self.assertTrue(second['duplicate'])
        self.assertEqual(second['request_id'],'first')
        self.assertFalse(second['upload'])
    def test_running_job_prevents_second_queue(self):
        manual_jobs.enqueue('fps',False,'first');req=manual_jobs.claim('fps')
        duplicate=manual_jobs.enqueue('fps',True,'second')
        self.assertTrue(duplicate['duplicate'])
        self.assertFalse((self.root/'manual_improve_fps.json').exists())
        manual_jobs.finish(req)
        self.assertIsNone(manual_jobs.running('fps'))
    def test_fps_consumer_cannot_execute_racing(self):
        manual_jobs.enqueue('fps',False,'one')
        cfg=SimpleNamespace(account_key=lambda g,s:'test-key' if s=='A' else '',base_url='http://unused')
        with patch.object(loop,'load_state',return_value={}),patch.object(loop,'manual_improve') as improve,patch.object(loop,'Agx'),patch.object(loop,'log'):
            loop.tick(cfg,'fps')
        self.assertEqual(improve.call_args.args[1],'fps')
        self.assertEqual(improve.call_count,1)
        self.assertEqual(improve.call_args.kwargs['request_id'],'one')
        events=[json.loads(l) for l in (self.root/'manual_requests.jsonl').read_text().splitlines()]
        self.assertEqual([r['event'] for r in events],['queued','started','finished'])
        self.assertEqual({r['game'] for r in events},{'fps'})
    def test_misrouted_queue_is_rejected(self):
        (self.root/'manual_improve_racing.json').write_text(json.dumps({'game':'fps','request_id':'wrong','upload':False}))
        self.assertIsNone(manual_jobs.claim('racing'))
        self.assertIsNone(manual_jobs.running('racing'))

    def test_legacy_improve_request_cannot_request_upload(self):
        status,result=self.handler('/api/improve',{'game':'fps','upload':True,'request_id':'old-client'})
        self.assertEqual(status,200)
        self.assertEqual(result['action'],'improve')
        self.assertFalse(result['upload'])
    def test_upload_endpoint_queues_exact_selected_snapshot(self):
        from coach.strategies import seed
        draft={'strategy':seed('fps'),'code':'selected bytes','ready':True}
        selected=loop.draft_id(draft)
        (self.root/'fps.json').write_text(json.dumps({'draft':draft}))
        status,result=self.handler('/api/games/fps/upload',{'game':'fps','draft_id':selected,'request_id':'upload-only'})
        self.assertEqual(status,200)
        self.assertEqual(result['action'],'upload')
        self.assertEqual(result['draft_id'],selected)
        self.assertTrue(result['upload'])
    def test_upload_endpoint_rejects_stale_snapshot(self):
        from coach.strategies import seed
        (self.root/'fps.json').write_text(json.dumps({'draft':{'strategy':seed('fps'),'code':'new bytes','ready':True}}))
        status,_=self.handler('/api/games/fps/upload',{'game':'fps','draft_id':'old-snapshot'})
        self.assertEqual(status,409)
        self.assertFalse((self.root/'manual_improve_fps.json').exists())
    def test_upload_cannot_silently_replace_a_queued_improvement(self):
        manual_jobs.enqueue('fps',False,'improve',action='improve')
        with self.assertRaises(ValueError):
            manual_jobs.enqueue('fps',True,'upload',action='upload',draft_id='snapshot')

    def test_upload_worker_does_not_run_improvement(self):
        manual_jobs.enqueue('fps',True,'explicit-upload',action='upload',draft_id='selected-snapshot')
        cfg=SimpleNamespace(account_key=lambda g,slot:'test-key' if slot=='A' else '',base_url='http://unused')
        with patch.object(loop,'load_state',return_value={}),patch.object(loop,'manual_improve') as improve,patch.object(loop,'upload_draft',return_value=True) as upload,patch.object(loop,'Agx'),patch.object(loop,'log'):
            loop.tick(cfg,'fps')
        improve.assert_not_called()
        self.assertEqual(upload.call_args.args[4],'selected-snapshot')

    def test_targeted_replacement_preserves_fallback_across_refusal_then_promotes_on_confirmation(self):
        from coach.strategies import seed
        from coach.release_preview import selection
        target=(datetime.now(timezone.utc)+timedelta(minutes=10)).isoformat()
        old={'code':'old','strategy':seed('fps'),'ready':True}
        fresh={'code':'new','strategy':seed('fps'),'ready':True}
        old['id']=old['uploaded_id']=loop.draft_id(old);fresh['id']=loop.draft_id(fresh)
        receipt={'stage':'published','outcome':'complete','draft_id':old['id'],'active_from':target,
            'activation_response':{'version_id':'original'}}
        state={'phase':'play_B','A':{},'B':{'live_hash':old['id']},'draft':old,'next_draft':fresh,
            'release_attempt':receipt,'session':{'enabled':True,'status':'uploaded','round_at':target,
                'selected_id':old['id'],'release_snapshot':dict(old)}}
        req=manual_jobs.enqueue('fps',action='upload',draft_id=fresh['id'],target_round_at=target)
        self.assertEqual(req['target_round_at'],target)
        with self.assertRaises(ValueError):
            manual_jobs.enqueue('fps',action='upload',draft_id=fresh['id'],target_round_at=(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat())
        def confirm(cfg,game,work,client,slot,**kwargs):
            self.assertEqual(kwargs['target_round_at'],target)
            self.assertEqual(work['draft']['id'],fresh['id'])
            work['B'].update(active_from=target,live_hash=fresh['id'])
            return True
        with patch.object(loop,'validate_release',return_value=('test rejection','FAIL replay')),patch.object(loop,'save_state'),patch.object(loop,'log'):
            self.assertFalse(loop.upload_replacement(None,'fps',state,None,fresh['id'],'request',target))
            self.assertEqual(state['draft']['id'],old['id'])
        with patch.object(loop,'validate_release',return_value=(None,'PASS replay')),patch.object(loop,'save_state'),patch.object(loop,'log'),patch.object(loop,'ensure_live',side_effect=confirm):
            self.assertTrue(loop.upload_replacement(None,'fps',state,None,fresh['id'],'request',target))
        self.assertEqual(state['session']['replacement_fallback']['receipt'],receipt)
        self.assertEqual(state['session']['release_snapshot']['id'],old['id'])
        self.assertEqual(selection(state)[0]['id'],fresh['id'])
        self.assertEqual(state['draft']['uploaded_id'],fresh['id'])

    def test_changed_remote_round_after_bundle_admission_cannot_publish(self):
        from tests.test_release_readiness import admission_client, reviewed_plan
        target=(datetime.now(timezone.utc)+timedelta(minutes=8)).isoformat()
        later=(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat()
        state={'A':{'agent_id':'agent'}}
        draft,archive=reviewed_plan(state,self.root/'releases')
        state['B']=dict(draft)
        state['release_preflight']={'passed':True,'draft_id':draft['id'],
                                    'runtime_bundle_sha256':draft['fps_plan']['bundle_sha256']}
        client=admission_client(draft,'admitted')
        with patch.object(loop,'round_payload',side_effect=[{'next_round':{'start_at':t}} for t in (target,later)]), \
             patch.object(loop,'register'),patch.object(loop,'quota_open',return_value=True),patch.object(loop,'note_upload'):
            with self.assertRaises(loop.ReplacementRoundClosed):
                loop.ensure_live(None,'fps',state,client,'B',True,
                    release_id='release',persist=lambda *_:None,target_round_at=target)
        self.assertEqual(client.post_zip.call_args.args[1],archive)
        client.get.assert_called_once_with('/api/v1/python-submissions/bundles/admitted')
        client.post_json.assert_not_called()
        self.assertEqual(state['release_attempt']['submission_id'],'admitted')
        self.assertNotIn('activation_response',state['release_attempt'])

if __name__=='__main__':unittest.main()
