"""Routine FPS generation and preflight for the admitted runtime."""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from coach import (fps_ct_hold_baseline, fps_match_data, fps_match_situation, fps_peek_preaim_baseline, fps_plan, fps_plan_guidance,
                   fps_top_frag, outcomes, series, source_file, training, validation_policy)
from coach.omlx import OmlxError, OmlxTransportError
from coach.prompts import fps_plan_messages

STAGE = 'fps_plan_experiment'
SCHEMA = fps_plan.SCHEMA
WIN_HOLD = 'held_after_win'
WIN_HOLD_REASON = 'FPS tactical replanning is paused after a win until a loss is recorded.'
RUNTIME_HOLD = 'held_for_manual_runtime'
EVIDENCE_HOLD = 'awaiting_played_loss'
DEFERRED = {'no_change', 'manual_review'}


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
    top_frag = fps_top_frag.planning_evidence(focus) if outcomes.outcome('fps', focus) == 'loss' else None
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
            fps_peek_preaim_baseline.identity(), fps_ct_hold_baseline.identity(reference_sha), pin]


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
        raise ValueError(f"Use the verified loss map_id {review['map_id']}")
    cited = raw.get('evidence_rounds')
    if (not isinstance(cited, list) or not 1 <= len(cited) <= 3
            or any(type(n) is not int for n in cited) or len(cited) != len(set(cited))):
        raise ValueError('Cite one to three distinct round numbers from own_live_lost_rounds')
    rounds = {row['round']: row for row in review['own_live_lost_rounds']}
    expected_side = 'T' if 'default_site' in raw else 'CT'
    if any(rounds.get(n, {}).get('side') != expected_side for n in cited):
        raise ValueError(f'Cite recorded lost rounds from the {expected_side} side of the proposed change')
    for lever in raw.keys() & fps_plan_guidance.PLAN_SIGNALS.keys():
        if not any(fps_plan_guidance.supports(lever, rounds[n]) for n in cited):
            _, evidence_key = fps_plan_guidance.PLAN_SIGNALS[lever]
            raise ValueError(f'Cite a round with recorded {evidence_key} for {lever}. A plant notice is a different trigger.')
    if not all(isinstance(raw.get(key), str) and raw[key].strip() for key in ('name', 'thesis')):
        raise ValueError('Name the experiment and put the expected result and falsifier in thesis')
    return cited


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
    lever = fps_plan.changed_lever(base_book, book)
    if metadata.get('lever') != lever:
        raise ValueError('FPS plan contract or effective lever differs from the selected draft')
    if snapshot.get('code') != reference.members['agent.py'].decode():
        raise ValueError('Selected FPS plan changed its protected agent.py')
    if archive is None:
        files = snapshot.get('release_files') or {}
        if files.get('bundle_sha256') != metadata.get('bundle_sha256') or not files.get('archive'):
            raise ValueError('Selected FPS plan has no matching reviewed archive')
        archive = Path(files['archive']).read_bytes()
    identity = fps_plan.verify(archive, book=book, digest=metadata.get('bundle_sha256'))
    expected = {**identity, 'lever': lever}
    if schema == fps_plan.MAP_SCHEMA:
        expected['map_id'] = fps_plan.changed_map_field(base_book, book)[0]
    if schema != 1:
        expected['baseline'] = metadata['baseline']
    if identity['schema'] != schema or metadata != expected:
        raise ValueError('Selected FPS plan package or reference identity changed')
    return archive, identity


def assess(snapshot, focus, *, archive=None):
    from coach import fps_engine_maps, fps_live_budget, fps_obstruction_trial, fps_plan_evidence, loop

    archive, identity = scope(snapshot, archive)
    book, code = snapshot['strategy'], snapshot['code']
    passed, gate_report = loop.validate_candidate(
        'fps', code, book, archive=archive, preserve_peek=True, plan_only=True)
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
    _, baseline_archive = _reviewed_baseline(reference, snapshot['fps_plan'])
    report.append('NOTE fps_reference_qualification: ' + json.dumps(reference.qualification, sort_keys=True))
    tactical = fps_plan_evidence.evaluate(baseline_archive, archive,
                                         lever=snapshot['fps_plan']['lever'], records=records)
    passed = tactical['ok'] and (validation_policy.experimental('fps') or bool(tactical['gain']))
    verdict = {key: tactical.get(key) for key in ('lever', 'gain', 'reason', 'identity', 'summary')}
    report.append(('PASS' if passed else 'FAIL') + ' fps_plan_tactics: ' + json.dumps(verdict, sort_keys=True))
    return passed, '\n'.join(report), {**tactical, 'preservation': preserved}


def propose(cfg, state, client, focus):
    """Request a typed delta and validate the exact artifact before selection."""
    win = winning_match(state, focus)
    if win:
        return (None, 'NOTE fps_plan_tactics: ' + WIN_HOLD_REASON,
                {'status': WIN_HOLD, 'match_id': win['match_id']}, WIN_HOLD)
    from coach import loop, release

    try:
        agent_id = shared_agent_id(state)
        reference = fps_plan.active_reference(agent_id)
        fps_plan.require_protected_runtime(agent_id, reference.identity)
    except (OSError, ValueError) as exc:
        return (None, 'FAIL fps_plan_runtime_freeze: ' + str(exc),
                {'status': RUNTIME_HOLD, 'match_id': focus.get('match_id')}, 'no_change')
    schema = reference.identity['schema']
    reference_sha = reference.identity['reference']['bundle_sha256']
    outcome = outcomes.outcome('fps', focus)
    guided = schema == fps_plan.MAP_SCHEMA
    if guided and outcome != 'loss':
        return (None, 'NOTE fps_plan_tactics: Waiting for a completed loss on the pinned FPS runtime.',
                {'status': EVIDENCE_HOLD, 'match_id': focus.get('match_id')}, 'need_evidence')
    if client is not None and focus.get('status') == 'succeeded' and focus.get('match_id'):
        focus['training'] = training.read(client, 'fps', focus, background=True) or focus.get('training')
        watched = state.get('B' if state.get('phase') == 'play_B' else 'A') or {}
        if (watched.get('last') or {}).get('match_id') == focus['match_id']:
            watched['last']['training'] = focus['training']
    hosted = hosted_context(state, focus, reference)
    review = None
    if guided:
        if hosted['status'] == 'faulted_export':
            return (None, 'NOTE fps_plan_tactics: The own-seat replay records a runtime fault or empty active '
                    'actions. The match needs gameplay runtime review.', hosted, 'manual_review')
        played = _played_plan(state, focus, reference, hosted)
        if played is None or hosted.get('round_wins') != focus.get('round_wins'):
            return (None, 'NOTE fps_plan_tactics: Waiting for a verified loss and its exact ZIP using the pinned runtime.',
                    {**hosted, 'trace_status': hosted['status'], 'status': EVIDENCE_HOLD}, 'need_evidence')
        base_book, base_archive = played
        from coach import fps_live_budget

        path = fps_live_budget._verified_release_trace(focus)
        if path is not None and type(focus.get('team')) is int and focus['team'] in (0, 1):
            try:
                review = fps_plan_guidance.loss_review(path, focus['team'], hosted['round_wins'], base_book, reference_sha)
            except (OSError, ValueError, TypeError, KeyError):
                pass
        if review is None:
            return (None, 'NOTE fps_plan_tactics: Waiting for usable own-seat rounds from the loss.',
                    {**hosted, 'status': EVIDENCE_HOLD}, 'need_evidence')
        hosted['loss_review'] = review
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
    if outcome == 'loss':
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
            lost = {row['round'] for row in review['own_live_lost_rounds']}
            fields = ('round', 'side', 'reason', 'plant', 'first_visible_tick', 'first_attacker_visible_tick',
                      'first_plant_site_notice', 'first_shot_tick', 'death_tick')
            hosted['round_situation'] = {
                'physics_hz': situation['physics_hz'],
                'rounds': [
                    {**{field: row[field] for field in fields if field in row},
                     'seconds_zero_tick': row['live_tick'],
                     'first_bullet_hit': {key: value for key, value in (row.get('first_bullet_hit') or {}).items()
                                          if key in ('tick', 'range_m', 'before_own_shot', 'before_attacker_visible')}}
                    for row in situation['rounds'] if row['round'] in lost
                ],
            }
    focus_for_runtime = {'training': focus['training'], 'match_id': focus['match_id'], 'seat': focus['seat']} \
        if hosted['status'] == 'verified_runtime_observation' else {}
    attempts = state.get('fps_plan_attempts') or []
    previous = [row for row in attempts if row.get('reference_sha256') == reference_sha
                and row.get('baseline_plan_sha256') == base_identity['plan_sha256']]
    plan = fps_plan.validate_book(base_book)
    choices = fps_plan.plan_choices(schema)
    if guided:
        map_id = review['map_id']
        plan = {'map_profiles': {map_id: plan['map_profiles'][map_id]}}
        choices = fps_plan_guidance.available_choices(review, choices)
    feedback = None
    cited = None
    for _ in range(2):
        try:
            raw = loop.chat_json(cfg.omlx_url, cfg.omlx_model,
                                 fps_plan_messages(plan, choices, hosted, previous[-6:],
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
            if set(raw) == {'decision', 'reason'} and isinstance(raw['reason'], str) and raw['reason'].strip():
                return None, 'NOTE fps_plan_tactics: Manual review. ' + raw['reason'][:470], hosted, 'manual_review'
        try:
            if guided:
                cited = _guided_target(raw, review)
                raw = {key: value for key, value in raw.items() if key != 'evidence_rounds'}
            book = fps_plan.apply_proposal(base_book, raw)
            break
        except (ValueError, TypeError, KeyError) as exc:
            feedback = str(exc)
    else:
        raise OmlxError('FPS plan proposal failed validation: ' + str(feedback))
    lever = fps_plan.changed_lever(base_book, book)
    if schema == fps_plan.MAP_SCHEMA:
        map_id, _ = fps_plan.changed_map_field(base_book, book)
        target = {'map_id': map_id, 'lever': lever}
        value = fps_plan.map_fields(book, map_id)[lever]
    else:
        target, value = {'lever': lever}, book[lever]
    if any(row.get('accepted') and row.get('value') == value and all(row.get(k) == v for k, v in target.items())
           for row in previous):
        return None, 'NOTE fps_plan_tactics: This effective plan was already validated.', hosted, 'duplicate'
    code = reference.members['agent.py'].decode()
    archive = fps_plan.build(book, source=code)
    identity = fps_plan.verify(archive, book=book)
    snapshot = {'strategy': book, 'code': code, 'author': 'omlx', 'peek_preservation_required': True,
                'validation_stage': STAGE, 'match_validated': False,
                'fps_plan': {**identity, **target,
                             'baseline': {'book': base_book, 'bundle_sha256': base_identity['bundle_sha256'],
                                          'plan_sha256': base_identity['plan_sha256']}},
                'source_match_id': hosted.get('match_id') if hosted['status'] == 'verified_runtime_observation' else None,
                'revision': int((state.get('draft') or {}).get('revision') or 0) + 1,
                'experiment': {**target, 'value': value, 'hypothesis': book.get('thesis')},
                'at': datetime.now(timezone.utc).isoformat(), 'upload_requested': False}
    if cited:
        snapshot['experiment'].update(evidence_rounds=cited, played_evidence={
            key: hosted[key] for key in ('match_id', 'seat', 'version_id', 'source_hash', 'sha256')})
    snapshot['id'] = loop.draft_id(snapshot)
    passed, report, tactical = assess(snapshot, focus_for_runtime, archive=archive)
    snapshot.update(ready=passed, report=report, assessment=tactical)
    if passed:
        snapshot['release_files'] = release.prepare('fps', state, snapshot, archive=archive)
    blockers = sorted(loop.failed_checks(report))
    row = {'draft_id': snapshot['id'], **target, 'value': value, 'accepted': passed, 'blockers': blockers,
           'reference_sha256': reference_sha, 'baseline_plan_sha256': base_identity['plan_sha256'],
           'bundle_sha256': identity['bundle_sha256'],
           'gain': tactical.get('gain'), 'summary': tactical.get('summary'),
           'result': tactical.get('reason') or report.splitlines()[-1][:500]}
    state['fps_plan_attempts'] = (attempts + [row])[-20:]
    fixed = {'fps_mirage_seat2_obstruction', 'fps_ct_hold_baseline', 'fps_plan_preservation',
             fps_peek_preaim_baseline.CHECK}
    if guided and not passed and fixed.intersection(blockers):
        hosted['protected_runtime_blockers'] = sorted(fixed.intersection(blockers))
        summary = 'The pinned gameplay needs review. A tactic cannot repair the failing fixed-plan replay.'
        return None, report + '\nNOTE fps_plan_tactics: ' + summary, hosted, 'manual_review'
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
    if identity['schema'] == fps_plan.MAP_SCHEMA:
        fingerprints.append(fps_ct_hold_baseline.identity(identity['reference']['bundle_sha256']))
        fingerprints.append(fps_peek_preaim_baseline.identity())
    return hashlib.sha256(json.dumps([snapshot['id'], identity, snapshot['fps_plan'].get('baseline'),
                                      snapshot.get('experiment'), focus, fingerprints,
                                      validation_policy.view('fps')], sort_keys=True).encode()).hexdigest()
