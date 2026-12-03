import copy
from datetime import datetime,timedelta,timezone
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from coach import continuous, fps_plan_workflow, improvement_queue as queue, sessions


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

    def continuous_view(self,holds=None,**kwargs):
        for state in self.states.values():state['session']['continuous_work']=True
        cfg=SimpleNamespace(llm_provider='omlx')
        with patch.object(continuous,'experiment_provider',return_value=None), \
             patch.object(continuous,'research_hold',side_effect=lambda cfg,game,state:(holds or {}).get(game)):
            result=queue.view(self.states,{}, {},42,self.now,cfg=cfg,**kwargs)
        return {row['game']:row for row in result['items']}

    def test_current_blocks_have_no_queue_position_or_eta_and_do_not_block_other_game(self):
        for status in ('blocked_prompt_budget','blocked_context','research_budget_exhausted'):
            with self.subTest(status=status):
                rows=self.continuous_view({'racing':{'state':status,'reason':'Specific current hold'}})
                self.assertEqual(rows['racing']['state'],status)
                self.assertEqual(rows['racing']['reason'],'Specific current hold')
                self.assertIsNone(rows['racing']['position'])
                self.assertIsNone(rows['racing']['not_before_at'])
                self.assertIsNone(rows['racing']['estimated_start_window'])
                self.assertEqual(rows['fps']['state'],'queued')
                self.assertEqual(rows['fps']['position'],1)

    def test_fps_retained_trial_shows_exhausted_allowance_until_evidence_changes(self):
        for state in self.states.values():
            state['session']['continuous_work'] = True
        fps = self.states['fps']
        fps['session']['status'] = 'uploaded'
        fps['fps_planning'] = {
            'decision': 'research_retained', 'context': ['previous replay'], 'report': 'PASS package validation',
            'hosted_context': {'research_status': {
                'state': 'research_retained', 'reason': 'Local trial retained.',
                'budget': {'exhausted': True}, 'another_hypothesis': False}},
        }
        cfg = SimpleNamespace(llm_provider='omlx')
        with patch.object(fps_plan_workflow, 'planning_context', return_value=['previous replay']) as context:
            rows = {row['game']: row for row in queue.view(self.states, {}, {}, 42, self.now, cfg=cfg)['items']}
            self.assertEqual(rows['fps']['state'], 'research_budget_exhausted')
            self.assertIsNone(rows['fps']['position'])
            self.assertIn('verified FPS replay', rows['fps']['reason'])
            self.assertEqual(rows['fps']['release_state'], 'uploaded')
            self.assertEqual(rows['racing']['state'], 'queued')

            wait = fps['fps_planning']['hosted_context']['research_status']
            wait['budget']['exhausted'] = False
            self.assertEqual(continuous.research_hold(cfg, 'fps', fps),
                             {'state': 'research_retained', 'reason': 'Local trial retained.'})
            wait['another_hypothesis'] = True
            self.assertIsNone(continuous.research_hold(cfg, 'fps', fps))

            wait['budget']['exhausted'] = True
            context.return_value = ['new replay']
            self.assertIsNone(continuous.research_hold(cfg, 'fps', fps))

    def test_fps_runtime_review_is_explicit_and_yields_to_racing(self):
        reason='Played FPS package differs from the protected runtime; review its exact qualified archive.'
        rows=self.continuous_view({'fps':{'state':'manual_review_required','reason':reason}})
        self.assertEqual(rows['fps']['state'],'manual_review_required')
        self.assertEqual(rows['fps']['reason'],reason)
        self.assertIsNone(rows['fps']['position'])
        self.assertIsNone(rows['fps']['estimated_start_window'])
        self.assertEqual(rows['racing']['position'],1)

    def test_stale_stored_block_does_not_override_current_runnable_disposition(self):
        self.states['racing']['research']={'status':'blocked_prompt_budget','last_error':'Old context',
                                         'prompt_budget_block':'old-key'}
        rows=self.continuous_view()
        self.assertEqual(rows['racing']['state'],'queued')
        self.assertNotIn('Old context',rows['racing']['reason'])

    def test_waiting_result_plan_does_not_override_remaining_research_allowance(self):
        completed={'status':'waiting_result','reason':'Old plan finished','jobs':[]}
        with patch.object(queue.improvement_plan,'view',return_value=completed):
            rows=self.continuous_view()
        self.assertEqual(rows['racing']['plan'],completed)
        self.assertEqual(rows['racing']['state'],'queued')

    def test_active_worker_and_reserved_round_take_precedence_over_holds(self):
        self.states['racing']['round_authority']={'author':'codex','round_at':(self.now+timedelta(hours=1)).isoformat()}
        holds={game:{'state':'blocked_context','reason':'Not current while running'} for game in queue.GAMES}
        rows=self.continuous_view(holds,research={'active':True,'game':'fps','started_at':self.now.isoformat()})
        self.assertEqual(rows['fps']['state'],'running')
        self.assertEqual(rows['racing']['state'],'pinned')
        self.assertNotIn('Not current',rows['fps']['reason'])

    def test_context_retry_has_a_bounded_not_before_and_becomes_runnable_when_due(self):
        retry=(self.now+timedelta(seconds=30)).isoformat()
        self.states['racing']['research']={'status':'retrying_context','retry_at':retry,
                                         'last_error':'Need a smaller source window'}
        row=self.continuous_view()['racing']
        self.assertEqual(row['state'],'retrying_context')
        self.assertEqual(row['not_before_at'],retry)
        self.assertIn('smaller source',row['reason'])
        self.assertIsNone(row['position'])
        self.states['racing']['research']['retry_at']=self.now.isoformat()
        self.assertEqual(self.continuous_view()['racing']['state'],'queued')

    def test_hold_projection_is_read_only_and_uses_effective_provider(self):
        for state in self.states.values():state['session']['continuous_work']=True
        before=copy.deepcopy(self.states)
        base=SimpleNamespace(llm_provider='omlx')
        effective=SimpleNamespace(llm_provider='qwen')
        selection={'profile':'qwen','model_slot':'2'}
        with patch.object(continuous,'experiment_provider',side_effect=lambda store,game,state:selection if game=='racing' else None), \
             patch('coach.config.load',return_value=effective) as load, \
             patch.object(continuous,'research_hold',return_value=None) as hold:
            queue.view(self.states,{}, {},42,self.now,cfg=base)
        load.assert_called_once_with(selection=selection)
        self.assertIs(hold.call_args_list[0].args[0],base)
        self.assertIs(hold.call_args_list[1].args[0],effective)
        self.assertEqual(self.states,before)

    def test_unavailable_model_and_invalid_provider_override_have_no_fake_eta(self):
        for state in self.states.values():state['session']['continuous_work']=True
        cfg=SimpleNamespace(llm_provider='unavailable')
        rows=queue.view(self.states,{}, {},42,self.now,cfg=cfg)['items']
        self.assertTrue(all(row['state']=='inference_blocked' and row['position'] is None
                            and row['estimated_start_window'] is None for row in rows))
        cfg.llm_provider='omlx'
        with patch.object(continuous,'experiment_provider',return_value={'profile':'qwen','model_slot':'1'}), \
             patch('coach.config.load',side_effect=ValueError('Configure the selected provider')):
            rows=queue.view(self.states,{}, {},42,self.now,cfg=cfg)['items']
        self.assertTrue(all(row['state']=='inference_blocked' for row in rows))

    def test_legacy_context_and_prompt_blocks_use_current_keys_without_fake_eta(self):
        cfg=SimpleNamespace(llm_provider='omlx')
        state=self.states['racing'];session=state['session']
        for status in ('blocked_context','blocked_prompt_budget'):
            with self.subTest(status=status):
                session.update(status=status,last_error='Current operational hold')
                session['prompt_budget_block']='current' if status=='blocked_prompt_budget' else None
                state['research']={'status':status,'context_block':'context-current' if status=='blocked_context' else None,
                                   'last_error':'Current operational hold'}
                with patch.object(continuous,'prompt_budget_key',return_value='current'), \
                     patch.object(continuous,'context_recovery_key',return_value='context-current'):
                    rows=queue.view(self.states,{}, {},42,self.now,cfg=cfg)['items']
                row=next(row for row in rows if row['game']=='racing')
                self.assertEqual(row['state'],status)
                self.assertIsNone(row['position'])
                self.assertIsNone(row['estimated_start_window'])
                with patch.object(continuous,'prompt_budget_key',return_value='new'), \
                     patch.object(continuous,'context_recovery_key',return_value='context-new'):
                    rows=queue.view(self.states,{}, {},42,self.now,cfg=cfg)['items']
                self.assertEqual(next(row for row in rows if row['game']=='racing')['state'],'queued')

    def test_legacy_context_retry_timer_and_release_precedence(self):
        cfg=SimpleNamespace(llm_provider='omlx')
        state=self.states['racing'];session=state['session']
        retry=(self.now+timedelta(seconds=30)).isoformat()
        session.update(status='retrying_context',retry_at=retry)
        state['research']={'status':'retrying_context','context_recovery':{'key':'context-current'}}
        def row():
            return next(row for row in queue.view(self.states,{}, {},42,self.now,cfg=cfg)['items'] if row['game']=='racing')
        with patch.object(continuous,'prompt_budget_key',return_value='current'), \
             patch.object(continuous,'context_recovery_key',return_value='context-current'):
            self.assertEqual(row()['state'],'retrying_context')
            self.assertEqual(row()['not_before_at'],retry)
            session['retry_at']=self.now.isoformat()
            self.assertEqual(row()['state'],'queued')
            session.update(status='blocked_context',retry_at=None)
            state['research'].update(status='blocked_context',context_block='context-current')
            session['enabled']=False
            self.assertEqual(row()['state'],'stopped')
            session['enabled']=True
            state['round_authority']={'author':'codex','round_at':(self.now+timedelta(hours=1)).isoformat()}
            self.assertEqual(row()['state'],'pinned')
            state.pop('round_authority')
            session['model_stop_at']=self.now.isoformat()
            self.assertEqual(row()['state'],'cutoff')
            session['upload_at']=self.now.isoformat()
            self.assertEqual(row()['state'],'release')

    def test_only_singleton_coach_can_publish_cursor(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(queue,'STORE',Path(tmp)/'scheduler.json'):
            Path(tmp,'coach.pid').write_text(str(os.getpid()+1));queue.mark('improvement','fps')
            self.assertFalse(queue.STORE.exists())
            Path(tmp,'coach.pid').write_text(str(os.getpid()));queue.mark('improvement','fps',remaining_games=['racing'])
            cursor=json.loads(queue.STORE.read_text());self.assertEqual(cursor['pid'],os.getpid())
            self.assertEqual(cursor['remaining_games'],['racing'])


if __name__=='__main__':unittest.main()
