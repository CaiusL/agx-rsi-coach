"use strict";
const assert=require("node:assert/strict");
const awareness=require("../coach/web/awareness-results.js");
const input={phase:"implementing",source_match_id:"current-match",selected_priority:2,
  latest_metrics:{kills:4,deaths:12,kd:.333},current_change:"Improve contact access",function:"recover",
  priorities:[{rank:1,area:"Aim",hypothesis:"Unproven aim issue",status:"queued",evidence:[],confidence:"low"},
    {rank:2,area:"Navigation",hypothesis:'<img src=x onerror="alert(1)">',status:"working",
     evidence:['<script>bad()</script>'],confidence:"medium"}]};
const original=JSON.stringify(input),html=awareness.view("fps",input,{label:'<svg onload="bad()">'});
assert.match(html,/4 K \/ 12 D/);assert.match(html,/K\/D 0.333/);
assert.match(html,/2. Navigation/);assert.match(html,/Testing this/);
assert.match(html,/data-aw-rank="2"/);assert.match(html,/is-working/);
assert.doesNotMatch(html,/<img|<script|<svg|undefined|NaN/);
assert.match(html,/Shared with model/);assert.equal(JSON.stringify(input),original);
const stale=awareness.view("fps",{...input,stale:true});
assert.match(stale,/Previous match/);assert.doesNotMatch(stale,/is-working/);
const dnf=awareness.view("racing",{latest_metrics:{track_id:"highland",finished:false,finish_time_s:123}});
assert.match(dnf,/avoid damage → completed laps ↑ → control-line crossing order/);
assert.match(dnf,/Classification unknown/);assert.match(dnf,/4 winner laps → 3 required/);
assert.doesNotMatch(dnf,/123.00s/);
const finished=awareness.view("racing",{latest_metrics:{finished:true,finish_time_s:638.106}});
assert.match(finished,/638.11s/);
const flag=awareness.view("racing",{latest_metrics:{winner_flag:{finish_s:609.971,
  official:{status:"at_or_after_flag",gap_s:11.318,winner_pace_gaps_s:[24,null,109.964,null]}}}});
assert.match(flag,/Lap 4 vs AGX winner · 609.97s flag · Crossed 11.32s after/);
assert.match(flag,/After 3 laps 109.96s behind/);
const classifiedRetiree=awareness.view("racing",{latest_metrics:{classified:true,race_status:"retired",
  outcome_label:"Classified · retired",completed_laps:3,winner_completed_laps:4,classification_required_laps:3}});
assert.match(classifiedRetiree,/Classified · retired/);assert.match(classifiedRetiree,/3 laps · threshold 3/);
const frag=awareness.view("fps",{latest_metrics:{kills:8,deaths:6,kd:1.333,
  contribution:{status:"verified",own_kills:8,top_kills:29,kill_gap:21,score:22.07,is_top_frag:false}}});
assert.match(frag,/8 \/ top 29/);assert.match(frag,/gap 21/);assert.match(frag,/reward 22.07\/100/);
assert.match(frag,/Fewer deaths alone earn no reward/);
assert.match(awareness.view("fps",null),/No ranked model diagnosis yet/);
const held=awareness.view("racing",{selected_priority:1,priorities:[{rank:1,area:"pace",hypothesis:"ERS may limit pace",
  status:"held_by_selection",confidence:"high",evidence:["Observed speed gap"]}],
  validation:{accepted_locally:false,validation_kind:"selection_hold",reasons:["Retain selected trial"]}});
assert.match(held,/Incumbent retained/);assert.match(held,/hypothesis not falsified/);
assert.match(held,/cause unverified/);assert.doesNotMatch(held,/Local test rejected|candidate rejected/);
const trial=awareness.view("racing",{selected_priority:1,priorities:[{rank:1,status:"unmeasured_trial"}],
  validation:{accepted_locally:true,validation_kind:"unmeasured_trial"}});
assert.match(trial,/Unmeasured official trial/);assert.doesNotMatch(trial,/Local support/);
const review=awareness.view("racing",{phase:"reviewed",selected_priority:1,
  priorities:[{rank:1,status:"hypothesis_reviewed"}],
  validation:{accepted_locally:null,validation_kind:"metadata_review"}});
assert.match(review,/Hypothesis reviewed/);assert.match(review,/driving improvement unmeasured/);
assert.doesNotMatch(review,/Local support|candidate rejected/);
console.log("Awareness ranking, current focus, outcome metrics, stale attribution and escaping checks passed");
const routes=awareness.mapView("fps",{status:"ready",route_checks:{routes_checked:32,graph_unreachable:0,
  approx_intersection_routes:24,nav_validated:false,own_stall_status:"unavailable",
  route_samples:[{side:'<img src=x>',site:"A",graph_reachable:true,distance_m:24.2,approx_intersection_segments:2}],
  blocked_examples:[]},limits:"Reference routes only; physical progress unknown."});
assert.match(routes,/32 reference routes/);assert.match(routes,/24 approximate contour warnings/);
assert.match(routes,/explicitly unvalidated/);assert.match(routes,/Own stall examples: unavailable/);
assert.doesNotMatch(routes,/<img/);
const incident=awareness.mapView("racing",{status:"ready",map_id:"highland",incident_analysis:{events:[{
  kind:"retirement",reason:'<script>damage</script>',phase:"race",tick:100,station_basis:"pre_event_sample",
  geometry:{s_m:2880,half_width_left_m:6,half_width_right_m:6,grade_dz_ds:-.08,curvature_1pm:.02,bank_rad:-.05},
  pre_event:{speed_mps:20,fuel_kg:7.24,wetness:.91,steer:-1},sample_age_ticks:2,geometric_edge_margin_m:-2.647
}]},limits:"Not a penalty threshold."});
assert.match(incident,/Road 12.0m wide/);assert.match(incident,/grade -8.0%/);
assert.match(incident,/Sample 2 ticks before/);assert.match(incident,/7.24kg/);
assert.match(incident,/-2.65m; not a penalty threshold/);assert.doesNotMatch(incident,/<script/);
const missing=awareness.mapView("racing",{status:"ready",incident_analysis:{events:[{kind:"contact",geometry:null,pre_event:null}]}});
assert.match(missing,/telemetry unavailable/);assert.doesNotMatch(missing,/fuel 0/);
console.log("Map route diagnostics, incident geometry, missing evidence and escaping checks passed");
const engine=awareness.view("fps",{engine_navigation:{status:"ready",map_id:'<img src=x>',triangles:73152,
  calibration:{alignment:{within_1cm:232,samples:234}},navigation:{arrived:4,case_count:4,cases:[{
    id:'<script>route</script>',arrived:true,steps:400,jump_requests:3,stationary_motion_decisions:10}]},
  limits:"Reference movement; no predicted wins."}});
assert.match(engine,/232\/234 recorded blocks within 1 cm/);
assert.match(engine,/4\/4 eventual destinations reached/);assert.match(engine,/20.0s/);
assert.doesNotMatch(engine,/<img|<script|undefined|NaN/);
const audio=awareness.view("fps",{sound_delivery:{status:"measured",counts:{exact_decisions:9792,matched_decisions:9792,
  exact_nonempty_decisions:428,decisions_with_sounds:428},rules:{center_sine_threshold:.2,near_m:8,mid_m:20},
  limits:'<script>Recorded emitters only</script>'}});
assert.match(audio,/9792\/9792|9,792\/9,792/);assert.match(audio,/428\/428 with sounds/);
assert.match(audio,/recorded-emitter audit/);assert.doesNotMatch(audio,/<script|undefined|NaN/);
