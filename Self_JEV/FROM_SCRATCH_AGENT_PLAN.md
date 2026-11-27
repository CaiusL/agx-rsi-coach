# Agent plan: racing decision model from random weights

Pass this plan to the implementing agent. It is self-contained; the agent has not seen the originating conversation.

---

## Objective and confirmed decisions

Build a narrow-domain, language-aware **racing decision model trained entirely from random weights** on the user's Mac. No pretrained backbone, no pretrained tokenizer, no downloaded model weights as initialization. The user has explicitly confirmed:

- **Random weights, all mine.** Pretrain a small transformer from scratch on local/synthetic data, then decision-train it. Target ~26M parameters (64M only if measured throughput allows). Broad general-language ability is explicitly out of scope.
- **Racing decisions first.** First decision family: `pace_source` (`table` vs `grip`). Later families: speed caps, margins, pit timing. Inputs are semi-structured English situations + typed question + supplied candidate descriptions; output is structured probabilities over options, Jev-style (no free-text generation at decision time).
- **Local Mac training only.** Apple M5 Pro, 64 GB unified memory. No cloud GPUs, no rented compute.
- **Synthetic corpus is allowed and expected**, generated with the user's local Qwen (oMLX, Qwen3.8-27B-4bit) plus programmatic expansion.

This is a **separate build** from the fine-tuning loop in `/Users/caius/Projects/self_jev`. That loop has another owner; do not touch it.

## Hard boundaries

- Do **not** edit `/Users/caius/Projects/self_jev` or `/Users/caius/Projects/Comp/coach`. Read-only reference is allowed (e.g. the existing fine-tuned MiniLM checkpoint as an evaluation baseline).
- Create the new project in a fresh directory: `/Users/caius/Projects/jev-scratch` (default; the user may override).
- **Local only.** Any serving binds to loopback on this device. Never expose to LAN. Nothing is uploaded or published to AGX or any external service.
- Random initialization means exactly that: pretrained encoders/decoders (MiniLM, SmolLM, Qwen, MiniMind weights) may be used as **baselines or corpus generators only**, never as starting weights.
- Every stage ends with an explicit status — **done / held / skipped / failed** — plus measured evidence. A passing local fixture is not a result. Do not report estimated numbers as measured.
- Do not re-ask the user to confirm the decisions above. Stop and ask only at the stop conditions listed at the end.

## Environment facts (verified)

- Apple M5 Pro, 64 GB RAM; macOS (darwin arm64).
- PyTorch 2.13.0 (MPS backend), Transformers 5.15.0, MLX 0.32.2, NumPy 2.5.2, Node v24.
- Local Qwen via oMLX for corpus generation. Generation and training both consume unified memory — measure combined pressure; serialize them if needed. The user watches RAM.

## Evidence base (external; follow these, not repo intuition)

- **MiniMind** — full from-scratch pipeline (tokenizer → pretrain → SFT → DPO) in pure PyTorch; 64M model (8 layers, d_model 768, vocab 6,400, RoPE/RMSNorm/SwiGLU) trains in ~2 h on one RTX 3090; CPU/MPS paths exist. Closest template for this build. https://github.com/jingyaogong/minimind
- **TinyStories** — models <10M params learn fluent, grammatical English from synthetic narrow-domain stories. Justifies the synthetic-corpus bet. https://arxiv.org/abs/2305.07759
- **BabyLM / GPT-BERT** — 100M words suffices for real grammar; the 2024 winner (both tracks) uses one transformer stack with a hybrid masked+causal objective, usable as encoder or decoder. Adopt the hybrid objective. https://arxiv.org/html/2412.05149v1 , https://aclanthology.org/2024.conll-babylm.24/
- **phi-1 / Smol training handbook** — data quality and mix dominate architecture at small scale. https://arxiv.org/abs/2306.11644 , https://github.com/pprp/smol_training_zh
- **Measured MacBook numbers (M4, 24 GB, MPS)** — ~100k tok/s at 1M params, ~56k at 2.6M; 5 min → 1.8M params / 20M tokens / ppl 9.6 on TinyStories. MLX ≈ MPS at tiny scale; bottleneck is kernel launches (avoid gradient accumulation); SwiGLU helps; lr ~1e-3 works at tiny scale; Chinchilla ~20 tokens/param held. https://www.seangoedecke.com/model-on-a-mbp/
- **Base Labs decision-model recipe** — the decision post-training spec below comes from here (readout, mask, loss, abstention, data loop). https://labs.baseten.co/articles/mammoth-1-and-elephant-1-frontier-decision-models
- **Chinchilla** — ~20 tokens/param compute-optimal anchor. https://arxiv.org/abs/2203.15556
- **nanoGPT** — reference implementation with `--device=mps`. https://github.com/karpathy/nanoGPT

Any new technique the agent wants to introduce must be checked against a primary source first. Do not invent throughput, loss, or accuracy numbers.

## Staged assignment

### Stage 0 — Measure (gate for everything else)

1. Benchmark training throughput (tokens/s, real token counts, peak unified-memory pressure) at ~1M, ~8M, ~26M params on MPS and MLX, with the candidate architecture. Pick the framework by measurement, not preference.
2. Measure local Qwen generation tok/s.
3. Compute the main-run wall-clock estimate: `hours = tokens ÷ (tok/s × 3600)`. Label it an estimate derived from measured throughput.

**Deliverable:** a benchmark log with configs, measured tok/s, memory, and the implied training budget. **Stop condition:** if the 26M / 500M-token run projects to more than ~1 week, report back before starting it.

### Stage 1 — Corpus + tokenizer

The binding constraint: Qwen generates at tens of tok/s, so 500M generated tokens is months. Invert the TinyStories method:

1. Qwen writes **1–5M tokens of diverse templates and seed narratives** about racing situations, setups, weather, tyres, and outcomes (a day or two of background generation).
2. **Programmatic expansion** to the target volume: Python fills templates with randomized telemetry values, paraphrase banks, shuffled phrasing, and varied surface forms. This is free and fast; it is the bulk of the corpus.
3. Mix: start ~70% racing-domain / ~30% general English (a TinyStories subset or Simple English Wikipedia slice) so grammar is not racing-only. Treat the mix as an ablation, not dogma.
4. Dedup. **Decontaminate:** real match material reserved for evaluation must not appear in training text. Record provenance per shard; hash the dataset.
5. Train a BPE tokenizer on this corpus, vocab **4,096–8,192** (MiniMind's 6,400 is the anchor). Never reuse a pretrained tokenizer.

**Deliverable:** versioned corpus manifest (shard hashes, provenance, token counts measured with the new tokenizer) + tokenizer files.

### Stage 2 — Pilot (cheap go/no-go)

- ~1–3M params, ~50–100M tokens, a few hours. lr ~1e-3, no dropout, no gradient accumulation, context 256–512.
- **Gate:** validation loss falls steadily; samples are grammatical, domain-plausible text. If the gate fails, fix the corpus and retry once. **Stop condition:** two consecutive pilot failures → stop and report with loss curves and samples.

### Stage 3 — Main pretrain

- ~26M params: decoder-only, pre-norm, RoPE, RMSNorm, SwiGLU, ~8 layers, d_model 512–768, context 512. (64M only if Stage 0 supports it.)
- ~500M tokens (Chinchilla 20×). AdamW β=(0.9, 0.95), weight decay 0, grad clip 1.0, bf16, lr ~3e-4–6e-4 with warmup + cosine/WSD decay.
- **Hybrid GPT-BERT objective** (masked + causal in one stack; the paper's 3:1 causal:masked ratio is a starting point). Keep the model usable in bidirectional mode — Stage 4 needs it.
- Save checkpoints, seeds, dataset hash, hyperparameters, and the full training-history log under `runs/`. Resumable.
- Honest framing: this is ~20 tokens/param vs SmolLM2's thousands. Undertrained by general-model standards; the narrow domain is the bet. Report val loss and samples, not claims of general ability.

### Stage 4 — Decision post-training (Base Labs graft)

On the pretrained backbone, for the `pace_source` family first:

1. **Format:** shared prefix = system prompt + situation + question; per-candidate suffix ends at the answer position.
2. **Readout:** softmax over the existing LM-head logits of the option-letter tokens at the answer position. No new head, no generation.
3. **Attention:** block-bidirectional mask — token i attends to j iff block(j) ≤ block(i) (prefix block 0, suffix block 1). Prefix never sees suffix, so the prefix KV cache is shareable across candidates/questions. (Published ablation: +3.8 over causal.)
4. **Loss:** CE + Brier, λ=1: `L = −Σ yᵢ log pᵢ + Σ(pᵢ − yᵢ)²`.
5. **Trained abstention:** randomly add an "I don't know" option and randomly remove the correct answer; target 100% IDK when removed or when P(correct) < τ≈0.5, else 0%.
6. **Labels:** preferences from recorded outcomes only; neutral candidate descriptions, independently randomized option IDs, shuffled order; no outcome fields in inputs; ambiguous comparisons stay unresolved and are excluded.
7. **Data loop:** train → find failure modes → generate targeted synthetic fixes → verify labels (deterministic program or independent judge agreement) → reject ambiguous items → decontaminate vs eval → short pilot run before a new source enters the mix.

### Stage 5 — Evaluation and acceptance

- **Grouped splits:** all paraphrases/variants of one situation (and one match) on one side. Reserve separate groups for checkpoint selection, calibration, final test.
- **Baselines:** training-derived majority choice; the from-scratch model before decision training; and the existing fine-tuned MiniLM checkpoint (read-only baseline — the number to beat, not the idea).
- **Gates:** held-out macro F1 ≥ majority + 0.10 for the decision family; report ECE/Brier calibration; option-order, option-ID, paraphrase, and numeric-boundary tests; abstention coverage; label-free self-consistency flip rate (ask twice, measure flips).
- **Numeric mitigation:** tiny models are weak at raw arithmetic — render numbers raw *and* bucketed ("wetness 0.55, high") and test boundaries explicitly.
- **Outcome claims:** text accuracy is not racing improvement. Any claim of on-track benefit requires live paired evidence with a predeclared comparison and a positive lower 95% confidence bound, completion/legality checks passing. Without it, the build is a **research draft** and must be labeled one.

## Reporting requirements

- Per stage: explicit done/held/skipped/failed status, measured numbers (tok/s, tokens, loss, memory), artifact paths + hashes, seeds, and exact reproducible commands.
- Final report: checkpoint + dataset manifest + baseline comparison + calibration results + which gates passed/failed, distinguishing text-choice accuracy from measured racing improvement.
- Show real evidence (logs, diffs, curves). Never present a fixture pass as performance.

## Stop-and-ask conditions

1. Stage 0 projects >~1 week for the main run.
2. Two consecutive pilot-gate failures.
3. Any step would require editing `self_jev`/`coach`, pretrained initialization, cloud compute, LAN exposure, or publishing — all forbidden; stop and ask instead.
4. Memory pressure threatens the user's running oMLX session — serialize workloads or ask.