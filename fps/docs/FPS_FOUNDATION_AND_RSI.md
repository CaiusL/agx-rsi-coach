# FPS foundation and tactical RSI

## Baseline and status

The current development and rollback foundation is Trial 86, CT Ramp Rejoin. Its AGX version is `24f8af81-fe43-4c93-822c-f4fd07639b3b`, its ZIP SHA-256 is `64544c3d98ace29b78e1aa1e89d2445268886abbffe985efaf44b8416307c35c`, and its qualification SHA-256 is `1cf9426341e98720a07e3181ede122f32945d04f4fc2cef5cb6a9c1487fb694e`. The official admission and activation receipt, exact ZIP and runtime pin agree. Publication is paused. Both development candidates are local.

The dashboard displays the last exact package identified by a verified own-seat export, the latest confirmed activation, the operator-approved protected runtime and the selected research candidate. The activation receipt cannot establish which package played a match. Use the verified export's match ID, seat, AGX version ID and bundle SHA-256. Tactical selection waits for evidence bound to its protected runtime. The first verified Trial 86 result was a 13–10 Dust2 win on 28 November 2026. Its 38,766 own-seat callbacks and public replay were recorded while publication was paused.

Trial 85 generated the original ablation and Schema 3 and 4 prototypes. Their candidates, evaluators and qualification evidence are archived under `state/fps-architecture/archive/`. Those reports remain historical.

## Architecture

```mermaid
flowchart TD
    E["Official results and verified own-seat export"] --> R["RSI research<br/>Match review, hypothesis, and bounded experiment"]
    E --> P["Publication policy<br/>Current evidence, schedule, and quota"]
    R --> T["Tactical schema<br/>Per-map sites, CT timers, and departure delays"]
    O["Operator-approved and activated foundation"] --> F["Protected gameplay ZIP members<br/>Aim, fire, routes, recovery, peeks, objectives, API budgets"]
    F --> T
    T --> V["Exact ZIP checks, fixed preservation, and paired tactical trial"]
    V --> P
    P --> A["AGX admission and activation"]
    A --> E
    R --> M["Manual foundation review with a replay and qualification test"]
    M --> O
```

### Navigation ML dependencies

| Surface | Active path after this change |
| --- | --- |
| Trial 85 `NavML`, `_hybrid_travel`, model/adapter pins and inference counters | Three ML ZIP members and all inference call sites are removed from the two candidates. The deterministic navigation weights and all seven deterministic Python support files are retained byte-for-byte. |
| Checkpoint and packaging | The deterministic builder consumes the exact admitted ZIP and rejects unrelated input revisions. The strategy-only packager carries the approved ZIP members byte-for-byte. Historical bundles retain their original build path in `coach/bundle.py`. |
| Background learning | Routine refresh trains the Racing adviser. FPS engine, kit and synthetic simulation training require explicit CLI invocation. The compact injury-risk feature capture still preserves measurements before latest-only retention removes older raw traces. |
| Historical research | `fps_engine_learning`, `fps_ml_curriculum`, `fps_ml_navigation`, `fps_ml_traversal`, the hybrid candidate/validation modules, frozen `fps/assets/nav-ml/` files, `state/ml/` checkpoints, simulator code and historical tests remain available. `fps/runtime/agent.py` remains the legacy source for those historical workflows. |
| CLI, dashboard and prompts | `ml-status --archive` reads FPS reports. `ml-engine`, `ml-kit`, and `ml-sim` run one explicitly requested batch. The live dashboard and the FPS planning packets use match and deterministic evaluation evidence. |

### Paired ML comparison

The ablation changed one statement inside the existing hook to return the rule action immediately. It retained the adapter import, initialization, weights, strategy bytes and every other package member. The removal build then eliminated the entire adapter and the three ML members. Source and report manifests under `state/fps-architecture/` bind each arm to its inputs.

| Measurement | Trial 85 ML on | Trial 85 inference off |
| --- | ---: | ---: |
| Standard, varied reset, CT setup and rotation route matrix | 180/180 | 180/180 |
| Full and contract gates | 64/64 and 7/7 | 64/64 and 7/7 |
| Native moving and stationary combat cases | 480/480 | 480/480 with identical measured outcomes |
| Recorded moving-target first fire request | 0.35 s | 0.35 s |
| Revised fixed/ramp/timed obstruction fixture | 3/3 | 3/3 |
| Timed-player crossing after release | 0.75 s | 0.30 s |
| Timed-player goal entry | 5.05 s | 4.60 s |
| Full-seat replay CPU, two retained own seats | 30.91 s and 5.17 s | 25.12 s and 2.18 s |
| Peak subsequent callback CPU across the two replay runs | 19.78 ms | 15.40 ms |
| Empty active actions in the two recorded-seat runs | 0 | 0 |

Median matched route time delta was zero on every map. The largest slowdown in the full route matrix was a held-out Mirage T spawn-to-A route at 24.55 s versus 20.15 s. A separate instrumented replay of that lane measured 24.40 s off and 24.65 s on, so the original slowdown did not reproduce in that diagnostic. Other Mirage T legs also slowed in the route matrix. The strongest prescribed Mirage mid-to-A stair challenge completed in both arms under the approved 32 s limit. On the ML-free archive its four standard and eight held-out repeats completed in 31.40 s and 31.50 s respectively, with a longest dwell of 0.70 s. The timed-player fixture originally required ten commanded blocked callbacks. The inference-off arm recorded eight while clearing the passage sooner, so the revised fixture proves the collider with an independent always-commanding control and requires observed contact, sustained obstruction until release and crossing within one second after release. The raw verdict and both revised reruns are retained.

Each candidate also passed pressured spawn egress on both teams and all maps, 20 pre-plant rotation cases, ten fixed-collider retakes, six Dust2 retake repeats, and two full-seat CPU replays. The local cap checks use 50 ms per subsequent callback and 64 seconds per seat. The public geometry and short tactical rollouts cannot establish hosted win rate.

## Tactical schema

Schema 3 remains readable while its runtime is pinned. The Schema 4 migration carries the same profiles forward and adds the marker `tactical_schema: 4`. Each missing departure field resolves to zero. The harness enables the added fields only once the matching Schema 4 foundation is activated and pinned.

| Profile field | Allowed values | Runtime behavior |
| --- | --- | --- |
| `default_site` | `A`, `B` | T opening site assignment. Objective and role overrides remain operative. |
| `expect_site` | `A`, `B` | CT opening site assignment. The protected runtime selects its qualified setup for that site. |
| `ct_rotate_quiet_seconds` | Integers 8–35. Default 18 | Covered, quiet pre-plant hold window. The local-contact and route guards still apply. |
| `ct_rotate_support_seconds` | Integers 3–10. Default 5 | Pre-plant support eligibility window after an observed other-site ally loss. |
| `t_departure_delay_ticks` | 0, 30, 60, 90 | Delays quiet T opening movement by up to 1.5 s from the first live callback at 60 Hz. |
| `ct_departure_delay_ticks` | 0, 30, 60, 90 | Applies the same timing to CT openings. The timer resets each round. |

Visible contact, sound, damage, blindness and urgent public bomb state cancel a departure delay. Existing objective and combat logic remains in the protected callback. The paired evaluator captures actual move requests, arrival and plant/defuse completion on identical resets. A 60-tick change shifted the first move request in all 60 paired opening cases across the 20 L1 and L2 jobs. Sealed sites and the matching same-side delay are the current coordinated pairs. The individual constituents are compared against the same incumbent during routine L2 validation. Extra route variants, alternate holds, role assignment, utility and economy belong to later foundation work with their own observations and fixtures.

## Match review and publication

| Earlier behavior | Current behavior |
| --- | --- |
| A win paused tactical generation until a loss. | Review verifies completed wins, draws and losses against the exact played plan. Repeated own-seat weakness can open research after any of those outcomes. |
| The result was an implicit cue to try another scalar. | A cited signal must occur in at least two verified same-side rounds. Stable rounds can result in `no_change`. A single reviewed match supplies one evaluated treatment. |
| Local acceptance could serve as selection. | Functional and preservation failures block advancement. Tactical compatibility and performance remain separate. After a win, draw, or strong individual loss, publication requires another official match on the same played ZIP and map with the same signal, plus a measured paired benefit. |
| One effective scalar on one map. | L1 remains the default. L2 allows one same-side site and departure pair on one map with explicit coordination and constituent evaluation. L3 records the component, observed failure and proposed verification for manual review. |

The evidence review starts with the official outcome, joins healthy own-seat observations, then uses attributed public kills, damage and event timing where available. A route hypothesis needs observed damage during the opening before arrival or the first fire or objective request. A CT timer needs a recorded trigger and a lost opposite-site plant with no defuse request. Death circumstances, first contact, participation, coverage and objective actions inform the hypothesis. Fewer deaths alone confer no contribution credit. A historical retained Borgo win included two CT opening exposure rounds, 7 and 10, which demonstrates why win and investigation eligibility differ. Those rounds do not authorize a new tactic on Trial 85 or its successors because the recorded package differs.

Each trial stores match, version and replay identity, cited same-side rounds, incumbent and candidate plan identities, hypothesis, expected improvement, falsifier, local validation and selection outcome. Later official outcomes attach to the evaluated bundle by verified version and source hash. Previously rejected effective plans stay excluded. Previously qualified but unplayed plans can be reconsidered with corroboration. A return to a prior incumbent also needs corroborating evidence.

Functional gates cover archive identity, legal finite action, runtime health, public map identity, schema and callback budgets. Preservation gates replay fixed gameplay with hashes for runtime, assets, evaluator and fixtures. Tactical tests use the actual changed settings. A policy that changes the intended command with uncertain match benefit can be recorded as a local experiment. Published results are retained as official observations.

## Trial 86 artifacts and rollout

The two candidate directories under `state/fps-architecture/trial-86/` are `ml-free` for Schema 3 and `tactical` for Schema 4. Each contains `candidate.zip`, `manifest.json`, `qualification.json`, `SHA256SUMS` and package-bound replay evidence. The Trial 86-derived source removes navigation inference and retains the CT ramp rejoin helper, deterministic navigation asset and support modules. The Molo CT rotation approach to the standard B hold brakes before entering the hold radius. The original rotation latency observations and superseded candidate archives remain available in the review dossier.

1. From the Comp root, review each manifest and run `python -m coach.fps_foundation state/fps-architecture/trial-86/tactical --mode qualify`. Verify `SHA256SUMS` in the artifact directory. Repeat the command with `ml-free` for the Schema 3 control. Qualification uses local retained inputs and does not make AGX requests.
2. Leave publication paused until the operator authorizes a specific ZIP, destination account and future AGX round. Inspect queued requests, prior submission receipts, daily per-key attempt counts and any configured cap and the two-match cadence. Resuming publication invalidates old queue entries and preflight cache entries. A new scheduled release uses a fresh round and validation. Keep uncertain submissions bound to their original account, bytes and idempotency keys while reconciling them.
3. After operator-approved submission and activation, save the real AGX receipt beside the selected candidate with its exact ZIP and qualification hashes. Confirm the returned agent, submission and AGX version IDs. Run `python -m coach pin-fps-plan state/fps-architecture/trial-86/tactical` only when the operator authorizes the protected runtime change. Verify the resulting pin and await a verified own-seat export from the activated version before selecting hosted tactical changes.
4. Obtain separate operator authorization for rollback. Use the retained Trial 86 ZIP from `state/fps-policy-trials/86-ct-ramp-rejoin/qualified.zip`, SHA-256 `64544c3d98ace29b78e1aa1e89d2445268886abbffe985efaf44b8416307c35c`. Preserve the original 33-file qualification dossier and archive a fresh rollback activation receipt. Verify the receipt before any separately authorized local pin change. Await verified played evidence from the rollback activation. Trial 85 is a historical comparison.

## Operational verification and regression

The coach continues polling official FPS and Racing results, verified own-seat exports and public replays while publication is paused. The research worker has read-only AGX access. The publisher checks the persisted pause and the request's publication generation before each protected transport attempt. A protected request already sent before the pause can still finish at AGX, so reconcile its receipt before retrying. The dashboard and coach need one local reload for this code update.

Run `python -m pytest -q -ra` and `node --test tests/*.cjs`. Regression tests use temporary harness state, an explicit historical Trial 66 pin fixture and mocked transport. A test guard blocks writes to production state and the live pin. The `fps_archive` tests use private retained packages, replay exports, maps, collision meshes or the optional FPS simulator and skip with the missing prerequisite when absent. The retained Parkland publication fixture and v95 Racing archive recovery data are private integration inputs. Testing with and without these fixtures is captured in the Trial 86 dossier.

The dossier contains local qualification scripts and logs for the retained route, combat, CT ramp, plant, defuse, obstruction, callback budget and tactical evaluations. Both candidate archives also passed the complete Trial 86 own-seat replay as a fresh holdout. Default-equivalence compares both schemas under the same deterministic geometry clocks. Separate qualification measures CPU and completion with the native clocks. Local output establishes replay behavior and runtime headroom. Official results are required for hosted performance claims.

The parallel native stress run recorded three Schema 4 callbacks above 50 ms in the spawn, rotation and ramp fixtures. Their serial repeat reports passed the original callback limits. The fresh official-input replay peaked at 17.916 ms for Schema 3 and 19.556 ms for Schema 4. The original timing outliers are retained in the verification dossier.
