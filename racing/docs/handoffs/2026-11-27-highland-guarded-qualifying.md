# Guarded Highland qualifying grip

The parent `7d6ad46e` already enables the measured grip envelope on Parkland qualifying. The broad version also enabled it throughout Highland, causing official-tape simulation exits at 6,598.9 m and 6,591.4 m. At 6,575 m the broad sim carried 24.4 and 25.7 m/s, versus 13.9 m/s in both parent runs. The public centreline curvature grows from approximately zero at 6,530 m to 0.062 m⁻¹ near 6,591 m while the half-width narrows. The broad driver hit full steering and moved outward. Its front tyres were 57–58°C at saturation, slightly warmer than the parents. The wetter case also registered front slip. The evidence points to excessive entry speed into a tight reversal under the tracked line and steering response. It does not isolate temperature as the cause.

The guarded version activates the existing combined-grip planner only after the timed line and from 140 to 6,100 m, below 86% wetness and with tyres at least 44°C. It uses actual grip and the original tracked line through the central lap. A conservative envelope tapers into the closing bends and the original final-bend plan resumes well before turn-in. This preserves the run-up and uses observed station, temperature and wetness. Exact ZIP SHA-256 `04e707e19dfbb6c9480a93e9165c9bb5b4520032879ee452d8a56e12a07053da`.

## Highland qualifying results

Every guarded run below completed one clean flying lap with zero contact, road exit or retirement in the solo qualifying model. Lap time starts at the interpolated timing line and excludes the run-up.

| Official tape | Parent → guarded | Gain | Simulated final bend minimum / 6,590 m / exit at 6,720 m |
| --- | ---: | ---: | ---: |
| 987ba9d9, dry | 168.07 → 167.59 s | 0.48 s | 13.72 / 15.27 / 25.26 m/s |
| 0c823264, drying damp | 173.47 → 170.77 s | 2.70 s | 12.76 / 14.00 / 25.12 m/s |
| d8c199e2, wetting | 184.15 → 180.30 s | 3.85 s | 11.63 / 12.13 / 24.81 m/s |
| a156cd6f, independent | 174.11 → 171.12 s | 2.98 s | 12.61 / 13.63 / 24.92 m/s |
| c2e6f60b, independent saturated | 195.07 → 195.07 s | 0.00 s | 10.79 / 11.65 / 25.38 m/s |
| 7cf2529d, independent | 187.20 → 183.32 s | 3.88 s | 10.65 / 11.51 / 25.95 m/s |

In the two faster fresh variable-weather cases, 2.6 and 3.8 s were already gained by 6,100 m. Most of that recovery accumulated between 2,000 and 6,100 m, with no need to attack the final bend. Parent qualifying is 2.6–3.5 s faster than official v49 on the fresh Highland tapes, comparable to most of these gains. The latest dry case needed 14.88 s for two grid places. The wetting gain nominally exceeds its next slot by only 0.42 s using the replay delta. Grid projection is withheld because the absolute calibration and changed weather exposure do not support it.

The Parkland qualifying gains reproduced on all three fresh tapes. The identical-grid dry Parkland podium field replay again finished four clean laps in 424.57 s.

[Exact Highland ZIP](../../../state/training/racing-pace-trials/podium-all-maps/qualifying-highland-guarded-grip.zip) · [Qualifying and race receipts](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs)

## Archived Crossover audit

The broad measured-grip strategy ran off around 5,232–5,237 m on both initial Crossover tapes. A separate guarded probe `dc90e751a10cb31a56c484fd94054074f05e6a726e69dda6f7d43810ab24f5ab` preserves the run-up and final bend and activates measured qualifying grip only in the central 135–4,775 m. It completed four clean archived qualifications.

| Tape | Parent → guarded flying lap | Gain |
| --- | ---: | ---: |
| 38333a46 | 154.19 → 149.74 s | 4.45 s |
| 5f1adc98 | 143.22 → 142.87 s | 0.35 s |
| 4b325ddb | 148.54 → 145.67 s | 2.87 s |
| aee8609f | 148.37 → 145.31 s | 3.07 s |

The Crossover package is a local probe pending a fresh tape and its own full race gate. Archived controllers differed from the latest AGX live entry. No qualifying position is forecast from these Crossover tests.

[Exact Crossover probe ZIP](../../../state/training/racing-pace-trials/podium-all-maps/qualifying-crossover-guarded-probe.zip)

The exact Highland/Parkland ZIP passed **18/18** race cases, with the same outcomes and timings as the parent. The Parkland field replay matched sample for sample. No upload occurred. The next official evidence needed is a Highland qualifying lap on this ZIP or a fresh Crossover observation/control export for the separate probe. v49 remains entered.

[Exact race matrix receipt](../../../state/training/racing-coverage/9e809b37a36e916488d32ee4e3f5daf7f390ad5219143f8c77389309c5e3f374/04e707e19dfbb6c9480a93e9165c9bb5b4520032879ee452d8a56e12a07053da/report.json)
