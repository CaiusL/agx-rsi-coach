import copy
from datetime import datetime,timedelta,timezone
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from coach import improvement_queue as queue,sessions


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime.now(timezone.utc)
        self.states={g:{'session':sessions.new({'start_at':(self.now+timedelta(hours=1)).isoformat()},self.now)} for g in queue.GAMES}

    def view(self,activity=None,pid=42,pending=None):
        result=queue.view(self.states,activity or {},pending or {},pid,self.now)
        return {r['game']:r for r in result['items']}

    def test_retry_has_not_before_time_and_uploaded_racing_has_no_fake_start(self):
        retry=(self.now+timedelta(minutes=3)).isoformat()
        self.states['fps']['session'].update(no_progress=3,strategy_retry_at=retry)
        self.states['racing']['session'].update(status='uploaded',upload_started=self.now.isoformat())
        rows=self.view()
        self.assertEqual(rows['fps']['state'],'scheduled');self.assertEqual(rows['fps']['not_before_at'],retry)
        self.assertEqual(rows['racing']['state'],'waiting_result')
        self.assertIsNone(rows['racing']['estimated_start_window']);self.assertIsNone(rows['racing']['position'])

    def test_uncapped_running_fps_does_not_give_racing_a_guaranteed_start(self):
        cursor={'pid':42,'kind':'improvement','game':'fps','started_at':self.now.isoformat(),'remaining_games':['racing']}
        rows=self.view(cursor)
        self.assertEqual(rows['fps']['state'],'running');self.assertTrue(rows['fps']['uncapped'])
        self.assertEqual(rows['racing']['position'],1);self.assertEqual(rows['racing']['after_game'],'fps')
        self.assertTrue(rows['racing']['uncapped'])
        self.assertIsNone(rows['racing']['estimated_start_window'])

    def test_observed_cycle_range_is_an_estimate_and_omitted_after_overrun(self):
        self.states['fps']['session']['cycle_durations_seconds']=[120,180]
        cursor={'pid':42,'kind':'improvement','game':'fps','started_at':(self.now-timedelta(seconds=30)).isoformat(),'remaining_games':['racing']}
        row=self.view(cursor)['racing'];window=row['estimated_start_window']
        self.assertEqual(sessions.timestamp(window[0]),self.now+timedelta(seconds=90))
        self.assertEqual(sessions.timestamp(window[1]),self.now+timedelta(seconds=150))
        self.assertIn('not a reservation',row['estimate_basis'])
        cursor['started_at']=(self.now-timedelta(minutes=5)).isoformat()
        self.assertIsNone(self.view(cursor)['racing']['estimated_start_window'])

    def test_no_turn_is_promised_when_current_manual_loop_has_no_remaining_game(self):
        cursor={'pid':42,'kind':'improvement','game':'fps','started_at':self.now.isoformat(),'remaining_games':[]}
        row=self.view(cursor)['racing'];self.assertIsNone(row['position'])
        self.assertIn('next loop',row['reason'])

    def test_upload_priority_is_shared_with_scheduler(self):
        self.states['racing']['session']['upload_at']=(self.now-timedelta(seconds=1)).isoformat()
        self.assertEqual(queue.order(self.states,now=self.now),['racing','fps'])
        self.assertEqual(self.view()['racing']['state'],'release')

    def test_stopped_coach_has_no_eta_and_stale_pid_is_not_running(self):
        cursor={'pid':41,'kind':'improvement','game':'fps'}
        self.assertNotEqual(self.view(cursor)['fps']['state'],'running')
        row=self.view(cursor,pid=None)['fps'];self.assertEqual(row['state'],'offline')
        self.assertIsNone(row['estimated_start_window'])

    def test_reserved_draft_is_not_queued_for_model_generation(self):
        self.states['fps']['round_authority']={'author':'codex','round_at':(self.now+timedelta(hours=1)).isoformat()}
        row=self.view()['fps'];self.assertEqual(row['state'],'pinned');self.assertIsNone(row['position'])

    def test_racing_shows_validation_of_the_worker_target_and_last_matrix_score(self):
        racing = self.states['racing']
        racing['A'] = {'last': {'match_id': 'latest-match'}}
        racing['session']['continuous_work'] = True
        racing['racing_mac_result'] = {'coverage': {'cases': 18, 'failures': [{}] * 7}}
        plan = {'source_match_id': 'older-crash', 'current_job': '1',
                'jobs': [{'id': '1', 'stage': 'validation'}]}
        worker = {'active': True, 'game': 'racing', 'source_match_id': 'latest-match',
                  'target_match_id': 'older-crash', 'plan': plan}
        rows = queue.view(self.states, {}, {}, 42, self.now, research=worker)['items']
        row = next(row for row in rows if row['game'] == 'racing')
        self.assertEqual(row['state'], 'running')
        self.assertEqual(row['plan'], plan)
        self.assertEqual(row['research_stage'], 'mac_validation')
        self.assertEqual(row['last_full_distance'], {'passed': 11, 'total': 18})
        rows = queue.view(self.states, {}, {}, 42, self.now,
                          research={**worker, 'target_match_id': 'different-crash'})['items']
        stale = next(row for row in rows if row['game'] == 'racing')
        self.assertIsNone(stale['plan'])
        self.assertNotIn('research_stage', stale)

    def test_view_is_read_only(self):
        before=copy.deepcopy(self.states);self.view();self.assertEqual(before,self.states)

    def test_only_singleton_coach_can_publish_cursor(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(queue,'STORE',Path(tmp)/'scheduler.json'):
            Path(tmp,'coach.pid').write_text(str(os.getpid()+1));queue.mark('improvement','fps')
            self.assertFalse(queue.STORE.exists())
            Path(tmp,'coach.pid').write_text(str(os.getpid()));queue.mark('improvement','fps',remaining_games=['racing'])
            cursor=json.loads(queue.STORE.read_text());self.assertEqual(cursor['pid'],os.getpid())
            self.assertEqual(cursor['remaining_games'],['racing'])


if __name__=='__main__':unittest.main()
