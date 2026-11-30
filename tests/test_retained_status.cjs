"use strict";
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const elements = {};
const element = () => ({
  textContent:'', innerHTML:'', hidden:false, children:[],
  append(child) { this.children.push(child); },
  querySelector:()=>null, querySelectorAll:()=>[]
});
const document = {readyState:'loading', addEventListener:()=>{}, querySelector:()=>null,
  getElementById:(id)=>elements[id] ||= element(), createElement:element};
const context = {document, window:{}, localStorage:{getItem:()=>null}, Intl, Date, console, setTimeout:()=>{}};
let source = fs.readFileSync('coach/web/app.js','utf8');
source = source.replace('  /* ── boot ── */', '  globalThis.testRenderGame = renderGame;\n  /* ── boot ── */');
vm.runInNewContext(source, context);
const retained = {ready:true, uploaded:true, name:'Driver', platform_number:96, series_version:62, revision:null};
const game = {manual_result:{status:'no_candidate', at:'2026-01-01T00:00:00Z', retained_draft:retained}};
context.testRenderGame('racing', game);
const status = elements.racingImproveStatus;
assert.match(status.textContent, /published AGX v96 \(counted v62\) 'Driver' retained/);
assert.equal(status.hidden, false);
game.manual_result = {status:'waiting_evidence', at:'2026-01-01T00:00:00Z', retained_draft:{...retained, platform_number:null}};
context.testRenderGame('racing', game);
assert.match(status.textContent, /validated draft v62 uploaded/);
game.manual_result = {status:'no_candidate', at:'2026-01-01T00:00:00Z', retained_draft:{...retained, platform_number:null, series_version:null}};
context.testRenderGame('racing', game);
assert.match(status.textContent, /published draft 'Driver' retained/);
assert.doesNotMatch(status.textContent, /null|undefined/);
game.manual_result = null;
context.testRenderGame('racing', game);
assert.equal(status.hidden, true);
console.log('Retained status lifecycle passed');

game.racing_research = {
  waiting_reason: "Retaining the active challenger for additional comparable official results.",
  latest_official: {match_id: "observed", track:"highland", weather:"wet", position:4, completed_laps:4},
  last_evaluation: {performance: {status:"investigate", cases:[{
    track:"highland", weather:"wet", warnings:["four laps incomplete"], confidence:{status:"unknown"}, forecast_rank:1
  }]}},
  pending_official: ["fixture"],
  effectiveness: {
    research: {generated:2, recorded_attempts:3, distinct_hypotheses:2, repeated_hypotheses:1,
      plans_completed:1, plans_exhausted:1, diagnosis_calls:3, implementation_calls:4},
    validation: {rejections:{functional:1}, functional_reports:3, simulator_functional_rejections:0,
      calibrated_mismatches:1, cases:3, performance_seconds:{samples:0}},
    exploration:{eligible_windows:2, challengers_submitted:1, evaluated_challengers:1, promotions:0, rollbacks:0,
      window_outcomes:{retained_active:1}},
    competition:{official_races:3, attributed_races:2, by_condition:{"highland:wet":{
      completed:2, completion_observed:2, winner_deficit:{samples:2,median:.08},
      qualifying_deficit:{samples:1,median:.02}, incidents:{samples:2,median:1}
    }}}
  },
  promotion_history:[{experiment_id:"historical", bundle_sha256:"abcdef", parent_sha256:"123456"}]
};
context.testRenderGame('racing', game);
const flatten = node => [node.textContent, ...node.children.flatMap(flatten)].join(" ");
const panel = flatten(elements.racingResearch);
assert.match(panel, /2\/3 attempts produced an artifact/);
assert.match(panel, /1\/3 simulation cases had evaluator mismatches/);
assert.match(panel, /highland:wet · 2\/2 observed completions/);
assert.match(panel, /qualifying deficit 2\.0% across 1/);
assert.match(panel, /Retaining the active challenger/);
assert.match(panel, /Official · highland · wet · P4/);
assert.doesNotMatch(panel, /Official[^·]*P1/);
assert.match(panel, /Promoted abcdef from 123456/);
console.log('Racing readiness dashboard passed');

const improveButtons = {racing:element(),fps:element()};
document.querySelector = selector => {
  const match = /^\[data-improve="(racing|fps)"\]$/.exec(selector);
  return match ? improveButtons[match[1]] : null;
};
const continuousGame = {session:{enabled:true,continuous_work:true},
  research:{status:"blocked_prompt_budget",last_error:"Stale prompt error"}};
for (const state of ["queued","running"]) {
  elements.racingResearch.children=[];
  context.testRenderGame("racing",continuousGame,null,{state,reason:"Current runnable work"});
  assert.equal(elements.racingResearch.hidden,true);
  assert.doesNotMatch(flatten(elements.racingResearch),/Stale prompt error/);
}
for (const [state,label] of [["blocked_context","Source context blocked"],["blocked_prompt_budget","Prompt budget blocked"],
  ["retrying_context","Source context retry scheduled"]]) {
  elements.racingResearch.children=[];
  context.testRenderGame("racing",continuousGame,null,{state,reason:"Current source window unavailable"});
  assert.equal(improveButtons.racing.textContent,label);
  assert.equal(improveButtons.racing.title,"Current source window unavailable");
  assert.match(flatten(elements.racingResearch),/Current source window unavailable/);
  assert.doesNotMatch(flatten(elements.racingResearch),/Stale prompt error/);
}
context.testRenderGame("fps",continuousGame,null,{state:"manual_review_required",reason:"Verify the played package against the protected runtime"});
assert.equal(improveButtons.fps.textContent,"Runtime review required");
assert.match(improveButtons.fps.title,/played package/);
for (const [status,label] of [["blocked_context","Source context blocked"],["blocked_prompt_budget","Prompt budget blocked"],
  ["retrying_context","Source context retry scheduled"]]) {
  context.testRenderGame("racing",{session:{enabled:true,status}});
  assert.equal(improveButtons.racing.textContent,label);
  assert.equal(improveButtons.racing.title,"");
}
console.log('Current research holds override stale dashboard metadata');
