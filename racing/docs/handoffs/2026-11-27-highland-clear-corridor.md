# Highland clear-air corridor trial

The original v49 driver always intersects the Highland speed envelope with the static reference envelope. Its physical corridor calculation can already account for the current line, available lateral grip, and reachable braking speed, but the static envelope can prevent it from using the resulting headroom. The archived observations near 4,250 and 4,375 m show that the low target persists in clear air.

I tested one local policy change on v49. In the 4,200–4,525 m window, a settled car clear of traffic can use its current displaced corridor calculation for up to 4.5% more target speed, tapered at both ends. The existing collision, pit, and road checks still apply. I used the same exact candidate ZIP and recorded weather on both Highland runs and both Parkland solo controls.

Candidate SHA-256 `a835229f5b8fc058093b96e6f7df73b40b04773b2992c63db2bafe9cd491d1eb`.

- In dry–damp–dry Highland, the three 4,250–4,500 m passages took 26.02 s in v49 solo and 25.06 s with the change. The third crossing moved from 509.57 s to 508.58 s. At the 476.07 s flag the candidate was about 1.42 km short of starting lap four, 81 m farther along than the paired v49 solo. Neither solo run completed four laps by the 598.5 s closure. Both field arms stopped on the non-official seat 5 contact near 511 s.
- In damp-to-saturated Highland, the candidate started lap four at 543.55 s and finished four clean solo laps in 725.23 s. It gained 1.37 s against the paired v49 solo and was 78 m farther along at the 700.32 s winner's flag. P3 ran three laps and was still running at official closure, so no official four-lap P3 finish time exists.

[Exact ZIP](../../../state/training/racing-pace-trials/podium-all-maps/v49-highland-clear-corridor.zip) · [Matched receipts](../../../state/training/racing-pace-trials/podium-all-maps/fresh-pairs) · [Official baseline](2026-11-27-v49-fresh-field-pace.md)

The saturated field replay gained 0.92 s and finished four clean laps in 735.75 s. The simulated parent also completed four laps, one more than official v49, so this supports a small paired gain but does not establish a live rank improvement. Both Parkland solo runs exactly reproduced v49's recorded simulation samples and crossing times (415.38 s and 384.32 s for four clean laps).

The dry–damp–dry four-lap criterion remained unmet, so this revision stayed local and did not advance to the 18/18 gate. AGX remains on v49.
