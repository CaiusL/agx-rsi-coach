# Highland linked corner line and speed profile

Parent is the exact local 18/18 `22a7639a8205f22d47f5b244299749ffc8d644aa53b43de3bdd9ea5aaac78f73` ZIP. I chose Highland 4,075–5,080 m because the two critical corner bands, 4,250–4,500 m and 4,750–5,000 m, cost official v49 **11.69 s across the two dry laps** against P3. The earlier 4,250 m steering and offset trials did not improve whole-race pace. This experiment changes the path and recompiles speed reachability along that path.

Both dry laps had clear samples for both cars through the measured bands. Approximate corner minimum and speed at the exit, in m/s, from the station-sampled actual tape:

| Band | Lap | v49 minimum / exit | Official P3 minimum / exit |
| --- | ---: | ---: | ---: |
| 4,250–4,500 m | 2 | 25.2 / 31.6 | 32.8 / 32.9 |
| 4,250–4,500 m | 3 | 25.2 / 31.7 | 35.0 / 35.4 |
| 4,750–5,000 m | 2 | 21.6 / 36.2 | 30.5 / 47.7 |
| 4,750–5,000 m | 3 | 21.6 / 36.2 | 32.6 / 52.5 |

The offline fit uses both clean P3 passages to guide a smooth, constrained spline on the public track. It minimizes curvature-based traversal time plus line and second-difference penalties, retains at least 2.35 m geometric reserve at its fitted points, and tapers into the existing approach and exit. The live planner recomputes available lateral grip and combined braking on the fitted geometry, bounds forward acceleration, and passes the resulting reachable envelope to the existing brake/throttle controller. Existing traffic and pit guards remain, and the package only applies the new profile on clear Highland below 5% wetness. The offline objective is a geometry estimate. It omits the actual closed-loop steering and power response.

## Full two-sequence result

Exact candidate `8e2e16365fba94512fafdca8e880893e7df76a0d70b508388accb34455641e5f`. The candidate and parent both completed four clean, legal laps from the recorded dry-to-damp grid in solo. The candidate took **504.32 s versus 502.58 s**, losing **1.73 s**. Its minimum road margin fell from 0.87 to 0.34 m. On the two dry laps, 4,200–5,080 m took 16.85 and 16.85 s versus 16.41 and 16.49 s. On lap three the 4,750–5,000 m minimum fell from 39.03 to 38.59 m/s and the exit from 60.07 to 55.26 m/s. The wet Highland holdout finished four clean laps in **681.50 s** for both arms.

From the identical recorded-field checkpoint at tick 121430, the candidate cleared the first linked sequence, where the parent went off track. It took 5.44 s through 4,250–4,500 m versus 6.97 s for that parent. Official P3 took 5.60 s there. The second sequence gave up 2.65 s over 4,750–5,000 m. The candidate later stopped on a seat 5 contact absent from the official race. That leaves whole-race field pace and rank unverified. The first checkpoint gain justified testing the first sequence on its own.

[Official splits](../../../state/training/racing-pace-trials/podium-all-maps/v49-highland-official-sector-gaps.json) · [Exact full linked ZIP](../../../state/training/racing-pace-trials/podium-all-maps/highland-linked-geometry-profile.zip) · [Matched results](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs)

## First sequence by itself

Exact ZIP `6f45cfdee5e3b9791697064c936be16853ed64e319dabfed9a2ebf4c0019f8c9` kept the first spline and its speed profile, leaving out the second. It finished a clean four-lap solo race in **503.57 s**, **0.98 s slower** than the parent, with 0.62 m minimum road margin. The recorded-state trial again cleared the first sequence (5.64 s through 4,250–4,500 m) but still gave back the gain over the next band (7.56 s through 4,750–5,000 m), before another non-official seat 5 contact. Removing the second fit did not remove the downstream cost of the new arrival state.

Neither variant earned a gate run or an upload. Keep the original exact 18/18 ZIP locally and leave v49 entered on AGX. The next useful input is an official clean run on the common driver through the whole two-sequence transition. From that state, a joint optimizer must score closed-loop exit state and time at the downstream line, rather than accept local curvature or checkpoint time as the objective. The existing dry solo already beats official v49 and P3 through the relevant segments, while the fixed field does not reproduce the rest of the actual lap. Those comparisons cannot establish a large live gain from this fit.
