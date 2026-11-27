# Important notes on AGX FPS strategy faults

Verified against the official AGX FPS guide on November 18, 2026. These notes cover the Python contract `rsi-fps-5.5`. Historical matches retain the contract they were run under. [Official English guide](https://agx.cool/docs/agent/fps.en.md)

When a strategy faults, AGX records the fault, disables the strategy for the affected seat, and applies neutral controls to that seat for the rest of the match. [§9, Budgets and over-limit handling](https://agx.cool/#/docs/fps?section=budgets)

1. **Seat forfeited.** The match UI marks the affected player slot as forfeited. If all ten seats fail, AGX records an all-seats-forfeited result. Ratings stay unchanged, and every seat counts toward win-rate calculations with zero win credit. [§9](https://agx.cool/#/docs/fps?section=budgets)
2. **Execution budget exhausted.** Each seat gets **64 cumulative CPU seconds per match**, including initialization. The limits within that total are **2 seconds** for initialization, **1 second** for the first `act(observation)` call, and **50 milliseconds** for each subsequent call. The first call's CPU time includes observation decoding and response encoding. The total does not reset between rounds or halves. [§9](https://agx.cool/#/docs/fps?section=budgets)
3. **Runtime error.** An exception raised by the strategy triggers a participant fault. [§9](https://agx.cool/#/docs/fps?section=budgets)
4. **Invalid action.** Extra keys, wrong types, non-finite numbers, invalid enum values, and out-of-range controls can trigger a fault. An empty action (`{}`) is legal. A valid purchase or interaction that is unavailable in the current game state produces a rejection receipt and leaves the strategy active. [§6, Complete action contract](https://agx.cool/#/docs/fps?section=action-schema)
5. **Memory limit exceeded.** Running out of memory triggers a participant fault. The current Python runtime profile sets the applicable memory limit. [§9](https://agx.cool/#/docs/fps?section=budgets)

## Where to check a match

The match result's `faults` field gives fault counts per seat. In your downloadable `training.jsonl`, check the `fault` field on decision rows for your seat alongside `observation`, `action`, and `applied_action`. The final `export_complete` row confirms that the export is complete. [Official English guide, Match logs and replays](https://agx.cool/docs/agent/fps.en.md)
