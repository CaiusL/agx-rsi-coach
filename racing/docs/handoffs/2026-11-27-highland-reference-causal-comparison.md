# Highland speed reference and remaining pace

Keep the existing successor behavior at 650 m. The exact `04e707e1` ZIP already interpolates over the dip in the old Highland reference and combines its reference with newer grip and braking planning. The v49-only reconstruction confirms that the old dip causes real pedal and sector differences. It is a local causal experiment.

## Identical pre-braking checkpoints with recorded traffic

The v49 control ZIP used four clear, dry P3 passages from two official races. It took the lower observed speed at each station, filtered pit, traffic, slow and incomplete samples, capped the correction by the car’s calculated pace and curvature limits, and faded the correction out by 8% wetness. The existing braking planner and traffic checks still ran. Its SHA-256 is `92009a29a0d1a749319aaba81027b70f9dc605e7ac59f8d9f306d04e3d589399`.

| Official checkpoint | ZIP | Speed at 650 m | Race clock at 750 m | Race clock at 1,250 m |
| --- | --- | ---: | ---: | ---: |
| 987ba9d9 lap 1, tick 102539 | v49 | 16.17 m/s | 28.70 s | 39.48 s |
| | v49 reconstructed | 48.06 m/s | 25.98 s | 36.65 s |
| | 04e707e1 | 79.45 m/s | 24.79 s | 34.94 s |
| 0c823264 lap 3, tick 116180 | v49 | 16.59 m/s | 385.85 s | 396.73 s |
| | v49 reconstructed | 47.90 m/s | 383.27 s | 394.06 s |
| | 04e707e1 | 59.71 m/s | 383.04 s | 390.97 s |

The isolated correction saved 2.83 s and 2.67 s by 1,250 m. On the 987ba9d9 checkpoint its 0.33 s lead at the first lap line had disappeared by the second. Both v49 arms later stopped on simulated contact in both dry recordings. The 04e707e1 arm from 987ba9d9 tick 102539 started lap four at 480.18 s, **46.68 s before the winner’s flag**. It ran clean to closure at 632.15 s, roughly 29.5 m short of completing lap four. Official P3 completed four laps in 564.91 s. On 0c823264, the successor stopped after two completed laps on a simulated seat 5 overlap at 511.72 s. The corresponding official cars were separated by 21.82 m.

From the original grid in 987ba9d9, v49, reconstructed v49 and 04e707e1 reached 650 m at 16.17, 47.96 and 71.07 m/s, respectively. Their 750 m clocks were 28.32, 25.59 and 24.14 s and their 1,250 m clocks were 39.10, 36.30 and 34.93 s. They all stopped on later simulated contact after zero, two and two completed laps, respectively. The successor’s lap-four start from the checkpoint did not reproduce from the grid.

The saturated d8c199e2 checkpoint gave identical 742.30 s four-lap results for the v49 pair. The newer build finished four clean laps in 717.83 s. Official P3 completed three laps, so these four-lap timings yield no equal-distance P3 gap. Same-observation tests on the v49 pair changed dry, clear controls and found no command differences in wet, close-blocked, Parkland and Crossover samples. These are cross-map control regressions. The isolated experiment did not advance to a new 18-case matrix.

[Reference reconstruction and donors](../../../state/training/racing-pace-trials/podium-all-maps/highland-reference-reconstruction.json) · [Control regression receipts](../../../state/training/racing-pace-trials/podium-all-maps/highland-reference-control-regressions.json) · [Interpolated splits](../../../state/training/racing-pace-trials/podium-all-maps/highland-successor-sector-times.json)

## Remaining successor loss

The exact successor was started before braking from 2,000 m and 4,000 m official checkpoints. Sector gaps compare elapsed time between the same two stations against each recording’s official P3. Initial absolute clock gaps are excluded. Entry speeds, downstream traffic and car setups can differ.

| Sector | 987ba9d9 lap 1 | 987ba9d9 lap 2 | 0c823264 lap 3 |
| --- | ---: | ---: | ---: |
| 2,250–2,500 m | +1.12 s | | −0.15 s |
| 4,250–4,500 m | +1.29 s | +0.37 s | −0.18 s |
| 4,500–4,750 m | +1.40 s | −0.70 s | +1.49 s |

The 2,250 m and 4,250 m gaps shrink materially from v49’s repeatable official losses of about three seconds. The successor’s largest sampled deficits occur on the first lap and reverse on the independent 0c823264 passages. Past 4,500 m, the two losses also have a faster intervening holdout. The successor already uses an observed dry speed profile constrained by its own lateral grip on these sections. Available checkpoints do not isolate a new binding reference error. The exact successor stopped on later simulated overlaps in all five of these sector runs. Over the first five seconds near 2,050 m, prior forced-control tests measured +3.22–3.26 m/s speed error and roughly +4.3 m station error. That uncertainty and the wider variation among these windows limit the case for a new targeted correction.

Keep the current successor locally and leave v49 entered. The next useful Highland evidence is a verified official observation/control export on the exact successor or a short replay with measured longitudinal and lateral fidelity at its first sustained clear-air deficit. That would let us attribute a recurring loss and measure whether a correction carries through the third crossing and four-lap P3 finish. No live publication was made.

[Matched race receipts](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs) · [Prior braking fidelity study](2026-11-27-highland-braking-error-source.md)
