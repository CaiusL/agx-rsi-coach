/* PIT WALL — live model reasoning + direct chat lane.
   Reads the coach's real trace file; never writes coach state. */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const nf = new Intl.NumberFormat("en-US");
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  const retainedVersion = (draft) => draft?.platform_number ? `AGX v${draft.platform_number}${draft.series_version ? ` (counted v${draft.series_version})` : ""}`
    : draft?.series_version ? `v${draft.series_version}` : draft?.revision ? `build ${draft.revision}` : "draft";

  const clockTime = (epoch) => epoch
    ? new Date(epoch * 1000).toLocaleTimeString("en-GB", { hour12: false })
    : "--:--:--";
  const zulu = (iso) => iso ? String(iso).replace("T", " ").slice(11, 16) + "Z" : "—";
  const localFromZ = (iso) => {
    if (!iso) return "—";
    const d = new Date(iso);
    return isNaN(d) ? "—" : d.toLocaleString("en-GB", { month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false });
  };
  const dur = (s) => s == null ? "—" : s < 60 ? `${s.toFixed(s < 10 ? 1 : 0)}s` : `${Math.floor(s / 60)}m${String(Math.round(s % 60)).padStart(2, "0")}s`;
  const mmss = (ms) => {
    const t = Math.max(0, Math.round(ms / 1000));
    const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), s = t % 60;
    return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  };

  /* ── safe inline formatting: escape first, then decorate ── */
  function fmt(text) {
    let out = esc(text);
    out = out.replace(/```([a-zA-Z0-9_+-]*)\n?([\s\S]*?)```/g, (_, lang, body) =>
      `<pre class="inline-code"${lang ? ` data-lang="${esc(lang)}"` : ""}>${body.replace(/\n$/, "")}</pre>`);
    out = out.replace(/`([^`\n]+)`/g, "<code>$1</code>");
    out = out.replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>");
    return out;
  }

  /* ── event sound: quiet, tied only to things you can see happen ── */
  const Sound = {
    on: localStorage.getItem("pitwall.sound") !== "off",
    ctx: null,
    init() {
      if (this.ctx || !this.on) return;
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      try { this.ctx = new AC(); } catch { this.ctx = null; }
    },
    play(kind) {
      if (!this.on) return;
      this.init();
      const ctx = this.ctx;
      if (!ctx) return;
      if (ctx.state === "suspended") ctx.resume().catch(() => {});
      const recipes = {
        tick:  [[880, 0.05, 0.035]],
        think: [[523.25, 0.09, 0.04], [783.99, 0.11, 0.032]],
        done:  [[659.25, 0.07, 0.035], [987.77, 0.1, 0.03]],
        decision: [[523.25, 0.08, 0.04], [659.25, 0.08, 0.036], [880, 0.16, 0.032]],
        error: [[155.56, 0.18, 0.05]],
      };
      const notes = recipes[kind] || recipes.tick;
      let t = ctx.currentTime;
      for (const [freq, len, gain] of notes) {
        const osc = ctx.createOscillator(), amp = ctx.createGain();
        osc.type = kind === "error" ? "sawtooth" : "sine";
        osc.frequency.setValueAtTime(freq, t);
        amp.gain.setValueAtTime(0, t);
        amp.gain.linearRampToValueAtTime(gain, t + 0.012);
        amp.gain.exponentialRampToValueAtTime(0.0001, t + len);
        osc.connect(amp).connect(ctx.destination);
        osc.start(t); osc.stop(t + len + 0.02);
        t += len * 0.72;
      }
    },
  };

  /* ── toasts ── */
  function toast(message, kind = "info", action) {
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.innerHTML = `<i></i><span>${esc(message)}</span>`;
    if (action) {
      const btn = document.createElement("button");
      btn.type = "button"; btn.textContent = action.label;
      btn.addEventListener("click", () => { action.fn(); dismiss(); });
      el.appendChild(btn);
    }
    $("toasts").appendChild(el);
    const dismiss = () => {
      el.classList.add("out");
      setTimeout(() => el.remove(), 220);
    };
    setTimeout(dismiss, action ? 8000 : 4200);
    return dismiss;
  }

  /* ── settings ── */
  const DEFAULTS = {
    model: "", temperature: 0.7, top_p: 0.95, top_k: 40, max_tokens: 4096,
    think: true, stream: true,
    system: "You are the reasoning model behind an autonomous competition coach. Answer from the attached evidence. Name the numbers you compared. If the evidence does not settle a question, say so.",
    ctx: { state: true, rounds: false, decisions: true, events: false },
  };
  let settings = load();
  function load() {
    try {
      const raw = JSON.parse(localStorage.getItem("pitwall.settings") || "{}");
      return { ...DEFAULTS, ...raw, ctx: { ...DEFAULTS.ctx, ...(raw.ctx || {}) } };
    } catch { return { ...DEFAULTS, ctx: { ...DEFAULTS.ctx } }; }
  }
  const save = () => { try { localStorage.setItem("pitwall.settings", JSON.stringify(settings)); } catch {} };

  /* ── app state ── */
  const state = {
    board: null, items: [], sigs: new Map(), open: new Set(),
    filter: "all", query: "", follow: true, pending: 0,
    chat: [], sending: false, abort: null, context: null, ctxChars: 0,
    seen: new Set(), failures: 0, models: [], primed: false, lastManual: {},
  };
  try {
    const saved = JSON.parse(localStorage.getItem("pitwall.chat") || "[]");
    if (Array.isArray(saved)) state.chat = saved.slice(-40);
  } catch {}
  const saveChat = () => { try { localStorage.setItem("pitwall.chat", JSON.stringify(state.chat.slice(-40))); } catch {} };

  /* ── fetch with connection state ── */
  async function api(path, opts) {
    const res = await fetch(path, { cache: "no-store", ...opts });
    if (res.status === 401) { window.location.replace("/"); throw new Error("session expired"); }
    if (!res.ok) throw new Error(`${path} → HTTP ${res.status}`);
    return res;
  }
  function connection(ok, label) {
    const el = $("conn");
    el.className = "conn " + (ok ? "live" : "down");
    el.querySelector("span").textContent = label;
  }

  /* ── board ── */
  async function pollBoard() {
    try {
      const data = await (await api("/api/board")).json();
      state.board = data; state.failures = 0;
      connection(true, "live");
      renderBoard(data);
    } catch (err) {
      state.failures++;
      connection(false, "offline");
      if (state.failures === 1) toast("Console lost the coach server. Retrying.", "bad");
    }
  }

  function renderBoard(b) {
    renderProvider(b.model_provider);
    renderUploadControl(b.upload_control);
    renderMonitor("fps", "FPS", b.fps_monitor);
    renderMonitor("racing", "Racing", b.racing_monitor);
    $("statClock").querySelector("b").textContent = b.clock || clockTime(b.at);
    const srv = $("statServer");
    srv.className = "stat " + (b.omlx?.ok ? "ok" : "bad");
    srv.querySelector("b").textContent = b.omlx?.ok ? `${b.omlx?.provider || "model"} up` : "model unavailable";
    srv.title = b.omlx?.url || "";
    $("statModel").querySelector("b").textContent = b.omlx?.default || "—";
    const coach = $("statCoach");
    coach.className = "stat " + (b.coach_pid ? "ok" : "bad");
    coach.querySelector("b").textContent = b.coach_pid ? `pid ${b.coach_pid}` : "stopped";

    if (b.omlx?.models?.length && b.omlx.models.join() !== state.models.join()) {
      state.models = b.omlx.models;
      const sel = $("modelSel");
      sel.innerHTML = state.models.map((m) => `<option value="${esc(m)}">${esc(m)}</option>`).join("");
      if (!settings.model || !state.models.includes(settings.model)) settings.model = b.omlx.default || state.models[0];
      sel.value = settings.model;
      save();
    }
    renderRound(b.rounds || {});
    if (window.PitWallSubmissionFiles) {
      const submission=window.PitWallSubmissionFiles.view(b.games || {}),body=$("submissionFiles");
      $("submissionStatus").textContent=submission.badge;
      if (body.innerHTML!==submission.html) {
        const opened=new Set([...body.querySelectorAll("details[open]")].map(el=>el.dataset.submissionDetail));
        body.innerHTML=submission.html;
        body.querySelectorAll("details").forEach(el=>{el.open=opened.has(el.dataset.submissionDetail);});
      }
    }
    if (window.PitWallQueue) {
      const queue = window.PitWallQueue.view(b.improvement_queue);
      $("queueStatus").textContent = queue.status;
      $("improvementQueue").innerHTML = queue.html;
    }
    for (const game of ["racing", "fps"]) renderGame(game, b.games?.[game] || {}, b.rounds?.[game] || {},
      b.improvement_queue?.items?.find(row => row.game === game));
    renderSuggestions();
  }

  function renderUploadControl(control) {
    if (!control) return;
    const button = $("uploadPauseBtn"), badge = $("uploadControlBadge");
    const select = $("uploadAccount"), apply = $("uploadAccountApply");
    const selected = select.dataset.editing === "true" ? select.value : control.account;
    const options = (control.accounts || []).map(row => `<option value="${esc(row.id)}"${row.configured ? "" : ' disabled=""'}>${esc(row.label)}${row.configured ? "" : " · not configured"}</option>`).join("");
    if (select.innerHTML !== options) select.innerHTML = options;
    if (select.value !== (selected || control.account)) select.value = selected || control.account;
    select.disabled = (!control.monitoring_only && !control.runtime_ready) || !!control.error;
    apply.disabled = select.disabled || select.value === control.account;
    button.disabled = control.monitoring_only || !control.runtime_ready || !!control.error;
    button.setAttribute("aria-pressed", String(!!(control.monitoring_only || control.paused)));
    button.textContent = control.monitoring_only ? "Publication paused" : control.paused ? "Resume uploads" : "Pause all uploads";
    const localGames = [["fps", "FPS"], ["racing", "Racing"]]
      .filter(([game]) => control.monitoring_only && state.board?.local_rsi?.[game]?.enabled)
      .map(([, name]) => name);
    badge.textContent = localGames.length ? "Local RSI" : control.monitoring_only ? "Monitoring only" : !control.runtime_ready ? "Restart needed" : control.paused ? "Paused" : "Enabled";
    badge.className = "tag " + (!control.runtime_ready || control.paused ? "warn" : "ok");
    $("uploadControlMessage").textContent = control.monitoring_only
      ? "The operator monitoring hold keeps publication paused. You can save an account for future uploads."
      : !control.runtime_ready
      ? "Restart the coach to activate upload controls."
      : control.error || (control.paused
        ? "Uploads are paused for both games. Simulation and improvement can continue."
        : "Uploads can run when a session is ready. Pausing also blocks manual and test uploads.");
  }

  function renderMonitor(game, label, control) {
    if (!control) return;
    const select = $(game + "MonitorAccount"), apply = $(game + "MonitorApply");
    const requested = control.pending?.account || control.account;
    const selected = select.dataset.editing === "true" ? select.value : requested;
    const options = (control.accounts || []).map(row => `<option value="${esc(row.id)}"${row.configured ? "" : " disabled"}>${esc(row.label)}</option>`).join("");
    if (select.dataset.options !== options) {
      select.innerHTML = options;
      select.dataset.options = options;
    }
    select.value = selected || requested;
    select.disabled = false;
    apply.disabled = !select.value || select.value === requested;
    const latest = control.latest ? `Latest admitted ${label} upload v${control.latest.number} · ${control.latest.played_count ?? 0} verified matches` : null;
    const baseline = control.baseline && control.baseline.version_id !== control.latest?.version_id
      ? `Monitored ${label} baseline v${control.baseline.number}` : null;
    const played = control.played ? `Last verified replay ${control.played.version_id.slice(0, 8)}` : null;
    const pending = control.accounts?.find(row => row.id === control.pending?.account);
    $(game + "MonitorMessage").textContent = pending
      ? `Switch to ${pending.label} queued. The current coach cycle finishes first.`
      : [latest, baseline, played, control.reason, ...(control.destination_releases || []).map(release =>
        `${release.label} activation ${release.version_id.slice(0, 8)} · ${release.played_count} verified matches`)]
        .filter(Boolean).join(" · ") || `Waiting for the coach to read ${label} versions.`;
  }

  function renderProvider(provider) {
    if (!provider) return;
    const select = $("providerModel"), selected = select.value;
    select.innerHTML = (provider.options || []).map(row => `<option value="${esc(row.slot)}" ${row.configured ? "" : "disabled"}>${esc(row.model)}${row.configured ? "" : " · not configured"}</option>`).join("");
    if ([...select.options].some(row => row.value === selected && !row.disabled)) select.value = selected;
    $("providerBadge").textContent = provider.active?.profile === "qwen" ? "API" : provider.active?.profile === "omlx" ? "Local" : provider.active?.profile || "—";
    $("providerActive").textContent = `Active: ${provider.active?.model || "—"}`;
    $("useQwen").disabled = !provider.options?.some(row => row.slot === select.value && row.configured);
    $("providerStatus").textContent = provider.pending ? `Switch queued: ${provider.pending.profile}${provider.pending.profile === "qwen" ? ` · model ${provider.pending.model_slot}` : ""}. The current cycle finishes first.` : provider.error || (provider.runtime?.status === "error" ? provider.runtime.error : "Applies to both games between completed cycles. Keys stay on the server.");
  }

  async function switchProvider(profile) {
    try {
      const response = await api("/api/model-provider", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({profile, model_slot:$("providerModel").value || "1"})});
      const data = await response.json();
      if (!data.ok) throw Error(data.error || "Provider switch failed");
      toast("Provider switch queued for the next cycle.", "ok");
      await pollBoard();
    } catch (error) { toast(error.message, "bad"); }
  }

  function renderRound(rounds) {
    const pick = rounds.racing?.next_start ? rounds.racing : rounds.fps?.next_start ? rounds.fps : null;
    const tag = $("roundTag");
    if (!pick) { tag.textContent = "no data"; tag.className = "tag"; return; }
    const start = new Date(pick.next_start).getTime();
    const interval = (pick.interval || 7200) * 1000;
    const now = Date.now();
    const remaining = start - now;
    const progress = clamp(1 - remaining / interval, 0, 1);

    $("countdown").textContent = remaining > 0 ? mmss(remaining) : "live";
    $("countdownLabel").textContent = remaining > 0 ? "to next round" : "round open";
    const fill = $("dialFill");
    fill.style.strokeDashoffset = String(327 * (1 - progress));
    $("nextStart").textContent = `${zulu(pick.next_start)} · ${localFromZ(pick.next_start)}`;

    const errs = Object.entries(rounds).filter(([, r]) => r && r.scheduling_error);
    const states = Object.values(rounds).map((r) => r?.round_state).filter(Boolean);
    if (errs.length) {
      tag.textContent = errs[0][1].scheduling_error; tag.className = "tag bad";
      $("schedErr").textContent = errs.map(([k, r]) => `${k}: ${r.scheduling_error}`).join(" · ");
      $("schedErr").className = "bad";
    } else {
      const st = states[0] || "unknown";
      tag.textContent = st; tag.className = "tag " + (st === "running" ? "busy" : st === "completed" ? "ok" : st === "failed" ? "bad" : "");
      $("schedErr").textContent = states.length ? [...new Set(states)].join(" · ") : "—";
      $("schedErr").className = states.includes("failed") ? "bad" : "ok";
    }
  }

  function gameSummaryHtml(game, published, latest, identities) {
    const fields = Object.entries(published?.fields || {}).map(([k, v]) =>
      `${esc(k)} <b>${esc(typeof v === "object" ? JSON.stringify(v) : v)}</b>`).join(" · ");
    const stamp = row => row ? `<span title="${esc(row.bundle_sha256)}">${esc(row.version_id?.slice(0, 8) || row.draft_id?.slice(0, 8))}${row.bundle_sha256 ? ` · ${esc(row.bundle_sha256.slice(0, 12))}` : ""}</span>` : "Unavailable";
    const activated = identities?.latest_activated;
    const protectedRuntime = identities?.protected_runtime;
    const selected = identities?.selected_research_candidate;
    let html = activated ? `<div class="summary-heading">Latest activated FPS version</div>
      <div class="published-name">${activated.trial ? `Trial ${esc(activated.trial)} · ` : ""}${esc(activated.name || "Activation confirmed")}</div>
      <div class="summary-detail">${stamp(activated)}</div>` : published ? `<div class="summary-heading">Published agent${published.series_version ? ` · v${esc(published.series_version)}` : ""}</div>
      <div class="published-name">${esc(published.name)}</div>
      <div class="summary-detail">From ${esc(localFromZ(published.active_from))}</div>
      ${fields ? `<details class="published-settings"><summary>Settings</summary><div class="summary-detail">${fields}</div></details>` : ""}` : "";
    if (identities) {
      html += `<div class="summary-detail">Protected runtime · ${stamp(protectedRuntime)}${protectedRuntime?.schema ? ` · Schema ${esc(protectedRuntime.schema)}` : ""}</div>`;
      if (selected) html += `<div class="summary-detail">Selected research candidate · ${esc(selected.name || "Draft")} · ${stamp(selected)}</div>`;
    }
    if (latest) {
      const result = [];
      if (latest.status === "failed") result.push("Match failed");
      else if (game === "racing" && latest.outcome_label) result.push(latest.outcome_label);
      else if (game === "racing" && latest.finished === false) result.push("No finish event · classification unknown");
      else if (game === "racing" && latest.finish_position != null) result.push(`P${latest.finish_position}`);
      else if (latest.rank != null) result.push(`P${latest.rank + 1}`);
      if (latest.rounds?.length) result.push(latest.rounds.join("–"));
      if (latest.kda) {
        const kda = latest.kda;
        result.push(`K/D/A ${kda.kills ?? "?"}/${kda.deaths ?? "?"}/${kda.assists ?? "?"}`);
        if (kda.kd_ratio != null) result.push(`K/D ${Number(kda.kd_ratio).toFixed(2)}`);
      }
      const played = identities?.latest_played;
      html += `<div class="summary-heading latest-match">Latest match · ${esc(localFromZ(latest.last_at))}</div>
        ${played ? `<div class="summary-detail">Played package · ${played.version_id ? stamp(played) : "Awaiting verified own-seat export"}</div>` : ""}
        ${latest.name ? `<div class="summary-detail">${esc(latest.name)}</div>` : ""}
        <div class="match-result">${esc(result.join(" · "))}</div>`;
    }
    return html;
  }

  function renderRacingResearch(game, queue) {
    const panel = $("racingResearch");
    if (!panel) return;
    const research = game.racing_research;
    const contextReason = ["blocked_prompt_budget", "blocked_context", "retrying_context", "inference_blocked"].includes(queue?.state) ? queue.reason : null;
    panel.hidden = !research && !contextReason;
    panel.textContent = "";
    if (!research && !contextReason) return;
    const hash = value => value?.slice(0, 12) || "unavailable";
    const verdict = value => (value || "unknown").replaceAll("_", " ");
    const line = (text, tag = "p", parent = panel) => {
      const node = document.createElement(tag);
      node.textContent = text;
      parent.append(node);
      return node;
    };
    line("Racing research", "h4");
    if (contextReason) line(contextReason);
    if (!research) return;
    if (research.champion?.id) line(`Champion ${research.champion.name} · ${hash(research.champion.bundle_sha256)} · ${verdict(research.champion.verdict)}`);
    if (research.active?.id) line(`Active ${research.active.name} · ${hash(research.active.bundle_sha256)}`);
    if (research.selected?.id) line(`Selected ${research.selected.name} · ${verdict(research.selected.stage)}`);
    const result = research.latest_official;
    if (result?.match_id) {
      const rank = result.position == null ? "" : `P${result.position} · `;
      const gap = result.winner_normalized_deficit == null ? "" : ` · ${(100 * result.winner_normalized_deficit).toFixed(1)}% behind winner`;
      line(`Official · ${result.track || "unknown circuit"} · ${result.weather || "unknown weather"} · ${rank}${result.completed_laps ?? "unknown"} laps${gap}`);
      line(`Played ZIP ${hash(research.played?.bundle_sha256)}`);
    }
    const plan = research.plan;
    if (plan?.objective) {
      line(plan.objective, "h5");
      if (plan.hypothesis) line(plan.hypothesis);
      for (const evidence of plan.evidence || []) line(evidence);
    }
    if (research.waiting_reason) line(research.waiting_reason);
    if (research.last_opportunity?.reason) line(research.last_opportunity.reason);
    if (research.rollback_review) line(`Rollback review · ${research.rollback_review.blocker || research.rollback_review.reason}`);
    const latest = research.last_evaluation;
    if (latest?.functional) line(`Mandatory gates ${latest.functional.ok ? "passed" : "failed"} · ${latest.functional.check_count ?? 0} checks`);
    if (latest?.performance) {
      const performance = latest.performance;
      line(`Simulation ${verdict(performance.status)} · ${performance.cases?.length || 0} scenarios`);
      const issues = performance.cases?.filter(row => row.warnings?.length) || [];
      for (const row of issues) line(`${row.track} ${row.weather} · ${row.warnings.join(", ")} · confidence ${verdict(row.confidence?.status)}`);
      for (const failure of performance.failures || []) line(`${failure.track} ${failure.weather} · evaluation incomplete`);
      if (performance.traffic) line(`Traffic evidence ${verdict(performance.traffic.status)}`);
    }
    if (research.historical_discrepancy) {
      const row = research.historical_discrepancy;
      line(`${row.case} evaluator mismatch · official ${row.official_laps} laps · simulated ${row.simulated_laps}`);
    }
    if (research.experiments?.length) {
      const history = document.createElement("details");
      panel.append(history);
      line("Experiment history", "summary", history);
      for (const row of [...research.experiments].reverse()) {
        line(`${row.scope?.track || "All circuits"} · ${row.scope?.weather || "All weather"} · ${verdict(row.verdict)} · ${hash(row.parent_sha256)} → ${hash(row.bundle_sha256)}`, "p", history);
        if (row.lesson) line(row.lesson, "p", history);
        if (row.evaluator_disagreement) line(row.evaluator_disagreement, "p", history);
      }
    }
    if (research.official_trend?.length > 1) {
      const trend = document.createElement("details");
      panel.append(trend);
      line("Recent official results", "summary", trend);
      for (const row of [...research.official_trend].reverse()) {
        const gap = row.winner_normalized_deficit == null ? "" : ` · ${(100 * row.winner_normalized_deficit).toFixed(1)}% behind winner`;
        line(`${row.track || "Unknown circuit"} · ${row.weather || "unknown weather"} · ${row.position == null ? "position unavailable" : "P" + row.position} · ${row.completed_laps ?? "unknown"} laps${gap}`, "p", trend);
      }
    }
    if (research.pending_official?.length) line(`${research.pending_official.length} awaiting official evaluation`);
    if (research.rollback) line(`Rollback ${research.rollback.published_at ? "published" : "staged"} · ${hash(research.rollback.bundle_sha256)}`);
    if (research.effectiveness) {
      const { research: productivity, validation, exploration, competition } = research.effectiveness;
      const metrics = document.createElement("details");
      panel.append(metrics);
      line("Research effectiveness", "summary", metrics);
      line(`${productivity.generated}/${productivity.recorded_attempts} attempts produced an artifact · ${productivity.distinct_hypotheses} distinct hypotheses · ${productivity.repeated_hypotheses} repeated`, "p", metrics);
      line(`${productivity.plans_completed} plans completed · ${productivity.plans_exhausted} exhausted · ${productivity.diagnosis_calls} diagnosis calls · ${productivity.implementation_calls} recorded implementation calls`, "p", metrics);
      const functionalRejections = validation.rejections.functional || 0;
      line(`${functionalRejections}/${validation.functional_reports} rejected by functional checks · ${validation.simulator_functional_rejections} invalid actions detected in simulation · ${validation.calibrated_mismatches}/${validation.cases} simulation cases had evaluator mismatches`, "p", metrics);
      if (validation.performance_seconds.samples) line(`Median simulation time ${validation.performance_seconds.median.toFixed(1)}s across ${validation.performance_seconds.samples} evaluations`, "p", metrics);
      line(`${exploration.eligible_windows} eligible windows · ${exploration.challengers_submitted} challengers submitted · ${exploration.evaluated_challengers} evaluated · ${exploration.promotions} promotions · ${exploration.rollbacks} rollbacks`, "p", metrics);
      for (const [outcome, count] of Object.entries(exploration.window_outcomes)) line(`${verdict(outcome)} · ${count}`, "p", metrics);
      if (exploration.promotions && exploration.confirmed_challenger_uploads) {
        line(`${exploration.confirmed_challenger_uploads} confirmed challenger uploads across ${exploration.promotions} tracked promotions`, "p", metrics);
      }
      if (exploration.promotion_seconds?.samples) {
        const hours = (exploration.promotion_seconds.median / 3600).toFixed(1);
        line(`Median time to promotion ${hours}h across ${exploration.promotion_seconds.samples} recorded promotions`, "p", metrics);
      }
      line(`${competition.attributed_races}/${competition.official_races} official races attributed`, "p", metrics);
      for (const [condition, stats] of Object.entries(competition.by_condition)) {
        const gap = stats.winner_deficit.samples ? ` · median winner deficit ${(100 * stats.winner_deficit.median).toFixed(1)}% across ${stats.winner_deficit.samples}` : "";
        const qualifying = stats.qualifying_deficit.samples ? ` · median qualifying deficit ${(100 * stats.qualifying_deficit.median).toFixed(1)}% across ${stats.qualifying_deficit.samples}` : "";
        const incidents = stats.incidents.samples ? ` · median ${stats.incidents.median} incidents across ${stats.incidents.samples}` : "";
        line(`${condition} · ${stats.completed}/${stats.completion_observed} observed completions${gap}${qualifying}${incidents}`, "p", metrics);
      }
    }
    if (research.promotion_history?.some(row => row.experiment_id)) {
      const lineage = document.createElement("details");
      panel.append(lineage);
      line("Promotion and rollback history", "summary", lineage);
      for (const row of [...research.promotion_history].reverse()) {
        if (row.experiment_id) line(`Promoted ${hash(row.bundle_sha256)} from ${hash(row.parent_sha256)}`, "p", lineage);
      }
      for (const row of [...(research.rollback_history || [])].reverse()) line(`Rollback ${hash(row.bundle_sha256)} · ${row.published_at ? "published" : "staged"}`, "p", lineage);
    }
    const quota = research.uploads_remaining;
    const remaining = game.session?.matches_until_upload;
    const when = game.submission?.upload_at;
    if (quota !== undefined || remaining != null || when) {
      const timing = [quota === null ? "No local daily upload cap" : quota === undefined ? "" : `${quota} local UTC uploads remaining`,
        remaining ? `${remaining} completed games to eligibility` : "",
        when ? `Scheduled upload ${localFromZ(when)}` : ""].filter(Boolean);
      if (timing.length) line(timing.join(" · "));
    }
  }

  function renderGame(game, g, round, queue) {
    const monitoring = !!state.board?.monitoring_only;
    const gameLabel = game === "fps" ? "FPS" : "Racing";
    const localJob = state.board?.local_rsi?.[game];
    const localRsi = monitoring && localJob?.enabled;
    const localBusy = !!localJob?.active;
    const localLabels = { queued: "Local RSI queued…", running: "Local RSI running…",
      waiting_evidence: "Waiting for new evidence", waiting_round: "Waiting for reserved round",
      authorship_exhausted: "Authorship allowance spent", research_budget_exhausted: "Research allowance spent",
      waiting_no_change: "No change justified", context_blocked: "Source context blocked", retrying: "Waiting to retry oMLX", stopping: "Stopping local RSI…", stopped: "Local RSI stopped",
      interrupted: "Local RSI interrupted", error: "Local RSI failed" };
    const tag = $(game + "State");
    if (g.busy) { tag.textContent = "reasoning"; tag.className = "tag busy"; tag.title = g.busy.text; }
    else if (round?.round_state === "running") { tag.textContent = "match live"; tag.className = "tag ok"; }
    else { tag.textContent = g.session?.enabled ? g.session.status === "uploaded" ? "waiting for result" : "session active" : "idle"; tag.className = "tag"; }
    const streakInfo = g.loss_streak_info;
    $(game + "Streak").textContent = g.counted_series ? String(g.counted_series.loss_streak) : `${g.loss_streak ?? "—"}${streakInfo && !streakInfo.exact && g.loss_streak ? "+" : ""}`;
    $(game + "Streak").title = g.counted_series ? `Counted-series losses only · starts ${new Date(g.counted_series.starts_at).toLocaleString()} · ${g.counted_series.matches} matches; trial history retained separately.` : streakInfo ? `Consecutive completed AGX match losses; ${streakInfo.counted_matches} distinct matches recorded.${streakInfo.exact ? "" : " Earlier history is incomplete; this is a lower bound."}` : "Consecutive match losses";
    const summary = $(game + "Summary");
    const settingsOpen = summary.querySelector("details")?.open;
    summary.innerHTML = gameSummaryHtml(game, g.published, g.latest_match, g.runtime_identities);
    if (summary.querySelector("details")) summary.querySelector("details").open = !!settingsOpen;
    const awarenessPanel = $(game + "Awareness");
    if (awarenessPanel && window.PitWallAwareness) {
      const expanded = new Set([...awarenessPanel.querySelectorAll("details[open][data-aw-detail]")].map(d => d.dataset.awDetail));
      awarenessPanel.innerHTML = window.PitWallAwareness.view(game, g.awareness, g.busy);
      awarenessPanel.querySelectorAll("details[data-aw-detail]").forEach(detail => {
        if (expanded.has(detail.dataset.awDetail)) detail.open = true;
      });
    }
    const impBtn = document.querySelector(`[data-improve="${game}"]`);
    const session = g.session;
    const directRound = g.round_authority?.author === "codex" && Date.now() < new Date(g.round_authority.round_at).getTime();
    if (impBtn) {
      impBtn.disabled = monitoring || directRound || !!session?.enabled || !!g.manual_pending || !!g.manual_running || !!g.busy;
      impBtn.title = "";
      const sessionLabels = { retrying_context: "Source context retry scheduled", blocked_context: "Source context blocked", blocked_prompt_budget: "Prompt budget blocked",
        stalled: "Paused · no progress", uploaded: "Waiting for result", ready: "Ready for release", retrying_data: "Retrying data", missed_window: "Waiting for next round", cadence_skipped: "Waiting for result", waiting_upload_cadence: "Waiting for completed matches", waiting_evidence: "Awaiting evidence", waiting_no_change: "No change justified", manual_review_required: "Manual review required", duplicate_hypothesis: "Duplicate hypothesis", hypothesis_rejected: "Hypothesis rejected", research_retained: "Local trial retained", research_budget_exhausted: "Research allowance spent", monitoring_only: "Research paused", inference_blocked: "Model inference blocked", match_failed_review: "Match needs review", release_preflight: "Checking release", retrying_preflight: "Retrying release checks", confirmation_required: "Check AGX confirmation" };
      impBtn.textContent = session?.enabled ? sessionLabels[session.status] || "Session running" : g.manual_pending ? "Queued…" : (g.manual_running || g.busy) ? "Working…" : "Run sim + improve";
      if (session?.enabled && session.continuous_work) {
        const researchLabels = { running: "Research running", scheduled: "Research retry scheduled", retrying_context: "Source context retry scheduled",
          blocked_prompt_budget: "Prompt budget blocked", blocked_context: "Source context blocked", manual_review_required: "Runtime review required",
          waiting_no_change: "No change justified", research_budget_exhausted: "Research allowance spent", inference_blocked: "Model inference blocked",
          research_retained: "Local trial retained", duplicate_hypothesis: "Duplicate hypothesis", hypothesis_rejected: "Hypothesis rejected",
          waiting_evidence: "Awaiting evidence", waiting_result: "Awaiting result", offline: "Coach offline" };
        impBtn.textContent = queue?.state === "running" && queue.research_stage === "mac_validation"
          ? "Mac sim running" : researchLabels[queue?.state] || "Research enabled";
        impBtn.title = queue?.reason || "";
      }
      if (directRound) impBtn.textContent = "Codex-only round";
      if (monitoring) {
        const canReplan = game === "racing" && localBusy && localJob?.status === "authorship_exhausted"
          && localJob?.can_replan && !localJob?.replan_pending;
        impBtn.disabled = !localRsi || directRound || (localBusy && !canReplan);
        impBtn.textContent = localJob?.replan_pending ? "Local replan queued…" : canReplan ? "Replan local Racing"
          : localBusy ? localLabels[localJob.status] || "Local RSI active"
          : !localRsi ? "Research suspended" : directRound ? "Codex-only round" : `Start local ${gameLabel} RSI`;
      }
    }
    const stopBtn = document.querySelector(`[data-stop-session="${game}"]`);
    if (stopBtn) {
      stopBtn.hidden = !localBusy && (monitoring || !session?.enabled);
      stopBtn.disabled = localBusy ? localJob.status === "stopping" : !!g.manual_pending;
      stopBtn.textContent = localBusy ? "Stop local RSI" : "Stop session";
    }
    const sessionStatus = $(game + "SessionStatus");
    if (sessionStatus) {
      sessionStatus.hidden = !session;
      const remaining = session?.matches_until_upload || 0;
      const uploadSchedule = state.board?.upload_control?.paused ? "uploads paused · research continues" : remaining ? `${remaining} more completed ${remaining === 1 ? "match" : "matches"} before automatic upload`
        : `scheduled upload ${session?.upload_at ? new Date(session.upload_at).toLocaleString() : "—"}`;
      sessionStatus.textContent = session ? `${session.continuous_work ? "Submission" : "Session"} ${session.status}: ${session.attempts || 0} cycles · ${session.accepted || 0} validated revisions · ${uploadSchedule}${session.last_error ? ` · ${session.last_error}` : ""}` : "";
      if (session?.status === "stalled" && !session.continuous_work) sessionStatus.textContent += session.strategy_retry_at ? ` · Fresh diagnosis retries at ${new Date(session.strategy_retry_at).toLocaleTimeString()}; scheduled upload remains enabled.` : " · No progress; selected draft retained and scheduled upload remains enabled.";
      if (session?.error && session.error !== session.last_error) sessionStatus.textContent += " · " + session.error;
      if (session?.model_work_seconds !== undefined) sessionStatus.textContent += ` · Improvement work ${(session.model_work_seconds / 60).toFixed(1)} min · ${game === "fps" ? "FPS priority · " : ""}no per-game time cap · ${session.continuous_work ? "submission cutoff only; research continues" : "scheduled upload cutoff applies"}`;
      if (session?.continuous_work && session.release_selection) sessionStatus.textContent += ` · Selected for this round: ${session.release_selection.name || session.release_selection.id}`;
      if (g.next_draft) sessionStatus.textContent += ` · Next-round revision: ${g.next_draft.name} (v${g.next_draft.series_version || g.next_draft.revision})${g.next_draft.ready ? " · locally validated" : " · under review"}`;
      if (directRound) sessionStatus.textContent += " · Direct author: Codex · oMLX generation blocked for this round";
      if (monitoring) {
        sessionStatus.hidden = false;
        sessionStatus.textContent = localRsi || localBusy
          ? [localLabels[localJob.status] || `Local ${gameLabel} RSI`, localJob.cycle ? `Cycle ${localJob.cycle}` : "",
            localJob.candidate_name, localJob.reason].filter(Boolean).join(" · ")
          : "Monitoring only · results and replay collection";
      }
    }
    const busy = !!g.manual_pending || !!g.manual_running || (!!g.busy && !session?.continuous_work);
    const uploadBtn = document.querySelector(`[data-upload="${game}"]`);
    const testUploadBtn = document.querySelector(`[data-test-upload="${game}"]`);
    if (testUploadBtn) testUploadBtn.disabled = monitoring || !!state.board?.upload_control?.paused || !g.submission?.archive;
    const draft = g.draft;
    if (uploadBtn) {
      const uploadedHere = !!draft?.uploaded && g.upload_target_is_observed !== false;
      uploadBtn.disabled = monitoring || !!state.board?.upload_control?.paused || busy || !draft?.ready || uploadedHere || !!draft?.release_blocker;
      uploadBtn.textContent = uploadedHere ? "Uploaded" : "Upload to AGX";
    }
    const draftStatus = $(game + "DraftStatus");
    const qualityStatus = $(game + "QualityStatus");
    if (qualityStatus) {
      const quality = g.code_quality;
      qualityStatus.hidden = !quality;
      if (quality) qualityStatus.textContent = `Code quality: ${quality.status} · ${nf.format(quality.lines)} lines / ${(quality.bytes / 1024).toFixed(1)} KiB · review every ${quality.interval} completed matches · ${quality.matches_until_review ? `${quality.matches_until_review} matches until review` : "review due at next improvement"}${quality.summary ? ` · ${quality.summary}` : ""}${quality.retry_at ? ` · retry after ${localFromZ(quality.retry_at)}` : ""}`;
    }
    if (game === "racing") renderRacingResearch(g, queue);
    const mlStatus = $(game + "MlStatus");
    if (mlStatus) {
      const ml = g.ml_adviser;
      mlStatus.hidden = !ml || ml.status === "disabled";
      mlStatus.textContent = ml ? `ML advisory: ${ml.status} · ${ml.matches || 0} independent matches${ml.minimum_matches ? ` / ${ml.minimum_matches} required` : ""}${ml.rows ? ` · ${nf.format(ml.rows)} derived rows` : ""} · ${ml.model_fitted ? "model fitted" : "collecting evidence"} · cannot approve uploads` : "";
      if (ml?.tracks) mlStatus.textContent += " · " + Object.entries(ml.tracks).map(([track, r]) => `${track}: ${r.matches}/${ml.minimum_matches_per_track}, ${r.status}`).join(" · ");
      if (game === "racing" && g.racing_rsi) {
        const rsi = g.racing_rsi;
        mlStatus.hidden = false;
        mlStatus.textContent += ` · RSI: ${rsi.stage} · ${rsi.coverage?.calibration_matches || 0} calibration matches · ${rsi.baseline_scenarios?.length || 0} supported baseline scenarios`;
        const selection = g.racing_selection?.selection;
        if (selection) mlStatus.textContent += ` · selection: ${selection.status}${selection.reasons?.length ? " · " + selection.reasons.join("; ") : ""}`;
      }
    }
    if (draftStatus) {
      draftStatus.hidden = !draft;
      const fields = draft?.fields ? Object.entries(draft.fields).map(([key, value]) => `${key}=${value}`).join(" · ") : "";
      draftStatus.textContent = draft ? `${draft.series_version ? `Counted v${draft.series_version} · build ${draft.revision}` : `Draft ${draft.revision}`}: ${draft.name}${draft.total ? ` · ${draft.passed}/${draft.total} checks` : ""}${draft.uploaded ? " · uploaded" : draft.ready ? " · local only" : " · held by checks"}${draft.behavior?.calls ? ` · ${draft.behavior.changed_actions}/${draft.behavior.calls} recorded actions changed · ${draft.behavior.status}${draft.behavior.holdout_traces ? ` · ${draft.behavior.holdout_traces} validation matches` : ""}` : ""}${draft.validation_stage === "offline_experiment" ? " · experimental · awaiting match evidence" : ""}${fields ? ` · ${fields}` : ""}` : "";
      if (draft?.author === "codex") draftStatus.textContent += " · authored by Codex";
      if (draft?.release_blocker) draftStatus.textContent += " · " + draft.release_blocker;
      if (g.validation_policy?.mode === "experimental") draftStatus.textContent += " · experimental admission · behavioral checks advisory · performance unverified";
      if (game === "racing" && draft?.validation_stage === "official_calibration_trial") draftStatus.textContent += " · official calibration trial · improvement unverified";
      if (game === "racing" && draft?.validation_stage === "measured_local_gain") draftStatus.textContent += " · measured local gain · awaiting official match confirmation";
      if (game === "racing" && g.racing_retained_replay) {
        const review = g.racing_retained_replay;
        if (review.status === "no_effect") draftStatus.textContent += " · scheduled release held: zero command changes on the latest race";
        else if (review.status === "invalid_replay") draftStatus.textContent += " · scheduled release held: latest replay failed";
        else if (review.status === "response_observed") draftStatus.textContent += ` · latest replay: ${review.changed_active_actions}/${review.active_calls} active commands changed`;
        else draftStatus.textContent += " · awaiting latest-race replay";
      }
      const planSummary = draft?.fps_plan_evidence?.summary;
      if (planSummary) draftStatus.textContent += ` · ${planSummary.decision_changes}/${planSummary.paired_cases} paired decisions changed${draft.fps_plan_evidence.gain ? " · measured local gain" : ""} · awaiting match evidence`;
      if (["classified_finish","lap_classification_recovery"].includes(draft?.completion?.priority)) {
        draftStatus.textContent += ` · LAP / CLASSIFICATION RECOVERY · ${draft.completion.last_result_track || draft.completion.track || "latest track"} · ${draft.completion.last_result || "classification gain unverified"}`;
        if (draft.completion.consecutive_nonfinishes) draftStatus.textContent += ` · ${draft.completion.consecutive_nonfinishes} consecutive non-finishes`;
      }
      if (draft?.guard_selection?.latency_tradeoff_accepted) {
        draftStatus.textContent += ` · local latency tradeoff · worst added delay ${draft.guard_selection.worst_delay_seconds}s`;
      }
      if (draft?.speed_target_probe?.scenarios?.length) {
        const effects = draft.speed_target_probe.scenarios.map(row =>
          `${row.scenario} ${row.changed_stations}/${row.stations} sample points changed`);
        draftStatus.textContent += " · Controller speed targets " + effects.join(" · ") + " · lap-time effect unmeasured";
      }
      if (draft?.behavior?.status === "offline_limited_validation") draftStatus.textContent += " · latest-match replay only; historical raw logs summarized and removed";
    }
    const st = $(game + "ImproveStatus");
    const mr = monitoring ? null : g.manual_result;
    if (st) {
      const racingResearch = game === "racing" && session?.continuous_work && queue?.state === "running";
      const currentWork = queue?.research_stage === "mac_validation" ? "Mac sim running" : "Racing research running";
      if (mr) {
        st.hidden = false;
        const skipped = ["duplicate_skipped", "waiting_evidence", "waiting_runtime", "evidence_ready"].includes(mr.status);
        const retained = mr.retained_draft;
        const retainedLabel = retained?.release_blocker ? `draft ${retainedVersion(retained)} retained for reference` : retained?.ready ? `${retained.uploaded ? "published" : "validated"} ${retainedVersion(retained)} '${retained.name}' retained` : "selected draft retained";
        const priorStrictVerdict = g.validation_policy?.mode === "experimental" && mr.validation_breakdown?.offline_passed === false && mr.validation_breakdown?.behavioral_advisory !== true;
        const attemptLabel = priorStrictVerdict ? "PREVIOUS STRICT RESULT · EXPERIMENTAL POLICY NOW ACTIVE" : mr.validation_breakdown?.offline_passed === false && !mr.validation_breakdown?.behavioral_advisory ? "LATEST ATTEMPT REJECTED" : "NO NEW REVISION THIS ATTEMPT";
        const label = { uploaded: "UPLOADED", held: "UPLOAD NOT COMPLETED", no_upload: "VALIDATED DRAFT · NOT UPLOADED", no_candidate: `${attemptLabel} · ${retainedLabel}`, duplicate_skipped: "Repeated proposal skipped", waiting_evidence: "Waiting for evidence", waiting_runtime: "Runtime pin needs review", evidence_ready: "Verified replay ready", upload_failed: "UPLOAD FAILED · DRAFT RETAINED", data_wait: "WAITING FOR DATA OR MODEL SERVICE · DRAFT RETAINED", improve_failed: "IMPROVEMENT FAILED · DRAFT RETAINED" }[mr.status] || mr.status;
        st.className = "improve-status " + (mr.status === "uploaded" ? "ok" : mr.status === "held" ? "warn" : "info");
        let extra = "";
        if (mr.status === "uploaded" && mr.target_account) extra = ` · account ${mr.target_account}`;
        else if (mr.status === "uploaded" && mr.active_from) extra = " · live from " + new Date(mr.active_from).toISOString().slice(11, 16) + "Z";
        else if (mr.status === "held") extra = " · check coach logs";
        if (mr.error) extra += " · " + mr.error;
        if (skipped) {
          if (retained?.release_blocker) {
            extra += " · " + retainedLabel;
          } else if (retained?.ready) {
            const version = retainedVersion(retained);
            extra += ` · validated draft ${version} ${retained.uploaded ? "uploaded" : "ready"}`;
            if (!retained.uploaded && session?.enabled && !session.matches_until_upload && Date.parse(session.upload_at) > Date.now()) {
              extra += " · scheduled upload " + new Date(session.upload_at).toLocaleTimeString();
            }
          }
          const reason = mr.reason || mr.rejection_reasons?.join("; ");
          if (reason) extra += " · " + reason;
        } else if (mr.rejection_reasons?.length) extra += " · Reason: " + mr.rejection_reasons.join("; ");
        const validation = mr.validation_breakdown;
        const checks = validation ? ` · ${validation.functional_passed}/${validation.functional_total} ${validation.behavioral_advisory ? "contract" : "functional"} · behavioral ${validation.behavioral_advisory ? "advisory" : validation.offline_passed ? "passed" : "rejected"}` : mr.candidate_total ? ` · ${mr.candidate_passed}/${mr.candidate_total} checks` : "";
        if (validation?.utility) {
          const u = validation.utility;
          extra += ` · protected entries ${u.baseline}→${u.candidate} · ${u.releases} released, ${u.detonations} detonated · ${u.arrivals}/${u.cases} objectives reached`;
          const stages = Object.entries(u.stages || {}).map(([name, count]) => `${count} ${name.replaceAll("_", " ")}`);
          if (stages.length) extra += " · " + stages.join(", ");
        }
        if (validation?.combat) {
          const before = validation.combat.baseline, after = validation.combat.candidate;
          extra += ` · fire requests ${before.fire_requests}→${after.fire_requests} · unsafe-fire audit ${before.unsafe_fire}→${after.unsafe_fire} · aligned ready ${before.aligned_ready_fire}→${after.aligned_ready_fire}`;
        }
        if (validation?.acquisition_steps?.baseline != null) extra += ` · acquisition steps ${validation.acquisition_steps.baseline}→${validation.acquisition_steps.candidate}`;
        const nearCue = validation?.near_cue_acquisition_steps;
        if (nearCue?.baseline != null && nearCue.candidate != null) {
          extra += ` · near-cue acquisition steps ${nearCue.baseline}→${nearCue.candidate}`;
        }
        const tradeoffs = [validation?.near_cue_selection, validation?.encounter_selection].filter(v => v?.latency_tradeoff_accepted);
        if (tradeoffs.length) {
          extra += ` · local latency tradeoff · worst added delay ${Math.max(...tradeoffs.map(v => v.worst_delay_seconds))}s`;
        }
        const blockers = !skipped && mr.blockers?.length ? ` · ${priorStrictVerdict ? "previous blockers" : "blocked"}: ${mr.blockers.join(", ")}` : "";
        const name = skipped || mr.status === "no_candidate" ? "" : ` · ${mr.name || ""}`;
        const verdict = `${label}${name}${skipped ? "" : checks}${blockers}${extra}`;
        const priorTime = mr.at && Number.isFinite(Date.parse(mr.at)) ? ` ${new Date(mr.at).toLocaleTimeString()}` : "";
        st.textContent = racingResearch ? `${currentWork} · Previous attempt${priorTime} · ${verdict}` : verdict;
        const at = mr.at || "";
        if (state.lastManual[game] !== at) {
          const first = state.lastManual[game] === undefined;
          state.lastManual[game] = at;
          if (!first) {
            toast(mr.error ? mr.error : mr.status === "uploaded" ? `Uploaded '${mr.name}' for the next round.`
              : mr.status === "held" ? `Improved '${mr.name}' — upload not completed. Check coach logs.`
              : skipped ? label + extra
              : mr.status === "no_candidate" ? `${attemptLabel}; ${retainedLabel}.`
              : `Validated '${mr.name}' (no upload).`, mr.status === "uploaded" ? "ok" : "warn");
            Sound.play(mr.status === "uploaded" ? "done" : "think");
          }
        }
      } else if (racingResearch) {
        st.hidden = false;
        st.className = "improve-status info";
        st.textContent = currentWork;
      } else { st.hidden = true; }
    }
  }

  /* ── pulse sparkline ── */
  function renderPulse() {
    const calls = state.items.filter((i) => i.kind === "call" && i.state === "done" && i.seconds != null).slice(0, 26).reverse();
    const svg = $("spark");
    $("pulseCalls").textContent = nf.format(state.items.filter((i) => i.kind === "call").length);
    if (!calls.length) {
      svg.innerHTML = `<line x1="0" y1="52" x2="260" y2="52" stroke="#34413b" stroke-width="1"/>
        <text x="130" y="34" text-anchor="middle" fill="#788680" font-size="10" font-family="monospace">awaiting first traced call</text>`;
      $("pulseAvg").textContent = "—"; $("pulseThink").textContent = "—"; $("pulseTag").textContent = "idle";
      return;
    }
    const max = Math.max(...calls.map((c) => c.seconds), 1);
    const step = 260 / Math.max(calls.length - 1, 1);
    const pts = calls.map((c, i) => [i * step, 58 - (c.seconds / max) * 48]);
    const line = calls.length === 1
      ? `M0,${pts[0][1].toFixed(1)} L260,${pts[0][1].toFixed(1)}`
      : pts.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
    const area = `${line} L260,62 L0,62 Z`;
    const bars = calls.map((c, i) => {
      const col = c.source === "chat" ? "#c4b9d7" : c.game === "racing" ? "#d5ab9a" : c.game === "fps" ? "#9ebfd1" : "#b8ddc8";
      return `<rect x="${(i * step - 1.6).toFixed(1)}" y="${(58 - (c.seconds / max) * 48).toFixed(1)}" width="3.2" height="${((c.seconds / max) * 48 + 2).toFixed(1)}" fill="${col}" opacity=".55" rx="1"/>`;
    }).join("");
    svg.innerHTML = `
      <defs><linearGradient id="pg" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#b8ddc8" stop-opacity=".38"/><stop offset="100%" stop-color="#b8ddc8" stop-opacity="0"/>
      </linearGradient></defs>
      <line x1="0" y1="58" x2="260" y2="58" stroke="#34413b" stroke-width="1"/>
      <line x1="0" y1="34" x2="260" y2="34" stroke="#29332e" stroke-width="1" stroke-dasharray="3 4"/>
      <path d="${area}" fill="url(#pg)"/>${bars}
      <path d="${line}" fill="none" stroke="#b8ddc8" stroke-width="1.6" stroke-linejoin="round"/>
      ${pts.length ? `<circle cx="${pts[pts.length - 1][0].toFixed(1)}" cy="${pts[pts.length - 1][1].toFixed(1)}" r="3" fill="#b8ddc8"/>` : ""}`;
    const avg = calls.reduce((a, c) => a + c.seconds, 0) / calls.length;
    $("pulseAvg").textContent = avg.toFixed(0) + "s";
    $("pulseThink").textContent = nf.format(calls.reduce((a, c) => a + (c.thinking_chars || 0), 0));
    $("pulseTag").textContent = `max ${max.toFixed(0)}s`;
  }

  /* ── reasoning feed ── */
  async function pollFeed() {
    try {
      const data = await (await api("/api/reasoning")).json();
      const items = data.items || [];
      const first = !state.primed;
      state.primed = true;
      let fresh = 0, chime = null;
      for (const it of items) {
        if (state.seen.has(it.id)) continue;
        state.seen.add(it.id);
        if (first) continue;
        fresh++;
        if (chime) continue;
        chime = it.kind === "decision" ? "decision"
          : it.source === "chat" ? "done"
          : it.state === "error" ? "error"
          : it.state === "done" ? "think" : null;
      }
      if (chime) Sound.play(chime);
      state.items = items;
      renderFeed(fresh);
      renderPulse();
    } catch { /* board poll reports the connection */ }
  }

  function matches(it) {
    const f = state.filter;
    if (f === "racing" && it.game !== "racing") return false;
    if (f === "fps" && it.game !== "fps") return false;
    if (f === "call" && it.kind !== "call") return false;
    if (f === "decision" && it.kind !== "decision") return false;
    if (f === "chat" && it.source !== "chat") return false;
    if (state.query) {
      const hay = [it.label, it.thinking, it.content, it.thesis, it.model, it.error,
        ...(it.changed || []), ...(it.overridden || [])].join(" ").toLowerCase();
      if (!hay.includes(state.query)) return false;
    }
    return true;
  }

  function lane(id, name, title, body, count, openDefault) {
    if (!body) return "";
    const key = `${id}:${name}`;
    const isOpen = state.open.has(key) || (openDefault && !state.open.has(key + ":closed"));
    return `<div class="lane ${name}${isOpen ? " open" : ""}" data-lane="${key}">
      <button class="lane-head" type="button" data-toggle="${key}">
        <span class="caret">▸</span>${esc(title)}<span class="lane-count">${esc(count)}</span>
      </button>
      <div class="lane-body"><pre>${esc(body)}</pre></div>
    </div>`;
  }

  function cardHtml(it) {
    const badges = [];
    if (it.kind === "decision") badges.push(`<span class="badge decision">decision</span>`);
    else if (it.source === "chat") badges.push(`<span class="badge chat">chat</span>`);
    else badges.push(`<span class="badge call">model call</span>`);
    if (it.game) badges.push(`<span class="badge ${it.game}">${it.game}</span>`);
    if (it.state === "running") badges.push(`<span class="badge running">thinking</span>`);
    if (it.state === "error") badges.push(`<span class="badge error">error</span>`);

    const meta = [];
    if (it.model) meta.push(`<span class="mchip">${esc(it.model)}</span>`);
    const s = it.sampling || {};
    if (s.temperature != null) meta.push(`<span class="mchip${s.temperature >= 0.8 ? " hot" : ""}">temp <b>${esc(s.temperature)}</b></span>`);
    if (s.top_p != null) meta.push(`<span class="mchip">top-p <b>${esc(s.top_p)}</b></span>`);
    if (s.top_k != null) meta.push(`<span class="mchip">top-k <b>${esc(s.top_k)}</b></span>`);
    if (it.think != null) meta.push(`<span class="mchip">thinking <b>${it.think ? "on" : "off"}</b></span>`);
    if (it.seconds != null) meta.push(`<span class="mchip good">took <b>${dur(it.seconds)}</b></span>`);
    else if (it.state === "running") meta.push(`<span class="mchip hot" data-elapsed="${it.at}">elapsed <b>0s</b></span>`);
    if (it.usage?.completion_tokens) meta.push(`<span class="mchip">out <b>${nf.format(it.usage.completion_tokens)}</b> tok</span>`);
    if (it.usage?.prompt_tokens) meta.push(`<span class="mchip">in <b>${nf.format(it.usage.prompt_tokens)}</b> tok</span>`);
    if (it.generation != null) meta.push(`<span class="mchip">gen <b>${esc(it.generation)}</b></span>`);
    if (it.loss_streak != null) meta.push(`<span class="mchip${it.loss_streak >= 3 ? " hot" : ""}">loss streak <b>${esc(it.loss_streak)}</b></span>`);
    if (it.via) meta.push(`<span class="mchip">via <b>${esc(it.via)}</b></span>`);

    let body = "";
    if (it.kind === "decision") {
      if (it.planning) {
        const p = it.planning;
        body += `<div class="thesis"><div class="thesis-label">Diagnosis and plan</div><p>${esc(p.comparison || "")}</p><p>${esc((Array.isArray(p.evidence) ? p.evidence : []).join(" · "))}</p><p>${esc((Array.isArray(p.plan) ? p.plan : []).join(" → "))}</p><p>${esc(p.uncertainty || "")}</p></div>`;
      }
      if (it.thesis) body += `<div class="thesis"><div class="thesis-label">Model thesis</div><p>${esc(it.thesis)}</p></div>`;
      if (it.changed?.length) body += `<div class="diffs"><div class="dlabel">What changed</div>${it.changed.map(diffLine).join("")}</div>`;
      if (it.overridden?.length) body += `<div class="diffs"><div class="dlabel over">harness overrode</div>${it.overridden.map(diffLine).join("")}</div>`;
      if (it.code) body += it.game === "racing" && /unchanged|frozen/.test(it.code)
        ? `<div class="card-note">Driver revisions enabled · no driver-code change in this experiment</div>`
        : it.game === "racing" && it.code.startsWith("driver revised")
        ? `<div class="card-note">formula_driver.py · ${esc(it.code.replace(/^driver revised[,:]?\s*/, "revised · "))}</div>`
        : `<div class="card-note${/unchanged|frozen/.test(it.code) ? " warn" : ""}">agent.py · ${esc(it.code)}</div>`;
      if (it.gate) body += `<div class="card-note${/passed/.test(it.gate) ? "" : " warn"}">local gate · ${esc(it.gate)}</div>`;
      if (it.note) body += `<div class="card-note">${esc(it.note)}</div>`;
    } else {
      if (it.state === "error") body += `<div class="card-note bad">${esc(it.error || "call failed")}</div>`;
      body += lane(it.id, "think", "thinking", it.thinking,
        it.thinking_chars ? `${nf.format(it.thinking_chars)} chars` : "streaming", it.state === "running");
      body += lane(it.id, "answer", it.source === "chat" ? "reply" : "visible reply", it.content,
        it.content_chars ? `${nf.format(it.content_chars)} chars` : "—", it.state === "done" && !it.thinking);
      body += lane(it.id, "prompt", "prompt sent", it.prompt,
        it.prompt_chars ? `${nf.format(it.prompt_chars)} chars` : "—", false);
      if (it.state === "running" && !it.thinking) {
        body += `<div class="card-note warn">call in flight · reasoning appears when the model returns</div>`;
      }
    }

    return `<div class="card-head">${badges.join("")}
        <span class="card-label" title="${esc(it.label || "")}">${esc(it.label || "call")}</span>
        <span class="card-time">${clockTime(it.at)}</span>
      </div>
      ${meta.length ? `<div class="card-meta">${meta.join("")}</div>` : ""}${body}`;
  }

  function diffLine(text) {
    const m = String(text).match(/^([^:]+):\s*([\s\S]*?)\s*->\s*([\s\S]*)$/);
    if (!m) return `<div class="diff">${esc(text)}</div>`;
    const cut = (v) => v.length > 150 ? v.slice(0, 150) + "…" : v;
    return `<div class="diff"><b>${esc(m[1])}</b>: ${esc(cut(m[2]))} <span class="arrow">→</span> ${esc(cut(m[3]))}</div>`;
  }

  function renderFeed(fresh) {
    const feed = $("feed");
    const visible = state.items.filter(matches);
    $("feedEmpty").hidden = visible.length > 0;
    const wanted = new Set(visible.map((i) => i.id));

    for (const el of [...feed.children]) {
      if (!wanted.has(el.dataset.id)) { el.remove(); state.sigs.delete(el.dataset.id); }
    }

    let prev = null;
    for (const it of visible) {
      const sig = JSON.stringify([it.state, it.seconds, it.thinking_chars, it.content_chars,
        it.thesis, it.error, (it.changed || []).length, (it.overridden || []).length, it.usage]);
      let el = feed.querySelector(`[data-id="${CSS.escape(it.id)}"]`);
      if (!el) {
        el = document.createElement("article");
        el.className = "card";
        el.dataset.id = it.id;
        el.style.animation = "rise .3s ease both";
      }
      if (state.sigs.get(it.id) !== sig) {
        const scrolls = {};
        el.querySelectorAll(".lane").forEach((l) => { scrolls[l.dataset.lane] = l.querySelector(".lane-body").scrollTop; });
        el.innerHTML = cardHtml(it);
        el.querySelectorAll(".lane").forEach((l) => {
          const body = l.querySelector(".lane-body");
          if (scrolls[l.dataset.lane]) body.scrollTop = scrolls[l.dataset.lane];
          else if (l.classList.contains("open") && it.state === "running") body.scrollTop = body.scrollHeight;
        });
        state.sigs.set(it.id, sig);
      }
      el.dataset.game = it.game || "";
      el.dataset.source = it.source || "";
      el.dataset.kind = it.kind || "";
      el.dataset.state = it.state || "";
      el.classList.toggle("running", it.state === "running");
      el.classList.toggle("error", it.state === "error");
      if (prev) { if (prev.nextElementSibling !== el) feed.insertBefore(el, prev.nextElementSibling); }
      else if (feed.firstElementChild !== el) feed.insertBefore(el, feed.firstChild);
      prev = el;
    }

    if (fresh > 0) {
      if (state.follow) { feed.scrollTop = 0; state.pending = 0; }
      else state.pending += fresh;
    }
    const jump = $("jumpBtn");
    jump.hidden = state.follow || state.pending === 0;
    $("jumpCount").textContent = state.pending;
    $("liveBadge").innerHTML = `<i></i>${state.items.some((i) => i.state === "running") ? "model thinking" : "tracing"}`;
  }

  function tickElapsed() {
    const now = Date.now() / 1000;
    document.querySelectorAll("[data-elapsed]").forEach((el) => {
      el.querySelector("b").textContent = dur(now - Number(el.dataset.elapsed));
    });
    if (state.board?.rounds) renderRound(state.board.rounds);
  }

  /* ── chat ── */
  async function loadContext() {
    try {
      state.context = await (await api("/api/context")).json();
    } catch { state.context = null; }
    updateContextSize();
  }

  function contextText() {
    const c = state.context;
    if (!c) return "";
    const parts = [];
    if (settings.ctx.state) parts.push("CURRENT COACH STATE\n" + JSON.stringify(c.games, null, 1));
    if (settings.ctx.rounds) parts.push("PLATFORM ROUNDS\n" + JSON.stringify(c.rounds, null, 1));
    if (settings.ctx.decisions) parts.push("RECENT DECISIONS\n" + JSON.stringify(
      (c.decisions || []).map((d) => ({ at: d.at, game: d.game, mode: d.mode, generation: d.generation,
        thesis: d.thesis, changed: d.changed, overridden: d.overridden })), null, 1));
    if (settings.ctx.events) parts.push("RECENT COACH LOG\n" + (c.events || []).map((e) => `${e.at} ${e.game}: ${e.text}`).join("\n"));
    return parts.join("\n\n");
  }

  function updateContextSize() {
    const text = contextText();
    state.ctxChars = text.length + settings.system.length;
    $("ctxSize").textContent = `context ≈ ${nf.format(state.ctxChars)} chars` +
      (settings.think ? " · thinking spends the token budget" : "");
    const row = $("attachRow");
    const names = { state: "coach state", rounds: "rounds", decisions: "decisions", events: "coach log" };
    const on = Object.entries(settings.ctx).filter(([, v]) => v).map(([k]) => names[k]);
    row.innerHTML = on.map((n) => `<span class="attach-chip">${esc(n)}</span>`).join("") +
      `<span class="attach-chip size">${nf.format(state.ctxChars)} chars</span>` +
      `<span class="attach-chip size">temp ${settings.temperature.toFixed(2)}</span>` +
      `<span class="attach-chip size">${settings.think ? "thinking on" : "thinking off"}</span>`;
    $("chatSub").textContent = `${settings.model || "model"} · ${settings.think ? "thinking" : "direct"} · ${settings.stream ? "stream" : "block"}`;
  }

  function renderChat() {
    const log = $("chatLog");
    log.innerHTML = "";
    $("chatEmpty").hidden = state.chat.length > 0;
    for (const m of state.chat) log.appendChild(messageEl(m));
    log.scrollTop = log.scrollHeight;
  }

  function messageEl(m) {
    const el = document.createElement("div");
    el.className = `msg ${m.role === "user" ? "user" : "bot"}`;
    el.dataset.mid = m.id;
    const stat = m.role === "user" ? "" :
      `<span class="msg-stat">${m.seconds != null ? dur(m.seconds) : ""}${m.thinking ? ` · ${nf.format(m.thinking.length)} think chars` : ""}${m.stopped ? " · stopped" : ""}</span>`;
    let inner = `<div class="msg-role">${m.role === "user" ? "you" : "model"}${stat}</div>`;
    if (m.thinking) {
      inner += `<details class="think-lane"${m.streaming ? " open" : ""}>
        <summary>reasoning<span class="tcount">${nf.format(m.thinking.length)} chars</span></summary>
        <div class="think-body"><pre>${esc(m.thinking)}</pre></div></details>`;
    }
    const text = m.content || (m.streaming ? "" : "(no reply)");
    inner += `<div class="bubble${m.error ? " err" : m.empty ? " warn" : ""}">${fmt(text)}${m.streaming ? '<span class="caret-blink"></span>' : ""}</div>`;
    if (m.role !== "user" && !m.streaming) {
      inner += `<div class="msg-tools"><button type="button" data-copy="${esc(m.id)}">copy</button><button type="button" data-regen="${esc(m.id)}">regenerate</button>${m.empty ? `<button type="button" data-nothink="${esc(m.id)}">answer directly</button>` : ""}</div>`;
    }
    el.innerHTML = inner;
    return el;
  }

  function patchMessage(m) {
    const el = $("chatLog").querySelector(`[data-mid="${CSS.escape(m.id)}"]`);
    if (!el) { renderChat(); return; }
    const nearBottom = $("chatLog").scrollHeight - $("chatLog").scrollTop - $("chatLog").clientHeight < 90;
    const fresh = messageEl(m);
    const oldBody = el.querySelector(".think-body");
    const scroll = oldBody ? oldBody.scrollTop : 0;
    const wasOpen = el.querySelector(".think-lane")?.open;
    el.replaceWith(fresh);
    const lane = fresh.querySelector(".think-lane");
    if (lane && wasOpen) lane.open = true;
    const body = fresh.querySelector(".think-body");
    if (body) body.scrollTop = m.streaming ? body.scrollHeight : scroll;
    if (nearBottom) $("chatLog").scrollTop = $("chatLog").scrollHeight;
  }

  function renderSuggestions() {
    const box = $("suggests");
    if (box.dataset.done === "1" || !state.board) return;
    const r = state.board.games?.racing, f = state.board.games?.fps;
    const ideas = [];
    if (r?.latest_match) ideas.push("Compare the latest racing result with earlier races on the same track. Which failure or setup change deserves attention?");
    if (r?.published?.fields?.preview != null) ideas.push(`What does preview ${r.published.fields.preview} do to the racing line, and is it the right lever next?`);
    if (f?.latest_match) ideas.push("Review the latest FPS KDA and objective results. Which measured behavior should improve next?");
    ideas.push("Read the attached decisions. Which harness override lost information, and why?");
    box.innerHTML = ideas.slice(0, 4).map((t) => `<button class="suggest" type="button">${esc(t)}</button>`).join("");
    box.dataset.done = "1";
  }

  async function send(text) {
    if (state.sending) return;
    const prompt = (text ?? $("prompt").value).trim();
    if (!prompt) { toast("Write a message first.", "warn"); return; }
    Sound.init();
    if (!state.context) await loadContext();

    const user = { id: "u" + Date.now(), role: "user", content: prompt };
    const bot = { id: "b" + Date.now(), role: "assistant", content: "", thinking: "", streaming: true };
    state.chat.push(user, bot);
    if (text == null) $("prompt").value = "";
    renderChat(); saveChat();
    setSending(true);

    const ctx = contextText();
    const system = settings.system + (ctx ? `\n\n--- ATTACHED LIVE CONTEXT ---\n${ctx}` : "");
    const history = state.chat.filter((m) => !m.streaming && m.content && !m.error)
      .slice(-12).map((m) => ({ role: m.role, content: m.content }));
    const payload = {
      model: settings.model, think: settings.think, max_tokens: settings.max_tokens,
      sampling: { temperature: settings.temperature, top_p: settings.top_p, top_k: settings.top_k },
      messages: [{ role: "system", content: system }, ...history],
    };

    state.abort = new AbortController();
    const started = performance.now();
    let chunkCount = 0;
    try {
      const res = await fetch("/api/chat", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload), signal: state.abort.signal,
      });
      if (res.status === 401) { window.location.replace("/"); return; }
      if (!res.ok || !res.body) throw new Error(`chat → HTTP ${res.status}`);
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let finished = false;
      while (!finished) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const parts = buffer.split("\n\n");
        buffer = parts.pop() || "";
        for (const part of parts) {
          const line = part.split("\n").find((l) => l.startsWith("data:"));
          if (!line) continue;
          let ev; try { ev = JSON.parse(line.slice(5).trim()); } catch { continue; }
          if (ev.type === "thinking") { bot.thinking += ev.text; chunkCount++; }
          else if (ev.type === "content") { bot.content += ev.text; chunkCount++; }
          else if (ev.type === "error") { bot.error = true; bot.content = (bot.content ? bot.content + "\n\n" : "") + ev.error; }
          else if (ev.type === "done") { bot.seconds = ev.seconds; bot.usage = ev.usage; finished = true; }
          if (settings.stream && chunkCount % 3 === 0) patchMessage(bot);
        }
      }
      try { await reader.cancel(); } catch {}
    } catch (err) {
      if (err.name === "AbortError") { bot.stopped = true; }
      else { bot.error = true; bot.content = (bot.content ? bot.content + "\n\n" : "") + `Request failed: ${err.message}. Is the coach UI server running?`; Sound.play("error"); }
    } finally {
      bot.streaming = false;
      if (bot.seconds == null) bot.seconds = (performance.now() - started) / 1000;
      if (!bot.error && !bot.stopped && !bot.content.trim() && bot.thinking) {
        bot.empty = true;
        bot.content = "The model spent its whole token budget inside thinking and returned no visible reply. Raise max tokens, or turn thinking off for a direct answer.";
      }
      state.sending = false; state.abort = null;
      setSending(false);
      patchMessage(bot); saveChat();
      if (!bot.error && !bot.stopped) Sound.play("done");
      if (bot.error) toast("The model did not answer. Check the model server.", "bad");
      pollFeed();
    }
  }

  function setSending(on) {
    state.sending = on;
    $("sendBtn").disabled = on;
    $("stopBtn").hidden = !on;
    $("composerHint").textContent = on ? "streaming… Esc stops" : "⌘/Ctrl + Enter to send · Esc stops";
  }

  function stop() { if (state.abort) { state.abort.abort(); toast("Generation stopped.", "warn"); } }

  function exportChat(kind) {
    if (!state.chat.length) { toast("Nothing to export yet.", "warn"); return; }
    const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-");
    let blob, name;
    if (kind === "json") {
      blob = new Blob([JSON.stringify({ exported: new Date().toISOString(), settings, messages: state.chat }, null, 2)], { type: "application/json" });
      name = `model-chat-${stamp}.json`;
    } else {
      const md = [`# Model direct lane — ${new Date().toLocaleString()}`, "",
        `Model \`${settings.model}\` · temp ${settings.temperature} · top-p ${settings.top_p} · top-k ${settings.top_k} · thinking ${settings.think ? "on" : "off"}`, ""];
      for (const m of state.chat) {
        md.push(`## ${m.role === "user" ? "You" : "Model"}${m.seconds != null ? ` · ${dur(m.seconds)}` : ""}`, "");
        if (m.thinking) md.push("<details><summary>reasoning</summary>", "", m.thinking, "", "</details>", "");
        md.push(m.content || "_(no reply)_", "");
      }
      blob = new Blob([md.join("\n")], { type: "text/markdown" });
      name = `model-chat-${stamp}.md`;
    }
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
    return name;
  }

  /* ── controls ── */
  function bindRange(id, outId, key, format) {
    const el = $(id), out = $(outId);
    el.value = settings[key];
    out.textContent = format(settings[key]);
    el.addEventListener("input", () => {
      settings[key] = Number(el.value);
      out.textContent = format(settings[key]);
      save(); updateContextSize();
    });
  }
  function bindSwitch(id, get, set) {
    const el = $(id);
    const paint = () => { const on = get(); el.classList.toggle("is-on", on); el.setAttribute("aria-checked", String(on)); };
    paint();
    el.addEventListener("click", () => { set(!get()); paint(); save(); updateContextSize(); Sound.play("tick"); });
    return paint;
  }

  function wire() {
    for (const [game, label] of [["fps", "FPS"], ["racing", "Racing"]]) {
      const select = $(game + "MonitorAccount"), button = $(game + "MonitorApply");
      select.addEventListener("change", () => {
        const control = state.board?.[game + "_monitor"];
        select.dataset.editing = "true";
        button.disabled = select.value === (control?.pending?.account || control?.account);
      });
      button.addEventListener("click", async () => {
        button.disabled = true;
        try {
          const response = await fetch(`/api/${game}-monitor`, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({account:select.value})});
          const result = await response.json();
          if (!response.ok || !result.ok) throw Error(result.error || `Could not select the ${label} monitoring account.`);
          select.dataset.editing = "false";
          toast(result.pending ? `${label} monitoring switch queued.` : `${label} monitoring account selected.`, "ok");
          await pollBoard();
        } catch (error) { toast(error.message || "Could not reach the coach server.", "bad"); button.disabled = false; }
      });
    }
    $("uploadAccount").addEventListener("change", () => {
      $("uploadAccount").dataset.editing = "true";
      $("uploadAccountApply").disabled = $("uploadAccount").value === state.board?.upload_control?.account;
    });
    $("uploadAccountApply").addEventListener("click", async () => {
      const button = $("uploadAccountApply"); button.disabled = true;
      try {
        const response = await fetch("/api/upload-control", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({account:$("uploadAccount").value})});
        const result = await response.json();
        if (!response.ok || !result.ok) throw Error(result.error || "Could not select account.");
        $("uploadAccount").dataset.editing = "false";
        toast("Submission account updated for future uploads.", "ok");
        await pollBoard();
      } catch (error) { toast(error.message || "Could not reach the coach server.", "bad"); button.disabled = false; }
    });
    $("uploadPauseBtn").addEventListener("click", async () => {
      const button = $("uploadPauseBtn");
      button.disabled = true;
      try {
        const response = await fetch("/api/upload-control", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({paused:!state.board?.upload_control?.paused})});
        const result = await response.json();
        if (!response.ok || !result.ok) throw new Error(result.error || "Could not change upload controls.");
        toast(result.paused ? "Uploads paused. A request already in progress may finish." : "Uploads resumed.", "ok");
        await pollBoard();
      } catch (error) { toast(error.message || "Could not reach the coach server.", "bad"); button.disabled = false; }
    });
    for (const [buttonId, panelId, label] of [["providerBtn", "providerPanel", "model"], ["queueBtn", "queuePanel", "queue"]]) {
      $(buttonId).addEventListener("click", () => {
        const panel = $(panelId);
        panel.hidden = !panel.hidden;
        $(buttonId).setAttribute("aria-expanded", String(!panel.hidden));
        $(buttonId).textContent = `${panel.hidden ? "Show" : "Hide"} ${label}`;
      });
    }
    $("chatBtn").addEventListener("click", () => {
      const chat = $("chatPanel");
      chat.hidden = !chat.hidden;
      $("chatBtn").setAttribute("aria-expanded", String(!chat.hidden));
      $("chatBtn").textContent = chat.hidden ? "Show chat" : "Hide chat";
      document.querySelector(".shell").classList.toggle("show-chat", !chat.hidden);
      if (!chat.hidden) {
        $("prompt").focus({ preventScroll: true });
      }
    });
    bindRange("temp", "tempOut", "temperature", (v) => v.toFixed(2));
    bindRange("topP", "topPOut", "top_p", (v) => v.toFixed(2));
    bindRange("topK", "topKOut", "top_k", (v) => String(v));
    bindRange("maxTok", "maxTokOut", "max_tokens", (v) => nf.format(v));

    $("modelSel").addEventListener("change", (e) => { settings.model = e.target.value; save(); updateContextSize(); Sound.play("tick"); });
    $("useQwen").addEventListener("click", () => switchProvider("qwen"));
    $("useLocal").addEventListener("click", () => switchProvider("omlx"));
    $("system").value = settings.system;
    $("system").addEventListener("input", (e) => { settings.system = e.target.value; save(); updateContextSize(); });

    bindSwitch("thinkSw", () => settings.think, (v) => { settings.think = v; });
    bindSwitch("streamSw", () => settings.stream, (v) => { settings.stream = v; });
    const ctxPaints = [
      bindSwitch("ctxState", () => settings.ctx.state, (v) => { settings.ctx.state = v; loadContext(); }),
      bindSwitch("ctxRounds", () => settings.ctx.rounds, (v) => { settings.ctx.rounds = v; loadContext(); }),
      bindSwitch("ctxDecisions", () => settings.ctx.decisions, (v) => { settings.ctx.decisions = v; loadContext(); }),
      bindSwitch("ctxEvents", () => settings.ctx.events, (v) => { settings.ctx.events = v; loadContext(); }),
    ];

    $("resetBtn").addEventListener("click", () => {
      const model = settings.model;
      settings = { ...DEFAULTS, model, ctx: { ...DEFAULTS.ctx } };
      save();
      $("temp").value = settings.temperature; $("tempOut").textContent = settings.temperature.toFixed(2);
      $("topP").value = settings.top_p; $("topPOut").textContent = settings.top_p.toFixed(2);
      $("topK").value = settings.top_k; $("topKOut").textContent = settings.top_k;
      $("maxTok").value = settings.max_tokens; $("maxTokOut").textContent = nf.format(settings.max_tokens);
      $("system").value = settings.system;
      ["thinkSw", "streamSw"].forEach((id) => { $(id).classList.add("is-on"); $(id).setAttribute("aria-checked", "true"); });
      ctxPaints.forEach((p) => p());
      updateContextSize(); Sound.play("tick");
      toast("Control deck reset to defaults.", "ok");
    });

    $("randomBtn").addEventListener("click", () => {
      const rnd = (a, b, step) => Math.round((a + Math.random() * (b - a)) / step) * step;
      settings.temperature = Number(rnd(0.2, 1.3, 0.05).toFixed(2));
      settings.top_p = Number(rnd(0.7, 1, 0.01).toFixed(2));
      settings.top_k = rnd(15, 80, 1);
      save();
      $("temp").value = settings.temperature; $("tempOut").textContent = settings.temperature.toFixed(2);
      $("topP").value = settings.top_p; $("topPOut").textContent = settings.top_p.toFixed(2);
      $("topK").value = settings.top_k; $("topKOut").textContent = settings.top_k;
      updateContextSize(); Sound.play("think");
      toast(`Randomized · temp ${settings.temperature.toFixed(2)} · top-p ${settings.top_p.toFixed(2)} · top-k ${settings.top_k}`, "ok");
    });

    $("filters").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-filter]");
      if (!btn) return;
      state.filter = btn.dataset.filter;
      [...$("filters").children].forEach((c) => c.classList.toggle("is-on", c === btn));
      state.sigs.clear(); renderFeed(0); $("feed").scrollTop = 0; Sound.play("tick");
    });
    document.querySelectorAll("[data-filter-game]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = $("filters").querySelector(`[data-filter="${btn.dataset.filterGame}"]`);
        target?.click();
        document.querySelector(".stream").scrollIntoView({ behavior: "smooth", block: "start" });
      });
    });
    document.querySelectorAll("[data-improve]").forEach((btn) => {
      btn.addEventListener("click", async (event) => {
        event.preventDefault();
        event.stopPropagation();
        const game = btn.dataset.improve;
        if (game !== btn.closest("[data-game]")?.dataset.game) {
          toast("Button game does not match its panel. Reload the page.", "bad");
          return;
        }
        const request_id = crypto.randomUUID();
        const gameLabel = game === "fps" ? "FPS" : "Racing";
        const localRsi = state.board?.monitoring_only && state.board?.local_rsi?.[game]?.enabled;
        const job = state.board?.local_rsi?.[game];
        const replan = localRsi && game === "racing" && job?.active && job?.status === "authorship_exhausted"
          && job?.can_replan && !job?.replan_pending;
        const action = replan ? "replan-local-rsi" : localRsi ? "local-rsi" : "session";
        btn.disabled = true;
        try {
          const res = await fetch(`/api/games/${encodeURIComponent(game)}/${action}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ game, request_id, ...(replan ? { basis: job.basis } : {}) }),
          });
          const data = await res.json();
          if (data.ok) {
            if (localRsi) {
              state.board.local_rsi[game] = { enabled: state.board.local_rsi[game].enabled, ...data };
              renderBoard(state.board);
              toast(replan ? "Bounded local Racing replan queued." : data.duplicate ? `Local ${gameLabel} RSI is already active.` : `Local ${gameLabel} RSI started.`, "ok");
            } else {
              toast(state.board?.upload_control?.paused ? `${game} research queued; uploads are paused.` : `${game} session queued. Automatic uploads are spaced by two completed matches.`, "ok");
            }
            Sound.play("think");
          } else {
            toast(data.error || "Could not queue the improvement.", "bad");
            btn.disabled = false;
          }
        } catch {
          toast("Could not reach the coach server.", "bad");
          btn.disabled = false;
        }
      });
    });
    document.querySelectorAll("[data-stop-session]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const game = btn.dataset.stopSession;
        const local = !!state.board?.local_rsi?.[game]?.active;
        const action = local ? "stop-local-rsi" : "stop-session";
        btn.disabled = true;
        try {
          const res = await fetch(`/api/games/${encodeURIComponent(game)}/${action}`, {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({game, request_id: crypto.randomUUID()}),
          });
          const data = await res.json();
          if (!res.ok || !data.ok) throw new Error(data.error || "Could not stop the session.");
          if (local) {
            state.board.local_rsi[game] = { ...state.board.local_rsi[game], ...data };
            renderBoard(state.board);
          }
          toast(local ? "Local RSI will stop after the current cycle." : "Session will stop after the current cycle; scheduled upload is cancelled.", "ok");
        } catch (error) {
          toast(error.message || "Could not reach the coach server.", "bad");
          btn.disabled = false;
        }
      });
    });
    document.querySelectorAll("[data-upload]").forEach((btn) => {
      btn.addEventListener("click", async (event) => {
        event.preventDefault(); event.stopPropagation();
        const game = btn.dataset.upload;
        const draft = state.board?.games?.[game]?.draft;
        if (!draft?.ready || game !== btn.closest("[data-game]")?.dataset.game) return;
        btn.disabled = true;
        try {
          const res = await api(`/api/games/${encodeURIComponent(game)}/upload`, {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ game, draft_id: draft.id, request_id: crypto.randomUUID() }),
          });
          const data = await res.json();
          toast(data.ok ? `Upload queued for ${game}: ${draft.name}.` : data.error || "Upload could not be queued.", data.ok ? "ok" : "bad");
          if (!data.ok) btn.disabled = false;
        } catch { toast("Could not reach the upload service.", "bad"); btn.disabled = false; }
      });
    });
    const testDialog = $("testUploadDialog");
    const testForm = $("testUploadForm");
    const testKey = $("testUploadKey");
    const testAgent = $("testUploadAgent");
    const testResult = $("testUploadResult");
    const testSend = $("testUploadSend");
    let testSelection;
    document.querySelectorAll("[data-test-upload]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (testSend.disabled) return;
        const game = btn.dataset.testUpload;
        const selected = state.board?.games?.[game]?.submission;
        if (!selected?.archive) return;
        if (testSelection?.game !== game) testAgent.value = "";
        testSelection = {game, draft_id: selected.id, bundle_sha256: selected.bundle_sha256};
        $("testUploadSelection").textContent = `${game.toUpperCase()} · ${selected.name} · admission check only`;
        testKey.value = "";
        testResult.textContent = "";
        testDialog.showModal();
        testKey.focus();
      });
    });
    $("testUploadClose").addEventListener("click", () => testDialog.close());
    testDialog.addEventListener("close", () => { testKey.value = ""; });
    testForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!testSelection || testSend.disabled) return;
      const body = JSON.stringify({...testSelection, api_key: testKey.value.trim(), agent_id: testAgent.value.trim()});
      testKey.value = "";
      testSend.disabled = true;
      testResult.textContent = "Uploading the ZIP for admission…";
      try {
        const response = await fetch(`/api/games/${testSelection.game}/test-upload`, {
          method: "POST", headers: {"Content-Type": "application/json"}, body,
        });
        const result = await response.json();
        if (!response.ok) {
          testResult.textContent = result.error || "Test upload failed.";
          return;
        }
        testAgent.value = result.agent_id;
        testResult.textContent = `Admission ${result.admission} · bundle ${result.submission_id}`;
        toast(`Test upload admission ${result.admission}.`, result.admission === "passed" ? "ok" : "warn");
      } catch {
        testResult.textContent = "Could not confirm the test upload.";
      } finally {
        testSend.disabled = false;
      }
    });
    $("clearFilters").addEventListener("click", () => {
      $("filters").querySelector('[data-filter="all"]').click();
      $("search").value = ""; state.query = ""; renderFeed(0);
    });
    $("search").addEventListener("input", (e) => { state.query = e.target.value.trim().toLowerCase(); state.sigs.clear(); renderFeed(0); });

    $("feed").addEventListener("scroll", () => {
      const atTop = $("feed").scrollTop < 40;
      state.follow = atTop;
      $("autoBtn").setAttribute("aria-pressed", String(atTop));
      if (atTop) { state.pending = 0; $("jumpBtn").hidden = true; }
    });
    $("autoBtn").addEventListener("click", () => {
      state.follow = !state.follow;
      $("autoBtn").setAttribute("aria-pressed", String(state.follow));
      if (state.follow) { $("feed").scrollTop = 0; state.pending = 0; $("jumpBtn").hidden = true; }
      Sound.play("tick");
    });
    $("jumpBtn").addEventListener("click", () => {
      state.follow = true; state.pending = 0; $("jumpBtn").hidden = true;
      $("autoBtn").setAttribute("aria-pressed", "true");
      $("feed").scrollTop = 0;
    });

    $("feed").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-toggle]");
      if (!btn) return;
      const key = btn.dataset.toggle;
      const laneEl = btn.closest(".lane");
      const open = !laneEl.classList.contains("open");
      laneEl.classList.toggle("open", open);
      if (open) { state.open.add(key); state.open.delete(key + ":closed"); }
      else { state.open.delete(key); state.open.add(key + ":closed"); }
      Sound.play("tick");
    });

    $("soundBtn").addEventListener("click", () => {
      Sound.on = !Sound.on;
      localStorage.setItem("pitwall.sound", Sound.on ? "on" : "off");
      $("soundBtn").setAttribute("aria-pressed", String(Sound.on));
      $("soundBtn").title = Sound.on ? "Event sound on" : "Event sound muted";
      if (Sound.on) { Sound.init(); Sound.play("think"); }
      toast(Sound.on ? "Event sound on." : "All sound muted.", Sound.on ? "ok" : "warn");
    });
    $("soundBtn").setAttribute("aria-pressed", String(Sound.on));
    $("soundBtn").title = Sound.on ? "Event sound on" : "Event sound muted";

    $("sendBtn").addEventListener("click", () => send());
    $("stopBtn").addEventListener("click", stop);
    $("prompt").addEventListener("keydown", (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "Enter") { e.preventDefault(); send(); }
    });
    $("suggests").addEventListener("click", (e) => {
      const btn = e.target.closest(".suggest");
      if (!btn) return;
      $("prompt").value = btn.textContent;
      $("prompt").focus();
      Sound.play("tick");
    });
    $("chatLog").addEventListener("click", (e) => {
      const copy = e.target.closest("[data-copy]");
      if (copy) {
        const m = state.chat.find((x) => x.id === copy.dataset.copy);
        if (!m) return;
        const text = (m.thinking ? `REASONING\n${m.thinking}\n\nREPLY\n` : "") + m.content;
        (navigator.clipboard?.writeText(text) ?? Promise.reject())
          .then(() => toast("Copied to clipboard.", "ok"))
          .catch(() => {
            const ta = document.createElement("textarea");
            ta.value = text; document.body.appendChild(ta); ta.select();
            try { document.execCommand("copy"); toast("Copied to clipboard.", "ok"); }
            catch { toast("Copy blocked by the browser.", "bad"); }
            ta.remove();
          });
        return;
      }
      const regen = e.target.closest("[data-regen], [data-nothink]");
      if (regen) {
        const direct = regen.hasAttribute("data-nothink");
        const idx = state.chat.findIndex((x) => x.id === (regen.dataset.regen || regen.dataset.nothink));
        if (idx < 0) return;
        const preceding = state.chat.slice(0, idx).filter((m) => m.role === "user").pop();
        state.chat = state.chat.slice(0, idx);
        if (direct) {
          settings.think = false; save();
          const sw = $("thinkSw"); sw.classList.remove("is-on"); sw.setAttribute("aria-checked", "false");
          updateContextSize();
          toast("Thinking off for a direct answer.", "warn");
        }
        saveChat(); renderChat();
        if (preceding) send(preceding.content);
      }
    });
    $("clearChat").addEventListener("click", () => {
      if (!state.chat.length) { toast("The lane is already empty.", "warn"); return; }
      const snapshot = state.chat.slice();
      state.chat = []; saveChat(); renderChat();
      toast("Conversation cleared.", "warn", { label: "Undo", fn: () => { state.chat = snapshot; saveChat(); renderChat(); toast("Conversation restored.", "ok"); } });
    });
    $("exportBtn").addEventListener("click", () => {
      const name = exportChat("md");
      if (name) toast(`Saved ${name}`, "ok", {
        label: "JSON",
        fn: () => { const n = exportChat("json"); if (n) toast(`Saved ${n}`, "ok"); },
      });
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && state.sending) { stop(); return; }
      if (e.key === "/" && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) {
        e.preventDefault(); $("search").focus();
      }
    });
    document.addEventListener("pointerdown", () => Sound.init(), { once: true });
  }

  /* ── boot ── */
  function boot() {
    wire();
    renderChat();
    updateContextSize();
    loadContext();
    pollBoard();
    pollFeed();
    setInterval(pollBoard, 4000);
    setInterval(pollFeed, 2000);
    setInterval(tickElapsed, 1000);
    setInterval(loadContext, 30000);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
