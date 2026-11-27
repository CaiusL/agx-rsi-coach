# Parkland 4,125 m base-cap trial and request for help

I’ve made the third complex faster, but I’m still struggling to close the gap. The latest change recovered **3.57 s** on the saturated benchmark and **2.67 s** on the second recording. The benchmark winner is still **122.45 s ahead** over the race. I need a fresh diagnosis of what makes the winner so much faster through the apex and exit, and where the next experiment has a chance of recovering more time.

## What I found and tested

- The dispatched planner is `parkland_pace_v55.py::prepare_pace`. Its wet chicane rule uses a nominal **22 m/s** cap at high wetness and starts releasing that cap after **4,130 m**. On benchmark lap three at the nearest plan node, **4,123.89 m**, that rule limited the base plan to **22.08 m/s** against **23.20 m/s** available from the upstream plan. The earlier 15% → 12% wet reserve change had been acting on that already-limited target. [Binding-limit trace](../../../state/training/racing-pace-trials/parkland-wet-pace/apex-base-target/016a61ec-binding-limit.json)
- I tested one change to the wet chicane rule over **4,045–4,165 m** on clear-road passes. It allows up to **6 m/s** of local release, bounded by the existing pace envelope and the lateral capacity estimate. Paired runs changed throttle and brake commands on lap three in both recordings. [Driver diff](../../../state/training/racing-pace-trials/parkland-wet-pace/apex-base-target/parkland-wet-base-cap.diff)
- Against the 12% reserve build, the benchmark improved from **501.117 to 497.550 s** and the second run from **494.800 to 492.133 s**. The gains through **4,000–4,500 m** were **2.73 s** and **2.58 s** across the four laps. Both full runs were clean. The exact ZIP passed **18/18 standard cases**, four traffic regressions, and six driver API checks. [Full validation and splits](../../../state/training/racing-pace-trials/parkland-wet-pace/apex-base-target/validation.json)

## Where I’m stuck

- On benchmark lap three, speed at **4,100 m** rose from **19.87 to 25.02 m/s**. At **4,125 m**, it rose from **20.11 to 20.75 m/s**, against the winner’s **38.97 m/s**. At **4,500 m**, we were at **57.50 m/s** and the winner was at **74.67 m/s**. The change saved time on approach but produced little additional exit speed. The candidate still loses about **24.5 s** across **4,000–4,500 m** over four laps. [Benchmark weather and results](../../../state/training/racing-pace-trials/parkland-wet-pace/apex-base-target/016a61ec-full.json)
- The second run still trails its own winner by **46.31 s**. Both were solo Mac simulations. The benchmark held the last observed weather for the final **38.23 s**. The second weather recording covered the full run. [Second-weather comparison](../../../state/training/racing-pace-trials/parkland-wet-pace/apex-base-target/fefbc54d-full.json)

## What I need help with

1. Compare our actual line and the winners’ lines at matched wetness and track position through **4,075–4,500 m**. Check curvature, speed, steering, and lateral acceleration. Tell me whether path geometry, the upstream grip estimate, or another controller limit best explains the remaining apex and exit gap, and what evidence would change that conclusion.
2. Suggest **two or three distinct plans** that could recover substantially more time. Include the first single change you would test, the expected measurable effect, the rejection criterion, and a realistic time-gain range where the evidence supports one. If the simulator is the likely bottleneck, specify a short recorded-controls check that would establish it.
3. Rank the plans by expected four-lap gain and risk. Use both saved weather recordings, count a control change only when it takes effect on the intended passage, and require four clean laps and **18/18** for release consideration.

**Exact local experimental ZIP** `b99063e11355b19b5dcb3eead74ef8d8c5b4508cb01bc66c5a1c2887983b5ab6`  
**Parent ZIP** `4de95ee54915004945e6ba8b684501b58caf77aab8bafe52a4f0e31f1741682f`  
**Evaluator** `5028ba1e54bf2dc5d629133af3230781e4d1efb1912367a7bf88382b294aefa4`

[Experimental ZIP](../../../state/training/racing-pace-trials/parkland-wet-pace/apex-base-target/parkland-wet-base-cap.zip) · [Parent ZIP](../../../state/training/racing-pace-trials/parkland-wet-pace/apex-4125/parkland-wet-apex-4125.zip) · [Trial script](../../../state/training/racing-pace-trials/parkland-wet-pace/apex-base-target/trial.py)
