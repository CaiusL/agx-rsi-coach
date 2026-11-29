"""Evaluate the latest verified Racing result in a local review workspace."""

import hashlib
import io
import json
from zipfile import ZipFile

from coach import continuous, racing_experiment, racing_reference, series, training

_DESIGN_FIELDS = {
    'front_wing': ('aero', 'front_wing'),
    'rear_wing': ('aero', 'rear_wing'),
    'fuel_load_kg': ('power_unit', 'fuel_load_kg'),
    'ballast_kg': ('mass', 'ballast_kg'),
    'gear_ratios': ('gearbox', 'ratios'),
    'brake_bias_front_pct': ('brakes', 'bias_front_pct'),
    'ers_harvest_level': ('power_unit', 'ers_harvest_level'),
    'radiator_opening': ('cooling', 'radiator_opening'),
    'start_compound': ('tyres', 'start_compound'),
    'pressure_front_psi': ('tyres', 'pressure_front_psi'),
    'pressure_rear_psi': ('tyres', 'pressure_rear_psi'),
}


def _archived_parent(store, digest):
    from coach import bundle, loop, racing_driver, racing_validation

    with_hash = store / 'releases/by-sha256' / f'{digest}.zip'
    for path in (with_hash, *sorted((store / 'experiments/racing').rglob('*.zip'))):
        if not path.is_file():
            continue
        with path.open('rb') as handle:
            if hashlib.file_digest(handle, 'sha256').hexdigest() == digest:
                break
    else:
        raise training.EvidenceUnavailable('Waiting for the exact ZIP of the latest verified Racing replay.')
    path = path.resolve()
    blob = racing_validation.archive({'archive': path, 'bundle_sha256': digest})
    racing_validation.package_integrity(blob)
    with ZipFile(io.BytesIO(blob)) as played:
        book = series.archive_book(played)
        modules = {name: played.read(name).decode() for name in played.namelist()
                   if name.endswith('.py') and name not in ('agent.py', 'formula_driver.py', 'strategy.py')}
        code = racing_driver.snapshot(played.read('agent.py').decode(), played.read('formula_driver.py').decode(),
                                      modules=modules)
        design = json.loads(played.read('design.json'))
        with ZipFile(io.BytesIO(bundle.build('racing', book, code))) as rebuilt:
            reconstructed = json.loads(rebuilt.read('design.json'))['design']
        # Some externally packaged trials changed the sealed car independently of strategy.py.
        for key, (section, field) in _DESIGN_FIELDS.items():
            actual = design['design'][section][field]
            if actual != reconstructed[section][field]:
                book[key] = actual
        with ZipFile(io.BytesIO(bundle.build('racing', book, code))) as rebuilt:
            protected = set(played.namelist()) - {'strategy.py', 'design.json'}
            if (set(played.namelist()) != set(rebuilt.namelist())
                    or any(played.read(name) != rebuilt.read(name) for name in protected)
                    or design != json.loads(rebuilt.read('design.json'))):
                raise training.EvidenceUnavailable('The Racing ZIP was found, but its editable parent could not be reconstructed.')
    return {'id': digest, 'source_id': loop.digest(book, code), 'strategy': book, 'code': code,
            'archive': str(path), 'bundle_sha256': digest}


def evaluate(cfg, state, focus, store, folder, check_enabled, *, replan_basis=None):
    identity = series.played_identity('racing', focus)
    if not identity or focus.get('status') != 'succeeded' or not racing_reference._public(focus):
        raise training.EvidenceUnavailable('Waiting for a completed Racing result with a verified own-seat replay.')
    trace = focus['training']
    try:
        raw, _ = training.paths('racing', focus['match_id'], focus['seat'])
        stat = raw.stat()
    except FileNotFoundError as exc:
        raise training.EvidenceUnavailable('Waiting for the retained Racing replay file.') from exc
    if (trace.get('file_size'), trace.get('file_mtime_ns')) != (stat.st_size, stat.st_mtime_ns):
        raise training.EvidenceUnavailable('Racing replay file changed. Waiting for verified evidence.')
    focus, parent, binding = racing_reference.played_parent(state, focus)
    if not parent:
        parent = _archived_parent(store, identity['bundle_sha256'])
        binding = {**identity, 'match_id': focus['match_id'], 'draft_id': parent['id'], 'source_id': parent['source_id']}
    check_enabled()

    history = store / 'racing-local-rsi/history.json'
    previous = continuous.read(history)
    research = racing_experiment.data(state)
    research['champion'] = parent  # This copy compares against the played package.
    if row := racing_experiment.official_record(focus, parent, binding):
        research['official'][focus['match_id']] = row
    experiments = research['experiments']
    original = set(experiments)
    experiments.update(previous.get('experiments') or {})
    research['plan_attempts'] = previous.get('plan_attempts') or {}
    state.pop('improvement_plan', None)
    if plan := previous.get('plan'):
        state['improvement_plan'] = plan

    grants = dict(previous.get('replan_grants') or {})
    key = racing_experiment.basis(cfg, state, focus, parent)
    if key in grants:
        state['_local_racing_replan_basis'] = key

    def persist():
        continuous.write(history, {'plan': state.get('improvement_plan'), 'plan_attempts': research['plan_attempts'],
                                    'experiments': {key: value for key, value in experiments.items() if key not in original},
                                    'replan_grants': grants})

    before = racing_experiment.local_research_status(cfg, state, focus, parent)
    if replan_basis == key and before['can_replan'] and key not in grants:
        check_enabled()
        grants[key] = {'at': racing_experiment.now(), 'match_id': focus['match_id'],
                       'parent_sha256': parent['bundle_sha256'], 'extra_plans': 1}
        state['_local_racing_replan_basis'] = key
        persist()

    verdict = {'match_id': focus['match_id'], 'parent_sha256': parent['bundle_sha256'],
               'version_id': identity['version_id']}

    def disposition(reason):
        details = racing_experiment.local_research_status(cfg, state, focus, parent)
        if details['wait_state'] == 'authorship_exhausted':
            reason = (f"Authorship allowance exhausted: {details['plans_used']}/{details['plan_limit']} plans, "
                      f"{details['authorship_failures']} rejected implementations; no functional report. "
                      + ('One bounded local replan is available.' if details['can_replan']
                         else 'Local replan already used; waiting for changed evidence or authoring contract.'))
        elif details['wait_state'] == 'research_budget_exhausted':
            reason = f"Research allowance exhausted: {details['plans_used']}/{details['plan_limit']} plans. " + reason
        return {**verdict, **details, 'reason': reason}

    try:
        racing_experiment.improve(cfg, state, None, request_id=folder.name, local_review=folder)
    except training.EvidenceUnavailable as exc:
        result = disposition(str(exc))
        result['more_work'] = False
        if result['wait_state'] == 'working':
            result['wait_state'] = 'waiting_evidence'
        stage = 'no_change' if result['wait_state'] == 'waiting_no_change' else 'need_evidence'
        return stage, result
    finally:
        persist()
    result = state['manual_result']
    verdict = disposition(result['reason'])
    if (folder / 'candidate.zip').is_file():
        candidate = continuous.read(folder / 'candidate.json')
        return 'review_ready', {**verdict,
                                'candidate_name': candidate['strategy']['name'],
                                'bundle_sha256': hashlib.sha256((folder / 'candidate.zip').read_bytes()).hexdigest()}
    return 'no_candidate', verdict
