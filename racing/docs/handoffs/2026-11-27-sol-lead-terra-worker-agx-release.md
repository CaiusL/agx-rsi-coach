# Sol leads, Terra tests — AGX driver release by 17:45 Singapore time

**Friday, 27 November 2026.** Caius authorized uploading a materially improved racing driver before **17:45 SGT (09:45 UTC)**. The longer-term target is the same driver finishing four laps in the top three on Parkland, Highland and Crossover, without damage or retirement. The next scheduled AGX round is 18:00 SGT. A successful upload before 17:45 can establish admission and selection. Official finishing positions come after the race.

**Sol is the release owner.** Choose the experiments, inspect raw replay evidence, integrate changes, verify the exact ZIP, and publish. **Terra is the implementation and testing worker.** Give Terra a specific race, comparison ZIP, measurable outcome and due time. When Terra’s chat completes, read its receipt and send the next assignment immediately. Existing workers were already testing three alternatives at transfer. Their files remain available. Sol owns the single AGX submission.

## Start here

The release candidate already assembled is [primary/driver.zip](../../../state/training/racing-pace-trials/podium-all-maps/deadline-release/primary/driver.zip), SHA-256 `d61e6959fd2c9a2f7ed5f4eaf8c066db314cc2c9e3282dfcbb93c5e7a52a6de1`. The matching [editable draft](../../../state/training/racing-pace-trials/podium-all-maps/deadline-release/primary/draft.json) rebuilds through the Comp packager. It combines the Highland rear-traffic adjustment, the Parkland pass gate below 12% effective wetness, and the parent’s S-bend controls. The larger pace module was split to fit AGX’s per-file limit.

At **16:54 SGT**, v49 was the selected live driver. The primary candidate had one passing solo case recorded and eight recorded-field jobs queued or running. Earlier component runs are promising. The exact candidate’s own receipts decide release. [Live v49 ledger](../../../state/training/racing-pace-trials/podium-all-maps/v49-post-reactivation-results.md) · [Exact candidate matrix directory](../../../state/training/racing-coverage/6a84de506d4b43182bb135b018adde001a2a8660684079988609d61e5b50ce8b/d61e6959fd2c9a2f7ed5f4eaf8c066db314cc2c9e3282dfcbb93c5e7a52a6de1) · [Recorded-field outputs](../../../state/training/racing-pace-trials/podium-all-maps/deadline-release)

| Map | Latest official v49 result | Evidence for the new driver’s components |
| --- | --- | --- |
| Highland | Dry → damp, **P6, 3/4** | From that grid the Highland change finished four clean laps in 569.65 s, projected P4, 4.74 s behind P3. A wet holdout gave P2 over four laps, 19.63 s ahead of simulated v49. A second dry → damp → dry holdout still ended with three laps. [Highland receipts](../../../state/training/racing-pace-trials/podium-all-maps/deadline-highland/summary.json) |
| Parkland | Dry, **P3, 4/4** | The Parkland change preserved dry P3 over four clean laps. From the adverse wet checkpoint it completed four clean laps, projected P8, while simulated v49 stopped after two on contact. The damp-to-dry checkpoint gained 4.13 s versus v49. Three qualifying tapes gained 39.60 s combined. [Parkland comparisons](../../../deadline-parkland/HANDOFF.md) |
| Crossover | Wet throughout, **P2, 3/4** | The common baseline also projected P2, three clean laps, about 1.12 km short at the 663.40 s limit. The actual winner also completed three laps. Four-lap pace in traffic is the main open problem. [Official race](https://agx.cool/#/matches/d56db626-86d7-45c0-8b8c-8600a31414f2) · [Sector evidence](2026-11-27-fresh-crossover-wet-pace.md) |

**Exact primary readback at 16:55 SGT.** From the recorded grids, the primary projected dry Parkland P3 (4/4), wet Highland P2 (4/4) and wet Crossover P2 (3/4). In the two adverse Parkland grids, the simulator stopped both times on lap-one contact. The clean Parkland checkpoint results above start *after* those early encounters. Compare the exact live v49 on the same inputs and against its actual incident events before attributing a new risk or an improvement. [Primary receipts](../../../state/training/racing-pace-trials/podium-all-maps/deadline-release)

## First assignment for Terra

Examine the fresh wet Crossover race `d56db626`. Compare the whole-race setup and pace trials against the primary with all nine recorded rivals present. Rank them by clean completed laps, distance remaining at the deadline, and downstream finish position. A previous lane change saved 13.4 s at the first crossing and only 82 m by closure. Prefer a change that carries its gain to the flag. The qualifying alternative needs about 4.5 s to move v49’s recorded start from P4 to projected P3. Report that separately from a race-place gain. Return the exact ZIP/hash, parent, start state, weather, margins and receipt paths. [Crossover race trials](../../../state/training/racing-pace-trials/podium-all-maps/d56-whole-race-designs) · [Qualifying workspace](../../../deadline-parkland)

**New qualifying result at transfer.** A qualifying-only Crossover change completed the fresh wet lap in 159.61 s versus 164.91 s for both v49 and the common baseline. Applying that 5.30 s paired gain to the official v49 time projects P3 by 0.84 s. A second wet tape gained 2.97 s cleanly. This is a credible starting-grid improvement. Terra can apply the patch to the *unpackaged* combined base, then Sol can produce and validate a new canonical ZIP. The primary hash above does not include it. [Qualifying patch and builder](../../../deadline-parkland/qual-crossover)

Sol should check the Highland worker’s newer variants and Terra’s Crossover result while verifying the primary. Suggested decision time is **17:15 SGT** to leave time for a fresh exact-archive matrix and AGX admission. If a later change adds little or introduces contact, keep the strongest verified build available. A replay collision is an experimental outcome. Recorded rivals follow fixed paths.

## Verify and publish

1. Use the active Mac simulator release `092fc67f5e10` and the corrected rival-station evaluator `6a84de50…`. The older Highland P4 run used different physics. The prior 18/18 exception was specific to live v49. Every new upload needs its own **18/18 clean, four-lap, tyre-legal** report. [Simulator provenance](../../../state/simulators/racing-mac/source.json) · [Adapter verification](2026-11-27-replacement-sim-rival-station.md)
2. From `/Users/caius/Projects/Comp`, inspect the existing jobs’ files before restarting. Use the commands below for missing runs. The matrix reuses completed cases for the same evaluator and SHA. Race receipts include events, crossings and forecast rank. `987`, `d8c`, `d56` and `3c8` select actual starting grids. `9f4 88359` and `4d4 87945` select matched Parkland checkpoints. Full-grid runs for both adverse Parkland races were also launched.
3. If Terra supplies a stronger change, merge its differences against the shared `e32b0213` base, then rebuild with [package.py](../../../state/training/racing-pace-trials/podium-all-maps/deadline-release/package.py). Give each candidate a separate output directory. Recheck its new hash, 18 cases and material field gains. Compare to live v49 and disclose unresolved cases in the release decision.
4. Sol publishes once. The current AGX agent is `a1d1dd14-6c19-46dd-85c9-fda7d0421461`; v49’s SHA starts `67b8ecf6426f`. Use the [existing exact-archive publisher](../../../state/training/racing-pace-trials/parkland-traffic-1000-1250/publish_at_quota.py) with a **fresh request and receipt directory**, the selected draft and coverage, and the actual live parent. It verifies a byte-identical rebuild, checks the current matrix, submits, waits for admission, and activates the admitted version. Run its `--check` preflight first. Preserve idempotency keys for a retry. Confirm the remote bundle SHA, version ID and selected entry by readback before telling Caius the upload succeeded. [Previous activation receipt](../../../state/training/racing-pace-trials/podium-all-maps/v49-agx-reactivation.json)
5. After activation, collect new races for the **new hash and version ID**. The existing ledger filters for v49. Start a separate ledger for the successor and report actual AGX rank, laps, weather during our race and incidents for each map.

```sh
cd /Users/caius/Projects/Comp
trials=state/training/racing-pace-trials/podium-all-maps
export PYTHONPATH=".:$trials"
driver="$trials/deadline-release/primary/driver.zip"
shasum -a 256 "$driver"
python3 "$trials/deadline-release/bench.py" matrix "$driver"
python3 "$trials/deadline-release/bench.py" 987 "$driver"
python3 "$trials/deadline-release/bench.py" 9f4 "$driver" 88359
```
