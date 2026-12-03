'use strict';

const gapSectionSize = 250;
const gapMapsURL = '/sim-replay.html?winners=current';
const gapStations = ([start, end]) => `${Math.round(start).toLocaleString()}–${Math.round(end).toLocaleString()} m`;

async function loadCurrentReplay(match, expectedBuild) {
  const url = `/api/racing-current-comparison?${new URLSearchParams({ match })}`;
  const response = await fetch(url);
  if (!response.ok) throw new Error('The saved Mac sim or winner replay is unavailable.');
  const replay = await response.json();
  if (expectedBuild && replay.candidate.sha256 !== expectedBuild) throw new Error('The current build changed.');
  return replay;
}

function measureRaceSections(data) {
  const centreline = data.centreline;
  const points = [...centreline, centreline[0]];
  const cumulative = [0];
  for (let i = 1; i < points.length; i++) {
    const [x, y] = points[i];
    const [previousX, previousY] = points[i - 1];
    cumulative.push(cumulative[i - 1] + Math.hypot(x - previousX, y - previousY));
  }
  const length = data.track_length_m ?? cumulative.at(-1);
  const stations = [0];
  for (let station = gapSectionSize; station < length; station += gapSectionSize) stations.push(station);
  stations.push(length);

  function geometry(start, end) {
    const from = Math.max(0, cumulative.findIndex(station => station >= start) - 1);
    const to = cumulative.findIndex(station => station >= end);
    return points.slice(from, to < 0 ? undefined : to + 1);
  }

  if (data.section_audit) {
    const { sections, accounted_s, unallocated_s } = data.section_audit;
    return { centreline, length, accounted_s, unallocated_s,
      sections: sections.map(row => ({ ...row, sector: geometry(...row.station_m) })) };
  }

  function crossings(run) {
    const times = new Map();
    const { samples } = run;
    const first = samples[0];
    let beforeStart = first[0] <= .2 && first[5] === 1 && first[4] > length / 2;
    for (let i = 1; i < samples.length; i++) {
      const [time, , , , station, lap, wetness] = samples[i];
      const [previousTime, , , , previousStation, previousLap, previousWetness] = samples[i - 1];
      if (beforeStart && lap === 1 && station > length / 2) continue;
      beforeStart = false;
      const dt = time - previousTime;
      if (lap !== previousLap || dt <= 0 || dt > .3 || station <= previousStation) continue;
      const firstMark = Math.max(1, Math.floor(previousStation / gapSectionSize) + 1);
      for (let mark = firstMark; mark < stations.length - 1 && stations[mark] <= station; mark++) {
        const key = `${lap}:${mark}`;
        const fraction = (stations[mark] - previousStation) / (station - previousStation);
        const weather = Number.isFinite(previousWetness) && Number.isFinite(wetness)
          ? previousWetness + fraction * (wetness - previousWetness) : null;
        if (!times.has(key)) times.set(key, [previousTime + fraction * dt, weather]);
      }
    }
    times.set('1:0', [0, null]);
    run.result.lap_crossings_s.forEach((time, index) => {
      if (!Number.isFinite(time)) return;
      times.set(`${index + 1}:${stations.length - 1}`, [time, null]);
      times.set(`${index + 2}:0`, [time, null]);
    });
    return times;
  }

  const own = crossings(data.candidate);
  const winner = crossings(data.ghost);
  const lapCount = Math.min(data.candidate.result.completed_laps + 1, data.ghost.result.completed_laps);
  const weatherThrough = data.candidate.result.recorded_weather_through_s;
  const wetBand = value => value <= .05 ? 'dry' : value < .5 ? 'damp' : 'wet';
  const sections = [];
  for (let i = 0; i < stations.length - 1; i++) {
    const start = stations[i];
    const end = stations[i + 1];
    const laps = [];
    for (let lap = 1; lap <= lapCount; lap++) {
      const [ownStart, ownEnd, winnerStart, winnerEnd] = [own, winner].flatMap(times =>
        [times.get(`${lap}:${i}`), times.get(`${lap}:${i + 1}`)]);
      if (ownEnd && ownStart && winnerEnd && winnerStart &&
          ownEnd[0] > ownStart[0] && winnerEnd[0] > winnerStart[0]) {
        const wet = [ownStart, ownEnd, winnerStart, winnerEnd].map(crossing => crossing[1]);
        const low = Math.min(...wet);
        const high = Math.max(...wet);
        const matched = wet.every(Number.isFinite) && high - low <= .08 && wetBand(low) === wetBand(high);
        const comparison = Math.max(ownEnd[0], winnerEnd[0]) > weatherThrough
          ? 'outside_weather_recording' : matched ? 'matched' : 'different_wetness';
        laps.push({ lap, gap_s: (ownEnd[0] - ownStart[0]) - (winnerEnd[0] - winnerStart[0]), comparison });
      }
    }
    const matched = laps.filter(row => row.comparison === 'matched');
    if (laps.length) sections.push({
      station_m: [start, end], sector: geometry(start, end), laps,
      gap_s: laps.reduce((sum, passage) => sum + passage.gap_s, 0),
      matched_gap_s: matched.length ? matched.reduce((sum, passage) => sum + passage.gap_s, 0) : null,
    });
  }
  sections.sort((a, b) => b.gap_s - a.gap_s);
  const accounted_s = sections.reduce((sum, section) => sum + section.gap_s, 0);
  const unallocated_s = data.candidate.result.elapsed_s - data.ghost.result.elapsed_s - accounted_s;
  return { centreline, length, sections, accounted_s, unallocated_s };
}

function drawRaceGapMap(canvas, centreline, sections, selected) {
  const { width, height } = canvas.getBoundingClientRect();
  if (!width || !height) return;
  const ratio = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const ctx = canvas.getContext('2d');
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  const style = getComputedStyle(document.documentElement);
  const amber = style.getPropertyValue('--amber').trim();
  const xs = centreline.map(point => point[0]);
  const ys = centreline.map(point => point[1]);
  const lowX = Math.min(...xs), highX = Math.max(...xs);
  const lowY = Math.min(...ys), highY = Math.max(...ys);
  const scale = Math.min((width - 44) / (highX - lowX), (height - 44) / (highY - lowY));
  const position = ([x, y]) => [
    width / 2 + (x - (highX + lowX) / 2) * scale,
    height / 2 - (y - (highY + lowY) / 2) * scale,
  ];

  function stroke(points, color, thickness, closed = false) {
    ctx.beginPath();
    points.forEach((point, index) => {
      const [x, y] = position(point);
      if (index) ctx.lineTo(x, y);
      else ctx.moveTo(x, y);
    });
    if (closed) ctx.closePath();
    ctx.strokeStyle = color;
    ctx.lineWidth = thickness;
    ctx.stroke();
  }

  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  stroke(centreline, '#38464c', 8, true);
  stroke(centreline, '#879298', 1, true);
  const [lineX, lineY] = position(centreline[0]);
  ctx.fillStyle = '#e7eef1';
  ctx.fillRect(lineX - 3, lineY - 3, 6, 6);
  ctx.font = 'bold 11px system-ui';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';

  function marker(section, index) {
    stroke(section.sector, index === selected ? '#ffe9af' : amber, index === selected ? 9 : 5);
    const [x, y] = position(section.sector[Math.floor(section.sector.length / 2)]);
    ctx.beginPath();
    ctx.arc(x, y, 9, 0, Math.PI * 2);
    ctx.fillStyle = index === selected ? '#ffe9af' : amber;
    ctx.fill();
    ctx.fillStyle = '#101619';
    ctx.fillText(String(index + 1), x, y);
  }

  sections.forEach((section, index) => { if (index < 6 && index !== selected) marker(section, index); });
  if (sections[selected]) marker(sections[selected], selected);
}

let disposeGapInspector;

function startGapInspector(report) {
  disposeGapInspector?.();
  const caseList = byId('gap-cases');
  const remaining = report.cases.filter(row => row.winner && Number.isFinite(row.sim?.gap_s) &&
    Math.abs(row.sim.gap_s) > report.target_gap_s);
  remaining.sort((a, b) => Math.abs(b.sim.gap_s) - Math.abs(a.sim.gap_s));
  const inspector = byId('gap-inspector');
  byId('gap-target').textContent = remaining.length
    ? `${remaining.length} conditions outside ±${report.target_gap_s} s after four laps. Choose a condition and a section to inspect.`
    : report.cases.some(row => Number.isFinite(row.sim?.gap_s))
      ? `No saved four-lap time is outside ±${report.target_gap_s} s.`
      : 'Gap maps appear once a four-lap comparison is available.';
  inspector.hidden = false;
  byId('gap-detail').hidden = !remaining.length;
  if (!remaining.length) {
    caseList.replaceChildren();
    return;
  }

  const detail = byId('gap-detail');
  const grid = byId('gap-grid');
  const map = byId('gap-map');
  const status = byId('gap-status');
  const coverage = byId('gap-coverage');
  const sectorList = byId('gap-sectors');
  const lapPicker = byId('gap-lap');
  const watch = byId('gap-watch');
  const cache = new Map();
  let request = 0;
  let geometry;
  let topSections = [];
  let selected = 0;

  function draw() {
    if (geometry && !grid.hidden) drawRaceGapMap(map, geometry.centreline, topSections, selected);
  }

  function activateSection(index, match) {
    selected = index;
    const section = topSections[index];
    Array.from(sectorList.children).forEach((button, i) => button.setAttribute('aria-pressed', String(i === index)));
    const labels = { matched: 'matched weather', different_wetness: 'different wetness',
      outside_weather_recording: 'outside recorded weather' };
    lapPicker.replaceChildren(...section.laps.map(passage => new Option(
      [passage.lap, signedSeconds(passage.gap_s), labels[passage.comparison]].filter(Boolean).join(' · '),
      String(passage.lap))));
    const matched = section.laps.filter(passage => passage.comparison === 'matched');
    const largest = (matched.length ? matched : section.laps).reduce((a, b) => a.gap_s >= b.gap_s ? a : b);
    lapPicker.value = String(largest.lap);
    function setReplayLink() {
      const query = new URLSearchParams({ match, section: section.station_m[0], lap: lapPicker.value });
      watch.href = `${gapMapsURL}&${query}#corner`;
    }
    lapPicker.onchange = setReplayLink;
    setReplayLink();
    draw();
  }

  async function activateCase(index) {
    const row = remaining[index];
    const match = row.winner.match_id;
    caseList.dataset.match = match;
    const current = ++request;
    buttons.forEach((button, i) => button.setAttribute('aria-pressed', String(i === index)));
    byId('gap-map-title').textContent = `${titleCase(row.track)} · ${titleCase(row.weather)}`;
    detail.setAttribute('aria-busy', 'true');
    status.textContent = 'Loading saved replay…';
    coverage.textContent = '';
    grid.hidden = true;
    try {
      if (!cache.has(match)) cache.set(match, loadCurrentReplay(match, report.bundle_sha256).then(measureRaceSections).catch(error => {
        cache.delete(match);
        throw error;
      }));
      const result = await cache.get(match);
      if (current !== request) return;
      geometry = result;
      topSections = result.sections;
      status.textContent = `${signedSeconds(row.sim.gap_s)} at finish · ${row.winner.label}`;
      if (Number.isFinite(result.accounted_s)) {
        coverage.textContent = `${topSections.length} measured sectors · ${signedSeconds(result.accounted_s)} accounted for · ${signedSeconds(result.unallocated_s)} outside measured splits`;
      }
      sectorList.replaceChildren();
      if (!topSections.length) status.textContent += ' · No measured section losses.';
      for (const [sectionIndex, section] of topSections.entries()) {
        const button = document.createElement('button');
        button.type = 'button';
        const label = document.createElement('span');
        const number = document.createElement('i');
        const gap = document.createElement('b');
        number.textContent = sectionIndex + 1;
        label.append(number, gapStations(section.station_m));
        gap.textContent = signedSeconds(section.gap_s);
        if (section.laps[0].comparison) {
          const matched = section.laps.filter(row => row.comparison === 'matched').length;
          const detail = document.createElement('small');
          detail.textContent = matched
            ? `${signedSeconds(section.matched_gap_s)} matched · ${matched}/${section.laps.length} laps`
            : 'No matched laps';
          label.append(detail);
        }
        button.append(label, gap);
        button.addEventListener('click', () => activateSection(sectionIndex, match));
        sectorList.append(button);
      }
      grid.hidden = !topSections.length;
      if (topSections.length) activateSection(0, match);
    } catch (error) {
      if (current === request) status.textContent = `${error.message} Select this condition to retry.`;
    } finally {
      if (current === request) detail.setAttribute('aria-busy', 'false');
    }
  }

  const buttons = remaining.map((row, index) => {
    const button = document.createElement('button');
    button.type = 'button';
    const gap = document.createElement('span');
    gap.textContent = signedSeconds(row.sim.gap_s);
    button.append(`${titleCase(row.track)} · ${titleCase(row.weather)}`, gap);
    button.addEventListener('click', () => activateCase(index));
    return button;
  });
  caseList.replaceChildren(...buttons);
  const observer = new ResizeObserver(draw);
  observer.observe(map);
  disposeGapInspector = () => { request++; observer.disconnect(); };
  const initial = remaining.findIndex(row => row.winner.match_id === (caseList.dataset.match || params.get('case')));
  activateCase(Math.max(0, initial));
}
