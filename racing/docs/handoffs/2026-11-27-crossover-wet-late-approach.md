# Crossover late-corner braking

Parent `64acac9b4aaf3b5a2d6d37a3852c761e306a06b7390b5ed171fdb5b79af18ff6`. Candidate `aac80290532d277446e73ba0b0e7e9a5f1c7aa6d753c14f007e02cbe5719cf1a`.

The only change adds 0.025 to an existing brake request between 5,130 and 5,200 m in race conditions at or above 85% track wetness, with no throttle and outside the pits. The driver was already braking at 5,156 m and went to full steering by 5,232 m. The change begins before the steering saturates and tapers by leaving the braking window before the apex.

| Recorded-weather solo run | Exact parent | Candidate |
| --- | --- | --- |
| Saturated throughout, 38333a46 | 634.07 s, 4 laps, off-track on lap four at 5,249 m | 633.62 s, 4 clean laps, 0.45 s faster |
| Damp to dry, 5f1adc98 | 514.65 s, 4 clean laps | 514.65 s, 4 clean laps |

The new wet run preserved all the recovered time and was 29.28 s faster than the archived v49 solo run. The historical wet P3 completed three laps, so there is no equal-lap P3 time. In the drying holdout the candidate's solo finish was 9.83 s ahead of official P3. Both are solo timings. Field rank still requires a replay with credible rival interactions.

[Exact candidate ZIP](../../../state/training/racing-pace-trials/podium-all-maps/crossover-late-brake-0.025.zip) · [Wet receipt](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/crossover-late-brake-0.025-38333a46.json) · [Drying receipt](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/crossover-late-brake-0.025-5f1adc98.json)

The drying holdout reproduced the parent telemetry exactly. Both fresh Highland and both fresh Parkland solo regressions reproduced the exact parent's samples and lap crossings. The candidate passed all 18 cases under the current evaluator, with four clean laps and the tyre rule satisfied in every case.

[Exact ZIP matrix receipt](../../../state/training/racing-coverage/9e809b37a36e916488d32ee4e3f5daf7f390ad5219143f8c77389309c5e3f374/aac80290532d277446e73ba0b0e7e9a5f1c7aa6d753c14f007e02cbe5719cf1a/report.json)

Keep this ZIP local. The next executable comparison is to run parent and candidate on the fresh Crossover export from the same verified pre-approach checkpoint, with recorded weather and field. Check front and rear clearance and the next timing line. If a field replay stops early or diverges on rival position, retain the verified solo result and leave the finish-rank verdict open.
