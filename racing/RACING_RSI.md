# Racing RSI refinement

## Pre-change audit

The audit started from working tree `4b8794f`, including local edits. `python3 -m unittest discover -s racing/tests -t . -q` ran 279 tests successfully. Shared tests ran 289 with 2 failures and 66 errors, including an FPS plan-reference error that existing concurrent workspace edits subsequently addressed. Baseline logs were captured before RSI changes.

| Area | Existing capability and bottleneck |
| --- | --- |
| `racing/runtime/agent.py`, `racing/assets/` | The dispatcher binds one driver to published circuit assets, applies per-circuit books, and owns emergency fallback. The template and played snapshots already contain steering, braking, traffic, pit, tyre, and energy behavior. |
| `racing/coach/racing_match_data.py`, `racing_reference.py`, `coach/series.py` | Replay analysis retains official classification, weather, qualifying, pit and incident evidence, sampled pace, and AGX version-to-ZIP attribution. The best reliability snapshot and winning replay are retained per coarse context. They lack a challenger promotion decision against a declared parent. |
| `coach/loop.py` `manual_improve`, `racing_cycle.py` `development_parent` | Continuous research previously measured a full-distance baseline before planning, prioritized certain incident and winner-ghost lanes, and could hold research for replay reproduction or exhausted ghost work. |
| `racing_driver.py` `propose`, `racing_mac.py` `assess` and `release_issue` | Whole-method and scoped patch generation exist. The ordinary Mac release path requires one changed unit and mixes package checks with closed-loop trajectory, field, incident, and full-distance verdicts. |
| `coach/validate.py`, `coach/validation_policy.py`, `racing_evaluation.py` | There are package smoke tests and fixed-input replay checks. Historical experimental admission can soften some checks. Local dynamics validation measures short holdouts but does not establish candidate ranking accuracy. |
| `coach/improvement_plan.py`, `coach/continuous.py`, `state/` | Plans retain bounded jobs, retry feedback, and evidence keys. Evidence-linked deferral and worker isolation already exist. Candidate snapshots, published release receipts, and experimental records live in separate ledgers. |
| `racing/agx_racing_gpusim/`, `racing_coverage.py` | The Mac CPU/reference environment supports deterministic full-distance cases across three circuits and six weather profiles. Its output is approximate and venue/metric calibration is incomplete. |
| `coach/loop.py`, `coach/sessions.py`, `coach/release.py` | The existing timed publisher owns selection freeze, distinct completed-game cadence, shared UTC quota, and exact package transfer. Manual and dummy-account Test uploads have separate entry points. |
| `coach/hybrid_ml.py`, `racing_dynamics.py`, `coach/web/` | Racing setup GP and learned rollouts are historical optional tools. Research and submission views already expose local replay, evaluation, and publication status. |

The full-suite baseline taken from the concurrently edited checkout ran 1,153 tests with four failures and two errors. The direct Racing baseline above remained green. Local results describe the working tree at each run. The initial and final shared runs included other in-progress FPS edits.

## Workflow by phase

| Phase | Before | Current evidence-driven path |
| --- | --- | --- |
| 1. Evaluation and protection | A Mac CPU result, traffic verdict and sometimes a clean 18-case matrix were admission requirements for a one-change draft. | The harness reconstructs the proposed edit from its exact archived parent, compares protected ZIP members, checks package limits and runs all-context compatibility and available own-seat replay. New strategy experiments can coordinate methods and parameters. Closed-loop measurements retain independent authority and warnings. |
| 2. Official feedback | Official summaries, own-seat identity, reference winners and exact archives were available through separate modules. | Each retained official result gets a played ZIP/version binding when available. The record carries condition, finish, reliability, qualifying, race, field, pit, incident and energy evidence. Diagnosis uses recent official outcomes, the retained AGX winner catalog and same-match benchmarks. |
| 3. Cumulative research | Plans and failed tests were retained while the selected draft, published build and local evaluation baseline served different implicit roles. | The official champion, immutable challenger selection, active package and played package have distinct identities. A promoted ZIP becomes the next edit parent. The shared plan manager keeps attempts and repairs. Related successful and failed experiments inform revisions. |
| 4. Visibility and simplification | Active Racing prompts and preparation could depend on GP training or learned rollout availability. The UI focused on the current draft and separate simulator status. | Racing research runs with the reference simulator, official records and source validation. Historical GP models and learned dynamics remain available for offline reproduction. The Racing dashboard shows lineage, official history, validation outcomes, pending evaluation, policy and rollback. |

A regular cycle starts from an attributed provisional or confirmed champion. The model diagnoses an actionable priority, then proposes a coherent mechanism, scope and falsifier. The worker can repair a failed implementation or revise an exhausted plan up to three times for the same evidence basis. An operator reopen or changed evidence supplies a new basis. Static and replay checks establish functional validity. The paired local evaluation records predictions and the available confidence. Selection preserves a ready challenger against same-result churn and retains unselected trials in memory. The existing scheduler enforces its freeze and uses the same exact ZIP for AGX admission. Official ingestion resolves the played version independently of what is currently selected or published.

## Validation authority and permissions

| Layer or evidence | Authority | Behavior |
| --- | --- | --- |
| Foundation, deployment and evaluator | Mandatory | Ordinary experiments preserve dispatcher, circuit binding, vehicle-state parsing, action assembly, fallback, loaders, raw geometry, telemetry, evaluation code and packaged auxiliary assets. The harness reconstructs authorized edits and compares ZIP contents. |
| Methods and setup | Allowed within proposed scope | Existing strategy methods support coordinated changes and alternative algorithms. Legal parameter bands apply. Circuit overrides, weather overrides and combined overrides share one driver. The harness adds scope guards and owns weather transitions from observed track wetness. |
| Car design | Mandatory envelope | Sealed design settings are selected before the run. Changes use existing setup fields and permitted bands. Decisions later in a race use observed legal inputs. |
| Compatibility | Mandatory | The exact ZIP passes source and numeric package limits, binding, legal finite actions, dry compound coverage at the final legal pit opportunity and isolation on grid observations. Available verified own-seat replay checks compatibility, including caught runtime faults. A configured callback budget also applies to the smoke fixtures. |
| Launch-only methods | Scope-dependent | A trusted guard limits effects to the first 15 seconds of the race phase. The affected circuit/weather receives a short paired rollout and applicable verified traffic checks when traces exist. Other contexts still receive compatibility checks. |
| Circuit and weather changes | Scope-dependent | Highland wet braking receives Highland/wet performance evaluation. A Parkland line-control algorithm receives Parkland's six profiles. Shared steering and operator integration use the broad matrix. The existing standalone 18-case matrix remains available. |
| Simulated completion, time, traffic and incidents | Conditional | Reports retain the paired measurements, calibration context and adverse cases. An evaluator mismatch, missing holdout or unknown ranking accuracy leaves the competitive conclusion open. A confirmed invalid action is a functional failure. |
| Fixed-input control deltas and projected rank | Advisory | Recorded-input replay reveals actual control differences and compatibility. Simulated field ordering and hypothetical gains are labelled as predictions. |
| Exact played official results | Promotion evidence | Promotion requires the current lineage, valid release and repeated comparable races. The initial rule uses at least two distinct official races per package and context. A pace promotion requires separated winner-normalized time ranges by at least 0.5 percentage points with incident evidence. Reliability and qualifying can supply independent evidence. |

Parkland P9 is retained as an evaluator-mismatch regression case. The official package completed four laps while its simulated baseline completed two. The adverse simulator result remains visible without changing the recorded official completion. Calibration records use independent match IDs, the exact versioned evaluator, matching circuit/weather and a compatible sealed design. Agreement is tracked separately for completion, incidents and damage, with timing errors where measured. Ranking stays unknown when only baseline reproduction is available.

Default submission mode is `balanced`. It holds a completion shortfall for operator review when the matching evaluator has demonstrated completion agreement. The operator can explore candidates, retain the champion, reserve the remaining daily allowance or hold other adverse trials for review. Automation still requires two distinct completed games, uses the existing selection freeze and schedule, and counts attempts per API key per UTC day. The upload reserve applies only when the operator configures a positive daily cap. Manual competition and dummy-account Test uploads use their existing entry points. Local commands stage artifacts and leave submission to the existing publisher.

```text
python -m coach racing-rsi status
python -m coach racing-rsi policy balanced --minimum-remaining-uploads 2 --hold-adverse
python -m coach racing-rsi calibrate MEASUREMENT.json
python -m coach racing-rsi rollback [CHAMPION_ZIP_SHA256]
python -m coach racing-rsi integrate EXPERIMENT_ID EXPERIMENT_ID
python -m coach racing-rsi foundation-repair SNAPSHOT.json --defect-evidence 'Confirmed defect and reproducing evidence'
```

Run state-changing commands with the coach publisher stopped so the same state has a single writer. An existing frozen round keeps its selection. Combined experiments must be independently confirmed, share the selected parent and touch disjoint methods and parameter slots. Broad regression measurements run before staging the combined challenger. A foundation repair uses an explicit reviewed driver snapshot and records its defect evidence. Trusted repository assets can be repaired on that pathway when the resulting bundle passes the full functional and performance matrix. Calibration input supplies `match_id`, `evaluator`, `simulated_bundle_sha256`, `matching_conditions`, `simulated_completion` and a `provenance` description of the verified comparison. Incident, damage and like-for-like timing observations may accompany them.

## Implementation inventory

| Files | Functions and responsibilities |
| --- | --- |
| `racing/coach/racing_experiment.py` | `official_record`, `observe`, `backfill`, `comparison` retain attribution and decide verdicts. `improve`, `select`, `holding` and `memory` drive the shared research plan. `publication_issue`, `published`, `stage_rollback`, `stage_integration`, `stage_foundation_repair`, `record_calibration` and `view` cover deployment state, operator work, calibration and dashboard data. |
| `racing/coach/racing_strategy.py`, `racing/runtime/condition_policy.py` | `apply`, `package_changes` and `integrate` construct and verify source deltas. The trusted adapter applies observed weather and launch scope to the existing driver. |
| `racing/coach/racing_validation.py`, `gate_racing.py`, `replay_racing.py` | `functional`, `package_integrity`, `performance`, `traffic`, `confidence`, `interpret`, `experiment_checks` and `action_error` preserve compatibility and measure scoped performance. |
| `racing/coach/racing_coverage.py`, `racing_distance_runner.py`, `racing_pit_trial.py` | `measure` accepts a subset of scenarios. The runner adds a short launch window using the same reference physics and rules. The Parkland pit source pin uses a representation verified across CI Python versions. |
| `racing/coach/racing_match_data.py`, `racing_reference.py`, `racing_retained.py`, `racing_traffic_release.py` | Replay summaries add observed wetness endpoints. Recovered source is checked against the archived driver modules. New experiments use their own exact-archive proof at release. Existing operator traffic and replay paths remain available. |
| `coach/continuous.py`, `coach/improvement_plan.py` | Worker inputs, result context, selective merge, plan jobs and cutoff handling reuse the current process model. |
| `coach/loop.py`, `coach/release.py`, `coach/series.py`, `coach/__main__.py` | Route generation, preflight, immutable staging, remote receipt verification, active/version bookkeeping and operator commands through existing entry points. |
| `coach/hybrid_ml.py`, `coach/ui.py`, `coach/web/app.js`, `coach/web/index.html` | Retire active Racing setup ML and show research state. |
| `racing/tests/test_racing_competitive_rsi.py` | Controlled lifecycle, exact fake admission/activation ZIP identity, protection, scope, confidence, Parkland P9, cumulative source and rollback regressions. |

## Controlled lifecycle and retained evidence

Run `python -m unittest racing.tests.test_racing_competitive_rsi -v`. The fixture supplies two Crossover/dry results for the parent. A stubbed model authors a coordinated launch edit to `Driver.lane` and `Driver.tracking_error`. The normal improve entry point builds the archive, runs the functional fixtures, verifies a recorded-input fixture and evaluates one paired Crossover/dry launch case. The selected ZIP passes preflight and a fake AGX server confirms its admission and activation.

A result whose claimed version has the wrong ZIP hash remains unattributed. The first comparable attributed challenger result produces an inconclusive verdict. A second comparable result promotes it under the promotion rule. A follow-up source change retains both promoted methods. Rollback stages the earlier exact champion while preserving the already frozen selection. These are controlled fixture outcomes. A read-only check of the local retained logs imported 107 official summaries, matched 101 to an archived ZIP and bootstrapped a provisional champion in memory. That check made no changes to the live state.

## Verification

- Local CI commands passed on Python 3.11 and 3.13. Each pytest run passed 1,184 tests and 283 subtests. The bundle self-check passed on both versions for Racing and FPS.
- The final focused lifecycle, pit probe, exact submission files and replay-ingestion checks passed. The dashboard retained-status test and JavaScript syntax check passed.
- The CI test command now collects both unittest and pytest tests. The cross-version Parkland pit probe retains its reviewed source boundary.
- The GitHub-hosted Linux workflow was not dispatched. Existing local reference-simulator runs can emit resource warnings from retained engine files.

## Remaining limits

- Field simulations depend on suitable retained own-seat and public traces. Traffic results replay recorded opponents and leave opponent responses, rank and causal effects uncertain.
- Historical analysis predating wetness endpoints may support only coarse weather matching. Missing official lap, grid, incident or sector measurements stay missing. Replay control-line intervals and matched sectors retain their sampled provenance.
- Promotion is deliberately conservative for sparse contexts. A shared change can start with one well-supported context. Additional contexts remain independently observable and can reveal tradeoffs.
- Sealed-car tuning follows current supported design fields. The runtime does not change sealed hardware or fit unmeasured conditions during a race.
- The full-distance matrix still takes significant CPU time for shared changes. Per-scenario caching and short launch-window evaluations reduce repeated work.
- The local execution-budget fixture needs a verified timing threshold for the applicable deployment. AGX admission remains the server-side authority for its runtime limits.
- The exact effects of the new workflow on competitive results remain unverified. The strongest change is diagnostic freedom inside a protected package, paired with stricter evidence for competitive promotion.

## Final architecture and readiness audit

This section records the follow-up audit. The earlier sections describe the first refinement and its test run. The current code and the checks below govern the readiness assessment.

**Disposition.** The evidence-driven path is suitable for controlled competition exploration from the retained champion. Keep the distinction between successful local verification and an emerging official performance record. During this audit the local session was stopped. It was left in that state.

| Finding confirmed in the first refinement | Targeted correction and verification |
| --- | --- |
| The planner and implementation schema could only name existing Driver methods and parameters. Bundling could carry helpers, but ordinary research could only inherit them. | Plans can declare fresh `rsi_` helpers and strategy modules. Authored extensions use plain functions and have no authored imports or top-level executable statements. The packager binds declared modules, verifies their packaged source, and preserves inherited modules, the dispatcher, raw assets and evaluator. Coordinated setup plus multi-method edits, nonlinear braking, and a new packaged acceleration module pass the normal functional and exact-package gates. |
| A shared replacement of an already specialized method could remove its promoted branches. | The shared authoring view supplies the fallback. Application retains the trusted scoped branches and replaces that fallback. The weather precedence fixture verifies combined circuit/weather, weather-only, circuit and missing-observation behavior. |
| A first good comparison appeared wholly inconclusive, terminal outcomes stopped receiving updates, and a late parent observation could not promote an otherwise supported challenger. | Limited positive evidence is provisional. Promotion checks independent separated outcomes and material gain inside comparable groups. Fresh candidate or parent results can update the disposition. A stale branch retains official support without replacing the current champion. Automatic rollback stages a retained parent after repeated comparable regression. Older challengers cannot undo the rollback. |
| Whole-course evaluation could keep the worker occupied even when the current scope was already measured. Some rejected or interrupted plans bypassed the Racing plan budget. | Scope measurements run the observed scenario first. A default 240-second optional simulation budget includes slot wait and field reconstruction. Missing cases remain visible and nonblocking unless a functional failure is confirmed. The scheduler counts invalid and repeated diagnoses, keeps one targeted repair, and checkpoints the authored artifact for a resumed evaluation. The modern plan no longer inherits the legacy pit-witness hold. |
| A new eligible window could replace a challenger before its circuit and weather recurred. The live upload quota check was separate from the ledger increment. | Balanced mode retains a pending active challenger for up to six distinct completed games by default. Research continues in the background. The actual bundle request records an attempt under the shared UTC ledger lock and enforces any configured positive cap. Existing manual, Test and scheduled entry points retain their roles and the selection freeze. |
| Research history did not expose enough denominators to assess whether the harness was learning or merely generating code. Retained official logs were imported once. | The existing ledger now records diagnosis outcomes, measured validation cost, distinct observed eligible windows, attributed trials, exact publication receipts, promotions and rollbacks. The dashboard shows denominators and reasons. Changed retained summaries are imported incrementally, including late arrivals. |

### Evidence and publication policy

- The default requires two distinct races with usable observations on each side and a separated time effect of 0.5 percentage points for pace promotion. A wholly shared edit additionally requires support in two distinct circuit/weather contexts. These are configurable. Completion decisions use completed-distance outcomes, including repeat non-finishes, and preserve uncertainty when the observations conflict.
- Comparisons use circuit, observed weather and its endpoints, rules version, winner distance, field size, observed traffic-exposure band and grid band. Unknown traffic and grid observations stay explicit. Opponent strength, effects of interactions and unmeasured conditions remain potential confounders. An elapsed time from a retirement cannot establish race pace.
- The release path checks source, archived parent, validator proof, selected ZIP digest, and the activation receipt's version, agent and ZIP. The modern path bypasses the legacy all-distance, traffic and ghost promotion gates. Recorded-input controls, field, sector, short rollout and full-distance predictions remain diagnostic. Confirmed functional faults still block. The balanced policy can defer calibrated completion risks or hold other adverse trials when configured.
- Official improvement can outweigh a simulated regression. The comparison and dashboard record the disagreement. Parkland P9 remains historical evidence about the evaluator. Its four official laps and two simulated laps do not establish a functional failure of the played package.
- A shared driver retains specialized methods and parameter overlays. Weather selection uses observed wetness and phase only. Sealed car configuration remains a pre-run change. Existing authored module bytes remain part of the protected ancestor and can be extended through a fresh scoped helper or module.
- The heuristic duplicate check uses a normalized mechanism, scope and named levers. Artifacts also deduplicate against the same parent by normalized strategy and source. Equivalent ideas paraphrased beyond that comparison may still require review or model memory.
- The current functional test is a package, smoke and available own-seat replay check. Controlled validation provides evidence of intended behavior within these inputs. It does not establish an isolated counterfactual against real opponents.

### ML inventory

| Component | Active authority and resource use |
| --- | --- |
| Runtime NumPy and frozen numeric track data | Essential. They support the existing numerical driving code and package compatibility. |
| Gaussian-process setup adviser and periodic training | Retired from active Racing authorship and scheduling. Historical files and offline helpers remain available. |
| Learned local dynamics | Experimental diagnostic retained for legacy/offline analysis. Modern Racing uses the reference simulator, and modern candidate authoring and release do not require the adviser or a trained model. |
| Model condition ranking and dashboard ML badges | Neither trained model output nor calibration is required to authorize a functionally valid ordinary candidate. The dashboard exposes simulator confidence, official comparisons and explicit holds. |

### Verification evidence

- The final local matrix passed on Python 3.11 and 3.13 with 1,196 tests and 283 subtests on each version. Racing and FPS bundle self-checks passed on both versions. JavaScript syntax and the retained-status and readiness dashboard assertions passed.
- The extended controlled fixture ran braking → acceleration → traffic from three successive champions. The final snapshot retained the earlier method bodies, combined Highland/wet parameters and the packaged helper module. The stale original-parent branch received official support without replacing it. Separate tests cover late parent evidence, rollback protection, conflicting and incomparable results, both directions of simulator disagreement, evidence-budget recovery, optional ML failure and atomic quota refusal before a bundle request.
- The original exact-ZIP fixture still uses an in-process fake AGX service. The first supporting race now records provisional support, and the second comparable supporting race promotes the fixture. Fixture results are not newly observed AGX competitive outcomes.
- A read-only retained-history audit saw 108 official result records and attributed 102 to archived packages. It found measurements in 13 circuit/weather groups. A separate offline build from the retained local champion passed 42 compatibility checks. These checks produced no new admission or competition result.
- The GitHub connector returned no PR-triggered workflow run for the workspace base commit. The audit changes were local, so an applicable hosted workflow was unavailable for verification. No workflow was dispatched and no live AGX experiment was initiated.

### Operating limits

Traffic encounters and comparable weather do not recur on demand. Balanced mode trades a bounded number of rounds for evidence, and ordinary research can continue throughout. An incomplete optional matrix describes a coverage limit. It is surfaced alongside the official sample sizes and leaves validity and promotion independent. Existing configuration can require more evidence or reserve quota when needed. Independently supported branches can be combined under the existing explicit integration path when they share the selected base. The remaining uncertainty is competitive performance on live AGX after deployment.

## Prompt budget fix

The evidence-driven workflow builds separate diagnosis and implementation requests. Diagnosis combines the latest official race with the current objective, champion identity, editable levers and nearby evidence. Implementation starts with the experiment plan, targeted method signatures, relevant overrides and repair feedback. A shared edit gets the shared fallback of an already specialized method. The existing installer carries forward its condition branches. Legacy setup, distance edits, completion review, and JSON format correction continue to use their stage-specific prompts and pass through the same serialized request guard.

The old guard measured concatenated message text. Four identical diagnosis requests failed locally at 26,953 UTF-8 bytes against a 24,000-byte limit. Their equivalent request body under the old serializer was 29,878 bytes. Official history was the largest section and already included the current match. The separate same-race benchmark repeated detail from that match.

### Recorded input sizes

These measurements replay the failed diagnosis offline with the same archived champion and retained races. The implementation column uses a coordinated steering, braking and longitudinal control plan against that champion. Section bytes include each JSON key and value. Section token counts use the installed Inkling tokenizer on each section independently. Whole-request token counts use the rendered chat template and include message boundaries.

| Section | Failed diagnosis bytes / tokens | Packed diagnosis bytes / tokens | Packed implementation bytes / tokens |
| --- | ---: | ---: | ---: |
| System instructions | 865 / 166 | 1,375 / 299 | 1,340 / 291 |
| Champion | 669 / 317 | 676 / 356 | 676 / 356 |
| Current official race | 5,827 / 2,803 | 1,187 / 601 | 1,187 / 601 |
| Same-race benchmark | 1,806 / 745 | — | — |
| Current race detail | — | 889 / 464 | — |
| Official history | 12,657 / 6,306 | 6,834 / 3,494 | 6,834 / 3,494 |
| Winner reference | 24 / 7 | 780 / 393 | — |
| Winner catalog | 1,508 / 739 | — | — |
| Related experiments | 25 / 7 | — | — |
| Prior local attempts | 1,993 / 555 | 2,058 / 595 | — |
| Historical simulator discrepancy | 160 / 65 | 148 / 63 | 148 / 63 |
| Adverse official evidence | — | 21 / 7 | 462 / 250 |
| Adverse simulation evidence | — | 23 / 7 | 23 / 7 |
| Current objective | — | 24 / 7 | — |
| Objectives | 218 / 79 | 202 / 79 | — |
| Editable methods | 741 / 250 | 700 / 250 | — |
| Shared parameters | 294 / 123 | 275 / 123 | — |
| Condition parameters | 138 / 60 | 128 / 60 | — |
| Retained evidence counts | — | 50 / 20 | — |
| Active plan | — | — | 452 / 180 |
| Selected method index | — | — | 562 / 272 |
| Latest repair | — | — | 20 / 7 |
| Selected condition overrides | — | — | 64 / 26 |
| Selected source | — | — | 5,452 / 2,273 |
| Related source index | — | — | 1,353 / 644 |
| **Whole request** | **29,878 / 12,254** | **16,944 / 6,852** | **20,105 / 8,495** |
| **Requested output reserve** | **3,000 tokens** | **3,000 tokens** | **12,000 tokens** |

The packed diagnosis occupies 70.6% of the default wire budget. The coordinated implementation occupies 83.8%. The replay carries one current record and seven compact historical comparisons. Packing removed the duplicate current-race row and benchmark, reduced four catalog entries to three same-track summaries, and moved the full field, lap, pit and telemetry records to on-demand detail. The current official packet keeps the played seat, archive and version attribution, and supplied source and replay hashes. Archived source and records remain addressable through read-only references for source blocks, official rows and race fields, experiment diagnoses, and simulation cases. Large methods can be edited with exact, uniquely matching source blocks while the normal strategy validator still checks the reconstructed method and final package.

### Configuration and recovery

The running oMLX endpoint reports 1,048,576 model tokens for Inkling and 262,144 for each configured fallback. Its on-disk global sampling setting is 258,048 context tokens. The 24,000-byte cutoff originated in the harness. A local replay accepted the packed diagnosis at exactly 6,852 provider input tokens with 4.06 seconds of prompt evaluation. Inkling requested full pace comparison, historical simulation and Driver source. The final follow-up returned a validated implementation plan at 20,316 bytes and 8,296 input tokens. A separate check temporarily set a 36,000-byte cap and sent the original message text through the new serializer. The provider accepted its 29,579-byte, 12,254-token request and took 7.48 seconds for prompt evaluation. This measures prefill on the primary and supports retaining the lower default for ordinary work. Fallback context values come from the endpoint's model metadata. [oMLX sampling settings](https://github.com/jundot/omlx/blob/main/omlx/settings.py)

The default hard limit stays at 24,000 serialized UTF-8 bytes. `RACING_PROMPT_BYTE_LIMIT` can raise it when `RACING_CONTEXT_TOKENS` specifies the verified context available across the selected model and fallbacks. The token guard accounts for each stage's output allowance and 512 tokens of additional headroom. `RACING_TOKENIZER_PATH` enables local template-based counts for the primary oMLX model. Otherwise, with a configured context window, the guard uses serialized byte length as a conservative estimate of input tokens. The trace records the wire size, the counted or estimated input tokens when available, and the output reservation.

Ordinary packing targets 90%. Optional records are taken whole in relevance order. The harness keeps the protected rules, plan or objective, champion identity, official attribution and adverse evidence in every applicable request. Diagnosis permits two context lookups of up to four references each; ordinary implementation permits four and coordinated implementation permits six. The model can discover source via `index:source:1`, search literal text via `search:source:TERM`, and request exact canonical source ranges via `range:NAME:START-END` (up to 60 lines and 3,000 UTF-8 bytes). Read access includes protected methods and archived helper/dispatcher code without authorizing edits to those methods. Invalid, repeated or oversized lookup requests get at most one corrective opportunity within the stage allowance; unresolved retrieval raises a distinct context blocker without consuming a strategy implementation attempt. A provider context rejection can repack at 75%, 55% and with mandatory context alone, skipping identical requests. When the mandatory packet exceeds the hard limits, the harness reports an operational blocker before transport. JSON correction requires the complete artifact to fit and reports the same blocker on overflow. The Racing research panel shows the blocker until inputs or budget settings change. The strategy experiment and retry counters remain available.

### Prompt budget verification

- The fixture suite exercised long histories, a method too large to fit whole, coordinated changes with a new helper and module, shared edits preserving condition branches, bounded source and evidence lookups, UTF-8 transport accounting, independent token headroom, and preservation of attributed official evidence and the champion archive. It covered provider repacking, explicit mandatory overflow, oversized JSON correction, and retry accounting even when a worker's draft became stale.
- The broad local matrix passed 1,215 tests and 287 subtests on both Python 3.11 and 3.13 after deselecting one known FPS fixture whose pinned preaim bundle hash differs from the current FPS reference. With the fixture included it reproduced the existing hash assertion. Release tests used a temporary upload-control store. The focused scheduler, model and prompt suites, Racing and FPS bundle self-checks, and dashboard checks passed.
- The network verification used the local oMLX endpoint and copied retained race evidence. The Racing session stayed stopped and live uploads remained paused.
