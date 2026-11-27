# Parkland swept-lane and exact-package audit

## 2,556 m Parkland encounter

At tick 93705 of official P9 recording `9f4b8120`, the car was doing 54.90 m/s at +6.60 m lateral offset. Seat 3 was 88.16 m ahead at 36.42 m/s and seat 7 was 140.25 m ahead at 37.60 m/s. Re-evaluating the common driver's emergency-stop geometry shows seat 3 binding the 53.30 m/s cap. Its first predicted overlap is 1.8 s ahead, at 2.70 m lateral separation. The reported 2.3 s diagnostic was the later seat 7 overlap, not the first constraint.

I tested the current goal and ±1.5 m and ±3.0 m goal shifts using the original steering slew, road bounds and stopping guard on recorded observation calls from 2,469 to 2,591 m. All five had the same cap at 2,556 m. The larger outside shift released seat 3 only at the last sample, after the braking began, and still had a seat 7 conflict. The actual seat 3 stayed moving, 68.3 m ahead at the first projected overlap time and 66.1 m ahead 0.5 s later. That actual path describes what happened with v49 braking. It is not evidence of a clear counterfactual lane if the car maintains full speed.

There was no supported controller branch to exercise across the two negative races and the podium holdout. The previously tested safe preview change had identical controls and downstream time. Keep the stopping guard and preserve the podium case. A paired test needs a pre-corner trajectory that stays clear of both rivals through the linked turn under braking and road constraints. The existing lateral shifts do not supply that.

[Five-way reviewed lane trace](../../../state/training/racing-pace-trials/podium-all-maps/parkland-swept-lanes.json) · [Prior paired preview result and live Parkland splits](2026-11-27-parkland-recovery-highland-lookahead.md)

## Exact package comparison

All matrix deltas below use the same evaluator and sum each map's six existing profiles. They are scenario time differences, not expected AGX gains. Failed profiles can complete faster, which is why a package with failed cases cannot establish a clean pace gain.

| ZIP prefix | Clean matrix | Parkland delta vs common | Highland delta | Crossover delta |
| --- | ---: | ---: | ---: | ---: |
| Common 8dca6d9f | 18/18 | — | — | — |
| Earlier narrow reserve ecc097d7 | 18/18 | +23.92 s | 0 | 0 |
| Crossover-brake parent aac80290 | 18/18 | +59.40 s | 0 | 0 |
| Combined parent 64acac9b | 18/18 | +59.40 s | 0 | 0 |
| v49 Parkland hybrid 830350ad | 15/18 | Faster but three off-track failures | 0 | 0 |
| Live v49 67b8ecf6 | 11/18 | Several faster solos and failed cases | Slower in wet race receipts | Wet and drying replays unclean |

The hybrid recovers the v49 Parkland solo timings and matches the common Highland/Crossover controller, but failed Parkland wet, drying and saturated. Live v49 was 3.28 s quicker in the dry Parkland fixed-field holdout. It was 17.30 s slower in the saturated Highland fixed-field replay. Neither result establishes field rank across maps. The narrowed reserve and the medium hold in the common ZIP already capture the clean benefit from the independent Parkland comparisons. No tested clean exact package beats this bundle across the audited conditions.

I ran both archived Crossover holdouts on the exact common `8dca6d9f` bytes. Saturated and drying solo finished four clean laps in 633.62 s and 514.65 s, matching the established Crossover-brake candidate. The saturated fixed-field run stopped after two laps at 530.37 s on seat 0 contact. The drying field run stopped before lap one at 41.17 s on seat 7 contact. The original official cars were 66.67 m and 242.35 m from the reported peers at those ticks. The controls changed arrival times in a field of non-responsive rivals, so those runs cannot establish a clean field finish or rank.

**Stop condition.** The existing Parkland recording offers no sustained lane choice that removes both modeled conflicts, and the existing exact packages offer no clean multi-map upgrade. Keep `8dca6d9f` local and v49 entered. The next usable input is the fresh Crossover field export or an official Parkland encounter with an earlier unobstructed passing path. Test from the verified pre-event state to the next timing line and through the flag before promoting it.

[Exact common Crossover receipts](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs) · [Existing 18/18 receipt](../../../state/training/racing-coverage/9e809b37a36e916488d32ee4e3f5daf7f390ad5219143f8c77389309c5e3f374/8dca6d9fc72797cfeedefdd94abd4b63ac5585795a8d8c5359f4bde01084ef29/report.json)
