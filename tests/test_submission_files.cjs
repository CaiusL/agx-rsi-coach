"use strict";
const assert=require("node:assert/strict");
const files=require("../coach/web/submission-files.js");
const base=`/api/submission-files/fps/${"a".repeat(64)}/${"b".repeat(64)}/`;
const input={fps:{submission:{status:"ready",id:"a".repeat(64),name:'<img src=x onerror="bad()">',version:18,
  scope:"selected",automatic:true,upload_at:"2026-11-17T03:48:00Z",bundle_sha256:"b".repeat(64),
  archive:{name:"fps-v18.zip",bytes:10800,url:base+"bundle"},files:[{name:"agent.py",bytes:35000,url:base+"agent.py"}]}},
  racing:{submission:{status:"uploaded",id:"old",name:"racing-ready",version:27,scope:"published",automatic:true,files:[]}}};
const original=JSON.stringify(input),result=files.view(input);
assert.equal(result.badge,"1 ready");assert.match(result.html,/v18/);assert.match(result.html,/fps-v18.zip/);
assert.match(result.html,/download="fps-v18.zip"/);assert.match(result.html,/target="_blank" rel="noopener"/);
assert.match(result.html,/Already uploaded to AGX/);assert.match(result.html,/Inspect 1 packaged files/);
assert.doesNotMatch(result.html,/<img|undefined|NaN/);assert.equal(JSON.stringify(input),original);
const following=files.view({fps:{submission:{...input.fps.submission,scope:"following_round",upload_at:null}}});
assert.match(following.html,/Following round draft/);assert.doesNotMatch(following.html,/upload 17/);
const unsafe=files.view({fps:{submission:{...input.fps.submission,archive:{name:"unsafe",url:"javascript:bad()",bytes:1}}}});
assert.doesNotMatch(unsafe.html,/href="javascript/);
const pending=files.view({fps:{submission:{status:"files_unavailable",message:"Waiting for files"}}});
assert.match(pending.html,/Files unavailable/);assert.equal(pending.badge,"No pending files");
const publishedWithoutFiles=files.view({racing:{submission:{id:"old",status:"files_unavailable",published:true,
  version:49,name:"current",upload_at:"2026-11-21T17:48:00Z"}}});
assert.match(publishedWithoutFiles.html,/Already uploaded to AGX/);
assert.doesNotMatch(publishedWithoutFiles.html,/Selected draft| · upload /);
console.log("Submission versions, exact file links, frozen/following-round labels and escaping checks passed");
