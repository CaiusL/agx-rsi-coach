import copy
from datetime import datetime,timedelta,timezone
import unittest
from unittest.mock import patch

from coach import fps_code_quality as quality, fps_workflow, fps_context, loop, hybrid_ml
from coach.config import load
from coach.omlx import OmlxError
from tests.support import fps_state

SOURCE='def helper():\n    return 1\n\ndef act(o):\n    return {}\n'
REVIEW={'summary':'Inspect unused helper before adding more paths.','findings':[
    {'function':'helper','evidence':'return 1','issue':'No direct callers.','suggestion':'Verify external references before removal.',
     'preserve':'Keep init/act and objective and combat checks passing.'}]}


class CodeQualityTests(unittest.TestCase):
    def test_every_three_distinct_completed_matches_not_attempts_or_failures(self):
        state={}
        def observe(mid,status='succeeded'):
            fps_workflow.observe(state,{'status':status,'match_id':mid,'recording':{'facts':{'our_kills':2}}},{})
        observe('m0');observe('m0');observe('void','failed')
        self.assertEqual(quality.tracker(state)['completed_rounds'],1)
        with patch.object(quality,'chat_json',return_value=REVIEW) as model:
            quality.review(load(),state,SOURCE,{},lambda *args:None)
            observe('m1');observe('m2');observe('m2')
            state['session']={'attempts':200}
            quality.review(load(),state,SOURCE,{},lambda *args:None)
            self.assertEqual(model.call_count,1)
            observe('m3');self.assertTrue(quality.due(state))
            quality.review(load(),state,SOURCE,{},lambda *args:None)
            self.assertEqual(model.call_count,2)
            self.assertEqual(state['fps_code_quality']['next_review_round'],7)
            self.assertFalse(quality.due(state))

    def test_existing_history_and_restart_do_not_double_count(self):
        state={'fps_observed_results':[{'match_id':'a'},{'match_id':'b'}]}
        quality.observe(state,'b');quality.observe(state,'c')
        state=copy.deepcopy(state)
        state['fps_observed_results']=[]  # Raw/summary retention does not reset the durable counter.
        quality.observe(state,'a');self.assertEqual(quality.tracker(state)['completed_rounds'],3)

    def test_completed_match_counts_while_public_recording_is_unavailable(self):
        state={};summary={'status':'succeeded','match_id':'completed'}
        fps_workflow.observe(state,summary,{})
        self.assertEqual(quality.tracker(state)['completed_rounds'],1)
        self.assertNotIn('fps_observed_results',state)
        # Receiving recording facts later enriches the result without counting
        # the same match a second time.
        summary['recording']={'facts':{'our_kills':2}}
        fps_workflow.observe(state,summary,{})
        self.assertEqual(quality.tracker(state)['completed_rounds'],1)
        self.assertEqual(state['fps_observed_results'][0]['facts']['our_kills'],2)

    def test_review_does_not_modify_source_draft_or_live_slots(self):
        state={'A':{'code':SOURCE},'B':{'code':'live'},'draft':{'code':'selected'}}
        original=copy.deepcopy(state)
        with patch.object(quality,'chat_json',return_value=REVIEW) as model:
            quality.review(load(),state,SOURCE,{},lambda *args:None)
        for key in original:self.assertEqual(state[key],original[key])
        self.assertEqual(state['fps_code_quality']['status'],'reviewed')
        self.assertIn('CURRENT agent.py:',model.call_args.args[2][1]['content'])
        self.assertEqual(model.call_args.kwargs['label'],'fps · periodic code quality review')

    def test_review_rejects_invented_functions_and_wrong_source_quotes(self):
        for finding in ({**REVIEW['findings'][0],'function':'missing'},
                        {**REVIEW['findings'][0],'evidence':'invented old source'}):
            with self.assertRaises(OmlxError):quality.validate({**REVIEW,'findings':[finding]},SOURCE)
        self.assertEqual(quality.validate({'summary':'No actionable findings.','findings':[]},SOURCE)['findings'],[])

    def test_failed_review_backs_off_without_blocking_repairs(self):
        state={};now=datetime.now(timezone.utc)
        with patch.object(quality,'chat_json',side_effect=OmlxError('malformed review')) as model:
            quality.review(load(),state,SOURCE,{},lambda *args:None)
            quality.review(load(),state,SOURCE,{},lambda *args:None)
        self.assertEqual(model.call_count,1)
        self.assertFalse(quality.due(state,now))
        self.assertTrue(quality.due(state,now+timedelta(minutes=11)))
        self.assertEqual(state['fps_code_quality']['reviews'],[])

    def test_findings_reach_compact_prompt_and_stale_source_is_explicit(self):
        state={}
        with patch.object(quality,'chat_json',return_value=REVIEW):quality.review(load(),state,SOURCE,{},lambda *args:None)
        with patch.object(hybrid_ml,'enabled',return_value=False):
            packet=fps_context.evidence(state,SOURCE,{'name':'baseline'})
        self.assertIn('No direct callers.',packet)
        self.assertTrue(quality.evidence(state,SOURCE)['same_source'])
        self.assertFalse(quality.evidence(state,SOURCE+'\n# changed')['same_source'])

    def test_routine_tactical_planning_skips_source_review(self):
        from coach import fps_plan_workflow

        state=fps_state()
        state['fps_code_quality']={'status':'reviewed','reviews':[REVIEW]}
        with patch.object(quality,'review') as review,patch.object(loop,'improve_code') as rewrite,\
             patch.object(fps_plan_workflow,'propose',return_value=(None,'NOTE no_change',{},'no_change')) as proposal,\
             patch.object(loop,'save_state'):
            loop.write_plan(load(),'fps',state,None,'loss',{})
            loop.manual_improve(load(),'fps',state,None)
            review.assert_not_called()
            rewrite.assert_not_called()
            self.assertEqual(proposal.call_count,2)
        self.assertEqual(state['fps_code_quality']['status'],'reviewed')

    def test_metrics_report_growth_hints_without_declaring_dead_code(self):
        result=quality.metrics(SOURCE+'\ndef duplicate():\n    return 1\n')
        self.assertEqual(result['functions'],3)
        self.assertIn(['helper','duplicate'],result['identical_function_bodies'])
        self.assertIn('helper',result['possibly_unreferenced_helpers'])
        self.assertNotIn('act',result['possibly_unreferenced_helpers'])
        self.assertIn('not a defect',result['limits'])


if __name__=='__main__':unittest.main()
