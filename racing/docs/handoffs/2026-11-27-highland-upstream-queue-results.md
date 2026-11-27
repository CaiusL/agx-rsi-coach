# Highland queue reservation

The best local result is **four clean laps in 574.17 s, fixed-field P4**, 9.26 s behind official P3 in AGX race `987ba9d9`. The later-lap candidate SHA-256 is `e32b02138cd2a8c9a16d323ecca68a02c171289b7963f7e4fc78ea3e27282f95`. Its minimum road, wall and peer margins were 0.93 m, 1.91 m and 0.56 m. There were no contact, off-track or retirement events, and the tyre rule passed.

## How the candidate gets through the queue

Official seat 2 passed four cars in the first-lap queue by taking the negative-offset side around 4,870–4,920 m, with 1.61 m minimum swept clearance and no logged incident. Replaying that same path at our arrival time would overlap seat 1. The candidate chooses between reachable sides using observed rival positions and speeds, road bounds and predicted lateral clearance. It holds the chosen side through tracked rivals, then releases it when clear. The original brake, steering, merge and collision checks stay active.

The full-grid candidate committed near 4,065 m and held the positive-offset side. From the official checkpoint at 3,890 m, the queue opened later. Normalizing heading error around the wrap boundary was necessary. The initial tests treated a nearly aligned heading around −2π as misaligned and reproduced the parent. The synthetic boxed-in control uses two additional same-speed peers on either side of the official approach state. It declined the pass and preserved the braking action and stopping cap. The open control chose a side.

| Full official field | 5,250 m, lap 1 | First lap line | Race result |
| --- | ---: | ---: | --- |
| Exact parent `04e707e1`, original grid | 144.60 s | 179.53 s | Simulated seat 8 overlap after two laps, no rank |
| Opening reservation `0b9e92c0`, original grid | 125.89 s | 153.73 s | 600.32 s, four laps, road exit at 6,602 m on lap four |
| Opening reservation with a separate final-bend cap `cea729d2`, original grid | 125.89 s | 153.73 s | 600.35 s, four clean laps, projected P5 |
| Opening and later reservation `e32b0213`, original grid | 125.89 s | 153.73 s | 574.17 s, four clean laps, projected P4 |
| Exact parent `04e707e1`, shared 3,890 m checkpoint | 144.99 s | 181.92 s | Three laps at closure, projected P7 |
| Opening reservation `0b9e92c0`, shared 3,890 m checkpoint | 135.56 s | 170.52 s | Three laps at closure, projected P7 |

The opening gain survives to the lap line from both starts. The checkpoint replay also starts lap four 12.35 s earlier, then both checkpoint arms run out of time just before the fourth crossing. The original-grid candidate starts lap four at 432.70 s, 94.16 s before the actual winner’s flag.

The later rule activated on lap four at 5,345 m under about 8% wetness. Seats 8, 6, 1 and 3 were 44–83 m ahead at about 17–18 m/s and clustered close to the centre of the road. The first sampled reservation was at 27.0 m/s and +1.79 m. The car was at +3.85 m and 58.1 m/s at the last sampled reservation at 5,514 m. The last queued rival was then 15 m behind. The car was back on its normal approach well before 6,600 m. From 5,250 to 6,200 m, the section fell from 40.49 to 16.77 s. It retained 26.15 s at the finish against the opening-only ZIP. This candidate does not include the final-bend cap. Its different arrival at the final bend yielded a clean run in this recording.

## Fixed-field sensitivity and remaining pace

Removing recorded seat 2 allowed the exact parent to finish four clean laps in 612.08 s. The opening reservation then retained its first-lap gain and finished clean in 570.70 s, projected P4 versus its paired parent’s P5. The fixed field can reverse the parent’s incident result. The opening improvement survived the ablation.

Removing recorded seat 0 let the opening-only and later-reservation versions finish at the same 570.23 s, with no later reservation activation. The later gain therefore depends on the field configuration and arrival history. Neither ablation represents an official race result.

The remaining P3 gap is concentrated in the opening lap. The eventual candidate was 32.33 s behind at 6,750 m on lap one, and 10.04 s behind at the same station on lap four. On lap one the largest remaining measured blocks were 4,500–4,750 m (+3.61 s) and 2,750–3,000 m (+2.85 s). On lap four, 5,250–5,500 m cost 2.14 s versus P3, and each other measured block lost less than 0.37 s. These sector timing differences include traffic, approach speed and weather. They do not identify an unused speed budget.

[Exact later-lap ZIP](../../../state/training/racing-pace-trials/podium-all-maps/highland-upstream-queue-pass-later-laps.zip) · [Replay receipts](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs) · [Boxed-in observation test](../../../state/training/racing-pace-trials/podium-all-maps/highland-upstream-boxed-control.json) · [P3 sector comparisons](../../../state/training/racing-pace-trials/podium-all-maps/highland-later-queue-p3-gap.json)

## Earlier first-lap queue extension

The trial `3648a7f1` extended the same reservation to 2,000–3,300 m. It crossed the first lap line in 143.65 s, 10.08 s ahead of `e32b0213`. By the second line the gain had shrunk to 1.23 s. It then stopped on a modeled seat 0 overlap after two laps at 323.37 s. The official cars were 1,470.87 m apart at that tick. The trace shows a fixed-field safety failure after substantial divergence. There is no four-lap or P3 result for this trial.

At the same 2,117 m observation, the synthetic open-lane control committed. After adding two alongside peers, the boxed control declined the reservation and both retained the 27.07 m/s stopping cap and 49.09% brake. This verifies the decision gate on that input. It leaves the full-field failure unresolved.

[Exact earlier-queue race receipt](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/987-early-and-late-queue-grid.json) · [Earlier queue boxed control](../../../state/training/racing-pace-trials/podium-all-maps/highland-early-queue-boxed-control.json)

## Independent field checks

- Dry Parkland `3c8fb1a8` reproduced the exact parent’s samples and four clean laps at 424.57 s, fixed-field P3.
- Saturated Highland `d8c199e2` reproduced the exact parent’s samples and four clean laps at 719.37 s, fixed-field P2. Official P3 completed three laps.
- Dry–damp–dry Highland `0c823264` reproduced the parent’s lap-one simulated seat 0 overlap at 161.65 s. This independent field case still supplies no finish forecast.
- At the first-lap 5,250 m timing point in the target race, counting the nine official peers’ crossings places the parent P10 and the candidate P5. The field was replayed as recorded.

[Dry Parkland holdout](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/3c8-queue-later-holdout.json) · [Saturated Highland holdout](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/d8c-queue-later-wet-holdout.json) · [Dry–damp–dry Highland holdout](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/0c8-queue-later-holdout-later.json)
