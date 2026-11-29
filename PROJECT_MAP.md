# Comp project map

The project has two game folders, [FPS](#fps) and [Racing](#racing), and a [shared coach](#shared-coach) that runs both. See the [file index](#file-index) for individual paths.

## Repository root

| Path | What you’ll find |
| --- | --- |
| [`fps/`](fps/) | FPS coach, agent, maps, simulator settings, tests, and notes |
| [`racing/`](racing/) | Racing coach, agent, track assets, simulation, and tests |
| [`coach/`](coach/) | Shared CLI, research loop, dashboard, and release workflow |
| [`sim/`](sim/) | Cross-game simulation scripts, including [`run_sim.py`](sim/run_sim.py) |
| [`tests/`](tests/) | Shared Python and dashboard tests |
| [`skills/`](skills/) | Local code review criteria in [`agx-code-quality/SKILL.md`](skills/agx-code-quality/SKILL.md) |
| [`Self_JEV/`](Self_JEV/) | Research plans and briefs for the Self_JEV experiments |
| `state/` | Local match logs, training exports, release archives, and model artifacts |
| [`README.md`](README.md) | Setup, commands, and operating workflows |
| [`HARNESS_FUNCTIONS.md`](HARNESS_FUNCTIONS.md) | Detailed reference for coach functions and source files |
| [`CHANGE_HISTORY.md`](CHANGE_HISTORY.md) | Implementation history and experiment notes |

Run `python -m coach` from this directory. Game modules on disk under `fps/coach/` and `racing/coach/` are importable as `coach.<module>`.

## FPS

| Path | Start here |
| --- | --- |
| [`fps/runtime/`](fps/runtime/) | Legacy player source, deterministic geometry helpers and the historical ML adapter. The admitted package identified by the runtime lock supplies the protected members for tactical drafts. |
| [FPS foundation and RSI](fps/docs/FPS_FOUNDATION_AND_RSI.md) | Trial 86 provenance and rollback, deterministic build, Schema 4 fields, evidence policy and rollout. |
| [`fps/coach/`](fps/coach/) | [`fps_plan_workflow.py`](fps/coach/fps_plan_workflow.py) drives planning and preflight. [`fps_match_data.py`](fps/coach/fps_match_data.py) summarizes match evidence. [`fps_evaluation.py`](fps/coach/fps_evaluation.py) and [`gate_fps.py`](fps/coach/gate_fps.py) validate candidates. |
| [`fps/assets/`](fps/assets/) | Packaged [navigation geometry](fps/assets/navigation.npz), [peek zones](fps/assets/fps_peek_zones.json), [training contract](fps/assets/training_contract.json), and [navigation model assets](fps/assets/nav-ml/). |
| [`fps/agx-fps-kit/`](fps/agx-fps-kit/) | Public starter agent, map data, calibration, simulator, and packaging tools. See its [README](fps/agx-fps-kit/README.md). |
| [`fps/sim/`](fps/sim/) | FPS simulation settings in [`params.json`](fps/sim/params.json). |
| [`fps/tests/`](fps/tests/) | FPS regression tests and [replay fixtures](fps/tests/fixtures/). |
| [`fps/docs/`](fps/docs/) | FPS contract notes and movement reviews. |

## Racing

| Path | Start here |
| --- | --- |
| [`racing/runtime/`](racing/runtime/) | [`agent.py`](racing/runtime/agent.py) dispatches the packaged driver and selects track assets. |
| [`racing/coach/`](racing/coach/) | [`racing_cycle.py`](racing/coach/racing_cycle.py) manages iteration, [`racing_driver.py`](racing/coach/racing_driver.py) manages driver revisions, and [`racing_evaluation.py`](racing/coach/racing_evaluation.py) compares candidates. [`gate_racing.py`](racing/coach/gate_racing.py) checks the package. |
| [`racing/assets/`](racing/assets/) | Reviewed [driver template](racing/assets/template/), [track grid data](racing/assets/grid/), and [packaged track plans](racing/assets/tracks/) with a [manifest](racing/assets/tracks/manifest.json). |
| [`racing/baseline/`](racing/baseline/) and [`racing/candidate/`](racing/candidate/) | Local comparison packages with driver source, configuration, and track weights. |
| [`racing/agx-racing-kit/`](racing/agx-racing-kit/) | Public starter driver, track data, calibration, simulator, and packaging tools. See its [README](racing/agx-racing-kit/README.md). |
| [`racing/agx_racing_gpusim/`](racing/agx_racing_gpusim/) | [CPU reference model](racing/agx_racing_gpusim/sim/ref/), [GPU simulator](racing/agx_racing_gpusim/sim/gpu/), and [public tracks](racing/agx_racing_gpusim/tracks_public/). |
| [`racing/sim/`](racing/sim/) | [`params.json`](racing/sim/params.json) sets simulation parameters. [`collect_racing.py`](racing/sim/collect_racing.py) collects local measurements. |
| [`racing/tests/`](racing/tests/) | Racing driver, replay, evaluation, and release regression tests. |

## Shared coach

| Task | Files |
| --- | --- |
| Start a command or set up the model provider | [`__main__.py`](coach/__main__.py), [`config.py`](coach/config.py), [`omlx.py`](coach/omlx.py) |
| Follow the coach loop, research worker, or match schedule | [`loop.py`](coach/loop.py), [`continuous.py`](coach/continuous.py), [`sessions.py`](coach/sessions.py) |
| Find match recordings and training data | [`agx.py`](coach/agx.py), [`recording.py`](coach/recording.py), [`training.py`](coach/training.py) |
| Change planning and model prompts | [`improvement_plan.py`](coach/improvement_plan.py), [`improvement_queue.py`](coach/improvement_queue.py), [`prompts.py`](coach/prompts.py) |
| Validate, package, and release a submission | [`validate.py`](coach/validate.py), [`validation_policy.py`](coach/validation_policy.py), [`bundle.py`](coach/bundle.py), [`release.py`](coach/release.py) |
| Change the dashboard | Dashboard server in [`ui.py`](coach/ui.py) and browser files in [`coach/web/`](coach/web/) |

## Find local results

| Path | Contents |
| --- | --- |
| `state/logs/` and `state/match-history/` | Game logs and match history |
| `state/recordings/` and `state/training/` | Retained recordings and own-seat training exports |
| `state/candidates/`, `state/research/`, and `state/sessions/` | Drafts, research worker state, and session records |
| `state/experiments/racing/` and `state/experiments/fps/` | Local trials organized by run. Racing pace research keeps the tested source and result, and retains an exact ZIP when the candidate passes validation. |
| `state/cache/kit-sim/` | Regenerable coach kit-simulation results |
| `state/releases/` | Local release archives and manifests |
| `state/fps-architecture/` | Inference ablation, exact deterministic candidates, qualification manifests and replay scripts |
| `state/ml/` and `state/simulators/` | Learned models and locally installed simulators |
| `sim/out/` | Generated simulation results |

## File index

This index lists tracked files and non-ignored working-tree files present when the map was created.

<details>
<summary>Root, research, and tooling</summary>

**Repository root**

- [`.env.example`](.env.example) · [`.gitignore`](.gitignore) · [`CHANGE_HISTORY.md`](CHANGE_HISTORY.md) · [`HARNESS_FUNCTIONS.md`](HARNESS_FUNCTIONS.md)
- [`LICENSE`](LICENSE) · [`NOTICE`](NOTICE) · [`PROJECT_MAP.md`](PROJECT_MAP.md) · [`README.md`](README.md)
- [`requirements.txt`](requirements.txt)

**`.github/workflows/`**

- [`tests.yml`](.github/workflows/tests.yml)

**`Self_JEV/`**

- [`AGENT_BRIEF.md`](Self_JEV/AGENT_BRIEF.md) · [`FROM_SCRATCH_AGENT_PLAN.md`](Self_JEV/FROM_SCRATCH_AGENT_PLAN.md) · [`PLAN.md`](Self_JEV/PLAN.md)

**`sim/`**

- [`dry_reflection.py`](sim/dry_reflection.py) · [`run_sim.py`](sim/run_sim.py)

**`skills/agx-code-quality/`**

- [`SKILL.md`](skills/agx-code-quality/SKILL.md)

</details>

<details>
<summary>Shared coach</summary>

**`coach/`**

- [`__init__.py`](coach/__init__.py) · [`__main__.py`](coach/__main__.py) · [`agx.py`](coach/agx.py) · [`awareness.py`](coach/awareness.py)
- [`bundle.py`](coach/bundle.py) · [`code_review_skill.py`](coach/code_review_skill.py) · [`config.py`](coach/config.py) · [`continuous.py`](coach/continuous.py)
- [`hybrid_ml.py`](coach/hybrid_ml.py) · [`improvement_plan.py`](coach/improvement_plan.py) · [`improvement_queue.py`](coach/improvement_queue.py) · [`loop.py`](coach/loop.py)
- [`manual_jobs.py`](coach/manual_jobs.py) · [`map_awareness.py`](coach/map_awareness.py) · [`map_catalog.py`](coach/map_catalog.py) · [`match_retention.py`](coach/match_retention.py)
- [`ml_data.py`](coach/ml_data.py) · [`ml_models.py`](coach/ml_models.py) · [`model_switch.py`](coach/model_switch.py) · [`omlx.py`](coach/omlx.py)
- [`outcomes.py`](coach/outcomes.py) · [`performance_watch.py`](coach/performance_watch.py) · [`prompts.py`](coach/prompts.py) · [`public_match_data.py`](coach/public_match_data.py)
- [`recording.py`](coach/recording.py) · [`release.py`](coach/release.py) · [`release_preview.py`](coach/release_preview.py) · [`round_control.py`](coach/round_control.py)
- [`series.py`](coach/series.py) · [`sessions.py`](coach/sessions.py) · [`sim.py`](coach/sim.py) · [`strategies.py`](coach/strategies.py)
- [`training.py`](coach/training.py) · [`ui.py`](coach/ui.py) · [`validate.py`](coach/validate.py) · [`validation_policy.py`](coach/validation_policy.py)
- [`upload_test.py`](coach/upload_test.py)

**`coach/web/`**

- [`app.css`](coach/web/app.css) · [`app.js`](coach/web/app.js) · [`awareness-results.js`](coach/web/awareness-results.js) · [`index.html`](coach/web/index.html)
- [`ml-results.js`](coach/web/ml-results.js) · [`queue-results.js`](coach/web/queue-results.js) · [`submission-files.js`](coach/web/submission-files.js)

</details>

<details>
<summary>FPS</summary>

**`fps/`**

- [`__init__.py`](fps/__init__.py)

**`fps/agx-fps-kit/`**

- [`README.md`](fps/agx-fps-kit/README.md) · [`SKILL.md`](fps/agx-fps-kit/SKILL.md)

**`fps/agx-fps-kit/agent/`**

- [`agent.py`](fps/agx-fps-kit/agent/agent.py)

**`fps/agx-fps-kit/calibrate/`**

- [`fit.py`](fps/agx-fps-kit/calibrate/fit.py)

**`fps/agx-fps-kit/data/`**

- [`fps-borgo.mapdata.json`](fps/agx-fps-kit/data/fps-borgo.mapdata.json) · [`fps-borgo.mapdata.npz`](fps/agx-fps-kit/data/fps-borgo.mapdata.npz) · [`fps-dust2.mapdata.json`](fps/agx-fps-kit/data/fps-dust2.mapdata.json) · [`fps-dust2.mapdata.npz`](fps/agx-fps-kit/data/fps-dust2.mapdata.npz)
- [`fps-mirage.mapdata.json`](fps/agx-fps-kit/data/fps-mirage.mapdata.json) · [`fps-mirage.mapdata.npz`](fps/agx-fps-kit/data/fps-mirage.mapdata.npz) · [`fps-molo.mapdata.json`](fps/agx-fps-kit/data/fps-molo.mapdata.json) · [`fps-molo.mapdata.npz`](fps/agx-fps-kit/data/fps-molo.mapdata.npz)
- [`fps-nevaio.mapdata.json`](fps/agx-fps-kit/data/fps-nevaio.mapdata.json) · [`fps-nevaio.mapdata.npz`](fps/agx-fps-kit/data/fps-nevaio.mapdata.npz)

**`fps/agx-fps-kit/sim/`**

- [`optimize.py`](fps/agx-fps-kit/sim/optimize.py)

**`fps/agx-fps-kit/tools/`**

- [`pack.py`](fps/agx-fps-kit/tools/pack.py) · [`read_map.py`](fps/agx-fps-kit/tools/read_map.py)

**`fps/assets/`**

- [`fps_peek_zones.json`](fps/assets/fps_peek_zones.json) · [`navigation.npz`](fps/assets/navigation.npz) · [`training_contract.json`](fps/assets/training_contract.json)

**`fps/assets/nav-ml/`**

- [`1980d8593d8c….json`](fps/assets/nav-ml/1980d8593d8c7c557fc0afdf90b1bc80d136848a956c98dbfffa3054aa5cb9f7.json) · [`1980d8593d8c….npz`](fps/assets/nav-ml/1980d8593d8c7c557fc0afdf90b1bc80d136848a956c98dbfffa3054aa5cb9f7.npz)

**`fps/coach/`**

- [`fps_asset_transport.py`](fps/coach/fps_asset_transport.py) · [`fps_code_quality.py`](fps/coach/fps_code_quality.py) · [`fps_combat.py`](fps/coach/fps_combat.py) · [`fps_compare.py`](fps/coach/fps_compare.py)
- [`fps_contact_timing.py`](fps/coach/fps_contact_timing.py) · [`fps_context.py`](fps/coach/fps_context.py) · [`fps_contribution.py`](fps/coach/fps_contribution.py) · [`fps_corner_aim.py`](fps/coach/fps_corner_aim.py)
- [`fps_ct_hold_baseline.py`](fps/coach/fps_ct_hold_baseline.py) · [`fps_development.py`](fps/coach/fps_development.py) · [`fps_encounters.py`](fps/coach/fps_encounters.py) · [`fps_engine_audio.py`](fps/coach/fps_engine_audio.py)
- [`fps_engine_env.py`](fps/coach/fps_engine_env.py) · [`fps_engine_learning.py`](fps/coach/fps_engine_learning.py) · [`fps_engine_maps.py`](fps/coach/fps_engine_maps.py) · [`fps_engine_sim.py`](fps/coach/fps_engine_sim.py)
- [`fps_engine_upgrade.py`](fps/coach/fps_engine_upgrade.py) · [`fps_entry_risk.py`](fps/coach/fps_entry_risk.py) · [`fps_entry_sim.py`](fps/coach/fps_entry_sim.py) · [`fps_evaluation.py`](fps/coach/fps_evaluation.py)
- [`fps_full_navigation.py`](fps/coach/fps_full_navigation.py) · [`fps_geometry.py`](fps/coach/fps_geometry.py) · [`fps_hybrid_candidate.py`](fps/coach/fps_hybrid_candidate.py) · [`fps_hybrid_validation.py`](fps/coach/fps_hybrid_validation.py)
- [`fps_interactions.py`](fps/coach/fps_interactions.py) · [`fps_live_budget.py`](fps/coach/fps_live_budget.py) · [`fps_map_feature.py`](fps/coach/fps_map_feature.py) · [`fps_match_data.py`](fps/coach/fps_match_data.py)
- [`fps_mirage_seat2.py`](fps/coach/fps_mirage_seat2.py) · [`fps_ml_curriculum.py`](fps/coach/fps_ml_curriculum.py) · [`fps_ml_navigation.py`](fps/coach/fps_ml_navigation.py) · [`fps_ml_navigation_experiment.py`](fps/coach/fps_ml_navigation_experiment.py)
- [`fps_ml_traversal.py`](fps/coach/fps_ml_traversal.py) · [`fps_nav_env.py`](fps/coach/fps_nav_env.py) · [`fps_navigation.py`](fps/coach/fps_navigation.py) · [`fps_navigation_assets.py`](fps/coach/fps_navigation_assets.py)
- [`fps_navigation_experiment.py`](fps/coach/fps_navigation_experiment.py) · [`fps_navigation_release.py`](fps/coach/fps_navigation_release.py) · [`fps_navigation_repair.py`](fps/coach/fps_navigation_repair.py) · [`fps_navigation_scope.py`](fps/coach/fps_navigation_scope.py)
- [`fps_objectives.py`](fps/coach/fps_objectives.py) · [`fps_obstruction_trial.py`](fps/coach/fps_obstruction_trial.py) · [`fps_peek_seed.patch`](fps/coach/fps_peek_seed.patch) · [`fps_peek_seed.py`](fps/coach/fps_peek_seed.py)
- [`fps_foundation.py`](fps/coach/fps_foundation.py) · [`fps_plan_guidance.py`](fps/coach/fps_plan_guidance.py)
- [`fps_peek_zones.py`](fps/coach/fps_peek_zones.py) · [`fps_plan.py`](fps/coach/fps_plan.py) · [`fps_plan_evidence.py`](fps/coach/fps_plan_evidence.py) · [`fps_plan_runtime_lock.json`](fps/coach/fps_plan_runtime_lock.json)
- [`fps_plan_workflow.py`](fps/coach/fps_plan_workflow.py) · [`fps_preservation_plan.py`](fps/coach/fps_preservation_plan.py) · [`fps_prior_validation.py`](fps/coach/fps_prior_validation.py) · [`fps_protected_baseline.json`](fps/coach/fps_protected_baseline.json)
- [`fps_protected_baseline.py`](fps/coach/fps_protected_baseline.py) · [`fps_quality.py`](fps/coach/fps_quality.py) · [`fps_reference.py`](fps/coach/fps_reference.py) · [`fps_rotation_plan.py`](fps/coach/fps_rotation_plan.py)
- [`fps_route_learning.py`](fps/coach/fps_route_learning.py) · [`fps_route_probe.py`](fps/coach/fps_route_probe.py) · [`fps_side_peek.py`](fps/coach/fps_side_peek.py) · [`fps_signals.py`](fps/coach/fps_signals.py)
- [`fps_tactics.py`](fps/coach/fps_tactics.py) · [`fps_top_frag.py`](fps/coach/fps_top_frag.py) · [`fps_training_geometry.py`](fps/coach/fps_training_geometry.py) · [`fps_utility_coverage.py`](fps/coach/fps_utility_coverage.py)
- [`fps_workflow.py`](fps/coach/fps_workflow.py) · [`gate_fps.py`](fps/coach/gate_fps.py) · [`kit_env.py`](fps/coach/kit_env.py) · [`kit_learning.py`](fps/coach/kit_learning.py)
- [`kit_policy.py`](fps/coach/kit_policy.py) · [`replay_training.py`](fps/coach/replay_training.py) · [`sim_env.py`](fps/coach/sim_env.py) · [`sim_learning.py`](fps/coach/sim_learning.py)
- [`sim_policy.py`](fps/coach/sim_policy.py) · [`sim_training.py`](fps/coach/sim_training.py) · [`validation_inputs.py`](fps/coach/validation_inputs.py)

**`fps/docs/`**

- [`AGX_FPS_IMPORTANT_NOTES.md`](fps/docs/AGX_FPS_IMPORTANT_NOTES.md) · [`FPS_MOVEMENT_REVIEW_2026-11-17.md`](fps/docs/FPS_MOVEMENT_REVIEW_2026-11-17.md)

**`fps/runtime/`**

- [`agent.py`](fps/runtime/agent.py) · [`nav_budget.py`](fps/runtime/nav_budget.py) · [`nav_geometry.py`](fps/runtime/nav_geometry.py) · [`nav_ml.py`](fps/runtime/nav_ml.py)

**`fps/sim/`**

- [`params.json`](fps/sim/params.json)

**`fps/tests/`**

- [`__init__.py`](fps/tests/__init__.py) · [`test_development_probes.py`](fps/tests/test_development_probes.py) · [`test_fps_alternatives.py`](fps/tests/test_fps_alternatives.py) · [`test_fps_asset_transport.py`](fps/tests/test_fps_asset_transport.py)
- [`test_fps_behavior.py`](fps/tests/test_fps_behavior.py) · [`test_fps_code_quality.py`](fps/tests/test_fps_code_quality.py) · [`test_fps_combat.py`](fps/tests/test_fps_combat.py) · [`test_fps_contact_timing.py`](fps/tests/test_fps_contact_timing.py)
- [`test_fps_context.py`](fps/tests/test_fps_context.py) · [`test_fps_context_compaction.py`](fps/tests/test_fps_context_compaction.py) · [`test_fps_contribution.py`](fps/tests/test_fps_contribution.py) · [`test_fps_corner_aim.py`](fps/tests/test_fps_corner_aim.py)
- [`test_fps_ct_rotation.py`](fps/tests/test_fps_ct_rotation.py) · [`test_fps_direct_round.py`](fps/tests/test_fps_direct_round.py) · [`test_fps_encounter_scope.py`](fps/tests/test_fps_encounter_scope.py) · [`test_fps_engine_audio.py`](fps/tests/test_fps_engine_audio.py)
- [`test_fps_engine_learning.py`](fps/tests/test_fps_engine_learning.py) · [`test_fps_engine_sim.py`](fps/tests/test_fps_engine_sim.py) · [`test_fps_engine_upgrade.py`](fps/tests/test_fps_engine_upgrade.py) · [`test_fps_entry_measurement.py`](fps/tests/test_fps_entry_measurement.py)
- [`test_fps_feedback_recovery.py`](fps/tests/test_fps_feedback_recovery.py) · [`test_fps_full_navigation.py`](fps/tests/test_fps_full_navigation.py) · [`test_fps_hybrid_candidate.py`](fps/tests/test_fps_hybrid_candidate.py) · [`test_fps_hybrid_release.py`](fps/tests/test_fps_hybrid_release.py)
- [`test_fps_hybrid_validation.py`](fps/tests/test_fps_hybrid_validation.py) · [`test_fps_live_budget.py`](fps/tests/test_fps_live_budget.py) · [`test_fps_map_feature.py`](fps/tests/test_fps_map_feature.py) · [`test_fps_match_cpu_cap.py`](fps/tests/test_fps_match_cpu_cap.py)
- [`test_fps_match_regressions.py`](fps/tests/test_fps_match_regressions.py) · [`test_fps_mirage_seat2_obstruction.py`](fps/tests/test_fps_mirage_seat2_obstruction.py) · [`test_fps_ml_curriculum.py`](fps/tests/test_fps_ml_curriculum.py) · [`test_fps_ml_deployment_status.py`](fps/tests/test_fps_ml_deployment_status.py)
- [`test_fps_ml_full_navigation.py`](fps/tests/test_fps_ml_full_navigation.py) · [`test_fps_ml_navigation.py`](fps/tests/test_fps_ml_navigation.py) · [`test_fps_ml_traversal.py`](fps/tests/test_fps_ml_traversal.py) · [`test_fps_movement_context.py`](fps/tests/test_fps_movement_context.py)
- [`test_fps_nav_budget.py`](fps/tests/test_fps_nav_budget.py) · [`test_fps_nav_ml.py`](fps/tests/test_fps_nav_ml.py) · [`test_fps_nav_ml_bundle.py`](fps/tests/test_fps_nav_ml_bundle.py) · [`test_fps_navigation_assets.py`](fps/tests/test_fps_navigation_assets.py)
- [`test_fps_navigation_recovery.py`](fps/tests/test_fps_navigation_recovery.py) · [`test_fps_navigation_release.py`](fps/tests/test_fps_navigation_release.py) · [`test_fps_navigation_repair.py`](fps/tests/test_fps_navigation_repair.py) · [`test_fps_navigation_rollout.py`](fps/tests/test_fps_navigation_rollout.py)
- [`test_fps_navigation_scope.py`](fps/tests/test_fps_navigation_scope.py) · [`test_fps_navigation_workflow.py`](fps/tests/test_fps_navigation_workflow.py) · [`test_fps_near_cue_acceptance.py`](fps/tests/test_fps_near_cue_acceptance.py) · [`test_fps_objectives.py`](fps/tests/test_fps_objectives.py)
- [`test_fps_package_provenance.py`](fps/tests/test_fps_package_provenance.py) · [`test_fps_peek_workflow.py`](fps/tests/test_fps_peek_workflow.py) · [`test_fps_peek_zones.py`](fps/tests/test_fps_peek_zones.py) · [`test_fps_plan_bundle.py`](fps/tests/test_fps_plan_bundle.py)
- [`test_fps_plan_cli.py`](fps/tests/test_fps_plan_cli.py) · [`test_fps_plan_evidence.py`](fps/tests/test_fps_plan_evidence.py) · [`test_fps_plan_runtime_freeze.py`](fps/tests/test_fps_plan_runtime_freeze.py) · [`test_fps_plan_workflow.py`](fps/tests/test_fps_plan_workflow.py)
- [`test_fps_planning.py`](fps/tests/test_fps_planning.py) · [`test_fps_prior_validation.py`](fps/tests/test_fps_prior_validation.py) · [`test_fps_protected_baseline.py`](fps/tests/test_fps_protected_baseline.py) · [`test_fps_protection_workflow.py`](fps/tests/test_fps_protection_workflow.py)
- [`test_fps_repair.py`](fps/tests/test_fps_repair.py) · [`test_fps_rotation_plan.py`](fps/tests/test_fps_rotation_plan.py) · [`test_fps_route_learning.py`](fps/tests/test_fps_route_learning.py) · [`test_fps_route_probe.py`](fps/tests/test_fps_route_probe.py)
- [`test_fps_runtime_navigation.py`](fps/tests/test_fps_runtime_navigation.py) · [`test_fps_runtime_preflight.py`](fps/tests/test_fps_runtime_preflight.py) · [`test_fps_runtime_reliability.py`](fps/tests/test_fps_runtime_reliability.py) · [`test_fps_runtime_search.py`](fps/tests/test_fps_runtime_search.py)
- [`test_fps_side_peek.py`](fps/tests/test_fps_side_peek.py) · [`test_fps_top_frag.py`](fps/tests/test_fps_top_frag.py) · [`test_fps_training_environment.py`](fps/tests/test_fps_training_environment.py) · [`test_fps_utility_coverage.py`](fps/tests/test_fps_utility_coverage.py)
- [`test_fps_view_alignment.py`](fps/tests/test_fps_view_alignment.py) · [`test_fps_visibility_calibration.py`](fps/tests/test_fps_visibility_calibration.py) · [`test_fps_win_hold.py`](fps/tests/test_fps_win_hold.py) · [`test_fps_workflow.py`](fps/tests/test_fps_workflow.py)
- [`test_kit_learning.py`](fps/tests/test_kit_learning.py) · [`test_sim_training.py`](fps/tests/test_sim_training.py)

**`fps/tests/fixtures/`**

- [`fps_ct_hold_baseline_v1.json`](fps/tests/fixtures/fps_ct_hold_baseline_v1.json) · [`fps_departure_bug.py`](fps/tests/fixtures/fps_departure_bug.py) · [`fps_mirage_seat2_obstruction_v1.json`](fps/tests/fixtures/fps_mirage_seat2_obstruction_v1.json) · [`fps_near_cue_model_change.json`](fps/tests/fixtures/fps_near_cue_model_change.json)
- [`fps_v22_navigation.py`](fps/tests/fixtures/fps_v22_navigation.py) · [`fps_v8_encounter_audit.json`](fps/tests/fixtures/fps_v8_encounter_audit.json)

</details>

<details>
<summary>Racing</summary>

**`racing/`**

- [`__init__.py`](racing/__init__.py)

**`racing/agx-racing-kit/`**

- [`README.md`](racing/agx-racing-kit/README.md) · [`SKILL.md`](racing/agx-racing-kit/SKILL.md)

**`racing/agx-racing-kit/agent/`**

- [`agent.py`](racing/agx-racing-kit/agent/agent.py) · [`design.json`](racing/agx-racing-kit/agent/design.json)

**`racing/agx-racing-kit/calibrate/`**

- [`fit.py`](racing/agx-racing-kit/calibrate/fit.py) · [`fit_wet.py`](racing/agx-racing-kit/calibrate/fit_wet.py)

**`racing/agx-racing-kit/data/`**

- [`grade-comparison.svg`](racing/agx-racing-kit/data/grade-comparison.svg) · [`racing-crossover.mapdata.json`](racing/agx-racing-kit/data/racing-crossover.mapdata.json) · [`racing-crossover.mapdata.npz`](racing/agx-racing-kit/data/racing-crossover.mapdata.npz) · [`racing-highland.mapdata.json`](racing/agx-racing-kit/data/racing-highland.mapdata.json)
- [`racing-highland.mapdata.npz`](racing/agx-racing-kit/data/racing-highland.mapdata.npz) · [`racing-parkland.mapdata.json`](racing/agx-racing-kit/data/racing-parkland.mapdata.json) · [`racing-parkland.mapdata.npz`](racing/agx-racing-kit/data/racing-parkland.mapdata.npz)

**`racing/agx-racing-kit/sim/`**

- [`optimize.py`](racing/agx-racing-kit/sim/optimize.py)

**`racing/agx-racing-kit/tools/`**

- [`pack.py`](racing/agx-racing-kit/tools/pack.py) · [`read_map.py`](racing/agx-racing-kit/tools/read_map.py)

**`racing/agx_racing_gpusim/`**

- [`example_race.py`](racing/agx_racing_gpusim/example_race.py) · [`README.md`](racing/agx_racing_gpusim/README.md)

**`racing/agx_racing_gpusim/docs/kit_20261113/`**

- [`racing-crossover.mapdata.json`](racing/agx_racing_gpusim/docs/kit_20261113/racing-crossover.mapdata.json) · [`racing-highland.mapdata.json`](racing/agx_racing_gpusim/docs/kit_20261113/racing-highland.mapdata.json) · [`racing-parkland.mapdata.json`](racing/agx_racing_gpusim/docs/kit_20261113/racing-parkland.mapdata.json)

**`racing/agx_racing_gpusim/sim/`**

- [`registry.json`](racing/agx_racing_gpusim/sim/registry.json)

**`racing/agx_racing_gpusim/sim/gpu/`**

- [`bench_c1.py`](racing/agx_racing_gpusim/sim/gpu/bench_c1.py) · [`build.sh`](racing/agx_racing_gpusim/sim/gpu/build.sh) · [`fsim.cu`](racing/agx_racing_gpusim/sim/gpu/fsim.cu) · [`fsim.py`](racing/agx_racing_gpusim/sim/gpu/fsim.py)
- [`fsim_race.cu`](racing/agx_racing_gpusim/sim/gpu/fsim_race.cu) · [`fsim_race2.cu`](racing/agx_racing_gpusim/sim/gpu/fsim_race2.cu) · [`race.py`](racing/agx_racing_gpusim/sim/gpu/race.py) · [`selftest.py`](racing/agx_racing_gpusim/sim/gpu/selftest.py)

**`racing/agx_racing_gpusim/sim/ref/`**

- [`model.py`](racing/agx_racing_gpusim/sim/ref/model.py) · [`race_rules.py`](racing/agx_racing_gpusim/sim/ref/race_rules.py) · [`test_race_rules.py`](racing/agx_racing_gpusim/sim/ref/test_race_rules.py) · [`track.py`](racing/agx_racing_gpusim/sim/ref/track.py)

**`racing/agx_racing_gpusim/tracks_public/`**

- [`crossover.json`](racing/agx_racing_gpusim/tracks_public/crossover.json) · [`highland.json`](racing/agx_racing_gpusim/tracks_public/highland.json) · [`parkland.json`](racing/agx_racing_gpusim/tracks_public/parkland.json)

**`racing/assets/`**

- [`build_tracks.py`](racing/assets/build_tracks.py)

**`racing/assets/grid/`**

- [`crossover.json`](racing/assets/grid/crossover.json) · [`highland.json`](racing/assets/grid/highland.json) · [`parkland.json`](racing/assets/grid/parkland.json)

**`racing/assets/template/`**

- [`agent.py`](racing/assets/template/agent.py) · [`design.json`](racing/assets/template/design.json) · [`mechanics.npz`](racing/assets/template/mechanics.npz) · [`plan.npz`](racing/assets/template/plan.npz)

**`racing/assets/tracks/`**

- [`bindings.npz`](racing/assets/tracks/bindings.npz) · [`manifest.json`](racing/assets/tracks/manifest.json)

**`racing/assets/tracks/crossover/`**

- [`mechanics.npz`](racing/assets/tracks/crossover/mechanics.npz) · [`plan.npz`](racing/assets/tracks/crossover/plan.npz)

**`racing/assets/tracks/highland/`**

- [`mechanics.npz`](racing/assets/tracks/highland/mechanics.npz) · [`plan.npz`](racing/assets/tracks/highland/plan.npz)

**`racing/assets/tracks/parkland/`**

- [`mechanics.npz`](racing/assets/tracks/parkland/mechanics.npz) · [`plan.npz`](racing/assets/tracks/parkland/plan.npz)

**`racing/baseline/`**

- [`agent.py`](racing/baseline/agent.py) · [`design.json`](racing/baseline/design.json) · [`formula_driver.py`](racing/baseline/formula_driver.py) · [`mechanics.npz`](racing/baseline/mechanics.npz)
- [`plan.npz`](racing/baseline/plan.npz) · [`strategy.py`](racing/baseline/strategy.py)

**`racing/baseline/weights/`**

- [`bindings.npz`](racing/baseline/weights/bindings.npz)

**`racing/baseline/weights/crossover/`**

- [`mechanics.npz`](racing/baseline/weights/crossover/mechanics.npz) · [`plan.npz`](racing/baseline/weights/crossover/plan.npz)

**`racing/baseline/weights/highland/`**

- [`mechanics.npz`](racing/baseline/weights/highland/mechanics.npz) · [`plan.npz`](racing/baseline/weights/highland/plan.npz)

**`racing/baseline/weights/parkland/`**

- [`mechanics.npz`](racing/baseline/weights/parkland/mechanics.npz) · [`plan.npz`](racing/baseline/weights/parkland/plan.npz)

**`racing/candidate/`**

- [`agent.py`](racing/candidate/agent.py) · [`design.json`](racing/candidate/design.json) · [`formula_driver.py`](racing/candidate/formula_driver.py) · [`mechanics.npz`](racing/candidate/mechanics.npz)
- [`plan.npz`](racing/candidate/plan.npz) · [`strategy.py`](racing/candidate/strategy.py)

**`racing/candidate/weights/`**

- [`bindings.npz`](racing/candidate/weights/bindings.npz)

**`racing/candidate/weights/crossover/`**

- [`mechanics.npz`](racing/candidate/weights/crossover/mechanics.npz) · [`plan.npz`](racing/candidate/weights/crossover/plan.npz)

**`racing/candidate/weights/highland/`**

- [`mechanics.npz`](racing/candidate/weights/highland/mechanics.npz) · [`plan.npz`](racing/candidate/weights/highland/plan.npz)

**`racing/candidate/weights/parkland/`**

- [`mechanics.npz`](racing/candidate/weights/parkland/mechanics.npz) · [`plan.npz`](racing/candidate/weights/parkland/plan.npz)

**`racing/coach/`**

- [`gate_racing.py`](racing/coach/gate_racing.py) · [`racing_assets.py`](racing/coach/racing_assets.py) · [`racing_catalog.py`](racing/coach/racing_catalog.py) · [`racing_corner_screen.py`](racing/coach/racing_corner_screen.py)
- [`racing_coverage.py`](racing/coach/racing_coverage.py) · [`racing_cycle.py`](racing/coach/racing_cycle.py) · [`racing_damage_probe.py`](racing/coach/racing_damage_probe.py) · [`racing_distance_edit.py`](racing/coach/racing_distance_edit.py)
- [`racing_distance_runner.py`](racing/coach/racing_distance_runner.py) · [`racing_driver.py`](racing/coach/racing_driver.py) · [`racing_dynamics.py`](racing/coach/racing_dynamics.py) · [`racing_evaluation.py`](racing/coach/racing_evaluation.py)
- [`racing_execution.py`](racing/coach/racing_execution.py) · [`racing_exposure.py`](racing/coach/racing_exposure.py) · [`racing_fundamentals.py`](racing/coach/racing_fundamentals.py) · [`racing_incident.py`](racing/coach/racing_incident.py)
- [`racing_mac.py`](racing/coach/racing_mac.py) · [`racing_mac_runner.py`](racing/coach/racing_mac_runner.py) · [`racing_map_baseline.py`](racing/coach/racing_map_baseline.py) · [`racing_match_data.py`](racing/coach/racing_match_data.py)
- [`racing_pace.py`](racing/coach/racing_pace.py) · [`racing_pit_trial.py`](racing/coach/racing_pit_trial.py) · [`racing_profiles.py`](racing/coach/racing_profiles.py) · [`racing_prompt.py`](racing/coach/racing_prompt.py)
- [`racing_reference.py`](racing/coach/racing_reference.py) · [`racing_resources.py`](racing/coach/racing_resources.py) · [`racing_retained.py`](racing/coach/racing_retained.py) · [`racing_rules.py`](racing/coach/racing_rules.py)
- [`racing_trial_evidence.py`](racing/coach/racing_trial_evidence.py) · [`racing_workflow.py`](racing/coach/racing_workflow.py) · [`replay_racing.py`](racing/coach/replay_racing.py)

**`racing/runtime/`**

- [`agent.py`](racing/runtime/agent.py)

**`racing/sim/`**

- [`collect_racing.py`](racing/sim/collect_racing.py) · [`params.json`](racing/sim/params.json)

**`racing/tests/`**

- [`__init__.py`](racing/tests/__init__.py) · [`test_racing_catalog.py`](racing/tests/test_racing_catalog.py) · [`test_racing_classification.py`](racing/tests/test_racing_classification.py) · [`test_racing_completion.py`](racing/tests/test_racing_completion.py)
- [`test_racing_cycle.py`](racing/tests/test_racing_cycle.py) · [`test_racing_deferred_reason.py`](racing/tests/test_racing_deferred_reason.py) · [`test_racing_deferred_selection.py`](racing/tests/test_racing_deferred_selection.py) · [`test_racing_driver_rsi.py`](racing/tests/test_racing_driver_rsi.py)
- [`test_racing_evaluation.py`](racing/tests/test_racing_evaluation.py) · [`test_racing_execution.py`](racing/tests/test_racing_execution.py) · [`test_racing_exposure.py`](racing/tests/test_racing_exposure.py) · [`test_racing_fundamentals.py`](racing/tests/test_racing_fundamentals.py)
- [`test_racing_harness.py`](racing/tests/test_racing_harness.py) · [`test_racing_incident.py`](racing/tests/test_racing_incident.py) · [`test_racing_mac_workflow.py`](racing/tests/test_racing_mac_workflow.py) · [`test_racing_map_baseline.py`](racing/tests/test_racing_map_baseline.py)
- [`test_racing_match_data.py`](racing/tests/test_racing_match_data.py) · [`test_racing_pit_trial.py`](racing/tests/test_racing_pit_trial.py) · [`test_racing_reference.py`](racing/tests/test_racing_reference.py) · [`test_racing_refresh.py`](racing/tests/test_racing_refresh.py)
- [`test_racing_repeat_guard.py`](racing/tests/test_racing_repeat_guard.py) · [`test_racing_replay.py`](racing/tests/test_racing_replay.py) · [`test_racing_retained.py`](racing/tests/test_racing_retained.py) · [`test_racing_rsi_workflow.py`](racing/tests/test_racing_rsi_workflow.py)
- [`test_racing_workflow.py`](racing/tests/test_racing_workflow.py)

</details>

<details>
<summary>Shared tests</summary>

**`tests/`**

- [`__init__.py`](tests/__init__.py) · [`support.py`](tests/support.py) · [`test_analysis_match_focus.py`](tests/test_analysis_match_focus.py) · [`test_awareness.py`](tests/test_awareness.py)
- [`test_awareness_results.cjs`](tests/test_awareness_results.cjs) · [`test_code_review_skill.py`](tests/test_code_review_skill.py) · [`test_continuous_research.py`](tests/test_continuous_research.py) · [`test_draft_upload.py`](tests/test_draft_upload.py)
- [`test_encounters_and_maps.py`](tests/test_encounters_and_maps.py) · [`test_harness.py`](tests/test_harness.py) · [`test_hybrid_ml.py`](tests/test_hybrid_ml.py) · [`test_improvement_plan.py`](tests/test_improvement_plan.py)
- [`test_improvement_queue.py`](tests/test_improvement_queue.py) · [`test_json_format_recovery.py`](tests/test_json_format_recovery.py) · [`test_loss_streak.py`](tests/test_loss_streak.py) · [`test_manual_jobs.py`](tests/test_manual_jobs.py)
- [`test_map_awareness.py`](tests/test_map_awareness.py) · [`test_ml_results.cjs`](tests/test_ml_results.cjs) · [`test_model_output_budget.py`](tests/test_model_output_budget.py) · [`test_model_providers.py`](tests/test_model_providers.py)
- [`test_model_switch.py`](tests/test_model_switch.py) · [`test_model_test_isolation.py`](tests/test_model_test_isolation.py) · [`test_performance_watch.py`](tests/test_performance_watch.py) · [`test_prompt_stage_contracts.py`](tests/test_prompt_stage_contracts.py)
- [`test_queue_results.cjs`](tests/test_queue_results.cjs) · [`test_release_readiness.py`](tests/test_release_readiness.py) · [`test_release_recovery.py`](tests/test_release_recovery.py) · [`test_submission_files.cjs`](tests/test_submission_files.cjs)
- [`test_submission_files.py`](tests/test_submission_files.py) · [`test_training_sessions.py`](tests/test_training_sessions.py) · [`test_ui_attempt_status.py`](tests/test_ui_attempt_status.py) · [`test_validation_policy.py`](tests/test_validation_policy.py)

</details>
