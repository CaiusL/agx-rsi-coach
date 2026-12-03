import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from coach import config,loop,release,release_preview,ui,upload_test


class SubmissionFileTests(unittest.TestCase):
    def setUp(self):
        self.folder=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(release,'STORE',self.folder))

    def draft(self,name='selected',version=18):
        code='def act(o): return '+repr({'name':name})+'\n'
        draft={'strategy':{'name':name},'code':code,'ready':True,'series_version':version}
        identity=draft['id']=loop.draft_id(draft)
        folder=self.folder/'series'/f'fps-v{version}-{identity[:12]}';folder.mkdir(parents=True)
        archive=folder/f'fps-v{version}.zip';blob=io.BytesIO()
        with zipfile.ZipFile(blob,'w') as package:
            package.writestr('agent.py',code);package.writestr('strategy.py','STRATEGY = '+repr(draft['strategy']))
        data=blob.getvalue();archive.write_bytes(data);digest=hashlib.sha256(data).hexdigest()
        manifest=folder/'manifest.json';manifest.write_text(json.dumps({'game':'fps','draft_id':identity,
            'local_version':version,'bundle_sha256':digest,'files':{archive.name:digest}}))
        draft['release_files']={'archive':str(archive),'manifest':str(manifest),'draft_id':identity,'bundle_sha256':digest}
        return draft

    def test_preview_and_source_are_the_exact_packaged_snapshot_without_writes(self):
        draft=self.draft();state={'phase':'play_B','draft':draft,'B':{'live_hash':'published'},'session':{'enabled':True,'upload_at':'2026-11-17T03:48:00Z'}}
        before=copy.deepcopy(state);view=release_preview.view('fps',state)
        self.assertEqual(view['status'],'ready');self.assertEqual(view['version'],18)
        self.assertEqual([f['name'] for f in view['files']],['agent.py','strategy.py'])
        body,kind,name,download=release_preview.read_file('fps',draft['id'],view['bundle_sha256'],'agent.py')
        self.assertEqual(body,draft['code'].encode());self.assertTrue(kind.startswith('text/plain'))
        self.assertEqual(name,'agent.py');self.assertFalse(download)
        data,_,name,download=release_preview.read_file('fps',draft['id'],view['bundle_sha256'],'bundle')
        self.assertEqual(data,Path(draft['release_files']['archive']).read_bytes());self.assertTrue(download)
        self.assertEqual(name,'fps-v18.zip');self.assertEqual(state,before)

    def test_frozen_selection_wins_over_newer_work_until_it_is_uploaded(self):
        frozen=self.draft('frozen',18);newer=self.draft('newer',19)
        state={'phase':'play_B','draft':newer,'B':{'live_hash':'published'},'session':{'enabled':True,'release_snapshot':frozen}}
        view=release_preview.view('fps',state)
        self.assertEqual(view['id'],frozen['id']);self.assertTrue(view['frozen'])
        state.update(draft=frozen,next_draft=newer);state['B']['live_hash']=frozen['id']
        view=release_preview.view('fps',state)
        self.assertEqual(view['id'],newer['id']);self.assertEqual(view['scope'],'following_round')
        self.assertIsNone(view['upload_at'])

    def test_old_inactive_slot_does_not_make_a_selected_draft_look_uploaded(self):
        draft=self.draft();view=release_preview.view('fps',{'phase':'play_B','draft':draft,'A':{'live_hash':draft['id']},'B':{'live_hash':'other'}})
        self.assertEqual(view['status'],'ready')

    def test_rebuilt_live_draft_recovers_exact_published_archive(self):
        draft = self.draft()
        prepared = draft.pop('release_files')
        identity = draft['id']
        publication = {'draft_id':identity, 'bundle_sha256':prepared['bundle_sha256']}
        state = {'phase':'play_B', 'B':{'live_hash':identity}, 'draft':draft,
                 'counted_series':{'releases':[publication]},
                 'session':{'enabled':True,'upload_at':'2026-11-21T17:48:00Z','release_snapshot':draft}}
        before = copy.deepcopy(state)
        view = release_preview.view('fps', state)
        self.assertEqual(view['status'], 'uploaded')
        self.assertTrue(view['published'])
        self.assertIsNone(view['upload_at'])
        self.assertEqual(view['bundle_sha256'], prepared['bundle_sha256'])
        blob, _, name, _ = release_preview.read_file('fps', identity, view['bundle_sha256'], 'bundle')
        self.assertEqual(name, 'fps-v18.zip')
        self.assertEqual(blob, Path(prepared['archive']).read_bytes())
        self.assertEqual(state, before)

        publication['bundle_sha256'] = '1' * 64
        view = release_preview.view('fps', state)
        self.assertEqual(view['status'], 'files_unavailable')
        self.assertTrue(view['published'])
        self.assertIsNone(view['upload_at'])

    def test_modified_or_mismatched_archives_are_not_offered(self):
        draft=self.draft();draft['release_files']['draft_id']='different'
        self.assertEqual(release_preview.view('fps',{'draft':draft})['status'],'files_unavailable')
        draft['release_files']['draft_id']=draft['id'];Path(draft['release_files']['archive']).write_bytes(b'changed bytes')
        self.assertEqual(release_preview.view('fps',{'draft':draft})['status'],'files_unavailable')
        with self.assertRaises(ValueError):release_preview.read_file('fps',draft['id'],draft['release_files']['bundle_sha256'],'agent.py')

    def test_release_reader_cannot_read_arbitrary_paths_or_wrong_bundle(self):
        draft=self.draft();digest=draft['release_files']['bundle_sha256']
        for game,identity,sha,name in [('fps',draft['id'],digest,'../.env'),('fps',draft['id'],digest,'/etc/passwd'),
            ('fps',draft['id'],digest,'secret.env'),('racing',draft['id'],digest,'agent.py'),('fps',draft['id'],'0'*64,'agent.py')]:
            with self.subTest(name=name),self.assertRaises(FileNotFoundError):release_preview.read_file(game,identity,sha,name)
        outside=self.folder.parent/'outside-preview.zip';draft['release_files']['archive']=str(outside)
        self.assertEqual(release_preview.view('fps',{'draft':draft})['status'],'files_unavailable')

    def test_http_download_route_uses_existing_auth_and_serves_inline_source(self):
        draft=self.draft();view=release_preview.view('fps',{'draft':draft});handler=object.__new__(ui.Handler)
        handler.path=view['files'][0]['url'];handler.headers={};responses=[]
        handler._send=lambda body,kind,status=200,**kw:responses.append((body,kind,status,kw))
        with patch.object(ui,'_token_ok',return_value=True):handler.do_GET()
        self.assertEqual(responses[-1][0],draft['code'].encode());self.assertEqual(responses[-1][3]['filename'],'agent.py')
        with patch.object(ui,'_token_ok',return_value=False),patch.object(release_preview,'read_file') as read:handler.do_GET()
        self.assertEqual(responses[-1][2],401);read.assert_not_called()

    def test_dummy_upload_sends_the_exact_zip_without_publication_or_cadence_changes(self):
        draft = self.draft()
        state = {'draft': draft, 'session': {'enabled': True}, 'phase': 'play_A',
                 'A': {'live_hash': 'live', 'active_from': '2026-11-17T01:00:00Z'}}
        before = copy.deepcopy(state)
        settings = config._service_settings({'AGX_API_KEY': 'live-fixture-key', 'RACING_B_KEY': 'second-live-fixture-key'})
        cfg = config.Config(**settings, omlx_url='', omlx_model='', omlx_key='', omlx_temp=.3)
        sha = draft['release_files']['bundle_sha256']
        bundle = Path(draft['release_files']['archive']).read_bytes()
        with patch.object(upload_test, 'Agx') as transport, patch.object(loop, 'LEDGER', self.folder/'uploads.json'):
            for key in ('live-fixture-key', 'second-live-fixture-key'):
                with self.assertRaisesRegex(ValueError, 'separate dummy account'):
                    upload_test.submit(cfg, 'fps', state, draft['id'], sha, key)
            with self.assertRaisesRegex(ValueError, 'selected submission changed'):
                upload_test.submit(cfg, 'fps', state, draft['id'], '0'*64, 'dummy-fixture-key')
            transport.assert_not_called()
            client = transport.return_value
            client.post_json.return_value = (201, {}, b'{"agent_id":"dummy-agent"}')
            client.post_zip.return_value = (202, {}, b'{"bundle_id":"bundle-test","admission":"queued"}')
            client.get.return_value = (200, {}, b'{"admission":"passed"}')
            result = upload_test.submit(cfg, 'fps', state, draft['id'], sha, 'dummy-fixture-key')
            self.assertEqual(result, {'agent_id': 'dummy-agent', 'submission_id': 'bundle-test', 'admission': 'passed'})
            self.assertEqual(state, before)
            transport.assert_called_once_with(cfg.base_url, 'dummy-fixture-key')
            self.assertEqual([call.args[0] for call in client.post_json.call_args_list], ['/api/v1/python-submissions/agents'])
            self.assertEqual(client.post_zip.call_args.args[:2], ('/api/v1/python-submissions/agents/dummy-agent/bundles', bundle))
            client.get.assert_called_once_with('/api/v1/python-submissions/bundles/bundle-test')
            for _ in range(4):
                self.assertTrue(loop.note_upload('dummy-fixture-key', limit=cfg.max_uploads))
            self.assertIsNone(loop.uploads_remaining(cfg, 'dummy-fixture-key'))
            upload_test.submit(cfg, 'fps', state, draft['id'], sha, 'dummy-fixture-key', 'dummy-agent')
            self.assertEqual(client.post_zip.call_count, 2)
            cfg.max_uploads = 6
            with self.assertRaisesRegex(ValueError, 'daily upload cap'):
                upload_test.submit(cfg, 'fps', state, draft['id'], sha, 'dummy-fixture-key', 'dummy-agent')
            self.assertEqual(client.post_zip.call_count, 2)
            self.assertEqual(loop.uploads_remaining(cfg, 'dummy-fixture-key'), 0)
            self.assertEqual(loop.uploads_remaining(cfg, 'live-fixture-key'), 6)

    def test_test_upload_route_keeps_api_errors_and_credentials_out_of_response(self):
        from coach.agx import AgxError

        draft = self.draft()
        view = release_preview.view('fps', {'draft': draft})
        (self.folder/'fps.json').write_text(json.dumps({'draft': draft}))
        payload = {'game': 'fps', 'draft_id': draft['id'], 'bundle_sha256': view['bundle_sha256'], 'api_key': 'dummy-fixture-key'}
        raw = json.dumps(payload).encode()
        handler = object.__new__(ui.Handler)
        handler.path = '/api/games/fps/test-upload'
        handler.headers = {'Content-Length': str(len(raw)), 'Origin': 'http://dashboard', 'Host': 'dashboard'}
        handler.rfile = io.BytesIO(raw)
        responses = []
        handler._json = lambda data, status=200: responses.append((data, status))
        with patch.object(ui, '_token_ok', return_value=True), patch.object(ui, 'STATE', self.folder), \
                patch.object(upload_test, 'submit', side_effect=AgxError('sensitive dummy-fixture-key', 401)) as submit:
            handler.do_POST()
        submit.assert_called_once()
        self.assertEqual(responses, [({'error': 'AGX rejected the test request (HTTP 401).'}, 502)])


if __name__=='__main__':unittest.main()
