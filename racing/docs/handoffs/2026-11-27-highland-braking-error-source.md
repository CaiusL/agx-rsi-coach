# Dry Highland braking error decomposition

I repeated the same exact v49 applied-control runs from the official soft and medium approaches near 2,049 m, and used the dry Parkland podium recording as an independent holdout. Each diagnostic started with the published car state. I compared ordinary replay, replay with official measured wheel angle interpolated between exports, replay with the official gear sequence substituted, and a sensitivity run scaling positive brake input by 1.035. Substituting gear approximates torque-cut timing from the 30 Hz observation boundary. None of these arms modified the installed Mac evaluator.

The ordinary steering model already reproduces the recorded wheel angle with a mean absolute error around 0.000003 rad. Forcing the observed angle changed 5 s Highland speed error by less than 0.01 m/s. It reduced the lateral error by about 0.11 m, leaving about 1.55 m. Forcing the observed gear sequence alone made the positive speed residual about 0.19 m/s larger on both compounds. Shift differences began intermittently at 1.23 s on softs and 1.83 s on mediums, after measurable speed drift had begun. At 4–5 s the model was generally one gear higher. The substitutions do not support wheel angle or gear timing as the primary source of the Highland speed drift.

The larger supported discrepancy is in the longitudinal braking response. At 3 s the simulated deceleration on the two Highland runs was about 0.66–0.67 m/s² weaker than AGX, despite applying the same action. A small brake increase reduced the longitudinal and lateral drift on both Highland runs.

| Five-second comparison | Speed residual | Station residual | Lateral residual |
| --- | ---: | ---: | ---: |
| Highland soft, ordinary | +3.22 m/s | +4.30 m | +1.63 m |
| Highland soft, brake sensitivity | +2.07 m/s | +0.99 m | −0.17 m |
| Highland medium, ordinary | +3.26 m/s | +4.35 m | +1.66 m |
| Highland medium, brake sensitivity | +2.10 m/s | +1.03 m | −0.16 m |
| Dry Parkland holdout, ordinary | +1.91 m/s | +9.98 m | −1.94 m |
| Dry Parkland holdout, brake sensitivity | +1.60 m/s | +8.87 m | −2.18 m |

On Highland the sensitivity arm still overran the official station by enough to reach it about 0.04 s early after 5 s. This is slightly larger than the earlier driver's 0.035 s gain at the first exit. The holdout improved longitudinally and worsened laterally. This supports under-deceleration as part of the symptom, but does not establish a transferable brake multiplier or distinguish delivered brake torque from combined-slip tyre forces and hidden actuator state. The verified export supplies steering, gear and acceleration, but no measured per-wheel delivered brake torque or tyre-force trace for that distinction.

Keep the existing evaluator and official v49 entry. Pause the pace correction until authoritative telemetry or a matched reconstruction can isolate the longitudinal force discrepancy and reproduce the independent holdout without degrading lateral path. No production physics or driver files changed.

[Diagnostic script](../../../state/training/racing-pace-trials/podium-all-maps/highland-forced-error-decomposition.py) · [Per-tick receipts](../../../state/training/racing-pace-trials/podium-all-maps/highland-forced-error-decomposition.json) · [Prior calibrated horizons](2026-11-27-highland-forced-braking-fidelity.md)
