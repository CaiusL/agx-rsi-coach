# Highland 500–750 m wet pace

The verified fresh `d8c199e2` run lost 17.32 s to official P3 across four passes through 500–750 m. AGX classified v49 P4 with three completed laps. At closure it was 360 m short of its fourth crossing. The common local parent is `8dca6d9fc72797cfeedefdd94abd4b63ac5585795a8d8c5359f4bde01084ef29`; the earlier dry Parkland P3 replay is its positive field control.

## First binding limit

On recorded lap three at 500 m, v49 was 3.36 m right of centre, doing 33.99 m/s in fourth gear at 87.5% wetness. Official P3 was near centre (0.07 m), doing 58.97 m/s in sixth at 87.4% wetness with full throttle. On the same v49 observation, the common driver reduced its target from 45.41 to 32.48 m/s at the stopping guard and requested 15.6% brake. Two cars ahead were about 24 and 32 m away, at 2.33 and 3.92 m lateral separation. Neither axle was sliding. The observed gear gap followed the speed deficit; the replay did not identify gear selection as its initiating cause.

At 575 m official v49 was braking, while the common driver already requests full throttle on that observation. At 600 m the common stopping cap lowers 77.84 to 52.78 m/s, still above actual 31.50 m/s, and the driver requests full throttle in neutral ERS. By 650 m, with the near lane clear, it requests full throttle and mode 3. Official v49 was down to 13.67 m/s in first. The official P3 car was already at 64.18 m/s in eighth and starting to brake for the following corner. This supports protecting entry momentum and lane clearance, and rules out more throttle as a fix for that common-driver exit sample.

[Actual observations and P3 geometry](../../../state/training/racing-pace-trials/podium-all-maps/highland-wet-500-control-trace.json) · [Earlier Parkland positive control](2026-11-27-parkland-v49-podium.md)

## Paired trials

- Lane hold, `a8c38e56f1484f034ad47acc0e06699a49b2de3620adb99fbb8f902822be47b9`, holds the measured lane if returning toward the planned line would cross toward a separated rival and no nearby car occupies the held lane. The archived observations changed 97 output callbacks, beginning at 540.95 m on lap three with steering changing from −0.031 to −0.021. In the full matched field, both arms finished four clean laps in 719.37 s. From the shared official lap-three checkpoint at tick 144313, both passed 500–750 m in 5.2 s at sample resolution. The lane hold started lap four 0.10 s earlier and gained only 0.06 m by closure. Both were about 343 m short of finishing.
- Spare exit ERS, `22e9556f0729f5213e49b8bfe85594100a3d7b6e7eeca6436ea37f4bab2bfb31`, extends the existing stable, traffic-free surplus deployment logic to 575–720 m in wetter conditions. It preserved 681.50 s in solo and 719.37 s with the field, so it provided no useful pace change.

The common parent field replay already spent 0.87 s less than official P3 in 500–750 m across the four observed passes. That is a modeled sector comparison, with different arrivals and traffic, and cannot explain the old live deficit away. The same grid replay starts lap four 80.87 s sooner than official v49 and completes one more lap. For rank conclusions, the checkpoint is more representative of actual prior progress. At the official closure the whole-lap v49 deficit remained unproven by the two candidate trials.

[Paired sector and whole-race receipts](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs) · [Actual matched control differences](../../../state/training/racing-pace-trials/podium-all-maps/highland-wet-lane-actual-control-differences.json)

## Where the common replay still loses time

The next largest common-versus-P3 losses were on lap four at 2,500–3,250 m. The common field replay lost 15.86 s over those three sections while it caught slower recorded traffic. For example, at 2,850 m the lap-down seat 8 was about 7 m ahead at 10 m/s. The same parent in solo was 21.5 m/s faster through the nearby 2,625 m sample. This did not establish a clear-air line deficit there.

The next trial `7a3b88bf31602a57ade4d38daef3c775069b46074305b5d9fe4d32932f04022f` added a wet Highland side choice for an observed slower lap-down car in 2,375–3,325 m, using existing path scoring, lane bounds, and unchanged stopping checks. The resulting full-field samples exactly matched its parent. The evidence gives no validated open passing corridor, so do not relax the stopping guard. The next executable test is a matched short replay from immediately before the 2,500 m catch with logged rival lane predictions, path scores for both sides and wall clearance. A viable line needs a lower travel time through the next downstream timing point, sufficient clearance to both rivals, and no late loss. A responsive field or another official repeat of this interaction is needed to validate actual passing rank.

The parent `8dca6d9f` stays local with its 18/18 receipt, dry Parkland positive control, and Crossover holdouts. No new trial earned a matrix run. AGX remains on v49.

[Common field sector ranking](../../../state/training/racing-pace-trials/podium-all-maps/highland-wet-common-field-splits.json)
