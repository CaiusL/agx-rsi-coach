# AGX RSI Coach

[Racing research workflow, controls, and verification](racing/RACING_RSI.md) describes the evidence-driven champion–challenger harness.

A local strategy-improvement harness for [AGX](https://agx.cool/) racing and FPS competitions. It reads your match feedback, asks a language model for a focused revision, validates the result, and keeps a local draft before releasing it to AGX.

Use **oMLX**, **OpenAI**, **OpenRouter**, or another **OpenAI-compatible Chat Completions API**. The submitted game agents never call the language model during a match.

## Setup

Requires **Python 3.11+** on **macOS or Linux**. Process locks and session deadline timers use POSIX APIs. oMLX is optional; hosted model APIs work on either OS.

```bash
git clone https://github.com/CaiusL/agx-rsi-coach.git
cd agx-rsi-coach
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Register for your competitions on AGX and put your own account API key in `.env` as `AGX_API_KEY`. Registration happens on the AGX website. Choose a model provider below, then check the installation:

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q -rs
python -m coach self-check
```

The repository includes the public racing template and validated track assets. Checks do not require the original developer's account, local history, or `state/` directory.

Use the test command above so the test package installs its isolation first: model traces go to temporary storage, and an unmocked model request fails locally before reaching a provider. Unit tests never generate real model responses or write model-call entries into the running dashboard.

### Reproduce the reviewed FPS v87 repair

The [v87 replay repair plan and evidence](fps/docs/FPS_LOSS_REPAIR_2026_11_30.md)
describe the weapon-selection, combat-tracking, and navigation fixes from the
reviewed Molo and Nevaio losses. Build its exact local candidate using the
original v87 ZIP supplied locally:

```bash
python -m coach.fps_loss_repair \
  --reference /path/to/original-v87.zip \
  --output /tmp/fps-v87-loss-repair
```

This produces a candidate ZIP, repaired executable source, and hash manifest.
The original source and replay exports are not distributed with the patch.
The command does not upload to AGX or change the protected runtime selection.

## Choose a model provider

Edit `.env`, then restart the coach and dashboard. Change the base URL, model ID, and key together.

**oMLX:** start a compatible local server and choose a model installed on your machine.

```dotenv
LLM_PROVIDER=omlx
LLM_BASE_URL=http://127.0.0.1:8000/v1
LLM_MODEL=Qwen3.8-27B-4bit
LLM_API_KEY=
```

**OpenAI:** choose a Chat Completions model available to your account.

```dotenv
LLM_PROVIDER=openai
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=your-model-id
LLM_API_KEY=your-api-key
```

**OpenRouter:** use its provider/model identifier.

```dotenv
LLM_PROVIDER=openrouter
LLM_BASE_URL=https://openrouter.ai/api/v1
LLM_MODEL=provider/model-id
LLM_API_KEY=your-api-key
```

For other services, use `LLM_PROVIDER=openai_compatible` with their Chat Completions base URL, model and API key. Direct Anthropic Messages endpoints need a compatible gateway.

Hosted adapters omit oMLX-only `top_k` and `chat_template_kwargs`. OpenAI uses `max_completion_tokens` and omits sampling by default for broad reasoning-model compatibility. Other compatible APIs use `max_tokens`. Override `LLM_TOKEN_FIELD` or `LLM_SEND_SAMPLING` only if your model supports those parameters. Hosted providers never automatically fall back to local Qwen models. Explicit optional fallbacks use comma-separated `LLM_FALLBACK_MODELS`.

Existing `OMLX_*` settings remain supported for oMLX installations. API keys stay on the backend and are not returned to the dashboard.

See the [OpenAI Chat Completions reference](https://developers.openai.com/api/reference/resources/chat) and [OpenRouter reference](https://openrouter.ai/docs/api_reference/overview) for model-specific support. API connectivity alone does not guarantee a model can generate valid game agents.

## Run

Start one coach:

```bash
python -m coach run
```

In a second terminal, activate the same environment and start the dashboard:

```bash
python -m coach ui
```

Open **http://127.0.0.1:8765**. New installations start under manual control: starting the service alone does not generate proposals or upload submissions.

The **Next submission** panel, between Round & activity and Racing, shows each game's selected version, scheduled upload time and exact prepared ZIP. Expand its file list to inspect source files or download packaged assets. Frozen round selections and following-round drafts are labelled separately. Viewing or downloading these files does not upload them to AGX.

- **Run sim + improve** starts a per-game session. After **two completed competition matches** since that game's last bundle upload, it can release one validated draft **12 minutes before the next published round**. A first submission can enter without prior matches.
- One minute before release, the coach saves the selected validated submission. Research continues in a separate worker, including during upload and the match. Later passing revisions are retained for the next round and checked against its latest evidence before publication.
- Failed or functionally repeated proposals use bounded retry backoff rather than ending research at cutoff. There is no fixed iteration limit. Network/model-service failures use separate backoff and do not consume the strategy no-progress count.
- **Stop session** cancels further research and scheduled uploading. An in-flight model call finishes locally; its result cannot replace the stopped selection or publish itself.
- **Upload to AGX** submits the selected snapshot immediately. A confirmed manual upload completes the current round's publication; enabled research continues for the next round. A stale selection or rejected manual upload leaves its schedule active.
- **Test upload** sends the selected ZIP to a separate dummy AGX account for admission. Paste its API key and optionally reuse an existing dummy agent ID. The coach records the attempt under the dummy account's key.

The dashboard's **Uploads** panel selects the submission account for both games from `AGX_API_KEY`, `AGX_API_KEY_2` and `AGX_API_KEY_3`. The short comment immediately above each key is its display name. The chosen account must already have an agent registered for that game. **Pause all uploads** blocks automatic, manual and test submissions. Both games keep polling official results and verified evidence, and authorized research continues. A request already sent to AGX may still finish, so reconcile its receipt before retrying. Resuming invalidates old queued requests and requires fresh publication preflight. The coach and dashboard need one restart after installing this update.

Use **Monitoring accounts** to choose which accounts supply matches and research baselines for FPS and Racing. Each switch applies between coach cycles. Results and drafts are stored per account, and switching accounts requires a fresh start for that game's timed session. Research follows the monitored account's latest admitted upload once its exact ZIP and a matching verified own-seat replay are available. For a manual upload whose ZIP is absent from the local release store, register or save the original archive at `state/releases/by-sha256/<bundle-sha256>.zip` (or run `python -m coach register-archive PATH`). Once a monitored FPS upload has both a verified healthy own-seat replay and its exact local ZIP passing all local runtime and preservation gates, FPS automatically adopts that verified build's gameplay runtime as publishable while keeping `agent.py`, helpers and weights frozen. Local review runs (`--local` / `state/fps-local-research/`) remain non-publishable.

Each game has its own controls and queue. Between uploads, the live version keeps playing while research continues. Duplicate results and failed rounds leave the upload count unchanged. Missed release windows leave drafts local. Failed or interrupted admissions remain visible for review.

Starting a session authorizes its scheduled upload and repeated model calls. Hosted calls use your provider's billing. By default the coach records upload attempts without limiting their number. A positive `AGX_MAX_UPLOADS_PER_DAY` sets an optional UTC daily cap per API key, shared by FPS and Racing across manual, test and scheduled uploads. Zero or unset disables the local cap. AGX enforces its own admission rules.

The scheduler pins the draft before release checks. When local replay data is temporarily unavailable or preflight runs out of time, it can retry that draft inside the release window. Once a bundle request starts, the coach retains its request identity and publication progress for recovery. Provider credentials are required for model calls. The dashboard, provider switch, and AGX release controls can start independently.

Run only **one coach process** against a checkout's `state/` directory. Keep the dashboard on loopback.

Other commands:

```bash
python -m coach status       # local state and AGX schedule
python -m coach racing-eval  # racing calibration coverage and paired local evaluation; no upload
python -m coach gate         # deterministic FPS fixture
python -m coach dry-run      # local book proposals, no upload
python -m coach rewrite      # generate and validate a local FPS plan, no upload
python -m coach pin-fps-plan state/experiments/fps/TRIAL_DIRECTORY  # adopt a tested manual FPS build locally
```

Pause the running coach before commands that modify strategy state, including `dry-run` and `rewrite`.

Use `state/experiments/racing/` and `state/experiments/fps/` for new local trials. The `racing-pace-research --run` command writes each attempt under `state/experiments/racing/pace-research/`. It saves the tested source, strategy and result, and keeps an exact ZIP for a candidate that passes the full validation. For a one-off traffic replay, pass `--output state/experiments/racing/RUN/result.json` to `racing-traffic`. The coach's kit-simulation cache lives under `state/cache/kit-sim/`.

After a manual FPS release, point `pin-fps-plan` at the trial directory containing `candidate.zip` or `qualified.zip`, its `agx-receipt.json`, and `qualification.json`. The command checks the ZIP and qualification hashes against the admission and activation receipt, then updates the harness reference for that agent. It makes no AGX request.

The FPS planner uses the exact played ZIP and a healthy verified own-seat export from a completed win, draw or loss. It researches repeated actionable weaknesses and can retain the incumbent after review. The prepared deterministic Schema 4 foundation adds per-side departure timing and qualified site-and-delay pairs. An operator can activate and pin it after reviewing the exact archive. See the [FPS architecture, qualification, and rollout guide](fps/docs/FPS_FOUNDATION_AND_RSI.md).

Racing evaluates short closed-loop braking, cornering and recovery experiments using
derived transitions from verified own-seat logs. Fits are separated by circuit,
wetness, compound and car design. Older matches train the model; the current match
is held out for transition and two-second trajectory checks. Unsupported conditions
remain unknown. The model freezes weather and tyre state and does not simulate
damage, opponents, pits or complete race outcomes.

This is part of automatic RSI: verified exports (including cache hits) feed durable
calibration before raw-log cleanup. Every racing research job prepares a baseline
evaluation before diagnosis or metadata review. Its coverage, trajectory checks and
recent selection failures feed the next model prompt and appear on the dashboard.
CPU-only baseline preparation also runs independently of the shared model worker;
a long FPS model call cannot delay racing calibration. Results merge only when their
match, trace, baseline and evaluator identity still match. Classified lap deficits
remain pace failures in the supplied same-match benchmark.
New calibration data reopens evidence-bound plans. Legacy automatic Plan B uploads
also pass candidate evaluation; `racing-eval` remains an inspection command.

A candidate with measured local gains must also beat the selected incumbent on the
same scenarios. While calibration is insufficient, the workflow can retain one
bounded official calibration trial from the played baseline. Another unranked
proposal based on the same match cannot replace that unplayed trial. New match
evidence starts a fresh trial basis, so an older hypothesis cannot block a current
one indefinitely. Published round snapshots remain immutable. Policy holds,
missing measurement and negative physical tests have separate feedback labels.
Metadata-only hypothesis reviews do not earn local driving support.
ERS event counts are distinguished from observed duration and deployed energy.
Rejected alternatives are archived,
and compatibility passes are never reported as verified improvements. Official
matches still determine classification and placing.

The planner can also request a `track_profile` experiment. Supported own-log envelopes
drive a public-geometry path/speed search. Each candidate carries its exact baseline
asset checksum and bounded arrays; packaging writes an isolated numeric profile.
Reviewed baseline files remain available for paired evaluation and rollback. Path
experiments pass the same replay, incumbent-selection and release checks.

## Counted series and release files

Set `COUNTED_START_AT` to a timezone-aware timestamp to separate trial results from a counted period. For example, `2026-11-15T00:00:00+08:00` means midnight in Shanghai. Trial logs remain available for diagnosis; the dashboard's counted match totals and streak exclude earlier results. Local release numbering starts at v1 and advances after confirmed admission/publication, independently of AGX's assigned version IDs and the local build counter.

Reviewed snapshots are exported under ignored `state/releases/<series>/` folders, with versioned agent/strategy files, a submission ZIP and a checksum manifest. ZIP bytes are reproducible, and upload checks that they match the reviewed archive. These local files contain the selected agent/book; raw training logs and credentials are excluded from the ZIP and from Git. A readiness lock holds the first reviewed snapshot until its scheduled release; a new round's session resumes normal experimentation after its result.

The singleton coach owns publication and canonical state; one isolated worker owns model generation. A shared worker lock prevents overlapping FPS/racing calls and survives coach restarts. Submission selection does not interrupt reasoning. Provider switches wait for the worker to finish. If release confirmation is interrupted, the previous local live slot is restored and the saved bundle ID, stage, hash and idempotency keys remain available for reconciliation; an uncertain remote result is not reported as a confirmed rejection or blindly retried.

## Evidence and validation

Admission has two policies, selected per game in ignored `state/validation-policy.json`:

```json
{"games":{"fps":"experimental","racing":"experimental"}}
```

Without this file, the existing strict policy applies. Experimental admission keeps source/package identity, import/init, legal finite actions, map/asset binding and available recorded-input compatibility as blockers. Uncaught runtime errors and invalid returns still block. Caught exceptions that return legal fallback actions remain visible warnings. Missing replay data is labelled **compatibility unknown**, rather than interpreted as a failed strategy.

In experimental mode, tactical fixtures, synthetic aim/navigation thresholds, simulated regressions, missing behavioral evidence, lack of measured gain and simulator-based incumbent ranking are advisory. Upload preflight runs API/package and available real-input checks; it does not rerun behavioral estimators or require a simulator victory. Raw measurements remain unchanged and travel with the candidate. The dashboard labels experimental eligibility separately from performance validation. A model can propose a new mechanism outside existing fixture coverage without inventing a numeric baseline/gain, while retaining a concrete source-bound hypothesis and a next-match falsifier. The persistent plan still structures independent experiments. Actual match evidence determines whether a strategy helped.

The detailed behavioral requirements below describe strict admission and diagnostic measurements. Experimental admission uses them as feedback, rather than upload vetoes. Publication schedules, immutable artifacts, duplicate identities, quotas and remote admission rules apply in both modes.

Completed own-match analysis is independent of a newly published agent's future activation time. The observer keeps the newest completed result while preserving the published bundle and its activation boundary. Verified trace identities recover the settings that actually played from immutable release archives; unknown historical settings remain unknown. Evidence waits continue polling for new results rather than pausing discovery.

Both games use a persistent improvement plan for the current evidence set. One comprehensive model review names an objective and a first experiment, with up to two optional, independently justified follow-up jobs in `next_jobs`. Each job implements a specific hypothesis against the played baseline, runs the existing functional/replay/behavioral checks, and can use one targeted repair with its actual rejection feedback. Jobs do not stack unplayed tactics. The harness no longer discards planning every third unsuccessful cycle.

The queue shows the plan, ordered jobs, current implementation/validation stage and tested attempts. After all jobs pass or become blocked, automatic model calls wait for new match/evaluation/source evidence or a provider change. **Run sim + improve** resumes a pending job or requests a revised exhausted plan while preserving its verdict history. This is not a per-game time cap. Comprehensive reasoning remains uncapped by the harness; network failures do not consume an implementation attempt. Malformed planning artifacts receive one retry, then a visible hold rather than endless new investigations.

FPS planning includes captured navigation failures and available aim, economy and objective measurements. Each proposed job still needs a source-grounded hypothesis and a suitable measured comparison. Local pass/fail results remain experimental evidence, not a prediction of match kills or racing completion. Planning, implementation and release are separate: an exhausted or rejected plan preserves the selected passing draft and its scheduled upload; research results after selection remain following-round work.

Manual upload completes an enabled round's publication while research continues. The next played result can promote a retained passing revision, and automatic publication waits for the second completed match. Uploading from stopped manual control leaves research stopped.

The coach reads public event summaries and downloads **your own authorized seat's** training export:

```text
GET /api/v1/python-submissions/jobs/{match_id}/training.jsonl?seat={zero_based_seat}
```

It handles preparation (`202` and `Retry-After`), verifies completion, seat identity, row/byte counts and the decision-byte SHA-256. Streaming decision rows may omit `type`; the parser and calibration tools support that encoding. Raw logs, summaries, model traces, generated candidates and account state stay in ignored `state/` files.

The FPS collector also downloads the public `frames`, `events`, and `static` exports under `/api/v1/python-submissions/recordings/{match_id}/`. It uses the same bulk endpoints as the AGX download buttons, keeps frames gzip-compressed on disk, and analyzes them in a background worker. The result compares the actual top killer with the own seat, purchases, movement, incoming bearings and deaths before visible contact. Public replay is post-match evidence; it is never an extra live-agent input.

FPS public analysis also builds **map-specific leader movement references**. It compares our seat with the actual match top fragger, separates attacking and defending roles, measures alive time near spawn, first departure, path length and site access, and retains representative opening paths and holds. Same-team comparisons include equal opening intervals when both players are alive. Multi-attacker events do not grant every contributor a kill.

Compact references live in ignored `state/route-learning/fps.json`, with at most three match summaries per exact map ID. Geometry identities keep different layouts separate. The model receives detailed references for the latest matching map plus labelled previews for other known maps; unknown maps keep the generic fallback. It can imitate useful lane/hold patterns or propose a better route, but must detect the live map before using a map-specific action. Recorded timestamps, enemy positions and compressed path shortcuts are not live instructions or traversal certificates. References survive raw-log retention; old raw exports can be temporarily re-read, summarized to Markdown and removed again.

Navigation experiments can use an optional **exact-map ground-transit probe** alongside the existing checks. It uses the kit's floor candidates, legal public navigation hints and a speed envelope fitted from our own commands. A recorded coarse-sound timing variant exposes interactions between sound awareness and recovery. Progress means arriving and settling at the destination, rather than more movement or recovery gestures. The approximation omits jumps, ladders, bodies, enemies and official physics; it does not predict kills or wins. A measured route gain can qualify while existing aim, objective and runtime protections remain intact; no mandatory functional checks were added. An explicit navigation request in `state/awareness/fps-navigation-focus.json` prioritizes this destination measurement and keeps unrelated angular histories out of the focused planning packet.

Before offering that score as improvement headroom, the harness checks whether the destination is connected in the probe's constant-height layer. A disconnected surrogate stays diagnostic; it does not establish a real blocked map, and the planner is not forced to optimize another navigation proxy instead. It can review other supported strategies or request an evaluation suited to a new plan. Exact-map and synthetic-rectangle results have separate names in feedback and durable attempt memory, alongside the predicted metric and actual changed-action count. A local score supports only the hypothesis it measures; gameplay contribution and strategy quality still require real match evidence.

Racing uses the same background export cache. Its analysis separates qualifying and race weather, compares the actual classified winner and published car designs, and records fuel, tyres, energy, incidents and samples preceding retirement. Own-log controls and version attribution remain separate from public replay truth. Racing diagnosis uses provider-controlled thinking output and must return measured evidence, a validation plan and uncertainty; the accepted plan appears with the strategy decision. After a DNF, completion evidence takes priority over forced exploration of an unused car field. Track-specific finish history uses actual played values rather than names. A race becoming wet after a car retired does not establish a wet-condition failure.

Set `state/retention.json` to `{"mode":"latest_per_game"}` to retain raw data only for the latest verified match of each game. Older cached match files are deleted only after a Markdown summary is saved under `state/match-history/<game>/`. The source files downloaded manually into another directory are untouched. In this mode, subsequent validation uses the latest match and closed-loop fixtures and explicitly reports **no historical held-out replay**. Markdown aggregates provide history, not replay inputs.

A `round_authority` reservation can pin an explicitly direct-authored draft until a round starts. It blocks model generation and rejects uploads of a different identity or author while retaining the scheduled release. The first comprehensive FPS/racing diagnosis has no harness completion-token cap; it returns a concise evidence, plan and uncertainty summary. Same-evidence revisions use a smaller visible artifact allowance. Artifact implementation and naming remain separate direct-output calls.

FPS candidates pass deterministic behavior fixtures. Verified observations are replayed chronologically in a separate subprocess to detect exceptions, invalid returns and errors swallowed into empty live actions. Own-log motion envelopes can calibrate the approximate route simulation. Large exports stream to temporary files in a background worker; only complete, verified logs enter evaluation.

Routine FPS research cites at least two verified same-side rounds and tests the actual candidate treatment against the exact incumbent. L1 changes one field on the played map. L2 pairs a same-side site assignment and departure delay within Schema 4, with a single hypothesis and constituent trials. L3 records a foundation failure and a reproducible test for the operator. A win with repeated weakness can trigger research. Publication after a win, draw or strong individual loss needs corroboration and a measured paired benefit.

Routine drafts replace `strategy.py` and verify every protected member. Functional gates and fixed route, hold, peek, combat, objective and CPU checks remain mandatory. The targeted trials measure emitted timing, setup and objectives. An experimental admission can validate local compatibility without establishing official improvement. Later official outcomes are joined to the evaluated ZIP by played version and hash.

Selection uses up to five verified traces ordered by match date rather than download time. With at least three traces, the two oldest form a separate validation split whose examples are withheld from prompts. Applied controls and adjacent observations identify effective yaw/pitch response; sparse validation traces can inherit mechanics measured in development matches, explicitly marked as transferred. A one-step angular-control and firing-discipline audit rejects aim regressions, reload/switch conflicts and ineffective held-trigger requests. Extra fire commands alone cannot pass. Ineffective firing is compared by count over identical observations; percentages using each policy's own request count are diagnostic, preventing a shrinking denominator from falsely rejecting fewer bad requests. Navigation/objective response checks and all-seat functional fixtures remain protected. The fixture uses physics-tick observations, separate yaw/pitch rates and pistol/USP trigger cycling, and no longer mandates a peek pattern or seat-specific spawn delay.

A candidate that repairs a failing functional contract can be staged as an **offline contract repair** if it passes the gate and the independent corpus shows no regressions. It need not invent a combat gain on inputs unaffected by the bug. Other combat candidates require a measured control or discipline gain. Passing selects an **offline-tested experiment**, not a proven champion. The candidate also has to improve on an already selected v2 experiment. Upload revalidates against the live policy and the current evaluator. Subsequent real results are attached by played version and match ID; one observed result does not establish a causal improvement. Missing validation evidence triggers a data retry. The approximate route search does not evaluate shooting or policy strength.

Objective diagnoses require carrier evidence. Static source patterns and zero plants by themselves do not establish body-blocking or routing failure. Completed sessions wait for a result created in their target round before starting the next cycle.

FPS regression checks also exercise a blocked source-adjacency shortcut with a traversable detour, collision jitter, crouched and partially visible targets, and sustained MP9 contact. The navigation check requires reaching the destination; a single recovery gesture cannot pass it. Combat fixtures use the published body sample heights, both players' stances, cooldowns and trigger state. Replay aim audits use the same visible-part geometry and `aim_punch`, and report rounds without contact and extended lack of net movement. A corrected camera cannot take effect on fixed recorded inputs, so fewer recorded firing responses are tolerated only when geometric control improves and all closed-loop combat regressions pass. These local geometry checks do not model engine raycasts or predict kills.

Racing driver-code revisions are enabled. The model can choose one setup/control lever or one existing `Driver` method per experiment, preserving setup values during a driver experiment. Diagnosis receives the actual method index, core controller source, map/incident evidence and dry/wet tradeoffs. Numeric plans/mechanics match Parkland, Highland and Crossover; checksums protect those assets and their reviewed baseline loader. Timed sessions compare independent hypotheses against a fixed session baseline.

Driver revisions are stored as immutable internal snapshots containing both dispatcher and driver source. Packaging writes normal `agent.py` and `formula_driver.py` files; no runtime JSON decoding or model call is added to the submitted agent. Setup-only changes and dispatcher refreshes preserve a selected driver revision, and publication never silently swaps it for the baseline. Driver candidates compile, construct on all three maps, replay verified observations without invalid actions/exceptions, and must change actual active commands versus the baseline on the same inputs. These checks establish compatibility and an experimental intervention, not a physical rollout, safer race or faster finish. Release archives include the exact driver source for review and rollback.

FPS uses recorded-input replay and local fixtures. During diagnosis the planner can request one named cue-refresh scenario, inspect the measured baseline response, then revise or defer its plan. The release evaluator still checks the candidate independently. The experiment history records the deciding comparison against the live agent or the pending draft. Verified own-seat versions and source hashes link played results to releases.

Racing uses the track's effective controller settings and stops for ML and diagnosis. For preview and latency changes, a paired probe compares target speeds at the same track positions under dry, damp and wet conditions. Fuel, wing, lap-time and finish effects require match evidence. Racing uses its local ML adviser. The submission contains the selected strategy and game code.

Racing candidate acceptance also replays the current verified own-seat trace through the packaged driver and assets. It checks control bounds, track binding during qualifying and racing, and driver exceptions. The dispatcher uses the observed public circuit length to distinguish tracks whose coordinates overlap. A harness wrapper update can refresh and validate the selected local draft before its scheduled release.

The improvement queue at the top of telemetry shows active work, retry times, conditional turns and release deadlines. Timing ranges are estimates from completed cycles; waiting for a new match result has no guaranteed start time.

The **Harness model** panel switches both games between local oMLX and either API model configured by `QWEN_API_KEY`, `QWEN_BASE_URL`, `QWEN_MODEL_1`, and `QWEN_MODEL_2` in `.env`. Select the API model and click **Use Qwen API**; **Use local oMLX** switches back. Requests wait for a completed game cycle and never interrupt an active call. The selection persists privately under `state/`; credentials are never returned to the browser or stored in the selection files. No API provider is activated merely because its environment variables exist. Use an endpoint/plan that permits your intended workload; see the provider's [endpoint documentation](https://help.aliyun.com/en/model-studio/base-url).

The project review criteria live in [`skills/agx-code-quality/SKILL.md`](skills/agx-code-quality/SKILL.md). The harness loads its shared and game-specific sections for either local oMLX or the selected API. FPS runs an initial review, then another after every three distinct completed AGX matches; simulation attempts and in-match rounds do not advance the counter. Each review records the source, functional strategy and complete skill SHA-256. A skill edit triggers a fresh review; source, strategy or skill mismatches make earlier findings historical. Focused planning packets retain that provenance. Racing driver authoring receives the racing criteria and records which skill guided the artifact, separately from an independent review or validation pass. The harness section also supports reviewing orchestration and release changes.

Review findings must quote their affected function and identify behavior to preserve. Size/complexity metrics are inspection hints, and maintenance suggestions remain advisory. Findings feed later improvement prompts; the review does not edit, select or publish an agent. Its summary and countdown appear in FPS telemetry. Missing skills and failed reviews are visible and retry after ten minutes while normal repairs and timed releases continue.

An optional user-supplied **fpssim** package powers 60 Hz movement diagnostics and the v3 navigation learner described below. Install the source archive locally with `python3 -m coach fps-engine --install /path/to/fpssim-release.tar.gz`; it is retained under ignored `state/simulators/`, with a source checksum manifest. The package's `tools/mirage_awpy_fetch.py` and `tools/mirage_build_mesh.py` rebuild Dust2/Mirage collision triangles from pinned Awpy release `2000905`. Place the resulting position files in `state/simulators/fpssim-data/assets/` using the names in the AGX public static export. The adapter verifies every mesh's hash and triangle count against that export, and never substitutes another map's mesh. Custom maps use their public analytic boxes/ramps and disclose missing facade trim.

Run `python3 -m coach fps-engine --check` to measure the selected source. The isolated FPS worker also refreshes these diagnostics once per engine/map/match/source identity. Recorded actions test one-decision movement alignment, excluding possible player contacts and ladders. Four no-opponent, fixed-M4 retake routes exercise public origins, floor height, collision, jumping and final objective access. Results feed model evidence and Awareness with source/strategy hashes. Missing exports or optional simulator data remain advisory. These probes do not change the existing ML checkpoint, establish combat fidelity or predict match results.

Simulator updates use the same install command. Installation acquires both training locks and keeps the previous package. An audio-only update preserves a navigation checkpoint only when all movement dependencies are byte-identical and its source, maps, schema, weights and replay identities still validate. Model and buffer files are backed up before the resume identity changes. Sound delivery is audited separately against verified own-seat observations and public emitters on exact decision ticks. Its match/seat/archive-bound results reach Awareness and model evidence; replaying recorded emitters does not validate generated footstep cadence. The November 17 sound update matched 9,792/9,792 comparable Nevaio decisions, including 428/428 with sounds. Navigation learning currently has no sound inputs.

Whole-map diagnostics cover **60 scenarios** over all five maps: both T/CT, spawn to A/B, A to B, B to A and mid to A/B. Mid uses public nav nodes or source-transformed public mid labels. Each agent case uses its normal `act()` and an explicitly selected A/B strategy book. T must complete planting; CT spawn cases test settled setup and CT rotations/retakes require completed defusing within a 40-second fuse. CT rotations preserve setup memory before the other site's plant is revealed. Every case has its own import directory to prevent same-second A/B strategy bytecode reuse. Unsupported reset geometry is disclosed rather than counted as a policy failure.

The shared navigator in `fps/runtime/agent.py` uses packaged public collision geometry and floor-aware connections on all five known maps. `python -m coach.fps_navigation_assets` rebuilds `fps/assets/navigation.npz` from the retained, checksum-verified public maps and meshes. The bundle includes that numeric asset and `nav_geometry.py`; it never imports the simulator in play. Static graph edges are checked offline for body clearance and floor support, while current-position and goal connections are checked at runtime. Map and helper identities bind those checks. Unknown maps retain public-hint routing with unknown collision coverage. This first implementation handles walking, supported steps and bounded drops; it does not add jump or ladder route planning.

Recovery observes the final returned movement command and advancement along the route. Intentional holds clear the blocked-motion window. Failed directed connections receive temporary planning penalties and trigger replanning to the same objective; recovery does not delete a waypoint to create a shortcut. A goal change cancels the previous escape, and missing routes do not suppress an already in-range plant or defuse.

The optional frozen hybrid packages `nav_ml.py`, a SHA-256-pinned 43→64→64→25 local movement policy, and numeric NPZ provenance. It may replace quiet travel controls on checked connections; combat, threat cues, peeks, recovery and bomb interactions keep priority, and planted-bomb retakes use the rules. Missing or mismatched weights fall back to the rules. Training never updates an uploaded checkpoint automatically. The dashboard distinguishes the confirmed uploaded pin from the separate learner.

Geometry queries use `nav_budget.py` to resume incomplete clearance checks across decisions without treating them as clear or blocked. Buy callbacks prepare the initial route. Live queries share a bounded allowance, and an interrupted plan preserves immediate objective and threat controls. Run `python -m coach.fps_live_budget --baseline BASELINE_DIR --candidate CANDIDATE_DIR --trace OWN_SEAT.jsonl` to time extracted packages in fresh processes. Each run includes JSON decoding and response encoding. The matrix includes the first live callback and a same-seat, same-process side switch on every map. Only callback one has a one-second CPU allowance. Later callbacks use 50 ms, including the first live callback after halftime. Local timing measures headroom on this machine. Official runtime results remain authoritative.

FPS release preflight runs a candidate-only version of this check on the exact upload ZIP. It measures both sides and a side switch on retained public maps, plus the current verified own-seat export when available. An exception, illegal action, or local budget overrun blocks release and reports the failing scenario and callback. The result is reused only for the same package, fixtures, and evidence. The periodic code-quality review provides planning feedback separately.

Run a reproducible local comparison with `python -m coach.fps_navigation_experiment --baseline BASELINE.py --candidate fps/runtime/agent.py --book STRATEGY.json`. It creates a run directory under `state/experiments/fps/` by default. Pass `--output OUTPUT_DIR` to choose a directory. Add `--map EXACT_MAP_ID` or `--case EXACT_CASE_ID` for isolated debugging, or omit both for all 60 cases. The runner freezes the packaged helper/data bytes, delivers the same public map fields as live observations, and reports physical arrival separately from scenario completion and planting/defusing. JSON reports include per-map changes and lost routes. These comparisons remain advisory and do not select or publish a draft.

The whole-map report also samples the final camera angle during corner approaches and shows nearby obstructions, clear lane coverage, and eligible sample counts by map. The paired FPS evaluator runs generated mirrored and rotated corners with different widths and elevations, plus occluded and missing-geometry controls. It measures cover-facing time, acquisition of the opening, and route completion after the agent's final action. The planner receives the comparison and route diagnostics. Both checks use local public geometry and produce advisory evidence under experimental admission.

To adopt an explicitly requested, tested navigation repair, run `python -m coach stage-fps-navigation state/experiments/fps/EXPERIMENT`. Existing repairs under `state/navigation-experiments/` are also supported. This queues an intent; the singleton publisher verifies its exact source, assets, bundle, full-route report and current recorded-input replay before staging it. An already selected round stays immutable and the repair becomes `next_draft`. New research uses its provenance-checked shared navigator as the generation base while comparisons remain attributed to the actual played source. Old-parent worker results cannot overwrite it. Preparing and staging the repair do not upload it; the existing session schedule owns publication.

Awareness shows the current agent and selected draft separately, including elapsed time, graph-length-based time allowance, longest dwell (including zero-command spins), blocked movement, objective work and end position. Arrival after a long delay stays separate from prompt completion. These are advisory diagnostics, not extra release gates. `fps-engine --check` refreshes the selected agent's suite; FPS planning refreshes its exact-source suite and receives a compact, all-map failure summary. After each native ML batch, a separate whole-map evaluation runs the local controller with checked public geometry, safe directed connections and explicitly counted bounded rule recovery. ML arrival requires 0.5 seconds settled within 0.7 m in 3D of the exact site centre; the wider planting zone never suppresses a learner's dwell. The Local ML panel displays that result above the original 2–10 m drills. This tests the ML controller and planner together; the uploaded agent does not use that planner or those weights automatically.

The ML worker also collects recovery labels on connected TRAIN journeys and protects every map's completions on a fixed TRAIN validation book when selecting weights. Held-out segments and whole-map diagnostic outcomes do not fit weights or select checkpoints. A bounded calibration samples TRAIN-eligible connections from public spawn/site candidate paths and TRAIN journeys using the exact frozen local controller. Directional success, duration and dwell observations guide graph search; one failure never permanently removes a connection. Cached costs bind map geometry, simulator physics, controller weights and inference, speed, reset seed and traversal protocol. Default limits are 90 seconds and 256 attempted trials per batch, configurable through `engine_navigation_calibration_seconds` and `engine_navigation_calibration_trials` (hard caps 300 seconds / 512 trials). Training, calibration and full-route evaluation wall times are reported separately.

Run `python -m coach.fps_ml_navigation_experiment --calibration-seconds 90 --max-trials 256` for a frozen-weight comparison of raw routing, checked routing/recovery and simulation-cost routing over all five maps. It creates a run under `state/experiments/fps/` by default. Supply an explicit output directory to resume a previous run. It also tests a separate deterministic reset book with varied supported positions and initial headings, using identical endpoints and finish criteria. The output retains checkpoint hashes, per-map regressions, rule interventions and measured compute cost. These are seen-map movement diagnostics; they do not establish combat performance or exhaustive corridor coverage.

FPS experiment guidance prioritizes encounter entry, legitimate threat cues, pre-aim and controlled peeks rather than firing counts. A separate closed-loop sound-to-camera audit tests mirrored directions, several bearings per coarse cue and rotated starting views; firing commands do not affect its acquisition score. This is an angular response probe, not a cover, route, kill or win simulator. A nonregressing acquisition gain can qualify without also improving an unrelated captured blocked-motion count. Runtime, objectives, combat calibration and existing regression protections remain required.

Mandatory encounter planning requires demonstrated legal-reference gain without regressions; a physical turn-rate floor alone does not establish achievable headroom. Otherwise the planner can choose another measured opportunity or request evidence. Under encounter priority, the patch preserves `fight`; changing a firing threshold cannot substitute for the selected awareness measurement.

The near-cue audit tests seven recorded cue-gap timings and calibrated/wider view cones. Evaluation version 10 pairs complete scenarios by identity, independent of report order. Static/69-tick and near-cue selection allow primary-view coverage gains with lower total latency while wider views preserve coverage and total latency; a wider view already at full coverage can tie. Previously acquired targets cannot be lost. Latency-only gains must save more than two primary-view decision steps while preserving every direction cohort's total and previously acquired slow tail (also every gap cohort for near cues). The report and dashboard disclose individual latency tradeoffs. Legal-reference proof for mandatory encounter planning remains strict per case. Awareness fixtures use the observed development view bound, with a 0.95-radian fallback assumption, instead of a conflicting 0.5-radian cone. Full-rifle purchase fixtures apply to the declared full-rifle style. Runtime, replay, aim, unsafe-fire, navigation and objective protections remain. These are local experimental selection rules, not predicted match wins.

Each game's **Awareness** panel shares a durable record with the model's diagnosis, implementation and retry prompts. Diagnosis produces up to three ranked issue hypotheses, measured evidence, model-declared confidence and one selected priority. The panel shows the current focus, planning/implementation/validation stage and actual local verdict. A new match marks old hypotheses as stale until reassessed. Legacy plans can supply one explicitly unranked hypothesis without adding a rejection gate. FPS prioritizes closing the kill gap to the match top fragger; its diagnostic reward is 80 times own/top kills plus a 20-point tied/sole-top bonus. All-zero matches score zero. Death reduction alone earns no reward; K/D is secondary and bomb objectives remain protected. Racing prioritizes completed laps, then control-line crossing order. Classification requires floor(90% of winner laps), so a four-lap winner gives a three-lap threshold. Eligible retirees retain lap-based rank; deadline-running cars are unfinished, not retired. Unclassified cars have zero display points, separate from platform rating. Dry finishers need two different dry compounds. Final replay positions override finished-event arrival positions; seconds over different lap totals are not a pace ranking. Local proxy gains never establish those match outcomes.

Awareness also shares cached **map diagnostics** with the model. FPS checks public directed-nav reference routes from spawn pads to sites, including start/goal connectors, height-aware contour intersections, ladder requirements and verified own-seat stall examples. These are reference routes, not a reconstruction of the agent's memory. The contour test uses an explicit 0.9 m centre-ray assumption, with no body radius or collision simulation; missing floor cells remain unknown. Racing incident cards align reported incidents and retirements with local width, curvature, geometric grade, banking and available pre-event own telemetry, keeping phases separate. Station wrapping uses `length_m`; edge margins use the sampled station and are not official penalty thresholds. Exact map versions, match/seat identity and export checksums are checked. Unknown/mismatched geometry stays unavailable. Compact summaries are cached once per game under `state/awareness/maps`, and fresh diagnostics reopen planning without changing behavioral rejection identities. The UI never searches routes on its refresh timer. These are advisory facts, not new acceptance gates, optimized paths or tactical-agent changes; map reports do not automatically change a controller or path asset; driver-code revisions use the separate validated experiment workflow.

After a racing non-finish, planning includes the consecutive non-finish history, exact reported reason/phase, pre-retirement control telemetry when verified, field finisher count and available same-track/weather finishing references. Zero field finishers means no same-match finishing benchmark. Each new experiment requires a concise completion review naming the source match, mechanism hypothesis, pace tradeoff, real-match falsifier and cross-track risk. An unrelated track profile cannot satisfy recovery for the failed track. Release preflight checks the review against current evidence. Compatibility replay and speed-target probes remain explicitly unproven for finishing; driver revisions remain separate source-controlled experiments with recorded-input validation.

Comprehensive FPS and racing diagnosis omit the harness output-token cap and leaves the allowance to the selected model/server; no `thinking_budget` is sent. The network wait can extend to ten minutes independently of submission selection. Provider truncation with recoverable analysis still gets one direct summary, and infrastructure failures do not consume the strategy no-progress counter. Compact nonthinking artifact/repair calls retain their output limits. The local oMLX schema supports an omitted token limit; hosted provider/model defaults still apply ([DeepSeek API reference](https://www.alibabacloud.com/help/en/model-studio/deepseek-api)).

Racing can propose a bounded, informative one-lever experiment from an observed concern without first proving a clean causal comparison or simulated lap gain. It must state confounders, dry/wet tradeoffs and a next-match falsifier. Deliberate evidence deferral remains valid; repeated setups under different names remain duplicates.

Both games keep compact map-indexed facts after raw replay retention. Optional `map_profiles` carry separate settings with global defaults. FPS profiles require model-authored map-ID detection/cache and actual profile consumption in the agent; an unused profile book is rejected. Racing's wrapper applies per-track controller/stop overrides to the matching assets while preserving the exact selected driver revision. Fuel, wings, start tyres and other sealed car design fields remain global because the platform fixes them before in-game track detection. The latest match's map is never assumed to be the next one. Profile support does not establish a performance gain until a candidate is validated and played.

FPS improvement has priority. The queue displays active research separately from the selected submission and any next-round revision. FPS and Racing have no per-game improvement cycle cap; cutoffs apply to submission selection.

## Historical FPS learning

The archived engine, kit and synthetic learner remain reproducible with the installed simulator and retained inputs. Their checkpoints, frozen assets and reports remain in `state/ml/fps/` and `fps/assets/nav-ml/`. The shared background worker trains the Racing adviser. FPS learner batches are explicit local research commands.

```sh
python3 -m coach ml-status --archive
python3 -m coach ml-engine
python3 -m coach ml-kit
python3 -m coach ml-sim
```

`ml-train` enables the Racing adviser. Latest-only FPS retention continues to preserve compact historical measurements and Markdown summaries. See the [FPS architecture and evaluation dossier](fps/docs/FPS_FOUNDATION_AND_RSI.md) for package composition and the route, CPU and obstruction measurements.

## FPS utility-assisted entry experiments

The Awareness panel also lists potential peek regions across Borgo, Dust2, Mirage, Molo and Nevaio. The complete catalog is downloadable from `/api/fps-peek-zones.json`. Each entry gives a public floor-cell position, height and adjacent cover directions. Recorded stall views add camera-relative angles and bounded region lists. These candidates use the kit's approximate geometry and carry no live enemy locations. Historical damage areas retain their separate role and exposure counts.

A model-authored agent that uses the catalog reads `weights/fps_peek_zones.npz` relative to `context.weights_dir` and matches the exact public map ID. This capability remains available to packaged policies. The current runtime uses the checked route and public geometry to look through a corner opening, with route-facing aim as its fallback. The navigation suite includes transit with legal stereo cues and an optional controller regression probe for the mid-escape retry caller. A retry repair must preserve the existing helper bodies and pass independent transit, objective and combat checks.

The harness supports the current tutorial's canonical `throw` IDs (`smokegrenade`, `flashbang`, etc.), `throw_state` (`idle/prime/release/cancel`), `throw_mode` (`full/lob/drop`), walk and knife slot. It follows the complete rsi-fps-5.5 tutorial rather than the older generic action-schema aliases. Priming requires inventory; release must occur in a later decision. Requests, purchases and successful throws are different events.

Latest-match public analysis retains six bounded danger areas by exact map, T/CT role and height, with deaths/hits, observed rounds and alive exposure. Sparse areas remain uncertain. Incoming attacks are historical evidence, not a live enemy location or proof of visibility advantage. The Awareness panel and model receive this evidence and utility guidance.

The optional paired entry probe covers twelve cases across carrier, support, pre-plant defense and retake roles, including owned utility, purchase opportunities and empty-inventory controls. It records actual releases, detonations, bilateral smoke occlusion, flash exposure and objective access. Utility gain requires protected progress, an advantaged contact, or reduced task exposure in a comparison with the same policy's effects disabled. Credited cases repeat after a round transition and on an altered layout. Runtime, known arrivals and combat/objective checks remain protected.

The planner receives the local throw speeds, gravity, fuse times and camera response assumptions alongside the measured failure stage. It can inspect why an effect missed its exposure window. The latest own-seat first-visibility timings give additional match context. Projectile trajectories and effect curves still require transfer validation in AGX. oMLX/API models author the submitted utility policy through the independent-job workflow. Local ML weights remain advisory.

Released utilities are also rechecked after a round transition without reinitializing the agent. A user's match-specific utility request expires on a different match. For this explicitly requested private prototype, an existing target function can be bound by its actual source hash when the model's description lacks a literal quote of behavior that does not yet exist. Unique direct-helper quotes retain their true source owner. This permits source generation only; executable validation and publication requirements remain unchanged. Advancing an ML generation counter alone does not restart comprehensive FPS planning.

## Project layout

| Folder | Contents |
| --- | --- |
| [`fps/`](fps/) | FPS coach modules, agent runtime, navigation assets, AGX starter kit, simulator parameters, tests and notes |
| [`racing/`](racing/) | Racing coach modules, agent runtime, track assets, AGX starter kit, GPU simulator, baseline and candidate packages, and tests |
| [`coach/`](coach/) | Shared CLI, model clients, match collection, release workflow and dashboard |
| [`sim/`](sim/) | Tools that run both game simulators and their local outputs |
| [`tests/`](tests/) | Shared regression tests and test helpers |
| `state/` | Private match history, caches and other local runtime data |

Run `python -m coach` from the repository root. Existing module commands such as `python -m coach.fps_navigation_assets` still work. To run tests for one game, use `python -m pytest fps/tests -q` or `python -m pytest racing/tests -q`.

## Combat-focused revisions and KDA

FPS summaries distinguish confirmed kills, deaths and explicitly published assists. Multi-attacker kill events have no guaranteed killer/assist ordering, so shared involvements remain separate and missing assists stay unknown. The dashboard labels recorded K/D/A with the version that played.

A requested combat goal uses per-round kills/deaths, published damage, opening deaths and deaths without firing as diagnostic evidence. Plant attempts and completed plants are separate; published purchase events are distinct from fired-weapon lists. Assists stay unknown if not explicitly attributed. Geometric control audits do not model ballistics, body-part raycasts, changed-world trajectories, survival or match wins. AGX's actual matches remain the performance test.

See [NOTICE](NOTICE) for third-party attribution and license scope.
