# Parkland pace with the Crossover brake fix

The local hybrid `830350ad92c29ccc06ef8b222e75ef1778ece29928e46831b7cb402dd865ad07` instantiates the archived v49 Driver class for Parkland through the existing per-map loader. The Parkland planning assets are byte-identical in both parents. The bundle retains the newer shared car design, including its 8.5 kg fuel load, and the complete newer Highland and Crossover driver. The benchmark v49 archive specified 9 kg. This configuration isolates the Parkland controller swap within the newer bundle.

| Recording | Exact Crossover parent solo | Hybrid solo | Hybrid versus official P3 |
| --- | ---: | ---: | --- |
| Parkland 4d4cf428 | 463.23 s | 415.42 s | 30.00 s ahead, four laps |
| Parkland 9f4b8120 | 408.00 s | 384.30 s | 27.93 s ahead, four laps |
| Highland 0c823264 | 502.58 s | 502.58 s | 33.35 s ahead, four laps |
| Highland d8c199e2 | 681.50 s | 681.50 s | Official P3 was still running on lap four at closure |
| Crossover 38333a46 | 633.62 s | 633.62 s | Official P3 finished with three laps |
| Crossover 5f1adc98 | 514.65 s | 514.65 s | 9.83 s ahead, four laps |

Every hybrid solo run was four clean laps. Parkland finished within 0.04 s of v49's solo time on both runs. Highland and Crossover reproduced the exact parent telemetry on all four recordings. These are comparisons to official crossing times. They do not establish a finishing rank with rivals. Verified v49 still lost 62.47 s and 75.92 s to P3 in the two actual Parkland races.

A separate one-change probe `ecc097d7604d576d185887c4c06ab9a8e2c3bf95bea739e0eba53c657258ed80` narrows the newer Parkland wet corner reserve to the three archived off-track clusters (around 1,105 m, 2,330 m, and 5,403 m). It ran four clean laps in 455.17 s and 399.92 s, recovering 8.07 s and 8.08 s from the newer parent. That leaves the first run 9.75 s behind official P3 and the second 12.31 s ahead in solo. This isolates part of the newer Parkland pace penalty to the broad reserve.

[Hybrid ZIP](../../../state/training/racing-pace-trials/podium-all-maps/crossover-brake-v49-parkland.zip) · [Narrow reserve ZIP](../../../state/training/racing-pace-trials/podium-all-maps/crossover-brake-parkland-narrow-reserve.zip) · [Replay receipts](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs)

## Full matrix and disposition

The hybrid passed 15/18. Parkland wet, drying, and saturated each had off-tracks. Retain it only as a local pace reference.

The narrower-reserve ZIP passed 18/18 and reproduced the Crossover parent telemetry exactly on both saved Crossover recordings (633.62 s wet, 514.65 s drying) and both Highland recordings (502.58 s dry–damp–dry, 681.50 s damp-to-saturated). Its corresponding equal-lap solo margins were 33.35 s ahead of P3 on dry–damp–dry Highland and 9.83 s ahead on drying Crossover. P3 completed three laps on the other two recordings. No field rank or podium is established.

Four Parkland matrix conditions improved by 9.28–17.47 s. Parkland wetting was 13.03 s slower and took two stops versus the parent's one; the candidate had reached the third crossing 4.77 s ahead before that deficit. The next executable trial is a matched Parkland wetting checkpoint before the additional stop, testing a single safe deferral against the narrower-reserve ZIP. Use wetness, tyre temperature and wear, and preserve an already required dry-compound change. Replay the fresh Crossover race with recorded traffic when the export arrives. AGX remains on v49.

[Hybrid 15/18 receipt](../../../state/training/racing-coverage/9e809b37a36e916488d32ee4e3f5daf7f390ad5219143f8c77389309c5e3f374/830350ad92c29ccc06ef8b222e75ef1778ece29928e46831b7cb402dd865ad07/report.json) · [Narrow reserve 18/18 receipt](../../../state/training/racing-coverage/9e809b37a36e916488d32ee4e3f5daf7f390ad5219143f8c77389309c5e3f374/ecc097d7604d576d185887c4c06ab9a8e2c3bf95bea739e0eba53c657258ed80/report.json)
