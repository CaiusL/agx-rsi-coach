"""Local console for oMLX reasoning and direct chat. Bind to 127.0.0.1 only.

    python3 -m coach ui
"""

from __future__ import annotations

import hmac
from http.client import HTTPException
import json
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from coach.config import ROOT, load, load_service
from coach.omlx import TRACE, _trace, request_payload
from coach import manual_jobs,series,hybrid_ml,improvement_queue,fps_code_quality,model_switch,awareness,racing_rules,validation_policy
from coach import racing_experiment, racing_retained
from coach import release_preview, sessions, upload_control
from coach import monitor_accounts, local_rsi

STATE = ROOT / "state"
WEB = Path(__file__).resolve().parent / "web"
LOG = STATE / "coach.out"
DECISIONS = STATE / "decisions.log"
HOST = "127.0.0.1"
PORT = 8765

_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) (?:([a-z]+): )?(.*)$")
_HEADER = re.compile(
    r"^(?P<at>\S+) (?P<game>\w+) (?P<mode>\w+) generation=(?P<gen>\d+) "
    r"model=(?P<model>\S+) via=(?P<via>.+)$"
)
_RACING_FIELDS = ("kv", "ld_min", "preview", "race_margin", "fuel_load_kg", "ballast_kg", "front_wing", "rear_wing")
_FPS_FIELDS = ("buy_style", "default_site", "expect_site", "execute_live_seconds", "ct_setup", "post_plant")
_BUSY = ("oMLX ", "read the public recording", "reflection accepted", "no improvement")
_IDLE = ("waiting for", "decision logged", "thought ", "rejected", "did not return",
         "unexpected error", "live '", "lost.", "won", "upload failed", "freeze is near")
_TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
          ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml",
          ".json": "application/json", ".woff2": "font/woff2"}

_round_cache: dict = {"at": 0.0, "data": {}}
_round_lock = threading.Lock()
_round_refresh: threading.Thread | None = None
_chat_lock = threading.Lock()
_ui_cfg = None

_LOGIN_PAGE = """<!doctype html>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>PIT WALL · sign in</title>
<style>
  :root { color-scheme: dark; }
  body { margin:0; min-height:100vh; display:grid; place-items:center; background:#040d10;
         color:#e8f4f1; font:14px/1.5 -apple-system, system-ui, sans-serif; }
  form { width:min(360px, 88vw); padding:26px; border:1px solid #17454f; border-radius:14px;
         background:linear-gradient(168deg,#0b262e,#081c22); box-shadow:0 18px 44px -22px #000; }
  h1 { margin:0 0 4px; font:800 15px/1 ui-monospace, Menlo, monospace; letter-spacing:.19em; color:#c9ff3d; }
  p { margin:0 0 16px; color:#8db0b5; font-size:12px; }
  input { width:100%; box-sizing:border-box; padding:10px; border-radius:8px; border:1px solid #17454f;
          background:#06151a; color:#e8f4f1; font:500 13px ui-monospace, Menlo, monospace; }
  input:focus { outline:none; border-color:#c9ff3d; box-shadow:0 0 0 3px rgba(201,255,61,.12); }
  button { margin-top:12px; width:100%; padding:10px; border:0; border-radius:99px; cursor:pointer;
           background:linear-gradient(96deg,#c9ff3d,#59d2ff); color:#06170a;
           font:700 11px ui-monospace, Menlo, monospace; letter-spacing:.12em; text-transform:uppercase; }
</style>
<form method="get" action="/">
  <h1>PIT WALL</h1>
  <p>This console is private. Enter the access token from the host machine's .env (UI_TOKEN).</p>
  <input name="token" type="password" autocomplete="current-password" placeholder="access token" autofocus>
  <button type="submit">Open console</button>
</form>
""".encode("utf-8")


def _supplied_token(handler) -> str:
    query = urllib.parse.parse_qs(urllib.parse.urlparse(handler.path).query)
    token = (query.get("token") or [""])[0]
    if token:
        return token
    for part in (handler.headers.get("Cookie") or "").split(";"):
        name, _, value = part.strip().partition("=")
        if name == "pitwall_token":
            return value
    header = handler.headers.get("Authorization") or ""
    if header.startswith("Bearer "):
        return header[7:].strip()
    return ""


def _token_ok(handler) -> bool:
    if _ui_cfg is None or not _ui_cfg.ui_token:
        return True
    return hmac.compare_digest(_supplied_token(handler), _ui_cfg.ui_token)


def _tail(path: Path, limit: int = 400_000) -> str:
    if not path.is_file():
        return ""
    with path.open("rb") as handle:
        handle.seek(max(0, path.stat().st_size - limit))
        return handle.read().decode("utf-8", "replace")


def _events() -> list[dict]:
    rows = []
    for line in _tail(LOG, 180_000).splitlines():
        match = _LINE.match(line.strip())
        if not match:
            continue
        when, game, text = match.groups()
        rows.append({"at": when, "game": game or "coach", "text": text})
    return rows[-120:]


def _busy(events: list[dict], game: str) -> dict | None:
    own = [row for row in events if row["game"] == game]
    if not own:
        return None
    last = own[-1]
    text = last["text"]
    if any(mark in text for mark in _IDLE):
        return None
    if any(mark in text for mark in _BUSY):
        return {"since": last["at"], "text": text}
    return None


def _slot(game: str, record: dict,series_start=None) -> dict:
    strategy = record.get("strategy") or {}
    last = record.get("last") or {}
    fields = _RACING_FIELDS if game == "racing" else _FPS_FIELDS
    period=None
    if series_start and last.get('created_at'):
        try:period='trial' if series.timestamp(last['created_at'])<series.timestamp(series_start) else 'counted'
        except (ValueError,TypeError):pass
    facts=(last.get('recording') or {}).get('facts') or {};kda=None
    if game=='fps' and facts.get('kill_attribution'):
        version=None
        try:
            import uuid
            mid=str(uuid.UUID(str(last.get('match_id'))))
            played=json.loads((monitor_accounts.logs(STATE, game)/f'{mid}.json').read_text())
            version=(played.get('played_strategy') or {}).get('name')
        except (OSError,ValueError,TypeError):pass
        kda={'kills':facts.get('our_kills'),'deaths':facts.get('our_deaths'),'assists':facts.get('our_assists'),
             'kd_ratio':facts.get('our_kd_ratio'),'version':version}
    return {
        "name": strategy.get("name"),
        "thesis": strategy.get("thesis"),
        "live": bool(record.get("live_hash")),
        "hash": (record.get("live_hash") or "")[:12],
        "active_from": record.get("active_from"),
        "fields": {key: strategy.get(key) for key in fields if key in strategy},
        "last_match": last.get("match_id"),
        "last_at": last.get("created_at"),
        "rank": last.get("rank"),
        "score": last.get("seat_score"),
        "rounds": last.get("round_wins"),
        "kda": kda,
        "result_period":period,
    }


def game_overview(game: str, state: dict) -> dict:
    from coach.loop import digest
    record = state.get('B' if state.get('phase') == 'play_B' else 'A') or {}
    period = (state.get('counted_series') or {}).get('starts_at')
    published = None
    identity = record.get('live_hash')
    if identity:
        published = _slot(game, record, period)
        published['series_version'] = next((r.get('version') for r in
            (state.get('counted_series') or {}).get('releases', []) if r.get('draft_id') == identity), None)
        if identity != digest(record.get('strategy') or {}, record.get('code')):
            published.update(name='Published version', fields={})
    latest_record = max((state.get(slot) or {} for slot in ('A', 'B')),
                        key=lambda r: _epoch((r.get('last') or {}).get('created_at') or ''))
    latest = _slot(game, latest_record, period) if latest_record.get('last') else None
    if latest:
        latest['name'] = None
        latest['status'] = latest_record['last'].get('status')
        facts = (latest_record['last'].get('recording') or {}).get('facts') or {}
        if game=='racing':
            facts=racing_rules.facts_for(latest_record['last'])
            latest.update(outcome_label=racing_rules.label(facts),classified=facts.get('classified'),
                          completed_laps=facts.get('completed_laps'),classification_required_laps=facts.get('classification_required_laps'))
        latest['finish_position'] = facts.get('finish_position')
        latest['finished'] = facts.get('finished')
        try:
            import uuid
            mid = str(uuid.UUID(str(latest['last_match'])))
            logged = json.loads((monitor_accounts.logs(STATE, game)/(mid+'.json')).read_text())
            latest['name'] = (logged.get('played_strategy') or {}).get('name')
        except (OSError, ValueError, TypeError):
            pass
        verified = next((r for r in state.get('fps_observed_results', [])
                         if r.get('match_id') == latest['last_match'] and r.get('draft_id')), {})
        if game == 'fps' and verified.get('played_name'):
            latest['name'] = verified['played_name']
    overview = {'published': published, 'latest_match': latest}
    if game == 'fps':
        from coach import fps_runtime_identity
        overview['runtime_identities'] = fps_runtime_identity.view(state, latest_record.get('last') or {}, STATE)
    return overview


def _epoch(value: str) -> float:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _decisions(limit: int = 14) -> list[dict]:
    out = []
    for chunk in _tail(DECISIONS, 200_000).split("=== ")[1:]:
        lines = chunk.splitlines()
        header = _HEADER.match(lines[0].strip())
        if not header:
            continue
        head = header.groupdict()
        item = {
            "id": "dec-" + head["at"], "kind": "decision", "source": "coach",
            "at": _epoch(head["at"]), "game": head["game"], "mode": head["mode"],
            "label": f"{head['game']} · {head['mode']} decision", "model": head["model"],
            "via": head["via"].strip(), "generation": int(head["gen"]),
            "state": "done", "changed": [], "overridden": [], "thesis": "",
            "sampling": {}, "note": "", "code": "",
        }
        section = None
        for line in lines[1:]:
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("SAMPLING:"):
                raw = stripped[len("SAMPLING:"):].strip()
                brace, end = raw.find("{"), raw.rfind("}")
                if brace >= 0 and end > brace:
                    try:
                        item["sampling"] = json.loads(raw[brace:end + 1])
                    except json.JSONDecodeError:
                        pass
                streak = re.search(r"loss_streak=(\d+)", raw)
                if streak:
                    item["loss_streak"] = int(streak.group(1))
                section = None
            elif stripped.startswith("WHAT CHANGED"):
                section = "changed"
            elif stripped.startswith("WHY (oMLX thesis)"):
                section = "thesis"
            elif stripped.startswith("OVERRIDDEN BY THE HARNESS"):
                section = "overridden"
            elif stripped.startswith("LOCAL GATE:"):
                item["gate"] = stripped[len("LOCAL GATE:"):].strip()
                section = None
            elif stripped.startswith("HARNESS:"):
                item["note"] = stripped[len("HARNESS:"):].strip()
                section = None
            elif stripped.startswith('PLANNING:'):
                try:item['planning']=json.loads(stripped[len('PLANNING:'):].strip())
                except ValueError:pass
                section=None
            elif section == "thesis":
                item["thesis"] = (item["thesis"] + " " + stripped).strip()
            elif section in ("changed", "overridden"):
                if stripped.startswith("agent.py:"):
                    item["code"] = stripped[len("agent.py:"):].strip()
                else:
                    item[section].append(stripped)
        out.append(item)
    return out[-limit:]


def _reasoning(limit: int = 60) -> list[dict]:
    calls: dict[str, dict] = {}
    order: list[str] = []
    for line in _tail(TRACE, 3_000_000).splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        cid = row.get("id")
        if not cid:
            continue
        if cid not in calls:
            calls[cid] = {"id": cid, "kind": "call", "state": "running", "thinking": "",
                          "content": "", "source": row.get("source", "coach"), "usage": {}}
            order.append(cid)
        calls[cid].update({k: v for k, v in row.items() if k != "event"})
        calls[cid]["state"] = {"start": "running", "done": "done", "error": "error"}.get(row.get("event"), "running")
        label = calls[cid].get("label") or ""
        calls[cid]["game"] = "racing" if label.startswith("racing") else "fps" if label.startswith("fps") else ""
    items = [calls[cid] for cid in order if calls[cid].get('source')!='unit_test']
    items.extend(_decisions())
    items.sort(key=lambda row: row.get("at") or 0, reverse=True)
    return items[:limit]


def _coach_pid() -> int | None:
    try:
        out = subprocess.run(["pgrep", "-f", "coach run"], capture_output=True, text=True, timeout=4)
        pids = [int(p) for p in out.stdout.split() if p.strip().isdigit()]
        return pids[0] if pids else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _omlx_models() -> dict:
    try:cfg = load()
    except ValueError as exc:return {'ok':False,'models':[],'provider':'invalid','error':str(exc)}
    try:
        request = urllib.request.Request(cfg.omlx_url.rstrip("/") + "/models",
                                         headers={"Accept": "application/json", **({'Authorization':'Bearer '+cfg.omlx_key} if cfg.omlx_key else {})})
        with urllib.request.urlopen(request, timeout=6) as response:
            data = json.loads(response.read().decode())
        return {"ok": True, "models": [m.get("id") for m in data.get("data", []) if m.get("id")],
                "url": cfg.omlx_url, "default": cfg.omlx_model, "provider": cfg.llm_provider}
    except (urllib.error.URLError, OSError, ValueError, KeyError, HTTPException) as exc:
        return {"ok": False, "models": [cfg.omlx_model], "url": cfg.omlx_url, "default": cfg.omlx_model, "provider": cfg.llm_provider, "error": str(exc)[:200]}


def _rounds(*, background: bool = False) -> dict:
    global _round_refresh
    with _round_lock:
        if time.time() - _round_cache["at"] < 20:
            return _round_cache["data"]
        if background:
            if _round_refresh is None or not _round_refresh.is_alive():
                _round_refresh = threading.Thread(target=_rounds, name="agx-round-status", daemon=True)
                _round_refresh.start()
            return _round_cache["data"]
    from coach.agx import Agx, AgxError
    from coach.loop import GAMES, loads
    cfg = load_service()
    client = Agx(cfg.base_url, cfg.api_key)
    data = {}
    for game, meta in GAMES.items():
        try:
            rnd = loads(client.get(f"/api/v1/competitions/{meta['competition_id']}/round")[2])
            comp = loads(client.get(f"/api/v1/competitions/{meta['competition_id']}")[2])
            info = rnd.get("next_round") or {}
            data[game] = {
                "round_state": rnd.get("round_state"),
                "next_start": info.get("start_at"),
                "interval": info.get("interval_seconds") or 7200,
                "scheduling_error": comp.get("scheduling_error"),
                "paused": comp.get("paused"),
                "match": bool(rnd.get("round_match")),
            }
        except (AgxError, OSError, ValueError, HTTPException) as exc:
            data[game] = {"error": str(exc)[:160]}
    with _round_lock:
        _round_cache["at"] = time.time()
        _round_cache["data"] = data
    return data


def fps_draft_release_blocker(state, draft):
    from coach import fps_plan_workflow
    from coach.loop import _operator_fps_revision

    if fps_plan_workflow.is_played_research(draft):
        return fps_plan_workflow.RESEARCH_ONLY_REASON
    if fps_plan_workflow.is_plan(draft):
        try:
            fps_plan_workflow.require_draft_runtime(state, draft.get('fps_plan') or {}, draft=draft)
        except (OSError, ValueError) as exc:
            return str(exc)
    elif not _operator_fps_revision(draft):
        return 'Draft predates the current FPS tactical release contract.'
    return None


def draft_view(state: dict) -> dict | None:
    draft = state.get("draft") or {}
    if not draft.get("strategy"):
        return None
    from coach.loop import _draft_superseded_by_monitored, draft_id
    identity = draft_id(draft)
    report = draft.get("report") or (state.get("code_best") or {}).get("report") or ""
    game = "racing" if draft["strategy"].get("stops") else "fps"
    fields = _RACING_FIELDS if game == "racing" else _FPS_FIELDS
    completion=(draft.get('assessment') or {}).get('completion') or {}
    if game=='racing':
        latest=max([state.get(slot,{}).get('last') or {} for slot in ('A','B')],
                   key=lambda row:row.get('created_at') or '')
        facts=racing_rules.facts_for(latest)
        if racing_rules.needs_recovery(facts):
            completion={**completion,'priority':'lap_classification_recovery','completion_verified':False,
                        'latest_failure_match_id':latest.get('match_id'),'last_result_track':facts.get('track_id'),
                        'last_result':racing_rules.label(facts),'completed_laps':facts.get('completed_laps'),
                        'required_laps':facts.get('classification_required_laps')}
    assessment=draft.get('behavior_assessment') or {}
    plan = draft.get('fps_plan') or {}
    tactics = (draft.get('assessment') or {}) if plan else {}
    guards=[assessment[key] for key in ('near_cue_comparison','encounter_comparison') if assessment.get(key)]
    guard=max(guards,key=lambda row:(bool(row.get('latency_tradeoff_accepted')),row.get('worst_delay_seconds',0))) if guards else {}
    return {"id": identity, "name": draft["strategy"].get("name"), "author":draft.get('author','omlx'),
            "behavior": {k:v for k,v in (draft.get('behavior_assessment') or {}).items() if k in ('status','calls','changed_actions','gains','baseline','candidate','holdout_traces','evaluation_version')},
            "guard_selection":{k:guard[k] for k in ('selection_status','latency_tradeoff_accepted','worst_delay_seconds') if k in guard},
            "validation_stage": draft.get('validation_stage'), "match_validated": draft.get('match_validated',False),
            "fps_plan_evidence": ({'lever': plan.get('lever'), 'gain': tactics.get('gain'),
                                   'summary': tactics.get('summary')} if plan else None),
            "admission_policy":draft.get('admission_policy') or validation_policy.view(game),
            "series_version":draft.get('series_version'),"release_files":draft.get('release_files'),
            "fields": {key: draft["strategy"].get(key) for key in fields if key in draft["strategy"]},
            "experiment": draft.get("experiment"),
            "superseded": _draft_superseded_by_monitored(state, game, draft)
            if draft.get('uploaded_id') != identity else None,
            "release_blocker": (fps_draft_release_blocker(state, draft) if game == 'fps'
                                else _draft_superseded_by_monitored(state, game, draft))
            if draft.get('uploaded_id') != identity else None,
            "completion":completion,
            "speed_target_probe": (draft.get("assessment") or {}).get("speed_target_probe"),
            "revision": draft.get("revision") or 1, "ready": draft.get("ready", True),
            "passed": report.count("PASS"), "total": report.count("PASS") + report.count("FAIL"),
            "uploaded": draft.get("uploaded_id") == identity, "at": draft.get("at")}


def manual_result_view(state,game):
    result=state.get('manual_result') or {}
    if result.get('game')!=game:return None
    if result.get('research_status'):
        from coach import fps_plan_lifecycle
        result = {**result, 'research_status_summary': fps_plan_lifecycle.summary(result['research_status'])}
    if game == 'fps' and result.get('status') in ('waiting_runtime', 'waiting_evidence', 'no_candidate'):
        from coach import fps_plan, fps_plan_workflow

        hosted = (state.get('fps_planning') or {}).get('hosted_context') or {}
        slot = state.get('B' if state.get('phase') == 'play_B' else 'A') or {}
        focus = slot.get('last') or {}
        trace = focus.get('training') or {}
        if focus.get('match_id') and hosted.get('match_id'):
            latest = monitor_accounts.baseline(state, 'fps') or {}
            if state.get('fps_monitor_upload') and latest.get('version_id') and latest.get('bundle_sha256'):
                pin = {'agx_version_id': latest['version_id'], 'bundle_sha256': latest['bundle_sha256']}
            else:
                try:
                    pin = fps_plan.protected_runtime_pin(fps_plan_workflow.shared_agent_id(state)) or {}
                except (OSError, ValueError):
                    pin = {}
            if (result['status'] in ('waiting_evidence', 'waiting_runtime')
                    and focus['match_id'] != hosted['match_id'] and pin and focus.get('status') == 'succeeded'):
                package = series.played_identity('fps', focus)
                if package is None:
                    result = {**result, 'status': 'waiting_evidence',
                              'reason': 'Waiting for the verified own-seat export of the latest FPS match.'}
                elif (package['version_id'], package['bundle_sha256']) == (pin['agx_version_id'], pin['bundle_sha256']):
                    counts = trace.get('counts') or {}
                    if counts.get('fault_calls') or counts.get('empty_active_actions'):
                        result = {**result, 'status': 'waiting_runtime',
                                  'reason': 'The latest FPS replay records a runtime fault or empty live callbacks.'}
                    else:
                        result = {**result, 'status': 'evidence_ready',
                                  'reason': f"Verified replay for protected FPS version {pin['agx_version_id'][:8]} is ready for research."}
                else:
                    identity = {'status': 'unattributed_export', 'version_id': package['version_id'],
                                'source_hash': package['bundle_sha256']}
                    previous = fps_plan_workflow.previous_match_reason(focus, pin)
                    result = {**result, 'status': 'waiting_evidence' if previous else 'waiting_runtime',
                              'reason': previous or fps_plan_workflow.runtime_mismatch_reason(identity, pin)}
            elif (trace.get('status') == 'verified' and focus['match_id'] == hosted['match_id']
                  and trace.get('sha256') == hosted.get('sha256') and pin.get('agx_version_id')
                  and hosted.get('version_id') != pin['agx_version_id']):
                previous = fps_plan_workflow.previous_match_reason(focus, pin)
                if previous:
                    result = {**result, 'status': 'waiting_evidence', 'reason': previous}
                elif reason := fps_plan_workflow.runtime_mismatch_reason(hosted, pin):
                    result = {**result, 'status': 'waiting_runtime', 'reason': reason}
    duplicate = (result.get('status') == 'no_candidate' and
                 set(result.get('blockers') or []) == {'duplicate_functional'})
    if duplicate or result.get('status') in ('no_candidate', 'duplicate_skipped', 'waiting_evidence',
                                              'waiting_runtime', 'evidence_ready'):
        from coach.loop import _draft_superseded_by_monitored, draft_id
        draft = state.get('draft') or {}
        result = {key:value for key,value in result.items() if key != 'retained_draft'}
        identity = draft.get('id')
        if (draft.get('ready') is True and draft.get('strategy') and identity and
                result.get('draft_id') == identity and draft_id(draft) == identity):
            published = draft.get('uploaded_id') == identity
            release = next((r for r in (state.get('counted_series') or {}).get('releases', [])
                            if r.get('draft_id') == identity), {})
            receipt = state.get('release_attempt') or {}
            platform_number = receipt.get('platform_number')
            if not (published and receipt.get('game') == game and receipt.get('draft_id') == identity
                    and receipt.get('stage') == 'published' and receipt.get('outcome') == 'complete'
                    and type(platform_number) is int and platform_number > 0):
                platform_number = None
            result = {**result, 'retained_draft': {
                'id':identity, 'name':draft['strategy'].get('name'),
                'series_version':draft.get('series_version') or release.get('version'), 'revision':draft.get('revision'),
                'platform_number':platform_number, 'ready':True, 'uploaded':published}}
            if game == 'fps' and not published:
                result['retained_draft']['release_blocker'] = fps_draft_release_blocker(state, draft)
            if not published and (superseded := _draft_superseded_by_monitored(state, game, draft)):
                result['retained_draft']['superseded'] = superseded
                if game == 'racing':
                    result['retained_draft']['release_blocker'] = superseded
            if duplicate:
                result = {**result, 'status':'duplicate_skipped',
                          'reason':'This setup has already been evaluated in the current session.'}
    if game!='fps' or result.get('validation_breakdown') or 'offline_experiment' not in result.get('blockers',[]):return result
    log=(state.get('code_log') or [{}])[-1]
    if not result.get('candidate_source') or result['candidate_source']!=log.get('source'):return result
    from coach import fps_context,fps_evaluation
    feedback=fps_context.feedback(state.get('behavior_feedback') or '')
    if 'quality_audits' not in feedback:return result
    assessment={**feedback,'traces':feedback['quality_audits']}
    return {**result,'validation_breakdown':fps_evaluation.validation_breakdown(assessment,log.get('report') or '')}


def session_view(state):
    session=state.get('session') or {}
    result={k:v for k,v in session.items() if k not in ('baseline','release_snapshot')}
    if session.get('enabled'):
        result['matches_until_upload'] = sessions.matches_until_upload(state)
    snapshot=session.get('release_snapshot') or {}
    if snapshot:result['release_selection']={'id':snapshot.get('id'),'name':(snapshot.get('strategy') or {}).get('name')}
    return result


def board() -> dict:
    events = _events()
    games = {}
    states = {}
    for game in ("racing", "fps"):
        path = monitor_accounts.state_path(STATE, game)
        try:
            state = json.loads(path.read_text()) if path.is_file() else {}
        except (OSError, json.JSONDecodeError):
            state = {}
        states[game]=state
        phase = state.get("phase") or "play_A"
        slot = "B" if phase == "play_B" else "A"
        record = state.get(slot) or {}
        racing_research = racing_experiment.view(state) if game == 'racing' and state.get('racing_research') else None
        if racing_research is not None and _ui_cfg is not None:
            from coach.loop import uploads_remaining
            try:
                key = upload_control.account_key(upload_control.target())
            except ValueError:
                key = _ui_cfg.account_key('racing', 'A')
            if key:
                racing_research['uploads_remaining'] = uploads_remaining(_ui_cfg, key)
        games[game] = {
            **game_overview(game, state),
            "phase": phase, "generation": state.get("generation"),
            "watching": slot, "loss_streak": state.get("loss_streak") or 0,
            "loss_streak_info": state.get('loss_streak_info'),
            "counted_series":series.view(state),
            "active_from": record.get("active_from"),
            "last_seen_at": (record.get("last") or {}).get("created_at"),
            "busy": _busy(events, game),
            "awareness":awareness.view(game,state,store=STATE/'awareness'),
            "draft": draft_view(state), "manual_review": bool(state.get("manual_review")),
            "submission":release_preview.view(game,state),
            "next_draft":draft_view({**state,'draft':state.get('next_draft')}) if state.get('next_draft') else None,
            "research":state.get('research'),
            "racing_rsi":state.get('racing_rsi') if game=='racing' and racing_research is None else None,
            "racing_research": racing_research,
            "racing_retained_replay":racing_retained.current(state) if game=='racing' else None,
            "racing_selection":state.get('racing_selection') if game=='racing' else None,
            "session": session_view(state),
            "round_authority":state.get('round_authority'),"data_retention":state.get('data_retention'),
            "ml_adviser": None,"validation_policy":validation_policy.view(game),
            "code_quality": fps_code_quality.view(state,
                (state.get('draft') or {}).get('code') or record.get('code') or '') if game=='fps' else None,
            "manual_pending": (STATE / f"manual_improve_{game}.json").exists(),
            "manual_running": manual_jobs.running(game),
            "manual_result": manual_result_view(state,game),
            "A": _slot(game,state.get('A') or {},(state.get('counted_series') or {}).get('starts_at')),
            "B": _slot(game,state.get('B') or {},(state.get('counted_series') or {}).get('starts_at')),
        }
    cfg = _ui_cfg or load_service()
    for game in games:
        try:
            selected_key = upload_control.account_key(upload_control.target())
            observed_key = monitor_accounts.key(cfg, STATE, game)
            games[game]['upload_target_is_observed'] = selected_key == observed_key
        except ValueError:
            games[game]['upload_target_is_observed'] = False
    coach_pid=_coach_pid()
    pending={game:manual_jobs.read(STATE/f'manual_improve_{game}.json') for game in ('fps','racing')}
    from coach import continuous
    try:research_cfg=load()
    except ValueError:research_cfg=_ui_cfg or load_service()
    queue=improvement_queue.view(states,improvement_queue.read(),pending,coach_pid,
                                 research=continuous.view(STATE),cfg=research_cfg)
    monitor = upload_control.monitoring_only()
    monitors = {game: monitor_accounts.view(cfg, state, STATE, game) for game, state in states.items()}
    if 'racing_monitor_upload' in states['racing'] and not monitors['racing']['reason']:
        _, monitors['racing']['reason'] = racing_experiment.research_parent(states['racing'])
    return {
        "at": time.time(),
        "monitoring_only": monitor,
        "local_rsi": {game: {**local_rsi.status(STATE, game), "enabled": upload_control.local_rsi_enabled(game)}
                      for game in local_rsi.GAMES},
        "clock": datetime.now().astimezone().strftime("%H:%M:%S"),
        "events": events, "games": games, "rounds": _rounds(background=True),
        "coach_pid": coach_pid, "omlx": _omlx_models(),"improvement_queue":queue,
        "model_provider":model_switch.status(),
        **{f'{game}_monitor': view for game, view in monitors.items()},
        "upload_control":{**upload_control.read(), "monitoring_only": monitor,
                          "runtime_ready":upload_control.runtime_ready(coach_pid),
                          "account":upload_control.target(), "accounts":upload_control.accounts()},
    }


def context_bundle() -> dict:
    """Real coach state the chat can attach, so answers are about this run."""
    games = {}
    for game in ("racing", "fps"):
        path = monitor_accounts.state_path(STATE, game)
        try:
            state = json.loads(path.read_text()) if path.is_file() else {}
        except (OSError, json.JSONDecodeError):
            state = {}
        games[game] = {
            "awareness":awareness.view(game,state,store=STATE/'awareness'),
            **game_overview(game, state),
            "phase": state.get("phase"), "generation": state.get("generation"),
            "loss_streak": state.get("loss_streak"),
            "loss_streak_info": state.get('loss_streak_info'),
            "draft": draft_view(state), "manual_review": bool(state.get("manual_review")),
            "next_draft":draft_view({**state,'draft':state.get('next_draft')}) if state.get('next_draft') else None,
            "research":state.get('research'),
            "session": session_view(state),
            "racing_experiment": state.get("racing_experiment") if game == "racing" else None,
            "racing_assessment": state.get("racing_assessment") if game == "racing" else None,
            "racing_rsi": state.get("racing_rsi") if game == "racing" else None,
            "racing_research": racing_experiment.view(state) if game == 'racing' and state.get('racing_research') else None,
            "racing_retained_replay": racing_retained.current(state) if game == "racing" else None,
            "racing_selection": state.get("racing_selection") if game == "racing" else None,
            "A": _slot(game, state.get("A") or {}),
            "B": _slot(game, state.get("B") or {}),
        }
    return {"games": games, "decisions": _decisions(3), "rounds": _rounds(background=True), "events": _events()[-25:]}


def _stream_chat(handler, payload: dict) -> None:
    try:
        cfg = load()
    except ValueError as exc:
        handler._json({"error": str(exc)}, 503)
        return
    model = payload.get("model") or cfg.omlx_model
    messages = payload.get("messages") or []
    sampling = payload.get("sampling") or {}
    think = bool(payload.get("think"))
    max_tokens = int(payload.get("max_tokens") or 1500)
    body = request_payload(cfg, model, messages, max_tokens, sampling, think, stream=True)
    request = urllib.request.Request(
        cfg.omlx_url.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Accept": "text/event-stream",
                 **({"Authorization": "Bearer " + cfg.omlx_key} if cfg.omlx_key else {})},
        method="POST",
    )
    started = time.time()
    thought: list[str] = []
    visible: list[str] = []
    usage: dict = {}
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Accel-Buffering", "no")
    handler.send_header("Connection", "close")
    handler.end_headers()
    handler.close_connection = True

    def emit(event: dict) -> bool:
        try:
            handler.wfile.write(f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode())
            handler.wfile.flush()
            return True
        except (BrokenPipeError, ConnectionResetError, OSError):
            return False

    emit({"type": "open", "model": model, "think": think})
    try:
        with urllib.request.urlopen(request, timeout=600) as response:
            for raw in response:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if chunk.get("usage"):
                    usage = chunk["usage"]
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or choice.get("message") or {}
                    piece = delta.get("reasoning_content") or delta.get("reasoning") or ""
                    if piece:
                        thought.append(piece)
                        if not emit({"type": "thinking", "text": piece}):
                            return
                    piece = delta.get("content") or ""
                    if piece:
                        visible.append(piece)
                        if not emit({"type": "content", "text": piece}):
                            return
    except (urllib.error.URLError, OSError, ValueError) as exc:
        emit({"type": "error", "error": f"oMLX stream failed: {str(exc)[:200]}"})
    joined_thought, joined_visible = "".join(thought), "".join(visible)
    if not joined_thought and not joined_visible:
        emit({"type": "error", "error": "oMLX returned no stream content. Turn streaming off and retry."})
    emit({"type": "done", "seconds": round(time.time() - started, 1), "usage": usage,
          "thinking_chars": len(joined_thought), "content_chars": len(joined_visible)})
    _trace({
        "event": "done", "id": "chat-%d" % int(started * 1000), "at": time.time(), "source": "chat",
        "label": "direct chat", "model": model, "think": think, "sampling": sampling,
        "max_tokens": max_tokens, "seconds": round(time.time() - started, 1),
        "thinking": joined_thought[:60000], "thinking_chars": len(joined_thought),
        "content": joined_visible[:60000], "content_chars": len(joined_visible),
        "usage": usage, "prompt_chars": sum(len(str(m.get("content") or "")) for m in messages),
    })


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, body: bytes, kind: str, status: int = 200, *, filename=None, attachment=False) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if filename:
            self.send_header("Content-Disposition",f'{"attachment" if attachment else "inline"}; filename="{filename}"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, data: dict, status: int = 200) -> None:
        self._send(json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8", status)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if not _token_ok(self):
            self._send(_LOGIN_PAGE, "text/html; charset=utf-8", 401)
            return
        if path == "/" and "token=" in self.path:
            self.send_response(302)
            self.send_header("Set-Cookie", f"pitwall_token={_supplied_token(self)}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000")
            self.send_header("Location", "/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/api/board":
            self._json(board())
            return
        if path == "/api/racing-winner-ghosts":
            from coach import racing_winner_ghosts
            self._json(racing_winner_ghosts.catalog(STATE))
            return
        if path == '/api/racing-v53-winner-comparison':
            report = STATE/'training/racing-pace-trials/v53-winner-comparison.json'
            try:
                self._json(json.loads(report.read_text()))
            except (OSError, ValueError):
                self._json({'error':'The v53 winner comparison is unavailable.'}, 404)
            return
        if path == '/api/racing-current-comparison':
            from coach import racing_sim_replay
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            try:
                self._json(racing_sim_replay.current_comparison(
                    STATE, match_id=query.get('match', [None])[0], dashboard=True, refresh=True))
            except (OSError, ValueError, KeyError, TypeError):
                self._json({'error':'The verified current build or its replay is unavailable.'}, 404)
            return
        if path == "/api/racing-sim-replay":
            from coach import racing_sim_replay, racing_winner_ghosts
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            selection = query.get('ghost', [None])[0]
            match_id = query.get('sim_match', [None])[0]
            try:
                if selection:
                    replay = racing_winner_ghosts.replay(STATE, selection)
                else:
                    replay = racing_sim_replay.read(STATE, match_id=match_id)
            except (OSError, ValueError, KeyError, TypeError):
                self._json({'error':'This AGX winner replay is unavailable.' if selection
                            else 'No Mac sim replay was captured for this race.' if match_id
                            else 'No Mac sim replay has been captured yet.'}, 404)
            else:
                self._json(replay)
            return
        if path == '/api/fps-peek-zones.json':
            from coach import fps_peek_zones
            self._send(fps_peek_zones.asset_bytes(),'application/json; charset=utf-8',
                       filename=fps_peek_zones.ASSET,attachment=True)
            return
        if path == "/api/reasoning":
            self._json({"items": _reasoning(), "at": time.time()})
            return
        if path == "/api/context":
            self._json(context_bundle())
            return
        if path == "/api/models":
            self._json(_omlx_models())
            return
        if path.startswith('/api/submission-files/'):
            parts=path.split('/',6)
            try:
                if len(parts)!=7:raise FileNotFoundError('Unknown release')
                body,kind,name,attachment=release_preview.read_file(parts[3],parts[4],parts[5],urllib.parse.unquote(parts[6]))
                self._send(body,kind,filename=name,attachment=attachment)
            except (OSError,ValueError,KeyError,zipfile.BadZipFile):
                self._send(b'Submission file unavailable','text/plain; charset=utf-8',404)
            return
        target = WEB / "index.html" if path in ("/", "/index.html") else (WEB / path.lstrip("/")).resolve()
        if not str(target).startswith(str(WEB.resolve())):
            self._send(b"forbidden", "text/plain; charset=utf-8", 403)
            return
        if not target.is_file():
            self._send(b"not found", "text/plain; charset=utf-8", 404)
            return
        self._send(target.read_bytes(), _TYPES.get(target.suffix, "application/octet-stream"))

    def do_POST(self):
        if not _token_ok(self):
            self._json({"error": "unauthorized"}, 401)
            return
        path = self.path.split("?", 1)[0]
        monitor_game = next((game for game in monitor_accounts.GAMES if path == f'/api/{game}-monitor'), None)
        local_action = path.rsplit('/', 1)[-1]
        local_game = next((game for game in local_rsi.GAMES if path == f"/api/games/{game}/{local_action}"), None)
        if local_action not in ('local-rsi', 'stop-local-rsi', 'replan-local-rsi'):
            local_game = None
        if (upload_control.monitoring_only() and path != '/api/upload-control' and not monitor_game
                and not (local_game and (local_action == 'stop-local-rsi' or upload_control.local_rsi_enabled(local_game)))):
            self.close_connection = True
            self._json({"error": "Monitoring-only mode allows dashboard and evidence reads."}, 409)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > 2_000_000:
            self._json({"error": "empty or oversized request"}, 400)
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._json({"error": "invalid JSON"}, 400)
            return
        if local_game:
            origin = self.headers.get("Origin")
            if origin and origin != "http://" + self.headers.get("Host", ""):
                self._json({"error": "Open the dashboard directly to control local RSI."}, 403)
                return
            if not isinstance(payload, dict) or payload.get("game") != local_game:
                self._json({"error": "URL game and request game must match."}, 400)
                return
            try:
                if local_action == 'replan-local-rsi':
                    job = local_rsi.request_replan(STATE, local_game, payload.get('basis'))
                else:
                    action = local_rsi.stop if local_action == 'stop-local-rsi' else local_rsi.start
                    job = action(STATE, local_game)
            except ValueError as exc:
                self._json({"error": str(exc)}, 409)
            except OSError:
                self._json({"error": "Could not save the local RSI request."}, 500)
            else:
                self._json({"ok": True, **job}, 202)
            return
        if path == "/api/improve":
            self._handle_improve(payload)
            return
        if path == '/api/racing-proposal-replay':
            from coach import racing_proposal_replay
            try:
                replay = racing_proposal_replay.prepare(STATE)
            except FileNotFoundError as exc:
                error = 'The proposal needs its saved winner, weather trace and baseline for a replay.' if exc.filename else str(exc)
                self._json({'error':error}, 404)
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
                self._json({'error':'The Mac sim could not prepare the proposal replay.'}, 422)
            else:
                self._json(replay)
            return
        if monitor_game:
            origin = self.headers.get('Origin')
            if origin and origin != 'http://' + self.headers.get('Host', ''):
                self._json({'error':'Open the dashboard directly to select a monitoring account.'}, 403)
                return
            if not isinstance(payload, dict) or not isinstance(payload.get('account'), str):
                self._json({'error':'Choose a monitoring account.'}, 400)
                return
            try:
                pending = monitor_accounts.request(_ui_cfg or load_service(), STATE, monitor_game, payload['account'])
            except ValueError as exc:
                self._json({'error':str(exc)}, 400)
                return
            except OSError:
                self._json({'error':'Could not save the monitoring account.'}, 500)
                return
            self._json({'ok':True, 'pending':bool(pending)}, 202)
            return
        if path == '/api/upload-control':
            origin = self.headers.get('Origin')
            if origin and origin != 'http://' + self.headers.get('Host', ''):
                self._json({'error':'Open the dashboard directly to change upload controls.'}, 403)
                return
            if not isinstance(payload, dict) or not (
                (type(payload.get('paused')) is bool and 'account' not in payload)
                or (isinstance(payload.get('account'), str) and 'paused' not in payload)
            ):
                self._json({'error':'Choose an upload account or whether uploads are paused.'}, 400)
                return
            monitoring = upload_control.monitoring_only()
            if monitoring and payload.get('paused') is False:
                self._json({'error':'The operator monitoring hold requires publication to stay paused.'}, 409)
                return
            if not monitoring and not upload_control.runtime_ready(_coach_pid()):
                self._json({'error':'Restart the coach to activate upload controls.'}, 409)
                return
            try:
                control = (upload_control.set_paused(payload['paused']) if 'paused' in payload
                           else upload_control.select_account(payload['account']))
            except ValueError as exc:
                self._json({'error':str(exc)}, 400)
                return
            except OSError:
                self._json({'error':'Could not save upload controls.'}, 500)
                return
            self._json({'ok':True, **control})
            return
        if path == '/api/model-provider':
            origin=self.headers.get('Origin')
            if origin and origin!='http://'+self.headers.get('Host',''):
                self._json({'error':'Cross-origin provider changes are not allowed'},403);return
            from coach import model_switch
            try:self._json({'ok':True,'pending':model_switch.request(payload.get('profile'),payload.get('model_slot','1'))})
            except ValueError as exc:self._json({'error':str(exc)},400)
            return
        if path.startswith("/api/games/") and path.rsplit("/",1)[-1] in ("improve", "upload", "test-upload", "session", "stop-session"):
            game = path.split("/")[3]
            if not isinstance(payload, dict) or payload.get("game") != game:
                self._json({"error": "URL game and request game must match"}, 400)
                return
            if path.endswith("/upload"):
                self._handle_upload(payload)
            elif path.endswith('/test-upload'):
                self._handle_test_upload(payload)
            elif path.endswith('/session') or path.endswith('/stop-session'):
                try:
                    action = 'session_stop' if path.endswith('/stop-session') else 'session_start'
                    req = manual_jobs.enqueue(game, request_id=payload.get('request_id'), action=action)
                    self._json({'ok':True, 'queued':True, **req})
                except ValueError as exc:
                    self._json({'error':str(exc)}, 409)
            else:
                self._handle_improve(payload)
            return
        if path != "/api/chat":
            self._json({"error": "unknown endpoint"}, 404)
            return
        if not isinstance(payload.get("messages"), list) or not payload["messages"]:
            self._json({"error": "messages required"}, 400)
            return
        with _chat_lock:
            _stream_chat(self, payload)

    def _handle_improve(self, payload: dict) -> None:
        """Queue an on-demand sim + improvement. The coach consumes the flag in its
        own tick, so state is never mutated from two processes at once."""
        game = payload.get("game")
        if game not in ("racing", "fps"):
            self._json({"error": "game must be racing or fps"}, 400)
            return
        request_id = payload.get("request_id")
        if request_id is not None and (not isinstance(request_id, str) or len(request_id)>100):
            self._json({"error": "invalid request id"}, 400)
            return
        try:
            req = manual_jobs.enqueue(game, False, request_id, action="improve")
        except ValueError as exc:
            self._json({"error": str(exc)}, 409)
            return
        except OSError as exc:
            self._json({"error": f"could not queue request: {exc}"}, 500)
            return
        self._json({"ok": True, "queued": True, **req})

    def _handle_test_upload(self, payload: dict) -> None:
        from coach.agx import AgxError
        from coach import upload_test

        origin = self.headers.get('Origin')
        if origin and origin != 'http://' + self.headers.get('Host', ''):
            self._json({'error': 'Open the dashboard directly to test an upload.'}, 403)
            return
        game = payload['game']
        if game not in ('racing', 'fps'):
            self._json({'error': 'Choose FPS or Racing.'}, 400)
            return
        try:
            upload_control.require_allowed()
            state = json.loads(monitor_accounts.state_path(STATE, game).read_text())
            result = upload_test.submit(load_service(), game, state, payload.get('draft_id'),
                                        payload.get('bundle_sha256'), payload.get('api_key'), payload.get('agent_id'))
        except AgxError as exc:
            error = f'AGX rejected the test request (HTTP {exc.status}).' if exc.status else 'Could not reach AGX or confirm the test bundle.'
            self._json({'error': error}, 502)
        except (ValueError, upload_control.UploadsPaused) as exc:
            self._json({'error': str(exc)}, 400)
        except (OSError, KeyError, zipfile.BadZipFile):
            self._json({'error': 'The prepared submission ZIP or local upload ledger is unavailable.'}, 409)
        else:
            self._json({'ok': True, **result})

    def _handle_upload(self, payload: dict) -> None:
        game, selected_id = payload.get("game"), payload.get("draft_id")
        if game not in ("racing", "fps"):
            self._json({"error": "game must be racing or fps"}, 400)
            return
        try:
            upload_control.require_allowed()
            state = json.loads(monitor_accounts.state_path(STATE, game).read_text())
            draft = draft_view(state)
            if not draft or not draft["ready"] or draft["id"] != selected_id:
                self._json({"error": "Select the current validated draft before uploading."}, 409)
                return
            req = manual_jobs.enqueue(game, True, payload.get("request_id"), action="upload", draft_id=selected_id,
                                      target_account=upload_control.target())
        except (ValueError, upload_control.UploadsPaused) as exc:
            self._json({"error": str(exc)}, 409)
            return
        except OSError as exc:
            self._json({"error": f"could not queue upload: {exc}"}, 500)
            return
        self._json({"ok": True, "queued": True, **req})

    def log_message(self, fmt, *args):
        return


def _lan_ip() -> str:
    import socket
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("10.255.255.255", 1))
        return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        probe.close()


def serve(port: int = PORT) -> None:
    global _ui_cfg
    _ui_cfg = load_service()
    host = _ui_cfg.ui_host
    if host not in ("127.0.0.1", "localhost", "::1") and not _ui_cfg.ui_token:
        raise SystemExit("UI_HOST is not loopback: set UI_TOKEN in .env before exposing the console.")
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    gate = " (access token required)" if _ui_cfg.ui_token else ""
    if host in ("0.0.0.0", "::"):
        print(f"oMLX console at http://127.0.0.1:{port} and http://{_lan_ip()}:{port}{gate}", flush=True)
    else:
        print(f"oMLX console at http://{host}:{port}{gate}", flush=True)
    server.serve_forever()
