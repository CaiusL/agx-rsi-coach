# Self_JEV plan: local combat-readiness benchmark

Milestone: build and train Self_JEV, our language-aware combat-readiness model, and measure it with a local benchmark. Self_JEV reads an English situation, a question, and supplied action descriptions, then chooses among those actions. The label rules, dataset, scoring head, training loop, checkpoints, and `predict` interface belong to this project. FPS is the only game in this milestone. Racing waits. Nothing here changes the coach, the live agent, uploads, or the existing working tree outside `Self_JEV/`.

Confirmed choices carried forward: Self_JEV is our model; a pretrained text encoder may initialize its language front end; the decision scorer is trained here; training stays on this Mac; combat readiness is the first skill, with the actions fire, adjust aim, reload, and wait.

## Verified local facts

These replace the older counts in `HANDOFF.md` wherever they differ.

- Machine packages used here: PyTorch 2.13.0 with MPS available, Transformers 5.15.0, NumPy 2.5.2, MLX 0.32.2. Hardware assumption carried from the handoff: Apple M5 Pro, 64 GB RAM.
- Retention mode in `state/retention.json` is `latest_per_game`. `coach/match_retention.py` keeps one verified raw match per game, writes a Markdown summary, and deletes older raw files only after that summary is on disk. For FPS, if hybrid ML is enabled, deletion also waits until the damage-risk shard in `state/ml` is durable. That shard is a different dataset and does not satisfy this plan.
- The only complete FPS raw export still on disk is `state/training/fps/2df4b71e-08bb-41a0-b899-ff4de556fb74-seat6.jsonl`. Its verified summary records schema 5, 33,773 decision rows, 523 rows with a visible enemy, and 13,618 live rows where this seat is alive. The file is about 98 MB. The handoff’s 25,686 / 542 figures are not this file.
- `state/ml/fps/report.json` is a damage-risk model: own HP loss or death within one second. It reports 22 matches and 37,035 subsampled rows. Those labels stay out of readiness training.
- `state/ml/fps/sim_policy/report.json` records 14,766,080 synthetic transitions, `real_match_validated: false`, and `may_promote: false`. Synthetic aim scores are not an acceptance metric for this benchmark.
- Decisions are 20 Hz. In the captured trace, successive live ticks differ by 3. Weapon cooldown is the observed `shot_ready` tick, not a cooldown recomputed by Self_JEV.
- `fps/coach/fps_geometry.py` is the alignment contract. Reported parts are `head`, `chest`, and `abdomen`. A part is aligned when its angular error is less than or equal to `atan2(radius, distance)`. An explicit empty `parts` list yields no shootable sample. A missing `parts` key would impute all three body samples; readiness labels do not take that imputation.
- The published shot direction used by the local FPS gate is `yaw + 2 * aim_punch.yaw` and `pitch + 2 * aim_punch.pitch`. Readiness alignment uses that direction. Missing punch is zero.
- Existing ready-window checks already require a slot-0 or slot-1 gun, not a knife, `shot_ready <= match_tick`, `switch_until <= match_tick`, no reload, no blindness, magazine ammo above zero, nearest enemy at or inside 60 m, alignment, and horizontal speed under 0.5 m/s. Pistol and USP need a released trigger before a held trigger can count as a shot. Trace calibration may add more release-required weapon ids.

`Self_JEV` may import `coach.fps_geometry.aim_errors` as a read-only dependency. It does not edit `coach/`.

## 1. Readiness labels

A labelled example is one situation, one question, and one correct choice. The canonical question is:

`What should this seat do now for combat readiness?`

The four combat choices are `fire`, `adjust_aim`, `reload`, and `wait`. A fifth benchmark choice, `unsupported`, uses this fixed description and no other wording:

`Do not choose a combat action; the situation is unsupported.`

The labeler reads structured fields, then renders English. It never uses a later tick, HP loss, the recorded action, or a simulator score. The same function labels generated situations and real rows.

### Field reading

- `phase == "live"` and `me.alive is True` are required before any combat choice. Any other phase, or a dead seat, is `unsupported`.
- `match_tick` is an integer. `yaw`, `pitch`, `vx`, `vy`, `ammo`, and weapon numbers used by the matched rule are finite.
- Active weapon is `weapons[active_slot]` for slot 0 or 1. `me.ammo` is the magazine. If `weapon.ammo` is also present and differs from `me.ammo`, the row is `unsupported`.
- `reload` counts as in progress when it is `True` or a number greater than 0. `None`, `False`, `0`, and `0.0` are clear. Any other type is `unsupported`.
- `reload_state` is clear only for `None`, `False`, and `""`. Any other value means a reload is in progress.
- `reload_until > match_tick` means a reload is in progress. `switch_until > match_tick` means a switch is in progress. Equality with `match_tick` means that wait has finished.
- `shot_ready <= match_tick` means the cooldown is ready. Equality is ready.
- `blind_ticks > 0` means blind.
- Horizontal speed is `hypot(vx, vy)`. Speed under 0.5 m/s is stationary. Equality with 0.5 is moving.
- Enemy distance is horizontal `hypot(dx, dy)`, matching the current ready-window code. The nearest alive enemy with finite `x`, `y`, `z` and at least one legal part is the only enemy used for range and alignment. Distance at or inside 60 m is in range.
- Legal parts are only `head`, `chest`, and `abdomen`. Unknown part names are ignored. If none remain, that enemy is unusable. Missing `parts` is unusable. Self_JEV does not fill in body samples.
- Alignment is computed with `aim_errors` on the punched aim and that one enemy. Equality with the part allowance is aligned.
- Release-required weapons are `pistol`, `usp`, and any id listed in the verified export’s `calibration.release_required_weapons`. On those weapons, `trigger_state.pressed == True` blocks fire. A missing trigger on a release-required weapon blocks a fire label and yields `unsupported` when fire would otherwise be the result. Other weapons do not need a released trigger.

### Priority

The first matching rule wins.

1. Non-live phase, dead seat, missing tick, non-finite required number, or magazine disagreement: `unsupported`.
2. Plant or defuse opportunity, using the current `fps_signals` predicates (attack carrier inside the site radius, or defender within 2.5 m of a known planted bomb, with no visible enemy and no blindness): `unsupported`. Those moments ask for an objective action, which this skill does not score.
3. Active weapon is missing, not in slot 0 or 1, or has id `knife`:
   - a usable visible enemy is present: `unsupported`, because the missing action is a weapon switch;
   - no usable visible enemy: `wait`.
4. Reload in progress or switch in progress: `wait`.
5. Magazine ammo is 0 and reserve is greater than 0, on a real gun, with no reload or switch in progress: `reload`. This wins over a visible enemy. Reserve must be present. Ammo of 1 does not reload.
6. Magazine ammo is 0 and reserve is 0:
   - another slot 0 or 1 weapon has ammo or reserve above 0: `unsupported`;
   - no other gun has ammunition: `wait`.
   - ammo 0 with reserve missing: `unsupported`.
7. Blind, after the reload rules above: `wait`.
8. No usable visible enemy, or the nearest usable enemy is outside 60 m: `wait`.
9. That enemy is in range and the punched aim is not aligned: `adjust_aim`. Movement and cooldown do not change this choice.
10. Aligned and moving: `wait`.
11. Aligned, stationary, and `shot_ready` still in the future: `wait`.
12. Aligned, stationary, cooldown ready, and the release-required trigger is pressed: `wait`. Missing trigger state at this step: `unsupported`.
13. Otherwise: `fire`.

`fire` therefore means: live, alive, gun in slot 0 or 1, magazine at least 1, reserve known, not reloading, not switching, not blind, nearest usable enemy at or inside 60 m, punched aim aligned to one of that enemy’s reported parts, speed under 0.5 m/s, cooldown ready, and the trigger rule allows the shot. It does not mean the shot will hit.

Generated boundary groups cover both sides of every comparison: ammo 0 against 1, reserve 0 against 1, distance 60 against the smallest generated distance above 60, speed just below 0.5 against 0.5, `shot_ready` equal to the tick against the next tick, `switch_until` equal to the tick against the next tick, aim error equal to the allowance against error just above it, `blind_ticks` 0 against 1, and a pressed trigger on a USP against a pressed trigger on a rifle.

Negation text states a true negated fact, such as “the magazine is not empty,” together with the same numbers. The label follows those facts. A sentence that contradicts its own numbers is rejected at generation time.

Missing-information text names exactly one absent field and says it is unknown. The label is `unsupported`. Dropped fields are ammo, reserve, parts, `shot_ready`, the visible-enemy list, trigger state, or distance.

## 2. Compact capture and retention

Capture reads a verified own-seat `training.jsonl` and writes only under `Self_JEV/data/`. It does not copy the raw export, does not write `state/ml`, and does not change `state/retention.json` or `coach/match_retention.py`.

Commands, when implemented:

- `python -m self_jev.capture` on the current verified FPS export
- `python -m self_jev.generate` for the pilot groups
- `python -m self_jev.train`
- `python -m self_jev.benchmark`

Shard path: `Self_JEV/data/shards/fps/<match_id>-seat<seat>.jsonl` with `<match_id>-seat<seat>.meta.json`.

Every decision row is kept. The damage model’s 2 Hz sample is not reused. Non-live and dead rows stay in the shard with reason codes so later evaluation can count them.

Per-row fields:

- identity: `match_id`, `seat`, `step`, `round_index`, `match_tick`, `phase`
- pose: `alive`, `x`, `y`, `z`, `yaw`, `pitch`, `vx`, `vy`, `crouch`
- weapon: `active_slot`, `ammo`, `blind_ticks`, `reload`, `switch_until`, weapon `id`, weapon `ammo`, `reserve`, `shot_ready`, `reload_until`, `reload_state`, `trigger_pressed`, aim-punch yaw and pitch
- the other slot 0 or 1 gun, reduced to `id`, `ammo`, and `reserve`
- each visible enemy reduced to `seat`, `x`, `y`, `z`, `alive`, `crouch`, `parts`
- derived: `nearest_distance_m`, `aim_error_rad`, `aim_tolerance_rad`, `aligned`, `stationary`, `label`, `reason`
- `source_sha256` of the raw export

The shard header stores map id and site centers and radii once, because plant and defuse checks need them and the raw map is intermittent.

`meta.json` records schema `self_jev_readiness_v1`, labeler version `1`, source path, byte size, `mtime_ns`, raw sha256, verified-summary sha256, summary schema 5, `match_id`, `seat`, `rules_version`, `source_hash`, `version_id`, decision count, row counts by label, and the sha256 of the extractor file. Capture refuses a summary whose status is not `verified`, a seat mismatch, a decision-count mismatch, or a raw file whose size, mtime, or sha256 disagrees with the summary.

After the shard and meta hashes verify, capture writes `Self_JEV/data/receipts/<match_id>-seat<seat>.json` with `raw_deletion_allowed: true` and both hashes. A failed capture writes no receipt.

Retention interaction for this milestone: the existing pruner can still delete an older raw match after its damage-risk shard and Markdown summary exist. That is not permission to delete a match Self_JEV has not captured. The operator runs capture and checks the receipt before any raw deletion of a match that should remain trainable. The real 98 MB export is read in place and is not deleted by Self_JEV tests. A later coach hook can block `prune` on a missing receipt; this milestone does not add that hook.

Real rows go to `Self_JEV/data/splits/real.jsonl`. They are scored only in the final agreement report. They do not enter training, checkpoint selection, or temperature fitting.

## 3. Pilot data, training, and artifacts

Generation is deterministic and offline. Seed is 17. Templates are handwritten. No language model writes the training text.

Group counts:

- 1,600 supported groups, 400 for each of the four combat labels
- 400 unsupported-only groups: knife against an enemy, switch required, plant, defuse, dead, non-live phase, empty parts, missing parts, magazine disagreement, and one dropped field

Split by whole group, 60 / 15 / 15 / 10:

| Split | Supported groups | Unsupported-only groups | Use |
|---|---:|---:|---|
| train | 960 | 240 | weight updates |
| select | 240 | 60 | checkpoint choice |
| calibrate | 240 | 60 | temperature and abstain threshold |
| test | 160 | 40 | acceptance only |

Every render of a group stays in that group’s split. Renders are canonical text, two paraphrase frames, one true negation, one shuffled candidate order, and one arbitrary option-id set. Half of the supported groups also get one missing-field render, labelled `unsupported`, in the same split. Option ids are opaque strings, not a fixed A–D sequence.

Self_JEV is a cross-encoder decision model owned by this project. Its text encoder starts from the public weights `cross-encoder/ms-marco-MiniLM-L6-v2`, cached at `Self_JEV/models/ms-marco-MiniLM-L6-v2` and not yet downloaded. Those weights are initialization for the language front end. Fine-tuning updates the encoder and the scoring head on our readiness data. The saved artifact is a Self_JEV checkpoint named by our run id and dataset hash. Each candidate is one text pair: the question and situation form the first sequence; the option id and description form the second. Self_JEV converts the candidate scores into choice probabilities with a softmax. Training loss is cross-entropy on that softmax. Every training item includes the four combat descriptions and the unsupported sentence, so an unsupported situation has a positive candidate.

Training settings:

- device `mps`, dtype float32
- AdamW learning rate `2e-5`, weight decay `0.01`
- warmup for 10 percent of steps, gradient clip `1.0`
- batch of 16 situations
- maximum length 256 tokens; a render that would truncate is a generation error
- maximum 6 epochs
- seed 17 for NumPy, Python, and PyTorch

Checkpoint rule, applied to the select split before temperature scaling: discard an epoch unless unsupported recall is at least 0.90 when the sentinel sentence is one of the candidates. Among the remaining epochs, keep the highest four-class macro-F1 on supported renders. Break ties with the lower Brier score. Early stop after two consecutive epochs that do not improve the kept checkpoint. Temperature is a single positive scalar fit on the calibrate split by minimizing negative log likelihood. The abstain threshold is also fit there. Neither one changes the selected weights, and neither one is fit on test or real rows.

Artifacts under `Self_JEV/runs/<run_id>/`:

- `manifest.json`: group ids, split names, dataset sha256, labeler version, model name
- `checkpoint.pt`: model, optimizer, scheduler, epoch, step, and RNG states
- `best.pt`: selected weights plus temperature and abstain threshold once they exist
- `train_log.jsonl`

Resume loads `checkpoint.pt` only when the manifest dataset sha256 matches. A mismatch refuses to continue. Data, model cache, and runs stay local. Repository ignore rules already ignore `*.jsonl`. Implementation adds `Self_JEV/.gitignore` for `data/`, `runs/`, `models/`, and `__pycache__/`.

## 4. Prediction interface

Module: `Self_JEV/self_jev/predict.py`.

```python
def predict(situation: str, question: str, candidates: list[dict]) -> dict:
    """candidates items are {"id": str, "description": str}.

    Returns {"choice_id": str, "probabilities": {id: float}, "scores": {id: float}}.
    """
```

`predict` scores only the candidates it was given. It does not insert the unsupported sentence, and it does not read a game observation. Probabilities are the tempered softmax and sum to 1. `choice_id` is the id of the maximum probability. Shuffling candidates with the same descriptions leaves `choice_id` unchanged. Duplicate ids are an error. Empty input is an error.

The benchmark calls this function. A second unsupported measurement calls it without the sentinel sentence and applies the frozen abstain threshold to the maximum probability.

## 5. Acceptance

All generated gates use the test split after the calibrate-split temperature and threshold are frozen.

- Four-way accuracy on supported canonical renders is at least 0.90.
- Recall for each of `fire`, `adjust_aim`, `reload`, and `wait` is at least 0.85.
- Each paraphrase frame is within 0.03 absolute accuracy of the canonical frame.
- Shuffled order and arbitrary ids stay within 0.02 of canonical accuracy, compared by action key.
- Negation-slice accuracy is at least 0.85.
- Numeric-boundary accuracy is at least 0.85.
- With the unsupported sentence present, its recall on unsupported items is at least 0.90.
- Without that sentence, at least 0.80 of unsupported items have maximum probability below the threshold. On supported calibrate items, that same threshold abstains on at most 0.05.
- On supported test items, ten-bin expected calibration error is at most 0.10 and Brier score is at most 0.12.
- Real-observation agreement with the rule label is at least 0.80 on every supported row from the verified match. Fewer than 200 supported real rows fails the gate for too little evidence. Agreement with the recorded action is printed and has no minimum.
- Latency on MPS, one situation, four candidates, 10 warmup calls, then the median of 50 calls, is at most 50 ms. The report also prints the 95th percentile. Meeting 50 ms does not put the model inside `act()`.

The report states that fire is a readiness decision, not a hit, and that this run does not estimate kills or match outcome. Damage-risk rows and synthetic aim transitions are not evidence for these gates.

## 6. Tests and benchmark report

Tests live in `Self_JEV/tests` and run with `python -m pytest Self_JEV/tests`. They do not start coach tests and do not delete the real export.

Required tests:

- one assertion for each priority step, including reload before a visible enemy, adjust-aim while moving, and wait when aligned but moving
- both sides of each numeric boundary
- magazine disagreement, empty parts, missing parts, knife plus enemy, switch required, plant, defuse, and blind with an empty magazine that still has reserve
- rendered text contains the same numeric literals as the structured row
- no group id appears in two splits, and every variant of a group shares its split
- capture refuses an unverified summary and a hash mismatch, and writes a receipt only after a good shard, using temporary directories
- `predict` probabilities sum to 1 and keep the same `choice_id` after a shuffle, using a stub scorer so the test does not download weights
- resume accepts a matching manifest and refuses a different dataset hash
- the benchmark report contains every gate with a boolean pass field

Report files: `Self_JEV/reports/readiness_benchmark.json` and `Self_JEV/reports/readiness_benchmark.md`. The JSON report includes dataset counts, split sizes, the selected epoch, temperature, abstain threshold, every gate, real supported and unsupported counts, recorded-action agreement, device, median and p95 latency, model file sha256, raw export sha256, and the limits paragraph. A failed gate still writes the report, with the milestone marked failed.

## Implementation order

1. Labeler and its tests.
2. Text templates and numeric-literal tests.
3. Group generator, split manifest, and leakage test.
4. Capture of match `2df4b71e-08bb-41a0-b899-ff4de556fb74`, seat 6, then the receipt check.
5. Download, train, select, calibrate, and resume check.
6. Benchmark report and latency measurement.

The first code lands only under `Self_JEV/`. Coach files stay unchanged through this milestone.
