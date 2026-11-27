import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from coach import code_review_skill as skill, fps_code_quality as quality

SOURCE = 'def act(o):\n    return {}\n'
REVIEW = {'summary': 'No reproduced issue in the supplied source.', 'findings': []}


class ReviewSkillTests(unittest.TestCase):
    def test_routes_domain_criteria_from_one_versioned_file(self):
        fps, racing, harness = (skill.load(game) for game in ('fps', 'racing', 'harness'))
        self.assertEqual({r['status'] for r in (fps, racing, harness)}, {'loaded'})
        self.assertEqual(len({r['sha256'] for r in (fps, racing, harness)}), 1)
        self.assertIn('eye height', fps['instructions'])
        self.assertNotIn('## Racing checks', fps['instructions'])
        self.assertIn('station indexing', racing['instructions'])
        self.assertIn('idempotency keys', harness['instructions'])
        self.assertNotIn('instructions', skill.identity(fps))

    def test_api_and_local_review_use_same_skill_and_record_its_identity(self):
        for url, model in (('http://localhost/v1', 'local-model'), ('https://api.invalid/v1', 'api-model')):
            state = {}
            cfg = SimpleNamespace(omlx_url=url, omlx_model=model, omlx_key='test-key')
            with patch.object(quality, 'chat_json', return_value=REVIEW) as request:
                quality.review(cfg, state, SOURCE, {'default_site': 'A'}, lambda *a: None)
            self.assertEqual(request.call_args.args[:2], (url, model))
            self.assertIn(skill.load('fps')['instructions'], request.call_args.args[2][0]['content'])
            info = quality.evidence(state, SOURCE, {'default_site': 'A'})
            self.assertTrue(info['current'])
            self.assertFalse(quality.evidence(state, SOURCE, {'default_site': 'B'})['current'])

    def test_skill_edit_invalidates_old_findings_and_triggers_review(self):
        state = {}; cfg = SimpleNamespace(omlx_url='unused', omlx_model='test', omlx_key='')
        with patch.object(quality, 'chat_json', return_value=REVIEW):
            quality.review(cfg, state, SOURCE, {}, lambda *a: None)
        original = copy.deepcopy(state['fps_code_quality']['reviews'])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'SKILL.md'
            path.write_text(skill.SKILL_PATH.read_text() + '\nAdditional maintained review criterion.\n')
            with patch.object(skill, 'SKILL_PATH', path):
                self.assertTrue(quality.due(state))
                info = quality.evidence(state, SOURCE, {})
                self.assertTrue(info['same_source'])
                self.assertFalse(info['same_skill'])
                self.assertFalse(info['current'])
        self.assertEqual(state['fps_code_quality']['reviews'], original)

    def test_missing_or_incomplete_skill_is_visible_and_does_not_call_model(self):
        cfg = SimpleNamespace(omlx_url='unused', omlx_model='test', omlx_key='')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'SKILL.md'
            for text in (None, '# Incomplete skill\n'):
                if text is not None: path.write_text(text)
                state = {'draft': {'id': 'preserve'}}
                with patch.object(skill, 'SKILL_PATH', path), patch.object(quality, 'chat_json') as request:
                    quality.review(cfg, state, SOURCE, {}, lambda *a: None)
                    request.assert_not_called()
                    self.assertEqual(quality.evidence(state, SOURCE)['current_review_skill']['status'], 'unavailable')
                self.assertEqual(state['draft']['id'], 'preserve')
                self.assertEqual(state['fps_code_quality']['status'], 'retry_pending')


if __name__ == '__main__': unittest.main()
