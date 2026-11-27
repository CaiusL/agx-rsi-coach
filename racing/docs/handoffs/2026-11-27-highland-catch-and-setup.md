# Highland lap-four catch and dry setup isolation

The actual wet Highland seat 3 observation tape has **zero rivals between 16 m behind and 85 m ahead** in all 974 callbacks through 2,375–3,325 m on lap four (ticks 158527–160473). The slower seat 8 encounter was created when the common driver reached that section earlier in the recorded-field simulation. Neither an inside nor an outside pass can be exercised from the official pre-catch state because no competitor is there to pass. A checkpoint from the counterfactual run or a different official encounter would be needed to compare two passing lines with meaningful rival clearance. The previous candidate driven from the grid proposed neither side often enough to change any captured sample. Treat that modeled loss as a hypothesis.

The dry-tape P3 car publicly carried 20 kg ballast and 24/26 wings. The common local candidate `8dca6d9f` still carries 40 kg ballast and 20/22 wings, like v49, with a shared sealed 8.5 kg fuel setup versus v49's 9 kg. The matched replay starts both arms at the same official 9 kg observation. A prior 20 kg Crossover trial was 2.43 s slower with more sliding. It is evidence against a general benefit, while dry Highland is an independent comparison.

I tested one design field at a time on the exact common driver, preserving its driving logic and planning assets. These are setup-only changes with the existing controller, so a different result after redesigning the plan would need its own experiment.

| Dry-to-damp Highland solo | Four-lap time | At winner's flag on lap four | Finish fuel | Outcome |
| --- | ---: | ---: | ---: | --- |
| Common parent | 502.58 s | 5,332 m | 3.68 kg | Four clean laps |
| 20 kg ballast | 502.95 s | 5,304 m | 3.72 kg | Four clean laps, 0.37 s slower |

The 20 kg arm also reduced minimum simulated road margin from 0.87 to 0.68 m. The data do not support carrying that change to the Parkland podium control.

The separate rear-wing-only 26 arm kept 40 kg ballast and front wing 20. It finished four clean laps in 503.02 s, 0.43 s slower than the parent, with 3.66 kg fuel and a 0.92 m minimum road margin. At the flag it was at 5,301 m on lap four. Neither setup recovered time or progress.

- Ballast-only ZIP SHA-256 `ce49715de7255435a8b9f8cb7a629e023fdb8af6fc4cdea99b92eb8a627719fd`.
- Rear-wing-only ZIP SHA-256 `c7ea78aa042c3ae37ad07419c3a976768fd865d48eed5f4ac6682823b7e3ac36`.

[Matched setup receipts](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs) · [Prior wet Crossover ballast comparison](2026-11-26-wet-crossover-astra-review.md)

## 20 kg holdouts

The exact 20 kg ZIP stayed clean for four laps in the three independent runs. It ran 424.48 s against the recorded Parkland podium field, 0.07 s faster than the common parent and 4.96 s inside official P3's time. This remains a fixed-field timing comparison. It ran 682.35 s in damp-to-saturated Highland solo, 0.85 s slower, and 636.88 s in saturated Crossover solo, 3.27 s slower. Neither setup earned a gate run. Keep the existing 18/18 common ZIP locally and v49 on AGX.

The next executable passing test needs a verified Highland pre-catch checkpoint with a rival in range, ideally a fresh official replay. Branching from the modeled seat 8 encounter can test feasibility, with a fixed-field qualifier. The official lap-four window in d8c199e2 only supports a clear-air comparison.
