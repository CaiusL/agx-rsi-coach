# Dry Highland forced-control fidelity

I initialized the harness's Mac physics from the verified v49 observations near 2,049 m in official match 0c823264. The exact v49 design and the observation's current compound were used. Each run applied the official `applied_action` for its two 60 Hz ticks, with the official weather and no state corrections after initialization. The six-second windows had uninterrupted actions, less than 2.5% wetness, no pit activity, and no rival from 25 m behind to 100 m ahead. Hidden initial tyre core temperature and aero actuator position were reconstructed by the harness convention, so the residual includes initialization and physics.

Each tuple is simulated minus official speed (m/s), lateral offset (m), and elapsed time at the same station (s). A negative time means the simulation reached the station earlier.

| Horizon | Lap 2 on softs | Lap 3 on mediums |
| --- | --- | --- |
| 0.5 s | +0.177, +0.0003, −0.0008 | +0.166, −0.0011, −0.0007 |
| 1 s | +0.277, +0.0025, −0.0027 | +0.268, +0.0036, −0.0025 |
| 2 s | +0.421, −0.0013, −0.0106 | +0.434, +0.0103, −0.0104 |
| 3 s | +0.837, +0.0685, −0.0325 | +0.859, +0.0936, −0.0327 |
| 4 s | +1.665, +0.388, −0.0935 | +1.702, +0.431, −0.0944 |
| 5 s | +3.217, +1.631, −0.1997 | +3.255, +1.665, −0.2018 |

The signs and sizes agree across compounds. The model already runs 1.13 m ahead after 3 s. Near the first apex at 4 s it stays in third gear while AGX has downshifted to second. At 5 s it is roughly 4.3 m ahead with a 1.6 m lateral error. Gear divergence accompanies this error, so the result alone cannot tell whether shift timing caused it.

The prior two-approach reserve candidate gained only 0.035 s at the first downstream line and lost 0.050 s by 2,975 m. That gain is comparable to the forced-control error already at 3 s, and smaller than the 0.09–0.20 s error through turn-in. The short replay can localize braking behavior, but it cannot resolve an upgrade that small at the downstream timing line. Stop this candidate branch before promotion.

[Forced-control script](../../../state/training/racing-pace-trials/podium-all-maps/highland-v49-forced-braking.py) · [Exact receipts](../../../state/training/racing-pace-trials/podium-all-maps/highland-v49-forced-braking.json) · [Prior candidate evidence](2026-11-27-highland-dry-brake-headroom.md)

## Common-driver command on the official states

The exact common ZIP `8dca6d9f` requests 20.9% and 21.5% brake at the same starting observations, versus official applied 13.0% and 15.5%. The command comes from two steps in `Driver.act`: the tracking-error multiplier reduces the preview target from 85.90 to 78.19 m/s on lap two and from 82.99 to 75.48 m/s on lap three. The slope of the speed envelope then contributes −19.09 and −13.51 m/s² of feedforward before the pedal calculation. On lap two, the target still exceeds the car's speed, and the negative feedforward is what commands braking. On lap three the target is also below actual speed. The longitudinal traffic guard allows 94.63 and 98.38 m/s and is inactive for these decisions.

The next calibration should measure same-tick wheel angle, longitudinal deceleration and shift completion for the 3–5 s turn-in interval, using another verified dry run if available. If that reproduces the response or reduces the timing residual below a measured gain, use the tracking-error multiplier and feedforward as distinct one-change tests with the existing road and grip checks. No candidate was promoted. v49 remains entered.

[Exact common-driver binding trace](../../../state/training/racing-pace-trials/podium-all-maps/highland-common-brake-limit.json)
