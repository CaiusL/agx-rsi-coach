# AGX RSI Coach

A local strategy-improvement harness for [AGX](https://agx.cool/) **Racing** and **FPS** competitions. It reads verified own-seat replays and public match feedback, asks a language model for a focused revision, validates the candidate locally, and stages a draft before releasing it to AGX.

- **Zero in-match LLM calls:** Submitted agents run purely from local code, strategies, and frozen weights.
- **Singleton publisher + isolated worker:** One `coach` process owns canonical state and AGX releases while an isolated research worker runs model calls and validation.
- **Provider-agnostic:** Supports **oMLX**, **OpenAI**, **OpenRouter**, or any **OpenAI-compatible Chat Completions API**.

## Setup

Requires **Python 3.11+** on **macOS or Linux** (POSIX locks and timers).

```bash
git clone https://github.com/CaiusL/agx-rsi-coach.git
cd agx-rsi-coach
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Register your competition agents on the AGX website and set `AGX_API_KEY` in `.env`, then configure a model provider below. Verify a clean installation with:

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q -rs
python -m coach self-check
```

All ordinary tests use self-contained fixtures and require no `state/` directory, live account keys, or network access (unmocked model requests fail locally before reaching a provider).

## Model Providers

Edit `.env`, then restart `coach run` and `coach ui`. Set base URL, model ID, and key together:

| Provider | `.env` settings | Notes |
| --- | --- | --- |
| **oMLX** (local) | `LLM_PROVIDER=omlx`, `LLM_BASE_URL=http://127.0.0.1:8000/v1`, `LLM_MODEL=Qwen3.8-27B-4bit`, `LLM_API_KEY=` | Legacy `OMLX_*` variables also work. |
| **OpenAI** | `LLM_PROVIDER=openai`, `LLM_BASE_URL=https://api.openai.com/v1`, `LLM_MODEL=<model-id>`, `LLM_API_KEY=<key>` | Uses `max_completion_tokens`; omits sampling unless overridden. |
| **OpenRouter** | `LLM_PROVIDER=openrouter`, `LLM_BASE_URL=https://openrouter.ai/api/v1`, `LLM_MODEL=<provider/model>`, `LLM_API_KEY=<key>` | Standard Chat Completions interface. |
| **Other compatible** | `LLM_PROVIDER=openai_compatible`, plus `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` | Override `LLM_TOKEN_FIELD` / `LLM_SEND_SAMPLING` only if needed. |

- Hosted providers never silently fall back to local models; optional fallbacks use comma-separated `LLM_FALLBACK_MODELS`.
- Configure `QWEN_API_KEY`, `QWEN_BASE_URL`, `QWEN_MODEL_1`, and `QWEN_MODEL_2` to switch between local oMLX and API models from the dashboard's **Harness model** panel.

## Run & Dashboard

Start the coach and web console in separate terminals (run only **one** coach against a checkout's `state/` directory):

```bash
python -m coach run
python -m coach ui    # http://127.0.0.1:8765 (keep on loopback)
```

New installations start in manual mode — starting the services alone does not trigger model calls or AGX uploads.

### Dashboard Controls (`http://127.0.0.1:8765`)

- **Run sim + improve / Stop session:** Starts or stops a per-game session. Releases require **2 completed matches** since that game's last upload (or 1st entry with no prior match) and submit **12 minutes before the next round**, after snapshotting 1 minute earlier. Research continues in the background for subsequent rounds.
- **Upload to AGX / Test upload:** Immediately uploads the selected snapshot to the active target account, or submits to a dummy AGX key for admission testing.
- **Uploads & Pause all uploads:** Selects the active release account (`AGX_API_KEY`, `AGX_API_KEY_2`, `AGX_API_KEY_3`) or halts all outgoing AGX writes while keeping match polling and local research running.
- **Monitoring accounts:** Chooses which account supplies replays and baselines per game (results and drafts stay isolated per account). Register missing manual ZIPs at `state/releases/by-sha256/<sha256>.zip` or via `register-archive`.
- **Next submission:** Displays each game's selected version, scheduled upload time, and reproducible ZIP contents.

### Common CLI Commands

```bash
python -m coach status                         # Local state and AGX schedule
python -m coach self-check                     # Build and validate both starter bundles
python -m coach gate                           # Deterministic FPS fixture check
python -m coach racing-eval                    # Racing calibration & local replay check (no upload)
python -m coach dry-run                        # Local proposals without upload (pause running coach first)
python -m coach rewrite                        # Generate and validate an FPS plan locally (no upload)
python -m coach register-archive PATH          # Pin an exact local ZIP into state/releases/by-sha256/
python -m coach pin-fps-plan TRIAL_DIR         # Locally adopt a verified manual FPS build
```

## Validation & Safety

- **Strict vs. experimental admission:** Configured per game in ignored `state/validation-policy.json` (e.g. `{"games":{"fps":"experimental","racing":"experimental"}}`). In both modes, source/package integrity, import/API contracts, legal finite actions, map/asset binding, and recorded-input exceptions remain hard blockers; `experimental` turns synthetic simulator fixtures into advisory feedback while live AGX matches decide performance.
- **Counted series & upload caps:** Set `COUNTED_START_AT` (timezone-aware ISO timestamp, e.g. `2026-11-15T00:00:00+08:00`) to track a clean counted window, and optional `AGX_MAX_UPLOADS_PER_DAY` for a UTC daily upload ceiling across both games.
- **Disk retention:** Local replays, trial outputs, credentials, and reproducible bundles stay inside git-ignored `state/`. Set `state/retention.json` to `{"mode":"latest_per_game"}` to keep raw exports only for each game's latest match after Markdown summaries are written.

## Project Layout

| Folder | Contents |
| --- | --- |
| [`fps/`](fps/) | FPS coach modules, agent runtime, navigation assets, starter kit, tests, and docs |
| [`racing/`](racing/) | Racing coach modules, driver runtime, track assets, GPU simulator, tests, and docs |
| [`coach/`](coach/) | Shared CLI, provider adapters, AGX client, match collection, publisher, and UI |
| [`sim/`](sim/) | Simulator runners for both games |
| [`tests/`](tests/) | Shared regression tests and deterministic fixtures |
| [`docs/`](docs/) | Extended operational, validation, and simulator documentation |
| `state/` | Git-ignored local match history, caches, logs, and prepared bundles |

## Documentation & License

- [Operational & validation reference](docs/OPERATIONS_AND_VALIDATION.md) — deep release workflows, `experimental` admission details, Awareness/export pipelines, `fpssim` navigation checks, ML commands, and v87 repair reproduction.
- [Racing RSI workflow](racing/RACING_RSI.md) — evidence-driven champion–challenger Racing workflow.
- [FPS foundation & RSI dossier](fps/docs/FPS_FOUNDATION_AND_RSI.md) · [v87 repair notes](fps/docs/FPS_LOSS_REPAIR_2026_11_30.md)
- [Architecture](ARCHITECTURE.md) · [Project map](PROJECT_MAP.md) · [Harness functions](HARNESS_FUNCTIONS.md) · [Change history](CHANGE_HISTORY.md)
- [Code review criteria](skills/agx-code-quality/SKILL.md) · [Third-party notices](NOTICE)
