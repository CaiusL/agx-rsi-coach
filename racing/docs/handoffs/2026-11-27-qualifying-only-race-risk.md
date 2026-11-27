# Parkland qualifying gain and race risk

The qualifying-only ZIP changes one member of the common race baseline `8dca6d9f`. Its `formula_pace.py` uses the same grip envelope in Parkland qualifying and the same guarded qualifying logic for Highland as the pack ZIP `04e707e1`. The common baseline supplies the line, traffic and other race behavior. Archive integrity and Python compilation passed.

- [Qualifying-only ZIP](../../../state/training/racing-pace-trials/podium-all-maps/qualifying-only-common.zip) · SHA-256 `f141ed251ade46ead87ec480039fc6ca84398112fb2aa9e1c7a957b44419152c`
- [Pack ZIP](../../../state/training/racing-pace-trials/podium-all-maps/qualifying-highland-guarded-grip.zip) · SHA-256 `04e707e19dfbb6c9480a93e9165c9bb5b4520032879ee452d8a56e12a07053da`

## Qualifying

On the three Parkland tapes, the exact ZIP completed every flying lap cleanly and matched the pack ZIP sample for sample. The projection applies the paired simulator gain to v49’s official time, then compares with the other recorded qualifiers. Their weather exposure may differ.

| Tape | Flying lap, prior baseline → qualifying-only | Gain | Official → projected grid | Minimum road margin |
| --- | ---: | ---: | ---: | ---: |
| [3c8fb1a8, dry to light damp](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/3c8fb1a8-qual-isolated-grip.json) | 102.74 → 92.22 s | 10.52 s | P3 → P1 | 1.15 m |
| [4d4cf428, dry flying lap](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/4d4cf428-qual-isolated-grip.json) | 100.88 → 91.95 s | 8.93 s | P5 → P3 | 1.09 m |
| [9f4b8120, very wet flying lap](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/9f4b8120-qual-isolated-grip.json) | 126.05 → 104.75 s | 21.30 s | P8 → P5 | 1.62 m |

## Race

The dry podium comparison starts on the official grid. Both adverse comparisons start at the same official checkpoint, tick 87945 and tick 88359 respectively. Times are on the race clock. Placings below are forecasts against the recorded field. Both packages had positive road and wall margins during all tested windows. Traffic contact terminated both wet P9 simulations before the finish.

| Recorded race | Qualifying-only ZIP | Pack ZIP |
| --- | --- | --- |
| Dry podium, 3c8fb1a8 | P3, four clean laps, 424.55 s | P3, four clean laps, 424.57 s |
| Adverse P7, 4d4cf428 | P8, four clean laps, 516.85 s, 0.21 m minimum peer clearance | P7, four clean laps, 492.90 s, 3.16 m minimum peer clearance |
| Adverse P9, 9f4b8120 | Stopped after two laps at 364.95 s on seat 1 contact | Stopped after three laps at 453.23 s on seat 5 contact |

The pack behavior saved 23.95 s and one projected place in the adverse P7 comparison. At the simulated P9 contact ticks the corresponding official cars were 29.72 m and 748.27 m apart, respectively. The simulated contacts flag risks when the ego car diverges from the tape. The corresponding official encounters do not corroborate either overlap.

[Exact race receipts and comparator data](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs)

## Decision

Keep the qualifying change available independently. Neither package completed all three field comparisons cleanly. The pack ZIP already passed its exact 18-case solo matrix. The qualifying-only ZIP did not advance to a new matrix after the adverse traffic failure. The general 18/18 rule still applies.

A grid swap was left unrun. The runner moves rival cars along recorded trajectories, so exchanging the starting slots would require a consistent, responsive field. The next informative evidence is a fresh wet Parkland recording with a comparable rear catch, or a separately authorized real qualifying trial on the exact ZIP to measure whether it earns the projected grid gain. No AGX publication was made.

[Recorded-field runner](../../coach/racing_traffic.py#L148) · [Exact pack solo matrix](../../../state/training/racing-coverage/9e809b37a36e916488d32ee4e3f5daf7f390ad5219143f8c77389309c5e3f374/04e707e19dfbb6c9480a93e9165c9bb5b4520032879ee452d8a56e12a07053da/report.json)
