"""Prompts for the local counter-strategy call."""

from __future__ import annotations

import ast
import hashlib
import json
import re
from coach.validation_policy import prompt as admission_prompt
from coach.racing_rules import ORDER as RACING_ORDER

RACING_CARD = """
You are writing the next racing strategy for one car in a 10-car AGX Formula race.
Track varies between Parkland, Highland and Crossover; read the current track_id. One qualifying lap, four race laps. Dry finishers must use two dry compounds.
Driver algorithm revisions are enabled. A setup experiment changes one field in this JSON object;
a driver experiment instead revises one existing Driver method and preserves every setup value:
{
  "name": "short id",
  "thesis": "why this counters the current best",
  "qual_margin": 0.97 to 1.0,
  "race_margin": 0.97 to 1.0,
  "preview": 0.12 to 0.40,
  "latency": 0.02 to 0.10,
  "ld_min": 6 to 10,
  "ld_time": 0.25 to 0.45,
  "yaw_gain": 0.5 to 1.2,
  "kv": 1.0 to 2.2,
  "brake_gain": 0.95 to 1.15,
  "stops": [{"lap": 1 or 2, "compound": "soft"|"medium"|"hard", "request_ahead_m": 120 to 200}],
  "front_wing": 18 to 25,
  "rear_wing": 18 to 26,
  "fuel_load_kg": 7 to 14,
  "ballast_kg": 20 to 40,
  "radiator_opening": 0.55 to 0.85,
  "ers_harvest_level": 4 to 6,
  "start_compound": "soft"|"medium"|"hard",
  "pressure_front_psi": 27 to 30,
  "pressure_rear_psi": 26 to 30
}
Lower rank is better (0 wins). Rank 6 is 7th of 10. A dry car on one compound is unclassified.
""" + RACING_ORDER + """
Exact ties use seat order. Compare equal-lap crossings and matched track sections against the top two.
Use public setup, pit, weather and incident evidence to prioritize the cause of the gap.
Protect the car first. Preserve collision, road-edge, grip, sliding and pit safeguards during a pace experiment.
After the flag, finish the current lap. Classification requires floor(0.9 * winner completed laps):
if the winner completes 4 laps, 3 laps can qualify. A fixed four-lap finish is NOT the classification threshold.
Unclassified cars receive zero display points; platform rating follows placing, not those display points.
Eligible retirees retain their lap-based rank. Cars still running at the absolute deadline are unfinished,
not retired. Disqualified cars rank last. Dry finishers must use two DIFFERENT dry compounds.
Use final published classification; finished-event arrival positions can differ from final lap-based order.
Improve lap completion and crossing order. Compare elapsed times only for equal lap counts on comparable tracks/weather.
Optional map_profiles maps parkland/highland/crossover to overrides of the nine controller
fields and stops only. The wrapper applies each profile to its track-matched driver assets.
Unknown tracks never borrow another profile. Fuel/wings/start tyre and other sealed car
design fields stay global: they cannot be changed after in-game track detection.
Use the map catalog to change ONE matched-track profile/lever, preserving other profiles.
These fields are setup levers. Driver methods are also available as separate code experiments.
Racing selection uses whole-match-validated two-second local rollouts when supported.
A compatibility pass or changed command is not an improvement. A candidate must improve
the baseline and selected incumbent on matched scenarios. Without a validated model,
one bounded official calibration trial can be retained; later unranked alternatives
cannot replace it. Never claim that the shared lap-context simulator trained a racing policy.
For track-specific path/speed optimization, target track_profile and name the exact track.
This searches public geometry with matched empirical envelopes, packages an immutable
numeric profile, and uses the same replay and selection checks. Preserve car/setup values.
Check max/min expressions and units numerically before describing a control effect.
ERS mode event counts are not boost duration or deployed energy. Compare phase-matched
decision durations, observed power and SOC before assigning an ERS cause. A slower car
can request less boost because its speed target is lower; event counts do not resolve causality.
WHAT REACHES THE CAR:
- The driver file loads plan.npz and mechanics.npz. It does not open design.json.
  The platform builds the car from design.json, and the public recording publishes that car
  as design_summary for every seat. Fuel, wings, radiator, ballast, ERS, pressures, and the
  start compound in this book are written into design.json and appear in that summary.
- Ride height, front weight, gear ratios, final drive, and brake bias stay on the sealed
  template. When the field table says they are the same on every car, they are not the
  measured difference.
- The nine control fields and the stops are applied to the driver every tick. A car field
  the field table shows on a faster car is also a live lever. Change one lever.
- The pit and tracking details below describe the supplied template. If the current
  Driver source has been revised, inspect that exact source and its bound telemetry;
  do not treat these template details as proof of the revised method's behavior.
- Pit stops are conditional, not a fixed toll. In Driver.pit():
  * wet_race latches on the first tick whose condition is "wet" and never clears.
  * Once wet_race is set, the scheduled stop is CANCELLED unless max tyre wear exceeds 0.8,
    and the two-compound obligation is waived. A wet race therefore usually has NO stops at all.
  * No stop is ever taken on the final lap, and a lap-0 stop on soft is skipped.
  * In wet conditions a car not on soft is forced onto soft at the next opportunity.
  Read actual pit events; wet races can still include emergency or compound-change stops.
  Do not infer that a stop occurred or was skipped when recording data is missing.
- Wetness scales the tracking gains directly. The driver's safety margin is 1.45 + wet*0.65*(1+thermal),
  its baseline steering lookahead is max(ld_min + 3*wet*(1+thermal), ld_time*v*(1+0.2*wet)), its steer rate is
  scaled by sqrt(1-0.45*wet) and its braking by (1-0.45*wet). So ld_min, ld_time, yaw_gain, kv,
  brake_gain, preview and latency all behave differently in the wet than in the dry. A gain that is
  correct on a dry lap can be wrong on a wet one. The recording reports the peak track wetness.
- qual_margin and race_margin scale the speed reference. 1.0 is full attack; lower is slower.
  Finishing alone does not prove that a margin is stable or optimal.
The evidence carries the public recording when one exists: our qualifying lap, the race lap times
actually published, the weather transition and peak wetness, completed stops and pit requests for
the whole field, our passes made and conceded, our ERS mode histogram and battery range, the
finish time and gap to the winner, and each seat's design_summary from public_static. Those are
measured. The match ranks array can disagree with the recording; the recording wins.
A name ahead of us is still not a tire choice.
EXPERIMENT RULES:
1. Read track_id, asset binding, retirement/design-rejection status and weather before pace.
   Different tracks cannot be compared as a controlled tuning experiment. A retirement from
   damage or mismatched path assets is a reliability failure, not merely a slow finishing lap.
2. Missing recording fields mean UNKNOWN, never dry weather or zero stops. Do not invent
   qualifying times, causes, or weather. A DNF has no classified finish time.
3. Compare like tracks and similar conditions, keeping every other book field constant.
   Peak wetness alone does not match a whole weather trajectory. If several fields changed,
   attribution is confounded; describe a hypothesis instead of claiming an isolated cause.
4. A lower gain or margin can be appropriate after damage/instability. There is no rule forcing
   more aggression after every loss. Let the actual evidence guide ONE scalar change, or the
   coupled starting-compound/stop schedule. Do not restore one gain AND change another field.
5. Field-car design differences are live hypotheses. Avoid repeatedly oscillating one gain
   based on incomparable races. Dry stop comparisons require an actual executed stop.
6. Always consider dry AND wet tradeoffs for the SAME book. Fixed simulation numbers do not
   model fuel, wing, or controller effects; missing sensitivities are uncertainty, not frozen fields.
7. Name the exact old and new value in the thesis, distinguish measured failure from hypothesis,
   and state a testable expected outcome. Return a new name with the next experiment.
8. After an unclassified result, address the observed shortfall to the winner-relative lap threshold,
   compound eligibility or disqualification. A retirement can still be classified; do not erase its lap-based rank.
   Diagnose damage, stalled retirement, unfinished running and compound disqualification separately.
   Review off-track/contact events, sliding, steering saturation, fuel remaining, phase and
   weather at failure. A lower qualifying time is not recovery. Avoid repeating unsupported
   gain oscillations; explain why the selected lever addresses the observed symptom and what
   would refute it. Consider anticipation/lookahead, speed margin and car grip as alternatives
   where the source/evidence supports them; there is no mandatory value or lever.
   No finisher in the same match means no matched finishing benchmark, not proof all cars
   share our damage cause. Missing causes remain unknown. Global controls transfer to every
   track; map-specific controller experiments must preserve unrelated profiles and car fields.
   Passing replay proves compatibility only. No local check establishes a safe finishing setup.
""".strip()

def fps_plan_messages(plan, choices, evidence, attempts, qualification, feedback=None):
    map_plan = "map_profiles" in plan
    schema4 = "tactical_schema" in plan
    shape_rule = (
        "Return one JSON object with the map_id from hosted_context.match_review in either of two allowed shapes, "
        "with each changed tactical field placed directly as a top-level JSON key mapped to its new value: "
        '(1) L1 single-field change: {"map_id":"<map_id>","<field_from_allowed_choices>":<value>,"name":"...",'
        '"thesis":"...","observed_weakness":"...","expected_improvement":"...",'
        '"predicted_outcome":"opening_survival","falsifier":"...",'
        '"evidence_rounds":[1,2]}; or '
        '(2) L2 coordinated pair (only default_site with t_departure_delay_ticks, or expect_site with '
        'ct_departure_delay_ticks): {"map_id":"<map_id>","default_site":<value>,"t_departure_delay_ticks":<value>,'
        '"coordination":"why one change is insufficient","name":"...","thesis":"...","observed_weakness":"...",'
        '"expected_improvement":"...","predicted_outcome":"opening_survival","falsifier":"...","evidence_rounds":[1,2]} '
        '(or the expect_site + ct_departure_delay_ticks pair). '
        'Do not wrap changes in "field"/"value", "changed_field"/"proposed_value", '
        'or "decision":"experiment", and do not add extra keys. '
        if schema4 else
        "Return one JSON object with the map_id from hosted_context.match_review and one changed field "
        "from allowed_choices placed directly as a top-level JSON key mapped to its new value "
        '(for example {"map_id":"<map_id>","<field_from_allowed_choices>":<value>,"name":"...",'
        '"thesis":"...","observed_weakness":"...","expected_improvement":"...",'
        '"predicted_outcome":"opening_survival","falsifier":"...",'
        '"evidence_rounds":[1,2]}). Do not wrap the change in "field"/"value", "changed_field"/"proposed_value", '
        'or "decision":"experiment", and do not add extra keys. '
    )
    scope = (
        shape_rule +
        "Include name (48 characters), thesis (600 characters), observed_weakness, "
        "expected_improvement, falsifier, and evidence_rounds with two or three distinct verified round numbers. "
        "Use predicted_outcome opening_survival for less damage or better survival at first contact, "
        "or objective_progress for arrival, setup, plant or retake claims. "
        "Cite own_live_rounds from the appropriate side. Each field needs at least two supporting rounds. "
        "A team win can contain the same actionable evidence as a loss. "
        "Site and departure changes require recorded opening exposure after movement and before fire or objective work. "
        "Each departure delay is measured in 60 Hz ticks from first live observation and gives way to contact or an urgent bomb state. "
        "A quiet timer change requires covered quiet followed by an opposite-site lost plant without a defuse request. "
        "A support-window change instead requires the same adverse outcome after an observed other-site ally loss. "
        "The quiet timer governs covered departure after settling. The support timer sets the window of eligibility "
        "after observed loss at the other site. Both are pre-plant. "
        "Use verified own-seat observations and clearly attributed facts from completed public replays, including kills, damage, "
        "first-contact timing, team coverage and objective actions. Survival alone conveys no contribution. "
        "Use paired tests for commanded departure, arrival, and objective completion. Local trials alone cannot establish win gains. "
        "If protected gameplay needs work, return decision manual_review with component, observed_weakness, "
        "qualification_test, and one to three evidence_rounds. "
        if map_plan else
        "Return one JSON object with exactly one changed field from allowed_choices "
        "at top level, plus a short name and thesis. "
        "buy_style chooses the legal purchase branch. The T and CT primary and fallback fields set "
        "weapon preferences within that branch. "
    )
    return [
        {"role": "system", "content": (
            "Propose one tactical experiment in the admitted AGX FPS game policy. "
            + scope + "The thesis should predict an observable "
            "decision and say how a paired trial could falsify its benefit. "
            "default_site assigns the T opening and expect_site assigns the CT opening. Compare CT openings "
            "against the same plant scenarios. The CT quiet and support fields are integer seconds that tune "
            "existing rotation triggers. Keep cover, local-contact, and reachable-route guards. "
            "The current plan is the settings to beat. "
            "Retain every value outside the declared tactical delta. Use only public or verified own-seat evidence and never "
            "treat a single hosted result as a paired comparison. If top_frag_tactics is available, use its observed "
            "site entries, bullet contact times, and purchases on the same map and side to form hypotheses. "
            "If round_situation is available, compare replay visibility, first damage, first shot and plant or "
            "site notice within the same verified round. Convert ticks relative to seconds_zero_tick at physics_hz. "
            "Public replay leaves intent, private contact cues, exact quiet/support triggers, and affordability unknown. "
            "Head-hit and attributable headshot counts describe aim outcomes. Pre-aim and settled-fire measurements "
            "are descriptive proxies. A gap in aim outcomes alone cannot justify a site, rotation or buy change. "
            "Preserve movement and aiming. "
            "Confirm the decision and legal affordability through the existing paired local trials. "
            "Return {\"decision\":\"no_change\","
            "\"reason\":\"...\"} if the available choices do not warrant another experiment. "
            "Executable code, arbitrary book fields, and asset changes are invalid."
        )},
        {"role": "user", "content": json.dumps({
            "current_plan": plan, "allowed_choices": choices, "hosted_context": evidence,
            "protected_reference_qualification": qualification,
            "previous_paired_trials": attempts, "validation_feedback": feedback,
        }, ensure_ascii=False)},
    ]


def fps_measured_messages(map_id, baseline_plan, measured, attempts, qualification, feedback=None):
    """Choose among candidates already measured by the paired evaluator."""
    return [
        {"role": "system", "content": (
            "Select one tactical experiment for the admitted AGX FPS game policy from candidates that the "
            "frozen paired evaluator already measured on the development split and that a verifier rebuilt "
            "from their exact bytes. You cannot invent a value: choose one candidate_id from the verified "
            "eligible list, or return no_change with a reason. "
            "Prefer candidates that add objective completions or defuses and report no lost completion, no "
            "lost defuse and no rotation-guard failure. The median deltas are candidate minus reference; "
            "negative is faster. A smaller measured set is not proof of match gains. If the verified eligible "
            "list is empty or no measured change is meaningful, return {\"decision\":\"no_change\",\"reason\":\"...\"}. "
            "Otherwise return exactly {\"decision\":\"select\",\"candidate_id\":\"...\",\"name\":\"...\","
            "\"thesis\":\"...\",\"expected_improvement\":\"...\",\"falsifier\":\"...\"} with name at most 48 "
            "characters and the other fields at most 500 characters. State the observable decision the "
            "candidate changes and how the paired trial would falsify its benefit."
        )},
        {"role": "user", "content": json.dumps({
            "map_id": map_id, "baseline_plan": baseline_plan, "measured_candidates": measured,
            "protected_reference_qualification": qualification,
            "previous_measured_trials": attempts, "validation_feedback": feedback,
        }, ensure_ascii=False)},
    ]


FPS_CARD = """
You author the JSON book paired with one seat's Python policy in AGX 5v5 FPS.
Use only fields actually read by the current source. Preserve unused fields.
Legal fields: name, thesis, default_site/expect_site (A or B), buy_style
(armor_pistol/force_rifle/smg_force/full_rifle), utility
(none/flashbang/smokegrenade/molotov), post_plant (hold/molotov/hunt),
ct_setup (retake/stack_expect/mid), execute_live_seconds (12..45).
Optional map_profiles maps exact public map IDs or known map families to overrides of
those fields. Only emit profiles when current agent.py actually detects/caches the map
and reads map_profiles with a global fallback for unknown maps. Never add inert presets.
A loss does not mandate aggression. A team win does not establish individual contribution.
The main outcome is closing the kill gap to the match's top fragger, with the highest contribution reward for tying or leading.
Fewer deaths and K/D are secondary: reducing kills or combat exposure to improve K/D is not progress.
Do not inflate K/D by hiding, abandoning objectives or avoiding all engagements.
Compare versioned real evidence and describe ONE testable hypothesis. A leaderboard name
or rating does not reveal a strategy. No invented opponent source or settings.
Local testing selects an experiment, never proves a kill-rate or win-rate improvement.
""".strip()


@admission_prompt()
def plan_messages(game: str, best: dict, report: str, mode: str, exploration=None) -> list[dict]:
    card = RACING_CARD if game == "racing" else FPS_CARD
    if game == 'racing':
        from coach import racing_fundamentals
        card += '\nDriving priorities. ' + racing_fundamentals.guidance()
    if game == "fps" and mode != "init":
        task = (
            "Use the current versioned FPS experiment evidence. Select ONE source-grounded live "
            "book lever only if the current policy reads it. Keep every other field unchanged. "
            "A loss does not mandate aggression or rotating preset values. State measured facts, "
            "a hypothesis and its real-match falsifier. Do not invent opponent tactics from ratings."
        )
    elif game == "racing" and mode != "init":
        task = (
            "Read the latest result, its exact played book, track and retirement status first. "
            "The current baseline book can differ from the failed trial. Compare only same-track "
            "evidence; separate dry and wet conditions and state confounders. Never claim a "
            "single cause from a different track, changed weather and multiple changed controls. "
            "If asset binding failed, identify that harness failure before tuning gains. "
            "Change exactly ONE scalar field, or the coupled tyre/stop schedule. No mandatory "
            "aggression: recovery and lower gains can be valid hypotheses. Preserve every other "
            "baseline value. The thesis must name the exact field and old/new value and the "
            "measured fact motivating the hypothesis. A clean matched causal comparison or simulated "
            "time gain is not required to propose an informative experiment. You may propose a bounded, "
            "distinct one-lever experiment within the legal limits when an observed concern motivates it. "
            "State that concern, the confounders, dry/wet tradeoffs, and a next-match observation that "
            "would falsify the hypothesis. Do not describe an untested gain as proven. A change is not "
            "mandatory: defer with a concrete reason when unsupported, and never repeat a selected or "
            "already validated setup under another name."
        )
    elif mode == "init":
        task = (
            "This is the initial checkpoint. Our own match has not finished. "
            "Study our current leaderboard rank, the top of the board, the three players "
            "immediately ahead of us, and the latest public result. "
            "Write Plan B to counter the players ahead. The live best stays in the next match, "
            "and Plan B stays in reserve until that best loses. "
            "Copy any field the checkpoint does not identify."
        )
    elif mode == "win":
        task = (
            "The best strategy won. Read our score first, then the counter result and the three players "
            "immediately behind us. Plan B stays in reserve until this best loses. "
            "A win is not a reason to stand still: still change ONE lever to push further (racing: a "
            "control that can lower the finish time; fps: the next unmeasured lever). Copy every other "
            "field. Do not return the same book."
        )
    else:
        task = (
            "The last attempt lost. Read our score first, then the best result and the previous Plan B. "
            "Keep what that score still supports, but you MUST change one lever and be more aggressive "
            "than the book that lost. Returning the same book is forbidden. Copy every other field."
        )
    if game=='racing' and mode not in ('init','checkpoint'):
        task=(
            'Review completed laps and official classification first, then comparable completion/qualifying time. '
            'Choose one bounded, source-grounded setup or driver-method experiment that addresses the strongest '
            'remaining observed limitation. Increased aggression is not mandatory. Preserve every other field. '
            'A clean historical causal pair is not a prerequisite for an experiment: disclose weather, traffic, '
            'setup and source confounders, distinguish observation from mechanism hypothesis, and specify a '
            'real-match falsifier. Do not claim a proven time gain or repeat an already selected experiment. '
            'If neither controls, geometry nor observed results support a distinct hypothesis, defer with the '
            'concrete missing evidence.'
        )
    if mode == "init" or game not in ("racing", "fps"):
        task += (
            " The thesis must be two sentences: the situation, then the one change and why. "
            + ('Propose one distinct source-grounded experiment when the available evidence supports it. '
               'Otherwise return {"decision":"need_evidence","reason":"<concrete missing observation>"}; '
               'do not force a setup change from leaderboard rank alone.' if game == 'racing' else
               "Even if no cause is identified, change one lever to test a hypothesis (the next unmeasured "
               "lever); never return the current best unchanged.")
        )
    if game == "racing" and exploration is not None:
        task += (
            " Compare fuel_load_kg, front_wing and rear_wing against controller alternatives. "
            "A car_exploration_due value of false allows both car and controller fields; it removes the requirement to choose a car field. "
            "Read the current session attempt memory before selecting a lever/value. A renamed or reworded "
            "version of the selected or previously validated setup repeats that experiment. "
            "Unchanged car fields are not frozen: the platform reads design.json. Use one weather-robust book, not separate wet/dry presets. "
            "Output exactly {strategy: <complete legal book>, experiment: {lever: <exact changed field>, "
            "why_this_lever: <reason and alternatives>, dry_hypothesis: <expected dry tradeoff>, "
            "wet_hypothesis: <expected wet tradeoff>, uncertainty: <confounders and what a match must test>, "
            "simulation_effect_s: null}} as valid JSON. The fixed-physics simulator cannot predict a book's time gain. "
            "Do not use a wet name as evidence of a wet-only setup. Name the tested lever rather than implying a weather-specific preset. "
            'If current evidence supports only an existing experiment, return {"decision":"need_evidence","reason":"<concrete missing observation>"} '
            'or decision "no_change" with a concrete reason. Preserve the selected draft for its scheduled release. '
            'During diagnosis you may instead choose target driver and an existing Driver.method from the supplied index; '
            'that experiment preserves all book values and uses a separate method implementation stage. '
            'You may choose target track_profile with an exact track ID to search a numeric path/speed '
            'experiment when matched whole-match calibration is available. Preserve the car book and '
            'include the required completion review in the diagnosis. '
        )
        if exploration.get("car_exploration_due"):
            task += " For a setup experiment, exploration is due: choose ONE of " + ", ".join(exploration["eligible_car_fields"]) + ". A source-grounded driver-method experiment remains an alternative; preserve the full book in that case."
        if exploration.get('survival_priority'):
            task += (' Lap-based classification recovery is the objective after this result. Add experiment.completion = '
                     '{"source_match_id":"'+str((exploration.get('latest_failure') or {}).get('match_id'))+'",'
                     '"hypothesis":"how this one lever addresses the observed failure; separate facts from cause",'
                     '"pace_tradeoff":"cost to dry/wet pace and completion",'
                     '"falsifier":"real-match evidence that would refute the finish hypothesis",'
                     '"cross_track_risk":"which tracks this exact change affects and the transfer risk"}. '
                     'State the expected completed-lap/classification gain under the winner-relative floor(0.9 * laps) rule. '
                     'Retirement does not automatically imply non-classification; distinguish the actual failure mode. '
                     'Do not invent a finisher or require a clean causal pair before proposing a bounded completion experiment. ')
    user = (
        "Current best strategy:\n"
        + json.dumps(best, ensure_ascii=False, indent=2)
        + "\n\nEvidence:\n"
        + report
        + "\n\n"
        + task
        + (" A proposed racing version changes ONE supported lever against the independent baseline above. "
           "A deliberate deferral with a concrete reason retains the selected draft."
           if game == "racing" else
           " RSI rule: every version must change exactly ONE lever versus the current best above; "
           "returning an identical book is a failed round.")
        + " If a 'Local simulation' block is present, treat it only as map/weather context: compare the "
          "estimate against measured pace cautiously. It does not run your proposed book or code and cannot verify an improvement. The simulation is "
          "an approximation, not the engine — never treat its objective as a platform score."
        + (
            " Compare two actual matches when comparable rows are supplied. If fewer are available, "
            "state the missing comparison; never invent a match or its measurements. "
            "The visible reply is one JSON object and nothing else."
            if mode != "init" else " Return one JSON object and nothing else."
        )
    )
    return [
        {"role": "system", "content": card},
        {"role": "user", "content": user},
    ]


_FPS_BASELINE = """// Legal rule-based baseline. It reads only the referee's seat observation.
let map=null,nodes=[],byId={},adj={},route=[],round=-1,goal='',last=null,stuck=0;
const dist=(a,b)=>Math.hypot(a[0]-b[0],a[1]-b[1],(a[2]||0)-(b[2]||0));
const angle=x=>Math.atan2(Math.sin(x),Math.cos(x));
function path(from,to){
  if(!nodes.length)return [to];
  let nearest=p=>nodes.reduce((a,b)=>dist(a.position,p)<dist(b.position,p)?a:b);
  let start=nearest(from),end=nearest(to),cost={[start.id]:0},prev={},open=[start.id],closed={};
  while(open.length){
    open.sort((a,b)=>cost[a]-cost[b]);let id=open.shift();if(closed[id])continue;closed[id]=1;if(id===end.id)break;
    for(let e of adj[id]||[]){let next=byId[e.to];if(!next)continue;
      let node=byId[id],c=cost[id]+dist(node.position,next.position);
      if(cost[e.to]===undefined||c<cost[e.to]){cost[e.to]=c;prev[e.to]=id;open.push(e.to);}}
  }
  if(cost[end.id]===undefined)return [to];
  let ids=[end.id];while(ids[0]!==start.id&&prev[ids[0]]!==undefined)ids.unshift(prev[ids[0]]);
  // A nearby entry node already represents our current navigable region.
  // Sending opposite spawn offsets into its centre causes a head-on crowd
  // deadlock before either player can reach the outgoing edge.
  if(ids.length>1&&dist(from,start.position)<3)ids.shift();
  return ids.map(id=>byId[id].position).concat([to]);
}
function act(o){
  if(o.map){map=o.map;nodes=map.nav?.nodes||[];byId={};for(let n of nodes)byId[n.id]=n;adj={};for(let e of map.nav?.edges||[]){
    // Source adjacency is a route hypothesis; actual movement still obeys collisions.
    (adj[e.from]??=[]).push(e);if(e.kind==='walk')
      (adj[e.to]??=[]).push({to:e.from,kind:e.kind});}}
  let p=o.me,a={weapon_slot:p.slots.primary?0:1},pos=[p.x,p.y,p.z];
  if(!p.alive)return a;
  if(o.round_index!==round){round=o.round_index;route=[];goal='';last=null;stuck=0;}
  if(o.phase==='buy'){let gun=o.side==='attack'?'ak47':'m4a1';
    if(!p.slots.primary&&p.cash>=(o.side==='attack'?2700:2900))a.buy=gun;
    else if(p.armor<100&&p.cash>=650)a.buy='armor';
    return a;}
  let target=o.visible?.[0];
  if(target){let dx=target.x-p.x,dy=target.y-p.y,dz=target.z+1.64-(p.z+1.64),yaw=Math.atan2(-dy,dx),pitch=Math.atan2(dz,Math.hypot(dx,dy));
    const held=p.weapons?.[a.weapon_slot];yaw-=2*(held?.recoil_yaw||0);pitch-=2*(held?.recoil_pitch||0);
    a.yaw_rate=Math.max(-1,Math.min(1,angle(yaw-p.yaw)/.15));a.pitch_rate=Math.max(-1,Math.min(1,(pitch-p.pitch)/.10));
    a.fire=Math.abs(angle(yaw-p.yaw))<.15&&(p.weapons?.[a.weapon_slot]?.id==='pistol'||p.weapons?.[a.weapon_slot]?.id==='usp'?Math.floor(o.match_tick/3)%5===0:true);
    a.reload=p.ammo===0;return a;}
  let sites=map?.sites||[],site=sites[(o.seat%2)%Math.max(1,sites.length)];
  let destination=o.bomb.state==='planted'&&o.bomb.position?o.bomb.position:site?.center;
  if(!destination)return a;
  let near=dist(pos,destination);
  if(p.carrying_bomb&&near<site.radius-.5){a.use='plant';return a;}
  if(o.bomb.state==='planted'&&o.side==='defend'&&near<1.1){a.use='defuse';return a;}
  let key=destination.join(',');if(key!==goal||!route.length){goal=key;route=path(pos,destination);}
  while(route.length>1&&dist(pos,route[0])<1.4)route.shift();
  let next=route[0]||destination,dx=next[0]-p.x,dy=next[1]-p.y,yaw=Math.atan2(-dy,dx),error=angle(yaw-p.yaw);
  a.yaw_rate=Math.max(-1,Math.min(1,error/.15));a.move_forward=Math.abs(error)<.3?1:0;
  if(last&&dist(pos,last)<.02)stuck++;else stuck=0;last=pos;
  if(stuck>8)a.move_right=o.seat%2?1:-1;
  a.jump=stuck>10&&Math.floor(stuck/10)%2===1;
  if(p.ladder_id){a.ladder='attach';a.move_forward=next[2]>p.z?1:-1;}
  return a;
}
"""

FPS_PEEK_CONTRACT = (
    'Preserve the peek preservation check on the final act() commands. Use public geometry to aim '
    'early into a clear long bend and toward a side lane that opens along a straight route. '
    'Keep world movement on the route while the camera turns. Aim through clear space at the edge '
    'and return to travel aim after the opening. Open ground and a continuous wall must keep '
    'normal route facing. Preserve real contact, objective actions and the callback budget. '
    'The simulator exercises mirrored and rotated openings with no enemy or utility input.'
)


FPS_CODE_CARD = """
You author agent.py for ONE independent seat in AGX 5v5 FPS. The harness evaluates it;
local checks establish an experiment, not a champion. Teammates run other people's files.

CONTRACT
init(context) clears match memory. context has contract_id=rsi-fps-5.5, seat, role,
seed and weights_dir. act(observation) returns a legal dict at 20 Hz (3 physics ticks).
Use standard library and `from strategy import STRATEGY`; NumPy is available for the
packaged numeric NPZ assets, loaded with allow_pickle=False. No network or subprocess.
Do not hide exceptions behind an empty action. Keep work bounded below the decision budget.

OBSERVATIONS
phase, match_tick, round_tick, round_index, side, seat, team, buy_deadline_tick;
me includes alive, x/y/z, yaw/pitch, vx/vy, cash, armor, carrying_bomb, has_kit,
active_slot, ammo, blind_ticks, reload, switch_until, weapons[] and slots{}.
Weapons include id, ammo/reserve, recoil_yaw/recoil_pitch, shot_ready, reload_until,
aim_punch, reload_state and trigger_state.pressed (the observed trigger latch).
The own-seat USP export shows ready held-trigger requests can consume no ammo;
do not confuse fire requests with actual shots. Use the current trace's trigger evidence.
me.ammo belongs to the currently active weapon.
visible[] includes legal visible enemies x/y/z, seat, parts and possibly crouch.
No hidden enemy inventory, future observations or match seed may be assumed.
map is intermittent: cache it. nav.nodes use id and position[x,y,z]; edges are directed.
The supplied Python kit adds reverse edges ONLY for kind='walk'. Preserve the supplied
direction of crouch, jump, source-adjacency, drop and ladder edges. A source adjacency
is a route hypothesis, not proof of reverse traversability. Current policy skips ladder
edges; adding ladder routing needs explicit traversal/attachment tests, not a generic reversal.
Sites are ordered centers plus radii, A then B.
bomb always may reveal state/fuse_end_tick WITHOUT position/site, even after planting.
Never interpret a missing position as permission to defuse at the old site/route goal.
Planting is a state transition: re-evaluate objective, stale route/hold/peek/escape state.
For defense, use only legitimately observed/remembered bomb information and legal sounds,
teammates/messages or public sites to search when the position is unknown; never invent coordinates.
Defuse only at an actually known in-range bomb, remain stationary for the interaction,
and check receipts/progress rather than repeating failed use requests indefinitely.
Attack-side post-plant holding can be valid; do not impose defender-style rotation on attackers.
Only the carrier can plant. A noncarrier's zero plants
is not proof of failure. Read receipts when diagnosing purchases or failed interactions.

SUPPORTED ACTIONS
weapon_slot (0 primary/1 secondary/2 knife), buy string, fire/reload/jump/walk bool,
yaw_rate/pitch_rate/move_forward/move_right finite [-1,1], crouch bool, use plant/defuse,
ladder attach. Preserve these verified action keys; extending the vocabulary requires
contract verification and matching harness support first.
Utility fields verified from the current complete FPS tutorial: throw is none/hegrenade/
flashbang/smokegrenade/molotov/incgrenade/decoy; throw_state is idle/prime/release/cancel;
throw_mode is full/lob/drop. Prime, then release on a later decision; merely naming a
throwable does not prove it was thrown. me.throw_ready is an absolute integer cooldown tick:
0 is initially ready; compare it with match_tick. Check me.throwable_kinds/throwables,
weapon_status, cash, buy window and the following observation's receipts. Do not buy unused utility or sacrifice
a usable weapon. Reset utility/prime/entry memory on round/halftime changes and clear cancelled
or unowned throws. Historical map danger is a prior, never a hidden enemy location.
For a threatened entry, consider isolating another sightline with smoke or a timed flash
from cover. Smoke also blocks our sight; flash can blind us and teammates. Verify release,
wait for effect, avoid self-blind exposure, and use legal observed/remembered cues for
re-peek direction. More throws, standing idle or avoiding all contacts are not improvement.
Yaw forward=(cos(yaw),-sin(yaw)); target bearing=atan2(-dy,dx).
The current published example and recorded controller compensate 2*held.aim_punch.yaw/pitch
and use yaw/.15, pitch/.10 at 20Hz. Do not substitute recoil_yaw/pitch without
measured calibration. These are control assumptions, not proof of hits.
Check readiness, equipped weapon, movement, recoil and alignment together.

RULES VERIFIED FROM THE CURRENT /api/v1/games/fps AND OWN LOGS
MR12, first13, halftime after12 resets inventory/cash800; 12:12 draw.
Freeze6s, live115s, post5s; buying through first25 live seconds in own buy area.
Plant3s inside legal radius; defuse10s (kit5s) within2.8m; pickup within2.3m with sight.
Read actual round timing/state rather than hardcoding a departure time by seat ID.
Prices and side restrictions are in the current source and published reference.

EXPERIMENT DISCIPLINE
Unknown future kills, spread effects or win outcomes are reasons to test a bounded
source-grounded hypothesis, not a requirement to prove success before implementation.
State the uncertainty and real-match falsifier; local checks decide compatibility and
measured response gains. Defer for genuinely missing inputs or unsupported contracts,
not merely because an experiment has no prior causal proof. No priority domain is
mandatory unless the supplied current evidence explicitly marks priority_domain.
Prefer encounter-entry improvements over more firing: pre-aim and controlled peeks toward
legally supported sound/entry/cover cues. Test mirrored and rotated threat acquisition.
When planning or implementing a behavior experiment with all functional checks passing,
follow the supplied priority_domain. For encounter_entry priority headroom, target that
measurement in a pre-contact function and preserve fight exactly, including settled/fire gates.
Do not substitute a moving-fire threshold change for a predicted aim-error improvement.
During fixture repair, current FAIL checks take priority over experiment-domain preferences;
repair their actual cause and preserve all PASS checks before resuming the planned experiment.
map_profiles may key exact public FPS map IDs (for example borgo-r3-v54) or known families.
If using profiles, implement and test map-ID detection/cache in agent.py and merge the matched
profile over global STRATEGY. Map may be omitted on later ticks. Unknown maps use global values.
Never assume the previous match's map is next, or invent enemy positions from map knowledge.
Latest versioned match facts and current code come first. Verify a defect still exists.
Prefer a minimal edit to an existing decision path over another helper, fallback or MEM flag.
Read any periodic code-quality findings and verify their source fingerprint before use.
Keep initialization/reset consistent; remove obsolete logic only after checking callers and
preserving behavior checks. More code is not evidence of improvement; do not minify for size.
""" + FPS_PEEK_CONTRACT + """
When the evidence shows a protected navigation baseline, use its route and peek behavior
as the starting point for routine experiments. Choose other measured opportunities.
Report a proposed navigation or peek change for a dedicated operator navigation trial.
Choose ONE combat, navigation, economy or objective hypothesis with an exact function,
measured evidence, expected audit change and a real-match falsifier.
No mandatory aggression, peek count, spawn delay, purchase ordering or chase policy.
Preserve successful objective execution and all-seat runtime compatibility.
Close the actual kill gap to the match top fragger; lower risk alone is not a reward.
Do not maximize fire=True counts, oscillation commands, synthetic fixture scores or K/D
by hiding. Aim-control and firing-discipline audits use calibrated adjacent observations;
they do not simulate the changed world or predict hits, survival or wins.
Opponent reference evidence contains only public events and ratings. Their private source,
observations, routes, aim settings and intentions remain UNKNOWN.

REFERENCE: published AGX rule-based baseline, for schema and control conventions only:
""" + _FPS_BASELINE + """

Follow the final task's output format exactly. Implementation requests specify either
complete existing replacement functions or a complete Python file and its JSON book.
""".strip()


@admission_prompt('fps')
def book_messages(best: dict, code: str, gate: str, reads: list[str], avoid: str | list[str], change=None) -> list[dict]:
    """Ask for the book that pairs with a rewrite that already passed the gate."""
    if change:
        return [
            {'role':'system','content':'Name and explain a validated code intervention. Return ONLY JSON with name and thesis. '
             'Choose a fresh short lowercase hyphenated name outside forbidden_names. Thesis is two sentences: '
             'the former behavior, then the actual verified change. Use only the source delta; do not invent combat, '
             'stealth or firing changes. Existing names are identity labels, not descriptions to copy. Do not output setup fields.'},
            {'role':'user','content':'Verified implementation delta from the generation baseline:\n'+change+'\n'+
             json.dumps({'baseline_name':best.get('name'),'forbidden_names':avoid},ensure_ascii=False)}]
    task = (
        "Your agent.py passed the functional gate. It still needs independent evaluation before selection. "
        "Write the strategy book that belongs to this file. "
        f"Forbidden revision names (already used): {json.dumps(avoid)}. "
        "The name must differ from EVERY forbidden name. Pick a new short id that says what this file does. "
        "The thesis is two sentences: what the seat was doing wrong, and what this file does instead. "
        f"Only these fields are read by the code: {', '.join(reads) or 'none'}. "
        "Set those to values the code can actually use. Copy every other field from the current book "
        "unchanged, because the code ignores them. Return one JSON object and nothing else."
    )
    if change:
        task+=' This is metadata for an existing code intervention: return name and thesis only. Describe ONLY the verified source delta; unchanged combat/recovery features are not new work. Existing source docstrings and the old thesis can be stale.'
    user = (
        "Current strategy book:\n"
        + json.dumps(best, ensure_ascii=False, indent=2)
        + ('\n\nVerified implementation delta from the played baseline:\n'+change if change else '')
        + "\n\nThe agent.py that passed:\n```python\n"
        + code
        + "\n```\n\nLocal gate report on that file:\n"
        + gate
        + "\n\n"
        + task
    )
    return [
        {"role": "system", "content": FPS_CARD},
        {"role": "user", "content": user},
    ]


@admission_prompt('fps')
def code_messages(best: dict, code: str, report: str, gate: str = "", attempt: int = 1,
                  mode: str = "repair", deliver: bool = False) -> list[dict]:
    if mode == "improve":
        task = (
            "The functional checks pass. Use FPS EXPERIMENT WORKFLOW v2: read the latest played "
            "version, own trace, current source and public opponent reference. Identify ONE defect "
            "still present in this exact source. State the function and current condition, two "
            "measured numbers, an independent hypothesis and a real-match falsifier. Extra fire "
            "commands alone cannot pass selection. Preserve objective execution and readiness. "
            "Do not repeat a past repair, force aggression or invent hidden opponent settings. "
            "Implement exactly one behavior change in the requested format."
        )
    elif gate:
        task = (
            f"This is repair attempt {attempt}. Your previous file was rejected by the local gate. "
            "Read the gate report line by line. Fix every FAIL, keep every PASS, and return the "
            "complete corrected agent.py. Do not return a fragment or a diff. "
            "The strategy book changes only if a failed check is caused by a book value."
        )
    else:
        task = (
            "Rewrite agent.py so the seat plays the round instead of standing still. "
            "Use the nav graph for movement, align firing to visible parts and weapon readiness, reload an empty rifle, "
            "and finish the objective. Keep the strategy book unless the evidence identifies "
            "a book value as the cause. The thesis states the one behaviour you changed and why."
        )
    if mode == 'improve' and 'COMBAT GOAL REQUESTED BY USER:' in report:
        task = (
            'Diagnose the requested combat goal using the latest recorded combat facts and the CURRENT '
            'baseline response audit. Compare those two evidence rows, clearly separating played results '
            'from replay responses. Historical rows are context; do not revive a historical defect already '
            'fixed in the supplied source. Quote the current function and its actual condition before '
            'proposing ONE combat change. No recorded shots does not establish no weapon purchase: '
            'the public weapons column lists fired weapons only. If the latest log records rifles, do '
            'not diagnose missing rifle purchases without contradictory verified inventory evidence. '
            'Explain which measured engagement response the change should improve. Preserve all '
            'passing navigation, objective, reload, alignment and recoil checks. No indiscriminate '
            'firing or hiding to inflate K/D. Offline replay cannot demonstrate a kill-rate gain.'
        )
    user = (
        "Current strategy book:\n"
        + json.dumps(best, ensure_ascii=False, indent=2)
        + "\n\nCurrent agent.py:\n```python\n"
        + code
        + "\n```\n\nMatch evidence:\n"
        + report
    )
    if gate:
        user += "\n\nLocal gate report on your previous file:\n" + gate
    if deliver:
        task += (
            " The explicit diagnosis in the evidence is the implementation contract. Now IMPLEMENT the one behaviour change you identified "
            "and return exactly two fenced blocks and no other prose: a ```python block with the complete "
            "corrected agent.py (it MUST differ from the current file — do not return it unchanged), then a "
            "```json block with the strategy book."
        )
    user += "\n\n" + task + " The visible reply is the two fenced blocks and nothing else. The functional gate tests all ten seat IDs as carriers. Keep each carrier inside the actual site radius. No specific peek pattern or seat-dependent delay is required."
    return [
        {"role": "system", "content": FPS_CODE_CARD},
        {"role": "user", "content": user},
    ]


@admission_prompt('fps')
def repair_messages(book: dict, code: str, gate: str, diagnosis: str, evidence: str = '') -> list[dict]:
    """A repair contract driven by current failures, not an old strategic thesis."""
    failures = "\n".join(line for line in gate.splitlines() if line.startswith("FAIL"))
    purpose = ("Repair the CURRENT failed checks below." if failures else
               "All fixture checks pass. Implement ONE behavior experiment justified by the current diagnosis "
               "from real match evidence, while preserving all fixture checks. A fixture pass is not a match win.")
    purpose += navigation_repair_contract(failures)
    if 'objective_hidden_search' in failures or 'objective_remembered_rotate' in failures:
        purpose += (' Source audit: _act can set dest to the old site when bomb.position is absent, '
                    'then compute defusing from dist_to_dest. That distance is to a fallback goal, not a located bomb. '
                    'Clearing a route back to the same nearby site cannot establish bomb discovery. '
                    'Investigate partial-information search and per-round memory of legitimately observed bomb positions. ')
    return [
        {"role": "system", "content": purpose + " " +
            "You repair an existing Python FPS agent. Output ONLY one Python fenced block "
            "containing 1 to 3 COMPLETE replacement functions whose names already exist in the "
            "file. Emit each function name exactly once; omit old definitions and illustrative alternatives. "
            "No JSON edits, diffs, imports, global assignments, book changes or full-file "
            "rewrite. The harness replaces those functions by AST positions, compiles, and "
            "runs every check. Make the smallest semantic repair to CURRENT failures. "
            "First fix runtime exceptions, then remaining failed behavior. Inspect the helper, "
            "all caller initialization paths and round reset together. "
            "Measured helper calls and first_fight snapshots are ground truth. Do not claim a helper "
            "was bypassed when its call count is nonzero. Translation blocked is a fixture label, "
            "not a field available to the policy; detect lack of progress from actual observations. A dict setdefault only "
            "creates the whole dict when absent; it does not fill missing keys in an existing "
            "dict. Ensure every state key is initialized before its first read. An except that "
            "returns an empty action hides errors and is not a repair. Do not change checks that "
            "already pass. Use current measurements; no mandatory jiggle, strafe count or reversal pattern is required. "
            "Unopposed route transit must not keep watching a stale entry behind the direction of travel. "
            "Preserve bounded responses to real sound/damage cues and legal retreats. " + FPS_PEEK_CONTRACT + " "
            "All ten carrier seats must plant. Preserve passing departure, aiming, reload and "
            "defuse behavior; repair a failed check rather than preserving its defect. Limit changes to the current failure, or ONE explicit behavior "
            "hypothesis when all checks already pass; preserve unrelated code. After repairing a helper, verify its callers "
            "construct the same state schema. Return actual executable function bodies."},
        {"role": "user", "content":
            "Strategy (unchanged): " + json.dumps(book) + "\nCurrent diagnosis: " + diagnosis + navigation_repair_contract(failures) +
            ('\nMeasured response context (not proof of counterfactual outcomes):\n'+evidence if evidence else '') +
            "\nCurrent failures (these take priority over earlier hypotheses):\n" + failures +
            "\nComplete gate report; preserve all PASS checks:\n" + gate +
            "\nCurrent relevant source, including callers and reset paths; omitted functions remain unchanged:\n```python\n" + repair_source(code,failures) + "\n```"},
    ]


def repair_source(code,failures):
    """Show the complete failing helper instead of drowning it in combat code."""
    orientation='navigation_view_alignment' in failures
    if not orientation and 'navigation_masked_connectivity' not in failures:return code
    names={'pathfind','build_nav','find_nearest_node','dist3','recover_navigation','reset_round'}
    if orientation:names|={'steer_to','_act','act','init','bomb_objective','opposition_entry','watch_entry','jiggle_peek','_peek_zone_look','escape_action','wrap','clip','dist2','corner_ahead','seat_offset','get_site_center','get_site_radius','_has_primary'}
    try:
        tree=ast.parse(code)
    except SyntaxError:return code
    if not any(isinstance(n,ast.FunctionDef) and n.name=='pathfind' for n in tree.body):return code
    parts=[ast.get_source_segment(code,n) for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names]
    lines=code.splitlines()
    for i,line in enumerate(lines):
        if 'pathfind(' in line and not line.lstrip().startswith('def '):
            parts.append('# Read-only caller context:\n'+'\n'.join(lines[max(0,i-5):i+7]))
    return '\n\n'.join(parts)


def navigation_repair_contract(failures):
    if 'navigation_view_alignment' in failures:
        return ('\nNavigation/camera contract: the rotated known-clear retake cases have a located bomb; defensive transit cases have one defended site. Both have no visible enemy, '
            'no damage and no near threat cue. A stale map entry can end up behind the route; blindly watching it '
            'while translating makes most of the approach rear-facing. Reach the bomb and settle for defuse, or progress to the defended site vicinity, '
            'without prolonged rear-facing transit. Turn-in-place, strafing and brief rear checks remain valid. '
            'The corner_entry cases use a known-clear route (0,0)->(4,0)->(4,16)->(4,24), rotated in three orientations, '
            'with initial view opposite the next leg and boxes empty. Slab/box intersection cannot cause this failure. '
            'entry_moving_away_view_s counts ANY translation while the CAMERA points more than90 degrees away from '
            'the next leg, within6m of the first corner; it is not a velocity dot product or distance moving away. '
            'A moving rear check may last0.15s, then orient toward that leg before further exposure. Arrival is also required. '
            'Inspect steer_to, _act, opposition_entry and peek callers together. Preserve fight exactly and '
            'keep the existing bounded reactions to legitimate sound/damage cues. No mandatory jiggle pattern '
            'or movement suppression to pass an orientation score; both route completion and facing are checked.\n')
    if 'navigation_masked_connectivity' not in failures:return ''
    return ('\nNavigation recovery contract: temporary waypoint masks are preferences from observed stalls, '
            'not proof of a physical wall. MEM["blocked_waypoints"] keys are (x,y,z) POSITION TUPLES '
            'and values are expiry ticks; graph node IDs are different strings. Testing an ID against '
            'this position-keyed dictionary never avoids that waypoint. '
            'On the known-clear fixture graph, prefer the unmasked detour '
            '0→3→2 when available. If the only graph route is 0→1→2 and node 1 is temporarily masked, '
            'recover that complete graph route, including node 1. If node 2 is disconnected in the original '
            'graph, return empty. Removing a masked intermediate waypoint from the returned route creates '
            'an unsupported straight shortcut and fails. Hard-skipping a masked node during every search '
            'still disconnects the only corridor and fails. Preserve start/goal identity, expiry of temporary '
            'masks, graph edges, combat and objectives. The connector cases also supply MEM["map"]["boxes"] '
            'with center x/y, base z and dimensions w/d/h. The Euclidean nearest start node is across '
            'an eight-metre wall; a farther same-side connector and graph route are clear. Test raw '
            'start/goal connector visibility with relevant box height/body clearance before selecting '
            'anchors. A nonempty route must avoid the explicit box in both rotations; returning empty '
            'despite a clear alternate connector fails. Missing boxes on a mesh map mean unknown geometry; '
            'do not invent walls or destroy its available graph. The recorded foot z can be -0.00189; tall walls still overlap '
            'the standing body. Elevated-floor walls and the same layout rotated must behave consistently. '
            'For a segment parallel to a slab, an origin outside that axis interval rules out intersection; '
            'do not invent blocked vertical/horizontal routes outside the box and force needless detours. '
            'The fixture injects an active mask directly; '
            'it does not need to simulate a stall or call recover_navigation. Replace only the complete existing pathfind function; '
            'inspect both search expansion and reconstruction together. This checks route planning, not collision-free traversal.\n')


@admission_prompt('fps')
def geometry_repair_messages(code,gate,diagnosis):
    import ast
    owner=next(n for n in ast.parse(code).body if isinstance(n,ast.FunctionDef) and n.name=='pathfind')
    helper=next(n for n in owner.body if isinstance(n,ast.FunctionDef) and n.name=='_segment_clear')
    return [{'role':'system','content':'Repair ONLY the existing nested _segment_clear helper inside pathfind. '
        'Return one Python fence with the complete def _segment_clear(a, b), using its existing signature. '
        'Do not return or rewrite outer pathfind, Dijkstra costs, waypoint masks, anchor loops, callers or combat. '
        'The outer graph logic already passes; previous whole-function replies broke its working mask penalty. '
        'Use legal MEM["map"]["boxes"] fields x/y/z/w/d/h. Check body-height overlap relative to the segment foot heights, '
        'not a global floor-zero test; -0.00189 foot height and raised floors must still encounter tall walls. '
        'For parallel rays outside an axis slab there is no box intersection. Preserve a clear alternate connector '
        'and the unobstructed short parallel leg. Account for the 0.3m horizontal body clearance in these flat fixtures. '
        'Missing box geometry remains unknown: preserve the existing no-box fallback. This does not certify mesh traversal.'},
        {'role':'user','content':'Accepted connector diagnosis:\n'+diagnosis+'\nCurrent helper:\n'+ast.unparse(helper)+
         '\nCurrent failed check details:\n'+'\n'.join(line for line in gate.splitlines() if line.startswith('FAIL '))}]


@admission_prompt('fps')
def repair_edit_messages(book,code,gate,diagnosis,evidence=''):
    """Exact small edits avoid retransmitting/truncating a large decision function."""
    failures='\n'.join(line for line in gate.splitlines() if line.startswith('FAIL'))
    return [
        {'role':'system','content':FPS_CODE_CARD+navigation_repair_contract(failures)+'\nRepair only the current failed behaviors. '
         'Return ONLY JSON: {"edits":[{"old":"exact source substring","new":"replacement source substring"}]}. '
         'Use 1 to 8 small edits. Each old string must match exactly once in the supplied file. '
         'Preserve indentation and all passing behavior. No markdown, prose, whole-file rewrite or book changes. '
         'Inspect callers and per-round memory reset. A hidden planted bomb is not at the old site goal: '
         'require a legitimately located bomb before defusing; search using legal public sites/observations when unknown, '
         'retain a previously observed position within this round, and clear stale objective movement states on transition. '
         'The model authors every replacement; the harness only applies exact matches and tests them. '
         + FPS_PEEK_CONTRACT},
        {'role':'user','content':'Strategy: '+json.dumps(book)+'\nDiagnosis: '+diagnosis+
         '\nCurrent failures:\n'+failures+'\nPrior response feedback:\n'+evidence+
         '\nPreserve all PASS checks:\n'+gate+'\nCurrent source:\n'+code}]


def _utility_edit_source(code, plan):
    """Show the actual implementation under repair and identify omitted functions."""
    tree = ast.parse(code)
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    if plan.get('function') not in functions:
        return code
    included = {'act', '_act', 'init', 'reset_round', 'buy', 'owned', 'wish_list', '_in_buy'}
    # Keep any additional functions explicitly named by this plan, and any
    # current lifecycle handlers regardless of the author's naming convention.
    change = json.dumps([plan.get(k) for k in ('function', 'source_quote', 'change', 'plan')])
    included.update(set(re.findall(r'\b[A-Za-z_]\w*\b', change)) & functions.keys())
    keys = {'throw', 'throw_mode', 'throw_state', 'throw_ready', 'throwable_kinds',
            'throwables', 'flashbang', 'smokegrenade', 'utility'}
    for name, node in functions.items():
        if any(isinstance(value, ast.Constant) and isinstance(value.value, str)
               and value.value in keys for value in ast.walk(node)):
            included.add(name)
    portions = []
    signatures = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name not in included:
            signatures.append(f'{node.name}({ast.unparse(node.args)})')
        elif not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
                  and isinstance(node.value.value, str)):
            exact = ast.get_source_segment(code, node)
            portions.append(f'# Original file line {node.lineno}\n{exact}' if isinstance(node, ast.FunctionDef) else exact)
    digest = hashlib.sha256(code.encode()).hexdigest()
    return (f'# Source SHA-256 of the exact file to edit: {digest}\n'
            f'# Existing helper signatures (bodies omitted): {", ".join(signatures)}\n\n'
            + '\n\n'.join(portions))


@admission_prompt('fps')
def behavior_messages(book: dict, code: str, evidence: str, gate: str, diagnosis: str) -> list[dict]:
    """Passing candidates need a match experiment, not another fixture repair."""
    try:
        plan = json.loads(diagnosis)
    except (TypeError, ValueError):
        plan = None
    measurement = plan.get('measurement') if isinstance(plan, dict) else None
    if isinstance(measurement, dict) and measurement.get('id') == 'utility:protected_entries':
        code = _utility_edit_source(code, plan)
        system = (
            'Implement the selected FPS utility experiment on the supplied exact source. '
            'Return a single Python fence containing one to three complete existing function definitions, '
            'including the planned function. You may add up to two private helper functions connected to these callers. '
            'Keep existing signatures and module imports/constants. The book is fixed during code generation. '
            'Preserve fight exactly; implement utility lifecycle changes in the planned callers instead. '
            'Read the exact current book value and the code that consumes it. '
            'On a repair, inspect the measured verdict and the previously tested implementation below. '
            'When source coverage is present, match the file hash and line numbers. The first count means '
            'a statement was reached; the second counts entries into an if body. A zero body count on a '
            'compound guard does not identify which subexpression was false. '
            'Keep the same job and change the stage that failed. '
            'The selection metric is utility:protected_entries. The simulator compares matching cases and the '
            'same-source effect-disabled control. A useful effect can change that outcome while historical '
            'replay actions remain identical. Preserve functional checks, prior objective arrivals and independent '
            'runtime and behavior protections. Requests, purchases and detonations alone earn no gain. '
            'Use recorded seat observation fields only. me.throw_ready is an absolute integer tick; 0 is ready. '
            'Own purchase receipts expose action, ok, reason and events in the next observation. Visible effects '
            'and inventory depend on the observation; evaluator diagnostics and control worlds are private. '
            'Return executable replacements. The paired evaluations determine whether the prediction holds. '
            + FPS_PEEK_CONTRACT)
    else:
        system=FPS_CODE_CARD + (
         '\nAll local fixture checks already PASS. '
         'Implement ONE behavior hypothesis justified by the real evidence and diagnosis. '
         'Implement the validated diagnosis function and its measurement prediction exactly; '
         'do not substitute a neutral utility/default change or revive the rejected intervention. '
         'Output ONLY one Python fenced block with 1 to 3 COMPLETE existing replacement functions, '
         'including the planned function. You may add up to two connected private helper functions. '
         'Keep existing signatures. No full-file rewrite, module-level imports, globals, JSON, or book changes. '
         'Function bodies MUST change semantically. Preserve all passing checks and unrelated behavior. '
         'Test the supplied planned measurement prediction against its baseline. Actual paired comparator '
         'verdicts and protected responses determine selection; a different permitted gain does not prove '
         'the planned metric improved. Replay-only metrics require a measured response gain; merely changing actions is insufficient. '
         'A supported closed-loop objective, navigation or encounter measurement may demonstrate a gain '
         'even when fixed-observation historical replay actions are identical. Retain replay/aim/runtime '
         'protections. More fire requests alone cannot pass. '
         'Diagnose the supplied examples without assuming their cause. For an explicit combat '
         'goal prioritize the current combat audit and engagement examples. Repeated forward input into an unchanged '
         'position is not progress; diagnose elevation, route validity, and recovery state. '
         'Changing fallback defaults already explicitly supplied in the book is behaviorally inert. '
         'Pure formatting, renamed variables and neutral action keys are not improvements. '
         'A navigation recovery gain grounded in a recorded traversal failure can qualify as an encounter-access experiment; it does not prove a kill gain. '
         'Preserve alignment, recoil, reload and objective behavior; do not emit indiscriminate fire or hide to inflate K/D. '
         'Check played-version provenance: the recorded match may use this baseline or an older version. '
         'Check whether its defect is already fixed in this candidate. '
         'If it was already fixed, use the actual measured failure of this planned job when repairing it. '
         'Local simulation and offline replay cannot prove a win-rate improvement.')
    if 'fps_peek_zones.json' in evidence or 'fps_peek_zones.npz' in evidence:
        system+=('\nThe public peek catalog covers all five maps and is packaged as weights/fps_peek_zones.npz '
            'when that path is read by this candidate. Loose JSON assets are rejected by the platform. '
            'Load the NPZ relative to context.weights_dir using numpy.load(...,allow_pickle=False), '
            'then decode its numeric json_utf8 array bytes as UTF-8 JSON. A local import inside a '
            'replacement function is allowed for this loader; preserve module imports/constants. Select '
            'the exact observation map id, and retain a safe fallback. Its cells contain x,y,floor_z and '
            'blocked_direction_bits in that order. The asset maps field is an object keyed by exact map id; '
            'each value contains cells. Use the supplied asset_example schema. Projection needs own yaw, pitch and eye height. '
            'These are potential cover approaches, with approximate geometry and unverified enemy presence. '
            'Use them to investigate camera/navigation interactions in the accepted plan. '
            'Danger alone establishes neither a blocked route nor a reason to jump or spin. '
            'You may add at most two connected private helpers alongside up to three existing function replacements.')
    return [
        {'role':'system','content':system},
        {'role':'user','content':'Current book: '+json.dumps(book)+'\nReal match and training evidence:\n'+evidence+
         '\nDiagnosis to implement:\n'+diagnosis+'\nPassing constraints:\n'+gate+
         '\nCurrent candidate:\n```python\n'+code+'\n```'}]
