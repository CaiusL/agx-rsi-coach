(function(root) {
  "use strict";
  const escape = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const phases = {diagnosing:"Diagnosing",implementing:"Implementing",validating:"Validating",selected:"Local experiment selected",
    retained:"Previous draft retained",waiting_evidence:"Waiting for evidence",awaiting_diagnosis:"Awaiting diagnosis",
    provider_retry:"Waiting for provider / data",release_cutoff:"Scheduled release cutoff",reviewed:"Hypothesis review recorded"};
  const statuses = {working:"Testing this",queued:"Queued hypothesis",waiting_evidence:"Needs evidence",locally_supported:"Local support",not_supported:"Local test rejected",
    held_by_selection:"Incumbent retained",waiting_evaluation:"Measurement unavailable",unmeasured_trial:"Unmeasured official trial",hypothesis_reviewed:"Hypothesis reviewed",
    target_untested:"Target untested"};
  const number = v => typeof v === "number" && Number.isFinite(v) ? v : "—";
  const fixed = (v,places=2) => typeof v === "number" && Number.isFinite(v) ? v.toFixed(places) : "unknown";
  function winnerFlagView(benchmark) {
    if (!benchmark) return "";
    const timing=benchmark.official || {};
    const outcome={before_flag:`Started ${fixed(-timing.gap_s)}s before`,
      at_or_after_flag:timing.gap_s===0 ? "Crossed at the flag" : `Crossed ${fixed(timing.gap_s)}s after`,
      overlaps_flag:"Crossing time overlaps the flag",did_not_reach:"Third crossing not reached",
      unmeasured:"Third crossing unmeasured"};
    const gaps = timing.winner_pace_gaps_s || [];
    const lap = gaps.findLastIndex(Number.isFinite) + 1;
    const gap = gaps[lap - 1];
    const pace = lap ? ` · After ${lap} ${lap === 1 ? 'lap' : 'laps'} ${gap === 0 ? 'tied' : `${fixed(Math.abs(gap))}s ${gap > 0 ? 'behind' : 'ahead'}`}` : '';
    return `<p class="awareness-note">Lap 4 vs AGX winner · ${fixed(benchmark.finish_s)}s flag · ${outcome[timing.status] || outcome.unmeasured}${pace}</p>`;
  }
  function mapView(game,spatial) {
    if (!spatial || spatial.status!=="ready") return `<p class="awareness-note">Map evidence: ${escape(spatial?.reason || "waiting for exact-map analysis")}</p>`;
    let summary="",body="";
    if (game==="fps") {
      const checks=spatial.route_checks || {};
      summary=`${spatial.map_id || "map unknown"} · ${number(checks.routes_checked)} reference routes · ${number(checks.graph_unreachable)} graph-disconnected · ${number(checks.approx_intersection_routes)} approximate contour warnings${checks.nav_validated===false ? " · unvalidated graph" : ""}`;
      const routes=(checks.route_samples || []).map(row=>`<p>${escape(row.side)} → ${escape(row.site)} · ${row.graph_reachable ? fixed(row.distance_m)+"m · "+number(row.approx_intersection_segments)+" intersecting segments" : "no graph route; physical reachability unknown"}${row.ladder_steps ? " · ladder transition" : ""}</p>`).join("");
      const blocked=(checks.blocked_examples || []).map(row=>`<p>Recorded stall · step ${escape(row.step)} · nearest nav node ${escape(row.nearest_nav_node)} (${fixed(row.nearest_node_distance_m)}m) · candidate floor heights ${row.nearby_floor_heights?.length ? escape(row.nearby_floor_heights.join(", "))+"m" : "unknown"}</p>`).join("");
      body=`<p>Navigation graph: ${checks.nav_validated===false ? "explicitly unvalidated" : checks.nav_validated===true ? "labelled validated by source" : "validation unknown"}. Reference routes are not the recorded agent route.</p>${routes}${blocked || `<p>Own stall examples: ${checks.own_stall_status==="verified" ? "none in the verified summary" : "unavailable"}.</p>`}`;
    } else {
      const cards=spatial.incident_analysis?.events || [];
      summary=`${cards.length} incident / retirement cards · ${spatial.map_id || "track unknown"}`;
      body=cards.map(card=>{
        const g=card.geometry || {},sample=card.pre_event || {};
        const width=typeof g.half_width_left_m==="number" && typeof g.half_width_right_m==="number" ? g.half_width_left_m+g.half_width_right_m : null;
        return `<p><b>${escape(card.reason || card.kind)}</b> · ${escape(card.phase)} · tick ${escape(card.tick)} · s ${fixed(g.s_m,1)}m${card.station_basis==="pre_event_sample" ? " (pre-event station)" : ""}</p>
          <p>Road ${fixed(width,1)}m wide · grade ${fixed(typeof g.grade_dz_ds==="number" ? 100*g.grade_dz_ds : null,1)}% · curvature ${fixed(g.curvature_1pm,4)}/m · bank ${fixed(g.bank_rad,3)}rad</p>
          <p>${card.pre_event ? `Sample ${escape(card.sample_age_ticks)} ticks before · speed ${fixed(sample.speed_mps)}m/s · wetness ${fixed(sample.wetness)} · fuel ${fixed(sample.fuel_kg)}kg · steer ${fixed(sample.steer)}` : "Pre-event telemetry unavailable"}</p>
          ${card.geometric_edge_margin_m!=null ? `<p>Margin to public road geometry: ${fixed(card.geometric_edge_margin_m)}m; not a penalty threshold.</p>` : ""}`;
      }).join("") || "<p>No reported incident locations; this does not establish a safe setup.</p>";
    }
    return `<section class="awareness-spatial"><b>${game==="fps" ? "Map route checks" : "Map incident analysis"} · advisory</b><p>${escape(summary)}</p>
      <details data-aw-detail="spatial"><summary>Geometry & recorded evidence</summary>${body}<p>${escape(spatial.limits)}</p></details></section>`;
  }
  function view(game,record,busy) {
    record=record || {};
    const facts=record.latest_metrics || {},phase=record.stale ? "awaiting_diagnosis" : record.phase || "awaiting_diagnosis";
    const goal=game==="fps" ? "Priority: close top-fragger kill gap → top-frag reward · K/D secondary" : "Harness priority · avoid damage → completed laps ↑ → control-line crossing order";
    const outcome=game==="fps" ? `${number(facts.kills)} K / ${number(facts.deaths)} D · K/D ${number(facts.kd)}` :
      `${facts.track_id || "Track unknown"} · ${facts.outcome_label || (facts.classified===true ? "Classified" : facts.classified===false ? "Unclassified" : "Classification unknown")} · ${number(facts.completed_laps ?? facts.finish_laps)} laps · threshold ${number(facts.classification_required_laps)} (winner ${number(facts.winner_completed_laps)})${facts.final_position!=null ? ` · P${number(facts.final_position)}` : ""}${facts.finished===true && typeof facts.finish_time_s==="number" ? ` · elapsed ${facts.finish_time_s.toFixed(2)}s` : ""}`;
    const racingRule=game==="racing" ? `<p class="awareness-note">Classify at floor(90% × winner laps): 4 winner laps → 3 required. Eligible retirees keep lap-based rank; deadline-running cars are unfinished. Unclassified: zero display points. Dry finishers: two different dry compounds${facts.dry_compound_rule ? ` · ${escape(facts.dry_compound_rule.replaceAll("_"," "))}` : ""}. Rating follows placing.</p>` : "";
    const flagTrial=record.winner_flag_trial;
    const flagTrialView=flagTrial?.status==="waiting_for_scope" ? `<p class="awareness-note">Published trial · waiting for the next wet Highland replay</p>` :
      flagTrial?.status==="observed" && flagTrial.match_id!==record.latest_match_id ? (winnerFlagView(flagTrial.winner_flag) || `<p class="awareness-note">Wet Highland trial · flag timing unavailable</p>`) : "";
    const frag=facts.contribution;
    const fragView=game==="fps" ? `<p class="awareness-note">${frag?.status==="verified" ? `Kill benchmark: ${number(frag.own_kills)} / top ${number(frag.top_kills)} · gap ${number(frag.kill_gap)} · reward ${number(frag.score)}/100${frag.is_top_frag ? " · TOP FRAG (including ties)" : ""}` : "Top-fragger benchmark: waiting for verified full-match kills"}. Fewer deaths alone earn no reward; objectives remain protected.</p>` : "";
    const nav=record.navigation_replay;
    const watch=record.performance_watch;
    let watchView=watch?.target ? `<p class="awareness-note">Monitoring: ${escape(watch.target)} · ${number(watch.current)}/${number(watch.required)}${watch.met ? " · target achieved" : " · watching live results"}</p>` : "";
    if (game==="racing" && watch?.window?.length) {
      const results=watch.window.map(r=>{
        const details=[r.scope?.replace(":", " · "), r.version!=null && `v${r.version}`,
          r.position!=null && `P${r.position}`, r.laps!=null && `${r.laps} ${r.laps===1 ? "lap" : "laps"}`,
          r.damage_retirement && "damage retirement",
          r.match_id===record.research_target_id && r.match_id!==record.latest_match_id && "research target"];
        return `<li>${escape(details.filter(Boolean).join(" · ") || "Placing pending")}</li>`;
      }).join("");
      watchView=`<section class="awareness-spatial"><b>Recent official races · oldest first</b><ol>${results}</ol>
        <p>${number(watch.current)} podiums in the last ${watch.window.length} races · target ${number(watch.required)}${watch.met ? " · target achieved" : ""}</p></section>`;
    }
    const execution=record.driver_execution,qual=execution?.phases?.qualifying;
    const executionView=game==="racing" && execution?.status==="verified_replay" && qual ? `<p class="awareness-note">Driver replay: ${number(execution.calls)} inputs · qualifying command ${number(qual.target_mean)}m/s / observed ${number(qual.actual_speed_mean)}m/s · ${number(qual.following_limited_calls)} following-limit decisions. Command reconstruction, no predicted lap gain.</p>` : "";
    const navView=watchView+executionView+(game==="fps" && nav?.status==="verified_replay" ? (nav.counts ?
      `<p class="awareness-note">Navigation replay: ${number(nav.calls)} inputs · observed backward travel ${number(nav.counts.observed_backwards_seconds)}s · view opposes route ${number(nav.counts.opposed_look_observed_seconds)}s. Retreat can be valid; prolonged unopposed rear-facing transit is under review. Recorded motion, no counterfactual damage or win claim.</p>` :
      `<p class="awareness-note">Navigation replay: ${number(nav.calls)} inputs · ${number(nav.failed_movement_routes)} / ${number(nav.movement_route_calls)} route searches disconnected by the temporary blocked-node mask; graph routes return without that mask. Fixed-input reconstruction; physical escape unproven.</p>`) : "");
    const baseline=record.map_action_baseline;
    const baselineView=game==="racing" && baseline?.status==="ready" ? `<section class="awareness-spatial"><b>Map action reference · estimate</b><details data-aw-detail="map-baseline"><summary>Steering, speed & braking reference · 3 maps</summary>${Object.entries(baseline.tracks || {}).map(([track,item])=>`<p><b>${escape(track)}</b>${Object.entries(item.conditions || {}).map(([condition,value])=>` · ${escape(condition)} ${escape(value.speed_range_mps?.join("–"))}m/s`).join("")}</p><p>Dry braking-reference stations: ${escape((item.conditions?.dry?.braking_reference_samples || []).map(x=>x.s_m+"m").join(", "))}</p>`).join("")}<p>${escape(baseline.limits)}</p></details></section>` : "";
    const rows=(record.priorities || []).slice(0,3);
    const items=rows.map(row => {
      const current=!record.stale && row.rank===record.selected_priority;
      return `<li class="awareness-item${current ? " is-working" : ""}" data-aw-rank="${escape(row.rank)}">
        <header><b>${escape(row.rank)}. ${escape(row.area)}</b><small>${escape(record.stale ? "Previous match" : statuses[row.status] || "Hypothesis")}</small></header>
        <p>${escape(row.hypothesis)}</p>
        <details data-aw-detail="priority-${escape(row.rank)}"><summary>Evidence · ${escape(row.confidence || "uncertain")} confidence (model)${game==="racing" ? " · cause unverified" : ""}</summary>
        ${(row.evidence || []).map(fact=>`<p>${escape(fact)}</p>`).join("") || "<p>No measured fact supplied.</p>"}</details></li>`;
    }).join("");
    const validation=record.validation;
    const verdict=validation?.validation_kind==="selection_hold" ? "incumbent retained by selection policy; hypothesis not falsified" :
      validation?.validation_kind==="metadata_review" ? "hypothesis review recorded; driving improvement unmeasured" :
      validation?.validation_kind==="measurement_unavailable" ? "measurement unavailable; hypothesis untested" :
      validation?.validation_kind==="unmeasured_trial" ? "official calibration trial selected; improvement unmeasured" :
      validation?.accepted_locally ? "experiment selected; match outcome unproven" : "candidate rejected";
    const feedback=validation ? `<p class="awareness-note">Last local verdict: ${verdict}${validation.reasons?.length ? " · "+escape(validation.reasons.join("; ")) : ""}</p>` : "";
    const risk=record.entry_risk;
    const situation=record.match_situation;
    const situationView=game==="fps" && ["joined","public_only"].includes(situation?.status) ?
      `<section class="awareness-spatial"><b>Latest match · round situations</b>
        <p>${number(situation.rounds?.length)} rounds · ${number(situation.counts?.own_smokes_purchased)} smokes bought · ${number(situation.counts?.own_smokes_thrown)} thrown${situation.status==="joined" ? ` · ${number(situation.counts?.full_buy_with_300_spare || 0)} full buys with $300 spare` : " · public replay only"}</p>
        <details data-aw-detail="match-situation"><summary>Contact, combat and plants by round</summary>
        ${(situation.rounds || []).map(row=>{
          const when=t=>Number.isFinite(t) ? `${fixed((t-row.live_tick)/situation.physics_hz,2)}s` : null;
          const hit=row.first_bullet_hit;
          const measures=[`Round ${row.round} · ${row.side} · ${row.won ? "won" : "lost"}`,
            when(row.first_visible_tick) && `first seen ${when(row.first_visible_tick)}`,
            hit && `first hit taken ${when(hit.tick)}${hit.range_m!=null ? ` at ${hit.range_m}m` : ""}${hit.before_attacker_visible ? " before seeing the attacker" : ""}`,
            when(row.first_shot_tick) && `first shot ${when(row.first_shot_tick)}`,
            row.plant && `plant ${row.plant.site || "site unknown"} ${when(row.plant.tick)}`];
          return `<p>${escape(measures.filter(Boolean).join(" · "))}</p>`;
        }).join("")}</details></section>` : "";
    const riskView=game==="fps" && risk?.status==="observed_entry_risk" ? `<section class="awareness-spatial"><b>Entry danger &amp; utility opportunities · historical</b><details data-aw-detail="entry-risk"><summary>${number(risk.areas?.length)} areas · own throws ${escape(JSON.stringify(risk.actual_own_throws || {}))}</summary>${(risk.areas || []).map(r=>`<p>${escape(r.side)} · [${escape(r.center?.map(x=>fixed(x,1)).join(", "))}] · ${number(r.deaths)} deaths / ${number(r.observed_rounds)} observed rounds · ${fixed(r.alive_exposure_seconds,1)}s exposure · ${escape(r.confidence)}</p>`).join("")}<p>Smoke isolates a sightline but blocks our view too. Flash plans must check prime/release, self/team blindness, timing and useful entry progress.</p><p>${escape(risk.limits)}</p></details></section>` : "";
    const zones=record.peek_zones;
    const engine=record.engine_navigation;
    const sound=record.sound_delivery;
    const renderWhole=typeof module!=="undefined" && module.exports ? require("./ml-results.js").wholeMapHtml : root.PitWallMl?.wholeMapHtml;
    const wholeView=game==="fps" && renderWhole ? renderWhole(record.whole_map_navigation,"Whole-map navigation · current agent")+
      (record.selected_whole_map_navigation ? renderWhole(record.selected_whole_map_navigation,"Whole-map navigation · selected draft") : "") : "";
    const soundView=game==="fps" && sound?.status==="measured" ? `<section class="awareness-spatial"><b>Sound delivery · recorded-emitter audit</b>
      <p>${number(sound.counts?.exact_decisions)}/${number(sound.counts?.matched_decisions)} exact decisions · ${number(sound.counts?.exact_nonempty_decisions)}/${number(sound.counts?.decisions_with_sounds)} with sounds</p>
      <details data-aw-detail="sound-delivery"><summary>Footsteps &amp; listener rules</summary><p>Center deadband ${fixed(sound.rules?.center_sine_threshold,2)} · near &lt;${number(sound.rules?.near_m)}m · mid &lt;${number(sound.rules?.mid_m)}m · distance from feet</p>
      <p>${escape(sound.limits)}</p></details></section>` : "";
    const alignment=engine?.calibration?.alignment;
    const nativeRoutes=engine?.navigation;
    const engineView=game==="fps" && engine?.status==="ready" ? `<section class="awareness-spatial"><b>3D engine navigation · local diagnostic</b>
      <p>${escape(engine.map_id)} · ${engine.geometry_kind==="public_analytic_boxes" ? `${number(engine.box_count)} public collision boxes · facade trim unmodelled` : `${number(engine.triangles)} verified collision triangles`} · 60 Hz physics</p>
      <details data-aw-detail="engine-navigation"><summary>${alignment ? `${number(alignment.within_1cm)}/${number(alignment.samples)} recorded blocks within 1 cm` : "Movement alignment pending"}${nativeRoutes ? ` · ${number(nativeRoutes.arrived)}/${number(nativeRoutes.case_count)} eventual destinations reached` : ""}</summary>
      ${(nativeRoutes?.cases || []).map(c=>`<p>${escape(c.id)} · ${c.arrived ? "arrived" : "timeout"} · ${fixed(c.steps*.05,1)}s · ${number(c.jump_requests)} jumps · ${number(c.stationary_motion_decisions)} stalled movement decisions</p>`).join("")}
      <p>${escape(engine.limits)}</p></details></section>` : "";
    const zoneView=game==="fps" && zones?.status==="public_geometry" ? `<section class="awareness-spatial"><b>Potential peek regions · all maps</b>
      <p>${(zones.maps || []).map(m=>`${escape(m.map_id)} · ${number(m.regions)}`).join(" · ")}</p>
      <p><a href="/api/fps-peek-zones.json" download>Download every map region</a></p>
      <details data-aw-detail="peek-zones"><summary>Recorded camera areas · ${escape(zones.map_id)}</summary>
        ${(zones.camera_samples || []).map(s=>`<p>Round ${number(s.round)} · step ${number(s.step)} · ${number(s.region_count)} projected regions</p>
          ${(s.regions || []).map(r=>`<p>#${number(r.id)} · XY [${escape(r.bounds_xy?.join(", "))}] · body Z [${escape(r.body_z_range?.join(", "))}] · yaw offset ${fixed(r.camera_yaw_offset_deg,1)}° · elevation ${fixed(r.camera_pitch_offset_deg,1)}°</p>`).join("")}`).join("")}
        <p>${escape(zones.limits)}</p></details></section>` : "";
    return `<div class="awareness-head"><b>Awareness</b><span>${escape(phases[phase] || phase)}</span></div>
      <p class="awareness-goal">${escape(goal)}</p><p class="awareness-metrics">${escape(outcome)}</p>
      ${game==="racing" ? winnerFlagView(facts.winner_flag) : ""}
      ${game==="racing" ? flagTrialView : ""}
      ${racingRule}
      ${fragView}
      ${navView}
      ${situationView}
      ${riskView}
      ${zoneView}
      ${engineView}
      ${wholeView}
      ${soundView}
      ${baselineView}
      ${mapView(game,record.spatial)}
      ${busy?.label ? `<p class="awareness-note">Model call: ${escape(busy.label)}</p>` : ""}
      ${record.stale ? `<p class="awareness-note">${game==="racing" ? "Research target changed." : "Latest replay shown above."} Previous hypotheses await reassessment.</p>` : ""}
      ${items ? `<ol class="awareness-list">${items}</ol>` : '<p class="awareness-note">No ranked model diagnosis yet. The next planning call will populate this list.</p>'}
      ${record.current_change && !record.stale ? `<p class="awareness-note">Current test${record.function ? " · "+escape(record.function) : ""}: ${escape(record.current_change)}</p>` : ""}
      ${record.uncertainty ? `<p class="awareness-note">Uncertainty: ${escape(record.uncertainty)}</p>` : ""}
      ${feedback}<p class="awareness-note">Hypotheses, not verified causes · Shared with model${record.source_match_id ? " · source "+escape(record.source_match_id.slice(0,8)) : ""}</p>`;
  }
  const api={view,mapView};
  if(typeof module!=="undefined" && module.exports)module.exports=api;
  else root.PitWallAwareness=api;
})(typeof window!=="undefined" ? window : globalThis);
