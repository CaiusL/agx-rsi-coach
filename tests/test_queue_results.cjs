"use strict";
const assert=require("node:assert/strict");
const queue=require("../coach/web/queue-results.js");
const now=Date.parse("2026-11-15T11:00:00Z");
assert.match(queue.view(null).html,/Waiting for the coach/);
const result=queue.view({items:[
  {game:"fps",state:"scheduled",not_before_at:"2026-11-15T11:03:00Z",reason:'<img src=x onerror="alert(1)">'},
  {game:"racing",state:"waiting_result",reason:"Waiting for a new match"}
]},now);
assert.match(result.html,/Retry scheduled/);
assert.match(result.html,/3m 0s remaining/);
assert.match(result.html,/After a new played result arrives/);
assert.doesNotMatch(result.html,/<img|undefined|NaN/);
assert.match(result.html,/no per-game time cap/);
const busy=queue.view({items:[{game:"fps",state:"running",started_at:"2026-11-15T10:59:00Z"},
  {game:"racing",state:"queued",position:1,after_game:"fps"}]},now);
assert.match(busy.html,/1m 0s elapsed/);assert.match(busy.html,/After FPS · time not fixed/);
assert.equal(busy.status,"Research running");
const continuous=queue.view({items:[{game:"fps",state:"running",continuous_work:true,
  release_state:"uploaded",snapshot_id:"selected",next_draft_id:"later",cutoff_at:"2026-11-15T10:47:00Z",
  upload_at:"2026-11-15T10:48:00Z"}]},now);
assert.match(continuous.html,/Submission: uploaded/);assert.match(continuous.html,/next-round revision ready/);
assert.match(continuous.html,/research continues/);assert.doesNotMatch(continuous.html,/model stop/);
const planned=queue.view({items:[{game:'fps',state:'waiting_result',plan:{objective:'Improve <navigation>',
  jobs:[{id:'1',title:'Repair the route',status:'blocked',attempts:2},{id:'2',title:'Second hypothesis',status:'passed',attempts:1}]}}]},now);
assert.match(planned.html,/Job 1/);assert.match(planned.html,/blocked/);assert.match(planned.html,/2 tested/);
assert.match(planned.html,/Job 2/);assert.match(planned.html,/passed/);
assert.match(planned.html,/Improve &lt;navigation&gt;/);assert.match(planned.html,/One plan per evidence set/);
const mac=queue.view({items:[{game:"racing",state:"running",research_stage:"mac_validation",
  last_full_distance:{passed:11,total:18}}]},now);
assert.equal(mac.status,"Mac sim running");
assert.match(mac.html,/11\/18 passed · 18\/18 required to upload/);
for (const [state,label] of [["blocked_context","Source context blocked"],["blocked_prompt_budget","Prompt budget blocked"],
  ["manual_review_required","Runtime review required"],["research_budget_exhausted","Research allowance spent"],
  ["research_retained","Local trial retained"],["duplicate_hypothesis","Duplicate hypothesis"],
  ["hypothesis_rejected","Hypothesis rejected"]]) {
  const held=queue.view({items:[{game:"racing",state,continuous_work:true,reason:"Exact current blocker"}]},now);
  assert.ok(held.html.includes(label));
  assert.match(held.html,/Exact current blocker/);
  assert.match(held.html,/No start time scheduled/);
  assert.match(held.html,/research held/);
  assert.doesNotMatch(held.html,/research continues|Approx\./);
}
const retry=queue.view({items:[{game:"racing",state:"retrying_context",not_before_at:"2026-11-15T11:00:30Z",
  continuous_work:true,reason:"Retry the smaller source window"}]},now);
assert.match(retry.html,/Source context retry scheduled/);
assert.match(retry.html,/30s remaining/);
console.log("Improvement queue timing, uncertainty and escaping checks passed");
