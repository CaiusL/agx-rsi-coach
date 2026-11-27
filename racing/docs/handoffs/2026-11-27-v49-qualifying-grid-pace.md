# Qualifying pace and the v49 grid

The driver receives and controls each `qualifying` observation. AGX starts it 420 m before the line, then times one flying lap and emits the official grid order. Qualifying conditions can vary by seat because starts are staggered. I used the actual time of each qualifying lap and sampled its own interval from official public weather frames. Seconds to a cutoff indicate how far the actual laps were apart, including weather effects.

| Race | v49 grid | v49 qualifying | Gain needed for next slot | Gain needed to move up two slots | v49 flying-lap wetness |
| --- | ---: | ---: | ---: | ---: | --- |
| 04:08 Highland 0c823264 | P10 | 176.077 s | 4.701 s | 7.065 s | 0–25% |
| 06:10 Highland d8c199e2 | P5 | 187.617 s | 3.435 s | 24.403 s | 50–75% |
| 08:08 Parkland 4d4cf428 | P5 | 99.965 s | 0.374 s | 3.961 s | dry |
| 10:10 Parkland 9f4b8120 | P8 | 126.950 s | 5.714 s | 13.324 s | 80–100% |
| 12:08 Parkland 3c8fb1a8 | P3 | 101.887 s | 0.748 s | 8.294 s | 0–10.5% |
| 14:08 Highland 987ba9d9 | P7 | 170.880 s | 14.530 s | 14.881 s | dry |

Times are Singapore time and use match creation. For the dry 08:08 Parkland race both nearby qualifiers were also dry. For 10:10 Parkland, P7 saw 52.5–90% and P6 saw 77.2–95%. For the latest Highland race, P5 was dry and P6 saw 18.2–50%. The earlier Highland qualifiers also ran in differing conditions. See the audit for the exact windows.

Starting P3 and holding it in the dry Parkland podium race avoided the opening jams. The P7 and P9 finishes began P5 and P8. They lost 18.55 s and 13.45 s by 1,250 m against the podium run, with different wetness. The latest Highland started P7 and lost 19.86 s to P3 through the later opening-lap queue at 5,000–5,500 m. This evidence supports testing qualifying as a way to reduce exposure. It does not show how these same races would have finished from a different grid.

## Candidate and validation

On the exact local 18/18 `22a7639a` baseline, qualifying used fallback limits even though the car has measured lateral and braking capability tables. This candidate enables that existing tyre- and grip-dependent envelope only for Parkland qualifying. Run-up, ERS and all race code remain as before. The broader probe caused track exits on two Highland tapes, so no Highland change is part of the final ZIP. Exact candidate SHA-256 `7d6ad46e73abc96bd421b84160bba57a198c880ebb1edd07b80a390263661b27`.

Each replay starts from that seat's qualifying run-up state and weather, uses qualifying rules, and times the lap from the interpolated line crossing. The Parkland simulation baseline is within 0.92 s of official v49. The simulated gain is applied to the official time for the cutoff projection. Rival times stay fixed under their own recorded conditions.

| Recorded Parkland qualifying | Baseline → candidate flying lap | Clean gain | Projected grid |
| --- | ---: | ---: | ---: |
| 4d4cf428, dry | 100.88 → 91.95 s | 8.93 s | P5 → P3 |
| 9f4b8120, very wet | 126.05 → 104.75 s | 21.30 s | P8 → P5 |
| 3c8fb1a8, dry to light damp | 102.74 → 92.22 s | 10.52 s | P3 → P1 |

The additional 2b235389 and 00bc6fd9 Parkland tapes gained 16.26 s and 11.84 s over the exact local parent, both clean. Minimum road margins were at least 1.09 m across the five Parkland candidate replays. All three fresh Highland qualifiers reproduced the original replay times, leaving its actual grid deficit open. The identical-grid dry Parkland field replay reproduced the exact 424.57 s four-clean-lap parent outcome. The projected starts are qualifying forecasts and do not predict where these AGX races would finish.

[Exact ZIP](../../../state/training/racing-pace-trials/podium-all-maps/qualifying-all-parkland-grip.zip) · [Official cutoff and wetness audit](../../../state/training/racing-pace-trials/podium-all-maps/qualifying-cutoff-audit.json) · [Paired replay receipts](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs)

The exact candidate passed **18/18** race cases with legal four-lap clean results. The dry podium field produced identical samples and crossing times. The new ZIP remains local and v49 remains entered. The next validation is an official Parkland timed lap on this ZIP if a trial is authorized, measuring the actual grid against the recorded forecast while retaining the four-clean-lap race objective.

[Exact race matrix receipt](../../../state/training/racing-coverage/9e809b37a36e916488d32ee4e3f5daf7f390ad5219143f8c77389309c5e3f374/7d6ad46e73abc96bd421b84160bba57a198c880ebb1edd07b80a390263661b27/report.json)
