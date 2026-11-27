# Highland fresh P6 holdout

In official `987ba9d9`, exact v49 started P7 and finished P6 with three laps in 549.01 s. The winner completed four laps at 526.86 s. v49 was at 6,318 m on lap three, about 681 m short of starting lap four. It crossed that line 22.15 s too late. P3 entered lap four at 401.25 s and completed it in 564.91 s. The equal-distance deficit to P3 was 147.76 s at the third crossing, with approximately 75.3 s already lost on lap one. All three cars had the same 34.65 s soft-to-medium service. v49's stop was a lap earlier than P3's and it logged no contact or retirement. Rain began 170.85 s after lights out, late in v49's opening lap, and on-track wetness peaked at 30%.

At 5,000–5,500 m on lap one, v49 lost 19.86 s to P3 at matched endpoint wetness, with a visible pack travelling mainly 17–19 m/s. It repeatedly accelerated on the side but dropped back to the pack speed. Alongside spacing was often about 2.7 m, close to the driver's sweep threshold. This traffic section explains a material part of the opening loss but cannot explain the whole race. On lap two, a further 3.17 s went away at 4,250–4,500 m with clear endpoints and wetness within 6 percentage points. Endpoint clearance does not guarantee the whole section is traffic-free.

Across the three fresh v49 Highland races, 500–750 m repeatedly loses 3–5 s per passage. It appears both in traffic and on comparable clear passages in the other two races. The broader 4,250–4,500 m loss also recurs in the dry/damp races, with much smaller losses in the saturated race. The evidence supports a combination of repeated entry/exit pace and episodic traffic, instead of a single damage or pit-service explanation.

## Exact matched grid holdout

| Archive | Solo | Fixed official field |
| --- | --- | --- |
| v49 `67b8ecf6` | Three crossings by closure, third at 511.48 s, 15.38 s before the winner's flag. No simulated incident. | Seat 2 contact at 81.00 s before lap one. |
| Common `8dca6d9f` | Four clean laps in 525.90 s. Lap four started at 380.43 s. | Seat 8 contact at 370.27 s after two laps. |
| Later pack `22a7639a` | Same 525.90 s and lap crossings as common, 39.01 s inside official P3. | Same contact and crossings as common. |

The local packages are identical on Highland in this holdout because the late pack changes were scoped to Parkland. The solo time would clear the flag and P3 pace. The fixed-field replay does not establish a podium or clean actual-field finish. Neither simulator grade substitutes for the official P6 result.

[Official AGX race](https://agx.cool/#/matches/987ba9d9-99d4-4cb4-997a-2996dcf46957) · [Three-race section audit](../../../state/training/racing-pace-trials/podium-all-maps/highland-fresh-repeated-splits.json) · [Exact matched runs](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs)

## First-lap pack changes

I replayed both from the same official pre-pack state at tick 108941 (4,850 m). Extending the proven Parkland pack rollout to this Highland region (`bf1698fc4332e471b1f01925169b1acd66d3f162c408071c48e559ce3ae27f2b`) produced identical samples, lap times and contact.

A separate corridor trial (`03f8bc6f9dd5e66544b8abe7afda7b87ef5555e15a101ade86d58ef2527ed6ce`) used the current side of the observed pack, targeting 3.85 m separation while checking bounds, other nearby cars and projected path risk. It kept the existing emergency stop and rejoin checks. The candidate reached 5,500 m about 2.50 s sooner and saved about 2.70 s through 5,000–5,500 m. By the end of lap one it was 0.42 s slower, and after the second crossing it was 4.02 s slower. Its recorded-field contact arrived later but still ended the replay after two laps. Both arms stopped on seat 2, with hundreds of metres of separation between the original official cars at those instants. The model samples are useful up to the downstream line and provide no clean finish verdict.

No new candidate advances. Keep the 18/18 local reference and v49 on AGX. The next worthwhile test needs a supported field reconstruction through the initial queue and the later pit approach. A checkpoint that includes the entire queue and rejoin is essential. A sector improvement alone did not retain time to the next crossing.
