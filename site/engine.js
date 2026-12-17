'use strict';
/* Course planner and schedule-risk simulator in plain JavaScript: the same algorithm as unitree/planner/plan.py and risk.py,
   checked against them by scripts/check_browser_planner.py. Used by app.js, worker.js and the tests; no DOM access. */
(function (root) {
  const INF = 1e6, THRESHOLD = 0.5, DEFAULT_UNITS = 4, WINDOW = 32;
  const EMPTY = new Set();
  const cmp = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
  const quarterIndex = (code) => +code.slice(0, 4) * 4 + (+code[4] - 1);
  const indexToCode = (i) => `${Math.floor(i / 4)}${(i % 4) + 1}`;
  const union = (...sets) => { const out = new Set(); for (const s of sets) for (const x of s) out.add(x); return out; };
  const round = (x, n) => Math.round(x * 10 ** n) / 10 ** n;

  // ---- data --------------------------------------------------------------------------------------------------
  // planner.json: courses[id] = [title, units, flags, probabilities, history counts, gpa, tree], flags 1 = in catalog, 2 = no grade records
  function expandTree(t) {
    if (!t) return null;
    if (typeof t === 'string') return {course: t};
    if (Array.isArray(t)) return {course: t[0], concurrent: !!t[1], min_grade: t[2] || null};
    if (t.o) return {op: t.o, args: t.a.map(expandTree)};
    return {other: t.x};
  }
  function load(json) {
    const d = {known: new Set(), catalog: new Set(), newCourses: new Set(), units: new Map(), titles: new Map(), trees: new Map(), probs: new Map(), hist: new Map(),
      gpa: new Map(), gpaSubject: json.gpa_subject, gpaGlobal: json.gpa_global, majors: new Map(), quarters: json.quarters, recal: json.recal, riskStatus: json.risk_status};
    for (const [id, [title, units, flags, probs, hist, gpa, tree]] of Object.entries(json.courses)) {
      d.known.add(id); d.titles.set(id, title || '');
      if (flags & 1) d.catalog.add(id);
      if (flags & 2) d.newCourses.add(id);
      if (units) d.units.set(id, units);
      if (probs) d.probs.set(id, probs);
      if (hist) d.hist.set(id, hist);
      if (gpa) d.gpa.set(id, gpa);
      if (tree) d.trees.set(id, expandTree(tree));
    }
    for (const m of json.majors) d.majors.set(m.id, m);
    const col = new Map(json.quarters.map((q, i) => [q, i]));
    d.inModel = (q) => col.has(q);
    d.probAt = (c, q) => { const p = d.probs.get(c); return p ? p[col.get(q)] : 0; };
    const any = new Set([...d.probs].filter(([, p]) => p.some((x) => x >= THRESHOLD)).map(([c]) => c));
    d.anyProb = (c) => any.has(c);
    return d;
  }

  // ---- prerequisites -----------------------------------------------------------------------------------------
  const hasCourse = (n) => (n.op ? n.args.some(hasCourse) : !!n.course);
  function satisfied(n, have, taking = EMPTY) {
    if (!n) return true;
    if (n.op === 'AND') return n.args.every((a) => satisfied(a, have, taking));
    if (n.op === 'OR') {
      const real = n.args.filter(hasCourse);
      return (real.length ? real : n.args).some((a) => satisfied(a, have, taking));
    }
    if (n.course) return have.has(n.course) || (!!n.concurrent && taking.has(n.course));
    return true;
  }
  const conditions = (n) => (!n ? [] : n.op ? n.args.flatMap(conditions) : n.other ? [n.other] : []);

  function offered(d, c, q, assumeNew = false) {
    if (assumeNew && d.newCourses.has(c)) return [true, 'new', 0.5];
    if (d.inModel(q)) { const p = d.probAt(c, q); return [p >= THRESHOLD, 'model', p]; }
    const h = d.hist.get(c), n = h ? h[+q[4] - 1] : 0;
    return [n >= 1, 'history', n / 3];
  }

  // ---- requirements ------------------------------------------------------------------------------------------
  const unitsOf = (d, c) => (d.units.has(c) ? d.units.get(c) : DEFAULT_UNITS);
  function checkRequirement(d, t, have) {
    if (t.type === 'unsupported') return [true, []];
    if (t.type === 'all_of') { const r = t.items.map((k) => checkRequirement(d, k, have)); return [r.every((x) => x[0]), r.flatMap((x) => x[1])]; }
    if (t.type === 'slots') { const miss = t.slots.filter((s) => !s.some((c) => have.has(c))); return [!miss.length, miss.map((s) => `one of ${s.join(', ')}`)]; }
    if (t.type === 'choose') {
      let got = 0;
      for (const c of t.pool) if (have.has(c)) got += t.unit === 'credits' ? unitsOf(d, c) : 1;
      return [got >= t.n, got >= t.n ? [] : [`${(t.name || '').trim()}: have ${got} of ${t.n} ${t.unit}`]];
    }
    const ok = t.options.filter((o) => checkRequirement(d, o, have)[0]).length;
    return [ok >= t.need, ok >= t.need ? [] : [`${(t.name || '').trim()}: ${ok} of ${t.need} options`]];
  }
  function namedCourses(t, out = new Set()) {
    if (t.type === 'all_of') t.items.forEach((k) => namedCourses(k, out));
    else if (t.type === 'slots') t.slots.forEach((s) => s.forEach((c) => out.add(c)));
    else if (t.type === 'choose') t.pool.forEach((c) => out.add(c));
    else if (t.type === 'any_of') t.options.forEach((o) => namedCourses(o, out));
    return out;
  }
  function fixedCourses(t) {
    if (t.type === 'all_of') return union(...t.items.map(fixedCourses));
    if (t.type === 'slots') return new Set(t.slots.filter((s) => s.length === 1).map((s) => s[0]));
    return new Set();
  }
  function compareRank(a, b) {
    for (let i = 0; i < a.length; i++) { const r = cmp(a[i], b[i]); if (r) return r; }
    return 0;
  }
  function compareLists(a, b) {
    for (let i = 0; i < Math.min(a.length, b.length); i++) { const r = cmp(a[i], b[i]); if (r) return r; }
    return a.length - b.length;
  }

  // ---- planner -----------------------------------------------------------------------------------------------
  class Planner {
    constructor(d, refsCache = new Map()) { this.d = d; this.refsCache = refsCache; this.banned = EMPTY; this.objective = 'fewest'; this.fixed = EMPTY; }

    expectedGpa(c) {
      const d = this.d, g = d.gpa.get(c);
      if (g) return g[0];
      const sub = c.slice(0, Math.max(0, c.lastIndexOf(' ')));
      return sub in d.gpaSubject ? d.gpaSubject[sub] : d.gpaGlobal;
    }
    setGpa(courses) {
      let num = 0, den = 0;
      for (const c of [...courses].sort(cmp)) { const g = this.expectedGpa(c); if (g != null) { const w = unitsOf(this.d, c); num += w * g; den += w; } }
      return den ? num / den : 0;
    }
    rank(k, c, s) { return this.objective === 'gpa' ? [-this.setGpa(union(s, [c])), k, c] : [k, c]; }
    offerable(c) { const h = this.d.hist.get(c); return (!!h && h.some((n) => n >= 1)) || this.d.anyProb(c); }
    usable(c) { return this.offerable(c) || this.d.newCourses.has(c); }

    /* [number of extra courses, the extra courses]: the cheapest way to become able to take c */
    prereqCost(c, have, stack = EMPTY) {
      const t = this.d.trees.get(c);
      return t ? this.treeCost(t, have, union(stack, [c])) : [0, EMPTY];
    }
    treeCost(n, have, stack) {
      if (n.other !== undefined) return [0, EMPTY];
      if (n.course) {
        const c = n.course;
        if (have.has(c)) return [0, EMPTY];
        if (!this.d.known.has(c) || stack.has(c) || !this.usable(c)) return [INF, EMPTY];
        const [k, s] = this.prereqCost(c, have, stack);
        return k < INF ? [k + 1, union(s, [c])] : [INF, EMPTY];
      }
      let args = n.args;
      if (n.op === 'OR') { const real = args.filter(hasCourse); if (real.length) args = real; }
      const parts = args.map((a) => this.treeCost(a, have, stack));
      if (n.op === 'AND') { const s = union(...parts.map((p) => p[1])); return [parts.some((p) => p[0] >= INF) ? INF : s.size, s]; }
      let best = parts[0];
      for (const p of parts.slice(1)) if (p[0] < best[0] || (p[0] === best[0] && compareLists([...p[1]].sort(cmp), [...best[1]].sort(cmp)) < 0)) best = p;
      return best;
    }

    /* courses to add so that requirement tree t is met */
    expand(t, have, notes) {
      const d = this.d;
      if (t.type === 'unsupported') { notes.push(`${t.group || ''}: ${(t.name || '').trim() || t.kind} (${t.reason})`); return new Set(); }
      if (t.type === 'all_of') { const out = new Set(); for (const k of t.items) for (const c of this.expand(k, union(have, out), notes)) out.add(c); return out; }
      if (t.type === 'slots') {
        const out = new Set();
        for (const slot of t.slots) {
          if (slot.some((c) => have.has(c) || out.has(c))) continue;
          const base = union(have, out, this.fixed);
          let opts = slot.map((c) => { const [k, s] = this.prereqCost(c, base); return [k < INF ? k + 1 : INF, c, union(s, [c])]; });
          const free = opts.filter((o) => !this.banned.has(o[1])); if (free.length) opts = free;
          const runs = opts.filter((o) => this.usable(o[1])); if (runs.length) opts = runs;
          const best = opts.map((o) => [this.rank(...o), o]).reduce((a, b) => (compareRank(b[0], a[0]) < 0 ? b : a))[1];
          if (best[0] < INF) best[2].forEach((c) => out.add(c)); else notes.push(`No schedulable option among ${slot.join(', ')}`);
        }
        return out;
      }
      if (t.type === 'choose') {
        const out = new Set(), size = (c) => (t.unit === 'credits' ? unitsOf(d, c) : 1), base = union(have, this.fixed);
        let got = 0;
        for (const c of t.pool) if (have.has(c)) got += size(c);
        const cand = [];
        for (const c of t.pool) {
          if (have.has(c) || !d.known.has(c) || this.banned.has(c)) continue;
          const [k, s] = this.prereqCost(c, base);
          if (k < INF) cand.push([this.rank(k, c, s), c, s]);
        }
        cand.sort((a, b) => compareRank(a[0], b[0]));
        for (const [, c, s] of cand) {
          if (got >= t.n) break;
          if (!this.offerable(c)) continue;
          s.forEach((x) => out.add(x)); out.add(c); got += size(c);
        }
        if (got < t.n) notes.push(`${(t.name || '').trim()}: the listed courses cannot supply ${t.n} ${t.unit}`);
        return out;
      }
      const done = t.options.filter((o) => checkRequirement(d, o, have)[0]);
      if (done.length >= t.need) return new Set();
      const scored = [];
      for (const o of t.options) {
        if (done.includes(o)) continue;
        const n2 = [], add = this.expand(o, have, n2);
        scored.push([add.size + 10 * n2.length, scored.length, add, n2]);
      }
      scored.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
      const out = new Set();
      for (const [, , add, n2] of scored.slice(0, Math.max(0, t.need - done.length))) { add.forEach((c) => out.add(c)); notes.push(...n2); }
      return out;
    }

    refs(c) {
      let r = this.refsCache.get(c);
      if (!r) {
        r = new Set();
        const walk = (n) => { if (n.op) n.args.forEach(walk); else if (n.course) r.add(n.course); };
        if (this.d.trees.get(c)) walk(this.d.trees.get(c));
        this.refsCache.set(c, r);
      }
      return r;
    }
    chain(c, needed, memo, stack = EMPTY) {
      if (memo.has(c)) return memo.get(c);
      let best = 0;
      for (const o of needed) if (!stack.has(o) && o !== c && this.refs(o).has(c)) best = Math.max(best, 1 + this.chain(o, needed, memo, union(stack, [c])));
      memo.set(c, best);
      return best;
    }

    generate(majorId, completed, {maxUnits = 18, start, horizon = 20, summer = false, objective = 'fewest'} = {}) {
      const o = {maxUnits, start, horizon, summer};
      this.banned = EMPTY; this.objective = 'fewest';
      if (objective === 'fewest') return this.build(majorId, completed, o);
      const banned = new Set();
      let plan;
      for (let i = 0; i < 8; i++) {
        this.banned = new Set(banned); this.objective = 'gpa';
        plan = this.build(majorId, completed, o);
        const fresh = plan.unplaced.filter((c) => !banned.has(c));
        if (!fresh.length) break;
        fresh.forEach((c) => banned.add(c));
      }
      this.banned = EMPTY; this.objective = 'fewest';
      if (!plan.unplaced.length && validate(this.d, plan, completed).valid) return plan;
      plan = this.build(majorId, completed, o);
      plan.note = 'The highest-GPA option could not produce a complete plan here, so this is the plan with the fewest extra courses.';
      return plan;
    }

    build(majorId, completed, {maxUnits, start, horizon, summer}) {
      const d = this.d, m = d.majors.get(majorId), notes = [], objective = this.objective;
      this.fixed = new Set([...fixedCourses(m.tree)].filter((c) => !completed.has(c)));
      const needed = this.expand(m.tree, completed, notes);
      this.fixed = EMPTY;
      const todo = [...needed].sort(cmp);
      while (todo.length) {
        const extra = this.prereqCost(todo.pop(), union(completed, needed))[1];
        const fresh = [...extra].filter((x) => !needed.has(x)).sort(cmp);
        fresh.forEach((x) => needed.add(x));
        todo.push(...fresh);
      }
      completed.forEach((c) => needed.delete(c));
      const order = [...needed].sort(cmp), depth = new Map(order.map((c) => [c, this.chain(c, order, new Map())]));
      const have = new Set(completed), unplaced = new Set(order), quarters = [];
      let qi = quarterIndex(start);
      for (let i = 0; i < horizon && (unplaced.size || i === 0); i++, qi++) {
        const q = indexToCode(qi);
        if (q[4] === '3' && !summer) continue;
        const taking = new Set(), rows = [];
        let units = 0;
        for (;;) {
          let pick = null;
          for (const c of order) {
            if (!unplaced.has(c) || taking.has(c)) continue;
            if (pick && depth.get(c) <= depth.get(pick[0])) continue;
            const [ok, src, p] = offered(d, c, q, true);
            if (ok && satisfied(d.trees.get(c), have, taking) && units + unitsOf(d, c) <= maxUnits) pick = [c, src, p];
          }
          if (!pick) break;
          const [c, source, prob] = pick, g = d.gpa.get(c);
          taking.add(c); units += unitsOf(d, c);
          rows.push({id: c, units: unitsOf(d, c), unitsAssumed: !d.units.has(c), source, prob, gpa: this.expectedGpa(c), range: g ? [g[1], g[2]] : null});
        }
        if (rows.length) quarters.push({quarter: q, units, courses: rows, gpa: this.setGpa(taking)});
        taking.forEach((c) => { have.add(c); unplaced.delete(c); });
      }
      const all = quarters.flatMap((x) => x.courses.map((c) => c.id));
      return {majorId, start, maxUnits, objective, quarters, unplaced: [...unplaced].sort(cmp), skipped: [...new Set(notes)].sort(cmp), gpa: all.length ? this.setGpa(all) : null};
    }
  }

  /* re-checks a plan from the catalog data: prerequisite order, unit cap, repeats and requirement coverage */
  function validate(d, plan, completed) {
    const errors = [], have = new Set(completed), seen = new Set();
    for (const q of plan.quarters) {
      const ids = q.courses.map((c) => c.id), now = new Set(ids);
      if (ids.reduce((s, c) => s + unitsOf(d, c), 0) > plan.maxUnits + 1e-9) errors.push(`${q.quarter}: unit cap exceeded`);
      for (const c of ids) {
        if (seen.has(c)) errors.push(`${q.quarter}: ${c} repeated`);
        if (!satisfied(d.trees.get(c), have, now)) errors.push(`${q.quarter}: prerequisites of ${c} not satisfied`);
        seen.add(c);
      }
      ids.forEach((c) => have.add(c));
    }
    errors.push(...checkRequirement(d, d.majors.get(plan.majorId).tree, have)[1].map((m) => `Requirement not covered: ${m}`));
    if (plan.unplaced.length) errors.push(`Could not be scheduled: ${plan.unplaced.join(', ')}`);
    return {valid: !errors.length, errors};
  }

  function eligible(d, completed, quarter, {majorId = null, subject = ''} = {}) {
    const pool = majorId ? namedCourses(d.majors.get(majorId).tree) : d.catalog, out = [];
    for (const c of pool) {
      if (!d.catalog.has(c) || completed.has(c) || (subject && c.slice(0, c.lastIndexOf(' ')) !== subject)) continue;
      const [ok, source, prob] = offered(d, c, quarter);
      if (ok && satisfied(d.trees.get(c), completed)) out.push({id: c, source, prob, conditions: conditions(d.trees.get(c))});
    }
    return out.sort((a, b) => cmp(a.id, b.id));
  }

  // ---- schedule risk -----------------------------------------------------------------------------------------
  function rng(seed) {
    let a = seed >>> 0;
    return () => { a = (a + 0x6D2B79F5) | 0; let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
  }
  function interpolate(x, xs, ys) {
    if (x <= xs[0]) return ys[0];
    if (x >= xs[xs.length - 1]) return ys[ys.length - 1];
    let i = 1; while (xs[i] < x) i++;
    return ys[i - 1] + ((ys[i] - ys[i - 1]) * (x - xs[i - 1])) / (xs[i] - xs[i - 1]);
  }
  const regular = (i) => Math.floor(i / 4) * 3 + [0, 1, 1.5, 2][i % 4];
  const lastQuarter = (plan) => (plan.quarters.length ? quarterIndex(plan.quarters[plan.quarters.length - 1].quarter) : null);

  function simulate(d, majorId, completed, {start, maxUnits = 18, summer = false, samples = 300, seed = 0, onProgress = null} = {}) {
    const planner = new Planner(d), plan = planner.generate(majorId, completed, {start, maxUnits, summer});
    const last = lastQuarter(plan);
    if (last === null || !validate(d, plan, completed).valid) return {feasible: false};
    const s0 = quarterIndex(start), end = s0 + WINDOW, cols = [];
    for (let t = s0; t <= end; t++) if (summer || t % 4 !== 2) cols.push(t);
    const col = new Map(cols.map((t, j) => [t, j])), nQ = cols.length;
    const cells = plan.quarters.flatMap((q) => q.courses.map((c) => [c.id, quarterIndex(q.quarter)]));
    const forced = new Set(cells.map((c) => c[0]).filter((c) => d.newCourses.has(c)));
    const rel = new Set(cells.map((c) => c[0])), todo = [...namedCourses(d.majors.get(majorId).tree)].filter((c) => d.known.has(c));
    const seen = new Set();
    while (todo.length) { const c = todo.pop(); if (seen.has(c)) continue; seen.add(c); rel.add(c); for (const x of planner.refs(c)) if (d.known.has(x) && !seen.has(x)) todo.push(x); }
    const placed = new Set(cells.map((c) => c[0])), courses = [], P = [];
    for (const c of [...rel].sort(cmp)) {
      const h = d.hist.get(c);
      const row = cols.map((t) => {
        if (forced.has(c)) return 1;
        const code = indexToCode(t);
        return d.inModel(code) ? (d.probs.has(c) ? interpolate(d.probAt(c, code), d.recal.x, d.recal.y) : 0) : (h ? h[t % 4] / 3 : 0);
      });
      if (placed.has(c) || row.some((p) => p > 0)) { courses.push(c); P.push(row); }
    }
    const rowOf = new Map(courses.map((c, i) => [c, i])), random = rng(seed + 1);

    const follow = (R) => {
      const have = new Set(completed);
      for (const q of plan.quarters) {
        const t = quarterIndex(q.quarter), j0 = col.get(t), ids = q.courses.map((c) => c.id);
        const missing = ids.filter((c) => !R[rowOf.get(c) * nQ + j0]);
        if (missing.length) {
          const any = new Set();
          courses.forEach((c, i) => { for (let j = j0; j < nQ; j++) if (R[i * nQ + j]) { any.add(c); break; } });
          const d2 = {...d, newCourses: EMPTY, hist: new Map(), inModel: () => true, anyProb: (c) => any.has(c),
            probAt: (c, code) => { const i = rowOf.get(c), j = col.get(quarterIndex(code)); return i === undefined || j === undefined ? 0 : R[i * nQ + j]; }};
          const p2 = new Planner(d2, planner.refsCache).generate(majorId, have, {start: q.quarter, maxUnits, summer, horizon: end - t + 1});
          const ok = validate(d2, p2, have).valid, l2 = lastQuarter(p2);
          return {finish: ok ? (l2 === null ? t : l2) : null, quarter: q.quarter, missing};
        }
        ids.forEach((c) => have.add(c));
      }
      return {finish: last, quarter: null, missing: []};
    };
    const delayOf = (r) => (r.finish === null ? regular(end) - regular(last) + 1 : Math.max(0, regular(r.finish) - regular(last)));

    let onTime = 0, total = 0;
    const fragile = new Map();
    for (let s = 0; s < samples; s++) {
      const R = new Uint8Array(courses.length * nQ);
      for (let i = 0; i < courses.length; i++) for (let j = 0; j < nQ; j++) R[i * nQ + j] = random() < P[i][j] ? 1 : 0;
      const r = follow(R), delay = delayOf(r);
      if (delay <= 0) onTime++;
      total += delay;
      if (delay > 0) {
        for (const c of r.missing) {
          const k = rowOf.get(c) * nQ + col.get(quarterIndex(r.quarter));
          R[k] = 1;
          const r2 = follow(R);
          if (r2.finish !== null && delayOf(r2) <= 0) { const key = `${c}|${r.quarter}`; fragile.set(key, (fragile.get(key) || 0) + 1); }
          R[k] = 0;
        }
      }
      if (onProgress && s % 10 === 9) onProgress((s + 1) / samples);
    }
    const lastCode = indexToCode(last);
    return {feasible: true, samples, onTime: onTime / samples, expectedDelay: total / samples, lastQuarter: lastCode,
      inWindow: lastCode <= d.quarters[d.quarters.length - 1],
      fragile: [...fragile].map(([k, v]) => { const [id, quarter] = k.split('|'); return {id, quarter, share: v / samples}; }).sort((a, b) => b.share - a.share).slice(0, 8)};
  }

  const Engine = {load, Planner, validate, eligible, simulate, satisfied, conditions, offered, checkRequirement, namedCourses, unitsOf, quarterIndex, indexToCode, round, rng, interpolate};
  if (typeof module !== 'undefined' && module.exports) module.exports = Engine; else root.Engine = Engine;
})(typeof self !== 'undefined' ? self : this);
