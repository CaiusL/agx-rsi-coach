"""Operator-started local research loops without a submission session."""

from datetime import datetime, timezone
from pathlib import Path
from threading import Event, Lock, RLock, Thread
from urllib.parse import urlsplit
import uuid

from coach import continuous, upload_control

GAMES = ('fps', 'racing')
POLL_SECONDS = 15
RETRY_SECONDS = 60
RACING_WAIT_STAGES = {'authorship_exhausted', 'research_budget_exhausted', 'waiting_no_change', 'context_blocked'}
RUNNING_STAGES = {'queued', 'running', 'waiting_evidence', 'waiting_round', 'retrying'} | RACING_WAIT_STAGES
_lock = RLock()
_evaluation_lock = Lock()
_active = {}
_replans = {}


def label(game):
    return 'FPS' if game == 'fps' else 'Racing'


def status(store, game):
    with _lock:
        result = continuous.read(Path(store) / f'{game}-local-rsi/status.json')
        stop_event = _active.get(game)
        if stop_event is None and result.get('status') in RUNNING_STAGES:
            return {**result, 'active': False, 'status': 'interrupted', 'reason': 'The dashboard restarted during local RSI.'}
        if stop_event is not None and stop_event.is_set():
            return {**result, 'active': True, 'status': 'stopping'}
        return {**result, 'active': stop_event is not None,
                'replan_pending': game in _replans}


def _write_status(store, request, stage, **fields):
    row = {**request, 'status': stage, 'updated_at': datetime.now(timezone.utc).isoformat(), **fields}
    continuous.write(store / f"{request['game']}-local-rsi/status.json", row)
    return row


def _check_enabled(game):
    if not upload_control.local_rsi_enabled(game):
        raise ValueError(f'Local {label(game)} RSI is suspended.')


def _evidence_key(state, focus):
    trace = focus.get('training') or {}
    from coach import fps_plan_workflow
    archives = fps_plan_workflow.archive_dependency(state, focus) if trace.get('game') == 'fps' else None
    return (focus.get('match_id'), focus.get('status'), focus.get('seat'),
            trace.get('version_id'), trace.get('source_hash'), continuous.evidence_version(state), archives,
            state.get('outcome_account'))


def _run_cycle(store, request, state, focus):
    from coach import config, fps_local_rsi, racing_experiment, racing_local_rsi, training
    from coach.omlx import OmlxOutputBudgetError, OmlxPromptBudgetError, OmlxTransportError

    game = request['game']
    folder = store / f'{game}-local-rsi' / f"{request['id']}-{request['cycle']}"
    match_id = focus.get('match_id')

    def check_enabled():
        _check_enabled(game)

    folder.mkdir(parents=True, exist_ok=True)
    try:
        with upload_control.publication_cycle(read_only=True), config.worker_provider({'profile': 'omlx'}):
            check_enabled()
            cfg = config.load()
            endpoint = urlsplit(cfg.omlx_url)
            if (cfg.llm_provider != 'omlx' or endpoint.scheme not in ('http', 'https')
                    or endpoint.hostname not in ('127.0.0.1', 'localhost', '::1')):
                raise ValueError(f'Local {label(game)} RSI requires a loopback oMLX provider.')
            evaluate = fps_local_rsi.evaluate if game == 'fps' else racing_local_rsi.evaluate
            kwargs = ({'replan_basis': request['replan_basis']}
                      if game == 'racing' and request.get('replan_basis') else {})
            stage, verdict = evaluate(cfg, state, focus, store, folder, check_enabled, **kwargs)
            check_enabled()
    except training.EvidenceUnavailable as exc:
        stage, verdict = 'need_evidence', {'match_id': match_id, 'reason': str(exc)}
    except racing_experiment.RacingContextError as exc:
        stage, verdict = 'context_blocked', {
            'match_id': match_id, 'reason': str(exc) + ' Restart local RSI after changing the authoring inputs or model.',
            'wait_state': 'context_blocked', 'more_work': False}
    except OmlxPromptBudgetError:
        raise
    except OmlxOutputBudgetError:
        raise
    except OmlxTransportError as exc:
        stage, verdict = 'retrying', {'match_id': match_id, 'reason': str(exc)}
    continuous.write(folder / 'result.json', verdict)
    return stage, verdict


def _run(store, request, stop_event):
    from coach import improvement_plan, loop, round_control

    game = request['game']
    prior_evidence = None
    last_stage, last_result = None, {}
    cycle = 0
    waiting_reason = None
    try:
        while not stop_event.is_set():
            _check_enabled(game)
            state = loop.load_state(game)
            focus = improvement_plan.focus(state)
            evidence = _evidence_key(state, focus)
            if reservation := round_control.reservation(state):
                reason = f"Round {reservation['round_at']} is reserved for the direct-authored candidate."
                if waiting_reason != reason:
                    _write_status(store, request, 'waiting_round', cycle=cycle, last_status=last_stage, reason=reason)
                waiting_reason = reason
            elif not focus.get('match_id'):
                reason = f'Waiting for a verified official {label(game)} replay.'
                if waiting_reason != reason:
                    _write_status(store, request, 'waiting_evidence', cycle=cycle, last_status=last_stage, reason=reason)
                waiting_reason = reason
            elif evidence != prior_evidence or game in _replans:
                with _evaluation_lock:
                    if stop_event.is_set():
                        break
                    _check_enabled(game)
                    # Evidence or a round reservation may have changed while the other game was running.
                    state = loop.load_state(game)
                    focus = improvement_plan.focus(state)
                    if round_control.reservation(state) or not focus.get('match_id'):
                        continue
                    evidence = _evidence_key(state, focus)
                    cycle += 1
                    with _lock:
                        replan_basis = _replans.pop(game, None)
                        current = {**request, 'cycle': cycle}
                        if game == 'racing' and replan_basis:
                            current['replan_basis'] = replan_basis
                        _write_status(store, current, 'running', match_id=focus['match_id'])
                    last_stage, last_result = _run_cycle(store, current, state, focus)
                waiting_reason = None
                if last_stage == 'retrying':
                    _write_status(store, current, 'retrying', **last_result)
                    stop_event.wait(RETRY_SECONDS)
                    continue
                if last_result.get('more_work'):
                    _write_status(store, current, 'queued', last_status=last_stage, **last_result)
                    continue
                prior_evidence = evidence
                wait = last_result.get('wait_state') if game == 'racing' else None
                _write_status(store, current, wait if wait in RACING_WAIT_STAGES else 'waiting_evidence',
                              last_status=last_stage, **last_result)
            elif waiting_reason is not None:
                wait = last_result.get('wait_state') if game == 'racing' else None
                _write_status(store, request, wait if wait in RACING_WAIT_STAGES else 'waiting_evidence',
                              cycle=cycle, last_status=last_stage, **last_result)
                waiting_reason = None
            stop_event.wait(POLL_SECONDS)
        _write_status(store, request, 'stopped', cycle=cycle, last_status=last_stage, **last_result)
    except Exception as exc:
        _write_status(store, request, 'error', cycle=cycle, reason=str(exc))
    finally:
        with _lock:
            _active.pop(game, None)
            _replans.pop(game, None)


def request_replan(store, game, basis):
    """Queue one explicit, same-evidence local authoring retry; never publish."""
    if game != 'racing':
        raise ValueError('This local authorship replan is only available for Racing.')
    with _lock:
        _check_enabled(game)
        current = status(store, game)
        if (not current.get('active') or current.get('status') != 'authorship_exhausted'
                or not current.get('can_replan') or not basis or basis != current.get('basis')):
            raise ValueError('No eligible Racing authorship replan for this evidence. Refresh the dashboard.')
        if game in _replans:
            return {**current, 'duplicate': True}
        _replans[game] = basis
        return {**current, 'replan_pending': True}


def start(store, game):
    """Start one local loop per game, reusing an existing loop on duplicate clicks."""
    store = Path(store)
    with _lock:
        _check_enabled(game)
        if game in _active:
            return {**status(store, game), 'duplicate': True}
        request = {'id': uuid.uuid4().hex, 'game': game}
        queued = _write_status(store, request, 'queued')
        stop_event = _active[game] = Event()
        Thread(target=_run, args=(store, request, stop_event), daemon=True, name=f'local-rsi-{game}').start()
        return {**queued, 'active': True}


def stop(store, game):
    """Stop after the current cycle, or wake an idle loop immediately."""
    with _lock:
        if stop_event := _active.get(game):
            stop_event.set()
        return status(store, game)
