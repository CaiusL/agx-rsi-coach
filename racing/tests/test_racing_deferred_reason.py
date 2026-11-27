import json
import unittest
from unittest.mock import patch

from coach import loop, racing_workflow
from coach.config import load
from coach.omlx import OmlxError, OmlxTransportError


# The 01:56 racing diagnosis supplied these fields and omitted reason.
OBSERVED_DEFERRED = {
    'decision':'need_evidence',
    'comparison':'Parkland wet1.0 exact books: 62748d6a rw20/fuel11/fw20/kv1.9/pv0.18/ballast40 '
        'finished 6th, 567.013s, gap98.0, 1 incident; 1c24ba1b rw22 otherwise same finished 9th, '
        '564.568s, gap96.6, 0 incidents. Time and place disagree; wing causality is unproven.',
    'change':'Defer; no single lever is supported. Repeating rear_wing 22.0->20.0 would duplicate '
        'the selected draft without a clean matched A/B.',
    'hypothesis':'The latest result is not fuel starvation: minimum fuel was 6.995 kg.',
    'evidence':['1c24ba1b: Parkland wet1.0, finished 9th, 564.568s, no retirement.',
                '62748d6a: rw20, same Parkland wet1.0, finished 6th, 567.013s.'],
    'plan':['Preserve the selected draft.', 'Collect a matched trial changing one lever.'],
    'uncertainty':'Opponents, traffic, weather and field strength confound place and time.',
}


class RacingDeferredReasonTests(unittest.TestCase):
    def setUp(self):
        self.analyze=self.enterContext(patch.object(loop,'chat_text',return_value=json.dumps(OBSERVED_DEFERRED)))
        self.messages=[{'role':'user','content':'Baseline rw22. Current observed facts: '
                        'Parkland wet1.0. Matched trial and pending selected draft are unplayed.'}]

    def test_observed_reason_omission_gets_one_correction_and_retains_typed_deferral(self):
        reason='Need a matched Parkland wet1.0 trial varying one lever before revising the selected draft.'
        with patch.object(loop,'chat_json',return_value={'reason':reason}) as correction:
            result=json.loads(loop.diagnose(load(),'racing',self.messages))
        self.analyze.assert_called_once();correction.assert_called_once()
        self.assertFalse(correction.call_args.kwargs['think'])
        self.assertEqual(correction.call_args.kwargs['max_tokens'],1600)
        packet=json.loads(correction.call_args.args[2][1]['content'])
        self.assertEqual(packet['deferred_plan'],OBSERVED_DEFERRED)
        self.assertIn('Parkland wet1.0',packet['supplied_baseline_and_facts'])
        self.assertEqual(result,{**OBSERVED_DEFERRED,'reason':reason})
        with self.assertRaises(racing_workflow.NoNewRacingExperiment) as raised:
            racing_workflow.deferred(result)
        self.assertEqual((raised.exception.kind,raised.exception.reason),('need_evidence',reason))

    def test_valid_reason_skips_correction(self):
        valid={**OBSERVED_DEFERRED,'reason':'Need a matched single-lever result.'}
        self.analyze.return_value=json.dumps(valid)
        with patch.object(loop,'chat_json') as correction:
            self.assertEqual(json.loads(loop.diagnose(load(),'racing',self.messages)),valid)
        correction.assert_not_called()

    def test_reason_only_merge_preserves_original_hold_when_model_uses_the_other_deferral_label(self):
        reason='Need the real race result for the already selected experiment.'
        for original,reply in (('no_change','need_evidence'),('need_evidence','no_change')):
            plan={**OBSERVED_DEFERRED,'decision':original}
            self.analyze.return_value=json.dumps(plan)
            with self.subTest(original=original),patch.object(loop,'chat_json',return_value={'decision':reply,'reason':reason}):
                result=json.loads(loop.diagnose(load(),'racing',self.messages))
            self.assertEqual(result,{**plan,'reason':reason})

    def test_invalid_or_changed_decision_is_a_protocol_failure_after_one_correction(self):
        for reply in ({'reason':''},{'reason':['need a trial']},
                      {'decision':'implement','reason':'Try a new rear wing'}):
            with self.subTest(reply=reply),patch.object(loop,'chat_json',return_value=reply) as correction:
                with self.assertRaises(OmlxError) as raised:
                    loop.diagnose(load(),'racing',self.messages)
                self.assertNotIsInstance(raised.exception,racing_workflow.NoNewRacingExperiment)
                correction.assert_called_once()

    def test_provider_failure_propagates_without_repeating_full_diagnosis(self):
        with patch.object(loop,'chat_json',side_effect=OmlxTransportError('provider unavailable')) as correction:
            with self.assertRaises(OmlxTransportError):
                loop.diagnose(load(),'racing',self.messages)
        self.analyze.assert_called_once();correction.assert_called_once()


if __name__=='__main__':
    unittest.main()
