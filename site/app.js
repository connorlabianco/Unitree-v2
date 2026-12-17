'use strict';
/* UniTree v2 web app. Plain JavaScript with no dependencies; planning runs in the browser (engine.js) on JSON under data/. */
const $ = (s, r = document) => r.querySelector(s);
const QN = {1: 'Winter', 2: 'Spring', 3: 'Summer', 4: 'Fall'};
const qname = (c) => `${QN[c[4]]} ${c.slice(0, 4)}`;
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const f2 = (x) => (x == null ? '–' : (+x).toFixed(2));
const pc = (x) => (x == null ? '–' : Math.round(x * 100) + '%');
const main = $('#main');

// ---- data loading (cached) -------------------------------------------------------------------------------------
const cache = new Map();
function getJSON(path) {
  if (!cache.has(path)) {
    cache.set(path, fetch(path).then((r) => {
      if (!r.ok) throw new Error(`Could not load ${path} (${r.status})`);
      return r.json();
    }));
  }
  return cache.get(path);
}
// Must match shard_of() in scripts/export_static.py
const shardOf = (id) => {
  const i = id.lastIndexOf(' ');
  const subj = i >= 0 ? id.slice(0, i) : id;
  return subj.replace(/[^A-Za-z0-9]+/g, '_').replace(/^_+|_+$/g, '') || 'X';
};
const getCourse = async (id) => {
  const shard = await getJSON(`data/courses/${shardOf(id)}.json`).catch(() => ({}));
  return shard[id] || null;
};
const courseHref = (id) => `#/courses/${encodeURIComponent(id)}`;
const courseLink = (id) => `<a href="${courseHref(id)}">${esc(id)}</a>`;
const fmtUnits = (u) => (Array.isArray(u) ? `${u[0]}–${u[1]}` : u == null || u === 0 ? 'variable' : String(u));
const unitsLabel = (u) => (u === 1 ? '1 unit' : u == null || u === 0 ? 'units vary' : `${fmtUnits(u)} units`);

// ---- routing ---------------------------------------------------------------------------------------------------
function route() {
  const raw = location.hash && location.hash.startsWith('#/') ? location.hash : '#/planner';
  const h = decodeURIComponent(raw.slice(1)).split('/').filter(Boolean);
  return {view: h[0] || 'planner', args: h.slice(1)};
}
async function render() {
  const {view, args} = route();
  stopRisk();
  if (!args.length) window.scrollTo(0, 0);
  document.querySelectorAll('nav a').forEach((a) => {
    if (a.dataset.nav === view) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  });
  document.title = `UniTree v2: ${{planner: 'Planner', next: 'Next courses', courses: 'Course explorer', results: 'Results'}[view] || 'Planner'}`;
  try {
    if (view === 'courses' && $('#q') && $('#detail')) {   // already on the explorer: keep the search box and hits, swap the detail
      const id = args.join('/');
      if (id) await showCourse(id); else $('#detail').innerHTML = '';
    } else if (view === 'courses') await viewCourses(args.join('/'));
    else if (view === 'results') await viewResults();
    else if (view === 'next') await viewNext();
    else await viewPlanner();
  } catch (e) {
    main.innerHTML = `<div class="panel"><h2>Something went wrong</h2><p>${esc(e.message)}</p><p class="muted">If you opened index.html from disk, serve the folder over HTTP instead (for example <code>python -m http.server</code>); browsers block fetch() on file:// URLs.</p></div>`;
  }
}
window.addEventListener('hashchange', () => { render(); });

// ---- student profile, kept in this browser only ------------------------------------------------------------------
const DEFAULTS = {major: 'BS_CMPSC', completed: [], start: '20271', maxUnits: 18, summer: false, objective: 'fewest'};
const state = {...DEFAULTS};
try { Object.assign(state, JSON.parse(localStorage.getItem('unitree') || '{}')); } catch { /* storage unavailable */ }
const save = () => { try { localStorage.setItem('unitree', JSON.stringify(state)); } catch { /* storage unavailable */ } };

let engineData = null;
async function loadEngine() {
  if (!engineData) {
    engineData = Engine.load(await getJSON('data/planner.json'));
    engineData.byKey = new Map([...engineData.known].map((id) => [id.replace(/\s+/g, '').toUpperCase(), id]));
    const m = engineData.majors.get(state.major);
    if (!m || m.status === 'failed') state.major = DEFAULTS.major;
    state.completed = state.completed.filter((c) => engineData.known.has(c));
    if (!startQuarters(engineData).includes(state.start)) state.start = DEFAULTS.start;
  }
  return engineData;
}
const startQuarters = (d) => d.quarters.filter((q) => q >= DEFAULTS.start && q[4] !== '3').slice(0, 6);
const EXAMPLE = ['MATH 3A', 'MATH 3B', 'MATH 4A', 'CMPSC 8', 'CMPSC 16', 'CMPSC 24', 'PHYS 7A', 'WRIT 2'];

function profileHtml(d) {
  const majors = [...d.majors.values()].filter((m) => m.status !== 'failed');
  const missing = d.majors.size - majors.length;
  return `<section class="panel" aria-labelledby="ctl">
    <h2 id="ctl">About you</h2>
    <label for="major">Major</label>
    <select id="major">${majors.map((m) => `<option value="${esc(m.id)}"${m.id === state.major ? ' selected' : ''}>${esc(m.name)}${m.status === 'partial' ? ' (partial requirements)' : ''}</option>`).join('')}</select>
    <label for="add">Completed courses</label>
    <input type="text" id="add" placeholder="e.g. MATH 3A, CMPSC 16" autocomplete="off" aria-describedby="addhelp">
    <div id="suggest" class="suggest"></div>
    <p class="muted small" id="addhelp">Type a course and press Enter, or paste a list separated by commas.</p>
    <p id="addmsg" class="small" role="status"></p>
    <div id="done"></div>
    <div class="row2">
      <div><label for="start">Start planning in</label>
        <select id="start">${startQuarters(d).map((q) => `<option value="${q}"${q === state.start ? ' selected' : ''}>${qname(q)}</option>`).join('')}</select></div>
      <div><label for="units">Units per quarter, at most</label>
        <select id="units">${[12, 13, 14, 15, 16, 17, 18, 19, 20, 21].map((u) => `<option${u === state.maxUnits ? ' selected' : ''}>${u}</option>`).join('')}</select></div>
    </div>
    <fieldset><legend>When there is a choice, prefer</legend>
      <label class="radio"><input type="radio" name="obj" value="fewest"${state.objective === 'fewest' ? ' checked' : ''}><span>Fewest extra courses</span></label>
      <label class="radio"><input type="radio" name="obj" value="gpa"${state.objective === 'gpa' ? ' checked' : ''}><span>Highest expected GPA</span></label>
    </fieldset>
    <label class="chk"><input type="checkbox" id="summer"${state.summer ? ' checked' : ''}> Include summer quarters</label>
    <p class="muted small">Everything is calculated in your browser. Your courses are not sent anywhere.${missing ? ` ${missing} majors are not listed because their requirement sheets could not be read.` : ''}</p>
  </section>`;
}

function wireProfile(d, update) {
  const add = $('#add'), box = $('#suggest'), msg = $('#addmsg');
  const changed = () => { save(); drawDone(); update(); };
  const drawDone = () => {
    $('#done').innerHTML = state.completed.length
      ? `<ul class="chips">${state.completed.map((c) => `<li><button type="button" class="chip" data-remove="${esc(c)}" aria-label="Remove ${esc(c)}">${esc(c)} <span aria-hidden="true">&times;</span></button></li>`).join('')}</ul><button type="button" class="link" id="clear">Clear all</button>`
      : '<button type="button" class="link" id="example">Try an example student</button>';
  };
  const addCourses = (ids) => { state.completed = [...new Set([...state.completed, ...ids])].sort(); changed(); };
  const find = (t) => d.byKey.get(t.replace(/\s+/g, '').toUpperCase());
  const matches = () => {
    const k = add.value.replace(/\s+/g, '').toUpperCase();
    if (k.length < 2 || /[,;\n]/.test(add.value)) return [];
    const t = add.value.trim().toLowerCase(), out = [];
    for (const [key, id] of d.byKey) if (key.startsWith(k) && !state.completed.includes(id)) out.push(id);
    if (out.length < 8) for (const [id, title] of d.titles) if (title.toLowerCase().includes(t) && d.catalog.has(id) && !out.includes(id) && !state.completed.includes(id)) { out.push(id); if (out.length >= 8) break; }
    return out.sort((a, b) => a.length - b.length || (a < b ? -1 : 1)).slice(0, 8);
  };
  const submit = () => {
    const parts = add.value.split(/[,;\n]+/).map((x) => x.trim()).filter(Boolean);
    if (!parts.length) return;
    const ok = [], bad = [];
    for (const x of parts) { const id = find(x); if (id) ok.push(id); else bad.push(x); }
    if (!ok.length && parts.length === 1 && matches().length) ok.push(matches()[0]), bad.pop();
    add.value = ''; box.innerHTML = '';
    msg.textContent = bad.length ? `Not found: ${bad.join(', ')}` : '';
    if (ok.length) addCourses(ok);
  };
  add.addEventListener('input', () => {
    msg.textContent = '';
    box.innerHTML = matches().map((id) => `<button type="button" data-add="${esc(id)}"><strong>${esc(id)}</strong> ${esc(d.titles.get(id))}</button>`).join('');
  });
  add.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); submit(); } });
  box.addEventListener('click', (e) => { const b = e.target.closest('[data-add]'); if (b) { add.value = ''; box.innerHTML = ''; addCourses([b.dataset.add]); add.focus(); } });
  $('#done').addEventListener('click', (e) => {
    const b = e.target.closest('button'); if (!b) return;
    if (b.id === 'example') { state.major = 'BS_CMPSC'; $('#major').value = state.major; addCourses(EXAMPLE.filter((c) => d.known.has(c))); return; }
    state.completed = b.id === 'clear' ? [] : state.completed.filter((c) => c !== b.dataset.remove);
    changed(); add.focus();
  });
  $('#major').addEventListener('change', (e) => { state.major = e.target.value; changed(); });
  $('#start').addEventListener('change', (e) => { state.start = e.target.value; changed(); });
  $('#units').addEventListener('change', (e) => { state.maxUnits = +e.target.value; changed(); });
  $('#summer').addEventListener('change', (e) => { state.summer = e.target.checked; changed(); });
  main.querySelectorAll('input[name=obj]').forEach((r) => r.addEventListener('change', (e) => { state.objective = e.target.value; changed(); }));
  drawDone();
}

// ---- planner ---------------------------------------------------------------------------------------------------
const offerLabel = (c) => (c.source === 'new' ? 'assumed (no past records)' : `${c.source === 'model' ? 'predicted' : 'recent pattern'} (${pc(c.prob)})`);
const gpaCell = (c) => (c.gpa == null ? '' : `${f2(c.gpa)} <span class="ci">${c.range ? `(${c.range[0].toFixed(1)}–${c.range[1].toFixed(1)})` : '(subject average)'}</span>`);
let riskWorker = null;

async function viewPlanner() {
  main.innerHTML = '<p class="muted">Loading the planner...</p>';
  const d = await loadEngine();
  main.innerHTML = `<div class="grid2">${profileHtml(d)}<section id="out" aria-live="polite"></section></div>`;
  const update = () => { stopRisk(); $('#out').innerHTML = planHtml(d); $('#riskrun')?.addEventListener('click', runRisk); };
  wireProfile(d, update);
  update();
}

function planHtml(d) {
  const done = new Set(state.completed), m = d.majors.get(state.major);
  const p = new Engine.Planner(d).generate(state.major, done, {start: state.start, maxUnits: state.maxUnits, summer: state.summer, objective: state.objective});
  const v = Engine.validate(d, p, done), rows = p.quarters.flatMap((q) => q.courses), units = p.quarters.reduce((s, q) => s + q.units, 0);
  const partial = m.status === 'partial' ? '<span class="badge warn">partial requirements</span>' : '';
  const skipped = p.skipped.length ? `<details><summary>${p.skipped.length} requirement${p.skipped.length === 1 ? '' : 's'} not planned</summary><p class="muted small">The catalog does not list the courses for these, or none can be scheduled.</p><ul class="plain small">${p.skipped.map((x) => `<li>${esc(x)}</li>`).join('')}</ul></details>` : '';
  if (!rows.length) {
    const nothing = v.valid ? (Engine.namedCourses(m.tree).size ? 'You have completed every requirement this planner can read for this major.' : 'The requirement sheet for this major lists no specific courses, so there is nothing to plan.') : 'No plan could be made from the requirements that can be read.';
    return `<div class="panel"><h2>${esc(m.name)} ${partial}</h2><p>${nothing}</p>${skipped}</div>`;
  }
  const quarters = p.quarters.map((q) => `
    <div class="qhead">${qname(q.quarter)} <span class="badge">${q.units} units</span>${q.gpa ? `<span class="badge warn">expected GPA ${f2(q.gpa)}</span>` : ''}</div>
    <div class="tablewrap"><table><caption class="sr">${qname(q.quarter)} courses</caption>
      <thead><tr><th scope="col">Course</th><th scope="col">Title</th><th scope="col" class="num">Units</th><th scope="col">Expected GPA (80% range)</th><th scope="col">Offered</th></tr></thead>
      <tbody>${q.courses.map((c) => `<tr><td>${courseLink(c.id)}</td><td>${esc(d.titles.get(c.id))}</td><td class="num">${c.units}${c.unitsAssumed ? '*' : ''}</td><td>${gpaCell(c)}</td><td class="muted">${offerLabel(c)}</td></tr>`).join('')}</tbody></table></div>`).join('');
  const notes = ['Offerings are predictions from past grade records, not the published schedule. Check GOLD before you register.',
    'Class standing, consent and major restrictions are not checked.', 'Expected GPA is the forecast average for past students in a course, not a prediction of your grade.'];
  if (rows.some((c) => c.source === 'new')) notes.push('Courses with no past records are assumed to run. Confirm them with the department.');
  if (rows.some((c) => c.unitsAssumed)) notes.push('* The catalog gives no fixed unit count, so 4 is assumed.');
  return `<div class="panel"><h2>${esc(m.name)} <span class="badge ${v.valid ? 'ok' : 'bad'}">${v.valid ? 'passes rule check' : 'incomplete plan'}</span>${partial}${p.gpa ? `<span class="badge gold">expected GPA ${f2(p.gpa)}</span>` : ''}</h2>
    <p class="muted">${rows.length} course${rows.length === 1 ? '' : 's'}, ${units} units, finishing ${qname(p.quarters[p.quarters.length - 1].quarter)}.${v.valid ? ' Prerequisite order, unit limits and requirement coverage were checked separately.' : ''}</p>
    ${v.valid ? '' : `<div class="callout"><strong>What is missing</strong><ul class="plain small">${v.errors.slice(0, 8).map((e) => `<li>${esc(e)}</li>`).join('')}</ul></div>`}
    ${p.note ? `<p class="muted">${esc(p.note)}</p>` : ''}${skipped}${quarters}
    <h3>Good to know</h3><ul class="plain small">${notes.map((x) => `<li>${x}</li>`).join('')}</ul></div>
    ${v.valid ? `<div class="panel" id="riskpanel"><h2>Schedule risk <span class="badge warn">${esc(d.riskStatus)}</span></h2>
      <p class="muted small">Simulates which courses actually run and replans when one does not.${state.objective === 'gpa' ? ' It uses the plan with the fewest extra courses.' : ''}</p>
      <div id="riskbody"><button type="button" id="riskrun">Run 300 simulations</button></div></div>` : ''}`;
}

function stopRisk() { if (riskWorker) { riskWorker.terminate(); riskWorker = null; } }
function runRisk() {
  stopRisk();
  const body = $('#riskbody');
  body.innerHTML = '<progress max="1" value="0" aria-label="Simulation progress"></progress>';
  riskWorker = new Worker('worker.js');
  riskWorker.onerror = () => { body.innerHTML = '<p>The simulation could not run in this browser.</p>'; stopRisk(); };
  riskWorker.onmessage = ({data: x}) => {
    if (x.progress) { body.firstChild.value = x.progress; return; }
    body.innerHTML = x.error ? `<p>The simulation failed: ${esc(x.error)}</p>` : riskHtml(x.result);
    stopRisk();
  };
  riskWorker.postMessage({majorId: state.major, completed: state.completed, options: {start: state.start, maxUnits: state.maxUnits, summer: state.summer, samples: 300}});
}
function riskHtml(r) {
  if (!r.feasible) return '<p>There is no complete plan to simulate.</p>';
  const head = r.inWindow ? `<p>You finish by ${qname(r.lastQuarter)} in <strong>${pc(r.onTime)}</strong> of ${r.samples} simulations. Average delay: ${r.expectedDelay.toFixed(1)} quarters.</p>`
    : `<p>This plan ends in ${qname(r.lastQuarter)}, later than the offering model was tested, so no percentage is shown.</p>`;
  const rows = r.fragile.filter((x) => x.share >= 0.01);
  return `${head}${rows.length ? `<div class="tablewrap"><table><thead><tr><th scope="col">Course to watch</th><th scope="col">Planned for</th><th scope="col">Delays you if it does not run, in</th></tr></thead><tbody>${rows.map((x) => `<tr><td>${courseLink(x.id)}</td><td>${qname(x.quarter)}</td><td>${pc(x.share)} of simulations</td></tr>`).join('')}</tbody></table></div>` : '<p class="muted">No single course repeatedly caused a delay.</p>'}
    <p class="muted small">Based on past offering patterns only. It ignores seats, waitlists, grades and petitions, and is not your chance of graduating on time. In backtests it was about as good as a simpler rule based on recent offerings.</p>`;
}

// ---- what can I take next --------------------------------------------------------------------------------------
async function viewNext() {
  main.innerHTML = '<p class="muted">Loading...</p>';
  const d = await loadEngine();
  main.innerHTML = `<div class="grid2">${profileHtml(d)}<section id="out" aria-live="polite"></section></div>`;
  let scope = 'major', subject = '';
  const update = () => {
    const done = new Set(state.completed);
    const all = Engine.eligible(d, done, state.start, {majorId: scope === 'major' ? state.major : null});
    const subjects = [...new Set(all.map((x) => x.id.slice(0, x.id.lastIndexOf(' '))))].sort();
    if (!subjects.includes(subject)) subject = '';
    const list = all.filter((x) => !subject || x.id.slice(0, x.id.lastIndexOf(' ')) === subject), shown = list.slice(0, 150);
    $('#out').innerHTML = `<div class="panel"><h2>What you can take in ${qname(state.start)}</h2>
      <div class="row2"><div><label for="scope">Show</label><select id="scope"><option value="major"${scope === 'major' ? ' selected' : ''}>Courses named in my major</option><option value="all"${scope === 'all' ? ' selected' : ''}>All courses</option></select></div>
      <div><label for="subject">Subject</label><select id="subject"><option value="">All subjects</option>${subjects.map((x) => `<option${x === subject ? ' selected' : ''}>${esc(x)}</option>`).join('')}</select></div></div>
      <p class="muted">${list.length.toLocaleString()} course${list.length === 1 ? '' : 's'} you meet the course prerequisites for and that will probably run${list.length > shown.length ? `, showing the first ${shown.length}. Pick a subject to narrow it down` : ''}.</p>
      ${shown.length ? `<div class="tablewrap"><table><thead><tr><th scope="col">Course</th><th scope="col">Title</th><th scope="col" class="num">Units</th><th scope="col">Offered</th><th scope="col">Also required (not checked)</th></tr></thead>
      <tbody>${shown.map((x) => `<tr><td>${courseLink(x.id)}</td><td>${esc(d.titles.get(x.id))}</td><td class="num">${d.units.get(x.id) ?? 'varies'}</td><td class="muted">${pc(x.prob)}</td><td class="muted small">${esc([...new Set(x.conditions)].join('; '))}</td></tr>`).join('')}</tbody></table></div>` : ''}</div>`;
    $('#scope').addEventListener('change', (e) => { scope = e.target.value; update(); });
    $('#subject').addEventListener('change', (e) => { subject = e.target.value; update(); });
  };
  wireProfile(d, update);
  update();
}

// ---- course explorer -------------------------------------------------------------------------------------------
async function viewCourses(id) {
  main.innerHTML = `
  <section class="panel"><h2>Course explorer</h2>
    <label for="q">Search courses by ID, title, units or prerequisite text</label>
    <input type="search" id="q" placeholder="e.g. CMPSC 130A, linear algebra, 4 units" autocomplete="off" aria-describedby="qhelp">
    <label class="chk"><input type="checkbox" id="full"> Also search prerequisite text (loads one extra file)</label>
    <p class="muted small" id="qhelp">IDs and titles search instantly; course pages load their data on demand.</p>
    <div id="hits" aria-live="polite"></div>
  </section>
  <section id="detail" aria-live="polite"></section>`;
  const index = await getJSON('data/courses/index.json');
  const keyed = index.map((r) => ({id: r[0], t: r[1], u: r[2], k: r[0].toLowerCase().replace(/\s+/g, ''), tl: r[1].toLowerCase()}));
  let texts = null;
  const search = async () => {
    const raw = $('#q').value.trim();
    const box = $('#hits');
    if (raw.length < 2) { box.innerHTML = ''; return; }
    const ql = raw.toLowerCase(), qk = ql.replace(/\s+/g, '');
    const full = $('#full').checked;
    if (full && !texts) texts = await getJSON('data/courses/search_text.json');
    const m = /^(\d+(?:\.\d+)?)\s*units?$/.exec(ql);
    const hits = [];
    for (const r of keyed) {
      let rank = 9;
      if (r.k === qk) rank = 0; else if (r.k.startsWith(qk)) rank = 1; else if (r.k.includes(qk)) rank = 2; else if (r.tl.includes(ql)) rank = 3;
      else if (m && ((Array.isArray(r.u) && +m[1] >= r.u[0] && +m[1] <= r.u[1]) || r.u === +m[1])) rank = 5;
      else if (full && texts[r.id] && texts[r.id].toLowerCase().includes(ql)) rank = 4;
      if (rank < 9) hits.push([rank, r]);
    }
    hits.sort((a, b) => a[0] - b[0] || (a[1].id < b[1].id ? -1 : 1));
    const shown = hits.slice(0, 40);
    box.innerHTML = shown.length
      ? `<p class="muted small">${hits.length} match${hits.length === 1 ? '' : 'es'}${hits.length > shown.length ? `, showing the first ${shown.length}` : ''}.</p><ul class="results-list">${shown.map(([, r]) => `<li><a href="${courseHref(r.id)}"><span class="id">${esc(r.id)}</span><span>${esc(r.t)}</span><span class="u">${unitsLabel(r.u)}</span></a></li>`).join('')}</ul>`
      : `<p class="muted">No matches${full ? '' : ' in IDs and titles. Tick the box above to search prerequisite text too'}.</p>`;
  };
  let timer;
  $('#q').addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(search, 120); });
  $('#full').addEventListener('change', search);
  if (id) await showCourse(id);
}

async function showCourse(id) {
  const box = $('#detail');
  const c = await getCourse(id);
  if (!c) { box.innerHTML = `<div class="panel"><h2>${esc(id)}</h2><p class="muted">This course is not in the exported catalog.</p></div>`; return; }
  const g = c.g, f = c.f;
  const pcs = (x) => `${Math.round(x * 100)}%`;
  const grades = !g ? '<p class="muted">No grade records for this course.</p>'
    : g.hidden ? `<p class="muted">Fewer than 10 students on record: hidden.</p>`
    : `<p>Mean GPA <strong>${f2(g.gpa)}</strong> <span class="ci">(95% bootstrap interval ${f2(g.lo)}–${f2(g.hi)})</span>; ${pcs(g.pa)} A's <span class="ci">(${pcs(g.pa_lo)}–${pcs(g.pa_hi)})</span>; n = ${g.n.toLocaleString()} students over ${g.nq} offerings.</p>
       <p class="muted small">Course-level aggregate of Daily Nexus registrar data (classes with at least 5 students). Historical context, not a prediction of your grade; a course average also reflects who enrolls, not only how hard it is.</p>`;
  const fc = !f ? '<p class="muted">No GPA forecast for this course (not enough recent grade history).</p>'
    : `<p>Forecast mean GPA for its next graded offering <strong>${f2(f.e)}</strong>; split-conformal 80% interval <strong>${f2(f.lo80)}–${f2(f.hi80)}</strong>, 90% interval ${f2(f.lo90)}–${f2(f.hi90)}. <span class="muted small">Last graded quarter in the data: ${f.last ? qname(f.last) : 'unknown'}; mean class size ${f.size != null ? Math.round(f.size) : '–'}.</span></p>
       <p class="muted small">This is the forecast mean GPA of a class of past students, not a prediction of your own grade. See Results for how well such forecasts held up on later quarters.</p>`;
  const off = !c.o ? '<p class="muted">No offering predictions for this course (never seen in grade records or the schedule).</p>'
    : `<div class="bars" role="list" aria-label="Predicted probability that the course is offered">${c.o.map(([q, p, pred]) => `<div class="bar-row" role="listitem"><span>${qname(q)}</span><span class="bar-track"><span class="bar-fill" style="display:block;width:${Math.round(p * 100)}%"></span></span><span>${Math.round(p * 100)}%${pred ? ' ✓' : ''}</span></div>`).join('')}</div>
       <p class="muted small">Calibrated offering model, next 12 quarters; a check mark means probability of at least 50%. The probability is for a graded offering (a class with at least 5 students), not whether the course runs at all.</p>`;
  const dep = c.dep ? `<p class="muted">${c.dep[1]} course${c.dep[1] === 1 ? '' : 's'} depend on this one (${c.dep[0]} directly, ${c.dep[1]} counting indirect dependents).</p>` : '';
  box.innerHTML = `<div class="panel"><h2>${esc(id)} <span class="muted">${esc(c.t || '')}</span>${c.nc ? '<span class="badge warn">not in current catalog</span>' : ''}</h2>
    <p class="muted">${unitsLabel(c.u)}</p>
    <p class="muted small">Course descriptions are not republished here; see the official UCSB General Catalog (catalog.ucsb.edu).</p>
    <h3>Prerequisites</h3>
    <p>${esc(c.p || 'No prerequisite text on record.')}</p>
    ${await graphSvg(id, c.tr)}
    ${dep}
    <h3>Grade statistics (course level)</h3>${grades}
    <h3>GPA forecast</h3>${fc}
    <h3>Will it be offered? Next 12 quarters</h3>${off}
  </div>`;
  box.scrollIntoView({block: 'start'});
  $('#detail h2').setAttribute('tabindex', '-1');
}

// ---- prerequisite tree (left = requirements, right = the course) -----------------------------------------------
function layout(tree) {
  const nodes = [], edges = []; let leaf = 0;
  const walk = (n, depth) => {
    const me = {id: nodes.length, depth};
    nodes.push(me);
    if (n.op) {
      me.kind = n.op; me.label = n.op;
      const ys = n.args.map((a) => { const k = walk(a, depth + 1); edges.push([k.id, me.id]); return k.y; });
      me.y = ys.reduce((a, b) => a + b, 0) / ys.length;
    } else if (n.course) { me.kind = 'course'; me.label = n.course; me.n = n; me.y = leaf++; }
    else { me.kind = 'other'; me.label = n.other; me.y = leaf++; }
    return me;
  };
  const root = walk(tree, 1);
  return {nodes, edges, root, leaves: leaf, maxDepth: Math.max(...nodes.map((n) => n.depth))};
}
async function graphSvg(courseId, tree) {
  if (!tree) return '<p class="muted">No prerequisites on record.</p>';
  const L = layout(tree), dx = 190, dy = 30, pad = 10, W = (L.maxDepth + 1) * dx + 40, H = Math.max(L.leaves, 1) * dy + 2 * pad;
  const X = (d) => W - 130 - d * dx, Y = (y) => pad + y * dy + 12;
  const tgtY = Y(L.root.y);
  let s = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="Prerequisite tree for ${esc(courseId)}"><title>Prerequisite tree for ${esc(courseId)}</title>
    <defs><marker id="arr" markerWidth="8" markerHeight="8" refX="6" refY="3" orient="auto"><path d="M0 0 L6 3 L0 6 z" class="arrow"/></marker></defs>`;
  for (const [a, b] of L.edges) s += `<path class="e" d="M${X(L.nodes[a].depth) + 62} ${Y(L.nodes[a].y)} H${X(L.nodes[b].depth) - 4} V${Y(L.nodes[b].y)}"/>`;
  s += `<path class="e" d="M${X(1) + 62} ${tgtY} H${W - 90}" marker-end="url(#arr)"/>
        <rect class="n-target" x="${W - 88}" y="${tgtY - 13}" width="84" height="26" rx="6"/><text class="t-target" x="${W - 46}" y="${tgtY + 4}" text-anchor="middle">${esc(courseId)}</text>`;
  const known = new Set((await getJSON('data/courses/index.json')).map((r) => r[0]));
  for (const n of L.nodes) {
    const x = X(n.depth), y = Y(n.y);
    if (n.kind === 'AND' || n.kind === 'OR') {
      const w = n.kind === 'AND' ? 34 : 28;
      s += `<rect class="${n.kind === 'AND' ? 'g-and' : 'g-or'}" x="${x + 20}" y="${y - 10}" width="${w}" height="20" rx="10"/><text class="t-gate" x="${x + 20 + w / 2}" y="${y + 4}" text-anchor="middle">${n.kind}</text>`;
    } else if (n.kind === 'course') {
      const gr = n.n.min_grade ? ` ≥${n.n.min_grade}` : '', cc = n.n.concurrent ? ' (conc.)' : '';
      const body = `<rect class="n-course" x="${x - 70}" y="${y - 12}" width="132" height="24" rx="6"/><text x="${x - 4}" y="${y + 4}" text-anchor="middle">${esc(n.label + gr + cc)}</text>`;
      s += known.has(n.label) ? `<a href="${courseHref(n.label)}" aria-label="${esc(n.label)}">${body}</a>` : body;
    } else {
      const t = n.label.length > 24 ? n.label.slice(0, 23) + '…' : n.label;
      s += `<rect class="n-other" x="${x - 70}" y="${y - 12}" width="132" height="24" rx="6"/><text x="${x - 4}" y="${y + 4}" text-anchor="middle"><title>${esc(n.label)}</title>${esc(t)}</text>`;
    }
  }
  return `<div class="svgwrap">${s}</svg></div><p class="muted small">Gold AND and purple OR gates. Dashed boxes are non-course conditions (standing, consent, major restriction), which the planner does not check.</p>`;
}

// ---- results ---------------------------------------------------------------------------------------------------
async function viewResults() {
  const r = await getJSON('data/results.json');
  const card = (h) => `<div class="card"><div class="l">${esc(h.label)}</div><div class="v">${esc(h.value)}</div><div class="s">${esc(h.sub)}</div><span class="src">${esc(h.source)}</span></div>`;
  const sec = (s) => `<section class="panel" aria-labelledby="s-${esc(s.id)}"><h2 id="s-${esc(s.id)}">${esc(s.title)}</h2>
    ${s.table ? `<div class="tablewrap"><table><thead><tr>${s.table.columns.map((c) => `<th scope="col">${esc(c)}</th>`).join('')}</tr></thead><tbody>${s.table.rows.map((row) => `<tr>${row.map((v, i) => i === 0 ? `<th scope="row">${esc(v)}</th>` : `<td>${esc(v)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>` : ''}
    ${s.notes.length ? `<ul class="plain small">${s.notes.map((n) => `<li>${esc(n)}</li>`).join('')}</ul>` : ''}
    <span class="src">Source: ${esc(s.source)}</span></section>`;
  main.innerHTML = `<section aria-labelledby="hl"><h2 id="hl" style="margin-top:16px">Headline measured results</h2>
    <p class="muted small">Every number on this page was read from a JSON report produced by the pipeline when the site was exported; each card names its source file.</p>
    <div class="cards">${r.headline.map(card).join('')}</div></section>
    ${r.sections.map(sec).join('')}
    <section class="panel" aria-labelledby="cav"><h2 id="cav">Limitations</h2>
      <ul class="plain">${r.caveats.map((c) => `<li>${esc(c.text)} <span class="src">${esc(c.source)}</span></li>`).join('')}</ul></section>`;
}

// ---- boot ------------------------------------------------------------------------------------------------------
getJSON('data/manifest.json').then((m) => {
  $('#meta').textContent = `${m.n_majors} majors and ${m.courses.n_courses.toLocaleString()} courses. Offering predictions run through ${qname(m.last_quarter)}.`;
  $('#gen').textContent = `Data exported ${m.generated_utc.slice(0, 10)}.`;
}).catch((e) => { $('#meta').textContent = e.message; });
render();

// the skip link must not be treated as a route
document.querySelector('.skip')?.addEventListener('click', (e) => { e.preventDefault(); main.setAttribute('tabindex', '-1'); main.focus(); });
