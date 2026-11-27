# v49 Highland reactivation diagnosis

AGX classified v49 eighth with three laps in [match 0c823264](https://agx.cool/#/matches/0c823264-a9da-41d0-a1ff-1f0429181ff2). The race started dry, peaked at 25.0% wetness, and returned to dry before v49 finished lap one. The archived v49 SHA-256 is `67b8ecf6426f033087955f8a209fbe42a5ca2e95e7031c226c55a659e970ae07`.

## Official timing

- The winner completed four laps at 476.072 s. v49 was at about 4,579 m on lap three with roughly 2.42 km left to start lap four. It completed lap three at 535.387 s and was classified as finished.
- P3 started lap four at 407.433 s, 127.95 s sooner at equal distance. P3 finished four laps at 535.933 s.
- v49 lost 40.04 s, 38.46 s, and 49.45 s against P3 on the first three laps. Both cars spent 34.65 s on one soft-to-medium stop. The official contact with seat 7 came at 170.27 s on lap one near 6,612 m, after early sector losses were already visible.

## Where to test first

The largest supported cause is sustained pace loss. Two repeatable sectors are 4,250–4,500 m (8.79 s over three comparable-wetness passages) and 4,750–5,000 m (8.05 s). The 500–750 m sector cost 11.76 s across all three laps, including 7.77 s across the two comparable-wetness passes.

Start with the 4,250–4,500 m speed target. Replaying the archived driver on lap-three official observations produced a target of 41.16 m/s near 4,250 m and 25.28 m/s near 4,375 m with no rivals reported at those samples. At 4,250 m v49 crossed at 42.70 m/s versus P3's 63.95 m/s. Trace which part of the speed profile binds, then test one change on the dry and damp passes and measure gain across the whole sector. The control trace establishes the cap. The safe speed and contribution of line, tyres, and build still require testing.

## Matched Mac sim

The same archived ZIP and recorded weather in the solo run crossed lap three at 509.57 s, 25.82 s sooner than official v49, and still missed the winner's flag by 33.49 s. Removing the field in the sim leaves a substantial pace deficit. The 25.82 s difference combines traffic and replay error. The recorded-field run terminated on seat 5 contact at 511.02 s, an incident absent from the official result, so it cannot validate finishing rank for this race.

## Local evidence

- [Official sector splits](../../../state/training/racing-pace-trials/podium-all-maps/v49-highland-official-sector-gaps.json)
- [Archived-driver control witnesses](../../../state/training/racing-pace-trials/podium-all-maps/v49-highland-control-witnesses.json)
- [Solo Mac sim](../../../state/training/racing-pace-trials/podium-all-maps/v49-reactivated-highland-solo.json)
- [Recorded-field Mac sim](../../../state/training/racing-pace-trials/podium-all-maps/v49-reactivated-highland-field.json)
