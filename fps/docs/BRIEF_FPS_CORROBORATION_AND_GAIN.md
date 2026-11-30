# Brief: Evaluate FPS `corroborated` and `gain` Publication Gates

## Purpose

Audit whether the FPS Schema 4 publication gates — **`corroborated`** (`repeated`) and local simulator **`gain`** — are necessary, well-calibrated, and structurally fair across all six Schema 4 tactical levers and both allowlisted L2 pairs.

Do not upload to AGX, modify `fps/coach/fps_plan_runtime_lock.json`, or weaken package-integrity, CPU-budget, or functional gate checks while performing this review.

## Background

* **Active pinned runtime:** AGX version `0fc9420b-b4df-4b4d-bf82-ebceb826763d` (`bundle_sha256: 5857e05ad32f814d9a597790eea9ae884d5b3e7b524b43d7da387f08e515c54c`, Schema 4, `agent.py` byte-locked).
* **Observed case:** On match `01de5a2c-33e8-4cd2-b02f-e266f3433827` (`dust2-cs2-v54`, a win on `0fc9420b`), the coach proposed `t_departure_delay_ticks = 30`, passed **68/68** checks (`accepted: true` via experimental admission), and was held as `research_only` (`publication.eligible = false`) with:
  > `NOTE fps_plan_tactics: Local trial retained. Publication needs corroboration and a paired benefit.`
* **Why it was held:**
  * `outcome == "win"` triggered `caution = true`.
  * `corroborated == false` (no prior `0fc9420b` match on `dust2-cs2-v54` logged the same signal).
  * `gain == false` (adding a 30-tick / 0.5 s spawn delay on an unchanged route does not produce a no-opponent speed gain in the local simulator).

## Current Implementation to Audit

Inspect these exact files and functions:

1. **Admission classification & publication eligibility:** `fps/coach/fps_plan_workflow.py` and `coach/loop.py`
   * `classify_admission()` / `assess()`:
     * **Strict mode** requires `ok`, `admissible`, and `gain` for **all** outcomes (including ordinary losses).
     * **Experimental mode** (`validation_policy.experimental('fps')`) allows `experimental_ready` trials when `ok` and `admissible` hold even without `gain` (on ordinary losses, subject to the other release gates).
     * Four explicit admission states: `qualified_improvement`, `experimental_ready`, `research_only`, and `blocked`.
   * `propose()`: sets `caution` on wins, draws, top-frag matches, or team-leading damage + kills. When `caution` is set, publication requires both `corroborated is True` and `gain is True`. Passing trials that are not publication-eligible return `research_retained` (retryable while untried supported levers and epoch budget remain) rather than `no_change`.
   * `publication_policy_issue()` / `publication_issue()` / `coach/loop.py::validate_fps_plan_release()`: enforce the shared publication policy (admissibility plus post-caution corroboration and paired gain) consistently across proposal, preflight, and upload release validation.
   * `release_key()`: hashes `fps_plan_metrics.py`, `fps_plan_lifecycle.py`, and `POLICY_VERSION` alongside the other evaluator sources so preflight caches invalidate on metric or policy changes.
2. **Corroboration (`repeated`):** `fps/coach/fps_plan_workflow.py`
   * `prior_reviews` / `corroboration` / `repeated`: requires at least one *earlier, different* verified match in `state["fps_plan_reviews"]` with the exact same `map_id`, exact same `source_hash`, and all proposed levers present in `signals`.
3. **Local paired `gain` & `admissible`:** `fps/coach/fps_plan_evidence.py` and `fps/coach/fps_plan_metrics.py`
   * `evaluate()` runs paired `standard` + `held_out` rollouts for opening levers and fixed scenario probes for rotation-only levers (no opponents, no combat damage).
   * `admissible()` requires 100% measured coverage with zero lost completions, zero lost defuses, zero rotation-guard failures, and zero material retake regressions (`> 5.0 s` slower, or a sub-1.0 s fuse margin when **both arms complete and the candidate worsens the reference margin**).
   * `gain()` requires `admissible()` plus at least one of:
     * `added_defuses_after_setup` (completed a retake defuse the baseline failed),
     * `median_completed_retake_delta_s <= -1.0`, or
     * `added_completions` / (`median_completed_pair_time_delta_s <= -1.0` with `len(improved_pairs) > len(worse_pairs)`) and `median_completed_retake_delta_s <= 0`.

## Lever Measurability Matrix (All 6 Schema 4 Levers + L2 Pairs)

| Lever or L2 pair | Evaluator measurement | Can pass `admissible()`? | Can earn `gain` and pass post-caution benefit? |
|---|---|---|---|
| `default_site` | T plant/support completion and arrival time (`standard` + `held_out`) | Yes | **Yes.** Added completion or sufficient opening-time improvement (a route property, not safer entry against opponents). |
| `expect_site` | CT setup, subsequent A/B retakes, rotation probes | Yes | **Yes.** Added defuses or sufficient retake / qualified opening improvement. |
| `ct_rotate_quiet_seconds` | Rotation decisions, guards, and three fixed objective retake/defuse scenarios | Yes | **Yes in principle.** Added defuse or aggregate median retake improvement; a gain in only the relevant quiet scenario can be diluted in the median across unchanged control scenarios. |
| `ct_rotate_support_seconds` | Support-window decisions, guards, and four fixed objective scenarios | Yes | **Yes in principle.** Can add or lose defuses (lost defuses remain blocking). |
| `t_departure_delay_ticks` | Departure timing and T plant/support completion | Yes | Increasing a delay on an unchanged route normally yields no speed gain; **reducing an existing delay can earn speed gain.** Opponent-exposure benefit remains unmeasured. |
| `ct_departure_delay_ticks` | Departure, CT setup, and follow-up retakes | Yes | Similar limitation: delay reductions or controller-state effects may change objective results, while opponent-exposure benefit remains unmeasured. |
| `default_site` + `t_departure_delay_ticks` (L2) | Joint T route/timing result plus constituent evaluations | Yes | **Yes**, but the site change can account for the entire gain without proving the delay helped. |
| `expect_site` + `ct_departure_delay_ticks` (L2) | Joint CT setup/retake result plus constituent evaluations | Yes | **Yes**, with the same constituent attribution limitation. |

## Open Design Questions for Future Iteration

1. **Rotation aggregation:** Should rotation-only levers evaluate `gain` over triggered/relevant scenarios (while still enforcing `admissible()` across all control scenarios) so single-scenario retake gains are not diluted by unchanged controls?
2. **Corroboration scope:** Keep `caution` and `corroborated` intact to protect strong incumbents, or add a separate operator-authorized experimental channel for corroborated, admissible non-speed timing trials?
3. **L2 attribution:** Should L2 site+delay pairs require constituent evidence that the delay itself does not degrade the site-only result?
