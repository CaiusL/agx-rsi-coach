import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile
from datetime import datetime,timedelta,timezone

from coach import loop,series,sessions,hybrid_ml,fps_plan_workflow,racing_workflow
from coach.config import load


class AnalysisMatchFocusTests(unittest.TestCase):
    def test_racing_field_evidence_distinguishes_speed_feedback_from_steering(self):
        evidence=racing_workflow.controller_evidence()
        self.assertEqual(len(evidence['source_sha256']),64)
        kv=evidence['field_reads']['kv']
        yaw=evidence['field_reads']['yaw_gain']
        self.assertTrue(any('acceleration =' in row and '(target-v)' in row for row in kv))
        self.assertTrue(any("c['yaw_rate']" in row and 'steer_max' in row for row in yaw))

    def test_deferred_session_still_polls_for_new_matches_and_uses_new_focus(self):
        cfg=load()
        source='def act(o): return {}'
        session=sessions.new({'start_at':(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()})
        state={'phase':'play_B','A':{},'B':{'code':source,'strategy':{},'live_hash':'live',
               'last':{'match_id':'old','status':'succeeded','seat':0}},'session':session,
               'fps_planning':{'decision':'no_change','reason':'Need a new match'}}
        state['fps_planning']['context']=fps_plan_workflow.planning_context(cfg,state)
        def discover(*args):
            state['B']['last']={'match_id':'new','status':'succeeded','seat':0,
                'training':{'status':'verified','match_id':'new','seat':0,'sha256':'new-data'}}
        with patch.object(loop,'watch_manual_game',side_effect=discover) as watch,\
             patch.object(loop,'save_state'),patch.object(loop,'manual_improve') as improve,\
             patch.object(hybrid_ml,'enabled',return_value=False),\
             patch.object(loop.training,'read',side_effect=lambda c,g,f,**kw:f.get('training') or {}),\
             patch('coach.fps_match_data.read',return_value={}),patch('coach.map_catalog.record'),\
             patch.object(loop.fps_evaluation,'corpus',return_value=[]):
            loop.session_step(cfg,'fps',state,object())
        watch.assert_called_once()
        self.assertEqual(session['source_match'],'new')
        self.assertTrue(improve.called)

    def test_unchanged_evidence_deferral_polls_once_per_minute_without_generation(self):
        cfg=load()
        session=sessions.new({'start_at':(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()})
        state={'phase':'play_B','A':{},'B':{'code':'def act(o): return {}','strategy':{},
               'live_hash':'live','last':{}},'session':session,
               'fps_planning':{'decision':'no_change','reason':'Need a new match'}}
        state['fps_planning']['context']=fps_plan_workflow.planning_context(cfg,state)
        with patch.object(loop,'watch_manual_game') as watch,patch.object(loop,'save_state'),\
             patch.object(loop,'manual_improve') as improve,patch.object(hybrid_ml,'enabled',return_value=False),\
             patch.object(loop.fps_evaluation,'corpus',return_value=[]):
            loop.session_step(cfg,'fps',state,object())
            loop.session_step(cfg,'fps',state,object())
        self.assertEqual(session['status'],'waiting_no_change')
        watch.assert_called_once();improve.assert_not_called()
        self.assertTrue(session['enabled'])
        self.assertEqual(sessions.stage(session,datetime.fromisoformat(session['upload_at'])),'upload')

    def test_need_evidence_deferral_polls_once_and_reports_waiting_evidence(self):
        cfg=load()
        session=sessions.new({'start_at':(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()})
        state={'phase':'play_B','A':{},'B':{'code':'def act(o): return {}','strategy':{},
               'live_hash':'live','last':{}},'session':session,
               'fps_planning':{'decision':'need_evidence','reason':'Need a new recorded example.'}}
        state['fps_planning']['context']=fps_plan_workflow.planning_context(cfg,state)
        with patch.object(loop,'watch_manual_game') as watch,patch.object(loop,'save_state'),\
             patch.object(loop,'manual_improve') as improve,patch.object(hybrid_ml,'enabled',return_value=False),\
             patch.object(loop.fps_evaluation,'corpus',return_value=[]):
            loop.session_step(cfg,'fps',state,object())
            loop.session_step(cfg,'fps',state,object())
        self.assertEqual(session['status'],'waiting_evidence')
        watch.assert_called_once();improve.assert_not_called()
        self.assertTrue(session['enabled'])
        self.assertEqual(sessions.stage(session,datetime.fromisoformat(session['upload_at'])),'upload')

    def test_analysis_observes_completed_match_before_future_publication_without_rewinding(self):
        match={'id':'latest','created_at':'2026-11-16T02:10:00Z','status':'succeeded',
               '_seat':3,'_team':0,'result':{'ranks':[0]*10,'scores':[1]*10,'round_wins':[13,8]}}
        record={'active_from':'2026-11-16T04:00:00Z','seen':[],
                'last':{'match_id':'older','created_at':'2026-11-16T00:13:00Z'}}
        original=copy.deepcopy(record)
        with patch.object(loop,'my_matches',return_value=([match],{})):
            client=SimpleNamespace(api_key='test')
            self.assertIsNone(loop.fresh_match(client,'fps',record)[0])
            self.assertEqual(loop.fresh_match(client,'fps',record,include_before_activation=True)[0],match)
            self.assertEqual(record,original)
            record['seen']=['latest']
            self.assertIsNone(loop.fresh_match(client,'fps',record,include_before_activation=True)[0])

    def test_watcher_updates_analysis_and_preserves_published_artifact(self):
        match={'id':'latest','created_at':'2026-11-16T02:10:00Z','status':'succeeded',
               '_seat':3,'_team':0,'result':{'ranks':[0]*10,'scores':[1]*10,'round_wins':[13,8]}}
        current={'name':'published-v9'};old={'name':'played-v8'}
        state={'phase':'play_B','A':{},'B':{'active_from':'2026-11-16T04:00:00Z',
            'strategy':current,'code':'published-source','live_hash':'published-id','seen':[],
            'last':{'match_id':'older','created_at':'2026-11-16T00:13:00Z'}}}
        before=copy.deepcopy(state['B'])
        with patch.object(loop,'my_matches',return_value=([match],{})),patch.object(loop,'save_state'),\
             patch.object(loop,'attach_standings'),patch.object(loop.series,'played_book',return_value=old),\
             patch.object(loop.fps_workflow,'observe') as observe,patch.object(loop,'log_game') as log:
            loop.watch_manual_game(None,'fps',state,SimpleNamespace(api_key='test'))
        self.assertEqual(state['B']['last']['match_id'],'latest')
        for key in ('active_from','strategy','code','live_hash'):
            self.assertEqual(state['B'][key],before[key])
        self.assertEqual(observe.call_args.args[2],old)
        self.assertEqual(log.call_args.kwargs['played'],old)

    def test_watcher_finishes_fps_replay_collection_while_waiting_for_next_match(self):
        from coach import awareness, fps_match_data

        trace = {'status': 'verified', 'sha256': 'own'}
        seen = {'created_at': '2026-11-23T06:26:06Z', 'match_id': 'latest', 'seat': 9,
                'status': 'succeeded', 'team': 1, 'round_wins': [7, 13], 'training': trace,
                'public_analysis': {'status': 'preparing'}}
        state = {'phase': 'play_B', 'A': {}, 'B': {'last': seen}, '_candidate_focus': dict(seen)}
        public = {'status': 'verified', 'match_id': 'latest', 'our_seat': 9,
                  'round_situation': {'status': 'joined', 'own_trace_sha256': 'own'}}
        client = SimpleNamespace(api_key='test')
        with (patch.object(loop, 'fresh_match', return_value=(None, {})),
              patch.object(loop, 'save_state'),
              patch.object(loop.fps_workflow, 'reconcile_observations'),
              patch.object(loop, 'write_plan') as plan,
              patch.object(fps_match_data, 'read', return_value=public) as read):
            loop.watch_manual_game(None, 'fps', state, client)
        read.assert_called_once_with(client, seen, background=True)
        plan.assert_not_called()
        self.assertIs(awareness.latest(state)['public_analysis'], public)

    def test_played_settings_are_recovered_from_verified_archive_not_current_name(self):
        old={'name':'played-v8','default_site':'B'}
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);folder=root/'fps-v8-old';folder.mkdir()
            out=io.BytesIO()
            with zipfile.ZipFile(out,'w') as bundle:bundle.writestr('strategy.py','STRATEGY = '+repr(old))
            blob=out.getvalue();sha=hashlib.sha256(blob).hexdigest()
            archive=folder/'fps-v8.zip';archive.write_bytes(blob)
            (folder/'manifest.json').write_text(json.dumps({'game':'fps','local_version':8,
                'draft_id':'old','bundle_sha256':sha}))
            state={'release_identities':[{'draft_id':'old','version_id':'old-version','bundle_sha256':sha}]}
            focus={'match_id':'match','seat':3,'training':{'status':'verified','game':'fps',
                'match_id':'match','seat':3,'version_id':'old-version','source_hash':sha}}
            self.assertEqual(series.played_book(state,'fps',focus,root),old)
            for change in ({'seat':4},{'status':'preparing'},{'version_id':'other'}, {'source_hash':'other'}):
                candidate=copy.deepcopy(focus);candidate['training'].update(change)
                self.assertEqual(series.played_book(state,'fps',candidate,root),{})
            no_hash=copy.deepcopy(focus);no_hash['training'].pop('source_hash')
            self.assertEqual(series.played_book(state,'fps',no_hash,root),old)
            archive.write_bytes(blob+b'changed')
            self.assertEqual(series.played_book(state,'fps',focus,root),{})

    def test_unknown_prepublication_result_does_not_inherit_new_book(self):
        focus={'match_id':'match','created_at':'2026-11-16T02:10:00Z'}
        state={'A':{'strategy':{'name':'new'}},'B':{'strategy':{'name':'new'},
            'active_from':'2026-11-16T04:00:00Z','last':focus}}
        with tempfile.TemporaryDirectory() as directory,patch.object(loop,'STATE',Path(directory)):
            self.assertEqual(loop.played_for_result(state,focus),{})


if __name__=='__main__':unittest.main()
