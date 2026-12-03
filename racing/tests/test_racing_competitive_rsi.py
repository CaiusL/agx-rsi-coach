"""Controlled lifecycle fixtures. No network and no newly achieved AGX results."""

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
import uuid
from unittest.mock import Mock, patch

from coach import improvement_plan, loop, omlx, racing_driver, racing_experiment, racing_strategy, racing_validation, release, series, training
from coach.strategies import seed

FIXTURE = Path(__file__).parents[1] / 'assets/grid/crossover.json'


class CompetitiveRSITests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.enterContext(patch('coach.config.ROOT', self.root))
        self.enterContext(patch.object(release, 'STORE', self.root / 'state/releases'))
        self.enterContext(patch.object(training, 'STORE', self.root / 'state/training'))
        self.enterContext(patch.object(loop, 'save_state'))
        self.state = {'phase': 'play_A', 'A': {'strategy': seed('racing')}, 'B': {}}
        base = {'strategy': seed('racing'), 'code': racing_driver.snapshot(loop.runtime_code('racing'), racing_driver.baseline()),
                'ready': True, 'revision': 1}
        base['id'] = loop.draft_id(base)
        base['release_files'] = release.prepare('racing', self.state, base)
        self.base = base

    def official(self, draft, name, elapsed, *, laps=4, incidents=0, track='crossover', weather='dry'):
        # The manifest and verified own-seat export bind this fixture to one ZIP.
        package = draft['release_files']['bundle_sha256']
        name = str(uuid.uuid5(uuid.NAMESPACE_URL, name))
        rules = 'fixture-racing'
        raw, _ = training.paths('racing', name, 0)
        raw.parent.mkdir(parents=True, exist_ok=True)
        fixture = json.loads(FIXTURE.with_name(f'{track}.json').read_text())
        observation = fixture['observation']
        observation.setdefault('rivals', [])
        wetness = {'dry': 0., 'wet': .7, 'wetting': .75}.get(weather, .25)
        observation['weather'].update(condition=weather, track_wetness=wetness)
        raw.write_text(json.dumps({**fixture['metadata'], 'type': 'metadata'}) + '\n'
                       + json.dumps({'observation': observation, 'type': 'decision'}) + '\n')
        trace = {'status': 'verified', 'game': 'racing', 'match_id': name, 'seat': 0,
                 'version_id': 'agx-' + draft['id'][:16], 'source_hash': package,
                 'sha256': racing_validation.sha(raw.read_bytes()), 'file_size': raw.stat().st_size,
                 'file_mtime_ns': raw.stat().st_mtime_ns}
        return {'status': 'succeeded', 'match_id': name, 'seat': 0, 'training': trace,
                'public_analysis': {'status': 'verified', 'match_id': name, 'our_seat': 0, 'rules_version': rules,
                                    'track': {'id': track},
                                    'weather_by_phase': {'race': {'start': weather, 'end': weather, 'peak_wetness': wetness,
                                                                  'start_wetness': 0. if weather == 'wetting' else wetness,
                                                                  'end_wetness': wetness}},
                                    'winner_seat': 1, 'winner_name': 'fixture winner',
                                    'field_results': {'0': {'qualifying_s': 130}, '1': {'qualifying_s': 125, 'finish_time_s': 500}},
                                    'our_result': {'race_status': 'finished' if laps == 4 else 'retired',
                                                   'completed_laps': laps, 'winner_completed_laps': 4,
                                                   'classified': laps >= 3, 'final_position': 2,
                                                   'incidents': incidents, 'qualifying_s': 130, 'finish_time_s': elapsed}}}

    def test_complete_lifecycle_and_rollback(self):
        focus = self.official(self.base, 'fixture-parent-1', 540)
        self.state['A']['last'] = focus
        self.assertTrue(racing_experiment.observe(self.state, focus))
        racing_experiment.observe(self.state, self.official(self.base, 'fixture-parent-2', 541))
        parent_sha = self.base['release_files']['bundle_sha256']
        plan = {'decision': 'implement', 'objective': 'launch', 'problem': 'official race deficit',
                'evidence': ['fixture-parent-1 finished 40 seconds behind its winner'],
                'hypothesis': 'coordinate steering and launch tracking',
                'mechanism': 'reduce initial heading oscillation', 'falsifier': 'deficit does not improve',
                'methods': ['tracking_error', 'lane'], 'parameters': [], 'track': 'crossover', 'weather': 'dry',
                'scope_justification': 'The lane reference and error estimate interact during launch.', 'measure': 'launch'}
        artifact = {'name': 'fixture challenger', 'methods': {
            'tracking_error': 'def tracking_error(self):\n    return 0.1',
            'lane': 'def lane(self, station, goal, seconds):\n    return goal'}}
        cfg = SimpleNamespace(omlx_model='fixture', omlx_url='http://fixture.invalid', omlx_key='')
        with patch.object(racing_experiment, 'chat_json', side_effect=[plan, artifact]) as model:
            self.assertTrue(loop.manual_improve(cfg, 'racing', self.state, None), self.state.get('manual_result'))
        self.assertEqual(model.call_count, 2)
        draft = self.state['draft']
        row = racing_experiment.data(self.state)['experiments'][draft['racing_research']['experiment_id']]
        self.assertEqual(row['changes'], ['Driver.lane', 'Driver.tracking_error'])
        self.assertEqual([(case['track'], case['weather']) for case in row['performance']['cases']], [('crossover', 'dry')])
        self.assertIsNone(racing_experiment.publication_issue(self.state, draft))
        self.assertEqual(loop.validate_release('racing', self.state, draft['id'])[0], None)
        candidate_sha = draft['release_files']['bundle_sha256']
        self.assertNotEqual(parent_sha, candidate_sha)
        self.assertEqual(racing_experiment.champion(self.state)['bundle_sha256'], parent_sha)
        archive = Path(draft['release_files']['archive']).read_bytes()
        version = 'agx-' + draft['id'][:16]
        remote = {'id': 'fixture-bundle', 'agent_id': 'fixture-agent', 'bundle_sha256': candidate_sha,
                  'version_id': version, 'status': 'passed'}
        response = {'submission_id': 'fixture-bundle', 'agent_id': 'fixture-agent', 'version_id': version}
        client = SimpleNamespace(api_key='fixture-key',
            post_zip=lambda path, blob, idem: (self.assertEqual(blob, archive), {}, json.dumps(remote).encode()),
            get=lambda path: (200, {}, json.dumps(remote).encode()),
            post_json=lambda *args, **kwargs: (200, {}, json.dumps(response).encode()))
        self.state['release_attempt'] = {'game': 'racing', 'draft_id': draft['id']}
        with patch.object(loop, 'note_upload'):
            submitted, fault = loop.upload(client, 'racing', 'fixture-agent', draft['strategy'], draft['code'],
                expected_sha=candidate_sha, archive=archive, on_progress=self.state['release_attempt'].update)
        self.assertEqual((submitted, fault), ('fixture-bundle', ''))
        series.admitted(self.state, draft)
        racing_experiment.published(self.state, draft)
        self.assertEqual(racing_experiment.view(self.state)['pending_official'], [row['id']])
        unverified = self.official(draft, 'fixture-wrong', 518)
        unverified['training']['source_hash'] = '0' * 64
        racing_experiment.observe(self.state, unverified)
        self.assertIsNone(racing_experiment.data(self.state)['official'][unverified['match_id']]['package'])
        racing_experiment.observe(self.state, self.official(draft, 'fixture-trial-1', 520))
        self.assertEqual(row['verdict'], 'provisionally_supported')
        self.assertEqual(racing_experiment.champion(self.state)['bundle_sha256'], parent_sha)
        racing_experiment.observe(self.state, self.official(draft, 'fixture-trial-2', 521))
        self.assertEqual(row['verdict'], 'confirmed_improvement')
        self.assertEqual(racing_experiment.champion(self.state)['bundle_sha256'], candidate_sha)
        self.assertEqual(racing_experiment.data(self.state)['by_condition']['crossover:dry'], candidate_sha)
        next_plan = {'methods': ['straight_attack'], 'hypothesis': 'independent follow-up'}
        next_artifact = {'name': 'fixture successor', 'methods': {
            'straight_attack': 'def straight_attack(self, acceleration, target, speed_at, yielding, guard_braking):\n    return acceleration'}}
        cumulative = racing_strategy.apply(racing_experiment.champion(self.state), next_plan, next_artifact)
        from ast import dump
        old_methods = racing_driver.methods(racing_driver.unpack(draft['code'])[1])
        new_methods = racing_driver.methods(racing_driver.unpack(cumulative['code'])[1])
        self.assertEqual(dump(old_methods['tracking_error']), dump(new_methods['tracking_error']))
        self.assertEqual(dump(old_methods['lane']), dump(new_methods['lane']))
        self.state['session'] = {'release_snapshot': copy.deepcopy(draft)}
        rollback = racing_experiment.stage_rollback(self.state, parent_sha)
        self.assertEqual(self.state['session']['release_snapshot']['id'], draft['id'])
        self.assertEqual(self.state['next_draft']['id'], rollback['id'])
        self.assertEqual(rollback['release_files']['bundle_sha256'], parent_sha)

    def plan(self, objective, track, weather, methods, parameters=(), **extensions):
        return {'decision': 'implement', 'objective': objective, 'problem': 'fixture pace deficit',
                'evidence': ['attributed timing and completion fixtures'], 'hypothesis': f'Improve {objective}.',
                'mechanism': f'Change the {objective} response.', 'falsifier': 'Comparable deficit persists.',
                'scope_justification': 'Changes coordinate under one measured condition.',
                'track': track, 'weather': weather, 'methods': list(methods), 'parameters': list(parameters),
                **extensions}

    def select_trial(self, plan, artifact, *, evaluation=None):
        cfg = SimpleNamespace(omlx_model='fixture', omlx_url='http://fixture.invalid', omlx_key='')
        evaluation = evaluation or {'status': 'unavailable', 'cases': [], 'reason': 'Fixture lacks dynamics.'}
        with patch.object(racing_experiment, 'chat_json', side_effect=[plan, artifact]) as provider, \
             patch.object(racing_validation, 'performance', return_value=evaluation):
            self.assertTrue(loop.manual_improve(cfg, 'racing', self.state, None), self.state.get('manual_result'))
        self.assertEqual(provider.call_count, 2)
        draft = self.state['draft']
        self.assertIsNone(racing_experiment.publication_issue(self.state, draft))
        row = racing_experiment.data(self.state)['experiments'][draft['racing_research']['experiment_id']]
        return draft, row

    def seed_parent(self, parent, tag, plan, elapsed=540):
        for trial in range(2):
            focus = self.official(parent, f'{tag}-parent-{trial}', elapsed + trial,
                                  track=plan['track'], weather=plan['weather'])
            racing_experiment.observe(self.state, focus)
        self.state['A']['last'] = focus

    def test_authoring_forms_share_an_effective_driver_and_retry_reuses_evaluation(self):
        plan = self.plan('braking', 'crossover', 'dry', ['brake_capacity'])
        self.seed_parent(self.base, 'contract', plan)
        methods = {'brake_capacity': 'def brake_capacity(self):\n    return 6.0'}
        parent = racing_experiment.champion(self.state)
        _, packet, _, _ = racing_experiment.implementation_context(parent, plan, [])
        example = json.loads(json.dumps(packet['artifact_contract']['example']))
        self.assertEqual(set(example['methods']), set(methods))
        source = {'methods': methods}
        wrapped = {'object': source, 'name': parent['strategy']['name'], 'notes': 'fixture metadata',
                   'references': ['source:Driver.brake_capacity']}
        cfg = SimpleNamespace(omlx_model='fixture', omlx_url='http://fixture.invalid', omlx_key='')
        with patch.object(racing_experiment, 'chat_json', side_effect=[plan, wrapped, source]), \
             patch.object(racing_validation, 'performance', return_value={
                 'status': 'functional_failure', 'reason': 'fixture invalid control'}) as simulate:
            self.assertFalse(loop.manual_improve(cfg, 'racing', self.state, None))
            self.assertFalse(loop.manual_improve(cfg, 'racing', self.state, None))
        first, retry = racing_experiment.data(self.state)['experiments'].values()
        self.assertEqual(first['rejection_category'], 'functional_in_simulation')
        self.assertEqual(first['artifact']['notes'], 'fixture metadata')
        self.assertEqual(first['artifact']['references'], wrapped['references'])
        self.assertEqual(retry['reused_experiment_id'], first['id'])
        self.assertEqual(retry['bundle_sha256'], first['bundle_sha256'])
        simulate.assert_called_once()
        canonical = racing_strategy.apply(parent, plan, {**source, 'name': 'Canonical strategy'})
        blank = racing_strategy.apply(parent, plan, {**source, 'name': ' '})
        missing = racing_strategy.apply(parent, plan, source)
        self.assertEqual(canonical['strategy']['name'], 'Canonical strategy')
        self.assertEqual(canonical['code'], missing['code'])
        self.assertEqual(blank, missing)
        self.assertNotEqual(missing['strategy']['name'], parent['strategy']['name'])

    def test_worker_distinguishes_parse_contract_and_budget_failures(self):
        plan = self.plan('braking', 'crossover', 'dry', ['brake_capacity'])
        self.seed_parent(self.base, 'invalid-contract', plan)
        methods = {'brake_capacity': 'def brake_capacity(self):\n    return 6.0'}
        oversized = {'brake_capacity': 'def brake_capacity(self):\n    extra = '
                     + repr('x' * (256 * 1024)) + '\n    return 6.0'}
        cfg = SimpleNamespace(omlx_model='fixture', omlx_url='http://fixture.invalid', omlx_key='')
        cases = [
            (omlx.OmlxMalformedJsonError('invalid JSON'), 'parse', 'invalid JSON'),
            ({'object': {'methods': methods}, 'methods': {}}, 'contract', 'Conflicting'),
            ({'methods': {**methods, 'lane': 'def lane(self):\n    pass'}}, 'contract', 'unexpected'),
            ({'methods': methods, 'integration_steps': []}, 'contract', 'Unknown implementation'),
            ({'methods': oversized}, 'package_budget', 'Oversized racing driver'),
        ]
        for response, category, detail in cases:
            with self.subTest(category=category, detail=detail), \
                 patch.object(racing_experiment, 'chat_json', side_effect=[plan, response]), \
                 patch.object(racing_validation, 'performance') as simulate:
                state = copy.deepcopy(self.state)
                self.assertFalse(loop.manual_improve(cfg, 'racing', state, None))
                row, = racing_experiment.data(state)['experiments'].values()
                self.assertEqual(row['rejection_category'], category, row['lesson'])
                self.assertIn(detail, row['lesson'])
                simulate.assert_not_called()

    def observe_trial(self, draft, tag, plan, elapsed, *, laps=4):
        for trial in range(2):
            focus = self.official(draft, f'{tag}-trial-{trial}', elapsed + trial, laps=laps,
                                  track=plan['track'], weather=plan['weather'])
            racing_experiment.observe(self.state, focus)
        return focus

    def test_empty_extension_lists_in_the_artifact_are_accepted(self):
        plan = self.plan('steering echo', 'crossover', 'dry', ['steering'])
        artifact = {'name': 'echo extension lists',
                    'methods': {'steering': 'def steering(self):\n    return max(-.7, min(.7, self.o["self"]["steer"]))'},
                    'helpers': [], 'modules': []}
        candidate = racing_strategy.apply(self.base, plan, artifact)
        self.assertIn('def steering', candidate['code'])

    def test_three_generations_and_stale_supported_branch(self):
        import ast
        braking = self.plan('braking', 'highland', 'wet', ['brake_capacity', 'tracking_error'],
                            ['brake_gain', 'preview'])
        acceleration = self.plan('acceleration', 'parkland', 'dry', ['straight_attack'],
                                 helpers=['rsi_power_request'], modules=['rsi_delivery'])
        traffic = self.plan('traffic', 'crossover', 'wetting', ['lane'])
        stale = self.plan('racing line', 'highland', 'wet', ['steering'])
        self.seed_parent(self.base, 'braking', braking)
        stale_draft, stale_row = self.select_trial(stale, {'name': 'old branch',
            'methods': {'steering': 'def steering(self):\n    return max(-.7, min(.7, self.o["self"]["steer"]))'}})
        # This branch was already staged for the old parent. Leave its later results pending.
        stale_draft['uploaded_id'] = stale_draft['id']
        revisions = [
            (braking, {'name': 'wet braking', 'parameters': {'brake_gain': 1.09, 'preview': .24},
                       'methods': {'brake_capacity': 'def brake_capacity(self):\n    return max(2., 11. - 5. * self.wet ** 2)',
                                   'tracking_error': 'def tracking_error(self):\n    return min(.2, abs(self.c["heading_error"]))'}}),
            (acceleration, {'name': 'new power policy',
                            'methods': {'straight_attack': 'def straight_attack(self, acceleration, target, speed_at, yielding, guard_braking):\n'
                                        '    return self.rsi_power_request(acceleration, target, yielding or guard_braking)'},
                            'helpers': {'rsi_power_request': 'def rsi_power_request(self, request, target, guarded):\n'
                                        '    return request if guarded else rsi_delivery.progressive(request, self.v, target)'},
                            'modules': {'rsi_delivery': 'def progressive(request, speed, target):\n'
                                        '    gap = max(0., target - speed)\n'
                                        '    return min(request, 2. + gap * gap / (10. + gap))'}}),
            (traffic, {'name': 'passing line',
                       'methods': {'lane': 'def lane(self, station, goal, seconds):\n'
                                   '    return self.at(self.line, station) + goal * (1 - math.exp(-max(0., seconds)))'}}),
        ]
        parent = self.base
        origins = {}
        for index, (plan, artifact) in enumerate(revisions, 1):
            self.seed_parent(parent, f'generation-{index}', plan)
            draft, row = self.select_trial(plan, artifact)
            self.assertEqual(row['parent_sha256'], parent['release_files']['bundle_sha256'])
            self.observe_trial(draft, f'generation-{index}', plan, 513)
            self.assertEqual(row['verdict'], 'confirmed_improvement')
            parent = draft
            current = racing_experiment.champion(self.state)
            self.assertEqual(current['experiment_id'], row['id'])
            functions = racing_driver.methods(racing_driver.unpack(current['code'])[1])
            origins.update({name: ast.dump(functions[name]) for name in plan['methods']})
            self.assertEqual({name: ast.dump(functions[name]) for name in origins}, origins)
        final = racing_experiment.champion(self.state)
        self.assertIn('rsi_delivery.py', racing_driver.package_support(final['code'])[0])
        self.assertEqual(final['strategy']['weather_profiles']['highland:wet']['brake_gain'], 1.09)
        self.observe_trial(stale_draft, 'late-old-branch', stale, 514)
        self.assertEqual(stale_row['verdict'], 'officially_supported')
        self.assertEqual(stale_row['lineage_status'], 'stale_parent')
        self.assertEqual(racing_experiment.champion(self.state)['bundle_sha256'], final['bundle_sha256'])
        self.assertIn('revalidation', racing_experiment.publication_issue(self.state, stale_draft))

    def test_official_evidence_overrides_surrogate_and_repeated_dnf_stages_rollback(self):
        plan = self.plan('braking', 'highland', 'wet', ['brake_capacity'])
        self.seed_parent(self.base, 'regression', plan)
        after = {'track': 'highland', 'weather': 'wet', 'simulated_regression': True,
                 'after': {'clean': False, 'completed_laps': 2, 'end': 'damage'},
                 'before': {'clean': True, 'completed_laps': 4, 'end': 'finished'}}
        draft, row = self.select_trial(plan, {'name': 'surrogate disagreement',
            'methods': {'brake_capacity': 'def brake_capacity(self):\n    return 6.'}},
            evaluation={'status': 'investigate', 'cases': [after]})
        self.assertIsNone(racing_experiment.automatic_issue(self.state, draft, 5))
        self.assertIsNone(racing_experiment.automatic_issue(self.state, draft, None))
        self.assertIn('remaining UTC upload quota', racing_experiment.automatic_issue(self.state, draft, 0))
        self.observe_trial(draft, 'official-improvement', plan, 510)
        self.assertEqual(row['verdict'], 'confirmed_improvement')
        self.assertIn('conflicts', row['evaluator_disagreement'])
        self.state['session'] = {'release_snapshot': copy.deepcopy(draft)}
        self.observe_trial(draft, 'later-dnf', plan, 190, laps=2)
        self.assertEqual(row['verdict'], 'rejected')
        self.assertTrue(racing_experiment.recover_champion(self.state))
        self.assertEqual(self.state['next_draft']['release_files']['bundle_sha256'], self.base['release_files']['bundle_sha256'])
        self.assertEqual(self.state['session']['release_snapshot']['id'], draft['id'])

    def test_different_traffic_and_weather_and_overlapping_pace(self):
        baseline = [racing_experiment.official_record(self.official(self.base, f'baseline-{i}', 540 + i))
                    for i in range(2)]
        trials = [racing_experiment.official_record(self.official(self.base, f'trial-{i}', 510 + i))
                  for i in range(2)]
        self.assertEqual(racing_experiment.comparison(trials, baseline)[0]['verdict'], 'confirmed_improvement')
        trials[0]['winner_normalized_deficit'] = .12
        self.assertEqual(racing_experiment.comparison(trials, baseline)[0]['verdict'], 'inconclusive')
        for row in trials:
            row['traffic_exposure'] = {'station_proximity_s': 80, 'observed_s': 100}
        for row in baseline:
            row['traffic_exposure'] = {'station_proximity_s': 0, 'observed_s': 100}
        self.assertFalse(racing_experiment.comparison(trials, baseline)[0]['champion_matches'])
        self.assertFalse(racing_experiment.comparison([dict(row, weather='wet') for row in trials], baseline)[0]['champion_matches'])

    def test_prompt_budget_failure_preserves_diagnosis_and_implementation_allowances(self):
        plan = self.plan('braking', 'highland', 'wet', ['brake_capacity'])
        self.seed_parent(self.base, 'prompt-budget', plan)
        cfg = SimpleNamespace(omlx_model='fixture', omlx_url='http://fixture.invalid', omlx_key='')
        overflow = omlx.OmlxPromptBudgetError('Mandatory Racing context cannot fit.')
        with patch.object(racing_experiment, '_propose_plan', side_effect=overflow):
            with self.assertRaises(omlx.OmlxPromptBudgetError):
                racing_experiment.improve(cfg, self.state, None)
        research = racing_experiment.data(self.state)
        self.assertFalse(research['plan_attempts'])
        with patch.object(racing_experiment, '_propose_plan', return_value=plan), \
             patch.object(racing_experiment, '_implementation', side_effect=overflow):
            with self.assertRaises(omlx.OmlxPromptBudgetError):
                racing_experiment.improve(cfg, self.state, None)
        self.assertEqual(len(research['plan_attempts']), 1)
        self.assertFalse(research['experiments'])
        job = improvement_plan.current(self.state['improvement_plan'])
        self.assertEqual(job['attempts'], 0)
        self.assertFalse(job.get('verdicts'))

    def test_context_retrieval_block_preserves_strategy_allowances(self):
        plan = self.plan('braking', 'highland', 'wet', ['brake_capacity'])
        self.seed_parent(self.base, 'context-retrieval', plan)
        cfg = SimpleNamespace(omlx_model='fixture', omlx_url='http://fixture.invalid', omlx_key='')
        failure = racing_experiment.RacingContextError('unknown source reference')
        with patch.object(racing_experiment, '_propose_plan', side_effect=failure):
            with self.assertRaises(racing_experiment.RacingContextError):
                racing_experiment.improve(cfg, self.state, None)
        research = racing_experiment.data(self.state)
        self.assertFalse(research['plan_attempts'])
        with patch.object(racing_experiment, '_propose_plan', return_value=plan), \
             patch.object(racing_experiment, '_implementation', side_effect=failure):
            with self.assertRaises(racing_experiment.RacingContextError):
                racing_experiment.improve(cfg, self.state, None)
        self.assertEqual(len(research['plan_attempts']), 1)
        self.assertFalse(research['experiments'])
        job = improvement_plan.current(self.state['improvement_plan'])
        self.assertEqual(job['attempts'], 0)
        self.assertFalse(job.get('verdicts'))

    def test_research_recovers_and_bounds_same_evidence(self):
        plan = self.plan('braking', 'highland', 'wet', ['brake_capacity'])
        self.seed_parent(self.base, 'research', plan)
        cfg = SimpleNamespace(omlx_model='fixture', omlx_url='http://fixture.invalid', omlx_key='')
        self.state['racing_submission_policy'] = {'maximum_plans_per_evidence': 3}
        bad = {'name': 'bad implementation', 'methods': {'act': 'def act(self): pass'}}
        revised = self.plan('acceleration', 'highland', 'wet', ['straight_attack'])
        improved = {'name': 'alternative mechanism', 'methods': {'straight_attack':
            'def straight_attack(self, acceleration, target, speed_at, yielding, guard_braking):\n    return min(2., acceleration)'}}
        with patch.object(racing_experiment, 'chat_json', side_effect=[plan, bad, bad, plan, revised, improved]) as model, \
             patch.object(racing_validation, 'performance', return_value={'status': 'unavailable', 'cases': []}), \
             patch('coach.hybrid_ml.racing_advice', side_effect=FileNotFoundError), \
             patch('coach.racing_dynamics.calibrate', side_effect=FileNotFoundError):
            self.assertFalse(loop.manual_improve(cfg, 'racing', self.state, None))  # Initial implementation
            self.assertFalse(loop.manual_improve(cfg, 'racing', self.state, None))  # Targeted repair
            self.assertFalse(loop.manual_improve(cfg, 'racing', self.state, None))  # Equivalent diagnosis
            self.assertTrue(loop.manual_improve(cfg, 'racing', self.state, None))   # Alternative objective
            self.assertTrue(racing_experiment.holding(cfg, self.state))
            self.state['A']['last'] = self.official(self.base, 'new-official-context', 542, track='highland', weather='wet')
            self.assertFalse(racing_experiment.holding(cfg, self.state))
        self.assertEqual(model.call_count, 6)
        metrics = racing_experiment.view(self.state)['effectiveness']['research']
        self.assertEqual((metrics['plans_exhausted'], metrics['repeated_hypotheses'], metrics['plans_completed']), (1, 1, 1))

    def test_weather_transition_precedence_and_missing_observation(self):
        live = SimpleNamespace(ctrl={'kv': 1.7})  # The dispatcher has already applied the circuit book.
        namespace = {'act': lambda observation: live.ctrl['kv'], 'init': lambda context: None,
                     'select_track': lambda observation: 'highland', '_drivers': {'highland': live},
                     '_track_id': None, '_driver': None,
                     'STRATEGY': {'weather_profiles': {'wet': {'kv': 1.8}, 'highland:wet': {'kv': 2.},
                                                       'wetting': {'kv': 1.6}, 'drying': {'kv': 1.5}}}}
        exec(racing_strategy.ADAPTER.read_text(), namespace)
        act = namespace['act']

        def drive(wetness, stamp, phase='race'):
            return act({'weather': {'track_wetness': wetness}, 'phase': phase, 'time': stamp, 'phase_tick': 1})

        self.assertEqual(drive(.7, 0), 2.)
        self.assertEqual(drive(.72, 1), 1.6)
        self.assertEqual(drive(.66, 2), 1.5)
        self.assertEqual(drive(.66, 5), 2.)
        self.assertEqual(drive(None, 6), 1.7)
        self.assertEqual(drive(.02, 7, 'qualifying'), 1.7)
        self.assertFalse(live._rsi_launch)

    def test_regressing_official_evidence_rejects_simulator_gain_and_retention_is_bounded(self):
        plan = self.plan('launch', 'crossover', 'dry', ['tracking_error'])
        self.seed_parent(self.base, 'official-regression', plan)
        draft, row = self.select_trial(plan, {'name': 'misleading model gain',
            'methods': {'tracking_error': 'def tracking_error(self):\n    return .1'}},
            evaluation={'status': 'measured', 'cases': [{'phase': 'race', 'comparison_status': 'measured_gain',
                'before': {'clean': True, 'completed_laps': 4,
                'elapsed_s': 550, 'end': 'finished'}, 'after': {'clean': True, 'completed_laps': 4,
                'elapsed_s': 522, 'end': 'finished'}}]})
        self.assertEqual(row['verdict'], 'locally_promising')
        row['published'] = {'at': '2026-11-01T00:00:00Z'}
        row['draft_id'] = draft['id']
        self.state['A'].update(live_hash=draft['id'], active_from='2026-11-01T00:00:00Z')
        self.state['match_outcomes'] = [{'match_id': f'played-{i}', 'status': 'succeeded',
            'created_at': f'2026-11-01T0{i}:00:00Z'} for i in range(2)]
        challenger = copy.deepcopy(draft)
        challenger['racing_research']['experiment_id'] = 'another-trial'
        self.assertIn('Retaining the active challenger', racing_experiment.automatic_issue(self.state, challenger, 5))
        self.state['racing_submission_policy'] = {'maximum_trial_games': 2}
        self.assertIsNone(racing_experiment.automatic_issue(self.state, challenger, 5))
        self.observe_trial(draft, 'official-slower', plan, 575)
        self.assertEqual(row['verdict'], 'rejected')
        self.assertEqual(racing_experiment.champion(self.state)['bundle_sha256'], self.base['release_files']['bundle_sha256'])
        self.assertIn('negative verdict', racing_experiment.publication_issue(self.state, draft))

    def test_shared_revision_preserves_specialized_branch_in_same_method(self):
        import ast
        first = self.plan('braking', 'highland', 'wet', ['brake_capacity'])
        specialized = racing_strategy.apply(self.base, first, {'name': 'specific brake law', 'methods': {
            'brake_capacity': 'def brake_capacity(self):\n    return 6.'}})
        shared = self.plan('braking', None, None, ['brake_capacity'])
        candidate = racing_strategy.apply(specialized, shared, {'name': 'shared brake law', 'methods': {
            'brake_capacity': 'def brake_capacity(self):\n    return 8.'}})
        node = racing_driver.methods(racing_driver.unpack(candidate['code'])[1])['brake_capacity']
        branches, fallback = racing_strategy.scoped_branches(node)
        self.assertEqual(len(branches), 1)
        self.assertEqual(ast.unparse(branches[0].body[0]), 'return 6.0')
        self.assertEqual(ast.unparse(fallback[0]), 'return 8.0')

    def test_late_parent_evidence_promotes_exact_challenger_only_once(self):
        plan = self.plan('braking', 'highland', 'wet', ['brake_capacity'])
        focus = self.official(self.base, 'late-parent-first', 540, track='highland', weather='wet')
        self.state['A']['last'] = focus
        racing_experiment.observe(self.state, focus)
        draft, row = self.select_trial(plan, {'name': 'late evidence trial', 'methods': {
            'brake_capacity': 'def brake_capacity(self):\n    return 6.'}})
        self.observe_trial(draft, 'before-late-parent', plan, 515)
        self.assertEqual(row['verdict'], 'provisionally_supported')
        delayed = self.official(self.base, 'late-parent-second', 541, track='highland', weather='wet')
        racing_experiment.observe(self.state, delayed)
        self.assertEqual(row['verdict'], 'confirmed_improvement')
        racing_experiment.stage_rollback(self.state, self.base['release_files']['bundle_sha256'])
        late = self.official(draft, 'after-rollback', 514, track='highland', weather='wet')
        racing_experiment.observe(self.state, late)
        self.assertEqual(row['lineage_status'], 'rolled_back_lineage')
        self.assertEqual(racing_experiment.champion(self.state)['bundle_sha256'], self.base['release_files']['bundle_sha256'])

    def test_authoring_contract_names_missing_extra_and_forbidden_dependencies(self):
        plan = self.plan('traffic', 'crossover', 'wetting', ['tracking_error'],
                         helpers=['rsi_traffic_adjustment'])
        parent = {**self.base, 'bundle_sha256': self.base['release_files']['bundle_sha256']}
        _, packet, _, _ = racing_experiment.implementation_context(parent, plan, [])
        self.assertEqual(packet['artifact_contract']['exact_keys']['helpers'], ['rsi_traffic_adjustment'])
        self.assertIn('getattr', packet['artifact_contract']['forbidden_names'])
        artifact = {'name': 'bad helper', 'methods': {'tracking_error':
                    'def tracking_error(self):\n    return self.rsi_traffic_adjustment()'},
                    'helpers': {'rsi_wrong': 'def rsi_wrong(self):\n    return 0.'}}
        with self.assertRaisesRegex(ValueError, "helpers missing=.*rsi_traffic_adjustment.*unexpected=.*rsi_wrong"):
            racing_strategy.apply(parent, plan, artifact)
        artifact['helpers'] = {'rsi_traffic_adjustment':
                               'def rsi_traffic_adjustment(self):\n    return getattr(self, "wet")'}
        with self.assertRaisesRegex(ValueError, 'unsupported dependency: getattr.*rsi_traffic_adjustment'):
            racing_strategy.apply(parent, plan, artifact)
        artifact['helpers'] = {'rsi_traffic_adjustment': 'def rsi_traffic_adjustment(self):\n    return 0.1'}
        candidate = racing_strategy.apply(parent, plan, artifact)
        self.assertIn('rsi_traffic_adjustment', racing_driver.methods(racing_driver.unpack(candidate['code'])[1]))
        artifact['methods'] = {'steering': 'def steering(self):\n    return 0.'}
        with self.assertRaisesRegex(ValueError, 'methods missing=.*tracking_error.*unexpected=.*steering'):
            racing_strategy.apply(parent, plan, artifact)

    def test_authored_module_rejects_top_level_side_effects_and_protected_names(self):
        plan = self.plan('traffic', 'crossover', 'dry', ['tracking_error'], modules=['rsi_traffic'])
        artifact = {'name': 'bad module', 'methods': {'tracking_error':
            'def tracking_error(self):\n    return rsi_traffic.score(1.)'}, 'modules': {'rsi_traffic':
            'value = 1\ndef score(x):\n    return x'}}
        with self.assertRaisesRegex(ValueError, 'plain function definitions'):
            racing_strategy.apply(self.base, plan, artifact)
        artifact['modules']['rsi_traffic'] = 'def score(x):\n    global value\n    value = x\n    return x'
        with self.assertRaisesRegex(ValueError, 'global/class'):
            racing_strategy.apply(self.base, plan, artifact)

    def test_atomic_quota_holds_before_bundle(self):
        client = SimpleNamespace(api_key='fixture-key', post_zip=Mock())
        with patch.object(loop, 'LEDGER', self.root / 'uploads.json'):
            for _ in range(5):
                self.assertTrue(loop.note_upload(client.api_key, limit=5))
            package = Path(self.base['release_files']['archive']).read_bytes()
            accepted, reason = loop.upload(client, 'racing', 'fixture', self.base['strategy'], self.base['code'],
                archive=package, expected_sha=self.base['release_files']['bundle_sha256'], quota_limit=5)
        self.assertIsNone(accepted)
        self.assertIn('quota', reason)
        client.post_zip.assert_not_called()

    def test_protected_or_out_of_scope_changes_rejected(self):
        parent = self.base
        plan = {'methods': ['perceive'], 'hypothesis': 'protected edit'}
        with self.assertRaisesRegex(ValueError, 'protected'):
            racing_strategy.apply(parent, plan, {'name': 'bad', 'methods': {'perceive': 'def perceive(self, o): pass'}})
        plan = {'methods': ['tracking_error'], 'hypothesis': 'protected alias'}
        with self.assertRaisesRegex(ValueError, 'protected'):
            racing_strategy.apply(parent, plan, {'name': 'bad',
                'methods': {'tracking_error': 'def tracking_error(self):\n    self.c["lap"] = 2\n    return 0.'}})
        with self.assertRaisesRegex(ValueError, 'sealed car'):
            racing_strategy.apply(parent, {'track': 'highland', 'weather': 'wet', 'hypothesis': 'car',
                'parameters': ['front_wing']}, {'name': 'bad', 'parameters': {'front_wing': 24}})

    def test_historical_parkland_mismatch_keeps_adverse_evidence(self):
        case = racing_validation.PARKLAND_P9
        self.assertEqual((case['official_laps'], case['simulated_laps']), (4, 2))
        confidence = racing_validation.confidence([], evaluator='mac', track='parkland', weather='dry')
        self.assertEqual(confidence['status'], 'unknown')
        self.assertEqual(confidence['ranking']['status'], 'unknown')
        shortfall = {'track': 'parkland', 'profile': 'dry', 'end': 'damage',
                     'clean': False, 'completed_laps': 2, 'dry_compound_rule_met': None}
        evidence = racing_validation.interpret(shortfall, shortfall, confidence)
        self.assertEqual(case['status'], 'evaluator_mismatch')
        self.assertTrue(evidence['investigate'])
        self.assertIn('four laps incomplete', evidence['warnings'])
        self.assertFalse(evidence['simulated_regression'])

    def test_confidence_measures_completion_without_inventing_ranking(self):
        rows = [{'match_id': str(index), 'evaluator': 'mac-v1', 'track': 'parkland', 'weather': 'dry',
                 'configuration': 'design', 'matching_conditions': True,
                 'official_bundle_sha256': 'same', 'simulated_bundle_sha256': 'same',
                 'official_completion': True, 'simulated_completion': True,
                 'official_lap_time': 100., 'simulated_lap_time': 102.}
                for index in range(3)]
        config = {'evaluator': 'mac-v1', 'track': 'parkland', 'weather': 'dry', 'configuration': 'design'}
        result = racing_validation.confidence(rows + rows, **config)
        self.assertEqual(result['comparisons'], 3)
        self.assertEqual(result['completion']['status'], 'supported')
        self.assertEqual(result['lap_time']['mean_absolute_error_s'], 2.)
        self.assertEqual(result['ranking']['status'], 'unknown')
        rows[0]['simulated_completion'] = False
        self.assertEqual(racing_validation.confidence(rows, **config)['status'], 'evaluator_mismatch')

    def test_partial_elapsed_time_and_scope_do_not_prove_pace(self):
        incomplete = self.official(self.base, 'fixture-dnf', 300, laps=3)
        row = racing_experiment.official_record(incomplete)
        self.assertIsNone(row['winner_normalized_deficit'])
        self.assertFalse(row['complete'])
        scope = racing_strategy.scope('highland', 'wet')
        self.assertEqual(racing_strategy.scope_cases(scope), [('highland', 'wet')])
        self.assertEqual(len(racing_strategy.scope_cases(racing_strategy.scope())), 18)


    def test_explore_until_ready_draft_extends_limit_until_one_draft_is_ready(self):
        plan = self.plan('braking', 'highland', 'wet', ['brake_capacity'])
        self.seed_parent(self.base, 'explore-until-ready', plan)
        cfg = SimpleNamespace(omlx_model='fixture', omlx_url='http://fixture.invalid', omlx_key='')
        parent = racing_experiment.champion(self.state)
        focus = improvement_plan.focus(self.state)
        key = racing_experiment.basis(cfg, self.state, focus, parent)
        self.state['racing_submission_policy'] = {
            'maximum_plans_per_evidence': 3,
            'explore_until_ready_draft': True,
            'maximum_plans_without_draft': 6,
        }
        attempts = racing_experiment.data(self.state).setdefault('plan_attempts', {})
        for index in range(3):
            attempts[f'{key}:{index + 1}'] = {'basis': key, 'status': 'exhausted'}
        self.assertFalse(racing_experiment.holding(cfg, self.state))
        self.state['draft'] = {
            'id': 'ready-draft-1', 'ready': True, 'uploaded_id': None,
            'source_match_id': focus['match_id'],
            'racing_research': {'schema': racing_experiment.SCHEMA, 'parent_sha256': parent['bundle_sha256']},
        }
        self.assertTrue(racing_experiment.holding(cfg, self.state))


if __name__ == '__main__':
    unittest.main()
