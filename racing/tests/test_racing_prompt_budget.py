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
    assert second['context_lookups_remaining'] == 1
    assert third['requested_detail']['race:relevant'] == relevant
    assert third['requested_detail']['simulation:adverse:1'] == adverse
    assert third['context_lookups_remaining'] == 0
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
    assert len(first['history']) > len(second['history'])
    assert first['champion'] == second['champion'] == 'exact'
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
