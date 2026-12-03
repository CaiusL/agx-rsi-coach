(function(root) {
  "use strict";
  const escape = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const date = (s) => s && Number.isFinite(Date.parse(s)) ? new Date(s) : null;
  const time = (s) => date(s)?.toLocaleTimeString(undefined, {hour:"2-digit",minute:"2-digit",hour12:false}) || "—";
  const duration = (seconds) => seconds < 60 ? `${Math.floor(seconds)}s` : `${Math.floor(seconds/60)}m ${Math.floor(seconds%60)}s`;
  const labels = {running:"Running",queued:"Queued",scheduled:"Retry scheduled",waiting_result:"Waiting for result",
    retrying_context:"Source context retry scheduled",blocked_context:"Source context blocked",blocked_prompt_budget:"Prompt budget blocked",
    manual_review_required:"Runtime review required",waiting_no_change:"No change justified",research_budget_exhausted:"Research allowance spent",inference_blocked:"Model inference blocked",
    research_retained:"Local trial retained",duplicate_hypothesis:"Duplicate hypothesis",hypothesis_rejected:"Hypothesis rejected",
    waiting_evidence:"Waiting for evidence",waiting_retry:"Retry pending",release:"Release queued",uploading:"Uploading",
    cutoff:"Release cutoff",ready:"Ready for release",pinned:"Protected draft",stopped:"Stopped",offline:"Coach offline",waiting_fps:"Yielding to FPS"};

  function view(queue, now=Date.now()) {
    if (!queue?.items?.length) return {status:"Checking",html:'<p class="queue-note">Waiting for the coach’s execution cursor.</p>'};
    const html=queue.items.map(row => {
      let timing="No start time scheduled";
      if (row.state==="running") timing=date(row.started_at) ? `Started ${time(row.started_at)} · ${duration(Math.max(0,(now-Date.parse(row.started_at))/1000))} elapsed` : "Improvement in progress";
      else if (["scheduled","retrying_context"].includes(row.state) && date(row.not_before_at)) timing=`Not before ${time(row.not_before_at)} · ${Date.parse(row.not_before_at)>now ? duration((Date.parse(row.not_before_at)-now)/1000)+" remaining" : "retry is due"}`;
      else if (row.estimated_start_window?.length===2) timing=`Approx. ${time(row.estimated_start_window[0])}–${time(row.estimated_start_window[1])}`;
      else if (row.after_game) timing=`After ${row.after_game==="fps" ? "FPS" : "Racing"} · time not fixed`;
      else if (row.state==="waiting_result") timing="After a new played result arrives";
      else if (["release","cutoff","ready"].includes(row.state) && date(row.upload_at)) timing=`Upload ${time(row.upload_at)}`;
      const release=date(row.upload_at),cutoff=date(row.cutoff_at);
      const matchesRemaining = Number(row.matches_until_upload);
      const cadence = matchesRemaining > 0 ? `${matchesRemaining} more completed ${matchesRemaining === 1 ? "match" : "matches"} before automatic upload` : "";
      const researchProgress=["running","queued","scheduled","retrying_context"].includes(row.state) ? "research continues" : "research held";
      const footer=row.continuous_work ? `<small>Submission: ${cadence || escape(row.release_state || "pending")}${row.snapshot_id ? " · version selected" : cutoff ? ` · select ${time(row.cutoff_at)}` : ""}${release && release.getTime()>now ? ` · upload ${time(row.upload_at)}` : ""}${row.next_draft_id ? " · next-round revision ready" : ""} · ${researchProgress}</small>` : cadence ? `<small>${cadence}</small>` : release && release.getTime()>now ? `<small>Upload ${time(row.upload_at)}${cutoff ? ` · model stop ${time(row.cutoff_at)}` : ""}</small>` : "";
      const plan=row.plan;
      const jobs=plan ? `<div class="queue-plan"><small>Plan · ${escape(plan.objective || "Current match improvement")}</small>${(plan.jobs || []).map(job=>`<p><b>Job ${escape(job.id)}</b> · ${escape(job.status==="implementing" ? job.stage || job.status : job.status)}${job.attempts ? ` · ${Number(job.attempts)} tested` : ""}<br>${escape(job.title)}</p>`).join("")}${!(plan.jobs || []).length ? "<small>No supported implementation job yet</small>" : ""}</div>` : "";
      const result=row.last_full_distance;
      const coverage=result ? `<small>Last full-distance check · ${escape(result.passed)}/${escape(result.total)} passed · ${escape(result.total)}/${escape(result.total)} required to upload</small>` : "";
      return `<article class="queue-item${row.state==="running" ? " is-running" : ""}"><div class="queue-item-head"><b>${row.game==="fps" ? "FPS" : "Racing"}</b><span>${row.position ? `#${Number(row.position)} · ` : ""}${escape(labels[row.state] || row.state)}</span></div>
        <strong>${escape(timing)}</strong><p>${escape(row.reason)}</p>${jobs}${coverage}${row.estimate_basis ? `<small>${escape(row.estimate_basis)}</small>` : ""}${footer}</article>`;
    }).join("");
    const running=queue.items.find(r=>r.state==="running");
    const status=running?.research_stage==="mac_validation" ? "Mac sim running" : running ? "Research running" : "Research queue";
    return {status,html:html+'<p class="queue-note">FPS and Racing have no per-game time cap. One plan per evidence set; jobs implement and validate separately, with one targeted repair. New match evidence or Run sim + improve can revise an exhausted plan. Submission selects one validated version. Local ML training runs separately.</p>'};
  }
  const api={view};
  if(typeof module!=="undefined" && module.exports)module.exports=api;
  else root.PitWallQueue=api;
})(typeof window!=="undefined" ? window : globalThis);
