import ast
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from coach import fps_foundation, fps_live_budget, fps_plan, fps_plan_guidance, fps_plan_lifecycle
from coach import fps_plan_workflow, loop, release
from coach.strategies import render


MAP = 'borgo-r3-v54'


@pytest.fixture
def schema4(monkeypatch):
    book = fps_plan.migrate_map_book({'name': 'test', 'thesis': 'test', 'map_profiles': {
        MAP: {'default_site': 'A', 'expect_site': 'B'},
        'dust2-cs2-v54': {'default_site': 'B', 'expect_site': 'A'},
    }})
    members = {'agent.py': b'def init(context): pass\ndef act(observation): return {}\n',
               'strategy.py': render(book).encode(), 'nav_budget.py': b'# protected fixture\n'}
    archive = fps_plan._archive(members)
    digest = fps_plan._sha(archive)
    reference = fps_plan.Reference(archive, members, book,
        fps_plan._identity(archive, members, book, {'bundle_sha256': digest, 'agx_version_id': 'v4'}, 4))
    monkeypatch.setattr(fps_plan, 'plan_reference', lambda schema, *, study=None: reference)
    return reference


def test_scope_rejects_dormant_fields_cross_side_and_a_protected_change(schema4):
    book = schema4.book
    assert fps_plan.map_fields(book, MAP)['ct_departure_delay_ticks'] == 0
    delta = {'map_id': MAP, 'default_site': 'B', 't_departure_delay_ticks': 30}
    candidate = fps_plan.apply_proposal(book, delta)
    assert fps_plan.changed_map_fields(book, candidate) == (MAP, ('default_site', 't_departure_delay_ticks'))
    assert candidate['map_profiles']['dust2-cs2-v54'] == book['map_profiles']['dust2-cs2-v54']
    for invalid in (
        {'expect_site': 'A', 't_departure_delay_ticks': 30},
        {'default_site': 'B', 't_departure_delay_ticks': True},
        {'default_site': 'B', 't_departure_delay_ticks': 0},
        {'default_site': 'B', 'route_variant': 'mid'},
    ):
        with pytest.raises(ValueError):
            fps_plan.apply_proposal(book, {'map_id': MAP, **invalid})
    archive = fps_plan.build(candidate)
    assert fps_plan.verify(archive)['protected_sha256'] == schema4.identity['protected_sha256']
    changed = fps_plan._members(archive, None)
    changed['nav_budget.py'] = b'# replaced fixture\n'
    with pytest.raises(ValueError, match='nav_budget.py'):
        fps_plan.verify(fps_plan._archive(changed))


def test_departure_clock_and_urgent_preemption():
    source = b"""def seat_departure_tick(seat):
    return 0
def reset_round(index):
    MEM['round'] = index
def step(observation, me, side, round_tick, seat=0):
    departure_tick = seat_departure_tick(seat)
    holding = round_tick < departure_tick
    return holding
"""
    runtime = fps_foundation.tactical_interface(source)
    assert '_opening_departure_hold' in {node.name for node in ast.parse(runtime).body}
    for side, field in (('attack', 't_departure_delay_ticks'), ('defend', 'ct_departure_delay_ticks')):
        for delay in (0, 30, 60, 90):
            env = {'MEM': {}, '_map_plan': lambda _map: {field: delay}}
            exec(runtime, env)
            step = env['step']
            live = {'phase': 'live', 'bomb': {'state': 'held'}}
            assert step(live, {}, side, 360) is bool(delay)
            if delay:
                assert step(live, {}, side, 360 + delay - 3)
            assert not step(live, {}, side, 360 + delay)
            env['reset_round'](1)
            assert not step({**live, 'visible': [1]}, {}, side, 360)
            assert not step(live, {}, side, 363)
            env['reset_round'](2)
            assert not step({**live, 'bomb': {'state': 'planted'}}, {}, side, 360)


def test_match_review_detects_weak_rounds_inside_a_win(tmp_path, schema4):
    rows = []
    for index in range(2):
        for step, hp in enumerate((100, 65)):
            rows.append({'observation': {'round_index': index, 'round_wins': [index, 0],
                'map_id': MAP, 'side': 'attack', 'phase': 'live', 'match_tick': 360 + index * 3000 + step * 3,
                'me': {'alive': True, 'hp': hp}}, 'applied_action': {'move_forward': .7}})
    recording = tmp_path / 'own.jsonl'
    recording.write_text(''.join(json.dumps(row) + '\n' for row in rows))
    review = fps_plan_guidance.match_review(recording, 0, [2, 0], schema4.book)
    assert all(row['won'] for row in review['own_live_rounds'])
    assert fps_plan_guidance.supporting_rounds(review, 't_departure_delay_ticks') == [1, 2]


def test_verified_win_research_keeps_candidate_local_until_corroboration(monkeypatch, schema4):
    state = {'A': {}, 'B': {}}
    review = {'map_id': MAP, 'own_live_rounds': [
        {'round': index, 'side': 'T', 'won': True, 'exposed_opening': True} for index in (1, 2)
    ]}
    monkeypatch.setattr(fps_plan_workflow, 'hosted_context', lambda _state, focus, ref: {
        'status': 'verified_runtime_observation', 'match_id': focus['match_id'], 'seat': 0, 'version_id': 'v4',
        'source_hash': ref.identity['bundle_sha256'], 'sha256': 'trace', 'round_wins': focus['round_wins'],
    })
    monkeypatch.setattr(fps_live_budget, '_verified_release_trace', lambda _focus: 'verified trace')
    monkeypatch.setattr(fps_plan_guidance, 'match_review', lambda *_args: review)
    monkeypatch.setattr(fps_plan_workflow, 'assess',
                        lambda *_args, **_kwargs: (True, 'PASS paired opening', {'gain': True}))
    monkeypatch.setattr(release, 'prepare', lambda *_args, **_kwargs: {})
    model = Mock(return_value={'map_id': MAP, 'default_site': 'B', 't_departure_delay_ticks': 30,
        'evidence_rounds': [1, 2], 'name': 'Test a staggered B opening', 'thesis': 'Compare the paired schedule.',
        'observed_weakness': 'Exposure before a fire request in both rounds.',
        'expected_improvement': 'Change arrival timing while preserving plant access.',
        'falsifier': 'Lost plant completion in the paired run.',
        'coordination': 'The new lane and schedule must reach the intended timing together.'})
    monkeypatch.setattr(loop, 'chat_json', model)
    cfg = SimpleNamespace(omlx_url='local', omlx_model='test', omlx_key='')
    focus = {'match_id': 'winning-1', 'seat': 0, 'team': 0, 'status': 'succeeded', 'round_wins': [13, 2],
             'training': {}}
    candidate, _, hosted, decision = fps_plan_workflow.propose(cfg, state, None, focus)
    assert candidate is None and decision == 'research_retained' and hosted['research'] == 'investigate'
    assert hosted['research_status']['state'] == 'research_retained'
    assert state['fps_plan_attempts'][0]['selection'] == 'research_only'
    focus['match_id'] = 'winning-2'
    candidate, _, _, decision = fps_plan_workflow.propose(cfg, state, None, focus)
    assert decision == 'implemented' and candidate['experiment']['level'] == 'L2'
    assert candidate['publication']['corroborated']
    assert fps_plan_workflow.publication_issue(state, candidate, focus) is None


@pytest.mark.parametrize(('tried', 'calls', 'evaluations', 'field', 'decision'), [
    (3, 3, 3, 'ct_departure_delay_ticks', 'research_retained'),
    (4, 4, 4, 'ct_rotate_quiet_seconds', 'research_retained'),
    (5, 5, 5, None, 'budget_exhausted'),
    (3, 6, 3, None, 'budget_exhausted'),
    (3, 3, 6, None, 'budget_exhausted'),
    (3, 3, 3, None, 'no_change'),
])
def test_extra_hypotheses_require_untried_replay_support_and_budget(
        monkeypatch, schema4, tried, calls, evaluations, field, decision):
    focus = {'match_id': 'verified-win', 'seat': 0, 'team': 0, 'status': 'succeeded',
             'round_wins': [13, 2], 'training': {}}
    reference_sha = schema4.identity['bundle_sha256']
    observation = {'status': 'verified_runtime_observation', 'match_id': focus['match_id'],
                   'seat': 0, 'version_id': 'v4', 'source_hash': reference_sha, 'sha256': 'trace',
                   'round_wins': focus['round_wins']}
    epoch = fps_plan_lifecycle.evidence_epoch(observation)
    fields = [('default_site', 'B'), ('t_departure_delay_ticks', 30), ('expect_site', 'A'),
              ('ct_departure_delay_ticks', 30), ('ct_rotate_quiet_seconds', 19)]
    rounds = [{'round': index, 'side': 'T', 'exposed_opening': True} for index in (1, 2)]
    if decision == 'no_change':
        fields[2] = ('t_departure_delay_ticks', 60)
    else:
        rounds.extend({'round': index, 'side': 'CT', 'exposed_opening': True,
                       'covered_quiet_at_hold_s': 10, 'late_plant_response': True} for index in (3, 4))
    resources = {'llm_attempts': calls, 'evaluations': evaluations}
    state = {'A': {'last': focus}, 'B': {}, 'fps_planning': {'decision': 'implemented'},
             'fps_plan_resources': {f'{reference_sha}:{epoch}': resources},
             'fps_plan_attempts': [{'lever': lever, 'fields': [lever], 'value': value,
                                    'source_match_id': focus['match_id'], 'reference_sha256': reference_sha,
                                    'evidence_epoch': epoch} for lever, value in fields[:tried]]}
    monkeypatch.setattr(fps_plan_workflow, 'hosted_context', lambda *_: dict(observation))
    monkeypatch.setattr(fps_live_budget, '_verified_release_trace', lambda _: 'verified trace')
    monkeypatch.setattr(fps_plan_guidance, 'match_review', lambda *_: {'map_id': MAP, 'own_live_rounds': rounds})
    assess = Mock(return_value=(True, 'PASS paired comparison', {'gain': True}))
    monkeypatch.setattr(fps_plan_workflow, 'assess', assess)
    proposal = {'map_id': MAP, 'evidence_rounds': [3, 4], 'name': 'Test CT timing',
                'thesis': 'Compare arrival timing.', 'observed_weakness': 'CT opening exposure.',
                'expected_improvement': 'Reach cover earlier.', 'falsifier': 'Exposure is unchanged.'}
    if field:
        proposal[field] = dict(fields)[field]

    def reply(_url, _model, messages, *_args, **_kwargs):
        offered = json.loads(messages[-1]['content'])['allowed_choices']
        assert set(offered) == {lever for lever, _ in fields[tried:]}
        return proposal

    model = Mock(side_effect=reply)
    monkeypatch.setattr(loop, 'chat_json', model)
    cfg = SimpleNamespace(omlx_url='local', omlx_model='test', omlx_key='')

    candidate, _, hosted, result = fps_plan_workflow.propose(cfg, state, None, focus)

    assert candidate is None and result == decision
    assert model.call_count == assess.call_count == int(field is not None)
    assert resources == {'llm_attempts': calls + model.call_count, 'evaluations': evaluations + assess.call_count}
    budget = hosted['research_status']['budget']
    assert budget['allowance']['hypotheses'] == 5
    assert budget['allowance']['llm_attempts'] == budget['allowance']['evaluations'] == 6
    if field:
        assert state['fps_plan_attempts'][-1]['lever'] == field
        assert budget['used']['hypotheses'] == tried + 1
        assert hosted['research_status']['another_hypothesis'] is (tried == 3)
