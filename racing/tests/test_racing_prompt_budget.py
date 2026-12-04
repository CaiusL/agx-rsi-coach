import ast
from contextlib import nullcontext
import io
import json
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError

import pytest

from coach import loop, omlx, racing_driver, racing_experiment, racing_prompt, racing_strategy
from coach.config import load
from coach.strategies import seed


def config(**overrides):
    return SimpleNamespace(**{
        'omlx_url': 'http://fixture.invalid/v1', 'omlx_model': 'fixture-model', 'omlx_key': '',
        'llm_provider': 'omlx', 'racing_prompt_byte_limit': 24_000, **overrides,
    })


def packet(call):
    return json.loads(call.args[2][-1]['content'])


def test_large_histories_keep_current_attributed_result_and_retrieve_exact_adverse_evidence():
    parent = {'bundle_sha256': 'a' * 64, 'id': 'exact-champion',
              'code': racing_driver.snapshot(loop.runtime_code('racing'), racing_driver.baseline()),
              'strategy': seed('racing')}
    identity = {'bundle_sha256': 'b' * 64, 'version_id': 'played-version', 'draft_id': 'played-draft'}
    current = {'match_id': 'current', 'track': 'highland', 'weather': 'wet', 'package': identity,
               'seat': 0, 'source_sha256': 'c' * 64, 'trace_sha256': 'd' * 64,
               'race_status': 'retired', 'completed_laps': 2, 'winner_laps': 4,
               'pace_comparison': {'references': [{'seat': 2, 'same_lap_crossings': 3}]}}
    state = {'improvement_plan': {'source_match_id': 'current', 'objective': 'Improve wet braking'}}
    retained = racing_experiment.data(state)
    other = {'track': 'parkland', 'weather': 'dry', 'date': '2026-11-20', 'package': identity,
             'race_status': 'finished', 'traffic_exposure': {'notes': 'vast unrelated traffic data ' * 25}}
    retained['official'] = {str(i): {**other, 'match_id': str(i)} for i in range(240)}
    relevant = {**current, 'match_id': 'relevant', 'date': '2026-10-10', 'complete': False,
                'pit_timeline': ['wet compound request']}
    retained['official'].update(current=current, relevant=relevant)
    retained['experiments'] = {
        str(i): {'id': str(i), 'scope': {'track': 'parkland', 'weather': 'dry'}, 'verdict': 'rejected',
                 'plan': {'hypothesis': 'irrelevant long hypothesis ' * 100}, 'artifact': {'methods': 'old source'}}
        for i in range(200)
    }
    adverse = {'track': 'highland', 'weather': 'wet', 'warnings': ['two-lap simulated retirement'],
               'confidence': {'status': 'evaluator_mismatch'}, 'after': {'completed_laps': 2},
               'details': {'actual_diagnostic': 'off-line entry'}}
    retained['experiments']['adverse'] = {'id': 'adverse', 'scope': {'track': 'highland', 'weather': 'wet'},
        'parent_sha256': parent['bundle_sha256'], 'performance': {'status': 'investigate', 'cases': [adverse]}}
    cfg = config()
    with patch.object(racing_experiment, 'chat_json', side_effect=[
            {'decision': 'inspect', 'references': ['index:official:1', 'simulation:adverse']},
            {'decision': 'inspect', 'references': ['race:relevant', 'simulation:adverse:1']},
            {'decision': 'no_change', 'reason': 'Controlled fixture'}]) as provider:
        result = racing_experiment._propose_plan(cfg, state, {'match_id': 'current'}, parent)
    assert result['decision'] == 'no_change'
    first, second, third = (packet(call) for call in provider.call_args_list)
    assert first['current_race']['package'] == identity
    assert first['current_race']['seat'] == 0
    assert first['current_race']['source_sha256'] == current['source_sha256']
    assert first['current_race']['trace_sha256'] == current['trace_sha256']
    assert first['current_race']['completed_laps'] == 2
    assert first['champion']['bundle_sha256'] == parent['bundle_sha256']
    assert first['champion']['source_sha256']
    assert first['current_objective'] == 'Improve wet braking'
    assert first['historical_discrepancy']
    assert first['adverse_official'][0]['match_id'] == 'relevant'
    assert first['adverse_simulation']['simulation:adverse']['case']['confidence'] == 'evaluator_mismatch'
    assert 'Preserve dispatcher' in provider.call_args_list[0].args[2][0]['content']
    assert next(iter(first['official_history'])) == 'race:relevant'
    assert 'race:current' not in first['official_history']
    assert len(first['official_history']) < 240
    assert len(first.get('experiment_history', {})) < 200
    assert 'same_race_benchmark' not in first
    assert second['requested_detail']['index:official:1']['entries']['race:relevant']['weather'] == 'wet'
    assert second['context_lookups_remaining'] == racing_experiment.DIAGNOSIS_LOOKUP_LIMIT - 1
    assert third['requested_detail']['race:relevant'] == relevant
    assert third['requested_detail']['simulation:adverse:1'] == adverse
    assert third['context_lookups_remaining'] == racing_experiment.DIAGNOSIS_LOOKUP_LIMIT - 2
    for call in provider.call_args_list:
        assert racing_prompt.prompt_usage(cfg, call.args[2], 3000)['wire_bytes'] <= 21_600
    assert len(retained['official']) == 242


def test_large_champion_supports_coordinated_shared_edit_and_retains_condition_branch():
    wrapper, source = loop.runtime_code('racing'), racing_driver.baseline()
    long_method = '\n'.join(['def brake_capacity(self):', '    brake = 5.0']
                            + [f'    brake += {number}.0' for number in range(1500)]
                            + ['    return brake'])
    source = racing_driver.replace_method(source, 'brake_capacity', long_method)
    base = {'code': racing_driver.snapshot(wrapper, source), 'strategy': seed('racing'),
            'bundle_sha256': 'a' * 64}
    scoped_plan = {'track': 'highland', 'weather': 'wet', 'methods': ['brake_capacity'],
                   'parameters': ['brake_gain'], 'hypothesis': 'Shape the wet entry response'}
    scoped_artifact = {'name': 'wet grip curve', 'methods': {
        'brake_capacity': 'def brake_capacity(self):\n    return max(2., 7. - self.wet ** 2)'},
        'parameters': {'brake_gain': 1.09}}
    parent = {**base, **racing_strategy.apply(base, scoped_plan, scoped_artifact)}
    scoped_methods, scoped_required, _, _ = racing_experiment.implementation_context(parent, scoped_plan, [])
    assert 'self._rsi_weather_profile' in scoped_methods['brake_capacity']
    assert scoped_required['selected_overrides']['combined']['brake_gain'] == 1.09
    shared_plan = {'methods': ['brake_capacity', 'tracking_error'], 'helpers': ['rsi_grip'],
                   'modules': ['rsi_response'], 'scope_justification': 'Synchronize entry speed and lateral error',
                   'hypothesis': 'Coordinate entry speed and lateral recovery'}
    cfg = config()
    with patch.object(racing_experiment, 'chat_json', side_effect=[
            {'decision': 'inspect', 'references': ['source:Driver.brake_capacity:3']},
            {'name': 'grip-aware entry',
             'edits': {'brake_capacity': [{'before': '    brake += 420.0',
                                           'after': '    brake += self.rsi_grip(420.0)'}]},
             'methods': {'tracking_error': 'def tracking_error(self):\n    return min(.2, abs(self.c["heading_error"]))'},
             'helpers': {'rsi_grip': 'def rsi_grip(self, demand):\n    return rsi_response.scale(demand, self.wet)'},
             'modules': {'rsi_response': 'def scale(demand, wet):\n    return demand * (1. - wet ** 2)'}}]) as provider:
        artifact = racing_experiment._implementation(cfg, parent, shared_plan, [])
    first, second = (packet(call) for call in provider.call_args_list)
    assert set(first['method_index']) == {'brake_capacity', 'tracking_error'}
    assert first['plan']['modules'] == ['rsi_response']
    assert 'source:tracking_error' in first['source']
    assert 'source:brake_capacity' not in first['source']
    assert 'source:brake_capacity:3' in second['requested_detail']
    assert all(racing_prompt.prompt_usage(cfg, c.args[2], 12000)['wire_bytes'] <= 21_600
               for c in provider.call_args_list)
    candidate = racing_strategy.apply(parent, shared_plan, artifact)
    methods = racing_driver.methods(racing_driver.unpack(candidate['code'])[1])
    branches, fallback = racing_strategy.scoped_branches(methods['brake_capacity'])
    assert 'self.wet ** 2' in ast.unparse(branches[0].body[0])
    assert any('self.rsi_grip(420.0)' in ast.unparse(node) for node in fallback)
    assert 'abs' in ast.unparse(methods['tracking_error'])
    assert 'rsi_response.py' in racing_driver.package_support(candidate['code'])[0]
    assert candidate['strategy']['weather_profiles']['highland:wet']['brake_gain'] == 1.09


def test_exact_source_edits_support_adjacent_lines_and_refuse_ambiguous_anchors():
    methods = {'method': 'def method(self):\n    value = 4\n    value += 1\n    return value'}
    artifact = {'edits': {'method': [{'before': '    value = 4', 'after': '    value = 8'},
                                    {'before': '    value += 1', 'after': ''}]}}
    result = racing_experiment.normalize_method_edits(artifact, methods)
    assert result['methods']['method'] == 'def method(self):\n    value = 8\n    return value'
    methods['method'] = methods['method'].replace('    return value', '    value += 1\n    return value')
    with pytest.raises(omlx.OmlxError, match='uniquely match'):
        racing_experiment.normalize_method_edits(artifact, methods)


def test_repacking_retries_distinct_requests_and_reports_irreducible_context():
    cfg = config(racing_prompt_byte_limit=1600)
    optional = [('history', str(i), 'wide ' * 60) for i in range(7)]
    failure = omlx.OmlxPromptBudgetError('provider context overflow', remote=True)
    with patch.object(racing_experiment, 'chat_json', side_effect=[failure, {'decision': 'no_change'}]) as provider:
        racing_experiment._ask(cfg, 'racing · test', 'Rules', {'champion': 'exact'}, optional, {}, 3000)
    first, second = (packet(call) for call in provider.call_args_list)
    # History is optional: a smaller budget may remove the section entirely.
    assert len(first['history']) > len(second.get('history', {}))
    assert first['champion'] == second['champion'] == 'exact'
    assert all(racing_prompt.prompt_usage(cfg, call.args[2], 3000)['wire_bytes'] <= 1600
               for call in provider.call_args_list)
    with patch.object(racing_experiment, 'chat_json', side_effect=failure) as provider:
        with pytest.raises(omlx.OmlxPromptBudgetError, match='distinct usable prompt'):
            racing_experiment._ask(cfg, 'racing · test', 'Rules', {'champion': 'exact'}, [], {}, 3000)
        provider.assert_called_once()
        provider.reset_mock()
        with pytest.raises(omlx.OmlxPromptBudgetError, match='Mandatory Racing context cannot fit'):
            racing_experiment._ask(cfg, 'racing · test', 'Rules', {'champion': '雨' * 800}, [], {}, 3000)
        provider.assert_not_called()


def test_transport_counts_serialized_utf8_and_reserves_token_context():
    messages = [{'role': 'user', 'content': '雨 μ — "line"\nnext'}]
    cfg = config()
    expected = omlx.racing_wire(omlx.request_payload(cfg, cfg.omlx_model, messages, 3000))
    response = {'choices': [{'message': {'content': '{"ok":true}'}, 'finish_reason': 'stop'}]}
    with patch.object(omlx, '_trace') as trace, patch.object(omlx, '_open_model_request',
            return_value=nullcontext(io.BytesIO(json.dumps(response).encode()))) as send:
        omlx._complete(cfg.omlx_url, cfg.omlx_model, messages, '', 1, 3000, label='racing · test', cfg=cfg)
        assert send.call_args.args[0].data == expected
        assert '雨'.encode() in expected
        assert trace.call_args_list[0].args[0]['racing_budget']['wire_bytes'] == len(expected)
        cfg.racing_prompt_byte_limit = len(expected) - 1
        send.reset_mock()
        with pytest.raises(omlx.OmlxPromptBudgetError, match='serialized UTF-8 bytes'):
            omlx._complete(cfg.omlx_url, cfg.omlx_model, messages, '', 1, 3000, label='racing · test', cfg=cfg)
        send.assert_not_called()
    cfg = config(racing_context_tokens=3600, racing_tokenizer_path='/fixture')
    tokenizer = SimpleNamespace(apply_chat_template=lambda *a, **kw: 'templated input',
                                encode=lambda *a, **kw: range(100))
    with patch.object(omlx, 'racing_tokenizer', return_value=tokenizer):
        usage = racing_prompt.prompt_usage(cfg, messages, 3000)
    assert usage['input_tokens'] == 100 and usage['output_tokens_reserved'] == 3000
    assert '512 tokens of headroom' in omlx.racing_budget_issue(cfg, usage)
    assert usage['wire_bytes'] < cfg.racing_prompt_byte_limit


def test_provider_context_rejection_is_typed():
    cfg = config()
    response = HTTPError(cfg.omlx_url, 400, 'Bad Request', {}, io.BytesIO(b'{"message":"maximum context length"}'))
    with patch.object(omlx, '_trace'), patch.object(omlx, '_open_model_request', side_effect=response):
        with pytest.raises(omlx.OmlxPromptBudgetError) as failure:
            omlx._complete(cfg.omlx_url, cfg.omlx_model, [{'role': 'user', 'content': 'test'}], '',
                           1, 3000, label='racing · test', cfg=cfg)
    assert failure.value.remote


def test_oversized_json_repair_keeps_the_complete_artifact_and_stops_repacking():
    cfg = config()
    overflow = omlx.OmlxPromptBudgetError('provider overflow', remote=True)
    with patch.object(omlx, 'chat_text', side_effect=['{"broken":}', overflow]) as provider:
        with pytest.raises(omlx.OmlxPromptBudgetError, match='complete Racing JSON artifact') as failure:
            racing_experiment._ask(cfg, 'racing · test', 'Rules', {'champion': 'exact'},
                                   [('evidence', '1', 'optional material')], {}, 3000)
    assert not failure.value.repackable
    assert provider.call_count == 2
    assert '{"broken":}' in provider.call_args.args[2][1]['content']


def test_larger_byte_cap_requires_a_separate_verified_context_setting():
    with patch('coach.config._environment', return_value={'RACING_PROMPT_BYTE_LIMIT': '36000'}):
        with pytest.raises(ValueError, match='RACING_CONTEXT_TOKENS'):
            load()
    values = {'RACING_PROMPT_BYTE_LIMIT': '36000', 'RACING_CONTEXT_TOKENS': '64000'}
    with patch('coach.config._environment', return_value=values):
        cfg = load()
    assert cfg.racing_prompt_byte_limit == 36_000
    assert cfg.racing_context_tokens == 64_000
    usage = racing_prompt.prompt_usage(cfg, [{'role': 'user', 'content': 'test'}], 12000)
    assert usage['estimated_input_tokens'] == usage['wire_bytes']
    assert omlx.racing_budget_issue(cfg, usage) is None


def test_source_discovery_search_and_range_preserve_canonical_anchors():
    long_source = '\n'.join(['def prepare_pace(self):'] +
                            [f'    value_{n} = self.at({n})' for n in range(180)])
    protected = 'def at(self, station):\n    return station'
    indexes, lookup = racing_prompt.source_records({
        'prepare_pace': long_source, 'at': protected,
        'module.agent': 'def act(obs):\n    return driver.act(obs)\n',
    })
    catalog = racing_prompt.resolve_references(['index:source:1'], lookup)['index:source:1']
    assert 'source:at' in catalog['entries']
    assert 'source:module.agent' in catalog['entries']
    assert len(indexes['prepare_pace']['parts']) > 1
    hit = racing_prompt.resolve_references(['search:source:self.at'], lookup)['search:source:self.at']
    assert len(hit['hits']) == 10 and hit['truncated']
    first = hit['hits'][0]
    block = racing_prompt.resolve_references([first['read']], lookup)[first['read']]
    assert block['source'] == long_source.splitlines()[first['line'] - 1]
    assert block['sha256'] == indexes['prepare_pace']['sha256']
    alias = racing_prompt.resolve_references(['range:Driver.at:1-2'], lookup)
    assert alias['range:at:1-2']['source'] == protected
    assert racing_prompt.resolve_references(['search:source:nonexistent_symbol'], lookup)[
        'search:source:nonexistent_symbol']['hits'] == []


@pytest.mark.parametrize('refs', [
    ['source:../../.env'], ['range:../secret:1-2'], ['file:/etc/passwd'],
    ['range:prepare_pace:1-61'], ['range:prepare_pace:2-1'],
    ['range:prepare_pace:0-1'], ['range:prepare_pace:1-99999'],
    ['search:source:'], ['search:source:' + 'x' * 81],
    ['source:at'] * 5, [None], 'source:at',
])
def test_source_lookup_rejects_unapproved_paths_and_invalid_requests(refs):
    _, lookup = racing_prompt.source_records({
        'at': 'def at(self):\n    return 0',
        'prepare_pace': '\n'.join(['def prepare_pace(self):'] + ['    pass'] * 80),
    })
    assert racing_prompt.resolve_references(refs, lookup) is None


def test_diagnosis_can_inspect_protected_method_without_authorizing_edits():
    parent = {'bundle_sha256': 'a' * 64, 'id': 'exact-champion',
              'code': racing_driver.snapshot(loop.runtime_code('racing'), racing_driver.baseline()),
              'strategy': seed('racing')}
    required, _, lookup = racing_experiment.diagnosis_context({}, {}, parent)
    assert 'at' not in required['methods']
    source = racing_prompt.resolve_references(['range:Driver.at:1-1'], lookup)
    assert source['range:at:1-1']['source'].startswith('def at(')
    assert 'source:module.agent' in lookup


def test_multi_method_retrieval_exceeds_old_two_round_limit():
    _, lookup = racing_prompt.source_records({'at': 'def at(self):\n    return 1',
        'pace': 'def pace(self):\n    return self.at()'})
    requests = ['index:source:1', 'search:source:self.at', 'range:pace:1-2', 'source:at']
    replies = [{'decision': 'inspect', 'references': [ref]} for ref in requests]
    replies.append({'name': 'fixture implementation'})
    cfg = config()
    with patch.object(racing_experiment, 'chat_json', side_effect=replies) as provider:
        assert racing_experiment._ask(cfg, 'racing · test', 'Rules', {'champion': 'exact'},
                                     [], lookup, 3000, lookup_limit=4)['name'] == 'fixture implementation'
    last = packet(provider.call_args_list[-1])
    assert last['context_lookups_remaining'] == 0
    assert set(last['requested_detail']) == set(requests)
    for call in provider.call_args_list:
        assert racing_prompt.prompt_usage(cfg, call.args[2], 3000)['wire_bytes'] <= 24000


def test_invalid_reference_has_one_bounded_correction():
    lookup = {'source:at': 'def at(self):\n    return 1'}
    replies = [{'decision': 'inspect', 'references': ['source:missing']},
               {'decision': 'inspect', 'references': ['source:at']},
               {'decision': 'no_change', 'reason': 'Enough evidence'}]
    with patch.object(racing_experiment, 'chat_json', side_effect=replies) as provider:
        assert racing_experiment._ask(config(), 'racing · test', 'Rules', {},
                                     [], lookup, 3000)['decision'] == 'no_change'
    assert 'Unknown or invalid' in packet(provider.call_args_list[1])['context_lookup_error']
    assert 'context_lookup_error' not in packet(provider.call_args_list[2])
    assert packet(provider.call_args_list[2])['requested_detail']['source:at'] == lookup['source:at']


def test_repeated_lookup_is_operational_block_not_candidate_rejection():
    reply = {'decision': 'inspect', 'references': ['source:at']}
    with patch.object(racing_experiment, 'chat_json', return_value=reply) as provider:
        with pytest.raises(racing_experiment.RacingContextError, match='allowance exhausted') as failure:
            racing_experiment._ask(config(), 'racing · test', 'Rules', {}, [],
                                   {'source:at': 'def at(self):\n    return 1'}, 3000, lookup_limit=4)
    assert provider.call_count == 5
    assert packet(provider.call_args_list[-1])['context_lookups_remaining'] == 0
    assert 'already present' in failure.value.lookup_errors[0]['reason']
    assert not isinstance(failure.value, omlx.OmlxPromptBudgetError)
    assert isinstance(failure.value, omlx.OmlxTransportError)
    assert failure.value.retryable is False


def test_overlarge_requested_detail_can_be_narrowed_without_dropping_prior_context():
    lookup = {'source:large': 'x' * 30000, 'source:small': 'def small(self):\n    return 1'}
    replies = [{'decision': 'inspect', 'references': ['source:large']},
               {'decision': 'inspect', 'references': ['source:small']},
               {'decision': 'no_change', 'reason': 'Enough evidence'}]
    cfg = config()
    with patch.object(racing_experiment, 'chat_json', side_effect=replies) as provider:
        racing_experiment._ask(cfg, 'racing · test', 'Rules', {'champion': 'exact'}, [],
                               lookup, 3000, lookup_limit=3)
    assert 'prompt budget' in packet(provider.call_args_list[1])['context_lookup_error']
    assert packet(provider.call_args_list[-1])['requested_detail'] == {'source:small': lookup['source:small']}
    assert all(packet(call)['champion'] == 'exact' for call in provider.call_args_list)
    assert all(racing_prompt.prompt_usage(cfg, call.args[2], 3000)['wire_bytes'] <= 24000
               for call in provider.call_args_list)


def test_race_fields_discover_actual_values_including_false_zero_and_null():
    row = {'match_id': 'current', 'track': 'highland', 'complete': False,
           'damage': 0, 'race_time_s': None, 'field': []}
    _, lookup, _ = racing_prompt.evidence_records({'official': {'current': row}}, None, None, None,
                                                  current='current')
    details, errors = racing_prompt.resolve_requests(
        ['race:current:track', 'race:current:complete', 'race:current:damage', 'race:current:race_time_s'], lookup)
    assert errors == []
    assert details == {'race:current:track': 'highland', 'race:current:complete': False,
                       'race:current:damage': 0, 'race:current:race_time_s': None}
    fields = racing_prompt.resolve_references(['race:current:FIELD'], lookup)['race:current:fields']
    assert set(fields['entries']) == {f'race:current:{key}' for key in row}
    assert fields['entries']['race:current:race_time_s']['type'] == 'NoneType'
    assert racing_prompt.resolve_references(['race:current:field'], lookup)['race:current:field'] == []


def test_actual_failed_lookup_sequence_reaches_authoring_without_losing_catalog():
    identifier = '2a0369ec-9b01-40ef-ad33-b34807bba467'
    row = {'match_id': identifier, 'track': 'highland', 'weather': 'saturated', 'pit_stops': []}
    _, lookup, _ = racing_prompt.evidence_records({'official': {identifier: row}}, None, None, None,
                                                  current=identifier)
    _, sources = racing_prompt.source_records({'pit': 'def pit(self):\n    return None'})
    lookup.update(sources)
    replies = [
        {'decision': 'inspect', 'references': ['index:official:1', f'race:{identifier}:track']},
        {'decision': 'inspect', 'references': ['source:pit:1']},
        {'decision': 'inspect', 'references': [f'race:{identifier}:FIELD']},
        {'name': 'pit-window', 'parameters': {'stops': []}},
    ]
    with patch.object(racing_experiment, 'chat_json', side_effect=replies) as provider:
        result = racing_experiment._ask(config(), 'racing · test', 'Rules',
            {'current_race_reference': f'race:{identifier}'}, [], lookup, 3000, lookup_limit=4)
    assert result == replies[-1]
    retained = packet(provider.call_args_list[-1])['requested_detail']
    assert retained['index:official:1'] == lookup['index:official:1']
    assert retained[f'race:{identifier}:track'] == 'highland'
    assert retained['source:pit:1'] == sources['source:pit:1']
    assert retained[f'race:{identifier}:fields']['entries'][f'race:{identifier}:pit_stops']['type'] == 'list'
    assert all('context_lookup_error' not in packet(call) for call in provider.call_args_list)


def test_mixed_valid_invalid_references_keep_valid_sibling_and_concrete_discovery():
    lookup = {}
    racing_prompt.register_race(lookup, {'match_id': 'current', 'track': 'highland'})
    replies = [
        {'decision': 'inspect', 'references': ['race:current:track', 'race:current:missing']},
        {'decision': 'no_change', 'reason': 'A concrete result'},
    ]
    with patch.object(racing_experiment, 'chat_json', side_effect=replies) as provider:
        racing_experiment._ask(config(), 'racing · test', 'Rules', {}, [], lookup, 3000)
    followup = packet(provider.call_args_list[-1])
    assert followup['requested_detail'] == {'race:current:track': 'highland'}
    assert followup['context_lookup_errors'][0]['reference'] == 'race:current:missing'
    assert followup['context_lookup_errors'][0]['available'] == ['race:current:fields']
    details, errors = racing_prompt.resolve_requests(['race:current:track', None], lookup)
    assert details == {'race:current:track': 'highland'} and len(errors) == 1


def test_oversized_utf8_sibling_preserves_prior_detail_and_fitting_sibling():
    lookup = {'source:first': 'def first(self):\n    return 1',
              'source:large': '雨' * 10000, 'source:last': 'def last(self):\n    return 2'}
    replies = [
        {'decision': 'inspect', 'references': ['source:first']},
        {'decision': 'inspect', 'references': ['source:large', 'source:last']},
        {'decision': 'no_change', 'reason': 'The bounded source is sufficient'},
    ]
    cfg = config()
    with patch.object(racing_experiment, 'chat_json', side_effect=replies) as provider:
        racing_experiment._ask(cfg, 'racing · test', 'Rules', {'champion': 'exact'}, [], lookup, 3000)
    final = packet(provider.call_args_list[-1])
    assert final['requested_detail'] == {key: lookup[key] for key in ('source:first', 'source:last')}
    assert final['context_lookups_remaining'] == 0
    assert final['context_lookup_errors'][0]['reference'] == 'source:large'
    assert all(racing_prompt.prompt_usage(cfg, call.args[2], 3000)['wire_bytes'] <= 24000
               for call in provider.call_args_list)


def test_two_invalid_lookups_still_get_the_bounded_final_answer_turn():
    replies = [{'decision': 'inspect', 'references': ['unknown:one']},
               {'decision': 'inspect', 'references': ['unknown:two']},
               {'decision': 'need_evidence', 'reason': 'No supplied record answers this question'}]
    with patch.object(racing_experiment, 'chat_json', side_effect=replies) as provider:
        result = racing_experiment._ask(config(), 'racing · test', 'Rules', {}, [], {}, 3000)
    assert result == replies[-1]
    assert provider.call_count == 3
    assert packet(provider.call_args_list[-1])['context_lookups_remaining'] == 0


def test_worker_context_feedback_is_bounded_and_missing_source_is_not_authorship_rejection():
    parent = {'bundle_sha256': 'a' * 64, 'id': 'exact-champion',
              'code': racing_driver.snapshot(loop.runtime_code('racing'), racing_driver.baseline()),
              'strategy': seed('racing')}
    plan = {'methods': ['pit'], 'parameters': []}
    failure = {'error': 'missing evidence ' * 100,
               'lookup_errors': [{'reference': 'source:unknown', 'reason': 'not found ' * 100}] * 10,
               'available_references': ['index:source:1'] * 20}
    state = {'research': {'context_recovery': failure}}
    diagnosis, diagnosis_options, _ = racing_experiment.diagnosis_context(state, {}, parent)
    _, required, options, _ = racing_experiment.implementation_context(parent, plan, [], state, {})
    assert 'previous_context_failure' not in required and 'previous_context_failure' not in diagnosis
    summary = {key: value for section, key, value in options if section == 'previous_context_failure'}
    assert summary == {key: value for section, key, value in diagnosis_options if section == 'previous_context_failure'}
    assert len(summary['error']) <= 400 and len(summary['lookup_errors']) == 4
    assert all(len(item['reason']) <= 160 for item in summary['lookup_errors'])
    assert len(summary['available_references']) == 8
    with patch.object(racing_experiment, 'chat_json',
                      return_value={'decision': 'need_evidence', 'reason': 'Missing exact source'}) as provider:
        with pytest.raises(racing_experiment.RacingContextError, match='Missing exact source'):
            racing_experiment._implementation(config(), parent, plan, [], state, {})
    assert packet(provider.call_args)['previous_context_failure'] == summary

    # A retry with nearly full mandatory context must still reach the provider;
    # omitting optional feedback is preferable to a new hard budget block.
    cfg = config()
    near_cap = {'champion': 'exact', 'padding': '', 'context_lookups_remaining': 2}
    instructions = 'Rules ' + racing_prompt.RETRIEVAL_RULE
    request = racing_prompt.pack(cfg, instructions, near_cap, [], 3000, fraction=0)
    remaining = cfg.racing_prompt_byte_limit - racing_prompt.prompt_usage(cfg, request, 3000)['wire_bytes']
    near_cap['padding'] = 'x' * (remaining - 32)
    with patch.object(racing_experiment, 'chat_json', return_value={'name': 'bounded'}) as provider:
        result = racing_experiment._ask(cfg, 'racing · test', 'Rules', near_cap, options, {}, 3000)
    assert result == {'name': 'bounded'}
    sent = packet(provider.call_args)
    assert sent['padding'] == near_cap['padding']
    assert 'previous_context_failure' not in sent
    assert racing_prompt.prompt_usage(cfg, provider.call_args.args[2], 3000)['wire_bytes'] <= 24000


def test_compact_racing_adapter_budget_reporting_and_legacy_upgrade(tmp_path, monkeypatch):
    import hashlib
    from coach import racing_validation
    from coach.bundle import build

    wrapper = loop.runtime_code('racing')
    adapted = racing_strategy.dispatcher(wrapper)
    overhead = len(adapted.encode()) - len(wrapper.encode())
    assert overhead < 1800

    # Legacy trusted adapter upgrades cleanly; untrusted tampering still raises.
    legacy = '_rsi_legacy = True\n'
    legacy_wrapper = wrapper.rstrip() + racing_strategy.ADAPTER_MARKER + legacy
    with pytest.raises(ValueError, match='Archived weather adapter differs'):
        racing_strategy.dispatcher(legacy_wrapper)
    monkeypatch.setattr(racing_strategy, 'LEGACY_ADAPTER_SHA256',
                        frozenset({hashlib.sha256(legacy.encode()).hexdigest()}))
    assert racing_strategy.dispatcher(legacy_wrapper) == adapted

    # Near-1-MiB parent: compact scoped edit passes; oversized edit reports exact bytes.
    driver = racing_driver.baseline()
    strategy = seed('racing')
    filler = '# ' + ('a' * 200_000) + '\n'
    base_modules = {f'pad_{i}.py': filler for i in range(4)}
    base_code = racing_driver.snapshot(wrapper, driver, modules=base_modules)
    base_blob = build('racing', strategy, base_code)
    current_source = racing_validation.source_budget({'code': base_code, 'strategy': strategy})['source_bytes']
    # Leave ~2,300 B total source headroom (similar to a packed production archive).
    pad_needed = (1024 ** 2 - current_source) - 2300
    assert pad_needed > 20
    modules = {**base_modules, 'pad_tail.py': '# ' + ('b' * (pad_needed - 3)) + '\n'}
    tight_code = racing_driver.snapshot(wrapper, driver, modules=modules)
    tight_blob = build('racing', strategy, tight_code)
    archive = tmp_path / 'tight-parent.zip'
    archive.write_bytes(tight_blob)
    parent = {'bundle_sha256': racing_validation.sha(tight_blob), 'archive': str(archive),
              'code': tight_code, 'strategy': strategy, 'id': 'tight-parent'}

    budget = racing_validation.source_budget(parent, scoped=True, methods=['brake_capacity'])
    assert 2200 <= budget['source_headroom_bytes'] <= 2400
    assert budget['scoped_adapter_overhead_bytes'] == overhead
    assert budget['available_edit_bytes'] > 0

    plan = {'track': 'parkland', 'weather': 'dry', 'methods': ['brake_capacity'], 'parameters': [],
            'hypothesis': 'Tight compact scoped braking check'}
    diagnosis, _, _ = racing_experiment.diagnosis_context({}, {}, parent)
    _, impl_required, _, _ = racing_experiment.implementation_context(parent, plan, [])
    assert diagnosis['package_budget']['source_headroom_bytes'] == budget['source_headroom_bytes']
    assert impl_required['artifact_contract']['package_budget']['available_edit_bytes'] == budget['available_edit_bytes']

    compact_cand = racing_strategy.apply(parent, plan, {'name': 'compact-brake', 'methods': {
        'brake_capacity': 'def brake_capacity(self):\n    return 6.0'}})
    racing_validation.package_integrity(build('racing', compact_cand['strategy'], compact_cand['code']))

    medium_artifact = {'name': 'compacted-brake', 'methods': {
        'brake_capacity': 'def brake_capacity(self):\n    x = ' + repr('z' * 4000) + '\n    return 6.0'}}
    compacted_cand = racing_strategy.apply(parent, plan, medium_artifact)
    compacted_blob = build('racing', compacted_cand['strategy'], compacted_cand['code'])
    racing_validation.package_integrity(compacted_blob)
    assert racing_strategy.package_changes(tight_blob, compacted_blob, parent, compacted_cand, plan, medium_artifact)

    oversized_n = max(4000, budget['available_edit_bytes'] + 4000)
    bloated_cand = racing_strategy.apply(parent, plan, {'name': 'bloated-brake', 'methods': {
        'brake_capacity': 'def brake_capacity(self):\n    x = ' + repr('z' * oversized_n) + '\n    return 6.0'}})
    with pytest.raises(racing_driver.PackageBudgetError, match='exceeds the kit source budget'):
        racing_validation.package_integrity(build('racing', bloated_cand['strategy'], bloated_cand['code']))
