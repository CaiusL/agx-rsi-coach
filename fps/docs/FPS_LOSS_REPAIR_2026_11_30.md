# v87 replay repair — 30 November 2026

## Scope and implementation plan

Repair the executable used in the reviewed Molo and Nevaio losses. The
repository's default `fps/runtime/agent.py` is an older template, so editing that
file would not repair the reviewed package. This implementation applies a
strictly version-bound patch to an original v87 ZIP supplied locally by the
operator. The full executable reference and replay exports are not distributed
in this repository.

1. Require the exact reviewed source and package hashes.
2. Finalize every live action with an explicit firearm selection, preserving
   intentional selections and objective/utility controls.
3. Remove the contradictory first-shot speed veto and improve continuous visible
   body tracking without widening the firing gate.
4. Repair remote, same-site post-plant routing and the reviewed public approach
   headings, preserving checked navigation and objective priority.
5. Qualify the repaired executable locally against the original input, and keep
   ordinary repository tests portable using synthetic inputs and existing
   tracked public geometry.
6. Run clean-checkout Python 3.11/3.13 and dashboard gates before updating
   `Snapshot`.

Official AGX deployment and protected runtime pin changes remain separately
authorized operations under `AGENTS.md` and
`.cursor/rules/comp-agx-authorization.mdc`. The builder makes no network requests
and does not select, enqueue, upload, or activate a candidate.

## Findings and repairs

The reviewed package has SHA-256
`5857e05ad32f814d9a597790eea9ae884d5b3e7b524b43d7da387f08e515c54c`;
its `agent.py` has SHA-256
`64cddd64282b9a46a56d316c95a6bc5539485dae24e50f0139dcc3489eff8e6e`.
These identities also appear in the repository's existing v87 runtime lock.
The descriptions below summarize local review findings; they do not embed the
underlying executable, observations, or opponent trajectories.

### Explicit firearm selection

Some navigation exits returned only zero movement. The applied actions showed
that an omitted `weapon_slot` selected the pistol instead of preserving the
primary. On renewed contact, drawing the primary again consumed part of the
firing opportunity.

`_finalize_live_action` runs at the final `act` boundary, after tactical overrides
and navigation recovery. An omitted slot becomes the owned primary, or the
pistol when there is no primary. Explicit selections retain priority. Plant,
defuse, reload, throw, movement, and aim controls are preserved. The boundary
also covers caught planning exceptions and neutral fallbacks.

### First-shot consistency

In the reviewed long-range rifle encounter, `fight()` authorized an aligned shot
but `_settled_long_attack_shot()` changed `fire` back to false because the agent
was still slowing down. The opponent killed it before that second gate released.

The repair removes this contradictory speed veto. Existing alignment,
blindness, ammunition, reload, switching, cooldown, trigger, and burst checks
retain authority. It restores a firing opportunity; it does not establish a
counterfactual hit, kill, or round result.

### Continuous visible body tracking

In the reviewed MP9 encounter, the agent repeatedly aimed at the previous body
bearing of a laterally moving target. Its residual error remained just outside
the firing tolerance.

The new estimator uses three consecutive visible samples from the same target,
weapon, round, aim part, and stances. Only a settled observer with small,
consistent target motion can use the estimate. Lead is limited to one 50 ms
decision, at most 0.012 radians and 0.50 m of displacement. It affects non-firing
steering only; the existing shot gate is unchanged.

Occlusion, identity changes, stance changes, round transitions, missing samples,
abrupt motion, and unsupported own movement invalidate the estimate. Alternate
stance evaluation snapshots the new memory with the existing aim memory.

### Same-site post-plant route reconnection

After a teammate planted, the reviewed agent remained far from the site and
emitted repeated zero-movement actions. The original transition condition
checked the previous **goal's** distance from the site. A formation point already
at that site therefore suppressed the support redirect when replaced by a
post-plant position, despite the player still being remote.

The repaired condition also considers the player's distance for an observed
friendly plant, including a cold callback with no previous goal. The flag selects
the existing checked CT transit planner and its existing start-attachment retry.
Connector ranges, clearance checks, CPU ceilings, and retry mechanics remain
unchanged. No unchecked straight-line movement is introduced.

### Public lane headings

At the existing Molo MP9 hold, the patch uses an already-authored warehouse
heading after checking its ray from the actual eye. The old near crossing must
remain within 0.75 radians of the new bearing. The hold position is unchanged.

The repaired Nevaio A-corridor and B-retake watches require a clear ray from the
actual eye or a short checked forecast. The forecast checks the intervening ray
as well. At most three ray queries are used, with the existing optional deadline
and a 2 ms local slice. Cached results require the same map, eye, target, and
forecast. A proposed turn with blocked geometry was excluded.

The movement-frame correction is scoped to these Nevaio watches. It preserves
three-substep command direction at constant speed; collision and acceleration
remain the engine's responsibility. Urgent retakes preserve full movement
magnitude. Combat, recent contact, defuse/plant, reload, utility, ladder,
blindness, alerts, and active peeks retain priority.

## Build the local candidate

Supply the original v87 package explicitly:

```bash
python -m coach.fps_loss_repair \
  --reference /path/to/original-v87.zip \
  --output /tmp/fps-v87-loss-repair
```

The command writes:

- `candidate.zip`: the executable candidate package.
- `agent.py`: its repaired source for local review.
- `manifest.json`: baseline/candidate member hashes and local-candidate status.

The source archive stays at its supplied path. A different source, changed
archive, unexpected member list, or repeated patch fails closed. Only
`agent.py` changes inside the generated ZIP; strategy, helpers, weights, and all
other members remain byte-identical to the supplied v87 archive.

No credentials, AGX connection, automatic archive download, or protected-runtime
update is performed. A checkout without the original package can still run all
ordinary tests; building this exact candidate requires that local operator input.

## Verification

### Portable repository checks

The checked-in tests use authored synthetic controllers/observations and geometry
already tracked in the repository. They verify patch boundaries, action
selection, prediction bounds and resets, route-transition predicates, sightline
guards, tactical priority, deterministic packaging, and exact-input rejection.
They do not claim to contain a complete v87 replay or replace full-package
qualification.

```bash
python -m pytest -q \
  fps/tests/test_fps_loss_repair.py \
  fps/tests/test_fps_loss_repair_combat.py \
  fps/tests/test_fps_loss_repair_navigation.py
```

Required integration commands, in a fresh environment and clean checkout for
each gate version (Python 3.11 and 3.13):

```bash
python -m pip install -r requirements-dev.txt
python -m pip check
python -m pytest -q -rs
python -m coach self-check
node tests/test_retained_status.cjs
```

The reduced publication passed these gates on 30 November 2026. Each Python
version used a separate clean detached checkout and fresh environment.

| Gate | Python 3.11.18 | Python 3.13.5 |
| --- | ---: | ---: |
| Complete pytest suite | 1,408 passed | 1,408 passed |
| Existing skips | 119 | 119 |
| Subtests | 264 passed | 264 passed |
| Dependency compatibility | Passed | Passed |
| Default FPS/Racing self-check | Passed | Passed |
| Checkout after verification | Clean | Clean |

All **105 new portable regressions** passed: 21 package/action-boundary tests,
41 combat tests, and 43 navigation tests. The 119 skip reasons exactly match the
original clean baseline; none of the new tests depends on private retained
state. Neither checkout created a `state/` directory.

Existing Python dashboard regressions also passed. The separate Node check
passed all three groups: retained status lifecycle, Racing readiness, and current
research holds overriding stale metadata. Implementation and the required local
integration checks are complete; these results do not constitute AGX admission
or match-performance qualification.

### Local original-package qualification

Before reducing the publication to source patches and synthetic tests, the
combined repair was exercised locally against the exact original v87 package
and the relevant recorded observations. The checks reproduced the original
first-shot veto, accidental slot selection, and moving-body tracking failure.
The repaired controller preserved valid firing decisions and reached a valid
body-aim window without widening its tolerance. A normal buy → live → plant
sequence using production deadlines resumed checked movement where the original
controller remained neutral for 200 callbacks. These inputs remain local.

The publication reduction changes input handling and test data, not the repaired
executable. Rebuilding from the original package yields candidate SHA-256
`83aa35c0ba892776d87557044f9e2018869d984f0d5632cf1d50376d8c80cb59`;
its `agent.py` has SHA-256
`dd5997cf428e7fab2d75aea15ab149752bfd4a8f811a61634ee6895cd14ea607`.

The default self-check exercises the existing FPS/Racing templates. Local
original-package qualification and portable patch tests cover the v87 repair.
Official admission and match-performance qualification remain separate steps.

## Remaining evaluation

These changes address demonstrated action, aim, and route defects. They do not
establish a win-rate improvement. Team outcomes, weapon matchups, spread,
opponent policies, utility use, and exposure on other routes still matter. The
existing purchases and utility policy remain unchanged pending a validated
tactical replacement.

For subsequent authorized match evaluation, compare accidental weapon draws,
first-contact shot latency, zero-shot deaths, damage received before visibility,
post-plant participation, route-idle duration, and callback CPU use. Include
successful plant/defuse sequences as well as the repaired failure cases.
