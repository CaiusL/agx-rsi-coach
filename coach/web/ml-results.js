/* Render completed model reports. Synthetic metrics never imply match performance. */
(function (root) {
  "use strict";
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const number = (value, digits = 0) => Number.isFinite(value) ? value.toLocaleString("en-US", { maximumFractionDigits: digits }) : "—";
  const percent = (value) => Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : "—";

  function aggregate(rows) {
    const valid = (rows || []).filter((r) => Number.isFinite(r.arrivals) && Number.isFinite(r.episodes) && r.episodes > 0 && r.arrivals >= 0 && r.arrivals <= r.episodes);
    const arrivals = valid.reduce((sum, r) => sum + r.arrivals, 0);
    const episodes = valid.reduce((sum, r) => sum + r.episodes, 0);
    return { arrivals, episodes, rate: episodes ? arrivals / episodes : null };
  }

  function metric(label, value, note) {
    return `<div class="ml-metric"><span>${esc(label)}</span><strong>${esc(value)}</strong><small>${esc(note)}</small></div>`;
  }

  function version(ml) {
    return JSON.stringify([ml?.status,ml?.primary_learning,...[ml?.kit_learning,ml?.engine_learning,ml?.simulation_learning]
      .map(r=>[r?.status,r?.generation,r?.trained_at,r?.training_progress?.updated_at,
        r?.whole_map_navigation?.status,r?.whole_map_navigation?.measured_at,
        r?.navigation_calibration?.status,r?.pipeline_timings?.worker_wall_seconds,
        r?.deployed_checkpoint?.status,r?.deployed_checkpoint?.model_sha256,
        r?.deployed_checkpoint?.matches_current_learner,r?.deployed_checkpoint?.live_hash,
        r?.deployed_checkpoint?.submission_id]),ml?.deployed_checkpoint?.status,ml?.deployed_checkpoint?.model_sha256]);
  }

  function deploymentHtml(checkpoint, native=true) {
    if (!native) return '<div class="ml-deployment"><span class="ml-local-badge">Local weights only</span><span>Real-match transfer unvalidated</span></div>';
    const uploaded=checkpoint?.status==="deployed";
    const badge=uploaded ? "Frozen checkpoint uploaded" : checkpoint?.status==="not_deployed" ? "Local weights only" : "Deployment status unconfirmed";
    const match=checkpoint?.matches_current_learner===true ? "Current learner weights match this frozen checkpoint." :
      checkpoint?.matches_current_learner===false ? "Current learner weights differ from this frozen checkpoint." : "";
    return `<div class="ml-deployment"><span class="ml-local-badge">${badge}</span><span>${uploaded ? esc(String(checkpoint.model_sha256 || "").slice(0,12))+" · " : ""}Real-match performance unvalidated</span></div>
      <p class="ml-note">${uploaded ? match+" " : checkpoint?.status==="not_deployed" ? "The confirmed uploaded agent has no ML navigation checkpoint. " : "No confirmed uploaded checkpoint is available in this report. "}Automatic training never replaces the uploaded frozen checkpoint. The learner-controller tests below are separate from the uploaded agent measurements in Awareness.</p>`;
  }

  function wholeMapHtml(report, title="Whole-map navigation", checkpoint=null) {
    if (!report || report.status!=="measured") return `<section class="awareness-spatial"><b>${esc(title)}</b><p>Whole-map tests pending for this exact controller. Short waypoint arrivals do not establish map traversal.</p></section>`;
    const groups=report.by_map_side || [];
    const hasCosts=(report.navigation_summary?.learned_cost_maps || []).length>0;
    const planner=report.navigation_mode==="learned" && hasCosts ? "geometry-checked planner + simulation-calibrated connection costs + bounded recovery" :
      report.navigation_mode==="learned" ? "geometry-checked planner + bounded recovery; calibrated costs unavailable" :
      report.navigation_mode==="checked" ? "geometry-checked planner + bounded recovery" : "separate raw public-graph waypoint planner";
    // Historical diagnostics predate manually frozen model deployment. Current
    // confirmation is rendered independently; preserve measurement limits.
    const limits=String(report.limits || "").replace("These weights/planner are not in the submitted agent. ","");
    const checkpointNote=checkpoint?.status==="deployed" ?
      (checkpoint.matches_current_learner===true ? " The same weights are frozen in the uploaded hybrid agent, which uses different navigation and objective control." : " The uploaded agent uses its own frozen checkpoint.") : "";
    return `<section class="awareness-spatial"><b>${esc(title)}</b>
      <p><strong>${number(report.prompt_completions)} / ${number(report.case_count)}</strong> within time allowance without prolonged dwell · ${number(report.arrivals)} eventual completions${report.unavailable_cases ? " · "+number(report.unavailable_cases)+" unavailable cases" : ""}${report.errors ? " · "+number(report.errors)+" errors" : ""}</p>
      <p>${report.controller==="agent_act" ? "Agent act() · scenario selects A/B in the strategy book" : "Local ML controller + "+esc(planner)+"; separate learner-controller test."+checkpointNote+" These counts are not the uploaded hybrid agent’s scores."}${report.source_sha256 ? " · source "+esc(report.source_sha256.slice(0,12)) : ""}</p>
      ${report.controller!=="agent_act" && report.navigation_summary ? `<p>${number(report.navigation_summary.replans)} replans · ${number(report.navigation_summary.recovery_interventions)} explicitly counted rule recovery decisions. Final arrival still requires settling within 0.7 m in 3D of the site centre.</p>` : ""}
      <details data-aw-detail="whole-map-${esc(report.controller)}"><summary>Both T/CT · spawn → A/B · A ↔ B · mid → A/B</summary>
      ${groups.map(g=>`<details><summary>${esc(g.map_id)} · ${esc(g.side)} · ${number(g.prompt_completions)}/${number(g.cases)} within allowance</summary>
        ${(report.cases || []).filter(c=>c.map_id===g.map_id && c.side===g.side).map(c=>`<p><b>${esc(c.origin)} → ${esc(c.target)}</b> · ${c.status==="unavailable" ? "UNAVAILABLE" : !c.arrived ? "INCOMPLETE" : c.prompt_completion ? "WITHIN ALLOWANCE" : "ARRIVED WITH DELAY"}<br>
          ${number(c.elapsed_s,2)}s / ${number(c.allowance_s,2)}s allowance · longest dwell ${number(c.longest_dwell_s,2)}s · blocked movement ${number(c.blocked_motion_s,2)}s · ${number(c.end_distance_m,1)}m remaining${c.objective_work_s!=null ? " · objective work "+number(c.objective_work_s,1)+"s" : ""}
          ${!c.prompt_completion && c.end_position ? "<br>Ended at ["+esc(c.end_position.join(", "))+"]" : ""}${c.error || c.reason ? "<br>"+esc(c.error || c.reason) : ""}</p>`).join("")}</details>`).join("")}
      <p>${esc(report.allowance_rule)}</p><p>${esc(limits)}</p></details></section>`;
  }

  function aimHtml(sim) {
    if (!sim?.learned_test) return "";
    const learned = sim.learned_test;
    return `<div class="ml-aim"><b>Separate aim learner · generation ${number(sim.generation)}</b>
      <span>${number(learned.mean_aligned_requests, 2)} aligned firing requests / scenario · ${number(learned.mean_first_aligned_seconds, 3)}s to first aligned request · ${number(sim.test_episodes)} test scenarios</span>
      <small>${sim.environment_version>=2 ? `Layered target heights · weapon spread, aim punch, ammo and blind/smoke windows · ${number(learned.mean_synthetic_damage,1)} sampled reference damage / scenario; real damage unvalidated.` : "Angular-control approximation; these are firing requests, not hits or kills."}</small></div>`;
  }

  function view(ml) {
    const engine=ml?.engine_learning;
    const kit = engine?.known_map_test ? engine : ml?.kit_learning;
    const native=kit?.environment_version===3;
    if (ml?.primary_learning==="engine_simulation" && !engine?.known_map_test) {
      const p=engine?.training_progress;
      return {badge:"Training",subtitle:"FPS navigation · fpssim physics · local CPU",
        html:`${deploymentHtml(engine?.deployed_checkpoint)}<p class="ml-note">${esc(p?.phase || "Awaiting simulator training")}${p?.map ? " · "+esc(p.map) : ""}${p?.error ? " · "+esc(p.error) : ""}</p>
        <p class="ml-note">All five maps train. Mirage receives extra episodes. Separate routes and seeds check transfer.</p>${aimHtml(ml?.simulation_learning)}`};
    }
    if (!kit?.known_map_test) {
      return { badge: ml?.status === "disabled" ? "Disabled" : "Awaiting model", subtitle: "FPS navigation · local training",
        html: `${ml?.deployed_checkpoint ? deploymentHtml(ml.deployed_checkpoint) : ""}<p class="ml-note">${ml?.status === "disabled" ? "ML training is disabled." : "No completed kit-navigation batch yet. Results will appear here automatically after training finishes."}</p>${aimHtml(ml?.simulation_learning)}` };
    }
    const secondary=native ? kit.heldout_route_test : kit.unseen_map_test;
    const known = aggregate(kit.known_map_test), unseen = aggregate(secondary);
    const rowKey=r=>native ? r.map+":"+r.route_split : r.map;
    const starting = new Map([...(kit.initial_known_map_test || []), ...((native ? kit.initial_heldout_route_test : kit.initial_unseen_map_test) || [])].map((r) => [rowKey(r), r]));
    const unseenNames = new Set(kit.unseen_test_maps || []);
    const rows = [...kit.known_map_test, ...(secondary || [])];
    const mapRows = rows.map((r) => {
      const current = aggregate([r]), initial = aggregate([starting.get(rowKey(r))].filter(Boolean));
      const width = Number.isFinite(current.rate) ? Math.min(100, Math.max(0, current.rate * 100)) : 0;
      return `<tr><th scope="row">${esc(r.map)}${native ? `<span class="ml-holdout">${r.route_split==="heldout" ? "held-out routes" : "fresh training-route starts"}</span>` : unseenNames.has(r.map) ? '<span class="ml-holdout">unseen map</span>' : ""}</th>
        <td>${percent(initial.rate)}</td><td><b>${percent(current.rate)}</b><div class="ml-bar" role="progressbar" aria-label="${esc(r.map)} sampled-route arrival rate" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${width.toFixed(1)}"><i style="width:${width}%"></i></div></td>
        <td>${number(current.arrivals)} / ${number(current.episodes)}</td></tr>`;
    }).join("");
    const history = kit.history || [];
    let selected = -1;
    history.forEach((r, i) => { if (r.selected) selected = i; });
    const cycles = history.map((r, i) => `<tr><th scope="row">${r.teacher_warmup ? "Teacher warm-up" : `Feedback ${number(r.cycle)}`}</th>
      <td>${number(r.training_loss, 4)}</td><td>${percent(aggregate(r.validation).rate)}</td>
      <td>${i === selected ? '<b class="ml-selected">Selected</b>' : r.selected ? "Improved" : "Kept prior"}</td></tr>`).join("");
    const trained = kit.trained_at ? new Date(kit.trained_at) : null;
    const time = trained && !isNaN(trained) ? trained.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "unknown";
    const layered=kit.environment_version>=2;
    const collisions=rows.reduce((sum,r)=>sum+(r.body_collision_attempts || 0)+(r.wall_or_unknown_floor_attempts || 0),0);
    const heightSteps=rows.reduce((sum,r)=>sum+(r.height_transition_steps || 0),0);
    const calibration=kit.navigation_calibration, timings=kit.pipeline_timings;
    const calibrationHtml=native && calibration ? `<p class="ml-note"><b>Route calibration:</b> ${calibration.status==="unavailable" ? "unavailable · "+esc(calibration.reason) :
      number((calibration.maps || []).length)+" maps · "+number((calibration.maps || []).reduce((sum,m)=>sum+(m.run?.new_measured_trials || 0),0))+" new connection trials · "+number(calibration.wall_seconds,1)+"s wall time · TRAIN connections only"}. Costs belong to this exact local controller; held-out outcomes do not fit costs or weights.</p>` : "";
    const curriculumHtml=native && kit.journey_curriculum?.enabled ? `<p class="ml-note">Connected TRAIN journeys supply recovery examples. Checkpoint selection protects strict completions and arrivals on fixed TRAIN journeys for every map; final whole-map tests remain separate.</p>` : "";
    const timingHtml=native && timings ? ` · training ${number(timings.training_wall_seconds,1)}s · connection calibration ${number(timings.traversal_wall_seconds,1)}s · full-route tests ${number(timings.full_route_wall_seconds,1)}s · worker total ${number(timings.worker_wall_seconds,1)}s` : ` · batch ${number(kit.wall_seconds, 1)}s`;
    return { badge: `Generation ${number(kit.generation)}`, subtitle: native ? "FPS navigation · fpssim 60 Hz physics · local CPU" : layered ? "FPS navigation · height / camera / collisions · local CPU" : "FPS navigation · kit GridDuel · local CPU",
      html: `${deploymentHtml(kit.deployed_checkpoint,native)}
        ${native ? wholeMapHtml(kit.whole_map_navigation,"Whole-map ML navigation · separate controller",kit.deployed_checkpoint) : ""}
        ${calibrationHtml}${curriculumHtml}
        ${native ? '<p class="ml-note"><b>Local waypoint drills below · 2–10 m only.</b> Their arrival rate does not establish whole-map navigation by the submitted agent.</p>' : ""}
        <div class="ml-metrics">${metric("Generated transitions", number(kit.total_generated_transitions), `${number(kit.new_transitions)} in this batch`)}
        ${metric("Replay buffer", number(kit.buffer_transitions), "retained transitions")}
        ${metric(native ? "Fresh starts" : "Known-map test", percent(known.rate), `${number(known.arrivals)} / ${number(known.episodes)} arrivals`)}
        ${metric(native ? "Held-out routes" : "Unseen-map test", percent(unseen.rate), `${number(unseen.arrivals)} / ${number(unseen.episodes)} arrivals`)}</div>
        <p class="ml-caption">Fresh sampled routes · ${native ? "2–10 m public-nav segments · all maps included; Mirage weighted ×"+number(kit.map_weights?.mirage || 1) : "8–32 "+(layered ? "directed floor edges" : "grid cells")} · arrival rate, not win rate${layered ? ` · ${number(heightSteps)} height transitions${native ? "" : " · "+number(collisions)+" blocked collision attempts"}` : ""}</p>
        <table class="ml-table"><caption>Same test scenarios: batch-start weights → selected checkpoint</caption><thead><tr><th scope="col">Map</th><th scope="col">Batch start</th><th scope="col">Selected</th><th scope="col">Arrivals</th></tr></thead><tbody>${mapRows}</tbody></table>
        <details class="ml-more"><summary>This batch · validation &amp; model details</summary>
        <table class="ml-table"><caption>Checkpoint selection uses validation; final test data never enters training.</caption><thead><tr><th scope="col">Cycle</th><th scope="col">Fit loss</th><th scope="col">Validation</th><th scope="col">Checkpoint</th></tr></thead><tbody>${cycles}</tbody></table>
        <dl class="ml-model-info"><div><dt>Network</dt><dd>${number(kit.network?.features)} → ${esc((kit.network?.hidden_units || []).join(" → "))} → ${number(kit.network?.actions?.length)} actions</dd></div>
        <div><dt>Checkpoint size</dt><dd>${number(kit.model_bytes / 1024, 1)} KB</dd></div>
        <div><dt>Training episodes</dt><dd>${number(kit.total_training_episodes)}</dd></div>
        <div><dt>${native ? "Movement environment" : "Speed calibration"}</dt><dd>${native ? "Supplied fpssim · weapon-specific speed · 60 Hz physics / 20 Hz decisions" : number(kit.calibration?.move_speed_mps,3)+" m/s · "+esc(kit.calibration?.speed_basis || "unknown")}</dd></div></dl>
        ${aimHtml(ml?.simulation_learning)}</details>
        <p class="ml-updated">Last completed ${esc(time)}${timingHtml}</p>
        <p class="ml-note">${native ? "Supplied movement engine: verified triangle meshes or public analytic boxes/ramps, inertia, height, crouch and jump. All maps are familiar; held-out segments never enter fitting or replay. No combat, ladders or full-match results are trained. Custom-map facade trim remains unmodelled." : layered ? "Layered public-floor reference: separate heights, camera-relative controls and swept cover/body collisions. Native triangle collision, jump/ladder dynamics and full-game transfer remain unvalidated." : "The kit is a 2D approximation. It omits real shooting, damage and bomb mechanics."} Fresh test seeds change each generation, so results can fluctuate. ${native ? "Automatic training does not change the uploaded frozen checkpoint." : "These weights do not replace the published FPS agent."}</p>` };
  }

  const api = { aggregate, view, version, wholeMapHtml };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.PitWallMl = api;
})(typeof window !== "undefined" ? window : globalThis);
