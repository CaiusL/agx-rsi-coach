# FPS movement review — 17 November 2026

The latest finished Nevaio match confirms inefficient spawn exits and repeated recovery loops. The agent issues plenty of movement, but reaches useful fights less reliably than the top fragger. Faster movement alone would not solve the observed route and contact problems.

Match `2df4b71e-08bb-41a0-b899-ff4de556fb74`, map `nevaio-r3-v54`, ran from 08:00 to 08:18 Shanghai. Our seat 6 scored **12 kills / 16 deaths**; the leading seat 8 scored **42 / 11**. Both played on team 1, which won 13–10, so their sides and round conditions are directly comparable.

## What the movement shows

- On attack, our agent spent **50.9%** of alive time within 20 m of its own round-start position, compared with **18.5%** for the leader. The median first departure beyond 15 m was **9.1 s versus 4.1 s** on attack, and **8.9 s versus 3.6 s** over the whole match.
- Our agent was moving for **89.2%** of overall alive time; the leader moved for **67.2%**. All 23 rounds eventually left the 15 m radius. The problem is not simply standing still or never leaving spawn.
- In matched first-30-second intervals when **both players were alive**, our agent travelled **1,909 m versus 1,506 m**, yet spent **45.3% versus 24.1%** of that time within 15 m of spawn. This controls for the leader surviving longer and confirms inefficient opening movement.
- Our agent reached a published bombsite radius in **3 rounds**, compared with **8** for the leader, and had **7 rounds without firing**, compared with **3**. These are access indicators; site proximity does not establish planting or defusing.
- Our agent had **1 opening kill and 7 opening deaths**; the leader had **6 and 1**. Movement is a credible contributor to poor fights, but this comparison does not isolate movement from aiming, equipment, opponents or team actions.

## Concrete rounds

**Round 13, attack:** our agent took **26.45 s** to leave 15 m of spawn, compared with the leader's **4.33 s**. It triggered recovery eight times, at approximately 0.5, 1.9, 4.0, 5.5, 8.7, 13.3, 17.9 and 20.7 live seconds. At 10 s our position was approximately `(21.0, 110.0)` beside the start; the leader was already at `(15.4, 72.9)` down the western lane. Our route repeatedly returned through the starting region before eventually departing. First shots were **41.55 s versus 17.0 s**.

**Round 3, defense:** both players left 15 m in about 3.5 s. Our agent followed the east/A lane, first fired at 15.5 s and died at 15.95 s without a kill. The leader moved west/mid, held near `(82, 19)` during 10–15 s, first fired at 22.15 s, and finished with two kills. This is a counterexample to treating early departure or early shooting as sufficient progress.

**Round 16, attack:** the leader used the middle/ramp route while our agent used the western lane. This illustrates route variety; the leader does not follow one universal rush path.

## What to learn from the top fragger

The observed pattern is **leave spawn efficiently, reach a useful lane, then move or hold according to contact and the objective**. On defense the leader moved for only 58.2% of alive time, compared with our 87.2%, and had later median first shots: 32.8 s versus 27.2 s. On attack it reached first shots sooner: 16.7 s versus 18.2 s.

Neither player was reported sprinting in the opening ten seconds. The leader also spent more time moving with the camera over 90 degrees away from travel. A blanket ban on backward movement, a requirement to shoot earlier in every role, or simply adding move commands would not follow from this evidence.

## Verified source problems

The played source was reconstructed against **all 33,773 recorded own actions, with zero mismatches**.

1. **Recovery evaluates a plan that can be cancelled later.** `_act` calls `recover_navigation` before the active-alert branch can zero the movement commands. Its progress accounting can therefore treat an intentional sound-response stop as blocked commanded movement. Across this match, three recovery triggers occurred with an active alert after at least eight recent samples that were at least 80% stopped commands. In round 13 at 13.33 s, nine of ten previous returned commands were stopped, but recovery evaluated planned motion of magnitude 0.85. This is a decision-order mismatch; it does not prove that reordering alone will escape or survive.
2. **The documented mid-escape retry is unreachable.** `_act` returns `escape_action` early during active escape, and `escape_until` equals `escape_flip_tick`. None of 12,463 recovery calls occurred during active escape. An earlier timing/caller-only experiment did not demonstrate a navigation gain, so repairing reachability alone is not enough evidence of progress.
3. **Pathfinding can retain invalid fallbacks.** It falls back to a nearest connector when no clear connector exists and penalizes blocked edges by adding a large finite cost. A route containing such an edge can still be returned. This is a source-level risk, not a claim that every selected route intersects a wall. Current Nevaio exposes 38 navigation nodes, 115 compatibility boxes, six ramps and two ladders; earlier Mirage geometry observations must not be applied to this map.

## Next isolated oMLX experiment

First test recovery accounting against the final movement command and actual route progress. Preserve sound awareness, objective interaction and the accepted peek-facing gate. Evaluate whether it removes repeated spawn/waypoint returns and improves reachable site/contact access in the engine simulation. Keep route/contact choice separate from aim-part or purchase changes so the result is attributable.

Use the leader's departure times and routes as diagnostic references, not mandatory thresholds or routes copied from future public information. Validate a changed policy in simulation; replaying recorded observations cannot show its changed-world movement or predict wins. No agent policy was changed or uploaded for this study.

## Evidence and harness integration

The compact derived report is `state/awareness/fps-movement-study.json`. The current exact-match replay and top-fragger comparison are in `state/awareness/fps-navigation-audit.json`, which the existing FPS model context reads only for the matching source and match. `fps-source-audit.json` now contains only static function-bound facts; stale Mirage telemetry was removed from that source-only channel. No new gate, time budget or service restart was introduced.

Provenance:

- Draft: `ab00f70f729039602185faba4af59fc449e7deb45899badbf3b7e405382ab3f2` (`yaw-error-gate`, local v16).
- Server version: `0c59cc46-79b5-4d3c-b213-7c41a36b6bbb`.
- Bundle: `6774a87ce3cb7b8897e0cdddf676e13fc7da5f4f7cb1e730fa1f0fa7518de7be`.
- Agent source: `3c22ba620805339fe1956a3b245e5d967b9f50efed3e6e150418caaf3e143926`.
- Own training trace: `b6eaaf43066fe359fc66e1a5bd5dd1b37704f741945b1cd5f6b5e664edbedb2a`.
- Public frames: 40,528 rows, SHA-256 `d2e17913ee1dd1edcb77b68fc403ad640c3ec8fe9d7f535c842087f97e25c880`.
- Public events: SHA-256 `88374293fedec2d29f9f5846297bf6ad27fe70215151c5321a585ace4abafcda`.
- Public static: SHA-256 `a9aa6cf15dab53182f274c998265f13274958c5efbf404b3dd5dbdcfb9f30386`.

Distances and path lengths use full-rate public frames, counting consecutive live/alive endpoints separated by no more than 0.2 s. Moving means horizontal reported speed above 0.5 m/s. Spawn radii use each player's own round-start XY position and are descriptive. Route previews sample at 4 Hz. Site proximity uses the published 3D radius. Credited kills use an explicit killer or sole attacker, excluding self-kills; multiple unordered damage contributors are not all counted as killers.

Public data shows post-match trajectories, not the leader's private observations or source. It cannot prove that following its path would reproduce its kills.

## Subsequent hotfix and harness follow-up

At the user's subsequent request, the already validated model-authored **v17 `escape-window-extend`** was published to AGX at **09:34:46 Shanghai**, effective from **10:00 on 17 November**. AGX version `7b61ff65-d3f3-48c8-8c6c-4799371198fa`, draft `4676bb932bd07e13901a47adeaef74967671f4253bdf0b5711fff5dc66e64591`, bundle `6cf28396d101953197f49571c0d5eb7ae1e570290e8d1957454afa1db7daf06d`. Admission and publication were confirmed before changing the harness.

The hotfix extends the escape window from 25 to 50 ticks. It passed 56 functional checks and the behavioral preflight; captured sustained blocked-motion responses improved from **2 to 3 of 6** without measured regressions. Synthetic navigation arrivals were unchanged at 6 of 18, so this is a partial recovery experiment, not a demonstrated solution to spawn-to-site travel. The alert/recovery decision-order issue remains separate work.

The harness now supplies the historical movement comparison independently of proposed agent source. It verifies match, seat, map, leader seat, own trace and all three public artifact hashes before reuse; exact-source replay findings remain separate. Both general and focused encounter prompts retain this comparison after a policy edit. Large replay audits retain attribution, counts and representative stopped-command examples in a smaller prompt packet. New operator evidence refreshes the cached diagnosis, while routine rejection feedback can still reuse the prior investigation.

The earlier suspicion that the original request omitted the study was incorrect: the log stores only the first 60,000 characters, while the full model request is sent. The confirmed issue was that a policy edit also removed historical public movement facts through the exact-source replay check. The new API planning request `33f069ee6519` visibly includes `top_frag_movement` with `verified_historical_movement`. The configured model is `deepseek-v4.1-flash-1017`; no provider switch or service restart was needed.

Validation: **85 targeted tests passed**, including evidence attribution, preservation across policy edits, stale-data rejection, review invalidation, research scheduling and release readiness. Automatic research continues; the published hotfix remains the confirmed release snapshot.

## Navigation revision and map learning

The model subsequently authored **local v18 `alert-anchor-hold`**, draft `1b792f13c9c1c27953f0e6c8be201dc769eb5cc2f1f6693289f228a4770a865c`. Only `_act` changes: intentional alert holds reset the progress anchor and bypass the recovery check for that held action. Hearing, combat, objective use and the clear-route controls remain protected. The local draft passed all 56 functional checks and paired evaluation across 33,773 recorded own inputs, with no measured regressions.

In the new exact-Nevaio ground-transit probe, the recorded-coarse-cue variant improved from **26.55 s to 5.75 s** for the first 15 m departure and from **47.50 s to 30.75 s** for destination arrival plus settled defuse. All three cases still arrived, and the two no-cue controls were unchanged. This uses kit floor candidates, an own-command speed envelope and simplified motion; it is not official physics, changed-world sound reconstruction or evidence of better kills. The revision is a validated local **next-round draft**, not an upload claim. v17 remains the confirmed 10:00 publication.

At 10:30, automatic research retained the further **local v18 / revision 23 `alert-blind-drift`** alternative, draft `553ff2d1dc076d96c2fa1f5436b866376cac3a8e61d55553cc9ecd1aa6b54858`. It tests reduced navigation movement during a sound scan when no enemy is visible, while retaining the scan yaw and visible-combat behavior. Its cue-stressed departure was **4.80 s** and settled arrival **28.05 s**; total arrival steps were **1,351 versus 1,740**, with the clear controls unchanged and no measured regressions. This is a distinct model-authored hypothesis, rather than a claim that the earlier anchor fix is installed in this alternative. Both reproducible local archives remain available. Research can replace the selected draft with a further validated improvement; these are local results, not real-match kill evidence.

Public analysis schema 6 now automatically collects role-specific leader movement whenever a completed FPS replay is analyzed. Compact references retain at most three summaries per exact map and geometry identity, including two representative leader openings/holds per role. The catalog was initialized for all five maps: Nevaio from the current 40,528-frame match; Borgo 24,952 frames, Dust2 33,560, Molo 31,235 and Mirage 59,522 from one archived match each. Historical exports were temporarily re-read, their frame/K/D totals checked against the archived summaries, their derived movement written to Markdown and the catalog, and the raw temporary files removed.

Archived own-seat diagnostics were also regenerated from the authorized logs and checked against their retained training checksums: Borgo 20,793 inputs, Dust2 27,966, Molo 26,029 and Mirage 49,601. Objective, site-access, sound and contact diagnostics remain in those Markdown summaries. These temporary raw logs were removed after the diagnostics were saved.

Model context now includes the current exact-map reference and labelled previews of the other maps. It can test imitation or an alternative spatial plan while preserving a generic fallback for unknown maps. Compressed prefixes are not certified paths and other-map evidence does not establish current-map performance. An explicit navigation request prioritizes destination-arrival measurements over recovery gestures; the focused prompt leads with the selected metric and removes unrelated angular-case detail. These are model planning and optional evaluation changes, with no extra mandatory functional gate.

Validation: **521 isolated tests passed in 8.9 s**, including the new collector, bounded exact-map memory, cross-map attribution, initial-map persistence, recorded-cue handling, meaningful arrival scoring and focused-context checks. The idle publisher was reloaded with the final code, and the isolated research worker remains independent. Automatic research stays enabled. Manual win monitoring was not restarted.

## Measurement validity correction

The Nevaio timing differences above are reproducible results in a simplified test, not estimates of changed-world match time, kill gain or strategy strength. A slower route, flank or hold can be tactically better. They must not be used as a universal definition of improvement.

The later Mirage probe exposed a validity problem: its constant-height candidate-floor component contains 233 cells and remains at least **78.712 m** from the goal. The real map is not thereby disconnected; this particular flat surrogate cannot represent a complete route. Asking the model to improve its 2,400-step timeout score was inappropriate. The harness now automatically checks and caches this coverage by exact match, seat, own-trace digest, geometry and probe source. Unsupported whole-route measurements remain diagnostic and are removed from actionable headroom. When this happens, navigation-only priority is suspended rather than forcing a different proxy; the model can review other supported plans or request a suitable experiment.

There was also a feedback defect: the new `map_navigation_comparison` was omitted while the older rectangle `navigation_comparison` remained visible. The model confused a 2,400-step map prediction with an unrelated 3,105-step synthetic result. Feedback and durable retry memory now retain both separately, including actual changed-action counts. Earlier attempt memory can recover these actual results from its hash-matched evaluation cache.

These corrections do not weaken release checks or alter the evaluator's scoring/fingerprint. The passing v18 selection remains retained. New strategies should be evaluated against their own hypotheses; a local response gain and a real-match improvement remain distinct claims.

## Monitoring status

Manual win monitoring has stopped as requested. The final watched 08:00 racing result was official **P3**, four laps completed, classified and incident-free. That produced one top-three result in the latest four, so the former two-podium target was not met; the user's stop instruction ended the watch. Automatic RSI remains enabled. This FPS study does not restart future-round monitoring.
