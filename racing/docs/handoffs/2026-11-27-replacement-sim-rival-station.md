# Replacement simulator and recorded rival station

The Comp replay adapter now uses each verified frame’s `car.s` for rival progress and seeds lateral projection from that station. The previous rolling XY hint could get stranded after pit re-entry. An apparently distant rival then stayed out of the driver’s observation even when the collision checker still had its nearby XY footprint. This change is in the replay adapter. The staged release, installed model and tune remain byte-for-byte as supplied.

In the original Highland failure witness, seat 0’s projected station was stuck at 6,645.4 m. On the last three sampled steps, the corrected station matched interpolation of the official tape at 1,203.49, 1,214.85 and 1,226.60 m. The driver now sees seat 0 at gaps of 12.85, 9.71 and 6.64 m. Those observations use the original counterfactual ego path to hold the input constant. They establish that the missing-rival input was repaired.

The regression suite includes a car returning far from its previous projection after the pits, opposite Crossover bridge decks at the same XY, and continuity through the start line and lap wrap. All three adapter tests and 31 related tests passed. The bridge test covers rival observation and lateral projection.

[Adapter](../../coach/racing_traffic.py) · [Regression tests](../../tests/test_racing_traffic.py) · [Official station witness](../../../state/training/racing-pace-trials/podium-all-maps/verified-public-rival-station-witness.json)

## Exact recorded-field results

The Mac physics release is `092fc67f5e103bc512a629aeeca392d659f524e7cfdb934f25c68d42178135f6`. The paired tests used an isolated snapshot with the same model, registry and calibrated tune as that release. The new evaluator fingerprint is `6a84de506d4b43182bb135b018adde001a2a8660684079988609d61e5b50ce8b`. The tested candidate is `e32b02138cd2a8c9a16d323ecca68a02c171289b7963f7e4fc78ea3e27282f95`.

| Recorded field | Exact parent | Exact candidate |
| --- | --- | --- |
| Highland `987ba9d9`, original grid | Seat 6 overlap at 48.97 s, zero completed laps | Identical seat 6 overlap at 48.97 s, zero completed laps |
| Parkland P7 `4d4cf428`, tick 87945 | Four clean laps, 495.57 s, projected P7 | Four clean laps, 490.83 s, projected P7 |
| Parkland wet P9 `9f4b8120`, tick 88359 | Four clean laps, 473.73 s, projected P8 | Seat 1 overlap at 365.40 s, two laps |

The exact Highland pair shares the same samples through the earlier overlap. At the same tick in AGX the corresponding cars were 238.12 m apart. The queue maneuver and previous P4 forecast are unverified with the updated grid replay. The wet Parkland candidate also has an unresolved overlap, with 28.47 m of corresponding separation in AGX. These are modeled overlaps against fixed trajectories.

[Highland corrected pair](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs) · [Pinned matrix and replay driver](../../../state/training/racing-pace-trials/podium-all-maps/updated-sim-validation.py)

The shared Highland queue checkpoint at tick 107411 starts after that earlier overlap and before the queue decision. From there the corrected replay still supports a local queue benefit. The candidate reached 5,250 m at 135.54 s versus 144.97 s and the first crossing at 170.43 s versus 180.53 s. The exact parent stopped on a later seat 8 overlap. The candidate completed four clean, tyre-legal laps in 604.98 s, projected P5 and 40.07 s behind official P3, with 0.22 m minimum peer clearance. This is a checkpoint result, so the original-grid finish remains unverified.

[Corrected queue-checkpoint parent](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/987-092fc67f-parent-station-queue-checkpoint.json) · [Corrected queue-checkpoint candidate](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/987-092fc67f-candidate-station-queue-checkpoint.json)

## Exact replacement matrix

The candidate passed **18/18** solo cases with four clean laps and legal tyres in each. Every row was run afresh under the same pinned simulator and corrected adapter fingerprint. The interrupted pre-fix run is a separate cache key and none of its rows were included. The field failures above still prevent a live race conclusion. No driver upload was made.

[Exact replacement matrix](../../../state/training/racing-coverage/6a84de506d4b43182bb135b018adde001a2a8660684079988609d61e5b50ce8b/e32b02138cd2a8c9a16d323ecca68a02c171289b7963f7e4fc78ea3e27282f95/report.json)
