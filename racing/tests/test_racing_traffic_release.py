import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from coach import loop, racing_traffic_release as gate


def package(source='x=1', helper='y=1', design='{}'):
    data = io.BytesIO()
    with ZipFile(data, 'w') as z:
        z.writestr('agent.py', source)
        z.writestr('pass_review.py', helper)
        z.writestr('design.json', design)
    return data.getvalue()


class ReleaseTests(unittest.TestCase):
    def test_semantics_and_helper_dependencies_are_classified(self):
        old = package()
        self.assertFalse(gate.traffic_change(old, package(source='x = 1 # comment')))
        self.assertFalse(gate.traffic_change(old, package(design='{"wing": 2}')))
        self.assertTrue(gate.traffic_change(old, package(helper='y=2')))
        self.assertTrue(gate.traffic_change(old, package(source='x=2')))

    def test_missing_traffic_evidence_and_exact_inputs(self):
        before, after = package(), package(helper='y=2')
        parent, candidate = gate.digest(before), gate.digest(after)
        self.assertIn('inconclusive', gate.issue(before, after, parent, candidate, {}, None))
        self.assertIn('changed', gate.issue(before, after, parent, 'bad', {}, {}))
        with patch('coach.racing_field_gate.release_valid', return_value=False):
            self.assertIn('inconclusive', gate.issue(before, after, parent, candidate, {'ok': True}, {'primary': {}}))

    def test_exact_18_is_required_even_after_traffic_passes(self):
        before, after = package(), package(helper='y=2')
        parent, candidate = gate.digest(before), gate.digest(after)
        state = {'release_attempt': {'bundle_sha256': parent, 'outcome': 'complete'}}
        draft = {'publication_traffic': {'assignment': {'primary': 1, 'holdout': 2}}}
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp)/'parent.zip'; archive.write_bytes(before)
            with patch.object(gate, 'archive_for_sha', return_value=archive), patch.object(gate, 'issue', return_value=None):
                self.assertIn('18/18', gate.state_issue(state, draft, candidate_blob=after))
                from coach import racing_coverage as cov
                cases = [{'track': t, 'profile': p, 'clean': True, 'end': 'finished',
                          'completed_laps': 4, 'dry_compound_rule_met': True} for t in cov.TRACKS for p in cov.PROFILES]
                (Path(tmp)/'report.json').write_text(json.dumps({'bundle_sha256': candidate, 'evaluator': 'e', 'cases': cases}))
                draft['publication_coverage'] = {'ok': True, 'cases': 18, 'failures': [], 'bundle_sha256': candidate,
                    'baseline_sha256': parent, 'evaluator': 'e', 'folder': tmp}
                with patch.object(cov, 'fingerprint', return_value='e'):
                    self.assertIsNone(gate.state_issue(state, draft, candidate_blob=after))
                    cases.pop(); (Path(tmp)/'report.json').write_text(json.dumps({'bundle_sha256': candidate, 'evaluator': 'e', 'cases': cases}))
                    self.assertIn('18/18', gate.state_issue(state, draft, candidate_blob=after))

    def test_inflight_without_parent_is_inconclusive(self):
        state = {'release_attempt': {'stage': 'admission', 'bundle_sha256': 'candidate'}}
        self.assertIn('in-flight', gate.state_issue(state, {}, candidate_blob=package()))

    def test_manual_preflight_is_blocked(self):
        draft = {'id': 'selected', 'strategy': {'name': 'x'}}
        with patch('coach.round_control.require_upload_allowed'), patch.object(loop, 'draft_id', return_value='selected'), \
             patch.object(gate, 'state_issue', return_value='Traffic evidence is inconclusive'):
            issue, _ = loop.validate_release('racing', {}, 'selected', draft=draft)
        self.assertIn('inconclusive', issue)

    def test_operator_preflight_requires_traffic_and_still_checks_matrix(self):
        import importlib.util
        path = Path(__file__).resolve().parents[2]/'state/training/racing-pace-trials/parkland-traffic-1000-1250/publish_at_quota.py'
        if not path.is_file():
            self.skipTest('Requires the retained Parkland operator publication fixture')
        spec = importlib.util.spec_from_file_location('operator_publisher_test', path)
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        from coach import racing_coverage as cov
        blob = package(); sha = gate.digest(blob)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); archive = root/'candidate.zip'; archive.write_bytes(blob)
            cases = [{'track': t, 'profile': p, 'clean': True, 'end': 'finished',
                      'completed_laps': 4, 'dry_compound_rule_met': True} for t in cov.TRACKS for p in cov.PROFILES]
            (root/'report.json').write_text(json.dumps({'bundle_sha256': sha, 'evaluator': 'e', 'cases': cases}))
            draft = {'id': 'draft', 'strategy': {}, 'code': 'x', 'release_files': {'archive': str(archive), 'bundle_sha256': sha},
                     'publication_coverage': {'ok': True, 'cases': 18, 'failures': [], 'bundle_sha256': sha,
                        'baseline_sha256': 'parent', 'evaluator': 'e', 'folder': tmp}}
            manifest = root/'draft.json'; manifest.write_text(json.dumps(draft))
            request = {'draft': str(manifest), 'parent_id': 'old', 'parent_sha256': 'parent', 'agent_id': 'agent', 'bundle_sha256': sha}
            state = {'phase': 'play_B', 'B': {'live_hash': 'old', 'agent_id': 'agent'},
                     'release_attempt': {'bundle_sha256': 'parent', 'outcome': 'complete'}}
            with patch.object(module.loop, 'load_state', return_value=state), patch.object(module.loop, 'draft_id', return_value='draft'), \
                 patch.object(module.round_control, 'require_upload_allowed'), patch.object(module, 'build', return_value=blob), \
                 patch.object(cov, 'fingerprint', return_value='e'):
                with patch.object(gate, 'state_issue', return_value='Traffic evidence is inconclusive'):
                    with self.assertRaisesRegex(ValueError, 'inconclusive'): module.verify(request)
                with patch.object(gate, 'state_issue', return_value=None):
                    self.assertEqual(module.verify(request)[2], blob)
                    cases.pop(); (root/'report.json').write_text(json.dumps({'bundle_sha256': sha, 'evaluator': 'e', 'cases': cases}))
                    with self.assertRaisesRegex(ValueError, 'incomplete'): module.verify(request)

    def test_legacy_automatic_activation_blocks_before_network(self):
        state = {'A': {'strategy': {'name': 'x'}, 'code': 'a'}, 'B': {}}
        with patch.object(gate, 'state_issue', return_value='Traffic evidence is inconclusive'), \
             patch.object(loop, 'ensure_agent') as agent:
            self.assertFalse(loop.ensure_live(None, 'racing', state, object(), 'A', False))
            agent.assert_not_called()

if __name__ == '__main__':
    unittest.main()
