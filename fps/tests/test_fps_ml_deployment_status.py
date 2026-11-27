"""Deployment labels follow confirmed uploaded source, never local training."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from coach import hybrid_ml,ml_data
from coach.loop import digest


class MLDeploymentStatusTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.store=self.root/'ml';self.store.mkdir()
        patcher=patch.object(ml_data,'STORE',self.store);patcher.start();self.addCleanup(patcher.stop)
        self.sha='f'*64
        self.code='from nav_ml import NavML\nNAV_ML_MODEL_SHA256='+repr(self.sha)+'\n'
        self.book={'name':'frozen hybrid'}
        self.slot={'strategy':self.book,'code':self.code,'live_hash':digest(self.book,self.code),
                   'submission_id':'confirmed-submission','active_from':'2026-11-17T18:00:00+00:00'}
        self.identity={'model_sha256':self.sha,'adapter_sha256':'adapter','manifest_sha256':'manifest',
                       'costs_sha256':None,'feature_contract':'fps_engine_env_v3_43x25'}

    def write_state(self,slot=None,**extra):
        state={'B':copy.deepcopy(self.slot if slot is None else slot),**extra}
        (self.root/'fps.json').write_text(json.dumps(state));return state

    def test_confirmed_uploaded_pin_tracks_matching_and_newer_learner_weights(self):
        self.write_state()
        with patch('coach.bundle.fps_nav_ml_identity',return_value=self.identity) as identity:
            current=hybrid_ml.deployed_fps_checkpoint(self.sha)
            newer=hybrid_ml.deployed_fps_checkpoint('a'*64)
        self.assertEqual(current['status'],'deployed')
        self.assertTrue(current['matches_current_learner']);self.assertFalse(newer['matches_current_learner'])
        self.assertEqual(current['model_sha256'],newer['model_sha256'])
        self.assertEqual(current['submission_id'],'confirmed-submission')
        self.assertFalse(current['automatic_deployment']);identity.assert_called_with(self.code)

    def test_ready_draft_does_not_claim_its_model_was_uploaded(self):
        plain='def act(o):return {}\n';book={'name':'published rules'}
        self.write_state({'strategy':book,'code':plain,'live_hash':digest(book,plain),'submission_id':'old-confirmed'},
                         draft={'ready':True,'strategy':self.book,'code':self.code},
                         release_attempt={'stage':'uploading_bundle','draft_id':'new-draft'})
        with patch('coach.bundle.fps_nav_ml_identity',return_value=None) as identity:
            result=hybrid_ml.deployed_fps_checkpoint(self.sha)
        self.assertEqual(result['status'],'not_deployed');identity.assert_called_once_with(plain)

    def test_upload_confirmation_requires_matching_source_digest_and_submission(self):
        for change in ('missing_submission','stale_source','stale_strategy'):
            with self.subTest(change=change):
                slot=copy.deepcopy(self.slot)
                if change=='missing_submission':slot.pop('submission_id')
                elif change=='stale_source':slot['code']+='\n# unconfirmed revision\n'
                else:slot['strategy']['name']='unconfirmed strategy'
                self.write_state(slot)
                with patch('coach.bundle.fps_nav_ml_identity') as identity:
                    self.assertEqual(hybrid_ml.deployed_fps_checkpoint(self.sha)['status'],'unconfirmed')
                    identity.assert_not_called()

    def test_engine_report_recomputes_deployment_without_mutating_training_report(self):
        self.write_state();folder=self.store/'fps/engine_policy';folder.mkdir(parents=True)
        report={'model_sha256':'a'*64,'generation':40,'deployed_checkpoint':{'status':'deployed','model_sha256':'stale'}}
        path=folder/'report.json';path.write_text(json.dumps(report));original=path.read_bytes()
        with patch('coach.bundle.fps_nav_ml_identity',return_value=self.identity),\
             patch('coach.fps_full_navigation.learner_evidence',return_value={'status':'measured'}):
            result=hybrid_ml.engine_report()
        self.assertEqual(result['deployed_checkpoint']['model_sha256'],self.sha)
        self.assertFalse(result['deployed_checkpoint']['matches_current_learner'])
        self.assertEqual(path.read_bytes(),original)

    def test_missing_state_or_missing_local_identity_never_claims_deployment(self):
        self.assertEqual(hybrid_ml.deployed_fps_checkpoint()['status'],'unconfirmed')
        self.write_state()
        with patch('coach.bundle.fps_nav_ml_identity',side_effect=ValueError('missing immutable model')):
            self.assertEqual(hybrid_ml.deployed_fps_checkpoint()['status'],'unconfirmed')

    def test_disabling_training_preserves_the_uploaded_frozen_checkpoint_label(self):
        self.write_state()
        with patch.object(hybrid_ml,'enabled',return_value=False),\
             patch('coach.bundle.fps_nav_ml_identity',return_value=self.identity):
            result=hybrid_ml.report('fps')
        self.assertEqual(result['status'],'disabled')
        self.assertEqual(result['deployed_checkpoint']['status'],'deployed')
        self.assertFalse(result['deployed_checkpoint']['automatic_deployment'])


if __name__=='__main__':unittest.main()
