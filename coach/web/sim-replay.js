'use strict';

const byId = id => document.getElementById(id);
const seconds = value => `${value.toFixed(2)} s`;
const signedSeconds = value => `${value < 0 ? '−' : '+'}${seconds(Math.abs(value))}`;
const percent = value => Number.isFinite(value) ? `${Math.round(value * 100)}%` : '—';
const titleCase = value => value ? value[0].toUpperCase() + value.slice(1) : 'Unknown weather';
const params = new URLSearchParams(location.search);
const selection = params.get('ghost') || '';
const compareGhost = params.get('compare') === '1';
const winnerOnly = params.get('view') === 'winner';
const proposalSelected = params.get('proposal') === 'latest';
const comparisonSelected = params.get('winners');
const currentComparison = comparisonSelected === 'current';
const currentMatch = currentComparison ? params.get('match') : null;
const singaporeTime = new Intl.DateTimeFormat('en-SG', { timeZone:'Asia/Singapore', month:'short',
  day:'numeric', hour:'2-digit', minute:'2-digit', second:'2-digit', hour12:false });
let lastComparison;

function frameAt(samples, time) {
  let low = 0;
  let high = samples.length - 1;
  while (low < high) {
    const middle = Math.ceil((low + high) / 2);
    if (samples[middle][0] <= time) low = middle;
    else high = middle - 1;
  }
  return low;
}

function stationTime(run, lap, station, trackLength) {
  if (station === 0) return lap === 1 ? 0 : run.result.lap_crossings_s[lap - 2];
  if (station === trackLength) return run.result.lap_crossings_s[lap - 1];
  const { samples } = run;
  const first = samples[0];
  const gridApproach = lap === 1 && first?.[0] <= .2 && first[5] === 1 && first[4] > trackLength / 2;
  const lapStart = gridApproach ? samples.findIndex(row => row[5] !== 1 || row[4] <= trackLength / 2) : 0;
  if (lapStart < 0) return null;
  const index = samples.findIndex((row, i) => i > lapStart && row[5] === lap && samples[i - 1][5] === lap
    && samples[i - 1][4] < station && row[4] >= station && row[0] > samples[i - 1][0] && row[0] - samples[i - 1][0] <= .3);
  if (index < 0) return null;
  const before = samples[index - 1];
  const after = samples[index];
  const fraction = (station - before[4]) / (after[4] - before[4]);
  return before[0] + fraction * (after[0] - before[0]);
}

function startReplay(data) {
  const { baseline, candidate, ghost, centreline, proposal } = data;
  const ghostOnly = data.mode === 'winner';
  const differentRace = !ghostOnly && data.record && data.record.match_id !== data.source_match_id;
  let sector = data.sector || [];
  let sectorWindow = data.sector_m;
  const runs = ghostOnly ? [ghost] : [baseline, candidate, ghost];
  const telemetryIds = ghostOnly ? ['telemetry-ghost'] : ['telemetry-baseline', 'telemetry-candidate', 'telemetry-ghost'];
  const recordedRuns = runs.filter(Boolean);
  const raceEnd = Math.max(...recordedRuns.map(run => run.result.elapsed_s));
  const baselineLapFour = baseline?.result.lap_crossings_s[2];
  const candidateLapFour = candidate?.result.lap_crossings_s[2];
  const margin = data.winner_flag_s - data.estimated_official_lap_four_start_s;
  const showBaseline = byId('replay-show-baseline');
  const telemetryGrid = byId('replay-telemetry');
  const baselineVisible = () => !!baseline && (!data.current_comparison || showBaseline.checked);
  function syncBaseline() {
    byId('replay-baseline-legend').hidden = !baselineVisible();
    byId('telemetry-baseline').hidden = !baselineVisible();
    telemetryGrid.classList.toggle('current-and-ghost', !baselineVisible());
  }
  if (ghostOnly) {
    byId('replay-player').classList.add('ghost-only');
    document.querySelectorAll('[data-sim-only]').forEach(element => { element.hidden = true; });
    byId('replay-title').textContent = `${titleCase(data.track)} winner ghost`;
    byId('replay-weather').textContent = titleCase(data.record.weather) +
      (data.missingComparison ? ' · No Mac sim replay saved for this race' : '');
    byId('replay-finish-label').textContent = 'AGX winner finish';
    byId('replay-finish').textContent = `${ghost.result.completed_laps} laps · ${seconds(ghost.result.elapsed_s)}`;
  } else {
    byId('replay-title').textContent = data.current_comparison ? `${titleCase(data.track)} · Current build vs winner` :
      proposal ? `${titleCase(data.track)} ${data.saved_preview ? 'saved ' : ''}harness proposal replay` : `${titleCase(data.track)} Mac sim replay`;
    byId('replay-weather').textContent = data.weather;
    if (baseline) byId('legend-baseline').textContent = baseline.label;
    byId('legend-candidate').textContent = candidate.label;
    if (data.sector_label) byId('legend-sector').textContent = data.sector_label;
    byId('replay-crossings').textContent = `${Number.isFinite(baselineLapFour) ? seconds(baselineLapFour) : 'Unreached'} → ${Number.isFinite(candidateLapFour) ? seconds(candidateLapFour) : 'Unreached'}`;
    byId('replay-margin').textContent = Number.isFinite(data.estimated_official_lap_four_start_s)
      ? `${seconds(Math.abs(margin))} ${margin >= 0 ? 'before' : 'after'}` : 'Unavailable';
    const overlap = data.same_sim_trace ? ` · ${baseline.label} and ${candidate.label} overlap` : '';
    const end = candidate.result.end || 'finished';
    const outcome = end === 'finished' && candidate.result.clean ? 'clean finish' : end.replaceAll('_', ' ');
    byId('replay-finish').textContent = `${candidate.result.completed_laps} laps · ${outcome}${overlap}`;
  }
  if (proposal) {
    const note = byId('replay-proposal-note');
    const verdict = proposal.verdict.ok ? 'Harness test passed' : 'Harness test stopped';
    const through = candidate.result.recorded_weather_through_s;
    const heldWeather = candidate.result.elapsed_s > through ? ` The sim held the last recorded weather after ${seconds(through)}.` : '';
    const saved = data.saved_preview ? `Replay unavailable for ${data.saved_preview.requested_name}. Showing the saved preview for ${proposal.name}. ` : '';
    const winnerStatus = ghost ? '' : ' The source race has no verified winner finish.';
    note.textContent = `${saved}${verdict} · ${proposal.verdict.reason} The playback below is a separate solo preview.${winnerStatus}${heldWeather}`;
    note.hidden = false;
    byId('replay-margin-card').hidden = true;
    byId('replay-margin-note').hidden = true;
  }
  const sourceMatch = data.record?.match_id || (proposal ? data.source_match_id : null);
  if (sourceMatch) {
    const source = byId('replay-source');
    source.href = `https://agx.cool/#/matches/${encodeURIComponent(sourceMatch)}`;
    source.hidden = false;
  }
  if (differentRace) {
    byId('replay-margin-card').hidden = true;
    byId('replay-margin-note').hidden = true;
    byId('replay-ghost-note').textContent = `The ghost is from a separate AGX race · ${titleCase(data.record.weather)}.`;
  }
  if (data.current_comparison) {
    byId('replay-margin-card').hidden = true;
    byId('replay-margin-note').hidden = true;
    const link = byId('replay-overlay');
    link.href = `${gapMapsURL}&case=${encodeURIComponent(data.record.match_id)}`;
    link.textContent = 'Back to gap maps';
    link.hidden = false;
    byId('replay-baseline-toggle').hidden = !baseline;
    syncBaseline();
    showBaseline.addEventListener('change', () => { syncBaseline(); render(); });
    byId('replay-crossings').textContent = Number.isFinite(candidateLapFour) ? seconds(candidateLapFour) : 'Unreached';
    byId('replay-finish').textContent = `${candidate.result.completed_laps} laps · ${seconds(candidate.result.elapsed_s)}`;
  }
  const flag = byId('replay-flag');
  if (ghost) {
    byId('legend-ghost').textContent = `AGX winner · ${ghost.label}`;
    byId('replay-ghost-legend').hidden = false;
    byId('telemetry-ghost').hidden = false;
    byId('replay-ghost-note').hidden = false;
    byId('replay-telemetry').classList.add('has-ghost');
    flag.hidden = false;
    const laps = Math.min(...recordedRuns.map(run => run.result.completed_laps));
    const crossings = recordedRuns.map(run => run.result.lap_crossings_s[laps - 1]);
    if (!ghostOnly && crossings.every(Number.isFinite)) {
      const gap = elapsed => {
        const value = elapsed - ghost.result.lap_crossings_s[laps - 1];
        return `${value < 0 ? '−' : '+'}${seconds(Math.abs(value))}`;
      };
      const pace = byId('replay-winner-pace');
      const result = data.current_comparison ? gap(candidate.result.lap_crossings_s[laps - 1]) :
        `${gap(crossings[0])} → ${gap(crossings[1])}`;
      pace.textContent = `After ${laps} ${laps === 1 ? 'lap' : 'laps'} vs ${ghost.label} · ${result}`;
      pace.hidden = false;
    }
    const target = data.finish_target;
    if (!ghostOnly && !differentRace && target && target.winner_s === ghost.result.elapsed_s && target.laps === ghost.result.completed_laps) {
      const [lower, upper] = target.bounds_s;
      const elapsed = candidate.result.elapsed_s;
      let outcome = 'Clean full finish required';
      if (candidate.result.clean && candidate.result.end === 'finished' && candidate.result.completed_laps === target.laps) {
        outcome = elapsed < lower ? `${seconds(lower - elapsed)} below range` :
          elapsed > upper ? `${seconds(elapsed - upper)} above range` : 'Within range';
      }
      const finishTarget = byId('replay-finish-target');
      finishTarget.textContent = `${target.laps}-lap target · ${lower.toFixed(2)}–${seconds(upper)} · ${outcome}`;
      finishTarget.hidden = false;
    }
  }
  byId('replay-player').hidden = false;

  const canvas = byId('replay-track');
  if (ghost) canvas.setAttribute('aria-label', ghostOnly ? 'Track map with the AGX winner ghost.' :
    'Track map with the baseline, candidate and AGX winner.');
  const slider = byId('replay-position');
  const play = byId('replay-play');
  const rate = byId('replay-rate');
  const clock = byId('replay-clock');
  const align = byId('replay-align');
  const alignNote = byId('replay-aligned-note');
  const gapSection = byId('replay-gap-section');
  const gapSections = ghost && !differentRace ? data.gap_sections || [] : [];
  const sectionBounds = stations => data.comparison_lap && stations ? runs.map(run => run ? stations.map(station =>
    stationTime(run, data.comparison_lap, station, data.track_length_m)) : [null, null]) : [];
  const canAlign = times => times.length && times.every((pair, index) => !runs[index] || (index === 0 && data.current_comparison) ||
    (pair.every(Number.isFinite) && pair[1] > pair[0]));
  const formatStations = ([start, end]) => `${Math.round(start).toLocaleString()}–${Math.round(end).toLocaleString()} m`;
  let bounds = sectionBounds(sectorWindow);
  function renderSplit() {
    if (!canAlign(bounds)) return;
    align.hidden = false;
    byId('replay-margin-label').textContent = `Lap ${data.comparison_lap} section split`;
    const splits = bounds.map(([start, end]) => end - start);
    byId('replay-margin').textContent = data.current_comparison
      ? `${seconds(splits[1])} sim · ${seconds(splits[2])} winner · ${signedSeconds(splits[1] - splits[2])}`
      : splits.slice(0, 2).map(seconds).join(' → ');
    byId('replay-margin-card').hidden = false;
    byId('replay-margin-note').hidden = true;
  }
  renderSplit();

  const ctx = canvas.getContext('2d');
  const style = getComputedStyle(document.documentElement);
  const color = name => style.getPropertyValue(name).trim();
  const carColors = [color('--info'), color('--signal'), color('--violet')];
  let transform, trackPath, sectorPath, width, height;
  let playing = false;
  let time = 0;
  let finishTime = raceEnd;
  let aligned = false;
  let lastFrame = 0;
  let animation = null;

  function pathFor(points, closed = false) {
    const path = new Path2D();
    points.forEach(([x, y], index) => {
      const [px, py] = transform(x, y);
      if (index === 0) path.moveTo(px, py);
      else path.lineTo(px, py);
    });
    if (closed) path.closePath();
    return path;
  }

  function render() {
    if (!transform) return;
    ctx.clearRect(0, 0, width, height);
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.strokeStyle = '#364244';
    ctx.lineWidth = 8;
    ctx.stroke(trackPath);
    ctx.strokeStyle = '#687477';
    ctx.lineWidth = 1;
    ctx.stroke(trackPath);
    ctx.strokeStyle = color('--amber');
    ctx.lineWidth = 4;
    ctx.stroke(sectorPath);

    for (const [index, run] of runs.entries()) {
      if (!run || (!ghostOnly && index === 0 && (!baselineVisible() ||
        (aligned && bounds[0].some(value => !Number.isFinite(value)))))) continue;
      const telemetry = byId(telemetryIds[index]);
      const official = run.kind === 'official_winner';
      const runTime = aligned ? bounds[index][0] + time : time;
      const frame = frameAt(run.samples, runTime);
      const [sampleTime, x, y, speed, station, sampledLap, wetness, throttle, brake] = run.samples[frame];
      const crossings = run.result.lap_crossings_s;
      const lap = crossings.length === run.result.completed_laps ?
        1 + crossings.filter(crossing => crossing <= runTime).length : sampledLap;
      const finished = runTime >= run.result.elapsed_s;
      const next = run.samples[frame + 1];
      const fraction = next && next[0] > sampleTime ? Math.max(0, Math.min(1, (runTime - sampleTime) / (next[0] - sampleTime))) : 0;
      const [px, py] = next ? transform(x + fraction * (next[1] - x), y + fraction * (next[2] - y)) : transform(x, y);
      const speedAtTime = next ? speed + fraction * (next[3] - speed) : speed;
      const stationAtTime = next && next[5] === sampledLap ? station + fraction * (next[4] - station) : station;
      const carColor = official ? carColors[2] : carColors[index];
      ctx.strokeStyle = carColor;
      ctx.lineWidth = 2.5;
      const trail = run.samples.slice(Math.max(0, frame - 12), frame + 1);
      if (official) ctx.setLineDash([4, 5]);
      ctx.stroke(pathFor(trail.map(row => [row[1], row[2]])));
      ctx.setLineDash([]);
      ctx.fillStyle = carColor;
      ctx.beginPath();
      if (official) {
        ctx.moveTo(px, py - 7);
        ctx.lineTo(px + 7, py);
        ctx.lineTo(px, py + 7);
        ctx.lineTo(px - 7, py);
        ctx.closePath();
        ctx.stroke();
      } else {
        ctx.arc(px, py, index === 0 ? 7 : 4, 0, Math.PI * 2);
        if (index === 0) ctx.stroke();
        else ctx.fill();
      }
      const label = official ? `Winner · ${run.label}` : run.label;
      const split = aligned ? ` · split ${seconds(bounds[index][1] - bounds[index][0])}` : '';
      telemetry.textContent = finished ? `${label} · ${run.result.completed_laps} laps · ${seconds(run.result.elapsed_s)}` :
        `${label}${split} · Lap ${lap} · ${speedAtTime.toFixed(1)} m/s · ${Math.round(stationAtTime)} m · Wet ${percent(wetness)} · Throttle ${percent(throttle)} · Brake ${percent(brake)}`;
    }
    slider.value = time.toFixed(1);
    clock.textContent = `${aligned ? 'Corner ' : ''}${seconds(time)} / ${seconds(finishTime)}`;
  }

  function resize() {
    ({ width, height } = canvas.getBoundingClientRect());
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    const points = aligned ? sector : centreline;
    const xs = points.map(point => point[0]);
    const ys = points.map(point => point[1]);
    const lowX = Math.min(...xs);
    const highX = Math.max(...xs);
    const lowY = Math.min(...ys);
    const highY = Math.max(...ys);
    const padding = aligned ? 90 : 0;
    const scale = Math.min((width - 48) / (highX - lowX + padding), (height - 48) / (highY - lowY + padding));
    const midX = (highX + lowX) / 2;
    const midY = (highY + lowY) / 2;
    transform = (x, y) => [width / 2 + (x - midX) * scale, height / 2 - (y - midY) * scale];
    trackPath = pathFor(centreline, true);
    sectorPath = pathFor(sector);
    render();
  }

  function advance(now) {
    if (!playing) return;
    if (lastFrame) time = Math.min(finishTime, time + Math.min((now - lastFrame) / 1000, 0.12) * Number(rate.value));
    lastFrame = now;
    render();
    if (time < finishTime) animation = requestAnimationFrame(advance);
    else {
      playing = false;
      animation = null;
      play.textContent = 'Replay';
    }
  }

  play.addEventListener('click', () => {
    playing = !playing;
    play.textContent = playing ? 'Pause' : 'Play';
    if (!playing) {
      cancelAnimationFrame(animation);
      animation = null;
      return;
    }
    if (time >= finishTime) time = 0;
    lastFrame = 0;
    animation = requestAnimationFrame(advance);
  });

  function seek(value) {
    playing = false;
    cancelAnimationFrame(animation);
    animation = null;
    play.textContent = 'Play';
    time = value;
    render();
  }

  function mode(compare) {
    aligned = compare;
    align.setAttribute('aria-pressed', String(compare));
    align.textContent = compare ? 'Return to race clock' : (gapSections.length ? 'Compare section' : 'Compare corner exits');
    alignNote.hidden = !compare;
    if (compare) alignNote.textContent = `Lap ${data.comparison_lap} · ${formatStations(sectorWindow)}. Each car starts this view at the same track point.`;
    const splitTimes = bounds.slice(data.current_comparison ? 1 : 0).map(([start, end]) => end - start);
    finishTime = compare ? Math.max(...splitTimes) + 1 : raceEnd;
    slider.max = finishTime.toFixed(1);
  }

  function seekRace(value) {
    const zoomed = aligned;
    mode(false);
    seek(value);
    if (zoomed) resize();
  }

  function compareCorner() {
    mode(true);
    rate.value = '1';
    seek(0);
    resize();
  }

  if (gapSections.length) {
    gapSection.add(new Option(data.current_comparison ? 'Selected section' : 'Tested section', ''));
    if (data.current_comparison) byId('replay-gap-picker').querySelector('label').textContent = `Track section · Lap ${data.comparison_lap}`;
    for (const [index, row] of gapSections.entries()) {
      if (!canAlign(sectionBounds(row.station_m))) continue;
      const gap = signedSeconds(data.current_comparison ? row.laps.find(passage => passage.lap === data.comparison_lap).gap_s : row.gap_s);
      gapSection.add(new Option(`${formatStations(row.station_m)} · ${gap}`, String(index)));
    }
    byId('replay-gap-picker').hidden = false;
    gapSection.addEventListener('change', () => {
      const row = gapSection.value === '' ? data : gapSections[Number(gapSection.value)];
      sectorWindow = row.station_m || data.sector_m;
      sector = row.sector;
      bounds = sectionBounds(sectorWindow);
      byId('legend-sector').textContent = row.sector_label || formatStations(sectorWindow);
      renderSplit();
      compareCorner();
    });
  }

  mode(false);
  slider.addEventListener('input', () => seek(Number(slider.value)));
  if (!ghostOnly) {
    const sectorButton = byId('replay-sector');
    if (gapSections.length || proposal) sectorButton.textContent = 'Jump to section';
    sectorButton.hidden = !sectorWindow;
    sectorButton.addEventListener('click', () => {
      const [start, end] = sectorWindow;
      const [low, high] = proposal?.target.wetness || [.05, 1];
      const frame = candidate.samples.find(row => start <= row[4] && row[4] <= end &&
        (gapSections.length ? row[5] === data.comparison_lap : low <= row[6] && row[6] <= high &&
          (!proposal?.target.laps || proposal.target.laps.includes(row[5] - 1))));
      if (frame) seekRace(frame[0]);
    });
    byId('replay-lap').addEventListener('click', () => {
      const crossing = candidateLapFour ?? baselineLapFour;
      if (Number.isFinite(crossing)) seekRace(crossing);
    });
  }
  if (ghost) flag.addEventListener('click', () => seekRace(ghost.result.elapsed_s));
  align.addEventListener('click', () => {
    if (aligned) seekRace(bounds[1][0] + time);
    else compareCorner();
  });
  new ResizeObserver(resize).observe(canvas);
  if (window.location.hash === '#corner' && !align.hidden) compareCorner();
  else resize();
}

function startPicker(catalog) {
  const select = byId('replay-ghost-select');
  select.add(new Option('Mac sim comparison', ''));
  select.add(new Option('Latest harness proposal', 'proposal'));
  select.add(new Option('Current results vs AGX winners', 'current-winners'));
  select.add(new Option('v53 vs AGX winners', 'v53-winners'));
  const latest = new Option(catalog.latest
    ? `Latest AGX winner · ${titleCase(catalog.latest.track)} · ${titleCase(catalog.latest.weather)}`
    : 'Latest AGX winner · replay unavailable', 'latest');
  latest.disabled = !catalog.latest;
  select.add(latest);
  for (const track of catalog.tracks) {
    const group = document.createElement('optgroup');
    group.label = titleCase(track);
    for (const weather of catalog.weather) {
      const records = catalog.best.filter(record => record.track === track && record.weather === weather);
      if (!records.length) {
        const unavailable = new Option(`${titleCase(weather)} · no saved replay`, '');
        unavailable.disabled = true;
        group.append(unavailable);
      }
      for (const record of records) {
        const option = new Option(`${titleCase(weather)} · ${record.laps} laps · ${seconds(record.elapsed_s)} · ${record.label}`, record.match_id);
        group.append(option);
      }
    }
    select.append(group);
  }
  select.value = currentComparison ? 'current-winners' : comparisonSelected === 'v53' ? 'v53-winners' : proposalSelected ? 'proposal' : selection;
  select.addEventListener('change', () => {
    if (select.value === 'current-winners') return location.assign('/sim-replay.html?winners=current');
    if (select.value === 'v53-winners') return location.assign('/sim-replay.html?winners=v53');
    if (select.value === 'proposal') return location.assign('/sim-replay.html?proposal=latest');
    location.assign(select.value ? `/sim-replay.html?ghost=${encodeURIComponent(select.value)}` : '/sim-replay.html');
  });
  byId('replay-ghost-picker').hidden = false;
}

fetch('/api/racing-winner-ghosts').then(response => {
  if (response.ok) return response.json().then(startPicker);
}).catch(() => {});

async function loadReplay(query = {}) {
  const response = await fetch(`/api/racing-sim-replay?${new URLSearchParams(query)}`);
  if (!response.ok) throw new Error(query.ghost ? 'This AGX winner replay is unavailable.' : 'The Mac sim replay is unavailable.');
  return response.json();
}

async function showWinnerComparison() {
  byId('replay-title').textContent = currentComparison ? 'Current results vs AGX winners' : 'v53 vs AGX winners';
  const response = await fetch(currentComparison ? '/api/racing-current-comparison' : '/api/racing-v53-winner-comparison',
    { signal: AbortSignal.timeout(10000) });
  if (!response.ok) throw new Error('The winner comparison is unavailable.');
  const report = await response.json();
  if (currentComparison) {
    const key = JSON.stringify(report);
    if (key === lastComparison) return;
    lastComparison = key;
    const measured = report.cases.filter(row => row.sim).length;
    byId('replay-weather').textContent = [report.build_name, report.release_label,
      `${measured}/${report.cases.length} recorded conditions measured`,
      Number.isInteger(report.matrix_clean) && `${report.matrix_clean}/18 standard checks passed`,
      `${report.recorded_clean} clean recorded finishes`, `${report.within_target} within ±${report.target_gap_s} s`]
      .filter(Boolean).join(' · ');
    byId('comparison-result-label').textContent = report.local_candidate ? 'Local candidate' : 'AGX build in Mac sim';
    byId('comparison-gain-label').textContent = `Gain vs ${report.reference_label || 'previous build'}`;
    byId('comparison-gain-label').hidden = !report.reference_label;
    byId('comparison-replay-label').hidden = false;
    byId('comparison-note').textContent = 'Solo Mac sims use the winner’s recorded weather. The tab queues missing replays one at a time while open.';
    byId('comparison-official').hidden = !report.official;
    if (report.official) {
      const race = report.official;
      const link = byId('comparison-official-link');
      link.href = `https://agx.cool/#/matches/${encodeURIComponent(race.match_id)}`;
      link.textContent = ['Latest official result', race.track && titleCase(race.track), race.weather && titleCase(race.weather),
        Number.isInteger(race.position) && `P${race.position}`, Number.isInteger(race.laps) && `${race.laps} laps`,
        Number.isFinite(race.gap_s) && `${signedSeconds(race.gap_s)} to winner`].filter(Boolean).join(' · ');
    }
  } else {
    const measured = report.cases.filter(row => row.sim).length;
    const saved = report.cases.filter(row => row.winner).length;
    const active = singaporeTime.format(new Date(report.active_from));
    const official = report.official_races.length ? `${report.official_races.length} official v53 races observed` :
      `First eligible AGX round ${active} SGT · no official v53 result yet`;
    byId('replay-weather').textContent = `${report.name} · ${measured}/${saved} saved winner cases measured · ${official}`;
  }

  const filter = byId('comparison-track');
  const body = byId('comparison-cases');
  const pendingText = { queued:'Waiting for sim slot', running:'Sim requested', no_winner:'No saved four-lap winner',
    no_archive:'Exact build ZIP unavailable locally',
    no_weather:'Recorded weather unavailable', unavailable:'Sim result unavailable' };
  function renderCases() {
    body.replaceChildren();
    for (const row of report.cases) {
      if (filter.value && filter.value !== row.track) continue;
      const { winner, sim } = row;
      const tr = body.insertRow();
      const circuit = document.createElement('th');
      circuit.scope = 'row';
      circuit.textContent = titleCase(row.track);
      tr.append(circuit);
      tr.insertCell().textContent = titleCase(row.weather);
      tr.insertCell().textContent = sim ? seconds(sim.elapsed_s) : '—';
      const reference = tr.insertCell();
      reference.textContent = winner ? seconds(winner.elapsed_s) : '—';
      if (winner) {
        const link = document.createElement('a');
        link.href = `https://agx.cool/#/matches/${encodeURIComponent(winner.match_id)}`;
        link.textContent = winner.label;
        reference.append(link);
      }
      tr.insertCell().textContent = Number.isFinite(sim?.gap_s) ? signedSeconds(sim.gap_s) : '—';
      if (currentComparison && report.reference_label) tr.insertCell().textContent = Number.isFinite(row.gain_s) ? signedSeconds(row.gain_s) : '—';
      const outcome = tr.insertCell();
      if (!sim) {
        outcome.textContent = pendingText[row.state];
      } else {
        const end = sim.end === 'finished' ? (sim.clean ? 'clean finish' : 'finish with incident') : sim.end.replaceAll('_', ' ');
        outcome.textContent = `${sim.completed_laps} laps · ${end}`;
        const event = sim.events?.[0];
        if (event) {
          const note = document.createElement('small');
          note.className = 'comparison-case-note';
          const station = Number.isFinite(event.s_m) ? ` at ${Math.round(event.s_m).toLocaleString()} m` : '';
          note.textContent = `${titleCase(event.kind.replaceAll('_', ' '))}${station}`;
          outcome.append(note);
        }
        if (sim.held_weather_tail_s > 0) {
          const note = document.createElement('small');
          note.className = 'comparison-case-note';
          note.textContent = `Last weather held for ${seconds(sim.held_weather_tail_s)}`;
          outcome.append(note);
        }
      }
      if (currentComparison && winner?.playable) {
        const link = document.createElement('a');
        link.href = `/sim-replay.html?${sim ? 'winners=current&match=' : 'view=winner&ghost='}${encodeURIComponent(winner.match_id)}`;
        link.textContent = sim ? 'Watch replay' : 'Watch winner';
        link.setAttribute('aria-label', `Watch ${titleCase(row.track)} ${titleCase(row.weather)} ${sim ? 'comparison' : 'winner'} replay`);
        tr.insertCell().append(link);
      } else if (currentComparison) tr.insertCell().textContent = '—';
    }
  }
  filter.onchange = renderCases;
  renderCases();
  byId('winner-comparison').hidden = false;
  if (currentComparison) startGapInspector(report);
  if (!currentComparison && !report.finished) window.setTimeout(() => showWinnerComparison().catch(() => {}), 5000);
}

async function refreshCurrentComparison() {
  const status = byId('comparison-live-status');
  try {
    if (!document.hidden) {
      await showWinnerComparison();
      status.textContent = `Auto-refreshes every 15 s · Last checked ${singaporeTime.format(new Date())} SGT`;
      status.hidden = false;
    }
  } catch (error) {
    if (lastComparison) {
      status.textContent = 'Refresh unavailable. Showing the last loaded results.';
    } else {
      byId('replay-weather').textContent = `${error.message} Retrying automatically.`;
    }
  } finally {
    window.setTimeout(refreshCurrentComparison, 15000);
  }
}

async function loadSelection() {
  if (currentMatch) {
    const replay = await loadCurrentReplay(currentMatch);
    const { length, sections } = measureRaceSections(replay);
    const section = (params.has('section') && sections.find(row => row.station_m[0] === Number(params.get('section')))) || sections[0];
    if (!section) return startReplay(replay);
    const passage = section.laps.find(row => row.lap === Number(params.get('lap'))) ||
      section.laps.reduce((a, b) => a.gap_s >= b.gap_s ? a : b);
    return startReplay({ ...replay, track_length_m: length, comparison_lap: passage.lap,
      gap_sections: sections.filter(row => row.laps.some(lap => lap.lap === passage.lap)),
      sector: section.sector, sector_m: section.station_m, sector_label: gapStations(section.station_m) });
  }
  if (currentComparison) return refreshCurrentComparison();
  if (comparisonSelected === 'v53') return showWinnerComparison();
  if (proposalSelected) {
    byId('replay-title').textContent = 'Harness proposal replay';
    byId('replay-weather').textContent = 'Preparing the latest tested proposal…';
    const response = await fetch('/api/racing-proposal-replay', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
    });
    const replay = await response.json();
    if (!response.ok) throw new Error(replay.error || 'The proposal replay is unavailable.');
    return startReplay(replay);
  }
  if (!selection) return startReplay(await loadReplay());
  const winner = await loadReplay({ ghost: selection });
  const link = byId('replay-overlay');
  const url = `/sim-replay.html?ghost=${encodeURIComponent(selection)}`;
  const matched = await loadReplay({ sim_match: winner.record.match_id }).catch(() => null);
  if (matched?.track?.toLowerCase() === winner.track && matched.winner_flag_s === winner.record.elapsed_s) {
    link.href = winnerOnly ? url : `${url}&view=winner`;
    link.textContent = winnerOnly ? 'Compare with Mac sim' : 'Watch winner only';
    link.hidden = false;
    return startReplay(winnerOnly ? winner : { ...matched, record: winner.record, ghost: winner.ghost });
  }
  if (winnerOnly) return startReplay(winner);
  const sim = await loadReplay().catch(() => null);
  if (sim?.track?.toLowerCase() !== winner.track) return startReplay({ ...winner, missingComparison: true });
  link.href = compareGhost ? url : `${url}&compare=1`;
  link.textContent = compareGhost ? 'Watch winner only' : 'Overlay on a different Mac sim run';
  link.hidden = false;
  if (!compareGhost) return startReplay({ ...winner, missingComparison: true });
  return startReplay({ ...sim, record: winner.record, ghost: winner.ghost });
}

loadSelection().catch(error => {
  byId('replay-weather').textContent = error.message;
});
