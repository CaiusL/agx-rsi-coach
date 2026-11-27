# Wet Parkland pass trial verification

The v95 official observation at tick 76121 enters the voluntary-pass risk branch. Its current path scored risk 11.43 and the return path 5.71. A potential alternate side scored zero under the existing short-horizon scorer. The available geometry needed a paired full-trajectory test.

The first two trials changed no controls at the official decision. Enabling the wet pack planner and delaying reconsideration reproduced the same return and are unexercised for this incident.

Candidate `5d115d8a84f0351d3095b980465ea9d9107323cafc7b4ca9625e85ef1d6c3ce8` tries an alternative side only when the existing scorer reports the current path as risky, the target is ahead and closing, and the alternate satisfies road bounds and existing risk checks. Ordinary collision and braking guards remain active. It changed the official-state command at tick 76121 from steering +0.01119 to −0.01246. From the earlier 75945 checkpoint the simulator never activated this decision.

The paired replay from tick 76119 reproduces and exercises the decision. The parent steered +0.01116 and returned to the line. The candidate steered −0.01249 and continued a pass. At 1,250 m the parent crossed at 35.899 s and the candidate at 35.948 s. At the first lap line they crossed at 133.400 and 133.433 s. Both completed four clean laps in 490.250 s and projected P7. Parent minimum road, wall and peer margins were 1.047, 3.746 and 4.089 m. Candidate margins were 1.011, 3.743 and 2.906 m. The alternate produced no material gain and reduced peer clearance.

The runner holds recorded rivals on their published trajectories. A different line can cause rival responses that this fixed-field test does not represent. The candidate remains local.

[Paired parent](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/c512-alternate-close-parent.json) · [Paired candidate](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs/c512-alternate-close-candidate.json) · [Exact candidate](../../../state/training/racing-pace-trials/podium-all-maps/c512-wet-alternate.zip)

Recorded seat 9 crossed 1,250 m at 33.993 s, so the parent and candidate were 1.906 and 1.955 s behind at that line. Seat 9 crossed the first lap line in 132.367–132.417 s, placing both trial cars behind it at that line. Since the candidate lost time at the next line and did not improve the full-race time, an independent holdout would not change its primary verdict. No upload was made.
