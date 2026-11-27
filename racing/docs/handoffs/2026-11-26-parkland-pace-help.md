# Help needed with the wet Parkland pace gap

I’m struggling to turn clean finishes into competitive pace. The latest Parkland braking change saved **4.88 s** over four laps, and the best saved AGX winner is still **126.77 s ahead**. Please review the evidence with fresh eyes and propose several distinct plans that could recover substantially more time. I need help deciding which direction is worth testing first.

## Where we are

- **Saturated Parkland benchmark.** The local candidate ran **501.87 s**, down from **506.75 s**, against the winner’s **375.10 s**. It finished four clean laps, cleared the road edge by at least **1.806 m**, and started lap 4 **5.15 s before the winner finished**. The sim ran solo and held the last weather reading for the final **42.55 s**. [Benchmark replay](http://127.0.0.1:8765/sim-replay.html?winners=current&match=016a61ec-d7b4-469b-ac5a-2afaf4527380)
- **What we tried.** The wet braking reserve requested early deceleration on the opening straight. We allowed later braking on that straight when clear of traffic and kept the chicane limits. This saved **2.66 s across the four passes through 750–1,250 m**. The second saturated recording gained **3.73 s** over the race. The candidate passed **18/18 standard checks** and four existing Parkland traffic scenarios. [Driver diff](../../../state/training/racing-pace-trials/parkland-wet-pace/braking-4p2.diff) · [Recorded results and lap splits](../../../state/training/racing-pace-trials/parkland-wet-pace/braking-4p2.recorded.json)
- **Where time remains.** In the benchmark, **4,000–4,250 m** costs **16.98 s** across four laps, including **8.46 s** on two comparable-wetness laps. The corresponding figures are **14.75 s overall and 5.65 s on two matched laps** at **1,000–1,250 m**, and **8.80 s overall and 6.44 s on three matched laps** at **3,000–3,250 m**. These are observed losses in the replay comparison. [Benchmark replay](http://127.0.0.1:8765/sim-replay.html?winners=current&match=016a61ec-d7b4-469b-ac5a-2afaf4527380)
- **Official cross-check.** AGX v92 finished fifth, **91.27 s** behind its own winner in a different saturated Parkland race. The seat 4 replay reproduced the sampled driver commands. It shows the wet reserve slowing the car on clear approaches and the traffic stopping guard adding braking on the opening lap. [Official race](https://agx.cool/#/matches/fefbc54d-1a08-4c2f-a724-835cc53d0d79) · [Decision trace analysis](../../../state/training/racing-pace-trials/parkland-wet-pace/official-approach-diagnostics.json)

## What I need from you

1. Give me **three to five genuinely different plans**, ranked by likely four-lap time gain, risk of damage, and Mac sim cost. Look for ways to recover tens of seconds if the evidence supports it. Consider where pace is being lost on entry, through linked corners, and on exit. Also consider whether tyre or aero setup, or a measurable simulator discrepancy, is limiting the result.
2. For each plan, identify the evidence and what is still uncertain. Name the first change to test, the sector and laps where it should change the controls, and the measurement that would rule it out. Give a plausible range for time saved where you can support one, and account for overlapping gains.
3. Pick the first experiment you would run. Use the exact local candidate below, vary one thing per trial, and start with a short paired check at matched wetness before spending time on full races. A promising change should improve both sector and race time, finish four laps without incidents, pass the traffic regression, and clear **18/18** before it is considered for release. Use a second recorded weather sequence to check that the gain carries over.

For this handoff, return the diagnosis, ranked plans, and recommended first experiment for review.

**Baseline for the proposed tests**

`parkland-wet-approach-braking` · SHA-256 `8304b5a5fe382acd5bc147c7bdc06b2eb62da8366506d4002b4bf49fb48c1b22`

[Exact candidate ZIP](../../../state/releases/counted-20261114T160000Z/racing-v60-68ac0a0ec47c/racing-v60.zip) · [Previous implementation brief](2026-11-26-parkland-wet-pace.md) · [Live results across all circuits](http://127.0.0.1:8765/sim-replay.html?winners=current)
