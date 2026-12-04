"""Routine FPS generation and preflight for the admitted runtime."""

import copy
from datetime import datetime, timezone
import functools
import hashlib
import json
import math
import re
import tempfile
import time
from pathlib import Path

from coach import (fps_contribution, fps_ct_hold_baseline, fps_match_data, fps_match_situation, monitor_accounts, fps_peek_preaim_baseline, fps_plan, fps_plan_guidance,
                   fps_top_frag, outcomes, series, source_file, training, validation_policy, fps_plan_lifecycle)
from coach.omlx import (OmlxError, OmlxJsonConflict, OmlxMalformedJsonError, OmlxOutputBudgetError,
                        OmlxOutputExhaustedError, OmlxPromptBudgetError, OmlxTransportError,
                        prompt_usage)
from coach.prompts import fps_measured_messages, fps_plan_messages

STAGE = 'fps_plan_experiment'
SCHEMA = 5
POLICY_VERSION = fps_plan_lifecycle.POLICY_VERSION
# Legacy session status read during upgrade.
WIN_HOLD = 'held_after_win'
RUNTIME_HOLD = 'held_for_manual_runtime'
EVIDENCE_HOLD = 'awaiting_played_evidence'
DEFERRED = {'no_change', 'manual_review', 'need_evidence', 'duplicate', 'rejected', 'research_retained',
            'budget_exhausted', 'monitoring_only', 'inference_blocked'}
PROMPT_BYTE_LIMIT = 60_000
RESEARCH_ONLY_REASON = 'Local FPS trial retained. Publication requires an approved runtime for the played build.'


def should_defer(plan, context=None):
    return (plan.get('decision') in DEFERRED
            and (context is None or plan.get('context') == context)
            and not fps_plan_lifecycle.retryable_deferral(plan))


def is_monitor_retry_plan(plan):
    """Identify cached FPS deferrals caused only by transient monitor unavailability."""
    if not isinstance(plan, dict) or plan.get('decision') != 'need_evidence':
        return False
    hosted = plan.get('hosted_context') or {}
    return bool(hosted.get('monitor_retryable') is True
                or hosted.get('monitor_status') == monitor_accounts.RETRYABLE_STATUS)

PROPOSAL_MAX_TOKENS = None
RECOVERY_MAX_TOKENS = 3000
DETAILED_EVIDENCE = ('round_situation', 'peek_preaim_plan')
RECOVERY_CONTRACT = (
    'Your previous reply spent the entire output allowance without a visible answer. '
    'Do not think at length. Return now exactly one compact JSON object for the single strongest '
    'supported hypothesis: name, thesis (one sentence), observed_weakness, expected_improvement, '
    'predicted_outcome (opening_survival or objective_progress), falsifier, evidence_rounds '
    '(two or three verified round numbers) and the changed field from '
    'allowed_choices, or {"decision":"no_change","reason":"..."}. No prose and no second object.')


class _InferenceBlocked(RuntimeError):
    def __init__(self, detail, *, kinds):
        super().__init__(detail)
        self.kinds = kinds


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


def _verified_observation(focus):
    """Bind replay facts to the actual own-seat export."""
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
    return {'status': 'verified_runtime_observation', **identity,
            'calls': verified['calls'], 'behavior': verified['behavior'],
            'round_wins': (verified.get('outcome') or {}).get('round_wins'), **faults}


def hosted_context(state, focus, reference):
    """Attribute a healthy own-seat export to a known release."""
    observation = _verified_observation(focus)
    if observation['status'] != 'verified_runtime_observation':
        return observation
    return _attribute(state, observation, reference)


def _attribute(state, observation, reference):
    provenance = reference.identity['reference']
    releases = [{'version_id': provenance['agx_version_id'],
                 'bundle_sha256': provenance['bundle_sha256'],
                 'name': reference.book.get('name')}]
    releases += state.get('release_identities') or []
    # Match the retained identity sources used by series.played_bundles.
    # The exact ZIP and protected gameplay members are still checked below.
    releases += (state.get('counted_series') or {}).get('releases') or []
    if latest := monitor_accounts.baseline(state, 'fps'):
        releases.append(latest)
    selected = next((row for row in releases if observation['version_id'] and observation['source_hash']
                     and row.get('version_id') == observation['version_id']
                     and row.get('bundle_sha256') == observation['source_hash']), None)
    if selected is None:
        return {**observation, 'status': 'unattributed_export'}
    return {**observation, 'played_name': selected.get('name'), 'played_draft_id': selected.get('draft_id')}


def is_plan(snapshot):
    return 'fps_plan' in snapshot or snapshot.get('validation_stage') == STAGE


def is_played_research(snapshot):
    return ((snapshot.get('fps_plan') or {}).get('reference') or {}).get('research_only') is True


def is_monitored_played(snapshot):
    return ((snapshot.get('fps_plan') or {}).get('reference') or {}).get('monitored_played') is True


def _retain_played_trial(snapshot, archive):
    from coach import continuous, loop

    digest = snapshot['fps_plan']['bundle_sha256']
    folder = loop.STATE / 'fps-local-research' / digest
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / 'candidate.zip'
    if path.exists():
        if path.read_bytes() != archive:
            raise ValueError('Retained FPS research ZIP differs from the measured candidate')
    else:
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as output:
            staged = Path(output.name)
            try:
                output.write(archive)
                output.close()
                staged.replace(path)
            finally:
                staged.unlink(missing_ok=True)
    continuous.write(folder / 'candidate.json', snapshot)
    return {'archive': str(path), 'bundle_sha256': digest, 'draft_id': snapshot['id']}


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


@functools.lru_cache(maxsize=1)
def _evaluator_key():
    from coach import fps_plan_evidence

    identity = fps_plan_evidence.evaluator_identity()
    return {key: identity.get(key) for key in ('schema', 'sha256', 'reset_seed')}


@functools.lru_cache(maxsize=1)
def _fixture_key():
    from coach import fps_engine_maps

    return hashlib.sha256(json.dumps([(row['map']['id'], row['map_sha256'])
                                      for row in fps_engine_maps.maps()], sort_keys=True).encode()).hexdigest()


def archive_dependency(state, focus):
    """Identity of the exact played ZIPs currently restorable for this match.

    A restored archive changes this key even when the match id and replay
    checksum do not, so an archive hold is reconsidered on restoration.
    """
    if not focus.get('match_id'):
        return None
    try:
        retained = [[str(path), str(meta.get('bundle_sha256'))]
                    for path, meta in series.played_bundles(state, 'fps', focus)]
        for path in monitored_archives(state, focus):
            stat = path.stat()
            retained.append([str(path), stat.st_size, stat.st_mtime_ns])
        return sorted(retained, key=str)
    except (OSError, ValueError, TypeError, KeyError):
        return 'unreadable_archive_dependency'


_LOCAL_ARCHIVE_DIRS = ('experiments/fps', 'fps-audits', 'fps-policy-trials', 'fps-architecture')


@functools.lru_cache(maxsize=512)
def _file_sha256(path_str: str, size: int, mtime_ns: int) -> str:
    with Path(path_str).open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def _find_archives_by_sha256(digest, *, state=None, focus=None):
    """Yield local copies of a verified bundle SHA-256 across release and audit stores."""
    from coach import release

    if not digest:
        return
    seen = set()
    by_hash = release.STORE / 'by-sha256' / (digest + '.zip')
    if by_hash.is_file():
        seen.add(by_hash.resolve())
        yield by_hash
        try:
            stat = by_hash.stat()
            if _file_sha256(str(by_hash), stat.st_size, stat.st_mtime_ns) == digest:
                return
        except OSError:
            pass
    for manifest in release.STORE.rglob('manifest.json'):
        try:
            info = json.loads(manifest.read_text())
            version = info.get('local_version')
            if (info.get('game') == 'fps' and info.get('bundle_sha256') == digest
                    and type(version) is int and version > 0):
                path = manifest.with_name(f'fps-v{version}.zip')
                if path.is_file():
                    resolved = path.resolve()
                    if resolved not in seen:
                        seen.add(resolved)
                        yield path
        except (OSError, ValueError, AttributeError):
            continue
    state_root = release.STORE.parent
    for relative in _LOCAL_ARCHIVE_DIRS:
        folder = state_root / relative
        if not folder.is_dir():
            continue
        for path in sorted(folder.rglob('*.zip')):
            try:
                if not path.is_file():
                    continue
                resolved = path.resolve()
                if resolved in seen:
                    continue
                stat = path.stat()
                if _file_sha256(str(path), stat.st_size, stat.st_mtime_ns) == digest:
                    seen.add(resolved)
                    yield path
            except OSError:
                continue
    if state is not None and focus:
        for path, meta in series.played_bundles(state, 'fps', focus):
            if meta.get('bundle_sha256') != digest or not path.is_file():
                continue
            resolved = path.resolve()
            if resolved not in seen:
                seen.add(resolved)
                yield path


def monitored_archives(state, focus):
    """Find local copies of the monitored baseline named by this own-seat replay."""
    latest = monitor_accounts.baseline(state, 'fps') or {}
    played = series.played_identity('fps', focus)
    if not latest or not played or any(latest.get(k) != played[k] for k in ('version_id', 'bundle_sha256')):
        return
    yield from _find_archives_by_sha256(played['bundle_sha256'], state=state, focus=focus)


def monitored_reference(state, focus, observation, *, research_only=False):
    """Bind a verified runtime reference to the monitored account's latest own-seat replay."""
    played = series.played_identity('fps', focus)
    if (not played or monitor_accounts.baseline_issue(state, 'fps', played)
            or observation['status'] != 'verified_runtime_observation'
            or (observation['version_id'], observation['source_hash']) != (played['version_id'], played['bundle_sha256'])
            or observation['round_wins'] != focus.get('round_wins')):
        raise ValueError('Waiting for a healthy own-seat replay matching the monitored FPS version and result.')
    latest = monitor_accounts.baseline(state, 'fps') or {}
    protected = latest['protected_sha256'] if 'protected_sha256' in latest else None
    contract_id = latest.get('contract_id')
    error = None
    for path in monitored_archives(state, focus):
        try:
            return fps_plan.played_research_reference(
                path.read_bytes(), version_id=played['version_id'], bundle_sha256=played['bundle_sha256'],
                match_id=focus['match_id'], research_only=research_only,
                contract_id=contract_id, protected_sha256=protected)
        except (OSError, ValueError, KeyError, TypeError, SyntaxError) as exc:
            error = str(exc)
    if error:
        raise ValueError('The saved FPS ZIP failed local runtime checks. ' + error)
    raise ValueError('Save the original played FPS ZIP as '
                     f"state/releases/by-sha256/{played['bundle_sha256']}.zip.")


def played_research_reference(state, focus, observation, *, research_only=True):
    """Bind a local research reference to the selected account's latest replay."""
    return monitored_reference(state, focus, observation, research_only=research_only)


def draft_study(state, draft):
    """Resolve and verify the monitored AGX runtime referenced by a draft, if any."""
    if not is_monitored_played(draft):
        return None
    provenance = (draft.get('fps_plan') or {}).get('reference') or {}
    version_id = provenance.get('agx_version_id')
    bundle_sha = provenance.get('bundle_sha256')
    match_id = provenance.get('played_match_id')
    if not (version_id and bundle_sha and match_id):
        raise ValueError('Monitored FPS draft lacks the verified build reference')
    contract_id = provenance.get('agx_contract_id')
    research_only = bool(provenance.get('research_only'))
    expected_protected = None
    focus = None
    if state is not None:
        if 'fps_monitor_upload' in state:
            latest = monitor_accounts.baseline(state, 'fps') or {}
            if not latest:
                raise ValueError('Waiting for activation or verified play of a monitored FPS version.')
            if latest.get('version_id') != version_id or latest.get('bundle_sha256') != bundle_sha:
                raise ValueError(
                    f"The draft targets FPS version {version_id[:8]}, which differs from monitored active "
                    f"version {str(latest.get('version_id') or '')[:8]}.")
            if 'protected_sha256' in latest:
                expected_protected = latest['protected_sha256']
        slot = state.get('B' if state.get('phase') == 'play_B' else 'A') or {}
        focus = slot.get('last') or {}
    error = None
    for path in _find_archives_by_sha256(bundle_sha, state=state, focus=focus):
        try:
            return fps_plan.played_research_reference(
                path.read_bytes(), version_id=version_id, bundle_sha256=bundle_sha, match_id=match_id,
                research_only=research_only, contract_id=contract_id, protected_sha256=expected_protected)
        except (OSError, ValueError, KeyError, TypeError, SyntaxError) as exc:
            error = str(exc)
    if error:
        raise ValueError('The saved monitored FPS baseline ZIP failed checks: ' + error)
    raise ValueError(f'Missing original monitored FPS baseline ZIP state/releases/by-sha256/{bundle_sha}.zip.')


def require_draft_runtime(state, identity, *, draft=None, study=None, agent_id=None):
    """Verify gameplay files against the verified monitored runtime or operator pin."""
    if study is None and draft is not None:
        study = draft_study(state, draft)
    target_agent = agent_id if agent_id is not None else (shared_agent_id(state) if state is not None else None)
    if study is not None:
        fps_plan.require_protected_runtime(
            target_agent, identity,
            expected=study.identity['protected_sha256'],
            version_label=study.identity['reference'].get('agx_version_id'))
        return study
    if state is not None and 'fps_monitor_upload' in state:
        latest = monitor_accounts.baseline(state, 'fps') or {}
        if 'protected_sha256' in latest:
            fps_plan.require_protected_runtime(
                target_agent, identity,
                expected=latest['protected_sha256'],
                version_label=latest.get('version_id'))
            return None
    fps_plan.require_protected_runtime(target_agent, identity)
    return None


def planning_context(cfg, state):
    from coach import fps_live_budget, upload_control

    slot = state['B' if state.get('phase') == 'play_B' else 'A']
    focus = slot.get('last') or {}
    trace = focus.get('training') or {}
    files = ('fps_plan.py', 'fps_plan_evidence.py', 'fps_plan_workflow.py', 'fps_plan_guidance.py',
             'fps_plan_metrics.py', 'fps_plan_lifecycle.py',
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
    trace_path = fps_live_budget._verified_release_trace(focus)
    export = [trace.get(key) for key in ('status', 'sha256', 'file_size', 'file_mtime_ns')]
    releases = hashlib.sha256(json.dumps({
        'releases': state.get('release_identities') or [],
        'counted': (state.get('counted_series') or {}).get('releases') or [],
    }, sort_keys=True).encode()).hexdigest()
    return [SCHEMA, POLICY_VERSION, focus.get('match_id'), trace.get('sha256'), selected.get('bundle_sha256'),
            getattr(cfg, 'llm_provider', None), getattr(cfg, 'omlx_model', None), policy, replay, situation_key,
            fps_peek_preaim_baseline.identity(), fps_ct_hold_baseline.identity(reference_sha), pin,
            outcomes.outcome('fps', focus), archive_dependency(state, focus), export,
            str(trace_path) if trace_path is not None else None, releases,
            _evaluator_key(), _fixture_key(), validation_policy.view('fps'),
            state.get('fps_retry_generation'), state.get('improvement_plan_generation'),
            bool(upload_control.local_rsi_enabled('fps')), bool(upload_control.monitoring_only()),
            monitor_accounts.baseline(state, 'fps'), monitor_accounts.baseline_issue(state, 'fps')]


def _played_plan(state, focus, reference, hosted):
    if hosted['status'] != 'verified_runtime_observation':
        return None
    if hosted['source_hash'] == reference.identity['bundle_sha256']:
        return reference.book, reference.bundle
    paths = [path for path, _ in series.played_bundles(state, 'fps', focus)]
    paths.extend(monitored_archives(state, focus))
    for path in paths:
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
        raise ValueError(
            'Choose an evidenced tactical field directly as a top-level JSON key '
            '(for example {"map_id": "<map_id>", "<field_from_allowed_choices>": <value>, ...}); '
            'do not use "decision", "field"/"value", or "changed_field"/"proposed_value" wrapper keys.'
        )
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


def _compact_prompt_evidence(hosted):
    """Swap detailed local artifacts for references when the prompt exceeds its byte limit."""
    evidence = dict(hosted)
    omitted = []
    trace = str(evidence.get('trace_path') or evidence.get('match_id') or '')
    for key in DETAILED_EVIDENCE:
        if key in evidence:
            evidence[key] = {'omitted_for_prompt_budget': True, 'artifact': trace}
            omitted.append(key)
    review = evidence.get('match_review')
    rows = review.get('own_live_rounds') if isinstance(review, dict) else None
    if isinstance(rows, list) and len(rows) > 20:
        anchors = [row for row in rows
                   if any(fps_plan_guidance.supports(lever, row)
                          for lever in fps_plan_guidance.PLAN_SIGNALS)]
        keep = {row['round']: row for row in anchors + rows[-10:]}
        evidence['match_review'] = {**review, 'own_live_rounds': [keep[key] for key in sorted(keep)]}
        omitted.append(f'own_live_rounds:{len(rows)}->{len(keep)}')
    return evidence, omitted


def _spent_tokens(usage):
    if not isinstance(usage, dict):
        return 0
    tokens = usage.get('completion_tokens')
    if type(tokens) is not int:
        details = usage.get('completion_tokens_details') or {}
        tokens = details.get('reasoning_tokens') if isinstance(details, dict) else 0
    return tokens if type(tokens) is int else 0


def _record_attempt(inference, record):
    cap = record.get('max_tokens')
    record['max_tokens_policy'] = 'provider_default' if cap is None else 'explicit'
    inference['attempts'].append(record)
    inference['calls'] += 1
    inference['prompt_bytes'] += record.get('prompt_bytes') or 0
    if cap is None:
        inference['max_tokens_omitted'] = inference.get('max_tokens_omitted', 0) + 1
        if inference.get('max_tokens') in (None, 0) and not any(item.get('max_tokens') is not None for item in inference['attempts']):
            inference['max_tokens'] = None
    else:
        inference['max_tokens'] = (inference.get('max_tokens') or 0) + cap
    omitted = inference.get('max_tokens_omitted', 0)
    if omitted == 0:
        inference['max_tokens_policy'] = 'explicit'
    elif omitted == inference['calls']:
        inference['max_tokens_policy'] = 'provider_default'
    else:
        inference['max_tokens_policy'] = 'mixed'
    inference['seconds'] = round(inference['seconds'] + (record.get('seconds') or 0), 3)
    if record.get('input_tokens') is not None:
        inference['input_tokens'] += record['input_tokens']
    inference['retry_tokens'] += record.get('retry_tokens') or 0


def _proposal_call(cfg, messages, max_tokens, stage, inference):
    from coach import loop

    record = {'stage': stage, 'max_tokens': max_tokens,
              **prompt_usage(cfg, cfg.omlx_model, messages)}
    if record['prompt_bytes'] > PROMPT_BYTE_LIMIT:
        raise _InferenceBlocked('FPS prompt exceeds the hard input byte limit after compaction', kinds=['input_overflow'])
    resources = inference.get('epoch_resources')
    if resources is not None:
        if resources.get('llm_attempts', 0) >= fps_plan_lifecycle.RESEARCH_BUDGET['llm_attempts']:
            raise _InferenceBlocked('The evidence epoch exhausted its model request allowance', kinds=['budget_exhausted'])
        resources['llm_attempts'] = resources.get('llm_attempts', 0) + 1
    started = time.monotonic()
    try:
        raw = loop.chat_json(cfg.omlx_url, cfg.omlx_model, messages, cfg.omlx_key,
                             max_tokens=max_tokens, think=False, label='fps · tactical plan')
    except OmlxError as exc:
        record.update(kind=getattr(exc, 'kind', 'model_error'), error=str(exc)[:300],
                      seconds=round(time.monotonic() - started, 3),
                      retry_tokens=_spent_tokens(getattr(exc, 'usage', None)))
        _record_attempt(inference, record)
        raise
    record.update(seconds=round(time.monotonic() - started, 3),
                  response_bytes=len(json.dumps(raw, ensure_ascii=False).encode()))
    _record_attempt(inference, record)
    return raw


def _bounded_raw(cfg, plan, choices, hosted, history, qualification, feedback, inference):
    """At most one recovery request for any transport failure sequence."""
    messages = fps_plan_messages(plan, choices, hosted, history, qualification, feedback)
    measured = prompt_usage(cfg, cfg.omlx_model, messages)
    evidence, omitted = _compact_prompt_evidence(hosted)
    compact = fps_plan_messages(plan, choices, evidence, history, qualification, feedback)
    compact_bytes = prompt_usage(cfg, cfg.omlx_model, compact)['prompt_bytes']
    can_compact = bool(omitted and compact_bytes < measured['prompt_bytes'])
    if measured['prompt_bytes'] > PROMPT_BYTE_LIMIT and can_compact:
        messages = compact
        inference['prompt_compaction'] = {'omitted': omitted, 'bytes_before': measured['prompt_bytes'],
                                          'bytes_after': compact_bytes}
    try:
        return _proposal_call(cfg, messages, PROPOSAL_MAX_TOKENS, 'normal', inference)
    except OmlxTransportError as exc:
        if isinstance(exc, OmlxPromptBudgetError):
            if not can_compact or messages == compact:
                raise _InferenceBlocked('the model rejected the input budget and no further compaction is possible',
                                        kinds=['input_overflow']) from exc
            recovery, tokens, stage = compact, PROPOSAL_MAX_TOKENS, 'input_recovery'
            inference.setdefault('prompt_compaction', {'omitted': omitted, 'bytes_before': measured['prompt_bytes'],
                                                       'bytes_after': compact_bytes})
        elif isinstance(exc, (OmlxOutputBudgetError, OmlxOutputExhaustedError)):
            recovery = messages + [{'role': 'user', 'content': RECOVERY_CONTRACT}]
            tokens, stage = RECOVERY_MAX_TOKENS, 'reduced_contract'
        elif getattr(exc, 'retryable', True):
            recovery, tokens, stage = messages, PROPOSAL_MAX_TOKENS, 'transient_retry'
        else:
            raise _InferenceBlocked(str(exc)[:300], kinds=[exc.kind]) from exc
        try:
            return _proposal_call(cfg, recovery, tokens, stage, inference)
        except OmlxTransportError as again:
            raise _InferenceBlocked('bounded recovery failed: ' + str(again)[:200],
                                    kinds=[exc.kind, again.kind]) from again


def _fallback_target(choices, plan, map_id, review):
    """Deterministic one-field hypothesis when bounded inference is blocked.

    It cites verified supporting rounds and still passes the normal apply,
    scope, assess and attempt-record path; it never bypasses qualification.
    """
    fields = plan['map_profiles'][map_id]
    for lever in sorted(choices):
        rounds = [row['round'] for row in review['own_live_rounds']
                  if fps_plan_guidance.supports(lever, row)]
        if len(rounds) < 2:
            continue
        current = fields[lever]
        value = next((item for item in choices[lever] if item != current), None)
        if value is None:
            continue
        raw = {
            'map_id': map_id, lever: value, 'evidence_rounds': rounds[:3],
            'name': f'fallback {lever}',
            'thesis': f'Change {lever} from {current} to {value}; measure the paired effect on the cited rounds.',
            'observed_weakness': f'The cited verified rounds recur on {lever}.',
            'expected_improvement': f'Paired trials should show a gain after {lever}={value}.',
            'falsifier': f'No paired gain, or a lost completion or defuse, after {lever}={value}.',
        }
        try:
            _guided_target(raw, review)
        except ValueError:
            continue
        return raw
    return None


FIRST_CONTACT_STALL_MIN_S = 0.25
FIRST_CONTACT_ALIGNED_YAW_DEG = 35.0
FIRST_CONTACT_WIDE_STALL_MIN_S = 0.50


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _first_contact_stalled(row):
    if 'first_fire_request_s' in row:
        return False
    contact = row.get('first_contact') or {}
    if not contact.get('weapon_ready_on_first_visible'):
        return False
    visible_s = contact.get('continuous_visible_s')
    if not _number(visible_s):
        return False
    yaw_error = contact.get('yaw_error_deg')
    min_s = (FIRST_CONTACT_WIDE_STALL_MIN_S
             if _number(yaw_error) and yaw_error > FIRST_CONTACT_ALIGNED_YAW_DEG
             else FIRST_CONTACT_STALL_MIN_S)
    return visible_s >= min_s


def _caution_needed(outcome, benchmark):
    if outcome == 'win':
        return True
    if not isinstance(benchmark, dict):
        return outcome == 'draw'
    if benchmark.get('is_top_frag') is True:
        return True
    if benchmark.get('team_leading_damage') and benchmark.get('team_leading_kills'):
        return True
    if benchmark.get('strong_hltv') is True:
        return True
    if outcome == 'draw':
        if benchmark.get('status') != 'verified':
            return True
        kd = benchmark.get('kd_ratio')
        adr = benchmark.get('adr')
        if kd is not None and kd < 0.90 and (adr is None or adr < 65.0):
            return False
        return True
    return False


def contribution(focus):
    evidence = fps_contribution.benchmark(focus)
    if evidence['status'] != 'verified':
        return evidence
    public = focus['public_analysis']
    seat = focus['seat']
    peers = [row for row in public['players'] if row['seat'] // 5 == seat // 5]
    own = next(row for row in peers if row['seat'] == seat)
    evidence.update({field: own[field] for field in
                     ('deaths', 'assists', 'hp_damage', 'opening_kills', 'opening_deaths', 'deaths_without_firing')
                     if field in own})
    own_dmg = own.get('hp_damage')
    evidence['team_leading_damage'] = (_number(own_dmg) and own_dmg > 0
        and all(_number(row.get('hp_damage')) and own_dmg >= row['hp_damage'] for row in peers))
    evidence['team_leading_kills'] = own['kills'] > 0 and all(own['kills'] >= row['kills'] for row in peers)
    deaths = own.get('deaths')
    if type(deaths) is int and deaths >= 0:
        evidence['kd_ratio'] = round(own['kills'] / max(1, deaths), 3)
    rw = focus.get('round_wins')
    if isinstance(rw, list) and len(rw) == 2 and all(type(item) is int and item >= 0 for item in rw) and sum(rw) > 0:
        rounds_played = sum(rw)
        evidence['rounds_played'] = rounds_played
        if _number(own_dmg) and own_dmg >= 0:
            evidence['adr'] = round(own_dmg / rounds_played, 2)
    kd = evidence.get('kd_ratio')
    adr = evidence.get('adr')
    evidence['strong_hltv'] = bool(
        (kd is not None and kd >= 1.15 and (adr is None or adr >= 70.0))
        or (kd is not None and kd >= 1.00 and adr is not None and adr >= 75.0)
    )
    return evidence


def _reviewed_baseline(reference, metadata, *, study=None):
    if metadata.get('schema') == 1:
        return reference.book, reference.bundle
    baseline = metadata.get('baseline')
    if not isinstance(baseline, dict) or baseline.keys() != {'book', 'bundle_sha256', 'plan_sha256'}:
        raise ValueError('FPS plan lacks the reviewed tactical baseline')
    book = baseline['book']
    archive = fps_plan.build(book, source=reference.members['agent.py'], study=study)
    identity = fps_plan.verify(archive, book=book, digest=baseline['bundle_sha256'], study=study)
    if (identity['bundle_sha256'] != baseline['bundle_sha256']
            or identity['plan_sha256'] != baseline['plan_sha256']):
        raise ValueError('FPS tactical baseline changed since review')
    return book, archive


def scope(snapshot, archive=None, *, study=None, state=None):
    """Join the saved book, source, receipt and actual candidate ZIP."""
    if study is None and is_monitored_played(snapshot):
        study = draft_study(state, snapshot)
    book = snapshot['strategy']
    metadata = snapshot.get('fps_plan') or {}
    schema = metadata.get('schema')
    reference = fps_plan.plan_reference(schema=schema, study=study)
    base_book, _ = _reviewed_baseline(reference, metadata, study=study)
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
    identity = fps_plan.verify(archive, book=book, digest=metadata.get('bundle_sha256'), study=study)
    expected = {**identity, **target}
    if schema != 1:
        expected['baseline'] = metadata['baseline']
    if identity['schema'] != schema or metadata != expected:
        raise ValueError('Selected FPS plan package or reference identity changed')
    return archive, identity


def classify_admission(tactical, *, experimental=None):
    """Classify local tactical evaluation into one of four explicit admission states."""
    if experimental is None:
        experimental = validation_policy.experimental('fps')
    ok = bool(tactical.get('ok'))
    admissible = bool(tactical.get('admissible'))
    gain = tactical.get('gain') is True
    qualified = bool(ok and admissible and gain)
    exp_ready = bool(ok and admissible and not qualified and experimental)
    if qualified:
        state = 'qualified_improvement'
    elif exp_ready:
        state = 'experimental_ready'
    elif ok and admissible:
        state = 'research_only'
    else:
        state = 'blocked'
    return {
        'state': state,
        'passed': qualified or exp_ready,
        'qualified_improvement': qualified,
        'experimental_ready': exp_ready,
        'admissible': admissible,
        'gain': gain,
    }


def _strong_paired_gain(assessment):
    if not isinstance(assessment, dict) or assessment.get('gain') is not True:
        return False
    if assessment.get('admissible') is not True:
        return False
    summary = assessment.get('summary')
    if not isinstance(summary, dict):
        return False
    if summary.get('opponent_free_objective_gain') is not True:
        return False
    if any(summary.get(key) for key in (
            'worse_pairs', 'lost_completions', 'lost_defuses_after_setup', 'material_retake_regressions')):
        return False
    opening = summary.get('opening_survival') or {}
    if opening.get('gain') is False:
        return False
    if any((row.get('regressions') or 0) > 0 for row in (opening.get('cohorts') or ()) if isinstance(row, dict)):
        return False
    return True


def publication_policy_issue(receipt, assessment, *, experimental=None):
    """Single source of truth for FPS publication eligibility checks."""
    assessment = assessment or {}
    if assessment.get('admissible') is False:
        return 'The current paired evaluation is not admissible for publication.'
    if experimental is None:
        experimental = validation_policy.experimental('fps')
    if receipt.get('caution') and (receipt.get('corroborated') is not True
                                   or assessment.get('gain') is not True):
        if not (experimental and _strong_paired_gain(assessment)):
            return 'The incumbent has strong results. Publication requires corroboration and a paired benefit.'
    return None


def assess(snapshot, focus, *, archive=None, study=None, splits=None):
    from coach import fps_engine_maps, fps_live_budget, fps_obstruction_trial, fps_plan_evidence, loop

    if study is None and is_monitored_played(snapshot):
        study = draft_study(None, snapshot)
    archive, identity = scope(snapshot, archive, study=study)
    book, code = snapshot['strategy'], snapshot['code']
    played_research = is_played_research(snapshot)
    report = ['PASS fps_plan_scope: ' + json.dumps(identity, sort_keys=True)]
    if not played_research:
        kwargs = {'archive': archive, 'preserve_peek': True, 'plan_only': True}
        if study is not None:
            kwargs['study'] = study
        passed, gate_report = loop.validate_candidate('fps', code, book, **kwargs)
        report.append(gate_report)
        if not passed:
            return False, '\n'.join(report), {}
    records = fps_engine_maps.maps()
    passed, runtime_report = fps_live_budget.release_check(archive, focus, records)
    report.append(runtime_report)
    if not passed:
        return False, '\n'.join(report), {}
    preserved = None
    if not played_research:
        preserved = fps_obstruction_trial.plan_preservation(
            archive, loop.STATE / 'fps-plan-preservation',
            **({'study': study} if study is not None else {}))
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
    reference = fps_plan.plan_reference(schema=identity['schema'], study=study)
    base_book, baseline_archive = _reviewed_baseline(reference, snapshot['fps_plan'], study=study)
    report.append('NOTE fps_reference_qualification: ' + json.dumps(reference.qualification, sort_keys=True))
    metadata = snapshot['fps_plan']
    kwargs = {'fields': metadata['fields']} if 'fields' in metadata else {}
    experiment = snapshot.get('experiment') or {}
    prediction = experiment.get('predicted_outcome')
    if prediction is None:
        text = ' '.join(str(experiment.get(key) or '') for key in ('hypothesis', 'expected_improvement'))
        if re.search(r'\b(damage|surviv\w*|first.contact|first.fire)\b', text, re.I):
            prediction = 'opening_survival'
    if prediction == 'opening_survival':
        kwargs['predicted_outcome'] = prediction
    if splits is not None:
        kwargs['splits'] = tuple(splits)
    if study is not None:
        kwargs['study'] = study
    tactical = fps_plan_evidence.evaluate(baseline_archive, archive, lever=metadata['lever'], records=records, **kwargs)
    if metadata.get('level') == 'L2':
        map_id = metadata['map_id']
        values = fps_plan.map_fields(book, map_id)
        tactical['constituents'] = {}
        for field in metadata['fields']:
            study_kwargs = {'study': study} if study is not None else {}
            constituent = fps_plan.apply_proposal(base_book, {'map_id': map_id, field: values[field]}, **study_kwargs)
            tactical['constituents'][field] = fps_plan_evidence.evaluate(
                baseline_archive, fps_plan.build(constituent, **study_kwargs), lever=field, fields=[field], records=records,
                **study_kwargs, **({'splits': tuple(splits)} if splits is not None else {}))
        if any(row.get('status') != 'measured' or row.get('errors') for row in tactical['constituents'].values()):
            tactical.update(ok=False, reason='A constituent could not be measured on the same incumbent.')
    admission = classify_admission(tactical)
    tactical['qualified_improvement'] = admission['qualified_improvement']
    tactical['experimental_trial'] = admission['experimental_ready']
    tactical['admission_state'] = admission['state']
    passed = admission['passed']
    verdict = {key: tactical.get(key) for key in ('lever', 'gain', 'admissible', 'qualified_improvement',
                                                  'experimental_trial', 'admission_state', 'reason',
                                                  'identity', 'summary')}
    report.append(('PASS' if passed else 'FAIL') + ' fps_plan_tactics: ' + json.dumps(verdict, sort_keys=True))
    return passed, '\n'.join(report), {**tactical, 'preservation': preserved}


def active_measured_choices(state, focus, reference, map_id):
    """Verified exact-pin match signals for on-demand active-package research.

    Inactive study references have a separate explicit offline path. Do not
    infer active-package diagnosis from an unrelated historical replay.
    """
    from coach import fps_live_budget
    agent_id = shared_agent_id(state)
    if not agent_id:
        return None
    pin = fps_plan.protected_runtime_pin(agent_id)
    provenance = reference.identity.get('reference') or {}
    if (not pin or pin.get('bundle_sha256') != reference.identity.get('bundle_sha256')
            or pin.get('agx_version_id') != provenance.get('agx_version_id')
            or reference.identity.get('schema') != fps_plan.TACTICAL_SCHEMA):
        return None
    fps_plan.require_protected_runtime(agent_id, reference.identity)
    if outcomes.outcome('fps', focus) not in ('win', 'loss', 'draw'):
        return None
    hosted = hosted_context(state, focus, reference)
    if (hosted.get('status') != 'verified_runtime_observation'
            or hosted.get('source_hash') != reference.identity['bundle_sha256']
            or hosted.get('version_id') != pin.get('agx_version_id')
            or hosted.get('round_wins') != focus.get('round_wins')):
        return None
    path = fps_live_budget._verified_release_trace(focus)
    if path is None or type(focus.get('team')) is not int or focus['team'] not in (0, 1):
        return None
    try:
        review = fps_plan_guidance.match_review(path, focus['team'], hosted['round_wins'],
                                                reference.book, provenance['bundle_sha256'])
    except (OSError, ValueError, TypeError, KeyError):
        return None
    if review is None or review.get('map_id') != map_id:
        return None
    return fps_plan_guidance.available_choices(review, fps_plan.plan_choices(reference.identity['schema']))


def research_measured(cfg, state, focus, measured, map_id, *, selection='llm', allow_active=False):
    """Select one verified measurement record and re-assess its exact ZIP.

    Local-only: requires the operator's local RSI opt-in, and either a verified
    inactive study release or explicit exact-pin verified match evidence.
    Never writes a publication receipt and never uploads. Caller
    metadata is not trusted: every record is digest-checked, candidate bytes are
    rebuilt, and the `safe` flag and outcome vector are recomputed before any
    candidate can be ranked or selected. Development selection stays on the
    declared development split so final holdout outcomes are not exposed.
    """
    from coach import fps_research, loop, upload_control

    if not upload_control.local_rsi_enabled('fps'):
        raise ValueError('Local FPS RSI has not been enabled.')
    reference = fps_plan.active_reference(shared_agent_id(state))
    study = reference if (reference.identity.get('reference') or {}).get('study_reference') is True else None
    active_choices = None
    if study is not None or not allow_active:
        fps_plan.require_study_reference(reference, measured['source_hash'])
    else:
        active_choices = active_measured_choices(state, focus, reference, map_id)
        if (not active_choices or measured['source_hash'] != reference.identity['bundle_sha256']
                or measured.get('evidence_id') != focus.get('match_id')):
            raise ValueError('Active measured research needs exact-pin verified match evidence and supported levers')
    schema = reference.identity['schema']
    if not fps_plan.is_map_schema(schema) or map_id not in reference.book['map_profiles']:
        raise ValueError('Measured research requires an approved public map_id')
    pool = fps_research.verify_pool(measured['candidates'], reference, map_id=map_id)
    if active_choices is not None:
        pool['eligible'] = [item for item in pool['eligible']
                            if set(item['record']['fields']) <= set(active_choices)]
    table = {'map_id': map_id, 'baseline': reference.book['map_profiles'][map_id],
             'candidates': fps_research.selection_table(pool['eligible']),
             'rejected': pool['rejected']}
    evidence_sha = hashlib.sha256(json.dumps(table, sort_keys=True).encode()).hexdigest()
    eligible_ids = {row['id'] for row in table['candidates']}
    attempts = [{key: row[key] for key in
                 ('lever', 'fields', 'value', 'accepted', 'selection', 'gain', 'result', 'measured')
                 if key in row} for row in (state.get('fps_plan_attempts') or [])[-6:]]
    cost = {'selection_calls': 0, 'prompt_bytes': 0, 'response_bytes': 0, 'selection_seconds': 0.0}
    feedback = None
    experiment = None

    def chooser(payload):
        nonlocal feedback, experiment
        for _ in range(2):
            messages = fps_measured_messages(map_id, table['baseline'], payload['candidates'], attempts,
                                             reference.qualification, feedback)
            started = time.monotonic()
            try:
                raw = loop.chat_json(cfg.omlx_url, cfg.omlx_model, messages, cfg.omlx_key,
                                     max_tokens=1000, think=False, label='fps · measured plan')
            except OmlxTransportError as exc:
                if not (isinstance(exc, (OmlxOutputBudgetError, OmlxOutputExhaustedError))
                        or 'output budget' in str(exc)):
                    raise
                raw = loop.chat_json(cfg.omlx_url, cfg.omlx_model, messages, cfg.omlx_key,
                                     max_tokens=RECOVERY_MAX_TOKENS, think=False, label='fps · measured plan')
            cost['selection_calls'] += 1
            cost['prompt_bytes'] += len(json.dumps(messages, ensure_ascii=False).encode())
            cost['response_bytes'] += len(json.dumps(raw, ensure_ascii=False).encode())
            cost['selection_seconds'] = round(cost['selection_seconds'] + time.monotonic() - started, 3)
            try:
                if isinstance(raw, dict) and set(raw) == {'decision', 'reason'} and raw['decision'] == 'no_change':
                    return None
                if not isinstance(raw, dict) or raw.get('decision') != 'select':
                    raise ValueError('Return select with a verified candidate_id or no_change')
                if raw.get('candidate_id') not in eligible_ids:
                    raise ValueError('Choose a candidate_id from the verified eligible list')
                experiment = {key: _decision_text(raw, key) for key in
                              ('name', 'thesis', 'expected_improvement', 'falsifier')}
                if len(experiment['name']) > 48:
                    raise ValueError('Keep the experiment name to 48 characters')
                return raw['candidate_id']
            except (TypeError, ValueError) as exc:
                feedback = str(exc)
        raise OmlxError('FPS measured selection failed validation: ' + str(feedback))

    choice = fps_research.select(pool, reference, mode='deterministic' if selection == 'greedy' else 'llm',
                                 chooser=chooser, table=table['candidates'])
    if choice['status'] != 'selected':
        return (None, 'NOTE fps_plan_tactics: ' + choice['reason'],
                {'status': 'measured_' + choice['status'], 'map_id': map_id, 'cost': cost,
                 'rejected': choice.get('rejected') or []}, choice['status'])
    picked = choice['item']
    record = picked['record']
    if experiment is None:
        experiment = {'name': f"measured {record['lever']}",
                      'thesis': 'Highest-ranked verified candidate measured on the development split.',
                      'expected_improvement': 'A reproduced paired improvement with no lost completion or defuse.',
                      'falsifier': 'The independent final-split trial shows no gain or a lost completion.'}
    experiment['predicted_outcome'] = 'objective_progress'
    full = copy.deepcopy(picked['book'])
    archive = picked['archive']
    identity = picked['identity']
    base_identity = fps_plan.verify(reference.bundle, book=reference.book, study=reference)
    target = _target(schema, reference.book, full)
    snapshot = {'strategy': full, 'code': reference.members['agent.py'].decode(), 'author': 'omlx',
                'peek_preservation_required': True, 'validation_stage': STAGE, 'match_validated': False,
                'fps_plan': {**identity, **target,
                             'baseline': {'book': reference.book, 'bundle_sha256': base_identity['bundle_sha256'],
                                          'plan_sha256': base_identity['plan_sha256']}},
                'source_match_id': measured.get('evidence_id'),
                'revision': int((state.get('draft') or {}).get('revision') or 0) + 1,
                'experiment': {**target, 'value': record['value'], 'hypothesis': experiment['thesis'],
                               **experiment, 'measured_candidate': record['id'], 'selection_source': selection,
                               'measured_evidence_sha256': evidence_sha},
                'measured': {'map_id': map_id, 'candidate_id': record['id'], 'evidence_sha256': evidence_sha,
                             'measurement_sha256': record['measurement_sha256'], 'selection': selection,
                             'verification': {'measured': len(measured['candidates']),
                                              'verified': len(pool['verified']),
                                              'eligible': len(pool['eligible']),
                                              'rejected': len(pool['rejected'])},
                             'cost': cost},
                'upload_requested': False, 'at': datetime.now(timezone.utc).isoformat()}
    if (played := series.played_identity('fps', focus)) and played['bundle_sha256'] == base_identity['bundle_sha256']:
        snapshot['played_parent'] = {**played, 'match_id': focus['match_id'], 'seat': focus['seat']}
    snapshot['id'] = loop.draft_id(snapshot)
    started = time.monotonic()
    runtime_focus = ({key: focus[key] for key in ('training', 'match_id', 'seat')} if study is None else {})
    passed, report, tactical = assess(snapshot, runtime_focus, archive=archive, study=study,
                                      splits=(fps_research.SELECTION_SPLIT,))
    if tactical.get('qualified_improvement') is False:
        passed = False
        report += '\nFAIL fps_measured_qualification: Final assessment did not establish an admissible gain.'
    cost['assess_seconds'] = round(time.monotonic() - started, 3)
    cost['evaluation_pairs'] = (1 + len(tactical.get('constituents') or {})) if tactical.get('status') else 0
    snapshot.update(ready=passed, report=report, assessment=tactical,
                    publication={'eligible': False, 'reason': 'Local measured research is not publication evidence'})
    state['fps_plan_attempts'] = (state.get('fps_plan_attempts') or []) + [{
        'draft_id': snapshot['id'], **target, 'value': record['value'], 'accepted': passed,
        'blockers': sorted(loop.failed_checks(report)),
        'reference_sha256': reference.identity['reference']['bundle_sha256'],
        'baseline_plan_sha256': base_identity['plan_sha256'], 'bundle_sha256': identity['bundle_sha256'],
        'candidate_plan_sha256': identity['plan_sha256'], 'source_match_id': snapshot['source_match_id'],
        'experiment': snapshot['experiment'], 'incumbent': reference.book,
        'selection': 'research_only' if passed else 'rejected',
        'measured': {'candidate_id': record['id'], 'evidence_sha256': evidence_sha, 'selection': selection,
                     'measurement_sha256': record['measurement_sha256'],
                     'safe_candidates': len(pool['eligible']), 'measured_candidates': len(measured['candidates']),
                     'verified_candidates': len(pool['verified']),
                     'rejected_candidates': pool['rejected'][:8]},
        'cost': cost, 'gain': tactical.get('gain'), 'summary': tactical.get('summary'),
        'result': tactical.get('reason') or report.splitlines()[-1][:500]}]
    hosted = {'status': 'measured_research', 'match_id': measured.get('evidence_id'), 'map_id': map_id,
              'selection': selection, 'candidate_id': record['id'], 'cost': cost}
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
                {'status': 'monitoring_only', 'match_id': focus.get('match_id'),
                 'research_status': fps_plan_lifecycle.wait_state('monitoring_only', {'status': 'monitoring_only'})},
                'monitoring_only')

    outcome = outcomes.outcome('fps', focus)
    if focus.get('status') == 'failed':
        fault = focus.get('reason') or focus.get('error') or 'runtime cause requires review'
        return (None, 'NOTE fps_plan_tactics: Match failed. Review retained runtime evidence.',
                {'status': 'match_failed', 'match_id': focus.get('match_id'), 'fault': fault}, 'manual_review')
    if reason := monitor_accounts.baseline_issue(state, 'fps', series.played_identity('fps', focus) or {}):
        hosted = {'status': EVIDENCE_HOLD, 'match_id': focus.get('match_id'), 'reason': reason}
        if monitor_issue := monitor_accounts.retryable_issue(state, 'fps'):
            hosted.update(monitor_retryable=True, monitor_status=monitor_issue['status'],
                          retry_at=monitor_issue.get('retry_at'))
        return (None, 'NOTE fps_plan_tactics: ' + reason, hosted, 'need_evidence')
    monitored = 'fps_monitor_upload' in state
    reference = study = played = None
    try:
        agent_id = shared_agent_id(state)
        approved = fps_plan.research_reference(agent_id, monitored=monitored)
        fps_plan.require_protected_runtime(agent_id, approved.identity)
        reference = approved
    except (OSError, ValueError) as exc:
        if not monitored:
            return (None, 'FAIL fps_plan_runtime_freeze: ' + str(exc),
                    {'status': RUNTIME_HOLD, 'match_id': focus.get('match_id')}, 'no_change')
    if (monitored or (reference and fps_plan.is_map_schema(reference.identity['schema']))) and outcome not in ('win', 'loss', 'draw'):
        return (None, 'NOTE fps_plan_tactics: Waiting for a completed FPS match.',
                {'status': EVIDENCE_HOLD, 'match_id': focus.get('match_id')}, 'need_evidence')
    if client is not None and focus.get('status') == 'succeeded' and focus.get('match_id'):
        focus['training'] = training.read(client, 'fps', focus, background=True) or focus.get('training')
        watched = state.get('B' if state.get('phase') == 'play_B' else 'A') or {}
        if (watched.get('last') or {}).get('match_id') == focus['match_id']:
            watched['last']['training'] = focus['training']
    if monitored:
        observation = _verified_observation(focus)
        if observation['status'] == 'faulted_export':
            reason = 'The own-seat replay records a runtime fault or empty active actions.'
            return None, 'NOTE fps_plan_tactics: ' + reason, {**observation, 'reason': reason}, 'manual_review'
        observed = {**(series.played_identity('fps', focus) or {}),
                    'version_id': observation.get('version_id'), 'bundle_sha256': observation.get('source_hash')}
        if observation['status'] != 'verified_runtime_observation':
            reason = 'Waiting for a healthy, verified own-seat export.'
        elif monitor_accounts.baseline_issue(state, 'fps', observed):
            reason = 'Waiting for a verified own-seat export of the monitored FPS version.'
        elif observation['round_wins'] != focus.get('round_wins'):
            reason = 'The verified replay score differs from the official result. Waiting for matching evidence.'
        else:
            reason = None
        if reason:
            return (None, 'NOTE fps_plan_tactics: ' + reason,
                    {**observation, 'trace_status': observation['status'], 'status': EVIDENCE_HOLD, 'reason': reason},
                    'need_evidence')
        if reference and fps_plan.is_map_schema(reference.identity['schema']):
            hosted = _attribute(state, observation, reference)
            played = _played_plan(state, focus, reference, hosted)
        if played is None:
            try:
                study = monitored_reference(state, focus, observation, research_only=local_review)
            except ValueError as exc:
                reason = str(exc)
                return (None, 'NOTE fps_plan_tactics: ' + reason,
                        {**observation, 'trace_status': observation['status'], 'status': EVIDENCE_HOLD, 'reason': reason},
                        'need_evidence')
            reference = study
            hosted = {**observation, 'played_name': reference.book.get('name'),
                      **({'research_only': True} if local_review else {'monitored_played': True})}
            played = reference.book, reference.bundle
    else:
        hosted = hosted_context(state, focus, reference)
    schema = reference.identity['schema']
    reference_sha = reference.identity['reference']['bundle_sha256']
    guided = fps_plan.is_map_schema(schema)
    if local_review and not monitored and schema != fps_plan.TACTICAL_SCHEMA:
        return (None, 'FAIL fps_plan_runtime_freeze: Local FPS RSI requires a Schema 4 plan.',
                {'status': RUNTIME_HOLD, 'match_id': focus.get('match_id')}, 'no_change')
    research_only = local_review
    study_kwargs = {'study': study} if study is not None else {}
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
        played = played or _played_plan(state, focus, reference, hosted)
        if hosted['status'] != 'verified_runtime_observation':
            reason = 'Waiting for a healthy, verified own-seat export.'
        elif played is None:
            if state.get('fps_monitor_upload'):
                digest = hosted['source_hash']
                reason = f'The own-seat replay is verified. Save its original ZIP as state/releases/by-sha256/{digest}.zip.'
                if next(monitored_archives(state, focus), None) is not None:
                    reason = 'The saved FPS ZIP failed the exact archive or protected gameplay checks.'
            else:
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
        base_archive = fps_plan.build(base_book, source=reference.members['agent.py'], **study_kwargs)
    base_identity = fps_plan.verify(base_archive, book=base_book, **study_kwargs)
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
    plan = fps_plan.validate_book(base_book, **study_kwargs)
    choices = fps_plan.plan_choices(schema)
    epoch_rows, stale_rows, epoch = [], [], fps_plan_lifecycle.evidence_epoch(hosted)
    budget = None
    resources = None
    duplicate_rows = []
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
            stalled = [row for row in review['own_live_rounds'] if _first_contact_stalled(row)]
            if len(stalled) >= 2:
                hosted['foundation_review'] = {
                    'level': 'L3', 'component': 'first-contact firing',
                    'observed_weakness': 'Repeated uninterrupted visible contacts with a ready weapon and no fire request.',
                    'qualification_test': 'Replay the cited own-seat contact prefixes and verify the firing decision against weapon readiness.',
                    'evidence_rounds': [row['round'] for row in stalled],
                }
                hosted['research_status'] = fps_plan_lifecycle.wait_state(
                    'manual_review', hosted, choices=choices, rows=epoch_rows)
                return None, 'NOTE fps_plan_tactics: First-contact firing needs manual qualification.', hosted, 'manual_review'
            hosted['research_status'] = fps_plan_lifecycle.wait_state(
                'no_change', hosted, choices=choices, rows=epoch_rows)
            return None, 'NOTE fps_plan_tactics: Verified rounds show no recurring actionable tactical weakness.', hosted, 'no_change'
        epoch_rows, stale_rows, epoch = fps_plan_lifecycle.epoch_attempts(state, hosted, reference_sha)
        duplicate_rows = [row for row in state.get('fps_plan_duplicates') or []
                          if row.get('evidence_epoch') == epoch and row.get('match_id') == hosted['match_id']]
        initial = fps_plan_lifecycle.budget_status(epoch_rows, duplicates=len(duplicate_rows))
        resources = state.setdefault('fps_plan_resources', {}).setdefault(reference_sha + ':' + epoch, {
            'llm_attempts': initial['used']['attempts'], 'evaluations': initial['used']['evaluations']})
        budget = fps_plan_lifecycle.budget_status(epoch_rows, duplicates=len(duplicate_rows), resources=resources)
        hosted['research_budget'] = budget
        hosted['stale_attempts'] = len(stale_rows)
        if budget['exhausted']:
            hosted['research_status'] = fps_plan_lifecycle.wait_state(
                'budget_exhausted', hosted, budget=budget, choices=choices, rows=epoch_rows,
                stale=len(stale_rows))
            return None, ('NOTE fps_plan_tactics: This evidence epoch exhausted its bounded research budget; '
                          'it reopens when new official evidence arrives.'), hosted, 'budget_exhausted'
        previous_decision = (state.get('fps_planning') or {}).get('decision')
        if (budget['used']['hypotheses'] >= fps_plan_lifecycle.BASE_HYPOTHESIS_ALLOWANCE
                or previous_decision in ('duplicate', 'rejected', 'research_retained')):
            allowed = fps_plan_lifecycle.alternatives(choices, epoch_rows, [row.get('fields') for row in duplicate_rows])
            choices = {field: choices[field] for field in allowed}
            if not choices:
                hosted['reason'] = 'No untried supported hypothesis family remains in this evidence epoch.'
                hosted['research_status'] = fps_plan_lifecycle.wait_state('no_change', hosted, budget=budget,
                                                                           choices=choices, rows=epoch_rows)
                return None, 'NOTE fps_plan_tactics: ' + hosted['reason'], hosted, 'no_change'
    feedback = None
    cited = None
    experiment = {}
    history = [{key: row[key] for key in ('source_match_id', 'map_id', 'lever', 'fields', 'value',
                                          'accepted', 'selection', 'gain', 'result') if key in row}
               for row in previous[-6:]]
    inference = {'calls': 0, 'prompt_bytes': 0, 'input_tokens': 0, 'max_tokens': None,
                 'max_tokens_policy': 'provider_default', 'max_tokens_omitted': 0,
                 'seconds': 0.0, 'retry_tokens': 0, 'attempts': [], 'epoch_resources': resources}
    for round_index in range(fps_plan_lifecycle.MAX_PROPOSAL_ROUNDS):
        cited = None
        experiment = {}
        for _ in range(2):
            try:
                raw = _bounded_raw(cfg, plan, choices, hosted, history, reference.qualification,
                                   feedback, inference)
            except _InferenceBlocked as exc:
                inference['blocked'] = {'reason': str(exc), 'kinds': exc.kinds}
                hosted['inference'] = inference
                hosted['reason'] = 'inference blocked: ' + str(exc)
                if 'budget_exhausted' in exc.kinds:
                    budget = fps_plan_lifecycle.budget_status(epoch_rows, duplicates=len(duplicate_rows), resources=resources)
                    hosted['research_status'] = fps_plan_lifecycle.wait_state('budget_exhausted', hosted, budget=budget,
                                                                             choices=choices, rows=epoch_rows)
                    return None, 'NOTE fps_plan_tactics: ' + hosted['reason'], hosted, 'budget_exhausted'
                fallback = _fallback_target(choices, plan, map_id, review) if guided else None
                if fallback is None:
                    hosted['research_status'] = fps_plan_lifecycle.wait_state(
                        'inference_blocked', hosted, budget=budget,
                        choices=choices if guided else None,
                        rows=epoch_rows if guided else (), stale=len(stale_rows) if guided else 0)
                    return (None, 'NOTE fps_plan_tactics: Inference is blocked by the configured model; '
                            'the incumbent is retained. ' + str(exc), hosted, 'inference_blocked')
                lever = next(iter(fallback.keys() & fps_plan_guidance.PLAN_SIGNALS.keys()))
                inference['fallback'] = {'reason': str(exc), 'kinds': exc.kinds, 'lever': lever}
                raw = fallback
            except OmlxError as exc:
                if not isinstance(exc, (OmlxMalformedJsonError, OmlxJsonConflict)) and not str(exc).startswith('oMLX JSON failed:'):
                    raise
                feedback = 'Return one valid JSON object containing the plan delta.'
                continue
            hosted['inference'] = inference
            if isinstance(raw, dict) and set(raw) == {'decision', 'reason'} and raw['decision'] == 'no_change':
                reason = raw['reason']
                if isinstance(reason, str) and reason.strip():
                    hosted['research_status'] = fps_plan_lifecycle.wait_state(
                        'no_change', hosted, budget=budget if guided else None,
                        choices=choices if guided else None, rows=epoch_rows if guided else (),
                        stale=len(stale_rows) if guided else 0)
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
                    hosted['research_status'] = fps_plan_lifecycle.wait_state(
                        'manual_review', hosted, budget=budget, choices=choices, rows=epoch_rows,
                        stale=len(stale_rows))
                    return None, 'NOTE fps_plan_tactics: Manual review. ' + finding['observed_weakness'], hosted, 'manual_review'
            try:
                experiment = {}
                if guided:
                    cited = _guided_target(raw, review)
                    if (raw.keys() & fps_plan_guidance.PLAN_SIGNALS.keys()) - choices.keys():
                        raise ValueError('Choose only fields with verified recurring signals')
                    experiment = {key: _decision_text(raw, key) for key in
                                  ('observed_weakness', 'expected_improvement', 'falsifier')}
                    prediction = raw.get('predicted_outcome')
                    if prediction is None:
                        claim = experiment['expected_improvement'] + ' ' + str(raw.get('thesis') or '')
                        prediction = ('opening_survival' if re.search(
                            r'\b(damage|surviv\w*|first.contact|first.fire)\b', claim, re.I) else 'objective_progress')
                    if prediction not in ('opening_survival', 'objective_progress'):
                        raise ValueError('Choose opening_survival or objective_progress as predicted_outcome')
                    experiment['predicted_outcome'] = prediction
                    related = raw.get('coordination')
                    if len(raw.keys() & choices.keys()) == 2:
                        experiment['coordination'] = _decision_text(raw, 'coordination')
                    elif related is not None:
                        raise ValueError('Coordination is reserved for an L2 pair')
                    raw = {key: value for key, value in raw.items()
                           if key not in {'evidence_rounds', *experiment}}
                book = fps_plan.apply_proposal(base_book, raw, **study_kwargs)
                break
            except (ValueError, TypeError, KeyError) as exc:
                feedback = str(exc)
        else:
            if guided:
                hosted['reason'] = 'FPS plan proposal failed validation: ' + str(feedback)
                hosted['research_status'] = fps_plan_lifecycle.wait_state('inference_blocked', hosted,
                    budget=fps_plan_lifecycle.budget_status(epoch_rows, duplicates=len(duplicate_rows), resources=resources),
                    choices=choices, rows=epoch_rows)
                return None, 'NOTE fps_plan_tactics: ' + hosted['reason'], hosted, 'inference_blocked'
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
        archive = fps_plan.build(book, source=code, **study_kwargs)
        identity = fps_plan.verify(archive, book=book, **study_kwargs)
        repeated = guided and any(all(field in row['signals'] for field in fields) for row in corroboration)
        equivalent = [row for row in previous
                      if row.get('candidate_plan_sha256') == identity['plan_sha256']
                      or (not row.get('candidate_plan_sha256')
                          and row.get('baseline_plan_sha256') == base_identity['plan_sha256']
                          and row.get('value') == value and all(row.get(k) == v for k, v in target.items()))]
        if equivalent and not (repeated and all(row.get('accepted') is True and not row.get('official_outcomes')
                                               for row in equivalent)):
            entry = fps_plan_lifecycle.duplicate_entry(
                {**target, 'value': value}, identity, hosted, epoch,
                'This effective plan was already evaluated on the foundation.')
            state.setdefault('fps_plan_duplicates', []).append(entry)
            duplicate_rows.append(entry)
            hosted['duplicate'] = entry
            tried = [row.get('fields') for row in duplicate_rows]
            allowed = fps_plan_lifecycle.alternatives(choices, epoch_rows, tried) if guided else []
            budget = fps_plan_lifecycle.budget_status(epoch_rows, duplicates=len(duplicate_rows), resources=resources)
            hosted['research_budget'] = budget
            if guided and allowed and not budget['exhausted'] and round_index + 1 < fps_plan_lifecycle.MAX_PROPOSAL_ROUNDS:
                choices = {field: choices[field] for field in allowed}
                feedback = ('That effective plan was already evaluated this epoch. Choose a different supported '
                            f'hypothesis among {allowed}, or return no_change.')
                continue
            hosted['research_status'] = fps_plan_lifecycle.wait_state(
                'duplicate', hosted, budget=budget, choices=choices, rows=epoch_rows,
                stale=len(stale_rows), duplicates=tried)
            return None, 'NOTE fps_plan_tactics: This effective plan was already evaluated on the foundation.', hosted, 'duplicate'
        if guided and not repeated and any(row.get('baseline_plan_sha256') == identity['plan_sha256'] for row in previous):
            hosted['research_status'] = fps_plan_lifecycle.wait_state(
                'no_change', hosted, budget=budget, choices=choices, rows=epoch_rows, stale=len(stale_rows))
            return None, 'NOTE fps_plan_tactics: Restoring a previous incumbent requires corroborating match evidence.', hosted, 'no_change'
        break
    snapshot = {'strategy': book, 'code': code, 'author': 'omlx', 'peek_preservation_required': True,
                'validation_stage': STAGE, 'match_validated': False,
                'fps_plan': {**identity, **target,
                             'baseline': {'book': base_book, 'bundle_sha256': base_identity['bundle_sha256'],
                                          'plan_sha256': base_identity['plan_sha256']}},
                'source_match_id': hosted.get('match_id') if hosted['status'] == 'verified_runtime_observation' else None,
                'revision': int((state.get('draft') or {}).get('revision') or 0) + 1,
                'experiment': {**target, 'value': value, 'hypothesis': book.get('thesis'), **experiment},
                'at': datetime.now(timezone.utc).isoformat(), 'upload_requested': False}
    if (played := series.played_identity('fps', focus)) and played['bundle_sha256'] == base_identity['bundle_sha256']:
        snapshot['played_parent'] = {**played, 'match_id': focus['match_id'], 'seat': focus['seat']}
    snapshot['inference'] = inference
    if inference.get('fallback'):
        snapshot['experiment'].update(selection_source='deterministic_fallback',
                                      inference_blocked=inference['fallback']['reason'])
    if cited:
        snapshot['experiment'].update(side=fps_plan_guidance.PLAN_SIGNALS[lever][0],
            evidence_rounds=cited, round_evidence=[row for row in review['own_live_rounds'] if row['round'] in cited], played_evidence={
            key: hosted[key] for key in ('match_id', 'seat', 'version_id', 'source_hash', 'sha256')})
    snapshot['id'] = loop.draft_id(snapshot)
    reservation = 1 + len(fields) if len(fields) > 1 else 1
    if resources is not None:
        if resources.get('evaluations', 0) + reservation > fps_plan_lifecycle.RESEARCH_BUDGET['evaluations']:
            hosted['reason'] = 'Insufficient remaining evaluation allowance for this experiment and its constituents.'
            hosted['research_status'] = fps_plan_lifecycle.wait_state('budget_exhausted', hosted,
                budget=fps_plan_lifecycle.budget_status(epoch_rows, duplicates=len(duplicate_rows), resources=resources),
                choices=choices, rows=epoch_rows)
            return None, 'NOTE fps_plan_tactics: ' + hosted['reason'], hosted, 'budget_exhausted'
        resources['evaluations'] = resources.get('evaluations', 0) + reservation
    passed, report, tactical = assess(snapshot, focus_for_runtime, archive=archive, **study_kwargs)
    snapshot.update(ready=passed, report=report, assessment=tactical)
    if guided:
        caution = _caution_needed(outcome, benchmark)
        receipt_candidate = {'caution': caution, 'corroborated': repeated}
        policy_block = publication_policy_issue(receipt_candidate, tactical)
        eligible = bool(not research_only and passed and policy_block is None)
        admission_state = (tactical.get('admission_state') or ('qualified_improvement' if tactical.get('qualified_improvement') else 'experimental_ready' if passed else 'blocked'))
        if passed and not eligible:
            admission_state = 'research_only'
        snapshot['publication'] = {'eligible': eligible, 'source_match_id': hosted['match_id'],
                                   'outcome': outcome, 'corroborated': repeated, 'caution': caution,
                                   'admission_state': admission_state,
                                   'evidence_qualified': bool(tactical.get('qualified_improvement')),
                                   'trial_only': bool(passed and not tactical.get('qualified_improvement'))}
    if passed and not research_only and (not guided or eligible):
        snapshot['release_files'] = release.prepare('fps', state, snapshot, archive=archive)
    blockers = sorted(loop.failed_checks(report))
    row = {'draft_id': snapshot['id'], **target, 'value': value, 'accepted': passed, 'blockers': blockers,
           'reference_sha256': reference_sha, 'baseline_plan_sha256': base_identity['plan_sha256'],
           'bundle_sha256': identity['bundle_sha256'], 'candidate_plan_sha256': identity['plan_sha256'],
           'source_match_id': snapshot['source_match_id'], 'experiment': snapshot['experiment'],
           'selection': 'release_candidate' if passed and not research_only and (not guided or eligible) else
                        'research_only' if passed else 'rejected',
           'admission_state': (snapshot.get('publication') or {}).get('admission_state') or tactical.get('admission_state'),
           'incumbent': base_book, 'played_version_id': hosted.get('version_id'), 'validation': {
               'report': report, 'summary': tactical.get('summary'),
           }, 'publication': snapshot.get('publication'), 'evidence_epoch': epoch,
           'gain': tactical.get('gain'), 'summary': tactical.get('summary'),
           'result': tactical.get('reason') or report.splitlines()[-1][:500]}
    row['evaluation_reservation'] = reservation
    row['inference'] = {key: inference[key] for key in
                        ('calls', 'prompt_bytes', 'input_tokens', 'max_tokens', 'max_tokens_policy',
                         'max_tokens_omitted', 'seconds', 'retry_tokens', 'prompt_compaction',
                         'blocked', 'fallback') if key in inference}
    if guided:
        row['research_budget'] = fps_plan_lifecycle.budget_status(epoch_rows + [row], duplicates=len(duplicate_rows), resources=resources)
        if not passed:
            hosted['research_status'] = fps_plan_lifecycle.wait_state(
                'rejected', hosted, budget=row['research_budget'], choices=choices,
                rows=epoch_rows + [row], stale=len(stale_rows), duplicates=[item.get('fields') for item in duplicate_rows])
    state['fps_plan_attempts'] = attempts + [row]
    fixed = {'fps_mirage_seat2_obstruction', 'fps_ct_hold_baseline', 'fps_plan_preservation',
             fps_peek_preaim_baseline.CHECK}
    if guided and not passed and fixed.intersection(blockers):
        hosted['protected_runtime_blockers'] = sorted(fixed.intersection(blockers))
        summary = 'The pinned gameplay needs review. A tactic cannot repair the failing fixed-plan replay.'
        return None, report + '\nNOTE fps_plan_tactics: ' + summary, hosted, 'manual_review'
    if passed and is_played_research(snapshot):
        hosted['local_trial'] = _retain_played_trial(snapshot, archive)
        hosted['reason'] = RESEARCH_ONLY_REASON
        hosted['research_status'] = fps_plan_lifecycle.wait_state(
            'research_retained', hosted, budget=row['research_budget'], choices=choices,
            rows=epoch_rows + [row], stale=len(stale_rows),
            duplicates=[item.get('fields') for item in duplicate_rows])
        return snapshot if local_review else None, report + '\nNOTE fps_plan_tactics: ' + hosted['reason'], hosted, 'research_retained'
    if passed and local_review:
        return snapshot, report, hosted, 'local_review'
    if passed and guided and not snapshot['publication']['eligible']:
        hosted['reason'] = 'Local trial retained. Publication needs corroboration and a paired benefit.'
        hosted['research_status'] = fps_plan_lifecycle.wait_state(
            'research_retained', hosted, budget=row['research_budget'], choices=choices,
            rows=epoch_rows + [row], stale=len(stale_rows),
            duplicates=[item.get('fields') for item in duplicate_rows])
        return None, report + '\nNOTE fps_plan_tactics: Local trial retained. Publication needs corroboration and a paired benefit.', hosted, 'research_retained'
    return (snapshot if passed else None), report, hosted, 'implemented' if passed else 'rejected'


def release_key(snapshot, archive, identity, focus, *, study=None):
    from coach import fps_engine_maps, fps_mirage_seat2, fps_obstruction_trial

    if study is None and is_monitored_played(snapshot):
        study = draft_study(None, snapshot)
    files = ('fps_plan.py', 'fps_plan_workflow.py', 'fps_plan_evidence.py', 'fps_plan_metrics.py',
             'fps_plan_lifecycle.py', 'fps_mirage_seat2.py', 'gate_fps.py', 'validate.py',
             'fps_live_budget.py', 'fps_obstruction_trial.py', 'fps_full_navigation.py',
             'fps_engine_sim.py', 'fps_opening_encounter.py', 'fps_training_geometry.py', 'fps_objectives.py', 'fps_tactics.py',
             'validation_policy.py')
    fingerprints = [hashlib.sha256(source_file(name).read_bytes()).hexdigest() for name in files]
    fingerprints += [(item['map']['id'], item['map_sha256']) for item in fps_engine_maps.maps()]
    fingerprints.append(fps_obstruction_trial.plan_preservation_identity(
        archive, **({'study': study} if study is not None else {})))
    fingerprints.append(fps_mirage_seat2.replay_identity())
    if fps_plan.is_map_schema(identity['schema']):
        fingerprints.append(fps_ct_hold_baseline.identity(identity['reference']['bundle_sha256'], identity['schema']))
        fingerprints.append(fps_peek_preaim_baseline.identity())
    return hashlib.sha256(json.dumps([snapshot['id'], POLICY_VERSION, identity,
                                      snapshot['fps_plan'].get('baseline'), snapshot.get('experiment'),
                                      snapshot.get('publication'), focus, fingerprints,
                                      validation_policy.view('fps')], sort_keys=True).encode()).hexdigest()


def publication_issue(state, draft, focus):
    """Apply current official evidence before consulting any saved preflight."""
    if is_played_research(draft):
        return RESEARCH_ONLY_REASON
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
    return publication_policy_issue(receipt, draft.get('assessment'))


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
