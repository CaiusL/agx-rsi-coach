# COMP operation authorization

Local harness development, local candidate qualification and official AGX deployment are three separately authorized operations. Authorization for local development or testing never authorizes uploading a bundle or activating an agent on AGX.

Require explicit operator authorization for official AGX writes, hosted rollbacks and manual FPS runtime pin overrides outside a verified monitored build. When the monitored account's own AGX-admitted FPS build has both a verified healthy own-seat replay and an exact byte-matching local ZIP passing all local runtime and preservation gates, FPS automatically adopts that verified build as its publishable tactical baseline while keeping `agent.py`, protected helpers and navigation weights frozen from model edits. In monitoring-only mode, collect official results and evidence through read operations and keep research, selection and publication suspended.

Follow the [project authorization rule](.cursor/rules/comp-agx-authorization.mdc) for the scope of each operation.

# COMP development requirements

These apply to every change in this repository, including changes made by agents.

1. Ordinary tests must not require private local state. A test that needs a reference package, map record or evaluation must use a self-contained deterministic fixture; tests must pass from a clean checkout with no ignored state directories present.
2. Concurrent FPS and Racing changes to shared files require integration review. When both projects change shared coach modules, schemas, persistence or the test matrix in the same period, review the combined behavior before declaring either change ready.
3. Full clean-checkout tests on Python 3.11 and 3.13 are mandatory before declaring merge readiness. Run the complete suite in fresh environments on both versions; partial or single-version runs are not merge evidence.
4. Implementation completion and integration readiness are reported separately. State that the code is implemented and locally verified, then state whether integration is ready (clean-checkout both versions, self-checks, dashboard regressions) with the actual results.
