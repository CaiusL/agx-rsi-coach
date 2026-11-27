# Self-JEV racing model agent brief

Build a local, language-aware decision model that selects racing settings from supplied options and improves race outcomes. Continue by fine-tuning an open-source encoder. A focused racing model is achievable on the existing Mac. Training a broadly capable decision model from random weights would require substantially broader data and compute.

## Starting point

The implementation project is `/Users/caius/Projects/self_jev`. This brief is saved alongside the earlier handoff in `/Users/caius/Projects/Comp/Self_JEV`. The current objective supersedes that handoff's FPS focus.

The project already fine-tunes `cross-encoder/ms-marco-MiniLM-L6-v2` through PyTorch. Continue with this backbone for the first experiment. It scores a question and situation against each candidate description. Train the encoder and scorer using measured preferences between racing options. Jev provides the reference interaction pattern of state, typed question, supplied choices, and structured probabilities. [MiniLM model documentation](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2), [Jev interface documentation](https://docs.typesafe.ai/introduction.md)

The current `racing_pace.py` contains 16 manually labelled narratives, divided into eight training, four selection, and four test examples. Its saved checkpoint reports macro F1 of 0.733 against a majority baseline of 0.333. This establishes a small text-classification result. Its effect on finishing place requires outcome evaluation.

## First deliverable

Implement a reproducible training and evaluation pipeline for the existing `pace_source` choice between `table` and `grip`. Evaluate both executable implementations. The first milestone is a local checkpoint, evaluation report, and traceable racing draft.

After that decision meets the acceptance criteria, extend the same approach to settings the driver consumes, including margins, preview, latency, lookahead, yaw gain, throttle gain, brake gain, pit timing, and the front-slide multipliers. Verify each setting's path into executable driver behaviour before collecting experiments.

## Build useful supervision

Use the available racing history and code from both projects. The local `Comp` inventory on 17 November 2026 contains 56 completed match logs across Highland, Parkland, and Crossover, 37 archived match summaries, and 100 racing build archives. The logs contain played strategies and recorded results. Archive count includes prepared builds, so establish which code actually played before assigning outcome labels.

The imported corpus belongs under `data/imports/comp-racing-history-20261117/` in the implementation project. Begin with its `README.md`, `manifest.json`, `matches.jsonl`, and `bundles.jsonl`. These provide local provenance and access to the exported source files through the other agent's account.

- Join each result to its exact code using verified source hashes or version identities linked to archive hashes. Record unresolved joins explicitly. Use the parsed played strategy as available evidence while preserving uncertainty about its code identity.
- Extract the relevant control function, parameter values, and changes between code versions into bounded model inputs. Use the full archived code for inspection and retrieval. Separate recorded outcomes from pre-decision features during example construction.
- Ingest successes, retirements, disqualifications, and failed experiments with their observed conditions. Build independent comparison groups, then reserve groups for evaluation before generating paraphrases.
- Historical summaries retain setup and outcome evidence after raw retention. The inventory has one complete own-seat raw trace. Record each source's available detail and use compact derived datasets for continuing collection.

- Store each experiment's base code and setup hashes, changed setting, candidate values, track, weather, tyres, opponents, seed when available, results, and data provenance.
- Prefer paired rollouts that start from equivalent conditions and change one setting. Record legal completion, distance, finishing place, elapsed time, penalties, and retirement. Compare elapsed times over equal completed distance.
- The supplied local simulators are approximations. Tag their results accordingly. Actual AGX results collected under different conditions provide observational evidence, with those differences recorded. A faster opponent's finish alone cannot identify the effect of our setting.
- Derive training preferences from recorded outcomes. Keep ambiguous comparisons explicitly unresolved. Use rules for legality checks and documented fallbacks. Record the origin of every label.
- Model inputs contain information available before the decision. Future results supply supervision. Use neutral candidate descriptions, independently randomized option IDs, and shuffled order so wording such as "winning" cannot reveal the answer.

Begin with the available experiments and report the number of independent comparisons after grouping. Prioritize collecting missing outcome evidence before increasing model size or training duration.

## Train and evaluate

Use the existing MiniLM backbone and local Apple MPS training. Apply cross-entropy over candidate scores for clear winning choices. Record ties and unknown comparisons separately. Save the dataset hash, source revision, model initialization, hyperparameters, random seeds, checkpoint, and training history under `runs/`.

Assign independent experiment groups to training, checkpoint selection, calibration, and final testing. A proposed default is 70/10/10/10 when the independent sample count supports it. Keep all paraphrases, adjacent samples, and variants of one experiment together. Reserve additional tracks or conditions to assess generalization. Fit temperature on the calibration partition.

For every decision family, compare against the unadapted encoder, the incumbent policy, and the constant majority choice determined from training data. Report macro F1 over the fixed choice set, coverage, calibration, and performance by condition. Include option-order, option-ID, paraphrase, and numeric-boundary tests. Report abstentions in the full-test results and in the coverage figure.

## Enforce release criteria

Implement these checks in the actual publication path and bind them to the exact dataset, checkpoint, evaluation report, and ZIP hashes.

- Each deployed decision family must achieve held-out macro F1 at least 0.10 above its training-derived majority baseline.
- Outcome evaluation must show that the selected behaviour improves the declared racing objective against the incumbent. Predeclare the comparison method and uncertainty calculation. For paired trials, require a positive lower 95% confidence bound on the mean improvement, with completion and legality checks passing.
- When available evidence cannot support either test, record the build as a research draft. A four-example narrative test requires further independent outcome evidence before release qualification.
- Apply model choices only where executable support and confidence criteria pass. Record `source: model` or `source: fallback`, the chosen value, checkpoint identity, and reason for every setting. A build that applies only fallbacks remains a research draft.

Add regression tests showing that failed or missing evaluation, mismatched hashes, and a fallback-only draft prevent publication. The current draft code records `trusted` as metadata, so inspect and connect the publishing checks explicitly.

## Completion report

Deliver the trained checkpoint, versioned dataset manifest, baseline comparisons, outcome evaluation with uncertainty, reproducible commands, and a draft ZIP with its critique. State which decisions the model learned, which used fallbacks, and which release criteria passed. Distinguish text-choice accuracy from measured racing improvement when reporting results.
