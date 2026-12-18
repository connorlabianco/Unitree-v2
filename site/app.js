'use strict';
/* UniTree v2 web app. Plain JavaScript with no dependencies; planning runs in the browser (engine.js, degree.js) on JSON under data/. */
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
const regular = (q) => q[4] !== '3';
const step = (q, n) => { let i = Engine.quarterIndex(q); for (let k = 0; k < Math.abs(n);) { i += Math.sign(n); if (i % 4 !== 2) k++; } return Engine.indexToCode(i); };
const range = (a, b) => { const out = []; for (let i = Engine.quarterIndex(a); i <= Engine.quarterIndex(b); i++) out.push(Engine.indexToCode(i)); return out; };
const NEXT = (() => { const t = new Date(); return step(`${t.getFullYear()}${Math.floor(t.getMonth() / 3) + 1}`, 1); })();   // the next fall, winter or spring quarter
const DEFAULTS = {v: 2, majors: ['BS_CMPSC'], taken: {}, rejected: [], wanted: [], began: '', start: NEXT, finish: '', maxUnits: 18, summer: false, objective: 'fewest', met: {B: 1}, otherUnits: 0, view: 'chart', transfer: false, transferUnits: 0, geDone: true, prepDone: true, avoidFull: false, noSeat: [], enrolled: {}, addMore: null, units: {}, pins: {}, loads: {}, limit: 1};
const clone = (x) => JSON.parse(JSON.stringify(x));
let state = clone(DEFAULTS), undo = null;
try {
  const old = JSON.parse(localStorage.getItem('unitree') || '{}');
  if (old.v === 2) { state = {...state, ...old}; if (!old.limit && old.maxUnits === 21) state.maxUnits = Degree.AUTO; }           // 21 used to be the highest choice, so it meant no limit
  else Object.assign(state, {majors: [old.major || DEFAULTS.majors[0]], taken: Object.fromEntries((old.completed || []).map((c) => [c, ''])), maxUnits: old.maxUnits || 18, summer: !!old.summer, objective: old.objective || 'fewest'});
} catch { /* storage unavailable */ }
const save = () => { try { localStorage.setItem('unitree', JSON.stringify(state)); } catch { /* storage unavailable */ } };

let engineData = null;
async function loadEngine() {
  if (!engineData) {
    const [planner, degrees, schedule] = await Promise.all([getJSON('data/planner.json'), getJSON('data/degrees.json'), getJSON('data/schedule.json').catch(() => null)]);
    const d = Engine.load(planner), D = Degree.load(d, degrees, schedule);
    D.choices = [...D.majors.values()].filter((m) => m.sections.some((s) => s.kind === 'ud'));
    state.majors = state.majors.filter((m) => D.choices.some((c) => c.id === m));
    if (!state.majors.length) state.majors = [...DEFAULTS.majors];
    for (const c of Object.keys(state.taken)) if (!D.d.known.has(c)) delete state.taken[c];
    if (state.start < NEXT) state.start = NEXT;
    settle();
    if (state.finish && state.finish < state.start) state.finish = '';
    engineData = D;
  }
  return engineData;
}
const CREDIT = 'T';                                                        // "quarter" of a course that came from another school or an exam
const MAX_TRANSFER = 105;                                                  // quarter units UCSB accepts from non-UC schools
/* classes the student is in now: those of the quarter the plan starts from. Earlier ones become completed courses. */
const enrolledNow = () => Object.keys(state.enrolled).filter((c) => state.enrolled[c] === state.start);
const settle = () => {
  for (const set of [state.enrolled, state.pins]) for (const [c, q] of Object.entries(set)) if (q < state.start) { state.taken[c] = q; delete set[c]; }
  for (const q of Object.keys(state.loads)) if (q < state.start) delete state.loads[q];
};
const ahead = () => range(state.start, step(state.start, 14));               // quarters a class can be put in
const limitText = (u) => (u === Degree.AUTO ? 'No limit' : `${u}`);
const unitsFor = (D, c) => state.units[c] ?? Engine.unitsOf(D.d, c);
const profile = () => ({...state, prepDone: state.transfer && state.prepDone, enrolled: enrolledNow(), skipFull: state.avoidFull, taken: Object.keys(state.taken), credited: Object.keys(state.taken).filter((c) => state.taken[c] === CREDIT),
  otherUnits: state.otherUnits + (state.transfer ? state.transferUnits : 0), met: state.transfer && state.geDone ? {all: 1, AMH: state.met.AMH || 0} : state.met});
const when = (q) => (q === CREDIT ? 'Transfer or exam credit' : q ? qname(q) : 'No quarter');
const pastQuarters = () => range(state.began || step(state.start, -12), Engine.indexToCode(Engine.quarterIndex(state.start) - 1)).reverse();
const day = (iso) => new Date(`${iso}T12:00:00`).toLocaleDateString('en-US', {month: 'short', day: 'numeric'});
const EXAMPLE = {majors: ['BS_STSDS', 'BA_ECON'], began: step(NEXT, -4), finish: step(NEXT, 7), courses: ['WRIT 2', 'MATH 3A', 'ECON 1', 'MATH 3B', 'ECON 2', 'PSTAT 10', 'MATH 4A', 'CMPSC 8', 'HIST 17B', 'MATH 6A', 'PSTAT 120A', 'ECON 10A']};
const TRANSFER_EXAMPLE = {majors: ['BS_STSDS'], began: step(NEXT, 0), finish: step(NEXT, 5), courses: ['MATH 3A', 'MATH 3B', 'MATH 4A', 'MATH 6A', 'CMPSC 8', 'CMPSC 16']};

const GE_NAME = {A1: 'Area A1: Writing', A2: 'Area A2: Writing', B: 'Area B: Foreign language', C: 'Area C: Science and math', D: 'Area D: Social science', E: 'Area E: Culture and thought', F: 'Area F: Arts', G: 'Area G: Literature',
  WRT: 'Writing requirement', QNT: 'Quantitative relationships', NWC: 'World cultures', EUR: 'European traditions', EUR_NWC: 'European traditions or world cultures', ETH: 'Ethnicity', AMH: 'American history'};
const GE_SHORT = {A1: 'A1', A2: 'A2', B: 'B', C: 'C', D: 'D', E: 'E', F: 'F', G: 'G', WRT: 'Writing', QNT: 'Quant', NWC: 'World', EUR: 'Europe', EUR_NWC: 'World/Europe', ETH: 'Ethnicity', AMH: 'US history'};
const shortMajor = (D, id) => D.majors.get(id).name.replace(/\s*-\s*(BA|BS|BFA|BM)\b.*/, '');
const areaOrder = [...Degree.AREAS, ...Degree.SPECIAL];

/* every change to the profile goes through here, so it can be undone */
let redraw = () => {};
function change(message, f) {
  undo = clone(state); f(); save(); redraw();
  if (message) toast(message);
}
function toast(message) {
  const t = $('#toast');
  t.innerHTML = `<span>${esc(message)}</span> <button type="button" class="link">Undo</button>`;
  t.hidden = false;
  clearTimeout(toast.timer); toast.timer = setTimeout(() => { t.hidden = true; }, 7000);
  t.querySelector('button').onclick = () => { if (undo) { state = undo; undo = null; save(); render(); } t.hidden = true; };
}
const without = (xs, id) => xs.filter((x) => x !== id);
const forget = (id) => { delete state.enrolled[id]; delete state.pins[id]; delete state.taken[id]; state.wanted = without(state.wanted, id); state.rejected = without(state.rejected, id); };
const act = {
  pin: (ids, q) => change(`${ids.length === 1 ? ids[0] : `${ids.length} classes`} put in ${qname(q)}.`, () => { for (const id of ids) { forget(id); state.pins[id] = q; state.noSeat = without(state.noSeat, `${id}|${q}`); } }),
  auto: (id) => change(`The planner picks the quarter for ${id}.`, () => { forget(id); state.wanted.push(id); }),
  drop: (id) => change(`${id} removed.`, () => { const mine = id in state.pins || state.wanted.includes(id); forget(id); if (!mine || needed(id)) state.rejected.push(id); }),
  load: (q, u) => change(u === '' ? `${qname(q)} follows your usual limit.` : u === 0 ? `Nothing more is planned in ${qname(q)}.` : `${qname(q)} is planned with up to ${u} units.`, () => { if (u === '') delete state.loads[q]; else state.loads[q] = u; }),
  enrolled: (ids) => change(ids.length === 1 ? `${ids[0]} marked as enrolled.` : `${ids.length} classes marked as enrolled.`, () => {
    for (const id of ids) { forget(id); state.enrolled[id] = state.start; state.noSeat = without(state.noSeat, `${id}|${state.start}`); }
  }),
  unenroll: (id) => change(`${id} is no longer marked as enrolled.`, () => { delete state.enrolled[id]; }),
  taken: (id, q = '') => change(`${id} marked as taken.`, () => { forget(id); state.taken[id] = q; }),
  reject: (id) => change(`${id} removed from your plan.`, () => { forget(id); state.rejected.push(id); }),
  want: (id) => change(`${id} added to your plan.`, () => { state.wanted = [...without(state.wanted, id), id]; state.rejected = without(state.rejected, id); }),
  noSeat: (id) => change(`${id} moved out of ${qname(state.start)}.`, () => { state.noSeat = [...state.noSeat, `${id}|${state.start}`]; state.wanted = without(state.wanted, id); delete state.pins[id]; }),
  gotSeat: (id) => change(`${id} can go back in ${qname(state.start)}.`, () => { state.noSeat = without(state.noSeat, `${id}|${state.start}`); }),
  swap: (from, to, q = '') => change(from ? `${from} swapped for ${to}.` : `${to} added to your plan.`, () => { if (from) { forget(from); state.rejected.push(from); } forget(to); if (q) state.pins[to] = q; else state.wanted.push(to); }),
};

const option = (value, label, on) => `<option value="${esc(value)}"${on ? ' selected' : ''}>${esc(label)}</option>`;
function profileHtml(D) {
  const transfer = `<fieldset class="who"><legend>I came to UCSB as</legend><div class="seg wide">${[[false, 'First-year'], [true, 'Transfer']].map(([v, t]) => `<button type="button" data-transfer="${v}" aria-pressed="${state.transfer === v}">${t}</button>`).join('')}</div></fieldset>
    ${state.transfer ? `<div class="box"><label for="tunits">Units you transferred</label><div class="pick"><input type="number" id="tunits" min="0" max="${MAX_TRANSFER}" step="0.5" value="${state.transferUnits}"><button type="button" class="secondary" id="tmax">Max (${MAX_TRANSFER})</button></div>
      <p class="muted small">Quarter units. For semester units, multiply by 1.5. UCSB counts at most ${MAX_TRANSFER} from community colleges and other non-UC schools.</p>
      <label class="chk"><input type="checkbox" id="gedone"${state.geDone ? ' checked' : ''}> General education is done (IGETC)</label>
      <label class="chk"><input type="checkbox" id="prepdone"${state.prepDone ? ' checked' : ''}> Lower-division major courses are done</label>
      <label class="chk"><input type="checkbox" id="amhdone"${state.met.AMH ? ' checked' : ''}> American History and Institutions is done</label>
      <p class="muted small">IGETC does not cover American History and Institutions. ${state.prepDone ? 'Lower-division courses for your major, and prerequisites, are treated as done. Uncheck the box if some are missing.' : 'Below, mark the major courses you transferred so they are not planned again.'}</p></div>` : ''}`;
  const majorSelect = (id, i) => `<div class="pick"><select data-major="${i}" aria-label="Major ${i + 1}">${D.choices.map((m) => option(m.id, m.name, m.id === id)).join('')}</select>${state.majors.length > 1 ? `<button type="button" class="x" data-dropmajor="${i}" aria-label="Remove ${esc(D.majors.get(id).name)}">&times;</button>` : ''}</div>`;
  const years = state.transfer ? 2 : 4, four = state.began ? step(state.began, years * 3 - (regular(state.began) ? 1 : 0)) : step(state.start, years * 3 - 1), finishes = range(state.start, step(state.start, 20)).filter((q) => regular(q) || state.summer);
  const need = Degree.geRules(D, state.majors), areas = areaOrder.filter((k) => need[k]);
  return `<section class="panel form" aria-labelledby="ctl">
    <h2 id="ctl">Your degree</h2>
    <span class="lbl">Major</span>
    ${state.majors.map(majorSelect).join('')}
    ${state.majors.length < 3 ? '<button type="button" class="link" id="addmajor">Add another major</button>' : ''}
    ${transfer}
    <div class="box now"><label for="enr">${qname(state.start)} classes you are enrolled in</label>
      <div class="pick"><input type="text" id="enr" placeholder="Course or title, or paste a list" autocomplete="off" spellcheck="false"><button type="button" id="enrgo">Add</button></div>
      <div id="enrsuggest" class="suggest"></div><p id="enrmsg" class="small" role="status"></p><div id="enrlist"></div></div>
    <label for="add">Courses you have taken</label>
    <textarea id="add" rows="2" placeholder="MATH 3A, CMPSC 16 or paste your GOLD history" autocomplete="off" spellcheck="false" aria-describedby="addmsg"></textarea>
    <div id="suggest" class="suggest"></div>
    <div class="row2 tight"><div><label for="when">Taken in</label><select id="when">${option('', 'No quarter', !state.transfer)}${option(CREDIT, when(CREDIT), state.transfer)}${option(state.start, `${qname(state.start)}, enrolled now`)}${pastQuarters().map((q) => option(q, qname(q))).join('')}</select></div>
      <button type="button" id="addgo">Add</button></div>
    <p id="addmsg" class="small" role="status"></p>
    <div id="quick"></div>
    <div id="done"></div>
    <div class="row2">
      <div><label for="began">Started at UCSB</label><select id="began">${option('', 'Not set', !state.began)}${range(step(NEXT, -18), NEXT).filter(regular).reverse().map((q) => option(q, qname(q), q === state.began)).join('')}</select></div>
      <div><label for="start">Plan from</label><select id="start">${[0, 1, 2, 3, 4, 5].map((i) => step(NEXT, i)).map((q) => option(q, qname(q), q === state.start)).join('')}</select></div>
      <div><label for="finish">Graduate by</label><select id="finish">${option('', 'As soon as possible', !state.finish)}${finishes.map((q) => option(q, qname(q) + (q === four ? ` (${years} years)` : ''), q === state.finish)).join('')}</select></div>
      <div><label for="units">Most units a quarter</label><select id="units">${[...Array.from({length: 19}, (_, i) => i + 12), Degree.AUTO].map((u) => option(u, limitText(u), u === state.maxUnits)).join('')}</select></div>
    </div>
    ${state.maxUnits === Degree.AUTO ? `<p class="muted small">No limit: as many units as your graduation quarter needs${state.finish ? '' : `, or ${Degree.USUAL} while no quarter is chosen`}.</p>` : ''}
    ${D.asOf ? `<label class="chk"><input type="checkbox" id="skipfull"${state.avoidFull ? ' checked' : ''}> Leave out classes that were full on ${day(D.asOf)}</label>` : ''}
    <label class="chk"><input type="checkbox" id="summer"${state.summer ? ' checked' : ''}> Include summer quarters</label>
    <fieldset><legend>When there is a choice, prefer</legend>
      <label class="radio"><input type="radio" name="obj" value="fewest"${state.objective === 'fewest' ? ' checked' : ''}><span>Fewest extra courses</span></label>
      <label class="radio"><input type="radio" name="obj" value="gpa"${state.objective === 'gpa' ? ' checked' : ''}><span>Higher past grades</span></label></fieldset>
    <details${Object.entries(state.met).some(([k, v]) => v && k !== 'B') || state.otherUnits ? ' open' : ''}><summary>${state.transfer ? 'AP and IB credit' : 'AP, IB and other outside credit'}</summary>
      <label for="other">${state.transfer ? 'Exam units, on top of transferred units' : 'Units from outside UCSB'}</label><input type="number" id="other" min="0" max="120" step="1" value="${state.otherUnits}">
      <p class="muted small">Courses marked as transfer or exam credit meet requirements. Their units belong in the number above, so they are not counted twice.</p>
      ${state.transfer && state.geDone ? '</details>' : `<p class="lbl">Requirements already met this way</p>
      <div class="metgrid">${areas.map((k) => `<label><span>${esc(GE_NAME[k])}</span><select data-met="${k}" aria-label="${esc(GE_NAME[k])} already met">${Array.from({length: need[k] + 1}, (_, n) => option(n, need[k] === 1 ? (n ? 'Met' : 'No') : `${n} of ${need[k]}`, n === (state.met[k] || 0))).join('')}</select></label>`).join('')}</div>
      <p class="muted small">Three years of one language in high school meets Area B.</p></details>`}
    <p class="muted small">Your plan is calculated and saved in this browser only.</p>
  </section>`;
}

function wireProfile(D, update) {
  const add = $('#add'), box = $('#suggest'), msg = $('#addmsg'), d = D.d;
  const list = (title, ids, attr, note) => (ids.length ? `<details class="chipset" open><summary>${title} <span class="muted">${ids.length}</span></summary><ul class="chips">${ids.map((c) => `<li><button type="button" class="chip" ${attr}="${esc(c)}" aria-label="Remove ${esc(c)} from this list">${esc(c)}${note ? note(c) : ''} <span aria-hidden="true">&times;</span></button></li>`).join('')}</ul></details>` : '');
  const drawEnrolled = () => {
    const now = enrolledNow().sort(), total = now.filter(Degree.countsForDegree).reduce((a, c) => a + unitsFor(D, c), 0), more = state.addMore ?? total < 12;
    $('#enrlist').innerHTML = now.length ? `<ul class="enrolled">${now.map((c) => `<li><span><strong>${esc(c)}</strong> <span class="muted small">${esc(d.titles.get(c) || '')}${Degree.countsForDegree(c) ? '' : ' (no units toward a bachelor\'s degree)'}</span></span>${D.span.has(c) ? `<input type="number" data-units="${esc(c)}" min="${D.span.get(c)[0]}" max="${D.span.get(c)[1]}" step="0.5" value="${unitsFor(D, c)}" aria-label="Units for ${esc(c)}">` : `<span class="muted small">${fmt(unitsFor(D, c))}</span>`}<button type="button" class="x" data-unenroll="${esc(c)}" aria-label="Remove ${esc(c)}">&times;</button></li>`).join('')}</ul>
      <p class="small"><strong>${fmt(total)} units.</strong> These stay in your plan even if a class is full, restricted or missing a prerequisite here.</p><label class="chk"><input type="checkbox" id="addmore"${more ? ' checked' : ''}> Suggest more classes for ${qname(state.start)}</label><button type="button" class="link" data-editq>Choose how many units, or add one by name</button>` : '<p class="muted small">Already registered? Add your classes first. The rest of the plan and your finish date are built around them.</p>';
  };
  const draw = () => {
    drawEnrolled();
    const taken = Object.keys(state.taken).sort(), quick = quickList(D);
    $('#quick').innerHTML = quick.length ? `<details class="chipset"${taken.length ? '' : ' open'}><summary>Tap what you have already taken</summary><ul class="chips">${quick.map((c) => `<li><button type="button" class="chip add" data-add="${esc(c)}" title="${esc(d.titles.get(c))}">+ ${esc(c)}</button></li>`).join('')}</ul></details>` : '';
    $('#done').innerHTML = list('Taken', taken, 'data-untake', (c) => (state.taken[c] ? ` <span class="muted">${state.taken[c] === CREDIT ? 'credit' : qname(state.taken[c]).replace(/(\w)\w+ 20/, '$1')}</span>` : '')) + list('Added by you', [...Object.keys(state.pins).sort(), ...state.wanted], 'data-unwant', (c) => (state.pins[c] ? ` <span class="muted">${qname(state.pins[c]).replace(/(\w)\w+ 20/, '$1')}</span>` : '')) + list('Not taking', state.rejected, 'data-unreject')
      + (taken.length ? '<button type="button" class="link" id="clear">Clear everything</button>' : '<p class="small">Try an example: <button type="button" class="link" id="example">double major</button> or <button type="button" class="link" id="example2">transfer student</button></p>');
  };
  const rowsNow = D.published[state.start];
  const search = (field, inQuarter) => (field.value.length > 60 ? [] : findClasses(D, field.value.split(/[,;\n]/).pop(), inQuarter ? state.start : '', (id) => !(id in state.taken) && state.enrolled[id] !== state.start).slice(0, inQuarter ? 8 : 6));
  const matches = () => search(add, false);
  const enr = $('#enr'), enrBox = $('#enrsuggest');
  const enroll = (ids) => { enr.value = ''; enrBox.innerHTML = ''; act.enrolled(ids); enr.focus(); };
  const submitEnrolled = () => {
    if (!enr.value.trim()) return;
    const {found, missing} = Degree.findCourses(D, enr.value), ids = [...new Set(found.map(([c]) => c))], first = search(enr, true)[0];
    if (!ids.length && first) ids.push(first);
    const off = rowsNow ? ids.filter((c) => !rowsNow[c]) : [];
    $('#enrmsg').textContent = [missing.length && ids.length !== 1 ? `Not found: ${[...new Set(missing)].slice(0, 6).join(', ')}.` : !ids.length ? 'No class found with that name.' : '', off.length ? `Added, but not on the ${qname(state.start)} schedule: ${off.join(', ')}.` : ''].join(' ').trim();
    if (ids.length) enroll(ids);
  };
  enr.addEventListener('input', () => {
    $('#enrmsg').textContent = '';
    enrBox.innerHTML = search(enr, true).map((id) => { const l = rowsNow && rowsNow[id] && rowsNow[id][0]; return `<button type="button" data-enroll="${esc(id)}"><strong>${esc(id)}</strong> ${esc(d.titles.get(id) || '')}${l ? ` <span class="muted small">${esc([lectureTime(l), l[1].map(person).join(', ')].filter(Boolean).join(', '))}</span>` : ''}</button>`; }).join('');
  });
  enr.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); submitEnrolled(); } });
  $('#enrgo').addEventListener('click', submitEnrolled);
  enrBox.addEventListener('click', (e) => { const b = e.target.closest('[data-enroll]'); if (b) enroll([b.dataset.enroll]); });
  $('#enrlist').addEventListener('click', (e) => { const b = e.target.closest('[data-unenroll],[data-editq]'); if (b) { if (b.dataset.unenroll) act.unenroll(b.dataset.unenroll); else openQuarter(D, state.start); } });
  $('#enrlist').addEventListener('change', (e) => {
    const u = e.target.closest('[data-units]');
    if (u) { const [lo, hi] = D.span.get(u.dataset.units), v = Math.min(hi, Math.max(lo, +u.value || lo)); change(null, () => { state.units[u.dataset.units] = v; }); } else if (e.target.id === 'addmore') change(null, () => { state.addMore = e.target.checked; });
  });
  const addCourses = (pairs) => {
    const n = pairs.filter(([c]) => !(c in state.taken)).length;
    change(n === 1 ? `${pairs[0][0]} added.` : `${n} classes added.`, () => { for (const [c, given] of pairs) { const q = given ?? $('#when').value; forget(c); if (!q || q === CREDIT || q < state.start) state.taken[c] = q; else if (q === state.start) state.enrolled[c] = q; else state.pins[c] = q; } });
  };
  const submit = () => {
    if (!add.value.trim()) return;
    const {found, missing} = Degree.findCourses(D, add.value);
    if (!found.length && matches().length) found.push([matches()[0], null]);
    msg.textContent = missing.length ? `Not found: ${[...new Set(missing)].slice(0, 6).join(', ')}` : found.length ? '' : 'No courses found in that text.';
    if (found.length) { add.value = ''; box.innerHTML = ''; addCourses(found); }
  };
  add.addEventListener('input', () => {
    msg.textContent = '';
    box.innerHTML = matches().map((id) => `<button type="button" data-add="${esc(id)}"><strong>${esc(id)}</strong> ${esc(d.titles.get(id))}</button>`).join('');
  });
  add.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); submit(); } });
  $('#addgo').addEventListener('click', submit);
  box.addEventListener('click', (e) => { const b = e.target.closest('[data-add]'); if (b) { add.value = add.value.split(/([,;\n])/).slice(0, -1).join(''); box.innerHTML = ''; addCourses([[b.dataset.add, null]]); add.focus(); } });
  $('#quick').addEventListener('click', (e) => { const b = e.target.closest('[data-add]'); if (b) addCourses([[b.dataset.add, null]]); });
  $('#done').addEventListener('click', (e) => {
    const b = e.target.closest('button'); if (!b) return;
    if (b.id === 'clear') change('Courses cleared.', () => { state.taken = {}; state.enrolled = {}; state.units = {}; state.noSeat = []; state.rejected = []; state.wanted = []; state.pins = {}; state.loads = {}; });
    else if (b.id === 'example') { change('Example student loaded.', () => { const qs = range(EXAMPLE.began, step(NEXT, -1)).filter(regular); state.enrolled = {}; state.pins = {}; state.loads = {}; state.majors = [...EXAMPLE.majors]; state.began = EXAMPLE.began; state.finish = EXAMPLE.finish; state.start = NEXT; state.taken = Object.fromEntries(EXAMPLE.courses.map((c, i) => [c, qs[Math.floor(i / 3)]])); }); render(); }
    else if (b.id === 'example2') { change('Example transfer student loaded.', () => { const x = TRANSFER_EXAMPLE; Object.assign(state, {majors: [...x.majors], began: x.began, start: NEXT, finish: x.finish, transfer: true, transferUnits: MAX_TRANSFER, geDone: true, prepDone: true, enrolled: {}, pins: {}, loads: {}, taken: Object.fromEntries(x.courses.map((c) => [c, CREDIT]))}); }); render(); }
    else if (b.dataset.untake) change(`${b.dataset.untake} is no longer marked as taken.`, () => { delete state.taken[b.dataset.untake]; });
    else if (b.dataset.unwant) change(`${b.dataset.unwant} is no longer fixed by you.`, () => forget(b.dataset.unwant));
    else if (b.dataset.unreject) change(`${b.dataset.unreject} can be suggested again.`, () => { state.rejected = without(state.rejected, b.dataset.unreject); });
  });
  const set = (sel, key, read = (x) => x.value, full = false) => $(sel).addEventListener('change', (e) => { change(null, () => { state[key] = read(e.target); }); if (full) render(); });
  main.querySelectorAll('[data-major]').forEach((s) => s.addEventListener('change', () => { change(null, () => { state.majors = [...new Set([...main.querySelectorAll('[data-major]')].map((x) => x.value))]; }); render(); }));
  main.querySelectorAll('[data-dropmajor]').forEach((b) => b.addEventListener('click', () => { change('Major removed.', () => { state.majors.splice(+b.dataset.dropmajor, 1); }); render(); }));
  $('#addmajor')?.addEventListener('click', () => { change(null, () => { state.majors.push((D.choices.find((m) => !state.majors.includes(m.id) && m.id === 'BA_ECON') || D.choices.find((m) => !state.majors.includes(m.id))).id); }); render().then(() => main.querySelector(`[data-major="${state.majors.length - 1}"]`)?.focus()); });
  main.querySelectorAll('[data-transfer]').forEach((b) => b.addEventListener('click', () => { const on = b.dataset.transfer === 'true'; change(null, () => { state.transfer = on; }); render().then(() => $(`[data-transfer="${on}"]`)?.focus()); }));
  if (state.transfer) {
    const units = (v) => { $('#tunits').value = v; change(null, () => { state.transferUnits = v; }); };
    $('#tunits').addEventListener('change', (e) => units(Math.min(MAX_TRANSFER, Math.max(0, +e.target.value || 0))));
    $('#tmax').addEventListener('click', () => units(MAX_TRANSFER));
    $('#gedone').addEventListener('change', (e) => { change(null, () => { state.geDone = e.target.checked; }); render(); });
    $('#prepdone').addEventListener('change', (e) => { change(null, () => { state.prepDone = e.target.checked; }); render(); });
    $('#amhdone').addEventListener('change', (e) => change(null, () => { state.met.AMH = e.target.checked ? 1 : 0; }));
  }
  $('#skipfull')?.addEventListener('change', (e) => change(null, () => { state.avoidFull = e.target.checked; }));
  set('#began', 'began', (x) => x.value, true); $('#start').addEventListener('change', (e) => { change(null, () => { state.start = e.target.value; settle(); }); render(); }); set('#finish', 'finish', (x) => x.value, state.maxUnits === Degree.AUTO); set('#units', 'maxUnits', (x) => +x.value, true);
  set('#summer', 'summer', (x) => x.checked, true); set('#other', 'otherUnits', (x) => Math.min(120, Math.max(0, +x.value || 0)));
  main.querySelectorAll('input[name=obj]').forEach((r) => r.addEventListener('change', () => change(null, () => { state.objective = r.value; })));
  main.querySelectorAll('[data-met]').forEach((s) => s.addEventListener('change', () => change(null, () => { state.met[s.dataset.met] = +s.value; })));
  redraw = () => { draw(); update(); };
  draw();
}
/* UCSB's titles are cut short ("STAT MACHINE LEARN"), so words match when one starts the other or they share their first letters */
const sameWord = (a, b) => a.startsWith(b) || (b.length > 3 && a.length > 2 && b.startsWith(a)) || (a.length > 4 && b.length > 4 && a.slice(0, 5) === b.slice(0, 5));
function titleHas(title, text) {
  const words = title.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean), asked = text.toLowerCase().split(/[^a-z0-9]+/).filter((w) => w && !/^(of|the|and|to|in|for|a|an)$/.test(w));
  return !!asked.length && asked.every((w) => words.some((t) => sameWord(t, w)));
}
/* Courses whose number or title matches, those taught in the quarter first */
function findClasses(D, text, quarter, ok = () => true) {
  const t = text.trim().toLowerCase(), k = t.replace(/\s+/g, '').toUpperCase(), out = [], rows = D.published[quarter], d = D.d;
  if (k.length < 2) return [];
  for (const [key, id] of D.byKey) if (key.startsWith(k) && ok(id)) out.push(id);
  if (out.length < 8) for (const [id, title] of d.titles) if ((title.toLowerCase().includes(t) || titleHas(title, t)) && D.live(id) && ok(id) && !out.includes(id)) { out.push(id); if (out.length >= 60) break; }
  const here = (id) => (rows ? (rows[id] ? 0 : 1) : D.live(id) ? 0 : 1), exact = (id) => (id.replace(/\s+/g, '') === k ? 0 : 1);
  return out.sort((a, b) => exact(a) - exact(b) || here(a) - here(b) || a.length - b.length || (a < b ? -1 : 1));
}
function quickList(D) {
  const out = [];
  const walk = (n) => { (n.slots || []).forEach((s) => s.length < 4 && out.push(...s)); if (n.pool && n.pool.length < 8) out.push(...n.pool); (n.items || n.options || []).forEach(walk); };
  for (const id of state.majors) for (const s of D.majors.get(id).sections) if (s.kind === 'prep') s.items.forEach(walk);
  return [...new Set(['WRIT 2', ...out])].filter((c) => D.live(c) && !(c in state.taken)).slice(0, 30);
}

// ---- planner ---------------------------------------------------------------------------------------------------
const clock = (t) => { const [h, m] = t.split(':').map(Number); return `${h % 12 || 12}${m ? `:${String(m).padStart(2, '0')}` : ''}${h < 12 ? 'am' : 'pm'}`; };
const person = (w) => w.replace(/\b([A-Z])([A-Z']+)/g, (_, a, b) => a + b.toLowerCase());
const lectureTime = (x) => x[0].map(([d, a, b]) => `${d} ${clock(a)} to ${clock(b)}`).join(', ') || 'time not set';
const seats = (x) => (x[4] || (x[3] && x[2] >= x[3]) ? 'full' : x[3] ? `${Math.max(0, x[3] - x[2])} of ${x[3]} seats open` : '');
const fillText = (f) => (f && f[1] >= 2 && f[0] ? `full in ${f[0]} of its last ${f[1]} quarters` : '');
const offerLabel = (c) => ({enrolled: 'you are enrolled', scheduled: 'on the published schedule', model: `predicted (${pc(c.prob)})`, history: 'recent pattern', new: 'new course, assumed', assumed: 'assumed, confirm with the department'}[c.source] || '');
const gpaCell = (c) => (c.gpa == null ? '' : `${f2(c.gpa)} <span class="ci">${c.range ? `(${c.range[0].toFixed(1)}–${c.range[1].toFixed(1)})` : '(subject average)'}</span>`);
let riskWorker = null, current = null;

async function viewPlanner() {
  if (!$('#out')) main.innerHTML = '<p class="muted">Loading the planner...</p>';
  const D = await loadEngine();
  main.innerHTML = `<div class="grid2">${profileHtml(D)}<section id="out" aria-live="off"></section></div>`;
  const update = () => {
    stopRisk();
    const old = $('#chart'), left = old ? old.scrollLeft : 0;
    current = Degree.plan(D, profile());
    current.check = Degree.check(D, current);
    $('#out').innerHTML = planHtml(D, current);
    const now = $('#chart g.node:not(.k-done) rect');
    if (current.late) findWays(D);
    if ($('#chart')) $('#chart').scrollLeft = old ? left : now ? Math.max(0, now.getAttribute('x') - 204) : 0;                     // open at the first planned quarter
  };
  wireProfile(D, update);
  update();
  $('#out').addEventListener('click', (e) => {
    const t = e.target.closest('[data-view],[data-key],[data-take],[data-reject],[data-open],[data-seat],[data-enr],[data-unenr],#toenr,[data-noseat],[data-gotseat],[data-addq],[data-way],#riskrun,#copy');
    if (dragged) { dragged = false; return; }
    if (!t) return;
    if (t.dataset.addq) openQuarter(D, t.dataset.addq); else if (t.dataset.way) useWay(JSON.parse(t.dataset.way)); else if (t.id === 'toenr') { $('#enr').focus(); $('#enr').scrollIntoView({block: 'center'}); } else if (t.dataset.enr) act.enrolled([t.dataset.enr]); else if (t.dataset.unenr) act.unenroll(t.dataset.unenr); else if (t.dataset.view) { state.view = t.dataset.view; save(); update(); $(`[data-view="${state.view}"]`).focus(); } else if (t.dataset.take) act.taken(t.dataset.take); else if (t.dataset.seat) act.want(t.dataset.seat); else if (t.dataset.noseat) act.noSeat(t.dataset.noseat); else if (t.dataset.gotseat) act.gotSeat(t.dataset.gotseat);
    else if (t.dataset.reject) act.drop(t.dataset.reject); else if (t.dataset.open || t.dataset.key) openCard(D, t.dataset.open || t.dataset.key);
    else if (t.id === 'riskrun') runRisk(); else if (t.id === 'copy') copyPlan(D, t);
  });
  $('#out').addEventListener('keydown', (e) => { const t = e.target.closest('g[data-key],g[data-addq]'); if (t && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); if (t.dataset.addq) openQuarter(D, t.dataset.addq); else openCard(D, t.dataset.key); } });
  $('#out').addEventListener('change', (e) => { const t = e.target; if (t.dataset.move) { if (t.value) act.pin([t.dataset.move], t.value); else act.auto(t.dataset.move); } else if (t.dataset.load) act.load(t.dataset.load, t.value === '' ? '' : +t.value); });
  wireDrag($('#out'));
  for (const [on, off] of [['mouseover', 'mouseout'], ['focusin', 'focusout']]) {
    $('#out').addEventListener(on, (e) => { const t = e.target.closest('g[data-key]'); if (t) trace(t.dataset.key); });
    $('#out').addEventListener(off, (e) => { if (e.target.closest('g[data-key]')) trace(null); });
  }
}

const meter = (label, have, planned, goal, unit = '', now = 0) => `<div class="tile"><div class="l">${label}</div><div class="v">${fmt(have + planned)}<span class="of"> / ${fmt(goal)}${unit}</span></div>
  <div class="meter" role="img" aria-label="${fmt(have)} done, ${fmt(planned)} planned, ${fmt(goal)} needed"><i class="done" style="width:${Math.min(100, (100 * have) / (goal || 1))}%"></i><i class="plan" style="width:${Math.min(100 - Math.min(100, (100 * have) / (goal || 1)), (100 * planned) / (goal || 1))}%"></i></div><div class="s">${fmt(have)} done, ${now ? `${fmt(now)} enrolled, ` : ''}${fmt(planned - now)} planned</div></div>`;
const fmt = (x) => (Math.round(x * 10) / 10).toString();

function geTally(D, p) {
  const taken = new Set(p.profile.taken), need = p.ge.need, full = p.ge.full;
  let goal = 0, have = 0, planned = 0;
  for (const k of Object.keys(full)) { goal += full[k]; have += full[k] - need[k]; const d = Math.min(need[k], p.ge.got[k].filter((c) => taken.has(c)).length); have += d; planned += Math.min(need[k] - d, p.ge.got[k].filter((c) => !taken.has(c)).length); }
  return {goal, have, planned};
}

function planHtml(D, p) {
  const taken = p.profile.taken, upperTaken = [...taken].filter((c) => Degree.isUpper(c) && !p.profile.credited.has(c)).reduce((a, c) => a + Engine.unitsOf(D.d, c), 0), ge = geTally(D, p), ok = p.check.valid;
  const names = state.majors.map((m) => D.majors.get(m).name).join(' + ');
  const views = [['chart', 'Chart'], ['list', 'List'], ['needs', 'Requirements']];
  const body = state.view === 'list' ? listHtml(D, p) : state.view === 'needs' ? needsHtml(D, p) : chartHtml(D, p);
  return `<div class="panel">
    <div class="headline"><h2>${esc(names)}</h2><span class="badge ${ok ? 'ok' : 'bad'}">${ok ? 'all requirements planned' : 'incomplete'}</span></div>
    <div class="tiles"><div class="tile"><div class="l">Finish</div><div class="v">${p.quarters.length ? qname(p.finish) : 'Done'}</div><div class="s">${p.quarters.filter((q) => regular(q.quarter)).length} quarters left${p.gpa ? `. Past grades average ${f2(p.gpa)}` : ''}</div></div>
      ${meter('Units', p.totals.taken, p.totals.units - p.totals.taken, p.totals.goal, '', p.totals.enrolled)}${meter('Upper-division units', upperTaken, p.totals.upper - upperTaken, p.totals.upperGoal)}${meter('General education', ge.have, ge.planned, ge.goal)}</div>
    ${warnings(D, p).map(([w, info]) => `<div class="callout${info ? ' info' : ''}">${w}</div>`).join('')}
    <div class="toolbar"><div class="seg" role="group" aria-label="View">${views.map(([k, t]) => `<button type="button" data-view="${k}" aria-pressed="${state.view === k}">${t}</button>`).join('')}</div><div class="tools"><button type="button" data-addq="${esc(p.profile.start)}">Add a class</button><button type="button" class="secondary" id="copy">Copy as text</button></div></div>
    ${body}</div>
    <div class="panel"><h3 class="first">Before you register</h3><ul class="plain small">
      <li>${D.published[p.profile.start] ? `${qname(p.profile.start)} uses the published schedule and seat counts from ${day(D.asOf)}. Lecture times are checked for clashes, discussion sections are not. Later quarters are predictions.` : 'Offerings are predictions from past records, not the published schedule.'} Check GOLD.</li>
      <li>Class standing, consent and GPA limits on a major are not checked. Unit limits on some electives are not either.</li>
      ${p.profile.assumed.size ? `<li>Treated as done before UCSB: ${[...p.profile.assumed].sort().map(esc).join(', ')}.</li>` : ''}
      <li>You are assumed to have met the Entry Level Writing requirement.</li>
      <li>Grades are past course averages, not a prediction of yours.</li>
      ${p.quarters.some((q) => q.items.some((x) => x.unitsAssumed)) ? '<li>* This course has variable units. The plan assumes 4, or the most it allows.</li>' : ''}</ul></div>
    ${ok && p.quarters.length ? `<div class="panel" id="riskpanel"><h3 class="first">What if a class does not run?</h3><p class="muted small">Simulates which courses run each quarter and replans around the ones that do not. This has not been tested against real students' schedules.</p><div id="riskbody"><button type="button" id="riskrun">Run 200 simulations</button></div></div>` : ''}`;
}

function warnings(D, p) {
  const out = [], majors = state.majors.map((m) => D.majors.get(m));
  if (!p.profile.enrolled.size && D.published[p.profile.start] && Object.keys(state.taken).length) out.push([`The ${qname(p.profile.start)} classes below are suggestions. <button type="button" class="link" id="toenr">Enter the classes you are enrolled in</button> so your finish date is right.`, true]);
  if (p.late) out.push([`<strong>${qname(p.profile.finish)} does not work with these settings.</strong> The earliest finish is ${qname(p.finish)}. ${lateReason(p)}<div id="ways" role="status"><span class="muted">Looking for ways to make it...</span></div>`]);
  const own = p.quarters.flatMap((q) => q.items.filter((x) => x.pinned && x.checks.length).map((x) => `<li><strong>${esc(x.id)}</strong> in ${qname(q.quarter)} ${esc(x.checks.join(', and '))}.</li>`));
  if (own.length) out.push([`<strong>Check the classes you placed.</strong> They stay where you put them.<ul class="plain small">${own.join('')}</ul>`]);
  const heavy = p.quarters.filter((q) => regular(q.quarter) && q.units > Degree.USUAL);
  if (heavy.length) out.push([`${heavy.map((q) => `${qname(q.quarter)} has ${fmt(q.units)} units`).join(', ')}. UCSB allows ${Degree.USUAL} a quarter. To take more, <a href="https://duels.ucsb.edu/petitions/course-load-change">petition your college</a> before the quarter starts.`]);
  if (!p.check.valid) out.push([`<strong>What is missing</strong><ul class="plain small">${p.check.errors.slice(0, 6).map((e) => `<li>${esc(e)}</li>`).join('')}</ul>`]);
  for (const s of p.shared) if (s.units) out.push([`${esc(shortMajor(D, p.profile.majors[s.a]))} and ${esc(shortMajor(D, p.profile.majors[s.b]))} share <strong>${s.units} of 8</strong> upper-division units: ${s.courses.map(esc).join(', ')}. Lower-division courses can overlap freely.`, true]);
  for (let i = 0; i < majors.length; i++) for (let j = i + 1; j < majors.length; j++) if (majors[i].dept.some((x) => majors[j].dept.includes(x))) out.push([`${esc(majors[i].name)} and ${esc(majors[j].name)} are in the same department. UCSB does not allow that for most departments.`]);
  if (majors.length > 1 && p.totals.units > Degree.RULES.most) out.push([`This comes to ${fmt(p.totals.units)} units. UCSB usually approves a double major only if it fits in ${Degree.RULES.most}.`]);
  if (D.asOf) {
    const now = p.profile.start, held = p.quarters.filter((q) => q.quarter === now).flatMap((q) => q.items).filter((x) => x.full).map((x) => x.id), gone = state.noSeat.filter((k) => k.endsWith(`|${now}`)).map((k) => k.split('|')[0]);
    const links = (ids, attr) => ids.map((c) => `<button type="button" class="link" ${attr}="${esc(c)}">${esc(c)}</button>`).join(', ');
    if (held.length) out.push([`Full on ${day(D.asOf)}: ${links(held, 'data-noseat')}. ${held.length === 1 ? 'It stays' : 'They stay'} in ${qname(now)} in case you are enrolled. If you do not have a seat, select the class here to plan it later.`, true]);
    if (gone.length) out.push([`No seat in ${qname(now)}: ${links(gone, 'data-gotseat')}. Select one to put it back.`, true]);
  }
  if (state.avoidFull && D.asOf) {
    const now = p.profile.start, full = p.quarters.filter((q) => q.quarter > now).flatMap((q) => q.items).filter((x) => x.id && x.majors.length && Degree.isFull(D, x.id, now) && Engine.satisfied(D.d.trees.get(x.id), p.profile.taken)).map((x) => x.id);
    if (full.length) out.push([`Full for ${qname(now)} on ${day(D.asOf)}, so planned later: ${full.slice(0, 8).map((c) => `<button type="button" class="link" data-seat="${esc(c)}">${esc(c)}</button>`).join(', ')}. If you have a seat in one, select it to put it back.`, true]);
  }
  const kept = p.quarters.flatMap((q) => q.items).filter((x) => x.rejected);
  if (kept.length) out.push([`${kept.map((x) => esc(x.id)).join(', ')} ${kept.length === 1 ? 'is' : 'are'} still in the plan because nothing else meets that requirement.`]);
  return out;
}

function lateReason(p) {
  const w = p.why; if (!w) return '';
  if (w.kind === 'own') return `You put ${w.items.map(esc).join(', ')} after that.`;
  if (w.kind === 'order' && w.sequence.length) return `Prerequisites and the quarters classes run in set the pace: ${w.sequence.map((x) => `${esc(x.id)} (${qname(x.quarter)}${x.pinned ? ', where you put it' : ''})`).join(', then ')}. If you can take one sooner, move it to that quarter.`;
  return `${fmt(w.units)} units are left for ${w.quarters} quarter${w.quarters === 1 ? '' : 's'}.`;
}
/* buttons for changes that were checked to meet the date */
function findWays(D) {
  const mine = current;
  setTimeout(() => {
    if (mine !== current || !$('#ways')) return;
    const ways = Degree.ways(D, profile()), text = ({patch, most}) => { const t = [patch.addMore ? `add more ${qname(state.start)} classes` : '', patch.summer ? 'use summer' : '', patch.maxUnits ? `take up to ${fmt(Math.ceil(most))} units a quarter` : ''].filter(Boolean).join(', '); return t[0].toUpperCase() + t.slice(1); };
    if (mine !== current || !$('#ways')) return;
    $('#ways').innerHTML = ways.length ? `<span>To finish by ${qname(state.finish)}:</span> ${ways.map((w) => `<button type="button" class="mini" data-way="${esc(JSON.stringify(w.patch))}">${text(w)}</button>`).join('')}` : `More units or summer classes do not get you to ${qname(state.finish)} on their own.`;
  }, 30);
}
const useWay = (patch) => { change('Settings changed to meet your date.', () => { Object.assign(state, patch); }); render(); };
const needed = (id) => !!current && current.quarters.some((q) => q.items.some((x) => x.id === id && (x.majors.length || x.why.some((w) => w.ge || w.pre))));
/* quarters to show: planned ones, plus those the student emptied, so they can be changed again */
const shownQuarters = (p) => { const by = new Map(p.quarters.map((q) => [q.quarter, q])), end = [p.finish, ...Object.keys(p.profile.loads)].sort().pop(); return p.quarters.length ? range(p.profile.start, end).filter((q) => by.has(q) || (regular(q) && q < p.finish) || q in p.profile.loads).map((q) => by.get(q) || {quarter: q, units: 0, items: []}) : []; };
const loadOptions = (q) => option('', `Automatic (${!regular(q) && !state.summer ? 'none' : state.maxUnits === Degree.AUTO && state.finish ? 'as many as needed' : `up to ${state.maxUnits === Degree.AUTO ? Degree.USUAL : state.maxUnits}`})`, state.loads[q] === undefined) + Array.from({length: 31}, (_, u) => u).filter((u) => !u || u >= 4).map((u) => option(u, u ? `Up to ${u}` : 'Nothing more', state.loads[q] === u)).join('');
const quarterOptions = (chosen, auto = 'Automatic') => (auto ? option('', auto, !chosen) : '') + ahead().map((q) => option(q, qname(q), q === chosen)).join('');

const nameOf = (D, x) => (x.enrolled ? enrolledNow().find((c) => Degree.countsAs(D, c) === x.id) || x.id : x.id);      // the version the student is in, such as an online one
const kindOf = (x) => (x.enrolled ? 'now' : x.slot ? (x.slot === 'ask' || x.slot === 'sub' ? 'ask' : 'free') : x.majors.length > 1 ? 'both' : x.majors.length ? `m${x.majors[0]}` : x.why.some((w) => w.ge) ? 'ge' : x.why.some((w) => w.wanted) ? 'mine' : 'pre');
function purpose(D, x) {
  if (x.slot) return x.slot === 'elective' ? (x.upper ? 'Upper-division' : 'Any course') : x.slot === 'ge' ? 'General education' : 'Ask an advisor';
  const ge = x.ge.length ? `GE ${x.ge.map((k) => GE_SHORT[k]).join(', ')}` : '';
  if (x.majors.length > 1) return 'Both majors';
  if (x.majors.length) return state.majors.length > 1 ? shortMajor(D, state.majors[x.majors[0]]) : 'Major';
  if (x.why.some((w) => w.ge)) return ge;
  if (x.why.some((w) => w.wanted)) return 'Added by you';
  if (x.enrolled) return ge || 'Elective units';
  return 'Prerequisite';
}
const cut = (s, n) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);

// ---- chart: one column per quarter, lines for prerequisites ----------------------------------------------------
let links = {up: new Map(), down: new Map()}, chartCols = null, dragged = false;
function chartHtml(D, p) {
  const W = 150, H = 44, GX = 46, GY = 12, TOP = 46, cols = [];
  const done = Object.entries(state.taken), loose = done.filter(([, q]) => !q).map(([c]) => c), credit = done.filter(([, q]) => q === CREDIT).map(([c]) => c);
  const card = (id) => ({key: id, id, done: true, units: Engine.unitsOf(D.d, id)});
  if (credit.length) cols.push({title: 'Transfer or exam', items: credit.sort().map(card), past: true, credit: true});
  if (loose.length) cols.push({title: 'Completed', items: loose.sort().map(card), past: true});
  for (const q of [...new Set(done.map(([, x]) => x).filter((x) => x && x !== CREDIT))].sort()) cols.push({title: qname(q), items: done.filter(([, x]) => x === q).map(([c]) => card(c)).sort((a, b) => (a.id < b.id ? -1 : 1)), past: true});
  for (const q of shownQuarters(p)) cols.push({title: qname(q.quarter), quarter: q.quarter, items: [...q.items]});
  chartCols = {X0: 8, step: W + GX, quarters: cols.map((c) => c.quarter || '')};
  if (!cols.length) return '<p>Nothing left to plan.</p>';
  const at = new Map(), byId = new Map();
  cols.forEach((c, i) => c.items.forEach((x) => { at.set(x.key, {x, col: i}); if (x.id && !byId.has(x.id)) byId.set(x.id, x.key); }));
  const refs = (id) => { const out = new Set(), walk = (n) => { if (n.op) n.args.forEach(walk); else if (n.course && byId.has(n.course) && n.course !== id) out.add(byId.get(n.course)); }; const t = D.d.trees.get(id); if (t) walk(t); return out; };
  const up = new Map(), down = new Map([...at.keys()].map((k) => [k, new Set()]));
  for (const [k, {x, col}] of at) up.set(k, new Set(x.id ? [...refs(x.id)].filter((r) => at.get(r).col <= col) : []));
  const reaches = (a, b, seen = new Set()) => { for (const r of up.get(b)) { if (r === a) return true; if (!seen.has(r)) { seen.add(r); if (reaches(a, r, seen)) return true; } } return false; };
  for (const [k, s] of up) for (const r of [...s]) if ([...s].some((o) => o !== r && reaches(r, o))) s.delete(r);          // only direct lines
  for (const [k, s] of up) for (const r of s) down.get(r).add(k);
  links = {up, down};
  const row = new Map();
  cols.forEach((c, i) => {
    const pull = (x) => { const r = [...up.get(x.key)].filter((k) => at.get(k).col < i).map((k) => row.get(k)); return r.length ? r.reduce((a, b) => a + b, 0) / r.length : down.get(x.key).size ? 1.5 : x.slot ? 99 : 50; };
    c.items = c.items.map((x) => [pull(x), x]).sort((a, b) => a[0] - b[0]).map(([, x]) => x);
    c.items.forEach((x, r) => row.set(x.key, r));
  });
  const X = (c) => 8 + c * (W + GX), Y = (r) => TOP + r * (H + GY), width = X(cols.length) - GX + 8, height = Y(Math.max(...cols.map((c) => c.items.length + (c.quarter ? 1 : 0)))) + 4;
  let s = `<svg width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" aria-label="Plan by quarter. Lines run from a course to the courses that need it."><g class="lines">`;
  for (const [k, set] of up) for (const r of set) {
    const a = at.get(r), b = at.get(k), y1 = Y(row.get(r)) + H / 2, y2 = Y(row.get(k)) + H / 2;
    s += a.col === b.col ? `<path data-a="${esc(r)}" data-b="${esc(k)}" d="M${X(a.col)} ${y1} C${X(a.col) - 22} ${y1} ${X(a.col) - 22} ${y2} ${X(b.col)} ${y2}"/>`
      : `<path data-a="${esc(r)}" data-b="${esc(k)}" d="M${X(a.col) + W} ${y1} C${X(a.col) + W + GX * 0.7} ${y1} ${X(b.col) - GX * 0.7} ${y2} ${X(b.col)} ${y2}"/>`;
  }
  s += '</g>';
  cols.forEach((c, i) => {
    const u = c.items.reduce((a, x) => a + x.units, 0);
    s += `${c.quarter ? `<g class="qedit" data-addq="${c.quarter}" tabindex="0" role="button" aria-label="Change ${esc(c.title)}: ${fmt(u)} units"><rect x="${X(i) - 4}" y="2" width="${W + 8}" height="38" rx="6"/>` : ''}<text class="col" x="${X(i)}" y="18">${esc(c.title)}</text><text class="colu" x="${X(i)}" y="35">${c.credit ? 'units counted above' : `${fmt(u)} units${c.past ? ', done' : c.items.length && c.items.every((x) => x.enrolled) ? ', enrolled' : ''}`}${c.quarter ? `<tspan class="ed" dx="6">Edit</tspan>` : ''}</text>${c.quarter ? '</g>' : ''}`;
    if (c.quarter) { const y = Y(c.items.length); s += `<g class="addq" data-addq="${c.quarter}" tabindex="0" role="button" aria-label="Add a class to ${esc(c.title)}"><rect x="${X(i)}" y="${y}" width="${W}" height="32" rx="8"/><text x="${X(i) + W / 2}" y="${y + 21}" text-anchor="middle">+ Add class</text></g>`; }
    for (const x of c.items) {
      const y = Y(row.get(x.key)), kind = x.done ? 'done' : kindOf(x), head = (x.id && nameOf(D, x)) || cut(x.slot === 'elective' ? 'Elective' : x.name, 19), sub = x.done ? 'Taken' : cut(`${x.enrolled ? 'Enrolled, ' : x.pinned ? (x.checks.length ? 'Check, ' : 'Placed, ') : ''}${purpose(D, x)}`, 23);
      s += `<g class="node k-${kind}${x.pinned ? ` pinned${x.checks.length ? ' unsure' : ''}` : ''}" data-key="${esc(x.key)}" tabindex="0" role="button" aria-label="${esc(`${x.id || x.name}, ${D.d.titles.get(x.id) || ''}, ${c.title}, ${sub}`)}"><rect x="${X(i)}" y="${y}" width="${W}" height="${H}" rx="8"/><rect class="edge" x="${X(i)}" y="${y + 6}" width="4" height="${H - 12}" rx="2"/>
        <text class="id" x="${X(i) + 12}" y="${y + 19}">${esc(head)}</text><text class="u" x="${X(i) + W - 8}" y="${y + 19}" text-anchor="end">${fmt(x.units)}</text><text class="sub" x="${X(i) + 12}" y="${y + 35}">${esc(sub)}</text></g>`;
    }
  });
  const key = [...state.majors.map((m, i) => [`m${i}`, state.majors.length > 1 ? shortMajor(D, m) : 'Major']), ...(state.majors.length > 1 ? [['both', 'Both majors']] : []), ['pre', 'Prerequisite'], ['ge', 'General education'], ['free', 'Elective'], ['now', 'Enrolled'], ['done', 'Taken']];
  return `<div class="legend">${key.map(([k, t]) => `<span class="k-${k}"><i></i>${esc(t)}</span>`).join('')}</div>
    <div id="chart" tabindex="0" role="region" aria-label="Degree chart, scrolls sideways">${s}</svg></div><p class="muted small">Drag a course to another quarter, or select it to move it, mark it taken, refuse it or see other options. Point at it to trace what it needs.</p>`;
}
/* drag a course to another quarter with a mouse. Touch and keyboard use the quarter list on the course's card. */
let from = null;
function wireDrag(out) {
  out.addEventListener('pointerdown', (e) => { dragged = false; const g = e.target.closest('g.node'); if (g && e.pointerType === 'mouse' && e.button === 0 && !g.classList.contains('k-done')) from = {g, key: g.dataset.key, x: e.clientX, y: e.clientY, scroll: $('#chart').scrollLeft, on: false, col: -1}; });
}
{
  const colAt = (x) => { const svg = $('#chart svg'), i = Math.floor((x - svg.getBoundingClientRect().left - chartCols.X0 + 23) / chartCols.step); return chartCols.quarters[i] ? i : -1; };
  const clear = () => { document.querySelectorAll('#chart .drop').forEach((x) => x.remove()); if (from) from.g.removeAttribute('transform'); document.body.classList.remove('dragging'); };
  window.addEventListener('pointermove', (e) => {
    if (!from) return;
    if (!from.g.isConnected) { from = null; return; }
    const dx = e.clientX - from.x, dy = e.clientY - from.y;
    if (!from.on && Math.hypot(dx, dy) < 7) return;
    const item = current.quarters.flatMap((q) => q.items).find((x) => x.key === from.key), box = $('#chart'), r = box.getBoundingClientRect();
    if (!item || !item.id || item.key !== item.id) { from = null; return; }
    from.on = true; from.id = item.enrolled ? enrolledNow().find((c) => Degree.countsAs(engineData, c) === item.id) || item.id : item.id;
    if (!document.body.classList.contains('dragging')) { document.body.classList.add('dragging'); from.g.parentNode.appendChild(from.g); trace(null); }                 // on top of the others
    if (e.clientX > r.right - 50) box.scrollLeft += 14; else if (e.clientX < r.left + 50) box.scrollLeft -= 14;
    from.g.setAttribute('transform', `translate(${dx + box.scrollLeft - from.scroll} ${dy})`);
    const col = colAt(e.clientX);
    if (col !== from.col) { from.col = col; document.querySelectorAll('#chart .drop').forEach((x) => x.remove()); if (col >= 0) $('#chart svg').insertAdjacentHTML('afterbegin', `<rect class="drop" x="${chartCols.X0 + col * chartCols.step - 8}" y="0" width="166" height="100%" rx="10"/>`); }
  });
  window.addEventListener('pointerup', () => {
    if (!from) return;
    const f = from, q = f.on && f.col >= 0 ? chartCols.quarters[f.col] : '', was = f.on && current.quarters.find((x) => x.items.some((y) => y.key === f.key))?.quarter;
    clear(); from = null;
    if (!f.on) return;
    dragged = true; setTimeout(() => { dragged = false; }, 0);
    if (q && q !== was) act.pin([f.id], q);
  });
}
function trace(key) {
  const svg = $('#chart svg'); if (!svg) return;
  const on = new Set();
  if (key) { const go = (k, m) => { for (const x of m.get(k) || []) if (!on.has(x)) { on.add(x); go(x, m); } }; go(key, links.up); const ups = new Set(on); on.clear(); go(key, links.down); ups.forEach((x) => on.add(x)); on.add(key); }
  svg.classList.toggle('tracing', !!key);
  svg.querySelectorAll('g[data-key]').forEach((g) => g.classList.toggle('on', on.has(g.dataset.key)));
  svg.querySelectorAll('path').forEach((l) => l.classList.toggle('on', on.has(l.dataset.a) && on.has(l.dataset.b)));
}

// ---- list and requirements ---------------------------------------------------------------------------------------
function listHtml(D, p) {
  return shownQuarters(p).map((q) => `<div class="qhead">${qname(q.quarter)} <span class="badge">${fmt(q.units)} units</span><span class="qtools"><label>Units <select class="mini" data-load="${q.quarter}" aria-label="Units in ${qname(q.quarter)}">${loadOptions(q.quarter)}</select></label><button type="button" class="mini secondary" data-addq="${q.quarter}">Add class</button></span></div>
    <div class="tablewrap"><table><caption class="sr">${qname(q.quarter)} courses</caption><thead><tr><th scope="col">Course</th><th scope="col">Counts for</th><th scope="col" class="num">Units</th><th scope="col">Past GPA (80% range)</th><th scope="col">Offered</th><th scope="col"><span class="sr">Actions</span></th></tr></thead>
    <tbody>${q.items.map((x) => (x.id ? `<tr><td>${courseLink(nameOf(D, x))}<div class="muted small">${esc(D.d.titles.get(x.id))}</div></td><td>${esc(purpose(D, x))}${x.pinned ? '<div class="small">Placed by you</div>' : ''}${x.majors.length && x.ge.length ? `<div class="muted small">GE ${x.ge.map((k) => GE_SHORT[k]).join(', ')}</div>` : ''}</td><td class="num">${fmt(x.units)}${x.unitsAssumed ? '*' : ''}</td><td>${gpaCell(x)}</td><td class="muted small">${x.lecture ? `${esc(lectureTime(x.lecture))}<br>${esc(x.lecture[1].map(person).join(', ') || 'instructor not set')}<br>${seats(x.lecture)}` : offerLabel(x)}${fillText(x.fill) ? `<br>${fillText(x.fill)}` : ''}</td>
      <td class="acts">${x.enrolled ? `<span class="badge ok">enrolled</span><button type="button" class="mini secondary" data-unenr="${esc(nameOf(D, x))}">Remove</button></td></tr>` : `${q.quarter === p.profile.start ? `<button type="button" class="mini" data-enr="${esc(x.id)}" aria-label="I am enrolled in ${esc(x.id)}">Enrolled</button>` : `<button type="button" class="mini" data-take="${esc(x.id)}" aria-label="Mark ${esc(x.id)} as taken">Taken</button>`}${x.required ? '<span class="muted small">Required</span>' : `<button type="button" class="mini secondary" data-reject="${esc(x.id)}" aria-label="Do not plan ${esc(x.id)}">No</button>`}<button type="button" class="mini secondary" data-open="${esc(x.key)}" aria-label="Other options for ${esc(x.id)}">Options</button>${x.key === x.id ? `<select class="mini" data-move="${esc(x.id)}" aria-label="Quarter for ${esc(x.id)}">${quarterOptions(x.pinned ? q.quarter : '', x.pinned ? 'Automatic' : 'Move to')}</select>` : ''}</td></tr>`}`
    : `<tr><td>${esc(x.name)}</td><td class="muted">${esc(purpose(D, x))}</td><td class="num">${fmt(x.units)}</td><td></td><td></td><td class="acts"><button type="button" class="mini secondary" data-open="${esc(x.key)}">Options</button></td></tr>`)).join('')}</tbody></table></div>`).join('') || '<p>Nothing left to plan.</p>';
}

function needsHtml(D, p) {
  const taken = p.profile.taken, chip = (k) => { const c = Degree.base(k); return `<a class="cc ${taken.has(c) ? 'y' : p.profile.enrolled.has(c) ? 'n' : 'p'}" href="${courseHref(c)}">${esc(c)}${taken.has(c) ? ' <span class="sr">taken</span>' : ''}</a>`; };
  const row = (label, need, keys, extra = '') => { const all = keys.length && keys.every((k) => taken.has(Degree.base(k))); return `<li><div class="rl"><span>${esc(label)}</span><span class="muted small">${esc(need)}</span></div><div class="cs">${keys.map(chip).join('')}${extra}${all && !extra ? '<span class="badge ok">done</span>' : ''}</div></li>`; };
  const major = (id, mi) => {
    const cert = p.cert[mi], walk = (n, path, name) => {
      const c = cert[path] || [], label = n.name || name;
      if (n.t === 'do') return `<li><div class="rl"><span>${esc(n.name)}</span><span class="muted small">not a course</span></div></li>`;
      if (n.t === 'all') return n.items.map((k, i) => walk(k, `${path}.${i}`, label)).join('');
      if (n.t === 'any') return c.map((i) => walk(n.options[i], `${path}.${i}`, label)).join('');
      if (n.t === 'ask') return `<li><div class="rl"><span>${esc(n.name)}</span><span class="badge warn">choose with an advisor</span></div></li>`;
      const real = c.filter((k) => k[0] !== '=');
      if (n.t === 'fill' && !real.length) return '';
      const need = n.t === 'n' ? `${n.n} course${n.n === 1 ? '' : 's'}` : n.t === 'u' ? `${fmt(n.n)} units` : n.t === 'req' ? (n.slots.length > 1 ? 'all' : '') : 'to reach the unit total';
      return row(label, need, real, real.length < c.length ? '<span class="badge warn">one to choose with an advisor</span>' : '');
    };
    const m = D.majors.get(id);
    return `<h3>${esc(m.name)}</h3>${m.sections.map((s, si) => `<h4>${esc(s.name)}${s.total ? ` <span class="muted small">${s.total} units</span>` : ''}</h4><ul class="needs">${s.items.map((n, i) => walk(n, `${si}.${i}`, s.name)).join('')}${!s.total || !cert[`${si}.fill`]?.length ? '' : row('More upper-division units', '', cert[`${si}.fill`].filter((k) => k[0] !== '='))}</ul>`).join('')}`;
  };
  const geRow = (k) => { const full = p.ge.full[k], need = p.ge.need[k], got = p.ge.got[k].slice(0, Math.max(need, 0)); return row(GE_NAME[k], `${full} course${full === 1 ? '' : 's'}`, got, full > need ? `<span class="badge ok">${full - need === full ? 'met before UCSB' : `${full - need} met before UCSB`}</span>` : got.length < need ? '<span class="badge warn">choose a course</span>' : ''); };
  return `<p class="muted small">Green courses are taken, blue ones are enrolled, and outlined ones are planned.</p><div class="needsgrid"><div>${state.majors.map(major).join('')}</div>
    <div><h3>General education</h3><ul class="needs">${areaOrder.filter((k) => p.ge.full[k]).map(geRow).join('')}</ul>
    <h3>Units and residence</h3><ul class="needs">
      <li><div class="rl"><span>Total units</span><span>${fmt(p.totals.units)} of ${p.totals.goal}</span></div></li><li><div class="rl"><span>Upper-division units</span><span>${fmt(p.totals.upper)} of ${p.totals.upperGoal}</span></div></li>
      ${p.residence.map((u, i) => `<li><div class="rl"><span>Upper-division units in ${esc(shortMajor(D, state.majors[i]))}, taken at UCSB</span><span>${fmt(u)} of 20</span></div></li>`).join('')}
      <li><div class="rl"><span>35 of your last 45 units at UCSB, in your college</span><span class="muted small">met if you follow this plan here</span></div></li></ul></div></div>`;
}

// ---- one course: why it is there and what else could take its place -------------------------------------------------
function openCard(D, key) {
  const item = current.quarters.flatMap((q) => q.items.map((x) => ({...x, quarter: q.quarter}))).find((x) => x.key === key), box = $('#card');
  const d = D.d;
  if (!item) {                                                                                         // a completed course
    box.innerHTML = `<form method="dialog"><h2>${esc(key)}</h2><p>${esc(d.titles.get(key) || '')}</p><label for="cq">Taken in</label><select id="cq">${['', CREDIT].map((q) => option(q, when(q), q === state.taken[key])).join('')}${pastQuarters().map((q) => option(q, qname(q), q === state.taken[key])).join('')}</select>
      <div class="cardacts"><button type="button" id="cs">Save</button><button type="button" class="secondary" id="cu">I have not taken this</button><button value="x" class="secondary">Close</button></div></form>`;
    $('#cs').onclick = () => { const q = $('#cq').value; box.close(); change(null, () => { state.taken[key] = q; }); };
    $('#cu').onclick = () => { box.close(); change(`${key} is no longer marked as taken.`, () => { delete state.taken[key]; }); };
    box.showModal(); return;
  }
  const alts = item.enrolled ? [] : Degree.alternatives(D, current, key), id = item.id, label = id && nameOf(D, item);
  const reasons = id ? [...new Set(item.why.map((w) => (w.ge ? `General education: ${item.ge.map((k) => GE_NAME[k]).join(', ')}` : w.major != null ? `${shortMajor(D, state.majors[w.major])}: ${/^.{0,3}$/.test(w.text) ? 'major requirement' : w.text}` : w.text)))] : [item.name];
  if (id && item.ge.length && !item.why.some((w) => w.ge)) reasons.push(`Also counts for ${item.ge.map((k) => GE_NAME[k]).join(', ')}`);
  const facts = id ? `<dl class="facts"><dt>Units</dt><dd>${fmt(item.units)}${item.unitsAssumed ? ' (varies)' : ''}</dd><dt>Offered</dt><dd>${offerLabel(item)}</dd>${item.lecture ? `<dt>Lecture</dt><dd>${esc(lectureTime(item.lecture))}</dd><dt>Seats</dt><dd>${seats(item.lecture)} on ${day(D.asOf)}${item.full ? '. Fine if you are enrolled' : ''}</dd><dt>Teaching</dt><dd id="who">${esc(item.lecture[1].map(person).join(', ') || 'not set')}</dd>` : ''}${fillText(item.fill) ? `<dt>Demand</dt><dd>${fillText(item.fill)}</dd>` : ''}${item.gpa ? `<dt>Past GPA</dt><dd>${gpaCell(item)}</dd>` : ''}${item.unlocks ? `<dt>Unlocks</dt><dd>${item.unlocks} later course${item.unlocks === 1 ? '' : 's'} in your plan</dd>` : ''}</dl>` : '';
  box.innerHTML = `<form method="dialog"><h2>${esc(label || item.name)}</h2>${id ? `<p>${esc(d.titles.get(label) || d.titles.get(id))}</p>` : ''}<p class="muted small">${qname(item.quarter)}${label && label !== id ? `, counts as ${esc(id)}` : ''}</p><ul class="plain small">${reasons.map((r) => `<li>${esc(r)}</li>`).join('')}</ul>${item.pinned && item.checks.length ? `<div class="callout">In ${qname(item.quarter)} this ${esc(item.checks.join(', and '))}. It stays here because you placed it.</div>` : ''}${facts}
    ${id && item.key === id ? `<div class="move"><label for="cm">Quarter</label><select id="cm">${item.pinned ? quarterOptions(item.quarter) : `${option('', `${qname(item.quarter)}, picked by the planner`, true)}${quarterOptions('', '')}`}</select></div>` : ''}${item.slot ? classPicker(`Choose a class for ${qname(item.quarter)}`) : ''}
    <div class="cardacts">${item.enrolled ? `<button type="button" id="cx">I am not enrolled</button><a class="btnlink" href="${courseHref(label)}">Course page</a>` : id ? `${item.quarter === current.profile.start || D.published[current.profile.start]?.[id] ? `<button type="button" id="ce">I am enrolled in this for ${qname(current.profile.start)}</button>` : ''}<button type="button" class="secondary" id="ct">I have taken this</button>${item.full ? '<button type="button" class="secondary" id="cf">I do not have a seat</button>' : ''}${item.required ? '' : `<button type="button" class="secondary" id="cn">Not this one</button>`}<a class="btnlink" href="${courseHref(id)}">Course page</a>` : ''}<button value="x" class="secondary">Close</button></div>
    ${item.enrolled ? '' : item.required ? '<p class="muted small">Your major requires this course, so there is no other option.</p>' : alts.length ? `<h3>${item.slot === 'elective' ? 'Ideas for this elective' : 'Other options'}</h3><ul class="alts">${alts.map((a) => `<li><div><strong>${esc(a.id)}</strong> ${esc(d.titles.get(a.id))}<div class="muted small">${[a.gpa ? `past GPA ${f2(a.gpa)}` : '', a.ready ? '' : 'needs a prerequisite first', a.full ? `full on ${day(D.asOf)}` : '', a.runs ? '' : D.published[item.quarter] ? 'not offered this quarter' : 'usually another quarter'].filter(Boolean).join(', ')}</div></div><button type="button" class="mini" data-swap="${esc(a.id)}" aria-label="Choose ${esc(a.id)}">Choose</button></li>`).join('')}</ul>`
    : item.slot === 'ask' || item.slot === 'sub' ? '<p class="muted small">The sheet does not list courses for this. Your department or college advisor can tell you what counts.</p>' : ''}
    </form>`;
  if (item.slot) wirePicker(D, () => item.quarter, () => box.close());
  if (item.lecture && item.lecture[1].length) getJSON('data/instructors.json').then((all) => {          // past grades of the people teaching it
    const rows = (all[id] || []).filter((x) => item.lecture[1].includes(x[0]));
    if (rows.length && $('#who')) $('#who').innerHTML = rows.map((x) => `${esc(person(x[0]))} <span class="muted small">(${gradeGap(x[1])}${Math.abs(x[1]) < 0.05 ? ' as' : ' than'} others who teach it)</span>`).join('<br>');
  }).catch(() => {});
  const close = (f) => () => { box.close(); f(); };
  if ($('#cm')) $('#cm').onchange = () => { const q = $('#cm').value; box.close(); if (q) act.pin([label], q); else if (item.pinned) act.auto(id); };
  if ($('#ce')) $('#ce').onclick = close(() => act.enrolled([id]));
  if ($('#cx')) $('#cx').onclick = close(() => act.unenroll(label));
  if ($('#ct')) $('#ct').onclick = close(() => act.taken(id));
  if ($('#cf')) $('#cf').onclick = close(() => act.noSeat(id));
  if ($('#cn')) $('#cn').onclick = close(() => act.drop(id));
  box.querySelectorAll('[data-swap]').forEach((b) => { const a = alts.find((z) => z.id === b.dataset.swap); b.onclick = close(() => act.swap(id, a.id, a.ready && a.runs ? item.quarter : '')); });
  box.showModal();
}

// ---- one quarter: add classes by name, set its units, move or remove what is in it ---------------------------------
const classPicker = (label) => `<label for="qadd">${esc(label)}</label><div class="pick"><input type="text" id="qadd" placeholder="Course or title, or several" autocomplete="off" spellcheck="false"><button type="button" id="qaddgo">Add</button></div><div id="qsug" class="suggest"></div><p id="qmsg" class="small" role="status"></p>`;
function wirePicker(D, quarter, done) {
  const field = $('#qadd'), list = $('#qsug'), d = D.d, planned = new Map(current ? current.quarters.flatMap((q) => q.items.filter((x) => x.id).map((x) => [x.id, q.quarter])) : []);
  const note = (id, q) => {
    const at = planned.get(Degree.countsAs(D, id)), l = D.published[q]?.[id]?.[0], [ok] = Degree.runs(D, id, q);
    return [id in state.taken ? 'marked as taken' : state.enrolled[id] === state.start ? `enrolled in ${qname(state.start)}` : at ? (at === q ? 'already in this quarter' : `now planned for ${qname(at)}`) : '', l ? [lectureTime(l), Degree.isFull(D, id, q) ? 'full' : ''].filter(Boolean).join(', ') : D.published[q] ? `not on the ${qname(q)} schedule` : ok ? '' : 'not expected to run then'].filter(Boolean).join('. ');
  };
  const add = (ids) => { done(); act.pin(ids, quarter()); };
  const show = () => { $('#qmsg').textContent = ''; const q = quarter(); list.innerHTML = field.value.length > 60 ? '' : findClasses(D, field.value.split(/[,;\n]/).pop(), q).slice(0, 8).map((id) => `<button type="button" data-pick="${esc(id)}"><strong>${esc(id)}</strong> ${esc(d.titles.get(id) || '')} <span class="muted small">${esc(note(id, q))}</span></button>`).join(''); };
  const submit = () => {
    if (!field.value.trim()) return;
    const {found, missing} = Degree.findCourses(D, field.value), ids = [...new Set(found.map(([c]) => c))];
    if (!ids.length) { const f = findClasses(D, field.value, quarter())[0]; if (f) ids.push(f); }
    if (ids.length) add(ids); else $('#qmsg').textContent = missing.length ? `Not found: ${missing.slice(0, 6).join(', ')}.` : 'No class found with that name.';
  };
  field.addEventListener('input', show);
  field.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); submit(); } });
  $('#qaddgo').addEventListener('click', submit);
  list.addEventListener('click', (e) => { const b = e.target.closest('[data-pick]'); if (b) add([b.dataset.pick]); });
  return show;
}
function openQuarter(D, q) {
  const box = $('#card'), draw = () => {
    const row = current.quarters.find((x) => x.quarter === q), items = row ? row.items : [];
    box.innerHTML = `<form method="dialog"><label for="qsel">Quarter</label><select id="qsel">${quarterOptions(q, '')}</select>
      ${classPicker(`Add a class to ${qname(q)}`)}
      <label for="qload">Units in ${qname(q)}</label><select id="qload">${loadOptions(q)}</select>
      <p class="muted small">The planner fills the quarter up to this number. Classes you add yourself always stay.</p>
      <h3>In ${qname(q)} now: ${fmt(row ? row.units : 0)} units</h3>${items.length ? `<ul class="alts">${items.map((x) => `<li><div><strong>${esc(x.id ? nameOf(D, x) : x.name)}</strong> ${esc((x.id && D.d.titles.get(x.id)) || '')}<div class="muted small">${[x.id && (x.enrolled || x.pinned) && D.span.has(nameOf(D, x)) ? `<input type="number" data-qsize="${esc(nameOf(D, x))}" min="${D.span.get(nameOf(D, x))[0]}" max="${D.span.get(nameOf(D, x))[1]}" step="0.5" value="${x.units}" aria-label="Units for ${esc(x.id)}"> units` : `${fmt(x.units)} units`, x.enrolled ? 'enrolled' : x.pinned ? 'placed by you' : purpose(D, x)].join(', ')}</div></div>${x.id && x.key === x.id ? `<span class="acts"><select class="mini" data-qmove="${esc(nameOf(D, x))}" aria-label="Quarter for ${esc(x.id)}">${quarterOptions(x.pinned ? q : '', x.pinned ? 'Automatic' : 'Move to')}</select>${x.required ? '' : `<button type="button" class="mini secondary" data-qdrop="${esc(nameOf(D, x))}">Remove</button>`}</span>` : ''}</li>`).join('')}</ul>` : '<p class="muted small">No classes yet.</p>'}
      <div class="cardacts"><button value="x" class="secondary">Close</button></div></form>`;
    const again = (f) => { f(); draw(); };
    wirePicker(D, () => q, () => setTimeout(() => { draw(); $('#qadd').focus(); }));
    $('#qsel').onchange = (e) => { q = e.target.value; draw(); $('#qsel').focus(); };
    $('#qload').onchange = (e) => { const v = e.target.value; again(() => act.load(q, v === '' ? '' : +v)); $('#qload').focus(); };
    box.querySelectorAll('[data-qmove]').forEach((x) => { x.onchange = () => again(() => (x.value ? act.pin([x.dataset.qmove], x.value) : act.auto(x.dataset.qmove))); });
    box.querySelectorAll('[data-qsize]').forEach((x) => { x.onchange = () => { const [lo, hi] = D.span.get(x.dataset.qsize); again(() => change(null, () => { state.units[x.dataset.qsize] = Math.min(hi, Math.max(lo, +x.value || lo)); })); }; });
    box.querySelectorAll('[data-qdrop]').forEach((x) => { x.onclick = () => again(() => (x.dataset.qdrop in state.enrolled ? act.unenroll(x.dataset.qdrop) : act.drop(x.dataset.qdrop))); });
  };
  draw(); box.showModal(); $('#qadd').focus();
}

async function copyPlan(D, button) {
  const p = current, lines = [state.majors.map((m) => D.majors.get(m).name).join(' + '), ''];
  for (const q of shownQuarters(p)) lines.push(`${qname(q.quarter)} (${fmt(q.units)} units)`, ...q.items.map((x) => `  ${x.id || x.name}${x.enrolled ? ' [enrolled]' : x.pinned ? ' [placed by you]' : ''}${x.id ? ` ${D.d.titles.get(x.id)}` : ''} (${fmt(x.units)}), ${purpose(D, x)}`), '');
  lines.push(`Total ${fmt(p.totals.units)} units, ${fmt(p.totals.upper)} upper-division. Made with UniTree. Check it with an advisor.`);
  try { await navigator.clipboard.writeText(lines.join('\n')); button.textContent = 'Copied'; } catch { button.textContent = 'Copying is blocked'; }
  setTimeout(() => { button.textContent = 'Copy as text'; }, 2000);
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
  riskWorker.postMessage({profile: profile(), samples: 200});
}
function riskHtml(r) {
  if (!r.feasible) return '<p>There is no complete plan to simulate.</p>';
  const rows = r.watch.filter((x) => x.share >= 0.02);
  return `<p>You finish by ${qname(r.target)} in <strong>${pc(r.onTime)}</strong> of ${r.samples} simulations. Average delay: ${r.delay.toFixed(1)} quarters.</p>
    ${rows.length ? `<div class="tablewrap"><table><thead><tr><th scope="col">Course to watch</th><th scope="col">Planned for</th><th scope="col">Behind a delay in</th></tr></thead><tbody>${rows.map((x) => `<tr><td>${courseLink(x.id)}</td><td>${qname(x.quarter)}</td><td>${pc(x.share)} of simulations</td></tr>`).join('')}</tbody></table></div>` : '<p class="muted">No single course repeatedly caused a delay.</p>'}
    <p class="muted small">Based on past offering patterns. It ignores seats, waitlists, grades and petitions${r.assumed ? `, and treats ${r.assumed} course${r.assumed === 1 ? '' : 's'} without records as always running` : ''}.</p>`;
}

// ---- what can I take next --------------------------------------------------------------------------------------
async function viewNext() {
  if (!$('#out')) main.innerHTML = '<p class="muted">Loading...</p>';
  const D = await loadEngine(), d = D.d;
  main.innerHTML = `<div class="grid2">${profileHtml(D)}<section id="out" aria-live="off"></section></div>`;
  let scope = 'major', subject = '', text = '', limit = 60;
  const update = () => {
    const quarter = state.start; current = Degree.plan(D, profile());
    const planned = new Map(current.quarters.flatMap((q) => q.items.filter((x) => x.id).map((x) => [x.id, q.quarter]))), all = Degree.next(D, profile(), quarter, scope), subjects = [...new Set(all.map((x) => Degree.subjectOf(x.id)))].sort(), k = text.replace(/\s+/g, '').toLowerCase();
    if (!subjects.includes(subject)) subject = '';
    const list = all.filter((x) => (!subject || Degree.subjectOf(x.id) === subject) && (!k || x.id.replace(/\s+/g, '').toLowerCase().includes(k) || (d.titles.get(x.id) || '').toLowerCase().includes(text.trim().toLowerCase()) || titleHas(d.titles.get(x.id) || '', text))), shown = list.slice(0, limit), ready = list.filter((x) => !x.checks.length).length;
    $('#hits').innerHTML = `<p class="muted">${list.length.toLocaleString()} class${list.length === 1 ? '' : 'es'}${D.published[quarter] ? ' on the schedule' : ' expected to run'}. ${ready.toLocaleString()} look open to you, then ${(list.length - ready).toLocaleString()} with something to check first.</p>
      ${shown.length ? `<div class="tablewrap"><table><thead><tr><th scope="col">Course</th><th scope="col">Counts for</th><th scope="col" class="num">Units</th><th scope="col">Past GPA</th><th scope="col">Offered</th><th scope="col">Check first</th><th scope="col"><span class="sr">Actions</span></th></tr></thead>
      <tbody>${shown.map((x) => `<tr><td>${courseLink(x.id)}<div class="muted small">${esc(d.titles.get(x.id))}</div>${planned.has(x.id) ? `<div class="small">In your plan, ${qname(planned.get(x.id))}</div>` : ''}</td><td>${[x.major ? 'Major' : '', x.fills.length ? `GE ${x.fills.map((f) => GE_SHORT[f]).join(', ')}` : ''].filter(Boolean).join(', ')}</td><td class="num">${fmt(unitsFor(D, x.id))}</td><td>${d.gpa.get(x.id) ? f2(d.gpa.get(x.id)[0]) : ''}</td><td class="muted small">${x.lectures ? `${esc(lectureTime(x.lectures.find(Degree.isOpen) || x.lectures[0]))}<br>${x.full ? '<span class="badge warn">full</span>' : seats(x.lectures.find(Degree.isOpen))}` : pc(x.prob)}${fillText(x.fill) ? `<br>${fillText(x.fill)}` : ''}</td><td class="small">${esc(x.checks.join('. '))}${x.notes.length ? `<div class="muted">${esc(cut(x.notes.join('; '), 90))}</div>` : ''}</td>
        <td class="acts"><button type="button" class="mini" data-enr="${esc(x.id)}" aria-label="I am enrolled in ${esc(x.id)}">Enrolled</button>${state.pins[x.id] === quarter ? `<button type="button" class="mini secondary" data-unpin="${esc(x.id)}" aria-label="Take ${esc(x.id)} out of ${qname(quarter)}">Remove</button>` : `<button type="button" class="mini secondary" data-pin="${esc(x.id)}" aria-label="Put ${esc(x.id)} in ${qname(quarter)}">Add to ${QN[quarter[4]]}</button>`}</td></tr>`).join('')}</tbody></table></div>${list.length > shown.length ? `<button type="button" class="secondary" id="more">Show more (${(list.length - shown.length).toLocaleString()} left)</button>` : ''}` : ''}`;
    $('#subject').innerHTML = `<option value="">All subjects</option>${subjects.map((x) => option(x, x, x === subject)).join('')}`;
  };
  $('#out').innerHTML = `<div class="panel"><h2>${qname(state.start)} classes</h2>
    <div class="row2 three"><div><label for="find">Search</label><input type="search" id="find" placeholder="Course or title" autocomplete="off"></div><div><label for="scope">Show</label><select id="scope">${[['major', 'Courses for my major'], ['ge', 'Courses for GE I still need'], ['all', 'Every class']].map(([v, t]) => option(v, t, v === scope)).join('')}</select></div>
    <div><label for="subject">Subject</label><select id="subject"></select></div></div><div id="hits" aria-live="polite"></div></div>`;
  $('#scope').addEventListener('change', (e) => { scope = e.target.value; limit = 60; update(); });
  $('#subject').addEventListener('change', (e) => { subject = e.target.value; limit = 60; update(); });
  let timer;
  $('#find').addEventListener('input', (e) => { text = e.target.value; limit = 60; if (text && scope !== 'all') { scope = 'all'; $('#scope').value = 'all'; } clearTimeout(timer); timer = setTimeout(update, 120); });
  wireProfile(D, update);
  update();
  $('#out').addEventListener('click', (e) => { const t = e.target.closest('[data-pin],[data-unpin],[data-enr],#more'); if (t) { if (t.id === 'more') { limit += 100; update(); } else if (t.dataset.pin) act.pin([t.dataset.pin], state.start); else if (t.dataset.unpin) change(`${t.dataset.unpin} taken out of ${qname(state.start)}.`, () => forget(t.dataset.unpin)); else act.enrolled([t.dataset.enr]); } });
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
  const [base, D] = await Promise.all([getJSON('data/courses/index.json'), loadEngine()]), have = new Set(base.map((r) => r[0]));
  const index = [...base, ...[...D.extra].filter((c) => !have.has(c)).map((c) => [c, D.d.titles.get(c) || '', Engine.unitsOf(D.d, c)])];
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

/* alphabetical on purpose: the gap describes past grading and who enrolled, not who teaches better */
const gradeGap = (x) => (Math.abs(x) < 0.05 ? 'grades about the same' : `grades ${Math.abs(x).toFixed(1)} ${x > 0 ? 'higher' : 'lower'}`);
function instructorHtml(people) {
  if (!people) return '';
  const sign = (x) => { const r = Math.round(x * 10) / 10; return r === 0 ? '0.0' : `${r > 0 ? '+' : ''}${r.toFixed(1)}`; }, gap = (x) => (Math.abs(x) < 0.05 ? 'about the same' : `${Math.abs(x).toFixed(1)} ${x > 0 ? 'higher' : 'lower'}`);
  return `<h3>Grades by instructor</h3><p class="muted small">How each instructor's average grades compared with other instructors of this course since 2016. Gaps shown are smaller than the raw ones because past gaps only partly last. In a test, about two in three later gaps fell inside the range. This reflects grading and who enrolled, not teaching quality.</p>
    <div class="tablewrap"><table><thead><tr><th scope="col">Instructor</th><th scope="col">Average grade</th><th scope="col">Range</th><th scope="col" class="num">Students</th><th scope="col" class="num">Quarters</th><th scope="col">Last taught</th></tr></thead>
    <tbody>${people.map(([w, est, half, n, k, last]) => `<tr><td>${esc(person(w))}</td><td>${gap(est)}${Math.abs(est) > half ? ' <span class="badge">clear gap</span>' : ''}</td><td class="muted">${sign(est - half)} to ${sign(est + half)}</td><td class="num">${n.toLocaleString()}</td><td class="num">${k}</td><td>${qname(last)}</td></tr>`).join('')}</tbody></table></div>`;
}

function planButtons(id) {
  const where = state.enrolled[id] === state.start ? `Enrolled, ${qname(state.start)}` : id in state.taken ? 'Marked as taken' : state.pins[id] ? `In your plan, ${qname(state.pins[id])}` : state.wanted.includes(id) ? 'In your plan' : state.rejected.includes(id) ? 'You said no to this' : '';
  if (where) return `<span class="badge ok">${where}</span><button type="button" class="mini secondary" data-do="clear">Undo</button>`;
  return `${engineData.published[state.start]?.[id] ? `<button type="button" class="mini" data-do="enrolled">Enrolled in ${qname(state.start)}</button>` : ''}<label class="inline">Add to <select class="mini" id="pq" aria-label="Quarter for ${esc(id)}">${quarterOptions('', 'any quarter')}</select></label><button type="button" class="mini secondary" data-do="want">Add</button><button type="button" class="mini secondary" data-do="taken">Already taken</button><button type="button" class="mini secondary" data-do="reject">Do not suggest</button>`;
}
function classHtml(D, id) {
  return Object.keys(D.published).sort().filter((q) => D.published[q][id]).map((q) => `<h3>${qname(q)} classes</h3><ul class="plain">${D.published[q][id].map((x) => `<li>${esc(lectureTime(x))}${x[1].length ? `, ${esc(x[1].map(person).join(', '))}` : ''} <span class="muted small">${seats(x)} on ${day(D.asOf)}</span></li>`).join('')}</ul>`).join('');
}

async function showCourse(id) {
  const box = $('#detail');
  const D = await loadEngine(), c = (await getJSON('data/courses/index.json')).some((r) => r[0] === id) ? await getCourse(id) : null;
  const wire = () => {
    redraw = () => { if ($('#planacts')) $('#planacts').innerHTML = planButtons(id); };
    $('#planacts').addEventListener('click', (e) => {
      const k = e.target.closest('button')?.dataset.do;
      if (k === 'clear') change(`${id} cleared.`, () => forget(id)); else if (k === 'want' && $('#pq').value) act.pin([id], $('#pq').value); else if (k) act[k](k === 'enrolled' ? [id] : id);
    });
  };
  if (!c) {
    if (!D.d.known.has(id)) { box.innerHTML = `<div class="panel"><h2>${esc(id)}</h2><p class="muted">This course is not in the catalog or on the published schedule.</p></div>`; return; }
    box.innerHTML = `<div class="panel"><h2>${esc(id)} <span class="muted">${esc(D.d.titles.get(id) || '')}</span></h2><p class="muted">${fmt(Engine.unitsOf(D.d, id))} units. The catalog has no details for this course.</p><div class="cardacts" id="planacts">${planButtons(id)}</div>${classHtml(D, id)}</div>`;
    wire(); return;
  }
  const g = c.g, f = c.f, people = (await getJSON('data/instructors.json').catch(() => ({})))[id], tag = Degree.tags(D, id), ge = [...(tag.g || []), ...(tag.s || [])].filter((k) => GE_NAME[k]);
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
    <p class="muted">${unitsLabel(c.u)}${ge.length ? `. Counts for ${ge.map((k) => GE_NAME[k]).join(', ')}` : ''}${tag.only ? '. Open to some majors only' : ''}</p>
    ${D.live(id) ? '' : '<div class="callout">UCSB lists this course as dormant, so it is not expected to run.</div>'}
    <div class="cardacts" id="planacts">${planButtons(id)}</div>
    <p class="muted small">Course descriptions are not republished here; see the official UCSB General Catalog (catalog.ucsb.edu).</p>
    ${classHtml(D, id)}
    <h3>Prerequisites</h3>
    <p>${esc(c.p || 'No prerequisite text on record.')}</p>
    ${await graphSvg(id, c.tr)}
    ${dep}
    <h3>Grade statistics (course level)</h3>${grades}
    ${instructorHtml(people)}
    <h3>GPA forecast</h3>${fc}
    <h3>Will it be offered? Next 12 quarters</h3>${off}
  </div>`;
  box.scrollIntoView({block: 'start'});
  wire();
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
Promise.all([getJSON('data/manifest.json'), getJSON('data/schedule.json').catch(() => null)]).then(([m, s]) => {
  const live = s ? Object.keys(s.published).sort() : [];
  $('#meta').textContent = `${m.n_majors} majors and ${m.courses.n_courses.toLocaleString()} courses. ${live.length ? `Real ${live.map(qname).join(' and ')} schedule as of ${day(s.as_of)}, then predictions` : 'Offering predictions'} through ${qname(m.last_quarter)}.`;
  $('#gen').textContent = `Data exported ${m.generated_utc.slice(0, 10)}.`;
}).catch((e) => { $('#meta').textContent = e.message; });
render();

// the skip link must not be treated as a route
document.querySelector('.skip')?.addEventListener('click', (e) => { e.preventDefault(); main.setAttribute('tabindex', '-1'); main.focus(); });
