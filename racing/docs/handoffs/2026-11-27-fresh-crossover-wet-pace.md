# Fresh saturated Crossover pace

In AGX race `d56db626`, both the winner and live v49 completed three laps before the 663.40 s time limit. Winner seat 8 had 967.13 m left at closure. v49 finished P2 with 1,056.13 m left. The winner started lap four at 486.41 s, and v49 started it at 511.27 s. V49 had a same-compound stop. The winner stayed out. Exact local candidate `e32b0213` also stayed out, started lap four at 502.72 s, and was a clean projected P2 with 1,118.01 m to go under the replacement simulator and corrected rival-station adapter.

[Official AGX result](https://agx.cool/#/matches/d56db626-86d7-45c0-8b8c-8600a31414f2) · [Exact field replay](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/d56-092fc67f-diagnostic-field.json)

## Where the time went

The exact same candidate from the same grid with the recorded weather and rivals removed completed four clean laps in **631.90 s**, 31.50 s inside the deadline. The field replay was 29.60 s slower on lap one alone. This comparison includes changes in arrival time and grip exposure. It provides a measure of traffic-related loss in the simulation.

| Candidate sector versus winner, 2,000–2,750 m | Candidate | Official winner | Loss |
| --- | ---: | ---: | ---: |
| Lap one | 32.37 s | 26.41 s | 5.96 s |
| Lap two | 27.58 s | 27.59 s | −0.01 s |
| Lap three | 29.93 s | 28.51 s | 1.42 s |
| Lap four | 44.32 s | 33.33 s | 10.99 s |

The section was close to fully saturated on all four passages. The lap-two equality and solo comparison show that the large penalty is associated with particular field encounters. At about 1,998 m on lap four, the reserve for a potential collision reduced the target from 36.73 to 27.64 m/s. Seat 1 was 64.4 m ahead at 20.1 m/s. At 2,290 m the car was down to 8.13 m/s, and the stopping cap was 8.21 m/s, with seat 1 about 12.3 m ahead. The projected paths still converged ahead. The same solo driver needed 28.09 s through the 750 m section on lap four. A large increase to the base speed cap would leave that stopping limit in place.

[Same-weather solo replay](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/d56-092fc67f-matched-solo.json) · [Matched official sector audit](../../../state/training/racing-pace-trials/podium-all-maps/d56-winner-sector-audit.json)

## Lane choice experiment

I tested an earlier lane reservation that evaluates left and right corridor availability from current observations and retains the existing braking and collision guards. The policy ran clean from the original grid and activated on laps one and four. It gained 13.40 s by the first lap line, then started lap four **6.40 s later** than the parent. It reached closure **81.58 m farther**, with **1,036.43 m** still to run. The minimum road and peer margins were 1.27 m and 0.49 m. Moving the first-lap trigger upstream to 570 m reproduced the exact outcome. The rule found no earlier feasible opening.

From the shared lap-four checkpoint at tick 138240, the reservation saved roughly 1.53 s at 2,750 m. It closed the 663.40 s race with effectively the same progress as the parent, half a metre behind. Removing only recorded seat 1 from the exact baseline gained 10.34 s at 2,750 m on lap four and 66.10 m at closure. This confirms that the encounter matters, and that the fixed field can absorb most of a local gain downstream.

Restricting the policy to lap one carried the same 13.40 s gain across the first line and left 1,058.56 m at closure. Restricting it to lap four left 1,048.65 m. Both ran clean. The full combination remains the strongest of the tested variants, with insufficient late-race gain to finish four laps. Continued development needs a corridor that remains usable through consecutive slower cars and rejoins without losing the saved time. The observed late encounter alone is too small to close the deadline gap.

[Grid corridor receipt](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/d56-corridor-grid-corridor.json) · [Late checkpoint parent](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/d56-corridor-late-parent.json) · [Late checkpoint trial](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/d56-corridor-late-corridor.json) · [Seat 1 sensitivity](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/d56-ablate-seat1.json)

The exact `e32b0213` baseline still reproduces a projected dry Parkland P3 with four clean laps in 424.38 s on the same evaluator and has a verified 18/18 solo matrix. The field variants stayed local and did not advance to a fresh matrix. Live v49 stayed entered.

[Dry Parkland control](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/3c8-092fc67f-d56-control.json) · [Exact baseline matrix](../../../state/training/racing-coverage/6a84de506d4b43182bb135b018adde001a2a8660684079988609d61e5b50ce8b/e32b02138cd2a8c9a16d323ecca68a02c171289b7963f7e4fc78ea3e27282f95/report.json)
