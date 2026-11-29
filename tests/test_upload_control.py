import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from unittest.mock import patch

from coach import agx, config, continuous, loop, manual_jobs, upload_control, upload_target


class UploadControlTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.store = self.root / 'state'
        (self.root / '.env').write_text('# C\nAGX_API_KEY=secret-c\n# J\nAGX_API_KEY_2=secret-j\n# L\nAGX_API_KEY_3=secret-l\n')
        self.patches = [patch.object(upload_control, 'ROOT', self.root),
                        patch.object(config, 'ROOT', self.root),
                        patch.object(upload_control, 'STORE', self.store)]
        for item in self.patches: item.start()
        self.addCleanup(self.directory.cleanup)
        self.addCleanup(lambda: [item.stop() for item in reversed(self.patches)])

    def test_accounts_are_named_without_exposing_keys(self):
        rows = upload_control.accounts()
        self.assertEqual([r['label'] for r in rows], ['C', 'J', 'L'])
        self.assertTrue(all(r['configured'] for r in rows))
        self.assertNotIn('secret-', json.dumps(rows))
        upload_control.select_account('AGX_API_KEY_2')
        self.assertEqual(upload_control.target(), 'AGX_API_KEY_2')
        self.assertNotIn('secret-', (self.store/'upload_control.json').read_text())
        with self.assertRaises(ValueError): upload_control.select_account('NOT_A_KEY')

    def test_corrupt_controls_fail_closed(self):
        self.store.mkdir()
        (self.store/'upload_control.json').write_text('{')
        self.assertTrue(upload_control.read()['paused'])
        with self.assertRaises(upload_control.UploadsPaused): upload_control.require_allowed()

    def test_paused_blocks_each_submission_write_but_not_reads(self):
        upload_control.set_paused(True)
        client = agx.Agx('https://example.invalid', 'secret')
        paths = ['/api/v1/python-submissions/agents',
                 '/api/v1/python-submissions/competitions/abc/registration',
                 '/api/v1/python-submissions/agents/abc/bundles',
                 '/api/v1/python-submissions/competitions/abc/versions']
        with patch('urllib.request.urlopen') as call:
            for path in paths:
                with self.subTest(path=path), self.assertRaises(upload_control.UploadsPaused):
                    client.post_json(path, {})
            call.assert_not_called()
        self.assertFalse(upload_control.protects('GET', paths[1]))
        upload_control.set_paused(False)
        self.assertFalse(upload_control.read()['paused'])

    def test_monitoring_only_allows_evidence_reads_and_preserves_research_selection(self):
        from coach import fps_plan, racing_experiment, racing_match_data

        upload_control.set_paused(True)
        pause = (self.store / 'upload_control.json').read_bytes()
        (self.store / 'monitoring-only').touch()
        client = agx.Agx('https://example.invalid', 'secret')
        with patch('urllib.request.urlopen') as transport:
            with self.assertRaises(upload_control.UploadsPaused):
                client.post_json('/api/v1/other-write', {})
            transport.assert_not_called()
            client.get('/api/v1/matches')
            self.assertEqual(transport.call_args.args[0].get_method(), 'GET')
        with self.assertRaisesRegex(ValueError, 'stay paused'):
            upload_control.set_paused(False)
        with self.assertRaisesRegex(ValueError, 'suspends'):
            manual_jobs.enqueue('fps', action='improve')
        with self.assertRaisesRegex(ValueError, 'preserves'):
            fps_plan.pin_manual_release(self.root)
        self.assertEqual((self.store / 'upload_control.json').read_bytes(), pause)

        focus = {'match_id':'recorded-result','status':'succeeded','seat':0}
        state = {'phase':'play_A','A':{'last':focus},'B':{},
                 'session':{'enabled':True,'continuous_work':True},'draft':{'id':'existing-draft'}}
        session = copy.deepcopy(state['session'])
        trace = {'match_id':focus['match_id'],'seat':0,'game':'racing','status':'verified',
                 'source_hash':'a'*64,'version_id':'played-version'}
        cfg = SimpleNamespace(base_url='https://example.invalid',account_key=lambda *_: 'secret')
        with patch.object(loop, 'load_state', return_value=state), patch.object(loop, 'save_state'), \
             patch.object(loop, 'watch_manual_game') as poll, patch.object(loop.training, 'read', return_value=trace), \
             patch.object(racing_match_data, 'read', return_value={'status':'verified'}), \
             patch.object(loop.map_awareness, 'refresh'), patch('coach.map_catalog.record'), \
             patch('coach.racing_rules.reconcile'), patch.object(racing_experiment, 'observe') as select, \
             patch.object(continuous, 'collect') as merge:
            self.assertIn('Monitoring only',loop.tick(cfg,'racing'))
            continuous.sync(self.store)
            continuous.start_next(cfg,self.store)
            poll.assert_called_once()
            select.assert_not_called()
            merge.assert_not_called()
        self.assertEqual(focus['played_package']['version_id'],'played-version')
        self.assertEqual(state['session'],session)
        self.assertEqual(state['draft']['id'],'existing-draft')

    def test_pause_keeps_session_and_research_candidate_unfrozen(self):
        upload_control.set_paused(True)
        state = {'session': {'enabled':True, 'continuous_work':True, 'status':'improving'},
                 'draft': {'id':'candidate', 'ready':True}}
        before = copy.deepcopy(state)
        self.assertFalse(continuous.freeze(state, game='fps'))
        self.assertEqual(state, before)
        with patch.object(loop, 'save_state') as save:
            self.assertIn('Uploads paused', loop.session_step(None, 'fps', state, None))
        self.assertTrue(state['session']['enabled'])
        self.assertTrue(state['session']['continuous_work'])
        self.assertTrue(state['session']['uploads_paused'])
        save.assert_called_once()

    def test_paused_poll_updates_both_games_and_research_evidence(self):
        from coach import fps_match_data, racing_match_data

        upload_control.set_paused(True)
        ledger = self.store / 'uploads.json'
        ledger.write_text('{"existing_receipt": 1}')
        for game, collector in (('fps', fps_match_data), ('racing', racing_match_data)):
            with self.subTest(game=game):
                state = {'phase': 'play_B', 'A': {}, 'B': {},
                         'session': {'enabled': True, 'continuous_work': True, 'status': 'missed_window'},
                         'draft': {'id': 'candidate', 'ready': True, 'strategy': {'name': 'candidate'}}}
                match = {'id': game + '-fresh', 'status': 'succeeded', '_seat': 0,
                         'created_at': '2026-11-28T12:00:00+00:00'}
                trace = {'game': game, 'match_id': match['id'], 'seat': 0, 'status': 'verified',
                         'version_id': game + '-version', 'source_hash': 'a' * 64, 'sha256': 'b' * 64}
                before = continuous.evidence_version(state)
                with patch.object(loop, 'fresh_match', return_value=(match, {})) as poll, \
                     patch.object(loop, 'attach_standings'), patch.object(loop, 'log_game'), \
                     patch.object(loop, 'save_state'), patch.object(loop, 'upload_draft') as submit, \
                     patch.object(loop.training, 'read', return_value=trace) as own, \
                     patch.object(collector, 'read', return_value={'status': 'waiting'}) as public:
                    self.assertIn('Uploads paused', loop.session_step(None, game, state, object()))
                    poll.assert_called_once()
                    own.assert_called_once()
                    public.assert_called_once()
                    submit.assert_not_called()
                self.assertEqual(state['match_outcomes'][0]['played_package']['version_id'], game + '-version')
                self.assertNotEqual(before, continuous.evidence_version(state))
                self.assertEqual(state['draft']['id'], 'candidate')
        self.assertEqual(ledger.read_text(), '{"existing_receipt": 1}')

    def test_pause_resume_blocks_a_retry_and_a_stale_worker(self):
        client = agx.Agx('https://example.invalid')
        endpoint = '/api/v1/python-submissions/agents/example/bundles'
        response = HTTPError(endpoint, 503, 'mock retry', {}, None)

        def change_controls(_):
            upload_control.set_paused(True)
            upload_control.set_paused(False)

        with patch('urllib.request.urlopen', side_effect=response) as transport, \
             patch.object(agx.time, 'sleep', side_effect=change_controls):
            with self.assertRaisesRegex(upload_control.UploadsPaused, 'controls changed'):
                client.post_zip(endpoint, b'demo', 'mock-publication-id')
            transport.assert_called_once()
        with upload_control.publication_cycle(read_only=True), patch('urllib.request.urlopen') as transport:
            with self.assertRaisesRegex(upload_control.UploadsPaused, 'Research workers'):
                client.post_zip(endpoint, b'demo', 'mock-publication-id')
            transport.assert_not_called()

    def test_restart_invalidates_queued_publication_and_cached_session_preflight(self):
        with patch.object(manual_jobs, 'STATE', self.store):
            stale = manual_jobs.enqueue('fps', action='upload', draft_id='original')
            upload_control.set_paused(True)
            upload_control.mark_runtime(12345)
            self.assertTrue(upload_control.runtime_ready(12345))
            self.assertTrue(upload_control.read()['paused'])
            with self.assertRaises(upload_control.UploadsPaused):
                manual_jobs.enqueue('racing', action='upload', draft_id='race')
            upload_control.set_paused(False)
            self.assertIsNone(manual_jobs.claim('fps'))
            self.assertIn(stale['request_id'], (self.store / 'manual_requests.jsonl').read_text())
            request = manual_jobs.enqueue('fps', action='upload', draft_id='original')
            self.assertNotEqual(stale['publication_generation'], request['publication_generation'])
            self.assertEqual(manual_jobs.claim('fps')['request_id'], request['request_id'])

        session = loop.sessions.new({'start_at': (datetime.now(timezone.utc) + timedelta(minutes=20)).isoformat()})
        session.update(release_snapshot={'id': 'original'}, selected_id='original')
        state = {'session': session, 'A': {}, 'B': {}, 'release_preflight': {'passed': True}}
        with patch.object(loop, 'watch_manual_game', return_value='waiting'), \
             patch.object(loop, 'save_state'), patch.object(loop, 'upload_draft') as submit:
            loop.session_step(None, 'fps', state, None)
            submit.assert_not_called()
        self.assertEqual(session['status'], 'missed_window')
        self.assertNotIn('release_snapshot', session)
        self.assertNotIn('release_preflight', state)

    def test_alternate_account_uses_registered_agent_without_replacing_observed_state(self):
        upload_control.select_account('AGX_API_KEY_2')
        state = {'phase':'play_B', 'A':{'agent_id':'c-agent', 'live_hash':'old'},
                 'B':{'agent_id':'c-agent', 'live_hash':'old'},
                 'draft':{'id':'draft', 'ready':True, 'strategy':{'name':'draft'}, 'code':'code'},
                 'release_attempt':{'agent_id':'c-agent', 'stage':'published'},
                 'session':{'id':'session', 'enabled':True}}
        original = copy.deepcopy(state)
        client = SimpleNamespace(api_key='secret-j', get=lambda path: (200, {}, b'{"registered":true,"agent_id":"j-agent"}'))
        def fake_ensure(cfg, game, work, actual_client, slot, **kwargs):
            self.assertIs(actual_client, client)
            self.assertEqual(work['A']['agent_id'], 'j-agent')
            self.assertEqual(work['B']['agent_id'], 'j-agent')
            self.assertEqual(work['release_attempt'], original['release_attempt'])
            work['release_attempt'] = {'release_id':kwargs['release_id'], 'stage':'published'}
            kwargs['persist'](game, work)
            return True
        with patch.object(loop, 'validate_release', return_value=(None, 'PASS checked')), \
             patch.object(loop, 'ensure_live', side_effect=fake_ensure), \
             patch.object(loop, 'save_state'), patch.object(upload_target, 'Agx', return_value=client) as constructor:
            self.assertTrue(upload_target.submit(SimpleNamespace(base_url='https://example.invalid'), 'fps', state, 'draft', 'AGX_API_KEY_2', 'session'))
        constructor.assert_called_once_with('https://example.invalid', 'secret-j')
        self.assertEqual(state['A'], original['A'])
        self.assertEqual(state['B'], original['B'])
        self.assertEqual(state['release_attempt'], original['release_attempt'])
        self.assertEqual(state['session']['target_receipt']['account'], 'AGX_API_KEY_2')
        self.assertEqual(upload_target.read('fps','AGX_API_KEY_2')['status'], 'published')

    def test_alternate_upload_keeps_scheduled_release_safeguards(self):
        upload_control.select_account('AGX_API_KEY_2')
        state = {'draft':{'id':'draft', 'ready':True, 'strategy':{'name':'x'}},
                 'session':{'id':'session', 'enabled':True}, 'A':{}, 'B':{}}
        cfg = SimpleNamespace(account_key=lambda game, slot: 'secret-c')
        with patch.object(loop.sessions, 'matches_until_upload', return_value=1), \
             patch.object(upload_target, 'submit') as submit:
            self.assertFalse(loop.upload_draft(cfg, 'fps', state, None, 'draft', request_id='session'))
            submit.assert_not_called()
        with patch.object(loop.sessions, 'matches_until_upload', return_value=0), \
             patch.object(loop, 'validate_release', return_value=('guard failed', 'FAIL guard')), \
             patch.object(loop, 'save_state'), patch.object(loop, 'log'), patch.object(upload_target, 'submit') as submit:
            self.assertFalse(loop.upload_draft(cfg, 'fps', state, None, 'draft', request_id='session'))
            submit.assert_not_called()
        with patch.object(loop.sessions, 'matches_until_upload', return_value=0), \
             patch.object(loop, 'validate_release', return_value=(None, 'PASS guard')), \
             patch.object(upload_target, 'submit', return_value=True) as submit:
            self.assertTrue(loop.upload_draft(cfg, 'fps', state, None, 'draft', request_id='session'))
            self.assertEqual(submit.call_args.args[4], 'AGX_API_KEY_2')
            self.assertEqual(submit.call_args.kwargs['validation_report'], 'PASS guard')

    def test_selected_account_cadence_uses_its_own_last_submission(self):
        from coach import sessions
        upload_control.select_account('AGX_API_KEY_2')
        state = {'phase':'play_A', 'A':{'active_from':'2026-01-01T00:00:00+00:00'},
                 'release_attempt':{'started_at':'2026-01-01T00:00:00+00:00'},
                 'target_uploads':{'AGX_API_KEY_2':{'started_at':'2026-01-02T00:00:00+00:00'}},
                 'match_outcomes':[{'match_id':'old','status':'succeeded','created_at':'2026-01-01T01:00:00+00:00'},
                                   {'match_id':'new','status':'succeeded','created_at':'2026-01-02T01:00:00+00:00'}]}
        self.assertEqual(sessions.matches_until_upload(state), 1)
        upload_control.select_account('AGX_API_KEY')
        self.assertEqual(sessions.matches_until_upload(state), 0)

    def test_alternate_account_must_have_registration_and_unresolved_attempt_blocks_retry(self):
        upload_control.select_account('AGX_API_KEY_3')
        state = {'draft':{'id':'draft', 'ready':True, 'strategy':{'name':'x'}}}
        cfg = SimpleNamespace(base_url='https://example.invalid')
        client = SimpleNamespace(get=lambda path: (200, {}, b'{"registered":false}'))
        with patch.object(loop, 'validate_release', return_value=(None, 'PASS')), \
             patch.object(upload_target, 'Agx', return_value=client), patch.object(loop, 'ensure_live') as ensure:
            with self.assertRaisesRegex(ValueError, 'no registered agent'):
                upload_target.submit(cfg, 'racing', state, 'draft', 'AGX_API_KEY_3')
            ensure.assert_not_called()
        upload_target.write('racing', 'AGX_API_KEY_3', {'status':'uncertain'})
        with self.assertRaisesRegex(ValueError, 'confirmation'):
            upload_target.submit(cfg, 'racing', state, 'draft', 'AGX_API_KEY_3')


if __name__ == '__main__': unittest.main()
