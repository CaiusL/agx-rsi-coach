import copy
from datetime import datetime, timedelta, timezone
import hashlib
import fcntl
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from coach import config, continuous, fps_plan_workflow, training, sessions, loop
from coach.strategies import seed
from coach.agx import AgxError

MID = 'e81a049f-04bd-435f-9c45-4520abd37944'


def scheduled_draft(game):
    """Eligible scheduling input; upload/preflight is mocked by these tests."""
    draft = {'strategy': seed(game), 'code': 'code', 'ready': True}
    if game == 'fps':
        draft['validation_stage'] = fps_plan_workflow.STAGE
    draft['id'] = loop.draft_id(draft)
    return draft


def export(seat=2):
    meta = {'type':'metadata','job_id':MID,'game_id':'fps','participants':[{'seat':seat}], 'rules_version':'rsi-fps-5.5'}
    row = {'seat':seat,'step':0,'observation':{'seat':seat,'phase':'live','me':{'alive':True}},'action':{},'fault':False}
    raw = (json.dumps(row)+'\n').encode()
    done = {'type':'export_complete','complete':True,'rows':1,'raw_bytes':len(raw),
            'sha256':hashlib.sha256(raw).hexdigest(),'seat_calls':{str(seat):1}}
    return (json.dumps(meta)+'\n').encode()+raw+(json.dumps({'type':'outcome','winner':1})+'\n'+json.dumps(done)+'\n').encode()


class TrainingTests(unittest.TestCase):
    def test_parallel_export_worker_waits_without_overwriting_the_other_workers_cache(self):
        class Client:
            def get(self,*args):raise AssertionError('A second process must not start this download')
        with tempfile.TemporaryDirectory() as folder,patch.object(training,'STORE',Path(folder)):
            raw,cache=training.paths('fps',MID,2);cache.parent.mkdir(parents=True)
            cache.write_text('{"sentinel":"first worker owns this"}')
            lock_path=Path(folder)/'.locks/fps.lock';lock_path.parent.mkdir()
            with lock_path.open('a') as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                result=training.read(Client(),'fps',{'match_id':MID,'seat':2,'status':'succeeded'})
            self.assertEqual(result['status'],'preparing')
            self.assertEqual(json.loads(cache.read_text()),{'sentinel':'first worker owns this'})
            self.assertFalse(raw.exists())

    def test_temporary_export_conflict_retries_promptly_without_hiding_auth_errors(self):
        for status,retry,expected,delay in ((409,None,'preparing',60),(409,120,'preparing',120),
                                          (429,30,'unavailable',30),(403,None,'unavailable',900)):
            class Client:
                def get(self,*args):raise AgxError('export unavailable',status,retry_after=retry)
            with self.subTest(status=status,retry=retry),tempfile.TemporaryDirectory() as folder,\
                 patch.object(training,'STORE',Path(folder)),patch.object(training.time,'time',return_value=1000):
                result=training.read(Client(),'fps',{'match_id':MID,'seat':2,'status':'succeeded'})
                self.assertEqual(result['status'],expected);self.assertEqual(result['retry_at'],1000+delay)
                self.assertFalse(list(Path(folder).rglob('*.jsonl')))

    def test_actual_encoding_without_type_and_digest(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'trace'; p.write_bytes(export())
            data=training.summarize(p,'fps',MID,2)
            self.assertEqual(data['calls'],1)
            self.assertEqual(data['counts']['empty_active_actions'],1)
            p.write_bytes(export().replace(b'"step": 0',b'"step": 1'))
            with self.assertRaisesRegex(ValueError,'digest mismatch'):training.summarize(p,'fps',MID,2)

    def test_other_seat_and_incomplete_export_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'trace';p.write_bytes(export(3))
            with self.assertRaisesRegex(ValueError,'another seat'): training.summarize(p,'fps',MID,2)
            p.write_bytes(b'\n'.join(export().splitlines()[:-1])+b'\n')
            with self.assertRaisesRegex(ValueError,'Incomplete'):training.summarize(p,'fps',MID,2)

    def test_202_is_not_saved_as_training_and_honors_retry(self):
        class Client:
            calls=0
            def get(self,path,params):
                self.calls+=1
                assert path.startswith('/api/v1/python-submissions/jobs/')
                assert params=={'seat':2}
                return 202, {'Retry-After':'120'}, b'{"status":"preparing"}'
        with tempfile.TemporaryDirectory() as folder,patch.object(training,'STORE',Path(folder)):
            client=Client();focus={'match_id':MID,'seat':2,'status':'succeeded'}
            self.assertEqual(training.read(client,'fps',focus)['status'],'preparing')
            self.assertEqual(training.read(client,'fps',focus)['status'],'preparing')
            self.assertFalse(list(Path(folder).rglob('*.jsonl')))
            self.assertEqual(client.calls,1)

class SessionTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime.now(timezone.utc)
        self.target=self.now+timedelta(hours=1)
        self.session=sessions.new({'start_at':self.target.isoformat()},self.now)

    def test_timing_and_no_late_upload_or_repeated_release(self):
        self.assertEqual(sessions.stage(self.session,self.target-timedelta(minutes=14)),'improve')
        self.assertEqual(sessions.stage(self.session,self.target-timedelta(minutes=13)),'settling')
        self.assertEqual(sessions.stage(self.session,self.target-timedelta(minutes=12)),'upload')
        self.assertEqual(sessions.stage(self.session,self.target-timedelta(minutes=9)),'missed')
        self.session['upload_started']=self.now.isoformat()
        self.assertEqual(sessions.stage(self.session,self.target-timedelta(minutes=11)),'complete')

    def test_stale_or_timezone_free_schedule_rejected(self):
        for date in ((self.now-timedelta(seconds=1)).isoformat(),'2026-01-01T12:00:00'):
            with self.assertRaises(ValueError):sessions.new({'start_at':date},self.now)

    def test_no_progress_still_uploads_at_deadline(self):
        self.session['no_progress']=3
        self.assertEqual(sessions.stage(self.session,self.now),'stalled')
        self.assertEqual(sessions.stage(self.session,self.target-timedelta(minutes=12)),'upload')

    def test_cutoff_bypasses_generic_retry_catches(self):
        with self.assertRaises(sessions.Deadline):
            try:
                with sessions.until((self.now-timedelta(seconds=1)).isoformat()):pass
            except Exception:self.fail('Generic retry caught the absolute deadline')

    def test_scheduled_release_selects_exactly_one_snapshot(self):
        s=copy.deepcopy(self.session);s['upload_at']=(self.now-timedelta(seconds=1)).isoformat()
        draft=scheduled_draft('fps')
        state={'session':s,'draft':draft,'phase':'play_A','A':{},'B':{}}
        with patch.object(loop,'save_state'),patch.object(loop,'upload_draft',return_value=True) as upload:
            loop.session_step(None,'fps',state,None)
            self.assertEqual(s['status'],'uploaded')
            self.assertEqual(s['selected_id'],draft['id'])
            s['next_watch_at']=(self.now+timedelta(minutes=1)).isoformat()
            loop.session_step(None,'fps',state,None)
            self.assertEqual(upload.call_count,1)

    def test_cadence_skips_one_match_and_releases_after_a_second_for_either_game(self):
        for game in ('fps', 'racing'):
            with self.subTest(game=game):
                started = self.now - timedelta(hours=2)
                first = {'match_id': 'first', 'status': 'succeeded', 'created_at': self.now.isoformat()}
                second = {**first, 'match_id': 'second'}
                failed = {**first, 'match_id': 'failed', 'status': 'failed'}
                older = {**first, 'match_id': 'old', 'created_at': (started - timedelta(seconds=1)).isoformat()}
                draft = scheduled_draft(game)
                due = {'start_at': (self.now + timedelta(minutes=11)).isoformat()}
                session = sessions.new(due, self.now)
                session['continuous_work'] = True
                state = {'phase': 'play_A', 'A': {'strategy': seed(game), 'live_hash': 'live'}, 'B': {},
                         'session': session, 'draft': draft,
                         'release_attempt': {'started_at': started.isoformat()},
                         'match_outcomes': [first, first, failed, older]}
                with patch.object(loop, 'save_state'), patch.object(loop, 'upload_draft', return_value=True) as upload:
                    self.assertIn('waiting', loop.session_step(None, game, state, None))
                    self.assertEqual(sessions.matches_until_upload(state), 1)
                    self.assertFalse(continuous.freeze(state, self.now, game=game))
                    self.assertNotIn('release_snapshot', session)
                    upload.assert_not_called()

                    def poll(*_):
                        state['match_outcomes'].append(second)

                    with patch.object(loop, 'watch_manual_game', side_effect=poll):
                        loop.session_step(None, game, state, object())
                    upload.assert_called_once()
                    self.assertEqual(session['status'], 'uploaded')
                    self.assertEqual(session['release_snapshot']['id'], draft['id'])
                    state['release_attempt']['started_at'] = (self.now + timedelta(seconds=1)).isoformat()
                    self.assertEqual(sessions.matches_until_upload(state), 2)

    def test_cadence_skip_waits_for_the_played_round_and_rearms(self):
        round_at = self.now - timedelta(minutes=30)
        session = sessions.new({'start_at': round_at.isoformat()}, round_at - timedelta(hours=1))
        session.update(continuous_work=True, source_match='first')
        first = {'match_id': 'first', 'status': 'succeeded', 'created_at': (round_at - timedelta(hours=2)).isoformat()}
        second = {'match_id': 'second', 'status': 'succeeded', 'created_at': round_at.isoformat()}
        future = {'start_at': self.target.isoformat()}
        state = {'phase': 'play_A', 'A': {'strategy': seed('racing'), 'live_hash': 'live'}, 'B': {}, 'session': session,
                 'release_attempt': {'started_at': (round_at - timedelta(hours=3)).isoformat()}, 'match_outcomes': [first]}

        def poll(*_):
            state['A']['last'] = second
            state['match_outcomes'].append(second)
            return 'Recorded match.'

        with patch.object(loop, 'save_state'), patch.object(loop, 'upload_draft') as upload, \
                patch.object(loop, 'watch_manual_game', side_effect=poll), \
                patch.object(loop, 'round_payload', return_value={'next_round': future}):
            self.assertIn('kept the live version', loop.session_step(None, 'racing', state, None))
            self.assertEqual(session['status'], 'cadence_skipped')
            loop.session_step(None, 'racing', state, None)
        upload.assert_not_called()
        self.assertEqual(state['session']['round_at'], future['start_at'])
        self.assertEqual(state['session']['source_match'], 'second')
        self.assertEqual(sessions.matches_until_upload(state), 0)

    def test_daily_upload_limit_defaults_to_unlimited_and_preserves_explicit_caps(self):
        for override, expected in [('', 0), ('0', 0), ('9', 9), ('3', 3)]:
            self.assertEqual(config._service_settings({'AGX_MAX_UPLOADS_PER_DAY': override})['max_uploads'], expected)

    def test_functionally_identical_names_do_not_count_as_progress(self):
        a={'strategy':seed('racing'),'code':'code'};b=copy.deepcopy(a);b['strategy']['name']='renamed'
        self.assertEqual(loop.functional_draft_key(a),loop.functional_draft_key(b))

if __name__=='__main__':unittest.main()
