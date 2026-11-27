# v95 wet Crossover follow-up

Live v95 is SHA-256 `9eed53f6467d3613540796045d79e66d28531a09e409841e3403935a469a76b6`. The fresh wet Crossover `d56db626` grid replay uses the replacement simulator and corrected rival-station adapter. It ran clean, projected P2, and completed three laps with 1,118.01 m remaining at the 663.40 s race deadline. The official winner and v49 also completed three laps.

| Independent change from v95 | Full-field replay | Minimum road / wall / peer clearance |
| --- | --- | --- |
| Front pressure 29 → 28 psi, legal on all three maps | Three clean laps, projected P2, 1,116.29 m remaining | 1.01 / 1.75 / 0.49 m |
| Front brake bias 59 → 58% | Stopped on modeled contact with seat 7 after two laps, 410.08 s | 1.02 / 1.76 / −0.12 m |
| Extend the existing wet passing rollout into 1,660–4,075 m and lap four, with wrapped heading normalized | Three clean laps, projected P2, 1,048.88 m remaining | 1.02 / 1.85 / 0.49 m |

The pressure setting is applied to both `design.json` and the strategy. The installed model initializes tyre pressure from that setting. The 58% brake bias was chosen after recorded controls showed frequent front tyre sliding under braking. The candidate's modeled overlap occurred with 236.03 m of corresponding official clearance, so it establishes a failed fixed-field replay rather than an AGX retirement.

The existing rollout uses observed rivals, a 3.84 s progress forecast, road bounds and the existing stopping guard. Extending its section on laps two and three did not change any controls on `d56`. Normalizing the equivalent heading angle still produced no change. Extending the same rule to lap four produced ten sampled decisions and a 69.13 m gain at closure, still 1,048.88 m short. The lap-one through lap-three crossings matched v95 exactly. This is too little to meet the four-lap goal.

The driver trial reproduced the dry Parkland `3c8fb1a8` P3 finish in 421.87 s and saturated Highland `d8c199e2` P2 finish in 718.55 s, both four clean laps. On independent wet Crossover lap-four checkpoints, it changed the controls and gained 54.32 m at the `38333a46` deadline, with both arms clean and projected P6. On `3c2fc3e3`, it changed the controls and lost 2.33 m at the deadline, with both arms clean and projected P6. These use recorded, non-responsive rivals. The variant has no repeatable material improvement and was not run through the 18-case upload gate.

The live v95 selection remains unchanged. A useful next investigation is an independently recorded wet Crossover encounter where the driver can predict and clear multiple slower cars with enough gain to carry through the deadline. Its 631.90 s clean solo finish on `d56` shows the current build has four-lap pace without the recorded field, while the fixed-field parent remains 1.12 km short. A successful passing plan must also survive the independent traffic holdouts.

[Trial archives and exact receipts](../../../state/training/racing-pace-trials/podium-all-maps/v95-followup) · [v95 baseline receipt](../../../state/training/racing-pace-trials/podium-all-maps/deadline-release/d56-grid-9eed53f6467d.json) · [Prior whole-race analysis](2026-11-27-fresh-crossover-wet-pace.md)
