"use strict";
const assert = require("node:assert/strict");
const ml = require("../coach/web/ml-results.js");

assert.equal(ml.aggregate([{ arrivals: 1, episodes: 2 }, { arrivals: 9, episodes: 10 }]).rate, 10 / 12);
assert.equal(ml.aggregate([]).rate, null);
assert.equal(ml.aggregate([{ arrivals: 20, episodes: 2 }]).rate, null);
assert.match(ml.view({ status: "disabled" }).html, /disabled/);

const report = { generation: 3, total_generated_transitions: 100, new_transitions: 20, buffer_transitions: 90,
  known_map_test: [{ map: '<img src=x onerror="alert(1)">', arrivals: 0, episodes: 10 }],
  initial_known_map_test: [{ map: '<img src=x onerror="alert(1)">', arrivals: 2, episodes: 10 }],
  unseen_map_test: [{ map: "mirage", arrivals: 7, episodes: 10 }], unseen_test_maps: ["mirage"],
  history: [{ cycle: 0, selected: true, teacher_warmup: true, training_loss: .4, validation: [{ arrivals: 2, episodes: 10 }] },
    { cycle: 1, selected: true, training_loss: .2, validation: [{ arrivals: 4, episodes: 10 }] }],
  network: { features: 132, hidden_units: [64, 64], actions: [0, 1, 2, 3, 4] }, model_bytes: 50000,
  calibration: { move_speed_mps: 4.85, speed_basis: "own trace" }, total_training_episodes: 100, wall_seconds: 15 };
const view = ml.view({ kit_learning: report });
assert.match(view.html, /0\.0%/);
assert.match(view.html, /70\.0%/);
assert.match(view.html, /unseen map/);
assert.match(view.html, /Local weights only/);
assert.match(view.html, /not win rate/);
assert.doesNotMatch(view.html, /<img|NaN|undefined/);
assert.equal((view.html.match(/class="ml-selected"/g) || []).length, 1);
assert.match(view.html, /Improved/);
const layered=ml.view({kit_learning:{...report,environment_version:2}});
assert.match(layered.subtitle,/height \/ camera \/ collisions/);
assert.match(layered.html,/separate heights/);assert.doesNotMatch(layered.html,/kit is a 2D approximation/);
console.log("ML results calculations, escaping, empty states and checkpoint labels passed");
const native={...report,environment_version:3,map_weights:{mirage:4},heldout_route_test:[
  {map:"mirage",route_split:"heldout",arrivals:5,episodes:6}],known_map_test:[
  {map:"mirage",route_split:"train",arrivals:4,episodes:6}],initial_heldout_route_test:[],
  initial_known_map_test:[],unseen_map_test:undefined,unseen_test_maps:undefined};
const nativeView=ml.view({primary_learning:"engine_simulation",engine_learning:native});
assert.match(nativeView.subtitle,/fpssim 60 Hz/);assert.match(nativeView.html,/Held-out routes/);
assert.match(nativeView.html,/all maps included; Mirage weighted ×4/);
assert.doesNotMatch(nativeView.html,/unseen map|2D approximation|NaN|undefined|<img/);
const pending=ml.view({primary_learning:"engine_simulation",engine_learning:{training_progress:{phase:"generating",map:'<img src=x>'}}});
assert.match(pending.html,/generating/);assert.doesNotMatch(pending.html,/<img/);
assert.notEqual(ml.version({engine_learning:{generation:1}}),ml.version({engine_learning:{generation:2}}));
const whole={status:"measured",controller:"agent_act",source_sha256:"abcdef123456",case_count:2,arrivals:2,prompt_completions:1,
  by_map_side:[{map_id:"mirage",side:"T",prompt_completions:1,cases:2}],cases:[
    {map_id:"mirage",side:"T",origin:"spawn",target:"A",arrived:true,prompt_completion:false,elapsed_s:55,allowance_s:20,longest_dwell_s:30,blocked_motion_s:0,end_position:[1,2,3]},
    {map_id:"mirage",side:"T",origin:"mid",target:"B",arrived:true,prompt_completion:true,elapsed_s:12,allowance_s:20,longest_dwell_s:0}],limits:'<img src=x>'};
const wholeHtml=ml.wholeMapHtml(whole);
assert.match(wholeHtml,/1 \/ 2/);assert.match(wholeHtml,/2 eventual completions/);
assert.match(wholeHtml,/ARRIVED WITH DELAY/);assert.match(wholeHtml,/longest dwell 30s/);
assert.match(wholeHtml,/Both T\/CT/);assert.doesNotMatch(wholeHtml,/<img|NaN|undefined/);
assert.notEqual(ml.version({engine_learning:{whole_map_navigation:{status:"pending"}}}),
  ml.version({engine_learning:{whole_map_navigation:{status:"measured"}}}));
const calibrated=ml.view({primary_learning:"engine_simulation",engine_learning:{...native,
  whole_map_navigation:{...whole,controller:"ml_with_navigation_planner",navigation_mode:"learned"},
  navigation_calibration:{status:"measured",wall_seconds:8.25,maps:[{run:{new_measured_trials:7}}]},
  journey_curriculum:{enabled:true},pipeline_timings:{training_wall_seconds:24,traversal_wall_seconds:8.25,
    full_route_wall_seconds:102,worker_wall_seconds:134.25}}});
assert.match(calibrated.html,/geometry-checked planner/);
assert.match(calibrated.html,/7 new connection trials/);
assert.match(calibrated.html,/Connected TRAIN journeys/);
assert.match(calibrated.html,/full-route tests 102s/);
assert.doesNotMatch(calibrated.html,/NaN|undefined|<img/);
assert.notEqual(ml.version({engine_learning:{generation:1}}),
  ml.version({engine_learning:{generation:1,pipeline_timings:{worker_wall_seconds:100}}}));
const frozen={status:"deployed",model_sha256:"1980d8593d8c"+"0".repeat(52),matches_current_learner:true,
  live_hash:"confirmed-draft",submission_id:"confirmed-submission",automatic_deployment:false};
const deployedView=ml.view({primary_learning:"engine_simulation",engine_learning:{...native,
  deployed_checkpoint:frozen,whole_map_navigation:{...whole,controller:"ml_with_navigation_planner",
    limits:"These weights/planner are not in the submitted agent. No opponents are simulated."}}});
assert.match(deployedView.html,/Frozen checkpoint uploaded/);
assert.match(deployedView.html,/1980d8593d8c/);
assert.match(deployedView.html,/Current learner weights match this frozen checkpoint/);
assert.match(deployedView.html,/Automatic training never replaces the uploaded frozen checkpoint/);
assert.match(deployedView.html,/separate learner-controller test/);
assert.match(deployedView.html,/not the uploaded hybrid agent’s scores/);
assert.match(deployedView.html,/No opponents are simulated/);
assert.doesNotMatch(deployedView.html,/Local weights only|weights.*not in the.*agent|NaN|undefined/);
const newerView=ml.view({primary_learning:"engine_simulation",engine_learning:{...native,
  deployed_checkpoint:{...frozen,matches_current_learner:false}}});
assert.match(newerView.html,/Current learner weights differ from this frozen checkpoint/);
assert.match(newerView.html,/Frozen checkpoint uploaded/);
const unconfirmed=ml.view({primary_learning:"engine_simulation",engine_learning:{...native,
  deployed_checkpoint:{status:"unconfirmed"}}});
assert.match(unconfirmed.html,/Deployment status unconfirmed/);
assert.doesNotMatch(unconfirmed.html,/Frozen checkpoint uploaded/);
const notDeployed=ml.view({primary_learning:"engine_simulation",engine_learning:{...native,
  deployed_checkpoint:{status:"not_deployed"}}});
assert.match(notDeployed.html,/Local weights only/);
assert.match(notDeployed.html,/confirmed uploaded agent has no ML navigation checkpoint/);
const disabledWithFrozen=ml.view({status:"disabled",deployed_checkpoint:frozen});
assert.match(disabledWithFrozen.html,/ML training is disabled/);
assert.match(disabledWithFrozen.html,/Frozen checkpoint uploaded/);
assert.notEqual(ml.version({engine_learning:{generation:1,deployed_checkpoint:{status:"not_deployed"}}}),
  ml.version({engine_learning:{generation:1,deployed_checkpoint:frozen}}));
assert.notEqual(ml.version({engine_learning:{generation:1,deployed_checkpoint:frozen}}),
  ml.version({engine_learning:{generation:1,deployed_checkpoint:{...frozen,matches_current_learner:false}}}));
const malicious=ml.view({primary_learning:"engine_simulation",engine_learning:{...native,
  deployed_checkpoint:{...frozen,model_sha256:'<img src=x onerror="alert(1)">'}}});
assert.doesNotMatch(malicious.html,/<img|undefined|NaN/);
