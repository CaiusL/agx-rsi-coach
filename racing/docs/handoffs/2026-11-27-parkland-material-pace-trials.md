# Parkland full-sector pace alternatives

The common parent is `8dca6d9fc72797cfeedefdd94abd4b63ac5585795a8d8c5359f4bde01084ef29`. The largest observed opportunity remains traffic through the opening. In official P7 and P9 results, v49 lost 13.64 s and 5.52 s to P3 in the opening 1,000–1,250 m sector. The dry podium run was within 0.52 s of P2 there. Official v49 matched P2's dry pace at 2,550 m (lap-three speed 56.98 m/s for both), although damp/following and recovery cases lost speed by the next bend. The dry podium is the control to preserve.

## Two new local alternatives

- **Early pack rollout** `771143f806cf8c21393c753cb636a9668fdccb6ca68155655d65b644e34107f6`. For two or more slower rivals, compare both lanes to following across a common 165–310 m line, using the existing predicted field, measured-lane slew, corridor envelope and emergency stopping limits. A worthwhile route has to remain clear and predict at least 0.65 s to the downstream line. Existing passing/rejoin logic and stopping guards are retained. This changes route selection rather than lifting a cap.
- **Linked release** `41a53f800bab6f8ab1bfaa7cf3ddc48dc9d16ba23dd3a673055e1979f404f491`. Across dry and damp Parkland, plan a 0.8 s arrival through the next speed envelope from measured speed, lateral stability and spare available drive force. It can release excess feedforward braking or restore acceleration after a slower entry, with no change to the racing line, speed caps, or stopping guard. It only applies to a settled clear path.

| Full recording | Pack rollout, parent → candidate | Linked release solo, parent → candidate |
| --- | --- | --- |
| P7 4d4cf428 | Same contact at 28.28 s, no complete lap. Close-ahead time 13.03 s in both. | 455.17 → 455.17 s, four clean laps, +9.75 s to official P3. |
| P9 9f4b8120 | Same contact at 68.23 s, no complete lap. Close-ahead time 31.93 s in both. | 399.92 → 399.92 s, four clean laps, −12.31 s to official P3. |
| Dry podium 3c8fb1a8 | 424.55 → 424.55 s, four clean laps. Close-ahead time 18.97 s, 4.89 s inside official P3. | 406.20 → 406.10 s, four clean laps, 23.34 s inside official P3. |

Opening corner minimum and last speed near 1,250 m were unchanged. In the P7 field runs, the car reached 1.10 m/s and stopped before the exit. P9 field reached 0.09 m/s with a 48.84 m/s exit sample. Dry podium field reached 15.50 m/s and exited at 48.88 m/s. The linked release's solo minima and last speeds were likewise unchanged (13.63/49.28, 12.74/47.90, 19.84/50.68 m/s). Close-ahead time measures the simulator's visible rival criterion, not a causal time loss. The fixed-field contacts are replay outcomes, and the original AGX cars continued. A solo time against official P3 is a pace comparison only.

On the archived actual observations, pack rollout selected one later route in P7 (near 4,031 m, predicted 2.01 s) and three in P9. The largest logged forecast was 3.47 s near 4,067 m. The dry podium invoked no pack probe. The blocked grid attempts do not validate or rule out the later opportunities.

[Pack ZIP](../../../state/training/racing-pace-trials/podium-all-maps/parkland-early-pack-rollout.zip) · [Release ZIP](../../../state/training/racing-pace-trials/podium-all-maps/parkland-clear-linked-release.zip) · [Actual observation exposure](../../../state/training/racing-pace-trials/podium-all-maps/parkland-early-pack-exposure.json) · [Full race replay receipts](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs)

## Later passing replay and recovery

From the real P7 checkpoint near 4,000 m, the pack rollout started lap four 5.47 s ahead of its matched parent. It finished 23.98 s sooner and spent 9.40 s less close behind traffic, but briefly ran off near 1,133 m on lap four. A follow-up dry approach-braking change `b8776995c346df95963997ad5d6f65651e5d1706ba1caaa33389c233482fd66f` retained a **23.85 s** full-replay gain and completed four clean laps in 493.00 s. At the winner's flag it was about 469 m farther along than the paired parent and still 2.82 km behind official P3. It finished 47.59 s behind P3. The final-lap 1,065–1,160 m minimum was 13.94 versus 13.98 m/s, and the exit at 1,250 m was 46.55 versus 46.05 m/s, crossing 9.80 s earlier. That arrival gain carried through the race. Minimum peer clearance improved from 0.21 to 3.16 m. The gain comes from the race trajectory and changed traffic exposure, with measured clearance on the fixed-field replay.

The same ZIP ran 422.17 s, four clean laps, in the dry podium holdout, 2.38 s quicker than the common replay. On the P9 checkpoint it reached four laps where its parent stopped on contact after two. It had two track exits in the final-lap S-bend, so that outcome fails the clean requirement. No contact or off-track is excused by the faster finish.

[Later checkpoint and recovery receipts](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs) · [Prior forced-brake diagnostics](2026-11-27-highland-braking-error-source.md)

A separate measured-distance S-bend envelope `a0d4eb2aff44f82824a3f0f2f71a8916c4245b2f4975d1bcd9e5b6ac2047f370` used the remaining braking distance to an unchanged 15.4 m/s approach target. It ran 492.88 s clean from the P7 checkpoint and 421.80 s clean in the dry podium holdout. On the P9 checkpoint it still ran off at 1,104 and 1,142 m and contacted seat 1 at 395.80 s. The simpler `b8776995` candidate is the better local reference because it reaches four laps in the adverse replay, though still unclean.

No ZIP advances to the full matrix or upload. The late pack decision is the first measured gain in this set close to half a minute. The independent P9 final-lap S-bend remains the blocker. Next, branch the P9 replay before 985 m and log steering saturation, lateral velocity, and wall/road clearance through 1,160 m. Test a coherent approach and line that avoids both exits while preserving the 23.85 s P7 gain. An earlier braking envelope alone failed. v49 remains on AGX. The installed Mac evaluator remains unchanged because the earlier brake sensitivity improved Highland longitudinal residuals but worsened lateral residual in the dry Parkland holdout.
