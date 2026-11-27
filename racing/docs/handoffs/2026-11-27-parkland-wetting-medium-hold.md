# Parkland wetting medium-tyre hold

Parent SHA-256 `ecc097d7604d576d185887c4c06ab9a8e2c3bf95bea739e0eba53c657258ed80`. Candidate SHA-256 `8dca6d9fc72797cfeedefdd94abd4b63ac5585795a8d8c5359f4bde01084ef29`.

The original code requested soft tyres as soon as a wet Parkland race reached the next pit entry on mediums. The agreed change keeps mediums in service as long as the car has made exactly one stop, both compounds have already been used, the surface is at or below 70% wetness, minimum tyre temperature is at least 44°C, maximum wear is below 22%, and neither axle is sliding. The ordinary pit decision resumes if any condition stops holding.

## Shared decision and outcome

The matched wetting simulations followed the same state up to the pit decision. At tick 19866 both had identical observed car and weather state and the parent began indicating the intended soft switch. At the parent's first actual request, tick 19872, the track was 62.41% wet, rain intensity was 1.0, tyre temperatures were 55.70–67.57°C, and maximum wear was 3.29%. Soft and medium use were both already recorded. Captured trajectories first diverged at 334.3 s near pit entry.

| Wetting matrix profile | Parent | Hold mediums |
| --- | ---: | ---: |
| Stops | 2 | 1 |
| Third crossing | 338.08 s | 335.43 s |
| Finish | 470.43 s | 446.52 s |
| Lap count and legality | 4 clean, legal | 4 clean, legal |

Holding mediums improved the race by 23.92 s and was 10.88 s quicker than the earlier pre-narrowing `aac80290` ZIP on this same profile. The synthetic wetting case has a race deadline and no official leader flag. Its finish times measure paired pace under the prescribed weather and make no field rank claim.

[Exact candidate](../../../state/training/racing-pace-trials/podium-all-maps/parkland-wetting-medium-hold.zip) · [Traced parent](../../../state/training/racing-pace-trials/podium-all-maps/parkland-wetting-parent.json) · [Traced candidate](../../../state/training/racing-pace-trials/podium-all-maps/parkland-wetting-candidate.json)

## Validation

The exact candidate passed 18/18. Parkland wetting was the only matrix case with a different elapsed time. At the end of that race, wetness had reached 84.1% and minimum road clearance was 1.29 m.

An independent synthetic ramp 8% slower than standard reproduced the gain. The candidate ran 444.22 s with one stop versus 468.63 s with two, both four clean laps. An 8% faster ramp ran four clean laps in 449.13 s for both arms with one stop. The fresh Parkland recordings `4d4cf428` and `9f4b8120`, plus archived wet `00bc6fd9`, all matched the parent sample for sample. Those official-weather holdouts cover unchanged decisions. They lack the second-stop event, so the held-medium benefit is verified only in the synthetic wetting runs.

The next evidence needed is an official Parkland export with a medium-to-soft pit decision after both compounds have been used, such as the archived `5f2ea146` event. Its historical summary is present, but the exact observation and field tape are absent locally. Once available, pair both ZIPs from the same official pre-entry checkpoint and compare clearance, tyre state and progress against P3 at closure. AGX remains on v49.

[Exact ZIP matrix](../../../state/training/racing-coverage/9e809b37a36e916488d32ee4e3f5daf7f390ad5219143f8c77389309c5e3f374/8dca6d9fc72797cfeedefdd94abd4b63ac5585795a8d8c5359f4bde01084ef29/report.json) · [Ramp receipts and replay evidence](../../../state/training/racing-pace-trials/podium-all-maps)

## Official Parkland holdout recovered

The AGX archive for `5f2ea146-c7a8-4afc-8d9e-79ea42c09f8e` supplied the complete verified seat 9 observations, public events, static metadata and field frames. The official driver was a separate build, SHA-256 `f3d8128136b16436b75a7c90be657a23af744f4c6903090cff33d18daec4651a`. It finished P6 with four laps in 475.89 s. It requested softs at tick 90357 while running mediums at 64.01% wetness, with minimum tyre temperature 61.60°C, maximum wear 3.18%, and no axle sliding. AGX logged the stop at 347.58 s.

Both local ZIPs replayed from official tick 90241, at 5,442.5 m on lap three, using the same weather and fixed recorded opponent trajectories. At the winner's 406.60 s flag, the hold candidate was at 2,961.9 m on lap four, 1,320.5 m ahead of the modeled parent. Official P3 was already at 4,196.9 m, leaving the candidate about 1.24 km behind at the flag. The flag stations use the first nearby recorded samples. The candidate started lap four at 348.82 s versus 351.48 s for the parent.

The field candidate's run stopped on seat 8 contact at 449.07 s after its earlier progress put it in different traffic. The original official seat 9 was 1.14 km from seat 8 at that same tick. This is a contact in the fixed-field counterfactual, with the rival response and finish result unverified. The modeled field parent also fell short of reproducing the four-lap official result and was about 373 m short of the line at closure.

The hold candidate in solo completed four clean and legal laps in 461.85 s, 25.62 s behind official P3. The paired solo parent had three laps at closure. The historical replay supports a material progress gain before the contact, with an unresolved clean field finish.

[Official match](https://agx.cool/#/matches/5f2ea146-c7a8-4afc-8d9e-79ea42c09f8e) · [Verified export](../../../state/training/racing-pace-trials/podium-all-maps/historical-pit-export) · [Matched replay receipts](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs)

Keep `8dca6d9f` local and v49 entered. Next, use a fresh Crossover export for the pending paired field comparison, or a qualifying Parkland export to test whether the flag gain survives traffic without a modeled contact.
