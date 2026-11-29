# Harness Function and Source Reference

This document explains what the AGX RSI Coach harness does, which source file owns each job, and the logic of every named Python function defined in `coach/`.

## Scope and source snapshot

- **Snapshot date:** 2026-11-17 (Asia/Shanghai). Describes the current working tree, including existing uncommitted code.
- **Complete Python inventory:** 987 named functions and methods across 102 `coach/*.py` modules, including private helpers and nested definitions.
- **Per-function format:** qualified function name, definition line, and a concise explanation of the implemented logic. `Class.method` denotes a method; `outer.inner` denotes a nested function.
- **Source links:** repository-relative file links with `#L` definition-line anchors. Line references belong to this snapshot and can move after source edits.
- **Related code:** runtime agents, dashboard browser files, standalone simulation scripts, and public-kit tools have a separate responsibility map at the end. Their internal functions, test cases, imported aliases, lambdas, and functions embedded inside generated source strings are outside the exhaustive `coach/` inventory.
- **Evidence labels:** local fixtures, replay responses, learned advice, and approximate simulations are measurements with stated limits. Passing them does not establish a match win, improved kills, or a faster classified finish.
- **Python source fingerprint (SHA-256):** `64de7580e5b0033a2bb1d5fb222b19d002946d35ccf45bc9e86f16a01ca2b7e2`. Computed from sorted relative paths and their source text, each separated by a NUL byte.

## FPS architecture update, 2026-11-28

- [fps_foundation.py](fps/coach/fps_foundation.py) prepares an ablation or deterministic archive from the exact admitted local reference. It verifies the route, combat, obstruction, objective, CPU and tactical evidence before writing qualification.
- [fps_plan.py](fps/coach/fps_plan.py) verifies the protected members and schema. The operator pin binds a qualified archive to its admission and activation. The tactical build substitutes the literal book.
- [fps_plan_guidance.py](fps/coach/fps_plan_guidance.py) identifies round-level signals in verified own-seat data. [fps_plan_workflow.py](fps/coach/fps_plan_workflow.py) validates evidence, remembers attempts, and applies the independent publication decision. [fps_plan_evidence.py](fps/coach/fps_plan_evidence.py) measures L1 and L2 treatments against the incumbent.
- The FPS training commands and retained learner code serve historical research. [hybrid_ml.py](coach/hybrid_ml.py) schedules recurring Racing adviser refreshes. [match_retention.py](coach/match_retention.py) preserves compact historical FPS measurements ahead of pruning.
- See the [FPS foundation and tactical RSI guide](fps/docs/FPS_FOUNDATION_AND_RSI.md) for qualification, evidence tiers and the operator workflow.

The function inventory below reflects its original snapshot.

## Which file handles the job?

- **Start a command or service:** [coach/__main__.py](coach/__main__.py) dispatches commands; [coach/config.py](coach/config.py) resolves service and model settings.
- **Poll games and own canonical state:** [coach/loop.py](coach/loop.py) owns the coach loop and publication; [coach/continuous.py](coach/continuous.py) runs isolated research and merges eligible results.
- **Handle operator actions and scheduling:** [coach/manual_jobs.py](coach/manual_jobs.py) queues actions; [coach/sessions.py](coach/sessions.py) defines round timing; [coach/improvement_queue.py](coach/improvement_queue.py) projects execution status.
- **Plan and repair independent experiments:** [coach/improvement_plan.py](coach/improvement_plan.py) persists jobs/verdicts; [coach/prompts.py](coach/prompts.py) builds model contracts; [coach/omlx.py](coach/omlx.py) calls the selected provider.
- **Collect verified own inputs and public replay:** [coach/training.py](coach/training.py), [coach/public_match_data.py](coach/public_match_data.py), and [coach/recording.py](coach/recording.py), with game-specific analysis in [fps/coach/fps_match_data.py](fps/coach/fps_match_data.py) and [racing/coach/racing_match_data.py](racing/coach/racing_match_data.py).
- **Bind evidence to the actual played version:** [coach/series.py](coach/series.py), [fps/coach/fps_workflow.py](fps/coach/fps_workflow.py), and [racing/coach/racing_evaluation.py](racing/coach/racing_evaluation.py) retain or recover immutable source/book identities.
- **Explain spatial evidence and model hypotheses:** [coach/map_awareness.py](coach/map_awareness.py), [coach/map_catalog.py](coach/map_catalog.py), and [coach/awareness.py](coach/awareness.py).
- **Validate executable contracts:** [coach/validate.py](coach/validate.py) runs isolated [FPS](fps/coach/gate_fps.py) or [racing](racing/coach/gate_racing.py) gates; [coach/validation_policy.py](coach/validation_policy.py) decides which checks block admission.
- **Measure FPS behavior:** [fps/coach/fps_evaluation.py](fps/coach/fps_evaluation.py) selects the corpus and coordinates [paired evaluation](fps/coach/fps_compare.py), supported by aim, firing, objective, navigation, encounter, economy, and utility modules.
- **Measure whole-map navigation and optional simulator behavior:** [fps/coach/fps_full_navigation.py](fps/coach/fps_full_navigation.py), [fps/coach/fps_engine_sim.py](fps/coach/fps_engine_sim.py), and [fps/coach/fps_engine_audio.py](fps/coach/fps_engine_audio.py).
- **Train local navigation advisers:** [fps/coach/fps_engine_learning.py](fps/coach/fps_engine_learning.py), [fps/coach/fps_ml_curriculum.py](fps/coach/fps_ml_curriculum.py), [fps/coach/fps_ml_navigation.py](fps/coach/fps_ml_navigation.py), and [fps/coach/fps_ml_traversal.py](fps/coach/fps_ml_traversal.py). [coach/hybrid_ml.py](coach/hybrid_ml.py) coordinates advisory learning.
- **Revise and measure racing:** [racing/coach/racing_driver.py](racing/coach/racing_driver.py) manages driver snapshots; [racing/coach/racing_profiles.py](racing/coach/racing_profiles.py) manages numeric track profiles; [racing/coach/racing_dynamics.py](racing/coach/racing_dynamics.py) fits supported short rollouts; [racing/coach/racing_evaluation.py](racing/coach/racing_evaluation.py) manages comparison and selection.
- **Package and inspect the exact submission:** [coach/bundle.py](coach/bundle.py) builds deterministic ZIP bytes; [coach/release.py](coach/release.py) exports reviewed archives/manifests; [coach/release_preview.py](coach/release_preview.py) verifies and serves their contents.
- **Upload and recover publication:** `validate_release`, `upload_draft`, `ensure_live`, and `upload` in [coach/loop.py](coach/loop.py), using authenticated requests in [coach/agx.py](coach/agx.py).
- **Serve the local dashboard:** [coach/ui.py](coach/ui.py) serves telemetry and control APIs; browser rendering lives in [coach/web/](coach/web/).
- **Retain history and count outcomes:** [coach/match_retention.py](coach/match_retention.py), [coach/outcomes.py](coach/outcomes.py), [coach/series.py](coach/series.py), and [coach/performance_watch.py](coach/performance_watch.py).

## Main logic flow

1. **Load and dispatch.** The CLI loads service/provider configuration and starts the singleton coach or a specific diagnostic/worker command. The ordinary service starts in manual control on a new state directory.
2. **Observe.** The coach discovers own completed results and requests own-seat training exports and public replay analysis in the background. Verified match, seat, source, checksum, map, and evaluator identities determine which evidence can be reused.
3. **Plan.** An enabled improvement session authorizes research. Persistent plans bind a diagnosis and independent jobs to their evidence/provider/policy basis. Each job has an initial implementation and one targeted repair; an exhausted plan waits for new evidence or an explicit reopen.
4. **Generate in isolation.** One shared research worker snapshots its inputs and generates a local candidate. Independent hypotheses use the played baseline; accepted post-selection work is retained for a following round. A changed evaluation context can require revalidation before release.
5. **Validate and select.** Source/package/API/runtime/action checks and available real-input replay protect executable compatibility. Strict admission additionally requires its behavioral/selection criteria; experimental admission preserves those measurements as advisory. Failed proposals retain the current selection and feed actual feedback into the plan.
6. **Freeze the release.** Session upload is scheduled 12 minutes before the future round published by AGX. Selection is frozen one minute before that time. Continuous research can keep running while the selected artifact stays fixed for publication.
7. **Publish exact bytes.** Preflight checks the selected identity and current policy. Packaging reproduces reviewed bytes; bundle admission precedes competition-version publication. Durable request IDs, checksums, and stage receipts support recovery. An uncertain remote result remains visible for confirmation rather than becoming a fabricated success.
8. **Continue from results.** New played evidence updates provenance, outcome accounting, calibration, and plan basis. Enabled continuous sessions can promote retained following-round work and re-arm around a newly published future round.

The legacy A/B paths remain implemented in `tick_single`, `tick_dual`, `finish_plan_b`, and `refine_step`. They coexist with the current manual/session and isolated-research paths; their helper names alone do not identify the active mode.

## Function inventory

- [Entry points, configuration, and model calls](#entry-points-configuration-and-model-calls)
- [Orchestration, sessions, and persistent plans](#orchestration-sessions-and-persistent-plans)
- [Submission identity, validation, and release](#submission-identity-validation-and-release)
- [Match collection, attribution, and awareness](#match-collection-attribution-and-awareness)
- [FPS evidence, experiments, and gates](#fps-evidence-experiments-and-gates)
- [FPS navigation, simulator integration, and learning](#fps-navigation-simulator-integration-and-learning)
- [Racing assets, driver experiments, and evaluation](#racing-assets-driver-experiments-and-evaluation)
- [Shared ML, local approximations, and recorded-input replay](#shared-ml-local-approximations-and-recorded-input-replay)
- [Dashboard HTTP service](#dashboard-http-service)

Each module states its responsibility first. Functions follow their source definition order.

### Entry points, configuration, and model calls

#### `coach/__init__.py`

**Source:** [coach/__init__.py](coach/__init__.py) · **Named functions:** 0

**Job:** Package marker for the local AGX improvement harness.

No functions are defined here; this module provides package metadata or re-exports imported functions.


#### `coach/__main__.py`

**Source:** [coach/__main__.py](coach/__main__.py) · **Named functions:** 7

**Job:** Command-line entry point for coach services, checks, diagnostics, and learning workers.

- **`self_check`** ([line 32](coach/__main__.py#L32)) — Clamp deliberately invalid books, build both submission bundles, and exercise their imported agents to verify a clean installation.
- **`_load`** ([line 62](coach/__main__.py#L62)) — Remove cached strategy/driver imports, load a file under a supplied module name, and execute it.
- **`_exercise_fps`** ([line 72](coach/__main__.py#L72)) — Initialize a packaged FPS agent, require a buy response, and check that a live contact returns steering control.
- **`_exercise_racing`** ([line 105](coach/__main__.py#L105)) — Initialize a packaged racing agent and require a dictionary containing throttle from a qualifying observation.
- **`gate`** ([line 121](coach/__main__.py#L121)) — Validate the current FPS runtime against the seeded book, print its report, and exit according to the verdict.
- **`rewrite`** ([line 130](coach/__main__.py#L130)) — Gather current FPS evidence, request and validate a code revision, then store passing source and book in slot B locally.
- **`main`** ([line 159](coach/__main__.py#L159)) — Dispatch CLI commands to the coach loop, dashboard, checks, evaluation, staging, simulator installation, or training workers.

#### `coach/config.py`

**Source:** [coach/config.py](coach/config.py) · **Named functions:** 6

**Job:** Load service/model configuration from .env, environment overrides, persisted profiles, and worker-local selections.

- **`worker_provider`** ([line 18](coach/config.py#L18)) — Temporarily bind a model profile in a ContextVar and restore the previous selection after the worker scope exits.
- **`Config.account_key`** ([line 74](coach/config.py#L74)) — Choose the game/slot-specific credential, falling back to the shared account key only for slot A.
- **`_environment`** ([line 88](coach/config.py#L88)) — Parse the selected .env file and overlay recognized, nonempty process environment values.
- **`_service_settings`** ([line 104](coach/config.py#L104)) — Validate the counted-series timestamp and derive AGX, polling, quota, and UI settings independently of model configuration.
- **`load_service`** ([line 121](coach/config.py#L121)) — Construct service-only configuration so scheduling, releases, and UI can run while the model provider is unavailable.
- **`load`** ([line 127](coach/config.py#L127)) — Resolve provider/profile and credentials, validate selected-profile URLs, clamp sampling, and return Config with token and fallback settings.

#### `coach/agx.py`

**Source:** [coach/agx.py](coach/agx.py) · **Named functions:** 10

**Job:** Authenticated AGX HTTP access, streamed downloads, retry handling, and request identities.

- **`AgxError.__init__`** ([line 16](coach/agx.py#L16)) — Preserve HTTP status, response body, and retry delay alongside the request error message.
- **`Agx.__init__`** ([line 24](coach/agx.py#L24)) — Normalize the API base URL and store the optional account key.
- **`Agx.get`** ([line 28](coach/agx.py#L28)) — Issue a GET request through the shared request/retry implementation.
- **`Agx.download`** ([line 31](coach/agx.py#L31)) — Stream a successful NDJSON export to a temporary target; return status/headers and convert HTTP or connection failures to AgxError.
- **`Agx.post_json`** ([line 48](coach/agx.py#L48)) — Send a JSON POST with an optional idempotency key.
- **`Agx.post_zip`** ([line 51](coach/agx.py#L51)) — Send ZIP bytes with an idempotency key and a longer upload timeout.
- **`Agx._request`** ([line 61](coach/agx.py#L61)) — Encode queries/bodies, attach authentication and idempotency headers, and retry transient HTTP/network errors with bounded backoff.
- **`_retry_after`** ([line 105](coach/agx.py#L105)) — Parse integer Retry-After values with a minimum one-second delay, otherwise use the supplied default.
- **`loads`** ([line 112](coach/agx.py#L112)) — Decode a JSON response, returning an empty object for no body or a bounded raw-text diagnostic for malformed JSON.
- **`new_key`** ([line 121](coach/agx.py#L121)) — Generate a UUID request identity for idempotent operations.

#### `coach/omlx.py`

**Source:** [coach/omlx.py](coach/omlx.py) · **Named functions:** 10

**Job:** Provider-compatible model calls, response parsing, reasoning traces, format correction, and transport errors.

- **`_trace`** ([line 25](coach/omlx.py#L25)) — Append bounded model-call telemetry without letting a logging failure interrupt model execution.
- **`close_stale_calls`** ([line 35](coach/omlx.py#L35)) — Find start events without later completion and append interruption errors so restarted calls stop appearing active.
- **`split_thinking`** ([line 64](coach/omlx.py#L64)) — Extract a think block and return its contents separately from the remaining visible answer.
- **`OmlxOutputBudgetError.__init__`** ([line 80](coach/omlx.py#L80)) — Preserve recoverable reasoning, call identity, termination reason, and token usage after output exhaustion.
- **`request_payload`** ([line 88](coach/omlx.py#L88)) — Build provider-compatible token/sampling fields and include thinking extensions only for supported providers.
- **`chat_json`** ([line 103](coach/omlx.py#L103)) — Request text and parse one JSON object; optionally ask the model for a single syntax-only correction after a JSON-format failure.
- **`chat_text`** ([line 129](coach/omlx.py#L129)) — Validate model configuration, try the requested model, and use configured fallbacks only for model-load failures.
- **`_complete`** ([line 153](coach/omlx.py#L153)) — Send a Chat Completions request, trace timing/reasoning/output, validate its envelope, and distinguish transport failure from recoverable reasoning-budget exhaustion.
- **`parse_blocks`** ([line 240](coach/omlx.py#L240)) — Extract the largest Python fence plus an optional JSON strategy, tolerate a missing closing fence, and reject absent code.
- **`_parse_json`** ([line 274](coach/omlx.py#L274)) — Strip thinking/fences, decode an object amid prose, tolerate identical repetitions, and reject conflicting returned objects.

#### `coach/model_switch.py`

**Source:** [coach/model_switch.py](coach/model_switch.py) · **Named functions:** 6

**Job:** Queue credential-free provider selections and apply them only at coach cycle boundaries.

- **`read`** ([line 13](coach/model_switch.py#L13)) — Read a provider-state JSON file, returning an empty dictionary on read or parse failure.
- **`write`** ([line 18](coach/model_switch.py#L18)) — Atomically replace a named provider-state file with JSON through a unique temporary file.
- **`guard`** ([line 25](coach/model_switch.py#L25)) — Serialize provider requests and commits using an exclusive file lock.
- **`status`** ([line 33](coach/model_switch.py#L33)) — Validate active and alternate profiles and return models, host, pending request, runtime status, and configuration errors without credentials.
- **`request`** ([line 49](coach/model_switch.py#L49)) — Validate the requested profile/model slot using server-side credentials, then persist a timestamped switch request.
- **`apply_pending`** ([line 58](coach/model_switch.py#L58)) — Commit a validated profile between cycles, retain the old configuration on invalid requests, or return service-only configuration after configuration failure.

#### `coach/prompts.py`

**Source:** [coach/prompts.py](coach/prompts.py) · **Named functions:** 10

**Job:** Build model contracts for game planning, code generation, precise repairs, and source-grounded metadata.

- **`plan_messages`** ([line 153](coach/prompts.py#L153)) — Select the game card and build an evidence-driven book experiment request, adding racing coverage, completion, and one-lever constraints.
- **`book_messages`** ([line 454](coach/prompts.py#L454)) — Request fresh artifact metadata from the verified source delta or a compatible book restricted to fields the passing code reads.
- **`code_messages`** ([line 494](coach/prompts.py#L494)) — Build full-source FPS repair/improvement messages with current evidence, passing constraints, and an explicit artifact output contract.
- **`repair_messages`** ([line 558](coach/prompts.py#L558)) — Build bounded existing-function replacement requests driven by current failed checks, caller initialization, and navigation/objective contracts.
- **`repair_source`** ([line 602](coach/prompts.py#L602)) — For navigation failures, extract relevant existing helper definitions and bounded pathfind caller context; otherwise return the complete source.
- **`navigation_repair_contract`** ([line 620](coach/prompts.py#L620)) — Return failure-specific recovery/view constraints covering waypoint masks, graph connectivity, connector clearance, and protected combat behavior.
- **`geometry_repair_messages`** ([line 661](coach/prompts.py#L661)) — Extract pathfind's nested segment-clearance helper and request only its replacement against the current connector failures.
- **`repair_edit_messages`** ([line 679](coach/prompts.py#L679)) — Request one to eight exact source edits for current failures while preserving passing behavior, initialization, and objective contracts.
- **`_utility_edit_source`** ([line 696](coach/prompts.py#L696)) — Retain current utility/lifecycle/plan-referenced function bodies, list omitted helper signatures, and attach exact source hash/line provenance.
- **`behavior_messages`** ([line 729](coach/prompts.py#L729)) — Request bounded connected function changes for the accepted behavior hypothesis, specialize utility experiments, and include exact-map asset-loading requirements when relevant.

#### `coach/code_review_skill.py`

**Source:** [coach/code_review_skill.py](coach/code_review_skill.py) · **Named functions:** 2

**Job:** Route project review criteria by game or harness scope and fingerprint the complete criteria file.

- **`load`** ([line 13](coach/code_review_skill.py#L13)) — Read the criteria skill, require the requested sections, and return routed text plus full-file checksum and source metadata.
- **`identity`** ([line 34](coach/code_review_skill.py#L34)) — Return only the loaded criteria provenance rather than its full review text.

### Orchestration, sessions, and persistent plans

#### `coach/loop.py`

**Source:** [coach/loop.py](coach/loop.py) · **Named functions:** 127

**Job:** Own canonical game state, polling, evidence assembly, model planning, candidate selection, and recoverable AGX publication.

- **`log`** ([line 46](coach/loop.py#L46)) — Print a timestamped coach message and append it to the local coach log.
- **`run_forever`** ([line 54](coach/loop.py#L54)) — Acquire singleton ownership, recover jobs, prioritize game/release ticks, collect/start isolated research, refresh learning, and sleep until the next poll.
- **`acquire_coach_lock`** ([line 105](coach/loop.py#L105)) — Acquire a nonblocking exclusive coach lock, persist its PID, and keep the descriptor alive to prevent a second owner.
- **`game_order`** ([line 116](coach/loop.py#L116)) — Load both game states and delegate execution ordering to the queue policy.
- **`tick_all`** ([line 121](coach/loop.py#L121)) — Run one tick per configured game while logging API/model/unexpected failures without stopping the other game.
- **`tick`** ([line 131](coach/loop.py#L131)) — Process manual requests first, honor author reservations and timed sessions, otherwise observe manual mode or dispatch single/dual-account operation.
- **`dry_run`** ([line 250](coach/loop.py#L250)) — Generate a strategy proposal for each game and save it in local slot B without publication.
- **`status`** ([line 261](coach/loop.py#L261)) — Print current phase, generation, round schedule, checkpoint, slot identities, and cached gate status.
- **`tick_single`** ([line 294](coach/loop.py#L294)) — Operate the legacy shared-account A/B loop: ensure live selection, collect new results, plan revisions, and stage or refine the next experiment.
- **`tick_dual`** ([line 391](coach/loop.py#L391)) — Operate separate-account slots, wait for both results, compare/promote the better result, generate a counter, and update both accounts.
- **`finish_plan_b`** ([line 449](coach/loop.py#L449)) — Account for B's result, retain the better baseline, plan the next hypothesis, and either refine FPS or restore/stage the next racing version.
- **`stage_plan_b`** ([line 518](coach/loop.py#L518)) — Publish validated slot B while retaining A as restore point; mark B pending and keep observing A when publication cannot complete.
- **`draft_id`** ([line 536](coach/loop.py#L536)) — Hash a draft's exact strategy and optional source into its artifact identity.
- **`session_baseline`** ([line 540](coach/loop.py#L540)) — Copy the selected draft when appropriate, otherwise construct a ready baseline from the currently played slot and compute its identity.
- **`functional_draft_key`** ([line 548](coach/loop.py#L548)) — Hash strategy and source while excluding descriptive name/thesis fields to detect repeated implementations.
- **`racing_evidence_key`** ([line 553](coach/loop.py#L553)) — Hash current racing match/trace/public evidence, draft/session identities, provider, execution/effect audits, and relevant evaluation/planning source.
- **`publication_covers_session`** ([line 575](coach/loop.py#L575)) — Require a complete publication receipt, exact draft/live identities, version response, and activation time matching the target round.
- **`session_step`** ([line 588](coach/loop.py#L588)) — Refresh evidence, freeze selection, manage release/preflight/recovery windows, observe new results, and run or delegate authorized session research.
- **`watch_manual_game`** ([line 930](coach/loop.py#L930)) — Poll and record own completed results, provenance and evidence while leaving generation and submission to explicit controls.
- **`refresh_racing_draft`** ([line 961](coach/loop.py#L961)) — Refresh only the selected racing dispatcher while retaining its driver/book, replay-validate the new snapshot, and export its new draft identity.
- **`racing_completion_review_needed`** ([line 1016](coach/loop.py#L1016)) — Detect an unuploaded model-authored ready racing draft whose experiment lacks the required current completion review.
- **`review_selected_racing_completion`** ([line 1024](coach/loop.py#L1024)) — Ask for completion metadata on the exact selected draft, validate the review, and save it without changing source, setup, or version.
- **`manual_improve`** ([line 1066](coach/loop.py#L1066)) — Generate and validate one independent local experiment, record plan verdicts, and select accepted drafts; always return False because this path does not upload.
- **`recover_published_draft`** ([line 1327](coach/loop.py#L1327)) — Reconcile a saved confirmed publication into live-slot/draft/series bookkeeping after an interrupted release.
- **`release_preflight_key`** ([line 1348](coach/loop.py#L1348)) — Hash exact FPS candidate/baseline bytes, evidence corpus, retention mode, evaluator, and admission policy to safely reuse identical preflight verdicts.
- **`validate_release`** ([line 1361](coach/loop.py#L1361)) — Check selected artifact identity and authorization, rerun current contract/replay and policy-required performance checks, or reuse an identical completed FPS preflight.
- **`require_target_round`** ([line 1459](coach/loop.py#L1459)) — Reject a replacement unless AGX still announces the exact requested round and that round remains in the future.
- **`upload_replacement`** ([line 1464](coach/loop.py#L1464)) — Require an exact ready FPS following-round candidate and confirmed frozen publication, preserve fallback provenance, and publish to that same future round.
- **`upload_draft`** ([line 1498](coach/loop.py#L1498)) — Validate the exact selected snapshot, persist upload progress, reconcile confirmed receipts, and retain explicit uncertainty when publication is interrupted.
- **`upload_draft.select_replacement`** ([line 1504](coach/loop.py#L1504)) — After successful targeted replacement, move next_draft into draft and update the session's selected/published replacement identity.
- **`upload_draft.save_progress`** ([line 1532](coach/loop.py#L1532)) — Persist only this release attempt's progress into canonical state and mark scheduled uploads as started.
- **`ensure_checkpoint`** ([line 1587](coach/loop.py#L1587)) — Study leaderboard/public results once before own-match evidence, generate or defer an initial plan, and save the checkpoint.
- **`_with_checkpoint`** ([line 1625](coach/loop.py#L1625)) — Prefix a wait/status message with the newly studied leaderboard checkpoint when one was created.
- **`ensure_plan_b`** ([line 1632](coach/loop.py#L1632)) — Generate slot B only when no strategy is already stored there.
- **`_named_loss`** ([line 1638](coach/loop.py#L1638)) — Search persisted game logs for a prior loss under the proposed revision name.
- **`promote_passing`** ([line 1656](coach/loop.py#L1656)) — In the legacy FPS path, promote a context-matching passing rewrite when the live baseline fails, subject to quota, name, and prior-loss checks.
- **`write_plan`** ([line 1705](coach/loop.py#L1705)) — Refresh evidence and diagnostic/review inputs, generate an FPS code experiment or racing setup/driver/profile proposal, then persist the unsubmitted B candidate.
- **`candidate_context`** ([line 1795](coach/loop.py#L1795)) — Hash FPS source/book, focus trace, behavior feedback, user goal, learner version, retry generation, fixtures, prompts, and admission mode.
- **`diagnose`** ([line 1808](coach/loop.py#L1808)) — Build a game-specific planning call, recover/correct structured artifacts, optionally run one development probe, and validate required rationale/evidence fields.
- **`refine_step`** ([line 2023](coach/loop.py#L2023)) — Perform one legacy FPS repair iteration per tick; retain the best passing candidate, stop on cutoff/stalls, and stage only a complete validated rewrite.
- **`runtime_code`** ([line 2074](coach/loop.py#L2074)) — Read the selected game's baseline runtime agent source from disk.
- **`gate_best`** ([line 2078](coach/loop.py#L2078)) — Cache FPS gate results by source/book, fixture bytes, and admission mode; rerun validation only when that identity changes.
- **`gate_score`** ([line 2096](coach/loop.py#L2096)) — Return the ratio of PASS markers to PASS plus FAIL markers, or zero when no checks are present.
- **`code_reads`** ([line 2102](coach/loop.py#L2102)) — Extract literal STRATEGY.get field names from source to identify book levers the policy actually reads.
- **`admitted_names`** ([line 2107](coach/loop.py#L2107)) — Collect previously live/played revision names from coach logs and persisted match records.
- **`code_book`** ([line 2122](coach/loop.py#L2122)) — Ask for source-grounded metadata/book values for passing code, preserve fixed settings for code deltas, and obtain a fresh never-admitted name.
- **`_passed_book`** ([line 2153](coach/loop.py#L2153)) — Clamp a passing candidate book and reuse its name only if new; otherwise request fresh metadata for the same source.
- **`_cause_text`** ([line 2163](coach/loop.py#L2163)) — Remove thinking blocks and return visible prose before the first fenced artifact.
- **`_thought_body`** ([line 2172](coach/loop.py#L2172)) — Extract the first think block's contents or return an empty string.
- **`_reflection_ok`** ([line 2177](coach/loop.py#L2177)) — Require at least two distinct numeric strings plus a minimum reasoning or visible-rationale length.
- **`failed_checks`** ([line 2187](coach/loop.py#L2187)) — Extract named FAIL checks from line-oriented validation reports.
- **`reconsider_fps_plan`** ([line 2191](coach/loop.py#L2191)) — After a deferred hypothesis, request one review of other supplied non-encounter measurements and retain the original hold if that alternative is unsupported.
- **`apply_code_edits`** ([line 2235](coach/loop.py#L2235)) — Apply one to eight exact unique string replacements, reject no-op/syntax errors, and reject newly added unreferenced top-level helpers.
- **`repair_signature`** ([line 2262](coach/loop.py#L2262)) — Hash the candidate context and current FAIL lines under a versioned exact-repair identity.
- **`apply_function_replacements`** ([line 2267](coach/loop.py#L2267)) — Replace one to three existing AST-located functions, optionally add connected private helpers, preserve surrounding source, and reject invalid/no-op replacements.
- **`complete_planned_patch`** ([line 2341](coach/loop.py#L2341)) — Ask the model to supply an omitted planned caller and require that correction to change only the named function.
- **`correct_unchanged_repair`** ([line 2363](coach/loop.py#L2363)) — Request one exact-edit correction for an unchanged tested repair and require semantic changes inside one to three existing function bodies.
- **`correct_unchanged_repair.interface`** ([line 2378](coach/loop.py#L2378)) — Strip changed function bodies from a parsed module so surrounding code and interfaces can be compared structurally.
- **`improve_code`** ([line 2389](coach/loop.py#L2389)) — Resume partial repairs or persistent jobs, validate diagnosis and source edits, and retain passing candidates or strictly improving partial repairs with no new failed checks.
- **`improve_code.development_probe`** ([line 2492](coach/loop.py#L2492)) — Run a named local development scenario against the current candidate/book using the available development view-angle calibration.
- **`_copy`** ([line 2792](coach/loop.py#L2792)) — Deep-copy JSON-compatible data through serialization, preserving None.
- **`_public_match`** ([line 2796](coach/loop.py#L2796)) — Remove internal underscore-prefixed match fields and expose the resolved own seat/team for persisted records.
- **`_slot_view`** ([line 2803](coach/loop.py#L2803)) — Project slot strategy, remote identities, activation/live status, latest result, and source size/hash without embedding full source.
- **`_safe_board`** ([line 2818](coach/loop.py#L2818)) — Fetch and normalize ranked leaderboard rows, returning None when the AGX request fails.
- **`log_game`** ([line 2833](coach/loop.py#L2833)) — Persist one full match/played-book/evidence/decision record and append a readable game log with the next slot snapshots.
- **`_book_diff`** ([line 2876](coach/loop.py#L2876)) — Compare two strategy dictionaries field by field and render changed values, optionally excluding thesis text.
- **`note_decision`** ([line 2890](coach/loop.py#L2890)) — Log actual source/book changes, model rationale, harness overrides, sampling, diagnosis, and advisory model identity; retain ten decision summaries.
- **`adopt`** ([line 2947](coach/loop.py#L2947)) — Copy a selected slot's book/source/result/live identity into A and merge bounded seen-match history.
- **`note_history`** ([line 2956](coach/loop.py#L2956)) — Append a bounded A/B comparison snapshot with winner, names, stop categories, and FPS book projections.
- **`ensure_live`** ([line 2973](coach/loop.py#L2973)) — Avoid duplicate publication, enforce gates/quota/identity checks, register the agent, upload/admit/publish exact bytes, and persist progress plus confirmed live state.
- **`ensure_live.progress`** ([line 3012](coach/loop.py#L3012)) — Save durable upload-stage provenance and recheck the requested replacement round immediately before publication.
- **`ensure_agent`** ([line 3068](coach/loop.py#L3068)) — Reuse the shared/slot agent ID or create and register a new AGX agent, then update the appropriate slot identities.
- **`register`** ([line 3090](coach/loop.py#L3090)) — Register an agent for the competition, tolerate existing registration, and surface website registration guidance for unauthorized API registration.
- **`upload`** ([line 3103](coach/loop.py#L3103)) — Build and checksum exact ZIP bytes, preserve/reuse idempotency identities, upload the bundle, poll admission, then publish the admitted competition version.
- **`poll_admission`** ([line 3145](coach/loop.py#L3145)) — Poll bundle status up to 30 times, respecting retry headers and returning passed/failed/rejected or still-running status.
- **`fresh_match`** ([line 3156](coach/loop.py#L3156)) — Account for all eligible returned matches, then choose the newest unseen completed/failed result after the permitted activation/evidence boundary.
- **`my_matches`** ([line 3183](coach/loop.py#L3183)) — Merge match/job/round endpoints, filter the intended competition and owned participation, deduplicate identities, and annotate the own seat/team.
- **`remember`** ([line 3235](coach/loop.py#L3235)) — Save a normalized latest result and retain the most recent 40 seen match IDs.
- **`_field_rows`** ([line 3241](coach/loop.py#L3241)) — Join participant seat/team/display names with result rank and score arrays.
- **`_slim`** ([line 3260](coach/loop.py#L3260)) — Reduce one participant row to name, rank, and score.
- **`_ahead_behind`** ([line 3264](coach/loop.py#L3264)) — Identify participants ahead/behind the own seat by racing rank or score, with opponent fallback for tied FPS results.
- **`summarize`** ([line 3286](coach/loop.py#L3286)) — Normalize match status, times, own seat/team, rank/score, round wins, nearby field rows, and error into the harness result schema.
- **`we_won`** ([line 3318](coach/loop.py#L3318)) — Recognize a racing first-place result or FPS seat score at least one, excluding failed/missing results.
- **`leaderboard`** ([line 3327](coach/loop.py#L3327)) — Fetch up to 100 competition leaderboard entries and return a dictionary response.
- **`_board_row`** ([line 3336](coach/loop.py#L3336)) — Project public leaderboard display name, rank, rating, and win-rate percentage.
- **`field_snapshot`** ([line 3345](coach/loop.py#L3345)) — Collect own leaderboard position, top players, immediate leaders, and a recent public completed match for initial context.
- **`latest_public_result`** ([line 3362](coach/loop.py#L3362)) — Read recent public matches and summarize one completed match's winner and ordered participant results.
- **`standings_behind`** ([line 3393](coach/loop.py#L3393)) — Return the three nearest lower-ranked leaderboard competitors when the own ranked entry is known.
- **`attach_standings`** ([line 3407](coach/loop.py#L3407)) — Start background own-trace/public analysis, attach nearby standings, and refresh stale public-event summaries for completed results.
- **`fps_records`** ([line 3428](coach/loop.py#L3428)) — Collect measured FPS strategy snapshots and their team-score tuples from history and current slots.
- **`fps_records.add`** ([line 3432](coach/loop.py#L3432)) — Append a plan/score pair only when both the strategy snapshot and measurable score exist.
- **`tried_stops`** ([line 3445](coach/loop.py#L3445)) — Scan dry racing logs with actual pit execution and record the best observed placing for each recognized stop category.
- **`played_for_result`** ([line 3464](coach/loop.py#L3464)) — Recover the actual played book from verified release identity or match logs, then guarded remembered/slot fallbacks without attributing future publications backward.
- **`situation_text`** ([line 3491](coach/loop.py#L3491)) — Render game-specific observed result facts and known played settings while explicitly distinguishing unsupported tactical or racing causal claims.
- **`match_series`** ([line 3552](coach/loop.py#L3552)) — Deduplicate persisted/current match summaries, order them chronologically, and render bounded game-specific evidence rows with played settings and confounders.
- **`evidence`** ([line 3630](coach/loop.py#L3630)) — Assemble initial field context or game-specific match, trace, public, learning, calibration, prior-attempt, and guidance evidence for planning.
- **`_measured_results`** ([line 3746](coach/loop.py#L3746)) — Collect history results with match identities, sort by creation time, and deduplicate each match.
- **`_finish_place`** ([line 3766](coach/loop.py#L3766)) — Prefer reconciled official racing final position, then recorded finish placement or valid published rank when finishing is not explicitly false.
- **`combat_fault`** ([line 3782](coach/loop.py#L3782)) — Describe measured zero-hit/no-shot/pistol/objective/contribution concerns while requiring carrier evidence and avoiding unsupported root-cause claims.
- **`body_block_fault`** ([line 3832](coach/loop.py#L3832)) — Report verified commanded-motion immobilization episodes without claiming geometry versus teammate collision as their cause.
- **`stall_guide`** ([line 3844](coach/loop.py#L3844)) — Compare recent measured results and return game-specific investigation guidance when progress is absent, preserving track/version/confounding limits.
- **`choose`** ([line 3875](coach/loop.py#L3875)) — Compare racing positions or FPS health/result/contribution tuples and choose B only when strictly better; ties retain A.
- **`choose.fps_key`** ([line 3889](coach/loop.py#L3889)) — Rank FPS results by absence of measured combat faults, team score/rounds, then per-round kills/hits and fewer deaths.
- **`sampling_for`** ([line 3901](coach/loop.py#L3901)) — Adjust temperature by loss streak, task type, and outcome while keeping code generation within a lower temperature cap.
- **`_same_book`** ([line 3924](coach/loop.py#L3924)) — Compare books after removing descriptive name and thesis fields.
- **`_same_book.strip`** ([line 3926](coach/loop.py#L3926)) — Return functional strategy fields excluding name and thesis.
- **`effective_proposal`** ([line 3931](coach/loop.py#L3931)) — Filter FPS changes to source-read fields, clamp the proposal, and enforce one changed lever group for FPS.
- **`proposal_problem`** ([line 3939](coach/loop.py#L3939)) — Reject functionally unchanged proposals and racing edits spanning multiple independent fields except the coupled tyre/stop schedule.
- **`propose`** ([line 3949](coach/loop.py#L3949)) — Reuse a persistent diagnosis/job or diagnose anew, dispatch racing driver/profile/setup authoring, validate distinct bounded changes, and repair malformed proposals.
- **`propose.normalize`** ([line 4022](coach/loop.py#L4022)) — Honor racing deferrals, extract an optional strategy envelope, and clamp/filter it into an effective candidate.
- **`propose.problem`** ([line 4028](coach/loop.py#L4028)) — Check functional change, repeated racing implementations, and the current racing experiment contract.
- **`report`** ([line 4068](coach/loop.py#L4068)) — Render recent A/B results, comparison history, and admission faults as a compact proposal context.
- **`waiting`** ([line 4081](coach/loop.py#L4081)) — Format the next published round time, interval, and failed-round note while waiting for a slot result.
- **`round_payload`** ([line 4089](coach/loop.py#L4089)) — Fetch a competition's current/next round state and normalize non-dictionary responses to empty data.
- **`public_round`** ([line 4095](coach/loop.py#L4095)) — Format the next published round and interval or return unavailable.
- **`refine_deadline`** ([line 4107](coach/loop.py#L4107)) — Derive the legacy refinement cutoff 32 minutes before the announced next round.
- **`activation_time`** ([line 4116](coach/loop.py#L4116)) — Use the announced upcoming start, advance one interval if already passed, or fall back to current UTC time when absent.
- **`quota_open`** ([line 4129](coach/loop.py#L4129)) — Allow unlimited uploads when the cap is zero; otherwise compare today's per-account attempt count against the configured cap.
- **`note_upload`** ([line 4138](coach/loop.py#L4138)) — Increment the current UTC-day account upload ledger and retain only today's and yesterday's buckets.
- **`_ledger`** ([line 4152](coach/loop.py#L4152)) — Read the upload-count ledger, returning an empty dictionary when missing or malformed.
- **`_ident`** ([line 4161](coach/loop.py#L4161)) — Derive a short SHA-256 account identifier without storing the raw API key in the quota ledger.
- **`digest`** ([line 4165](coach/loop.py#L4165)) — Hash canonical sorted strategy JSON and exact source text into a stable artifact identity.
- **`find_id`** ([line 4169](coach/loop.py#L4169)) — Search top-level and nested bundle/submission fields for a submission identity while excluding an admission object's own ID.
- **`admission_of`** ([line 4184](coach/loop.py#L4184)) — Normalize string/object/top-level admission status and fault fields from varying AGX response envelopes.
- **`_retry_header`** ([line 4201](coach/loop.py#L4201)) — Parse a numeric Retry-After delay with a minimum of one second, defaulting to three seconds.
- **`load_state`** ([line 4208](coach/loop.py#L4208)) — Load and backfill slot/history defaults or initialize a manual-control state with a seeded A strategy and empty B.
- **`save_state`** ([line 4233](coach/loop.py#L4233)) — Atomically persist canonical or draft-work state; route isolated workers only to their validated research workspace path.

#### `coach/continuous.py`

**Source:** [coach/continuous.py](coach/continuous.py) · **Named functions:** 18

**Job:** Isolate research generation from the singleton coach that owns canonical state and timed publication.

- **`read`** ([line 29](coach/continuous.py#L29)) — Load dictionary JSON from a path, returning an empty dictionary for missing, malformed, or non-dictionary data.
- **`write`** ([line 35](coach/continuous.py#L35)) — Atomically replace a JSON file using a unique temporary file and remove leftover temporary output.
- **`job`** ([line 42](coach/continuous.py#L42)) — Read the current research/job.json descriptor from the selected state store.
- **`evidence_version`** ([line 45](coach/continuous.py#L45)) — Identify current played match, verified trace, public-analysis status, and the racing evaluator version when applicable.
- **`result_context`** ([line 55](coach/continuous.py#L55)) — Hash played source/book, evidence, session planning identities, admission policy, evaluator corpus, and planning code to bind worker results.
- **`active`** ([line 79](coach/continuous.py#L79)) — Test the process-independent worker file lock, with a short startup grace period before the child acquires it.
- **`freeze`** ([line 96](coach/continuous.py#L96)) — At selection time, copy the ready draft or confirmed live artifact into an immutable session release snapshot.
- **`enable`** ([line 114](coach/continuous.py#L114)) — Enable continuous research for an active session and freeze its submission snapshot when selection is due.
- **`working`** ([line 122](coach/continuous.py#L122)) — Prefer the retained next-round draft over the current selected draft as the research parent.
- **`promote`** ([line 126](coach/continuous.py#L126)) — Move a retained next-round candidate into the current draft, updating counted-series numbering and release files when needed.
- **`sync`** ([line 139](coach/continuous.py#L139)) — Enable/freeze sessions, reconcile racing evaluation, refresh its background preparation, save changes, and collect completed research.
- **`collect`** ([line 152](coach/continuous.py#L152)) — Merge worker science/results, discard stale parents or stopped sessions, flag changed-context candidates for revalidation, and retain post-selection work for the next round.
- **`eligible`** ([line 270](coach/continuous.py#L270)) — Require an enabled continuous session, played match and working strategy; honor author reservations and retry backoff with evidence-change/repair exceptions.
- **`cached_deferral`** ([line 287](coach/continuous.py#L287)) — Reuse matching persistent-plan or game-specific evidence holds rather than repeating the same diagnosis.
- **`experiment_provider`** ([line 305](coach/continuous.py#L305)) — Apply a temporary Qwen override only while its exact match and selected draft still match the operator experiment.
- **`start_next`** ([line 315](coach/continuous.py#L315)) — Select eligible FPS/racing work, snapshot isolated input and provenance, spawn one research subprocess, and persist job/session progress.
- **`run_worker`** ([line 359](coach/continuous.py#L359)) — Lock the isolated worker, prepare racing evidence when needed, run local improvement, and write output plus completed/wait/error status.
- **`view`** ([line 393](coach/continuous.py#L393)) — Project active research metadata and the isolated worker's current improvement plan for the dashboard.

#### `coach/sessions.py`

**Source:** [coach/sessions.py](coach/sessions.py) · **Named functions:** 5

**Job:** Derive improvement/release timing from AGX round times and enforce legacy cycle deadlines.

- **`timestamp`** ([line 15](coach/sessions.py#L15)) — Parse an ISO timestamp and reject timezone-naive round times.
- **`new`** ([line 21](coach/sessions.py#L21)) — Require a future published round and create a session with upload 12 minutes before it and selection one minute earlier.
- **`stage`** ([line 33](coach/sessions.py#L33)) — Derive off/complete/missed/upload/settling/ready/stalled/improve from session flags, round-relative time, and no-progress count.
- **`until`** ([line 47](coach/sessions.py#L47)) — Install a wall-clock SIGALRM deadline around work and restore the previous handler and timer afterward.
- **`until.expire`** ([line 53](coach/sessions.py#L53)) — Raise the Deadline control exception when the wall-clock timer expires.

#### `coach/round_control.py`

**Source:** [coach/round_control.py](coach/round_control.py) · **Named functions:** 3

**Job:** Enforce an explicit direct-authored draft reservation until its target round begins.

- **`reservation`** ([line 6](coach/round_control.py#L6)) — Return an unexpired codex-authored round reservation, otherwise None.
- **`require_model_allowed`** ([line 14](coach/round_control.py#L14)) — Reject model generation while a direct-authored round reservation is active.
- **`require_upload_allowed`** ([line 20](coach/round_control.py#L20)) — During a reservation, permit publication only for its exact draft identity and codex author.

#### `coach/manual_jobs.py`

**Source:** [coach/manual_jobs.py](coach/manual_jobs.py) · **Named functions:** 8

**Job:** Serialize game-scoped operator requests and retain an audit trail across coach restarts.

- **`guard`** ([line 15](coach/manual_jobs.py#L15)) — Hold an exclusive queue file lock for request mutations and release it on exit.
- **`read`** ([line 22](coach/manual_jobs.py#L22)) — Load JSON from a request path or return None for missing/invalid data.
- **`audit`** ([line 26](coach/manual_jobs.py#L26)) — Append timestamped request lifecycle events, game/action identity, and extra details to JSONL.
- **`running`** ([line 32](coach/manual_jobs.py#L32)) — Read the current running request for one game.
- **`enqueue`** ([line 35](coach/manual_jobs.py#L35)) — Validate game/action and optional exact-round FPS replacement, deduplicate matching requests, then atomically queue and audit the request.
- **`claim`** ([line 58](coach/manual_jobs.py#L58)) — Lock and move a matching queued request into running state with a process ID; reject mismatched game identities.
- **`finish`** ([line 76](coach/manual_jobs.py#L76)) — Audit success/error and clear the running marker only when it belongs to the completed request.
- **`recover_interrupted`** ([line 85](coach/manual_jobs.py#L85)) — Remove and audit running markers whose recorded process no longer exists so controls can recover after restart.

#### `coach/improvement_plan.py`

**Source:** [coach/improvement_plan.py](coach/improvement_plan.py) · **Named functions:** 17

**Job:** Persist independent model experiments, bounded implementation/repair attempts, and evidence-bound waiting.

- **`_now`** ([line 16](coach/improvement_plan.py#L16)) — Return the current UTC timestamp in ISO format.
- **`focus`** ([line 20](coach/improvement_plan.py#L20)) — Select the pinned candidate evidence inside workspaces, otherwise prefer the current played slot's latest match.
- **`basis`** ([line 29](coach/improvement_plan.py#L29)) — Hash game evidence, relevant policy source, plan generation, and provider identity while excluding mutable trial-selection bookkeeping.
- **`matching`** ([line 52](coach/improvement_plan.py#L52)) — Return the stored plan only when its schema and evidence basis match.
- **`current`** ([line 57](coach/improvement_plan.py#L57)) — Find the first queued, implementing, or repair job in the plan.
- **`holding`** ([line 62](coach/improvement_plan.py#L62)) — Distinguish no matching plan from executable work and an exhausted plan that should wait for evidence.
- **`archive`** ([line 70](coach/improvement_plan.py#L70)) — Remove the current plan and retain the four most recent plans with rationales and verdicts.
- **`install`** ([line 77](coach/improvement_plan.py#L77)) — Turn a diagnosis and up to two distinct follow-ups into independent queued jobs, or install an explicit evidence/no-change hold.
- **`planning_failed`** ([line 110](coach/improvement_plan.py#L110)) — Retain up to two malformed planning errors; allow one retry before entering a visible evidence hold.
- **`begin`** ([line 123](coach/improvement_plan.py#L123)) — Mark the current matching job as implementing, pin its job ID, and return a copy of its diagnosis.
- **`update_artifact`** ([line 133](coach/improvement_plan.py#L133)) — Replace the active job diagnosis with the refined artifact while omitting nested follow-up jobs.
- **`validating`** ([line 140](coach/improvement_plan.py#L140)) — Mark the pinned current job's stage as validation.
- **`finish`** ([line 146](coach/improvement_plan.py#L146)) — Record a verdict, increment attempts, choose passed/repair/blocked status, and wait for results once all jobs finish.
- **`reopen`** ([line 167](coach/improvement_plan.py#L167)) — Resume an active plan or archive exhausted work and increment plan generation after an explicit improve request.
- **`view`** ([line 179](coach/improvement_plan.py#L179)) — Return a compact plan/job projection only when it belongs to the current evidence match.
- **`execution`** ([line 190](coach/improvement_plan.py#L190)) — Return the current objective, copied job, and instructions to implement the accepted hypothesis using actual feedback.
- **`prompt`** ([line 199](coach/improvement_plan.py#L199)) — Build planning instructions for independent experiments and game-specific contracts, adapting measurement requirements to admission policy.

#### `coach/improvement_queue.py`

**Source:** [coach/improvement_queue.py](coach/improvement_queue.py) · **Named functions:** 7

**Job:** Project execution order, current work, retry windows, evidence holds, and scheduled releases for the UI.

- **`fps_focus_active`** ([line 16](coach/improvement_queue.py#L16)) — Read an operator FPS-priority watch and keep it active until a different validated offline experiment is selected.
- **`read`** ([line 26](coach/improvement_queue.py#L26)) — Read scheduler cursor JSON, returning an empty dictionary when unavailable or invalid.
- **`mark`** ([line 31](coach/improvement_queue.py#L31)) — Let only the recorded singleton coach PID atomically update the durable scheduler activity cursor.
- **`order`** ([line 47](coach/improvement_queue.py#L47)) — Choose due releases plus requested/default games, prioritizing release time and then FPS.
- **`order.priority`** ([line 51](coach/improvement_queue.py#L51)) — Construct the sort key from due-release urgency/time, fixed FPS priority, then recorded work/completion fields.
- **`_date`** ([line 58](coach/improvement_queue.py#L58)) — Parse a session timestamp, returning None for invalid input.
- **`view`** ([line 63](coach/improvement_queue.py#L63)) — Combine coach/worker activity, sessions, manual requests, plan holds, reservations, and retry times into queue rows with conditional estimates.

### Submission identity, validation, and release

#### `coach/strategies.py`

**Source:** [coach/strategies.py](coach/strategies.py) · **Named functions:** 19

**Job:** Define seeded game books, legal fields/ranges, map overrides, one-lever policy, and serialization.

- **`seed`** ([line 67](coach/strategies.py#L67)) — Return a JSON-deep-copied seeded racing or FPS strategy so callers cannot mutate the shared template.
- **`_clip`** ([line 71](coach/strategies.py#L71)) — Bound a value between the supplied minimum and maximum.
- **`_text`** ([line 75](coach/strategies.py#L75)) — Collapse whitespace, cap descriptive text length, and supply a fallback label when empty.
- **`clamp`** ([line 80](coach/strategies.py#L80)) — Overlay supported model fields onto a copied baseline, clamp game values, and validate bounded map-specific profiles.
- **`effective_racing_book`** ([line 104](coach/strategies.py#L104)) — Apply track-specific controller and stop overrides while retaining global sealed-car settings.
- **`_num`** ([line 114](coach/strategies.py#L114)) — Parse a numeric proposal value with fallback, clamp its range, and round to the requested precision.
- **`_clamp_racing`** ([line 122](coach/strategies.py#L122)) — Bound controller/car settings and normalize a one-stop dry-tyre schedule with a compound distinct from the starting tyre.
- **`_choice`** ([line 160](coach/strategies.py#L160)) — Accept a proposed categorical value only when it belongs to the allowed options, otherwise retain the default.
- **`_clamp_fps`** ([line 165](coach/strategies.py#L165)) — Normalize legal attack/defense sites, purchase style, utility, post-plant behavior, setup, and execution timing.
- **`render`** ([line 184](coach/strategies.py#L184)) — Serialize the strategy dictionary as a Python STRATEGY assignment.
- **`design_document`** ([line 189](coach/strategies.py#L189)) — Copy the sealed design template and overlay the allowed global aero, fuel, ballast, ERS, cooling, and tyre settings.
- **`caused_change`** ([line 241](coach/strategies.py#L241)) — If several lever groups changed, retain the group named by the model thesis or the first changed group and hold others at baseline.
- **`stop_kind`** ([line 266](coach/strategies.py#L266)) — Recognize an early soft-start undercut or lap-two soft-stop overcut from the strategy schedule.
- **`fps_snapshot`** ([line 282](coach/strategies.py#L282)) — Return a compact named FPS book containing supported strategy fields, or None for a non-FPS/missing book.
- **`fps_score`** ([line 292](coach/strategies.py#L292)) — Extract comparable seat-score and team-round values, using negative defaults for individually missing measurements.
- **`_fps_value`** ([line 305](coach/strategies.py#L305)) — Resolve the synthetic site factor to default_site and otherwise read the requested book field.
- **`_fmt_score`** ([line 311](coach/strategies.py#L311)) — Format a score tuple for evidence text or label missing measurements.
- **`fps_measurement_text`** ([line 317](coach/strategies.py#L317)) — Group measured FPS records by defense/site/post-plant value and show each value's best observed score tuple.
- **`canonical`** ([line 336](coach/strategies.py#L336)) — Serialize sorted, Unicode-preserving JSON for stable strategy hashing.

#### `coach/bundle.py`

**Source:** [coach/bundle.py](coach/bundle.py) · **Named functions:** 5

**Job:** Build reproducible submission ZIPs containing the exact strategy, source, driver, and required assets.

- **`_write`** ([line 19](coach/bundle.py#L19)) — Write a ZIP entry with fixed timestamp, permissions, and compression so repeated builds produce identical bytes.
- **`fps_assets`** ([line 27](coach/bundle.py#L27)) — Inspect source for supported catalog/navigation loaders and collect their assets; reject legacy JSON transport when admission disallows it.
- **`write_fps_candidate`** ([line 41](coach/bundle.py#L41)) — Write candidate agent.py, rendered strategy.py, and supplied or source-selected FPS assets into an evaluation directory.
- **`build`** ([line 49](coach/bundle.py#L49)) — Package source/book for either game; unpack racing driver snapshots, apply profile overrides, and include track assets and sealed design JSON.
- **`ensure_racing_template`** ([line 78](coach/bundle.py#L78)) — Prefer cached or distributed racing templates; download and decode the public template only when local files are unavailable.

#### `coach/validate.py`

**Source:** [coach/validate.py](coach/validate.py) · **Named functions:** 2

**Job:** Run isolated candidate contract/behavior gates and convert subprocess reports into admission verdicts.

- **`check`** ([line 20](coach/validate.py#L20)) — Validate source and required book consumption, package a temporary candidate, run isolated FPS/racing gates with a timeout, and apply admission policy.
- **`_payload`** ([line 74](coach/validate.py#L74)) — Scan output backward for a valid JSON dictionary containing checks, ignoring malformed or unrelated lines.

#### `coach/validation_policy.py`

**Source:** [coach/validation_policy.py](coach/validation_policy.py) · **Named functions:** 14

**Job:** Apply strict or experimental admission while preserving raw measurements and hard executable contracts.

- **`mode`** ([line 16](coach/validation_policy.py#L16)) — Read the per-game admission setting, defaulting to strict for absent, invalid, or unsupported configuration.
- **`experimental`** ([line 23](coach/validation_policy.py#L23)) — Test whether the selected game's admission policy is experimental.
- **`view`** ([line 26](coach/validation_policy.py#L26)) — Describe the active policy, hard compatibility requirements, advisory measurements, and unverified-performance label.
- **`allows_behavior`** ([line 36](coach/validation_policy.py#L36)) — Allow a behavioral result when experimental admission is enabled or the measurement passed.
- **`annotated`** ([line 40](coach/validation_policy.py#L40)) — Attach allowed/policy/measurement status to a result without changing its raw verdict.
- **`functional`** ([line 45](coach/validation_policy.py#L45)) — Under strict policy use the gate verdict; under experimental policy require API/runtime/action checks and render tactical failures as warnings.
- **`replay`** ([line 62](coach/validation_policy.py#L62)) — Run recorded-input compatibility, preserving hard runtime failures while allowing missing evidence or caught legal fallbacks as experimental warnings.
- **`driver_allowed`** ([line 81](coach/validation_policy.py#L81)) — Under experimental racing admission reject runtime/action/map-binding failures while treating other driver measurements as advisory.
- **`assess_driver`** ([line 87](coach/validation_policy.py#L87)) — Run racing driver assessment and convert unavailable evidence into an explicitly unknown experimental result when policy permits.
- **`selection`** ([line 95](coach/validation_policy.py#L95)) — Preserve strict selection or wrap experimental eligibility while retaining the original simulator decision and warnings.
- **`instruction`** ([line 101](coach/validation_policy.py#L101)) — Return experimental planning guidance that preserves executable integrity and requires a source-grounded hypothesis and next-match falsifier.
- **`prompt`** ([line 113](coach/validation_policy.py#L113)) — Create a decorator that injects the selected admission policy into generated model messages.
- **`prompt.decorate`** ([line 114](coach/validation_policy.py#L114)) — Wrap a prompt builder while preserving its function metadata.
- **`prompt.decorate.wrapped`** ([line 116](coach/validation_policy.py#L116)) — Resolve the game, build messages, and append or prepend experimental instructions to the system message when active.

#### `fps/coach/validation_inputs.py`

**Source:** [fps/coach/validation_inputs.py](fps/coach/validation_inputs.py) · **Named functions:** 1

**Job:** Fingerprint executable FPS evaluation dependencies, Python version, map data, and bundled navigation assets.

- **`evaluator_fingerprint`** ([line 7](fps/coach/validation_inputs.py#L7)) — Hash evaluator module bytes, Python version, kit map JSON, training contract, and available navigation code/assets to invalidate stale verdicts.

#### `coach/release.py`

**Source:** [coach/release.py](coach/release.py) · **Named functions:** 1

**Job:** Export exact validated draft bytes and checksum manifests into immutable local release archives.

- **`prepare`** ([line 15](coach/release.py#L15)) — Verify ready draft identity, stamp its local version, build deterministic ZIP/source files, reject changed existing bytes, and write a checksum/provenance manifest.

#### `coach/release_preview.py`

**Source:** [coach/release_preview.py](coach/release_preview.py) · **Named functions:** 8

**Job:** List and retrieve reviewed submission files after verifying archive identity and checksums.

- **`_identity`** ([line 14](coach/release_preview.py#L14)) — Recompute draft identity and return it only when stored identity is absent or matches source/book contents.
- **`_published`** ([line 21](coach/release_preview.py#L21)) — Recognize a draft as published when its uploaded identity or current live slot hash matches.
- **`selection`** ([line 28](coach/release_preview.py#L28)) — Choose a frozen unpublished snapshot, selected draft, following-round draft, or confirmed replacement with an explicit scope label.
- **`_inside`** ([line 41](coach/release_preview.py#L41)) — Resolve a file path and reject anything outside the configured release store.
- **`_verified`** ([line 47](coach/release_preview.py#L47)) — Require archive/manifest colocated inside the release store and verify ZIP bytes against both manifest checksum entries.
- **`_listing`** ([line 59](coach/release_preview.py#L59)) — Cache a verified archive's metadata, byte count, and non-directory member list by file signature.
- **`view`** ([line 66](coach/release_preview.py#L66)) — Render selected submission status, timing, version, archive, and member URLs only when manifest and draft provenance match.
- **`read_file`** ([line 95](coach/release_preview.py#L95)) — Validate game/hash/member identifiers, find the matching immutable archive, verify checksums, and return ZIP or permitted member bytes and download metadata.

#### `coach/series.py`

**Source:** [coach/series.py](coach/series.py) · **Named functions:** 7

**Job:** Separate counted-period results and local release numbering from trials, build revisions, and AGX version IDs.

- **`played_book`** ([line 5](coach/series.py#L5)) — Recover STRATEGY from checksum-verified release ZIPs matching the verified own-seat trace source/version; return unknown for ambiguous provenance.
- **`timestamp`** ([line 44](coach/series.py#L44)) — Parse a timezone-aware series date and normalize it to UTC.
- **`configure`** ([line 50](coach/series.py#L50)) — Initialize a new counted-series identity and version counter when its start changes, preserving a draft's prior trial revision.
- **`version`** ([line 62](coach/series.py#L62)) — Return a draft's existing release number or the next available counted-series number.
- **`stamp`** ([line 67](coach/series.py#L67)) — Attach current series ID and local version to a draft without advancing the counter.
- **`admitted`** ([line 73](coach/series.py#L73)) — Record confirmed platform version/bundle provenance and advance local series numbering only for a newly admitted draft identity.
- **`view`** ([line 96](coach/series.py#L96)) — Filter outcomes from the counted start and report trial/counting phase, totals, next version, and current loss streak.

### Match collection, attribution, and awareness

#### `coach/recording.py`

**Source:** [coach/recording.py](coach/recording.py) · **Named functions:** 16

**Job:** Reads public event streams and selected static metadata to produce game-specific own-seat facts and human-readable evidence text.

- **`schema_for`** ([line 16](coach/recording.py#L16)) — Choose the current FPS-specific or racing event-summary schema identifier.
- **`fetch_events`** ([line 20](coach/recording.py#L20)) — Read the replay index, concatenate all public-event chunks before decoding split JSONL objects, and return None for absent recordings.
- **`_layout`** ([line 44](coach/recording.py#L44)) — Locate the leading JSON object in a replay index and decode its layout while ignoring the trailing binary frame table.
- **`read`** ([line 56](coach/recording.py#L56)) — Fetch public events, derive own-seat game facts, attach racing track/car metadata when available, and return schema-tagged facts plus rendered text.
- **`static_metadata`** ([line 83](coach/recording.py#L83)) — Read the first public-static chunk and return its initial_metadata record, or an empty object when absent.
- **`static_cars`** ([line 93](coach/recording.py#L93)) — Extract and seat-sort public design summaries, retaining published fuel, aero, ballast, radiator, ERS, compound, and shared setup fields.
- **`_racing`** ([line 121](coach/recording.py#L121)) — Aggregate qualifying/finish/pit/retirement/weather/pass/incident/ERS events for the own seat and retain comparable published field timings.
- **`_racing.rows`** ([line 122](coach/recording.py#L122)) — Filter racing events by event kind and membership of the own seat in each event's seats.
- **`_fps`** ([line 208](coach/recording.py#L208)) — Aggregate completed rounds, shots/hits, attributed plants, purchases, side-specific reasons, faults/reloads, and confirmed combat attribution for the own seat.
- **`_fps.split`** ([line 234](coach/recording.py#L234)) — Count recorded round-end reasons for the requested set of round indices.
- **`_text`** ([line 271](coach/recording.py#L271)) — Dispatch facts to the racing or FPS evidence-text renderer.
- **`_racing_text`** ([line 277](coach/recording.py#L277)) — Render classification, qualifying, published laps, weather, pits, passes, ERS, finish, and field setup evidence with comparison limits.
- **`_num_text`** ([line 354](coach/recording.py#L354)) — Render integral floating-point values without a decimal suffix and stringify other values normally.
- **`_field_text`** ([line 360](coach/recording.py#L360)) — Render one setup line per public car, mark the own seat, and report design fields shared by the whole field.
- **`_fps_text`** ([line 390](coach/recording.py#L390)) — Render own/team combat, purchases, plants, attack/defend reasons and faults, explicitly retaining unknown attribution and observed failure caveats.
- **`_fps_text.reasons`** ([line 395](coach/recording.py#L395)) — Render sorted reason counts as comma-separated text, using none when no reasons are available.

#### `coach/training.py`

**Source:** [coach/training.py](coach/training.py) · **Named functions:** 8

**Job:** Retrieves and verifies authorized own-seat exports, prepares derived calibration, and runs cached isolated chronological compatibility replay.

- **`_save`** ([line 28](coach/training.py#L28)) — Write JSON to a unique temporary file in the target directory, atomically replace the destination, and clean up the temporary file.
- **`paths`** ([line 40](coach/training.py#L40)) — Validate game, match UUID, and own-seat range before constructing raw JSONL and summary-cache paths.
- **`summarize`** ([line 50](coach/training.py#L50)) — Verify metadata/seat/completion, count and hash original decision bytes, collect recorded behavior/fault evidence, and reject incomplete or mismatched exports.
- **`read`** ([line 133](coach/training.py#L133)) — Reuse unchanged verified caches, enqueue racing calibration even on cache hits, and otherwise run synchronous retrieval or a shared background export worker.
- **`_read`** ([line 167](coach/training.py#L167)) — Acquire the per-game nonblocking export lock, return preparation feedback when busy, and release the lock after retrieval/verification.
- **`_read_export`** ([line 181](coach/training.py#L181)) — Poll or download own-seat exports, honor retention/retry rules, verify original bytes, fit calibration, capture derived features, and persist retry-classified failures.
- **`text`** ([line 246](coach/training.py#L246)) — Render training evidence with verified-version attribution, or explicitly label unavailable trace metrics as unknown.
- **`check_replay`** ([line 257](coach/training.py#L257)) — Require current verified inputs under latest-only retention, validate file identity, package the candidate, run cached isolated replay, and distinguish compatibility failures from evaluator unavailability.

#### `coach/public_match_data.py`

**Source:** [coach/public_match_data.py](coach/public_match_data.py) · **Named functions:** 6

**Job:** Downloads, caches, and analyzes public FPS/racing event, static-scene, and compressed frame exports in background workers.

- **`InvalidExport.__init__`** ([line 19](coach/public_match_data.py#L19)) — Attach the corrupt export path to a ValueError so collection can remove the bad download before retrying.
- **`rows`** ([line 24](coach/public_match_data.py#L24)) — Detect gzip by its magic bytes, stream JSON object rows, and wrap decoding/compression failures with the offending export path.
- **`save`** ([line 39](coach/public_match_data.py#L39)) — Write an indented JSON summary through a temporary file and replace the destination atomically.
- **`sha`** ([line 44](coach/public_match_data.py#L44)) — Compute a file SHA-256 incrementally in one-megabyte chunks.
- **`read`** ([line 51](coach/public_match_data.py#L51)) — Validate match/seat identity, honor archived summaries and retry deadlines, reuse verified analysis, or schedule/collect the per-game background export job.
- **`collect`** ([line 78](coach/public_match_data.py#L78)) — Download missing events/static/frames, run the supplied analyzer, save verified checksummed provenance, or persist a bounded-error retry result.

#### `coach/match_retention.py`

**Source:** [coach/match_retention.py](coach/match_retention.py) · **Named functions:** 7

**Job:** Applies optional latest-match-only raw-data retention after durable historical summaries and derived training features are saved.

- **`latest_only`** ([line 15](coach/match_retention.py#L15)) — Read the applicable retention policy and enable pruning only when its mode is latest_per_game.
- **`_read`** ([line 21](coach/match_retention.py#L21)) — Read a JSON file, returning an empty object when the file is missing or malformed.
- **`_read_markdown`** ([line 26](coach/match_retention.py#L26)) — Extract and decode the first fenced JSON record from an archived Markdown match summary.
- **`archived`** ([line 33](coach/match_retention.py#L33)) — Normalize the match UUID and return its history path only when latest-only retention is active and the summary exists.
- **`_created`** ([line 40](coach/match_retention.py#L40)) — Read a local match log and prefer its result creation timestamp over the outer log timestamp.
- **`prune`** ([line 45](coach/match_retention.py#L45)) — Keep the newest verified match, preserve derived ML/calibration data, archive older facts, verify the summary, then remove older raw caches.
- **`recent`** ([line 132](coach/match_retention.py#L132)) — Load archived match summaries, retain compact result/combat/training provenance, and return the newest requested number.

#### `coach/outcomes.py`

**Source:** [coach/outcomes.py](coach/outcomes.py) · **Named functions:** 5

**Job:** Account for completed matches once per identity and recompute chronological outcomes and loss streaks.

- **`outcome`** ([line 8](coach/outcomes.py#L8)) — Classify completed FPS team scores or racing finish/rank evidence as win/loss/draw/unknown; unsuccessful matches are void.
- **`_time`** ([line 30](coach/outcomes.py#L30)) — Convert a result creation/finish timestamp to sortable epoch seconds, placing invalid dates before valid results.
- **`sync`** ([line 38](coach/outcomes.py#L38)) — Merge completed results by match ID, sort chronologically, and recompute the loss streak with its known boundary and evidence scope.
- **`eligible`** ([line 69](coach/outcomes.py#L69)) — Accept completed, non-canary, rated ranked matches for historical accounting.
- **`bootstrap`** ([line 74](coach/outcomes.py#L74)) — Rebuild initial outcome accounting from selected slots, history, and eligible persisted logs when the ledger schema is absent.

#### `coach/map_catalog.py`

**Source:** [coach/map_catalog.py](coach/map_catalog.py) · **Named functions:** 3

**Job:** Retain compact per-map match facts and separate exact map identities from family-level evidence.

- **`family`** ([line 9](coach/map_catalog.py#L9)) — Normalize an exact map/track identifier into a known family name, returning None for unknown identifiers.
- **`evidence`** ([line 15](coach/map_catalog.py#L15)) — Merge logged, retained, and current match facts by match ID, group by map family, and return counts plus three recent examples each.
- **`record`** ([line 44](coach/map_catalog.py#L44)) — Persist compact match/map facts after analysis and retain FPS movement references independently of raw replay files.

#### `coach/map_awareness.py`

**Source:** [coach/map_awareness.py](coach/map_awareness.py) · **Named functions:** 19

**Job:** Build cached, exact-map spatial diagnostics from verified public and own-seat evidence.

- **`number`** ([line 23](coach/map_awareness.py#L23)) — Accept finite numeric values while excluding booleans and other types.
- **`point`** ([line 27](coach/map_awareness.py#L27)) — Require a list/tuple containing at least three finite numeric coordinates.
- **`_path`** ([line 31](coach/map_awareness.py#L31)) — Validate the game and construct its map-awareness JSON path under the requested store.
- **`read`** ([line 36](coach/map_awareness.py#L36)) — Return spatial evidence only when game, optional match, and optional seat match; otherwise return a preparing advisory placeholder.
- **`_load`** ([line 46](coach/map_awareness.py#L46)) — Cache parsed geometry and its SHA-256 using path, modification time, and size as the cache key.
- **`geometry`** ([line 51](coach/map_awareness.py#L51)) — Load a known kit map family and reject geometry whose exact public map/track ID differs from the requested version.
- **`refresh`** ([line 61](coach/map_awareness.py#L61)) — Verify match/seat/public provenance, hash evidence and geometry, reuse matching results, or compute and atomically save FPS/racing spatial diagnostics.
- **`load_nav`** ([line 92](coach/map_awareness.py#L92)) — Read only the canonical static export after verifying path, checksum, and exact public map identity.
- **`Cover.__init__`** ([line 107](coach/map_awareness.py#L107)) — Validate height-bounded polygons and index them into spatial buckets for repeated approximate ray intersection queries.
- **`Cover.box`** ([line 119](coach/map_awareness.py#L119)) — Yield all five-meter spatial buckets intersecting an XY bounding rectangle.
- **`Cover.inside`** ([line 124](coach/map_awareness.py#L124)) — Test XY polygon containment by ray crossing while including points on polygon edges.
- **`Cover.hits`** ([line 132](coach/map_awareness.py#L132)) — Cache height-aware center-ray intersections against nearby cover polygons, using a stated 0.9-meter offset rather than player collision physics.
- **`graph`** ([line 155](coach/map_awareness.py#L155)) — Build positioned public navigation nodes and adjacency, adding reverse edges only for walk connections.
- **`route`** ([line 166](coach/map_awareness.py#L166)) — Snap endpoints to nearest public nodes and use Dijkstra distance search to reconstruct a route and its edge kinds.
- **`fps_checks`** ([line 185](coach/map_awareness.py#L185)) — Inspect spawn/site reference routes for connectivity, approximate cover intersections and ladders, then contextualize verified blocked-motion examples.
- **`fps_checks.check`** ([line 191](coach/map_awareness.py#L191)) — Route one position to one site and report reachability, distance, cover warnings, and ladder count.
- **`floor_heights`** ([line 233](coach/map_awareness.py#L233)) — Read up to six candidate floor heights in the geometry grid cell beneath a position.
- **`station`** ([line 240](coach/map_awareness.py#L240)) — Wrap a circuit distance and linearly interpolate nearby centerline width, curvature, grade, bank, and height fields.
- **`racing_incidents`** ([line 252](coach/map_awareness.py#L252)) — Align retirement/incident events with preceding same-phase telemetry, attach circuit geometry, and compute sample-based edge margins.

#### `coach/awareness.py`

**Source:** [coach/awareness.py](coach/awareness.py) · **Named functions:** 14

**Job:** Persist ranked model hypotheses, their observed evidence, and local validation feedback for prompts and the dashboard.

- **`_path`** ([line 16](coach/awareness.py#L16)) — Validate the game and choose its awareness-record JSON path.
- **`read`** ([line 21](coach/awareness.py#L21)) — Load a matching game record, refresh the declared objective, and attach current racing classification-rules identity.
- **`_save`** ([line 30](coach/awareness.py#L30)) — Attach update time/objective and atomically persist a hypothesis record using a unique temporary file.
- **`latest`** ([line 40](coach/awareness.py#L40)) — Select the newest match evidence among pinned candidate focus and both played-slot results.
- **`metrics`** ([line 46](coach/awareness.py#L46)) — Extract FPS contribution/KD/damage or racing classification/finish metrics from the available match evidence.
- **`begin`** ([line 61](coach/awareness.py#L61)) — Start or resume a match-bound diagnosis, preserve the previous review, and attach available spatial, entry, simulator, and sound evidence.
- **`_priorities`** ([line 80](coach/awareness.py#L80)) — Normalize up to three supplied hypotheses with bounded text/evidence/confidence, or derive an explicitly unranked fallback from the diagnosis.
- **`plan`** ([line 99](coach/awareness.py#L99)) — Parse a diagnosis, select its ranked hypothesis, retain prior validation, and mark implementation or evidence-wait state.
- **`stage`** ([line 123](coach/awareness.py#L123)) — Update the current awareness phase if a record exists.
- **`_racing_verdict`** ([line 129](coach/awareness.py#L129)) — Distinguish selection holds, unavailable measurements, unmeasured trials, and metadata-only reviews without implying mechanism failure or measured gain.
- **`validated`** ([line 155](coach/awareness.py#L155)) — Store acceptance and bounded gains/regressions, update the selected hypothesis label, and preserve experimental, utility-specific, or racing verdict distinctions.
- **`view`** ([line 183](coach/awareness.py#L183)) — Combine stored hypotheses with latest metrics, exact-map diagnostics, runtime/simulator evidence, and monitoring progress; flag evidence from an older match.
- **`prompt`** ([line 219](coach/awareness.py#L219)) — Serialize the shared hypothesis record and relevant spatial/baseline evidence with instructions to reassess rather than assume proposed code was applied.
- **`planning_contract`** ([line 229](coach/awareness.py#L229)) — Return the game-specific ranked-awareness output contract for model diagnosis.

#### `coach/performance_watch.py`

**Source:** [coach/performance_watch.py](coach/performance_watch.py) · **Named functions:** 4

**Job:** Track explicit user monitoring targets from completed matches without scheduling or submitting work.

- **`read`** ([line 14](coach/performance_watch.py#L14)) — Load the whole monitoring report or one game's progress, defaulting to empty data when unavailable.
- **`completed`** ([line 20](coach/performance_watch.py#L20)) — Merge completed ledger/slot results and recent racing logs, recover official placing/classification, and sort by match time.
- **`progress`** ([line 42](coach/performance_watch.py#L42)) — Count consecutive FPS wins or top-three racing results in the last four races and return target progress plus witness matches.
- **`refresh`** ([line 55](coach/performance_watch.py#L55)) — Recompute unmet monitoring targets, preserve already achieved targets, and atomically save combined progress and completion status.

#### `coach/ml_data.py`

**Source:** [coach/ml_data.py](coach/ml_data.py) · **Named functions:** 9

**Job:** Stores compact, integrity-checked FPS risk features and racing setup/classification datasets separately from raw observations.

- **`save_json`** ([line 26](coach/ml_data.py#L26)) — Serialize finite JSON to a uniquely named temporary file and atomically replace the destination.
- **`save_npz`** ([line 32](coach/ml_data.py#L32)) — Write compressed NumPy arrays to a unique temporary file and atomically replace the destination.
- **`fps_paths`** ([line 38](coach/ml_data.py#L38)) — Validate a match UUID and own-seat range, then derive paired FPS feature and metadata file paths.
- **`fps_saved`** ([line 45](coach/ml_data.py#L45)) — Confirm the FPS feature archive exists and matches the schema, decision digest, and metadata feature-file checksum.
- **`_clip`** ([line 54](coach/ml_data.py#L54)) — Clamp a finite numeric value into the nonnegative interval, using zero for invalid or nonnumeric inputs.
- **`fps_features`** ([line 58](coach/ml_data.py#L58)) — Normalize observable health, equipment, motion, contact, aim, readiness, sound, action, and recent-damage signals into the FPS feature vector.
- **`extract_fps`** ([line 76](coach/ml_data.py#L76)) — Verify trace identity, sample live own-seat features, label next-second HP loss/death, exclude censored negatives, and persist arrays plus provenance.
- **`racing_features`** ([line 124](coach/ml_data.py#L124)) — Resolve effective track settings and encode normalized car/controller fields, stop timing, and compound indicators into a numeric vector.
- **`racing_records`** ([line 143](coach/ml_data.py#L143)) — Extract unique succeeded own-match setups with explicit finish/classification labels, sort chronologically, and persist the racing dataset.

### FPS evidence, experiments, and gates

#### `fps/coach/fps_workflow.py`

**Source:** [fps/coach/fps_workflow.py](fps/coach/fps_workflow.py) · **Named functions:** 13

**Job:** Maintains the FPS live anchor, independent experiment provenance, retained validated navigation bases, and verified release-to-played-match attribution.

- **`anchor`** ([line 12](fps/coach/fps_workflow.py#L12)) — Select the active A/B slot and return its strategy, code, live identity and latest match ID.
- **`navigation_base_identity`** ([line 19](fps/coach/fps_workflow.py#L19)) — Expose the retained navigation base's planning identity and selected provenance hashes without treating it as full validation proof.
- **`navigation_repair_base`** ([line 26](fps/coach/fps_workflow.py#L26)) — Reuse an approved shared navigator or a narrowly changed navigation repair only when provenance and current functional progress satisfy its retention rules.
- **`_navigation_comparison_path`** ([line 59](fps/coach/fps_workflow.py#L59)) — Require an existing file inside retained local navigation-experiment reports and return its resolved path.
- **`navigation_revision`** ([line 66](fps/coach/fps_workflow.py#L66)) — Create source, baseline, bundle and comparison provenance for an explicitly authorized shared navigation repair without staging or publishing it.
- **`_shared_navigation_base`** ([line 85](fps/coach/fps_workflow.py#L85)) — Verify exact authorized repair, anchor, source/book/assets, immutable paired report, route gains and protected functions, then require current functional validation.
- **`evidence`** ([line 153](fps/coach/fps_workflow.py#L153)) — Assemble played-version facts, own/public evidence, retained summaries, live audit, experiment history, rules, ML advice and public reference constraints.
- **`comparison`** ([line 193](fps/coach/fps_workflow.py#L193)) — Extract the baseline ID and compact verdict, gain, regression, reason and evaluator identity fields from an assessment.
- **`record`** ([line 198](fps/coach/fps_workflow.py#L198)) — Append bounded experiment memory with source/book identities, actual intervention, prediction, paired measurements, admission policy and deciding comparison.
- **`_verified_identity`** ([line 240](fps/coach/fps_workflow.py#L240)) — Attach version/source identity only from a verified FPS trace for the same match and own seat.
- **`_link_release`** ([line 249](fps/coach/fps_workflow.py#L249)) — Find exactly one release matching all available verified version/bundle identities and link its draft and accepted experiment to the observed match.
- **`reconcile_observations`** ([line 268](fps/coach/fps_workflow.py#L268)) — Migrate attribution metadata, recover verified identities from current traces or retained summaries, and join observations to immutable release identities.
- **`observe`** ([line 316](fps/coach/fps_workflow.py#L316)) — Record each successful played match once, update review progress, preserve expected versus verified names, and attach measured own facts without causal claims.

#### `fps/coach/fps_context.py`

**Source:** [fps/coach/fps_context.py](fps/coach/fps_context.py) · **Named functions:** 37

**Job:** Builds bounded, source-attributed FPS planning packets, validates plans against measured evidence, and preserves rejection and intervention memory.

- **`navigation_replay`** ([line 18](fps/coach/fps_context.py#L18)) — Load the operator navigation audit only when its match ID and exact agent SHA match the supplied focus and source.
- **`source_review`** ([line 29](fps/coach/fps_context.py#L29)) — Return operator findings for the exact source, or retain only findings whose quoted function AST hashes still match.
- **`movement_comparison`** ([line 43](fps/coach/fps_context.py#L43)) — Validate historical movement-study provenance against verified public exports and own trace, then return bounded own-versus-leader summaries.
- **`_navigation_packet`** ([line 85](fps/coach/fps_context.py#L85)) — Compact oversized replay audits while retaining attribution, counts, recovery evidence, and a small number of examples.
- **`function_keys`** ([line 100](fps/coach/fps_context.py#L100)) — Hash each top-level synchronous function's AST, ignoring location metadata, to identify exact inspected function content.
- **`changed_functions`** ([line 105](fps/coach/fps_context.py#L105)) — Compare top-level function ASTs and return names added, removed, or changed; return an empty list if parsing fails.
- **`function_dependencies`** ([line 113](fps/coach/fps_context.py#L113)) — Find direct calls to locally defined functions and return their source bodies for the requested function.
- **`book_key`** ([line 122](fps/coach/fps_context.py#L122)) — Hash sorted strategy JSON after excluding descriptive name and thesis fields.
- **`tested_repair_source`** ([line 126](fps/coach/fps_context.py#L126)) — Recover this job's last rejected implementation only when filename, parent source, functional strategy, size, and content hash match.
- **`source_delta`** ([line 144](fps/coach/fps_context.py#L144)) — Canonicalize both sources without comments or docstrings and return a bounded unified diff of the actual intervention.
- **`source_delta.canonical`** ([line 146](fps/coach/fps_context.py#L146)) — Parse source, strip leading docstrings from scopes, and unparse normalized executable code into lines.
- **`behavior_tree`** ([line 158](fps/coach/fps_context.py#L158)) — Strip docstrings from parsed source unless the code explicitly inspects __doc__ or __code__, preserving those observable cases.
- **`source_key`** ([line 170](fps/coach/fps_context.py#L170)) — Hash the behavioral AST representation, falling back to raw source text when parsing fails.
- **`_section`** ([line 177](fps/coach/fps_context.py#L177)) — Decode JSON immediately after a named report marker, returning the supplied default for missing or invalid sections.
- **`_case_sample`** ([line 183](fps/coach/fps_context.py#L183)) — Select slow or failing cases while representing distinct cue gaps or rotations before filling the remaining sample slots.
- **`_diagnostic_sample`** ([line 199](fps/coach/fps_context.py#L199)) — Bound sampled diagnostic cases and retain each selected controller trace's first and final states.
- **`_case_comparison`** ([line 212](fps/coach/fps_context.py#L212)) — Pair matching case identities, count improvements, delays and lost acquisitions, and expose the largest measured changes.
- **`_encounter_feedback`** ([line 236](fps/coach/fps_context.py#L236)) — Compact paired encounter reports, factor shared context, and retain full-case comparison counts plus bounded regression examples.
- **`_development_packet`** ([line 282](fps/coach/fps_context.py#L282)) — Bound development cases, controller examples, and reference regressions while preserving measurement identities, values, and thresholds.
- **`utility_outcome`** ([line 305](fps/coach/fps_context.py#L305)) — Extract paired utility verdicts, per-case outcomes, and relevant purchase/prime/release lifecycle evidence for later jobs.
- **`_verdict_version`** ([line 325](fps/coach/fps_context.py#L325)) — Label a stored verdict as current, historical, or unknown relative to the current FPS evaluation version.
- **`_utility_reruns`** ([line 332](fps/coach/fps_context.py#L332)) — Retain bounded operator rerun summaries only for the exact match, known source/book identities, and current evaluator fingerprint.
- **`_near_policy_feedback`** ([line 351](fps/coach/fps_context.py#L351)) — Bound acquisition view/cohort diagnostics while preserving selection decisions, tradeoff risk, and counts of omitted evidence.
- **`feedback`** ([line 371](fps/coach/fps_context.py#L371)) — Parse stored evaluation-report JSON into compact feedback, preserve development-only diagnostics, and fall back to bounded plain text.
- **`development`** ([line 414](fps/coach/fps_context.py#L414)) — Translate baseline audits into measured opportunities and existing thresholds for aim, objectives, encounters, utility, and navigation.
- **`development.add`** ([line 422](fps/coach/fps_context.py#L422)) — Append a trace-specific measurement containing its baseline, direction, minimum gain, and any extra preservation constraints.
- **`review_identity`** ([line 551](fps/coach/fps_context.py#L551)) — Hash verified own-match, behavioral source/book, operator evidence, route references, navigation requests, and evaluator identity for review reuse.
- **`planning_key`** ([line 565](fps/coach/fps_context.py#L565)) — Hash current source/book, verified match evidence, evaluator and fixture identities, operator context, admission policy and retained navigation-base identity for planning reuse.
- **`rejection_key`** ([line 589](fps/coach/fps_context.py#L589)) — Hash behavioral evidence identity while excluding planning-format changes so equivalent failed implementations stay recognized.
- **`generation_source`** ([line 598](fps/coach/fps_context.py#L598)) — Return full source normally, or the relevant pre-contact functions and callers for a focused encounter experiment.
- **`source_reference`** ([line 614](fps/coach/fps_context.py#L614)) — Token-match a proposed source excerpt against the named current function; this validates evidence pointers without applying edits.
- **`source_reference.tokens`** ([line 616](fps/coach/fps_context.py#L616)) — Tokenize source while discarding comments, whitespace, indentation, and line-boundary tokens for formatting-insensitive evidence matching.
- **`validate_plan`** ([line 639](fps/coach/fps_context.py#L639)) — Validate the hypothesis, source reference, scope, requested measurements and predicted gain against actual supplied evidence before generation.
- **`gate_digest`** ([line 725](fps/coach/fps_context.py#L725)) — Compact a gate report into passing-check names and counts plus up to eight bounded failures, preserving instructions to retain every passing check.
- **`evidence`** ([line 732](fps/coach/fps_context.py#L732)) — Assemble current source, measured opportunities, match provenance, operator findings and durable attempts; produce bounded utility, navigation, encounter, or general packets.
- **`lean`** ([line 985](fps/coach/fps_context.py#L985)) — Replace the verbose FPS code card with its contract section in each model message.
- **`previous_rejection`** ([line 991](fps/coach/fps_context.py#L991)) — Find a matching rejected source/book under the same match, anchor, incumbent and behavioral evidence; disable this shortcut for experimental admission.

#### `fps/coach/fps_match_data.py`

**Source:** [fps/coach/fps_match_data.py](fps/coach/fps_match_data.py) · **Named functions:** 4

**Job:** Combines public FPS exports with verified own-seat observations into combat, movement, entry, visibility and objective diagnostics.

- **`FireMotionAudit.__init__`** ([line 19](fps/coach/fps_match_data.py#L19)) — Sort public fire events and initialize per-shooter counters and a streaming cursor.
- **`FireMotionAudit.step`** ([line 24](fps/coach/fps_match_data.py#L24)) — Attach fire events to exact or bracketing public frames and count moving/crouched samples without inferring shot-time motion from brackets.
- **`read`** ([line 40](fps/coach/fps_match_data.py#L40)) — Delegate cached or background FPS export retrieval and analysis using the current analysis schema.
- **`analyze`** ([line 44](fps/coach/fps_match_data.py#L44)) — Validate complete monotonic public exports, compare all seats and the top killer, and enrich movement/objective/visibility diagnostics from verified own observations.

#### `fps/coach/fps_reference.py`

**Source:** [fps/coach/fps_reference.py](fps/coach/fps_reference.py) · **Named functions:** 4

**Job:** Caches bounded public top-player references without requesting opponent source or private decisions.

- **`load`** ([line 13](fps/coach/fps_reference.py#L13)) — Read the saved public reference JSON, returning an empty record if missing or invalid.
- **`select_matches`** ([line 18](fps/coach/fps_reference.py#L18)) — Choose recent successful non-canary matches that add coverage of leaderboard display names, up to the configured limit.
- **`refresh`** ([line 33](fps/coach/fps_reference.py#L33)) — Fetch leaderboard, bounded public match events and current rules, summarize leader-associated seats, and atomically cache evidence for one hour.
- **`text`** ([line 71](fps/coach/fps_reference.py#L71)) — Render bounded cached rules, leaders and public samples, or an explicit unavailable-reference message.

#### `fps/coach/fps_route_learning.py`

**Source:** [fps/coach/fps_route_learning.py](fps/coach/fps_route_learning.py) · **Named functions:** 11

**Job:** Retains map/geometry/side-specific own-versus-leader movement references and directs planning toward supported requested navigation measurements.

- **`_simplify`** ([line 21](fps/coach/fps_route_learning.py#L21)) — Recursively simplify timestamped 3D paths by retaining points whose distance from the endpoint segment exceeds tolerance.
- **`MovementAudit.__init__`** ([line 36](fps/coach/fps_route_learning.py#L36)) — Index complete round boundaries, side assignments, own/leader fire timing and conservative kill/death attribution.
- **`MovementAudit.step`** ([line 64](fps/coach/fps_route_learning.py#L64)) — Measure adjacent alive travel, spawn exposure, exits, site proximity, sampled opening paths and holds, plus equal same-team opening intervals.
- **`MovementAudit.summary`** ([line 104](fps/coach/fps_route_learning.py#L104)) — Aggregate own/leader movement by role and retain bounded leader paths and holds with exact map/geometry identity and observational limits.
- **`_lock`** ([line 145](fps/coach/fps_route_learning.py#L145)) — Acquire an exclusive filesystem lock around updates to retained route-learning records.
- **`record`** ([line 153](fps/coach/fps_route_learning.py#L153)) — Validate public movement provenance and atomically retain up to three recent distinct match summaries for each exact map.
- **`evidence`** ([line 175](fps/coach/fps_route_learning.py#L175)) — Select matching map/geometry route history and bounded labelled previews of other maps without transferring their performance claims.
- **`navigation_focus`** ([line 214](fps/coach/fps_route_learning.py#L214)) — Load the operator navigation-focus JSON and return it only when explicitly active.
- **`probe_coverage`** ([line 220](fps/coach/fps_route_learning.py#L220)) — Return a saved connectivity audit only when match, seat, trace hash and route-probe source identity match current evidence.
- **`assess_probe_coverage`** ([line 234](fps/coach/fps_route_learning.py#L234)) — Flood-fill each exact-map constant-height surrogate, measure goal reachability, and cache a trace-bound coverage report.
- **`prioritize`** ([line 273](fps/coach/fps_route_learning.py#L273)) — Apply operator metric preferences, remove disconnected surrogate headroom, and assign supported navigation, strategy-review or utility planning priorities.

#### `fps/coach/fps_combat.py`

**Source:** [fps/coach/fps_combat.py](fps/coach/fps_combat.py) · **Named functions:** 3

**Job:** Derives conservative own-seat combat attribution from public events and formats the requested contribution goal.

- **`summarize`** ([line 6](fps/coach/fps_combat.py#L6)) — Aggregate kills, deaths, explicitly published assists, damage, opening outcomes, and deaths before firing without assigning ambiguous shared kills.
- **`summarize.killer`** ([line 9](fps/coach/fps_combat.py#L9)) — Use an explicit integer killer seat, otherwise accept a sole attacker and leave shared attribution unknown.
- **`focus_text`** ([line 41](fps/coach/fps_combat.py#L41)) — Combine contribution benchmark, played-match combat facts, and baseline audit with the user's source-grounded combat improvement objective.

#### `fps/coach/fps_contribution.py`

**Source:** [fps/coach/fps_contribution.py](fps/coach/fps_contribution.py) · **Named functions:** 2

**Job:** Calculates the post-match own-kill gap against the verified match top fragger without rewarding passive survival.

- **`benchmark`** ([line 9](fps/coach/fps_contribution.py#L9)) — Validate all ten public player rows, calculate kill gap and ratio, and score proportional contribution plus a top-frag bonus.
- **`evidence`** ([line 30](fps/coach/fps_contribution.py#L30)) — Format the contribution objective and verified benchmark as model evidence text.

#### `fps/coach/fps_contact_timing.py`

**Source:** [fps/coach/fps_contact_timing.py](fps/coach/fps_contact_timing.py) · **Named functions:** 5

**Job:** Measures own-seat visibility onset and first visible spells by role and bomb phase with exact trace attribution.

- **`_quartiles`** ([line 12](fps/coach/fps_contact_timing.py#L12)) — Return inclusive quartiles of tick durations converted to seconds, or no result for an empty sample.
- **`VisibilityTiming.__init__`** ([line 20](fps/coach/fps_contact_timing.py#L20)) — Initialize per-phase visibility records and the previous-observation cursor.
- **`VisibilityTiming.step`** ([line 24](fps/coach/fps_contact_timing.py#L24)) — Track adjacent live observations, alive duration, first visible contact, and the uninterrupted first visibility spell by round, side, and phase.
- **`VisibilityTiming.summary`** ([line 53](fps/coach/fps_contact_timing.py#L53)) — Aggregate phase cohorts into contact/no-contact counts and duration quartiles, retaining match, seat, trace, and map identity.
- **`evidence`** ([line 72](fps/coach/fps_contact_timing.py#L72)) — Return timing only when verified public analysis and own trace match the requested match, seat, map, and trace hash.

#### `fps/coach/fps_entry_risk.py`

**Source:** [fps/coach/fps_entry_risk.py](fps/coach/fps_entry_risk.py) · **Named functions:** 5

**Job:** Bins historical own-seat damage and deaths by exact map, role, height and exposure to support advisory entry hypotheses.

- **`PeekAudit.__init__`** ([line 7](fps/coach/fps_entry_risk.py#L7)) — Index own damage/death events, attacking teams, actual utility throws, and received flash events for later spatial analysis.
- **`PeekAudit.cell`** ([line 15](fps/coach/fps_entry_risk.py#L15)) — Resolve a side-specific 4×4×1.5-metre spatial bin and initialize its exposure and damage counters.
- **`PeekAudit.step`** ([line 22](fps/coach/fps_entry_risk.py#L22)) — Accumulate adjacent alive exposure and attach reached damage/death events to recorded poses, including behind-view attacker bearings.
- **`PeekAudit.summary`** ([line 43](fps/coach/fps_entry_risk.py#L43)) — Calculate exposure-normalized historical danger rates, rank repeated areas, and include utility counts and uncertainty limits.
- **`evidence`** ([line 63](fps/coach/fps_entry_risk.py#L63)) — Return entry-risk evidence only when verified public analysis matches the requested match, seat and map.

#### `fps/coach/fps_evaluation.py`

**Source:** [fps/coach/fps_evaluation.py](fps/coach/fps_evaluation.py) · **Named functions:** 5

**Job:** Selects verified replay corpora, caches paired evaluation by exact source/evaluator identity, and separates functionality from measured strategy improvement.

- **`validation_breakdown`** ([line 17](fps/coach/fps_evaluation.py#L17)) — Summarize functional PASS/FAIL counts separately from behavioral admission, combat, utility, acquisition, and navigation measurements.
- **`corpus`** ([line 51](fps/coach/fps_evaluation.py#L51)) — Select up to five verified, unchanged raw traces by match time and focus, or one trace under latest-only retention.
- **`assess`** ([line 78](fps/coach/fps_evaluation.py#L78)) — Build and cache an isolated paired replay, reserve oldest traces as holdouts, enforce evidence coverage, and return unavailable states without caching them.
- **`report`** ([line 125](fps/coach/fps_evaluation.py#L125)) — Format compact assessment plus development-only quality, blocked-motion, and combat examples while withholding holdout diagnostics.
- **`contract_repair`** ([line 144](fps/coach/fps_evaluation.py#L144)) — Accept a demonstrated functional repair without invented combat gain only when candidate replay and held-out protections show no regressions.

#### `fps/coach/fps_compare.py`

**Source:** [fps/coach/fps_compare.py](fps/coach/fps_compare.py) · **Named functions:** 2

**Job:** Runs isolated paired replay and closed-loop fixtures, compares protected responses, and reports measured gains, regressions, and evidence limitations.

- **`load`** ([line 22](fps/coach/fps_compare.py#L22)) — Load a candidate's strategy and agent in isolation, reset policy helper imports, and attach action/error monitoring.
- **`compare`** ([line 38](fps/coach/fps_compare.py#L38)) — Replay both policies on identical traces, run tactical/combat/navigation/utility probes, aggregate gains and regressions, and enforce evidence and goal requirements.

#### `fps/coach/fps_quality.py`

**Source:** [fps/coach/fps_quality.py](fps/coach/fps_quality.py) · **Named functions:** 6

**Job:** Fits effective turn/trigger response from own traces and audits angular control and firing discipline on identical recorded observations.

- **`angle`** ([line 12](fps/coach/fps_quality.py#L12)) — Wrap an angle into the interval from negative pi to pi.
- **`fit`** ([line 16](fps/coach/fps_quality.py#L16)) — Use adjacent living observations and applied controls to estimate yaw/pitch rates, timestep, trigger cycling, and observed visibility lower bounds.
- **`Audit.__init__`** ([line 63](fps/coach/fps_quality.py#L63)) — Store motion calibration and initialize aim, firing, conflict, trigger and moving-fire counters.
- **`Audit.step`** ([line 68](fps/coach/fps_quality.py#L68)) — Predict one-step camera orientation including aim punch, score visible-part alignment, and count ready, conflicting, or ineffective firing requests.
- **`Audit.summary`** ([line 103](fps/coach/fps_quality.py#L103)) — Return average angular error and firing/discipline counts, with moving-fire spread explicitly unmodelled.
- **`comparison`** ([line 112](fps/coach/fps_quality.py#L112)) — Identify meaningful aim-error or unsafe-fire improvements while preserving aligned-ready fire and preventing conflict or unsafe-fire regressions.

#### `fps/coach/fps_signals.py`

**Source:** [fps/coach/fps_signals.py](fps/coach/fps_signals.py) · **Named functions:** 6

**Job:** Detects policy-independent recorded response opportunities and measures candidate commands on those same contexts.

- **`action_key`** ([line 12](fps/coach/fps_signals.py#L12)) — Normalize action dictionaries by omitting effective no-ops and default fields and rounding numeric commands for meaningful paired comparison.
- **`Contexts.__init__`** ([line 30](fps/coach/fps_signals.py#L30)) — Initialize previous input, retained map, stall episodes, opportunity sets, examples, motion totals and contact-round trackers.
- **`Contexts.step`** ([line 37](fps/coach/fps_signals.py#L37)) — Derive live blocked-motion, plant/defuse, aligned rifle and ready-fire contexts from recorded observations, tracking opportunities independently of candidate commands.
- **`Responses.__init__`** ([line 113](fps/coach/fps_signals.py#L113)) — Initialize covered opportunity sets, range counters, recovery timing and optional defensive-hold substitution tracking.
- **`Responses.step`** ([line 119](fps/coach/fps_signals.py#L119)) — Credit sustained recovery, valid objective requests and ready-slot firing in supplied contexts, and optionally recognize deliberate defensive holds.
- **`Responses.summary`** ([line 144](fps/coach/fps_signals.py#L144)) — Return distinct covered-opportunity counts plus visible-contact and fire-request totals by range.

#### `fps/coach/fps_geometry.py`

**Source:** [fps/coach/fps_geometry.py](fps/coach/fps_geometry.py) · **Named functions:** 2

**Job:** Supplies stance-adjusted published body samples and angular aiming errors without claiming ray visibility or hit probability.

- **`targets`** ([line 8](fps/coach/fps_geometry.py#L8)) — Yield yaw, pitch, distance, radius and part for reported visible body samples, adjusting own eye height and enemy crouch scale.
- **`aim_errors`** ([line 26](fps/coach/fps_geometry.py#L26)) — Compute wrapped yaw/pitch error and angular tolerance for each eligible visible body sample.

#### `fps/coach/gate_fps.py`

**Source:** [fps/coach/gate_fps.py](fps/coach/gate_fps.py) · **Named functions:** 27

**Job:** Runs the deterministic local FPS candidate gate, including legal actions, approximate movement/combat/objectives and targeted regression fixtures.

- **`action_error`** ([line 57](fps/coach/gate_fps.py#L57)) — Validate dictionary return type, supported fields, finite bounded motion, boolean controls and legal enum values; return the first contract error.
- **`clip`** ([line 75](fps/coach/gate_fps.py#L75)) — Convert input to float, use the lower bound for invalid or NaN values, and clamp to the supplied interval.
- **`in_wall`** ([line 85](fps/coach/gate_fps.py#L85)) — Test whether an XY point lies inside the fixture's fixed rectangular wall.
- **`build_map`** ([line 89](fps/coach/gate_fps.py#L89)) — Construct a directed walk grid around the fixed wall with two public sites and common attack/defense spawn coordinates.
- **`Seat.__init__`** ([line 123](fps/coach/gate_fps.py#L123)) — Initialize synthetic player pose, inventory, objective timers, combat state and movement/action measurement counters.
- **`Seat.primary`** ([line 159](fps/coach/gate_fps.py#L159)) — Return the first inventory weapon whose ID is neither knife nor the generic pistol, or no weapon.
- **`Seat.ammo`** ([line 165](fps/coach/gate_fps.py#L165)) — Return the active weapon's integer ammunition count, defaulting to zero.
- **`Seat.active_weapon`** ([line 169](fps/coach/gate_fps.py#L169)) — Return the inventory entry for a valid active slot, otherwise no weapon.
- **`Seat.observation`** ([line 172](fps/coach/gate_fps.py#L172)) — Build a physics-tick seat observation containing own state, fixture map, visible enemy, teammates, bomb and purchase timing.
- **`Seat.apply`** ([line 203](fps/coach/gate_fps.py#L203)) — Validate and apply approximate purchases, camera movement, collision, reload/trigger/recoil combat, and stationary plant/defuse progress while collecting counters.
- **`Seat.site_here`** ([line 331](fps/coach/gate_fps.py#L331)) — Return the first fixture site containing the seat's current XY position, otherwise no site.
- **`rifle`** ([line 338](fps/coach/gate_fps.py#L338)) — Build a baseline AK47, pistol and knife inventory with configurable rifle ammunition and reference recoil values.
- **`load_agent`** ([line 346](fps/coach/gate_fps.py#L346)) — Import candidate agent.py after clearing policy helper modules, then wrap it for suppressed-empty-action exception monitoring.
- **`monitor_empty_errors`** ([line 357](fps/coach/gate_fps.py#L357)) — Wrap candidate helpers and act to detect helper exceptions swallowed into empty live actions without altering returned behavior.
- **`monitor_empty_errors.observed`** ([line 365](fps/coach/gate_fps.py#L365)) — Call one original helper, append exception origin details when it raises, then re-raise the same exception.
- **`monitor_empty_errors.act`** ([line 373](fps/coach/gate_fps.py#L373)) — Clear pending helper errors, invoke original act, and record swallowed failures only when an alive live decision returns empty.
- **`run_round`** ([line 383](fps/coach/gate_fps.py#L383)) — Initialize the candidate, advance buy/live fixture observations and seat actions, count early movement, and stop on completed plant or defuse.
- **`trigger_cycle`** ([line 405](fps/coach/gate_fps.py#L405)) — Exercise a sustained USP engagement and require multiple actual shots rather than ineffective held-trigger fire requests.
- **`engagement_matrix`** ([line 420](fps/coach/gate_fps.py#L420)) — Check short/long/elevated and blocked visible-contact responses, instrument helper usage, and require an immobilized no-contact recovery response.
- **`engagement_matrix.observed`** ([line 436](fps/coach/gate_fps.py#L436)) — Count wrapped combat/helper calls, enemy selections and the first fight action while preserving original helper return values.
- **`combat_regressions`** ([line 475](fps/coach/gate_fps.py#L475)) — Run crouched and partially exposed targets plus sustained SMG contact, requiring accurate useful fire and protected cadence.
- **`navigation_regressions`** ([line 510](fps/coach/gate_fps.py#L510)) — Require reaching a wall-blocked destination via a detour and sustained redirection despite collision jitter.
- **`navigation_edge_regression`** ([line 574](fps/coach/gate_fps.py#L574)) — For candidates exposing build_nav, require reverse-edge insertion only for walk edges rather than other directed traversal kinds.
- **`main`** ([line 588](fps/coach/gate_fps.py#L588)) — Compile/import/init the candidate, run contract-only or full behavioral fixtures, exercise all carrier seats, and emit a structured gate result.
- **`main.record`** ([line 593](fps/coach/gate_fps.py#L593)) — Append a named boolean gate check and its explanatory detail to the accumulated check list.
- **`top_counts`** ([line 769](fps/coach/gate_fps.py#L769)) — Format the most frequent action histogram entries in descending count order, using none for an empty histogram.
- **`finish`** ([line 774](fps/coach/gate_fps.py#L774)) — Format every PASS/FAIL check and fixture caveats into a JSON report, returning success only when all checks pass.

#### `fps/coach/fps_tactics.py`

**Source:** [fps/coach/fps_tactics.py](fps/coach/fps_tactics.py) · **Named functions:** 9

**Job:** Supplies local economy, surprise-contact, masked-path connectivity, connector-clearance and transit-camera response regressions.

- **`base_observation`** ([line 12](fps/coach/fps_tactics.py#L12)) — Construct a legal synthetic live seat observation with default M4, bomb, sound and minimal public map fields.
- **`tactical_regressions`** ([line 24](fps/coach/fps_tactics.py#L24)) — Run navigation checks, affordable declared full-rifle buys, and angular acquisition/aimed-fire responses to damage, nearby sound and defensive entry.
- **`navigation_connectivity`** ([line 72](fps/coach/fps_tactics.py#L72)) — Verify temporary masks preserve a sole corridor, prefer available detours, keep disconnected graphs empty, and pass explicit wall-connector cases.
- **`navigation_connectivity.query`** ([line 79](fps/coach/fps_tactics.py#L79)) — Initialize a toy graph and temporary waypoint masks, then return the candidate pathfinder's route between fixed endpoints.
- **`navigation_connectors`** ([line 102](fps/coach/fps_tactics.py#L102)) — Exercise mirrored, rotated and elevated wall connectors, clear parallel routes and clearance grazes, recording whether candidate routes cross expanded obstacles.
- **`navigation_connectors.point`** ([line 106](fps/coach/fps_tactics.py#L106)) — Rotate a connector-test XY coordinate when requested and attach its current floor height.
- **`navigation_connectors.intersects`** ([line 116](fps/coach/fps_tactics.py#L116)) — Use a two-axis segment/slab test to detect crossings of the supplied wall expanded by body-clearance tolerance.
- **`navigation_view_alignment`** ([line 155](fps/coach/fps_tactics.py#L155)) — Run rotated retake, defense-transit and corner fixtures; require progress and settled retake while limiting prolonged rear-facing travel.
- **`navigation_view_alignment.point`** ([line 165](fps/coach/fps_tactics.py#L165)) — Rotate local transit coordinates into the current test orientation using the game's horizontal convention.

#### `fps/coach/fps_objectives.py`

**Source:** [fps/coach/fps_objectives.py](fps/coach/fps_objectives.py) · **Named functions:** 7

**Job:** Audits recorded planted-bomb requests and 3D site access, and probes legal hidden/known/remembered bomb response.

- **`ObjectiveAudit.__init__`** ([line 15](fps/coach/fps_objectives.py#L15)) — Initialize round-indexed planted-bomb response records.
- **`ObjectiveAudit.step`** ([line 18](fps/coach/fps_objectives.py#L18)) — Record live planted-phase requests, movement, displacement, absent bomb positions, and known out-of-range defensive defuse attempts.
- **`ObjectiveAudit.summary`** ([line 32](fps/coach/fps_objectives.py#L32)) — Return recorded objective requests with caveats about legal memory, missing positions, and request-versus-success interpretation.
- **`SiteAccessAudit.__init__`** ([line 41](fps/coach/fps_objectives.py#L41)) — Initialize retained public sites, per-round proximity records, and the previous-observation cursor.
- **`SiteAccessAudit.step`** ([line 44](fps/coach/fps_objectives.py#L44)) — Track adjacent live path length, carrier calls, and minimum 3D/XY distance to each known public site.
- **`SiteAccessAudit.summary`** ([line 66](fps/coach/fps_objectives.py#L66)) — Return site-proximity evidence while distinguishing floor separation and proximity from successful interaction or traversability.
- **`objective_regressions`** ([line 72](fps/coach/fps_objectives.py#L72)) — Simulate hidden, known, and remembered planted-bomb transitions and require destination search plus a stationary ten-second defuse.

#### `fps/coach/fps_encounters.py`

**Source:** [fps/coach/fps_encounters.py](fps/coach/fps_encounters.py) · **Named functions:** 15

**Job:** Measures angular contact acquisition under coarse legal sound cues, including changed nearby cues and controlled latency tradeoffs.

- **`positional_sound`** ([line 19](fps/coach/fps_encounters.py#L19)) — Convert relative bearing and distance into left/right/center stereo and near/mid/far bands using the verified lateral deadband.
- **`audit`** ([line 27](fps/coach/fps_encounters.py#L27)) — Run mirrored and rotated hidden-target acquisition cases, exposing only coarse sound until visibility, and measure latency plus physical turn-rate floors.
- **`compare`** ([line 68](fps/coach/fps_encounters.py#L68)) — Require per-case non-regressing acquisition and recursively protected wider views before recognizing aggregate coverage or latency improvement.
- **`compare_near_cue`** ([line 78](fps/coach/fps_encounters.py#L78)) — Apply production acquisition comparison to the independently observed nearby-cue gap scenarios.
- **`compare_contact`** ([line 82](fps/coach/fps_encounters.py#L82)) — Apply production acquisition comparison to the static plus 69-tick refreshed-contact scenarios.
- **`_compare_acquisition`** ([line 87](fps/coach/fps_encounters.py#L87)) — Validate complete scenario identities and view coverage, pair cases, and accept coverage gains or bounded cohort latency improvements without lost acquisitions.
- **`_compare_acquisition.cohorts`** ([line 113](fps/coach/fps_encounters.py#L113)) — Aggregate paired scenario coverage, total latency, delayed cases, and the previously acquired slow tail by a semantic cohort key.
- **`calibrated_audit`** ([line 186](fps/coach/fps_encounters.py#L186)) — Combine baseline and refreshed acquisition probes, compare a legal cue reference strictly, add wider-view sensitivity, and attach near-cue measurements.
- **`calibrated_audit.CueReference.init`** ([line 188](fps/coach/fps_encounters.py#L188)) — Reset the reference controller's remembered turn direction.
- **`calibrated_audit.CueReference.act`** ([line 189](fps/coach/fps_encounters.py#L189)) — Turn according to the latest legal stereo cue while no opponent is visible, stopping camera rotation on contact.
- **`calibrated_audit.combined`** ([line 192](fps/coach/fps_encounters.py#L192)) — Merge static and 69-tick refreshed acquisition cases, totals, and bounded diagnostic examples for one policy and view cone.
- **`near_cue_audit`** ([line 219](fps/coach/fps_encounters.py#L219)) — Run all independently observed cue gaps under the primary and wider cones, returning aggregate reacquisition and provenance limits.
- **`near_cue_audit.combined`** ([line 221](fps/coach/fps_encounters.py#L221)) — Merge refreshed acquisition probes across all configured near-cue gaps for one visibility cone.
- **`refresh_audit`** ([line 237](fps/coach/fps_encounters.py#L237)) — Introduce a second positional cue after a chosen tick gap, measure subsequent acquisition, and retain failing controller-state samples.
- **`refresh_audit.controller_state`** ([line 240](fps/coach/fps_encounters.py#L240)) — Copy selected timing and alert-memory fields from the candidate's MEM dictionary for diagnostic snapshots.

#### `fps/coach/fps_entry_sim.py`

**Source:** [fps/coach/fps_entry_sim.py](fps/coach/fps_entry_sim.py) · **Named functions:** 13

**Job:** Evaluates utility-assisted entry and objective access in local role fixtures using paired effect-disabled controls, shifted layouts and round reuse.

- **`_bearing`** ([line 26](fps/coach/fps_entry_sim.py#L26)) — Calculate the world yaw from one reference point to another using the game's horizontal axis convention.
- **`_in_view`** ([line 30](fps/coach/fps_entry_sim.py#L30)) — Test whether a reference target lies within the configured horizontal view cone.
- **`_clock`** ([line 34](fps/coach/fps_entry_sim.py#L34)) — Convert a positive reference ready-time in seconds into a rounded live-phase physics tick.
- **`_own_receipts`** ([line 38](fps/coach/fps_entry_sim.py#L38)) — Convert reference utility events into ordinary action receipts, preserving existing receipt-shaped records.
- **`_buy`** ([line 50](fps/coach/fps_entry_sim.py#L50)) — Validate utility purchase window, spawn proximity, cash and inventory capacity, then update inventory, costs, counters and receipts.
- **`_role`** ([line 69](fps/coach/fps_entry_sim.py#L69)) — Map an entry-case index to its attacker-carrier, defender-retake, attacker-support or defender-preplant role.
- **`_bomb`** ([line 73](fps/coach/fps_entry_sim.py#L73)) — Construct role-appropriate bomb observations, hiding planted position from defenders until legally known.
- **`_run`** ([line 85](fps/coach/fps_entry_sim.py#L85)) — Execute one entry fixture through buying, legal observations, movement, utility physics, contact and objective transitions; return lifecycle, exposure and access measurements.
- **`_run.point`** ([line 91](fps/coach/fps_entry_sim.py#L91)) — Apply the fixture's optional translation and mirrored Y-axis to local coordinates.
- **`_score`** ([line 315](fps/coach/fps_entry_sim.py#L315)) — Classify the utility lifecycle and award protected entry only for useful progress/contact or paired exposure reduction with objective and flash safeguards.
- **`_failed`** ([line 355](fps/coach/fps_entry_sim.py#L355)) — Create a complete failure-shaped entry record containing the exception and zeroed measurements.
- **`audit`** ([line 363](fps/coach/fps_entry_sim.py#L363)) — Run all role/inventory cases, repeat released utility across rounds, compare effects-disabled controls, and test translated holdback layouts for claimed gains.
- **`compare`** ([line 395](fps/coach/fps_entry_sim.py#L395)) — Pair named cases, reject lost access, runtime, flash, cadence, reset or holdback regressions, and recognize increased protected entries.

#### `fps/coach/fps_interactions.py`

**Source:** [fps/coach/fps_interactions.py](fps/coach/fps_interactions.py) · **Named functions:** 8

**Job:** Defines public utility actions and explicit approximate projectile, smoke and flash dynamics used by local entry probes.

- **`reference_dynamics`** ([line 17](fps/coach/fps_interactions.py#L17)) — Expose local timestep, turn rates, projectile speeds, gravity, fuses, flash and smoke assumptions with their evidence limits.
- **`Utilities.__init__`** ([line 35](fps/coach/fps_interactions.py#L35)) — Initialize reference cover, ground, priming state, projectiles, effect lists, receipt counters, and weapon-ready timing.
- **`Utilities.command`** ([line 39](fps/coach/fps_interactions.py#L39)) — Validate throwable actions and inventory/timing, handle cancel/prime/release, consume inventory, spawn projectiles, and record receipts.
- **`Utilities.advance`** ([line 67](fps/coach/fps_interactions.py#L67)) — Advance gravity and cover collisions, bounce/settle projectiles, detonate eligible effects, and expire smoke.
- **`Utilities.obscured`** ([line 97](fps/coach/fps_interactions.py#L97)) — Test whether any currently blooming smoke volume blocks the segment between two points.
- **`Utilities.blindness`** ([line 101](fps/coach/fps_interactions.py#L101)) — Return remaining flash duration after distance, facing, and cover attenuation for the supplied eye pose.
- **`Utilities.pending_blindness`** ([line 109](fps/coach/fps_interactions.py#L109)) — Compute exposure duration for flashes detonating at the current instant so callers can latch timers.
- **`guidance`** ([line 115](fps/coach/fps_interactions.py#L115)) — Return compact or full public utility contracts and planner instructions for inventory, release verification, protection, and objective preservation.

#### `fps/coach/fps_map_feature.py`

**Source:** [fps/coach/fps_map_feature.py](fps/coach/fps_map_feature.py) · **Named functions:** 1

**Job:** Measures whether bundled public map data changes useful camera response on known maps while preserving an unknown-map fallback.

- **`audit`** ([line 13](fps/coach/fps_map_feature.py#L13)) — Compare each map's camera response with populated versus empty catalogs, validate actions, count aligned influence, and test unknown-map fallback.

#### `fps/coach/fps_peek_zones.py`

**Source:** [fps/coach/fps_peek_zones.py](fps/coach/fps_peek_zones.py) · **Named functions:** 12

**Job:** Derives exact-map public exposure cells, packages them as numeric NPZ, projects camera regions, and migrates the known legacy loader.

- **`build_map`** ([line 20](fps/coach/fps_peek_zones.py#L20)) — Filter public floor candidates for body clearance and retain cells adjacent to blocked directions with map and geometry identity.
- **`catalog`** ([line 43](fps/coach/fps_peek_zones.py#L43)) — Build a source-file size/mtime signature and resolve the cached public-map exposure catalog.
- **`_catalog`** ([line 50](fps/coach/fps_peek_zones.py#L50)) — Read public kit map JSON files, hash their bytes, and derive exposure cells for each exact map ID.
- **`asset_bytes`** ([line 59](fps/coach/fps_peek_zones.py#L59)) — Serialize the exposure catalog as deterministic compact sorted JSON bytes.
- **`encode_npz`** ([line 63](fps/coach/fps_peek_zones.py#L63)) — Encode catalog JSON bytes as a uint8 NPY array inside a reproducible numeric NPZ archive.
- **`write_catalog`** ([line 76](fps/coach/fps_peek_zones.py#L76)) — Write a catalog to the requested root using either legacy JSON or the supported numeric NPZ encoding.
- **`migrate_source`** ([line 81](fps/coach/fps_peek_zones.py#L81)) — Replace only the recognized _peek_zone_look asset path and JSON reader with the NPZ decoder, then compile the revised source.
- **`migrate_source.Reader.visit_Constant`** ([line 91](fps/coach/fps_peek_zones.py#L91)) — Replace the exact legacy catalog filename constant with the numeric bundle asset path and count the replacement.
- **`migrate_source.Reader.visit_With`** ([line 94](fps/coach/fps_peek_zones.py#L94)) — Replace the exact recognized JSON-open block with safe numeric NPZ loading and UTF-8 JSON decoding.
- **`project`** ([line 107](fps/coach/fps_peek_zones.py#L107)) — Project nearby exposure cells into own yaw/pitch/eye-height camera bounds and return regions sorted by distance.
- **`evidence`** ([line 124](fps/coach/fps_peek_zones.py#L124)) — Validate exact-match public context and expose catalog identity, map coverage, stalled-area candidates, runtime loading guidance, and trace-bound camera samples.
- **`camera_samples`** ([line 164](fps/coach/fps_peek_zones.py#L164)) — Verify unchanged own-trace metadata, project blocked-example camera poses, and cache samples by match, seat, trace and asset identity.

#### `fps/coach/fps_asset_transport.py`

**Source:** [fps/coach/fps_asset_transport.py](fps/coach/fps_asset_transport.py) · **Named functions:** 1

**Job:** Migrates a selected FPS peek-zone asset loader to numeric NPZ while proving recorded-action parity and retaining release provenance.

- **`refresh`** ([line 7](fps/coach/fps_asset_transport.py#L7)) — Migrate the ready selected draft, validate functionality, replay and paired-action parity, then retain the revised package for the appropriate round.

#### `fps/coach/fps_utility_coverage.py`

**Source:** [fps/coach/fps_utility_coverage.py](fps/coach/fps_utility_coverage.py) · **Named functions:** 9

**Job:** Adds source-specific diagnostic coverage to rejected utility jobs through an isolated outcome-matched rerun without changing the verdict.

- **`_tags`** ([line 24](fps/coach/fps_utility_coverage.py#L24)) — Collect lowercased AST identifier and string-literal tokens used to identify utility-related code.
- **`_sites`** ([line 34](fps/coach/fps_utility_coverage.py#L34)) — Rank utility action writes, controlling conditions and lifecycle guards, then select a bounded set of source instrumentation sites.
- **`_sites.record`** ([line 37](fps/coach/fps_utility_coverage.py#L37)) — Record the best priority and owning function for each selected AST statement.
- **`_instrument`** ([line 62](fps/coach/fps_utility_coverage.py#L62)) — Inject a uniquely named coverage callback before selected statements and inside selected conditions, preserving source-site metadata.
- **`_instrument.Insert.visit`** ([line 72](fps/coach/fps_utility_coverage.py#L72)) — Traverse the AST, prepend reach callbacks and condition-entry callbacks at selected instrumentation sites.
- **`_instrument.Insert.visit.hit`** ([line 77](fps/coach/fps_utility_coverage.py#L77)) — Build a source-located callback expression carrying the instrumentation index and whether a condition body was entered.
- **`_measure`** ([line 90](fps/coach/fps_utility_coverage.py#L90)) — Execute the instrumented candidate, rerun bounded primary utility cases, and report coverage only when measured outcomes match the stored cases.
- **`_measure.hit`** ([line 100](fps/coach/fps_utility_coverage.py#L100)) — Increment the selected instrumentation site's reached or condition-entered counter.
- **`attach`** ([line 126](fps/coach/fps_utility_coverage.py#L126)) — For a rejected explicitly selected utility job, run isolated coverage with source/book verification and attach diagnostics without changing acceptance.

#### `fps/coach/fps_prior_validation.py`

**Source:** [fps/coach/fps_prior_validation.py](fps/coach/fps_prior_validation.py) · **Named functions:** 1

**Job:** Allows a prior exact measured gain to survive a newly neutral safe trace without treating archived summaries as replay inputs.

- **`retained_gain`** ([line 9](fps/coach/fps_prior_validation.py#L9)) — Validate the exact previously accepted source/book/evaluator and prior gain, then retain it only when current replay is neutral and non-regressing.

#### `fps/coach/fps_development.py`

**Source:** [fps/coach/fps_development.py](fps/coach/fps_development.py) · **Named functions:** 1

**Job:** Runs named local FPS development probes in isolated packaged candidate subprocesses without uploading.

- **`run`** ([line 17](fps/coach/fps_development.py#L17)) — Validate the scenario and view calibration, package the candidate, run the probe with a timeout, and return source/strategy-bound measurements.

#### `fps/coach/fps_code_quality.py`

**Source:** [fps/coach/fps_code_quality.py](fps/coach/fps_code_quality.py) · **Named functions:** 8

**Job:** Schedules source-grounded advisory code reviews, validates quoted findings, and exposes source/book/skill provenance.

- **`tracker`** ([line 13](fps/coach/fps_code_quality.py#L13)) — Initialize or return review progress, deriving completed-match counts from unique observed match IDs.
- **`observe`** ([line 20](fps/coach/fps_code_quality.py#L20)) — Record an unseen match ID and increment the completed-match review counter once.
- **`due`** ([line 27](fps/coach/fps_code_quality.py#L27)) — Honor retry time, then request review initially, after skill changes, or after three further completed matches.
- **`metrics`** ([line 37](fps/coach/fps_code_quality.py#L37)) — Parse source AST to report function sizes, branch counts, possible unreferenced helpers, and identical bodies as inspection hints.
- **`validate`** ([line 56](fps/coach/fps_code_quality.py#L56)) — Validate the review schema and retain at most five findings whose evidence appears inside the named current function.
- **`review`** ([line 76](fps/coach/fps_code_quality.py#L76)) — Request an advisory model review, validate quoted findings, persist source/book/skill hashes, or schedule a ten-minute retry on failure.
- **`evidence`** ([line 115](fps/coach/fps_code_quality.py#L115)) — Expose the latest review and determine whether its source, functional strategy, and review skill still match current inputs.
- **`view`** ([line 138](fps/coach/fps_code_quality.py#L138)) — Build dashboard review status, countdown, findings, source size, timestamps, and retry information.

### FPS navigation, simulator integration, and learning

#### `fps/coach/fps_navigation.py`

**Source:** [fps/coach/fps_navigation.py](fps/coach/fps_navigation.py) · **Named functions:** 5

**Job:** Runs paired synthetic navigation/recovery response checks whose geometry and movement rules remain explicitly approximate.

- **`audit`** ([line 19](fps/coach/fps_navigation.py#L19)) — Exercises rotated/scaled clear and blocked retake corridors through normal act(), optionally stressing coarse cues, and measures settled destination use.
- **`audit.point`** ([line 24](fps/coach/fps_navigation.py#L24)) — Rotates local synthetic corridor coordinates into world coordinates for a scenario.
- **`compare`** ([line 86](fps/coach/fps_navigation.py#L86)) — Detects lost/delayed routes or errors and awards gain only for preserved arrivals with faster blocked-corridor completion.
- **`retry_audit`** ([line 102](fps/coach/fps_navigation.py#L102)) — Initializes a due stationary recovery retry through existing policy memory, calls normal act(), and measures whether unchanged helpers are wired correctly.
- **`compare_retry`** ([line 131](fps/coach/fps_navigation.py#L131)) — Requires compatible unchanged recovery-helper identities before comparing successful caller-triggered retry counts.

#### `fps/coach/fps_route_probe.py`

**Source:** [fps/coach/fps_route_probe.py](fps/coach/fps_route_probe.py) · **Named functions:** 4

**Job:** Measures exact-map constant-height site transit using bundled floor candidates and an own-command speed envelope, with optional recorded coarse-cue timing.

- **`prepare`** ([line 23](fps/coach/fps_route_probe.py#L23)) — Reads a verified trace for exact map/origins/cues, fits a ground-speed envelope, and constructs same-layer kit-floor retake scenarios.
- **`audit`** ([line 71](fps/coach/fps_route_probe.py#L71)) — Runs normal policy controls in a calibrated ground-grid approximation, recording settled defuse arrival, exit time, distance, and bounded controller samples.
- **`audit.clear`** ([line 79](fps/coach/fps_route_probe.py#L79)) — Requires centre and four clearance-offset points to lie inside retained free floor cells.
- **`compare`** ([line 123](fps/coach/fps_route_probe.py#L123)) — Requires identical map geometry, speed, and cases, then reports gain only with no lost/delayed arrivals or errors and fewer total steps.

#### `fps/coach/fps_navigation_assets.py`

**Source:** [fps/coach/fps_navigation_assets.py](fps/coach/fps_navigation_assets.py) · **Named functions:** 8

**Job:** Builds deterministic, size-bounded numeric public map geometry and checked graph assets for the submitted FPS navigator.

- **`nav_fingerprint`** ([line 23](fps/coach/fps_navigation_assets.py#L23)) — Hashes canonical public map ID and navigation hints to bind assets to the exact navigation contract.
- **`spatial_bins`** ([line 28](fps/coach/fps_navigation_assets.py#L28)) — Indexes triangles into two-dimensional grid bins and returns origin, dimensions, flattened offsets, and triangle indices.
- **`analytic_boxes`** ([line 44](fps/coach/fps_navigation_assets.py#L44)) — Converts published boxes and ramp/stair steps into numeric axis-aligned support/collision bounds.
- **`navigation_graph`** ([line 65](fps/coach/fps_navigation_assets.py#L65)) — Snaps public nodes to supported floor, adds bounded neighbouring candidates, filters directed body-clear connections, and returns graph metadata/tensors.
- **`encode`** ([line 108](fps/coach/fps_navigation_assets.py#L108)) — Serializes sorted non-object arrays into reproducible compressed NumPy ZIP entries and enforces the tensor-byte allowance.
- **`build`** ([line 122](fps/coach/fps_navigation_assets.py#L122)) — Verifies retained map/mesh checksums, constructs numeric geometry and helper-bound checked graphs, writes the archive, and clears cached bytes.
- **`_asset_bytes`** ([line 175](fps/coach/fps_navigation_assets.py#L175)) — Caches exact navigation archive bytes under an externally supplied path/file-identity cache key.
- **`asset_bytes`** ([line 179](fps/coach/fps_navigation_assets.py#L179)) — Reads cached asset bytes keyed by resolved path, modification time, and size so rebuilt geometry cannot silently reuse old content.

#### `fps/coach/fps_navigation_repair.py`

**Source:** [fps/coach/fps_navigation_repair.py](fps/coach/fps_navigation_repair.py) · **Named functions:** 1

**Job:** Transforms an existing agent source to observe final commands, repair recovery caller ordering, and retain route-progress-aware escape memory.

- **`apply`** ([line 162](fps/coach/fps_navigation_repair.py#L162)) — AST-validates expected agent callers, replaces recovery helpers and reset/goal transitions, moves recovery after alerts, preserves unrelated source, and compiles the result.

#### `fps/coach/fps_navigation_release.py`

**Source:** [fps/coach/fps_navigation_release.py](fps/coach/fps_navigation_release.py) · **Named functions:** 5

**Job:** Queues and canonically stages an explicitly authorized, tested local navigation repair while preserving live and frozen round selections.

- **`_sha`** ([line 19](fps/coach/fps_navigation_release.py#L19)) — Returns the SHA-256 digest of supplied artifact bytes.
- **`_read`** ([line 23](fps/coach/fps_navigation_release.py#L23)) — Loads a JSON artifact and rejects non-object values.
- **`enqueue`** ([line 29](fps/coach/fps_navigation_release.py#L29)) — Validates a retained experiment and manifest, then writes one authorized staging intent bound to the current played anchor and working draft.
- **`prepare`** ([line 48](fps/coach/fps_navigation_release.py#L48)) — Verifies intent, anchor, source/bundle/report identities and complete tests, reruns executable/replay checks, then builds a ready draft or following-round draft.
- **`consume`** ([line 136](fps/coach/fps_navigation_release.py#L136)) — Claims one staging flag in the publisher, backs up state, saves the prepared draft or visible failure, and writes a durable receipt.

#### `fps/coach/fps_navigation_experiment.py`

**Source:** [fps/coach/fps_navigation_experiment.py](fps/coach/fps_navigation_experiment.py) · **Named functions:** 2

**Job:** Runs paired actual-agent whole-route diagnostics into isolated experiment directories without changing selected strategy state.

- **`run`** ([line 11](fps/coach/fps_navigation_experiment.py#L11)) — Writes baseline/candidate inputs, reuses only identity-compatible complete reports, measures missing routes, and saves paired navigation comparisons.
- **`main`** ([line 39](fps/coach/fps_navigation_experiment.py#L39)) — Parses source/book/output and optional case/reuse arguments, runs the experiment, prints comparison locations, and exits unsuccessfully for incompatible reports.

#### `fps/coach/fps_full_navigation.py`

**Source:** [fps/coach/fps_full_navigation.py](fps/coach/fps_full_navigation.py) · **Named functions:** 24

**Job:** Measures actual agent or local learner travel across complete public-map routes, with distinct arrival/objective/timing metrics and identity-bound reports.

- **`folder`** ([line 42](fps/coach/fps_full_navigation.py#L42)) — Returns the state directory containing whole-map navigation reports and progress files.
- **`graph`** ([line 45](fps/coach/fps_full_navigation.py#L45)) — Builds a weighted public navigation graph, omitting ladders and adding reverse edges only for walk connections.
- **`nearest`** ([line 55](fps/coach/fps_full_navigation.py#L55)) — Returns the navigation node closest in three-dimensional distance to a supplied position.
- **`route`** ([line 58](fps/coach/fps_full_navigation.py#L58)) — Uses Dijkstra search between nearest public nodes and returns endpoint-inclusive waypoints plus their reference path length.
- **`mid_position`** ([line 74](fps/coach/fps_full_navigation.py#L74)) — Resolves a public mid node, bot waypoint, or projected presentation label to a disclosed navigation-node position.
- **`scenarios`** ([line 90](fps/coach/fps_full_navigation.py#L90)) — Builds twelve role-aware spawn/site/mid transit cases per map with fixed goals, reference paths, and plant/setup/retake modes.
- **`varied_resets`** ([line 108](fps/coach/fps_full_navigation.py#L108)) — Deterministically varies supported start poses and headings without consulting policy success, preserving exact destinations and reference allowances.
- **`Motion.__init__`** ([line 136](fps/coach/fps_full_navigation.py#L136)) — Initializes path distance, dwell, blockage, jump, camera-turn, exit-time, and sample tracking from a starting position.
- **`Motion.step`** ([line 140](fps/coach/fps_full_navigation.py#L140)) — Accumulates actual movement and command diagnostics, excluding legitimate objective work from dwell and recording periodic position samples.
- **`Motion.report`** ([line 152](fps/coach/fps_full_navigation.py#L152)) — Returns rounded travel, blocked time, longest dwell, jumps, camera turn, first exit time, and position samples.
- **`outcome`** ([line 158](fps/coach/fps_full_navigation.py#L158)) — Combines case identity and movement measurements with arrival, allowance, dwell, end-distance, and strict prompt-completion status.
- **`objective_ready`** ([line 172](fps/coach/fps_full_navigation.py#L172)) — Checks grounded/stopped planting-zone membership or initial defuse line of sight using referee-side geometry, without providing policy actions.
- **`observation_map`** ([line 190](fps/coach/fps_full_navigation.py#L190)) — Deep-copies retained public map inputs while excluding presentation-only render data from policy observations.
- **`run_case`** ([line 200](fps/coach/fps_full_navigation.py#L200)) — Runs normal agent entrypoints or a local learner through simulator motion, separately measuring settled arrival, objective commands, timing, and recovery.
- **`identity`** ([line 312](fps/coach/fps_full_navigation.py#L312)) — Binds evaluator, simulator, maps, and agent source/strategy/assets or learner model/planner/calibration artifacts to a report identity.
- **`path`** ([line 333](fps/coach/fps_full_navigation.py#L333)) — Chooses the learner report path or a source-and-functional-strategy-specific actual-agent report path.
- **`measure`** ([line 339](fps/coach/fps_full_navigation.py#L339)) — Freezes assets/model, validates requested cases and calibration, executes per-map routes, and saves complete or explicitly isolated partial reports.
- **`compare_reports`** ([line 462](fps/coach/fps_full_navigation.py#L462)) — Requires matching evaluator/map/reset/goal/controller identities, then reports paired arrival, objective, timing, and lost/gained-case changes without promotion.
- **`compare_reports.summary`** ([line 479](fps/coach/fps_full_navigation.py#L479)) — Aggregates case counts, arrivals, objective/strict completions, errors, blockage, and travel for a selected case collection.
- **`compare_reports.delta`** ([line 487](fps/coach/fps_full_navigation.py#L487)) — Computes paired totals and arrival changes, identifies lost/gained routes, and sums timing savings among common completions.
- **`evidence`** ([line 515](fps/coach/fps_full_navigation.py#L515)) — Returns a cached actual-agent report only when all current source, strategy, asset, map, and evaluator identities match.
- **`learner_evidence`** ([line 523](fps/coach/fps_full_navigation.py#L523)) — Requires the current learner checkpoint, learned-planner identity, calibration, and exact settled-arrival contract before exposing its cached report.
- **`compact`** ([line 532](fps/coach/fps_full_navigation.py#L532)) — Retains report aggregates and up to eight failure-prioritized examples, including the worst case from each map.
- **`ensure`** ([line 546](fps/coach/fps_full_navigation.py#L546)) — Reuses current actual-agent evidence or launches isolated measurement with limited numerical threads and a bounded subprocess timeout.

#### `fps/coach/fps_training_geometry.py`

**Source:** [fps/coach/fps_training_geometry.py](fps/coach/fps_training_geometry.py) · **Named functions:** 11

**Job:** Provides height-aware floor-cover/body/visibility approximations for local reference training and utility effects.

- **`inside`** ([line 11](fps/coach/fps_training_geometry.py#L11)) — Tests two-dimensional polygon membership with crossing parity.
- **`segment_distance`** ([line 19](fps/coach/fps_training_geometry.py#L19)) — Projects a point onto a bounded segment and returns Euclidean distance, handling zero-length segments.
- **`expanded_inside`** ([line 25](fps/coach/fps_training_geometry.py#L25)) — Accepts polygon interior or distance within the requested radius of any polygon edge.
- **`Cover.__init__`** ([line 31](fps/coach/fps_training_geometry.py#L31)) — Filters valid height-bounded cover contours and indexes their horizontal bounds into four-metre spatial bins.
- **`Cover.candidates`** ([line 46](fps/coach/fps_training_geometry.py#L46)) — Collects sorted unique cover prisms intersecting the expanded horizontal bounding box of a point or segment.
- **`Cover.clear_body`** ([line 54](fps/coach/fps_training_geometry.py#L54)) — Caches whether a vertical body cylinder avoids height-overlapping expanded cover polygons.
- **`Cover.sweep`** ([line 60](fps/coach/fps_training_geometry.py#L60)) — Samples a body path at bounded spacing and rejects any height-overlapping expanded cover intersection.
- **`Cover.visible`** ([line 70](fps/coach/fps_training_geometry.py#L70)) — Partitions a sight segment at polygon/height crossings and rejects intervals inside a height-bounded cover prism.
- **`body_overlap`** ([line 94](fps/coach/fps_training_geometry.py#L94)) — Tests vertical interval overlap and horizontal separation below twice the body radius.
- **`smoke_blocks`** ([line 98](fps/coach/fps_training_geometry.py#L98)) — Treats smoke as blocking when its centre lies within the smoke radius of the sight segment.
- **`flash_exposure`** ([line 102](fps/coach/fps_training_geometry.py#L102)) — Combines bounded distance attenuation and camera-facing strength, returning zero outside range or behind cover.

#### `fps/coach/fps_nav_env.py`

**Source:** [fps/coach/fps_nav_env.py](fps/coach/fps_nav_env.py) · **Named functions:** 19

**Job:** Defines the layered public-kit navigation approximation, camera-relative observations, reference actor collisions, teacher controls, and rollout transitions.

- **`angle`** ([line 28](fps/coach/fps_nav_env.py#L28)) — Normalizes a scalar camera angle using atan2 of sine and cosine.
- **`MapWorld.__init__`** ([line 32](fps/coach/fps_nav_env.py#L32)) — Loads checksum-bound floor candidates and cover contours, preserves separate height layers, and builds directed clear rise/drop connections.
- **`MapWorld.point`** ([line 54](fps/coach/fps_nav_env.py#L54)) — Converts a floor-grid cell and its height into the corresponding world-space cell-centre position.
- **`MapWorld.locate`** ([line 56](fps/coach/fps_nav_env.py#L56)) — Finds the nearest-height layer in a position's cell, optionally restricting transitions to the current or adjacent floor nodes.
- **`MapWorld.height_at`** ([line 62](fps/coach/fps_nav_env.py#L62)) — Interpolates local height toward a directed adjacent floor cell along the queried position's horizontal offset.
- **`MapWorld.distances`** ([line 70](fps/coach/fps_nav_env.py#L70)) — Computes and caches reverse-graph breadth-first distances to a supported goal, retaining up to eight goal maps.
- **`MapWorld.waypoint`** ([line 82](fps/coach/fps_nav_env.py#L82)) — Selects a distance-decreasing connected floor neighbour, centring in the current cell when a direct body sweep would collide.
- **`MapWorld.episode`** ([line 95](fps/coach/fps_nav_env.py#L95)) — Samples bounded connected routes with optional height transitions, a separated reference actor, random headings, and randomized calibrated speed.
- **`LayeredDuel.__init__`** ([line 112](fps/coach/fps_nav_env.py#L112)) — Initializes two actors on explicit floor cells with positions, headings, speed, collision memory, and waypoint-centering state.
- **`LayeredDuel.preview`** ([line 118](fps/coach/fps_nav_env.py#L118)) — Predicts one camera-relative reference movement with crouch scaling, directed floor transitions, swept cover, and optionally visible-body collision.
- **`LayeredDuel.step`** ([line 130](fps/coach/fps_nav_env.py#L130)) — Resolves both movement proposals and simultaneous body overlap, then updates floor cells, velocities, headings, and collision diagnostics.
- **`LayeredDuel.visible`** ([line 143](fps/coach/fps_nav_env.py#L143)) — Checks the reference actor against horizontal view angle and height-aware cover line of sight.
- **`mask`** ([line 148](fps/coach/fps_nav_env.py#L148)) — Masks controls using public floor/cover and only visible-body information; permits idle at the goal or when no movement is available.
- **`teacher`** ([line 155](fps/coach/fps_nav_env.py#L155)) — Scores masked controls for waypoint progress, facing, collisions, rear-facing travel, and crouch cost, returning a one-hot reference label.
- **`features`** ([line 169](fps/coach/fps_nav_env.py#L169)) — Encodes local layered support/height/body patches, relative goals/waypoints, own camera/speed, visible enemy, blockage, and previous action.
- **`features.relative`** ([line 176](fps/coach/fps_nav_env.py#L176)) — Projects a public point into normalized camera-relative forward/right/height coordinates.
- **`step`** ([line 186](fps/coach/fps_nav_env.py#L186)) — Delegates one pair of reference actor actions to LayeredDuel.step.
- **`rollouts`** ([line 189](fps/coach/fps_nav_env.py#L189)) — Runs seeded reference navigation episodes, optionally collecting teacher-labelled transitions with progress/collision priorities and aggregate route diagnostics.
- **`maps`** ([line 227](fps/coach/fps_nav_env.py#L227)) — Constructs layered MapWorld instances from every bundled public FPS mapdata JSON file.

#### `fps/coach/fps_engine_sim.py`

**Source:** [fps/coach/fps_engine_sim.py](fps/coach/fps_engine_sim.py) · **Named functions:** 13

**Job:** Installs and verifies the optional user-supplied simulator and runs advisory movement alignment and no-opponent route diagnostics.

- **`install_archive`** ([line 27](fps/coach/fps_engine_sim.py#L27)) — Validates archive paths/member types, stages required source files and checksums, then swaps installations while retaining rollback material.
- **`manifest`** ([line 62](fps/coach/fps_engine_sim.py#L62)) — Verifies every installed simulator file against its manifest and returns the original archive checksum.
- **`reference`** ([line 71](fps/coach/fps_engine_sim.py#L71)) — Requires current verified public data and exact map geometry, checking mesh path, checksum, and triangle count where applicable.
- **`identity`** ([line 91](fps/coach/fps_engine_sim.py#L91)) — Returns the validated engine/map/mesh/static-export/adapter identity and diagnostic limits, or an unavailable reason.
- **`runtime`** ([line 106](fps/coach/fps_engine_sim.py#L106)) — Resolves the current verified reference map and creates its movement runtime.
- **`runtime_map`** ([line 111](fps/coach/fps_engine_sim.py#L111)) — Verifies retained geometry and simulator identity, rejects conflicting imports, and creates triangle-mesh or analytic collision movement objects.
- **`player`** ([line 141](fps/coach/fps_engine_sim.py#L141)) — Copies public own-player movement fields into simulator PlayerState, including recorded jump-buffer state when supplied.
- **`_path`** ([line 150](fps/coach/fps_engine_sim.py#L150)) — Builds diagnostic report paths, separating navigation caches by source and functional strategy hash.
- **`calibrate`** ([line 158](fps/coach/fps_engine_sim.py#L158)) — Teacher-forces recorded applied actions over exact adjacent decisions, excludes uncertain contacts/ladders, and reports one-decision position error without fitting.
- **`calibrate.stats`** ([line 211](fps/coach/fps_engine_sim.py#L211)) — Summarizes position errors using sample count, median, 90th percentile, and one-/ten-centimetre agreement counts.
- **`probe`** ([line 223](fps/coach/fps_engine_sim.py#L223)) — Packages the actual policy and measures normal act() retake transit from both public side origins to sites in verified simulator geometry.
- **`evidence`** ([line 272](fps/coach/fps_engine_sim.py#L272)) — Loads calibration/navigation records only when match, seat, geometry, engine, adapter, and applicable source/strategy identities match.
- **`ensure`** ([line 287](fps/coach/fps_engine_sim.py#L287)) — Runs missing identity-specific calibration and navigation diagnostics once, returning bounded advisory errors without blocking ordinary candidate checks.

#### `fps/coach/fps_engine_maps.py`

**Source:** [fps/coach/fps_engine_maps.py](fps/coach/fps_engine_maps.py) · **Named functions:** 5

**Job:** Retains provenance-bound public static map geometry independently of per-match raw export retention.

- **`fingerprint`** ([line 13](fps/coach/fps_engine_maps.py#L13)) — Hashes canonical sorted JSON for the complete public map object.
- **`store_map`** ([line 17](fps/coach/fps_engine_maps.py#L17)) — Validates a known public map, match UUID, and navigation hints, then saves geometry with source and retention checksums.
- **`capture`** ([line 30](fps/coach/fps_engine_maps.py#L30)) — Extracts the current verified simulator reference map and stores its match/static-export provenance.
- **`collect`** ([line 35](fps/coach/fps_engine_maps.py#L35)) — Downloads one checksum-verified static export per referenced map into temporary storage, retains its geometry, then removes temporary exports.
- **`maps`** ([line 53](fps/coach/fps_engine_maps.py#L53)) — Loads retained map records and rejects schema or canonical map-checksum mismatches.

#### `fps/coach/fps_engine_audio.py`

**Source:** [fps/coach/fps_engine_audio.py](fps/coach/fps_engine_audio.py) · **Named functions:** 5

**Job:** Audits simulator sound delivery against verified own-seat observations and public emitters on identical decision ticks.

- **`path`** ([line 14](fps/coach/fps_engine_audio.py#L14)) — Returns the persisted FPS engine sound-audit report path under state/awareness.
- **`signature`** ([line 17](fps/coach/fps_engine_audio.py#L17)) — Requires current verified training/public records for the same match and seat, then binds their checksums and simulator/auditor identities.
- **`evidence`** ([line 28](fps/coach/fps_engine_audio.py#L28)) — Loads the sound audit only when its complete provenance matches; otherwise returns pending or unavailable status.
- **`measure`** ([line 36](fps/coach/fps_engine_audio.py#L36)) — Verifies exports, replays exact-tick public emitters through simulator listener rules, counts matching sound lists, and saves bounded mismatch examples.
- **`ensure`** ([line 77](fps/coach/fps_engine_audio.py#L77)) — Reuses a measured audit or runs measurement in a fresh subprocess with a timeout, preserving advisory failures.

#### `fps/coach/fps_engine_upgrade.py`

**Source:** [fps/coach/fps_engine_upgrade.py](fps/coach/fps_engine_upgrade.py) · **Named functions:** 4

**Job:** Updates optional simulator source under training locks, preserving checkpoint resume identity only for byte-identical movement dependencies.

- **`navigation_files`** ([line 19](fps/coach/fps_engine_upgrade.py#L19)) — Returns checksums of the simulator files transitively used by movement-only navigation training.
- **`_resume_checkpoint`** ([line 22](fps/coach/fps_engine_upgrade.py#L22)) — Verifies unchanged dependencies, training/map/schema identities, and model/replay integrity before backing up artifacts and updating compatible resume provenance.
- **`_resume_checkpoint.identity`** ([line 32](fps/coach/fps_engine_upgrade.py#L32)) — Hashes training source, schema, seed, map weights, archive identity, and retained map identities into a resume key.
- **`install`** ([line 54](fps/coach/fps_engine_upgrade.py#L54)) — Acquires both training locks, compares incoming movement dependencies, installs the archive, migrates compatible checkpoint provenance, and rolls back failed upgrades.

#### `fps/coach/fps_engine_env.py`

**Source:** [fps/coach/fps_engine_env.py](fps/coach/fps_engine_env.py) · **Named functions:** 10

**Job:** Defines public-geometry simulator movement features, discrete controls, teacher labels, and separated training/held-out local route rollouts.

- **`wrap`** ([line 37](fps/coach/fps_engine_env.py#L37)) — Normalizes an angle using atan2 of its sine and cosine.
- **`decode`** ([line 40](fps/coach/fps_engine_env.py#L40)) — Translates a discrete movement-action index into the public forward, strafe, camera, crouch, and jump action fields.
- **`route_split`** ([line 45](fps/coach/fps_engine_env.py#L45)) — Hashes sorted rounded endpoints and map identity so reversed or duplicate geometric edges share the same train/held-out partition.
- **`World.__init__`** ([line 53](fps/coach/fps_engine_env.py#L53)) — Loads verified simulator geometry, builds bounded public route partitions, and identifies training routes near historical own-seat stalls.
- **`World.advance`** ([line 90](fps/coach/fps_engine_env.py#L90)) — Decodes an action and advances three simulator physics ticks per requested policy decision.
- **`World.episode`** ([line 95](fps/coach/fps_engine_env.py#L95)) — Samples a supported short segment/reset, weapon speed, and heading from the requested partition, rejecting unsettled reset geometry.
- **`World.features`** ([line 111](fps/coach/fps_engine_env.py#L111)) — Encodes camera-relative goal/velocity, own movement state, public obstacle/floor rays, and previous action without actors or future states.
- **`World.teacher`** ([line 129](fps/coach/fps_engine_env.py#L129)) — Ranks candidate controls, simulates short lookahead on copies, and distributes labels over nearly best progress/stopping actions.
- **`rollouts`** ([line 157](fps/coach/fps_engine_env.py#L157)) — Runs teacher or learned controls, measures local arrivals/stalls, and optionally records TRAIN transitions with termination, truncation, and replay priorities.
- **`maps`** ([line 193](fps/coach/fps_engine_env.py#L193)) — Constructs simulator World instances from all retained identity-checked public map records.

#### `fps/coach/fps_engine_learning.py`

**Source:** [fps/coach/fps_engine_learning.py](fps/coach/fps_engine_learning.py) · **Named functions:** 10

**Job:** Trains and resumes the local simulator navigation classifier while protecting per-map validation and excluding held-out routes from fitting.

- **`folder`** ([line 20](fps/coach/fps_engine_learning.py#L20)) — Returns the local simulator navigation model/checkpoint directory.
- **`progress`** ([line 23](fps/coach/fps_engine_learning.py#L23)) — Atomically saves the current training phase, timestamp, and progress fields for dashboard visibility.
- **`_copy`** ([line 27](fps/coach/fps_engine_learning.py#L27)) — Copies each model parameter array so checkpoint comparisons do not share mutable weights.
- **`_merge`** ([line 30](fps/coach/fps_engine_learning.py#L30)) — Combines replay batches and bounds capacity with half uniform sampling and half priority-weighted sampling.
- **`_validate_data`** ([line 41](fps/coach/fps_engine_learning.py#L41)) — Checks replay shapes, finiteness, teacher probabilities, map indices, and membership in permitted TRAIN geometric groups.
- **`_evaluate`** ([line 54](fps/coach/fps_engine_learning.py#L54)) — Runs the teacher or classifier on fixed per-map rollout seeds and returns measurement summaries for the requested partition.
- **`_score`** ([line 60](fps/coach/fps_engine_learning.py#L60)) — Computes a map-weighted score from arrival rate, decision count, and remaining goal distance.
- **`_compatible`** ([line 65](fps/coach/fps_engine_learning.py#L65)) — Accepts the exact training contract or an explicitly named legacy source with matching simulator, features, actions, and geometry.
- **`_local_nonregressing`** ([line 75](fps/coach/fps_engine_learning.py#L75)) — Requires identical map sets and at least as many local-validation arrivals on every map.
- **`train`** ([line 80](fps/coach/fps_engine_learning.py#L80)) — Resumes compatible checked weights/replay, collects local and TRAIN-journey labels, selects nonregressing checkpoints, runs independent tests, and saves reports/artifacts.

#### `fps/coach/fps_ml_curriculum.py`

**Source:** [fps/coach/fps_ml_curriculum.py](fps/coach/fps_ml_curriculum.py) · **Named functions:** 8

**Job:** Builds TRAIN-only connected movement journeys and bounded traversal calibration independently of diagnostic or held-out outcomes.

- **`journey_book`** ([line 21](fps/coach/fps_ml_curriculum.py#L21)) — Deterministically builds bounded multi-edge journeys from checked public connections belonging to existing TRAIN geometric groups only.
- **`rollouts`** ([line 67](fps/coach/fps_ml_curriculum.py#L67)) — Follows fixed TRAIN waypoint chains, optionally records learner-visited teacher labels/rescues, and distinguishes strict completion from truncation and arrival.
- **`validate`** ([line 135](fps/coach/fps_ml_curriculum.py#L135)) — Runs fixed-seed per-map TRAIN journey evaluations while sharing a cooperative wall-time budget.
- **`nonregressing`** ([line 145](fps/coach/fps_ml_curriculum.py#L145)) — Requires identical complete per-map seed/case books and preservation of both strict completions and arrivals.
- **`prepare_navigation`** ([line 156](fps/coach/fps_ml_curriculum.py#L156)) — Freezes checksum-matched weights, prioritizes TRAIN journey/public-route connections, and calibrates them in bounded round-robin map batches.
- **`prepare_navigation.add_path`** ([line 186](fps/coach/fps_ml_curriculum.py#L186)) — Deduplicates directed candidate segments and counts their occurrence across distinct public route or journey paths.
- **`prepare_navigation.point`** ([line 198](fps/coach/fps_ml_curriculum.py#L198)) — Accepts only finite numeric three-coordinate public positions, returning a list or no usable point.
- **`prepare_navigation.priority`** ([line 223](fps/coach/fps_ml_curriculum.py#L223)) — Ranks candidate connections by route frequency, vertical change, length, and deterministic tie-breakers.

#### `fps/coach/fps_ml_navigation.py`

**Source:** [fps/coach/fps_ml_navigation.py](fps/coach/fps_ml_navigation.py) · **Named functions:** 19

**Job:** Supplies checked public-geometry route planning and explicitly counted bounded recovery around the local learned movement controller.

- **`_geometry_module`** ([line 27](fps/coach/fps_ml_navigation.py#L27)) — Lazily imports and caches the same public navigation geometry helper shipped with the runtime agent.
- **`_catalog`** ([line 35](fps/coach/fps_ml_navigation.py#L35)) — Decodes the numeric navigation archive into metadata and immutable arrays, cached by exact asset bytes.
- **`public_geometry`** ([line 45](fps/coach/fps_ml_navigation.py#L45)) — Binds public map inputs to identity-checked packaged geometry and rejects unavailable or mismatched assets.
- **`checked_graph`** ([line 53](fps/coach/fps_ml_navigation.py#L53)) — Returns floor-aware geometry-checked nodes/adjacency, using precomputed data or an in-memory checked fallback instead of raw adjacency.
- **`waypoint_captured`** ([line 75](fps/coach/fps_ml_navigation.py#L75)) — Requires floor-compatible grounded proximity and clear geometry for intermediate capture, with a separate exact-centre final threshold.
- **`_pair`** ([line 90](fps/coach/fps_ml_navigation.py#L90)) — Converts directed segment endpoints into an immutable tuple pair for failed-connection accounting.
- **`Navigator.__init__`** ([line 95](fps/coach/fps_ml_navigation.py#L95)) — Validates speed, binds checked graph/optional allowed edges, initializes recovery memory, and plans from the starting position to the exact goal.
- **`Navigator.segments`** ([line 122](fps/coach/fps_ml_navigation.py#L122)) — Returns consecutive nontrivial directed segments of the current route.
- **`Navigator.current_leg`** ([line 126](fps/coach/fps_ml_navigation.py#L126)) — Returns the route segment ending at the active waypoint, or no segment when no path exists.
- **`Navigator._snap`** ([line 131](fps/coach/fps_ml_navigation.py#L131)) — Snaps a position to supported nearby public floor within bounded rise/drop, returning no connector if support is unknown.
- **`Navigator._cost`** ([line 139](fps/coach/fps_ml_navigation.py#L139)) — Combines finite traversal-time estimates with temporary penalties for previously failed directed segments and nearby matching corridors.
- **`Navigator._connectors`** ([line 166](fps/coach/fps_ml_navigation.py#L166)) — Finds up to three nearby public nodes with directional body-clearance checks and corresponding traversal costs.
- **`Navigator._plan`** ([line 180](fps/coach/fps_ml_navigation.py#L180)) — Runs weighted graph search through supported connectors, compares a clear direct route, retains the exact goal, and resets progress tracking.
- **`Navigator.target`** ([line 239](fps/coach/fps_ml_navigation.py#L239)) — Advances only after supported waypoint capture and a clear following connection; otherwise preserves the approach and requests bounded precision alignment.
- **`Navigator.remaining`** ([line 258](fps/coach/fps_ml_navigation.py#L258)) — Returns distance to the active waypoint plus remaining route length, or infinity for an unavailable path.
- **`Navigator.observe`** ([line 264](fps/coach/fps_ml_navigation.py#L264)) — Tracks actual progress and grounded breadcrumbs, penalizes stalled/unproductive connections, replans, and begins bounded escape when appropriate.
- **`Navigator._begin_escape`** ([line 293](fps/coach/fps_ml_navigation.py#L293)) — Selects a supported clear local escape direction or bounded retrace of recent grounded motion when floor queries reject the pose.
- **`Navigator.recovery_action`** ([line 318](fps/coach/fps_ml_navigation.py#L318)) — Returns a bounded turn/forward escape or precision-alignment action index, counting rule interventions separately from neural controls.
- **`Navigator.report`** ([line 346](fps/coach/fps_ml_navigation.py#L346)) — Reports checked graph/path state, recovery counters, current leg, and temporary failed-connection penalties with remaining duration.

#### `fps/coach/fps_ml_traversal.py`

**Source:** [fps/coach/fps_ml_traversal.py](fps/coach/fps_ml_traversal.py) · **Named functions:** 18

**Job:** Measures directed TRAIN connections under a frozen controller and converts identity-bound local trials into finite advisory route costs.

- **`_canonical`** ([line 29](fps/coach/fps_ml_traversal.py#L29)) — Encodes sorted compact JSON as bytes while rejecting non-finite JSON values.
- **`_sha`** ([line 33](fps/coach/fps_ml_traversal.py#L33)) — Returns the SHA-256 digest of canonical JSON for a supplied value.
- **`_point`** ([line 37](fps/coach/fps_ml_traversal.py#L37)) — Converts endpoints to floats and rejects anything other than a finite three-dimensional point.
- **`edge_key`** ([line 44](fps/coach/fps_ml_traversal.py#L44)) — Hashes millimetre-rounded directed endpoints so reverse traversal remains a distinct connection.
- **`folder`** ([line 49](fps/coach/fps_ml_traversal.py#L49)) — Returns the retained simulator-navigation traversal-calibration directory.
- **`identity`** ([line 53](fps/coach/fps_ml_traversal.py#L53)) — Binds map, simulator, frozen weights, adapter dependencies, feature/action schemas, speed, horizon, seed, and protocol into calibration provenance.
- **`cache_digest`** ([line 72](fps/coach/fps_ml_traversal.py#L72)) — Hashes calibration identity and trial entries while excluding run timings from read-only routing identity.
- **`load`** ([line 77](fps/coach/fps_ml_traversal.py#L77)) — Loads only an exact-identity cache whose edge keys and trial booleans/nonnegative metrics validate; otherwise returns an empty matching cache.
- **`_save`** ([line 97](fps/coach/fps_ml_traversal.py#L97)) — Writes finite sorted JSON via a flushed temporary file and atomic replace, removing temporary files on errors.
- **`_matching_groups`** ([line 112](fps/coach/fps_ml_traversal.py#L112)) — Maps floor-snapped/subsegment endpoints to original geometric split groups, falling back to a new split only when no original matches.
- **`_matching_groups.near`** ([line 118](fps/coach/fps_ml_traversal.py#L118)) — Tests horizontal and vertical tolerance between a snapped endpoint and its original public position.
- **`_matching_groups.on_segment`** ([line 121](fps/coach/fps_ml_traversal.py#L121)) — Projects a point onto an original segment with bounded endpoint margin and checks spatial tolerance.
- **`training_group`** ([line 138](fps/coach/fps_ml_traversal.py#L138)) — Treats any matching held-out classification as held out and returns the distinct original geometric group keys.
- **`_reset`** ([line 145](fps/coach/fps_ml_traversal.py#L145)) — Samples bounded endpoint jitter/headings and accepts only physically settled, supported, geometry-clear resets before the cooperative deadline.
- **`probe`** ([line 164](fps/coach/fps_ml_traversal.py#L164)) — Runs frozen local-policy controls through actual simulator transitions, measuring capture, dwell, blockage, and elapsed time without training labels.
- **`calibrate`** ([line 215](fps/coach/fps_ml_traversal.py#L215)) — Filters directed candidates to TRAIN groups, reuses verified trials, probes breadth before repeats within trial/time caps, and saves cache/timing provenance.
- **`cost_provider`** ([line 281](fps/coach/fps_ml_traversal.py#L281)) — Freezes trial entries and returns a Bayesian-smoothed, finite traversal-cost callback that preserves unknown connections through an explicit prior.
- **`cost_provider.cost`** ([line 292](fps/coach/fps_ml_traversal.py#L292)) — Combines base/successful travel time, smoothed arrival frequency, failed-attempt delay, and dwell into a nonnegative routing-time heuristic.

#### `fps/coach/fps_ml_navigation_experiment.py`

**Source:** [fps/coach/fps_ml_navigation_experiment.py](fps/coach/fps_ml_navigation_experiment.py) · **Named functions:** 4

**Job:** Runs reproducible offline comparisons of raw, checked, and calibrated planners around one frozen local navigation checkpoint.

- **`summary`** ([line 17](fps/coach/fps_ml_navigation_experiment.py#L17)) — Condenses whole-map reports into overall and per-map strict/eventual completions, blockage, dwell, error, and timing totals.
- **`freeze_checkpoint`** ([line 33](fps/coach/fps_ml_navigation_experiment.py#L33)) — Reuses a valid frozen checkpoint or retries reading a consistent live model/report pair before copying immutable experiment artifacts.
- **`run`** ([line 52](fps/coach/fps_ml_navigation_experiment.py#L52)) — Freezes weights, measures raw/checked/learned planners, freezes TRAIN calibration, compares independent reset books, and saves non-promoting experiment results.
- **`run.measure`** ([line 59](fps/coach/fps_ml_navigation_experiment.py#L59)) — Reuses only identity/case/reset-compatible sixty-case reports or measures a planner variant, then saves phase summaries and progress.

#### `fps/coach/kit_env.py`

**Source:** [fps/coach/kit_env.py](fps/coach/kit_env.py) · **Named functions:** 0

**Job:** Re-exports the layered FPS navigation environment, action/features, worlds, teacher, masks, and rollout helpers from fps_nav_env.

No functions are defined here; this module provides package metadata or re-exports imported functions.


#### `fps/coach/kit_learning.py`

**Source:** [fps/coach/kit_learning.py](fps/coach/kit_learning.py) · **Named functions:** 6

**Job:** Trains resumable public-kit navigation imitation with failure-prioritized replay, training-map checkpoint selection, and held-out Mirage evaluation.

- **`_merge`** ([line 17](fps/coach/kit_learning.py#L17)) — Combines old/new transitions and bounds replay capacity through half uniform and half priority-weighted sampling.
- **`calibration`** ([line 28](fps/coach/kit_learning.py#L28)) — Uses the latest sufficiently sampled verified own-seat speed envelope, otherwise documented motion defaults; reaction time remains an explicit assumption.
- **`_evaluate`** ([line 50](fps/coach/kit_learning.py#L50)) — Runs teacher or learned policy rollouts on fixed per-map seeds and returns route summaries.
- **`_score`** ([line 55](fps/coach/kit_learning.py#L55)) — Averages arrival rate with small normalized decision-count and rear-facing-travel penalties.
- **`_copy`** ([line 59](fps/coach/kit_learning.py#L59)) — Copies each model parameter array for immutable baseline/best checkpoint comparisons.
- **`train`** ([line 63](fps/coach/kit_learning.py#L63)) — Resumes source/map-matching checked weights/replay, collects teacher-labelled training-map trajectories, selects validation checkpoints, and separately evaluates unseen Mirage.

#### `fps/coach/kit_policy.py`

**Source:** [fps/coach/kit_policy.py](fps/coach/kit_policy.py) · **Named functions:** 3

**Job:** Implements the small CPU NumPy two-hidden-layer navigation classifier and priority-weighted supervised optimizer.

- **`initialize`** ([line 5](fps/coach/kit_policy.py#L5)) — Creates seeded float32 weights and zero biases for two hidden layers and a configurable discrete action output.
- **`forward`** ([line 12](fps/coach/kit_policy.py#L12)) — Applies two tanh hidden layers and returns action logits, optionally caching hidden activations for training.
- **`fit`** ([line 18](fps/coach/kit_policy.py#L18)) — Trains with priority-weighted softmax cross-entropy, clipped gradients, and Adam updates, rejecting non-finite final weights.

### Racing assets, driver experiments, and evaluation

#### `racing/coach/racing_workflow.py`

**Source:** [racing/coach/racing_workflow.py](racing/coach/racing_workflow.py) · **Named functions:** 18

**Job:** Builds source-grounded racing experiment evidence, coverage, attempt memory, completion reviews, and one-intervention metadata constraints.

- **`controller_evidence`** ([line 15](racing/coach/racing_workflow.py#L15)) — Parse actual Driver control reads, quote affected assignments, and compute lookahead examples only when the steering expression matches the recognized source.
- **`NoNewRacingExperiment.__init__`** ([line 54](racing/coach/racing_workflow.py#L54)) — Store the deliberate no-new-experiment reason and kind on a model error for differentiated workflow feedback.
- **`changes`** ([line 60](racing/coach/racing_workflow.py#L60)) — Return sorted functional strategy keys whose values differ, ignoring name and thesis.
- **`repeat_problem`** ([line 64](racing/coach/racing_workflow.py#L64)) — Reject a setup already selected or validated in the current session with the same dispatcher/code identity.
- **`attempt_memory`** ([line 84](racing/coach/racing_workflow.py#L84)) — Describe selected and recent session experiments relative to an independent baseline, including wrapper validity, unplayed status, and driver-source changes.
- **`attempt_memory.describe`** ([line 94](racing/coach/racing_workflow.py#L94)) — Represent each functional strategy difference as its independent baseline value and candidate value.
- **`deferred`** ([line 118](racing/coach/racing_workflow.py#L118)) — Recognize explicit need_evidence/no_change decisions, require a concrete reason, and raise the differentiated no-new-experiment signal.
- **`coverage`** ([line 129](racing/coach/racing_workflow.py#L129)) — Aggregate played setups, track/weather outcomes, control observations and local trials; derive exploration gaps and completion-priority evidence from real history.
- **`coverage_text`** ([line 204](racing/coach/racing_workflow.py#L204)) — Render coverage with signed speed-target interpretation, completion-first requirements after failure, or justified setup-exploration guidance.
- **`completion_problem`** ([line 232](racing/coach/racing_workflow.py#L232)) — When recovery is required, validate completion review match attribution and nonempty hypothesis, pace tradeoff, falsifier, and cross-track risk.
- **`completion_assessment`** ([line 246](racing/coach/racing_workflow.py#L246)) — Describe the unproven completion experiment, affected track settings, failure context, review, success criterion, and limits of replay-based evidence.
- **`survival_evidence`** ([line 262](racing/coach/racing_workflow.py#L262)) — Aggregate explicit played-field finish/classification histories by exact track, retaining recent runs, retirement reasons, and the latest known finisher.
- **`execution_audit`** ([line 296](racing/coach/racing_workflow.py#L296)) — Return stored racing execution evidence only when match, trace, driver source, and functional strategy identities match.
- **`replay_evidence`** ([line 311](racing/coach/racing_workflow.py#L311)) — Assemble compact public replay, source controller expressions, dynamics coverage, execution audit, map/history evidence, and attribution limits for diagnosis.
- **`compact_public_replay`** ([line 330](racing/coach/racing_workflow.py#L330)) — Remove source-file metadata and duplicate nested field-results copies while retaining the public own/field result records.
- **`compact_public_replay.car`** ([line 333](racing/coach/racing_workflow.py#L333)) — Remove a car result's nested field_results copy while preserving its other fields.
- **`brief_result`** ([line 339](racing/coach/racing_workflow.py#L339)) — Build a compact result with identity/status, classification facts, and selected training provenance, avoiding duplicated complete field analysis.
- **`experiment_problem`** ([line 348](racing/coach/racing_workflow.py#L348)) — Validate the exact changed lever, setup preservation for driver edits, dry/wet hypotheses, null invented simulation gain, exploration eligibility, and completion relevance.

#### `racing/coach/racing_rules.py`

**Source:** [racing/coach/racing_rules.py](racing/coach/racing_rules.py) · **Named functions:** 7

**Job:** Derives final race classification and recovery labels from verified terminal replay evidence while preserving unknown historical values.

- **`count`** ([line 17](racing/coach/racing_rules.py#L17)) — Accept only nonnegative built-in integer lap counts; return unknown for other values.
- **`threshold`** ([line 21](racing/coach/racing_rules.py#L21)) — Compute the classification requirement as floor of ninety percent of the winner's valid completed lap count.
- **`classify`** ([line 26](racing/coach/racing_rules.py#L26)) — Combine terminal status, explicit classification, lap threshold, and dry-compound/wet-waiver rules into classified/unknown results without inventing retirement.
- **`facts_for`** ([line 58](racing/coach/racing_rules.py#L58)) — Prefer exact-match verified classification facts over event summaries, backfill historical lap/status fields, and retain unknown classification when evidence is missing.
- **`needs_recovery`** ([line 76](racing/coach/racing_rules.py#L76)) — Treat explicit nonclassification as requiring recovery, otherwise use an explicit missing-finish event as the historical fallback.
- **`reconcile`** ([line 81](racing/coach/racing_rules.py#L81)) — Refresh focus recording facts/text from verified classification and atomically update the matching local log while retaining its played strategy.
- **`label`** ([line 101](racing/coach/racing_rules.py#L101)) — Format classified/unclassified/unknown outcomes with explicit retired, finished, or still-running operational status.

#### `racing/coach/racing_match_data.py`

**Source:** [racing/coach/racing_match_data.py](racing/coach/racing_match_data.py) · **Named functions:** 3

**Job:** Analyzes complete public racing exports and verified own-seat observations with qualifying/race weather, classification, telemetry, and incident evidence kept separate.

- **`read`** ([line 13](racing/coach/racing_match_data.py#L13)) — Delegate public racing export caching and background analysis using the racing schema, store, and analyzer.
- **`number`** ([line 17](racing/coach/racing_match_data.py#L17)) — Return whether a value is a finite built-in integer or float, excluding booleans.
- **`analyze`** ([line 21](racing/coach/racing_match_data.py#L21)) — Validate complete racing exports, derive phase telemetry/classification/lap bounds/pit timelines and retirement windows, then attach verified own-control and observation-contract summaries.

#### `racing/coach/racing_assets.py`

**Source:** [racing/coach/racing_assets.py](racing/coach/racing_assets.py) · **Named functions:** 7

**Job:** Builds, verifies, and packages track-specific numeric plans/mechanics while protecting the reviewed baseline loader and geometry checksums.

- **`contract`** ([line 16](racing/coach/racing_assets.py#L16)) — Verify stored plan checksums, decode NPZ structural metadata without executing candidate code, and report each track grid and road-array shapes.
- **`module_at`** ([line 44](racing/coach/racing_assets.py#L44)) — Import and execute a Python module from an explicit filesystem path under the supplied module name.
- **`write_plan`** ([line 51](racing/coach/racing_assets.py#L51)) — Encode nested planning data into typed numeric pools plus a JSON structure descriptor and save a compressed, pickle-free NPZ.
- **`write_plan.pack`** ([line 53](racing/coach/racing_assets.py#L53)) — Recursively encode dictionaries/lists, pooling numeric arrays by type and retaining their offsets/shapes while preserving scalar literals.
- **`validate`** ([line 73](racing/coach/racing_assets.py#L73)) — Assert adapted plans preserve controls/design/capabilities, match circuit geometry and dimensions, retain valid road normals, and respect baseline speed ceilings.
- **`prepare`** ([line 104](racing/coach/racing_assets.py#L104)) — Create validated plans and mechanics for three circuits, generate binding points/checksum manifest, and update the runtime dispatcher asset-release identity.
- **`bundled_files`** ([line 157](racing/coach/racing_assets.py#L157)) — Verify baseline loader, bindings, plans, and mechanics against the manifest before returning their archive-relative asset paths.

#### `racing/coach/racing_driver.py`

**Source:** [racing/coach/racing_driver.py](racing/coach/racing_driver.py) · **Named functions:** 17

**Job:** Maintains immutable dispatcher/driver snapshots and authors, replaces, reviews, and compares one Driver method per racing experiment.

- **`baseline`** ([line 23](racing/coach/racing_driver.py#L23)) — Return the reviewed racing template driver source, ensuring the template is available.
- **`unpack`** ([line 28](racing/coach/racing_driver.py#L28)) — Decode a bounded versioned dispatcher/driver snapshot, or pair legacy dispatcher text with the reviewed baseline driver.
- **`snapshot`** ([line 40](racing/coach/racing_driver.py#L40)) — Serialize dispatcher, driver, and optional numeric profiles into deterministic versioned JSON text.
- **`is_snapshot`** ([line 46](racing/coach/racing_driver.py#L46)) — Identify snapshot-shaped source text by checking for a leading JSON object marker.
- **`refresh_wrapper`** ([line 50](racing/coach/racing_driver.py#L50)) — Replace dispatcher source while preserving a snapshot's selected driver and profiles; legacy candidates receive the new wrapper directly.
- **`methods`** ([line 55](racing/coach/racing_driver.py#L55)) — Parse source, locate class Driver, and index its directly defined methods as AST nodes.
- **`replace_method`** ([line 61](racing/coach/racing_driver.py#L61)) — Validate one replacement method's name/signature/body, reject semantic duplicates, splice only that method, and compile the resulting driver.
- **`replace_method.body`** ([line 74](racing/coach/racing_driver.py#L74)) — Remove a leading method docstring and produce an attribute-free AST representation for semantic body comparison.
- **`context`** ([line 86](racing/coach/racing_driver.py#L86)) — Assemble driver/source hashes, numeric-asset contracts, profile summaries, method signatures, initialization/lookup/core source, and constraints for diagnosis.
- **`route_diagnosis`** ([line 109](racing/coach/racing_driver.py#L109)) — Recognize one existing Driver method in a diagnosis, preserve explicit setup/profile targets, and reject invalid driver references.
- **`resolve_diagnosis`** ([line 126](racing/coach/racing_driver.py#L126)) — Attempt normal method routing, then request one bounded model correction for an invalid method reference while preserving the original intervention.
- **`pending_artifact`** ([line 146](racing/coach/racing_driver.py#L146)) — Recover pending driver metadata/source only when status, match, baseline source hash, strategy hash, diagnosis, and artifact shape match.
- **`remember_artifact`** ([line 160](racing/coach/racing_driver.py#L160)) — Persist a driver artifact and diagnosis with status, current match ID, baseline source checksum, and functional strategy checksum.
- **`effect_review`** ([line 170](racing/coach/racing_driver.py#L170)) — Return prior driver-effect feedback only when its match and baseline source/strategy hashes match the current experiment.
- **`source_view`** ([line 182](racing/coach/racing_driver.py#L182)) — Quote module globals, the chosen method, initialization/station lookup, direct helper callees, and callers needed to review the method intervention.
- **`propose`** ([line 198](racing/coach/racing_driver.py#L198)) — Author or resume one method artifact, apply project criteria, validate intervention/completion metadata, preserve setup/profile values, and return the immutable candidate snapshot.
- **`assess`** ([line 287](racing/coach/racing_driver.py#L287)) — Replay candidate and baseline bundles on the exact verified trace, cache the comparison, and require compatible runtime behavior plus changed active commands.

#### `racing/coach/racing_profiles.py`

**Source:** [racing/coach/racing_profiles.py](racing/coach/racing_profiles.py) · **Named functions:** 4

**Job:** Validates and packages immutable track-specific path/speed profiles derived from supported own-log dynamics and public geometry.

- **`profiles`** ([line 17](racing/coach/racing_profiles.py#L17)) — Read optional profiles from versioned JSON source and reject nonobject mappings or unsupported circuit names.
- **`apply`** ([line 26](racing/coach/racing_profiles.py#L26)) — Verify baseline checksum, grid-shaped bounded profile arrays and geometric reserves, then copy the plan and apply absolute offsets and speed scales.
- **`bundled_overrides`** ([line 60](racing/coach/racing_profiles.py#L60)) — Load each reviewed track plan, validate its selected profile, encode an isolated replacement NPZ, and return archive-relative override bytes.
- **`propose`** ([line 75](racing/coach/racing_profiles.py#L75)) — Require current matched calibration, estimate supported motion/energy envelopes, optimize exact public geometry, bind bounded profile arrays to baseline checksums, and return a reviewed snapshot.

#### `racing/coach/racing_dynamics.py`

**Source:** [racing/coach/racing_dynamics.py](racing/coach/racing_dynamics.py) · **Named functions:** 22

**Job:** Identifies context-specific dynamics from derived own-log transitions and runs bounded two-second paired controller rollouts with held-out validation.

- **`folder`** ([line 31](racing/coach/racing_dynamics.py#L31)) — Return the persistent directory containing derived racing-dynamics calibration records.
- **`design_key`** ([line 36](racing/coach/racing_dynamics.py#L36)) — Hash the physical car-design fields to keep dynamics fitted for different designs separate.
- **`context`** ([line 40](racing/coach/racing_dynamics.py#L40)) — Encode exact track length, tyre compound, wetness band, and front/rear sliding flags into a calibration-context key.
- **`state`** ([line 49](racing/coach/racing_dynamics.py#L49)) — Extract station, lateral offset, heading error, speed, yaw rate, and steering into a floating-point state vector.
- **`grade`** ([line 54](racing/coach/racing_dynamics.py#L54)) — Read the first available preview grade sample, defaulting to zero when the preview lacks grade data.
- **`features`** ([line 60](racing/coach/racing_dynamics.py#L60)) — Construct normalized throttle/brake, speed, yaw, steering interaction, command, and grade features for actuator-rate prediction.
- **`usable`** ([line 66](racing/coach/racing_dynamics.py#L66)) — Accept finite active race/qualifying rows without faults, pit state, low speed, or nearby rivals; reject missing/invalid required observations.
- **`transitions`** ([line 77](racing/coach/racing_dynamics.py#L77)) — Stream consecutive compatible trace rows and yield finite actuator features and speed/yaw/steering derivatives for short same-phase/same-lap intervals.
- **`capture`** ([line 98](racing/coach/racing_dynamics.py#L98)) — Verify unchanged own-trace identity, derive context-grouped bounded transition samples, and persist checksummed feature arrays and provenance without full observations.
- **`fit`** ([line 146](racing/coach/racing_dynamics.py#L146)) — Fit scaled ridge-regression rate coefficients and retain empirical derivative, feature, and speed support bounds.
- **`predict`** ([line 158](racing/coach/racing_dynamics.py#L158)) — Multiply current features by fitted coefficients and clip predicted actuator rates to observed empirical bounds.
- **`calibrate`** ([line 164](racing/coach/racing_dynamics.py#L164)) — Fit each matching context from older same-design matches, hold out the current match, and admit models only after derivative validation.
- **`Track.__init__`** ([line 215](racing/coach/racing_dynamics.py#L215)) — Match observed circuit length to one public track and load its centerline columns and numeric geometry.
- **`Track.at`** ([line 227](racing/coach/racing_dynamics.py#L227)) — Periodically interpolate a named public-centerline field at scalar or array station coordinates.
- **`advance`** ([line 232](racing/coach/racing_dynamics.py#L232)) — Integrate fitted speed/yaw/steering rates through Frenet track geometry, update public pose/preview fields, and return longitudinal progress.
- **`cases`** ([line 265](racing/coach/racing_dynamics.py#L265)) — Extract nonoverlapping two-second stable-condition windows, classify recovery/braking/cornering families, and select stratified windows across the match.
- **`validate_rollouts`** ([line 296](racing/coach/racing_dynamics.py#L296)) — Replay recorded controls through fitted dynamics, require enough held-out windows within trajectory-error bounds, and remove unsupported context models.
- **`load_agent`** ([line 320](racing/coach/racing_dynamics.py#L320)) — Import a packaged controller with isolated strategy/driver modules and wrap Driver.act to expose exceptions swallowed by its dispatcher.
- **`load_agent.checked`** ([line 331](racing/coach/racing_dynamics.py#L331)) — Record an underlying driver exception before re-raising it to the dispatcher and rollout evaluator.
- **`rollout`** ([line 343](racing/coach/racing_dynamics.py#L343)) — Initialize fresh driver memory, close the loop on local dynamics, validate controls, reject pit behavior, and accumulate progress/error/exposure/support metrics.
- **`compare`** ([line 371](racing/coach/racing_dynamics.py#L371)) — Compare paired cases, reject support/road-edge/heading/progress regressions, require material improvement and coverage, and label calibration gaps separately.
- **`run`** ([line 406](racing/coach/racing_dynamics.py#L406)) — Validate held-out dynamics, run candidate and baseline on every supported matched window, and return paired metrics or explicit calibration-unavailable feedback.

#### `racing/coach/racing_evaluation.py`

**Source:** [racing/coach/racing_evaluation.py](racing/coach/racing_evaluation.py) · **Named functions:** 26

**Job:** Coordinates calibration capture, background baseline preparation, paired racing admission, incumbent selection, and durable evaluation feedback.

- **`version`** ([line 26](racing/coach/racing_evaluation.py#L26)) — Hash evaluator/profile/dynamics source and current calibration identities so new data or executable policy wakes racing research.
- **`bind_played`** ([line 41](racing/coach/racing_evaluation.py#L41)) — Persist the verified trace's actual played strategy before log creation and reject conflicting bindings for the same trace.
- **`identity`** ([line 63](racing/coach/racing_evaluation.py#L63)) — Hash code and functional strategy fields while excluding name and thesis metadata.
- **`unranked`** ([line 68](racing/coach/racing_evaluation.py#L68)) — Build an explicit nonpassing, unvalidated evaluation result with the supplied status/reason and local-dynamics limitations.
- **`rollout_setup_matches`** ([line 73](racing/coach/racing_evaluation.py#L73)) — Require car design, fuel, starting compound, and pit schedule to match on all tracks before controller-only rollouts can rank a change.
- **`capture_export`** ([line 85](racing/coach/racing_evaluation.py#L85)) — Recover the matching played strategy from the match log or trace binding, validate seat/setup identity, and capture derived dynamics features.
- **`played_book`** ([line 107](racing/coach/racing_evaluation.py#L107)) — Recover a match's actual strategy from matching own-seat logs or a trace-checksum-bound fallback record.
- **`preparation_key`** ([line 125](racing/coach/racing_evaluation.py#L125)) — Hash baseline identity, match/trace status/checksum, actual raw-file stat, and evaluator/calibration version into a baseline-preparation cache key.
- **`_preparation_cached`** ([line 137](racing/coach/racing_evaluation.py#L137)) — Reuse matching baseline diagnostics when their schema includes control measurements, or defer unavailable evaluations until their retry deadline.
- **`_baseline_retry_after`** ([line 151](racing/coach/racing_evaluation.py#L151)) — Return a UTC timestamp one baseline-retry interval in the future.
- **`race_benchmark`** ([line 155](racing/coach/racing_evaluation.py#L155)) — Build an exact-match own-versus-winner classification/lap/qualifying/speed comparison and prioritize pace when a classified car completed fewer laps.
- **`race_benchmark.speed`** ([line 163](racing/coach/racing_evaluation.py#L163)) — Read a selected seat's mean active race speed from verified phase-separated public telemetry.
- **`control_diagnostics`** ([line 177](racing/coach/racing_evaluation.py#L177)) — Verify trace identity and integrate active control durations, throttle/brake means, ERS mode durations, and observed positive energy deployment by phase.
- **`prepare`** ([line 232](racing/coach/racing_evaluation.py#L232)) — Bind/capture played evidence, reuse a valid preparation key, evaluate the baseline, and store coverage, trajectories, benchmarks, controls, and retry feedback.
- **`refresh_background`** ([line 262](racing/coach/racing_evaluation.py#L262)) — Run CPU baseline preparation independently of model work, merging completed diagnostics only when their preparation key still matches current state.
- **`refresh_background.evaluate`** ([line 289](racing/coach/racing_evaluation.py#L289)) — Prepare diagnostics against copied state/focus/baseline and return only the resulting racing RSI report.
- **`prompt`** ([line 297](racing/coach/racing_evaluation.py#L297)) — Serialize current baseline diagnostics and recent selection outcomes into source-labelled racing-evaluation feedback for subsequent model requests.
- **`admit`** ([line 307](racing/coach/racing_evaluation.py#L307)) — Run structural/replay/driver checks, prepare dynamics, compare candidate against baseline and pending incumbent, record results, and apply racing selection policy.
- **`assess`** ([line 331](racing/coach/racing_evaluation.py#L331)) — Verify current trace/setup support, calibrate older-match dynamics, package paired controllers, run isolated short rollouts, and cache attributed results or unavailability.
- **`trial_source`** ([line 386](racing/coach/racing_evaluation.py#L386)) — Recover the source match of a retained trial from draft, research, local dynamics, calibration, or completion metadata.
- **`choose`** ([line 394](racing/coach/racing_evaluation.py#L394)) — Apply the selected validation policy to the raw racing baseline/incumbent selection verdict.
- **`_choose`** ([line 399](racing/coach/racing_evaluation.py#L399)) — Accept measured gains with incumbent protection, reject negative/unavailable tests, or allow one stable evidence-bound official calibration trial when ranking is unsupported.
- **`feedback`** ([line 428](racing/coach/racing_evaluation.py#L428)) — Map selection outcomes into distinct measured-gain, rejection, unmeasured-trial, missing-measurement, or incumbent-hold feedback categories.
- **`record`** ([line 440](racing/coach/racing_evaluation.py#L440)) — Archive candidate/evaluation/selection details and update the state's bounded evaluation history and latest selection row.
- **`evidence`** ([line 453](racing/coach/racing_evaluation.py#L453)) — Count version-matching calibration matches and contexts, then summarize the rollout method, selection rule, and known limits.
- **`reconcile`** ([line 468](racing/coach/racing_evaluation.py#L468)) — Label legacy ready drafts as unverified calibration trials and reset baseline diagnostics when the current source match changes.

#### `racing/coach/racing_map_baseline.py`

**Source:** [racing/coach/racing_map_baseline.py](racing/coach/racing_map_baseline.py) · **Named functions:** 4

**Job:** Produces advisory geometry/reference-envelope target estimates for dry, damp, and wet circuits without claiming engine rollout fidelity.

- **`estimate`** ([line 19](racing/coach/racing_map_baseline.py#L19)) — Validate plan/map alignment, interpolate public geometry and wetness speed envelopes, derive geometric steering/acceleration demands, and select separated braking references.
- **`estimate.interp`** ([line 27](racing/coach/racing_map_baseline.py#L27)) — Validate one public geometry column and periodically interpolate it onto the stored fixed planning grid.
- **`build`** ([line 63](racing/coach/racing_map_baseline.py#L63)) — Load reviewed numeric plans and exact public maps, estimate three wetness conditions per track, record source/strategy identities, and save the advisory report.
- **`read`** ([line 84](racing/coach/racing_map_baseline.py#L84)) — Return the current schema-checked map-baseline report with full reference arrays removed, or a preparing status when unavailable.

#### `racing/coach/gate_racing.py`

**Source:** [racing/coach/gate_racing.py](racing/coach/gate_racing.py) · **Named functions:** 2

**Job:** Loads a packaged racing candidate and checks driver API, all three track bindings, finite legal controls, and safe idle behavior.

- **`run`** ([line 8](racing/coach/gate_racing.py#L8)) — Import the packaged agent and driver, initialize all tracks, validate qualifying controls, and report missing-position idle and asset-binding checks.
- **`run.record`** ([line 10](racing/coach/gate_racing.py#L10)) — Append a named Boolean check and its explanatory detail to the gate report.

#### `racing/coach/replay_racing.py`

**Source:** [racing/coach/replay_racing.py](racing/coach/replay_racing.py) · **Named functions:** 4

**Job:** Replays packaged racing agents on chronological original observations, checking legal controls, swallowed errors, track binding, and optional paired action effects.

- **`action_error`** ([line 10](racing/coach/replay_racing.py#L10)) — Require an action object with finite bounded throttle/brake/steer, Boolean optional switches, and a valid optional pit compound.
- **`run`** ([line 23](racing/coach/replay_racing.py#L23)) — Initialize packaged candidate and optional baseline from trace metadata, replay chronological observations, and count action errors, track-binding faults, hidden exceptions and active-command differences.
- **`run.observed`** ([line 34](racing/coach/replay_racing.py#L34)) — Capture candidate Driver.act exceptions before re-raising them so dispatcher fallback cannot conceal replay failures.
- **`run.observed_baseline`** ([line 48](racing/coach/replay_racing.py#L48)) — Capture baseline Driver.act exceptions before re-raising them so paired comparison reports unavailable baseline behavior.

### Shared ML, local approximations, and recorded-input replay

#### `coach/hybrid_ml.py`

**Source:** [coach/hybrid_ml.py](coach/hybrid_ml.py) · **Named functions:** 21

**Job:** Coordinates local advisory ML collection/training and compact evidence; models never independently author, select, or publish submissions.

- **`config`** ([line 27](coach/hybrid_ml.py#L27)) — Loads local ML configuration JSON, returning empty settings if unavailable or invalid.
- **`enabled`** ([line 32](coach/hybrid_ml.py#L32)) — Enables advisory ML only when the local configuration contains enabled set explicitly to true.
- **`report`** ([line 35](coach/hybrid_ml.py#L35)) — Returns advisory game status and configured FPS simulation/kit/engine learning reports, with disabled or collecting-data fallbacks.
- **`simulation_report`** ([line 48](coach/hybrid_ml.py#L48)) — Loads the synthetic combat-skill training report or returns an awaiting-training status.
- **`kit_report`** ([line 53](coach/hybrid_ml.py#L53)) — Loads the layered public-kit navigation report or returns an awaiting-training status.
- **`engine_report`** ([line 58](coach/hybrid_ml.py#L58)) — Loads simulator-navigation training and progress, attaching whole-map evidence for the current model checksum when present.
- **`compact_engine_report`** ([line 70](coach/hybrid_ml.py#L70)) — Removes verbose checkpoint/training fields and sampled route IDs, then condenses attached whole-map navigation examples.
- **`_train_engine`** ([line 122](coach/hybrid_ml.py#L122)) — Launches simulator training in an isolated numerical-thread-limited subprocess and returns the completed engine report or a concise worker failure.
- **`version`** ([line 135](coach/hybrid_ml.py#L135)) — Builds a report/dataset/status identity including simulation, kit, and engine generation counters.
- **`planning_version`** ([line 141](coach/hybrid_ml.py#L141)) — Hashes substantive FPS model/environment evidence without letting training-generation increments alone restart comprehensive planning; other games use version().
- **`_pool`** ([line 151](coach/hybrid_ml.py#L151)) — Lazily creates a single background thread executor for advisory capture and training work.
- **`queue_capture`** ([line 157](coach/hybrid_ml.py#L157)) — Schedules one derived FPS feature extraction per match/seat only for authorized training paths, enabled ML, and unsaved data.
- **`_capture`** ([line 167](coach/hybrid_ml.py#L167)) — Adds recorded match creation time, extracts derived FPS features, and saves bounded task-error details on failure.
- **`refresh_background`** ([line 177](coach/hybrid_ml.py#L177)) — Schedules background training at most once per minute and avoids overlapping pending refresh jobs.
- **`_fps_datasets`** ([line 183](coach/hybrid_ml.py#L183)) — Loads checksum/schema/feature-valid derived match arrays, bounds correlated rows per match, and retains the latest hundred datasets chronologically.
- **`train_fps`** ([line 199](coach/hybrid_ml.py#L199)) — Fits standardized injury-risk logistic regression on whole-match splits, validates Brier/AUC against constants, and exposes associations only after limited checks pass.
- **`train_racing`** ([line 240](coach/hybrid_ml.py#L240)) — Fits per-track Gaussian-process finish-score advisers and leave-one-match-out comparisons when outcome diversity and match coverage suffice.
- **`_train`** ([line 268](coach/hybrid_ml.py#L268)) — Fingerprints sources/data, refreshes changed advisory models, and schedules configured simulation/kit/engine learners by interval with durable error reports.
- **`train`** ([line 323](coach/hybrid_ml.py#L323)) — Acquires a nonblocking global ML training lock, returns training-in-progress when occupied, and releases ownership after delegated training.
- **`racing_advice`** ([line 332](coach/hybrid_ml.py#L332)) — Verifies the advisory model, searches one-field changes inside observed per-track ranges, and returns the strongest conservative-score suggestions with uncertainty.
- **`evidence`** ([line 369](coach/hybrid_ml.py#L369)) — Formats bounded advisory reports for prompts, preserves experiment limitations, and keeps authoring and real-match validation separate from ML scores.

#### `coach/ml_models.py`

**Source:** [coach/ml_models.py](coach/ml_models.py) · **Named functions:** 9

**Job:** Implements small NumPy logistic and Gaussian-process models plus limited whole-match diagnostic metrics.

- **`sigmoid`** ([line 6](coach/ml_models.py#L6)) — Clips logits to a bounded numeric range before applying the logistic transform.
- **`fit_logistic`** ([line 11](coach/ml_models.py#L11)) — Standardizes features and fits regularized logistic regression using Newton steps with backtracking, rejecting invalid or nonconvergent optimization.
- **`fit_logistic.objective`** ([line 18](coach/ml_models.py#L18)) — Computes stable summed logistic loss plus a quadratic regularization penalty for candidate coefficients.
- **`logistic_predict`** ([line 50](coach/ml_models.py#L50)) — Applies stored feature normalization and fitted intercept/weights to return logistic predictions.
- **`binary_metrics`** ([line 55](coach/ml_models.py#L55)) — Calculates Brier error, constant-baseline error, and tie-aware rank AUC when both outcome classes exist.
- **`kernel`** ([line 70](coach/ml_models.py#L70)) — Computes a radial-basis covariance matrix from pairwise squared Euclidean distances and a fixed length scale.
- **`fit_gp`** ([line 76](coach/ml_models.py#L76)) — Fits a fixed-prior Gaussian process with noisy covariance, Cholesky factorization, and outcome residuals around a 0.5 prior.
- **`gp_predict`** ([line 85](coach/ml_models.py#L85)) — Computes posterior mean scores and uncertainty including observation noise from fitted Gaussian-process factors.
- **`gp_loo`** ([line 92](coach/ml_models.py#L92)) — Refits while excluding each complete target match and compares clipped prediction MSE with that fold's constant training baseline.

#### `coach/sim.py`

**Source:** [coach/sim.py](coach/sim.py) · **Named functions:** 13

**Job:** Provides explicitly approximate map/weather context and paired reference-speed probes to planning without ranking full match outcomes.

- **`_kit`** ([line 32](coach/sim.py#L32)) — Lazily import and cache the selected game kit's optimizer module.
- **`_params`** ([line 42](coach/sim.py#L42)) — Read the selected game's parameter object from its local simulation JSON file.
- **`current_id`** ([line 46](coach/sim.py#L46)) — Fetch public static metadata, infer the match's track/map identifier, and cache the result by match ID.
- **`_cached`** ([line 76](coach/sim.py#L76)) — Reuse a saved simulation result only when parameters match; otherwise run and best-effort persist the new result.
- **`_racing_inputs`** ([line 99](coach/sim.py#L99)) — Validate the requested racing map exists and hash map bytes, parameters, scenario grid, and optimizer source for cache identity.
- **`_weather_profiles`** ([line 110](coach/sim.py#L110)) — Run and memoize shared dry/damp/wet optimized reference profiles using declared grip-scaled lateral/braking assumptions.
- **`racing_scenarios`** ([line 124](coach/sim.py#L124)) — Reuse or compute a signature-bound fixed weather grid, explicitly labelling all strategy fields as unsupported by this context model.
- **`_speed_target_probe`** ([line 146](coach/sim.py#L146)) — Compare candidate-minus-baseline preview/latency speed targets at identical reference stations across shared weather scenarios.
- **`_speed_target_probe.target`** ([line 155](coach/sim.py#L155)) — Interpolate preview and latency reference speeds for one book and return their elementwise minimum pre-cap target.
- **`racing_assessment`** ([line 175](coach/sim.py#L175)) — Compare raw and effective track settings, attach shared weather context, and probe preview/latency effects while leaving outcome gains unranked.
- **`_racing`** ([line 195](coach/sim.py#L195)) — Render shared weather context and available qualifying evidence with explicit unsupported strategy, calibration-transfer, and full-race limitations.
- **`_fps`** ([line 220](coach/sim.py#L220)) — Estimate per-site map routes using verified own-motion speed when available and attach published match/plant context without running the candidate.
- **`sim_insight`** ([line 252](coach/sim.py#L252)) — Resolve the current map/track and return the game's simulation-context text, using an empty string for unsupported or failed requests.

#### `fps/coach/sim_env.py`

**Source:** [fps/coach/sim_env.py](fps/coach/sim_env.py) · **Named functions:** 5

**Job:** Defines a vectorized synthetic visible-target combat exercise with declared weapon/exposure assumptions, analytic teaching, and learner-state transition collection.

- **`world`** ([line 15](fps/coach/sim_env.py#L15)) — Generate seeded synthetic target families, geometry, motion, weapons, visibility windows, noise, and turn-response perturbations for an isolated two-second exercise.
- **`observe`** ([line 41](fps/coach/sim_env.py#L41)) — Derive normalized observable aim/equipment/exposure features, zero hidden-target fields, and return geometry/readiness context for the analytic controller.
- **`teacher`** ([line 67](fps/coach/sim_env.py#L67)) — Compute bounded analytic yaw/pitch corrections and fire only for visible, ready, aligned targets with sufficient expected geometric usefulness.
- **`project`** ([line 79](fps/coach/sim_env.py#L79)) — Clip learned aim, replace fine corrections with analytic aim, gate fire through the teacher, and zero hidden-target actions.
- **`rollout`** ([line 90](fps/coach/sim_env.py#L90)) — Advance synthetic aim/recoil/ammo/exposure, score sampled alignment/damage, and optionally collect teacher-labelled prioritized transitions from learner-visited states.

#### `fps/coach/sim_learning.py`

**Source:** [fps/coach/sim_learning.py](fps/coach/sim_learning.py) · **Named functions:** 4

**Job:** Fits advisory aim/fire parameters through cross-entropy search on declared synthetic angular-control scenarios and reports held-out simulated gains.

- **`turn_calibration`** ([line 13](fps/coach/sim_learning.py#L13)) — Fit turn timing/rates from the latest unchanged verified FPS trace, otherwise disclose explicit fixture fallback assumptions.
- **`scenarios`** ([line 32](fps/coach/sim_learning.py#L32)) — Generate seeded visible-target distances, stances, body parts, motion, response jitter, and cooldowns for synthetic parameter evaluation.
- **`evaluate`** ([line 43](fps/coach/sim_learning.py#L43)) — Run a two-second bounded angular controller and score aligned requests, misaligned fire penalties, and time to first alignment.
- **`train`** ([line 60](fps/coach/sim_learning.py#L60)) — Search bounded aim/fire parameters with elite cross-entropy updates, validate on separate scenarios, and persist an advisory recommendation only when scores improve.

#### `fps/coach/sim_policy.py`

**Source:** [fps/coach/sim_policy.py](fps/coach/sim_policy.py) · **Named functions:** 3

**Job:** Implements a small local NumPy neural skill policy and prioritized teacher-imitation training; learned weights are not automatically submitted.

- **`initialize`** ([line 5](fps/coach/sim_policy.py#L5)) — Create seeded float32 weights and zero biases for two tanh hidden layers and three action outputs.
- **`forward`** ([line 13](fps/coach/sim_policy.py#L13)) — Compute hidden tanh activations, bounded yaw/pitch outputs and sigmoid fire probability, optionally returning activations for backpropagation.
- **`fit`** ([line 19](fps/coach/sim_policy.py#L19)) — Train on priority-weighted teacher targets with clipped gradients and Adam-style updates, checking finite weights and returning the final loss.

#### `fps/coach/sim_training.py`

**Source:** [fps/coach/sim_training.py](fps/coach/sim_training.py) · **Named functions:** 3

**Job:** Runs resumable synthetic imitation learning with learner-state aggregation, failure-weighted replay, validation checkpoint selection, and separate final tests.

- **`_copy`** ([line 15](fps/coach/sim_training.py#L15)) — Deep-copy every NumPy parameter array in a model dictionary.
- **`_merge`** ([line 18](fps/coach/sim_training.py#L18)) — Concatenate old/new transition buffers and cap capacity using a mixture of uniform coverage and priority-weighted hard examples.
- **`train`** ([line 30](fps/coach/sim_training.py#L30)) — Validate or reset identity-bound checkpoints, warm up on teacher data, aggregate learner states, select validation-safe weights, test a fresh stream, and persist diagnostics/checksums.

#### `fps/coach/replay_training.py`

**Source:** [fps/coach/replay_training.py](fps/coach/replay_training.py) · **Named functions:** 1

**Job:** Runs isolated FPS recorded-input compatibility replay using the shared action contract and monitor for exceptions hidden by legal fallbacks.

- **`run`** ([line 8](fps/coach/replay_training.py#L8)) — Initialize from trace metadata, replay original observations, validate every action, report empty live actions, and fail on visible/hidden exceptions or invalid returns.

### Dashboard HTTP service

#### `coach/ui.py`

**Source:** [coach/ui.py](coach/ui.py) · **Named functions:** 29

**Job:** Serves the local dashboard, authenticated state/artifact/model APIs, manual job queues, and provider-compatible direct chat streaming.

- **`_supplied_token`** ([line 80](coach/ui.py#L80)) — Read the console access token from query parameters, then the session cookie, then a Bearer authorization header.
- **`_token_ok`** ([line 95](coach/ui.py#L95)) — Allow token-free configured service access or compare the supplied token with the configured token using a timing-resistant comparison.
- **`_tail`** ([line 101](coach/ui.py#L101)) — Read and decode only the requested final bytes of a local log file, returning empty text for a missing file.
- **`_events`** ([line 109](coach/ui.py#L109)) — Parse recent timestamped coach log lines into attributed event records and retain the final 120.
- **`_busy`** ([line 120](coach/ui.py#L120)) — Inspect the game's latest event and return a busy marker only when it matches active-work text without an idle marker.
- **`_slot`** ([line 133](coach/ui.py#L133)) — Project a strategy slot into display fields, live identity, match timing/score, counted-period label, and own FPS KDA with played-name provenance.
- **`game_overview`** ([line 169](coach/ui.py#L169)) — Separate the published bundle from the newest completed match, recover actual played names, and attach FPS attribution or racing classification.
- **`_epoch`** ([line 208](coach/ui.py#L208)) — Parse an ISO timestamp into epoch seconds, returning zero for invalid timestamp text.
- **`_decisions`** ([line 215](coach/ui.py#L215)) — Parse bounded decision-log sections into structured sampling, changes, thesis, overrides, gate, note, and planning records.
- **`_reasoning`** ([line 275](coach/ui.py#L275)) — Merge model trace events by call ID, derive call states/game attribution, combine decision records, and return newest activity first.
- **`_coach_pid`** ([line 303](coach/ui.py#L303)) — Find a matching coach run process through bounded pgrep execution, returning the first PID or None on failure.
- **`_omlx_models`** ([line 312](coach/ui.py#L312)) — Load provider configuration, query its models endpoint with backend credentials, and return model IDs or configured fallback/error metadata.
- **`_rounds`** ([line 326](coach/ui.py#L326)) — Fetch each competition's round/scheduling metadata, cache the aggregate for twenty seconds under a lock, and retain per-game fetch errors.
- **`draft_view`** ([line 356](coach/ui.py#L356)) — Project draft identity, selected fields, checks, policy, assessment/guard summaries, release artifacts, and racing completion priority for dashboard display.
- **`manual_result_view`** ([line 393](coach/ui.py#L393)) — Project game-scoped manual feedback, verify retained-draft identity, label duplicate skips, and recover FPS validation breakdowns from matching candidate feedback.
- **`session_view`** ([line 422](coach/ui.py#L422)) — Return session metadata without full baseline/release-snapshot code, exposing only the frozen selection's ID and name.
- **`board`** ([line 430](coach/ui.py#L430)) — Read both local game states and assemble dashboard drafts, publication/results, sessions, awareness, ML, queue, provider, events, and round metadata.
- **`context_bundle`** ([line 484](coach/ui.py#L484)) — Build a compact direct-chat attachment from real game state, publication/results, drafts, sessions, racing evidence, recent decisions, rounds, and events.
- **`_stream_chat`** ([line 513](coach/ui.py#L513)) — Send a configured streaming Chat Completions request, forward thinking/content/usage events, handle stream failures, and record bounded trace content.
- **`_stream_chat.emit`** ([line 544](coach/ui.py#L544)) — Write and flush one server-sent JSON event, returning false when the browser connection has closed.
- **`Handler._send`** ([line 600](coach/ui.py#L600)) — Send a byte response with MIME, length, no-store, nosniff, and optional download headers, tolerating a disconnected browser.
- **`Handler._json`** ([line 614](coach/ui.py#L614)) — Serialize a data object as UTF-8 JSON and pass it to the common HTTP response sender.
- **`Handler.do_GET`** ([line 617](coach/ui.py#L617)) — Check access, exchange query tokens for cookies, route dashboard/context/model/release-file requests, and serve allowed local frontend assets.
- **`Handler.do_POST`** ([line 664](coach/ui.py#L664)) — Authorize and size/parse JSON requests, route game/provider/job actions, and serialize direct chat streams with the chat lock.
- **`Handler._handle_improve`** ([line 718](coach/ui.py#L718)) — Validate game/request identity and enqueue an improvement job for coach-owned execution, returning structured conflict or filesystem errors.
- **`Handler._handle_upload`** ([line 739](coach/ui.py#L739)) — Verify the requested identity is the current ready draft, then enqueue its upload request instead of directly modifying publication state.
- **`Handler.log_message`** ([line 759](coach/ui.py#L759)) — Suppress the HTTP server's default per-request logging.
- **`_lan_ip`** ([line 763](coach/ui.py#L763)) — Probe the local outbound socket address, fall back to loopback on failure, and always close the socket.
- **`serve`** ([line 775](coach/ui.py#L775)) — Load service configuration, require a token for nonloopback exposure, create the threaded HTTP server, print its address, and serve indefinitely.

## Related source files outside the Python harness inventory

These files supply submitted gameplay code, browser presentation, assets, or standalone tools. They are listed separately so their role is clear without counting imported or packaged gameplay functions as harness definitions.

- **[fps/runtime/agent.py](fps/runtime/agent.py)** — Submitted FPS init/act policy: public-map navigation and recovery, equipment purchases, visible-enemy aiming/firing, sound awareness, and bomb objectives; contains no model calls.
- **[fps/runtime/nav_geometry.py](fps/runtime/nav_geometry.py)** — Packaged FPS geometry helper: binds public maps to checksum-matched numeric assets and supplies floor, body-clearance, spatial, and checked-navigation queries.
- **[racing/runtime/agent.py](racing/runtime/agent.py)** — Submitted racing dispatcher: applies strategy/map overrides, initializes track-specific numeric assets, identifies the public circuit, and delegates controls to formula_driver.
- **[racing/assets/template/agent.py](racing/assets/template/agent.py)** — Reviewed Formula controller packaged as formula_driver.py: loads frozen plans/mechanics and implements perception, line/control planning, traffic, energy, tyres, pits, and recovery.
- **[racing/assets/build_tracks.py](racing/assets/build_tracks.py)** — Offline track asset transformation: resamples public circuit geometry into the reviewed plan structure and adapts speed envelopes using inferred acceleration/braking limits.
- **[sim/run_sim.py](sim/run_sim.py)** — Standalone batch runner for both kit optimizers across bundled maps; writes approximate racing profiles, FPS route/visibility results, and an aggregate summary.
- **[racing/sim/collect_racing.py](racing/sim/collect_racing.py)** — Historical public-data calibration collector: derives per-track qualifying references and observed ERS drain from local own-match logs and public exports.
- **[sim/dry_reflection.py](sim/dry_reflection.py)** — Standalone pre-round inspection script: builds both games' evidence, requests model proposals, prints changes, and writes a temporary result without selecting or uploading drafts.
- **[coach/web/app.js](coach/web/app.js)** — Dashboard browser controller: polls board/reasoning/context APIs, renders live telemetry and model traces, manages chat, and sends user session/upload/provider requests.
- **[coach/web/awareness-results.js](coach/web/awareness-results.js)** — Escaped dashboard presentation of per-game hypotheses, measured outcomes, spatial evidence, validation verdicts, engine diagnostics, and stated evidence limits.
- **[coach/web/ml-results.js](coach/web/ml-results.js)** — Dashboard presentation of local ML reports, training progress, known/held-out navigation tests, whole-map diagnostics, and separate synthetic aim results.
- **[coach/web/queue-results.js](coach/web/queue-results.js)** — Dashboard presentation of execution order, current plan/jobs, retry estimates, selected release deadlines, and continuing research status.
- **[coach/web/submission-files.js](coach/web/submission-files.js)** — Dashboard presentation of exact selected/frozen/following-round submission archives and member links, validating local download URL shapes.
- **[coach/web/index.html](coach/web/index.html)** — Dashboard page structure and controls for round activity, model provider, improvement queue, submissions, game telemetry, reasoning feed, and chat.
- **[coach/web/app.css](coach/web/app.css)** — Dashboard layout, colour/theme, typography, responsive behaviour, controls, status indicators, and panel styling.
- **[fps/agx-fps-kit/agent/agent.py](fps/agx-fps-kit/agent/agent.py)** — Standalone public-kit starter FPS policy with public route hints, persistent escape, purchases, visible-part combat, and bomb objectives; distinct from the selected runtime policy.
- **[fps/agx-fps-kit/calibrate/fit.py](fps/agx-fps-kit/calibrate/fit.py)** — Own-seat JSONL motion-envelope fitter loaded by coach.training; estimates effective FPS movement speed while retaining missing/unidentified parameters as unknown.
- **[fps/agx-fps-kit/sim/optimize.py](fps/agx-fps-kit/sim/optimize.py)** — Approximate two-dimensional floor-grid route and cover-visibility optimizer loaded by coach.sim; supplies route/position diagnostics without shooting or full-game outcomes.
- **[fps/agx-fps-kit/tools/read_map.py](fps/agx-fps-kit/tools/read_map.py)** — Standalone safe decoder for the kit's numeric NPZ map structure and typed pools, reconstructing JSON-equivalent public fields without pickle.
- **[fps/agx-fps-kit/tools/pack.py](fps/agx-fps-kit/tools/pack.py)** — Standalone kit submission packer: admits Python/root design JSON/numeric NPZ only, validates source/tensor/archive limits, and writes reproducible ZIP entries.
- **[racing/agx-racing-kit/agent/agent.py](racing/agx-racing-kit/agent/agent.py)** — Standalone public-kit starter racing driver using preview-based speed planning, traffic offsets, steering/throttle/brake feedback, energy, and pit choices.
- **[racing/agx-racing-kit/calibrate/fit.py](racing/agx-racing-kit/calibrate/fit.py)** — Own-seat JSONL envelope fitter loaded by coach.training; estimates observed speed, lateral demand from g_lat, braking, acceleration, and ERS drain with seat/phase checks.
- **[racing/agx-racing-kit/calibrate/fit_wet.py](racing/agx-racing-kit/calibrate/fit_wet.py)** — Standalone wet-condition fitter: groups observed corner-demand envelopes by track/compound/wetness and permits interpolation only inside supported coverage.
- **[racing/agx-racing-kit/sim/optimize.py](racing/agx-racing-kit/sim/optimize.py)** — Public-geometry particle approximation loaded by coach.sim and racing_profiles: searches lateral lines and acceleration/braking-limited speed profiles, reporting estimated time/energy.
- **[racing/agx-racing-kit/tools/read_map.py](racing/agx-racing-kit/tools/read_map.py)** — Safe numeric NPZ public-map decoder used by coach.racing_assets to recover geometry, units, and coordinate fields without pickle.
- **[racing/agx-racing-kit/tools/pack.py](racing/agx-racing-kit/tools/pack.py)** — Standalone racing kit packer validating permitted source/design/numeric weights, tensor and file size limits, and reproducible submission ZIP layout.

## Keeping this reference current

When code changes, update the affected logic descriptions and regenerate definition-line references from the current AST. Include new private/nested functions, remove deleted definitions, and recheck the stated inventory count. Re-exports and source-string templates should remain attributed to their defining module or generating function.
