'use strict';
/* UniTree v2 static demo. Plain JS, no dependencies. All data are precomputed JSON under data/ (relative URLs only). */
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
  document.querySelectorAll('nav a').forEach((a) => {
    if (a.dataset.nav === view) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  });
  document.title = `UniTree v2: ${{planner: 'Planner', courses: 'Course explorer', results: 'Results'}[view] || 'Planner'}`;
  try {
    if (view === 'courses' && $('#q') && $('#detail')) {   // already on the explorer: keep the search box and hits, swap the detail
      const id = args.join('/');
      if (id) await showCourse(id); else $('#detail').innerHTML = '';
    } else if (view === 'courses') await viewCourses(args.join('/'));
    else if (view === 'results') await viewResults();
    else await viewPlanner(args[0], args[1]);
  } catch (e) {
    main.innerHTML = `<div class="panel"><h2>Something went wrong</h2><p>${esc(e.message)}</p><p class="muted">If you opened index.html from disk, serve the folder over HTTP instead (for example <code>python -m http.server</code>); browsers block fetch() on file:// URLs.</p></div>`;
  }
}
window.addEventListener('hashchange', () => { render(); });

// ---- planner ---------------------------------------------------------------------------------------------------
const offerLabel = (c) => {
  const s = c.offering_source || '';
  if (s.startsWith('new course')) return 'assumed offered (new course, no schedule history)';
  if (s === 'model') return `predicted (${Math.round(c.offering_prob * 100)}%)`;
  if (s.startsWith('published')) return 'published schedule';
  return `recent pattern (${Math.round(c.offering_prob * 100)}%)`;
};
const gpaCell = (c) => (c.expected_gpa == null ? '' : `${c.expected_gpa.toFixed(2)}${c.gpa_range80 ? ` <span class="ci">(${c.gpa_range80[0].toFixed(1)}–${c.gpa_range80[1].toFixed(1)})</span>` : ' <span class="ci">(avg)</span>'}`);

async function viewPlanner(majorId, obj) {
  const majors = await getJSON('data/majors.json');
  const ok = majors.filter((m) => m.plan_available), no = majors.filter((m) => !m.plan_available);
  if (!majorId || !ok.some((m) => m.major_id === majorId)) {
    const cs = ok.find((m) => m.name.startsWith('Computer Science - BS'));
    majorId = (cs || ok[0]).major_id;
  }
  const m = ok.find((x) => x.major_id === majorId);
  if (obj !== 'gpa' || !m.objectives.includes('gpa')) obj = 'fewest';
  const opts = ok.map((x) => `<option value="${esc(x.major_id)}"${x.major_id === majorId ? ' selected' : ''}>${esc(x.name)}${x.parse_status === 'partial' ? ' (partial requirements)' : ''}</option>`).join('');
  main.innerHTML = `
  <div class="grid2">
    <section class="panel" aria-labelledby="ctl">
      <h2 id="ctl">Choose a major</h2>
      <label for="major">Major (${ok.length} with a rule-checked plan)</label>
      <select id="major">${opts}</select>
      <fieldset><legend>Plan for</legend>
        <label class="radio"><input type="radio" name="obj" value="fewest"${obj === 'fewest' ? ' checked' : ''}><span>Fewest extra courses</span></label>
        <label class="radio"><input type="radio" name="obj" value="gpa"${obj === 'gpa' ? ' checked' : ''}${m.objectives.includes('gpa') ? '' : ' disabled'}><span>Highest expected GPA${m.objectives.includes('gpa') ? '' : ' (not available for this major)'}</span></label>
      </fieldset>
      <p class="muted small" id="assumpt-fixed"></p>
      <details><summary>${no.length} majors without a plan</summary>
        <p class="muted small">These are listed rather than hidden. A plan is shown only when the separate rule-based checker accepts it.</p>
        <ul class="plain small">${no.map((x) => `<li><strong>${esc(x.name)}</strong>: ${esc(x.reason)}</li>`).join('')}</ul></details>
    </section>
    <section id="planout" aria-live="polite"></section>
  </div>`;
  const go = (mid, o) => { location.hash = `#/planner/${encodeURIComponent(mid)}/${o}`; };
  $('#major').addEventListener('change', (e) => go(e.target.value, obj));
  main.querySelectorAll('input[name=obj]').forEach((r) => r.addEventListener('change', (e) => go(majorId, e.target.value)));
  const entry = await getJSON(`data/plans/${encodeURIComponent(majorId)}.json`);
  $('#assumpt-fixed').textContent = `Fresh start: no completed courses, ${qname(entry.start)} start, ${entry.objectives.fewest.plan.max_units} units per quarter at most, summer excluded.`;
  const p = entry.objectives[obj];
  $('#planout').innerHTML = planHtml(m, p, obj, entry) + riskHtml(entry);
  wireRisk();
}

function planHtml(m, r, obj, entry) {
  const p = r.plan, v = r.validation;
  const sum = obj === 'gpa' ? m.gpa_summary : m.summary;
  const rows = p.quarters.map((q) => `
    <div class="qhead">${qname(q.quarter)} <span class="badge">${q.units} units</span>${q.expected_gpa != null ? `<span class="badge warn">expected GPA ${q.expected_gpa.toFixed(2)}</span>` : ''}</div>
    <div class="tablewrap"><table><caption class="sr">${qname(q.quarter)} courses</caption>
      <thead><tr><th scope="col">Course</th><th scope="col">Title</th><th scope="col" class="num">Units</th><th scope="col">Expected GPA (80% range)</th><th scope="col">Offering</th></tr></thead>
      <tbody>${q.courses.map((c) => `<tr><td>${courseLink(c.course_id)}</td><td>${esc(c.title)}</td><td class="num">${c.units}</td><td>${gpaCell(c)}</td><td class="muted">${esc(offerLabel(c))}</td></tr>`).join('')}</tbody></table></div>`).join('');
  const same = obj === 'gpa' && m.gpa_differs === false ? '<p class="muted small">In this case the highest-GPA plan chose the same courses as the fewest-courses plan.</p>' : '';
  return `<div class="panel"><h2>${esc(p.major)} <span class="badge ok">passes rule check</span>${m.parse_status === 'partial' ? '<span class="badge warn">partial requirements</span>' : ''}${p.expected_gpa != null ? `<span class="badge gold">plan expected GPA ${p.expected_gpa.toFixed(2)}</span>` : ''}</h2>
    <p class="muted">${sum.n_quarters} quarters, ${sum.total_units} units, finishing ${qname(sum.last_quarter)}. Re-checked by a separate rule-based checker (prerequisite order, unit caps, requirement coverage): ${v.valid ? 'no errors' : esc(v.errors.join('; '))}.</p>
    ${same}${p.objective_note ? `<p class="muted">${esc(p.objective_note)}</p>` : ''}
    ${p.skipped_requirements.length ? `<details><summary>${p.skipped_requirements.length} requirement(s) not planned (the catalog does not list their courses)</summary><ul class="plain small">${p.skipped_requirements.map((s) => `<li>${esc(s)}</li>`).join('')}</ul></details>` : ''}
    ${rows}
    <h3>Assumptions</h3><ul class="plain small">${r.assumptions.map((a) => `<li>${esc(a)}</li>`).join('')}</ul>
  </div>`;
}

function riskHtml(entry) {
  const r = entry.risk, k = r.risk;
  let num, frag = '', bk = '';
  if (k.infeasible_plan) {
    num = `<p>${esc(k.label)}</p>`;
  } else {
    if (!r.in_validated_range) {
      num = `<p>This plan ends in ${qname(k.planned_last_quarter)}, beyond the 12 quarters the offering model covers, and the backtest only tested plans inside that window. No percentage is shown.</p>`;
    } else {
      num = `<p>In ${k.S} sampled offering scenarios you finish by ${qname(k.planned_last_quarter)} in <strong>${pc(k.p_on_time)}</strong>; expected delay ${k.expected_delay.toFixed(1)} quarters.${r.validated ? '' : ` <span class="muted">Status: ${esc(r.status)}. In backtests this matched, but did not clearly beat, a simpler rule built on recent offering history.</span>`}</p>`;
    }
    frag = k.fragile.some((f) => f[2] >= 0.01) ? `<div class="tablewrap"><table><thead><tr><th scope="col">Planned course</th><th scope="col">Quarter</th><th scope="col">Delays you if missing, in</th></tr></thead><tbody>${k.fragile.filter((f) => f[2] >= 0.01).map((f) => `<tr><td>${courseLink(f[0])}</td><td>${qname(f[1])}</td><td>${pc(f[2])} of scenarios</td></tr>`).join('')}</tbody></table></div>` : '<p class="muted">No single planned course repeatedly caused a delay in the sampled scenarios.</p>';
    if (k.backups.length) {
      bk = `<details><summary>Backup options and how likely they are offered</summary><ul class="plain small">${k.backups.slice(0, 6).map((b) => `<li><strong>${esc(b.course)}</strong> in ${qname(b.quarter)}${b.pool ? ` <span class="muted">(${esc(b.pool)})</span>` : ''}: ${b.alternatives.map((a) => `${esc(a.course)} (${pc(a.p_planned_quarter)} that quarter, ${pc(a.p_any_of_next_4_quarters)} in the next 4${a.already_completed ? ', already completed' : ''}${a.already_planned ? ', already in the plan' : ''})`).join('; ')}</li>`).join('')}</ul></details>`;
    }
  }
  return `<div class="panel" id="riskpanel"><h2>Schedule risk <span class="badge ${r.validated ? 'ok' : 'warn'}">${esc(r.status)}</span></h2>
    <p class="muted small">Which planned courses could delay you if they are not offered. <button type="button" id="riskToggle" aria-expanded="false" aria-controls="riskbody">Show schedule risk</button></p>
    <div id="riskbody" hidden>
      ${num}${frag}${bk}
      <p class="muted small">${esc(r.disclaimer)}</p>
      <p class="muted small">${esc(entry.risk_note)}</p>
    </div></div>`;
}
function wireRisk() {
  const b = $('#riskToggle'); if (!b) return;
  b.addEventListener('click', () => {
    const body = $('#riskbody'), open = body.hidden;
    body.hidden = !open;
    b.setAttribute('aria-expanded', String(open));
    b.textContent = open ? 'Hide schedule risk' : 'Show schedule risk';
  });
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
  $('#meta').textContent = `${m.n_majors_with_plan} majors with a rule-checked plan of ${m.n_majors}; ${m.courses.n_courses.toLocaleString()} courses on record (some are no longer in the current catalog); plans start ${m.start_label}; schedule risk from ${m.risk_samples} simulated scenarios per major.`;
  $('#gen').textContent = `Precomputed static export generated ${m.generated_utc}. Regenerate with: ${m.regenerate}`;
}).catch((e) => { $('#meta').textContent = e.message; });
render();

// the skip link must not be treated as a route
document.querySelector('.skip')?.addEventListener('click', (e) => { e.preventDefault(); main.setAttribute('tabindex', '-1'); main.focus(); });
