"""Routine FPS generation and preflight for the admitted runtime."""

import copy
from datetime import datetime, timezone
import hashlib
import json
import time
from pathlib import Path

from coach import (fps_contribution, fps_ct_hold_baseline, fps_match_data, fps_match_situation, fps_peek_preaim_baseline, fps_plan, fps_plan_guidance,
                   fps_top_frag, outcomes, series, source_file, training, validation_policy)
from coach.omlx import OmlxError, OmlxTransportError
from coach.prompts import fps_measured_messages, fps_plan_messages

STAGE = 'fps_plan_experiment'
SCHEMA = 5
# Legacy session status read during upgrade.
WIN_HOLD = 'held_after_win'
RUNTIME_HOLD = 'held_for_manual_runtime'
EVIDENCE_HOLD = 'awaiting_played_evidence'
DEFERRED = {'no_change', 'manual_review', 'need_evidence', 'duplicate', 'rejected'}


def winning_match(state, focus=None):
    """Return the latest deciding match if it was a win."""
    slot = state.get('B' if state.get('phase') == 'play_B' else 'A') or {}
    latest = next((row for row in reversed(state.get('match_outcomes') or [])
                   if row.get('outcome') in ('win', 'loss')), {})
    for row in (slot.get('last') or {}, focus or {}):
        if (row.get('match_id') and outcomes.outcome('fps', row) in ('win', 'loss')
                and outcomes._time(row) >= outcomes._time(latest)):
            latest = row
    if outcomes.outcome('fps', latest) == 'win':
        return latest


def hosted_context(state, focus, reference):
    """Only a verified, healthy own-seat export can identify a played plan."""
    from coach import fps_live_budget

    trace = focus.get('training') or {}
    if focus.get('status') == 'failed':
        return {'status': 'match_failed', 'match_id': focus.get('match_id'),
                'fault': focus.get('reason') or focus.get('error') or 'unknown'}
    path = fps_live_budget._verified_release_trace(focus)
    if path is None:
        return {'status': 'unverified', 'match_id': focus.get('match_id')}
    try:
        verified = training.summarize(path, 'fps', focus['match_id'], focus['seat'])
    except (OSError, ValueError, TypeError, KeyError):
        return {'status': 'invalid_export', 'match_id': focus.get('match_id')}
    if verified['sha256'] != trace.get('sha256'):
        return {'status': 'invalid_export', 'match_id': focus.get('match_id')}
    identity = {key: verified.get(key) for key in
                ('match_id', 'seat', 'version_id', 'source_hash', 'rules_version', 'sha256')}
    counts = verified['counts']
    faults = {key: counts.get(key, 0) for key in ('fault_calls', 'empty_active_actions')}
    if any(faults.values()):
        return {'status': 'faulted_export', **identity, **faults,
                'first_fault': verified['examples'].get('recorded_fault')}
    provenance = reference.identity['reference']
    releases = [{'version_id': provenance['agx_version_id'],
                 'bundle_sha256': provenance['bundle_sha256'],
                 'name': reference.book.get('name')}]
    releases += state.get('release_identities') or []
    selected = next((row for row in releases if identity['version_id'] and identity['source_hash']
                     and row.get('version_id') == identity['version_id']
                     and row.get('bundle_sha256') == identity['source_hash']), None)
    if selected is None:
        return {'status': 'unattributed_export', **identity}
    return {'status': 'verified_runtime_observation', **identity,
            'played_name': selected.get('name'), 'played_draft_id': selected.get('draft_id'),
            'calls': verified['calls'], 'behavior': verified['behavior'],
            'round_wins': (verified.get('outcome') or {}).get('round_wins'), **faults}


def is_plan(snapshot):
    return 'fps_plan' in snapshot or snapshot.get('validation_stage') == STAGE


def shared_agent_id(state):
    return (state.get('A') or {}).get('agent_id') or (state.get('B') or {}).get('agent_id')


def runtime_mismatch_reason(hosted, pin):
    """Explain a healthy but unattributed replay against the current local pin."""
    status = hosted.get('trace_status', hosted.get('status'))
    played = hosted.get('version_id')
    pinned = pin.get('agx_version_id')
    source_hash = hosted.get('source_hash')
    if (status == 'unattributed_export' and played and pinned and source_hash
            and (played, source_hash) != (pinned, pin.get('bundle_sha256'))):
        return (f"The verified match played FPS version {played[:8]}. The local tactical runtime is pinned "
                f"to {pinned[:8]}. Review the played ZIP and explicitly pin its qualified release.")
    return None


def previous_match_reason(focus, pin):
    played_at = outcomes._time(focus)
    first_round = outcomes._time({'created_at': pin.get('target_round_at')})
    if float('-inf') < played_at < first_round:
        version = pin['agx_version_id'][:8]
        return (f"Waiting for the first verified match on pinned FPS version {version}. "
                "The latest completed match predates its activation round.")
    return None


def _selected_plan(state, reference_sha=None):
    """Use the reviewed working plan, then the currently played plan."""
    slot = state.get('B' if state.get('phase') == 'play_B' else 'A') or {}
    for plan in (state.get('next_draft') or {}, state.get('draft') or {}, slot):
        if not is_plan(plan) or (plan is not slot and plan.get('ready') is not True):
            continue
        if reference_sha is None or (plan.get('fps_plan') or {}).get('reference', {}).get('bundle_sha256') == reference_sha:
            return plan
    return {}


def planning_context(cfg, state):
    slot = state['B' if state.get('phase') == 'play_B' else 'A']
    focus = slot.get('last') or {}
    trace = focus.get('training') or {}
    files = ('fps_plan.py', 'fps_plan_evidence.py', 'fps_plan_workflow.py', 'fps_plan_guidance.py',
             'fps_match_data.py', 'fps_match_situation.py', 'fps_top_frag.py', 'prompts.py')
    policy = hashlib.sha256(b''.join(source_file(name).read_bytes() for name in files)).hexdigest()
    selected = _selected_plan(state).get('fps_plan') or {}
    top_frag = fps_top_frag.planning_evidence(focus)
    replay = hashlib.sha256(json.dumps(top_frag, sort_keys=True).encode()).hexdigest() if top_frag else None
    situation = fps_match_situation.evidence(focus)
    situation_key = hashlib.sha256(json.dumps(situation, sort_keys=True).encode()).hexdigest()
    try:
        pin = fps_plan.protected_runtime_pin(shared_agent_id(state))
    except (OSError, ValueError):
        pin = 'invalid_runtime_pin'
    reference_sha = pin.get('bundle_sha256') if isinstance(pin, dict) else None
    return [SCHEMA, focus.get('match_id'), trace.get('sha256'), selected.get('bundle_sha256'),
            getattr(cfg, 'llm_provider', None), getattr(cfg, 'omlx_model', None), policy, replay, situation_key,
            fps_peek_preaim_baseline.identity(), fps_ct_hold_baseline.identity(reference_sha), pin,
            outcomes.outcome('fps', focus)]


def _played_plan(state, focus, reference, hosted):
    if hosted['status'] != 'verified_runtime_observation':
        return None
    if hosted['source_hash'] == reference.identity['bundle_sha256']:
        return reference.book, reference.bundle
    for path, _ in series.played_bundles(state, 'fps', focus):
        try:
            archive = path.read_bytes()
            identity = fps_plan.verify(archive, digest=hosted['source_hash'])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if identity['protected_sha256'] == reference.identity['protected_sha256']:
            return fps_plan.read_book(archive), archive
    return None


def _guided_target(raw, review):
    if not isinstance(raw, dict):
        raise ValueError('Return one JSON object with a tactical change or a review decision')
    if raw.get('map_id') != review['map_id']:
        raise ValueError(f"Use the verified map_id {review['map_id']}")
    cited = raw.get('evidence_rounds')
    if (not isinstance(cited, list) or not 2 <= len(cited) <= 3
            or any(type(n) is not int for n in cited) or len(cited) != len(set(cited))):
        raise ValueError('Cite two or three distinct verified round numbers')
    fields = raw.keys() & fps_plan_guidance.PLAN_SIGNALS.keys()
    if not fields:
        raise ValueError('Choose an evidenced tactical field')
    rounds = {row['round']: row for row in review['own_live_rounds']}
    expected_side = fps_plan_guidance.PLAN_SIGNALS[next(iter(fields))][0]
    if any(rounds.get(n, {}).get('side') != expected_side for n in cited):
        raise ValueError(f'Cite recorded rounds from the {expected_side} side of the proposed change')
    for lever in fields:
        if sum(fps_plan_guidance.supports(lever, rounds[n]) for n in cited) < 2:
            raise ValueError(f'Cite at least two rounds supporting {lever}')
    if not all(isinstance(raw.get(key), str) and raw[key].strip() for key in ('name', 'thesis')):
        raise ValueError('Name the experiment and put the expected result and falsifier in thesis')
    return cited


def _target(schema, base, candidate):
    if not fps_plan.is_map_schema(schema):
        return {'lever': fps_plan.changed_lever(base, candidate)}
    map_id, fields = fps_plan.changed_map_fields(base, candidate)
    target = {'map_id': map_id, 'lever': fields[0]}
    if schema == fps_plan.TACTICAL_SCHEMA:
        target.update(fields=list(fields), level='L1' if len(fields) == 1 else 'L2')
    return target


def _decision_text(raw, key):
    text = raw.get(key)
    if not isinstance(text, str) or not 0 < len(text.strip()) <= 500:
        raise ValueError(f'Provide a concrete {key} of up to 500 characters')
    return text.strip()


def contribution(focus):
    evidence = fps_contribution.benchmark(focus)
    if evidence['status'] != 'verified':
        return evidence
    public = focus['public_analysis']
    seat = focus['seat']
    peers = [row for row in public['players'] if row['seat'] // 5 == seat // 5]
    own = next(row for row in peers if row['seat'] == seat)
    evidence.update({field: own[field] for field in
                     ('hp_damage', 'opening_kills', 'opening_deaths', 'deaths_without_firing')
                     if field in own})
    evidence['team_leading_damage'] = (type(own.get('hp_damage')) is int and own['hp_damage'] > 0
        and all(type(row.get('hp_damage')) is int and own['hp_damage'] >= row['hp_damage'] for row in peers))
    evidence['team_leading_kills'] = own['kills'] > 0 and all(own['kills'] >= row['kills'] for row in peers)
    return evidence


def _reviewed_baseline(reference, metadata):
    if metadata.get('schema') == 1:
        return reference.book, reference.bundle
    baseline = metadata.get('baseline')
    if not isinstance(baseline, dict) or baseline.keys() != {'book', 'bundle_sha256', 'plan_sha256'}:
        raise ValueError('FPS plan lacks the reviewed tactical baseline')
    book = baseline['book']
    archive = fps_plan.build(book, source=reference.members['agent.py'])
    identity = fps_plan.verify(archive, book=book, digest=baseline['bundle_sha256'])
    if (identity['bundle_sha256'] != baseline['bundle_sha256']
            or identity['plan_sha256'] != baseline['plan_sha256']):
        raise ValueError('FPS tactical baseline changed since review')
    return book, archive


def scope(snapshot, archive=None):
    """Join the saved book, source, receipt and actual candidate ZIP."""
    book = snapshot['strategy']
    metadata = snapshot.get('fps_plan') or {}
    schema = metadata.get('schema')
    reference = fps_plan.plan_reference(schema=schema)
    base_book, _ = _reviewed_baseline(reference, metadata)
    target = _target(schema, base_book, book)
    if metadata.get('lever') != target['lever']:
        raise ValueError('FPS plan contract or effective lever differs from the selected draft')
    if snapshot.get('code') != reference.members['agent.py'].decode():
        raise ValueError('Selected FPS plan changed its protected agent.py')
    if archive is None:
        files = snapshot.get('release_files') or {}
        if files.get('bundle_sha256') != metadata.get('bundle_sha256') or not files.get('archive'):
            raise ValueError('Selected FPS plan has no matching reviewed archive')
        archive = Path(files['archive']).read_bytes()
    identity = fps_plan.verify(archive, book=book, digest=metadata.get('bundle_sha256'))
    expected = {**identity, **target}
    if schema != 1:
        expected['baseline'] = metadata['baseline']
    if identity['schema'] != schema or metadata != expected:
        raise ValueError('Selected FPS plan package or reference identity changed')
    return archive, identity


def assess(snapshot, focus, *, archive=None, study=None):
    from coach import fps_engine_maps, fps_live_budget, fps_obstruction_trial, fps_plan_evidence, loop

    archive, identity = scope(snapshot, archive)
    book, code = snapshot['strategy'], snapshot['code']
    passed, gate_report = loop.validate_candidate(
        'fps', code, book, archive=archive, preserve_peek=True, plan_only=True, study=study)
    report = ['PASS fps_plan_scope: ' + json.dumps(identity, sort_keys=True), gate_report]
    if not passed:
        return False, '\n'.join(report), {}
    records = fps_engine_maps.maps()
    passed, runtime_report = fps_live_budget.release_check(archive, focus, records)
    report.append(runtime_report)
    if not passed:
        return False, '\n'.join(report), {}
    preserved = fps_obstruction_trial.plan_preservation(archive, loop.STATE / 'fps-plan-preservation')
    route_counts = {name: {'cases': len(result['cases']),
                           'baseline_completed': result['baseline']['arrivals'],
                           'candidate_completed': result['candidate']['arrivals']}
                    for name, result in preserved['routes'].items()}
    preservation_detail = {'identity': preserved['identity'], 'routes': route_counts}
    if not preserved['ok']:
        failure = {'routes': [name for name, result in preserved['routes'].items() if not result['ok']],
                   'obstruction_challenges': [row['scenario'] for row in preserved['obstruction_challenges']['scenarios']
                                              if not row['ok']]}
        report.append('FAIL fps_plan_preservation: ' + json.dumps({**preservation_detail, 'failed': failure},
                                                                 sort_keys=True))
        return False, '\n'.join(report), {'preservation': preserved, 'reason': json.dumps(failure)}
    report.append('PASS fps_plan_preservation: ' + json.dumps(preservation_detail, sort_keys=True))
    reference = fps_plan.plan_reference(schema=identity['schema'])
    base_book, baseline_archive = _reviewed_baseline(reference, snapshot['fps_plan'])
    report.append('NOTE fps_reference_qualification: ' + json.dumps(reference.qualification, sort_keys=True))
    metadata = snapshot['fps_plan']
    kwargs = {'fields': metadata['fields']} if 'fields' in metadata else {}
    tactical = fps_plan_evidence.evaluate(baseline_archive, archive, lever=metadata['lever'], records=records, **kwargs)
    if metadata.get('level') == 'L2':
        map_id = metadata['map_id']
        values = fps_plan.map_fields(book, map_id)
        tactical['constituents'] = {}
        for field in metadata['fields']:
            constituent = fps_plan.apply_proposal(base_book, {'map_id': map_id, field: values[field]})
            tactical['constituents'][field] = fps_plan_evidence.evaluate(
                baseline_archive, fps_plan.build(constituent), lever=field, fields=[field], records=records)
        if any(row.get('status') != 'measured' or row.get('errors') for row in tactical['constituents'].values()):
            tactical.update(ok=False, reason='A constituent could not be measured on the same incumbent.')
    passed = tactical['ok'] and (validation_policy.experimental('fps') or bool(tactical['gain']))
    verdict = {key: tactical.get(key) for key in ('lever', 'gain', 'reason', 'identity', 'summary')}
    report.append(('PASS' if passed else 'FAIL') + ' fps_plan_tactics: ' + json.dumps(verdict, sort_keys=True))
    return passed, '\n'.join(report), {**tactical, 'preservation': preserved}


def research_measured(cfg, state, focus, measured, map_id, *, selection='llm'):
    """Select one evaluator-measured candidate and re-assess its exact ZIP.

    Local-only: requires the operator's local RSI opt-in and a verified inactive
    study release, never writes a publication receipt, and never uploads.
    """
    from coach import loop, upload_control

    if not upload_control.local_rsi_enabled('fps'):
        raise ValueError('Local FPS RSI has not been enabled.')
    reference = fps_plan.active_reference(shared_agent_id(state))
    fps_plan.require_study_reference(reference, measured['source_hash'])
    schema = reference.identity['schema']
    if not fps_plan.is_map_schema(schema) or map_id not in reference.book['map_profiles']:
        raise ValueError('Measured research requires an approved public map_id')
    rows = measured['candidates']
    safe = [row for row in rows if row['safe'] and row['map_id'] == map_id]
    table = {'map_id': map_id, 'baseline': reference.book['map_profiles'][map_id],
             'candidates': [{key: row[key] for key in
                             ('id', 'map_id', 'lever', 'fields', 'value', 'safe', 'measured')}
                            for row in rows if row['map_id'] == map_id]}
    evidence_sha = hashlib.sha256(json.dumps(table, sort_keys=True).encode()).hexdigest()
    attempts = [{key: row[key] for key in
                 ('lever', 'fields', 'value', 'accepted', 'selection', 'gain', 'result', 'measured')
                 if key in row} for row in (state.get('fps_plan_attempts') or [])[-6:]]
    cost = {'selection_calls': 0, 'prompt_bytes': 0, 'response_bytes': 0, 'selection_seconds': 0.0}
    feedback = None
    choice = None
    experiment = None
    for _ in range(2):
        if selection == 'greedy':
            choice = safe[0]['id'] if safe else None
            break
        messages = fps_measured_messages(map_id, table['baseline'], table['candidates'], attempts,
                                         reference.qualification, feedback)
        started = time.monotonic()
        try:
            raw = loop.chat_json(cfg.omlx_url, cfg.omlx_model, messages, cfg.omlx_key,
                                 max_tokens=1000, think=False, label='fps · measured plan')
        except OmlxTransportError as exc:
            if 'output budget' not in str(exc):
                raise
            raw = loop.chat_json(cfg.omlx_url, cfg.omlx_model, messages, cfg.omlx_key,
                                 max_tokens=3000, think=False, label='fps · measured plan')
        cost['selection_calls'] += 1
        cost['prompt_bytes'] += len(json.dumps(messages, ensure_ascii=False).encode())
        cost['response_bytes'] += len(json.dumps(raw, ensure_ascii=False).encode())
        cost['selection_seconds'] = round(cost['selection_seconds'] + time.monotonic() - started, 3)
        try:
            if isinstance(raw, dict) and set(raw) == {'decision', 'reason'} and raw['decision'] == 'no_change':
                reason = _decision_text(raw, 'reason')
                return (None, 'NOTE fps_plan_tactics: ' + reason,
                        {'status': 'measured_no_change', 'map_id': map_id, 'cost': cost}, 'no_change')
            if not isinstance(raw, dict) or raw.get('decision') != 'select':
                raise ValueError('Return select with a measured candidate_id or no_change')
            if raw.get('candidate_id') not in {row['id'] for row in safe}:
                raise ValueError('Choose a candidate_id whose safe flag is true')
            experiment = {key: _decision_text(raw, key) for key in
                          ('name', 'thesis', 'expected_improvement', 'falsifier')}
            if len(experiment['name']) > 48:
                raise ValueError('Keep the experiment name to 48 characters')
            choice = raw['candidate_id']
            break
        except (TypeError, ValueError) as exc:
            feedback = str(exc)
    else:
        raise OmlxError('FPS measured selection failed validation: ' + str(feedback))
    if choice is None:
        return (None, 'NOTE fps_plan_tactics: No measured candidate is safe to select.',
                {'status': 'measured_no_change', 'map_id': map_id, 'cost': cost}, 'no_change')
    picked = next(row for row in safe if row['id'] == choice)
    if experiment is None:
        experiment = {'name': f"measured {picked['lever']}",
                      'thesis': 'Highest-ranked safe candidate measured on the development split.',
                      'expected_improvement': 'A reproduced paired improvement with no lost completion or defuse.',
                      'falsifier': 'The independent final-split trial shows no gain or a lost completion.'}
    full = picked['candidate_book']
    book = fps_plan.validate_book(copy.deepcopy(full))
    archive = fps_plan.build(full)
    identity = fps_plan.verify(archive, book=full)
    if identity['bundle_sha256'] != picked['bundle_sha256']:
        raise ValueError('Measured candidate bytes changed before assessment')
    base_identity = fps_plan.verify(reference.bundle, book=reference.book)
    target = _target(schema, reference.book, full)
    snapshot = {'strategy': full, 'code': reference.members['agent.py'].decode(), 'author': 'omlx',
                'peek_preservation_required': True, 'validation_stage': STAGE, 'match_validated': False,
                'fps_plan': {**identity, **target,
                             'baseline': {'book': reference.book, 'bundle_sha256': base_identity['bundle_sha256'],
                                          'plan_sha256': base_identity['plan_sha256']}},
                'source_match_id': measured.get('evidence_id'),
                'revision': int((state.get('draft') or {}).get('revision') or 0) + 1,
                'experiment': {**target, 'value': picked['value'], 'hypothesis': experiment['thesis'],
                               **experiment, 'measured_candidate': picked['id'], 'selection_source': selection,
                               'measured_evidence_sha256': evidence_sha},
                'measured': {'map_id': map_id, 'candidate_id': picked['id'], 'evidence_sha256': evidence_sha,
                             'selection': selection, 'cost': cost},
                'upload_requested': False, 'at': datetime.now(timezone.utc).isoformat()}
    snapshot['id'] = loop.draft_id(snapshot)
    started = time.monotonic()
    passed, report, tactical = assess(snapshot, {}, archive=archive, study=reference)
    cost['assess_seconds'] = round(time.monotonic() - started, 3)
    cost['evaluation_pairs'] = (1 + len(tactical.get('constituents') or {})) if tactical.get('status') else 0
    snapshot.update(ready=passed, report=report, assessment=tactical,
                    publication={'eligible': False, 'reason': 'Local measured research is not publication evidence'})
    state['fps_plan_attempts'] = (state.get('fps_plan_attempts') or []) + [{
        'draft_id': snapshot['id'], **target, 'value': picked['value'], 'accepted': passed,
        'blockers': sorted(loop.failed_checks(report)),
        'reference_sha256': reference.identity['reference']['bundle_sha256'],
        'baseline_plan_sha256': base_identity['plan_sha256'], 'bundle_sha256': identity['bundle_sha256'],
        'candidate_plan_sha256': identity['plan_sha256'], 'source_match_id': snapshot['source_match_id'],
        'experiment': snapshot['experiment'], 'incumbent': reference.book,
        'selection': 'research_only' if passed else 'rejected',
        'measured': {'candidate_id': picked['id'], 'evidence_sha256': evidence_sha, 'selection': selection,
                     'safe_candidates': len(safe), 'measured_candidates': len(rows)},
        'cost': cost, 'gain': tactical.get('gain'), 'summary': tactical.get('summary'),
        'result': tactical.get('reason') or report.splitlines()[-1][:500]}]
    hosted = {'status': 'measured_research', 'match_id': measured.get('evidence_id'), 'map_id': map_id,
              'selection': selection, 'candidate_id': picked['id'], 'cost': cost}
    return (snapshot if passed else None), report, hosted, 'implemented' if passed else 'rejected'


def propose(cfg, state, client, focus, *, local_review=False):
    """Request a typed delta and validate the exact artifact before selection."""
    from coach import loop, release, upload_control

    if local_review:
        if not upload_control.local_rsi_enabled('fps'):
            raise ValueError('Local FPS RSI has not been enabled.')
        client = None
    if upload_control.monitoring_only() and not local_review:
        return (None, 'NOTE fps_plan_tactics: Tactical research is suspended in monitoring-only mode.',
                {'status': 'monitoring_only', 'match_id': focus.get('match_id')}, 'no_change')

    outcome = outcomes.outcome('fps', focus)
    if focus.get('status') == 'failed':
        fault = focus.get('reason') or focus.get('error') or 'runtime cause requires review'
        return (None, 'NOTE fps_plan_tactics: Match failed. Review retained runtime evidence.',
                {'status': 'match_failed', 'match_id': focus.get('match_id'), 'fault': fault}, 'manual_review')
    try:
        agent_id = shared_agent_id(state)
        reference = fps_plan.active_reference(agent_id)
        fps_plan.require_protected_runtime(agent_id, reference.identity)
        if local_review and reference.identity['schema'] != fps_plan.TACTICAL_SCHEMA:
            raise ValueError('Local FPS RSI requires the protected Schema 4 runtime.')
    except (OSError, ValueError) as exc:
        return (None, 'FAIL fps_plan_runtime_freeze: ' + str(exc),
                {'status': RUNTIME_HOLD, 'match_id': focus.get('match_id')}, 'no_change')
    schema = reference.identity['schema']
    reference_sha = reference.identity['reference']['bundle_sha256']
    guided = fps_plan.is_map_schema(schema)
    if guided and outcome not in ('win', 'loss', 'draw'):
        return (None, 'NOTE fps_plan_tactics: Waiting for a completed match on the pinned FPS runtime.',
                {'status': EVIDENCE_HOLD, 'match_id': focus.get('match_id')}, 'need_evidence')
    if client is not None and focus.get('status') == 'succeeded' and focus.get('match_id'):
        focus['training'] = training.read(client, 'fps', focus, background=True) or focus.get('training')
        watched = state.get('B' if state.get('phase') == 'play_B' else 'A') or {}
        if (watched.get('last') or {}).get('match_id') == focus['match_id']:
            watched['last']['training'] = focus['training']
    hosted = hosted_context(state, focus, reference)
    if hosted['status'] == 'verified_runtime_observation':
        remember_result(state, focus)
    review = None
    if guided:
        if hosted['status'] == 'faulted_export':
            return (None, 'NOTE fps_plan_tactics: The own-seat replay records a runtime fault or empty active '
                    'actions. The match needs gameplay runtime review.', hosted, 'manual_review')
        provenance = reference.identity['reference']
        if reason := runtime_mismatch_reason(hosted, provenance):
            if previous := previous_match_reason(focus, provenance):
                return (None, 'NOTE fps_plan_tactics: ' + previous,
                        {**hosted, 'trace_status': 'previous_runtime_export', 'status': EVIDENCE_HOLD,
                         'reason': previous}, 'need_evidence')
            return (None, 'NOTE fps_plan_tactics: ' + reason,
                    {**hosted, 'trace_status': hosted['status'], 'status': RUNTIME_HOLD, 'reason': reason},
                    'manual_review')
        played = _played_plan(state, focus, reference, hosted)
        if hosted['status'] != 'verified_runtime_observation':
            reason = 'Waiting for a healthy, verified own-seat export.'
        elif played is None:
            reason = 'The own-seat export is verified. Waiting for its exact ZIP with the pinned gameplay files.'
        elif hosted.get('round_wins') != focus.get('round_wins'):
            reason = 'The verified replay score differs from the official result. Waiting for matching evidence.'
        else:
            reason = None
        if reason:
            return (None, 'NOTE fps_plan_tactics: ' + reason,
                    {**hosted, 'trace_status': hosted['status'], 'status': EVIDENCE_HOLD, 'reason': reason},
                    'need_evidence')
        base_book, base_archive = played
        from coach import fps_live_budget

        path = fps_live_budget._verified_release_trace(focus)
        if path is not None and type(focus.get('team')) is int and focus['team'] in (0, 1):
            try:
                review = fps_plan_guidance.match_review(path, focus['team'], hosted['round_wins'], base_book, reference_sha)
            except (OSError, ValueError, TypeError, KeyError):
                pass
        if review is None:
            return (None, 'NOTE fps_plan_tactics: Waiting for usable own-seat rounds from the match.',
                    {**hosted, 'status': EVIDENCE_HOLD}, 'need_evidence')
        hosted['match_review'] = review
        peek_plan = fps_peek_preaim_baseline.planning_evidence(reference.identity, review['map_id'])
        if peek_plan is not None:
            hosted['peek_preaim_plan'] = peek_plan
    else:
        selected = _selected_plan(state, reference_sha)
        if selected:
            scope(selected)
        base_book = fps_plan.upgrade_book(selected['strategy']) if selected else reference.book
        base_archive = fps_plan.build(base_book, source=reference.members['agent.py'])
    base_identity = fps_plan.verify(base_archive, book=base_book)
    reviewed_rounds = {row['round'] for row in review['own_live_rounds']} if review else set()
    if outcome in ('win', 'loss', 'draw'):
        top_frag = fps_top_frag.planning_evidence(focus)
        if (top_frag is None and client is not None and focus.get('match_id')
                and type(focus.get('seat')) is int):
            try:
                public = fps_match_data.read(client, focus, background=True)
            except (OSError, ValueError):
                public = None
            if public:
                focus['public_analysis'] = public
                top_frag = fps_top_frag.planning_evidence(focus)
                watched = state.get('B' if state.get('phase') == 'play_B' else 'A') or {}
                current = watched.get('last') or {}
                if (top_frag is not None and current.get('match_id') == focus['match_id']
                        and current.get('seat') == focus['seat']):
                    current['public_analysis'] = public
        if top_frag is not None and (review is None or top_frag['map_id'] == review['map_id']):
            hosted['top_frag_tactics'] = top_frag
        situation = fps_match_situation.evidence(focus)
        if (review and situation['status'] == 'joined'
                and situation.get('map_id') == review['map_id']
                and situation.get('played_bundle_sha256') == hosted.get('source_hash')):
            # Send the same-round timing facts. The detailed post-match
            # opponent positions remain available to local trials only.
            fields = ('round', 'side', 'reason', 'plant', 'first_visible_tick', 'first_attacker_visible_tick',
                      'first_plant_site_notice', 'first_shot_tick', 'death_tick')
            hosted['round_situation'] = {
                'physics_hz': situation['physics_hz'],
                'rounds': [
                    {**{field: row[field] for field in fields if field in row},
                     'seconds_zero_tick': row['live_tick'],
                     'first_bullet_hit': {key: value for key, value in (row.get('first_bullet_hit') or {}).items()
                                          if key in ('tick', 'range_m', 'before_own_shot', 'before_attacker_visible')}}
                    for row in situation['rounds'] if row['round'] in reviewed_rounds
                ],
            }
    focus_for_runtime = {'training': focus['training'], 'match_id': focus['match_id'], 'seat': focus['seat']} \
        if hosted['status'] == 'verified_runtime_observation' else {}
    attempts = state.get('fps_plan_attempts') or []
    previous = [row for row in attempts if row.get('reference_sha256') == reference_sha]
    plan = fps_plan.validate_book(base_book)
    choices = fps_plan.plan_choices(schema)
    if guided:
        map_id = review['map_id']
        plan = {'map_profiles': {map_id: plan['map_profiles'][map_id]}}
        if schema == fps_plan.TACTICAL_SCHEMA:
            plan['tactical_schema'] = schema
        choices = fps_plan_guidance.available_choices(review, choices)
        prior_reviews = state.setdefault('fps_plan_reviews', {})
        corroboration = [row for mid, row in prior_reviews.items() if mid != hosted['match_id']
                         and row['map_id'] == map_id and row['source_hash'] == hosted['source_hash']]
        benchmark = contribution(focus)
        hosted['contribution'] = benchmark
        # A win with repeated individually adverse decisions still warrants research.
        hosted['match_outcome'] = outcome
        hosted['research'] = 'investigate' if choices else 'monitor'
        prior_reviews[hosted['match_id']] = {
            'map_id': map_id, 'source_hash': hosted['source_hash'], 'version_id': hosted['version_id'],
            'outcome': outcome, 'signals': {field: fps_plan_guidance.supporting_rounds(review, field) for field in choices},
            'contribution': benchmark,
        }
        if not choices:
            stalled = [row for row in review['own_live_rounds']
                       if (row.get('first_contact') or {}).get('weapon_ready_on_first_visible')
                       and (row['first_contact'].get('continuous_visible_s') or 0) > 0
                       and 'first_fire_request_s' not in row]
            if len(stalled) >= 2:
                hosted['foundation_review'] = {
                    'level': 'L3', 'component': 'first-contact firing',
                    'observed_weakness': 'Repeated uninterrupted visible contacts with a ready weapon and no fire request.',
                    'qualification_test': 'Replay the cited own-seat contact prefixes and verify the firing decision against weapon readiness.',
                    'evidence_rounds': [row['round'] for row in stalled],
                }
                return None, 'NOTE fps_plan_tactics: First-contact firing needs manual qualification.', hosted, 'manual_review'
            return None, 'NOTE fps_plan_tactics: Verified rounds show no recurring actionable tactical weakness.', hosted, 'no_change'
        if any(row.get('source_match_id') == hosted['match_id'] for row in previous):
            return None, 'NOTE fps_plan_tactics: A trial already evaluated this match; wait for new official evidence.', hosted, 'no_change'
    feedback = None
    cited = None
    experiment = {}
    history = [{key: row[key] for key in ('source_match_id', 'map_id', 'lever', 'fields', 'value',
                                          'accepted', 'selection', 'gain', 'result') if key in row}
               for row in previous[-6:]]
    for _ in range(2):
        try:
            raw = loop.chat_json(cfg.omlx_url, cfg.omlx_model,
                                 fps_plan_messages(plan, choices, hosted, history,
                                                   reference.qualification, feedback),
                                 cfg.omlx_key, max_tokens=1000, think=False, label='fps · tactical plan')
        except OmlxTransportError:
            raise
        except OmlxError as exc:
            if not str(exc).startswith('oMLX JSON failed:'):
                raise
            feedback = 'Return one valid JSON object containing the plan delta.'
            continue
        if isinstance(raw, dict) and set(raw) == {'decision', 'reason'} and raw['decision'] == 'no_change':
            reason = raw['reason']
            if isinstance(reason, str) and reason.strip():
                return None, 'NOTE fps_plan_tactics: ' + reason[:500], hosted, 'no_change'
        if guided and isinstance(raw, dict) and raw.get('decision') == 'manual_review':
            keys = {'decision', 'component', 'observed_weakness', 'qualification_test', 'evidence_rounds'}
            if set(raw) == keys:
                try:
                    finding = {key: _decision_text(raw, key) for key in keys - {'decision', 'evidence_rounds'}}
                    if (not isinstance(raw['evidence_rounds'], list) or not raw['evidence_rounds']
                            or len(raw['evidence_rounds']) > 3
                            or any(type(n) is not int or n not in reviewed_rounds for n in raw['evidence_rounds'])):
                        raise ValueError('Manual review requires verified round citations')
                except (TypeError, ValueError) as exc:
                    feedback = str(exc)
                    continue
                hosted['foundation_review'] = {**finding, 'level': 'L3', 'evidence_rounds': raw['evidence_rounds']}
                return None, 'NOTE fps_plan_tactics: Manual review. ' + finding['observed_weakness'], hosted, 'manual_review'
        try:
            experiment = {}
            if guided:
                cited = _guided_target(raw, review)
                if (raw.keys() & fps_plan_guidance.PLAN_SIGNALS.keys()) - choices.keys():
                    raise ValueError('Choose only fields with verified recurring signals')
                experiment = {key: _decision_text(raw, key) for key in
                              ('observed_weakness', 'expected_improvement', 'falsifier')}
                related = raw.get('coordination')
                if len(raw.keys() & choices.keys()) == 2:
                    experiment['coordination'] = _decision_text(raw, 'coordination')
                elif related is not None:
                    raise ValueError('Coordination is reserved for an L2 pair')
                raw = {key: value for key, value in raw.items()
                       if key not in {'evidence_rounds', *experiment}}
            book = fps_plan.apply_proposal(base_book, raw)
            break
        except (ValueError, TypeError, KeyError) as exc:
            feedback = str(exc)
    else:
        raise OmlxError('FPS plan proposal failed validation: ' + str(feedback))
    target = _target(schema, base_book, book)
    lever = target['lever']
    fields = target.get('fields', [lever])
    if guided:
        values = {field: fps_plan.map_fields(book, map_id)[field] for field in fields}
        value = values[lever] if len(fields) == 1 else values
    else:
        value = book[lever]
    code = reference.members['agent.py'].decode()
    archive = fps_plan.build(book, source=code)
    identity = fps_plan.verify(archive, book=book)
    repeated = guided and any(all(field in row['signals'] for field in fields) for row in corroboration)
    equivalent = [row for row in previous
                  if row.get('candidate_plan_sha256') == identity['plan_sha256']
                  or (not row.get('candidate_plan_sha256')
                      and row.get('baseline_plan_sha256') == base_identity['plan_sha256']
                      and row.get('value') == value and all(row.get(k) == v for k, v in target.items()))]
    if equivalent and not (repeated and all(row.get('accepted') is True and not row.get('official_outcomes')
                                           for row in equivalent)):
        return None, 'NOTE fps_plan_tactics: This effective plan was already evaluated on the foundation.', hosted, 'duplicate'
    if guided and not repeated and any(row.get('baseline_plan_sha256') == identity['plan_sha256'] for row in previous):
        return None, 'NOTE fps_plan_tactics: Restoring a previous incumbent requires corroborating match evidence.', hosted, 'no_change'
    snapshot = {'strategy': book, 'code': code, 'author': 'omlx', 'peek_preservation_required': True,
                'validation_stage': STAGE, 'match_validated': False,
                'fps_plan': {**identity, **target,
                             'baseline': {'book': base_book, 'bundle_sha256': base_identity['bundle_sha256'],
                                          'plan_sha256': base_identity['plan_sha256']}},
                'source_match_id': hosted.get('match_id') if hosted['status'] == 'verified_runtime_observation' else None,
                'revision': int((state.get('draft') or {}).get('revision') or 0) + 1,
                'experiment': {**target, 'value': value, 'hypothesis': book.get('thesis'), **experiment},
                'at': datetime.now(timezone.utc).isoformat(), 'upload_requested': False}
    if cited:
        snapshot['experiment'].update(side=fps_plan_guidance.PLAN_SIGNALS[lever][0],
            evidence_rounds=cited, round_evidence=[row for row in review['own_live_rounds'] if row['round'] in cited], played_evidence={
            key: hosted[key] for key in ('match_id', 'seat', 'version_id', 'source_hash', 'sha256')})
    snapshot['id'] = loop.draft_id(snapshot)
    passed, report, tactical = assess(snapshot, focus_for_runtime, archive=archive)
    snapshot.update(ready=passed, report=report, assessment=tactical)
    if guided:
        caution = bool(outcome in ('win', 'draw') or benchmark.get('is_top_frag') is True
                       or benchmark.get('team_leading_damage') and benchmark.get('team_leading_kills'))
        eligible = not local_review and passed and (not caution or (repeated and tactical.get('gain') is True))
        snapshot['publication'] = {'eligible': eligible, 'source_match_id': hosted['match_id'],
                                   'outcome': outcome, 'corroborated': repeated, 'caution': caution}
    if passed and not local_review:
        snapshot['release_files'] = release.prepare('fps', state, snapshot, archive=archive)
    blockers = sorted(loop.failed_checks(report))
    row = {'draft_id': snapshot['id'], **target, 'value': value, 'accepted': passed, 'blockers': blockers,
           'reference_sha256': reference_sha, 'baseline_plan_sha256': base_identity['plan_sha256'],
           'bundle_sha256': identity['bundle_sha256'], 'candidate_plan_sha256': identity['plan_sha256'],
           'source_match_id': snapshot['source_match_id'], 'experiment': snapshot['experiment'],
           'selection': 'release_candidate' if passed and not local_review and (not guided or eligible) else
                        'research_only' if passed else 'rejected',
           'incumbent': base_book, 'played_version_id': hosted.get('version_id'), 'validation': {
               'report': report, 'summary': tactical.get('summary'),
           }, 'publication': snapshot.get('publication'),
           'gain': tactical.get('gain'), 'summary': tactical.get('summary'),
           'result': tactical.get('reason') or report.splitlines()[-1][:500]}
    state['fps_plan_attempts'] = attempts + [row]
    fixed = {'fps_mirage_seat2_obstruction', 'fps_ct_hold_baseline', 'fps_plan_preservation',
             fps_peek_preaim_baseline.CHECK}
    if guided and not passed and fixed.intersection(blockers):
        hosted['protected_runtime_blockers'] = sorted(fixed.intersection(blockers))
        summary = 'The pinned gameplay needs review. A tactic cannot repair the failing fixed-plan replay.'
        return None, report + '\nNOTE fps_plan_tactics: ' + summary, hosted, 'manual_review'
    if passed and local_review:
        return snapshot, report, hosted, 'local_review'
    if passed and guided and not snapshot['publication']['eligible']:
        return None, report + '\nNOTE fps_plan_tactics: Local trial retained. Publication needs corroboration and a paired benefit.', hosted, 'no_change'
    return (snapshot if passed else None), report, hosted, 'implemented' if passed else 'rejected'


def release_key(snapshot, archive, identity, focus):
    from coach import fps_engine_maps, fps_mirage_seat2, fps_obstruction_trial

    files = ('fps_plan.py', 'fps_plan_workflow.py', 'fps_plan_evidence.py',
             'fps_mirage_seat2.py', 'gate_fps.py', 'validate.py', 'fps_live_budget.py',
             'fps_obstruction_trial.py', 'fps_full_navigation.py', 'fps_engine_sim.py',
             'fps_training_geometry.py', 'fps_objectives.py', 'fps_tactics.py', 'validation_policy.py')
    fingerprints = [hashlib.sha256(source_file(name).read_bytes()).hexdigest() for name in files]
    fingerprints += [(item['map']['id'], item['map_sha256']) for item in fps_engine_maps.maps()]
    fingerprints.append(fps_obstruction_trial.plan_preservation_identity(archive))
    fingerprints.append(fps_mirage_seat2.replay_identity())
    if fps_plan.is_map_schema(identity['schema']):
        fingerprints.append(fps_ct_hold_baseline.identity(identity['reference']['bundle_sha256']))
        fingerprints.append(fps_peek_preaim_baseline.identity())
    return hashlib.sha256(json.dumps([snapshot['id'], identity, snapshot['fps_plan'].get('baseline'),
                                      snapshot.get('experiment'), snapshot.get('publication'), focus, fingerprints,
                                      validation_policy.view('fps')], sort_keys=True).encode()).hexdigest()


def publication_issue(state, draft, focus):
    """Apply current official evidence before consulting any saved preflight."""
    receipt = draft.get('publication')
    plan = state.get('fps_planning') or {}
    hosted = plan.get('hosted_context') or {}
    if (focus.get('status') == 'failed' or
            (hosted.get('match_id') == focus.get('match_id')
             and hosted.get('status') in ('faulted_export', 'match_failed'))):
        return 'The latest FPS result needs gameplay runtime review.'
    if receipt is None:
        if winning_match(state, focus):
            return 'The incumbent won and the selected draft lacks corroborated publication evidence.'
        return None
    if (receipt.get('eligible') is not True or receipt.get('source_match_id') != focus.get('match_id')
            or (winning_match(state, focus) or {}).get('match_id') not in (None, receipt['source_match_id'])):
        return 'The selected FPS draft needs publication evidence for the latest official result.'
    if receipt.get('caution') and (receipt.get('corroborated') is not True
                                   or (draft.get('assessment') or {}).get('gain') is not True):
        return 'The incumbent has strong results. Publication requires corroboration and a paired benefit.'
    return None


def remember_result(state, focus):
    """Link an official outcome to the exact evaluated bundle that played."""
    trace = focus.get('training') or {}
    if (not outcomes.eligible(focus) or not focus.get('match_id') or trace.get('status') != 'verified'
            or trace.get('match_id') != focus['match_id'] or trace.get('seat') != focus.get('seat')
            or not trace.get('version_id') or not trace.get('source_hash')):
        return
    for row in state.get('fps_plan_attempts', []):
        if row.get('bundle_sha256') == trace['source_hash']:
            row.setdefault('official_outcomes', {})[focus['match_id']] = {
                'version_id': trace['version_id'], 'seat': trace['seat'], 'round_wins': focus.get('round_wins'),
                'outcome': outcomes.outcome('fps', focus),
            }
