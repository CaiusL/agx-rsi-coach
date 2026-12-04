# Operational & Validation Reference

Detailed workflows, validation rules, simulator diagnostics, and local commands for AGX RSI Coach. For quick setup and high-level usage, see [`README.md`](../README.md).

## Operational Workflows & Release Mechanics

- **Local trial directories:** Use `state/experiments/racing/` and `state/experiments/fps/` for new local trials. `racing-pace-research --run` writes attempts under `state/experiments/racing/pace-research/` (saving tested source, strategy, result, and exact ZIP when full validation passes). For a one-off traffic replay, pass `--output state/experiments/racing/RUN/result.json` to `racing-traffic`. The kit-simulation cache lives under `state/cache/kit-sim/`.
- **Pinning a manual FPS build:** After a manual FPS release, run `python -m coach pin-fps-plan state/experiments/fps/TRIAL_DIRECTORY` pointing at the directory with `candidate.zip` or `qualified.zip`, `agx-receipt.json`, and `qualification.json`. It checks ZIP and qualification hashes against the admission/activation receipt and updates the harness reference with no AGX request.
- **Monitored-account adoption:** **Monitoring accounts** selects which accounts supply matches and research baselines for FPS and Racing. Switches apply between coach cycles; results and drafts are stored per account, and switching requires a fresh timed session. For a manual upload whose ZIP is absent from the local release store, save it at `state/releases/by-sha256/<bundle-sha256>.zip` or run `python -m coach register-archive PATH`. Once a monitored FPS upload has both a verified own-seat replay and its exact local ZIP passing all runtime and preservation gates, FPS automatically adopts that verified build's gameplay runtime as publishable while keeping `agent.py`, helpers, and weights frozen. Local review runs (`--local` / `state/fps-local-research/`) remain non-publishable.
- **Submission accounts & pause control:** The **Uploads** panel picks the submission account (`AGX_API_KEY`, `AGX_API_KEY_2`, `AGX_API_KEY_3`). **Pause all uploads** blocks automatic, manual, and test submissions while both games keep polling results and authorized research continues. Resuming invalidates old queued requests and requires fresh preflight.
- **Singleton publisher & isolated worker:** The singleton coach owns publication and canonical state while one isolated worker handles model generation. A shared worker lock prevents overlapping FPS/racing calls and survives coach restarts. Release confirmation keeps the saved bundle ID, stage, hash, and idempotency keys for reconciliation; uncertain remote results are not blindly retried.
- **`round_authority` reservations:** A `round_authority` reservation can pin an explicitly direct-authored draft until a round starts, blocking model generation and rejecting mismatched uploads while keeping the scheduled release.
- **Harness model switching (`QWEN_*`):** The **Harness model** panel switches both games between local oMLX and API models configured by `QWEN_API_KEY`, `QWEN_BASE_URL`, `QWEN_MODEL_1`, and `QWEN_MODEL_2` in `.env` (`Use Qwen API` / `Use local oMLX`). Switches wait for any active call to finish; credentials stay out of browser responses and selection files. See the provider's [endpoint documentation](https://help.aliyun.com/en/model-studio/base-url).
- **Daily upload cap & counted series:** A positive `AGX_MAX_UPLOADS_PER_DAY` sets a UTC daily cap per API key shared by FPS and Racing across manual, test, and scheduled uploads (`0` or unset disables it). Setting `COUNTED_START_AT` (e.g. `2026-11-15T00:00:00+08:00`) separates earlier trial results from counted match totals and streaks.
- **Snapshot exports & raw retention:** Reviewed snapshots export to ignored `state/releases/<series>/` with reproducible ZIP bytes, versioned files, and a checksum manifest. Setting `state/retention.json` to `{"mode":"latest_per_game"}` retains raw logs only for each game's latest verified match after writing Markdown summaries under `state/match-history/<game>/`.

## Validation Modes (`strict` vs `experimental`) & Improvement Plans

Admission policy is configured per game in ignored `state/validation-policy.json`:

```json
{"games":{"fps":"experimental","racing":"experimental"}}
```

Without this file, `strict` mode applies.

- **Always blocking (both modes):** Source/package identity, import/init/API contract, legal finite actions, map/asset binding, and available recorded-input compatibility (uncaught exceptions and invalid returns block; missing replay data is labeled **compatibility unknown**). Publication schedules, immutable artifacts, duplicate checks, quotas, and remote AGX admission rules always apply.
- **Experimental mode behavior:** Tactical fixtures, synthetic aim/navigation thresholds, simulated regressions, missing behavioral evidence, lack of measured gain, and simulator-based incumbent ranking become advisory warnings rather than upload vetoes. Preflight checks API/package and available real-input compatibility.
- **Persistent improvement plans:** Both games use a persistent plan per evidence set: one comprehensive diagnosis names an objective and first experiment plus up to two optional `next_jobs`. Each job runs targeted repair on actual rejection feedback without discarding planning every third failure. Comprehensive diagnosis leaves output tokens uncapped for the model/server (up to 10-minute network wait; no `thinking_budget`), while compact artifact/repair calls use bounded token allowances ([DeepSeek API reference](https://www.alibabacloud.com/help/en/model-studio/deepseek-api)).
- **Independent match observation:** Completed own-match analysis stays independent of future activation boundaries; verified trace identities attribute played settings from immutable release archives. Queue timing estimates are derived from completed cycles.

## Own-Seat Exports, Public Recordings & Awareness Diagnostics

- **Authorized exports:** The coach fetches own-seat logs via `GET /api/v1/python-submissions/jobs/{match_id}/training.jsonl?seat={zero_based_seat}` (handling `202` + `Retry-After` and verifying seat, row/byte counts, and decision-byte SHA-256) and bulk public exports (`frames`, `events`, `static`) under `/api/v1/python-submissions/recordings/{match_id}/`. Public replay is strictly post-match evidence.
- **FPS leader movement references:** Stored compactly in `state/route-learning/fps.json` (up to 3 summaries per exact map ID), comparing our seat against the match top fragger across roles, spawn dwell, departure, path length, and holds.
- **Awareness scoring & rankings:**
  - **FPS:** Prioritizes closing the kill gap to the top fragger (`80 * own/top_kills + 20` if tied/sole top; all-zero matches score `0`; death reduction alone earns no reward; bomb objectives stay protected). Confirmed kills, deaths, and explicitly attributed assists remain distinct (`?` when unattributed).
  - **Racing:** Prioritizes completed laps, then control-line order, with `floor(90% * winner_laps)` classification. Dry finishers require two different dry compounds; eligible retirees keep lap-based rank, while deadline-running cars stay unfinished.
- **Cached map diagnostics:** Stored under `state/awareness/maps`. FPS checks public directed spawn-to-site routes (0.9 m center-ray contour assumption); Racing aligns incidents/retirements with local width, curvature, grade, banking, and pre-event telemetry.
- **Map profiles:** Optional `map_profiles` in `strategy.py` apply per-map FPS settings (requiring verified map-ID detection/consumption) and per-track Racing controller/stop overrides, while global sealed car fields (`fuel`, wings, start tyres) remain global.

## Racing Calibration, Driver Revisions & Track Profiles

See also [`racing/RACING_RSI.md`](../racing/RACING_RSI.md).

- **Local transition & trajectory evaluation:** Evaluates short closed-loop braking, cornering, and recovery transitions derived from verified own-seat logs, separated by circuit, wetness, compound, and car design. Older matches train the model while the current match is held out. The model freezes weather/tyres and does not simulate damage, opponents, pits, or full races.
- **CPU-only baseline preparation:** Runs independently of the shared model worker so long FPS calls do not delay Racing calibration. Measured local candidates must still beat the incumbent on shared scenarios.
- **Driver-code & `track_profile` experiments:** One lever or existing `Driver` method per experiment (preserving setup during driver edits) or bounded public-geometry path/speed searches (`track_profile`). Driver revisions store immutable dispatcher + driver snapshots and compile into standard `agent.py` + `formula_driver.py` (with `formula_pace.py` split when needed). Acceptance replays verified own-seat logs for bounds, track binding, and exceptions.
- **Non-finish recovery:** Consecutive DNF diagnosis receives failure reason/phase, pre-retirement telemetry, field finisher counts, and same-track/weather finishing references, requiring a mechanism hypothesis, tradeoff, falsifier, and cross-track risk. Bounded one-lever exploration from observed concerns is allowed when confounded, with uncertainty disclosed.

## FPS Tactical Planning, Navigation & `fpssim` Simulator Integration

See also [`fps/docs/FPS_FOUNDATION_AND_RSI.md`](../fps/docs/FPS_FOUNDATION_AND_RSI.md).

- **Schema 4 tactical planner (`fps_plan_workflow`):** Uses the exact played ZIP and healthy own-seat export (requires `>= 2` supporting rounds for a tactical cue):
  - **L1:** Single field change on the played map.
  - **L2:** Paired same-side site assignment + departure delay.
  - **L3:** Foundation failure record + reproducible test for operator review.
  - Win/draw/strong-individual-contribution builds enforce caution (corroboration + paired benefit, or dominating admissible paired gain in `experimental` mode).
- **Replay & deterministic behavioral checks:** Candidates replay up to 5 verified traces chronologically in subprocesses (with a 2-trace held-out validation split when `>= 3` traces exist). Covers one-step angular control, firing discipline (by count over identical observations), blocked shortcuts, collision jitter, crouched/partial visibility, sustained MP9 contact, `aim_punch`, and objective access. Failing-contract repairs can stage as **offline contract repairs** if they pass gates with no regressions; objective diagnoses require carrier evidence.
- **Optional `fpssim` package & navigation checks:**
  - Install: `python3 -m coach fps-engine --install /path/to/fpssim-release.tar.gz` (Awpy Dust2/Mirage triangle meshes via `tools/mirage_awpy_fetch.py` and `tools/mirage_build_mesh.py` under `state/simulators/fpssim-data/assets/`).
  - Measure: `python3 -m coach fps-engine --check` runs whole-map **60-scenario** diagnostics (5 maps, T/CT spawn/mid/retake routes, 40 s fuse).
  - Navigator & assets: `fps/runtime/agent.py`, `nav_geometry.py`, `nav_budget.py`, and `python -m coach.fps_navigation_assets` (rebuilds `fps/assets/navigation.npz`). Exact-map ground-transit probe honors `state/awareness/fps-navigation-focus.json`; disconnected layers remain diagnostic.
  - Reproducible navigation comparison: `python -m coach.fps_navigation_experiment --baseline BASELINE.py --candidate fps/runtime/agent.py --book STRATEGY.json` (writes to `state/experiments/fps/`, supports `--output`, `--map`, `--case`).
  - Live CPU budget check: `python -m coach.fps_live_budget --baseline BASELINE_DIR --candidate CANDIDATE_DIR --trace OWN_SEAT.jsonl` (1 s first-callback allowance, 50 ms subsequent callbacks across map/side switches). Release preflight runs candidate-only checks automatically.
  - Adopting navigation repair: `python -m coach stage-fps-navigation state/experiments/fps/EXPERIMENT` queues verified navigation repairs into `next_draft` without changing upload scheduling.
- **Encounter & angular cues:** Closed-loop sound-to-camera and near-cue audits (eval v10) check mirrored directions, gap cohorts, and `0.95 rad` fallback cones without crediting raw firing counts.
- **Optional frozen hybrid `nav_ml.py` & historical ML commands:** Checkpoints live in `state/ml/fps/` and `fps/assets/nav-ml/`; calibration bounds default to 90 s / 256 trials (caps 300 s / 512 trials). ML training never auto-updates uploaded bundles. Historical CLI commands:
  ```sh
  python3 -m coach ml-status --archive
  python3 -m coach ml-engine
  python3 -m coach ml-kit
  python3 -m coach ml-sim
  python3 -m coach ml-train # enables the Racing adviser
  python3 -m coach.fps_ml_navigation_experiment --calibration-seconds 90 --max-trials 256
  ```

## FPS Utility-Assisted Entry & Code Quality Review Skill

- **Utility-assisted entry & peek zones:** Catalog of floor/cover peek regions downloadable at `/api/fps-peek-zones.json` and packaged as `weights/fps_peek_zones.npz`. Harness supports `rsi-fps-5.5` canonical `throw` IDs, `throw_state` (`idle/prime/release/cancel`), and `throw_mode` (`full/lob/drop`). Paired 12-case entry probe measures detonation, occlusion/flash exposure, and objective access against a no-effect control.
- **Code quality review skill:** Criteria live in [`skills/agx-code-quality/SKILL.md`](../skills/agx-code-quality/SKILL.md). FPS runs an initial review plus one every 3 distinct completed AGX matches (keyed by source, strategy, and skill SHA-256). Racing driver authoring receives the racing section separately from independent validation. Findings are advisory feedback for future prompts.

## Reproduce the Reviewed FPS v87 Repair

The [v87 replay repair plan and evidence](../fps/docs/FPS_LOSS_REPAIR_2026_11_30.md) documents weapon-selection, combat-tracking, and navigation fixes from reviewed Molo and Nevaio losses. Build its exact local candidate using a locally supplied v87 ZIP (does not upload to AGX or alter runtime pins):

```bash
python -m coach.fps_loss_repair \
  --reference /path/to/original-v87.zip \
  --output /tmp/fps-v87-loss-repair
```
