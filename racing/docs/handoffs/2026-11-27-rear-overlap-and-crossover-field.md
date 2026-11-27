# Rear overlap and Crossover field replay

## Parkland

The search checked 19 hash-verified own-seat exports, seven Parkland, six Highland and six Crossover. It followed a faster rival from a closing approach on lap two or later to a longitudinal gap of at most 6 m and lateral separation of at most 2.6 m within five seconds. This is a proximity filter. The full official frames supply the footprint geometry. The search covers recorded rivals around each observed seat.

One encounter passed the filter. In wet P9 race `9f4b8120`, at 21.3% wetness on lap two, seat 1 closed from 10.70 m behind at 2,169 m. It was 32.61 m/s faster. Our offset changed from −5.85 to −6.01 m while the rival moved from −2.53 to −3.47 m. The rival reached 2.43 m behind and 2.53 m to the side. The published poses gave 0.285 m minimum swept clearance through this encounter. This was a clean overlap around 2,180 m.

From official tick 85881, both exact ZIPs used the full recorded field and reached 2,200 m at the same sampled 191.7 s and 2,500 m at 203.8 s. Both cleared the real catch. Both later overlapped the simulated seat 1 trajectory after two completed laps at about 365 s. The corresponding official cars were about 30 m apart at that later tick. There was positive road margin throughout both runs. The replay supplies no evidence of a downstream pace gain from a different positioning decision at the real overlap.

The clean encounter is a chicane with our car already near the left edge and the rival approaching from its right. It does not exercise the unresolved late lap-four case around 4,267 m, where the faster recorded car approaches on nearly the same lateral line. In the existing P7 paired checkpoint, the faster pack ZIP still saves 23.95 s and one projected place with four clean laps. In the existing P9 adverse checkpoint it reaches three laps and stops on simulated seat 5 contact. A comparable recorded catch that sustains closure into the 4,260–4,420 m bend, or a responsive field validated against such a catch, is the next test for that branch.

[Verified search and observed paths](../../../state/training/racing-pace-trials/podium-all-maps/all-map-rear-overlap-search.json) · [Qualifying-only chicane replay](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/9f4b8120-real-chicane-overlap-isolated.json) · [Pack chicane replay](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/9f4b8120-real-chicane-overlap-pack.json) · [P7 and P9 controls](2026-11-27-qualifying-only-race-risk.md)

## Saturated Crossover

Tested the exact `aac80290` ZIP’s +0.025 late braking change against its exact `64acac9b` parent, from three official 5,000 m checkpoints in the archived saturated race `38333a46`. The weather and every recorded rival were retained. The original solo test had gained 0.45 s and eliminated a road exit. These tests measure whether that change holds through the next section and to the flag.

- **Lap one approach, tick 104958:** The candidate reached 5,400 m 0.10 s later on the sampled clock. The parent reached the deadline clean with three completed laps. The candidate stopped after three laps on a later simulated seat 0 overlap, when the corresponding official clearance was 38.64 m.
- **Lap two approach, tick 115872:** Both reached 5,250 m at the same sampled 338.93 s. The candidate stopped after two laps and the parent after three on separate simulated overlaps with seat 0. The official cars were 65.34 m and 39.19 m apart at the corresponding ticks.
- **Lap three approach, tick 127810:** Both reached 5,400 m at the same sampled 542.6 s and the flag clean with three laps. The candidate covered about 0.5 m more by the deadline. The fixed-field result stayed P6 in both arms.

The adjustment delivered no repeatable race pace gain. The later overlaps limit what can be inferred about actual traffic safety. The archive’s official P3 completed three laps, so these comparisons also supply no four-lap podium result. Retain the verified solo correction as evidence and use a fresh Crossover field export for the next matched race-mode pace test. The exact `aac80290` solo matrix is already 18/18. No driver was promoted and no new upload was made.

[Exact Crossover field receipts](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs) · [Exact ZIPs and prior solo results](2026-11-27-crossover-wet-late-approach.md)
