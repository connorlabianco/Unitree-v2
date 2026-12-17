'use strict';
const $ = (s) => document.querySelector(s);
const done = new Set();
const QN = {1: 'Winter', 2: 'Spring', 3: 'Summer', 4: 'Fall'};
const qname = (c) => `${QN[c[4]]} ${c.slice(0, 4)}`;
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
const api = async (path, body) => {
  const r = await fetch('/api' + path, body ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)} : {});
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
};
const link = (id) => `<a class="course" data-course="${esc(id)}">${esc(id)}</a>`;

function renderChips() {
  $('#done').innerHTML = [...done].sort().map((c) => `<span class="chip" data-rm="${esc(c)}" title="remove">${esc(c)} ×</span>`).join('');
}
$('#done').addEventListener('click', (e) => { const c = e.target.dataset.rm; if (c) { done.delete(c); renderChips(); } });
$('#units').addEventListener('input', (e) => { $('#unitsVal').textContent = e.target.value; });

let timer;
$('#addCourse').addEventListener('input', (e) => {
  clearTimeout(timer);
  const v = e.target.value.trim();
  if (v.length < 2) { $('#sugg').hidden = true; return; }
  timer = setTimeout(async () => {
    const rows = await api('/courses/search?limit=8&q=' + encodeURIComponent(v));
    $('#sugg').innerHTML = rows.map((r) => `<li data-id="${esc(r.course_id)}"><b>${esc(r.course_id)}</b> ${esc(r.title || '')}</li>`).join('');
    $('#sugg').hidden = !rows.length;
  }, 150);
});
$('#sugg').addEventListener('click', (e) => {
  const li = e.target.closest('li'); if (!li) return;
  done.add(li.dataset.id); renderChips(); $('#addCourse').value = ''; $('#sugg').hidden = true;
});

async function init() {
  const majors = await api('/majors');
  $('#major').innerHTML = majors.map((m) =>
    `<option value="${esc(m.major_id)}">${esc(m.name)}${m.parse_status === 'partial' ? ' (partial requirements)' : ''}</option>`).join('');
  const cs = majors.find((m) => m.name.startsWith('Computer Science - BS'));
  if (cs) $('#major').value = cs.major_id;
}

$('#btnPlan').addEventListener('click', async () => {
  $('#status').textContent = 'Planning...';
  try {
    const r = await api('/plan', {major_id: $('#major').value, completed: [...done], max_units: +$('#units').value, start: $('#quarter').value, objective: $('#objective').value});
    const p = r.plan;
    const gp = (c) => c.expected_gpa == null ? '' : `${c.expected_gpa.toFixed(2)}${c.gpa_range80 ? ` <span class="muted">(${c.gpa_range80[0].toFixed(1)}-${c.gpa_range80[1].toFixed(1)})</span>` : ' <span class="muted">(avg)</span>'}`;
    const rows = p.quarters.map((q) => `<div class="q">${qname(q.quarter)} <span class="badge">${q.units} units</span>${q.expected_gpa != null ? `<span class="badge warn">expected GPA ${q.expected_gpa.toFixed(2)}</span>` : ''}</div>
      <table><tr><th>Course</th><th>Title</th><th>Units</th><th>Exp. GPA</th><th>Offering</th></tr>${q.courses.map((c) =>
        `<tr><td>${link(c.course_id)}</td><td>${esc(c.title)}</td><td>${c.units}</td><td>${gp(c)}</td>
         <td class="muted">${c.offering_source.startsWith('new course') ? 'assumed (new course, no schedule history)' : c.offering_source === 'model' ? 'predicted (' + Math.round(c.offering_prob * 100) + '%)' : c.offering_source.startsWith('published') ? 'published schedule' : 'recent pattern (' + Math.round(c.offering_prob * 100) + '%)'}</td></tr>`).join('')}</table>`).join('');
    $('#result').innerHTML = `<h2>${esc(p.major)} <span class="badge ${r.validation.valid ? 'ok' : 'bad'}">${r.validation.valid ? 'passes rule check' : 'not fully valid'}</span>${p.expected_gpa != null ? `<span class="badge warn">plan expected GPA ${p.expected_gpa.toFixed(2)}</span>` : ''}</h2>
      ${p.objective_note ? `<p class="muted">${esc(p.objective_note)}</p>` : ''}
      ${r.validation.errors.length ? `<p class="muted">${r.validation.errors.map(esc).join('<br>')}</p>` : ''}
      ${p.skipped_requirements.length ? `<details><summary class="muted">${p.skipped_requirements.length} requirement(s) not planned (catalog does not list their courses)</summary><ul class="muted">${p.skipped_requirements.map((s) => `<li>${esc(s)}</li>`).join('')}</ul></details>` : ''}
      ${rows || '<p class="muted">Nothing left to schedule.</p>'}
      <p class="muted">${r.assumptions.map(esc).join('<br>')}</p>
      ${rows ? '<p><button id="btnRisk">Check schedule risk</button> <span class="muted">which planned courses could delay you if they are not offered</span></p><div id="risk"></div>' : ''}`;
    $('#status').textContent = '';
  } catch (e) { $('#status').textContent = e.message; }
});

document.addEventListener('click', async (ev) => {
  if (ev.target.id !== 'btnRisk') return;
  const box = $('#risk');
  box.innerHTML = '<p class="muted">Simulating offering scenarios...</p>';
  try {
    const r = await api('/plan/risk', {major_id: $('#major').value, completed: [...done], max_units: +$('#units').value, start: $('#quarter').value, objective: $('#objective').value, samples: 300});
    const k = r.risk, pc = (x) => Math.round(x * 100) + '%';
    if (k.infeasible_plan) { box.innerHTML = `<p class="muted">${esc(k.label)}</p>`; return; }
    const frag = k.fragile.length ? `<table><tr><th>Planned course</th><th>Quarter</th><th>Delays you if missing, in</th></tr>${k.fragile.map((f) => `<tr><td>${link(f[0])}</td><td>${qname(f[1])}</td><td>${pc(f[2])} of scenarios</td></tr>`).join('')}</table>` : '<p class="muted">No single planned course repeatedly caused a delay in the sampled scenarios.</p>';
    const bk = k.backups.length ? `<details><summary class="muted">Backup options and how likely they are offered</summary><pre class="muted">${esc(JSON.stringify(k.backups.slice(0, 6), null, 1))}</pre></details>` : '';
    const num = !r.in_validated_range
      ? `<p class="muted">This plan ends in ${qname(k.planned_last_quarter)}, beyond the 12 quarters the offering model covers, and the backtest only tested plans inside that window. No percentage is shown; the table lists only courses inside the window.</p>`
      : `<p>In ${k.S} sampled offering scenarios you finish by ${qname(k.planned_last_quarter)} in <b>${pc(k.p_on_time)}</b>; expected delay ${k.expected_delay.toFixed(1)} quarters.${r.validated ? '' : ` <span class="muted">Status: ${esc(r.status)}. In backtests this matched, but did not clearly beat, a simpler rule built on recent offering history.</span>`}</p>`;
    box.innerHTML = `<h3>Schedule risk <span class="badge ${r.validated ? 'ok' : 'warn'}">${esc(r.status)}</span></h3>${num}${frag}${bk}${r.objective_requested && r.objective_requested !== r.simulated_objective ? '<p class="muted">Note: the risk above is simulated for the fewest-courses plan, not the highest-GPA plan shown.</p>' : ''}<p class="muted">${esc(r.disclaimer)}</p>`;
  } catch (e) { box.innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
});

$('#btnNext').addEventListener('click', async () => {
  $('#status').textContent = 'Looking...';
  try {
    const r = await api('/eligible', {completed: [...done], major_id: $('#major').value, quarter: $('#quarter').value, limit: 300});
    $('#result').innerHTML = `<h2>Eligible in ${qname($('#quarter').value)} <span class="badge">${r.total} courses</span></h2>
      <table><tr><th>Course</th><th>Title</th><th>Offered</th></tr>${r.courses.map((c) =>
        `<tr><td>${link(c.course_id)}</td><td>${esc(c.title)}${c.unchecked_conditions.length ? `<div class="muted">also: ${esc(c.unchecked_conditions.join('; '))}</div>` : ''}</td>
         <td class="muted">${Math.round(c.offered_prob * 100)}%</td></tr>`).join('')}</table><p class="muted">${esc(r.note)}</p>`;
    $('#status').textContent = '';
  } catch (e) { $('#status').textContent = e.message; }
});

document.addEventListener('click', (e) => { const c = e.target.dataset && e.target.dataset.course; if (c) showCourse(c); });

// ---- prerequisite graph (left = requirements, right = the course) -----------------------------------
function layout(tree) {
  // each node: {label, kind, children}; x by depth from the right, y by leaf order
  const nodes = [], edges = []; let leaf = 0;
  const walk = (n, depth) => {
    const me = {id: nodes.length, depth};
    nodes.push(me);
    if (n.op) {
      me.kind = n.op; me.label = n.op;
      const ys = n.args.map((a) => { const k = walk(a, depth + 1); edges.push([k.id, me.id]); return k.y; });
      me.y = ys.reduce((a, b) => a + b, 0) / ys.length;
    } else if (n.course) {
      me.kind = 'course'; me.label = n.course; me.n = n; me.y = leaf++;
    } else { me.kind = 'other'; me.label = n.other; me.y = leaf++; }
    return me;
  };
  const root = walk(tree, 1);
  return {nodes, edges, root, leaves: leaf, maxDepth: Math.max(...nodes.map((n) => n.depth))};
}
function graphSvg(courseId, tree) {
  if (!tree) return '<p class="muted">No prerequisites on record.</p>';
  const L = layout(tree), dx = 190, dy = 30, pad = 10, W = (L.maxDepth + 1) * dx + 40, H = Math.max(L.leaves, 1) * dy + 2 * pad;
  const X = (d) => W - 130 - d * dx, Y = (y) => pad + y * dy + 12;
  const tgtY = Y(L.root.y);
  let s = `<svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:${W}px;background:#fff;border-radius:8px">`;
  for (const [a, b] of L.edges) s += `<path d="M${X(L.nodes[a].depth) + 62} ${Y(L.nodes[a].y)} H${X(L.nodes[b].depth) - 4}  V${Y(L.nodes[b].y)}" stroke="#9aa6b6" fill="none"/>`;
  s += `<path d="M${X(1) + 62} ${tgtY} H${W - 90}" stroke="#9aa6b6" fill="none" marker-end="url(#arr)"/>
        <defs><marker id="arr" markerWidth="8" markerHeight="8" refX="6" refY="3" orient="auto"><path d="M0 0 L6 3 L0 6 z" fill="#9aa6b6"/></marker></defs>
        <rect x="${W - 88}" y="${tgtY - 13}" width="84" height="26" rx="6" fill="#14389C"/><text x="${W - 46}" y="${tgtY + 4}" text-anchor="middle" fill="#fff">${esc(courseId)}</text>`;
  for (const n of L.nodes) {
    const x = X(n.depth), y = Y(n.y);
    if (n.kind === 'AND' || n.kind === 'OR') {
      s += `<rect x="${x + 20}" y="${y - 10}" width="${n.kind === 'AND' ? 34 : 28}" height="20" rx="10" fill="${n.kind === 'AND' ? '#B89300' : '#7a56c8'}"/><text x="${x + 20 + (n.kind === 'AND' ? 17 : 14)}" y="${y + 4}" text-anchor="middle" fill="#fff" font-weight="700">${n.kind}</text>`;
    } else if (n.kind === 'course') {
      const g = n.n.min_grade ? ` ≥${n.n.min_grade}` : '', c = n.n.concurrent ? ' (conc.)' : '';
      s += `<rect x="${x - 70}" y="${y - 12}" width="132" height="24" rx="6" fill="#e6efff" stroke="#14389C" data-course="${esc(n.label)}" style="cursor:pointer"/>
            <text x="${x - 4}" y="${y + 4}" text-anchor="middle" data-course="${esc(n.label)}" style="cursor:pointer">${esc(n.label + g + c)}</text>`;
    } else {
      const t = n.label.length > 24 ? n.label.slice(0, 23) + '…' : n.label;
      s += `<rect x="${x - 70}" y="${y - 12}" width="132" height="24" rx="6" fill="#fff0d6" stroke="#a85d00" stroke-dasharray="3 2"/><text x="${x - 4}" y="${y + 4}" text-anchor="middle"><title>${esc(n.label)}</title>${esc(t)}</text>`;
    }
  }
  return s + '</svg><p class="muted">Gold AND / purple OR gates. Dashed = non-course condition (not checked by the planner).</p>';
}

const f2 = (x) => (x == null ? '–' : (+x).toFixed(2));
const pct = (x) => (x == null ? '–' : Math.round(x * 100) + '%');
async function showCourse(id) {
  const d = await api('/courses/' + encodeURIComponent(id));
  const c = d.course, hist = new Map(d.offering_history.map((h) => [h.quarter_code, h]));
  const qs = []; for (let y = 2009; y <= 2026; y++) for (const q of [1, 2, 3, 4]) qs.push(`${y}${q}`);
  const strip = qs.map((q) => { const h = hist.get(q); return `<span class="cell ${h ? (h.in_api ? 'api' : 'on') : ''}" title="${qname(q)}${h ? '' : ': not seen'}"></span>`; }).join('');
  const g = d.grades, cs = g.course;
  const gradeRows = g.by_instructor.map((r) => r.hidden
    ? `<tr><td>${esc(r.instructor)}</td><td class="hidden" colspan="3">fewer than 10 students: hidden</td></tr>`
    : `<tr><td>${esc(r.instructor)}</td><td>${r.n_students}</td><td>${f2(r.gpa_shrunk)} <span class="ci">[${f2(r.gpa_shrunk_lo)}–${f2(r.gpa_shrunk_hi)}]</span></td>
       <td>${pct(r.pct_a_shrunk)} <span class="ci">[${pct(r.pct_a_shrunk_lo)}–${pct(r.pct_a_shrunk_hi)}]</span></td></tr>`).join('');
  const rate = d.offering_rate_by_quarter_of_year.map((r) => `${r.quarter_name}: ${r.years_offered}/${r.years_in_span} yrs`).join(' · ');
  const pred = d.offering_predictions.map((p) => `${qname(p.quarter_code)} ${Math.round(p.prob * 100)}%${p.predicted ? ' ✓' : ''}`).join(' · ');
  $('#detail').hidden = false;
  $('#detail').innerHTML = `<h2>${esc(c.course_id)} <span class="muted">${esc(c.title || '')}</span></h2>
    <p class="muted">${esc(d.prerequisite_text || 'No prerequisite text.')}</p>
    <h3>Prerequisites</h3>${graphSvg(c.course_id, d.prerequisite_tree)}
    <h3>Offering history <span class="muted">(blue: appeared in grade records, gold: UCSB schedule)</span></h3>
    <div class="strip">${strip}</div><p class="muted">${esc(rate)}</p>
    ${pred ? `<p class="muted"><b>Predicted:</b> ${esc(pred)}</p>` : ''}
    ${d.bottleneck ? `<p class="muted">${d.bottleneck.transitive_dependents} courses depend on this one (directly or transitively).</p>` : ''}
    <h3>Grades, as context</h3>
    ${cs && !cs.hidden ? `<p>Course average GPA <b>${f2(cs.gpa)}</b> <span class="ci">[${f2(cs.gpa_lo)}–${f2(cs.gpa_hi)}]</span>, ${pct(cs.pct_a)} A's, ${cs.n_students} students over ${cs.n_quarters} offerings.</p>` : '<p class="muted">Not enough students to show.</p>'}
    ${gradeRows ? `<table class="grades"><tr><th>Instructor (highest GPA first)</th><th>Students</th><th>GPA (shrunk, 95% CI)</th><th>% A</th></tr>${gradeRows}</table>` : ''}
    <p class="muted">${esc(g.note)}</p>`;
  $('#detail').scrollIntoView({behavior: 'smooth'});
}
init().catch((e) => { $('#status').textContent = 'Could not reach the API: ' + e.message; });
