"""Watch both competitions, keep A as the best, and submit B as its counter."""

from __future__ import annotations

import hashlib
import ast
import fcntl
import json
import os
import re
import time
import textwrap
from datetime import datetime, timedelta, timezone
from pathlib import Path

from coach import source_file
from coach.agx import Agx, AgxError, loads, new_key
from coach.bundle import build, runtime_dir
from coach.config import ROOT, Config, load_service
from coach.omlx import OmlxError, OmlxPromptBudgetError, OmlxTransportError, OmlxOutputBudgetError, _parse_json, chat_json, chat_text, parse_blocks
from coach.prompts import book_messages, code_messages, plan_messages, repair_messages, repair_edit_messages, behavior_messages
from coach import recording, manual_jobs, training, sessions, outcomes, fps_evaluation, fps_combat, fps_workflow, fps_reference, series, release
from coach.sim import sim_insight, racing_assessment
from coach import racing_rules, racing_workflow
from coach import awareness, map_awareness, validation_policy
from coach import improvement_queue
from coach import continuous
from coach import monitor_accounts, upload_control
from coach.validate import check as validate_candidate
from coach.strategies import (
    GAMES,
    canonical,
    caused_change,
    clamp,
    fps_measurement_text,
    fps_score,
    fps_snapshot,
    seed,
    stop_kind,
)

STATE = ROOT / "state"
LEDGER = STATE / "uploads.json"
DECISIONS = STATE / "decisions.log"
_CONTINUOUS_RUNTIME = False
FPS_PRESERVATION_CHECKS = {'fps_peek_preservation','fps_navigation_baseline','fps_mirage_seat2_obstruction',
                           'fps_ct_hold_baseline','fps_peek_preaim_baseline'}


def fps_navigation_baseline_identity(store=None):
    from coach import fps_protected_baseline
    try:
        return fps_protected_baseline.identity(STATE if store is None else store)
    except fps_protected_baseline.BaselineError as exc:
        return {'invalid':str(exc)}


def fps_navigation_baseline_report(code, archive=None):
    """Check routine model candidates against the operator's retained core."""
    from coach import fps_navigation_scope, fps_protected_baseline
    from coach.bundle import fps_assets
    from io import BytesIO
    from zipfile import BadZipFile, ZipFile

    try:
        baseline=fps_protected_baseline.load(STATE)
        if baseline is None:
            return ''
        asset_hashes=baseline['manifest']['asset_sha256']
        if archive is None:
            assets=fps_assets(code)
        else:
            with ZipFile(BytesIO(archive)) as package:
                code=package.read('agent.py').decode()
                assets={name:package.read(name) for name in asset_hashes if name in package.namelist()}
        changes=fps_navigation_scope.changes(baseline['source'],code)
        changes.extend(name for name,expected in asset_hashes.items()
                       if name not in assets or hashlib.sha256(assets[name]).hexdigest()!=expected)
    except (fps_protected_baseline.BaselineError, OSError, ValueError, KeyError, SyntaxError, BadZipFile) as exc:
        return f'FAIL fps_navigation_baseline: Could not verify the retained reference or candidate: {exc}'
    if changes:
        return ('FAIL fps_navigation_baseline: Routine OMLX edits must preserve the pinned navigation and peek code. '
                'Changed: '+', '.join(changes)+'. Use the dedicated operator navigation trial for these changes.')
    return 'PASS fps_navigation_baseline: Pinned navigation, peek and packaged navigation assets preserved.'


def check(game, code, strategy, *args, **kwargs):
    scope=fps_navigation_baseline_report(code,kwargs.get('archive')) if game=='fps' and kwargs.get('preserve_peek') else ''
    if scope.startswith('FAIL '):
        return False,scope
    passed,report=validate_candidate(game,code,strategy,*args,**kwargs)
    return passed,report+'\n'+scope if scope else report


def log(message: str) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    line = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S ") + message
    print(line, flush=True)
    with (STATE / "coach.log").open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def run_forever(cfg: Config) -> None:
    global _CONTINUOUS_RUNTIME
    _CONTINUOUS_RUNTIME=True
    coach_lock=acquire_coach_lock()  # Keep the descriptor alive for the entire loop.
    from coach import upload_control
    upload_control.mark_runtime(os.getpid())
    manual_jobs.recover_interrupted()
    from coach.omlx import close_stale_calls
    closed = 0 if continuous.active(STATE) else close_stale_calls()
    if closed:
        log(f"closed {closed} interrupted model call(s) left open by a previous process")
    log(
        f"coach running, poll {cfg.poll_seconds}s. "
        "Rounds are read from AGX (currently a 2-hour window)."
    )
    while True:
        if upload_control.monitoring_only():
            apply_monitor_accounts(cfg)
            for game in GAMES:
                try:
                    log(f"{game}: {tick(cfg, game)}")
                except (AgxError, OSError, ValueError) as exc:
                    log(f"{game}: evidence polling will retry: {exc}")
            time.sleep(min(cfg.poll_seconds, 15))
            continue
        # Apply explicit operator staging before collecting an older worker.
        # Its working-id guard must see the new selection on the first loop
        # after a restart, including if that worker finished during downtime.
        from coach import fps_navigation_release
        if (STATE / fps_navigation_release.FLAG).exists():
            try:
                message=fps_navigation_release.consume(load_state('fps'),STATE)
                if message:log('fps: '+message)
            except Exception as exc:log('fps: navigation staging will retry: '+str(exc))
        try:continuous.sync(STATE)
        except Exception as exc:log(f'Research result will retry: {exc}')
        apply_monitor_accounts(cfg)
        # A manual click runs its requested game before unrelated automatic polling.
        requested = [g for g in GAMES if (STATE / f"manual_improve_{g}.json").exists()]
        # Releases run before local generation in either game.
        games = game_order(requested)
        for index,game in enumerate(games):
            improvement_queue.mark('checking',game,remaining_games=games[index+1:],started_at=None,next_poll_at=None)
            try:
                from coach import model_switch
                if not continuous.active(STATE):cfg=model_switch.apply_pending(cfg)
                log(f"{game}: {tick(cfg, game)}")
            except (AgxError, OmlxError) as exc:
                log(f"{game}: {exc}")
            except Exception as exc:
                log(f"{game}: unexpected error: {exc}")
        try:
            continuous.sync(STATE)
            continuous.start_next(cfg,STATE)
        except Exception as exc:log(f'Research scheduling will retry: {exc}')
        active = any((load_state(g).get('session') or {}).get('enabled') for g in GAMES)
        delay=min(cfg.poll_seconds, 5) if active else cfg.poll_seconds
        improvement_queue.mark('idle',remaining_games=[],started_at=None,next_poll_at=(datetime.now(timezone.utc)+timedelta(seconds=delay)).isoformat())
        time.sleep(delay)


def apply_monitor_accounts(cfg):
    for game in GAMES:
        try:
            if account := monitor_accounts.apply_pending(cfg, STATE, game):
                log(f'{game}: monitoring account selected ({account})')
        except (OSError, ValueError) as exc:
            log(f'{game}: monitoring account switch will retry: {exc}')


def acquire_coach_lock():
    STATE.mkdir(parents=True,exist_ok=True)
    handle=(STATE/'coach.lock').open('a+')
    try:fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        raise RuntimeError('Another coach already owns this state directory') from None
    (STATE/'coach.pid').write_text(str(os.getpid()))
    return handle


def game_order(requested,now=None):
    states={game:load_state(game) for game in GAMES}
    return improvement_queue.order(states,requested,now)


def tick_all(cfg: Config) -> None:
    for game in GAMES:
        try:
            log(f"{game}: {tick(cfg, game)}")
        except (AgxError, OmlxError) as exc:
            log(f"{game}: {exc}")
        except Exception as exc:
            log(f"{game}: unexpected error: {exc}")


@upload_control.publication_cycle()
def tick(cfg: Config, game: str) -> str:
    key_a = monitor_accounts.key(cfg, STATE, game)
    key_b = cfg.account_key(game, "B")
    if not key_a:
        return "no API key. Copy .env.example to .env and set AGX_API_KEY."
    state = load_state(game)
    monitor = monitor_accounts.read(STATE, game)
    client = Agx(cfg.base_url, key_a)
    if (_CONTINUOUS_RUNTIME or monitor.get('account') or f'{game}_monitor_upload' in state) and monitor_accounts.refresh(
            state, client, game, GAMES[game]['competition_id']):
        state['outcome_account'] = _ident(key_a)
        if monitor_id := monitor.get('state_id'):
            state[f'{game}_monitor_id'] = monitor_id
        monitor_accounts.recover_retryable_wait(state, game)
        save_state(game, state)
    if upload_control.monitoring_only():
        with upload_control.publication_cycle(read_only=True):
            return watch_paused_game(cfg, game, state, client, monitoring=True)
    if game == 'fps':
        from coach import fps_navigation_release
        navigation_stage = fps_navigation_release.consume(state, STATE)
        if navigation_stage:
            return navigation_stage
    if _CONTINUOUS_RUNTIME and continuous.enable(state,game=game):save_state(game,state)
    from coach import match_retention
    if match_retention.latest_only():
        protected = []
        if game == 'racing':
            from coach import racing_mac, racing_reference
            focus = (state.get('B' if state.get('phase') == 'play_B' else 'A') or {}).get('last') or {}
            changed = racing_reference.backfill(state, monitor_accounts.logs(STATE, game))
            changed = racing_reference.observe(state, focus) or changed
            changed = racing_reference.observe_baseline(state, focus) or changed
            changed = racing_reference.observe_priority(state, focus) or changed
            changed = racing_mac.observe_trial(state, focus) or changed
            if changed:
                save_state(game, state)
            protected = racing_reference.protected_matches(state)
            from coach import racing_cycle
            if mid := racing_cycle.priority_match(state,focus):
                protected.add(mid)
        if f'{game}_monitor_upload' in state:
            current = (state['B' if state.get('phase') == 'play_B' else 'A'].get('last') or {})
            state['data_retention'] = match_retention.prune(game, protected=protected, preferred=current.get('match_id'))
        else:
            state['data_retention'] = match_retention.prune(game, protected=protected) if protected else match_retention.prune(game)
    if getattr(cfg,'counted_start_at','') and series.configure(state,cfg.counted_start_at):save_state(game,state)
    state['outcome_account'] = _ident(key_a)
    slots = ('A',) if key_b and key_b != key_a else ('A','B')
    if outcomes.bootstrap(state, game, monitor_accounts.logs(STATE, game), slots,
                          account=state['outcome_account'], include_legacy=not monitor.get('state_id')):
        save_state(game,state)
    flag = STATE / f"manual_improve_{game}.json"
    if flag.exists():
        req = manual_jobs.claim(game)
        if req is None:
            return "Manual request rejected. See the manual request audit."
        log(f"{game}: manual request {req['request_id']} started (game={req['game']})")
        error = None
        try:
            action = req.get("action", "improve")
            if action == "upload":
                improvement_queue.mark('upload',game,started_at=datetime.now(timezone.utc).isoformat())
                target=req.get('target_round_at')
                upload_control.require_allowed(req.get('publication_generation', upload_control.INITIAL_GENERATION))
                if req.get('target_account') and req['target_account'] != upload_control.target():
                    raise ValueError('The upload account changed after this request was queued. Submit it again.')
                if target:
                    uploaded=upload_replacement(cfg,game,state,client,req['draft_id'],req['request_id'],target)
                else:
                    uploaded = upload_draft(cfg, game, state, client, req.get("draft_id"), request_id=req['request_id'])
                if uploaded and state.get('session'):
                    if state['session'].get('enabled'):
                        state['session'].update(status='uploaded',selected_id=req.get('draft_id'))
                        state['session'].setdefault('upload_started',datetime.now(timezone.utc).isoformat())
                    else:
                        state['session'].update(enabled=False,status='stopped_by_manual_upload')
                    save_state(game, state)
            elif action in ('session_start', 'session_stop'):
                if action == 'session_stop':
                    state.setdefault('session', {}).update(enabled=False, status='stopped')
                else:
                    from coach.round_control import require_model_allowed
                    require_model_allowed(state)
                    info = round_payload(client, GAMES[game]['competition_id']).get('next_round') or {}
                    current = state.get('session') or {}
                    if not current.get('enabled'):
                        state['session'] = sessions.new(info)
                        state['session']['baseline'] = session_baseline(state)
                        watched = 'B' if state.get('phase') == 'play_B' else 'A'
                        state['session']['source_match'] = (state[watched].get('last') or {}).get('match_id')
                        if game == 'racing' and publication_covers_session(state,state['session'],watched):
                            state['session'].update(status='uploaded',selected_id=state['draft']['id'])
                    state['manual_review'] = True
                save_state(game, state)
            elif action == "improve":
                session = state.get('session') or {}
                if session.get('enabled') and session.get('continuous_work'):
                    from coach import improvement_plan
                    improvement_plan.reopen(state,game)
                    state.setdefault('research',{}).update(status='queued',retry_at=None)
                    save_state(game,state)
                    return 'Improvement queued in the independent research worker.'
                improvement_queue.mark('improvement',game,started_at=datetime.now(timezone.utc).isoformat())
                deadlines=[]
                now=datetime.now(timezone.utc)
                for peer_game in (() if upload_control.read()['paused'] else GAMES):
                    peer=load_state(peer_game).get('session') or {}
                    if peer.get('enabled') and sessions.stage(peer,now) in ('improve','stalled','ready','settling','upload'):
                        deadlines.append(peer['model_stop_at'])
                try:
                    if deadlines:
                        with sessions.until(min(deadlines)):
                            manual_improve(cfg,game,state,client,upload=False,request_id=req['request_id'])
                    else:manual_improve(cfg,game,state,client,upload=False,request_id=req['request_id'])
                except sessions.Deadline:
                    from coach.omlx import close_stale_calls
                    close_stale_calls('manual generation stopped for scheduled release')
                    state=load_state(game)
                    state['manual_result']={'game':game,'action':'improve','request_id':req['request_id'],
                        'status':'release_cutoff','at':datetime.now(timezone.utc).isoformat(),
                        'error':'Model work stopped to protect scheduled release; selected draft retained.'}
                    save_state(game,state)
            else:
                raise ValueError("Unknown manual action")
            return f"manual request {req['request_id']} complete (game={game}, action={action})"
        except Exception as exc:
            error = exc
            current = load_state(game)
            if req.get('action')=='upload' and (current.get('manual_result') or {}).get('status')=='confirmation_required':
                raise
            current["manual_result"] = {"game": game, "action": req.get("action", "improve"),
                "request_id": req["request_id"], "status": "data_wait" if isinstance(exc,(AgxError,OmlxTransportError,fps_evaluation.EvidenceUnavailable)) else "upload_failed" if req.get("action") == "upload" else "improve_failed",
                "error": str(exc), "at": datetime.now(timezone.utc).isoformat()}
            save_state(game, current)
            raise
        finally:
            improvement_queue.mark('checking',game,started_at=None)
            manual_jobs.finish(req, error)
    control = upload_control.read()
    if control['paused']:
        return watch_paused_game(cfg, game, state, client)
    from coach.round_control import reservation
    reserved = reservation(state)
    if reserved:
        # Watching and a pinned timed release remain available; never run a model.
        if (state.get('session') or {}).get('enabled'):
            state['session']['readiness_locked'] = True
            return session_step(cfg, game, state, client)
        return watch_manual_game(cfg, game, state, client)
    if (state.get('session') or {}).get('enabled'):
        return session_step(cfg, game, state, client)
    if reconcile_publication_generation(state, control):
        state['manual_review'] = True
        save_state(game, state)
        return 'Publication resumed. Submit a newly validated draft to restart manual publication.'
    if game=='fps' and state.get('phase')=='refine' and not state.get('manual_review'):
        return refine_step(cfg, game, state, client)
    if game=='fps' or state.get("manual_review"):
        return watch_manual_game(cfg, game, state, client)
    if key_b and key_b != key_a:
        return tick_dual(cfg, game, state, key_a, key_b)
    return tick_single(cfg, game, state, key_a)


def dry_run(cfg: Config) -> None:
    """Generate local candidates for review."""
    for game in GAMES:
        state = load_state(game)
        if game == 'fps':
            from coach import fps_plan_workflow
            from coach.round_control import require_model_allowed

            require_model_allowed(state)
            work = _copy(state)
            watched = work['B' if work.get('phase') == 'play_B' else 'A']
            focus = _copy(watched.get('last') or work['A'].get('last') or {})
            candidate, report, _, decision = fps_plan_workflow.propose(cfg, work, None, focus)
            if candidate:
                log(f"fps dry-run validated '{candidate['strategy']['name']}' at "
                    f"{candidate['release_files']['archive']}")
            else:
                log(f"fps dry-run {decision}: {report.splitlines()[-1][:500]}")
            continue
        best = state["A"]["strategy"]
        proposal = propose(cfg, game, best, report(state))
        state["B"]["strategy"] = proposal
        save_state(game, state)
        log(f"{game} dry-run B '{proposal['name']}': {proposal['thesis']}")


def status(cfg: Config) -> None:
    public = Agx(cfg.base_url)
    for game, meta in GAMES.items():
        state = load_state(game) if monitor_accounts.state_path(STATE, game).is_file() else None
        try:
            window = public_round(public, meta["competition_id"])
        except AgxError as exc:
            window = str(exc)
        phase = state.get("phase") if state else "no local state"
        generation = state.get("generation") if state else "-"
        print(f"{meta['title']}: phase={phase} generation={generation}")
        print(f"  next round: {window}")
        if not state:
            continue
        ours = (state.get("checkpoint") or {}).get("ours") or {}
        if ours:
            print(
                f"  checkpoint: rank {ours.get('rank')} "
                f"rating {ours.get('rating')} of {state['checkpoint'].get('field_size')}"
            )
        for slot in ("A", "B"):
            last = state[slot].get("last")
            name = (state[slot].get("strategy") or {}).get("name")
            rank = None if not last else last.get("rank", last.get("seat_score"))
            code = state[slot].get("code")
            written = f" code={len(code.encode())}B" if code else ""
            print(f"  {slot} {name} live={bool(state[slot].get('live_hash'))} last={rank}{written}")
        gate = state.get("gate")
        if gate:
            summary = (gate.get("report") or "").splitlines()[-1]
            print(f"  local gate: {'pass' if gate.get('ok') else 'fail'} — {summary}")


def tick_single(cfg: Config, game: str, state: dict, api_key: str) -> str:
    client = Agx(cfg.base_url, api_key)
    studied = ensure_checkpoint(cfg, game, state, client)
    ensure_plan_b(cfg, game, state, client)
    phase = state.get("phase", "play_A")
    if phase == "refine":
        return refine_step(cfg, game, state, client)
    if phase == "play_A":
        if not ensure_live(cfg, game, state, client, "A", shared=True):
            save_state(game, state)
            return "best is not live yet"
        if state.get("pending_b") and quota_open(cfg, client.api_key):
            if ensure_live(cfg, game, state, client, "B", shared=True):
                state["pending_b"] = False
                state["phase"] = "play_B"
                save_state(game, state)
                return f"Plan B '{state['B']['strategy']['name']}' is now live for the next round"
        match, rnd = fresh_match(client, game, state["A"], state)
        if not match:
            save_state(game, state)
            return _with_checkpoint(studied, state, waiting(rnd, "best"))
        remember(state["A"], match, game)
        attach_standings(client, game, state["A"]["last"])
        played = _copy(state["A"].get("strategy"))
        save_state(game, state)
        if we_won(game, state["A"]["last"]):
            note_history(state, "A")
            outcomes.sync(state,game,[state['A']['last']])
            report = write_plan(cfg, game, state, client, "win", state["A"]["last"], counter=state["B"].get("last"))
            state["generation"] = state.get("generation", 1) + 1
            if game == "racing":
                uploaded = stage_plan_b(cfg, game, state, client, shared=True)
                action = "submitted a faster revision" if uploaded else "faster revision is written and the upload is waiting"
                log_game(
                    cfg, game, state, "A", match, client,
                    played=played, decision="win", mode="win", evidence_text=report, action=action,
                )
                if not uploaded:
                    return "won. The faster revision is written; the upload is waiting"
                return (
                    f"won with '{state['A']['strategy']['name']}'. "
                    f"The faster revision '{state['B']['strategy']['name']}' runs next."
                )
            state["phase"] = "play_A"
            save_state(game, state)
            log_game(
                cfg, game, state, "A", match, client,
                played=played, decision="win", mode="win", evidence_text=report,
                action="kept the best",
            )
            return (
                f"won with '{state['A']['strategy']['name']}'. "
                f"Plan B '{state['B']['strategy']['name']}' is ready if the next one loses."
            )
        note_history(state, "A")
        outcomes.sync(state,game,[state['A']['last']])
        report = write_plan(cfg, game, state, client, "loss", state["A"]["last"])
        if game == "fps":
            rnd = round_payload(client, GAMES[game]["competition_id"])
            deadline = refine_deadline(rnd)
            state["refine"] = {
                "deadline": deadline.isoformat() if deadline else None,
                "focus": _copy(state["A"]["last"]),
                "mode": "loss",
                "iters": 0,
            }
            state["phase"] = "refine"
            save_state(game, state)
            log_game(
                cfg, game, state, "A", match, client,
                played=played, decision="loss", mode="loss", evidence_text=report,
                action="refining the FPS candidate before the submit cutoff",
            )
            until = deadline.isoformat() if deadline else "the gate passes"
            return f"lost. Refining the FPS candidate until {until}."
        uploaded = stage_plan_b(cfg, game, state, client, shared=True)
        action = "submitted Plan B" if uploaded else "Plan B is written and the upload is waiting"
        log_game(
            cfg, game, state, "A", match, client,
            played=played, decision="loss", mode="loss", evidence_text=report, action=action,
        )
        if not uploaded:
            return "lost. Plan B is written; the upload is waiting"
        return f"lost. Submitted Plan B '{state['B']['strategy']['name']}' for the next round"
    if not ensure_live(cfg, game, state, client, "B", shared=True):
        save_state(game, state)
        return "Plan B is not live yet"
    match, rnd = fresh_match(client, game, state["B"], state)
    if not match:
        save_state(game, state)
        return waiting(rnd, "Plan B")
    remember(state["B"], match, game)
    attach_standings(client, game, state["B"]["last"])
    return finish_plan_b(cfg, game, state, client, shared=True, match=match)


def tick_dual(cfg: Config, game: str, state: dict, key_a: str, key_b: str) -> str:
    client_a = Agx(cfg.base_url, key_a)
    client_b = Agx(cfg.base_url, key_b)
    studied = ensure_checkpoint(cfg, game, state, client_a)
    ensure_plan_b(cfg, game, state, client_a)
    if not ensure_live(cfg, game, state, client_a, "A", shared=False):
        save_state(game, state)
        return "account A is not live yet"
    if not ensure_live(cfg, game, state, client_b, "B", shared=False):
        save_state(game, state)
        return "account B is not live yet"
    match_a, rnd = fresh_match(client_a, game, state["A"], state)
    match_b, _rnd = fresh_match(client_b, game, state["B"], state)
    if not match_a or not match_b:
        save_state(game, state)
        missing = "best" if not match_a else "Plan B"
        return _with_checkpoint(studied, state, waiting(rnd, missing) + " (both accounts must finish a round)")
    remember(state["A"], match_a, game)
    remember(state["B"], match_b, game)
    attach_standings(client_a, game, state["A"]["last"])
    attach_standings(client_b, game, state["B"]["last"])
    outcomes.sync(state,game,[state['A']['last']])
    played_a = _copy(state["A"].get("strategy"))
    played_b = _copy(state["B"].get("strategy"))
    a_won = we_won(game, state["A"]["last"])
    b_won = we_won(game, state["B"]["last"])
    mode = "win" if a_won or b_won else "loss"
    if b_won and not a_won:
        focus, counter = state["B"]["last"], state["A"].get("last")
    else:
        focus, counter = state["A"]["last"], state["B"].get("last")
    if choose(game, state["A"]["last"], state["B"]["last"]) == "B":
        adopt(state, "B")
    note_history(state, "B" if b_won else "A")
    report = write_plan(cfg, game, state, client_a, mode, focus, counter=counter)
    state["phase"] = "play_A"
    state["generation"] = state.get("generation", 1) + 1
    save_state(game, state)
    ensure_live(cfg, game, state, client_a, "A", shared=False)
    ensure_live(cfg, game, state, client_b, "B", shared=False)
    save_state(game, state)
    action = f"generation {state['generation']}: best is '{state['A']['strategy']['name']}'"
    log_game(
        cfg, game, state, "A", match_a, client_a,
        played=played_a, decision="win" if a_won else "loss", mode=mode,
        evidence_text=report, action=action,
    )
    log_game(
        cfg, game, state, "B", match_b, client_b,
        played=played_b, decision="win" if b_won else "loss", mode=mode,
        evidence_text=report, action=action,
    )
    return (
        f"generation {state['generation']}: best is '{state['A']['strategy']['name']}', "
        f"Plan B is '{state['B']['strategy']['name']}' ({mode})"
    )


def finish_plan_b(cfg, game, state, client, shared: bool, match: dict) -> str:
    """Plan B has a result. A win keeps it. A loss restores the best and writes a new Plan B."""
    played = _copy(state["B"].get("strategy"))
    focus = state["B"]["last"]
    previous_best = json.loads(json.dumps(state["A"]["last"])) if state["A"].get("last") else None
    won = we_won(game, focus)
    outcomes.sync(state,game,[focus])
    better = choose(game, state["A"]["last"], focus)
    if better == "B":
        adopt(state, "B")
    else:
        state["A"]["live_hash"] = None
    note_history(state, "B" if won or better == "B" else "A")
    state["generation"] = state.get("generation", 1) + 1
    if won:
        counter = previous_best if better == "B" else state["B"].get("last")
        report = write_plan(cfg, game, state, client, "win", focus, counter=counter, played=played)
        if game == "racing":
            uploaded = stage_plan_b(cfg, game, state, client, shared=shared)
            action = "submitted a faster revision" if uploaded else "faster revision is written and the upload is waiting"
            log_game(
                cfg, game, state, "B", match, client,
                played=played, decision="win", mode="win", evidence_text=report, action=action,
            )
            if not uploaded:
                return "won. The faster revision is written; the upload is waiting"
            return (
                f"won with '{state['A']['strategy']['name']}'. "
                f"The faster revision '{state['B']['strategy']['name']}' runs next."
            )
        state["phase"] = "play_A"
        save_state(game, state)
        if state["A"].get("live_hash") != digest(state["A"]["strategy"], state["A"].get("code")):
            ensure_live(cfg, game, state, client, "A", shared=shared)
        save_state(game, state)
        log_game(
            cfg, game, state, "B", match, client,
            played=played, decision="win", mode="win", evidence_text=report,
            action="Plan B is now the best" if better == "B" else "kept the previous best",
        )
        return (
            f"Plan B won and is now the best ('{state['A']['strategy']['name']}'). "
            f"The next Plan B '{state['B']['strategy']['name']}' waits for a loss."
        )
    report = write_plan(cfg, game, state, client, "loss", focus, played=played)
    if game == "fps":
        deadline = refine_deadline(round_payload(client, GAMES[game]["competition_id"]))
        state["refine"] = {"deadline": deadline.isoformat() if deadline else None,
                           "focus": _copy(focus), "mode": "loss", "iters": 0}
        state["phase"] = "refine"
        save_state(game, state)
        log_game(cfg, game, state, "B", match, client, played=played, decision="loss",
                 mode="loss", evidence_text=report, action="refining FPS candidate")
        return "Plan B lost; refining a replacement against the expanded gate."
    state["phase"] = "play_A"
    save_state(game, state)
    ensure_live(cfg, game, state, client, "A", shared=shared)
    save_state(game, state)
    log_game(
        cfg, game, state, "B", match, client,
        played=played, decision="loss", mode="loss", evidence_text=report,
        action="Plan B scored better and is now the best" if better == "B" else "restored the previous best",
    )
    return (
        f"Plan B lost. Restored '{state['A']['strategy']['name']}'. "
        f"New Plan B '{state['B']['strategy']['name']}' waits for the next loss."
    )


def stage_plan_b(cfg, game, state, client, shared: bool) -> bool:
    """Put the written Plan B live for the next window. A stays the restore point."""
    if state.get("plan_ready") is False:
        log(f"{game}: no validated replacement; no upload")
        return False
    state["phase"] = "play_B"
    state["B"]["agent_id"] = state["A"].get("agent_id")
    save_state(game, state)
    uploaded = ensure_live(cfg, game, state, client, "B", shared=shared)
    if not uploaded:
        # A is still the live bundle. Keep reading its results instead of stalling
        # in play_B until the upload cap resets.
        state["phase"] = "play_A"
        state["pending_b"] = True
    save_state(game, state)
    return uploaded


def draft_id(draft: dict) -> str:
    return digest(draft["strategy"], draft.get("code"))


def session_baseline(state,played=False):
    if state.get('draft') and not played:return _copy(state['draft'])
    slot = 'B' if state.get('phase') == 'play_B' else 'A'
    result = {'strategy':_copy(state[slot]['strategy']), 'code':state[slot].get('code'), 'ready':True}
    result['id'] = draft_id(result)
    return result


def functional_draft_key(draft):
    book = {k:v for k,v in (draft.get('strategy') or {}).items() if k not in ('name','thesis')}
    return digest(book, draft.get('code'))


def racing_evidence_key(cfg, state, focus):
    from coach import racing_driver, racing_reference
    trace = (focus or {}).get('training') or {}
    evidence = [(focus or {}).get('match_id'), trace.get('status'), trace.get('sha256'),
                (focus or {}).get('public_analysis'), (state.get('draft') or {}).get('id'),
                (state.get('session') or {}).get('functional_keys'),
                (state.get('session') or {}).get('ml_adviser_version'),
                getattr(cfg,'llm_provider',None), getattr(cfg,'omlx_model',None), runtime_code('racing')]
    evidence.append(((focus or {}).get('spatial_awareness') or {}).get('input_key'))
    from coach import racing_evaluation, racing_execution
    evidence.append(racing_evaluation.version())
    audit=racing_execution.current(focus or {},STATE)
    if audit.get('status')=='verified_replay':
        evidence.append((audit['schema'],audit['trace_sha256'],audit['bundle_sha256']))
    evidence.append(state.get('racing_exposure'))
    evidence.append(state.get('racing_official_feedback'))
    retained=state.get('racing_retained_review') or {}
    if retained.get('source_match_id')==(focus or {}).get('match_id'):
        evidence.append((retained.get('draft_id'),retained.get('key'),retained.get('status')))
    baseline = (state.get('session') or {}).get('baseline') or session_baseline(state)
    reference, exact, parent = racing_reference.played_parent(state, focus or {})
    baseline = exact or baseline
    evidence.append(racing_reference.provenance(reference))
    evidence.append(parent)
    evidence.append(racing_workflow.execution_audit(focus, baseline['code'], baseline['strategy'])
                    if baseline.get('code') and baseline.get('strategy') else {'status':'unavailable'})
    evidence.append(racing_driver.effect_review(baseline['code'], baseline['strategy'], focus)
                    if baseline.get('code') and baseline.get('strategy') else {'status':'unavailable'})
    policy = b''.join(source_file(name).read_bytes() for name in
                      ('prompts.py', 'racing_workflow.py', 'sim.py','racing_driver.py',
                       'racing_evaluation.py','racing_dynamics.py','racing_profiles.py','racing_catalog.py',
                       'racing_execution.py','racing_exposure.py','racing_pit_trial.py','racing_reference.py',
                       'racing_trial_evidence.py','replay_racing.py','racing_mac.py','racing_mac_runner.py','racing_incident.py',
                       'racing_fundamentals.py','racing_cycle.py','racing_corner_screen.py','racing_distance_edit.py',
                       'racing_prompt.py','racing_sector_screen.py','racing_sector_probe.py','racing_ghost_tasks.py'))
    return hashlib.sha256(json.dumps(evidence, sort_keys=True).encode() + policy).hexdigest()


def publication_covers_session(state,session,slot):
    """A completed receipt must match the exact artifact and target round."""
    draft=state.get('draft') or {};published=state.get('release_attempt') or {}
    try:
        return bool(draft.get('id') and draft.get('uploaded_id')==draft['id'] and
            draft_id(draft)==draft['id'] and state[slot].get('live_hash')==draft['id'] and
            published.get('stage')=='published' and published.get('outcome')=='complete' and
            published.get('draft_id')==draft['id'] and
            (published.get('activation_response') or {}).get('version_id') and
            sessions.timestamp(published['active_from'])==sessions.timestamp(session['round_at']))
    except (ValueError,TypeError,KeyError):return False


def _session_infrastructure_retry(game, state, error, *, evidence_poll=False):
    session = state['session']
    awareness.stage(game, 'provider_retry', store=STATE/'awareness')
    failures = session.get('infrastructure_errors', 0) + 1
    delay = min(300, 30*2**min(failures-1, 4))
    retry_at = (datetime.now(timezone.utc)+timedelta(seconds=delay)).isoformat()
    session.update(status='retrying_data', infrastructure_errors=failures,
                   last_error=str(error), retry_at=retry_at)
    if evidence_poll:
        session['evidence_poll_at'] = retry_at
    save_state(game, state)
    return f"Infrastructure retry scheduled in {delay}s; no-progress count unchanged."


def session_step(cfg, game, state, client):
    """One local cycle, or one immutable scheduled upload. No auto submission mid-cycle."""
    from coach.racing_experiment import RacingContextError
    session = state['session']
    from coach import upload_control
    control = upload_control.read()
    if control['paused'] and session.get('enabled'):
        return watch_paused_game(cfg, game, state, client)
    session.pop('uploads_paused', None)
    if reconcile_publication_generation(state, control):
        if sessions.stage(session) not in ('off', 'complete'):
            session.update(status='missed_window', error='Publication controls changed before release. The next window requires fresh preflight.')
        save_state(game, state)
    session['cycle_budget_enforced']=False
    session['cycle_budget_seconds']=None
    now = datetime.now(timezone.utc)
    if session.get('continuous_work'):continuous.freeze(state,now,game=game)
    watched = 'B' if state.get('phase') == 'play_B' else 'A'
    session.setdefault('source_match', (state[watched].get('last') or {}).get('match_id'))
    prompt_version = hashlib.sha256(Path(__file__).with_name('prompts.py').read_bytes()).hexdigest()[:16]
    if session.get('prompt_version') != prompt_version:
        session.update(prompt_version=prompt_version, no_progress=0)
    from coach import hybrid_ml
    ml_version=hybrid_ml.planning_version(game) if game == 'racing' else None
    if ml_version is not None and hybrid_ml.enabled() and session.get('ml_adviser_version')!=ml_version:
        session['ml_adviser_version']=ml_version
        if hybrid_ml.report(game).get('status')=='validated_advisory':
            session['no_progress']=0
            session.pop('retry_at',None)
    polled_evidence=False
    poll_error=None
    waiting_plan=state.get('fps_planning' if game=='fps' else 'racing_planning') or {}
    stage = sessions.stage(session, now)
    cadence_poll = stage in ('settling', 'upload') and sessions.matches_until_upload(state)
    research_poll = stage in ('improve', 'stalled') and (game == 'fps' or session.get('continuous_work')
        or waiting_plan.get('decision') in ('need_evidence', 'no_change'))
    if client is not None and (cadence_poll or research_poll):
        poll_at=session.get('evidence_poll_at')
        if not poll_at or now>=sessions.timestamp(poll_at):
            session['evidence_poll_at']=(now+timedelta(seconds=60)).isoformat()
            try:
                deadline = ((sessions.timestamp(session['round_at']) - timedelta(minutes=10)).isoformat()
                            if cadence_poll else session['model_stop_at'])
                with sessions.until(deadline):
                    watch_manual_game(cfg,game,state,client)
                polled_evidence=True
                session.pop('evidence_poll_error',None)
            except sessions.Deadline:
                session['status']='settling';save_state(game,state)
                return 'Evidence polling yielded for scheduled release.'
            except (AgxError,OSError) as exc:
                session['evidence_poll_error']=str(exc)
                if game=='fps':
                    poll_error=exc
                else:
                    save_state(game,state)
                    log(f'{game}: evidence poll will retry: {exc}')
    focus=(state.get(watched) or {}).get('last') or {}
    if focus.get('match_id') and sessions.stage(session,now) in ('improve','stalled'):
        session['source_match']=focus['match_id']
    refresh_match_evidence(game, state, client, focus, session)
    if game == 'fps':
        corpus_version=hashlib.sha256(json.dumps([(str(p),sha) for _,p,sha in fps_evaluation.corpus(focus)]).encode()).hexdigest()[:16]
        if session.get('corpus_version') not in (None,corpus_version):
            session['no_progress']=0
            session.pop('retry_at',None)
        session['corpus_version']=corpus_version
    stage = sessions.stage(session, now)
    matches_remaining = sessions.matches_until_upload(state)
    if matches_remaining and stage in ('settling', 'upload'):
        session['status'] = 'waiting_upload_cadence'
        save_state(game, state)
        return f'Automatic upload waiting for {matches_remaining} more completed match(es).'
    if cadence_poll and stage in ('settling', 'upload') and session.get('continuous_work'):
        continuous.freeze(state, now, game=game)
    if stage in ('improve', 'stalled') and monitor_accounts.recover_retryable_wait(state, game, now=now):
        stage = sessions.stage(session, now)
        save_state(game, state)
    if game == 'racing' and stage in ('improve', 'stalled'):
        planning = state.get('racing_planning') or {}
        if planning.get('decision') in ('need_evidence', 'no_change'):
            if planning.get('context') == racing_evidence_key(cfg, state, focus) and not racing_completion_review_needed(state):
                session['status'] = 'waiting_evidence'
                save_state(game, state)
                return 'Racing waits for new evidence: ' + planning['reason'] + '; selected draft remains scheduled.'
            state.pop('racing_planning', None)
            session['no_progress'] = 0
            stage = sessions.stage(session, now)
    if game=='fps' and stage in ('improve','stalled'):
        from coach import fps_plan_workflow
        if poll_error is not None:
            return _session_infrastructure_retry(game, state, poll_error, evidence_poll=True)
        if stage == 'improve' and (monitor_issue := monitor_accounts.retryable_issue(state, 'fps')):
            session['status'] = 'waiting_evidence'
            save_state(game, state)
            return 'FPS research waiting_evidence: ' + monitor_issue['reason']
        if session.get('status') == fps_plan_workflow.WIN_HOLD:
            session['status'] = 'improving'
        plan=state.get('fps_planning') or {}
        if plan.get('decision') in fps_plan_workflow.DEFERRED and fps_plan_workflow.should_defer(plan, fps_plan_workflow.planning_context(cfg,state)):
            hosted = dict(plan.get('hosted_context') or {})
            if hosted.get('status') == fps_plan_workflow.RUNTIME_HOLD:
                session['status'] = fps_plan_workflow.RUNTIME_HOLD
                save_state(game, state)
                return plan['report']
            if not hosted.get('reason') and plan.get('reason'):
                hosted['reason'] = plan['reason']
            if not hosted.get('next_recheck') and plan.get('next_recheck'):
                hosted['next_recheck'] = plan['next_recheck']
            wait = hosted.get('research_status') or fps_plan_workflow.fps_plan_lifecycle.wait_state(
                plan.get('decision'), hosted)
            session['status'] = wait['state']
            save_state(game, state)
            return 'FPS research ' + fps_plan_workflow.fps_plan_lifecycle.summary(wait)
        if session.get('status') == fps_plan_workflow.RUNTIME_HOLD:
            session['status'] = 'improving'
    if game=='fps' and stage=='stalled' and not session.get('continuous_work'):
        # Repeated rejection should trigger a fresh, spaced diagnosis, not end
        # improvement for the entire round. Release/cutoff stages take priority.
        retry=session.get('strategy_retry_at')
        if not retry:
            delay=min(600,120*2**min(session.get('strategy_retries',0),3))
            session['strategy_retry_at']=(now+timedelta(seconds=delay)).isoformat()
        elif now>=sessions.timestamp(retry):
            session.update(no_progress=0,strategy_retries=session.get('strategy_retries',0)+1)
            session.pop('strategy_retry_at',None)
            state['fps_retry_generation']=state.get('fps_retry_generation',0)+1
            state.pop('repair_diagnosis',None)
            if state.get('code_best'):state['code_best']['stalls']=0
            stage=sessions.stage(session,now)
        if stage=='stalled':
            session['status']='stalled';save_state(game,state)
            return f"FPS no-progress backoff; fresh diagnosis at {session['strategy_retry_at']}; scheduled upload remains enabled."
    if stage == 'off': return 'Session stopped.'
    if session.get('status')=='missed_window' and publication_covers_session(state,session,watched):
        session.update(status='uploaded',selected_id=state['draft']['id'])
        save_state(game,state)
    if stage == 'complete':
        if session.get('status') == 'uploading':
            receipt = session.get('target_receipt') or {}
            confirmed = (receipt.get('draft_id') == session.get('selected_id') and bool(receipt.get('release_id')))
            confirmed = confirmed or (state.get('draft') or {}).get('uploaded_id') == session.get('selected_id')
            if not confirmed:
                confirmed = recover_published_draft(state, session.get('selected_id'))
            session.update(status='uploaded' if confirmed else 'confirmation_required')
            if not confirmed: session['error'] = 'Release was interrupted; review AGX admission before retrying.'
            save_state(game, state)
        if session.get('next_watch_at','') > now.isoformat():
            return f"Session {session['status']}; waiting for a new played result."
        session['next_watch_at'] = (now+timedelta(seconds=60)).isoformat()
        # Wait for a NEW played result before starting another round's session.
        message = watch_manual_game(cfg, game, state, client)
        result = state['B' if state.get('phase') == 'play_B' else 'A'].get('last') or {}
        mid = result.get('match_id')
        observed=state.get('round_observation') or {}
        if observed.get('round_state')=='failed' and not observed.get('match_assigned'):
            try:
                current_observation=sessions.timestamp(observed['observed_at'])>=sessions.timestamp(session['round_at'])
                newer_window=sessions.timestamp(observed['next_round']['start_at'])>sessions.timestamp(session['round_at'])
                if current_observation and newer_window and now>=sessions.timestamp(session['round_at']):
                    session['void_round_observed']=True
            except (KeyError,TypeError,ValueError):pass
        try:belongs_to_round=sessions.timestamp(result.get('created_at','')) >= sessions.timestamp(session['round_at'])
        except (ValueError,TypeError):belongs_to_round=False
        if mid and mid != session.get('source_match') and belongs_to_round and now >= sessions.timestamp(session['round_at']):
            info = round_payload(client, GAMES[game]['competition_id']).get('next_round') or {}
            if session.get('continuous_work'):
                continuous.promote(state,game)
            fresh = sessions.new(info)
            if session.get('continuous_work'):fresh['continuous_work']=True
            fresh['baseline'] = session_baseline(state,played=bool(session.get('continuous_work')))
            fresh['source_match'] = mid
            state['session'] = fresh; save_state(game, state)
        elif session.get('void_round_observed'):
            # A failed scheduler round has no played result. Wait for a genuinely
            # published future window instead of stalling forever or inventing a loss.
            info=observed.get('next_round') or round_payload(client,GAMES[game]['competition_id']).get('next_round') or {}
            if info.get('start_at') and sessions.timestamp(info['start_at']) > now:
                fresh=sessions.new(info)
                if sessions.timestamp(fresh['model_stop_at']) > now:
                    if session.get('continuous_work'):
                        continuous.promote(state,game)
                        fresh['continuous_work']=True
                    fresh.update(baseline=session_baseline(state,played=bool(session.get('continuous_work'))),source_match=mid,previous_void_session=session['id'])
                    state['session']=fresh
                    message=f"AGX failed to assign the preceding {game.upper()} round; re-armed for published round {fresh['round_at']} without recording a loss."
            save_state(game,state)
        else: save_state(game, state)
        return message
    if stage == 'missed':
        if publication_covers_session(state,session,watched):
            session.update(status='uploaded',selected_id=state['draft']['id'])
            save_state(game,state)
            return 'Published version already covers this round; waiting for its result.'
        if matches_remaining:
            session['status'] = 'cadence_skipped'
            save_state(game, state)
            return f'Round kept the live version. Automatic upload needs {matches_remaining} more completed match(es).'
        if game=='fps':
            info=round_payload(client,GAMES[game]['competition_id'])
            if info.get('round_state')=='failed':session['void_round_observed']=True
        session['status'] = 'missed_window'; save_state(game, state)
        return 'Session missed the 10–15 minute release window; retained draft without late upload.'
    if stage == 'upload':
        improvement_queue.mark('upload',game,started_at=now.isoformat())
        draft = state.get('draft') or {}
        selected_id = session.setdefault('selected_id',draft.get('id'))
        if game == 'racing' and session.get('continuous_work'):
            from coach import racing_experiment
            if not sessions.matches_until_upload(state):
                racing_experiment.record_opportunity(state, session.get('round_at'), selected_id)
        if selected_id != draft.get('id'):
            session.update(status='upload_failed',error='The selected draft changed during release preflight.')
            save_state(game,state)
            return 'Release stopped because the selected draft changed.'
        session['status'] = 'release_preflight'
        session.pop('error',None)
        save_state(game, state)
        from coach import fps_plan_workflow, upload_control
        alternate = (('account' in upload_control.read() or
                      monitor_accounts.read(STATE, game).get('state_id')) and hasattr(client, 'api_key') and
                     upload_control.account_key(upload_control.target()) != client.api_key)
        legacy_fps = (game == 'fps' and not fps_plan_workflow.is_plan(draft)
                      and not _operator_fps_revision(draft))
        if not draft.get('ready') or legacy_fps or (not alternate and draft.get('uploaded_id') == draft.get('id')):
            if draft.get('ready') and draft.get('uploaded_id')==draft.get('id') and state[watched].get('live_hash')==draft.get('id'):
                series.admitted(state,draft)
            session['status'] = 'no_candidate'
            if game == 'racing' and session.get('continuous_work'):
                racing_experiment.record_opportunity(state, session.get('round_at'), selected_id, 'retained_active')
            save_state(game, state)
            return ('Session ended; no new validated FPS plan draft to upload.'
                    if legacy_fps else 'Session ended; no new validated draft to upload.')
        if (superseded := (_draft_superseded_by_monitored(state, game, draft)
                           if not (game == 'fps' and _operator_fps_revision(draft)) else None)):
            session.update(status='no_candidate', error=superseded)
            if game == 'racing' and session.get('continuous_work'):
                racing_experiment.record_opportunity(state, session.get('round_at'), selected_id, 'superseded', superseded)
            save_state(game, state)
            return superseded
        try:
            deadline = sessions.timestamp(session['round_at'])-timedelta(minutes=10)
            with sessions.until(deadline.isoformat()):
                success = upload_draft(cfg, game, state, client, selected_id, request_id=session['id'])
            if success:session['status']='uploaded'
            elif (state.get('manual_result') or {}).get('status')=='retained_replay_hold':
                session.update(status='no_candidate',error=state['manual_result']['error'])
            elif (state.get('manual_result') or {}).get('status')=='confirmation_required':
                session.update(status='confirmation_required',error=state['manual_result']['error'])
            else:session['status']='upload_failed'
        except sessions.Deadline:
            if session.get('upload_started'):
                if recover_published_draft(state,selected_id):session['status']='uploaded'
                else:session.update(status='confirmation_required',error='AGX release was interrupted after the bundle request started. Check its saved release attempt.')
            else:
                session.update(status='retrying_preflight',error='Preflight time expired before the bundle request. Retrying the same draft within the release window.')
        except fps_evaluation.EvidenceUnavailable as exc:
            session.update(status='retrying_preflight',error=str(exc))
        except Exception as exc:
            if session.get('upload_started'):session.update(status='confirmation_required',error=str(exc))
            elif isinstance(exc,(AgxError,OSError)) and (not isinstance(exc,AgxError) or exc.status in (None,429,500,502,503,504)):
                session.update(status='retrying_preflight',error=str(exc))
            else:session.update(status='upload_failed',error=str(exc))
        if game == 'racing' and session.get('continuous_work'):
            racing_experiment.record_opportunity(state, session.get('round_at'), selected_id, session['status'], session.get('error'))
        save_state(game, state)
        return f"Session release {session['status']}; selected one draft for {session['round_at']}."
    if stage=='settling' and game=='fps':
        from coach import fps_plan_workflow
        draft=state.get('draft') or {}
        selected=draft.get('id')
        if (selected and draft.get('ready') and selected!=draft.get('uploaded_id')
                and selected!=session.get('settling_preflight_draft')
                and (fps_plan_workflow.is_plan(draft) or _operator_fps_revision(draft))):
            deadline=sessions.timestamp(session['upload_at'])
            for peer_game in GAMES:
                if peer_game==game:continue
                peer=load_state(peer_game).get('session') or {}
                if peer.get('enabled') and sessions.stage(peer,now) not in ('complete','missed'):
                    deadline=min(deadline,sessions.timestamp(peer['upload_at']))
            if deadline>now:
                session.update(status='settling',settling_preflight_draft=selected)
                save_state(game,state)
                try:
                    with sessions.until(deadline.isoformat()):
                        error,_=validate_release(game,state,selected)
                    if error:session['preflight_note']=error
                except sessions.Deadline:
                    session['preflight_note']='Preflight yielded at the next release time.'
                except (fps_evaluation.EvidenceUnavailable,ValueError,OSError) as exc:
                    session['preflight_note']=str(exc)
    if stage in ('settling', 'stalled','ready'):
        session['status'] = stage; save_state(game, state)
        return f"Session {stage}; selected draft waits for {session['upload_at']}."
    if session.get('retry_at') and now < sessions.timestamp(session['retry_at']):
        if session.get('status') == 'retrying_context':
            return f"Waiting for the bounded source-context retry at {session['retry_at']}; experiment budget unchanged."
        return f"Waiting to retry infrastructure at {session['retry_at']}; experiment budget unchanged."
    if session.get('continuous_work'):
        # Newly completed background exports belong to the publisher's state,
        # even while generation is delegated to an independent worker.
        save_state(game,state)
        if game == 'racing':
            from coach import racing_mac
            if reason := racing_mac.wait_reason(state, focus, continuous.working(state)):
                return reason
        return 'Continuous improvement uses the research worker; submission snapshot and upload stay on the coach.'
    if game=='racing':
        fps_state=load_state('fps');peer=fps_state.get('session') or {}
        if peer.get('enabled') and sessions.stage(peer,now) in ('improve','stalled') and improvement_queue.fps_focus_active(fps_state):
            session.update(status='yielding_to_fps_pass')
            save_state(game,state)
            return 'Racing yields shared model to the temporary FPS watch until a new FPS candidate passes; scheduled racing upload remains enabled.'
        if peer.get('enabled') and sessions.stage(peer,now) in ('improve','stalled'):
            retries=[sessions.timestamp(peer[k]) for k in ('retry_at','strategy_retry_at') if peer.get(k)]
            retries=[r for r in retries if r>now]
            if retries:
                session.update(status='yielding_to_fps',fps_retry_at=max(retries).isoformat())
                save_state(game,state)
                return f"Racing yields shared model for FPS retry at {session['fps_retry_at']}; scheduled racing upload remains enabled."
    if (game == 'racing' and session.get('prompt_budget_block')
            and session['prompt_budget_block'] == continuous.prompt_budget_key(cfg, state)):
        return session['last_error']
    if game == 'racing':
        continuous.prepare_racing_recovery(state, continuous.prompt_budget_key(cfg, state))
        if (state.get('research') or {}).get('context_block'):
            return state['research']['last_error']
    # Both games share a model. The earliest stop time prevents one game blocking the other's release.
    stops = [session['model_stop_at']]
    for other in GAMES:
        peer = load_state(other).get('session') or {}
        if peer.get('enabled') and sessions.stage(peer, now) in ('improve','stalled','ready','settling','upload'):
            stops.append(peer['model_stop_at'])
    deadline=min(stops)
    previous_draft = _copy(state.get('draft') or {})
    before = previous_draft.get('id')
    interrupted = False
    session['attempts'] += 1; session['status'] = 'improving'; session.pop('last_error',None);save_state(game, state)
    cycle_started=time.monotonic()
    improvement_queue.mark('improvement',game,started_at=datetime.now(timezone.utc).isoformat(),session_id=session.get('id'))
    try:
        with sessions.until(deadline):
            if game != 'fps' and not polled_evidence:
                watch_manual_game(cfg, game, state, client)
            # The independent racing baseline belongs only to the work copy.
            # Keep the selected release draft durable even during generation.
            if game=='racing':
                if not refresh_racing_draft(state) and not review_selected_racing_completion(cfg,state):
                    manual_improve(cfg,game,state,client,request_id=session['id'],baseline_override=session.get('baseline'))
            else:manual_improve(cfg,game,state,client,request_id=session['id'])
    except sessions.Deadline:
        from coach.omlx import close_stale_calls
        close_stale_calls('session model cutoff reached')
        session['status'] = 'settling'
        awareness.stage(game,'release_cutoff',store=STATE/'awareness')
        interrupted = True
    except RacingContextError as exc:
        session['attempts'] = max(0, session['attempts'] - 1)
        delay = continuous.recover_racing_context(state, {
            'block': continuous.prompt_budget_key(cfg, state), 'error': str(exc),
            'lookup_errors': exc.lookup_errors, 'available_references': exc.available_references})
        session.update(status=state['research']['status'], last_error=str(exc))
        session['retry_at'] = (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat() if delay is not None else None
        return str(exc)
    except OmlxPromptBudgetError as exc:
        session['attempts'] = max(0, session['attempts'] - 1)
        session.update(status='blocked_prompt_budget', last_error=str(exc),
                       prompt_budget_block=continuous.prompt_budget_key(cfg, state))
        return str(exc)
    except (AgxError, OmlxTransportError, fps_evaluation.EvidenceUnavailable, OSError) as exc:
        return _session_infrastructure_retry(game, state, exc)
    except Exception as exc:
        session['last_error'] = str(exc)
        awareness.stage(game,'retained',store=STATE/'awareness')
    finally:
        elapsed=round(time.monotonic()-cycle_started,2)
        session['model_work_seconds']=round(session.get('model_work_seconds',0)+elapsed,2)
        session['cycle_durations_seconds']=(session.get('cycle_durations_seconds',[])+[elapsed])[-12:]
        session['last_cycle_finished_at']=datetime.now(timezone.utc).isoformat()
        improvement_queue.mark('checking',game,started_at=None)
        save_state(game,state)
    after = (state.get('draft') or {}).get('id')
    seen = set(session.get('functional_keys') or [functional_draft_key(session.get('baseline') or {})])
    functional_key = functional_draft_key(state.get('draft') or {})
    if after and after != before and functional_key in seen:
        rejected_name=(state.get('draft') or {}).get('strategy',{}).get('name')
        state['draft'] = previous_draft
        after = before
        reason = 'The proposed setup and agent code repeat an already validated session draft.'
        session['last_error'] = reason
        state['manual_result']={'game':game,'action':'improve','request_id':session['id'],'status':'duplicate_skipped',
            'name':(previous_draft.get('strategy') or {}).get('name'),'draft_id':before,
            'revision':previous_draft.get('revision'),'candidate_ready':bool(previous_draft.get('ready')),
            'rejected_candidate_name':rejected_name,'blockers':['duplicate_functional'],
            'reason':reason,'rejection_reasons':[reason],
            'at':datetime.now(timezone.utc).isoformat()}
    if after and after != before:
        session.pop('retry_at',None);session['infrastructure_errors']=0
        session['accepted'] += 1; session['no_progress'] = 0
        session['candidates'] = (session['candidates'] + [{'id':after, 'name':state['draft']['strategy']['name'],
            'at':datetime.now(timezone.utc).isoformat(), 'experiment':state['draft'].get('experiment'),
            'book':{k:v for k,v in state['draft']['strategy'].items() if k not in ('name','thesis')},
            'selection':(state.get('racing_selection') or {}).get('selection',{}).get('status',
                'latest offline-tested experiment; no measured win-rate ranking') if game=='racing' else
                'latest offline-tested experiment; no measured win-rate ranking'}])[-100:]
        session['functional_keys'] = sorted(seen | {functional_key})
        archive = STATE/'sessions'/session['id']; archive.mkdir(parents=True,exist_ok=True)
        (archive/f"{session['attempts']:04d}.json").write_text(json.dumps(state['draft'],ensure_ascii=False))
    elif game == 'fps' and fps_plan_workflow.is_monitor_retry_plan(state.get('fps_planning')):
        retry_at = ((state.get('fps_planning') or {}).get('hosted_context') or {}).get('retry_at')
        session['status'] = 'waiting_evidence'
        session['monitor_retry_wait'] = True
        if retry_at:
            session['retry_at'] = retry_at
    elif not interrupted: session['no_progress'] += 1
    save_state(game, state)
    return f"Session cycle {session['attempts']}: {session['accepted']} validated revisions; release {session['upload_at']}."


def reconcile_publication_generation(state, control):
    """A resumed publisher must select and validate in the new window."""
    generation = upload_control.generation(control)
    previous = state.get('publication_generation', upload_control.INITIAL_GENERATION)
    if previous == generation:
        return False
    state['publication_generation'] = generation
    state.pop('release_preflight', None)
    session = state.get('session') or {}
    for key in ('settling_preflight_draft', 'preflight_note', 'next_watch_at'):
        session.pop(key, None)
    if not session.get('upload_started') and session.get('status') != 'uploaded':
        for key in ('release_snapshot', 'snapshot_at', 'selected_id'):
            session.pop(key, None)
    return True


def watch_paused_game(cfg, game, state, client, *, monitoring=False):
    """Read official evidence independently of round publication deadlines."""
    session = state.setdefault('evidence_poll', {}) if monitoring else (
        state.get('session') or state.setdefault('evidence_poll', {}))
    session['uploads_paused'] = True
    now = datetime.now(timezone.utc)
    poll_at = session.get('evidence_poll_at')
    if client is not None and (not poll_at or now >= sessions.timestamp(poll_at)):
        session['evidence_poll_at'] = (now + timedelta(seconds=60)).isoformat()
        try:
            with sessions.until(session['evidence_poll_at']):
                watch_manual_game(cfg, game, state, client)
                watched = 'B' if state.get('phase') == 'play_B' else 'A'
                focus = state[watched].get('last') or {}
                if focus.get('match_id'):
                    session['source_match'] = focus['match_id']
                refresh_match_evidence(game, state, client, focus, session, monitoring=monitoring)
                refresh_played_backlog(game, state, client, exclude=focus.get('match_id'))
            session.pop('evidence_poll_error', None)
        except sessions.Deadline:
            session['evidence_poll_error'] = 'Official evidence polling timed out.'
        except (AgxError, OSError) as exc:
            session['evidence_poll_error'] = str(exc)
    save_state(game, state)
    message = ('Monitoring only. Official results and evidence polling are enabled.' if monitoring
               else 'Uploads paused; evidence polling and independent research remain enabled.')
    if session.get('evidence_poll_error'):
        message += ' Evidence poll will retry: ' + session['evidence_poll_error']
    return message


def refresh_match_evidence(game, state, client, focus, session, *, monitoring=False):
    if focus.get('match_id'):
        focus['training']=training.read(client,game,current_replay_focus(game,state,focus),background=True)
        record_played_package(game, state, focus)
        trace=focus.get('training') or {}
        if trace.get('status')=='verified' and trace.get('match_id')==focus['match_id']:
            trace_version=f'{focus["match_id"]}:{trace.get("seat")}:{trace.get("sha256")}'
            if session.get('training_version')!=trace_version:
                session['training_version']=trace_version
                if 'verified own-seat trace' in str(session.get('last_error') or ''):
                    session.update(no_progress=0,infrastructure_errors=0)
                    session.pop('retry_at',None)
        if game=='fps':fps_workflow.reconcile_observations(state,focus,STATE)
        from coach import fps_match_data, racing_match_data
        collector=fps_match_data if game=='fps' else racing_match_data
        focus['public_analysis']=collector.read(client,focus,background=True)
        analysis=focus.get('public_analysis') or {}
        if analysis.get('status')=='verified':
            if game=='racing':
                from coach import racing_cycle,racing_rules
                racing_rules.reconcile(focus, monitor_accounts.logs(STATE, game))
                if not monitoring:
                    from coach import racing_experiment
                    racing_experiment.observe(state, focus)
                    if session.get('continuous_work') and client is not None and not racing_experiment.ready(state):
                        racing_cycle.restore_priority_replay(client,state,focus)
            focus['spatial_awareness']=map_awareness.refresh(game,focus,store=STATE/'awareness')
            from coach import map_catalog
            map_catalog.record(game,focus)
            version=f'{analysis.get("match_id")}:{analysis.get("schema")}'
            if session.get('public_analysis_version')!=version:
                session.update(public_analysis_version=version,no_progress=0)
                session.pop('retry_at',None)


def current_replay_focus(game, state, focus):
    if f'{game}_monitor_upload' in state:
        return {**focus, '_monitor_replay': True}
    return focus


def record_played_package(game, state, focus):
    package = series.played_identity(game, focus)
    if package:
        focus['played_package'] = package
        pending = state.get('played_evidence_pending')
        if pending is not None and focus['match_id'] in pending:
            pending.remove(focus['match_id'])
        if outcomes.eligible(focus):
            outcomes.sync(state, game, [focus])


def refresh_played_backlog(game, state, client, *, exclude):
    """Resolve matches recorded between polls without delaying the latest one."""
    pending = state.get('played_evidence_pending') or []
    target = next((mid for mid in pending if mid != exclude), None)
    if target is None:
        return
    pending.remove(target)
    row = next((item for item in state.get('match_outcomes', []) if item['match_id'] == target), None)
    if row and not (row.get('played_package') or {}).get('account_id'):
        pending.append(target)
        record_played_package(game, state, {**row, 'training': training.read(client, game, row, background=True)})


def watch_manual_game(cfg, game, state, client) -> str:
    """Record live results without generating or submitting revisions during manual control."""
    slot = "B" if state.get("phase") == "play_B" else "A"
    match, rnd = fresh_match(client, game, state[slot], state, include_before_activation=True)
    rnd=rnd or {}
    state['round_observation']={'observed_at':datetime.now(timezone.utc).isoformat(),
        'round_state':rnd.get('round_state'),'match_assigned':bool(rnd.get('round_match')),
        'next_round':_copy(rnd.get('next_round') or {})}
    assigned = rnd.get('round_match')
    if isinstance(assigned, dict):
        state['round_observation']['match_id'] = assigned.get('job_id') or assigned.get('id')
    if not match:
        if (game == 'racing' and 'racing_monitor_upload' in state and not upload_control.monitoring_only()
                and not upload_control.read()['paused'] and not (state.get('session') or {}).get('enabled')):
            focus = state[slot].get('last') or {}
            refresh_match_evidence(game, state, client, focus, state.setdefault('evidence_poll', {}))
        if (game == 'fps' and not upload_control.read()['paused']
                and not (state.get('session') or {}).get('enabled')):
            from coach import fps_live_budget, fps_match_data

            focus=state[slot].get('last') or {}
            if focus.get('match_id') and ((focus.get('training') or {}).get('status')!='verified'
                    or ('fps_monitor_upload' in state and fps_live_budget._verified_release_trace(focus) is None)):
                focus['training']=training.read(client,game,current_replay_focus(game,state,focus),background=True)
            record_played_package(game, state, focus)
            if focus.get('match_id'):
                public = fps_match_data.read(client, focus, background=True)
                if public is not None:
                    focus['public_analysis'] = public
            fps_workflow.reconcile_observations(state,focus,STATE)
        save_state(game,state)
        control = ' Timed session controls the next upload.' if (state.get('session') or {}).get('enabled') else ' Manual control: uploads require Upload to AGX.'
        return waiting(rnd, slot) + control
    remember(state[slot], match, game)
    attach_standings(client, game, state[slot]["last"])
    played = (series.played_book(state, game, state[slot]['last']) if game == 'fps'
              else played_for_result(state, state[slot]['last']))
    if outcomes.eligible(match):
        outcomes.sync(state,game,[state[slot]['last']])
    if game=='fps':fps_workflow.observe(state,state[slot]['last'],played)
    save_state(game, state)
    result = state[slot]["last"]
    log_game(cfg, game, state, slot, match, client, played=played,
             decision="win" if we_won(game, result) else "loss", mode="manual",
             evidence_text=situation_text(game, result, played),
             action="recorded result; draft and upload remain under manual control")
    return "Recorded match result; waiting for manual improve or upload."


def refresh_racing_draft(state):
    """Validate a harness wrapper update without changing the selected strategy."""
    from coach.round_control import reservation
    selected = state.get('draft') or {}
    code = runtime_code('racing')
    from coach import racing_driver
    if (not (state.get('session') or {}).get('enabled') or reservation(state) or
            selected.get('author', 'omlx') != 'omlx' or not selected.get('ready') or
            not selected.get('strategy') or racing_driver.unpack(selected.get('code') or code)[0] == code):
        return False
    if not selected.get('id') or selected['id'] != draft_id(selected):
        raise ValueError('Selected racing draft changed before harness refresh')
    code=racing_driver.refresh_wrapper(selected.get('code') or code,code)
    watched = 'B' if state.get('phase') == 'play_B' else 'A'
    focus = (state.get(watched) or {}).get('last') or {}
    trace = focus.get('training') or {}
    if (focus.get('status') != 'succeeded' or not focus.get('match_id') or
            trace.get('status') != 'verified' or trace.get('match_id') != focus['match_id'] or
            trace.get('seat') != focus.get('seat')):
        raise training.EvidenceUnavailable('Waiting for the verified current racing trace before refreshing its wrapper')
    valid, report = check('racing', code, selected['strategy'])
    if not valid:
        raise ValueError('Racing wrapper refresh failed functional validation: ' + report)
    valid, replay = validation_policy.replay('racing', code, selected['strategy'], focus)
    if not valid:
        raise ValueError('Racing wrapper refresh failed recorded-input validation: ' + replay)
    updated = _copy(selected)
    updated.update(code=code, revision=int(selected.get('revision') or 0) + 1,
                   at=datetime.now(timezone.utc).isoformat(), ready=True, upload_requested=False,
                   validation_stage='recorded_input_compatibility', match_validated=False,
                   report=report + '\n' + replay + '\nPASS harness_runtime_refresh: Same selected strategy; '
                       'updated track dispatcher passed recorded inputs. Pace and race outcomes remain unmeasured.',
                   harness_revision={'parent_draft_id': selected['id'], 'kind': 'track_dispatch',
                       'basis_match_id': focus['match_id'],
                       'previous_code_sha256': hashlib.sha256((selected.get('code') or '').encode()).hexdigest(),
                       'code_sha256': hashlib.sha256(code.encode()).hexdigest()})
    for key in ('uploaded_id', 'active_from', 'release_files', 'series_version', 'series_id'):
        updated.pop(key, None)
    updated['id'] = draft_id(updated)
    series.stamp(state, updated)
    if state.get('counted_series'):
        updated['release_files'] = release.prepare('racing', state, updated)
    state['draft'] = updated
    state['manual_result'] = {'game': 'racing', 'action': 'improve', 'status': 'no_upload',
        'request_id': state['session'].get('id'), 'draft_id': updated['id'],
        'name': updated['strategy']['name'], 'revision': updated['revision'], 'candidate_ready': True,
        'candidate_passed': updated['report'].count('PASS'),
        'candidate_total': updated['report'].count('PASS') + updated['report'].count('FAIL'),
        'blockers': [], 'at': updated['at'],
        'change': 'Refreshed the harness track dispatcher with the same selected strategy.'}
    save_state('racing', state)
    log('racing: selected strategy retained in a replay-validated harness wrapper revision')
    return True


def racing_completion_review_needed(state):
    draft=state.get('draft') or {}
    if (not draft.get('ready') or not draft.get('id') or draft.get('id')==draft.get('uploaded_id')
            or draft.get('author','omlx')!='omlx'):return False
    ledger=racing_workflow.coverage(state,monitor_accounts.logs(STATE, 'racing'))
    return bool(racing_workflow.completion_problem(draft.get('experiment') or {},ledger))


def review_selected_racing_completion(cfg,state):
    """Review a pending legacy draft without generating another setup or version."""
    if not racing_completion_review_needed(state):return False
    from coach.round_control import require_model_allowed
    require_model_allowed(state)
    selected=state['draft'];identity=draft_id(selected)
    if identity!=selected['id']:raise ValueError('Selected draft changed before its completion review')
    ledger=racing_workflow.coverage(state,monitor_accounts.logs(STATE, 'racing'))
    focus=awareness.latest(state)
    awareness.begin('racing',focus,cfg.omlx_model,store=STATE/'awareness')
    from coach import racing_evaluation
    answer=chat_json(cfg.omlx_url,cfg.omlx_model,[
        {'role':'system','content':'Review the existing selected racing experiment, without changing, renaming or generating a setup. '
         'Return JSON with comparison, change, hypothesis, evidence, plan, uncertainty, awareness, selected_priority and completion. '
         'completion has source_match_id, hypothesis, pace_tradeoff, falsifier and cross_track_risk. '
         'The source_match_id must be the latest_failure match. Distinguish a bounded completion hypothesis from proven safety. '
         'No same-match finisher exists when field_finishers=0. Explain unknowns; a clean causal pair is not required to review an experiment. '
         'The only output is review metadata. Preserve the exact selected setup. '+awareness.planning_contract('racing')},
        {'role':'user','content':json.dumps({'selected_strategy':selected['strategy'],
            'selected_experiment':selected.get('experiment'),'completion_evidence':ledger,
            'baseline':(state.get('session') or {}).get('baseline',{}).get('strategy'),
            'rsi_evaluation':racing_evaluation.prompt(state),
            'shared_awareness':awareness.read('racing',STATE/'awareness')},ensure_ascii=False)}],
        cfg.omlx_key,timeout=150,max_tokens=2400,think=False,label='racing · selected completion review')
    experiment={**(selected.get('experiment') or {}),'completion':answer.get('completion')}
    issue=racing_workflow.completion_problem(experiment,ledger)
    if issue:raise OmlxError('Selected completion review incomplete: '+issue)
    if draft_id(state['draft'])!=identity:raise ValueError('Selected draft changed during completion review')
    selected['experiment']=experiment
    selected['assessment']={**(selected.get('assessment') or {}),'completion':racing_workflow.completion_assessment(
        experiment,(state.get('session') or {}).get('baseline',{}).get('strategy') or selected['strategy'],selected['strategy'],ledger)}
    awareness.plan('racing',answer,focus,cfg.omlx_model,store=STATE/'awareness')
    awareness.validated('racing',False,{'validation_kind':'metadata_review',
        'selection_status':'review_only','measurement_status':(state.get('racing_rsi') or {}).get('stage'),
        'reasons':['Reviewed the existing hypothesis; no driving comparison was performed.']},
        draft_id=identity,store=STATE/'awareness')
    state['racing_planning']={'decision':'no_change','reason':'Selected completion experiment reviewed; its real-match finish outcome remains unproven.',
                             'context':racing_evidence_key(cfg,state,focus)}
    save_state('racing',state)
    return True


def manual_improve(cfg, game, state, client, upload: bool = False, request_id=None, baseline_override=None) -> bool:
    """Improve a local working copy only. Legacy upload arguments cannot submit it."""
    if upload_control.monitoring_only():
        raise ValueError('Monitoring-only mode suspends tactical research and candidate selection.')
    from coach.round_control import require_model_allowed
    require_model_allowed(state)
    if game=='fps':
        return manual_fps_plan(cfg,state,client,request_id)
    from coach import racing_experiment
    if getattr(cfg, 'omlx_url', None) and racing_experiment.ready(state):
        return racing_experiment.improve(cfg, state, client, request_id)
    state["manual_review"] = True
    save_state(game, state)
    watched = "B" if state.get("phase") == "play_B" else "A"
    previous = state.get("draft") or {}
    focus = state[watched].get("last") or state["A"].get("last") or {}
    latest_official = focus
    from coach import racing_cycle, racing_ghost_tasks
    damage_cases = racing_cycle.crossover_damage_cases(state, latest_official)
    focus = racing_cycle.research_focus(state, latest_official)
    available_damage = [(row, replay) for row in damage_cases
                        if (replay := racing_cycle.verified_replay(row['match_id']))]
    damage_replays = [replay for _, replay in available_damage]
    witnessed_damage = {replay['match_id'] for replay in damage_replays}
    missing_damage = [row['match_id'] for row in damage_cases if row['match_id'] not in witnessed_damage]
    if damage_cases and (not damage_replays or focus is latest_official):
        raise fps_evaluation.EvidenceUnavailable('Waiting for the Crossover damage replays and the verified traffic control.')
    from coach import racing_driver, racing_evaluation, racing_mac, racing_reference
    played_parent = None
    if latest_official.get('status') == 'succeeded' and latest_official.get('match_id'):
        from coach import match_retention
        if match_retention.latest_only(training.STORE):
            trace = training.read(client, game, latest_official, background=True)
            if (trace or {}).get('status') == 'verified':
                latest_official['training'] = trace
        comparison_focus, generation_base, played_parent = racing_reference.played_parent(state, latest_official)
        if not played_parent:
            raise fps_evaluation.EvidenceUnavailable('Waiting for the exact archived AGX bundle and verified own-seat trace of the last Racing result.')
    else:
        generation_base = baseline_override or session_baseline(state, played=True)
        comparison_focus, generation_base = racing_reference.comparison(state, focus, generation_base)
    stable_base = generation_base
    damage_control = None
    independent_pace = (not damage_cases and racing_mac.independent_trial_research(state, latest_official)
                        and not racing_reference._damage_retirement(focus))
    if state.get('racing_baselines_initialized') and (state.get('session') or {}).get('continuous_work'):
        diagnostic = racing_mac.assess(state, generation_base, generation_base, focus, diagnose=True,
                                       **({'pace_only':True} if independent_pace else {}))
        sim_baseline = state['racing_sim_baseline'] = racing_cycle.measurement(diagnostic)
        racing_cycle.record_calibration(diagnostic,focus)
        if official_damage := racing_cycle.official_failure(state, latest_official):
            sim_baseline['latest_official_damage'] = official_damage
        if (diagnostic.get('full_incident') or {}).get('observed_reproduced') is False:
            save_state(game,state)
            raise fps_evaluation.EvidenceUnavailable(
                (diagnostic['reason'] if sim_baseline.get('incident_verdict') == 'unexplained_damage'
                 else 'Recorded controls did not reproduce the incident.')
                + ' Selecting another damage replay for calibration.')
        if diagnostic.get('status') != 'baseline_measured':
            raise fps_evaluation.EvidenceUnavailable(diagnostic['reason'])
        from coach import racing_coverage, racing_pace
        parent_info = None
        if damage_cases:
            from coach import racing_damage_probe
            if not played_parent:
                raise fps_evaluation.EvidenceUnavailable('Waiting for the exact played Crossover car package.')
            damage_control = generation_base
            damage_inputs = []
            for official, replay in available_damage:
                measured = racing_mac.assess(state, generation_base, generation_base, replay, diagnose=True)
                full = measured.get('full_incident')
                if not full:
                    raise fps_evaluation.EvidenceUnavailable(measured['reason'])
                observed = racing_cycle.official_failure(state, replay) or {}
                advisory = full['observed'].get('left_edge_advisory') or {}
                last_sample, warning_sample = racing_damage_probe.approach_samples(
                    replay, full['incident_tick'], advisory.get('first_warning_tick'))
                damage_inputs.append({**official, 'damage_tick':full['incident_tick'],
                    'weather_at_incident':measured.get('target_regime'), 'verdict':full.get('verdict'),
                    'left_edge_advisory':advisory, 'warning_sample':warning_sample,
                    'last_racing_sample':last_sample or observed.get('last_racing_sample')})
            required_ids = [row['match_id'] for row in damage_cases]
            sim_baseline['crossover_damage_target'] = {
                'baseline_sha256':generation_base['bundle_sha256'], 'version':generation_base['series_version'],
                'evaluator':diagnostic['evaluator'], 'probe_inputs_version':racing_damage_probe.INPUT_VERSION,
                'match_ids':required_ids, 'cases':damage_inputs,
                'missing_match_ids':missing_damage}
        else:
            generation_base, parent_info = racing_cycle.development_parent(
                state,focus,latest_official,stable_base,diagnostic,played_only=bool(played_parent))
        if not damage_cases:
            if parent_info:
                sim_baseline['development_parent'] = parent_info
            distance = racing_coverage.measure(Path(generation_base['archive']))
            winner_flag = racing_pace.winner_flag(latest_official)
            if winner_flag:
                sim_baseline['winner_flag'] = {**winner_flag, 'synthetic_cases':[
                    {'profile':row['profile'], 'baseline':timing} for row in distance['cases']
                    if (timing := racing_pace.simulated_flag(row,winner_flag)) is not None]}
            cases = sim_baseline['distance_cases'] = [
                {**{k:r[k] for k in ('track','profile','end','completed_laps','clean','elapsed_s','min_road_m',
                                      'distance_m','pit_stops','clock_s')},
                 'first_event':next(iter(r.get('events',[])),None)}
                for r in distance['cases']]
            if target := racing_cycle.distance_target(state, latest_official, parent_info, cases,
                                                       damage_checkpoint=bool(damage_control)):
                sim_baseline['distance_target'] = target
            elif played_parent and not racing_reference._damage_retirement(focus):
                try:
                    progress, ghost_task = racing_ghost_tasks.select(state, focus, generation_base)
                except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
                    raise fps_evaluation.EvidenceUnavailable(f'Winner-ghost pace baseline unavailable: {exc}') from exc
                sim_baseline['ghost_work'] = progress
                if ghost_task:
                    sim_baseline['ghost_task'] = ghost_task
                elif progress['status'] in ('target_reached', 'exhausted'):
                    save_state(game, state)
                    raise fps_evaluation.EvidenceUnavailable(
                        'The played version reached the ghost pace target.' if progress['status'] == 'target_reached'
                        else 'The supported winner-ghost pace tasks on this build have recorded outcomes. Waiting for new evidence.')
        save_state(game,state)
    base = generation_base.get("strategy") or state[watched].get("strategy") or state["A"]["strategy"]
    base_code = generation_base.get("code") or runtime_code(game)
    if not generation_base.get('archive'):
        base_code = racing_driver.refresh_wrapper(base_code, runtime_code(game))
    racing_evaluation.prepare(state,comparison_focus,{'strategy':base,'code':base_code})
    work = _copy(state)
    from coach import improvement_plan
    work['_candidate_focus'] = _copy(focus)
    work['_racing_played_parent'] = played_parent
    work['_draft_workspace'] = True
    work['_improvement_basis'] = improvement_plan.basis(cfg,game,work)
    work.pop('_plan_job_id',None)
    work.pop('generation_error',None)
    work.pop('latest_behavior_rejection',None)
    work.pop('latest_peek_rejection',None)
    work.pop('_fps_tested_implementation',None)
    work["_draft_workspace"] = True
    work["A"]["strategy"], work["A"]["code"], work["A"]["last"] = _copy(base), base_code, _copy(focus)
    work["_candidate_focus"] = _copy(focus)
    work["_racing_comparison_focus"] = _copy(comparison_focus)
    work["refine"] = None
    work["draft_context_note"] = (
        "Generate one hypothesis from the supplied baseline. Check the previously tested changes "
        "listed in the evidence before proposing it. Match statistics belong to the recorded played "
        "version; check its provenance. Keep passing checks and define the new experiment."
    )
    if work.get("code_best"):
        work["code_best"]["stalls"] = 0
    work.pop('racing_planning', None)
    planning_context=racing_evidence_key(cfg,state,focus) if game=='racing' else None
    mode = "win" if we_won(game, focus) else "loss"
    deferred = None
    from coach import racing_damage_probe
    simulation = state.get('racing_sim_baseline') or {}
    ghost_task = simulation.get('ghost_task')
    damage_target = simulation.get('crossover_damage_target')
    probe = racing_damage_probe.next_probe(damage_target) if damage_cases and not simulation.get('distance_target') else None
    try:
        if probe:
            generated = racing_damage_probe.candidate(generation_base, probe)
            work['B'].update(strategy=generated['strategy'], code=generated['code'])
            work['racing_experiment'] = experiment = generated['experiment']
            work['plan_ready'] = True
            diagnosis = {'decision':'implement','target':'driver','function':experiment['lever'],
                         'change':experiment['hypothesis'],'hypothesis':experiment['hypothesis'],
                         'objective':'Screen one Crossover damage-approach change against the deployed car.',
                         'evidence':['The recorded approach crossed the projected left-edge warning.'],
                         'uncertainty':'The probe measures the approach geometry while the AGX damage cause is unresolved.'}
            improvement_plan.install(work,game,work['_improvement_basis'],diagnosis)
            improvement_plan.begin(work,work['_improvement_basis'])
            awareness.begin(game,focus,'local replay probe',store=STATE/'awareness')
            awareness.plan(game,diagnosis,focus,'local replay probe',store=STATE/'awareness')
        else:
            write_plan(cfg, game, work, client, mode, focus)
        if game == 'racing':
            state.pop('racing_planning', None)
    except racing_workflow.NoNewRacingExperiment as exc:
        deferred = exc
        work['plan_ready'] = False
        work['racing_planning'] = {'decision':exc.kind, 'reason':exc.reason,
                                  'context':planning_context}
        awareness.stage(game,'waiting_evidence',store=STATE/'awareness')
    except OmlxTransportError:
        raise
    except OmlxError as exc:
        # A malformed implementation belongs to the current job, not a fresh
        # comprehensive diagnosis on every infrastructure retry.
        if not work.get('_plan_job_id'):
            improvement_plan.planning_failed(work,game,work['_improvement_basis'],exc)
            raise
        work['plan_ready'] = False
        work['generation_error'] = str(exc)
        work['repair_feedback'] = 'Repair the current planned implementation: '+str(exc)
    finally:
        # Naming/protocol/network errors must not discard a gate-passing body.
        # Live slots and selected drafts remain unchanged until all acceptance checks pass.
        for key in ("code_best", "code_log", "gate", "repair_diagnosis", "repair_blockers", "repair_feedback", "decisions", "racing_experiments", "racing_assessment", "racing_experiment", "racing_planning", "fps_code_quality", "fps_planning", "fps_baseline_evidence", "fps_experiments", "behavior_feedback", "improvement_plan", "improvement_plan_history"):
            if key in work:
                state[key] = work[key]
        save_state(game,state)
    accepted = False
    racing_feedback=None
    mac_review=None
    assessment=None
    report = (work.get("code_best") or {}).get("report") or (work.get('gate') or {}).get('report') or ""
    early_rejection=work.get('latest_behavior_rejection') if not work.get('plan_ready') else None
    peek_rejection=work.get('latest_peek_rejection') if not work.get('plan_ready') else None
    if early_rejection:
        assessment=early_rejection['assessment']
        report=early_rejection['functional_report']+'\n'+fps_evaluation.report(assessment)
    elif peek_rejection:
        report=peek_rejection['report']
    if work.get("plan_ready"):
        proposed = work["B"]
        cross_track = racing_cycle.cross_track_distance(simulation, focus)
        distance_target = simulation.get('distance_target')
        experiment = racing_cycle.attach_traffic_assignment(work, focus)
        test_target = experiment.get('test_target')
        if generation_base.get('archive') and not played_parent and not damage_cases:
            proposed['code'] = racing_driver.refresh_wrapper(proposed.get('code') or base_code, runtime_code(game))
        if state.get('racing_baselines_initialized') and generation_base.get('archive'):
            shared = bool((work.get('racing_experiment') or {}).get('shared_race_rule')
                          or (state.get('racing_sim_baseline') or {}).get('development_parent',{}).get('failing'))
            proposed['code'] = racing_mac.scope_driver(proposed, generation_base, focus,
                shared_race_rule=shared, circuit_only=bool(damage_cases or test_target),
                distance_track=distance_target['track'] if distance_target else None)
        improvement_plan.validating(work)
        save_state(game,work)
        awareness.stage(game,'validating',store=STATE/'awareness')
        accepted, report = check(game, proposed.get("code") or runtime_code(game), proposed["strategy"])
        if accepted:
            replay_ok, replay_report = validation_policy.replay(game, proposed.get('code') or runtime_code(game), proposed['strategy'], work.get('_candidate_focus'))
            report += '\n' + replay_report
            state['replay_feedback'] = '' if replay_ok else replay_report
            accepted = replay_ok
        if accepted and game=='racing':
            if state.get('racing_baselines_initialized'):
                from coach import racing_corner_screen
                target = distance_target
                corner = racing_corner_screen.assess(proposed, generation_base, target) if racing_corner_screen.applies(target) else None
                if corner is not None and not corner['ok']:
                    mac_review = {**corner, 'match_id':focus['match_id'], 'scope':racing_reference.context(focus),
                                  'draft_id':draft_id(proposed), 'baseline_id':stable_base.get('id'),
                                  'baseline_sha256':stable_base.get('bundle_sha256')}
                else:
                    paired = racing_cycle.screen_crossover_damage(
                        state, proposed, damage_control, damage_replays, focus,
                        change_parent=generation_base if generation_base is not damage_control else None) if damage_control else None
                    if paired and not paired['ok']:
                        mac_review = {'ok':False,'status':'crossover_damage_hold','reason':paired['reason'],
                                      'match_id':focus['match_id'],'scope':racing_reference.context(focus),
                                      'draft_id':draft_id(proposed)}
                    else:
                        mac_review = racing_mac.assess(state, proposed, stable_base, focus,
                            **({'change_parent': generation_base} if generation_base is not stable_base else {}),
                            **({'distance_target': cross_track} if cross_track else {}),
                            **({'pace_only':True} if independent_pace and test_target and not ghost_task else {}),
                            **({'test_target':test_target} if test_target else {}),
                            **({'ghost_task':ghost_task} if ghost_task else {}))
                    if paired:
                        mac_review['crossover_damage'] = paired
                if corner is not None:
                    mac_review['corner_screen'] = corner
                if mac_review['ok'] and missing_damage:
                    mac_review.update(ok=False,status='crossover_replays_pending',
                                      reason='Available Crossover checks passed. Required damage replays are still pending.')
                if mac_review['ok'] and focus.get('match_id') != latest_official.get('match_id'):
                    preservation = racing_cycle.protect_other_track(state, proposed, latest_official)
                    mac_review = {**mac_review, 'other_track_replay':preservation}
                    if not preservation['ok']:
                        mac_review.update(ok=False,status='regression',reason=preservation['reason'])
                experiment = work.get('racing_experiment') or {}
                racing_cycle.record_test(state, mac_review,
                    experiment.get('hypothesis') or experiment.get('why_this_lever'), target)
                racing_ghost_tasks.record(state, ghost_task, mac_review)
                racing_cycle.keep_incident_repair(proposed,mac_review,generation_base)
                from coach import racing_proposal_replay
                try:
                    racing_proposal_replay.remember(STATE, proposed, mac_review, generation_base, stable_base, damage_control)
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    log(f'Racing proposal replay could not be saved: {exc}')
                state['racing_mac_result'] = mac_review
                work.setdefault('racing_assessment', {})['mac_cpu'] = mac_review
                state['racing_assessment'] = work['racing_assessment']
                accepted = mac_review['ok']
                report += '\n' + ('PASS' if accepted else 'FAIL') + ' racing_mac: ' + mac_review['reason']
                racing_feedback = {'validation_kind': 'mac_cpu', 'selection_status': mac_review['status'],
                                   'reasons': [mac_review['reason']]}
        if accepted and game=='racing':
            if racing_driver.unpack(proposed.get('code') or runtime_code(game))[1]!=racing_driver.unpack(base_code or runtime_code(game))[1]:
                driver_assessment=validation_policy.assess_driver(proposed['code'],proposed['strategy'],base_code,base,comparison_focus)
                accepted=validation_policy.driver_allowed(driver_assessment)
                report+='\n'+('NOTE' if validation_policy.experimental(game) and accepted else 'PASS' if accepted else 'FAIL')+' driver_experiment: '+json.dumps(driver_assessment)
                state['replay_feedback']='' if accepted else 'Driver experiment rejected: '+json.dumps(driver_assessment)
                work.setdefault('racing_assessment',{})['driver_behavior']=driver_assessment
                state['racing_assessment']=work['racing_assessment']
            if accepted:
                racing_result=racing_evaluation.assess(proposed.get('code') or runtime_code(game),proposed['strategy'],
                    base_code or runtime_code(game),base,comparison_focus)
                incumbent=None
                if racing_result.get('ok') and previous.get('ready') and previous.get('id')!=previous.get('uploaded_id'):
                    incumbent=racing_evaluation.assess(proposed.get('code') or runtime_code(game),proposed['strategy'],
                        previous.get('code') or runtime_code(game),previous['strategy'],comparison_focus)
                selection=racing_evaluation.choose(proposed,previous,{'strategy':base,'code':base_code},racing_result,incumbent,
                    source_match_id=focus.get('match_id'))
                racing_feedback=racing_evaluation.feedback(racing_result,selection)
                racing_evaluation.record(state,proposed,racing_result,selection)
                accepted=selection['ok']
                work.setdefault('racing_assessment',{}).update(local_dynamics=racing_result,selection=selection,
                    incumbent_comparison=incumbent)
                state['racing_assessment']=work['racing_assessment']
                report+='\n'+('PASS' if accepted else 'FAIL')+' racing_selection: '+json.dumps(selection)
                state['replay_feedback']='' if accepted else 'Racing selection: '+json.dumps(selection)
        if accepted:
            new = {"strategy": _copy(proposed["strategy"]), "code": proposed.get("code"),
                   "ready": True, "report": report, "upload_requested": False,
                   "context": candidate_context(work), "revision": int(previous.get("revision") or 0) + 1,
                   "at": datetime.now(timezone.utc).isoformat(),
                   "experiment": work.get("racing_experiment"), "assessment": work.get("racing_assessment")}
            new['optimization_goal']='balanced'
            if game=='racing':
                new.update(validation_stage=selection['status'],match_validated=False,
                           source_match_id=focus.get('match_id'),baseline_key=racing_evaluation.identity(base,base_code),
                           evaluation_version=racing_evaluation.VERSION)
                if reference := racing_reference.provenance(comparison_focus):
                    new['racing_reference'] = reference
                if played_parent:
                    new['racing_played_parent'] = played_parent
                if mac_review:
                    new['racing_mac'] = mac_review
                    new['validation_stage'] = 'mac_cpu_screened_trial'
            new["id"] = draft_id(new)
            series.stamp(state,new)
            if state.get('counted_series'):new['release_files']=release.prepare(game,state,new)
            state["draft"] = new
    selected = state.get("draft") or {}
    if work.get('plan_ready') or early_rejection or peek_rejection:
        awareness.validated(game,accepted,racing_feedback if game=='racing' else assessment,
            reasons=[line[:400] for line in report.splitlines() if line.startswith('FAIL ')],
            draft_id=selected.get('id'),store=STATE/'awareness')
    elif work.get('generation_error'):
        awareness.stage(game,'retained',store=STATE/'awareness')
    passes, total = report.count("PASS"), report.count("PASS") + report.count("FAIL")
    blockers = sorted(failed_checks(report))
    if deferred:
        blockers = ['duplicate_functional'] if deferred.kind == 'duplicate_functional' else []
    if not accepted and not assessment and work.get('generation_error'):
        blockers=sorted(set(blockers)|{'generation_protocol'})
    skipped_failed_edit = (mac_review or {}).get('status') == 'repeated_failed_edit'
    state["manual_result"] = {
        "game": game, "action": "improve", "request_id": request_id,
        "status": ("duplicate_skipped" if deferred.kind == 'duplicate_functional' else "waiting_evidence")
                  if deferred else "duplicate_skipped" if skipped_failed_edit else "no_upload" if accepted else "no_candidate",
        **({'reason':deferred.reason} if deferred else {}),
        **({'reason':mac_review['reason']} if skipped_failed_edit else {}),
        "name": (selected.get("strategy") or {}).get("name"), "active_from": None,
        "candidate_passed": passes, "candidate_total": total, "blockers": blockers,
        "validation_breakdown": fps_evaluation.validation_breakdown(assessment,
            early_rejection['functional_report'] if early_rejection else
            (work.get('code_best') or {}).get('report') or (work.get('gate') or {}).get('report') or '') if assessment is not None else None,
        "candidate_ready": bool(selected.get("ready", bool(selected))),
        "candidate_source": (early_rejection or peek_rejection or work.get('code_best') or {}).get('source'),
        "rejection_reasons": ([deferred.reason] if deferred else (assessment or {}).get('reasons') or
            ([work['generation_error']] if work.get('generation_error') else []) or
            [line[:500] for line in report.splitlines() if line.startswith('FAIL ')]) if not accepted else [],
        "draft_id": selected.get("id"), "revision": selected.get("revision"),
        "at": datetime.now(timezone.utc).isoformat(),
    }
    pit_status = (mac_review or {}).get('status')
    pit_terminal = pit_status in ('wrong_pit_lever', 'wrong_pit_target', 'zero_official_requests',
        'unverified_official_trace', 'missing_official_pit_entry', 'incomplete_official_observations',
        'ambiguous_official_pit_entries', 'pit_event_request_mismatch',
        'unverified_parent_request', 'pit_request_unchanged')
    if pit_terminal:
        witness = (mac_review or {}).get('pit_witness') or {}
        row = {'match_id': witness.get('match_id') or focus.get('match_id'),
               'parent_sha256': (mac_review or {}).get('pit_parent_sha256'),
               'entry_tick': witness.get('entry_tick'), 'semantic_lever': 'pit_request_cancellation',
               'candidate_sha256': (mac_review or {}).get('bundle_sha256'),
               'status': pit_status, 'reason': (mac_review or {}).get('reason')}
        state['racing_pit_witness_failures'] = (state.get('racing_pit_witness_failures', []) + [row])[-20:]
    sector_status = (mac_review or {}).get('status') if (mac_review or {}).get('test_target') else None
    improvement_plan.finish(state,work.get('_plan_job_id'),accepted,
        state['manual_result']['rejection_reasons'],selected.get('id'),
        retry=not pit_terminal and not probe and not (ghost_task and sector_status in racing_ghost_tasks.TESTED
                                 and not racing_ghost_tasks.retry_pending(state, ghost_task))
        and sector_status not in ('repeated_failed_edit', 'sector_regression', 'coverage_failed'))
    if (ghost_task and not accepted and sector_status not in racing_ghost_tasks.TESTED
            and not improvement_plan.current(state.get('improvement_plan'))):
        if not racing_ghost_tasks.completed(state, ghost_task):
            racing_ghost_tasks.record(state, ghost_task, {'status':'proposal_failed',
                'reason':next(iter(state['manual_result']['rejection_reasons']), 'No testable edit was produced.')})
    if probe and work.get('plan_ready'):
        racing_damage_probe.record(damage_target,probe,work['B'],mac_review or {},state['manual_result'])
        state['manual_result']['probe'] = probe
    save_state(game, state)
    log(f"{game}: local draft {'updated' if accepted else 'retained'}; no upload; "
        f"draft {(selected.get('strategy') or {}).get('name')}, blockers {blockers}")
    return False


def manual_fps_plan(cfg, state, client, request_id):
    from coach import fps_plan_workflow

    watched = state['B' if state.get('phase') == 'play_B' else 'A']
    focus = _copy(watched.get('last') or state['A'].get('last') or {})
    state['manual_review'] = True
    save_state('fps', state)
    candidate, report, hosted, decision = fps_plan_workflow.propose(cfg, state, client, focus)
    state['fps_planning'] = {'decision': decision, 'report': report, 'hosted_context': hosted,
                             'context': fps_plan_workflow.planning_context(cfg,state)}
    if candidate:
        state['draft'] = candidate
    selected = state.get('draft') or {}
    wait = (fps_plan_workflow.fps_plan_lifecycle.wait_state(decision, hosted)
            if decision in fps_plan_workflow.DEFERRED else None)
    state['manual_result'] = {
        'game': 'fps', 'action': 'improve', 'request_id': request_id,
        'status': 'waiting_runtime' if hosted.get('status') == fps_plan_workflow.RUNTIME_HOLD else (
            'waiting_evidence' if decision == 'need_evidence' else
            'inference_blocked' if decision == 'inference_blocked' else
            'research_retained' if decision == 'research_retained' else
            'no_upload' if candidate else 'duplicate_skipped' if decision == 'duplicate' else 'no_candidate'),
        'research_status': wait,
        'reason': hosted.get('reason'),
        'draft_id': selected.get('id'), 'revision': selected.get('revision'),
        'name': (selected.get('strategy') or {}).get('name'), 'candidate_ready': bool(selected.get('ready')),
        'candidate_passed': report.count('PASS '),
        'candidate_total': report.count('PASS ') + report.count('FAIL '),
        'blockers': sorted(failed_checks(report)),
        'rejection_reasons': [] if candidate else [report.splitlines()[-1][:500]],
        'at': datetime.now(timezone.utc).isoformat(),
    }
    save_state('fps', state)
    return False


def recover_published_draft(state, selected_id, *, draft=None):
    """Finish local bookkeeping from a durable AGX publication response."""
    attempt=state.get('release_attempt') or {}
    if draft is None:draft=state.get('draft') or {}
    if (attempt.get('stage')!='published' or not attempt.get('confirmed_at') or not attempt.get('active_from')
            or not attempt.get('submission_id') or not attempt.get('agent_id') or not selected_id or attempt.get('draft_id')!=selected_id
            or not draft.get('strategy') or draft_id(draft)!=selected_id or attempt.get('outcome')=='complete'):
        return False
    if attempt.get('game')=='fps':
        from coach import fps_plan_workflow
        if fps_plan_workflow.is_plan(draft):
            try:
                _, identity = fps_plan_workflow.scope(draft, state=state)
            except (OSError, ValueError, KeyError, TypeError):
                return False
            if (attempt.get('bundle_sha256') != identity['bundle_sha256'] or
                    attempt.get('remote_bundle_sha256') != identity['bundle_sha256'] or
                    not attempt.get('admitted_version_id') or
                    not _fps_activation_matches(attempt.get('activation_response'), attempt['submission_id'],
                                                attempt['agent_id'], attempt['admitted_version_id'])):
                return False
    if attempt.get('game') == 'racing':
        from coach import racing_experiment
        if racing_experiment.applies(draft):
            expected = (draft.get('release_files') or {}).get('bundle_sha256')
            if (not expected or attempt.get('bundle_sha256') != expected
                    or attempt.get('remote_bundle_sha256') != expected or not attempt.get('admitted_version_id')
                    or not _fps_activation_matches(attempt.get('activation_response'), attempt['submission_id'],
                                                attempt['agent_id'], attempt['admitted_version_id'])):
                return False
    state['B'].update(strategy=_copy(draft['strategy']),code=draft.get('code'),seen=[],
        submission_id=attempt['submission_id'],agent_id=attempt['agent_id'],live_hash=selected_id,
        active_from=attempt['active_from'],blocked_hash=None,reject_count=0)
    if attempt.get('game')=='fps':
        state['B']['peek_preservation_required']=_fps_peek_required(draft)
        for name in ('fps_plan', 'release_files', 'validation_stage', 'author'):
            state['B'].pop(name, None)
            if name in draft:state['B'][name]=_copy(draft[name])
    state['A']['agent_id']=attempt['agent_id']
    state.update(phase='play_B',pending_b=False,plan_ready=True,manual_review=True)
    draft.update(id=selected_id,uploaded_id=selected_id,upload_requested=True,active_from=attempt['active_from'])
    series.admitted(state,draft)
    if attempt.get('game') == 'racing':
        from coach import racing_experiment, racing_mac
        if racing_experiment.applies(draft):
            racing_experiment.published(state, draft)
        elif attempt.get('bundle_sha256') and attempt.get('remote_bundle_sha256') == attempt['bundle_sha256']:
            draft['release_files'] = release.register_published_racing(state, draft, attempt['bundle_sha256'])
        racing_mac.record_trial(state, draft)
    attempt['outcome']='complete'
    state['manual_result']={'game':attempt.get('game'),'action':'upload','status':'uploaded',
        'draft_id':selected_id,'at':attempt['confirmed_at'],'active_from':attempt['active_from']}
    return True


def release_preflight_key(draft, code, baseline, focus, runtime_identity):
    from coach import match_retention
    trace=focus.get('training') or {}
    traces=[(str(path),digest) for _,path,digest in fps_evaluation.corpus(focus)]
    evidence={key:trace.get(key) for key in ('match_id','seat','schema','status','sha256','file_size','file_mtime_ns')}
    key=[draft_id(draft),code,baseline.get('strategy'),baseline.get('code') or runtime_code('fps'),
         upload_control.generation(),
         focus.get('match_id'),focus.get('seat'),focus.get('status'),evidence,traces,
         match_retention.latest_only(training.STORE),draft.get('optimization_goal','balanced'),
         fps_evaluation.VERSION,fps_evaluation.evaluator_fingerprint(),validation_policy.view('fps'),runtime_identity,
         _fps_peek_required(draft),fps_navigation_baseline_identity()]
    policy=Path(__file__).read_bytes()+source_file('fps_prior_validation.py').read_bytes()
    return hashlib.sha256(json.dumps(key,sort_keys=True).encode()+policy).hexdigest()


def _fps_peek_required(snapshot):
    author=snapshot.get('author')
    if snapshot.get('peek_preservation_required') is True or author=='omlx':
        return True
    # Before provenance was explicit, the model draft constructor supplied
    # all four fields. Operator and already-live fallback snapshots did not.
    return (author is None and not snapshot.get('harness_revision') and
            all(snapshot.get(key) is not None for key in ('anchor_id','context','revision','optimization_goal')))


def _operator_fps_revision(snapshot):
    revision = snapshot.get('harness_revision') or {}
    return snapshot.get('author') == 'codex' and revision.get('user_authorized') is True


def modern_activation(state, current):
    """A selected modern RSI draft keeps its own publication receipts on activation."""
    from coach import racing_experiment
    selected = state.get('draft') or {}
    return bool(racing_experiment.applies(selected) and selected.get('id') == current)


def legacy_activation_issue(state, record, current, game, slot, release_id, persist):
    """Apply legacy admission only to legacy Racing candidates."""
    if game != 'racing' or slot != 'B' or release_id is not None or modern_activation(state, current):
        return False
    if state.get('racing_baselines_initialized'):
        from coach import racing_mac
        selected = state.get('draft') or {}
        issue = racing_mac.release_issue(state, selected, racing_mac.focus_for(state))
        if selected.get('id') != current or issue:
            log('racing: legacy activation retained by the one-change Mac release check')
            return True
    if record.get('rsi_pending') or state.get('plan_ready') is True:
        from coach import racing_evaluation
        focus = (state.get('_candidate_focus') or (state.get('B') or {}).get('last') or
                 (state.get('A') or {}).get('last') or {})
        baseline = {'strategy': state['A']['strategy'], 'code': state['A'].get('code') or runtime_code(game)}
        passed, report = racing_evaluation.admit(state, record, baseline, focus)
        state['racing_rsi_upload'] = {'candidate_key': current, 'source_match_id': focus.get('match_id'),
                                      'passed': passed, 'report': report,
                                      'at': datetime.now(timezone.utc).isoformat()}
        persist(game, state)
        if not passed:
            log('racing: automatic RSI upload retained by evaluation: ' + report.splitlines()[-1])
            return True
    return False


def _fps_runtime_inputs(code, strategy):
    from coach import fps_engine_maps, fps_live_budget
    archive=build('fps',strategy,code)
    records=fps_engine_maps.maps()
    identity={'archive_sha256':hashlib.sha256(archive).hexdigest(),
              'evaluator_sha256':hashlib.sha256(Path(fps_live_budget.__file__).read_bytes()).hexdigest(),
              'maps':[(r['map']['id'],r['map_sha256']) for r in records]}
    return archive,records,identity


def _draft_superseded_by_monitored(state, game, draft):
    """Return a clear message when monitored account moved past the draft's parent build."""
    if not isinstance(draft, dict) or not draft:
        return None
    latest = monitor_accounts.baseline(state, game) or {}
    active_vid = latest.get('version_id')
    active_sha = latest.get('bundle_sha256')
    if not active_vid and not active_sha:
        return None
    if game == 'fps':
        from coach import fps_plan_workflow
        if not fps_plan_workflow.is_monitored_played(draft):
            return None
        ref = (draft.get('fps_plan') or {}).get('reference') or {}
        draft_vid = ref.get('agx_version_id')
        draft_sha = ref.get('bundle_sha256')
    elif game == 'racing':
        played = draft.get('played_parent') or {}
        draft_vid = played.get('version_id')
        draft_sha = played.get('bundle_sha256')
    else:
        return None
    if (active_vid and draft_vid and draft_vid != active_vid) or (
            active_sha and draft_sha and draft_sha != active_sha):
        label = 'FPS' if game == 'fps' else 'Racing'
        return (f'Draft targeted {label} version {str(draft_vid or draft_sha or "")[:8]}, '
                f'superseded by active monitored version {str(active_vid or active_sha or "")[:8]}.')
    return None


def validate_release(game,state,selected_id,*,draft=None):
    """Run local preflight or reuse a completed FPS verdict for identical inputs."""
    from coach.round_control import require_upload_allowed
    if draft is None:draft=state.get('draft') or {}
    require_upload_allowed(state,draft)
    report=draft.get('report') or ''
    prior_gain=(draft.get('comparisons') or {}).get('baseline') or {}
    recheck_prior=game=='fps' and draft.get('validation_stage')=='offline_experiment' and prior_gain.get('ok') is True
    if not draft.get('strategy') or (not draft.get('ready',True) and not recheck_prior and not validation_policy.experimental(game)):
        return 'No validated draft is ready. Run sim + improve first.',report
    if not selected_id or draft_id(draft)!=selected_id:
        return 'The draft changed after this upload was requested. Select the current draft.',report
    if game=='fps':
        from coach import fps_plan_workflow
        if fps_plan_workflow.is_plan(draft):
            return validate_fps_plan_release(state, draft)
        if not _operator_fps_revision(draft):
            return ('Select a validated plan from the admitted FPS runtime.',
                    report+'\nFAIL fps_plan_scope: The draft predates the plan-only contract.')
    if game == 'racing':
        from coach import racing_experiment
        if racing_experiment.applies(draft):
            issue = racing_experiment.publication_issue(state, draft)
            if issue:
                return issue, report + '\nFAIL racing_experiment: ' + issue
            return None, report
    if game=='racing':
        from coach import racing_traffic_release
        if issue := racing_traffic_release.state_issue(state, draft):
            return issue, report+'\nFAIL racing_traffic: '+issue
        from coach.racing_driver import unpack
        if not draft.get('racing_played_parent') and unpack(draft.get('code') or runtime_code(game))[0]!=runtime_code(game):
            return 'Racing dispatcher changed; validate a fresh snapshot before uploading.',report
        if state.get('racing_baselines_initialized') or draft.get('racing_played_parent'):
            from coach import racing_mac
            issue = racing_mac.release_issue(state, draft, racing_mac.focus_for(state))
            if issue:
                return issue, report+'\nFAIL racing_mac: '+issue
    if game=='racing':
        ledger=racing_workflow.coverage(state,monitor_accounts.logs(STATE, 'racing'))
        issue=racing_workflow.completion_problem(draft.get('experiment') or {},ledger)
        if issue:
            return 'Racing completion review required before upload: '+issue,report+'\nFAIL completion_review: '+issue
    code=draft.get('code') or runtime_code(game)
    baseline=state['B' if state.get('phase')=='play_B' else 'A']
    focus=baseline.get('last') or {}
    comparison_focus = focus
    if game == 'racing':
        from coach import racing_reference
        comparison_focus, baseline = racing_reference.comparison(
            state, focus, baseline, winner=not draft.get('racing_played_parent'))
    if game=='fps':
        from coach import fps_live_budget
        try:
            archive,records,runtime_identity=_fps_runtime_inputs(code,draft['strategy'])
        except (OSError,ValueError,KeyError,TypeError,SyntaxError) as exc:
            return 'Draft runtime inputs could not be prepared.',report+'\nFAIL runtime_callbacks: '+str(exc)
        runtime_sha=runtime_identity['archive_sha256']
        expected=(draft.get('release_files') or {}).get('bundle_sha256')
        if expected and expected!=runtime_sha:
            return 'The current bundle differs from the reviewed release files.',report+'\nFAIL runtime_callbacks: reviewed bundle hash differs.'
        key=release_preflight_key(draft,code,baseline,focus,runtime_identity)
        prior=state.get('release_preflight') or {}
        if (prior.get('passed') is True and prior.get('key')==key and prior.get('runtime_bundle_sha256')==runtime_sha
                and isinstance(prior.get('report'),str)):
            return None,prior['report']
    checks={}
    if game=='fps':
        checks['archive']=archive
        if _fps_peek_required(draft):checks['preserve_peek']=True
    valid,report=(check(game,code,draft['strategy'],contract_only=True,**checks) if validation_policy.experimental(game)
                  else check(game,code,draft['strategy'],**checks))
    if not valid and 'fps_peek_preservation' in failed_checks(report):
        return 'FPS candidate failed peek preservation.',report
    if not valid and 'fps_navigation_baseline' in failed_checks(report):
        return 'FPS candidate changed the protected navigation baseline.',report
    if not valid and 'fps_mirage_seat2_obstruction' in failed_checks(report):
        return 'FPS candidate failed the Mirage Seat 2 obstruction replay.',report
    if valid:
        valid,replay_report=validation_policy.replay(game,code,draft['strategy'],focus)
        report+='\n'+replay_report
    if valid and game == 'racing' and comparison_focus.get('match_id') != focus.get('match_id'):
        valid, replay_report = validation_policy.replay(game, code, draft['strategy'], comparison_focus)
        report += '\nWinning reference replay: ' + replay_report
    if valid and game=='fps':
        valid,runtime_report=fps_live_budget.release_check(archive,focus,records)
        report+='\n'+runtime_report
        if not valid:
            reason=runtime_report.removeprefix('FAIL runtime_callbacks: ').split(' | ',1)[0]
            return 'FPS runtime check failed: '+reason,report
    if valid and validation_policy.experimental(game):
        mac_screened = game == 'racing' and bool((draft.get('racing_mac') or {}).get('ok'))
        draft.update(ready=True,validation_stage='mac_cpu_screened_trial' if mac_screened else 'compatibility_experiment',
                     match_validated=False,
                     admission_policy=validation_policy.view(game))
        report += ('\nPASS racing_mac: Exact prior one-change CPU screen verified. Official performance remains unverified.'
                   if mac_screened else '\nNOTE experimental_trial: API/package and available real-input compatibility accepted. Behavioral measurements are advisory; performance is unverified.')
        previous_behavior=draft.get('behavior_assessment') or {}
        if previous_behavior.get('reasons'):
            report+='\nWARN generation_diagnostics: '+json.dumps({'scope':'Generation report, not rerun during upload',
                'measurements_passed':bool(previous_behavior.get('ok')),'reasons':previous_behavior['reasons'][:5]})
        if game=='fps':
            if key!=release_preflight_key(draft,code,baseline,focus,runtime_identity):
                raise fps_evaluation.EvidenceUnavailable('Evidence or admission policy changed during preflight; recheck the selected artifact.')
            state['release_preflight']={'key':key,'draft_id':selected_id,'passed':True,'report':report,
                'verified_at':datetime.now(timezone.utc).isoformat(),'admission_policy':'experimental',
                'runtime_bundle_sha256':runtime_sha}
            save_state(game,state)
    if valid and game=='fps' and not validation_policy.experimental(game):
        baseline_code=baseline.get('code') or runtime_code(game)
        assessment=fps_evaluation.assess(code,draft['strategy'],baseline_code,baseline['strategy'],
                focus,goal=draft.get('optimization_goal','balanced'))
        if assessment.get('status') in ('evidence_unavailable','evaluation_unavailable'):
            raise fps_evaluation.EvidenceUnavailable('; '.join(assessment.get('reasons') or ['Waiting for FPS evaluation.']))
        baseline_passed,_=check(game,baseline_code,baseline['strategy'])
        assessment=fps_evaluation.contract_repair(assessment,baseline_passed,True)
        from coach.fps_prior_validation import retained_gain
        assessment=retained_gain(assessment,draft,digest(baseline['strategy'],baseline_code),baseline_code,baseline['strategy'])
        if key!=release_preflight_key(draft,code,baseline,focus,runtime_identity):
            raise fps_evaluation.EvidenceUnavailable('Evidence changed during preflight. Rechecking the selected draft.')
        report+='\n'+fps_evaluation.report(assessment)
        valid=assessment['ok']
        draft['behavior_assessment']=assessment
        if valid:
            draft.update(ready=True,validation_stage='offline_experiment',match_validated=False,evaluation_version=fps_evaluation.VERSION)
            state['release_preflight']={'key':key,'draft_id':selected_id,'passed':True,'report':report,
                'verified_at':datetime.now(timezone.utc).isoformat(),'runtime_bundle_sha256':runtime_sha}
            save_state(game,state)
        else:
            draft['ready']=False
    if valid and game=='racing' and not validation_policy.experimental(game):
        from coach import racing_driver
        baseline_code=baseline.get('code') or runtime_code(game)
        if racing_driver.unpack(code)[1]!=racing_driver.unpack(baseline_code)[1]:
            assessed=racing_driver.assess(code,draft['strategy'],baseline_code,baseline['strategy'],comparison_focus)
            report+='\n'+('PASS' if assessed['ok'] else 'FAIL')+' driver_experiment: '+json.dumps(assessed)
            valid=assessed['ok']
        if valid:
            from coach import racing_evaluation
            assessed=racing_evaluation.assess(code,draft['strategy'],baseline_code,baseline['strategy'],comparison_focus)
            selection=racing_evaluation.choose(draft,{},baseline,assessed,source_match_id=focus.get('match_id'))
            valid=selection['ok']
            report+='\n'+('PASS' if valid else 'FAIL')+' racing_selection: '+json.dumps(selection)
            if valid:
                draft.update(validation_stage=selection['status'],match_validated=False,
                             evaluation_version=racing_evaluation.VERSION)
    if not valid:
        return 'Draft failed current validation: '+', '.join(sorted(failed_checks(report))),report
    return None,report


def validate_fps_plan_release(state, draft):
    from coach import fps_plan_workflow

    if fps_plan_workflow.is_played_research(draft):
        issue = fps_plan_workflow.RESEARCH_ONLY_REASON
        return issue, 'FAIL fps_plan_publication_evidence: ' + issue
    if draft.get('ready') is not True:
        return 'No validated FPS plan is ready.', 'FAIL fps_plan_scope: Select a validated candidate.'
    try:
        study = fps_plan_workflow.draft_study(state, draft)
        study_kwargs = {'study': study} if study is not None else {}
        scope_kwargs = {**study_kwargs, **({'state': state} if study is not None else {})}
        archive, identity = fps_plan_workflow.scope(draft, **scope_kwargs)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return 'FPS plan package failed preflight.', 'FAIL fps_plan_scope: '+str(exc)
    try:
        fps_plan_workflow.require_draft_runtime(state, identity, draft=draft, study=study)
    except (OSError, ValueError) as exc:
        return 'FPS plan would change the protected gameplay runtime.', 'FAIL fps_plan_runtime_freeze: '+str(exc)
    watched = state['B' if state.get('phase') == 'play_B' else 'A']
    focus = watched.get('last') or {}
    if reason := monitor_accounts.baseline_issue(state, 'fps'):
        raise fps_evaluation.EvidenceUnavailable(reason)
    if issue := fps_plan_workflow.publication_issue(state, draft, focus):
        return issue, 'FAIL fps_plan_publication_evidence: ' + issue
    hosted = fps_plan_workflow.hosted_context(
        state, focus, fps_plan_workflow.fps_plan.plan_reference(identity['schema'], **study_kwargs))
    if hosted['status'] == 'faulted_export':
        issue = 'The latest verified FPS replay contains a runtime fault.'
        return issue, 'FAIL fps_plan_publication_evidence: ' + issue
    if draft.get('publication'):
        played = (draft.get('experiment') or {}).get('played_evidence') or {}
        if (hosted['status'] != 'verified_runtime_observation'
                or any(not played.get(field) or hosted.get(field) != played[field]
                       for field in ('match_id', 'version_id', 'source_hash', 'sha256'))):
            raise fps_evaluation.EvidenceUnavailable('Waiting for the exact current FPS publication replay.')
    runtime_focus = ({k: focus[k] for k in ('training', 'match_id', 'seat')}
                     if hosted['status'] == 'verified_runtime_observation' else {})
    key = fps_plan_workflow.release_key(draft, archive, identity, runtime_focus, **study_kwargs)
    generation = upload_control.generation()
    prior = state.get('release_preflight') or {}
    if (prior.get('passed') is True and prior.get('key') == key and
            prior.get('publication_generation', upload_control.INITIAL_GENERATION) == generation and
            prior.get('runtime_bundle_sha256') == identity['bundle_sha256']):
        return None, prior['report']
    passed, report, assessment = fps_plan_workflow.assess(draft, runtime_focus, archive=archive, **study_kwargs)
    if not passed:
        return 'FPS plan failed current preflight: '+', '.join(sorted(failed_checks(report))), report
    if (receipt := draft.get('publication')) and (
            issue := fps_plan_workflow.publication_policy_issue(receipt, assessment)):
        return issue, report + '\nFAIL fps_plan_publication_evidence: ' + issue
    if (fps_plan_workflow.release_key(draft, archive, identity, runtime_focus) != key
            or generation != upload_control.generation()):
        raise fps_evaluation.EvidenceUnavailable('FPS plan preflight inputs changed during validation.')
    draft['assessment'] = assessment
    state['release_preflight'] = {'key': key, 'draft_id': draft['id'], 'passed': True, 'report': report,
                                 'publication_generation': generation,
                                 'runtime_bundle_sha256': identity['bundle_sha256'],
                                 'hosted_context': hosted, 'verified_at': datetime.now(timezone.utc).isoformat()}
    save_state('fps', state)
    return None, report


class ReplacementRoundClosed(ValueError):
    pass


def require_target_round(target, announced):
    if not announced or sessions.timestamp(announced)!=sessions.timestamp(target) or datetime.now(timezone.utc)>=sessions.timestamp(target):
        raise ReplacementRoundClosed('AGX no longer lists the requested future round; replacement publication stopped.')


def upload_replacement(cfg,game,state,client,selected_id,request_id,target):
    session=state.get('session') or {};fallback=state.get('draft') or {};candidate=state.get('next_draft') or {}
    saved=session.get('replacement_fallback') or {}
    if (game=='fps' and selected_id and fallback.get('uploaded_id')==selected_id==session.get('published_replacement_id')
            and saved.get('target_round_at')==target and publication_covers_session(state,session,'B')):
        return True
    if (game!='fps' or not selected_id or not candidate.get('ready') or candidate.get('id')!=selected_id
            or draft_id(candidate)!=selected_id or not session.get('enabled') or session.get('status')!='uploaded'
            or (session.get('release_snapshot') or {}).get('id')!=fallback.get('id')):
        raise ValueError('The requested FPS replacement or its confirmed frozen release is unavailable.')
    if not (publication_covers_session(state,session,'B') or
            (saved.get('draft_id')==fallback.get('id')==state['B'].get('live_hash') and
             saved.get('target_round_at')==target and saved.get('replacement_id')==selected_id)):
        raise ValueError('Missing confirmed original publication for this round.')
    if sessions.timestamp(target)!=sessions.timestamp(session['round_at']):
        raise ReplacementRoundClosed('Requested replacement belongs to a different local session.')
    # A confirmed receipt permits local bookkeeping even after the round starts.
    # Only the fresh remote operation below requires the target to be in the future.
    if saved and (state.get('release_attempt') or {}).get('active_from')==target and recover_published_draft(state,selected_id,draft=candidate):
        state['draft']=state.pop('next_draft')
        session.update(selected_id=selected_id,published_replacement_id=selected_id)
        save_state(game,state)
        return True
    require_target_round(target,session['round_at'])
    if not saved:
        session['replacement_fallback']={'draft_id':fallback['id'],'replacement_id':selected_id,
            'target_round_at':target,'receipt':_copy(state['release_attempt'])}
    try:
        with sessions.until(target):
            return upload_draft(cfg,game,state,client,selected_id,request_id=request_id,target_round_at=target)
    except sessions.Deadline:
        raise ValueError('The requested replacement round started during the upload.') from None


@upload_control.publication_cycle()
def upload_draft(cfg, game, state, client, selected_id, request_id=None, *, target_round_at=None) -> bool:
    """Validate and submit exactly the selected snapshot. Never call oMLX or regenerate."""
    from coach import upload_control
    upload_control.require_allowed()
    target_account = upload_control.read().get('account')
    if not target_account and monitor_accounts.read(STATE, game).get('state_id'):
        target_account = upload_control.target()
    alternate = bool(target_account and upload_control.account_key(target_account) != (
        monitor_accounts.key(cfg, STATE, game)))
    if alternate and target_round_at:
        raise ValueError('Targeted replacement is available only on the observed account.')
    draft = state.get("next_draft" if target_round_at else "draft") or {}
    from coach.round_control import require_upload_allowed
    require_upload_allowed(state, draft)
    specific={'draft':draft} if target_round_at else {}
    def select_replacement():
        if target_round_at:
            state['draft']=state.pop('next_draft')
            state['session'].update(selected_id=selected_id,published_replacement_id=selected_id)
    if not alternate and recover_published_draft(state,selected_id,**specific):
        select_replacement()
        save_state(game,state)
        return True
    session=state.get('session') or {}
    scheduled=bool(request_id and request_id==session.get('id'))
    prior=state.get('release_attempt') or {}
    last_result=state.get('manual_result') or {}
    resuming=bool(not alternate and selected_id and prior.get('draft_id')==selected_id and
        (prior.get('outcome')=='uncertain' or (prior.get('release_id') and not prior.get('outcome')) or
         (last_result.get('status')=='confirmation_required' and last_result.get('draft_id')==selected_id and not prior.get('outcome'))))
    if scheduled and resuming:
        state['manual_result']={'game':game,'action':'upload','status':'confirmation_required','draft_id':selected_id,
            'request_id':request_id,'error':'An earlier bundle request for this draft requires confirmation before another scheduled release.'}
        save_state(game,state)
        return False
    if scheduled and sessions.matches_until_upload(state):
        return False
    if scheduled and game == 'racing':
        from coach import racing_experiment
        if racing_experiment.applies(draft):
            quota_key = upload_control.account_key(target_account) if alternate else client.api_key
            remaining = uploads_remaining(cfg, quota_key)
            issue = racing_experiment.automatic_issue(state, draft, remaining)
            if issue:
                state['manual_result'] = {'game': game, 'action': 'upload', 'status': 'retained_replay_hold',
                                          'request_id': request_id, 'draft_id': selected_id, 'error': issue}
                save_state(game, state)
                return False
    if scheduled and game == 'racing' and not racing_experiment.applies(draft):
        from coach import racing_mac, racing_reference, racing_retained
        focus = (state['B' if state.get('phase') == 'play_B' else 'A'].get('last') or {})
        issue = racing_reference.release_issue(state, draft, focus)
        if not issue and state.get('racing_baselines_initialized'):
            issue = racing_mac.release_issue(state, draft, focus)
        if issue:
            state['manual_result'] = {'game':game,'action':'upload','status':'retained_replay_hold',
                'draft_id':selected_id,'request_id':request_id,'error':issue}
            save_state(game,state)
            return False
        racing_retained.refresh(state)
        review=racing_retained.current(state,draft)
        if review and review['status'] in ('pending','unavailable'):
            raise fps_evaluation.EvidenceUnavailable(review['reason'])
        if review and review['status'] in ('no_effect','invalid_replay'):
            state['manual_result']={'game':game,'action':'upload','status':'retained_replay_hold',
                'draft_id':selected_id,'request_id':request_id,'error':review['reason'],'at':datetime.now(timezone.utc).isoformat()}
            save_state(game,state)
            return False
    error,report=validate_release(game,state,selected_id,**specific)
    if error is None and alternate:
        from coach import upload_target
        return upload_target.submit(cfg, game, state, selected_id, target_account, request_id=request_id,
                                    validation_report=report)
    uploaded = False
    if error is None:
        work={**state,'draft':draft,'A':_copy(state['A']),'B':_copy(state['B'])}
        work["B"].update(strategy=_copy(draft["strategy"]), code=draft.get("code"),
                          live_hash=state['B'].get("live_hash") if state['B'].get("live_hash") == selected_id else None,
                          blocked_hash=None, reject_count=0, seen=[])
        if game=='fps':
            work['B']['peek_preservation_required']=_fps_peek_required(draft)
            for name in ('fps_plan', 'release_files', 'validation_stage', 'author'):
                work['B'].pop(name, None)
                if name in draft:work['B'][name]=_copy(draft[name])
        release_id=new_key()
        def save_progress(_game,working):
            attempt=working.get('release_attempt') or {}
            if attempt.get('release_id')!=release_id:return
            state['release_attempt']=_copy(attempt)
            if scheduled:
                session.setdefault('upload_started',attempt['started_at'])
                session['status']='uploading'
            save_state(game,state)
        try:
            uploaded = ensure_live(cfg, game, work, client, "B", shared=True, regenerate_on_rejection=False,
                release_id=release_id,persist=save_progress,resume=prior if resuming else None,
                **({'target_round_at':target_round_at} if target_round_at else {}))
        except ReplacementRoundClosed as exc:
            error=str(exc)
        except BaseException:
            if (state.get('release_attempt') or {}).get('release_id')==release_id:
                state['release_attempt']['outcome']='uncertain'
                state['manual_result']={'game':game,'action':'upload','status':'confirmation_required',
                    'draft_id':selected_id,'error':'Release interrupted; local live slot restored. Check remote confirmation before retrying.',
                    'at':datetime.now(timezone.utc).isoformat()}
            save_state(game, state)
            raise
        if uploaded:
            state['A'],state['B']=work['A'],work['B']
            state["phase"] = "play_B"
            state["pending_b"] = False
            state["plan_ready"] = True
            draft["upload_requested"] = True
            draft["id"] = selected_id
            draft["uploaded_id"] = selected_id
            draft["active_from"] = state["B"].get("active_from")
            series.admitted(state,draft)
            if game == 'racing':
                from coach import racing_experiment, racing_mac
                racing_experiment.published(state, draft)
                racing_mac.record_trial(state, draft)
            select_replacement()
        elif not error:
            attempt=state.get('release_attempt') or {}
            if attempt.get('draft_id')==selected_id and attempt.get('admission_passed'):
                error='Bundle passed admission, but AGX publication failed: '+str(attempt.get('error') or 'publication was not confirmed')
            else:error = "Upload was not admitted. See the coach log; the selected draft is retained."
        if (state.get('release_attempt') or {}).get('release_id')==release_id:
            state['release_attempt']['outcome']='complete' if uploaded else 'failed'
    state["manual_review"] = True
    state["manual_result"] = {
        "game": game, "action": "upload", "request_id": request_id,
        "status": "uploaded" if uploaded else "upload_failed", "error": error,
        "name": (draft.get("strategy") or {}).get("name"), "draft_id": selected_id,
        "active_from": state["B"].get("active_from") if uploaded else None,
        "candidate_passed": report.count("PASS"),
        "candidate_total": report.count("PASS") + report.count("FAIL"),
        "blockers": sorted(failed_checks(report)), "at": datetime.now(timezone.utc).isoformat(),
    }
    save_state(game, state)
    log(f"{game}: explicit upload {'completed' if uploaded else 'failed'} for draft {selected_id}: {error or 'admitted'}")
    return uploaded


def ensure_checkpoint(cfg, game, state, client) -> bool:
    """Study the current leaderboard once, before our own match has a result."""
    if state.get("checkpoint"):
        return False
    snap = field_snapshot(client, game)
    if not snap.get("ours") and not snap.get("latest_public_result"):
        return False
    deferred=None
    deferred_decision=None
    try:
        write_plan(cfg, game, state, client, "init", snap)
    except racing_workflow.NoNewRacingExperiment as exc:
        # A valid initial deferral completes the field review. Repeating the
        # same unsupported checkpoint on each poll would waste model calls.
        deferred=exc.reason
        deferred_decision=exc.kind
        state['plan_ready']=False
    ours = snap.get("ours") or {}
    state["checkpoint"] = {
        "at": snap.get("at"),
        "field_size": snap.get("field_size"),
        "ours": ours,
        "top": snap.get("top") or [],
        "immediately_ahead": snap.get("immediately_ahead") or [],
        "latest_public_result": snap.get("latest_public_result"),
        "plan_b": (state["B"].get("strategy") or {}).get("name"),
        **({'decision':deferred_decision,'reason':deferred} if deferred else {}),
    }
    save_state(game, state)
    log(
        f"{game}: initial checkpoint rank {ours.get('rank')} "
        f"rating {ours.get('rating')} of {snap.get('field_size')}. "
        + (f"Plan B deferred: {deferred}" if deferred else
         f"Plan B '{state['checkpoint']['plan_b']}' studies that field and stays in reserve.")
    )
    return True


def _with_checkpoint(studied: bool, state: dict, message: str) -> str:
    if not studied:
        return message
    ours = (state.get("checkpoint") or {}).get("ours") or {}
    return f"studied checkpoint rank {ours.get('rank')} rating {ours.get('rating')}. {message}"


def ensure_plan_b(cfg, game, state, client) -> None:
    if state["B"].get("strategy"):
        return
    write_plan(cfg, game, state, client, "loss", state["A"].get("last") or {})


def write_plan(cfg, game, state, client, mode: str, focus: dict, counter=None, played=None) -> str:
    from coach.round_control import require_model_allowed
    require_model_allowed(state)
    state["plan_ready"] = False
    if game=='fps':
        from coach import fps_plan_workflow
        candidate, report, hosted, decision = fps_plan_workflow.propose(cfg, state, client, _copy(focus or {}))
        state['fps_planning'] = {'decision': decision, 'report': report, 'hosted_context': hosted,
                                 'context': fps_plan_workflow.planning_context(cfg,state)}
        state['plan_mode'] = mode
        if candidate:
            slot = state['B']
            slot.update(candidate, live_hash=None, seen=[], active_from=None, reject_count=0, blocked_hash=None)
            state['plan_ready'] = True
        save_state(game, state)
        return report
    before = _copy(state['A']['strategy'])
    before_code = state['A'].get('code')
    if game == 'racing' and mode != 'init' and (focus or {}).get('status') == 'succeeded' and not state.get('_draft_workspace'):
        from coach import racing_reference
        comparison, exact, binding = racing_reference.played_parent(state, focus)
        if not binding:
            raise fps_evaluation.EvidenceUnavailable('Waiting for the exact archived AGX bundle and verified own-seat trace of the last Racing result.')
        state['_racing_played_parent'] = binding
        state['_racing_comparison_focus'] = comparison
        before, before_code = exact['strategy'], exact['code']
    simulation = (state.get('racing_sim_baseline') or {}) if game == 'racing' else {}
    distance_target = simulation.get('distance_target')
    damage_target = simulation.get('crossover_damage_target')
    ghost_task = simulation.get('ghost_task')
    if focus and not (distance_target or damage_target or ghost_task):
        attach_standings(client, game, focus)
    awareness.begin(game,focus or {},cfg.omlx_model,store=STATE/'awareness')
    state["_candidate_focus"] = _copy(focus)
    state["_played_focus"] = {"match_id": (focus or {}).get("match_id"),
                              "strategy": _copy(played) if played else played_for_result(state, focus)}
    if game=='racing' and mode!='init' and not ghost_task:
        from coach import racing_evaluation, racing_execution
        if state.get('_racing_played_parent') and not (distance_target or damage_target):
            racing_execution.ensure(state, focus, STATE)
        racing_evaluation.prepare(state,state.get('_racing_comparison_focus') or focus,{'strategy':before,
            'code':before_code or runtime_code(game)})
    if ghost_task:
        report = ''  # The scoped editor receives only the assigned task and exact source excerpt.
    elif distance_target or damage_target:
        from coach import racing_cycle
        report = racing_cycle.prompt(state, focus)
    else:
        inputs = {**state,'A':{**state['A'],'strategy':before,'code':before_code}}
        report = evidence(inputs, mode, focus, counter, client)
    if game == 'racing':
        from coach import racing_reference
        scope = racing_reference.context(focus)
        if parent := state.get('_racing_played_parent'):
            report += '\nEXACT PLAYED AGX VERSION AND BUNDLE:\n' + json.dumps(parent)
        if scope and state.get('racing_baselines_initialized'):
            report += (f'\nMAC CPU SCREEN. Keep exactly one behavior change for {scope}. '
                       'Keep all other fields and driver methods the same.')
            if damage_target and not distance_target:
                report += ('\nThe generation parent is the exact deployed package. Use the Crossover damage '
                           'replays for the objective, with the older confirmed contact as a safety check.')
            elif distance_target:
                report += ('\nThe supplied source is the executable development parent. Change one control so '
                           'the selected full-distance case finishes four clean laps. '
                           'The archived incident is a regression replay for this candidate. '
                           'Scope the change to the selected circuit and condition in the source. Preserve the '
                           'cells already passing. Use distance_m and clock_s for a timeout; use first_event '
                           'and min_road_m for a road exit.')
            elif racing_reference.survival(scope):
                report += (' Finish the distance without damage before seeking pace. Use the latest '
                           'observed incident, propose one bounded control change, and state the '
                           'official completion outcome that would falsify it.')
    state["plan_mode"] = mode
    trace: dict = {}
    book_mode = "pace" if game == "racing" and mode == "win" else mode
    book_sampling = sampling_for(cfg, state, book_mode, "book")
    trace["sampling"] = book_sampling
    proposal, code = None, None
    racing_ledger=racing_workflow.coverage(state,monitor_accounts.logs(STATE, 'racing')) if game=='racing' else None
    if proposal is None:
        code = before_code or runtime_code(game)
        trace["source"] = "book experiment"
        proposal = propose(cfg, game, before, report, mode, trace, book_sampling,
                           live_code=code,
                           exploration=racing_ledger,
                           proposal_state=state if game == "racing" else None)
        code=trace.get('driver_code') or code
    if game == "racing":
        experiment = trace.get("experiment") or {}
        selected_skill = (trace.get('diagnosis') or {}).get('skill')
        diagnosis = trace.get('diagnosis') or {}
        cases = (state.get('racing_sim_baseline') or {}).get('distance_cases') or []
        affected = {r['track'] for r in cases if not r['clean'] or r['completed_laps']<4}
        if diagnosis.get('shared_race_rule') is True and len(affected)>=2:
            experiment = {**experiment,'shared_race_rule':True}
        from coach import racing_fundamentals
        if isinstance(selected_skill, str) and selected_skill in racing_fundamentals.SKILLS:
            experiment = {**experiment, 'skill': selected_skill}
            trace['experiment'] = experiment
        state.setdefault("racing_experiments", []).append({"at": datetime.now(timezone.utc).isoformat(),
            "baseline": before, "candidate": _copy(proposal), "changed": racing_workflow.changes(before, proposal),
            "experiment": experiment})
        state["racing_experiments"] = state["racing_experiments"][-100:]
        track = (((focus or {}).get("recording") or {}).get("facts") or {}).get("track_id")
        try:
            state["racing_assessment"] = racing_assessment(track, before, proposal) if track else None
        except Exception as exc:
            state["racing_assessment"] = {"rankable_by_simulation": False, "reason": str(exc)}
        state['racing_assessment']=state.get('racing_assessment') or {}
        if trace.get('driver_code'):
            state['racing_assessment']['driver_change']={'method':experiment.get('lever'),
                'validation':'API/map-binding checks and chronological replay; physical outcomes remain unmeasured'}
        state['racing_assessment']['completion']=racing_workflow.completion_assessment(experiment,before,proposal,racing_ledger)
        state["racing_experiment"] = experiment
    if game == 'fps':
        from coach import hybrid_ml
        trace['ml_adviser']={'version':hybrid_ml.version(game),'status':hybrid_ml.report(game).get('status')}
    note_decision(cfg, game, state, mode, before, before_code, proposal, code, trace)
    state["plan_ready"] = True
    state["B"]["strategy"] = proposal
    state["B"]["code"] = code
    if game=='racing':state['B']['rsi_pending']=True
    state["B"]["live_hash"] = None
    state["B"]["seen"] = []
    state["B"]["active_from"] = None
    state["B"]["reject_count"] = 0
    state["B"]["blocked_hash"] = None
    save_state(game, state)
    return report


def candidate_context(state: dict) -> str:
    book = state["A"]["strategy"]
    code = state["A"].get("code") or runtime_code("fps")
    fixture = b''.join(source_file(n).read_bytes() for n in
                       ('gate_fps.py','fps_objectives.py','fps_tactics.py','fps_context.py','fps_side_peek.py',
                        'fps_peek_seed.py','fps_peek_seed.patch','fps_navigation_scope.py'))
    focus = (state.get("refine") or {}).get("focus") or state.get("_candidate_focus") or state["A"].get("last") or {}
    prompt_version = Path(__file__).with_name('prompts.py').read_bytes()
    trace_digest = (focus.get('training') or {}).get('sha256','')
    behavior_feedback=state.get('behavior_feedback') or ''
    goal=json.dumps([state.get('fps_combat_focus'),fps_navigation_baseline_identity()],sort_keys=True)
    return hashlib.sha256((digest(book, code) + str(focus.get("match_id")) + trace_digest + behavior_feedback + goal + str(state.get('fps_retry_generation',0))+validation_policy.mode('fps')).encode() + fixture + prompt_version).hexdigest()


def diagnose(cfg, game: str, messages: list, sampling=None, fixture=False, development_probe=None,
             prior_diagnosis=None, pit_witness_failures=None) -> str:
    """Produce a visible decision artifact that the implementation call receives."""
    if game=='fps' and not fixture:
        from coach.prompts import FPS_CODE_CARD
        messages=[{'role':'system','content':FPS_CODE_CARD.split('\nREFERENCE:',1)[0]+
            '\nDIAGNOSIS STAGE ONLY. Return exactly ONE JSON object with comparison, change, hypothesis, '
            'evidence, plan and uncertainty. No source patch, Python fence, strategy book, second object or prose. '
            'The task material below quotes instructions intended for the later implementation stage; '
            'do not follow those output formats in this planning call. Diagnose the current supplied code, '
            'preserve passing checks, and distinguish actual failed attempts from already-fixed historical defects.'},
            {'role':'user','content':messages[-1]['content']}]
    if game == 'racing' and not fixture:
        messages = [{'role':'system','content':
            'DIAGNOSIS STAGE ONLY. Diagnose the supplied AGX race and exact played source. '
            'Ignore implementation output formats in the task material. Return one JSON object and no code. '
            'For implement, include comparison, change, hypothesis, uncertainty, and evidence and plan '
            'as separate lists of one to three nonempty strings. Include target (setup, driver or track_profile), '
            'skill, and the exact Driver.method or track ID when applicable. For need_evidence or no_change, '
            'include a concrete reason. Use a measured passage, one change, a falsifier, and a local validation step. '
            'Choose an eligible catalog_id when it explains the evidence. Preserve traffic, grip and pit safeguards. '
            + racing_rules.ORDER + ' Classification requires floor(0.9 × winner laps). '
            'Compare equal distances and matched weather or compound, and explicitly mark missing conditions or comparisons unknown. '
            'Distinguish reported damage from its cause. '
            'Do not infer time gains from replay alone.'},
            {'role':'user','content':messages[-1]['content']}]
    if fixture:
        messages = [{"role": "system", "content": "Diagnose Python fixture failures. Return ONLY a JSON object with comparison, change, hypothesis strings."},
                    {"role": "user", "content": messages[-1]["content"]}]
    policy_instruction=validation_policy.instruction(game)
    if policy_instruction:
        messages=[dict(m) for m in messages]
        messages[0]['content']+='\n\n'+policy_instruction
    diagnosis_messages=messages + [{"role": "user", "content":
            ("Return JSON with comparison, change, hypothesis. Diagnose ONLY the current failed "
             "fixture checks and exceptions. Quote the exact exception, the function and missing "
             "state initialization if present. Passing checks are constraints to preserve, not "
             "problems to fix. Inspect initialization and every caller of the failing helper. "
             "Do not reuse a diagnosis about checks that now PASS. Do not redesign tactics. "
             "Under 180 words." if fixture else
             "Before implementing, return only a concise JSON decision rationale with keys comparison, "
             "change, hypothesis, evidence, plan, uncertainty. evidence contains at most three measured facts; "
             "plan contains at most three implementation and validation steps; uncertainty states what the logs cannot prove. "
             "Give a short dashboard explanation, without a private reasoning transcript. "
             "Compare actual evidence rows with their measured numbers when comparable rows are supplied; "
             "with one row, use that observation and state the missing comparison. Never invent a second row. "
             "name ONE function or live lever to change. Distinguish a hypothesis from a measured "
             "cause. No code or strategy yet. Keep the whole diagnosis under 180 words; each string "
             "under 400 characters. If alternatives are requested, at most two short items. Close all JSON strings and braces.")}]
    if game=='fps' and not fixture:
        diagnosis_messages.append({'role':'user','content':
            'Use this FPS planning contract. Add decision: implement, need_evidence, or no_change. '
            'For implement include function (existing function name), source_quote (exact current condition), '
            'rejection_review (why the last attempt failed and why this intervention differs), and '
            'measurement: {id: one current_evaluation.measurements id, baseline: its exact numeric value, '
            'expected: predicted value beyond its minimum_gain}. This is a prediction, not a measured result. '
            'An implement decision authors a temporary private prototype for the paired experiment; it does '
            'not select or publish it. You need a source-grounded hypothesis, not prior proof of the exact '
            'expected gain. Use a falsifiable threshold; the subsequent candidate measurement can reject it. '
            'Do not demand a measured candidate result before creating that candidate. '
            'Explain the causal hypothesis connecting that condition to the metric in hypothesis. '
            'Passing fixtures cannot earn pass-to-pass gain. Buying unused utility has no measured combat benefit. '
            'Do not invent headroom or an observation. If the relevant effect is unmeasured or no supported '
            'change exists, return decision need_evidence/no_change and reason naming the missing evidence '
            'or the source-grounded reproducer needed. Deferring is valid; do not force a neutral edit. '
            'Do not repeat a rejected intervention through formatting, a new name or a changed thesis.'})
    if game=='fps' and not fixture and validation_policy.experimental(game):
        diagnosis_messages[-1]['content']=(
            'Return decision implement, need_evidence or no_change. For implement name an existing function, '
            'give the source-grounded hypothesis, evidence, planned coherent change and next-match falsifier. '
            'An exact source_quote is useful; a function-only reference is valid when adding absent behavior. '
            'A measurement may reference a supplied diagnostic or describe a real-match outcome outside local coverage. '
            'Numeric baseline/expected fields are optional and must not be invented. Local fixture thresholds '
            'and simulated regressions are advisory. Your responsibility is to choose an informative experiment '
            'for the current user objective, explain adverse evidence and follow the persisted plan.')
    if game=='racing' and not fixture:
        diagnosis_messages.append({'role':'user','content':
            'Select grip, braking, cornering, traffic, stint or pace. Name the first control that should '
            'change, and the official result that would refute the hypothesis. An unexercised rule is untested. '
            'For sector pace use the active cap observed on the exact passage. Link one parameter to one '
            'final command and one sector metric. Skip hypotheses already disproved against this parent. '
            'A distance_target or crossover_damage_target takes priority when supplied. Use the replay as '
            'regression evidence and preserve the 18 clean-finish upload checks.'})
    can_probe = game == 'fps' and not fixture and development_probe is not None
    if can_probe:
        from coach.fps_development import SCENARIOS
        diagnosis_messages.append({'role':'user','content':
            'Available local development probes: cue_refresh scenarios simulate a second nearby audio cue; '
            'blocked_corridor_recovery measures arrival/settled defuse around mirrored and rotated hidden full-height obstacles, plus clear-route controls. '
            'These are response approximations, not engine physics. Scenario names: '
            + ', '.join(SCENARIOS) + '. To run it on the supplied baseline, return decision '
            'need_evidence, a concrete reason and a probe field with exactly one scenario name. '
            'You can use one tool result before your final decision. Other missing evidence may still be deferred.'})
    if not fixture:
        from coach import improvement_plan
        diagnosis_messages.append({'role':'user','content':improvement_plan.prompt(game)})
        if game == 'racing':
            from coach import racing_prompt
            failures = (pit_witness_failures or [])[-6:]
            if failures:
                diagnosis_messages.append({'role':'user', 'content':
                    'Prior pit-request witness failures (bound to match, parent and event; a changed Driver.pit can still be tested): '
                    + json.dumps(failures, ensure_ascii=False, separators=(',', ':'))})
            awareness_input = racing_prompt.awareness_record(STATE/'awareness')
        else:
            awareness_input = awareness.prompt(game,store=STATE/'awareness')
        diagnosis_messages.append({'role':'user','content':awareness.planning_contract(game)+'\n'+awareness_input})
        # Thinking and visible content share the completion allowance. Keep
        # a bounded local call recoverable through the existing summary stage.
        local_racing = game == 'racing' and getattr(cfg,'llm_provider',None) == 'omlx'
        reasoning_tokens=3072 if game == 'racing' and (
            local_racing or getattr(cfg, 'racing_context_tokens', None) is not None) else None
        diagnosis_timeout=600
        if game=='racing':
            # Legacy synchronous mode still protects its publication boundary.
            try:
                scheduled=load_state('racing').get('session') or {}
                if scheduled.get('enabled') and not scheduled.get('continuous_work') and scheduled.get('model_stop_at'):
                    remaining=(datetime.fromisoformat(scheduled['model_stop_at'])-datetime.now(timezone.utc)).total_seconds()
                    diagnosis_timeout=max(1,min(600,int(remaining)-5))
            except (OSError,ValueError,TypeError):pass
        revising=bool(game=='fps' and prior_diagnosis)
        if revising:
            diagnosis_messages.append({'role':'user','content':
                'This verified match and retained source already received a comprehensive diagnosis. '
                'Revise that hypothesis using the supplied actual test verdict, current retained source and '
                'rejection memory. Explain what the prediction got wrong and choose a distinct supported '
                'intervention or defer. Do not restart the entire investigation or repeat the rejected '
                'mechanism under another name. Return the same concise planning JSON only. '
                'The prior artifact is a hypothesis, not a measured result:\n'+str(prior_diagnosis)[-6000:]})
        raw=None
        try:
            analysis=chat_text(cfg.omlx_url,cfg.omlx_model,diagnosis_messages,cfg.omlx_key,
                timeout=diagnosis_timeout,max_tokens=3000 if revising else reasoning_tokens,sampling=sampling,
                think=not revising,label=f'{game} · revise hypothesis after test' if revising else f'{game} · diagnosis and strategy planning')
        except OmlxOutputBudgetError as exc:
            analysis=exc.reasoning
        else:
            try:raw=_parse_json(analysis)
            except OmlxError:pass
        if raw is None:
            # A partial analysis must be checked against the source before it
            # becomes an executable planning artifact.
            summary = analysis.encode()[-3000:].decode(errors='ignore') if game == 'racing' else analysis[-6000:]
            raw=chat_json(cfg.omlx_url,cfg.omlx_model,
                diagnosis_messages+[{'role':'user','content':'Use this analysis artifact as a hypothesis, verify it against the current source/evidence, and return only ONE requested concise JSON decision, without prose or another JSON object:\n'+summary}],
                cfg.omlx_key,timeout=90,max_tokens=1800 if local_racing else 1600,sampling=sampling,
                think=False,label=f'{game} · planning summary',repair_format=True)
    else:
        raw=chat_json(cfg.omlx_url,cfg.omlx_model,diagnosis_messages,cfg.omlx_key,
            timeout=120,max_tokens=2200,sampling=sampling,think=False,label=f'{game} · diagnosis',repair_format=True)
    raw.pop('development_probe', None)
    if can_probe and raw.get('decision') == 'need_evidence' and 'probe' in raw:
        scenario = raw['probe']
        if not isinstance(scenario, str) or scenario not in SCENARIOS:
            raise OmlxError('Choose a listed development scenario or defer with a reason')
        observed = development_probe(scenario)
        followup = diagnosis_messages + [
            {'role':'assistant','content':json.dumps(raw, ensure_ascii=False)},
            {'role':'user','content':'Development tool result: ' + json.dumps(observed) +
                '. Use this development evidence to return your final FPS planning JSON. '
                'Use an existing acceptance measurement for an implementation. This probe cannot '
                'approve a candidate. If evidence is still missing, defer with a reason. No further tools.'}]
        raw = chat_json(cfg.omlx_url,cfg.omlx_model,followup,cfg.omlx_key,
            timeout=90,max_tokens=1800,sampling=sampling,think=False,label='fps · planning after development probe',repair_format=True)
        raw.pop('probe', None)
        raw['development_probe'] = observed
    core_fields=('comparison','change','hypothesis')
    deferred=game in ('fps','racing') and not fixture and raw.get('decision') in ('need_evidence','no_change')
    comparison = raw.get('comparison')
    if (game=='racing' and not fixture and isinstance(comparison,list) and 1 <= len(comparison) <= 3
            and all(isinstance(item,str) and item.strip() for item in comparison)):
        raw['comparison'] = ' '.join(item.strip() for item in comparison)[:1200]
    if game=='fps' and not fixture and not deferred and not all(
            isinstance(raw.get(k),str) and raw[k].strip() for k in core_fields):
        # Valid JSON can still omit the planning fields. Repair that artifact
        # once before the source/measurement validator, rather than abandoning
        # the whole experiment or restarting comprehensive reasoning.
        raw=chat_json(cfg.omlx_url,cfg.omlx_model,diagnosis_messages+[
            {'role':'assistant','content':json.dumps(raw,ensure_ascii=False)},
            {'role':'user','content':
                'The JSON above is an incomplete planning artifact: an intervention needs nonempty '
                'comparison, change and hypothesis strings. Complete this SAME hypothesis using the supplied '
                'source, measured facts and actual rejection verdict. Return exactly one requested FPS '
                'planning JSON object, including decision and the source/measurement fields for implement. '
                'If unsupported, return need_evidence or no_change with a concrete reason. No new investigation, '
                'invented measurement, source patch or strategy book. This correction cannot approve a candidate.'}],
            cfg.omlx_key,timeout=90,max_tokens=1800,sampling=sampling,think=False,
            label='fps · incomplete planning artifact correction',repair_format=True)
        deferred=raw.get('decision') in ('need_evidence','no_change')
    if game=='racing' and deferred and not (isinstance(raw.get('reason'),str) and raw['reason'].strip()):
        source=messages[-1]['content']
        correction=chat_json(cfg.omlx_url,cfg.omlx_model,[
            {'role':'system','content':
                'Complete the missing reason field of the existing deferred racing decision. '
                'Return one JSON object with reason, a nonempty concise string naming the concrete missing '
                'observation or comparison already identified in this decision. Preserve its decision and '
                'hypothesis. Use only the supplied facts. No new diagnosis, setup, causal claim or source code. '
                'If including decision, copy the original need_evidence/no_change value exactly.'},
            {'role':'user','content':json.dumps({'deferred_plan':raw,
                'supplied_baseline_and_facts':source[:2000],
                'supplied_recent_evidence':source[-7000:]},ensure_ascii=False)}],
            cfg.omlx_key,timeout=60,max_tokens=1600,sampling=sampling,think=False,
            label='racing · deferred reason correction',repair_format=True)
        reason=correction.get('reason')
        # Both labels hold the selected artifact. Only merge the reason, keeping
        # the original decision; an implement response still conflicts with it.
        if (correction.get('decision',raw['decision']) not in ('need_evidence','no_change') or
                not isinstance(reason,str) or not reason.strip()):
            raise OmlxError('Racing reason correction must retain a deferral and name the missing evidence')
        raw['reason']=reason.strip()[:1200]
    if not deferred and not all(isinstance(raw.get(k), str) and raw[k].strip()
               for k in core_fields):
        raise OmlxError("Model returned no actionable diagnosis")
    if game=='racing' and not fixture and not deferred:
        valid_lists=all(isinstance(raw.get(k),list) and 1<=len(raw[k])<=3 and
                        all(isinstance(x,str) and x.strip() for x in raw[k]) for k in ('evidence','plan'))
        if not valid_lists or not isinstance(raw.get('uncertainty'),str) or not raw['uncertainty'].strip():
            raise OmlxError('Racing planning needs measured evidence, a validation plan, and explicit uncertainty')
    return json.dumps(raw, ensure_ascii=False)


def refine_step(cfg, game, state, client) -> str:
    """Advance paired FPS plan trials up to the submission cutoff."""
    refine = state.get("refine") or {}
    from coach import fps_plan_workflow
    deadline_raw = refine.get("deadline")
    deadline = datetime.fromisoformat(deadline_raw) if deadline_raw else None
    now = datetime.now(timezone.utc)
    iters = int(refine.get("iters") or 0)
    ready = state.get('plan_ready') is True and fps_plan_workflow.is_plan(state['B'])
    stopped = fps_plan_workflow.should_defer(state.get('fps_planning') or {})
    expired = (deadline is not None and now >= deadline) or iters >= REFINE_MAX_ITERS
    if not ready and (expired or stopped or not refine):
        state.update(refine=None, phase='play_A', plan_ready=False)
        save_state(game, state)
        return "FPS refinement ended without a validated plan. The current version stays selected."
    if ready:
        state['refine'] = None
        uploaded = stage_plan_b(cfg, game, state, client, shared=True)
        save_state(game, state)
        return "FPS plan activation confirmed." if uploaded else "FPS plan is ready for activation."
    focus = refine.get("focus") or state["A"].get("last") or {}
    mode = refine.get("mode") or "loss"
    write_plan(cfg, game, state, client, mode, focus)
    refine["iters"] = iters + 1
    state["refine"] = refine
    save_state(game, state)
    return f"Evaluated FPS plan iteration {refine['iters']}."


CODE_ATTEMPTS = 3
CODE_TIMEOUT = 420
CODE_TOKENS = 12000


def runtime_code(game: str) -> str:
    return (runtime_dir(game) / "agent.py").read_text()


def gate_best(game: str, state: dict) -> tuple[bool, str]:
    """Check the current generation source, cached until source/book/fixtures change."""
    if game != "fps":
        return True, ""
    code = state["A"].get("code") or runtime_code(game)
    from coach.bundle import fps_assets
    source_id=digest(state['A']['strategy'],code)
    assets={name:hashlib.sha256(data).hexdigest() for name,data in fps_assets(code).items()}
    generation=state.get('fps_generation_base') or {}
    preserve=(generation.get('id')==source_id and generation.get('status')=='validated_peek_repair')
    key = hashlib.sha256(json.dumps([source_id, assets, fps_evaluation.evaluator_fingerprint(),
        validation_policy.mode(game), preserve, fps_navigation_baseline_identity()], sort_keys=True).encode()).hexdigest()
    cached = state.get("gate") or {}
    if cached.get("key") == key:
        return bool(cached.get("ok")), cached.get("report") or ""
    ok, report = check(game, code, state["A"]["strategy"], **({'preserve_peek':True} if preserve else {}))
    state["gate"] = {"key": key, "ok": ok, "report": report, "at": datetime.now(timezone.utc).isoformat()}
    save_state(game, state)
    source='retained navigation repair' if state.get('fps_generation_base') else 'live agent'
    log(f"{game}: local gate {'passed' if ok else 'failed'} on the {source}")
    return ok, report


def gate_score(report: str) -> float:
    passed = report.count("PASS")
    total = passed + report.count("FAIL")
    return passed / total if total else 0.0


def code_reads(code: str) -> list[str]:
    """The strategy fields this agent actually reads. Unread fields are inert levers."""
    return sorted(set(re.findall(r"""STRATEGY\.get\(\s*["']([a-z_]+)["']""", code or "")))


def admitted_names(game: str) -> set[str]:
    names = set()
    path = STATE / "coach.log"
    if path.is_file():
        names.update(re.findall(r"\b" + re.escape(game) + r" [AB]: live '([^']+)'", path.read_text()))
    for path in monitor_accounts.logs(STATE, game).glob("*.json"):
        try:
            name = (json.loads(path.read_text()).get("played_strategy") or {}).get("name")
            if name:
                names.add(name)
        except (OSError, ValueError):
            pass
    return names


def code_book(cfg, game: str, best: dict, code: str, gate_report: str, baseline_code=None) -> dict:
    """Name a passing rewrite without reusing a previously admitted revision name."""
    reads = code_reads(code)
    forbidden = admitted_names(game) | {best.get("name") or ""}
    change=None
    if baseline_code:
        from coach.fps_context import source_delta
        change=source_delta(baseline_code,code)
    for _ in range(2):
        raw = chat_json(
            cfg.omlx_url, cfg.omlx_model,
            book_messages(best, code, gate_report, reads, sorted(forbidden),change),
            cfg.omlx_key, timeout=CODE_TIMEOUT,
            sampling={"temperature": cfg.omlx_temp, "top_p": cfg.omlx_top_p, "top_k": cfg.omlx_top_k},
            label=f"{game} · book for rewrite",
        )
        if change:raw={**best,**{k:raw[k] for k in ('name','thesis') if k in raw}}
        final = clamp(game, raw, best)
        if final.get("name") and final["name"] not in forbidden:
            return final
        log(f"{game}: rejected previously admitted revision name '{final.get('name')}'")
    # Keep naming as a small model-authored metadata task instead of another code rewrite.
    raw=chat_json(cfg.omlx_url,cfg.omlx_model,[{'role':'system','content':'Name a validated artifact. Return only JSON with one key: name.'},
        {'role':'user','content':'Choose a NEW short lowercase hyphenated revision name. It must differ from every forbidden name. Forbidden: '+json.dumps(sorted(forbidden))}],
        cfg.omlx_key,timeout=60,max_tokens=100,sampling={'temperature':.6},think=False,label=f'{game} · revision name')
    name=raw.get('name')
    if isinstance(name,str) and re.fullmatch(r'[a-z][a-z0-9-]{2,47}',name) and name not in forbidden:
        return {**final,'name':name}
    raise OmlxError("Passing code retained; waiting for a new, never-admitted revision name")


def _passed_book(cfg, game: str, best: dict, merged, code: str, gate_report: str, baseline_code=None) -> dict:
    merged = clamp(game, merged, best)
    if merged.get("name") and merged.get("name") not in admitted_names(game) | {best.get("name")}:
        return merged
    return code_book(cfg, game, best, code, gate_report,baseline_code=baseline_code)


_THINK_BLOCK = re.compile(r"<think>(.*?)</think>", re.DOTALL)


def _cause_text(text: str) -> str:
    """The prose before the code fence, after any thinking block."""
    head = _THINK_BLOCK.sub("", text or "")
    fence = head.find("```")
    if fence >= 0:
        head = head[:fence]
    return head.strip()


def _thought_body(text: str) -> str:
    match = _THINK_BLOCK.search(text or "")
    return match.group(1).strip() if match else ""


def _reflection_ok(cause: str, thought: str) -> bool:
    """Two match numbers, in the visible cause or in the thinking."""
    cause = (cause or "").strip()
    thought = (thought or "").strip()
    numbers = set(re.findall(r"\d+", thought + "\n" + cause))
    if len(numbers) < 2:
        return False
    return len(thought) >= 400 or len(cause) >= 160


def failed_checks(report: str) -> set[str]:
    return set(re.findall(r"^FAIL ([a-zA-Z_0-9]+):", report or "", re.MULTILINE))


def reconsider_fps_plan(cfg,plan,code,book,state,gate_report,sampling=None):
    """One unsupported cue hypothesis need not block other measured failures."""
    from coach import fps_context
    if plan.get('decision') not in ('need_evidence','no_change'):return plan
    selected_metric=plan.get('measurement')
    original_metric=selected_metric.get('id') if isinstance(selected_metric,dict) else None
    alternatives=[row for row in (state.get('fps_baseline_evidence') or {}).get('measurements',[])
                  if not str(row.get('id','')).startswith('encounter:') and row.get('id')!=original_metric]
    if not alternatives:return plan
    messages=[{'role':'system','content':
        'One hypothesis is unsupported. Before pausing the game, inspect the supplied independent '
        'aim, navigation, economy or objective opportunities from the latest verified match. Return one JSON planning object. '
        'You may still defer if none supports a change; never force a neutral edit. For implement provide '
        'decision, comparison, change, hypothesis, evidence, plan, uncertainty, function, source_quote, '
        'rejection_review, and measurement {id,baseline,expected}. Select ONLY a supplied alternative metric, '
        'quote the actual named function condition, connect it to the recorded failure, and state a real-match '
        'falsifier. Preserve all functional, runtime, objective, aim and acquisition protections. '
        'Source generation creates a temporary prototype for measurement, not selection or publication. '
        'An expected metric is a falsifiable prediction; lack of a measured candidate gain before the '
        'candidate exists is not itself missing evidence. A source-grounded condition and available '
        'comparator are still required. Evaluate the independent alternatives rather than repeating '
        'the deferred cue hypothesis. '
        'A faster synthetic camera response does not establish more real enemy encounters. '
        'For need_evidence/no_change provide a concrete reason covering the alternative opportunities.'},
        {'role':'user','content':json.dumps({'deferred_hypothesis':plan,'alternative_measurements':alternatives,
            'current_agent_source':code,'current_book':book,
            'latest_evidence':fps_context.evidence(state,code,book),
            'functional_checks':fps_context.gate_digest(gate_report)},ensure_ascii=False)},
        {'role':'user','content':awareness.planning_contract('fps')+'\n'+awareness.prompt('fps',store=STATE/'awareness')}]
    try:
        alternative=chat_json(cfg.omlx_url,cfg.omlx_model,messages,cfg.omlx_key,timeout=90,
            max_tokens=2200,sampling=sampling,think=False,label='fps · alternative measured hypothesis')
        if alternative.get('decision')=='implement' and not all(
                isinstance(alternative.get(key),str) and alternative[key].strip()
                for key in ('comparison','change','hypothesis')):
            raise OmlxError('Alternative plan needs an actionable comparison, change and hypothesis')
        fps_context.validate_plan(alternative,code,alternatives)
    except OmlxTransportError:raise
    except OmlxError as exc:
        return {**plan,'alternative_review':{'status':'unsupported','reason':str(exc)}}
    return {**alternative,'alternative_review':{'status':'considered',
        'measurements':[row['id'] for row in alternatives],'deferred_reason':plan.get('reason')}}


def apply_code_edits(code: str, payload: dict) -> str:
    """Apply exact, unique model-authored edits; never guess where a patch belongs."""
    edits = payload.get("edits")
    if not isinstance(edits, list) or not 1 <= len(edits) <= 8:
        raise OmlxError("Expected 1 to 8 exact source edits")
    original = code
    for edit in edits:
        if not isinstance(edit, dict):
            raise OmlxError("Each edit must contain old and new source strings")
        old, new = edit.get("old"), edit.get("new")
        if not isinstance(old, str) or not old or not isinstance(new, str) or code.count(old) != 1:
            raise OmlxError("Patch old source must match exactly once; no fuzzy application")
        code = code.replace(old, new, 1)
    if code == original:
        raise OmlxError("Patch was a no-op")
    try:
        compile(code, "candidate_agent.py", "exec")
    except SyntaxError as exc:
        raise OmlxError(f"Patch introduced syntax error at line {exc.lineno}: {exc.msg}") from exc
    prior={n.name for n in ast.parse(original).body if isinstance(n,ast.FunctionDef)}
    tree=ast.parse(code);added={n.name for n in tree.body if isinstance(n,ast.FunctionDef)}-prior
    referenced={n.id for n in ast.walk(tree) if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Load)}
    unused=added-referenced
    if unused:raise OmlxError('New helper is never referenced: '+', '.join(sorted(unused))+'; wire the existing decision callers, not just a definition')
    return code


def repair_signature(context: str, report: str) -> str:
    failures = "\n".join(line for line in report.splitlines() if line.startswith("FAIL"))
    return hashlib.sha256(("exact-repair-v4\n" + context + "\n" + failures).encode()).hexdigest()


def apply_function_replacements(code: str, reply: str, nested_owner=None, *, allow_helpers=False) -> str:
    """Install model-authored function definitions, preserving all other source."""
    blocks = re.findall(r"```(?:python|py)\s*\n(.*?)```", reply, re.DOTALL)
    if not blocks:
        raise OmlxError("Expected replacement functions in a Python fence")
    functions=[]
    for block in blocks:
        block=textwrap.dedent(block)
        try:parsed=ast.parse(block)
        except SyntaxError:continue
        # Explanatory if/assignment snippets are not replacement functions.
        if parsed.body and all(isinstance(n,ast.FunctionDef) for n in parsed.body):functions.append(block)
    if not functions:raise OmlxError('No complete replacement function definitions in the Python fences')
    replacement = "\n\n".join(functions)
    try:
        tree = ast.parse(replacement)
        original = ast.parse(code)
    except SyntaxError as exc:
        raise OmlxError(f"Invalid replacement syntax: {exc}") from exc
    if any(not isinstance(n, ast.FunctionDef) or n.decorator_list for n in tree.body):
        raise OmlxError("Return 1 to 3 existing functions only; no imports, globals, or decorators")
    unique = {}
    for node in tree.body:
        if node.name in unique and ast.dump(unique[node.name], include_attributes=False) != ast.dump(node, include_attributes=False):
            raise OmlxError("Duplicate replacement function with conflicting bodies")
        unique.setdefault(node.name, node)
    tree.body = list(unique.values())
    names = list(unique)
    old = {n.name: n for n in original.body if isinstance(n, ast.FunctionDef)}
    if nested_owner:
        owner=old.get(nested_owner)
        old={n.name:n for n in owner.body if isinstance(n,ast.FunctionDef) and n.name=='_segment_clear'} if owner else {}
        if len(tree.body)!=1:raise OmlxError('Return only the existing nested geometry helper')
    added=[node for node in tree.body if node.name not in old]
    replaced=[node for node in tree.body if node.name in old]
    if not 1 <= len(replaced) <= 3 or len(added)>2:
        raise OmlxError('Return 1 to 3 existing functions and at most 2 connected private helpers')
    if added and not allow_helpers:
        raise OmlxError("A replacement names a function that does not exist")
    if added:
        bindings={n.id for n in ast.walk(original) if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store)}
        bindings.update(n.asname or n.name.split('.')[0] for n in ast.walk(original) if isinstance(n,ast.alias))
        bindings.update(n.name for n in original.body if isinstance(n,ast.ClassDef))
        if any(not n.name.startswith('_') or n.name.startswith('__') or n.name in bindings for n in added):
            raise OmlxError('A new helper must use an unused private function name')
        reachable={n.name for n in replaced}
        pending=list(reachable)
        while pending:
            current=pending.pop()
            callees={n.id for n in ast.walk(unique[current]) if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Load)}
            for name in (callees & unique.keys())-reachable:
                reachable.add(name);pending.append(name)
        if any(n.name not in reachable for n in added):
            raise OmlxError('A new helper must be connected to a replaced caller')
    lines = code.splitlines(keepends=True)
    for node in sorted(replaced, key=lambda n: old[n.name].lineno, reverse=True):
        prior = old[node.name]
        if prior.decorator_list:
            raise OmlxError("Cannot replace a decorated function")
        if nested_owner and ast.dump(prior.args)!=ast.dump(node.args):raise OmlxError('Preserve the nested helper signature')
        source = ast.get_source_segment(replacement, node)
        lines[prior.lineno-1:prior.end_lineno] = [textwrap.indent(source,' '*prior.col_offset) + "\n"]
    result = "".join(lines)
    if added:
        result=result.rstrip()+'\n\n'+'\n\n'.join(ast.get_source_segment(replacement,n) for n in added)+'\n'
    if result == code:
        raise OmlxError("Replacement changed nothing")
    try:
        compile(result, "candidate_agent.py", "exec")
    except SyntaxError as exc:
        raise OmlxError(f"Replacement did not compile: {exc}") from exc
    return result


def complete_planned_patch(cfg,plan,baseline,partial,sampling=None):
    """Complete an omitted planned caller; a format miss is not hypothesis evidence."""
    from coach import fps_context
    name=plan['function'];functions={n.name:ast.get_source_segment(partial,n) for n in ast.parse(partial).body if isinstance(n,ast.FunctionDef)}
    selected={name}|set(fps_context.changed_functions(baseline,partial))
    reply=chat_text(cfg.omlx_url,cfg.omlx_model,[
        {'role':'system','content':'Complete the existing accepted FPS intervention. A partial patch changed a helper but omitted the planned function. '
         'Return ONLY one Python fence containing the complete existing planned function, with its original signature. '
         'The partial helper change is already retained. Read its action/state preconditions and wire the caller consistently. '
         'Do not revise the hypothesis, rewrite other functions, change combat, globals, strategy, thresholds or unrelated behavior. '
         'This is implementation correction before execution, not a failed behavioral test.'},
        {'role':'user','content':json.dumps({'accepted_plan':plan,'planned_function':name,
            'current_functions':{k:v for k,v in functions.items() if k in selected},
            'partial_delta':fps_context.source_delta(baseline,partial)},ensure_ascii=False)}],
        cfg.omlx_key,timeout=180,max_tokens=5000,sampling=sampling,think=False,
        label='fps · complete planned function')
    completed=apply_function_replacements(partial,reply)
    if set(fps_context.changed_functions(partial,completed))!={name}:
        raise OmlxError('Implementation correction must complete only the planned function')
    return completed


def correct_unchanged_repair(cfg, source, messages, sampling):
    """One format correction for a repair that returned the already tested file."""
    from coach import fps_context
    reply=chat_json(cfg.omlx_url,cfg.omlx_model,[
        {'role':'system','content':'The previous implementation repeated the exact tested code. '
         'Use the actual case verdict and the supplied file to correct that same job. Return one JSON object '
         'with edits, a list of {old,new} literal source substrings. Every old string must occur exactly once. '
         'Change only the bodies of up to three existing functions, keep their signatures and protected behavior. '
         'Explain no strategy and return no full function or prose.'},
        messages[-1]],cfg.omlx_key,timeout=120,max_tokens=2400,think=False,sampling=sampling,
        label='fps · exact delta after unchanged repair',repair_format=True)
    revised=apply_code_edits(source,reply)
    changed=set(fps_context.changed_functions(source,revised))
    if not 1<=len(changed)<=3:
        raise OmlxError('Repair needs a semantic change inside 1 to 3 existing functions')
    def interface(text):
        tree=ast.parse(text)
        for node in tree.body:
            if isinstance(node,ast.FunctionDef) and node.name in changed:
                node.body=[]
        return ast.dump(tree)
    if interface(source)!=interface(revised):
        raise OmlxError('Exact repair changed module code or a function interface')
    return revised


def improve_code(cfg, game: str, state: dict, report: str, gate_report: str,
                 sampling: dict | None = None, force: bool = False,
                 max_attempts: int = CODE_ATTEMPTS):
    """Ask oMLX for a new agent.py and keep it only if the local gate passes."""
    book = state["A"]["strategy"]
    base_code = state["A"].get("code") or runtime_code(game)
    played_code = base_code
    plan_options={}
    if game=='fps' and (protection:=fps_navigation_baseline_identity()):
        from coach import fps_context
        fps_context.protect_navigation_planning(state,protection.get('bundle_sha256'))
        plan_options={'protected_navigation':True}
    if game=='fps' and not state.get('_draft_workspace'):
        from coach.fps_peek_seed import generation_base as seed_peek
        seeded = seed_peek(base_code)
        if seeded is not None:
            preserved, seeded_report = check(game,seeded,book,contract_only=True,preserve_peek=True)
            if preserved:
                base_code,gate_report=seeded,seeded_report
                state['fps_generation_base']={'id':digest(book,seeded),'anchor_id':digest(book,played_code),
                    'status':'validated_peek_repair','match_validated':False}
    if plan_options:
        scope=fps_navigation_baseline_report(base_code)
        if scope.startswith('FAIL '):
            raise OmlxError(scope)
    candidate = base_code
    best_score = gate_score(gate_report)
    best_code = base_code
    best_report, candidate_book = gate_report, book
    baseline_report=gate_report
    stored = state.get("code_best") or {}
    mode = "repair"
    candidate_checks = {'preserve_peek':True} if game=='fps' else {}
    same_context = stored.get("context") == candidate_context(state)
    if stored.get("code") and not same_context:
        # A fixture upgrade must recheck partial work, not discard it and restart from live code.
        valid, fresh_report = check(game, stored["code"], stored.get("book") or book, **candidate_checks)
        stored = {**stored, "ok": valid, "report": fresh_report, "score": gate_score(fresh_report), "stalls": 0}
    if stored.get("code"):
        stored_score = gate_score(stored.get("report") or "")
        if stored.get("ok") and not force:
            log(f"{game}: reusing the rewrite that already passed the local gate")
            final = _passed_book(cfg, game, book, stored.get("book"), stored["code"], stored.get("report") or "",baseline_code=base_code)
            final_ok, final_report = check(game,stored['code'],final,**candidate_checks)
            stored.update(book=final,ok=final_ok,report=final_report,score=gate_score(final_report))
            state['code_best']=stored
            save_state(game,state)
            if final_ok:
                return final, stored["code"]
            stored_score=stored['score']
        # An unvalidated neutral edit is not a better repair starting point.
        # Keeping it on a tie accumulates failed mechanisms across retries.
        if stored_score > best_score or (stored_score == best_score and stored.get('ok')):
            candidate = best_code = stored["code"]
            candidate_book = stored.get("book") or book
            gate_report = stored.get("report") or gate_report
            best_score = stored_score
            best_report = gate_report
            log(f"{game}: resuming from the best stored rewrite, {best_score:.0%} of checks passed")
    if force:
        mode = "improve" if best_score >= 1.0 else "repair"
    context = candidate_context(state)
    stalls = int(stored.get("stalls") or 0)
    diagnosis = ""
    exploration_sampling=sampling
    from coach import improvement_plan
    managed = bool(state.get('_improvement_basis') and not failed_checks(gate_report))
    if managed:
        # One persisted job per worker. Its next worker performs a targeted
        # repair or the next planned experiment, without another investigation.
        max_attempts = 1
    for attempt in range(1, max_attempts + 1):
        if attempt>1:
            # Retained source and validation cases can differ from the last
            # rejected reply or change while a model call is in flight.
            current_ok,gate_report=check(game,candidate,candidate_book,**(candidate_checks if candidate!=base_code else {}))
            best_report=gate_report;best_score=gate_score(gate_report)
            baseline_report=gate_report if candidate==base_code else check(game,base_code,book)[1]
            context=candidate_context(state)
            if not current_ok:mode='repair'
        sampling=exploration_sampling
        if failed_checks(gate_report):
            sampling={**(sampling or {}),'temperature':getattr(cfg,'omlx_temp',.3),
                      'top_p':getattr(cfg,'omlx_top_p',.95),'top_k':getattr(cfg,'omlx_top_k',20)}
        awareness.stage(game,'diagnosing',store=STATE/'awareness')
        log(f"{game}: oMLX {mode} of agent.py, attempt {attempt}/{max_attempts}")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        folder = STATE / "candidates" / game
        folder.mkdir(parents=True, exist_ok=True)
        started = time.time()
        # Existing FPS policies are revised by bounded function edits from the
        # first attempt; do not spend thousands of tokens repeating the file.
        incremental = bool(candidate)
        response_context='\n'.join(x for x in (state.get('behavior_feedback'),state.get('repair_feedback')) if x)
        signature = repair_signature(context, gate_report)
        from coach import fps_context
        planning_anchor=fps_workflow.anchor(state)
        planning_context=fps_context.planning_key(state,planning_anchor.get('code') or candidate,planning_anchor.get('strategy') or candidate_book)
        review_identity=fps_context.review_identity(state,candidate,candidate_book)
        cached_diagnosis = state.get("repair_diagnosis") or {}
        planned = None
        persistent = improvement_plan.matching(state,state['_improvement_basis']) if managed else None
        if persistent and persistent.get('status') != 'planning_retry':
            planned = improvement_plan.begin(state,state['_improvement_basis'])
            if planned is None:
                return None,None
        if planned is not None:
            diagnosis = json.dumps(planned,ensure_ascii=False)
            state['repair_diagnosis'] = {'context':context,'signature':signature,'text':diagnosis,
                'planning_context':planning_context}
            awareness.stage(game,'implementing',store=STATE/'awareness')
        elif not managed and cached_diagnosis.get("signature") == signature and (failed_checks(gate_report) or cached_diagnosis.get('planning_context')==planning_context):
            diagnosis = cached_diagnosis["text"]
        else:
            fixture_repair = bool(failed_checks(gate_report))
            from coach import fps_context
            # diagnose adds the shared Awareness record once with its planning contract.
            capsule=fps_context.evidence(state,candidate,candidate_book)
            compact_gate=fps_context.gate_digest(gate_report)
            messages = fps_context.lean(repair_messages(candidate_book,candidate,compact_gate,"",json.dumps({
                        'previous_response':fps_context.feedback(response_context),
                        'current_source_review':fps_context.source_review(candidate)})) if fixture_repair else
                        code_messages(candidate_book,fps_context.generation_source(candidate,state),capsule,compact_gate,attempt,"improve"))
            development_probe = None
            if game == 'fps' and not fixture_repair:
                from coach import fps_development
                def development_probe(scenario):
                    view = (state.get('fps_baseline_evidence') or {}).get('development_half_view_rad')
                    return fps_development.run(scenario, candidate, candidate_book, view)
            review_prior=diagnosis if attempt>1 and diagnosis and not fixture_repair else None
            previous_review=state.get('fps_planning') or {}
            if (not managed and not fixture_repair and not review_prior and review_identity and
                    previous_review.get('review_identity')==review_identity and
                    previous_review.get('planner')==[getattr(cfg,'llm_provider',None),cfg.omlx_model]):
                review_prior=json.dumps({k:previous_review[k] for k in
                    ('decision','reason','comparison','change','hypothesis','evidence','plan','uncertainty',
                     'function','source_quote','rejection_review','measurement') if k in previous_review},ensure_ascii=False)
            try:diagnosis = diagnose(cfg, game, messages, sampling, fixture=fixture_repair,
                                     development_probe=development_probe,
                                     pit_witness_failures=state.get('racing_pit_witness_failures'),
                                     **({'prior_diagnosis':review_prior} if review_prior else {}))
            except OmlxTransportError:raise
            except OmlxError as exc:
                if managed:improvement_plan.planning_failed(state,game,state['_improvement_basis'],exc)
                state['generation_error']='Planning output rejected: '+str(exc)
                state['repair_feedback']=state['generation_error']+'. No source candidate was generated.'
                save_state(game,state);log(f'{game}: '+state['generation_error'])
                return None,None
            state["repair_diagnosis"] = {"context": context, "signature": signature, "text": diagnosis,'planning_context':planning_context}
            save_state(game, state)
        if failed_checks(gate_report):
            awareness.plan(game,diagnosis,state.get('_candidate_focus') or state['A'].get('last') or {},
                           cfg.omlx_model,store=STATE/'awareness')
        try:
            from coach import fps_context
            if game=='fps' and not failed_checks(gate_report):
                plan=_parse_json(diagnosis)
                persistent = improvement_plan.matching(state,state['_improvement_basis']) if managed else None
                if managed and (not persistent or persistent.get('status') == 'planning_retry'):
                    improvement_plan.install(state,game,state['_improvement_basis'],plan)
                    improvement_plan.begin(state,state['_improvement_basis'])
                measurements=(state.get('fps_baseline_evidence') or {}).get('measurements') or []
                try:
                    decision=fps_context.validate_plan(plan,candidate,measurements,**plan_options)
                except OmlxError as validation_error:
                    functions={node.name:ast.get_source_segment(candidate,node) for node in ast.parse(candidate).body
                               if isinstance(node,ast.FunctionDef)}
                    requested=plan.get('function')
                    named_source=functions.get(requested) if isinstance(requested,str) else None
                    correction_messages=[
                        {'role':'system','content':
                            'Correct the supplied FPS planning artifact using the actual source and supplied measurements. '
                            'Return one JSON object only, with decision implement, need_evidence, or no_change. '
                            'For implement include comparison, change, hypothesis, evidence, plan, uncertainty, function, '
                            'source_quote, rejection_review, and measurement {id, baseline, expected}. '
                            'Name an existing function and copy its current condition literally. Do not abbreviate with '
                            'ellipsis, invent a condition, or provide a source patch. Select a supplied measurement with '
                            'real headroom. Its baseline must match and expected must exceed its minimum_gain in the '
                            'required direction. Preserve the supported hypothesis and passing checks. If the intervention '
                            'cannot be supported, defer with a concrete reason naming the missing evidence. '
                            'A missing named_function_source means the proposal used an invalid function reference; '
                            'the complete current_agent_source is then supplied. Correct the reference using that '
                            'source instead of claiming the code is unavailable. '
                            'Inspect named_function_dependencies before deciding a state field or branch is absent: '
                            'a callee may initialize it. Trace caller guards and helper time intervals together. '
                            'This is one correction of the existing plan; no new reasoning transcript is needed.'},
                        {'role':'user','content':json.dumps({
                            'rejected_plan':plan,'validation_error':str(validation_error),
                            'named_function_source':named_source,
                            'named_function_dependencies':fps_context.function_dependencies(candidate,requested) if isinstance(requested,str) else {},
                            'current_agent_source':candidate if named_source is None else None,
                            'existing_functions':list(functions),
                            'measurements':measurements},ensure_ascii=False)},
                        {'role':'user','content':awareness.planning_contract(game)+'\n'+awareness.prompt(game,store=STATE/'awareness')}]
                    if validation_policy.experimental(game):
                        correction_messages[0]['content']=(
                            'Correct only the supplied planning validation_error. Return one JSON object with '
                            'decision implement, need_evidence or no_change. For implement name an existing function '
                            'and provide a concrete source-grounded hypothesis. Preserve the intended intervention, '
                            'evidence and next-match falsifier. A function-only reference can describe missing behavior. '
                            'Existing measurement IDs and numeric gain predictions are optional; do not invent them. '
                            'No source patch or new comprehensive diagnosis.\n\n'+validation_policy.instruction(game))
                    try:
                        plan=chat_json(cfg.omlx_url,cfg.omlx_model,correction_messages,cfg.omlx_key,
                            timeout=90,max_tokens=1800,sampling=sampling,think=False,
                            label='fps · planning format correction',repair_format=True)
                        if not isinstance(plan,dict):
                            raise OmlxError('Planning correction must return one JSON object')
                        decision=fps_context.validate_plan(plan,candidate,measurements,**plan_options)
                    except OmlxTransportError:
                        raise
                    except OmlxError as exc:
                        state.pop('repair_diagnosis',None)
                        state['generation_error']='Planning correction rejected: '+str(exc)
                        state['repair_feedback']=state['generation_error']+'. No source candidate was generated.'
                        save_state(game,state);log('fps: '+state['generation_error'])
                        return None,None
                    diagnosis=json.dumps(plan,ensure_ascii=False)
                    state['repair_diagnosis'].update(text=diagnosis,format_corrected=True,
                                                     correction_error=str(validation_error))
                reconsidered=plan if managed else reconsider_fps_plan(cfg,plan,candidate,candidate_book,state,gate_report,sampling)
                if reconsidered!=plan:
                    plan=reconsidered
                    decision=fps_context.validate_plan(plan,candidate,measurements,**plan_options)
                    diagnosis=json.dumps(plan,ensure_ascii=False)
                    state['repair_diagnosis']['text']=diagnosis
                if managed:
                    improvement_plan.update_artifact(state,plan)
                    # Only the selected job reaches source generation. Sibling
                    # jobs stay queued rather than becoming a combined patch.
                    plan={k:v for k,v in plan.items() if k!='next_jobs'}
                    diagnosis=json.dumps(plan,ensure_ascii=False)
                    state['repair_diagnosis']['text']=diagnosis
                state['fps_planning']={**plan,'planner':[cfg.llm_provider, cfg.omlx_model],
                    'context':planning_context,'review_identity':review_identity}
                awareness.plan(game,plan,state.get('_candidate_focus') or state['A'].get('last') or {},
                               cfg.omlx_model,store=STATE/'awareness')
                save_state(game,state)
                if decision!='implement':
                    log('fps: no source generation; '+plan['reason'])
                    return None,None
            capsule=fps_context.evidence(state,candidate,candidate_book)+'\n'+awareness.prompt(game,store=STATE/'awareness')
            edit_source=candidate
            if managed:
                execution=improvement_plan.execution(state)
                tested=fps_context.tested_repair_source(execution['job'],candidate,candidate_book,folder)
                if tested is not None:
                    edit_source=tested
                    execution['edit_source']='The current candidate source below is the exact previously tested implementation for this job. Edit it using the observed verdict. The original parent remains the comparison baseline.'
                capsule+='\nCURRENT PLAN JOB AND ACTUAL VERDICTS:\n'+json.dumps(execution,ensure_ascii=False)
            compact_gate=fps_context.gate_digest(gate_report)
            navigation_repair=game=='fps' and bool({'navigation_masked_connectivity','navigation_view_alignment'} & failed_checks(gate_report))
            geometry_repair=(game=='fps' and failed_checks(gate_report)=={'navigation_masked_connectivity'} and
                all(t in gate_report for t in ('masked-only-corridor recovered=True','available detour preferred=True',
                    'genuinely disconnected stays empty=True')) and 'def _segment_clear(' in candidate)
            if geometry_repair:
                from coach.prompts import geometry_repair_messages
                text=chat_text(cfg.omlx_url,cfg.omlx_model,geometry_repair_messages(candidate,gate_report,diagnosis),
                    cfg.omlx_key,timeout=150,max_tokens=3500,sampling=sampling,think=False,label='fps · connector geometry helper')
                new_code=apply_function_replacements(candidate,text,nested_owner='pathfind');raw_book=candidate_book
            elif incremental and failed_checks(gate_report) and not navigation_repair:
                payload=chat_json(cfg.omlx_url,cfg.omlx_model,
                    fps_context.lean(repair_edit_messages(candidate_book,candidate,compact_gate,diagnosis,capsule)),
                    cfg.omlx_key,timeout=150,max_tokens=4000,sampling=sampling,think=False,label=f'{game} · exact repair {attempt}',repair_format=True)
                text=json.dumps(payload,ensure_ascii=False)
                (folder / f"{stamp}-a{attempt}.txt").write_text(text)
                new_code=apply_code_edits(candidate,payload);raw_book=candidate_book
            elif incremental:
                patch_messages = fps_context.lean(repair_messages(candidate_book, candidate, compact_gate, diagnosis, capsule)
                                  if failed_checks(gate_report) else
                                  behavior_messages(candidate_book, fps_context.generation_source(edit_source,state), capsule, compact_gate, diagnosis))
                text = chat_text(
                    cfg.omlx_url, cfg.omlx_model,
                    patch_messages,
                    cfg.omlx_key, timeout=180, max_tokens=5000, sampling=sampling,
                    think=False, label=f"{game} · function {'repair' if failed_checks(gate_report) else 'improve'} {attempt}",
                )
                try:
                    helper_options={'allow_helpers':True} if game=='fps' else {}
                    new_code=apply_function_replacements(edit_source,text,**helper_options)
                except OmlxError as exc:
                    if edit_source==candidate or str(exc)!='Replacement changed nothing':raise
                    new_code=correct_unchanged_repair(cfg,edit_source,patch_messages,sampling)
                raw_book = candidate_book
            else:
                text = chat_text(
                    cfg.omlx_url, cfg.omlx_model,
                    code_messages(candidate_book, candidate, report + "\nCurrent fixture diagnosis: " + diagnosis, gate_report, attempt, mode),
                    cfg.omlx_key, timeout=CODE_TIMEOUT, max_tokens=CODE_TOKENS + 8000,
                    sampling=sampling, think=False, label=f"{game} · agent.py attempt {attempt}",
                )
                new_code, raw_book = parse_blocks(text)
            (folder / f"{stamp}-a{attempt}.txt").write_text(text)
            if game=='fps' and not failed_checks(gate_report):
                priority=[] if validation_policy.experimental(game) else [r for r in (state.get('fps_baseline_evidence') or {}).get('measurements',[]) if r.get('priority_domain')=='encounter_entry']
            if fps_context.source_key(new_code)==fps_context.source_key(edit_source):
                raise OmlxError("Reply did not change the candidate")
            if game=='fps' and not failed_checks(gate_report) and plan['function'] not in fps_context.changed_functions(candidate,new_code):
                changed=set(fps_context.changed_functions(candidate,new_code))
                precontact={'awareness','watch_entry','_act','init','reset_round'}
                if priority and changed and changed<=precontact and changed&{'awareness','watch_entry','_act'}:
                    state['fps_planning']['implementation_functions']=sorted(changed)
                    state['fps_planning']['function_reference_mismatch']=True
                    log('fps: pre-contact function reference differs; actual patch still requires full measured-gain and regression validation')
                else:
                    new_code=complete_planned_patch(cfg,plan,candidate,new_code,sampling)
                    state['fps_planning']['implementation_completed']=True
            # Check the final patch, including any caller-completion correction.
            # A valid planning contract must also constrain generated source.
            if game=='fps' and 'fight' in fps_context.changed_functions(candidate,new_code):
                if navigation_repair:
                    raise OmlxError('Navigation/view repair must preserve fight; change the route/camera interaction instead')
                if not failed_checks(gate_report):
                    measurement_id=(plan.get('measurement') or {}).get('id')
                    selected_measurement=next((row for row in (state.get('fps_baseline_evidence') or {}).get('measurements',[])
                        if row.get('id')==measurement_id),{})
                    if selected_measurement.get('priority_domain')=='navigation_recovery':
                        raise OmlxError('Navigation experiment changed protected fight; preserve combat while repairing route/camera behavior')
                    if measurement_id=='utility:protected_entries':
                        raise OmlxError('The utility experiment changed its protected fight function')
                    if priority:
                        raise OmlxError('Encounter patch changed protected fight; rejected before execution to prevent another moving-fire workaround')
            rejected=fps_context.previous_rejection(state,new_code,clamp(game,raw_book,book))
            if rejected:raise OmlxError('This exact source/book was already rejected on the same evidence: '+'; '.join(rejected))
            state.pop('generation_error',None)
        except OmlxTransportError:
            raise
        except OmlxError as exc:
            if str(exc).startswith('This exact source/book was already rejected'):
                state.pop('repair_diagnosis',None)
            state['generation_error']=str(exc)
            state['repair_feedback']='Previous proposal rejected before execution: '+str(exc)+'. No new behavior experiment ran. The supplied current source is retained. Complete the accepted intervention and fix its implementation/format error; this is not evidence the hypothesis failed. Do not repeat the rejected source.'
            stalls += 1
            if state.get("code_best"):
                state["code_best"]["stalls"] = stalls
            save_state(game, state)
            gate_report = best_report + "\nPrevious reply rejected: " + str(exc)
            log(f"{game}: repair reply rejected: {exc}")
            if stalls >= 2:
                break
            continue
        merged = clamp(game, raw_book, book)
        if managed:
            improvement_plan.validating(state)
            save_state(game,state)
        awareness.stage(game,'validating',store=STATE/'awareness')
        ok, gate_report = check(game, new_code, merged, **candidate_checks)
        if ok:state['repair_feedback']=''
        score = gate_score(gate_report)
        path = folder / f"{stamp}-a{attempt}.py"
        path.write_text(new_code)
        if failed_checks(gate_report) & FPS_PRESERVATION_CHECKS:
            state['latest_peek_rejection']={'source':str(path.relative_to(ROOT)),'report':gate_report}
        if managed:
            state['_fps_tested_implementation']={'filename':path.name,
                'sha256':hashlib.sha256(new_code.encode()).hexdigest(),
                'parent_sha256':hashlib.sha256(candidate.encode()).hexdigest(),'book_key':fps_context.book_key(merged)}
        state.setdefault("code_log", []).append({
            "at": datetime.now(timezone.utc).isoformat(),
            "attempt": attempt, "ok": ok, "bytes": len(new_code.encode()),
            "name": merged.get("name"), "report": gate_report, "source": str(path.relative_to(ROOT)),
        })
        state["code_log"] = state["code_log"][-12:]
        whole_navigation=None
        if game=='fps' and ok:
            from coach import fps_full_navigation
            whole_navigation=fps_full_navigation.compact(fps_full_navigation.ensure(new_code,merged))
            state['code_log'][-1]['whole_map_navigation']=whole_navigation
        focus=state.get('_candidate_focus') or {}
        if game=='fps' and ok and force and gate_score(baseline_report)>=1 and (focus.get('training') or {}).get('status')=='verified':
            assessment=fps_evaluation.assess(new_code,merged,played_code,book,focus,goal='quality')
            if whole_navigation and whole_navigation.get('status')=='measured':
                assessment={**assessment,'whole_map_navigation':whole_navigation}
            assessment=validation_policy.annotated(game,assessment)
            state['code_log'][-1].update(behavior_ok=bool(assessment.get('ok')),behavior_blocking=not validation_policy.experimental(game))
            if not validation_policy.allows_behavior(game,assessment):
                if assessment.get('status') in ('evidence_unavailable','evaluation_unavailable'):
                    raise fps_evaluation.EvidenceUnavailable(fps_evaluation.report(assessment))
                from coach.fps_utility_coverage import attach as utility_coverage
                assessment=utility_coverage(assessment,new_code,merged,state.get('fps_planning'))
                state['behavior_feedback']=fps_evaluation.report(assessment)
                awareness.validated(game,False,assessment,store=STATE/'awareness')
                fps_workflow.record(state,{'code':new_code,'strategy':merged},assessment,False)
                state['latest_behavior_rejection']={'source':str(path.relative_to(ROOT)),
                    'functional_report':gate_report,'assessment':assessment}
                state['code_log'][-1]['behavior_ok']=False
                state.pop('repair_diagnosis',None)
                candidate=best_code=base_code;candidate_book=book
                gate_report=best_report=baseline_report;best_score=gate_score(baseline_report)
                save_state(game,state)
                log(f'fps: behavioral rejection inside attempt {attempt}; next attempt uses actual feedback against the live baseline')
                continue
        failures = failed_checks(gate_report)
        previous_failures = failed_checks(best_report)
        no_regression = not (failures - previous_failures)
        progress = score > best_score and no_regression
        stalls = 0 if progress else stalls + 1
        if (score > best_score or ok) and no_regression:
            best_score, best_code, candidate = score, new_code, new_code
            best_report, candidate_book = gate_report, merged
            state["code_best"] = {
                "code": new_code, "score": score, "report": gate_report,
                "ok": ok, "book": merged, "context": context, "stalls": stalls,
                "source": str(path.relative_to(ROOT)),
            }
        else:
            state['repair_feedback']='Rejected proposal introduced regressions; current source below is the retained best, not the rejected source. Avoid these errors:\n'+'\n'.join(line for line in gate_report.splitlines() if line.startswith('FAIL '))
            candidate = best_code
            gate_report = best_report
            if state.get("code_best"):
                state["code_best"]["stalls"] = stalls
            log(f"{game}: regression rejected; keeping the {best_score:.0%} candidate and its failure report")
        save_state(game, state)
        if ok:
            final = _passed_book(cfg, game, book, merged, new_code, gate_report,baseline_code=base_code)
            final_ok, final_report = check(game, new_code, final, **candidate_checks)
            state["code_best"].update(book=final, ok=final_ok, report=final_report,
                                      score=gate_score(final_report))
            save_state(game, state)
            if not final_ok:
                gate_report = final_report
                if failed_checks(final_report) & FPS_PRESERVATION_CHECKS:
                    state['repair_feedback']=final_report
                    state['latest_peek_rejection']={'source':str(path.relative_to(ROOT)),'report':final_report}
                continue
            log(f"{game}: oMLX rewrite passed the local gate, {len(new_code.encode())} bytes, book '{final.get('name')}'")
            return final, new_code
        log(f"{game}: repair incomplete, best {best_score:.0%}; stalls {stalls}/2")
        if stalls >= 2:
            log(f"{game}: stopping repeated failures; partial candidate retained for new evidence or manual retry")
            break
    if state.get("code_best"):
        state["code_best"]["report"] = best_report
        state["code_best"]["score"] = best_score
    state["repair_blockers"] = sorted(failed_checks(best_report))
    save_state(game, state)
    log(f"{game}: no validated replacement; blockers {', '.join(state['repair_blockers'])}; partial repair retained")
    return None, None


def _copy(value):
    return json.loads(json.dumps(value)) if value is not None else None


def _public_match(match: dict) -> dict:
    saved = {key: value for key, value in match.items() if not str(key).startswith("_")}
    saved["seat"] = match.get("_seat")
    saved["team"] = match.get("_team")
    return saved


def _slot_view(state: dict, slot: str) -> dict:
    record = state.get(slot) or {}
    code = record.get("code")
    return {
        "strategy": _copy(record.get("strategy")),
        "agent_id": record.get("agent_id"),
        "submission_id": record.get("submission_id"),
        "active_from": record.get("active_from"),
        "live": bool(record.get("live_hash")),
        "last": _copy(record.get("last")),
        "code_bytes": len(code.encode()) if code else None,
        "code_sha": hashlib.sha256(code.encode()).hexdigest()[:12] if code else None,
    }


def _safe_board(client, game: str):
    try:
        data = leaderboard(client, GAMES[game]["competition_id"])
    except AgxError:
        return None
    items = [item for item in (data.get("items") or []) if isinstance(item.get("rank"), int)]
    items.sort(key=lambda item: item["rank"])
    mine = next((item for item in items if item.get("is_mine")), None)
    return {
        "field_size": data.get("total") or len(items),
        "ours": _board_row(mine) if mine else None,
        "own_rank_observation": "observed" if mine else "missing_from_returned_page",
        "rows": [_board_row(item) for item in items],
    }


def log_game(cfg, game, state, slot, match, client, *, played, decision, mode, evidence_text, action) -> Path:
    """Write the full match record once the result and the next plan are both known."""
    summary = (state.get(slot) or {}).get("last") or {}
    match_id = str(match.get("id") or "unknown")
    record = {
        "logged_at": datetime.now(timezone.utc).isoformat(),
        "game": game,
        "slot": slot,
        "outcome_account": state.get('outcome_account'),
        "generation": state.get("generation"),
        "phase": state.get("phase"),
        "decision": decision,
        "mode": mode,
        "action": action,
        "won": we_won(game, summary),
        "model": cfg.omlx_model,
        "played_strategy": played,
        "result": summary,
        "field": _field_rows(match),
        "match": _public_match(match),
        "leaderboard": _safe_board(client, game),
        "evidence": evidence_text,
        "next_best": _slot_view(state, "A"),
        "next_plan_b": _slot_view(state, "B"),
        "checkpoint": _copy(state.get("checkpoint")),
        "faults": state.get("faults") or [],
        "gate": _copy(state.get("gate")),
        "code_log": _copy(state.get("code_log")),
        "decisions": _copy(state.get("decisions")),
    }
    folder = monitor_accounts.logs(STATE, game)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{match_id}.json"
    text = json.dumps(record, indent=2, ensure_ascii=False)
    path.write_text(text + "\n", encoding="utf-8")
    with (STATE / "games.log").open("a", encoding="utf-8") as handle:
        handle.write(text + "\n\n")
    log(
        f"{game}: logged {slot} match {match_id} rank={summary.get('rank')} "
        f"score={summary.get('seat_score')} {decision}. {action}. {path.relative_to(ROOT)}"
    )
    return path


def _book_diff(before, after, skip_thesis: bool = False) -> list[str]:
    before, after = before or {}, after or {}
    rows = []
    for key in sorted(set(before) | set(after)):
        if skip_thesis and key == "thesis":
            continue
        old, new = before.get(key), after.get(key)
        if old != new:
            rows.append(
                f"  {key}: {json.dumps(old, ensure_ascii=False)} -> {json.dumps(new, ensure_ascii=False)}"
            )
    return rows


def note_decision(cfg, game, state, mode, before, before_code, proposal, code, trace) -> None:
    """Append what changed and why, including anything the harness overrode."""
    asked = clamp(game, trace["raw"], before) if trace.get("raw") else None
    diff = _book_diff(before, proposal, skip_thesis=True)
    override = _book_diff(asked, proposal) if asked else []
    old_bytes = len(before_code.encode()) if before_code else 0
    new_bytes = len(code.encode()) if code else 0
    if new_bytes != old_bytes or (code or "") != (before_code or ""):
        code_line = f"  agent.py: rewritten, {old_bytes} -> {new_bytes} bytes"
    else:
        code_line = f"  agent.py: unchanged ({new_bytes} bytes)" if new_bytes else "  agent.py: baseline runtime file"
    if game=='racing' and code and before_code:
        from coach.racing_driver import unpack
        prior_driver=unpack(before_code)[1];next_driver=unpack(code)[1]
        if prior_driver!=next_driver:
            code_line=f'  agent.py: driver revised, {len(prior_driver.encode())} -> {len(next_driver.encode())} bytes'
    gate_line = ""
    if game == "fps":
        entries = state.get("code_log") or []
        if entries and trace.get("source") == "agent.py rewrite":
            last = entries[-1]
            gate_line = f"LOCAL GATE: {'passed' if last.get('ok') else 'rejected'} — {last.get('report', '').strip().splitlines()[-1]}"
    lines = [
        f"=== {datetime.now(timezone.utc).isoformat()} {game} {mode} "
        f"generation={state.get('generation', 1)} model={cfg.omlx_model} via={trace.get('source', 'book experiment')}",
        f"SAMPLING: {json.dumps(trace.get('sampling') or {})} loss_streak={state.get('loss_streak', 0)}",
        "WHAT CHANGED (live best -> Plan B):",
        *(diff or ["  nothing: the whole book is copied"]),
        code_line,
        "WHY (oMLX thesis):",
        "  " + (proposal.get("thesis") or "(no thesis returned)"),
    ]
    if override:
        lines += ["OVERRIDDEN BY THE HARNESS (asked -> applied):", *override]
    if asked is not None and not override and _book_diff(before, asked):
        lines.append("HARNESS: applied exactly what oMLX asked for.")
    if gate_line:
        lines.append(gate_line)
    if trace.get('diagnosis'):
        lines.append('PLANNING: '+json.dumps(trace['diagnosis'],ensure_ascii=False))
    lines.append("")
    DECISIONS.parent.mkdir(parents=True, exist_ok=True)
    with DECISIONS.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    state.setdefault("decisions", []).append({
        "at": datetime.now(timezone.utc).isoformat(),
        "game": game, "mode": mode, "via": trace.get("source", "book experiment"),
        "name": proposal.get("name"), "thesis": proposal.get("thesis"),
        "changed": diff, "overridden": override,
        "code_bytes": new_bytes, "code_changed": (code or "") != (before_code or ""),
        "diagnosis":trace.get('diagnosis'),
        "ml_adviser":trace.get('ml_adviser'),
    })
    state["decisions"] = state["decisions"][-10:]
    log(f"{game}: decision logged — {proposal.get('name')} ({len(diff)} field changes)")


def adopt(state: dict, slot: str) -> None:
    state["A"]["strategy"] = json.loads(json.dumps(state[slot]["strategy"]))
    state["A"]["code"] = state[slot].get("code")
    state["A"]["last"] = state[slot].get("last")
    state["A"]["live_hash"] = state[slot].get("live_hash")
    state["A"]["active_from"] = state[slot].get("active_from")
    state["A"]["seen"] = list(dict.fromkeys(state["A"].get("seen", []) + state[slot].get("seen", [])))[-40:]


def note_history(state: dict, winner: str) -> None:
    state.setdefault("history", []).append({
        "at": datetime.now(timezone.utc).isoformat(),
        "generation": state.get("generation", 1),
        "winner": winner,
        "a": state["A"].get("last"),
        "b": state["B"].get("last"),
        "a_name": (state["A"].get("strategy") or {}).get("name"),
        "b_name": (state["B"].get("strategy") or {}).get("name"),
        "a_stop": stop_kind(state["A"].get("strategy")),
        "b_stop": stop_kind(state["B"].get("strategy")),
        "a_plan": fps_snapshot(state["A"].get("strategy")),
        "b_plan": fps_snapshot(state["B"].get("strategy")),
    })
    state["history"] = state["history"][-12:]


def ensure_live(cfg, game, state, client, slot: str, shared: bool, regenerate_on_rejection: bool = True,
                *, release_id=None, persist=None, resume=None,target_round_at=None) -> bool:
    from coach import upload_control
    upload_control.require_allowed()
    persist=persist or save_state
    record = state[slot]
    if game == "racing" and not record.get('code'):
        record["code"] = runtime_code(game)
    if not record.get("strategy"):
        return False
    current = digest(record["strategy"], record.get("code"))
    if record.get("live_hash") == current:
        if game!='fps' or release_id is None:
            if game == 'fps':
                from coach import fps_plan_workflow
                target_agent = fps_plan_workflow.shared_agent_id(state) if shared else record.get('agent_id')
                try:
                    fps_plan_workflow.require_draft_runtime(
                        state, record.get('fps_plan') or {}, draft=record, agent_id=target_agent)
                except (OSError, ValueError) as exc:
                    log(f'fps {slot}: local activation record predates the protected runtime: {exc}')
                    return False
            return True
    if legacy_activation_issue(state, record, current, game, slot, release_id, persist):
        return False
    if game == 'racing':
        from coach import racing_traffic_release
        selected = state.get('draft') or {}
        check = selected if selected.get('id') == current else record
        if issue := racing_traffic_release.state_issue(state, check):
            log('racing: ' + issue)
            return False
    if record.get("blocked_hash") == current and record.get("reject_count", 0) >= 2:
        log(f"{game} {slot}: this strategy was rejected twice, waiting for a new one")
        return False
    runtime_sha=None
    archive=None
    study=None
    if game == 'racing':
        from coach import racing_experiment
        if release_id is not None and racing_experiment.applies(check):
            runtime_sha = check['release_files']['bundle_sha256']
            archive = Path(check['release_files']['archive']).read_bytes()
            if racing_experiment.publication_issue(state, check, archive):
                return False

    if game=='fps':
        from coach import fps_plan_workflow
        if fps_plan_workflow.is_plan(record):
            try:
                study = fps_plan_workflow.draft_study(state, record)
                archive, identity = fps_plan_workflow.scope(record, study=study, state=state)
                target_agent = fps_plan_workflow.shared_agent_id(state) if shared else record.get('agent_id')
                fps_plan_workflow.require_draft_runtime(
                    state, identity, draft=record, study=study, agent_id=target_agent)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                log(f'fps {slot}: selected plan package failed verification: {exc}')
                return False
            runtime_sha = identity['bundle_sha256']
        elif release_id is None:
            log(f'fps {slot}: automatic activation requires an exact validated plan package')
            return False
        preflight=state.get('release_preflight') or {}
        if release_id is not None:
            if preflight.get('passed') is not True or preflight.get('draft_id') != current:
                return False
            checked_sha = preflight.get('runtime_bundle_sha256')
            if not checked_sha or (runtime_sha and checked_sha != runtime_sha):
                return False
            runtime_sha = checked_sha
        elif archive is not None:
            error, report = validate_fps_plan_release(state, record)
            if error:
                log(f'fps {slot}: {error} {report.splitlines()[-1]}')
                return False
    if not resume and not quota_open(cfg, client.api_key):
        log(f"{game} {slot}: daily upload cap reached, keeping the live version")
        return False
    rnd = round_payload(client, GAMES[game]["competition_id"])
    if target_round_at:require_target_round(target_round_at,(rnd.get('next_round') or {}).get('start_at'))
    agent_id = ensure_agent(client, game, state, slot, shared)
    register(client, game, agent_id)
    active_from=activation_time(rnd)
    try:
        if game == 'racing':
            from copy import deepcopy
            traffic_release_state = deepcopy(state)
        def progress(update):
            if game == 'racing' and update.get('stage') == 'publishing':
                fresh = load_state('racing')
                parent_live = (traffic_release_state['_target_release_parent'] if '_target_release_parent' in traffic_release_state
                               else (traffic_release_state.get(slot) or {}).get('live_hash'))
                if ((fresh.get(slot) or {}).get('live_hash') != parent_live
                        or (check is selected and (fresh.get('draft') or {}).get('id') != current)):
                    raise ValueError('The live Racing parent or selected draft changed during admission.')
                issue = racing_traffic_release.state_issue(traffic_release_state, check)
                if issue:
                    raise ValueError(issue)
            if target_round_at and update.get('stage')=='publishing':
                fresh=round_payload(client,GAMES[game]['competition_id'])
                require_target_round(target_round_at,(fresh.get('next_round') or {}).get('start_at'))
            if update.get('stage')=='uploading_bundle':
                state['release_attempt']={'release_id':release_id,'game':game,'active_from':active_from,
                                          'account_id':monitor_accounts.account_id(client.api_key)}
                if game == 'racing':
                    prior = traffic_release_state.get('release_attempt') or {}
                    state['release_attempt']['traffic_parent_sha256'] = (prior.get('traffic_parent_sha256') if prior.get('stage') in ('uploading_bundle', 'admission', 'publishing') and prior.get('outcome') != 'complete' else prior.get('bundle_sha256'))
            state.setdefault('release_attempt',{}).update(update)
            state['release_attempt']['draft_id']=current
            persist(game,state)
        selected=state.get('draft') or {}
        expected=(selected.get('release_files') or {}).get('bundle_sha256') if selected.get('id')==current else None
        if runtime_sha and expected and runtime_sha!=expected:
            raise ValueError('Runtime-tested bundle differs from the reviewed release files')
        submission_id, fault = upload(client, game, agent_id, record["strategy"], record.get("code"),
                on_progress=progress,expected_sha=runtime_sha or expected,resume=resume,
                quota_limit=getattr(cfg, 'max_uploads', None),
                **({'archive':archive} if archive is not None else {}),
                **({'study':study} if game=='fps' and study is not None else {}))
    except AgxError as exc:
        if (state.get('release_attempt') or {}).get('stage')=='publishing':
            state['release_attempt'].update(error=str(exc),http_status=exc.status)
            persist(game,state)
        if exc.status in (None,429,500,502,503,504) and (state.get('release_attempt') or {}).get('stage') in ('uploading_bundle','admission','publishing'):
            raise
        log(f"{game} {slot}: upload failed: {exc}")
        return False
    if not submission_id:
        state.setdefault("faults", []).append({"slot": slot, "fault": fault, "name": record["strategy"]["name"]})
        state["faults"] = state["faults"][-8:]
        record["reject_count"] = record.get("reject_count", 0) + 1
        record["blocked_hash"] = current
        log(f"{game} {slot}: admission rejected ({fault})")
        if game!='fps' and regenerate_on_rejection and slot == "B" and record["reject_count"] <= 2:
            mode = state.get("plan_mode") or "loss"
            focus = state["B"].get("last") or state["A"].get("last") or {}
            record["strategy"] = propose(
                cfg,
                game,
                state["A"]["strategy"],
                evidence(state, mode, focus, client=client) + f"\nRejected: {fault}",
                mode,
            )
            save_state(game, state)
            return ensure_live(cfg, game, state, client, slot, shared)
        return False
    record["live_hash"] = digest(record["strategy"], record.get("code"))
    if game!='fps' and slot == "A" and record.get("code"):
        (runtime_dir(game) / "agent.py").write_text(record["code"])
    record["active_from"] = active_from
    record["submission_id"] = submission_id
    if game=='fps' and archive is not None and release_id is None:
        state['release_attempt']['outcome']='complete'
        series.admitted(state, {**record, 'id':current})
    record["reject_count"] = 0
    record["blocked_hash"] = None
    if game=='racing':record['rsi_pending']=False
    if shared:
        state["A"]["agent_id"] = agent_id
        state["B"]["agent_id"] = agent_id
    log(f"{game} {slot}: live '{record['strategy']['name']}' from {record['active_from']}")
    persist(game, state)
    return True


def ensure_agent(client: Agx, game: str, state: dict, slot: str, shared: bool) -> str:
    existing = state["A"].get("agent_id") if shared else state[slot].get("agent_id")
    if existing:
        state[slot]["agent_id"] = existing
        return existing
    agent_id = create_agent(client, game)
    state[slot]["agent_id"] = agent_id
    if shared:
        state["A"]["agent_id"] = agent_id
        state["B"]["agent_id"] = agent_id
    register(client, game, agent_id)
    return agent_id


def create_agent(client: Agx, game: str) -> str:
    _status, _headers, body = client.post_json(
        "/api/v1/python-submissions/agents",
        {"game_id": GAMES[game]["game_id"]},
        idempotency=new_key(),
    )
    data = loads(body)
    agent_id = data.get("agent_id") or data.get("id") or (data.get("agent") or {}).get("id")
    if not agent_id:
        raise AgxError(f"create agent returned no id: {json.dumps(data)[:300]}")
    return str(agent_id)


def register(client: Agx, game: str, agent_id: str) -> None:
    path = f"/api/v1/python-submissions/competitions/{GAMES[game]['competition_id']}/registration"
    try:
        client.post_json(path, {"agent_id": agent_id}, idempotency=new_key())
    except AgxError as exc:
        if exc.status in (409,):
            return
        if exc.status in (401, 403):
            log(f"{game}: this API key cannot register. Open the competition in the browser and click 报名 once.")
            return
        raise


def _fps_activation_matches(response, submission_id, agent_id, version_id):
    return (isinstance(response, dict) and bool(response.get('version_id')) and
            response.get('version_id') == version_id and response.get('submission_id') == submission_id
            and response.get('agent_id') == agent_id)


@upload_control.publication_cycle()
def upload(client: Agx, game: str, agent_id: str, strategy: dict, code: str | None = None, *, on_progress=None, expected_sha=None, resume=None, archive=None, quota_limit=None, study=None) -> tuple[str | None, str]:
    expected_protected = study.identity['protected_sha256'] if study is not None else None
    version_label = study.identity['reference'].get('agx_version_id') if study is not None else None
    if archive is not None and game == 'fps':
        from coach import fps_plan
        if not expected_sha or not isinstance(code, str):
            raise ValueError('FPS upload requires the verified source and reviewed bundle SHA-256')
        identity = fps_plan.verify(archive, book=strategy, digest=expected_sha, study=study)
        if hashlib.sha256(code.encode()).hexdigest() != identity['source_sha256']:
            raise ValueError('FPS upload source differs from the verified plan ZIP')
        fps_plan.require_protected_runtime(agent_id, identity, expected=expected_protected, version_label=version_label)
    if archive is not None and game == 'racing' and not expected_sha:
        raise ValueError('Racing upload requires the reviewed bundle SHA-256')
    blob = archive if archive is not None else build(game, strategy, code)
    bundle_hash=hashlib.sha256(blob).hexdigest()
    if expected_sha and expected_sha!=bundle_hash:
        raise ValueError('Submission bytes differ from the reviewed release files; prepare this draft again')
    resume=resume or {}
    if resume and (resume.get('bundle_sha256')!=bundle_hash or resume.get('agent_id')!=agent_id or not resume.get('idempotency_key')):
        raise ValueError('Cannot resume the saved release with different bundle bytes or agent identity.')
    idem = resume.get('idempotency_key') or new_key()
    publish_key=resume.get('publish_idempotency_key') or new_key()
    submission_id=resume.get('submission_id')
    if not resume:
        limit = load_service().max_uploads if quota_limit is None else quota_limit
        if note_upload(client.api_key, limit=limit) is False:
            return None, 'Daily upload quota exhausted before the bundle request'
    if on_progress:on_progress({'stage':'uploading_bundle','agent_id':agent_id,'idempotency_key':idem,
        'publish_idempotency_key':publish_key,'submission_id':submission_id,
        'bundle_sha256':bundle_hash,'started_at':resume.get('started_at') or datetime.now(timezone.utc).isoformat()})
    state_name, fault = '', ''
    if not submission_id:
        _status, _headers, body = client.post_zip(
            f"/api/v1/python-submissions/agents/{agent_id}/bundles", blob, idem)
        data = loads(body)
        remote_hash = data.get('bundle_sha256')
        if archive is not None and remote_hash and remote_hash != bundle_hash:
            return None, 'AGX reports a different uploaded bundle SHA-256'
        submission_id = find_id(data)
        state_name, fault = admission_of(data)
    elif resume.get('admission_passed'):
        state_name='passed'
    if on_progress:on_progress({'stage':'admission','submission_id':submission_id})
    if state_name not in ("passed", "failed", "rejected") and submission_id:
        state_name, fault = poll_admission(client, submission_id)
        if state_name not in ("passed","failed","rejected"):
            raise AgxError(fault or 'AGX admission has not completed.')
    if state_name != "passed" or not submission_id:
        return None, fault or state_name or "admission did not pass"
    admitted_identity = {}
    if archive is not None and game == 'fps':
        from coach import fps_plan
        _, _, body = client.get(f"/api/v1/python-submissions/bundles/{submission_id}")
        admitted = loads(body)
        contract = identity['reference']['agx_contract_id']
        if (admitted.get('id') != submission_id or admitted.get('agent_id') != agent_id or
                admitted.get('bundle_sha256') != bundle_hash or admitted.get('contract_id') != contract or
                not admitted.get('version_id') or admission_of(admitted)[0] != 'passed'):
            return None, 'AGX admission does not identify the reviewed FPS bundle and contract'
        admitted_identity = {'admitted_version_id': admitted['version_id'], 'remote_bundle_sha256': bundle_hash}
        fps_plan.require_protected_runtime(agent_id, identity, expected=expected_protected, version_label=version_label)
    elif archive is not None and game == 'racing':
        _, _, body = client.get(f"/api/v1/python-submissions/bundles/{submission_id}")
        admitted = loads(body)
        if (admitted.get('id') != submission_id or admitted.get('agent_id') != agent_id
                or admitted.get('bundle_sha256') != bundle_hash
                or not admitted.get('version_id') or admission_of(admitted)[0] != 'passed'):
            return None, 'AGX admission did not identify the reviewed Racing ZIP'
        admitted_identity = {'admitted_version_id': admitted['version_id'], 'remote_bundle_sha256': bundle_hash}
    if on_progress:on_progress({'stage':'publishing','publish_idempotency_key':publish_key,
                               'admission_passed':True, **admitted_identity})
    if archive is not None and game == 'fps':
        # The progress callback can wait on current round authority.
        fps_plan.require_protected_runtime(agent_id, identity, expected=expected_protected, version_label=version_label)
    result=client.post_json(
        f"/api/v1/python-submissions/competitions/{GAMES[game]['competition_id']}/versions",
        {"submission_id": submission_id, "auto_match": True},
        idempotency=publish_key,
    )
    activation = loads(result[2])
    if archive is not None and not _fps_activation_matches(
            activation, submission_id, agent_id, admitted_identity['admitted_version_id']):
        raise AgxError(f'AGX did not confirm the selected {game} agent and submission version')
    if on_progress:on_progress({'stage':'published','confirmed_at':datetime.now(timezone.utc).isoformat(),
        'activation_response':activation})
    return submission_id, ""


def poll_admission(client: Agx, submission_id: str) -> tuple[str, str]:
    for _ in range(30):
        _status, headers, body = client.get(f"/api/v1/python-submissions/bundles/{submission_id}")
        data = loads(body)
        state_name, fault = admission_of(data)
        if state_name in ("passed", "failed", "rejected"):
            return state_name, fault
        time.sleep(_retry_header(headers))
    return "running", "admission still running"


def fresh_match(client: Agx, game: str, record: dict, state=None, *, include_before_activation=False):
    rows, rnd = my_matches(client, GAMES[game]["competition_id"], GAMES[game]["game_id"])
    if game == 'racing':
        from coach import racing_winner_ghosts
        try:
            racing_winner_ghosts.collect_new_results(client, STATE, rows)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            log(f'Racing ghost collection will retry: {exc}')
    # Count every returned match, including rounds missed between polls or before a new upload.
    # Secondary accounts retain independent results; the board reports the primary account.
    if state is not None and state.get('outcome_account') in (None, _ident(client.api_key)):
        summaries = [summarize(game,row) for row in rows if outcomes.eligible(row)]
        by_match = {row['match_id']: row for row in summaries}
        for slot in ('A', 'B'):
            focus = (state.get(slot) or {}).get('last') or {}
            observed = by_match.get(focus.get('match_id')) or {}
            if type(focus.get('seat')) is int and focus['seat'] == observed.get('seat'):
                focus.update({key: observed[key] for key in ('account_id', 'agent_id') if observed.get(key)})
        known = {row['match_id'] for row in state.get('match_outcomes', [])
                 if (row.get('played_package') or {}).get('account_id')}
        known.update(state.get('played_evidence_pending') or [])
        pending = [row['match_id'] for row in summaries
                   if row.get('match_id') and row['match_id'] not in known and type(row.get('seat')) is int]
        if pending:
            state.setdefault('played_evidence_pending', []).extend(pending)
        if outcomes.sync(state,game,summaries): save_state(game,state)
    seen = set(record.get("seen") or [])
    active = outcomes._time({'created_at':record.get('active_from')})
    last=record.get('last') or {}
    newest=(outcomes._time(last),str(last.get('match_id') or ''))
    chosen = None
    for match in rows:
        identity = str(match.get("id") or "")
        created = str(match.get("created_at") or "")
        if not identity or identity in seen or not created:
            continue
        stamp=outcomes._time(match)
        if (stamp<active and not include_before_activation) or (stamp,identity)<=newest:
            continue
        if match.get("status") not in ("succeeded", "failed"):
            continue
        newest=(stamp,identity)
        chosen=match
    return chosen, rnd


def my_matches(client: Agx, competition_id: str, game_id: str):
    # An account key plus competition_id returns 404 on this host. Filter by game, then by competition.
    _status, _headers, body = client.get(
        "/api/v1/matches",
        {"game_id": game_id, "limit": 100},
    )
    rows = [
        row for row in (loads(body).get("items") or [])
        if row.get("competition_id") in (None, competition_id)
    ]
    try:
        _job_status, _job_headers, job_body = client.get(
            "/api/v1/jobs",
            {"mine": "true", "game_id": game_id, "limit": 20},
        )
        rows.extend(
            row for row in (loads(job_body).get("items") or [])
            if row.get("competition_id") in (None, competition_id)
        )
    except AgxError:
        pass
    rnd = round_payload(client, competition_id)
    current = rnd.get("round_match")
    if isinstance(current, dict):
        current = dict(current)
        current["_caller_match"] = True
        rows.append(current)
    owned = []
    seen = set()
    key = getattr(client, 'api_key', None)
    account = monitor_accounts.account_id(key) if isinstance(key, str) and key else None
    for row in rows:
        identity = str(row.get("id") or "")
        if identity and identity in seen:
            continue
        participants = [
            p for p in (row.get("participants") or [])
            if p.get("is_mine") or p.get("mine")
        ]
        caller = bool(row.get("_caller_match") or row.get("is_mine") or row.get("mine"))
        if not participants and not caller:
            continue
        seen.add(identity)
        copied = dict(row)
        copied['_account_id'] = account
        if len(participants) == 1:
            copied["_seat"] = participants[0].get("seat")
            copied["_team"] = participants[0].get("team")
            copied['_agent_id'] = participants[0].get('agent_id')
        elif not participants or caller:
            copied["_seat"] = row.get("seat")
            copied["_team"] = row.get("team")
            copied['_agent_id'] = row.get('agent_id')
        owned.append(copied)
    return owned, rnd


def remember(record: dict, match: dict, game: str) -> None:
    record["last"] = summarize(game, match)
    record.setdefault("seen", []).append(match.get("id"))
    record["seen"] = record["seen"][-40:]


def _field_rows(match: dict) -> list[dict]:
    result = match.get("result") or {}
    ranks = result.get("ranks") or []
    scores = result.get("scores") or []
    rows = []
    for person in match.get("participants") or []:
        seat = person.get("seat")
        if not isinstance(seat, int):
            continue
        rows.append({
            "name": person.get("display_name"),
            "seat": seat,
            "team": person.get("team"),
            "rank": ranks[seat] if seat < len(ranks) else None,
            "score": scores[seat] if seat < len(scores) else None,
        })
    return rows


def _slim(row: dict) -> dict:
    return {"name": row.get("name"), "rank": row.get("rank"), "score": row.get("score")}


def _ahead_behind(game: str, rows: list[dict], seat, team) -> tuple[list[dict], list[dict]]:
    me = next((row for row in rows if row["seat"] == seat), None)
    if me is None:
        return [], []
    others = [row for row in rows if row["seat"] != seat]
    if game == "racing" and me.get("rank") is not None:
        ahead = sorted((row for row in others if row.get("rank") is not None and row["rank"] < me["rank"]), key=lambda row: row["rank"])
        behind = sorted((row for row in others if row.get("rank") is not None and row["rank"] > me["rank"]), key=lambda row: row["rank"])
        return [_slim(row) for row in ahead], [_slim(row) for row in behind[:3]]
    my_score = me.get("score")
    if my_score is None:
        return [_slim(row) for row in others[:3]], []
    ahead = sorted((row for row in others if (row.get("score") or 0) > my_score), key=lambda row: row["score"], reverse=True)
    worse = [row for row in others if (row.get("score") or 0) < my_score]
    if worse:
        behind = sorted(worse, key=lambda row: row["score"], reverse=True)
    else:
        opponents = [row for row in others if row.get("team") != team]
        behind = opponents or others
    return [_slim(row) for row in ahead], [_slim(row) for row in behind[:3]]


def summarize(game: str, match: dict) -> dict:
    result = match.get("result") or {}
    ranks = result.get("ranks") or []
    scores = result.get("scores") or []
    wins = result.get("round_wins") or []
    seat = match.get("_seat")
    team = match.get("_team")
    rank = ranks[seat] if isinstance(seat, int) and seat < len(ranks) else None
    seat_score = scores[seat] if isinstance(seat, int) and seat < len(scores) else None
    team_rounds = wins[team] if isinstance(team, int) and team < len(wins) else None
    ahead, behind = _ahead_behind(game, _field_rows(match), seat, team)
    if match.get("status") == "failed":
        rank = 99 if rank is None else rank
        seat_score = -1
    return {
        "match_id": match.get("id"),
        "status": match.get("status"),
        "created_at": match.get("created_at"),
        "finished_at": match.get("finished_at"),
        "seat": seat,
        "team": team,
        "rank": rank,
        "seat_score": seat_score,
        "team_rounds": team_rounds,
        "round_wins": wins,
        "ahead": ahead,
        "behind": behind,
        "error": match.get("error"),
        "game": game,
        **{field: match['_' + field] for field in ('account_id', 'agent_id') if match.get('_' + field)},
    }


def we_won(game: str, summary: dict | None) -> bool:
    if not summary or summary.get("status") == "failed":
        return False
    if game == "racing":
        return _finish_place(summary) == 1
    score = summary.get("seat_score")
    return score is not None and float(score) >= 1


def leaderboard(client: Agx, competition_id: str) -> dict:
    _status, _headers, body = client.get(
        f"/api/v1/competitions/{competition_id}/leaderboard",
        {"limit": "100"},
    )
    data = loads(body)
    return data if isinstance(data, dict) else {}


def _board_row(item: dict) -> dict:
    return {
        "name": item.get("display_name"),
        "rank": item.get("rank"),
        "rating": item.get("rating"),
        "win_rate_percent": item.get("win_rate_percent"),
    }


def field_snapshot(client: Agx, game: str) -> dict:
    data = leaderboard(client, GAMES[game]["competition_id"])
    items = [item for item in (data.get("items") or []) if isinstance(item.get("rank"), int)]
    items.sort(key=lambda item: item["rank"])
    mine = next((item for item in items if item.get("is_mine")), None)
    mine_rank = mine.get("rank") if mine else None
    ahead = [item for item in items if mine_rank is not None and item["rank"] < mine_rank][-3:]
    return {
        "at": datetime.now(timezone.utc).isoformat(),
        "field_size": data.get("total") or len(items),
        "ours": _board_row(mine) if mine else None,
        "own_rank_observation": "observed" if mine else "missing_from_returned_page",
        "top": [_board_row(item) for item in items[:5]],
        "immediately_ahead": [_board_row(item) for item in ahead],
        "latest_public_result": latest_public_result(client, game),
    }


def latest_public_result(client: Agx, game: str) -> dict | None:
    _status, _headers, body = client.get(
        "/api/v1/matches",
        {"game_id": GAMES[game]["game_id"], "limit": 5},
    )
    rows = loads(body).get("items") or []
    match = next((row for row in rows if row.get("status") == "succeeded"), None)
    if not match:
        return None
    result = match.get("result") or {}
    ranks = result.get("ranks") or []
    scores = result.get("scores") or []
    order = []
    for person in match.get("participants") or []:
        seat = person.get("seat")
        if not isinstance(seat, int):
            continue
        order.append({
            "name": person.get("display_name"),
            "rank": ranks[seat] if seat < len(ranks) else None,
            "score": scores[seat] if seat < len(scores) else None,
        })
    order.sort(key=lambda row: (row["rank"] is None, row["rank"] if row["rank"] is not None else 99))
    return {
        "match_id": match.get("id"),
        "created_at": match.get("created_at"),
        "winner": result.get("winner"),
        "order": order[:10],
    }


def standings_behind(client: Agx, competition_id: str) -> list[dict]:
    items = leaderboard(client, competition_id).get("items") or []
    mine = next((item for item in items if item.get("is_mine")), None)
    if not mine or not isinstance(mine.get("rank"), int):
        return []
    rank = mine["rank"]
    behind = [item for item in items if isinstance(item.get("rank"), int) and item["rank"] > rank]
    behind.sort(key=lambda item: item["rank"])
    return [
        {"name": item.get("display_name"), "rank": item.get("rank"), "rating": item.get("rating")}
        for item in behind[:3]
    ]


def attach_standings(client: Agx, game: str, summary: dict) -> None:
    if not isinstance(summary, dict):
        return
    summary['training'] = training.read(client, game, summary, background=True)
    from coach import fps_match_data, racing_match_data
    collector=fps_match_data if game=='fps' else racing_match_data
    summary['public_analysis'] = collector.read(client,summary,background=True)
    try:
        summary["standings_behind"] = standings_behind(client, GAMES[game]["competition_id"])
    except AgxError:
        summary["standings_behind"] = []
    cached = summary.get("recording") or {}
    stale = cached.get("schema") != recording.schema_for(game)
    if summary.get("status") == "succeeded" and (summary.get("recording") is None or stale):
        summary["recording"] = recording.read(
            client, game, summary.get("match_id"), summary.get("seat"), summary.get("team")
        )
        if summary["recording"]:
            log(f"{game}: read the public recording for {summary.get('match_id')}")


def fps_records(state: dict) -> list:
    """Each measured shooter book and its best team score."""
    found = []

    def add(plan, result):
        score = fps_score(result)
        if plan and score:
            found.append((plan, score))

    for row in state.get("history") or []:
        for slot in ("a", "b"):
            add(row.get(f"{slot}_plan"), row.get(slot))
    for slot in ("A", "B"):
        add(fps_snapshot(state[slot].get("strategy")), state[slot].get("last"))
    return found


def tried_stops(state: dict) -> dict:
    """Only actual dry stop executions can measure a stop experiment."""
    found = {}
    for path in monitor_accounts.logs(STATE, "racing").glob("*.json"):
        try:
            row = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        result = row.get("result") or {}
        facts = (result.get("recording") or {}).get("facts") or {}
        if facts.get("wet_race") is not False or not facts.get("pit_stops"):
            continue
        kind = stop_kind(row.get("played_strategy"))
        place = facts.get("finish_position")
        if kind and isinstance(place, int):
            found[kind] = min(found.get(kind, 99), place - 1)
    return found


def played_for_result(state: dict, focus: dict | None) -> dict:
    focus = focus or {}
    mid = focus.get("match_id")
    trace=focus.get('training') or {}
    game=trace.get('game')
    if game in ('fps','racing'):
        verified=series.played_book(state,game,focus)
        if verified:return verified
    for game in ("racing", "fps"):
        path = monitor_accounts.logs(STATE, game) / f"{mid}.json"
        if path.is_file():
            try:
                played=json.loads(path.read_text()).get("played_strategy")
                if played:return played
            except (OSError, ValueError):
                pass
    remembered = state.get("_played_focus") or {}
    if mid and remembered.get("match_id") == mid:
        return remembered.get("strategy") or {}
    for slot in ("B", "A"):
        if mid and (state[slot].get("last") or {}).get("match_id") == mid:
            if outcomes._time(focus)<outcomes._time({'created_at':state[slot].get('active_from')}):
                return {}  # A future publication is not the version that played this match.
            return _copy(state[slot].get("strategy") or {})
    return {} if mid else _copy(state["A"].get("strategy") or {})


def situation_text(game: str, focus: dict, played: dict | None) -> str:
    """State only what this result can support. The model was inventing the rest."""
    played = played or {}
    rec = focus.get("recording") or {}
    if game == "racing":
        rank = focus.get("rank")
        place = _finish_place(focus)
        stop = (played.get("stops") or [{}])[0]
        lines = [
            "Situation:",
            f"Recorded classification place {place}; rank-array rank {rank}. Eligible retirees retain their lap-based rank; finishing and classification are separate.",
            "Exact book that raced: " + json.dumps(played, ensure_ascii=False),
            (
                f"Strategy that raced: start {played.get('start_compound')}, "
                f"lap {stop.get('lap')} for {stop.get('compound')}."
            ),
        ]
        if rec.get("text"):
            from coach import racing_rules
            lines.append(recording._racing_text(racing_rules.facts_for(focus)))
            recorded = (rec.get("facts") or {}).get("finish_position")
            if isinstance(recorded, int) and isinstance(rank, int) and recorded != rank + 1:
                lines.append(
                    f"The match ranks array says place {place}. The recording says place {recorded}. "
                    "Use the recording."
                )
        else:
            lines.append("No recording is available for this match. No lap times and no gaps were returned.")
            lines.append("That finish order does not say whether the stop was early or late.")
        return "\n".join(lines)
    wins = focus.get("round_wins") or []
    setup = played.get("ct_setup")
    defense = {
        "retake": "On defense this seat pushes the expected site and shoots the first enemy it sees.",
        "stack_expect": "On defense this seat walks to the expected site and holds.",
        "mid": "On defense this seat walks toward mid when the map has that landmark.",
    }.get(setup, "Defense setup is unset.")
    lines = [
        "Situation:",
        (
            f"Team rounds {wins}. Seat score {focus.get('seat_score')}. "
            f"Rank {focus.get('rank')}."
        ),
    ]
    if rec.get("text"):
        lines.append(rec["text"])
    else:
        lines.append("No recording is available for this match. The score is the team result only.")
    lines += [
        (
            f"Strategy that played: attack site {played.get('default_site')}, "
            f"buy {played.get('buy_style')}, plant delay {played.get('execute_live_seconds')}s, "
            f"defense {setup}."
        ),
        defense,
        "A visible enemy within 25m also makes this seat stop before it shoots.",
        "Freeze is 6s, live is 115s, and the first 25s of live are still the buy window.",
    ]
    return "\n".join(lines)


def match_series(game: str, focus=None, played=None) -> str:
    """Every finished match on one line, oldest first. This is the reflection input."""
    folder = monitor_accounts.logs(STATE, game)
    if not folder.exists():
        return ""
    rows = []
    seen = set()
    data_rows = []
    for path in folder.glob("*.json"):
        try:
            data_rows.append(json.loads(path.read_text()))
        except (OSError, json.JSONDecodeError):
            continue
    if focus and focus.get("match_id"):
        data_rows = [d for d in data_rows if (d.get("result") or {}).get("match_id") != focus["match_id"]]
        data_rows.append({"result": focus, "played_strategy": played or {}})
    for data in data_rows:
        result = data.get("result") or {}
        identity = result.get("match_id") or str(id(data))
        if identity in seen:
            continue
        seen.add(identity)
        played = data.get("played_strategy") or {}
        facts = ((result.get("recording") or {}).get("facts") or {})
        created = result.get("created_at") or ""
        when = created
        if created:
            try:
                when = datetime.fromisoformat(created).astimezone().strftime("%m-%d %H:%M")
            except ValueError:
                when = created[:16]
        if game == "racing":
            from coach import racing_rules
            facts=racing_rules.facts_for(result)
            place = facts.get("finish_position")
            if place is None and facts.get("finished") is not False and isinstance(result.get("rank"), int) and result["rank"] < 90:
                place = result["rank"] + 1
            gap = facts.get("gap_to_winner_s")
            qual = facts.get("qualifying_s")
            rows.append((created, (
                f"{when} id {str(identity)[:8]} track {facts.get('track_id', 'unknown')} {played.get('name')} place {place} "
                f"finished {facts.get('finished', facts.get('finish_position') is not None)} "
                f"classified {facts.get('classified')} status {facts.get('race_status')} laps {facts.get('completed_laps')} required {facts.get('classification_required_laps')} "
                f"retirements {json.dumps(facts.get('retirements') or [])} "
                f"gap {None if gap is None else round(gap, 1)}s "
                f"qual {None if qual is None else round(qual, 1)}s "
                f"start {facts.get('weather_start')} wet {facts.get('wet_race')} peak {facts.get('max_track_wetness')} "
                f"kv {played.get('kv')} ld_min {played.get('ld_min')} "
                f"preview {played.get('preview')} margin {played.get('race_margin')} "
                f"fuel {played.get('fuel_load_kg')} ballast {played.get('ballast_kg')} "
                f"wings {played.get('front_wing')}/{played.get('rear_wing')} "
                f"stops {len(facts['pit_stops']) if 'pit_stops' in facts else 'unknown'}"
            )))
        else:
            reasons = facts.get("round_end_reasons") or {}
            reason_text = ", ".join(f"{count} {name}" for name, count in sorted(reasons.items())) or "no recording"
            weapons = ",".join(facts.get("our_weapons") or []) or "none"
            rows.append((created, (
                f"{when} {played.get('name')} buy {played.get('buy_style')} site {played.get('default_site')} "
                f"K {facts.get('our_kills')} D {facts.get('our_deaths')} "
                f"shots {facts.get('our_shots')} hits {facts.get('our_hits')} "
                f"weapons {weapons} plants {facts.get('our_plants')} "
                f"reasons {reason_text} rounds {result.get('round_wins')} score {result.get('seat_score')}"
            )))
    rows.sort(key=lambda item: item[0])
    if not rows:
        return ""
    lines = [
        "Series: every finished match, oldest first. Compare these rows before using the latest one.",
    ]
    if game == "racing":
        lines.append("Compare only matched tracks/conditions; car fields and controller fields are both live levers. Place alone does not identify a cause.")
    else:
        lines.append("A team score of 1 can hide a seat that did not play. Deaths, weapons and plants are the measured result.")
    lines.extend(text for _created, text in rows[-36:])
    return "\n".join(lines)


def evidence(state: dict, mode: str, focus: dict | None, counter=None, client=None) -> str:
    focus = focus or {}
    plan = state["B"].get("strategy") or {}
    played = played_for_result(state, focus)
    if mode == "init":
        return "\n".join([
            "Outcome: initial checkpoint. Our own match has not finished.",
            "A leaderboard rating is not a description of how those players play.",
            "Field: " + json.dumps(focus, ensure_ascii=False),
            "Previous Plan B: " + json.dumps({"name": plan.get("name"), "thesis": plan.get("thesis")}, ensure_ascii=False),
        ])
    game = "racing" if played.get("stops") else "fps"
    if game=='fps':
        if client:
            try:fps_reference.refresh(client,GAMES['fps']['competition_id'])
            except (AgxError,OSError,ValueError) as exc:log(f'fps: public reference unavailable; using cached research ({type(exc).__name__})')
        return fps_workflow.evidence(state,focus,played)
    from coach import racing_prompt
    return racing_prompt.evidence(state,focus,STATE)


def _measured_results(state: dict) -> list[dict]:
    """Finished matches in time order, one row per match."""
    rows = []
    for entry in state.get("history") or []:
        for slot in ("a", "b"):
            result = entry.get(slot)
            if isinstance(result, dict) and result.get("match_id"):
                rows.append(result)
    rows.sort(key=lambda result: result.get("created_at") or "")
    unique = []
    seen = set()
    for result in rows:
        identity = result["match_id"]
        if identity in seen:
            continue
        seen.add(identity)
        unique.append(result)
    return unique


def _finish_place(result: dict):
    """Recording position when it exists. Lower is better."""
    from coach import racing_rules
    facts = racing_rules.facts_for(result)
    if type(facts.get('final_position')) is int:return facts['final_position']
    position = facts.get("finish_position")
    if facts.get("finished") is False:
        return None
    if isinstance(position, int):
        return position
    rank = result.get("rank")
    if isinstance(rank, int) and rank < 90:
        return rank + 1
    return None


def combat_fault(focus: dict | None) -> str:
    """A measured combat defect the strategy book cannot fix, so the code must change."""
    facts = ((focus or {}).get("recording") or {}).get("facts") or {}
    if not facts:
        return ""
    faults = []
    shots, hits = facts.get("our_shots") or 0, facts.get("our_hits") or 0
    if shots and not hits:
        faults.append(
            f"This seat fired {shots} shots and landed 0 hits, using only "
            f"{', '.join(facts.get('our_weapons') or []) or 'no weapon'}. "
            "The local gate's aim check passed, so the gate does not reproduce the real engine. "
            "Compare visible target range, weapon readiness, alignment and fire timing before choosing a cause."
        )
    if not shots and (facts.get("our_deaths") or 0) >= 5:
        faults.append(
            f"This seat fired 0 shots and died {facts.get('our_deaths')} times. Inspect visible targets, "
            "range cutoffs, weapon readiness and blocked movement; zero shots alone does not identify the cause."
        )
    trace=(focus or {}).get('training') or {};counts=trace.get('counts') or {}
    if facts.get("attack_rounds") and not facts.get("our_plants") and trace.get('status')=='verified' and counts.get('carrier_calls',0)>0:
        faults.append(
            f"This seat attacked {facts['attack_rounds']} rounds and planted 0 times; the own-seat trace "
            f"contains {counts['carrier_calls']} carrier decisions. Check site proximity, time remaining, "
            "threats and use=plant opportunities before attributing this to routing. Field plants include opponents."
        )
    weapons = {weapon for weapon in (facts.get("our_weapons") or []) if weapon}
    shots = facts.get("our_shots") or 0
    if shots and weapons and weapons <= {"pistol", "usp"}:
        faults.append(
            f"Every one of the {shots} shots was a pistol ({', '.join(sorted(weapons))}). "
            "Inspect available cash, purchase receipts and active-slot selection before attributing this to a failed rifle buy."
        )
    deaths = facts.get("our_deaths") or 0
    rounds = facts.get("rounds") or 0
    if rounds and deaths >= 10:
        faults.append(
            f"This seat died {deaths} times in {rounds} rounds. Review per-round engagement and objective opportunities; "
            "deaths alone do not identify aiming, buying or navigation as the cause."
        )
    if not faults:
        return ""
    return (
        "Coach guidance: investigate these measured contribution signals. "
        + " ".join(faults)
        + " A team win does not excuse it. Rewrite agent.py and keep the book unless a book value "
        "is the measured cause."
    )


def body_block_fault(state: dict) -> str:
    """Describe trace-backed immobilization without inventing its collision cause."""
    focus=state.get('_candidate_focus') or (state.get('A') or {}).get('last') or {}
    trace=focus.get('training') or {}
    episodes=((trace.get('behavior') or {}).get('opportunities') or {}).get('blocked_responses',0)
    if trace.get('status')=='verified' and episodes:
        return (f'Coach guidance: own-seat inputs contain {episodes} immobilization episodes with commanded movement, '
                'unchanged position and no visible threat. Inspect waypoint elevation, graph traversal and recovery. '
                'These observations do not distinguish geometry collision from teammate obstruction.')
    return ''


def stall_guide(game: str, state: dict) -> str:
    """Tell oMLX the last change failed. Empty when the results improved."""
    results = _measured_results(state)
    if game == "racing":
        places = [(result, _finish_place(result)) for result in results]
        places = [(result, place) for result, place in places if place is not None]
        if len(places) < 2:
            return ""
        previous, latest = places[-2][1], places[-1][1]
        if latest < previous:
            return ""
        change = "stayed the same" if latest == previous else "got worse"
        return (
            "Coach guidance: no improvement. "
            f"The previous finish was place {previous} and this finish is place {latest} ({change}). "
            "These places alone do not identify a cause; track, field and weather may differ. "
            "Read the coverage ledger and compare live car fields as well as controller gains. "
            "Read actual stop events; do not assume every wet race has no stops. "
            "Change one informative lever as a hypothesis, not a claimed isolated cause."
        )
    if len(results) < 2:
        return ""
    if we_won("fps", results[-1]) or we_won("fps", results[-2]):
        return ""
    return (
        "Coach guidance: two matches in a row were losses. They may have used the same uploaded version. "
        "Compare source/version provenance and this seat's opportunities; team outcomes alone do not establish "
        "that a local revision failed. Use paired response checks to choose one measured behavior change."
    )


def choose(game: str, left: dict, right: dict) -> str:
    """Return the slot letter that scored better. A tie stays with A."""
    if not right:
        return "A"
    if not left:
        return "B"
    if game == "racing":
        left_rank = _finish_place(left)
        right_rank = _finish_place(right)
        if right_rank is None:
            return "A"
        if left_rank is None:
            return "B"
        return "B" if right_rank < left_rank else "A"
    def fps_key(item):
        score = item.get("seat_score")
        rounds = item.get("team_rounds")
        facts = (item.get("recording") or {}).get("facts") or {}
        healthy = 0 if combat_fault(item) else 1
        n = max(1, facts.get("rounds") or 1)
        return (healthy, score if score is not None else -1, rounds if rounds is not None else -1,
                (facts.get("our_kills") or 0) / n, (facts.get("our_hits") or 0) / n,
                -(facts.get("our_deaths") or 0) / n)
    return "B" if fps_key(right) > fps_key(left) else "A"


def sampling_for(cfg: Config, state: dict, mode: str, kind: str) -> dict:
    """Explore harder after a loss, consolidate after a win.

    Code stays cool: a hot agent.py fails the gate on syntax rather than on strategy.
    """
    streak = int(state.get("loss_streak") or 0)
    if kind == "code":
        temp = cfg.omlx_temp + 0.10 * streak
        cap = 0.6
    elif mode == "win":
        temp = cfg.omlx_temp - 0.10
        cap = 1.0
    elif mode == "pace":
        temp = cfg.omlx_temp
        cap = 1.0
    else:
        temp = cfg.omlx_temp + 0.25 + 0.15 * streak
        cap = 1.0
    temp = round(max(0.1, min(cap, temp)), 2)
    top_k = cfg.omlx_top_k if temp < 0.7 else max(cfg.omlx_top_k, 40)
    return {"temperature": temp, "top_p": cfg.omlx_top_p, "top_k": top_k}


def _same_book(a: dict, b: dict) -> bool:
    """True when two books differ only in name/thesis: no functional lever changed."""
    def strip(d):
        return {k: v for k, v in (d or {}).items() if k not in ("name", "thesis")}
    return strip(a) == strip(b)


def effective_proposal(game: str, raw: dict, best: dict, live_code: str | None = None) -> dict:
    if game == "fps":
        reads = set(code_reads(live_code or runtime_code("fps")))
        raw = {k: v for k, v in raw.items() if k in reads | {"name", "thesis"}}
    candidate = clamp(game, raw, best)
    return candidate if game == "racing" else caused_change(game, candidate, best)


def proposal_problem(game: str, candidate: dict, best: dict) -> str:
    changed = {k for k in set(candidate) | set(best)
               if k not in ("name", "thesis") and candidate.get(k) != best.get(k)}
    if not changed:
        return "No functional change. Choose one actual live lever."
    if game == "racing" and len(changed) > 1 and not changed <= {"start_compound", "stops"}:
        return "Multiple independent fields changed: " + ", ".join(sorted(changed)) + ". Change ONE scalar field or the coupled tyre/stop schedule; keep the rest copied."
    return ""


def install_runnable_racing_plan(state, key, rationale):
    """Install once and return exactly the job whose implementation may run."""
    from coach import improvement_plan, racing_workflow
    plan = improvement_plan.install(state, 'racing', key, rationale)
    selected = improvement_plan.begin(state, key)
    if selected is None:
        raise racing_workflow.NoNewRacingExperiment(
            plan.get('reason') or 'No testable planned job.', 'waiting_evidence')
    return selected


def propose(cfg: Config, game: str, best: dict, text: str, mode: str = "loss", trace: dict | None = None,
            sampling: dict | None = None, live_code: str | None = None, exploration=None,
            proposal_state=None) -> dict:
    setup_evidence = text
    driver_context = None
    if game=='racing':live_code=live_code or runtime_code(game)
    if game == "racing" and proposal_state is not None:
        from coach import racing_cycle, racing_fundamentals, racing_prompt
        focus = proposal_state.get('_candidate_focus') or (proposal_state.get('A') or {}).get('last') or {}
        simulation = proposal_state.get('racing_sim_baseline') or {}
        played = proposal_state.get('_racing_played_parent') or {}
        if mode != 'init' and played and digest(best,live_code) != played['source_id']:
            raise fps_evaluation.EvidenceUnavailable('The proposal source differs from the verified played Racing archive.')
        if mode != 'init' and (ghost_task := simulation.get('ghost_task')):
            from coach import improvement_plan, racing_distance_edit
            from coach import racing_ghost_tasks
            task = racing_ghost_tasks.model_task(ghost_task)
            basis = proposal_state['_improvement_basis']
            if not improvement_plan.matching(proposal_state, basis):
                improvement_plan.install(proposal_state, game, basis, racing_ghost_tasks.diagnosis(ghost_task))
            improvement_plan.begin(proposal_state, basis)
            save_state(game, proposal_state)
            candidate, code, experiment, diagnosis = racing_distance_edit.propose(
                cfg, proposal_state, best, live_code, task, exploration or {}, sampling,
                selected_method=ghost_task['method'])
            if repeat := racing_workflow.repeat_problem(proposal_state,candidate,code):
                raise racing_workflow.NoNewRacingExperiment(repeat,'duplicate_functional')
            awareness.plan(game,diagnosis,focus,cfg.omlx_model,store=STATE/'awareness')
            if trace is not None:
                trace.update(driver_code=code,experiment=experiment,diagnosis=diagnosis,raw=candidate,
                             source='winner-ghost pace task')
            return candidate
        if mode != 'init' and (measured := simulation.get('distance_target')):
            from coach import improvement_plan, racing_distance_edit
            if played and measured.get('parent_id') != played['draft_id']:
                raise fps_evaluation.EvidenceUnavailable('The distance target needs fresh measurements from the exact played version.')
            candidate, code, experiment, diagnosis = racing_distance_edit.propose(
                cfg, proposal_state, best, live_code, measured, exploration or {}, sampling)
            if repeat := racing_workflow.repeat_problem(proposal_state,candidate,code):
                raise racing_workflow.NoNewRacingExperiment(repeat,'duplicate_functional')
            if basis := proposal_state.get('_improvement_basis'):
                improvement_plan.install(proposal_state,game,basis,diagnosis)
                improvement_plan.begin(proposal_state,basis)
                save_state(game,proposal_state)
            awareness.plan(game,diagnosis,focus,cfg.omlx_model,store=STATE/'awareness')
            if trace is not None:
                trace.update(driver_code=code,experiment=experiment,diagnosis=diagnosis,raw=candidate,
                             source='scoped distance edit')
            return candidate
        target = simulation.get('crossover_damage_target') or simulation.get('distance_target')
        if not target:
            text += '\nCURRENT RACE SKILL PRIORITY\n' + json.dumps(racing_fundamentals.brief(focus))
        live_code = live_code or runtime_code(game)
        memory = racing_workflow.attempt_memory(proposal_state, best, live_code)
        selection = racing_prompt.fields(memory['selected'], 'id', 'series_version', 'uploaded_id', 'baseline_changes')
        text += '\nRECENT RACING TESTS AND SELECTED DRAFT:\n' + racing_prompt.compact_json(racing_prompt.optional([
            ('selected', selection), ('open_trial',memory['pending_official_trial_id']),
            ('recent',memory['validated_session_experiments'][-3:]),
        ], 1_100))
        setup_evidence = text
        from coach import racing_driver
        driver_context = racing_driver.context(live_code, include_pace=not target)
    if game == 'racing' and mode != 'init':
        from coach import racing_prompt
        messages = racing_prompt.setup_messages(best,setup_evidence,exploration or {})
        planning_input = messages[-1]['content']
        if driver_context:
            planning_input += '\nAVAILABLE DRIVER METHODS AND RELEVANT SOURCE:\n'+racing_prompt.compact_json(driver_context)
        diagnosis_input = [{'role':'user','content':planning_input}]
    else:
        messages = plan_messages(game, best, text, mode, exploration=exploration)
        diagnosis_input = messages
    if mode != "init":
        from coach import improvement_plan
        managed = bool(game=='racing' and proposal_state is not None and proposal_state.get('_improvement_basis'))
        planned = None
        persistent=improvement_plan.matching(proposal_state,proposal_state['_improvement_basis']) if managed else None
        if persistent and persistent.get('status') != 'planning_retry':
            planned = improvement_plan.begin(proposal_state,proposal_state['_improvement_basis'])
            if planned is None:
                raise racing_workflow.NoNewRacingExperiment(
                    proposal_state['improvement_plan'].get('reason') or 'Planned work is complete.')
        pending=None
        if game=='racing' and planned is None:
            from coach import racing_driver
            pending=racing_driver.pending_artifact(live_code,best,(proposal_state or {}).get('_candidate_focus'))
        automatic = None
        if managed and planned is None:
            automatic=racing_workflow.planned_parkland_trial(proposal_state,
                proposal_state.get('_candidate_focus') or {},live_code,STATE)
        diagnosis = (json.dumps(planned,ensure_ascii=False) if planned is not None else
                     json.dumps(automatic,ensure_ascii=False) if automatic is not None else
                     json.dumps(pending['diagnosis'],ensure_ascii=False) if pending else diagnose(cfg, game, diagnosis_input, sampling, pit_witness_failures=(proposal_state or {}).get('racing_pit_witness_failures')))
        if trace is not None:trace['diagnosis']=json.loads(diagnosis)
        if game == "racing":
            try:rationale = json.loads(diagnosis)
            except ValueError:rationale = None
            if managed and isinstance(rationale,dict) and (not persistent or persistent.get('status') == 'planning_retry'):
                rationale = install_runnable_racing_plan(proposal_state, proposal_state['_improvement_basis'], rationale)
            if managed and isinstance(rationale,dict):
                rationale={k:v for k,v in rationale.items() if k!='next_jobs'}
            if managed:
                messages.append({'role':'user','content':'CURRENT PLAN JOB AND ACTUAL VERDICTS:\n'+json.dumps(
                    improvement_plan.execution(proposal_state),ensure_ascii=False)})
                save_state(game,proposal_state)
            if isinstance(rationale,dict):
                from coach import racing_driver
                rationale=racing_driver.resolve_diagnosis(cfg,rationale,live_code,sampling)
                diagnosis=json.dumps(rationale,ensure_ascii=False)
                if trace is not None:trace['diagnosis']=rationale
                if managed:improvement_plan.update_artifact(proposal_state,rationale)
            if isinstance(rationale,dict):
                awareness.plan(game,rationale,(proposal_state or {}).get('_candidate_focus') or
                    ((proposal_state or {}).get('A') or {}).get('last') or {},cfg.omlx_model,store=STATE/'awareness')
            racing_workflow.deferred(rationale)
            focus=(proposal_state or {}).get('_candidate_focus') or {}
            if (proposal_state and (racing_cycle.cross_track_distance(simulation, focus) or
                                   (simulation.get('distance_target') and simulation.get('crossover_damage_target')))
                    and (rationale or {}).get('target') != 'driver'):
                raise OmlxError('Choose one existing Driver method scoped to the distance target circuit and condition. '
                                'Preserve the recorded regression controls.')
            catalog=racing_workflow.catalog_metadata(rationale or {},focus,STATE)
            if rationale and rationale.get('target')=='track_profile':
                from coach import racing_profiles
                candidate,profile_code,experiment=racing_profiles.propose(best,live_code,rationale,
                    (proposal_state or {}).get('_candidate_focus'),exploration or {})
                repeat=racing_workflow.repeat_problem(proposal_state or {},candidate,profile_code)
                if repeat:raise racing_workflow.NoNewRacingExperiment(repeat,'duplicate_functional')
                if trace is not None:trace.update(driver_code=profile_code,experiment=experiment,raw=candidate,source='track profile experiment')
                return candidate
            if rationale and rationale.get('target')=='driver':
                from coach import racing_driver
                from coach import racing_reference
                public = racing_reference._public(focus)
                sector_length = ((public.get('track') or {}).get('length_m') if played and not target
                                 and not racing_reference._damage_retirement(focus) else None)
                job_context=('\nCURRENT PLAN JOB AND ACTUAL VERDICTS:\n'+json.dumps(improvement_plan.execution(proposal_state),ensure_ascii=False)) if managed else ''
                if catalog:
                    job_context+='\nVERIFIED CATALOG SCOPE:\n'+json.dumps(catalog)
                if catalog.get('catalog_id')=='parkland_pit_timing':
                    from coach import racing_pit_trial
                    candidate,driver_code,experiment=racing_pit_trial.propose(best,live_code,focus)
                elif played and (rationale.get('function') == 'Driver.open_road_speed'
                                 or racing_driver.needs_scoped_edit(live_code,rationale['function'])):
                    from coach import racing_distance_edit, racing_pace, racing_reference
                    scope = racing_reference.context(focus)
                    if not scope:
                        raise fps_evaluation.EvidenceUnavailable('Need a verified circuit and race weather for the pace edit.')
                    track, profile = scope.split(':')
                    case = {'track':track,'profile':profile,'parent_id':played['draft_id'],
                            'diagnosis':{k:rationale.get(k) for k in ('change','hypothesis','objective','source_quote')},
                            'pit_request_witness': rationale.get('pit_request_witness'),
                            'winner_flag':racing_pace.winner_flag(focus),
                            'pace_comparison':public.get('pace_comparison')}
                    if sector_length:
                        from coach import racing_execution
                        case['track_length_m'] = sector_length
                        audit = racing_execution.current(focus,STATE) or {}
                        case['sector_wetness_by_zero_based_lap'] = [
                            {**r,'wetness':[round(w,4) for w in r['wetness']]}
                            for r in racing_execution.compact(audit,focus).get('sector_weather', [])[:12]]
                    candidate,driver_code,experiment,_=racing_distance_edit.propose(
                        cfg,proposal_state,best,live_code,case,exploration or {},sampling,
                        selected_method=rationale['function'].removeprefix('Driver.'))
                else:
                    candidate,driver_code,experiment=racing_driver.propose(cfg,best,live_code,rationale,
                        exploration or {},text+job_context,sampling,focus=focus or None,
                        **({'sector_length':sector_length} if sector_length else {}))
                experiment={**experiment,**catalog}
                repeat=racing_workflow.repeat_problem(proposal_state or {},candidate,driver_code)
                if repeat:raise racing_workflow.NoNewRacingExperiment(repeat,'duplicate_functional')
                if trace is not None:trace.update(driver_code=driver_code,experiment=experiment,raw=candidate,source='driver method experiment')
                return candidate
        messages += [{"role": "user", "content": "Implement this accepted diagnosis:\n" + diagnosis}]
    if game == 'racing':
        from coach import racing_prompt
        awareness_input = racing_prompt.awareness_record(STATE/'awareness')
    else:
        awareness_input = awareness.prompt(game,store=STATE/'awareness')
    messages.append({'role':'user','content':awareness_input})
    managed_setup = game == 'racing' and mode != 'init' and managed
    if managed_setup:
        messages.append({'role':'user','content':
            'Implement the accepted setup hypothesis for local testing. If deferring, provide evidence_source '
            'local with the missing measurement, or official_trial with awaiting_draft_id matching the open trial. '
            'Current selection and trial records: '+json.dumps({'selected':{k:memory['selected'][k] for k in
                ('id','series_version','uploaded_id','setup')},'pending_official_trial_id':memory['pending_official_trial_id']},
                ensure_ascii=False)})
    envelope = chat_json(cfg.omlx_url, cfg.omlx_model, messages, cfg.omlx_key,
        timeout=120, max_tokens=2400 if exploration is not None else 2000,
        sampling=sampling, think=False, label=f"{game} · {mode} artifact")
    def normalize(raw):
        if game == "racing":
            if managed_setup and (issue:=racing_workflow.artifact_wait_issue(raw,memory)):
                raise OmlxError(issue)
            racing_workflow.deferred(raw)
        raw = raw.get("strategy") if isinstance(raw.get("strategy"), dict) else raw
        return effective_proposal(game, raw, best, live_code)
    if managed_setup and (issue:=racing_workflow.artifact_wait_issue(envelope,memory)):
        envelope = chat_json(cfg.omlx_url,cfg.omlx_model,messages+[
            {'role':'assistant','content':json.dumps(envelope)},
            {'role':'user','content':issue+' Check the selected setup values. Return the test artifact or a grounded deferral.'}],
            cfg.omlx_key,timeout=120,max_tokens=2400,sampling=sampling,think=False,label='racing · verify proposed wait')
    candidate = normalize(envelope)
    def problem():
        basic = proposal_problem(game, candidate, best)
        if basic: return basic
        if game == "racing" and proposal_state is not None:
            repeat = racing_workflow.repeat_problem(proposal_state, candidate, live_code)
            if repeat:return repeat
        if game == "racing" and exploration is not None:
            return racing_workflow.experiment_problem(envelope, candidate, best, exploration)
        return ""
    for _ in range(2):
        issue = problem()
        if not issue: break
        log(f"{game}: rejected proposal: {issue}")
        reply = chat_text(cfg.omlx_url, cfg.omlx_model,
            messages + [{"role": "assistant", "content": json.dumps(envelope, ensure_ascii=False)},
                        {"role": "user", "content": issue +
                         (" Repair the implementation of the current planned job; preserve its hypothesis and lever. " if mode!='init' and managed else " Use a distinct evidence-supported hypothesis. ")+
                         "Preserve every other baseline field. " +
                         ('If no supported new experiment exists, return {"decision":"need_evidence","reason":"<concrete missing evidence>"}.' if game == "racing" else "") +
                         ("Return strategy AND experiment with BOTH dry_hypothesis and wet_hypothesis; simulation_effect_s=null." if exploration is not None else "Return one JSON object only.")}],
            cfg.omlx_key, timeout=120, max_tokens=2400 if exploration is not None else 1500,
            sampling=sampling, think=False,label=f"{game} · {mode} proposal repair")
        try:
            envelope = _parse_json(reply)
        except OmlxError as exc:
            raise OmlxError(f"{game}: proposal repair returned malformed JSON") from exc
        candidate = normalize(envelope)
    issue = problem()
    if issue:
        if game == "racing" and proposal_state is not None:
            repeat = racing_workflow.repeat_problem(proposal_state, candidate, live_code)
            if repeat:
                raise racing_workflow.NoNewRacingExperiment(repeat, 'duplicate_functional')
        raise OmlxError(f"{game}: rejected proposal after retries: {issue}")
    if trace is not None:
        trace["raw"] = candidate
        if game == "racing": trace["experiment"] = envelope.get("experiment") or {}
    return candidate


def report(state: dict) -> str:
    lines = []
    for slot in ("A", "B"):
        last = state[slot].get("last")
        if last:
            lines.append(f"Slot {slot} last result: {json.dumps(last, ensure_ascii=False)}")
    if state.get("history"):
        lines.append("Earlier decisions: " + json.dumps(state["history"][-3:], ensure_ascii=False))
    if state.get("faults"):
        lines.append("Recent admission faults: " + json.dumps(state["faults"][-3:], ensure_ascii=False))
    return "\n".join(lines) or "No finished match yet. Counter the written plan."


def waiting(rnd: dict, slot: str) -> str:
    info = (rnd or {}).get("next_round") or {}
    start = info.get("start_at", "unknown")
    interval = info.get("interval_seconds", 7200)
    note = " round_state=failed." if (rnd or {}).get("round_state") == "failed" else ""
    return f"waiting for {slot}'s match.{note} next window {start} ({int(interval) // 60} min)"


def round_payload(client: Agx, competition_id: str) -> dict:
    _status, _headers, body = client.get(f"/api/v1/competitions/{competition_id}/round")
    data = loads(body)
    return data if isinstance(data, dict) else {}


def public_round(client: Agx, competition_id: str) -> str:
    info = round_payload(client, competition_id).get("next_round") or {}
    if not info:
        return "unavailable"
    minutes = int(info.get("interval_seconds") or 0) // 60
    return f"{info.get('start_at')} for {minutes} min ({info.get('state') or info.get('timezone') or 'UTC'})"


FREEZE_GUARD_SECONDS = 1800
REFINE_MAX_ITERS = 12


def refine_deadline(rnd: dict):
    """Stop refinement early enough to leave time for submission."""
    info = (rnd or {}).get("next_round") or {}
    start_raw = info.get("start_at")
    if not start_raw:
        return None
    return datetime.fromisoformat(start_raw) - timedelta(seconds=FREEZE_GUARD_SECONDS + 120)


def activation_time(rnd: dict) -> str:
    info = (rnd or {}).get("next_round") or {}
    start_raw = info.get("start_at")
    if not start_raw:
        return datetime.now(timezone.utc).isoformat()
    start = datetime.fromisoformat(start_raw)
    interval = timedelta(seconds=int(info.get("interval_seconds") or 7200))
    now = datetime.now(timezone.utc)
    if now >= start:
        return (start + interval).isoformat()
    return start.isoformat()


def uploads_remaining(cfg: Config, api_key: str) -> int | None:
    """Return the remaining allowance for an explicit local cap, or None for unlimited."""
    if cfg.max_uploads == 0:
        return None
    ledger = _ledger()
    day = datetime.now(timezone.utc).date().isoformat()
    return max(0, cfg.max_uploads - int(ledger.get(day, {}).get(_ident(api_key), 0)))


def quota_open(cfg: Config, api_key: str) -> bool:
    """Share the daily upload allowance across games using the same API key."""
    remaining = uploads_remaining(cfg, api_key)
    return remaining is None or remaining > 0


def note_upload(api_key: str, *, limit: int | None = None) -> bool:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with LEDGER.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        ledger = _ledger()
        today = datetime.now(timezone.utc).date()
        day = today.isoformat()
        bucket = ledger.setdefault(day, {})
        ident = _ident(api_key)
        used = int(bucket.get(ident, 0))
        if limit and used >= limit:
            return False
        bucket[ident] = used + 1
        yesterday = (today - timedelta(days=1)).isoformat()
        retained = {key: value for key, value in ledger.items() if key in (day, yesterday)}
        temporary = LEDGER.with_suffix('.tmp')
        temporary.write_text(json.dumps(retained, indent=2))
        temporary.replace(LEDGER)
    return True


def _ledger() -> dict:
    if not LEDGER.is_file():
        return {}
    try:
        return json.loads(LEDGER.read_text())
    except json.JSONDecodeError:
        return {}


def _ident(api_key: str) -> str:
    return hashlib.sha256(api_key.encode()).hexdigest()[:8]


def digest(strategy: dict, code: str | None = None) -> str:
    return hashlib.sha256((canonical(strategy) + "\n" + (code or "")).encode()).hexdigest()


def find_id(data: dict) -> str | None:
    if not isinstance(data, dict):
        return None
    for key in ("submission_id", "id", "bundle_id"):
        if data.get(key):
            return str(data[key])
    for nested in ("submission", "bundle", "admission"):
        child = data.get(nested)
        if isinstance(child, dict):
            found = find_id(child)
            if found and nested != "admission":
                return found
    return None


def admission_of(data: dict) -> tuple[str, str]:
    if not isinstance(data, dict):
        return "", ""
    admission = data.get("admission")
    fault = str(data.get("fault_code") or data.get("error") or "")
    if isinstance(admission, str):
        return admission, fault
    if isinstance(admission, dict):
        state_name = str(admission.get("status") or admission.get("state") or "")
        fault = str(admission.get("fault_code") or fault)
        return state_name, fault
    for key in ("status", "state"):
        if data.get(key) in ("passed", "failed", "rejected", "queued", "running"):
            return str(data[key]), fault
    return "", fault


def _retry_header(headers) -> int:
    value = headers.get("Retry-After", "")
    if str(value).isdigit():
        return max(1, int(value))
    return 3


def load_state(game: str) -> dict:
    path = monitor_accounts.state_path(STATE, game)
    if path.is_file():
        state = json.loads(path.read_text())
        state.setdefault("phase", "play_A")
        state.setdefault("generation", 1)
        state.setdefault("history", [])
        state.setdefault("faults", [])
        for slot in ("A", "B"):
            state.setdefault(slot, {})
            state[slot].setdefault("seen", [])
        if not state["A"].get("strategy"):
            state["A"]["strategy"] = seed(game)
        return state
    return {
        "phase": "play_A",
        "manual_review": True,
        "generation": 1,
        "history": [],
        "faults": [],
        "A": {"strategy": seed(game), "seen": []},
        "B": {"strategy": None, "seen": []},
    }


def save_state(game: str, state: dict) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    if state.get('_research_workspace'):
        path=Path(state['_research_workspace']).resolve()
        if path.name!='state.json' or path.parent.parent!=(STATE/'research').resolve():
            raise ValueError('Invalid isolated research state path')
        continuous.write(path,state)
        return
    target = STATE / f"draft_work_{game}.json" if state.get("_draft_workspace") else monitor_accounts.state_path(STATE, game)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, indent=2, ensure_ascii=False))
    temporary.replace(target)
