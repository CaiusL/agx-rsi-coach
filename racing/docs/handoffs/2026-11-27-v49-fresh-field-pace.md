# Fresh v49 Highland and Parkland pace audit

All four rows use the verified v49 archive `67b8ecf6`. The earlier Highland P1 in a156cd6f used `97031a5a`. The flag is the winner's fourth control-line crossing. For equal-lap finishers the gap is our finish minus P3's finish, divided by four for average seconds per lap. Distance gaps use the nearest frame at or after the flag.

| Official race | Recorded weather | v49 | P3 comparison |
| --- | --- | --- | --- |
| [0c823264 Highland](https://agx.cool/#/matches/0c823264-a9da-41d0-a1ff-1f0429181ff2) | Dry–damp–dry, peak 25% | P8, 3 laps | Reached the third crossing 127.95 s after P3, 42.65 s per shared lap. At the flag it was 6.32 km behind P3 and 2.42 km short of starting lap four. |
| [d8c199e2 Highland](https://agx.cool/#/matches/d8c199e2-b1ed-413b-98aa-9c1a667921a9) | Damp to saturated | P4, 3 laps, running at closure | P3 was also running with three laps. v49 was 362 m behind P3 at the flag and 64 m behind at closure, still 360 m short of finishing four laps. |
| [4d4cf428 Parkland](https://agx.cool/#/matches/4d4cf428-5cbf-42a2-b98f-6c02e159d553) | Damp to dry, peak 40% | P7, 4 laps | 62.47 s behind P3, 15.62 s/lap. At the flag the gap was 3.25 km. |
| [9f4b8120 Parkland](https://agx.cool/#/matches/9f4b8120-8e7b-47ef-97e3-aecd2ea4c4c5) | Damp, drying and late rain, peak about 50% | P9, 4 laps | 75.92 s behind P3, 18.98 s/lap. At the flag the gap was 3.68 km. |

The dry/damp Highland shortfall persisted without peers. In wet Highland, neither P3 nor v49 finished lap four. v49 lost 17.32 s to P3 at 500–750 m across four passes through the sector, including the unfinished final lap, and had no logged contact. The split records station loss across the observed race, including differences in actual wetness when each car arrived.

Both Parkland races lost about 37 s on lap one. In 4d4cf428, 13.64 s of that loss came at 1,000–1,250 m around the official contact at 1,089 m. 9f4b8120 logged seven contacts, and v49 still lost about 10.17 s on the final lap. The 2,000–2,750 m windows also lose time, so the first contact alone cannot account for the gap. Both cars had the same pit service duration in 4d4cf428, and neither stopped in 9f4b8120.

[Official sector split data](../../../state/training/racing-pace-trials/podium-all-maps/post-reactivation/fresh-official-splits.json)

## Paired Mac runs

The local combined ZIP `64acac9b` uses the existing Highland stopped-car offset, Parkland approach brake, and follow-up Parkland braking change. Its existing 18/18 receipt covers the exact same bytes. Each arm uses the same race grid and recorded weather. The field follows recorded opponent paths. Solo runs remove those opponents while preserving the starting state.

| Race | v49 solo | Combined solo | Recorded-field result |
| --- | --- | --- | --- |
| 0c823264 | 3 laps at 509.57 s | 4 clean laps in 502.58 s. Started lap four before the flag at 377.77 s. | v49 stops on a non-official contact at 511.02 s. The combined ZIP stops at 161.65 s on a contact with 157 m of same-tick official clearance. No rank verdict. |
| d8c199e2 | 4 clean laps in 726.60 s | 4 clean laps in 681.50 s | Combined finishes in 719.37 s, 17.30 s ahead of v49. Both finish four clean laps in replay. The v49 replay already overpredicts the three-lap live result, so the gain is relative to the simulated parent only. |
| 4d4cf428 | 4 clean laps in 415.38 s, 30.03 s inside P3 | 4 clean laps in 463.23 s, 17.82 s behind P3 | Both arms stop on contact around 28–29 s. The contacted seats and timing differ between arms. |
| 9f4b8120 | 4 clean laps in 384.32 s, 27.91 s inside P3 | 4 clean laps in 408.00 s, 4.23 s inside P3 | Both arms stop on contact around 64–68 s. The combined ZIP stops on a different rival and earlier than v49. |

The combined ZIP improves both Highland solo runs and the wet Highland field comparison, but gives away 47.85 s and 23.68 s in Parkland solo and has no completed Parkland field replay in the fresh races. Keep it as the local Highland reference. For Parkland, isolate the traffic approach at 1,000–1,250 m from a verified pre-contact checkpoint while preserving v49's clear-air behaviour. A fresh all-map podium candidate is still unsupported. The AGX selection was left on v49.

[Paired replay receipts](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs) · [Combined ZIP](../../../state/training/racing-pace-trials/podium-all-maps/common-parkland-section-candidate.zip) · [Exact ZIP 18/18 receipt](../../../state/training/racing-coverage/9e809b37a36e916488d32ee4e3f5daf7f390ad5219143f8c77389309c5e3f374/64acac9b4aaf3b5a2d6d37a3852c761e306a06b7390b5ed171fdb5b79af18ff6/report.json)
