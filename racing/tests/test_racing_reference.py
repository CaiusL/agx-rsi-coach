import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid
import zipfile

from coach import fps_evaluation, loop, match_retention, racing_driver, racing_evaluation, racing_experiment, racing_mac, racing_reference, racing_rules, series, training


class RacingReferenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.match = str(uuid.uuid4())
        self.book = {'name': 'winning-book', 'front_wing': 20}
        wrapper = 'def act(observation): return {}\n'
        driver = 'class Driver: pass\n'
        self.source = racing_driver.snapshot(wrapper, driver)
        self.draft_id = loop.digest(self.book, self.source)
        archive = root / 'racing-v36.zip'
        with zipfile.ZipFile(archive, 'w') as bundle:
            bundle.writestr('strategy.py', 'STRATEGY = ' + repr(self.book))
            bundle.writestr('agent.py', wrapper)
            bundle.writestr('formula_driver.py', driver)
        self.blob = archive.read_bytes()
        self.bundle_sha = hashlib.sha256(self.blob).hexdigest()
        (root / 'manifest.json').write_text(json.dumps({'game': 'racing', 'draft_id': self.draft_id,
            'bundle_sha256': self.bundle_sha, 'local_version': 36}))
        played_bundles = series.played_bundles
        patcher = patch.object(series, 'played_bundles', side_effect=lambda state, game, focus:
                               played_bundles(state, game, focus, root))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cache = root / 'training'
        patcher = patch.object(training, 'STORE', self.cache)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.raw, self.summary = training.paths('racing', self.match, 4)
        self.raw.parent.mkdir(parents=True)
        self.raw.write_text('winning replay')
        stat = self.raw.stat()
        self.focus = {'match_id': self.match, 'seat': 4, 'status': 'succeeded',
                      'created_at': '2026-11-18T18:20:16+00:00'}
        self.focus['public_analysis'] = {'status': 'verified', 'match_id': self.match, 'our_seat': 4,
            'track': {'id': 'parkland'}, 'our_result': {'classification_rules_version': racing_rules.VERSION,
                'classified': True, 'race_status': 'finished', 'final_position': 1, 'wet_race': True}}
        self.focus['training'] = {'status': 'verified', 'match_id': self.match, 'seat': 4, 'game': 'racing',
            'source_hash': self.bundle_sha, 'version_id': 'remote-v36', 'file_size': stat.st_size,
            'file_mtime_ns': stat.st_mtime_ns}
        self.state = {'phase': 'play_B', 'A': {}, 'B': {'last': self.focus},
            'session': {'id': 'session-v37', 'baseline': {'strategy': {'name': 'scheduled-v37'}}},
            'release_identities': [{'version_id': 'remote-v36', 'bundle_sha256': self.bundle_sha,
                                    'draft_id': self.draft_id}]}

    def test_late_winning_result_selects_verified_zip_over_scheduled_version(self):
        self.assertTrue(racing_reference.observe(self.state, self.focus))
        self.assertFalse(racing_reference.observe(self.state, self.focus))
        focus, baseline = racing_reference.comparison(self.state, self.focus, self.state['session']['baseline'])
        self.assertEqual(baseline['id'], self.draft_id)
        self.assertEqual(baseline['code'], self.source)
        self.assertEqual(racing_reference.bundle_for(focus, baseline['strategy'], baseline['code']), self.blob)
        self.assertEqual(self.state['session']['baseline']['strategy']['name'], 'scheduled-v37')

    def test_unverified_identity_and_other_weather_do_not_replace_baseline(self):
        corrupt = copy.deepcopy(self.focus)
        corrupt['training']['source_hash'] = 'wrong'
        self.assertFalse(racing_reference.observe(self.state, corrupt))
        self.assertTrue(racing_reference.observe(self.state, self.focus))
        newer = copy.deepcopy(self.focus)
        newer['match_id'] = newer['public_analysis']['match_id'] = str(uuid.uuid4())
        newer['public_analysis']['our_result'].update(final_position=3, wet_race=False)
        fallback = self.state['session']['baseline']
        self.assertEqual(racing_reference.comparison(self.state, newer, fallback), (newer, fallback))
        newer['public_analysis']['our_result']['wet_race'] = True
        focus, baseline = racing_reference.comparison(self.state, newer, fallback)
        self.assertEqual((focus['match_id'], baseline['id']), (self.match, self.draft_id))

    def test_exact_played_parent_recovers_missing_ledger_and_rejects_conflicting_identity(self):
        self.state['release_identities'].clear()
        self.state['racing_baselines'] = {'parkland:wet':{'baseline':{'id':'old'},'focus':self.focus}}
        replay, baseline, binding = racing_reference.played_parent(self.state,self.focus)
        self.assertEqual(baseline['code'],self.source)
        self.assertEqual(binding['version_id'],'remote-v36')
        self.assertEqual(binding['bundle_sha256'],self.bundle_sha)
        self.assertEqual(racing_reference.bundle_for(replay,baseline['strategy'],baseline['code']),self.blob)
        self.state['release_identities'] = [{'version_id':'remote-v36','draft_id':'old','bundle_sha256':'wrong'}]
        self.assertIsNone(racing_reference.played_parent(self.state,self.focus)[2])

    def test_monitored_racing_research_requires_newest_upload_and_preserves_champion(self):
        champion = {'bundle_sha256': 'a' * 64, 'id': 'historical-champion'}
        self.state['racing_research'] = {'champion': champion}
        self.state['racing_monitor_upload'] = {'latest': {
            'number': 36, 'version_id': 'remote-v36', 'bundle_sha256': self.bundle_sha}}
        parent, issue = racing_experiment.research_parent(self.state)
        self.assertIsNone(issue)
        self.assertEqual(parent['bundle_sha256'], self.bundle_sha)
        self.assertEqual(racing_experiment.champion(self.state), champion)
        self.state['racing_monitor_upload']['latest'].update(number=37, version_id='remote-v37')
        parent, issue = racing_experiment.research_parent(self.state)
        self.assertFalse(parent)
        self.assertIn('v37', issue)
        self.assertEqual(racing_experiment.champion(self.state), champion)

    def test_model_uses_played_source_and_waits_when_archive_is_unbound(self):
        from types import SimpleNamespace

        cfg = SimpleNamespace(omlx_model='test')
        self.state['A']['strategy'] = {'name':'scheduled'}
        original = copy.deepcopy(self.state['A'])
        def generate(cfg, game, work, *args):
            self.assertEqual(work['A']['code'],self.source)
            self.assertEqual(work['A']['strategy'],self.book)
            self.assertEqual(work['_racing_played_parent']['version_id'],'remote-v36')
        with patch.object(loop,'write_plan',side_effect=generate) as model, patch.object(loop,'save_state'), \
                patch.object(loop,'log'), patch.object(racing_evaluation,'prepare'):
            loop.manual_improve(cfg,'racing',self.state,None,baseline_override={'strategy':{'name':'override'}})
            self.focus['training']['source_hash']='wrong'
            with self.assertRaisesRegex(fps_evaluation.EvidenceUnavailable,'archived AGX bundle'):
                loop.manual_improve(cfg,'racing',self.state,None)
        model.assert_called_once()
        self.assertEqual(self.state['A'],original)

    def test_played_parent_release_gate_requires_all_eighteen_and_current_binding(self):
        _, _, binding = racing_reference.played_parent(self.state,self.focus)
        review = {'ok':True,'draft_id':'candidate','match_id':self.match,'scope':'parkland:wet',
                  'baseline_id':self.draft_id,'baseline_sha256':self.bundle_sha,'bundle_sha256':'tested',
                  'evaluator':'test-evaluator','coverage':{'ok':True,'cases':17,'bundle_sha256':'tested',
                                                           'baseline_sha256':self.bundle_sha}}
        draft = {'id':'candidate','racing_played_parent':binding,'racing_mac':review,
                 'release_files':{'bundle_sha256':'tested'}}
        with patch.object(racing_mac,'_fingerprint',return_value='test-evaluator'):
            self.assertIn('full-distance',racing_mac.release_issue(self.state,draft,self.focus))
            review['coverage']['cases']=18
            self.assertIsNone(racing_mac.release_issue(self.state,draft,self.focus))
            self.focus['training']['version_id']='unbound'
            self.assertIn('exact AGX version',racing_mac.release_issue(self.state,draft,self.focus))

    def test_automatic_release_holds_draft_from_wrong_winning_baseline(self):
        self.assertTrue(racing_reference.observe(self.state, self.focus))
        draft = {'strategy': {'name': 'wrong-reference'}, 'code': self.source, 'source_match_id': self.match}
        draft['id'] = loop.draft_id(draft)
        self.state['draft'] = draft
        with patch.object(loop, 'save_state'), patch.object(loop, 'validate_release') as preflight:
            self.assertFalse(loop.upload_draft(None, 'racing', self.state, None, draft['id'], 'session-v37'))
        preflight.assert_not_called()
        self.assertEqual(self.state['manual_result']['status'], 'retained_replay_hold')
        focus, _ = racing_reference.comparison(self.state, self.focus, {})
        draft['racing_reference'] = racing_reference.provenance(focus)
        self.assertIsNone(racing_reference.release_issue(self.state, draft, self.focus))

    def test_winning_raw_trace_survives_the_next_verified_trace(self):
        self.summary.write_text(json.dumps(self.focus['training']))
        newer = str(uuid.uuid4())
        raw, summary = training.paths('racing', newer, 4)
        raw.write_text('newer replay')
        summary.write_text(json.dumps({'match_id': newer, 'seat': 4, 'status': 'verified'}))
        with patch.object(match_retention, 'TRAINING', self.cache), \
             patch.object(match_retention, 'RECORDINGS', self.cache/'recordings'), \
             patch.object(match_retention, 'latest_only', return_value=True), \
             patch.object(match_retention, '_created', side_effect=lambda game, mid:
                          '2026-11-19' if mid == newer else '2026-11-18'):
            result = match_retention.prune('racing', protected=[self.match])
        self.assertEqual(result['retained_match'], newer)
        self.assertTrue(self.raw.is_file())
        self.assertTrue(self.summary.is_file())
