// Results site for the pilot. Pages are hash routes: #/, #/setup, #/runs, #/results, #/reflection, #/all, #/run/<id>.
// Numbers come from data/site.json and data/runs/<id>.json (made by scripts/build_site_data.py), words from content.js.
'use strict';

let S = null;
const details = {};   // run id -> per-step data
let stop = null;      // cleans up the run page's listeners when leaving it

const NAV = [['', 'Demo'], ['setup', 'Setup'], ['runs', 'Test runs'], ['results', 'Results'], ['reflection', 'Reflection']];
const PLANNERS = ['astra', 'luna', 'opus56', 'opus', 'sonnet', 'haiku'];
const ORDER = [...PLANNERS.flatMap((p) => [p, `${p}-robot`]), 'robot'];
const SPEEDS = [1, 2, 4];
let speed = 2;

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const run = (id) => S.runs.find((r) => r.id === id);
const short = (r) => (r.planner ? r.planner.split(' ').slice(1).join(' ').replace(/^6(\.3)? /, '').replace(/^(Sonnet|Haiku) 5\.5$/, '$1') : 'Robot model');
const name = (r) => (r.arm === 'A' ? 'Robot model alone' : r.arm === 'B' ? `${short(r)} alone` : `${short(r)} + robot model`);
const planned = () => S.runs.filter((r) => r.planner);
const mean = (key) => planned().reduce((a, r) => a + r[key], 0) / planned().length;
const go = (href, label) => `<a class="go" href="${href}">${label} →</a>`;
const section = (id, title, body) => `<section class="part" id="${id}"><h2>${title}</h2>${body}</section>`;
// Tools RoboDojo counted (25 points each). 75 can also mean all four counted but its final check failed (D75), so it shows as 3+.
const placed = (r) => r.score / 25;
const count = (r) => (r.score === 75 ? '3+' : `${placed(r)}`);
const slots = (n, cls, label = n) => `<span class="slots ${cls}" role="img" aria-label="${label} of 4 tools">${[0, 1, 2, 3].map((k) => `<i${k < n ? ' class="in"' : label === '3+' ? ' class="maybe"' : ''}></i>`).join('')}</span>`;
const ICON = {
  arm: '<path d="M4 28h12M10 28l3-15 10-3v6M19 16h8M20 16v6M26 16v6"/><path class="fill" d="M10 10h6v6h-6zM20.5 7.5h5v5h-5z"/>',
  chat: '<path d="M4 5h24v17H15l-6 6v-6H4z"/><path class="fill" d="M9 12h3v3H9zM14.5 12h3v3h-3zM20 12h3v3h-3z"/>',
};
const icon = (k) => `<svg class="icon" viewBox="0 0 32 32" aria-hidden="true">${ICON[k]}</svg>`;
const clock = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

// ------------------------------------------------------------------ Demo
// The walkthrough: paste a Loom share link (or the path of a video file) into WALKTHROUGH in content.js.
function pageHome() {
  const loom = WALKTHROUGH.match(/loom\.com\/(?:share|embed)\/([0-9a-f]+)/i);
  const video = loom ? `<iframe src="https://www.loom.com/embed/${loom[1]}" title="Walkthrough of this site" allow="fullscreen" allowfullscreen></iframe>`
    : WALKTHROUGH ? `<video controls playsinline preload="metadata" src="${esc(WALKTHROUGH)}" aria-label="Walkthrough of this site"></video>`
    : '<div class="soon"><b>Walkthrough video coming soon</b></div>';
  return `<div class="home"><div class="head-row"><h1>${TITLE}</h1>
      <a class="btn primary" href="#/runs">Watch and analyze test runs →</a></div><div class="demo">${video}</div></div>`;
}
function pageAll() {
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  return `<div class="home"><div class="head"><a class="back" href="#/runs">← All test runs</a><h1>All ${S.runs.length} runs side by side</h1></div>
    <div class="demo"><video controls muted playsinline loop ${still ? '' : 'autoplay'} preload="metadata" poster="media/overview.jpg" src="media/overview.mp4" aria-label="All ${S.runs.length} test runs side by side, then the tools placed in each"></video></div></div>`;
}

// ------------------------------------------------------------------ Setup
function pageSetup() {
  const box = (cls, id, title, text, top = '') => `<div class="fc-node ${cls}" id="${id}">${top}<div><b>${title}</b><span>${text}</span></div></div>`;
  const flow = `<p class="lead">Every run gets the same task in simulation: put four tools in their matching slots in a toolbox, then move both arms back to where they started.</p>
    <div class="fc" id="flow"><svg class="fc-lines" aria-hidden="true"></svg>
      ${box('start', 'fc-start', 'Same scene', 'A hammer, wrench, tape measure and pliers lie around an open toolbox.', '<div class="scene" role="img" aria-label="The toolbox and the four tools at the start"></div>')}
      ${box('setup s1', 'fc-a', 'Robot model alone', 'WALL-OSS turns camera pictures and the instruction straight into arm movements.', `<div class="icons">${icon('arm')}</div>`)}
      ${box('setup s2', 'fc-b', 'Planner alone', 'Claude or GPT looks at the pictures and moves the arms with simple tools: move, grasp and release.', `<div class="icons">${icon('chat')}</div>`)}
      ${box('setup s3', 'fc-c', 'Planner + robot model', 'The planner can also tell WALL-OSS what to do, like “pick up the pliers”.', `<div class="icons">${icon('chat')}${icon('arm')}</div>`)}
      ${box('run', 'fc-run', 'One run each', `The robot can take up to ${S.step_limit} movement steps. A planner decides by itself when to stop.`)}
      ${box('points', 'fc-score', 'RoboDojo counts the tools', 'A tool counts when it’s in its own slot, below the rim of the box. Full success needs all four at the right angle and both arms back at the start.')}
    </div>`;
  const most = Math.max(...Object.values(THINKING));
  const cards = PLANNERS.map((p) => { const r = run(p), [maker, ...rest] = r.planner.split(/[ -]/), model = r.planner.startsWith('GPT') ? r.planner : rest.join(' ');
    return `<div class="card set"><small>${maker === 'GPT' ? 'OpenAI' : 'Anthropic'}</small><h3>${model}</h3>
      <div class="level"><span>Thinking level</span><b>${r.level[0].toUpperCase() + r.level.slice(1)}</b></div>
      <div class="level"><span>Thinking tokens*</span><b>${THINKING[p].toLocaleString('en-US')}</b></div><div class="meter"><i style="width:${100 * THINKING[p] / most}%"></i></div></div>`; }).join('');
  const spec = `<div class="card spec">${SETTINGS.map(([k, v, href]) => `<div><small>${k}</small><b>${href ? `<a href="${href}" target="_blank" rel="noopener">${v} ↗</a>` : v}</b></div>`).join('')}</div>`;
  return section('how', 'How it works', flow) +
    section('planners', 'Planners', `<div class="sets" style="--n:${PLANNERS.length}">${cards}</div>
      <p class="note">* Average per task on the same public tests (<a href="https://artificialanalysis.ai" target="_blank" rel="noopener">Artificial Analysis ↗</a>). “Medium” means different amounts of thinking for Claude and GPT, so I matched Astra to Opus 5.5 and Luna to Haiku by tokens.</p>`) +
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
  return `<a class="card tile" href="#/run/${id}" data-clip="media/runs/${id}.mp4"><div class="thumb"><div class="zoom"><img src="media/runs/${id}.jpg" alt="Last picture of ${name(r)}" width="640" height="480" loading="lazy"></div>
      <span class="playmark" aria-hidden="true"></span><span class="hint" aria-hidden="true">Video, stats and charts →</span></div>
    <div class="meta"><b>${title}</b><span class="score${r.score ? ' top' : ''}"><b>${count(r)}</b>/4</span></div></a>`;
}
function pageRuns() {
  const row = (suffix) => PLANNERS.map((p) => tile(p + suffix, short(run(p)))).join('');
  const all = `<a class="card tile" href="#/all"><div class="thumb wall"><img src="media/overview.jpg" alt="" width="1280" height="720" loading="lazy"><span class="playmark" aria-hidden="true"></span><span class="hint" aria-hidden="true">Watch all ${S.runs.length} at once →</span></div>
    <div class="meta"><b>All ${S.runs.length} runs</b></div></a>`;
  return `<div class="runs" style="--n:${PLANNERS.length + 1}"><h2>Planner alone</h2><h2 class="solo">No planner</h2>
      ${row('')}<div class="solo">${tile('robot', 'Robot model')}</div>
      <h2 class="low">Planner + robot model</h2><h2 class="solo low">Side by side</h2>
      ${row('-robot')}<div class="solo last">${all}</div></div>
    <p class="note">Each picture is the end of a run. The number is how many of the four tools RoboDojo counted as placed. 3+ means at least three.</p>`;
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
// One upright bar. With a track the bar fills part of a full-height column; without one the column is as tall as the value.
const column = (r, text, parts, track, title) => `<a class="vb" href="#/run/${r.id}" title="${name(r)}: ${title}"><b>${text}</b><span class="${track ? 'track' : ''}">${parts.map(([cls, f]) => `<i class="${cls}" style="height:calc(var(--h) * ${f.toFixed(4)})"></i>`).join('')}</span></a>`;
const group = (label, bars) => `<div class="vg"><div>${bars}</div><b>${label}</b></div>`;
function pageResults() {
  const steps = (r, cls) => column(r, r.steps, [[cls, r.steps / S.step_limit]], true, `${r.steps} of ${S.step_limit} steps`);
  const most = Math.max(...planned().map((r) => r.thinking_tokens));
  const tokens = (r, cls) => column(r, `${Math.round(r.thinking_tokens / 1000)}k`, [[cls, r.thinking_tokens / most]], false, `${r.thinking_tokens.toLocaleString('en-US')} thinking tokens`);
  const share = (r) => { const f = r.robot_steps / r.steps; return column(r, `${Math.round(100 * f)}%`, [['c-blue', 1 - f], ['c-light', f]], true, `the robot model made ${r.robot_steps} of ${r.steps} steps`); };
  const pairs = (draw) => PLANNERS.map((p) => group(short(run(p)), draw(run(p), 'c-blue') + draw(run(`${p}-robot`), 'c-light'))).join('');
  const chart = (body) => `<div class="vbars">${body}</div>`;
  const claims = S.runs.filter((r) => r.claimed).sort((a, b) => ORDER.indexOf(a.id) - ORDER.indexOf(b.id));
  const cell = (r) => `<a class="cell" href="#/run/${r.id}" title="${name(r)}: ${count(r)} of 4 tools">${slots(placed(r), 'c-blue', count(r))}<b class="${r.score ? 'top' : ''}">${count(r)}</b></a>`;
  const board = `<div class="board"><span></span><small>Alone</small><small>+ robot model</small>
    ${PLANNERS.map((p) => `<b>${short(run(p))}</b>${cell(run(p))}${cell(run(`${p}-robot`))}`).join('')}
    <b>No planner</b>${cell(run('robot'))}<small>Robot model alone</small></div>`;
  const claimRows = claims.map((r) => `<a class="crow" href="#/run/${r.id}"><b>${name(r)}</b><span>${slots(4, 'c-ink')}</span><span>${slots(placed(r), 'c-blue', count(r))}</span><span class="arrow">→</span></a>`).join('');
  const card = (title, take, body, legend = '') => `<div class="card test${legend ? ' full' : ''}"><div class="test-top"><h2>${title}</h2><p>${take}</p></div>${legend ? `<div class="legend">${legend}</div>` : ''}<div class="test-body">${body}</div></div>`;
  const key = (c, l) => `<span><i class="${c}"></i>${l}</span>`;
  const two = key('c-blue', 'Planner alone') + key('c-light', 'Planner + robot model');
  return `<div class="tests">
    ${card('Tools placed out of 4', 'Each filled square is a tool RoboDojo counted in its own slot. Only Astra and Opus 5.6 got any.', board)}
    ${card('When the planner said it was finished', `It happened in ${claims.length} of the ${planned().length} runs with a planner. RoboDojo didn’t pass any of them.`,
      `<div class="crow th"><span>Run</span><span>Planner said</span><span>RoboDojo counted</span><span></span></div>${claimRows}`)}
    ${card(`Movement steps used out of ${S.step_limit}`, 'Astra needed about half the steps. Opus 5.6 used fewer steps alone than with the robot model available.', chart(pairs(steps) + group('No planner', steps(run('robot'), 'c-ink'))), two + key('c-ink', 'Robot model alone'))}
    ${card('Thinking tokens used', 'Thinking more didn’t mean placing more tools. Claude and GPT count tokens differently, so comparing the two companies is rough.', chart(pairs(tokens)), two)}
    ${card('Steps made by the robot model', 'Only in the planner + robot model runs. Astra and Opus 5.6 never used it.', chart(PLANNERS.map((p) => group(short(run(p)), share(run(`${p}-robot`)))).join('')), key('c-light', 'Robot model') + key('c-blue', 'Planner'))}
    </div>
    <div class="head-row"><p class="note">3+ means at least three. RoboDojo’s result looks the same if all four counted but its final check failed. In most runs with 0, several tools were in the box but not in their own slots.</p>${go('#/reflection', 'What these results can’t show')}</div>`;
}

// ------------------------------------------------------------------ Reflection
function pageReflection() {
  const rows = (cols, list, cls) => `<div class="card grid-table ${cls}"><div class="gt th">${cols.map((c) => `<span>${c}</span>`).join('')}</div>${list.map((r) => `<div class="gt">${r.map((c, i) => `<span data-l="${cols[i]}"${i ? '' : ' class="k"'}>${c}</span>`).join('')}</div>`).join('')}</div>`;
  return section('limits', 'Limitations', rows(['Limitation', 'Why it matters', 'Evidence', 'What would address it'], LIMITATIONS, 'four')) +
    section('mistakes', 'Main mistakes caught', `<div class="card">${MISTAKES.map(([t, why, fix]) => `<details class="m"><summary>${t}<i aria-hidden="true"></i></summary><div class="m-body"><div><small>Why it mattered</small>${why}</div><div><small>Fix</small>${fix}</div></div></details>`).join('')}</div>`) +
    section('next', 'Next steps', `<div class="next">${NEXT.map(([t, plan]) => `<div class="card"><h3>${t}</h3><p>${plan}</p></div>`).join('')}</div>`);
}

// ------------------------------------------------------------------ One run
const niceMax = (x) => [5, 10, 20, 30, 40, 60, 80, 100].find((m) => m >= x) || Math.ceil(x);
function chart(id, title, unit, lines, times, total) {
  const W = 600, H = 120, hi = niceMax(Math.max(...lines.flatMap((l) => l.values)));
  const y = (v) => 5 + (1 - Math.max(v, 0) / hi) * (H - 10), x = (t) => (t / total) * W;
  const path = (v) => v.map((q, i) => `${x(times[i]).toFixed(1)},${y(q).toFixed(1)}`).join(' ');
  const every = [15, 30, 60].find((s) => total / s <= 6) || 60;
  const ticks = Array.from({ length: Math.floor(total / every) + 1 }, (_, i) => i * every).filter((t) => t / total < 0.97);
  return `<div class="card chart" data-chart="${id}"><div class="chart-top"><b>${title}</b><div class="legend">${lines.map((l) => `<span><i class="${l.cls}"></i>${l.name} <b data-now="${l.key}"></b></span>`).join('')}</div></div>
    <div class="chart-body"><div class="y-ticks">${[hi, hi / 2, 0].map((v) => `<span style="top:${(y(v) / H) * 100}%">${v}${v === hi ? ` ${unit}` : ''}</span>`).join('')}</div>
    <div class="plot"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="${title} over the run">${[hi, hi / 2, 0].map((v) => `<line x1="0" x2="${W}" y1="${y(v)}" y2="${y(v)}" class="grid"/>`).join('')}
      ${lines.map((l) => `<polyline class="${l.cls}" points="${path(l.values)}"/>`).join('')}<line class="cursor" x1="0" x2="0" y1="0" y2="${H}"/></svg>
      <div class="x-ticks">${ticks.map((t) => `<span style="left:${(t / total) * 100}%">${clock(t)}</span>`).join('')}</div></div></div></div>`;
}
async function load(id) {
  if (id !== 'robot' && !details[id]) details[id] = await fetch(`data/runs/${id}.json`).then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); });
  return details[id];
}
function pageRun(id, d) {
  const r = run(id), i = ORDER.indexOf(id), prev = ORDER[i - 1], next = ORDER[i + 1];
  const arrow = (to, l, right) => (to ? `<a class="btn" href="#/run/${to}" aria-label="${l}: ${name(run(to))}">${right ? `${l} →` : `← ${l}`}</a>` : `<span class="btn off">${right ? `${l} →` : `← ${l}`}</span>`);
  const picker = ORDER.map((k) => `<a href="#/run/${k}" class="${k === id ? 'on' : ''}" title="${name(run(k))}: ${count(run(k))} of 4 tools" aria-label="${name(run(k))}"${k === id ? ' aria-current="page"' : ''}></a>`).join('');
  const top = `<div class="ep-top"><div class="head"><a class="back" href="#/runs">← All test runs</a><h1>${name(r)}</h1><span class="sub">${WHAT_HAPPENED[id]}.</span></div>
    <div class="ep-nav"><div class="picker"><span class="small">All ${S.runs.length} runs</span><div class="cells">${picker}</div></div>${arrow(prev, 'Previous')}${arrow(next, 'Next', true)}</div></div>`;
  const total = d ? d.times[d.times.length - 1] : 36;
  const metric = (label, value, avg, max, unit = '') => { const top_ = max || Math.max(value, avg) * 1.25 || 1;
    return `<div class="met"><div class="met-top"><span>${label}</span><b>${value}${unit}</b></div><div class="met-bar"><i style="width:${100 * value / top_}%"></i>${avg === null ? '' : `<u style="left:${100 * avg / top_}%"></u>`}</div>${avg === null ? '' : `<small>Planner average ${avg < 10 && unit ? avg.toFixed(1) : Math.round(avg)}${unit}</small>`}</div>`; };
  const stats = `<aside class="card side"><div class="side-head">This run</div><div class="mets">
      ${metric('Tools placed', placed(r), null, 4, r.score === 75 ? '+ of 4' : ' of 4')}${metric('Movement steps', r.steps, d ? mean('steps') : null, S.step_limit)}
      ${d ? metric('Planner time', r.minutes, mean('minutes'), 0, ' min') + metric('Distance hands moved', r.hand_path_m, mean('hand_path_m'), 0, ' m') + (r.arm === 'C' ? metric('Requests to robot model', r.robot_calls, null, 20) : metric('Grasps by the planner', r.grasps, null, 15)) : ''}</div>
      ${d ? '' : '<p class="side-note">RoboDojo ran this one without a planner. It saves the videos and the result, but no arm positions, so there are no charts.</p>'}</aside>`;
  const seg = d ? d.segments.map((s) => { const a = d.times[s.from], b = d.times[s.to]; return `<i class="${s.who === 'robot' ? 'c-light' : 'c-blue'}" style="left:${100 * a / total}%;width:${100 * (b - a) / total}%"></i>`; }).join('') : '<i class="c-light" style="left:0;width:100%"></i>';
  const who = d ? `<span><i class="c-blue"></i>Planner moving the arms</span>${r.arm === 'C' ? '<span><i class="c-light"></i>Robot model moving the arms</span>' : ''}` : '<span><i class="c-light"></i>Robot model moving the arms</span>';
  const player = `<div class="card player"><div class="screen"><video id="vid" playsinline preload="metadata" poster="media/start.jpg" src="media/runs/${id}.mp4" aria-label="Head camera and both wrist cameras"></video></div>
    <div class="tl"><button class="play" id="play" aria-label="Play">▶</button><div class="track"><div class="segs">${seg}</div><span class="ph" id="ph"></span><input id="seek" type="range" min="0" max="1000" value="0" aria-label="Position in the video"></div><span class="time num" id="time"></span></div>
    <div class="tl-foot"><div class="legend">${who}</div><div class="speeds" role="group" aria-label="Playback speed">${SPEEDS.map((s) => `<button class="btn${s === speed ? ' on' : ''}" data-speed="${s}">${s}x</button>`).join('')}</div></div></div>`;
  const LABEL = { said: 'Planner', robot: 'Asked the robot model', grasp: 'Grasp', release: 'Release' };
  const log = d ? `<aside class="card side log"><div class="side-head">What the planner said and did<small>Click a line to jump there</small></div><div class="log-list" id="log" tabindex="0">
      ${d.notes.map((n, k) => `<button class="note-row ${n.kind}" data-t="${d.times[n.step]}" data-k="${k}"><small><span>${LABEL[n.kind]}</span><span>${clock(d.times[n.step])}</span></small>${esc(n.kind === 'robot' ? `“${n.text}”` : n.text)}</button>`).join('')}</div></aside>`
    : `<aside class="card side"><div class="side-head">Instruction it was given</div><p class="quote">“Place each tool into its matching position in the toolbox, then reset the robot arm.”</p><p class="side-note">WALL-OSS doesn’t explain what it’s doing. It goes straight from pictures to movements.</p></aside>`;
  const arms = (what) => [{ key: `left_${what}`, name: 'Left', cls: 'c-ink', values: d[`left_${what}_cm`] }, { key: `right_${what}`, name: 'Right', cls: 'c-blue', values: d[`right_${what}_cm`] }];
  const charts = d ? `<div class="charts">${chart('height', 'Hand height above the table', 'cm', arms('height'), d.times, total)}${chart('open', 'Gripper opening', 'cm', arms('open'), d.times, total)}</div>` : '';
  return `<div class="stage">${top}<div class="ep">${stats}${player}${log}</div></div>${charts}`;
}
function wireRun(d) {
  const vid = document.getElementById('vid'), seek = document.getElementById('seek'), play = document.getElementById('play');
  const ph = document.getElementById('ph'), time = document.getElementById('time'), log = document.getElementById('log');
  const rows = log ? [...log.querySelectorAll('.note-row')] : [];
  let frame = 0, current = -1;
  const length = () => vid.duration || (d ? d.times[d.times.length - 1] : 36);
  const stepAt = (t) => { let a = 0, b = d.times.length - 1; while (a < b) { const m = (a + b + 1) >> 1; if (d.times[m] <= t + 0.02) a = m; else b = m - 1; } return a; };
  const draw = () => {
    const t = vid.currentTime, f = Math.min(1, t / length());
    ph.style.left = `${100 * f}%`; if (document.activeElement !== seek || !vid.paused) seek.value = 1000 * f;
    time.textContent = `${clock(t)} / ${clock(length())}`;
    if (!d) return;
    const step = stepAt(t);
    document.querySelectorAll('.cursor').forEach((c) => { c.setAttribute('x1', 600 * f); c.setAttribute('x2', 600 * f); });
    document.querySelectorAll('[data-now]').forEach((el) => { el.textContent = `${d[`${el.dataset.now}_cm`][step].toFixed(1)} cm`; });
    let k = -1; rows.forEach((row, n) => { if (Number(row.dataset.t) <= t + 0.05) k = n; });
    if (k !== current) { current = k; rows.forEach((row, n) => row.classList.toggle('on', n === k));
      if (k >= 0) log.scrollTo({ top: rows[k].offsetTop - log.offsetTop - 40, behavior: 'smooth' }); }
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
  const plots = [...document.querySelectorAll('.plot')];
  plots.forEach((p) => { p.onclick = (e) => { const b = p.getBoundingClientRect(); vid.currentTime = ((e.clientX - b.left) / b.width) * length(); }; });
  const keys = (e) => { if (e.key === ' ' && e.target === document.body) { e.preventDefault(); toggle(); } };
  document.addEventListener('keydown', keys);
  stop = () => { cancelAnimationFrame(frame); vid.pause(); document.removeEventListener('keydown', keys); };
  draw();
}

// ------------------------------------------------------------------ router
async function render() {
  const [page = '', arg] = location.hash.replace(/^#\/?/, '').split('/');
  if (stop) { stop(); stop = null; }
  const app = document.getElementById('app'), on = page === 'run' || page === 'all' ? 'runs' : page;
  document.getElementById('nav').innerHTML = NAV.map(([k, l]) => `<a href="#/${k}"${k === on ? ' class="on" aria-current="page"' : ''}>${l}</a>`).join('') + `<a class="out" href="${REPO}" target="_blank" rel="noopener">Code ↗</a>`;
  const pages = { '': pageHome, setup: pageSetup, runs: pageRuns, all: pageAll, results: pageResults, reflection: pageReflection };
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
    } else app.innerHTML = `<h1>Page not found</h1>${go('#/', 'Back to the demo')}`;
  } catch (err) { app.innerHTML = '<h1>This page didn’t load</h1><p class="note">Reload to try again.</p>'; console.error(err); }
  scrollTo(0, 0);
}
addEventListener('hashchange', render);
addEventListener('resize', wireFlow);
document.fonts?.ready.then(wireFlow);
fetch('data/site.json').then((r) => r.json()).then((s) => { S = s; render(); })
  .catch((err) => { document.getElementById('app').innerHTML = '<h1>The results didn’t load</h1><p class="note">Reload to try again.</p>'; console.error(err); });
