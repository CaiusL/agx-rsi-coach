# Parkland braking and Highland steering comparisons

In dry Parkland `3c8fb1a8`, v49 was official P3, so its own dry lap is the reference and P2 provides an independent comparison. The other two races use each race's actual P3. Positive splits are seconds lost on the opening lap, followed by laps two through four.

| Comparison | 1,000–1,250 m | 2,250–2,500 m | 2,500–2,750 m |
| --- | --- | --- | --- |
| Dry podium vs P2 | +0.52, +0.01, +0.05, −1.50 | −0.26, +0.22, −0.09, −0.56 | −0.07, −0.02, 0.00, −0.26 |
| P7 vs P3 | +13.64, +1.82, +1.48, −1.57 | +2.01, +0.09, +2.06, +1.42 | +1.70, −0.29, +1.81, +1.82 |
| P9 vs P3 | +5.52, +0.17, +0.61, +0.42 | +4.44, +0.38, +0.42, +0.44 | +2.45, +1.26, +0.72, +0.99 |

The dominant Parkland loss remains the traffic-heavy opening. On podium lap three at 2,550 m, v49 had full throttle at 56.98 m/s and held a 6.55 m offset. Dry P9 lap three reached the same station at 56.0 m/s, also full throttle with a 6.61 m offset. By 2,650 m the dry podium car carried 54.42 m/s and had turned toward centre (2.45 m offset), while the P9 car carried 41.77 m/s farther outside at 4.97 m. P9's P3 reference was doing 56.31 m/s at about 9% wetness and already offset 2.72 m. Approach pace and surface alone cannot explain the resulting loss. The official P3 split was 4.85 s, against v49's 5.57 s.

On re-running exact observations through the newer common driver, the free pace was 70.14 m/s at 2,556 m, while the swept stopping guard held the target at 53.30 m/s and demanded about 18 m/s² deceleration. The official frame snapshot showed no rival in the first 55 m at 2,550 m, but the driver's longer prediction raised a possible conflict about 2.3 s ahead. The trial shortened the preview only on an aligned, clear, dry-to-damp lane (SHA-256 `a40caffe19a943a4261a96bc9e29b500ea0adfa508a78aaa3a69646b38e4eacf`). It did not change the tested observations. From official tick 93545, both arms took 5.54 s for 2,500–2,750 m and finished four clean laps in 475.87 s, 63.64 s behind official P3 in this checkpoint replay. Preserve the clean dry route and keep the stopping guard. The next Parkland decision needs a longer-range rival pose and projected clearance audit.

## Dry Highland

On official lap three at 4,150 m, v49 was braking at 67.87 m/s while P3 carried 80.36 m/s at full throttle. Both were dry and lacked nearby rivals in the sampled window. At 4,250 m the speed was 42.49 versus 63.77 m/s and P3 was already 5.76 m right of centre versus v49's 0.01 m. By 4,350 m P3 had crossed to −4.44 m, while v49 remained near centre. Official 4,250–4,500 m was 8.76 s versus 5.60 s. This supports looking at the timing of the steering through the linked corners.

The one-change trial enables existing fractional steering lookahead at 4,200–4,540 m through the dry Highland bend, with the original condition that no rival is nearby (SHA-256 `530789c99fc445b46ced6b0c648dfecf4d99d47282087bb8ccc478ab3c6b8479`). At official checkpoint tick 121430, the change saved 0.91 s from 4,250 to 4,500 m (6.07 versus 6.97 s), still 0.47 s slower than P3's official sector. The checkpoint parent ran off at 4,485 and 4,495 m. The trial cleared the sector on track and did not log those excursions, but later stopped on simulated seat 5 contact at 511.05 s. The official car did not suffer that contact.

[Parkland official trace](../../../state/training/racing-pace-trials/podium-all-maps/parkland-official-power-recovery-trace.json) · [Highland official trace](../../../state/training/racing-pace-trials/podium-all-maps/highland-official-dry-lookahead-trace.json) · [Matched controls](../../../state/training/racing-pace-trials/podium-all-maps/parkland-clear-preview-paired-controls.json) · [Paired replay receipts](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs)

The same fractional-lookahead ZIP finished four clean laps from the grid without peers in 502.63 s versus the 502.58 s common parent. The sum of sector savings across the laps was 0.01 s. The earlier 0.91 s checkpoint gain did not transfer. A second independent line-only probe `1d465e8cb10e2e0a5b9f09d9f85df44cbc0f7272fa97293c9d0f5f939f17bb7a` tried a tapered offset of at most 1.05 m in the direction of P3's linked-corner line with the original road and traffic bounds. It finished four clean laps in 502.60 s. Minimum road margin increased from 0.87 m to 1.24 m, but sector and whole-race pace were essentially unchanged.

Keep `8dca6d9f` as the local 18/18 reference and v49 on AGX. No change earned a replacement or a matrix run. The next Parkland test should reconstruct the specific rival and swept footprints for calls 93665–93745, then test earlier lateral setup only if a measured clear route remains. The current dry Highland common driver already beats official P3's 5.60 s lap-three sector in solo (4.83 s), so the recorded-state deficit is a distinct problem from common-driver solo pace.
