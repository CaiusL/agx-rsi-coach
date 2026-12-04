"""Self-contained regression tests for Racing pre-upload fixes 1-3."""

import ast
import io
import json
from types import SimpleNamespace
from unittest.mock import patch
import zipfile

import numpy as np
import pytest

from coach import (loop, racing_assets, racing_driver, racing_execution,
                   racing_experiment, racing_reference, racing_strategy,
                   racing_validation, release)
from coach.bundle import build
from coach.config import ROOT
from coach.strategies import seed
from racing.coach import gate_racing


def _strip_docstrings(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if (node.body and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)):
                if len(node.body) > 1:
                    node.body = node.body[1:]
                elif not isinstance(node, ast.Module):
                    node.body = [ast.Pass()]
                else:
                    node.body = []
    return tree


def test_gate_racing_unwraps_delegated_opening_driver(tmp_path):
    """Fix #1: mandatory_pit works when Driver delegates parkland/damp/race to _opening_race_driver."""
    strategy = seed('racing')
    wrapper = loop.runtime_code('racing')
    base_driver = racing_driver.baseline()
    subclass = (
        '\n_InnerDriver = Driver\n\n'
        'class _DelegatedOpeningDriver(_InnerDriver):\n'
        '    def __init__(self, *args, **kwargs):\n'
        '        super().__init__(*args, **kwargs)\n'
        '        self._delegated_args = args\n'
        '        self._delegated_kwargs = kwargs\n'
        '        self._opening_race_driver = None\n'
        '    def act(self, observation):\n'
        '        if observation.get("phase") == "race" and observation.get("track_id") == "parkland":\n'
        '            w = (observation.get("weather") or {}).get("track_wetness", 0.0)\n'
        '            if 0.05 < w < 0.5:\n'
        '                if self._opening_race_driver is None:\n'
        '                    self._opening_race_driver = _InnerDriver(*self._delegated_args, **self._delegated_kwargs)\n'
        '                return self._opening_race_driver.act(observation)\n'
        '        return super().act(observation)\n\n'
        'Driver = _DelegatedOpeningDriver\n'
    )
    # Build two minimal folders on disk matching the Racing ZIP layout without hitting live state/.
    driver_src = base_driver + subclass
    code = racing_driver.snapshot(wrapper, driver_src)
    blob = build('racing', strategy, code)
    for name in ('parent', 'candidate'):
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            zf.extractall(tmp_path / name)
    checks = gate_racing.experiment_checks(
        tmp_path / 'candidate',
        tmp_path / 'parent',
        ROOT / 'racing/assets/grid',
        {'track': None, 'weather': None, 'launch': False},
    )
    assert len(checks) == 36
    assert all(item['ok'] for item in checks), [item for item in checks if not item['ok']]
    parkland_damp = next(item for item in checks if item['name'] == 'parkland/damp/race')
    assert parkland_damp['ok']


def test_compact_source_preserves_ast_and_protects_helpers(tmp_path):
    """Fix #2: compact_source preserves PEP 701 f-strings & AST, and tampered helpers still fail."""
    sample = (
        '"""Module doc."""\n'
        'class Empty:\n'
        '    """Empty doc."""\n\n'
        'def compute(val):\n'
        '    """Function doc."""\n'
        '    text = f"""line1\n'
        '{val:.2f} {f"{val + 1}"}\n'
        'line3"""\n'
        '    joined = (\n'
        '        "alpha"\n'
        '        "beta"\n'
        '    )\n'
        '    # Comment to strip\n'
        '    return len(text) + len(joined)\n'
    )
    compacted = racing_driver.compact_source(sample)
    assert len(compacted.encode()) < len(sample.encode())
    assert ast.dump(_strip_docstrings(ast.parse(sample))) == ast.dump(_strip_docstrings(ast.parse(compacted)))
    env = {}
    exec(compile(compacted, '<test>', 'exec'), env)
    assert env['compute'](3) > 0

    # Verify package_changes still rejects modified protected helper modules even when compacted.
    wrapper = loop.runtime_code('racing')
    driver = racing_driver.baseline()
    strategy = seed('racing')
    filler = '# ' + ('a' * 200_000) + '\n'
    base_modules = {f'pad_{i}.py': filler for i in range(4)}
    base_code = racing_driver.snapshot(wrapper, driver, modules=base_modules)
    pre_budget = racing_validation.source_budget({'code': base_code, 'strategy': strategy})
    pad_needed = (1024 ** 2 - pre_budget['source_bytes']) - 2000
    modules = {**base_modules, 'pad_tail.py': '# ' + ('b' * (pad_needed - 3)) + '\n'}
    tight_code = racing_driver.snapshot(wrapper, driver, modules=modules)
    tight_blob = build('racing', strategy, tight_code)
    archive = tmp_path / 'tight.zip'
    archive.write_bytes(tight_blob)
    parent = {
        'bundle_sha256': racing_validation.sha(tight_blob),
        'archive': str(archive),
        'code': tight_code,
        'strategy': strategy,
        'id': 'tight',
    }
    plan = {'track': 'parkland', 'weather': 'dry', 'methods': ['brake_capacity'], 'parameters': [],
            'hypothesis': 'Verify protected helpers stay locked under compaction'}
    artifact = {'name': 'Compacted helper lock check', 'methods': {
        'brake_capacity': 'def brake_capacity(self):\n    pad = ' + repr('z' * 4000) + '\n    return 6.0'
    }}
    cand = racing_strategy.apply(parent, plan, artifact)
    cand_blob = build('racing', cand['strategy'], cand['code'])
    racing_validation.package_integrity(cand_blob)

    tampered_buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(cand_blob), 'r') as src_z, zipfile.ZipFile(tampered_buf, 'w') as dst_z:
        for info in src_z.infolist():
            data = b'# tampered helper\n' if info.filename == 'pad_0.py' else src_z.read(info.filename)
            dst_z.writestr(info.filename, data)
    with pytest.raises(ValueError, match='Protected package member changed: pad_0.py'):
        racing_strategy.package_changes(tight_blob, tampered_buf.getvalue(), parent, cand, plan, artifact)


@pytest.mark.parametrize('legacy_markerless', [False, True])
def test_exact_compact_parent_supports_scoped_method_and_weather_edits(tmp_path, monkeypatch, legacy_markerless):
    wrapper = racing_strategy.dispatcher(loop.runtime_code('racing'))
    driver = racing_driver.baseline()
    book = seed('racing')
    source = racing_driver.snapshot('#' + 'pad' * (100 * 1024) + '\n' + wrapper, driver)
    packaged_source = (racing_driver.snapshot(racing_driver.compact_source(wrapper), racing_driver.compact_source(driver))
                       if legacy_markerless else source)
    blob = build('racing', book, packaged_source)
    racing_validation.package_integrity(blob)
    digest = racing_validation.sha(blob)
    path = tmp_path / 'releases/by-sha256' / f'{digest}.zip'
    path.parent.mkdir(parents=True)
    path.write_bytes(blob)
    parent = racing_reference.restore_parent(tmp_path, digest)
    packaged_wrapper, packaged_driver = racing_driver.unpack(parent['code'])
    assert ('\n# COMP trusted condition policy\n' in packaged_wrapper) is not legacy_markerless
    method = racing_driver.methods(packaged_driver)['brake_capacity']
    assert method.col_offset == 1

    named_dir = tmp_path / 'releases' / 'reviewed'
    named_dir.mkdir()
    (named_dir / 'racing-v36.zip').write_bytes(blob)
    (named_dir / 'manifest.json').write_text(json.dumps({'game': 'racing', 'local_version': 36,
        'bundle_sha256': digest, 'draft_id': loop.digest(book, source), 'racing_source': source}))
    played_bundles = racing_reference.series.played_bundles
    monkeypatch.setattr(racing_reference.series, 'played_bundles',
                        lambda *args: played_bundles(*args, store=tmp_path / 'releases'))
    focus = {'match_id': 'fixture-match', 'seat': 0, 'status': 'succeeded', 'training': {
        'status': 'verified', 'game': 'racing', 'match_id': 'fixture-match', 'seat': 0,
        'version_id': 'v36', 'source_hash': digest}}
    _, named, binding = racing_reference.played_parent({}, focus)
    assert binding['bundle_sha256'] == digest
    assert named['code'] == (parent['code'] if legacy_markerless else source)

    plan = {'track': 'parkland', 'weather': 'dry', 'methods': ['brake_capacity'],
            'helpers': ['rsi_capacity'], 'hypothesis': 'Use a different brake capacity'}
    artifact = {'methods': {'brake_capacity': 'def brake_capacity(self):\n    return self.rsi_capacity()'},
                'helpers': {'rsi_capacity': 'def rsi_capacity(self):\n    return 5.5'}}
    candidate = racing_strategy.apply(parent, plan, artifact)
    report = racing_validation.functional(parent, candidate, {}, plan, artifact)
    assert report['ok'], report['report']

    plan = {'weather': 'wet', 'parameters': ['brake_gain'], 'hypothesis': 'Change wet brake gain'}
    artifact = {'parameters': {'brake_gain': 1.07}}
    candidate = racing_strategy.apply(parent, plan, artifact)
    assert racing_driver.unpack(candidate['code'])[0] == packaged_wrapper
    report = racing_validation.functional(parent, candidate, {}, plan, artifact)
    assert report['ok'], report['report']


def test_packager_generated_split_zip_recovers_and_preserves_archived_pace_module(tmp_path):
    wrapper = loop.runtime_code('racing')
    lines = racing_driver.baseline().splitlines(keepends=True)
    driver = next(node for node in ast.parse(''.join(lines)).body
                  if isinstance(node, ast.ClassDef) and node.name == 'Driver')
    lines[driver.end_lineno:driver.end_lineno] = ['\n    def open_road_speed(self):\n        return FIXTURE_SPEED\n']
    code = racing_driver.snapshot(wrapper, ''.join(lines), modules={'fixture_pace.py': 'FIXTURE_SPEED = 4.0\n'},
                                  pace_imports='from fixture_pace import FIXTURE_SPEED\n')
    blob = build('racing', seed('racing'), code)
    racing_validation.package_integrity(blob)
    digest = racing_validation.sha(blob)
    path = tmp_path / 'releases/by-sha256' / f'{digest}.zip'
    path.parent.mkdir(parents=True)
    path.write_bytes(blob)

    parent = racing_reference.restore_parent(tmp_path, digest)
    assert racing_validation.archive(parent) == blob
    plan = {'track': 'parkland', 'methods': ['brake_capacity'], 'hypothesis': 'Tune the main driver'}
    artifact = {'methods': {'brake_capacity': 'def brake_capacity(self):\n    return 5.5'}}
    candidate = racing_strategy.apply(parent, plan, artifact)
    child = build('racing', candidate['strategy'], candidate['code'])
    report = racing_validation.functional(parent, candidate, {}, plan, artifact, candidate_blob=child)
    assert report['ok'], report['report']
    with zipfile.ZipFile(io.BytesIO(blob)) as before, zipfile.ZipFile(io.BytesIO(child)) as after:
        assert before.read('formula_pace.py') == after.read('formula_pace.py')
        tampered = io.BytesIO()
        with zipfile.ZipFile(tampered, 'w') as altered:
            for entry in after.infolist():
                data = after.read(entry)
                altered.writestr(entry, data + b'# changed\n' if entry.filename == 'formula_pace.py' else data)
    with pytest.raises(ValueError, match='Protected package member changed: formula_pace.py'):
        racing_strategy.package_changes(blob, tampered.getvalue(), parent, candidate, plan, artifact)


def test_extra_weights_round_trip_through_restore_and_candidate_build(tmp_path):
    """Fix #2 supporting check: extra weights/*.npz arrays survive restore_parent and apply/build."""
    strategy = seed('racing')
    code = racing_driver.snapshot(loop.runtime_code('racing'), racing_driver.baseline())
    base_blob = build('racing', strategy, code)
    npz_buf = io.BytesIO()
    np.savez(npz_buf, line=np.array([1.0, 2.0], dtype=np.float32))
    extra_path = 'weights/parkland/custom_ref.npz'
    extra_bytes = npz_buf.getvalue()

    augmented_buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(base_blob), 'r') as src_z, zipfile.ZipFile(augmented_buf, 'w') as dst_z:
        for info in src_z.infolist():
            dst_z.writestr(info, src_z.read(info.filename))
        dst_z.writestr(extra_path, extra_bytes)
    parent_blob = augmented_buf.getvalue()
    parent_sha = racing_validation.sha(parent_blob)
    parent_zip = tmp_path / 'experiments/racing/trial/parent.zip'
    parent_zip.parent.mkdir(parents=True)
    parent_zip.write_bytes(parent_blob)

    parent = racing_reference.restore_parent(tmp_path, parent_sha)
    assert racing_driver.package_extra_weights(parent['code']) == {extra_path: extra_bytes}

    plan = {'track': 'parkland', 'weather': 'dry', 'methods': ['brake_capacity'], 'parameters': [],
            'hypothesis': 'Preserve custom NPZ assets'}
    artifact = {'name': 'Keep custom weights', 'methods': {
        'brake_capacity': 'def brake_capacity(self):\n    return 5.5'
    }}
    cand = racing_strategy.apply(parent, plan, artifact)
    cand_blob = build('racing', cand['strategy'], cand['code'])
    racing_validation.package_integrity(cand_blob)
    racing_strategy.package_changes(parent_blob, cand_blob, parent, cand, plan, artifact)
    with zipfile.ZipFile(io.BytesIO(cand_blob)) as zf:
        assert zf.read(extra_path) == extra_bytes
    assert extra_path not in racing_assets.bundled_files()


def test_duplicate_or_empty_strategy_name_is_auto_deduplicated(tmp_path):
    """Fix #3: Empty, whitespace, or parent-colliding names get deterministic unique suffixes."""
    parent_strategy = {**seed('racing'), 'name': 'Parkland Pace Baseline'}
    code = racing_driver.snapshot(loop.runtime_code('racing'), racing_driver.baseline())
    parent_blob = build('racing', parent_strategy, code)
    archive = tmp_path / 'parent.zip'
    archive.write_bytes(parent_blob)
    parent = {
        'bundle_sha256': racing_validation.sha(parent_blob),
        'archive': str(archive),
        'code': code,
        'strategy': parent_strategy,
        'id': 'parent',
    }
    plan = {'track': 'parkland', 'weather': 'dry', 'methods': ['brake_capacity'], 'parameters': [],
            'hypothesis': 'Adjust brake capacity safely'}
    for supplied in ('', '   ', 'Parkland Pace Baseline', 'parkland pace baseline'):
        artifact = {'name': supplied, 'methods': {
            'brake_capacity': 'def brake_capacity(self):\n    return 6.2'
        }}
        cand = racing_strategy.apply(parent, plan, artifact)
        new_name = cand['strategy']['name']
        assert new_name
        assert len(new_name) <= 48
        assert new_name.casefold() != parent_strategy['name'].casefold()
        if supplied.strip():
            assert new_name.startswith('Parkland Pace Baseline-'[:23]) or new_name.lower().startswith('parkland pace baseline-')
        cand_blob = build('racing', cand['strategy'], cand['code'])
        racing_strategy.package_changes(parent_blob, cand_blob, parent, cand, plan, artifact)


def test_execution_played_archive_falls_back_to_experiments(tmp_path):
    """Execution replay discovers an exact-SHA ZIP in experiments/racing when releases/ is empty."""
    blob = build('racing', seed('racing'), loop.runtime_code('racing'))
    digest = racing_validation.sha(blob)
    exp_zip = tmp_path / 'experiments/racing/dec04/played.zip'
    exp_zip.parent.mkdir(parents=True)
    exp_zip.write_bytes(blob)

    focus = {'match_id': '11111111-1111-4111-8111-111111111111', 'seat': 0,
             'training': {'status': 'verified', 'source_hash': digest}}
    matched_path, meta = racing_execution._played_archive({}, focus, tmp_path)
    assert matched_path == exp_zip.resolve()
    assert meta == {'bundle_sha256': digest}

    missing_focus = {'match_id': focus['match_id'], 'seat': 0,
                     'training': {'status': 'verified', 'source_hash': '0' * 64}}
    with pytest.raises(ValueError, match='No unique immutable archive'):
        racing_execution._played_archive({}, missing_focus, tmp_path)


def test_diagnosis_context_aliases_source_catalog_execution_audit_and_four_lookups(tmp_path, monkeypatch):
    """Diagnosis exposes current_race_reference aliases, index:source:1, execution_audit, and 4 lookups."""
    monkeypatch.setattr(release, 'STORE', tmp_path / 'releases')
    match_id = '22222222-2222-4222-8222-222222222222'
    trace_sha = 'a' * 64
    audit_path = tmp_path / 'awareness/racing-execution' / f'{match_id}-auto.json'
    audit_path.parent.mkdir(parents=True)
    audit_path.write_text(json.dumps({
        'schema': racing_execution.SCHEMA,
        'match_id': match_id,
        'seat': 0,
        'trace_sha256': trace_sha,
        'status': 'verified_replay',
        'calls': 1253,
        'first_wet_race_elapsed_s': None,
        'phases': {'race': {'calls': 1253}},
        'sectors': [{'phase': 'race', 'station_m': [0, 250], 'calls': 300}],
    }))

    code = racing_driver.snapshot(loop.runtime_code('racing'), racing_driver.baseline())
    parent = {'bundle_sha256': 'b' * 64, 'id': 'parent', 'code': code, 'strategy': seed('racing')}
    focus = {
        'match_id': match_id, 'seat': 0, 'status': 'succeeded',
        'training': {'status': 'verified', 'match_id': match_id, 'seat': 0, 'sha256': trace_sha},
        'public_analysis': {'status': 'verified', 'match_id': match_id, 'our_seat': 0,
                            'track': {'id': 'highland'},
                            'weather_by_phase': {'race': {'peak_wetness': 0.25}},
                            'our_result': {'race_status': 'retired', 'completed_laps': 0,
                                           'retirements': [{'phase': 'race', 'reason': 'stalled', 'tick': 100}]}},
    }
    required, optional, lookup = racing_experiment.diagnosis_context({}, focus, parent)
    assert required['current_race_reference'] == f'race:{match_id}'
    assert lookup['current_race_reference'] is lookup[f'race:{match_id}']
    assert lookup['current_race_reference:fields'] is lookup[f'race:{match_id}:fields']
    assert 'current_race:execution_audit' in lookup
    assert any(sec == 'current_race_detail' and ref == 'execution_audit' for sec, ref, _ in optional)
    assert any(sec == 'source_catalog' and ref == 'index:source:1' for sec, ref, _ in optional)

    cfg = SimpleNamespace(omlx_url='http://fixture.invalid/v1', omlx_model='fixture', omlx_key='',
                          llm_provider='omlx', racing_prompt_byte_limit=24_000)
    replies = [
        {'decision': 'inspect', 'references': ['index:official:1']},
        {'decision': 'inspect', 'references': ['current_race_reference:fields']},
        {'decision': 'inspect', 'references': ['index:source:1']},
        {'decision': 'inspect', 'references': ['source:brake_capacity']},
        {'decision': 'no_change', 'reason': 'All 4 lookups succeeded before finalizing.'},
    ]
    with patch.object(racing_experiment, 'chat_json', side_effect=replies) as provider:
        result = racing_experiment._propose_plan(cfg, {}, focus, parent)
    assert result['decision'] == 'no_change'
    assert provider.call_count == 5
    first_packet = json.loads(provider.call_args_list[0].args[2][-1]['content'])
    assert first_packet['context_lookups_remaining'] == 4


def test_lazy_load_main_dispatcher_passes_gate_and_condition_policy(tmp_path):
    """Support v110-style lazy _load_main(track) dispatchers in gate_racing and condition_policy."""
    strategy = seed('racing')
    wrapper = loop.runtime_code('racing')
    adapted = racing_strategy.dispatcher(wrapper)
    assert len(adapted.encode()) - len(wrapper.encode()) < 1800

    lengths = {
        track: float(json.loads((ROOT / f'racing/assets/grid/{track}.json').read_text())['observation']['track_length_m'])
        for track in ('parkland', 'highland', 'crossover')
    }
    lazy_wrapper = wrapper.replace(
        '    for track in _TRACKS:\n'
        '        folder = _weights_dir / "weights" / track\n'
        '        data = drv.load_plan(folder)\n'
        '        _apply(data["control"], track)\n'
        '        mechanics = drv.load_mechanics(folder, data["plan"]["L"])\n'
        '        _drivers[track] = drv.Driver(data["plan"], data["control"], mechanics)\n',
        '\n\n_TRACK_LENGTHS = ' + repr(lengths) + '\n\n\n'
        'def _load_main(track):\n'
        '    if track in _drivers:\n'
        '        return _drivers[track]\n'
        '    folder = _weights_dir / "weights" / track\n'
        '    data = drv.load_plan(folder)\n'
        '    _apply(data["control"], track)\n'
        '    mechanics = drv.load_mechanics(folder, data["plan"]["L"])\n'
        '    _drivers[track] = drv.Driver(data["plan"], data["control"], mechanics)\n'
        '    return _drivers[track]\n',
    ).replace(
        'abs(_drivers[name].length - length)',
        'abs(_TRACK_LENGTHS[name] - length)',
    ).replace(
        '_driver = _drivers[track]',
        '_driver = _load_main(track)',
    )
    assert '_load_main' in lazy_wrapper

    base_code = racing_driver.snapshot(lazy_wrapper, racing_driver.baseline())
    parent_blob = build('racing', strategy, base_code)
    archive = tmp_path / 'lazy-parent.zip'
    archive.write_bytes(parent_blob)
    parent = {
        'bundle_sha256': racing_validation.sha(parent_blob),
        'archive': str(archive),
        'code': base_code,
        'strategy': strategy,
        'id': 'lazy-parent',
    }
    plan = {'track': 'parkland', 'weather': 'dry', 'methods': ['brake_capacity'], 'parameters': [],
            'hypothesis': 'Verify lazy _load_main compatibility'}
    artifact = {'name': 'Lazy loader scoped test', 'methods': {
        'brake_capacity': 'def brake_capacity(self):\n    return 6.1'
    }}
    cand = racing_strategy.apply(parent, plan, artifact)
    cand_blob = build('racing', cand['strategy'], cand['code'])
    racing_validation.package_integrity(cand_blob)

    for folder_name, blob in (('parent', parent_blob), ('candidate', cand_blob)):
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            zf.extractall(tmp_path / folder_name)

    smoke = gate_racing.run(tmp_path / 'candidate')
    assert len(smoke) == 6
    assert all(row['ok'] for row in smoke), smoke

    # Tick-1 act() loads parkland lazily AND applies _rsi_* attributes on tick 1 without double instantiation.
    agent = gate_racing.load(tmp_path / 'candidate')
    fixture = json.loads((ROOT / 'racing/assets/grid/parkland.json').read_text())
    agent.init({'contract_id': fixture['metadata']['rules_version'], 'seat': 0, 'role': 0, 'seed': 1,
                'weights_dir': str(tmp_path / 'candidate')})
    assert agent._drivers == {}
    calls = 0
    orig_load = agent._load_main

    def counted_load(track):
        nonlocal calls
        calls += 1
        return orig_load(track)

    agent._load_main = counted_load
    obs = json.loads(json.dumps(fixture['observation']))
    obs['phase'] = 'race'
    obs['phase_tick'] = 10
    obs['weather'].update(track_wetness=0.0, condition='dry')
    obs['rivals'] = []
    agent.act(obs)
    assert calls == 1
    drv = agent._drivers['parkland']
    assert drv._rsi_track == 'parkland'
    assert drv._rsi_weather_profile == 'dry'
    assert drv._rsi_launch is True

    matrix = gate_racing.experiment_checks(
        tmp_path / 'candidate',
        tmp_path / 'parent',
        ROOT / 'racing/assets/grid',
        {'track': 'parkland', 'weather': 'dry', 'launch': False},
    )
    assert len(matrix) == 36
    assert all(row['ok'] for row in matrix), [row for row in matrix if not row['ok']]
