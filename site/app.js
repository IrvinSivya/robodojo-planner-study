// Results site for the pilot. Pages are hash routes: #/, #/setup, #/runs, #/results, #/reflection, #/map, #/all, #/run/<id>.
// Numbers come from data/site.json and data/runs/<id>.json (made by scripts/build_site_data.py), words from content.js.
'use strict';

let S = null;
const details = {};   // run id -> per-step data
let stop = null;      // cleans up the run page's listeners when leaving it

const NAV = [['', 'Overview'], ['setup', 'Setup'], ['runs', 'Test runs'], ['results', 'Results'], ['reflection', 'Reflection']];
const PLANNERS = ['astra', 'luna', 'opus56', 'opus', 'sonnet', 'haiku'];
const ORDER = [...PLANNERS.flatMap((p) => [p, `${p}-robot`]), 'robot'];
const LEVELS = ['low', 'medium', 'high', 'extra high', 'max'];
const SPEEDS = [1, 2, 4];
let speed = 2;
const shown = { left: true, right: true };   // which arms the run page's charts draw

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const run = (id) => S.runs.find((r) => r.id === id);
const short = (r) => (r.planner ? r.planner.replace('Claude ', '') : 'Robot model');
const name = (r) => (r.arm === 'A' ? 'Robot model alone' : r.arm === 'B' ? `${short(r)} alone` : `${short(r)} + robot model`);
const planned = () => S.runs.filter((r) => r.planner);
const go = (href, label) => `<a class="go" href="${href}">${label} →</a>`;
const section = (id, title, body) => `<section class="part" id="${id}"><h2>${title}</h2>${body}</section>`;
// Tools RoboDojo counted (25 points each). 75 can also mean all four counted but its final check failed (D75), so it shows as 3+.
const placed = (r) => r.score / 25;
const count = (r) => (r.score === 75 ? '3+' : `${placed(r)}`);
const ICON = {
  arm: '<path d="M4 28h12M10 28l3-15 10-3v6M19 16h8M20 16v6M26 16v6"/><path class="fill" d="M10 10h6v6h-6zM20.5 7.5h5v5h-5z"/>',
  cube: '<path d="M16 4l11 6v12l-11 6-11-6V10zM5 10l11 6 11-6M16 16v12"/>',
  chip: '<path d="M9 9h14v14H9zM13 5v4M19 5v4M13 23v4M19 23v4M5 13h4M5 19h4M23 13h4M23 19h4"/><path class="fill" d="M13.5 13.5h5v5h-5z"/>',
  sliders: '<path d="M4 10h24M4 22h24"/><path class="fill" d="M9 6h5v8H9zM18 18h5v8h-5z"/>',
  camera: '<path d="M4 9h6l2-3h8l2 3h6v16H4z"/><circle cx="16" cy="17" r="5"/>',
  reset: '<path d="M7 11a10.500 10.500 0 1 1-1.500 7M7 4v7h7"/>',
  chat: '<path d="M4 5h24v17H15l-6 6v-6H4z"/><path class="fill" d="M9 12h3v3H9zM14.5 12h3v3h-3zM20 12h3v3h-3z"/>',
};
const icon = (k) => `<svg class="icon" viewBox="0 0 32 32" aria-hidden="true">${ICON[k]}</svg>`;
const clock = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

// ------------------------------------------------------------------ Overview
// The walkthrough: paste a Loom share link (or the path of a video file) into WALKTHROUGH in content.js.
function pageHome() {
  const loom = WALKTHROUGH.match(/loom\.com\/(?:share|embed)\/([0-9a-f]+)/i);
  const video = loom ? `<iframe src="https://www.loom.com/embed/${loom[1]}?hide_owner=true&hide_share=true&hide_title=true&hideEmbedTopBar=true&hide_speed=true" title="Walkthrough of this site" allow="fullscreen" allowfullscreen></iframe>`
    : WALKTHROUGH ? `<video controls playsinline preload="metadata" src="${esc(WALKTHROUGH)}" aria-label="Walkthrough of this site"></video>`
    : '<div class="soon"><b>Walkthrough video coming soon</b></div>';
  return `<div class="home"><div class="head-row"><h1>${TITLE}</h1>
      <a class="btn primary" href="#/runs">Watch and analyze test runs →</a></div><div class="demo${loom ? ' loom' : ''}">${video}</div></div>`;
}
function pageAll() {
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  return `<div class="home"><div class="head"><a class="back" href="#/runs">← All test runs</a><h1>All ${S.runs.length} runs side by side</h1></div>
    <div class="demo"><video controls muted playsinline loop ${still ? '' : 'autoplay'} preload="metadata" poster="media/overview.jpg" src="media/overview.mp4" aria-label="All ${S.runs.length} test runs side by side, then the tools placed in each"></video></div></div>`;
}

// The map is one page made by Whybox (scripts/build_site_map.mjs).
const pageMap = () => '<iframe class="map" src="map.html" title="Map of the codebase. Click a box to see what it does and why it’s there."></iframe>';

// ------------------------------------------------------------------ Setup
function pageSetup() {
  const box = (cls, id, title, text, top = '') => `<div class="fc-node ${cls}" id="${id}">${top}<div><b>${title}</b><span>${text}</span></div></div>`;
  const flow = `<p class="lead">Every run gets the same task in simulation: put four tools in their matching slots in a toolbox, then move both arms back to where they started.</p>
    <div class="fc" id="flow"><svg class="fc-lines" aria-hidden="true"></svg>
      ${box('start', 'fc-start', 'Same scene', 'Four tools around an open toolbox.', '<div class="scene" role="img" aria-label="The toolbox and the four tools at the start"></div>')}
      ${box('setup s1', 'fc-a', 'Robot model alone', 'WALL-OSS turns camera pictures straight into arm movements.', `<div class="icons">${icon('arm')}</div>`)}
      ${box('setup s2', 'fc-b', 'Planner alone', 'Claude or GPT moves the arms with simple tools, like grasp and release.', `<div class="icons">${icon('chat')}</div>`)}
      ${box('setup s3', 'fc-c', 'Planner + robot model', 'The planner can also ask WALL-OSS to do a step.', `<div class="icons">${icon('chat')}${icon('arm')}</div>`)}
      ${box('run', 'fc-run', 'One run each', `Up to ${S.step_limit} movement steps.`)}
      ${box('points', 'fc-score', 'RoboDojo counts the tools', 'A tool counts when it’s in its own slot.')}
    </div>`;
  const cards = PLANNERS.map((p) => { const r = run(p), n = LEVELS.indexOf(r.level) + 1;
    return `<div class="set"><small>${r.planner.startsWith('GPT') ? 'OpenAI' : 'Anthropic'}</small><h3>${short(r)}</h3>
      <span class="meter" aria-hidden="true">${LEVELS.map((_, i) => `<i${i < n ? ' class="on"' : ''}></i>`).join('')}</span>
      <b>${r.level[0].toUpperCase() + r.level.slice(1)} thinking</b><span>${THINKING[p].toLocaleString('en-US')} tokens*</span></div>`; }).join('');
  const spec = `<div class="spec">${SETTINGS.map(([k, v, i, href]) => `<div>${icon(i)}<div><small>${k}</small><b>${href ? `<a href="${href}" target="_blank" rel="noopener">${v} ↗</a>` : v}</b></div></div>`).join('')}</div>`;
  return section('how', 'How it works', flow) +
    section('planners', 'Planners', `<div class="sets" style="--n:${PLANNERS.length}">${cards}</div>
      <p class="note">* Average per task on <a href="https://artificialanalysis.ai" target="_blank" rel="noopener">Artificial Analysis’s public tests ↗</a>.</p>`) +
    section('settings', 'Settings', spec);
}
// Connector lines between the flow chart's boxes, drawn from where the boxes really are.
function wireFlow() {
  const fc = document.getElementById('flow');
  if (!fc) return;
  const svg = fc.querySelector('svg'), base = fc.getBoundingClientRect();
  const at = (id) => { const b = document.getElementById(id).getBoundingClientRect();
    return { l: b.left - base.left, r: b.right - base.left, y: b.top - base.top + b.height / 2 }; };
  const line = (from, to, bend) => `<path d="M${from.r} ${from.y}H${bend}V${to.y}H${to.l - 7}" />`;
  const tip = (to) => `<polygon points="${to.l - 8},${to.y - 4} ${to.l - 1},${to.y} ${to.l - 8},${to.y + 4}" />`;
  const s = at('fc-start'), r = at('fc-run'), e = at('fc-score'), mids = ['fc-a', 'fc-b', 'fc-c'].map(at);
  svg.innerHTML = mids.map((m) => line(s, m, (s.r + m.l) / 2) + tip(m) + line(m, r, (m.r + r.l) / 2)).join('') + tip(r) + line(r, e, (r.r + e.l) / 2) + tip(e);
}

// ------------------------------------------------------------------ Test runs
function tile(id, title) {
  const r = run(id);
  return `<a class="tile" href="#/run/${id}" data-clip="media/runs/${id}.mp4"><div class="thumb"><div class="zoom"><img src="media/runs/${id}.jpg" alt="Last picture of ${name(r)}" width="640" height="480" loading="lazy"></div>
      <span class="playmark" aria-hidden="true"></span><span class="hint" aria-hidden="true">See this run →</span></div>
    <div class="meta"><b>${title}</b><span class="score${r.score ? ' top' : ''}">${count(r)} of 4 tools</span></div></a>`;
}
function pageRuns() {
  const row = (title, tiles) => `<section class="runs"><h2>${title}</h2>${tiles}</section>`;
  const planners = (suffix) => PLANNERS.map((p) => tile(p + suffix, short(run(p)))).join('');
  const all = `<a class="tile wide" href="#/all"><div class="thumb wall"><img src="media/overview.jpg" alt="All ${S.runs.length} runs in a grid" width="1280" height="720" loading="lazy"><span class="playmark" aria-hidden="true"></span><span class="hint" aria-hidden="true">Watch them all →</span></div></a>`;
  return row('Planner alone', planners('')) + row('Planner + robot model', planners('-robot')) + row('Robot model alone', tile('robot', 'WALL-OSS')) +
    row(`All ${S.runs.length} runs side by side`, all);
}
// Pointing at a picture plays its run, sped up.
function wireRuns() {
  if (!matchMedia('(hover: hover) and (prefers-reduced-motion: no-preference)').matches) return;
  document.querySelectorAll('[data-clip]').forEach((t) => {
    let v = null;
    t.onmouseenter = () => { v = document.createElement('video'); v.muted = true; v.loop = true; v.playsInline = true; v.src = t.dataset.clip; v.defaultPlaybackRate = v.playbackRate = 8;
      const mine = v; mine.onplaying = () => mine.classList.add('on'); t.querySelector('.zoom').append(mine); mine.play().catch(() => {}); };
    t.onmouseleave = () => { if (v) { v.pause(); v.removeAttribute('src'); v.load(); v.remove(); v = null; } };
  });
}

// ------------------------------------------------------------------ Results
// Every chart has the same seven columns, so a planner is always in the same place. Black is the planner alone, teal is with the robot model
// available, and grey is the robot model alone.
const column = (r, text, bar, title) => `<a class="vb" href="#/run/${r.id}" title="${name(r)}: ${title}"><b>${text}</b>${bar}</a>`;
const bar = (cls, f, track) => `<span class="${track ? 'track' : ''}"><i class="${cls}" style="height:calc(var(--h) * ${f.toFixed(4)})"></i></span>`;
const stack = (cls, r) => `<span class="stack">${[3, 2, 1, 0].map((k) => `<i class="${k < placed(r) ? cls : count(r) === '3+' ? 'maybe' : ''}"></i>`).join('')}</span>`;
const group = (label, bars) => `<div class="vg"><div>${bars}</div><b>${label}</b></div>`;
function pageResults() {
  const alone = run('robot'), most = Math.max(...planned().map((r) => r.thinking_tokens));
  const tools = (r, cls) => column(r, count(r), stack(cls, r), `${count(r)} of 4 tools`);
  const steps = (r, cls) => column(r, r.steps, bar(cls, r.steps / S.step_limit, true), `${r.steps} of ${S.step_limit} steps`);
  const tokens = (r, cls) => column(r, `${Math.round(r.thinking_tokens / 1000)}k`, bar(cls, r.thinking_tokens / most), `${r.thinking_tokens.toLocaleString('en-US')} thinking tokens`);
  const share = (r, cls) => column(r, `${Math.round(100 * r.robot_steps / r.steps)}%`, bar(cls, r.robot_steps / r.steps, true), `the robot model made ${r.robot_steps} of ${r.steps} steps`);
  const pairs = (draw, last, cls = '') => `<div class="vbars ${cls}">${PLANNERS.map((p) => group(short(run(p)), draw(run(p), 'c-ink') + draw(run(`${p}-robot`), 'c-robot'))).join('')}${group('Robot model alone', last)}</div>`;
  const two = '<div class="legend"><span><i class="c-ink"></i>Planner alone</span><span><i class="c-robot"></i>Planner + robot model</span></div>';
  const part = (title, body, legend = '') => `<section class="part test"><div class="test-top"><h2>${title}</h2>${legend}</div>${body}</section>`;
  const whyRows = ORDER.map((id) => { const r = run(id);
    return `<a class="crow" href="#/run/${id}"><b>${name(r)}</b><span>${count(r)} of 4</span><span>${r.planner ? (r.arms_back ? 'Yes' : 'No') : 'Not saved'}</span><span>${WHY[id]}.</span><span class="arrow">→</span></a>`; }).join('');
  return part('Tools placed', pairs(tools, tools(alone, 'c-alone'), 'low') +
      '<p class="note">3+ means at least three.</p>', two) +
    part(`Movement steps out of ${S.step_limit}`, pairs(steps, steps(alone, 'c-alone')), two) +
    part('Thinking tokens', pairs(tokens, '<em>None</em>'), two) +
    part('Steps made by the robot model', `<div class="vbars">${PLANNERS.map((p) => group(short(run(p)), share(run(`${p}-robot`), 'c-robot'))).join('')}${group('Robot model alone', column(alone, '100%', bar('c-alone', 1, true), 'it made every step'))}</div>`) +
    part('Why no run passed', `<div><div class="crow th"><span>Run</span><span>Tools placed</span><span>Arms back</span><span>What went wrong</span><span></span></div>${whyRows}</div>
      <p class="note">RoboDojo doesn’t save reasons. I worked these out from its rules, the saved arm positions, and the pictures from each run.</p>`) +
    go('#/reflection', 'What these results can’t show');
}

// ------------------------------------------------------------------ Reflection
function pageReflection() {
  const cols = ['Limitation', 'Why it matters', 'Evidence', 'What would address it'];
  const limits = `<div class="lims"><div class="lrow th">${cols.map((c) => `<span>${c}</span>`).join('')}</div>${LIMITATIONS.map((row) => `<div class="lrow">${row.map((x, i) => (i ? `<span data-l="${cols[i]}">${x.replaceAll('GPT-', 'GPT\u2011')}</span>` : `<b>${x}</b>`)).join('')}</div>`).join('')}</div>`;
  return section('limits', 'Limitations', limits) +
    section('next', 'Next steps', `<ol class="next">${NEXT.map(([t, plan], i) => `<li><span class="num">${i + 1}</span><h3>${t}</h3><p>${plan}</p></li>`).join('')}</ol>`);
}

// ------------------------------------------------------------------ One run
const niceMax = (x) => [5, 10, 20, 30, 40, 60, 80, 100].find((m) => m >= x) || Math.ceil(x);
function chart(id, title, unit, lines, times, total) {
  const W = 600, H = 120, hi = niceMax(Math.max(...lines.flatMap((l) => l.values)));
  const y = (v) => 5 + (1 - Math.max(v, 0) / hi) * (H - 10), x = (t) => (t / total) * W;
  const path = (v) => v.map((q, i) => `${x(times[i]).toFixed(1)},${y(q).toFixed(1)}`).join(' ');
  const every = [15, 30, 60].find((s) => total / s <= 6) || 60;
  const ticks = Array.from({ length: Math.floor(total / every) + 1 }, (_, i) => i * every).filter((t) => t / total < 0.97);
  return `<div class="card chart" data-chart="${id}"><div class="chart-top"><b>${title}</b><div class="legend">${lines.map((l) => `<button class="arm" data-arm="${l.arm}" title="Show or hide the ${l.arm} arm"><i class="${l.cls}"></i>${l.name} <b data-now="${l.key}"></b></button>`).join('')}</div></div>
    <div class="chart-body"><div class="y-ticks">${[hi, hi / 2, 0].map((v) => `<span style="top:${(y(v) / H) * 100}%">${v}${v === hi ? ` ${unit}` : ''}</span>`).join('')}</div>
    <div class="plot"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="${title} over the run">${[hi, hi / 2, 0].map((v) => `<line x1="0" x2="${W}" y1="${y(v)}" y2="${y(v)}" class="grid"/>`).join('')}
      ${lines.map((l) => `<polyline class="${l.cls}" data-line="${l.arm}" points="${path(l.values)}"/>`).join('')}<line class="cursor" x1="0" x2="0" y1="0" y2="${H}"/></svg>
      <div class="x-ticks">${ticks.map((t) => `<span style="left:${(t / total) * 100}%">${clock(t)}</span>`).join('')}</div></div></div></div>`;
}
async function load(id) {
  if (id !== 'robot' && !details[id]) details[id] = await fetch(`data/runs/${id}.json`).then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); });
  return details[id];
}
// Three columns: this run next to the average, the video, and every other run. The charts and the planner's words are below.
function pageRun(id, d) {
  const r = run(id), i = ORDER.indexOf(id), prev = ORDER[i - 1], next = ORDER[i + 1];
  const arrow = (to, l, right) => (to ? `<a class="btn" id="${l}" href="#/run/${to}" title="${name(run(to))} (${right ? '→' : '←'} key)">${right ? `${l} →` : `← ${l}`}</a>` : `<span class="btn off">${right ? `${l} →` : `← ${l}`}</span>`);
  const top = `<div class="ep-top"><div class="head"><a class="back" href="#/runs">← All test runs</a><div class="title"><h1>${name(r)}</h1><b>${count(r)} of 4 tools placed</b></div><span class="sub">${WHY[id]}.</span></div>
    <div class="ep-nav">${arrow(prev, 'Previous')}${arrow(next, 'Next', true)}</div></div>`;
  const total = d ? d.times[d.times.length - 1] : 36;
  // The bar is this run, the black tick is the average of the planner runs that have this number.
  const met = (label, key, show, top) => { const all = planned().filter((x) => (key === 'grasps' ? x.arm === 'B' : key === 'robot_calls' ? x.arm === 'C' : true)).map((x) => x[key]);
    const avg = all.reduce((s, x) => s + x, 0) / all.length, m = top || Math.max(...all);
    return `<div class="met"><div><span>${label}</span><b>${show(r[key])}</b></div><div class="met-bar"><i style="width:${100 * r[key] / m}%"></i>${d ? `<u style="left:${100 * avg / m}%"></u>` : ''}</div>${d ? `<small>Average ${show(avg)}</small>` : ''}</div>`; };
  const whole = (x) => Math.round(x).toLocaleString('en-US');
  const stats = met('Movement steps', 'steps', whole, S.step_limit) + (d ? met('Planner time', 'minutes', (x) => `${Math.round(x)} min`) + met('Thinking tokens', 'thinking_tokens', whole) +
    met('Distance hands moved', 'hand_path_m', (x) => `${x.toFixed(1)} m`) + (r.arm === 'C' ? met('Requests to robot model', 'robot_calls', whole) : met('Grasps', 'grasps', whole)) : '');
  const square = (to) => { const x = run(to); return `<a href="#/run/${to}" class="${x.score ? 'some' : ''}${to === id ? ' on' : ''}" title="Watch ${name(x)}"${to === id ? ' aria-current="page"' : ''}>${count(x)}</a>`; };
  const others = `<div class="oth th"><span>Tools placed</span><span>Alone</span><span>+ Robot model</span></div>${PLANNERS.map((p) => `<div class="oth"><span>${short(run(p))}</span>${square(p)}${square(`${p}-robot`)}</div>`).join('')}<div class="oth"><span>Robot model</span>${square('robot')}<span></span></div>`;

  const parts = d ? d.segments : [{ who: 'robot', from: 0, to: 1 }], times = d ? d.times : [0, total];
  const long = (who) => parts.filter((s) => s.who === who).reduce((sum, s) => sum + times[s.to] - times[s.from], 0);
  const seg = parts.map((s) => `<i class="${s.who === 'robot' ? 'c-robot' : 'c-ink'}" style="left:${100 * times[s.from] / total}%;width:${100 * (times[s.to] - times[s.from]) / total}%"></i>`).join('');
  const who = [['planner', 'c-ink', 'Planner moving'], ['robot', 'c-robot', 'Robot model moving']].filter(([w]) => long(w)).map(([w, cls, l]) => `<span><i class="${cls}"></i>${l}${d ? ` <b>${clock(long(w))}</b>` : ''}</span>`).join('');
  const player = `<div class="card player"><div class="screen"><video id="vid" playsinline preload="metadata" poster="media/start.jpg" src="media/runs/${id}.mp4" aria-label="Head camera and both wrist cameras"></video></div>
    <div class="tl-foot"><div class="legend">${who}</div><div class="speeds" role="group" aria-label="Playback speed">${SPEEDS.map((s) => `<button class="btn${s === speed ? ' on' : ''}" data-speed="${s}">${s}x</button>`).join('')}</div></div>
    <div class="tl"><button class="play" id="play" aria-label="Play">▶</button><div class="track"><div class="segs">${seg}</div><span class="rest" id="rest"></span><span class="ph" id="ph"></span><input id="seek" type="range" min="0" max="1000" value="0" aria-label="Position in the video"></div><span class="time num" id="time"></span></div></div>`;
  const LABEL = { said: 'Planner', robot: 'Asked the robot model', grasp: 'Grasp', release: 'Release' };
  const arms = (what) => [{ key: `left_${what}`, arm: 'left', name: 'Left', cls: 'c-grey', values: d[`left_${what}_cm`] }, { key: `right_${what}`, arm: 'right', name: 'Right', cls: 'c-ink', values: d[`right_${what}_cm`] }];
  const below = d ? `<div class="charts">${chart('height', 'Hand height', 'cm', arms('height'), d.times, total)}${chart('open', 'Gripper opening', 'cm', arms('open'), d.times, total)}
    <div class="card log"><h2 class="side-head">What the planner said and did</h2><div class="log-list" id="log" tabindex="0">${d.notes.map((n, k) => `<button class="note-row ${n.kind}" data-t="${d.times[n.step]}" data-k="${k}"><small><span>${LABEL[n.kind]}</span><span>${clock(d.times[n.step])}</span></small>${esc(n.kind === 'robot' ? `“${n.text}”` : n.text)}</button>`).join('')}</div></div></div>` : '';
  return `${top}<div class="ep"><aside class="card side"><h2 class="side-head">This run</h2><div class="mets">${stats}</div>${d ? '' : '<p class="side-note">RoboDojo saved no arm positions for this run, so there are no charts.</p>'}</aside>
    ${player}<aside class="card side"><h2 class="side-head">Every run</h2><div class="others">${others}</div></aside></div>${below}`;
}
function wireRun(d) {
  const vid = document.getElementById('vid'), seek = document.getElementById('seek'), play = document.getElementById('play');
  const ph = document.getElementById('ph'), rest = document.getElementById('rest'), time = document.getElementById('time'), log = document.getElementById('log');
  const rows = log ? [...log.querySelectorAll('.note-row')] : [];
  let frame = 0, current = -1;
  const length = () => vid.duration || (d ? d.times[d.times.length - 1] : 36);
  const stepAt = (t) => { let a = 0, b = d.times.length - 1; while (a < b) { const m = (a + b + 1) >> 1; if (d.times[m] <= t + 0.02) a = m; else b = m - 1; } return a; };
  const draw = () => {
    const t = vid.currentTime, f = Math.min(1, t / length());
    ph.style.left = rest.style.left = `${100 * f}%`; if (document.activeElement !== seek || !vid.paused) seek.value = 1000 * f;
    time.textContent = `${clock(t)} / ${clock(length())}`;
    if (!d) return;
    const step = stepAt(t);
    document.querySelectorAll('.cursor').forEach((c) => { c.setAttribute('x1', 600 * f); c.setAttribute('x2', 600 * f); });
    document.querySelectorAll('[data-now]').forEach((el) => { el.textContent = d[`${el.dataset.now}_cm`][step].toFixed(1); });
    let k = -1; rows.forEach((row, n) => { if (Number(row.dataset.t) <= t + 0.05) k = n; });
    if (k !== current) { current = k; rows.forEach((row, n) => row.classList.toggle('on', n === k));
      if (k >= 0) log.scrollTo({ top: rows[k].offsetTop - 40, behavior: 'smooth' }); }
  };
  const loop = () => { draw(); frame = vid.paused ? 0 : requestAnimationFrame(loop); };
  const toggle = () => (vid.paused ? vid.play() : vid.pause());
  const label = () => { play.textContent = vid.paused ? '▶' : '❚❚'; play.setAttribute('aria-label', vid.paused ? 'Play' : 'Pause'); };
  vid.playbackRate = speed; vid.defaultPlaybackRate = speed;
  vid.onplay = () => { label(); cancelAnimationFrame(frame); loop(); };
  vid.onpause = label; vid.onseeked = draw; vid.onloadedmetadata = draw; vid.onclick = toggle; play.onclick = toggle;
  seek.oninput = () => { vid.currentTime = (seek.value / 1000) * length(); };
  rows.forEach((row) => { row.onclick = () => { vid.currentTime = Number(row.dataset.t) + 0.05; }; });
  document.querySelectorAll('[data-speed]').forEach((b) => { b.onclick = () => { speed = Number(b.dataset.speed); vid.playbackRate = speed;
    document.querySelectorAll('[data-speed]').forEach((x) => x.classList.toggle('on', x === b)); }; });
  // Left and Right switch that arm on or off in both charts. One always stays on, so hiding the last one brings back the other.
  const showArms = () => {
    document.querySelectorAll('[data-arm]').forEach((b) => b.setAttribute('aria-pressed', shown[b.dataset.arm]));
    document.querySelectorAll('[data-line]').forEach((l) => { l.style.display = shown[l.dataset.line] ? '' : 'none'; });
  };
  document.querySelectorAll('[data-arm]').forEach((b) => { b.onclick = () => { const arm = b.dataset.arm, other = arm === 'left' ? 'right' : 'left';
    shown[arm] = !shown[arm]; if (!shown[arm]) shown[other] = true; showArms(); }; });
  showArms();
  const plots = [...document.querySelectorAll('.plot')];
  plots.forEach((p) => { p.onclick = (e) => { const b = p.getBoundingClientRect(); vid.currentTime = ((e.clientX - b.left) / b.width) * length(); }; });
  const keys = (e) => { if (e.key === ' ' && e.target === document.body) { e.preventDefault(); toggle(); }
    const to = { ArrowLeft: 'Previous', ArrowRight: 'Next' }[e.key]; if (to && e.target !== seek && !e.metaKey && !e.altKey) document.getElementById(to)?.click(); };
  document.addEventListener('keydown', keys);
  stop = () => { cancelAnimationFrame(frame); vid.pause(); document.removeEventListener('keydown', keys); };
  draw();
}

// ------------------------------------------------------------------ router
async function render() {
  const [page = '', arg] = location.hash.replace(/^#\/?/, '').split('/');
  if (stop) { stop(); stop = null; }
  const app = document.getElementById('app'), on = page === 'run' || page === 'all' ? 'runs' : page;
  document.getElementById('nav').innerHTML = `<div class="tabs">${NAV.map(([k, l]) => `<a href="#/${k}"${k === on ? ' class="on" aria-current="page"' : ''}>${l}</a>`).join('')}</div>` + `<span class="nav-btns"><a class="btn${page === 'map' ? ' primary' : ''}" href="#/map"${page === 'map' ? ' aria-current="page"' : ''}>System map</a><a class="btn" href="${REPO}" target="_blank" rel="noopener">Code ↗</a></span>`;
  const pages = { '': pageHome, setup: pageSetup, runs: pageRuns, all: pageAll, results: pageResults, reflection: pageReflection, map: pageMap };
  document.body.classList.toggle('on-map', page === 'map');
  try {
    if (page === 'run' && run(arg)) {
      const d = await load(arg);
      if (location.hash !== `#/run/${arg}`) return;   // the visitor already moved on
      app.innerHTML = pageRun(arg, d); wireRun(d);
      document.title = `${name(run(arg))} | ${TITLE}`;
    } else if (pages[page]) {
      app.innerHTML = pages[page](); document.title = TITLE;
      if (page === 'setup') wireFlow();
      if (page === 'runs') wireRuns();
    } else { app.innerHTML = `<h1>Page not found</h1>${go('#/', 'Back to the overview')}`; document.title = TITLE; }
  } catch (err) { app.innerHTML = '<h1>This page didn’t load</h1><p class="note">Reload to try again.</p>'; console.error(err); }
  scrollTo(0, 0);
}
addEventListener('hashchange', render);
addEventListener('resize', wireFlow);
document.fonts?.ready.then(wireFlow);
fetch('data/site.json').then((r) => r.json()).then((s) => { S = s; render(); })
  .catch((err) => { document.getElementById('app').innerHTML = '<h1>The results didn’t load</h1><p class="note">Reload to try again.</p>'; console.error(err); });
