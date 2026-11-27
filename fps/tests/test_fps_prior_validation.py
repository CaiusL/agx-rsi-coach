import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from coach import fps_prior_validation as prior, training


class PriorValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.mid='11111111-1111-4111-8111-111111111111'
        self.source='def act(obs): return {"move_forward":1}\n';self.base='def act(obs): return {}\n'
        self.book={'name':'candidate'};self.base_book={'name':'baseline'}
        for target,value in ((patch.object(training,'STORE',self.root/'training'),None),
                             (patch.object(prior.match_retention,'latest_only',return_value=True),None)):
            target.start();self.addCleanup(target.stop)
        raw,_=training.paths('fps',self.mid,1)
        payload=json.dumps([prior.VERSION,'quality',True,[],self.source,self.book,self.base,self.base_book,[(str(raw),'trace-checksum')]],sort_keys=True)
        self.key=hashlib.sha256(payload.encode()+prior.evaluator_fingerprint().encode()).hexdigest()
        cache=training.STORE/'behavior'/f'{self.key}.json';cache.parent.mkdir(parents=True)
        cache.write_text(json.dumps({'ok':True,'gains':['blocked_sustained_responses'],'regressions':[],
            'corpus_hash':self.key,'evaluation_version':prior.VERSION,'calls':100,
            'traces':[{'trace':raw.name}]}))
        archive=self.root/'archived.md';archive.write_text('```json\n'+json.dumps({'training_summaries':[
            {'match_id':self.mid,'seat':1,'sha256':'trace-checksum'}]})+'\n```')
        p=patch.object(prior.match_retention,'archived',return_value=archive);p.start();self.addCleanup(p.stop)
        self.draft={'code':self.source,'strategy':self.book,'optimization_goal':'quality',
            'validation_stage':'offline_experiment','comparisons':{'baseline':{
                'baseline_id':'baseline-id','ok':True,'evaluation_version':prior.VERSION,
                'gains':['blocked_sustained_responses'],'regressions':[],'corpus_hash':self.key}}}
        self.current={'ok':False,'calls':120,'runtime_errors':[0,0],'regressions':[],'gains':[],
            'reasons':['No measured gain in captured navigation/objective/engagement response checks']}

    def verdict(self,current=None,draft=None,base=None):
        return prior.retained_gain(current or self.current,draft or self.draft,'baseline-id',base or self.base,self.base_book)

    def test_exact_prior_cache_can_preserve_gain_on_neutral_new_match(self):
        result=self.verdict()
        self.assertTrue(result['ok']);self.assertEqual(result['latest_trace_gains'],[])
        self.assertEqual(result['prior_validation']['match_id'],self.mid)
        self.assertNotEqual(result['status'],'offline_tested_experiment')

    def test_current_regression_or_runtime_error_cannot_borrow_a_prior_gain(self):
        for change in ({'regressions':['near_cue_acquisition']},{'runtime_errors':[0,1]},
                       {'reasons':['No calibrated combat coverage']}):
            self.assertFalse(self.verdict({**self.current,**change})['ok'])

    def test_changed_source_book_or_baseline_invalidates_the_cache_identity(self):
        for change in ({'code':self.source+'\n'},{'strategy':{'name':'other'}}):
            self.assertFalse(self.verdict(draft={**self.draft,**change})['ok'])
        self.assertFalse(self.verdict(base=self.base+'\n')['ok'])

    def test_changed_evaluator_or_missing_actual_cache_cannot_use_a_summary(self):
        with patch.object(prior,'evaluator_fingerprint',return_value='changed'):
            self.assertFalse(self.verdict()['ok'])
        (training.STORE/'behavior'/f'{self.key}.json').unlink()
        self.assertFalse(self.verdict()['ok'])


if __name__=='__main__':unittest.main()
