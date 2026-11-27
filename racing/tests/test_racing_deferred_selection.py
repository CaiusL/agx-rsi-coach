from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from coach import hybrid_ml, improvement_queue, loop, racing_workflow, sessions
from coach.config import load
from coach.strategies import seed


class RacingDeferredSelectionTests(unittest.TestCase):
    def test_new_bound_control_audit_invalidates_a_cached_deferral(self):
        cfg=load();focus={'match_id':'current'}
        with patch.object(racing_workflow,'execution_audit',return_value={'status':'unavailable'}):
            before=loop.racing_evidence_key(cfg,self.state,focus)
        with patch.object(racing_workflow,'execution_audit',return_value={
                'status':'verified_replay','match_id':'current','control_review':{'brake_cap':.14}}) as audit:
            after=loop.racing_evidence_key(cfg,self.state,focus)
        self.assertNotEqual(before,after)
        self.assertEqual(audit.call_args.args[1:],(self.state['draft']['code'],self.state['draft']['strategy']))

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(loop, 'STATE', self.root))
        self.enterContext(patch.object(loop, 'save_state'))
        self.enterContext(patch.object(loop, 'log'))
        self.enterContext(patch.object(loop.improvement_queue, 'mark'))
        self.enterContext(patch.object(hybrid_ml, 'enabled', return_value=False))
        book = seed('racing')
        draft = {'strategy':deepcopy(book), 'code':'wrapper', 'ready':True,
                 'revision':4, 'series_version':14}
        draft['id'] = loop.draft_id(draft)
        self.state = {'phase':'play_B', 'draft':draft,
                      'A':{'strategy':deepcopy(book),'code':'wrapper'},
                      'B':{'strategy':deepcopy(book),'code':'wrapper','last':{}},
                      'session':sessions.new({'start_at':(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()})}

    def test_deferral_preserves_the_ready_selection_without_running_its_gate_again(self):
        original = deepcopy(self.state['draft'])
        for kind in ('duplicate_functional','need_evidence','no_change'):
            with self.subTest(kind=kind), patch.object(loop,'write_plan',side_effect=
                    racing_workflow.NoNewRacingExperiment('Need a distinct supported trial',kind)), patch.object(
                    loop,'check') as gate, patch.object(loop.release,'prepare') as package:
                loop.manual_improve(load(),'racing',self.state,None)
            self.assertEqual(self.state['draft'],original)
            self.assertTrue(self.state['manual_result']['candidate_ready'])
            self.assertEqual(self.state['manual_result']['status'],
                             'duplicate_skipped' if kind=='duplicate_functional' else 'waiting_evidence')
            self.assertEqual(self.state['manual_result']['rejection_reasons'],['Need a distinct supported trial'])
            gate.assert_not_called()
            package.assert_not_called()

    def test_waiting_evidence_skips_generation_but_preserves_the_due_release(self):
        cfg=load();reason='Need a played result for the retained trial'
        self.state['racing_planning']={'decision':'need_evidence','reason':reason,
                                      'context':loop.racing_evidence_key(cfg,self.state,{})}
        with patch.object(loop,'manual_improve') as generate:
            message=loop.session_step(cfg,'racing',self.state,None)
        self.assertIn(reason,message)
        generate.assert_not_called()
        self.assertEqual(self.state['session']['status'],'waiting_evidence')
        queue = improvement_queue.view({'racing':self.state},{},{},123)
        racing = next(row for row in queue['items'] if row['game']=='racing')
        self.assertEqual(racing['state'],'waiting_evidence')
        self.assertEqual(racing['reason'],reason)
        self.state['session']['upload_at']=(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat()
        with patch.object(loop,'load_state',return_value={}), patch.object(
                loop,'upload_draft',return_value=True) as upload:
            loop.session_step(cfg,'racing',self.state,None)
        upload.assert_called_once()
        self.assertEqual(self.state['session']['status'],'uploaded')
