"""Local-simulation evidence for the reflection loop.

Runs the AGX kit simulator on the CURRENT track/map and compares the estimate
against the winner's measured best, so oMLX can verify a proposed change against
physics and the field rather than rank numbers alone.

The sim is a calibrated approximation, NOT the platform engine: racing is a
particle lap model fitted to our own pace, FPS is a 2D route/visibility search
with no shooting. Its objective is never a platform score. Any failure returns
"" so a round is never blocked.
"""
from __future__ import annotations

import importlib.util
import hashlib
import json
from functools import lru_cache
from pathlib import Path
import numpy as np
from coach.strategies import effective_racing_book

ROOT = Path(__file__).resolve().parents[1]
KITS = {"racing": ROOT / "racing/agx-racing-kit", "fps": ROOT / "fps/agx-fps-kit"}
OUT = ROOT / "state" / "cache" / "kit-sim"
LEGACY_OUT = ROOT / "sim" / "out"
_STATIC = "/api/v1/python-submissions/recordings/{mid}/replay/streams/public_static/chunks/0"

_mods: dict = {}
_ids: dict = {}


def _kit(game: str):
    if game not in _mods:
        path = KITS[game] / "sim" / "optimize.py"
        spec = importlib.util.spec_from_file_location(f"kit_{game}", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _mods[game] = mod
    return _mods[game]


def _params(game: str) -> dict:
    return json.loads((ROOT / game / 'sim' / 'params.json').read_text())["parameters"]


def current_id(client, game: str, focus: dict) -> str | None:
    """Track id (racing) or map name (fps) from the match's public_static, cached."""
    mid = (focus or {}).get("match_id")
    if not mid:
        return None
    if mid in _ids:
        return _ids[mid]
    try:
        _s, _h, body = client.get(_STATIC.format(mid=mid))
    except Exception:
        return None
    val = None
    for line in body.decode("utf-8", "replace").splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if game == "racing":
            val = ((rec.get("metadata") or {}).get("track") or {}).get("id")
        else:
            raw = (rec.get("map") or {}).get("id") or ""
            val = raw.split("-")[0] or None
        if val:
            break
    _ids[mid] = val
    return val


def _cached_result(filename, identity, expected):
    for folder in (OUT, LEGACY_OUT):
        try:
            data = json.loads((folder / filename).read_text())
            if isinstance(data, dict) and data.get(identity) == expected:
                return data
        except (OSError, ValueError):
            pass
    return None


def _cached(game: str, key: str, run, params=None):
    """Reuse a kit result when its parameters still match."""
    params = _params(game) if params is None else params
    filename = f"{key}.result.json"
    cached = _cached_result(filename, "parameters", params)
    if cached is not None:
        return cached
    data = run()
    try:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / filename).write_text(json.dumps(data, default=float))
    except Exception:
        pass
    return data


RACING_SCENARIOS = (("dry", 0.0), ("damp", 0.5), ("wet", 0.95))


def _racing_inputs(track):
    npz = KITS["racing"] / "data" / f"racing-{track}.mapdata.npz"
    if not npz.exists():
        raise ValueError("Unknown track")
    params = json.dumps(_params("racing"), sort_keys=True)
    signature = hashlib.sha256(npz.read_bytes() + params.encode()
        + json.dumps(RACING_SCENARIOS).encode() + (KITS["racing"] / "sim/optimize.py").read_bytes()).hexdigest()
    return npz, params, signature


@lru_cache(maxsize=3)
def _weather_profiles(npz, params_json, signature):
    """Reuse the same kit runs for both books. The signature includes map and kit bytes."""
    params = json.loads(params_json)
    profiles = []
    for name, wetness in RACING_SCENARIOS:
        grip = 1.0 - 0.45 * wetness
        scenario = dict(params, lateral=params["lateral"] * grip, brake=params["brake"] * grip)
        result, arrays = _kit("racing").optimize(npz, scenario)
        row = {"scenario": name, "wetness": wetness,
               "shared_context_lap_s": round(float(result["estimated_lap_seconds"]), 3)}
        profiles.append((row, arrays))
    return profiles


def racing_scenarios(track: str) -> dict:
    """One fixed weather grid shared by every book, independent of the latest weather."""
    inputs = _racing_inputs(track)
    signature = inputs[2]
    filename = f"racing-{track}-weather-grid-v2.result.json"
    cached = _cached_result(filename, "signature", signature)
    if cached is not None:
        return cached
    rows = [row for row, _ in _weather_profiles(*inputs)]
    data = {"signature": signature, "track": track, "scenarios": rows,
            "kind": "fixed-physics steady-state flying-lap context, not a full weather-transition race",
            "models_strategy_effects": False,
            "unsupported_strategy_fields": "ALL book fields, including fuel, wings and controller gains"}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / filename).write_text(json.dumps(data, indent=2))
    return data


def _speed_target_probe(track, baseline, candidate):
    inputs = _racing_inputs(track)
    with np.load(inputs[0], allow_pickle=False) as map_data:
        length = float(map_data['track_length_m'].item())
    rows = []
    for scenario, arrays in _weather_profiles(*inputs):
        stations, speed = arrays['stations'], arrays['speed']
        # Driver.act samples these two stations before applying traffic, tracking
        # and pit caps. Use identical kit speeds/locations for the paired probe.
        def target(book):
            preview = np.interp(stations + speed * book['preview'], stations, speed, period=length)
            latency = np.interp(stations + speed * book['latency'], stations, speed, period=length)
            return np.minimum(preview, latency)
        delta = target(candidate) - target(baseline)
        rows.append({'scenario': scenario['scenario'], 'stations': int(len(stations)),
                     'changed_stations': int(np.count_nonzero(abs(delta) > 1e-6)),
                     'increased_target_stations': int(np.count_nonzero(delta > 1e-6)),
                     'decreased_target_stations': int(np.count_nonzero(delta < -1e-6)),
                     'mean_target_delta_mps': round(float(delta.mean()), 5),
                     'max_abs_target_delta_mps': round(float(np.max(abs(delta))), 5)})
    return {'fields': ['preview', 'latency'], 'scenarios': rows,
            'interpretation': 'Deltas are candidate minus baseline: positive means a HIGHER commanded pre-cap target, '
                              'negative means LOWER. A smaller preview is not inherently more conservative. '
                              'On a falling speed-reference segment, looking less far ahead can raise the target. '
                              'Reconcile these measured signs with the hypothesis; neither direction proves a lap-time or safety effect.',
            'scope': 'Change in pre-cap target speed at identical kit stations and speeds. '
                     'Actual traffic, tracking, pit caps, vehicle response and lap outcomes are unmeasured.'}


def racing_assessment(track: str, baseline: dict, candidate: dict) -> dict:
    """Compare effective settings on a matched track; label observable control effects."""
    changed = {k: {"baseline": baseline.get(k), "candidate": candidate.get(k)}
               for k in set(baseline) | set(candidate)
               if k not in ("name", "thesis") and baseline.get(k) != candidate.get(k)}
    grid = racing_scenarios(track)
    base = effective_racing_book(baseline, track)
    trial = effective_racing_book(candidate, track)
    effective = {k: {'baseline': base.get(k), 'candidate': trial.get(k)} for k in sorted(set(base) | set(trial))
                 if k not in ('name', 'thesis') and base.get(k) != trial.get(k)}
    result = {"track": track, "baseline_name": base.get("name"), "candidate_name": trial.get("name"),
              "changed": changed, "effective_changes": effective, "shared_weather_grid": grid["scenarios"],
              "unmodelled_fields": sorted(set(effective) - {'preview', 'latency'}),
              "predicted_delta_s": None, "rankable_by_simulation": False,
              "reason": "The weather grid uses a shared optimized line. Strategy-dependent lap time and finish probability require match validation."}
    if set(effective) & {'preview', 'latency'}:
        result['speed_target_probe'] = _speed_target_probe(track, base, trial)
    return result


def _racing(track: str, focus: dict) -> str:
    grid = racing_scenarios(track)
    facts = ((focus or {}).get("recording") or {}).get("facts") or {}
    lines = [
        "Local simulation: MATCHED WEATHER CONTEXT, not a strategy evaluator.",
        "A and B mean baseline and experiment. They are NOT separate wet/dry presets.",
        "Use the SAME book across all scenarios below; consider BOTH dry and wet tradeoffs.",
        "These are steady-state flying-lap approximations; they do not simulate a full dry-to-wet race.",
    ]
    for row in grid["scenarios"]:
        lines.append(f"  {track} {row['scenario']}: wetness {row['wetness']:.2f}, shared context lap {row['shared_context_lap_s']:.1f}s.")
    lines += [
        "MODEL LIMIT: this simulator does NOT read fuel_load_kg, front_wing, rear_wing, any other car book value, or controller gains.",
        "Its scenario numbers are shared context for baseline AND candidate; an unchanged estimate is NOT proof a car field is inert.",
        "Fuel and wings ARE applied to the real engine through design.json. Their causal effects remain unmeasured here; do not invent a predicted gain.",
        "Physics parameters were fitted to Parkland dry laps; other tracks and wet scenarios are extrapolations, not engine scores.",
        f"Observed latest weather only: start {facts.get('weather_start')}, wet {facts.get('wet_race')}, peak {facts.get('max_track_wetness')}. This does not change the scenario grid.",
    ]
    ours = facts.get("qualifying_s")
    fastest = facts.get("next_qualifying_s")
    if ours is not None:
        lines.append(f"Our recorded qualifying: {ours:.3f}s; fastest other qualifying: {fastest}. Qualifying weather is not matched to these scenarios, so no sim-versus-qualifying gain is inferred.")
    return "\n".join(lines)


def _fps(mapname: str, focus: dict) -> str:
    js = KITS["fps"] / "data" / f"fps-{mapname}.mapdata.json"
    if not js.exists():
        return ""
    lines = ["Local simulation CONTEXT ONLY (map route estimates; does not run the candidate agent; no shooting):"]
    params = _params('fps')
    calibration = ((focus.get('training') or {}).get('calibration') or {})
    speed = (calibration.get('parameters') or {}).get('move_speed_mps')
    if (focus.get('training') or {}).get('status') == 'verified' and isinstance(speed,(int,float)) and speed > 0:
        params = {**params,'move_speed_mps':speed}
        lines.append(f'  Route speed uses our verified input-log motion envelope {speed:.3f} m/s ({calibration.get("pairs")} pairs); reaction time remains an estimate.')
    for site in ("A", "B"):
        res = _cached("fps", f"fps-{mapname}-{site}",
                      lambda s=site: _kit("fps").optimize(js, params, s), params=params)
        if res.get("reachable"):
            rs = res.get("route_seconds") or [0, 0]
            lines.append(
                f"  site {site}: attack route {rs[0]:.0f}s, defend route {rs[1]:.0f}s, "
                f"spawn-to-site line of sight {res.get('line_of_sight')}."
            )
        else:
            lines.append(f"  site {site}: grid disconnected in this approximation (verify in logs).")
    facts = ((focus or {}).get("recording") or {}).get("facts") or {}
    wins = facts.get("round_wins")
    if wins is not None:
        lines.append(
            f"  Match winner: team {facts.get('match_winner')}; final round_wins {wins}. "
            f"Our plants landed at sites {facts.get('our_plant_sites') or 'none'}."
        )
    return "\n".join(lines)


def sim_insight(client, game: str, focus: dict) -> str:
    """Simulation + winner-comparison block for the reflection. Empty on any failure."""
    try:
        if client is None or game not in ("racing", "fps"):
            return ""
        ident = current_id(client, game, focus)
        if not ident:
            return ""
        return _racing(ident, focus) if game == "racing" else _fps(ident, focus)
    except Exception:
        return ""
