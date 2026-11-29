import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch

import pytest

from coach import fps_match_data, fps_plan, fps_plan_workflow, fps_top_frag, loop, release
from coach.omlx import OmlxError

pytestmark = pytest.mark.fps_archive


def top_frag_focus(round_wins):
    match_id = '855ae3ab-540e-4269-a822-1c9953727910'
    map_id = 'mirage-cs2-v54'
    top_frag = {
        'schema': fps_top_frag.SCHEMA, 'status': fps_top_frag.STATUS,
        'map_id': map_id, 'own_seat': 0, 'top_frag_seats': [8],
        'players': [
            {'seat': 0, 'kills': 3, 'deaths': 11, 'by_side': {}, 'rounds': [{'private_test_marker': True}]},
            {'seat': 8, 'kills': 20, 'deaths': 4, 'by_side': {'CT': {'purchases': {'m4a1': 6}}}},
        ],
    }
    public = {
        'schema': fps_match_data.SCHEMA, 'status': 'verified', 'match_id': match_id,
        'our_seat': 0, 'map': {'id': map_id}, 'top_frag': top_frag,
        'source_files': {kind: {'sha256': str(index) * 64}
                         for index, kind in enumerate(fps_top_frag.SOURCE_KINDS, 1)},
    }
    return {'match_id': match_id, 'seat': 0, 'team': 0, 'status': 'succeeded',
            'round_wins': round_wins, 'public_analysis': public}


class FPSPlanWorkflowTests(unittest.TestCase):
    def setUp(self):
        try:
            fps_plan.reference()
        except FileNotFoundError as exc:
            self.skipTest(f'Local admitted package inputs unavailable: {exc.filename}')
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(loop, 'STATE', tmp_path))
        self.enterContext(patch.object(release, 'STORE', tmp_path / 'releases'))
        self.cfg = SimpleNamespace(omlx_url='local', omlx_model='test', omlx_key='')
        self.state = {'phase': 'play_A', 'A': {'strategy': {'name': 'live'}}, 'B': {}}

    def mock(self, obj, name, value):
        self.enterContext(patch.object(obj, name, value))

    def make_draft(self):
        cfg, state = self.cfg, self.state
        response = Mock(side_effect=[{'agent.py': 'rewrite', 'default_site': 'B'},
                                    {'default_site': 'B', 'name': 'B opening', 'thesis': 'Test paired T arrivals'}])
        def assess(snapshot, focus, *, archive=None):
            _, identity = fps_plan_workflow.scope(snapshot, archive)
            return True, 'PASS fps_plan_tactics: emitted selected goal', {'identity': identity, 'ok': True}
        self.mock(loop, 'chat_json', response)
        self.mock(fps_plan_workflow, 'assess', assess)
        loop.manual_improve(cfg, 'fps', state, None)
        assert response.call_count == 2
        retry = json.loads(response.call_args.args[2][1]['content'])
        assert retry['validation_feedback']
        assert state['A'] == {'strategy': {'name': 'live'}}
        return state['draft']


    def test_manual_and_preflight_pin_the_exact_reviewed_package(self):
        draft = self.make_draft()
        state = self.state
        blob = Path(draft['release_files']['archive']).read_bytes()
        assert fps_plan.read_book(blob) == draft['strategy']
        assert fps_plan_workflow.scope(draft)[0] == blob
        assert loop.validate_release('fps', state, draft['id'])[0] is None
        Path(draft['release_files']['archive']).write_bytes(fps_plan.reference().bundle)
        blocked, report = loop.validate_release('fps', state, draft['id'])
        assert blocked and 'FAIL fps_plan_scope:' in report


    def test_model_retry_cannot_fall_back_to_source(self):
        cfg, state = self.cfg, self.state
        state['draft'] = {'id': 'selected'}
        self.mock(loop, 'chat_json', Mock(return_value={'code': 'rewritten', 'expect_site': 'B'}))
        for action in (
            lambda: loop.manual_improve(cfg, 'fps', state, None),
            lambda: loop.write_plan(cfg, 'fps', state, None, 'loss', {}),
        ):
            with self.assertRaisesRegex(OmlxError, 'failed validation'):
                action()
        assert state['draft'] == {'id': 'selected'}
        assert state['B'] == {}
        assert not (loop.STATE / 'releases').exists()


    def test_loss_prompt_uses_verified_bounded_top_frag_evidence(self):
        focus = top_frag_focus([3, 13])
        model = Mock(return_value={'decision': 'no_change', 'reason': 'No paired proof'})
        reader = Mock()
        self.mock(loop, 'chat_json', model)
        self.mock(fps_plan_workflow.training, 'read', Mock(return_value=None))
        self.mock(fps_match_data, 'read', reader)

        candidate, _, hosted, decision = fps_plan_workflow.propose(self.cfg, self.state, object(), focus)

        self.assertIsNone(candidate)
        self.assertEqual(decision, 'no_change')
        reader.assert_not_called()
        packet = json.loads(model.call_args.args[2][1]['content'])
        evidence = packet['hosted_context']['top_frag_tactics']
        self.assertEqual(evidence, hosted['top_frag_tactics'])
        self.assertEqual(hosted['status'], 'unverified')
        self.assertEqual(evidence['map_id'], 'mirage-cs2-v54')
        self.assertEqual(evidence['top_frag_seats'], [8])
        self.assertEqual(evidence['players'][1]['by_side']['CT']['purchases'], {'m4a1': 6})
        self.assertNotIn('rounds', evidence['players'][0])


    def test_pending_top_frag_evidence_does_not_block_and_refresh_changes_planning_key(self):
        focus = top_frag_focus([3, 13])
        verified = focus.pop('public_analysis')
        focus['public_analysis'] = {**verified, 'source_files': {}}
        self.state['A']['last'] = focus
        model = Mock(return_value={'decision': 'no_change', 'reason': 'Hold'})
        reader = Mock(side_effect=[{'status': 'preparing'}, verified])
        self.mock(loop, 'chat_json', model)
        self.mock(fps_plan_workflow.training, 'read', Mock(return_value=None))
        self.mock(fps_match_data, 'read', reader)
        client = object()
        before = fps_plan_workflow.planning_context(self.cfg, self.state)

        _, _, pending, decision = fps_plan_workflow.propose(self.cfg, self.state, client, dict(focus))

        self.assertEqual(decision, 'no_change')
        self.assertNotIn('top_frag_tactics', pending)
        self.assertNotIn('top_frag_tactics', json.loads(model.call_args.args[2][1]['content'])['hosted_context'])
        self.assertEqual(fps_plan_workflow.planning_context(self.cfg, self.state), before)

        _, _, hosted, _ = fps_plan_workflow.propose(self.cfg, self.state, client, dict(focus))

        self.assertIn('top_frag_tactics', hosted)
        self.assertNotEqual(fps_plan_workflow.planning_context(self.cfg, self.state), before)
        self.assertEqual(reader.call_count, 2)
        self.assertTrue(all(call.kwargs == {'background': True} for call in reader.call_args_list))


    def test_win_can_supply_public_evidence_to_the_legacy_planner(self):
        focus = top_frag_focus([13, 3])
        reader = Mock(return_value=focus['public_analysis'])
        audit = Mock(side_effect=[None, fps_top_frag.planning_evidence(focus)])
        model = Mock(return_value={'decision': 'no_change', 'reason': 'Insufficient actionable evidence'})
        self.mock(fps_match_data, 'read', reader)
        self.mock(fps_top_frag, 'planning_evidence', audit)
        self.mock(loop, 'chat_json', model)

        _, _, hosted, decision = fps_plan_workflow.propose(self.cfg, self.state, object(), focus)

        self.assertEqual(decision, 'no_change')
        self.assertIn('top_frag_tactics', hosted)
        reader.assert_called_once()
        self.assertEqual(audit.call_count, 2)
        model.assert_called_once()

    def test_weapon_trial_preserves_the_accepted_site_and_binds_its_baseline(self):
        site_draft = self.make_draft()
        with patch.object(loop, 'chat_json', return_value={'t_primary': 'galilar', 'name': 'B with Galil'}) as model:
            loop.manual_improve(self.cfg, 'fps', self.state, None)

        buy_draft = self.state['draft']
        self.assertEqual(buy_draft['strategy']['default_site'], 'B')
        self.assertEqual(buy_draft['strategy']['t_primary'], 'galilar')
        self.assertEqual(buy_draft['fps_plan']['lever'], 't_primary')
        baseline = buy_draft['fps_plan']['baseline']
        self.assertEqual(baseline['book'], site_draft['strategy'])
        self.assertEqual(baseline['bundle_sha256'], site_draft['release_files']['bundle_sha256'])
        self.assertEqual(buy_draft['fps_plan']['protected_sha256'], site_draft['fps_plan']['protected_sha256'])
        self.assertEqual(json.loads(model.call_args.args[2][1]['content'])['current_plan']['default_site'], 'B')
        self.assertEqual(fps_plan_workflow.scope(buy_draft)[1]['schema'], fps_plan.SCHEMA)

        baseline['bundle_sha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'bundle SHA-256'):
            fps_plan_workflow.scope(buy_draft)

    def test_existing_v1_site_draft_carries_forward_into_the_new_interface(self):
        published = fps_plan.reference()
        book = fps_plan.apply_proposal(published.book, {'default_site': 'B'})
        archive = fps_plan.build(book)
        path = loop.STATE / 'legacy-plan.zip'
        path.write_bytes(archive)
        identity = fps_plan.verify(archive)
        self.state['draft'] = {'strategy': book, 'code': published.members['agent.py'].decode(), 'ready': True,
                               'fps_plan': {**identity, 'lever': 'default_site'},
                               'release_files': {'archive': str(path), 'bundle_sha256': identity['bundle_sha256']}}
        def assess(snapshot, focus, *, archive=None):
            _, current = fps_plan_workflow.scope(snapshot, archive)
            return True, 'PASS fps_plan_tactics: verified cumulative plan', {'identity': current, 'ok': True}
        with patch.object(loop, 'chat_json', return_value={'ct_rotate_quiet_seconds': 15}), \
                patch.object(fps_plan_workflow, 'assess', side_effect=assess):
            loop.manual_improve(self.cfg, 'fps', self.state, None)

        result = self.state['draft']
        self.assertEqual(result['strategy']['default_site'], 'B')
        self.assertEqual(result['strategy']['ct_rotate_quiet_seconds'], 15)
        self.assertEqual(result['fps_plan']['baseline']['book']['ct_rotate_quiet_seconds'], 18)
        self.assertEqual(result['fps_plan']['reference']['bundle_sha256'], published.identity['bundle_sha256'])


    def test_upload_sends_reviewed_bytes_and_checks_activation(self):
        draft = self.make_draft()
        blob = Path(draft['release_files']['archive']).read_bytes()
        sha = draft['fps_plan']['bundle_sha256']
        client = Mock(api_key='fixture')
        client.post_zip.return_value = 201, {}, json.dumps({
            'submission_id': 'submission', 'admission': 'passed', 'bundle_sha256': sha,
        }).encode()
        client.get.return_value = 200, {}, json.dumps({
            'id': 'submission', 'agent_id': 'agent', 'admission': 'passed', 'bundle_sha256': sha,
            'contract_id': 'rsi-fps-5.5', 'version_id': 'version',
        }).encode()
        client.post_json.return_value = 201, {}, b'{"version_id":"wrong","submission_id":"other","agent_id":"agent"}'
        self.mock(loop, 'note_upload', Mock())
        self.mock(loop, 'build', Mock(side_effect=AssertionError('must use reviewed bytes')))
        with self.assertRaisesRegex(loop.AgxError, 'did not confirm'):
            loop.upload(client, 'fps', 'agent', draft['strategy'], draft['code'], archive=blob, expected_sha=sha)
        assert client.post_zip.call_args.args[1] == blob
        client.post_json.return_value = 201, {}, b'{"version_id":"version","submission_id":"submission","agent_id":"agent"}'
        assert loop.upload(client, 'fps', 'agent', draft['strategy'], draft['code'],
                           archive=blob, expected_sha=sha) == ('submission', '')


    def test_refine_ignores_legacy_rewrite_and_preflight_rejects_it(self):
        cfg, state = self.cfg, self.state
        legacy = {'strategy': {'name': 'legacy rewrite'}, 'code': 'rewritten', 'ready': True}
        legacy['id'] = loop.draft_id(legacy)
        state.update({'code_best': {**legacy, 'ok': True}, 'B': dict(legacy), 'plan_ready': True, 'refine': {}})
        upload = Mock()
        self.mock(loop, 'stage_plan_b', upload)
        loop.refine_step(cfg, 'fps', state, None)
        assert not upload.called
        assert not state['plan_ready']
        assert 'FAIL fps_plan_scope:' in loop.validate_release('fps', state, legacy['id'], draft=legacy)[1]
