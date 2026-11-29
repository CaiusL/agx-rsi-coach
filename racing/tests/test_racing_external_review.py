import copy
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from coach import bundle, loop, racing_strategy, racing_validation
from coach import racing_external_review
from coach.strategies import RACING_A

PLAN = {'objective': 'review demo', 'hypothesis': 'demo parameter lever', 'track': 'parkland',
        'weather': None, 'methods': [], 'parameters': ['race_margin']}
ARTIFACT = {'name': 'review-demo', 'methods': {}, 'parameters': {'race_margin': (RACING_A['race_margin'] or 0) - .005}}


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def parent_package():
    return bundle.build('racing', dict(RACING_A), loop.runtime_code('racing'))


def schema_candidate():
    parent = {'strategy': dict(RACING_A), 'code': loop.runtime_code('racing')}
    candidate = racing_strategy.apply(parent, PLAN, ARTIFACT)
    return bundle.build('racing', candidate['strategy'], candidate['code'])


def rewritten(blob, member, edit):
    buffer = io.BytesIO()
    with ZipFile(io.BytesIO(blob)) as source, ZipFile(buffer, 'w') as target:
        found = False
        for name in source.namelist():
            data = source.read(name)
            if name == member:
                found = True
                data = edit(data.decode()).encode()
            target.writestr(name, data)
        if not found:
            target.writestr(member, edit('').encode())
    return buffer.getvalue()


def pass_ok(blob):
    return {'ok': True, 'report': 'PASS mock functional', 'validator': racing_validation.fingerprint(),
            'bundle_sha256': sha(blob), 'changes': []}


class ExternalReviewTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.parent = parent_package()
        (self.root / 'parent.zip').write_bytes(self.parent)
        self.candidate = schema_candidate()
        (self.root / 'candidate.zip').write_bytes(self.candidate)

    def tearDown(self):
        self.folder.cleanup()

    def test_schema_candidate_is_reviewed_read_only_with_adverse_evidence(self):
        evidence = self.root / 'evidence.json'
        evidence.write_text(json.dumps({'bundle_sha256': sha(self.candidate), 'ok': False,
                                        'status': 'field_not_validated', 'reason': 'inactive mechanism',
                                        'evaluator': '86eaea13'}))
        state = {'phase': 'play_B', 'A': {}, 'B': {}, 'draft': {}}
        before = copy.deepcopy(state)
        with patch.object(racing_validation, 'functional', return_value=pass_ok(self.candidate)):
            packet = racing_external_review.review(
                state, self.root / 'candidate.zip', self.root / 'parent.zip',
                hypothesis='parameter lever', expected='two tenths at the split', falsifier='no gain over the holdout',
                plan=PLAN, artifact=ARTIFACT, evidence=[evidence], output=self.root / 'packet')
        self.assertEqual(state, before)
        self.assertEqual(packet['expected_behavior'], 'two tenths at the split')
        self.assertEqual(packet['falsifier'], 'no gain over the holdout')
        self.assertEqual(packet['candidate']['sha256'], sha(self.candidate))
        self.assertEqual(packet['lineage']['relation'], 'no_current_champion')
        self.assertTrue(packet['schema_experiment']['ok'])
        self.assertTrue(packet['functional']['ok'])
        self.assertTrue(packet['rebuild']['exact_bytes_reproduced'])
        self.assertTrue(packet['classification']['modern_experiment_representable'])
        self.assertFalse(packet['classification']['release_qualified'])
        self.assertTrue(packet['evidence'][0]['identity_match'])
        self.assertEqual(packet['evidence'][0]['outcome']['status'], 'field_not_validated')
        self.assertEqual(packet['evidence'][0]['outcome']['ok'], False)
        self.assertEqual(packet['blockers'], [])
        self.assertTrue(packet['publication_pathway']['accepts_reviewed_representation'])
        self.assertFalse(packet['publication_pathway']['requires_new_identity'])
        self.assertEqual(packet['validation_requirements']['functional_validator'], 'current mandatory validator')
        self.assertEqual(packet['conditional_performance']['status'], 'not_run')
        self.assertEqual(packet['conditional_performance']['evidence_rows'], 1)
        self.assertTrue((self.root / 'packet' / 'review.json').is_file())
        self.assertTrue((self.root / 'packet' / 'changes.diff').is_file())

    def test_evidence_accepts_sol_package_identity_field(self):
        evidence = self.root / 'receipt.json'
        evidence.write_text(json.dumps({'package': sha(self.candidate), 'raced_package': '0' * 64,
                                        'evaluator': '86eaea13', 'result': {'completed_laps': 3}}))
        with patch.object(racing_validation, 'functional', return_value=pass_ok(self.candidate)):
            packet = racing_external_review.review({}, self.root / 'candidate.zip', self.root / 'parent.zip',
                                                  evidence=[evidence])
        row = packet['evidence'][0]
        self.assertTrue(row['identity_match'])
        self.assertEqual(row['artifact_identity']['package'], sha(self.candidate))
        self.assertEqual(row['related_identity']['raced_package'], '0' * 64)
        self.assertEqual(row['race_outcome']['completed_laps'], 3)
        self.assertFalse(any('does not name the exact candidate archive' in blocker for blocker in packet['blockers']))

    def test_module_change_is_not_schema_representable(self):
        candidate = rewritten(self.candidate, 'pass_review.py', lambda text: text + '\n# reviewed external change\n')
        (self.root / 'module.zip').write_bytes(candidate)
        with patch.object(racing_validation, 'functional', return_value=pass_ok(candidate)):
            packet = racing_external_review.review({}, self.root / 'module.zip', self.root / 'parent.zip')
        kinds = {row['member']: row['classification'] for row in packet['changes']}
        self.assertEqual(kinds['pass_review.py'], 'strategy_module_change')
        self.assertFalse(packet['schema_experiment']['ok'])
        self.assertTrue(any('Experiment schema' in blocker for blocker in packet['blockers']))

    def test_protected_runtime_change_is_classified(self):
        candidate = rewritten(self.candidate, 'agent.py', lambda text: text + '\ndef external_extra():\n    return 1\n')
        (self.root / 'runtime.zip').write_bytes(candidate)
        with patch.object(racing_validation, 'functional', return_value=pass_ok(candidate)):
            packet = racing_external_review.review({}, self.root / 'runtime.zip', self.root / 'parent.zip')
        rows = {row['member']: row for row in packet['changes']}
        self.assertEqual(rows['agent.py']['classification'], 'protected_runtime_source')

    def test_tampered_candidate_is_a_blocker_not_an_exception(self):
        (self.root / 'broken.zip').write_bytes(b'this is not a zip')
        packet = racing_external_review.review({}, self.root / 'broken.zip', self.root / 'parent.zip',
                                               output=self.root / 'broken-packet')
        self.assertFalse(packet['classification']['functionally_valid_representation'])
        self.assertTrue(any('candidate package integrity' in blocker for blocker in packet['blockers']))
        self.assertTrue(any('candidate reconstruction' in blocker for blocker in packet['blockers']))
        self.assertTrue((self.root / 'broken-packet' / 'review.json').is_file())
        self.assertFalse((self.root / 'broken-packet' / 'candidate.json').exists())

    def test_stale_parent_requires_rebase_against_current_champion(self):
        champion_book = {**dict(RACING_A), 'name': 'champion-demo', 'thesis': 'champion', 'race_margin': .97}
        champion_blob = bundle.build('racing', champion_book, loop.runtime_code('racing'))
        champion_path = self.root / 'champion.zip'
        champion_path.write_bytes(champion_blob)
        state = {'racing_research': {'champions': [{'bundle_sha256': sha(champion_blob),
                                                   'bundle_sha256_extra': None}],
                                     'champion': {'bundle_sha256': sha(champion_blob), 'verdict': 'provisional',
                                                  'archive': str(champion_path)}}}
        candidate = rewritten(self.candidate, 'pass_review.py', lambda text: text + '\n# reviewed\n')
        (self.root / 'rebased.zip').write_bytes(candidate)
        with patch.object(racing_validation, 'functional', return_value=pass_ok(candidate)):
            packet = racing_external_review.review(state, self.root / 'rebased.zip', self.root / 'parent.zip')
        self.assertEqual(packet['lineage']['relation'], 'declared_parent_is_unrelated_to_current_champion')
        self.assertEqual(packet['rebase']['verdict'], 'rebase_required')
        self.assertIn('pass_review.py', packet['rebase']['candidate_changed_members'])
        self.assertFalse(packet['classification']['release_qualified'])
        self.assertTrue(any('Lineage' in blocker for blocker in packet['blockers']))


class LegacyActivationRoutingTest(unittest.TestCase):
    def state(self, selected):
        return {'draft': selected, 'A': {'strategy': dict(RACING_A), 'code': loop.runtime_code('racing')},
                'B': {}, 'phase': 'play_B'}

    def test_selected_modern_draft_skips_legacy_activation_checks(self):
        state = self.state({'id': 'modern', 'strategy': dict(RACING_A),
                            'racing_research': {'schema': 1, 'experiment_id': 'x', 'parent_sha256': 'p'}})
        state['racing_baselines_initialized'] = True
        state['plan_ready'] = True
        with patch('coach.racing_mac.release_issue', side_effect=AssertionError('legacy Mac gate must not run')), \
                patch('coach.racing_evaluation.admit', side_effect=AssertionError('legacy admission must not run')):
            self.assertFalse(loop.legacy_activation_issue(state, {'rsi_pending': True}, 'modern', 'racing', 'B', None,
                                                          lambda *args: None))

    def test_legacy_mac_hold_still_blocks_legacy_candidates(self):
        state = self.state({'id': 'legacy', 'strategy': dict(RACING_A)})
        state['racing_baselines_initialized'] = True
        with patch('coach.racing_mac.release_issue', return_value='Pace candidates wait while Crossover is unresolved'):
            self.assertTrue(loop.legacy_activation_issue(state, {'rsi_pending': True}, 'legacy', 'racing', 'B', None,
                                                         lambda *args: None))

    def test_legacy_admission_failure_still_blocks_legacy_candidates(self):
        state = self.state({'id': 'legacy', 'strategy': dict(RACING_A)})
        saved = []
        with patch('coach.racing_evaluation.admit', return_value=(False, 'FAIL racing_selection: local dynamics')):
            self.assertTrue(loop.legacy_activation_issue(state, {'rsi_pending': True}, 'legacy', 'racing', 'B', None,
                                                         lambda game, snapshot: saved.append(snapshot)))
        self.assertFalse(state['racing_rsi_upload']['passed'])
        self.assertEqual(len(saved), 1)

    def test_release_stage_keeps_its_own_publication_preflight(self):
        state = self.state({'id': 'modern', 'racing_research': {'schema': 1}})
        with patch('coach.racing_mac.release_issue', side_effect=AssertionError), \
                patch('coach.racing_evaluation.admit', side_effect=AssertionError):
            self.assertFalse(loop.legacy_activation_issue(state, {}, 'modern', 'racing', 'B', 'release-id',
                                                          lambda *args: None))


if __name__ == '__main__':
    unittest.main()
