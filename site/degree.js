'use strict';
/* Full-degree planner: one or more majors, general education, unit and residence rules, electives and a target graduation quarter.
   Built on the prerequisite and offering functions in engine.js. Requirement data: data/degrees.json, documented in
   unitree/etl/degrees.py. No DOM access; used by app.js, worker.js and the tests. */
(function (root) {
  const E = typeof module !== 'undefined' && module.exports ? require('./engine.js') : root.Engine;
  const INF = 1e6, SLOT = 4, SHARE_LIMIT = 8, HORIZON = 28;
  const cmp = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

  // ---- UCSB rules ---------------------------------------------------------------------------------------------
  const L_S = {A1: 1, A2: 1, B: 1, WRT: 6, QNT: 1, NWC: 1, ETH: 1, AMH: 1};
  const GE = {
    LS: {BA: {...L_S, C: 3, D: 3, E: 3, F: 2, G: 2, EUR: 1}, BS: {...L_S, C: 3, D: 2, E: 2, F: 1, G: 1},
      BFA: {...L_S, C: 2, D: 2, E: 2, G: 1}, BM: {...L_S, C: 2, D: 2, E: 2, G: 1}},
    ENGR: {BS: {A1: 1, A2: 1, D: 2, E: 2, F: 1, G: 1, WRT: 4, ETH: 1, EUR_NWC: 1, AMH: 1}},
  };
  const AREAS = ['A1', 'A2', 'B', 'C', 'D', 'E', 'F', 'G'], SPECIAL = ['WRT', 'QNT', 'NWC', 'EUR', 'EUR_NWC', 'ETH', 'AMH'];
  const RULES = {units: 180, unitsWithLanguage: 184, upper: 60, residence: {upper: 27, major: 20, last: [35, 45]}, shared: SHARE_LIMIT, most: 200};

  const base = (key) => key.split('#')[0];
  const numberOf = (id) => parseInt((id.slice(id.lastIndexOf(' ') + 1).match(/\d+/) || ['0'])[0], 10);
  const subjectOf = (id) => id.slice(0, id.lastIndexOf(' '));
  const isUpper = (id) => { const n = numberOf(id); return n >= 100 && n < 200; };
  const countsForDegree = (id) => numberOf(id) < 200;
  const isSolo = (id) => /^(9[89]|19[0-9])/.test(id.slice(id.lastIndexOf(' ') + 1));                  // independent study, internships, honors theses
  const isHonors = (id) => /\dH$|\d[A-Z]H$/.test(id);

  // ---- data ---------------------------------------------------------------------------------------------------
  function load(d, json) {
    const lists = json.lists, info = new Map(Object.entries(json.courses));
    const fix = (n) => {
      const o = {...n};
      if (typeof o.pool === 'string') o.pool = lists[o.pool];
      if (o.items) o.items = o.items.map(fix);
      if (o.options) o.options = o.options.map(fix);
      return o;
    };
    const majors = new Map();
    for (const m of json.majors) majors.set(m.id, {...m, sections: m.sections.map((s) => ({...s, items: s.items.map(fix)}))});
    const ge = [...info].filter(([c, i]) => (i.g || i.s) && !i.d && !i.t && d.catalog.has(c)).map(([c]) => c);
    const live = (c) => d.catalog.has(c) && !(info.get(c) || {}).d, trees = new Map(), units = new Map(d.units);
    for (const [c, t] of d.trees) trees.set(c, usableTree(t, live));
    for (const [c, i] of info) if (i.v) units.set(c, Math.min(SLOT, i.v[1]));                           // variable units: 4, or the most the course allows
    return {d: {...d, trees, units}, info, majors, ge, live, term: json.term};
  }
  /* Prerequisite trees as a planner can act on them: courses that no longer exist become notes, and students are assumed to have met
     the Entry Level Writing requirement, which is due before or soon after they arrive. */
  function usableTree(n, live) {
    if (n.course) return live(n.course) ? n : {other: `${n.course} (no longer offered)`, was: n.course};
    if (!n.op) return n;
    if (n.op === 'OR' && n.args.some((a) => a.other && /satisfaction of the entry level writing/i.test(a.other))) return {other: 'Entry Level Writing requirement'};
    const args = n.args.map((a) => usableTree(a, live));
    return {op: n.op, args};
  }

  /* Will course c run in quarter q? The offering model first, then a pattern of the last three years, then a labelled assumption
     for courses that a degree needs but the grade records do not show (pass/no pass, small or new courses). */
  const strong = (D, c) => { if (D.real && D.real.knows(c)) return D.real.ever(c); const d = D.d, h = d.hist.get(c); const p = d.probs.get(c); return d.newCourses.has(c) || (!!h && h.some((n) => n >= 2)) || (!!p && p.filter((x) => x >= 0.5).length > 1); };
  function runs(D, c, q) {
    if (D.real && D.real.knows(c)) return D.real.runs(c, q);
    const d = D.d, k = +q[4] - 1, h = d.hist.get(c), t = tags(D, c);
    if (d.inModel(q) && d.probAt(c, q) >= 0.5) return [true, 'model', d.probAt(c, q)];
    if (h && h[k] >= 2) return [true, 'history', h[k] / 3];
    if (E.quarterIndex(q) >= E.quarterIndex(d.quarters[0]) + 8 && d.quarters.some((m) => +m[4] === k + 1 && d.probAt(c, m) >= 0.5)) return [true, 'history', null];   // far ahead: same season as a predicted run
    if (strong(D, c) && !d.newCourses.has(c)) return [false, '', d.inModel(q) ? d.probAt(c, q) : 0];
    const usual = t.q && t.q.length ? t.q : [1, 2, 4];
    return [usual.includes(k + 1), 'assumed', null];
  }
  /* c gives no credit once y is done, so c has to come first (unless the rule is mutual, or c needs y) */
  const needsHeadStart = (D, c, y) => (tags(D, c).x || []).includes(y) && !(tags(D, y).x || []).includes(c);
  const summerOnly = (D, c) => [1, 2, 4].every((k) => !runs(D, c, `${2028}${k}`)[0] && !D.d.quarters.some((q) => +q[4] === k && runs(D, c, q)[0]));
  const tags = (D, c) => D.info.get(c) || {};

  function geRules(D, majorIds, met = {}) {
    const need = {};
    for (const id of majorIds) {
      const m = D.majors.get(id), r = (GE[m.college] || GE.LS)[m.degree] || GE.LS.BA;
      for (const [k, v] of Object.entries(r)) need[k] = Math.max(need[k] || 0, v);
    }
    if (need.EUR && need.NWC) delete need.EUR_NWC;
    for (const [k, v] of Object.entries(met)) if (need[k]) need[k] = Math.max(0, need[k] - v);
    return need;
  }

  /* Which course counts for which GE area. A course fills one general area and any number of special areas. */
  function countGE(D, need, ids) {
    const got = {};
    for (const k of Object.keys(need)) got[k] = [];
    const multi = [];
    for (const c of ids) {
      const t = tags(D, c), areas = (t.g || []).filter((a) => need[a] !== undefined);
      if (areas.length === 1) got[areas[0]].push(c); else if (areas.length) multi.push([c, areas]);
      for (const s of t.s || []) { if (got[s]) got[s].push(c); if (got.EUR_NWC && (s === 'EUR' || s === 'NWC')) got.EUR_NWC.push(c); }
    }
    for (const [c, areas] of multi) got[areas.reduce((a, b) => (need[b] - got[b].length > need[a] - got[a].length ? b : a))].push(c);
    return got;
  }

  // ---- choosing courses ----------------------------------------------------------------------------------------
  class Chooser extends E.Planner {
    constructor(D, p, avoid) {
      super(D.d);
      this.D = D; this.p = p; this.avoid = avoid;
      this.codes = new Set(p.majors.map((id) => D.majors.get(id).code));
      this.rejected = new Set(p.rejected);
      this.have = new Set(p.taken);                       // everything taken or chosen, for prerequisites
      this.picks = new Map();                             // key -> {id, for: [reasons]}
      this.slots = [];                                    // placeholders: advisor-chosen courses, substitutes, electives
      this.use = p.majors.map(() => new Map());           // per major: key -> leaf path
      this.cert = p.majors.map(() => new Map());          // per major: leaf path -> keys that meet it
      this.upperUse = p.majors.map(() => new Set());      // per major: courses counted in the upper-division major
      this.forced = new Set();
      this.todo = p.majors.map(() => []);                 // milestones that are not courses
      this.problems = [];
      this.need = geRules(D, p.majors, p.met);
      this.coming = new Set();                            // courses the sheets require outright, whether or not they are added yet
      for (const id of p.majors) for (const s of D.majors.get(id).sections) fixedCourses(s.items).forEach((c) => { if (this.live(c)) this.coming.add(c); });
      this.loose = false;
    }
    reach() { if (this.reachSize !== this.have.size) { this.reachSize = this.have.size; this.reachSet = new Set([...this.have, ...this.coming]); } return this.reachSet; }
    snapshot() {
      return {have: new Set(this.have), picks: new Map([...this.picks].map(([k, v]) => [k, {...v, for: [...v.for]}])), slots: [...this.slots], use: this.use.map((m) => new Map(m)),
        cert: this.cert.map((m) => new Map(m)), upperUse: this.upperUse.map((s) => new Set(s)), todo: this.todo.map((t) => [...t]), problems: [...this.problems], forced: new Set(this.forced)};
    }
    restore(s) { Object.assign(this, s); }

    live(c) { return this.D.live(c); }
    usable(c) { return this.live(c) && (this.force || !this.rejected.has(c)) && !this.avoid.has(c) && (this.loose || strong(this.D, c)); }
    open(c) { const t = tags(this.D, c); return !(t.only && !t.only.some((m) => this.codes.has(m))) && !(t.no && t.no.some((m) => this.codes.has(m))); }
    conflicts(c) { return (tags(this.D, c).x || []).some((x) => this.have.has(x)); }
    availability(c) {
      const d = this.D.d;
      if (d.newCourses.has(c)) return 0.3;
      if (!strong(this.D, c)) return -1;
      if (!this.avail) this.avail = new Map();
      if (!this.avail.has(c)) {
        const p = d.probs.get(c), h = d.hist.get(c), ok = (k) => this.p.summer || k !== 3;
        this.avail.set(c, Math.max(0, ...(p ? p.filter((_, i) => ok(+d.quarters[i][4])) : []), ...(h ? h.filter((_, i) => ok(i + 1)).map((n) => n / 4) : [])));
      }
      return this.avail.get(c);
    }

    sharedUnits(i, j) { let u = 0; for (const c of this.upperUse[i]) if (this.upperUse[j].has(c)) u += E.unitsOf(this.D.d, base(c)); return u; }
    canShare(mi, key, upper) {
      if (!upper) return true;
      const u = E.unitsOf(this.D.d, base(key));
      return this.upperUse.every((s, j) => j === mi || !s.has(key) || this.sharedUnits(mi, j) + u <= SHARE_LIMIT);
    }

    add(id, why, key = id) {
      const p = this.picks.get(key);
      if (p) { if (why && !p.for.some((w) => w.text === why.text && w.major === why.major)) p.for.push(why); return; }
      if (key === id && this.have.has(id)) return;
      const loose = this.loose;
      let [k, extra] = this.prereqCost(id, this.reach());
      if (k >= INF) { this.loose = true; [k, extra] = this.prereqCost(id, this.reach()); }
      if (k >= INF) { this.force = true; [k, extra] = this.prereqCost(id, this.reach()); this.force = false; }          // a rejected course with no substitute stays
      this.loose = loose;
      for (const x of extra) if (this.rejected.has(x)) this.forced.add(x);
      for (const x of extra) if (!this.have.has(x)) { this.picks.set(x, {id: x, for: [{text: `Prerequisite for ${id}`, pre: id}]}); this.have.add(x); }
      this.picks.set(key, {id, for: why ? [why] : []});
      this.have.add(id);
    }

    geGain(c) {
      const t = tags(this.D, c);
      if (!t.g && !t.s) return 0;
      if (this.have.size !== this.geSize) { this.geSize = this.have.size; const got = countGE(this.D, this.need, this.have); this.gap = {}; for (const k in this.need) this.gap[k] = this.need[k] - got[k].length; }
      let v = (t.g || []).some((a) => this.gap[a] > 0) ? 10 : 0;
      for (const s of t.s || []) v += this.gap[s] > 0 || ((s === 'EUR' || s === 'NWC') && this.gap.EUR_NWC > 0) ? (s === 'WRT' ? 4 : 7) : 0;
      return v;
    }
    /* lower is better; INF when the course cannot be used */
    score(c, {own = true} = {}) {
      if (!this.usable(c)) return INF;
      const [k] = this.prereqCost(c, this.reach());
      if (k >= INF) return INF;
      const g = this.expectedGpa(c);
      let s = 10 * (1 + k) - 0.8 * this.geGain(c) + 6 * (1 - this.availability(c));
      if (!own && !this.open(c)) return INF;
      if (this.conflicts(c)) return INF;
      if (isSolo(c)) s += 12;
      if (isHonors(c)) s += 8;
      if (tags(this.D, c).t) s += 3;
      if (this.p.objective === 'gpa' && g) s -= 15 * (g - 3);
      if (!this.p.summer && !this.loose && this.availability(c) < 0.2) s += 25;                           // runs in summer only
      s += this.forced.has(c) ? -4 : 0;
      return s - Math.min(2, Math.log10(1 + (tags(this.D, c).n || 0)));
    }

    /* One leaf of the requirement tree: use what the student has, then pick the best new courses */
    leaf(mi, n, path, ctx) {
      const d = this.D.d, use = this.use[mi], got = [], upper = ctx.upper, name = n.name || ctx.name;
      const why = {major: mi, text: name || (upper ? 'Upper-division major' : 'Preparation for the major'), upper};
      const size = (c) => (n.t === 'n' || n.t === 'req' ? 1 : E.unitsOf(d, c));
      let sum = 0;
      const free = (key) => n.overlay || ctx.overlay || !use.has(`${ctx.scope}|${key}`);
      const take = (key) => {
        if (!(n.overlay || ctx.overlay)) use.set(`${ctx.scope}|${key}`, path);
        if (upper && isUpper(base(key)) && !ctx.overlay) this.upperUse[mi].add(key);
        got.push(key); sum += size(base(key));
        const p = this.picks.get(key); if (p) this.add(p.id, why, key);
      };
      if (n.t === 'req') {
        for (const slot of n.slots) {
          const own = slot.filter((c) => this.have.has(c) && free(c) && this.canShare(mi, c, upper));
          if (own.length) { take(own[0]); continue; }
          const again = slot.length === 1 && this.have.has(slot[0]) && got.includes(slot[0]);          // the same course listed twice: take it twice
          if (again) { const key = this.repeat(slot[0]); this.add(slot[0], why, key); take(key); continue; }
          if (slot.every((c) => !this.live(c) || (this.have.has(c) && !free(c)))&& slot.some((c) => this.live(c))) { this.slot('ask', SLOT, `A second course in ${why.text}`, {upper, major: mi}); got.push(`=${slot[0]}`); continue; }
          const blocked = slot.filter((c) => this.have.has(c) && free(c));                              // only the sharing limit stands in the way
          const rate = () => slot.filter((c) => !this.have.has(c)).map((c) => [this.score(c), c]).filter((o) => o[0] < INF).sort((a, b) => a[0] - b[0] || cmp(a[1], b[1]));
          let opts = rate();
          if (!opts.length) { this.loose = true; opts = rate(); this.loose = false; }
          if (!opts.length && blocked.length) { this.slot('sub', E.unitsOf(d, blocked[0]), `Replacement for ${blocked[0]}`, {upper: true, major: mi}); got.push(`=${blocked[0]}`); continue; }
          if (!opts.length) opts = slot.filter((c) => this.live(c)).map((c) => [INF, c]);               // rejected or rarely taught, but the sheet names nothing else
          if (!opts.length) { this.slot('ask', SLOT, `Ask about ${slot.join(' or ')} (not taught now)`, {upper, major: mi}); got.push(`=${slot[0]}`); continue; }
          const c = opts[0][1];
          if (slot.filter((x) => this.live(x)).length === 1 || opts[0][0] >= INF) this.forced.add(c);
          this.add(c, why); take(c);
        }
        this.cert[mi].set(path, got);
        return;
      }
      const goal = n.t === 'fill' ? Math.max(0, (ctx.total || 0) - ctx.units()) : n.n;
      const short = () => sum < goal - 1e-9 || got.length < (n.min || 0);
      const mine = n.pool.filter((c) => this.have.has(c) && free(c));
      mine.sort((a, b) => (this.p.taken.has(b) - this.p.taken.has(a)) || cmp(a, b));
      for (const c of mine) if (short() && this.canShare(mi, c, upper)) take(c);
      for (const loose of [false, true]) {
        if (!short()) break;
        this.loose = loose;
        const home = mode(n.pool.map(subjectOf)), away = (c) => (subjectOf(c) === home ? 0 : 4);                // prefer the list's main department
        let cand = n.pool.filter((c) => !this.have.has(c)).map((c) => [this.score(c) + away(c), c]).filter((o) => o[0] < INF).sort((a, b) => a[0] - b[0] || cmp(a[1], b[1]));
        while (short() && cand.length) {
          const head = cand.slice(0, 12).map(([, c]) => [this.have.has(c) ? -100 : this.score(c) + away(c), c]).filter((o) => o[0] < INF).sort((a, b) => a[0] - b[0] || cmp(a[1], b[1]));
          if (!head.length) { cand = cand.slice(12); continue; }
          const c = head[0][1];
          cand = cand.filter((o) => o[1] !== c);
          if (this.have.has(c) && (!free(c) || !this.canShare(mi, c, upper))) continue;
          this.add(c, why); take(c);
        }
        this.loose = false;
      }
      if (short() && n.t === 'n') {                                                                     // ensembles, lessons: the same course in several quarters
        const pool = n.pool.filter((c) => this.live(c) && !this.rejected.has(c) && !this.avoid.has(c)).slice(0, 6);
        for (let i = 0; short() && pool.length && n.pool.length < 12; i++) { const c = pool[i % pool.length], key = this.have.has(c) ? this.repeat(c) : c; this.add(c, why, key); take(key); }
      }
      if (short()) {
        const units = (n.t === 'n' ? (goal - sum) * SLOT : goal - sum);
        this.slot('ask', Math.max(units, 1), `${name || 'Elective'}: choose with an advisor`, {upper, major: mi}); got.push('=');
      }
      this.cert[mi].set(path, got);
    }
    repeat(id) { let i = 2; while (this.picks.has(`${id}#${i}`)) i++; return `${id}#${i}`; }
    slot(kind, units, name, {upper = false, major = null} = {}) {
      const n = units < SLOT ? 1 : Math.floor(units / SLOT + 0.25), extra = units - n * SLOT;                  // 9 units: 5 + 4, 11 units: 4 + 4 + 3
      for (let i = 0; i < n; i++) this.slots.push({kind, units: SLOT + Math.max(-SLOT, (Math.abs(extra) <= 1 ? (i ? 0 : extra) : Math.round((extra * (i + 1)) / n) - Math.round((extra * i) / n))), name, upper, major, section: this.section});
    }

    cost() { let u = 0; for (const p of this.picks.values()) u += E.unitsOf(this.D.d, p.id); for (const s of this.slots) u += s.units * (s.kind === 'ask' ? 2.5 : 1.2); return u; }
    node(mi, n, path, ctx) {
      if (n.t === 'do') { this.todo[mi].push(n.name); return; }
      if (n.t === 'ask') { if (n.units) this.slot('ask', n.units, n.name, {upper: n.ud !== false && ctx.upper, major: mi}); else this.todo[mi].push(n.name); this.cert[mi].set(path, ['=']); return; }
      if (n.t === 'all') { for (const [i, k] of this.ordered(n.items)) this.node(mi, k, `${path}.${i}`, {...ctx, name: k.name || n.name || ctx.name, overlay: ctx.overlay || n.overlay}); return; }
      if (n.t === 'any') {
        const left = n.options.map((o, i) => [i, o]), chosen = [];
        for (let k = 0; k < n.need && left.length; k++) {
          let best = null;
          const before = this.snapshot();
          left.forEach(([i, o], at) => {
            this.restore(structuredCopy(before));
            this.node(mi, o, `${path}.${i}`, {...ctx, name: o.name || n.name || ctx.name, overlay: ctx.overlay || n.overlay});
            const c = this.cost() - 3 * this.progress(mi, `${path}.${i}`);
            if (!best || c < best.cost - 1e-9) best = {cost: c, at, after: this.snapshot(), i};
          });
          this.restore(best.after); left.splice(best.at, 1); chosen.push(best.i);
        }
        this.cert[mi].set(path, chosen);
        return;
      }
      this.leaf(mi, n, path, ctx);
    }
    progress(mi, path) { let k = 0; for (const [p, keys] of this.cert[mi]) if (p === path || p.startsWith(`${path}.`)) for (const c of keys) if (this.p.taken.has(c)) k++; return k; }

    /* most constrained first, so flexible lists do not use up the courses that fixed ones need */
    ordered(items) {
      const rank = (n) => {
        if (n.overlay) return 1e8;
        if (n.t === 'fill') return 1e7;
        if (n.t === 'req') return n.slots.every((s) => s.length === 1) ? 0 : 1;
        if (n.t === 'n' || n.t === 'u') return 10 + n.pool.length;
        if (n.t === 'any') return 5 + Math.min(...n.options.map(rank));
        if (n.t === 'all') return Math.max(2, ...n.items.map(rank).filter((x) => x < 1e7));
        return 0;
      };
      return items.map((n, i) => [i, n, rank(n)]).sort((a, b) => a[2] - b[2] || a[0] - b[0]);
    }

    run() {
      const {D, p} = this, d = D.d;
      for (const c of p.wanted) if (!this.have.has(c) && this.live(c)) this.add(c, {text: 'You added this', wanted: true});
      const work = [];
      p.majors.forEach((id, mi) => D.majors.get(id).sections.forEach((s, si) => {
        const units = () => { let u = 0; for (const [k] of this.use[mi]) { const [scope, key] = k.split('|'); if (scope === `s${si}`) u += E.unitsOf(d, base(key)); } for (const x of this.slots) if (x.major === mi && x.upper && x.section === si) u += x.units; return u; };
        const ctx = {upper: s.kind === 'ud', scope: `s${si}`, total: s.total, units, name: s.name};
        for (const [i, n, r] of this.ordered(s.items)) work.push({mi, si, n, path: `${si}.${i}`, ctx, rank: r + (s.kind === 'ud' ? 0.5 : 0)});
        if (s.total && !s.items.some((n) => hasFill(n))) work.push({mi, si, n: {t: 'fill', pool: upperPool(s), name: 'More upper-division units'}, path: `${si}.fill`, ctx, rank: 2e7});
      }));
      // fixed courses of every major first, so the 8 shared units go to courses that both majors require
      const fixed = (w) => w.n.t === 'req' && w.rank < 1;
      work.sort((a, b) => (fixed(b) - fixed(a)) || a.mi - b.mi || a.rank - b.rank || a.si - b.si);
      for (const w of work) {
        this.section = w.si;
        this.node(w.mi, w.n, w.path, w.ctx);
      }
      this.prune();
      this.generalEducation();
      this.electives();
      return this;
    }

    /* drop prerequisites that later choices made unnecessary */
    prune() {
      for (let again = true; again;) {
        again = false;
        for (const [key, x] of this.picks) {
          if (!x.for.every((w) => w.pre) || this.use.some((m) => [...m.keys()].some((k) => k.endsWith(`|${key}`)))) continue;
          const rest = new Set(this.have); rest.delete(x.id);
          if ([...this.picks.values()].every((y) => y === x || E.satisfied(this.D.d.trees.get(y.id), rest, rest))) { this.picks.delete(key); this.have.delete(x.id); again = true; }
        }
      }
      this.reachSize = -1;
    }

    generalEducation() {
      const {D} = this, per = new Map();
      for (let i = 0; i < 40; i++) {
        this.geSize = -1; this.geGain(D.ge[0]);
        if (!Object.values(this.gap).some((g) => g > 0)) break;
        let best = null;
        for (const c of D.ge) {
          const gain = this.have.has(c) ? 0 : this.geGain(c);
          if (!gain || isSolo(c) || isHonors(c) || !this.open(c) || this.availability(c) < 0.5) continue;
          const bound = 10 - 1.3 * gain - 8;                                                          // cheapest score it could reach
          if (best && bound > best[0]) continue;
          const s = this.score(c, {own: false});
          if (s >= INF) continue;
          const v = s - 0.5 * gain + 2.5 * (per.get(subjectOf(c)) || 0) + (isUpper(c) ? 2 : 0) - 2 * Math.log10(1 + (tags(D, c).n || 0));
          if (!best || v < best[0] || (v === best[0] && c < best[1])) best = [v, c];
        }
        if (!best) {
          for (const [k, g] of Object.entries(this.gap)) if (g > 0) this.slot('ge', g * SLOT, `General education: ${k}`, {});
          break;
        }
        this.add(best[1], {text: 'General education', ge: true});
        per.set(subjectOf(best[1]), (per.get(subjectOf(best[1])) || 0) + 1);
      }
    }

    totals() {
      const d = this.D.d;
      let units = this.p.otherUnits, upper = 0;
      const count = (id) => { if (!countsForDegree(id)) return; const u = E.unitsOf(d, id); units += u; if (isUpper(id)) upper += u; };
      this.p.taken.forEach(count);
      for (const p of this.picks.values()) count(p.id);
      for (const s of this.slots) { units += s.units; if (s.upper) upper += s.units; }
      return {units, upper};
    }
    goal() {
      const majors = this.p.majors.map((m) => this.D.majors.get(m)), language = this.need.B > 0;
      return Math.max(language && majors.some((m) => m.college === 'LS') ? RULES.unitsWithLanguage : RULES.units, ...majors.map((m) => m.units || 0));
    }
    electives() {
      let t = this.totals();
      if (t.upper < RULES.upper) this.slot('elective', RULES.upper - t.upper, 'Upper-division elective', {upper: true});
      t = this.totals();
      if (t.units < this.goal()) this.slot('elective', this.goal() - t.units, 'Free elective');
    }
  }
  const structuredCopy = (s) => ({have: new Set(s.have), picks: new Map([...s.picks].map(([k, v]) => [k, {...v, for: [...v.for]}])), slots: [...s.slots], use: s.use.map((m) => new Map(m)), cert: s.cert.map((m) => new Map(m)),
    upperUse: s.upperUse.map((x) => new Set(x)), todo: s.todo.map((t) => [...t]), problems: [...s.problems], forced: new Set(s.forced)});
  function fixedCourses(items, out = new Set()) {
    for (const n of items) { if (n.t === 'req') n.slots.forEach((s) => { if (s.length === 1) out.add(s[0]); }); else if (n.t === 'all') fixedCourses(n.items, out); }
    return out;
  }
  function mode(xs) { const k = new Map(); let best = xs[0]; for (const x of xs) { k.set(x, (k.get(x) || 0) + 1); if (k.get(x) > k.get(best)) best = x; } return best; }
  const hasFill = (n) => n.t === 'fill' || (n.items || n.options || []).some(hasFill);
  function upperPool(s) {
    const out = new Set(), walk = (n) => { (n.pool || []).forEach((c) => out.add(c)); (n.slots || []).forEach((x) => x.forEach((c) => out.add(c))); (n.items || n.options || []).forEach(walk); };
    s.items.forEach(walk);
    return [...out].filter(isUpper).sort(cmp);
  }

  // ---- placing courses in quarters -------------------------------------------------------------------------------
  function quartersFrom(start, n, summer) {
    const out = [];
    for (let i = E.quarterIndex(start); out.length < n; i++) if (summer || i % 4 !== 2) out.push(E.indexToCode(i));
    return out;
  }

  const concurrent = (n, id) => !!n && (n.op ? n.args.some((a) => concurrent(a, id)) : n.course === id && !!n.concurrent);

  function schedule(D, p, ch) {
    const d = D.d, items = [];
    for (const [key, x] of ch.picks) items.push({key, id: x.id, units: E.unitsOf(d, x.id), upper: isUpper(x.id), flex: x.for.every((w) => w.ge), for: x.for});
    ch.slots.forEach((s, i) => items.push({key: `slot:${i}`, slot: s, units: s.units, upper: s.upper, flex: true, for: []}));
    const ids = [...new Set(items.filter((x) => x.id).map((x) => x.id))].sort(cmp), memo = new Map(), taken = p.taken;
    for (const x of items) {
      x.depth = x.id ? ch.chain(x.id, ids, memo) : 0;
      x.unlocks = x.id ? ids.filter((o) => ch.refs(o).has(x.id)).length : 0;
      x.rare = x.id ? [0, 1, 3].filter((k) => { const h = d.hist.get(x.id); return h && h[k] >= 2; }).length : 3;
    }
    const within = (id, seen = new Set()) => { for (const r of ch.refs(id)) if (!seen.has(r) && ids.includes(r)) { seen.add(r); within(r, seen); } return seen; };
    for (const y of items) y.after = y.id ? ids.filter((c) => c !== y.id && needsHeadStart(D, c, y.id) && !within(c).has(y.id)) : [];
    const total = items.reduce((a, x) => a + x.units, 0), all = quartersFrom(p.start, HORIZON, true), regular = all.map((q) => p.summer || q[4] !== '3');
    const regularBefore = []; regular.reduce((k, r, i) => { regularBefore[i] = k; return k + (r ? 1 : 0); }, 0);          // regular quarters before position i
    for (const x of items) x.summerOnly = !!x.id && !p.summer && summerOnly(D, x.id);
    let already = p.otherUnits; for (const c of taken) already += E.unitsOf(d, c);

    /* courses that list each other as corequisites have to start in the same quarter */
    const together = (x, q, have, taking, left) => {
      const group = [x], now = new Set([...taking, x.id]);
      for (let i = 0; i < group.length; i++) {
        for (const y of left) if (y.id && !now.has(y.id) && ch.refs(group[i].id).has(y.id) && concurrent(d.trees.get(group[i].id), y.id) && runs(D, y.id, q)[0]) { group.push(y); now.add(y.id); }
      }
      return group.length > 1 && group.every((y) => E.satisfied(d.trees.get(y.id), have, now)) ? group : null;
    };
    const attempt = (n, load, mix) => {
      const left = new Set(items), have = new Set(taken), out = [];
      let units = already;
      const sums = {core: 0, flex: 0, coreDone: 0, flexDone: 0};
      for (const x of items) sums[x.flex ? 'flex' : 'core'] += x.units;
      for (let qi = 0; qi < all.length && (left.size || !qi); qi++) {
        const q = all[qi], taking = new Set(), row = [];
        let u = 0;
        for (;;) {
          let best = null;
          const lag = mix && sums.flex && sums.core ? sums.flexDone / sums.flex - sums.coreDone / sums.core : 1;
          for (const x of left) {
            if (!regular[qi] && !x.summerOnly) continue;
            const last = n - regularBefore[qi] - 1, critical = x.depth >= last && x.id;
            const cap = critical ? p.maxUnits : Math.min(p.maxUnits, load + (u < load - 2 ? 2 : 0));
            if (u + x.units > cap + 1e-9) continue;
            if (x.id && taking.has(x.id)) continue;
            if (best && better(best.x, x, lag, units, critical, best.critical) ) continue;
            let o = [true, '', null], group = null;
            if (x.id) {
              o = runs(D, x.id, q);
              if (!o[0] || x.after.some((c) => !have.has(c))) continue;
              if (!E.satisfied(d.trees.get(x.id), have, taking)) { group = together(x, q, have, taking, left); if (!group || u + group.reduce((a, y) => a + y.units, 0) > p.maxUnits) continue; }
            }
            best = {x, o, critical, group};
          }
          if (!best) break;
          for (const x of best.group || [best.x]) {
            const o = x === best.x ? best.o : runs(D, x.id, q);
            left.delete(x); row.push({x, source: o[1], prob: o[2]}); u += x.units;
            sums[x.flex ? 'flexDone' : 'coreDone'] += x.units;
            if (x.id) taking.add(x.id);
          }
        }
        taking.forEach((c) => have.add(c));
        units += u;
        if (row.length) out.push({quarter: q, units: u, row});
      }
      return {out, left, length: out.length ? regularBefore[all.indexOf(out[out.length - 1].quarter)] + 1 : 0};
    };
    /* true when a should still go before b */
    function better(a, b, lag, units, bCritical, aCritical) {
      if (aCritical !== bCritical) return aCritical;
      const soon = (x) => x.upper && units < 44;                                                        // first-year students take lower-division courses first
      if (soon(a) !== soon(b)) return soon(b);
      if (a.flex !== b.flex) return lag > 0 ? !a.flex : a.flex;
      if (a.depth !== b.depth) return a.depth > b.depth;
      const early = (x) => (x.upper && units < 80 ? 1 : 0) + (x.slot ? 1 : 0);
      if (early(a) !== early(b)) return early(a) < early(b);
      if (a.unlocks !== b.unlocks) return a.unlocks > b.unlocks;
      if (a.rare !== b.rare) return a.rare < b.rare;
      const na = a.id ? numberOf(a.id) : 999, nb = b.id ? numberOf(b.id) : 999;
      return na !== nb ? na < nb : a.key < b.key;
    }

    const floor = Math.max(1, Math.ceil(total / p.maxUnits));
    const soonest = () => {
      let best = null;
      for (const mix of [true, false]) for (const n of [floor, floor + 1, floor + 2]) {
        const r = attempt(n, p.maxUnits, mix);
        if (!best || r.left.size < best.left.size || (r.left.size === best.left.size && r.length < best.length)) best = r;
      }
      return best;
    };
    let result = null, late = false;
    if (p.finish) {
      const at = all.indexOf(p.finish), n = at < 0 ? 0 : regularBefore[at] + 1;
      if (n >= 1) {
        for (let load = Math.max(12, Math.ceil(total / n)); load <= p.maxUnits && !result; load++) {
          for (const mix of [true, false]) { const r = attempt(n, load, mix); if (!r.left.size && r.length <= n) { result = r; break; } }
        }
      }
      late = !result;
    }
    if (!result) {
      const first = soonest();
      result = first;
      if (!first.left.size) {                                                                           // same finish, steadier load
        for (let load = Math.max(12, Math.ceil(total / Math.max(1, first.length))); load < p.maxUnits; load++) {
          const r = attempt(first.length, load, true);
          if (!r.left.size && r.length <= first.length) { result = r; break; }
        }
      }
    }
    return {...result, late, total, items};
  }

  // ---- the plan -----------------------------------------------------------------------------------------------------
  function normalize(D, p) {
    const taken = p.taken instanceof Set ? p.taken : new Set(Array.isArray(p.taken) ? p.taken : Object.keys(p.taken || {}));
    return {majors: p.majors.filter((m) => D.majors.has(m) && D.majors.get(m).sections.length).slice(0, 3), taken: new Set([...taken].filter((c) => D.d.known.has(c))),
      rejected: (p.rejected || []).filter((c) => !taken.has(c)), wanted: (p.wanted || []).filter((c) => D.d.known.has(c) && !taken.has(c) && !(p.rejected || []).includes(c)),
      start: p.start, finish: p.finish || '', maxUnits: p.maxUnits || 18, summer: !!p.summer, objective: p.objective || 'fewest', met: p.met || {}, otherUnits: +p.otherUnits || 0};
  }

  function plan(D, profile) {
    const p = normalize(D, profile), d = D.d, avoid = new Set(p.avoid || []);
    const refused = p.rejected, kept = new Set();
    let ch, s;
    for (let round = 0; round < 10; round++) {
      ch = new Chooser(D, p, avoid).run();
      const needed = p.rejected.filter((c) => ch.forced.has(c));                                        // refused, but nothing else works: plan as if it had not been refused
      if (needed.length) { needed.forEach((c) => kept.add(c)); p.rejected = refused.filter((c) => !kept.has(c)); continue; }
      s = schedule(D, p, ch);
      const stuck = [...s.left].filter((x) => x.id && !ch.forced.has(x.id) && !avoid.has(x.id));
      if (!stuck.length) break;
      stuck.forEach((x) => avoid.add(x.id));
    }
    p.rejected = refused;
    const ids = new Set([...p.taken, ...[...ch.picks.values()].map((x) => x.id)]), ge = countGE(D, ch.need, ids), areaOf = new Map();
    for (const [k, list] of Object.entries(ge)) for (const c of list) { if (!areaOf.has(c)) areaOf.set(c, []); areaOf.get(c).push(k); }
    const item = ({x, source, prob}) => {
      if (x.slot) return {key: x.key, slot: x.slot.kind, name: x.slot.name, units: x.units, upper: x.upper, major: x.slot.major};
      const g = d.gpa.get(x.id);
      return {key: x.key, id: x.id, units: x.units, unitsAssumed: !d.units.has(x.id), upper: x.upper, source, prob, gpa: new E.Planner(d).expectedGpa(x.id), range: g ? [g[1], g[2]] : null,
        ge: areaOf.get(x.id) || [], majors: [...new Set(x.for.filter((w) => w.major != null).map((w) => w.major))], why: x.for, unlocks: x.unlocks, required: ch.forced.has(x.id) || kept.has(x.id), rejected: kept.has(x.id)};
    };
    const quarters = s.out.map((q) => ({quarter: q.quarter, units: q.units, items: q.row.map(item)})), t = ch.totals();
    const gpaUnits = quarters.flatMap((q) => q.items).filter((x) => x.gpa);
    const shared = [];
    for (let i = 0; i < p.majors.length; i++) for (let j = i + 1; j < p.majors.length; j++) shared.push({a: i, b: j, units: ch.sharedUnits(i, j), courses: [...ch.upperUse[i]].filter((c) => ch.upperUse[j].has(c)).map(base)});
    return {profile: p, quarters, unplaced: [...s.left].map((x) => x.id || x.slot.name), finish: quarters.length ? quarters[quarters.length - 1].quarter : p.start, late: s.late,
      totals: {...t, goal: ch.goal(), upperGoal: RULES.upper, planned: s.total, taken: t.units - s.total}, ge: {need: ch.need, got: ge, full: geRules(D, p.majors)}, cert: ch.cert.map((m) => Object.fromEntries(m)),
      todo: ch.todo.map((x) => [...new Set(x)]), shared, gpa: gpaUnits.length ? gpaUnits.reduce((a, x) => a + x.gpa * x.units, 0) / gpaUnits.reduce((a, x) => a + x.units, 0) : null,
      residence: ch.upperUse.map((u) => [...u].reduce((a, c) => a + E.unitsOf(d, base(c)), 0))};
  }

  // ---- schedule risk ------------------------------------------------------------------------------------------------
  /* Draw which courses run in each future quarter, follow the plan until a major course does not run, then replan from there.
     General education and elective courses can be swapped, so only major courses and their prerequisites count as misses. */
  function simulate(D, profile, {samples = 200, seed = 1, onProgress = null} = {}) {
    const p0 = plan(D, profile), d = D.d;
    if (!check(D, p0).valid) return {feasible: false};
    const random = E.rng(seed), target = p0.profile.finish && !p0.late ? p0.profile.finish : p0.finish, horizon = quartersFrom(p0.profile.start, HORIZON, true);
    const index = (q) => E.quarterIndex(q), core = (x) => x.id && !(x.why.every((w) => w.ge) || x.why.some((w) => w.wanted));
    const chance = (c, q) => {
      const [ok, src, pr] = runs(D, c, q);
      if (src === 'assumed' || src === 'new' || d.newCourses.has(c)) return null;
      if (d.inModel(q)) return E.interpolate(d.probAt(c, q), d.recal.x, d.recal.y);
      const h = d.hist.get(c);
      return h ? Math.min(0.95, h[+q[4] - 1] / 3) : ok ? pr || 0.5 : 0;
    };
    let onTime = 0, delay = 0, assumed = 0;
    const blame = new Map();
    for (const q of p0.quarters) for (const x of q.items) if (x.id && x.source === 'assumed') assumed++;
    for (let s = 0; s < samples; s++) {
      const draws = new Map();
      const draw = (c, q) => { const k = `${c}|${q}`; if (!draws.has(k)) { const pr = chance(c, q); draws.set(k, pr === null ? null : random() < pr); } return draws.get(k); };
      const D2 = {...D, real: {knows: (c) => chance(c, horizon[0]) !== null, ever: (c) => horizon.some((q) => draw(c, q)), runs: (c, q) => [!!draw(c, q), 'drawn', 1]}};
      const taken = new Set(p0.profile.taken);
      let finish = p0.finish, missed = [];
      for (const q of p0.quarters) {
        missed = q.items.filter((x) => core(x) && draw(x.id, q.quarter) === false);
        if (missed.length) {
          const p2 = plan(D2, {...p0.profile, taken, start: q.quarter, finish: index(target) >= index(q.quarter) ? target : ''});
          finish = p2.unplaced.length ? null : p2.finish;
          break;
        }
        for (const x of q.items) if (x.id) taken.add(x.id);
      }
      const late = finish === null ? 4 : Math.max(0, regularGap(target, finish));
      if (!late) onTime++; else for (const x of missed) blame.set(`${x.id}|${p0.quarters.find((q) => q.items.includes(x)).quarter}`, (blame.get(`${x.id}|${p0.quarters.find((q) => q.items.includes(x)).quarter}`) || 0) + 1);
      delay += late;
      if (onProgress && s % 5 === 4) onProgress((s + 1) / samples);
    }
    return {feasible: true, samples, onTime: onTime / samples, delay: delay / samples, target, assumed,
      watch: [...blame].map(([k, n]) => ({id: k.split('|')[0], quarter: k.split('|')[1], share: n / samples})).sort((a, b) => b.share - a.share).slice(0, 6)};
  }
  const regularGap = (a, b) => { let k = 0; for (let i = E.quarterIndex(a) + 1; i <= E.quarterIndex(b); i++) if (i % 4 !== 2) k++; return k; };

  // ---- alternatives for one item --------------------------------------------------------------------------------------
  /* Other courses that could take an item's place, best first: from the same requirement list, the same GE areas, or any course for an elective */
  function alternatives(D, plan, key, limit = 12) {
    const p = plan.profile, d = D.d, where = plan.quarters.find((q) => q.items.some((x) => x.key === key));
    if (!where) return [];
    const x = where.items.find((i) => i.key === key), before = new Set(p.taken), inPlan = new Set(p.taken);
    for (const q of plan.quarters) for (const i of q.items) if (i.id) { inPlan.add(i.id); if (q.quarter < where.quarter) before.add(i.id); }
    let pool = null;
    if (x.id) {
      const lists = [];
      p.majors.forEach((id, mi) => D.majors.get(id).sections.forEach((s, si) => {
        const walk = (n, path) => {
          const c = plan.cert[mi][path];
          if (n.slots && c) { const at = c.findIndex((k) => k === key); if (at >= 0) lists.push((n.slots.find((z) => z.includes(x.id)) || [])); }
          if (n.pool && c && c.includes(key)) lists.push(n.pool);
          (n.items || []).forEach((k, i) => walk(k, `${path}.${i}`));
          if (n.options && c) c.forEach((i) => walk(n.options[i], `${path}.${i}`));
        };
        s.items.forEach((n, i) => walk(n, `${si}.${i}`));
        if (s.total) walk({pool: upperPool(s)}, `${si}.fill`);
      }));
      if (lists.length) pool = lists.reduce((a, b) => a.filter((c) => b.includes(c)));
      else if (x.ge.length) {
        const spare = plan.ge.got, must = x.ge.filter((k) => spare[k].length <= plan.ge.need[k]), has = (c, k) => (tags(D, c).g || []).includes(k) || (tags(D, c).s || []).includes(k) || (k === 'EUR_NWC' && (tags(D, c).s || []).some((s) => s !== 'WRT'));
        pool = D.ge.filter((c) => must.every((k) => has(c, k)));
      } else return [];
    } else if (x.slot === 'elective') pool = [...d.catalog].filter((c) => numberOf(c) < 200 && (!x.upper || isUpper(c)));
    else return [];
    const ch = new Chooser(D, p, new Set()), home = new Set(p.majors.flatMap((m) => [D.majors.get(m).code, ...D.majors.get(m).dept]));
    ch.have = before;
    return pool.filter((c) => !inPlan.has(c) && D.live(c) && !p.rejected.includes(c) && ch.open(c) && !tags(D, c).t && !ch.conflicts(c) && (x.slot !== 'elective' || (!isSolo(c) && !isHonors(c) && tags(D, c).n)))
      .map((c) => ({id: c, ready: E.satisfied(d.trees.get(c), before, inPlan), runs: runs(D, c, where.quarter)[0], known: strong(D, c), gpa: d.gpa.get(c) ? d.gpa.get(c)[0] : null, size: tags(D, c).n || 0}))
      .map((o) => ({...o, rank: (o.ready ? 0 : 40) + (o.runs ? 0 : 15) + (o.known ? 0 : 30) + (isHonors(o.id) || isSolo(o.id) ? 20 : 0) - 4 * Math.log10(1 + o.size) - (x.slot === 'elective' && home.has(subjectOf(o.id)) ? 6 : 0) - (p.objective === 'gpa' && o.gpa ? 10 * (o.gpa - 3) : 0)}))
      .sort((a, b) => a.rank - b.rank || cmp(a.id, b.id)).slice(0, limit);
  }

  /* Courses the student can take in a quarter now, with what each would count for */
  function next(D, profile, quarter, scope = 'major') {
    const p = normalize(D, {...profile, rejected: []}), ch = new Chooser(D, p, new Set()), pool = new Set(), need = geRules(D, p.majors, p.met), got = countGE(D, need, p.taken);
    const walk = (n) => { (n.pool || []).forEach((c) => pool.add(c)); (n.slots || []).forEach((x) => x.forEach((c) => pool.add(c))); (n.items || n.options || []).forEach(walk); };
    const mine = new Set();
    for (const id of p.majors) for (const s of D.majors.get(id).sections) s.items.forEach(walk);
    pool.forEach((c) => mine.add(c));
    const open = Object.keys(need).filter((k) => need[k] > got[k].length), fills = (c) => open.filter((k) => (tags(D, c).g || []).includes(k) || (tags(D, c).s || []).includes(k) || (k === 'EUR_NWC' && (tags(D, c).s || []).some((s) => s === 'EUR' || s === 'NWC')));
    const all = scope === 'major' ? pool : scope === 'ge' ? D.ge : D.d.catalog;
    return [...all].filter((c) => D.live(c) && !p.taken.has(c) && numberOf(c) < 200 && !tags(D, c).t && (mine.has(c) || ch.open(c)) && !ch.conflicts(c) && (scope !== 'ge' || fills(c).length)).map((c) => ({id: c, run: runs(D, c, quarter), fills: fills(c), major: mine.has(c)}))
      .filter((x) => x.run[0] && x.run[1] !== 'assumed' && E.satisfied(D.d.trees.get(x.id), p.taken)).map(({run, ...x}) => ({...x, source: run[1], prob: run[2], conditions: E.conditions(D.d.trees.get(x.id))})).sort((a, b) => cmp(a.id, b.id));
  }

  // ---- checking a plan -----------------------------------------------------------------------------------------------
  /* Re-checks a finished plan without using the planner: order, offerings, caps, every major requirement against the plan's own list of which
     course meets what, the sharing limit, general education and units. */
  function check(D, plan) {
    const d = D.d, p = plan.profile, errors = [], have = new Set(p.taken), count = new Map([...p.taken].map((c) => [c, 1]));
    let units = p.otherUnits, upper = 0;
    const tally = (id, u) => { if (!id || countsForDegree(id)) { units += u; } };
    for (const c of p.taken) { tally(c, E.unitsOf(d, c)); if (isUpper(c)) upper += E.unitsOf(d, c); }
    let prev = '';
    for (const q of plan.quarters) {
      if (prev && E.quarterIndex(q.quarter) <= E.quarterIndex(prev)) errors.push(`${q.quarter}: quarters out of order`);
      prev = q.quarter;
      if (E.quarterIndex(q.quarter) < E.quarterIndex(p.start)) errors.push(`${q.quarter}: before the start quarter`);
      if (q.quarter[4] === '3' && !p.summer && !q.items.every((x) => x.id && summerOnly(D, x.id))) errors.push(`${q.quarter}: summer not allowed`);
      const now = new Set(q.items.filter((x) => x.id).map((x) => x.id));
      let u = 0;
      for (const x of q.items) {
        u += x.units; tally(x.id, x.units); if (x.id ? isUpper(x.id) : x.upper) upper += x.units;
        if (!x.id) continue;
        if (x.key === x.id && have.has(x.id)) errors.push(`${q.quarter}: ${x.id} repeated`);
        for (const y of now) if (y !== x.id && needsHeadStart(D, x.id, y) && !conditionsOn(d, x.id, y)) errors.push(`${q.quarter}: ${x.id} earns no credit alongside ${y}`);
        if (tags(D, x.id).d) errors.push(`${q.quarter}: ${x.id} is dormant`);
        if (p.rejected.includes(x.id) && !x.required) errors.push(`${q.quarter}: ${x.id} was rejected`);
        if (!E.satisfied(d.trees.get(x.id), have, now)) errors.push(`${q.quarter}: prerequisites of ${x.id} not met`);
        if (!runs(D, x.id, q.quarter)[0]) errors.push(`${q.quarter}: ${x.id} not expected to run`);
        count.set(x.id, (count.get(x.id) || 0) + 1);
      }
      if (u > p.maxUnits + 1e-9) errors.push(`${q.quarter}: over the unit cap`);
      now.forEach((c) => have.add(c));
    }
    if (plan.unplaced.length) errors.push(`Could not be scheduled: ${plan.unplaced.join(', ')}`);
    const goal = Math.max(p.majors.some((m) => D.majors.get(m).college === 'LS') && geRules(D, p.majors, p.met).B ? RULES.unitsWithLanguage : RULES.units, ...p.majors.map((m) => D.majors.get(m).units || 0));
    if (units < goal - 1e-9) errors.push(`Only ${units} of ${goal} units`);
    if (upper < RULES.upper - 1e-9) errors.push(`Only ${upper} of ${RULES.upper} upper-division units`);

    const upperSets = p.majors.map((id, mi) => {
      const cert = plan.cert[mi], used = new Map(), up = new Set();
      const size = (c) => E.unitsOf(d, base(c));
      const walk = (n, path, si, kind, overlay) => {
        overlay = overlay || n.overlay;
        if (n.t === 'do') return true;
        const c = cert[path];
        if (n.t === 'all') return n.items.map((k, i) => walk(k, `${path}.${i}`, si, kind, overlay)).every(Boolean);
        if (!c) return false;
        if (n.t === 'ask') return true;
        if (n.t === 'any') return c.filter((i) => walk(n.options[i], `${path}.${i}`, si, kind, overlay)).length >= n.need;
        const real = c.filter((k) => k[0] !== '='), open = c.length - real.length;
        for (const k of real) {
          const b = base(k), i = k.includes('#') ? +k.split('#')[1] : 1;
          if ((count.get(b) || 0) < i) return false;
          if (!overlay) { if (used.has(`${si}|${k}`)) return false; used.set(`${si}|${k}`, size(k)); }
          if (kind === 'ud' && isUpper(b) && !overlay) up.add(k);
        }
        if (n.t === 'req') return n.slots.length === c.length && matches(n.slots, c.map((k) => base(k.replace('=', ''))));
        if (real.some((k) => !n.pool.includes(base(k)))) return false;
        if (open || n.t === 'fill') return true;
        return (n.t === 'n' ? real.length : real.reduce((a, k) => a + size(k), 0)) >= n.n - 1e-9 && real.length >= (n.min || 0);
      };
      D.majors.get(id).sections.forEach((s, si) => {
        s.items.forEach((n, i) => { if (!walk(n, `${si}.${i}`, si, s.kind, false)) errors.push(`${D.majors.get(id).name}: ${n.name || s.name} not met`); });
        if (!s.items.some(hasFill) && s.total) walk({t: 'fill', pool: upperPool(s)}, `${si}.fill`, si, s.kind, false);
        if (s.total) {
          let u = 0; for (const [k, v] of used) if (k.startsWith(`${si}|`)) u += v;
          for (const q of plan.quarters) for (const x of q.items) if (x.slot && x.slot !== 'elective' && x.major === mi && x.upper) u += x.units;
          if (u < s.total - 1e-9) errors.push(`${D.majors.get(id).name}: ${u} of ${s.total} upper-division units in the major`);
        }
      });
      return up;
    });
    for (let i = 0; i < upperSets.length; i++) for (let j = i + 1; j < upperSets.length; j++) {
      const u = [...upperSets[i]].filter((c) => upperSets[j].has(c)).reduce((a, c) => a + E.unitsOf(d, base(c)), 0);
      if (u > SHARE_LIMIT) errors.push(`${u} upper-division units count for two majors (limit ${SHARE_LIMIT})`);
    }
    const need = geRules(D, p.majors, p.met), left = {...need}, openGE = plan.quarters.flatMap((q) => q.items).filter((x) => x.slot === 'ge').length;
    for (const c of have) for (const s of tags(D, c).s || []) { if (left[s] > 0) left[s]--; if ((s === 'EUR' || s === 'NWC') && left.EUR_NWC > 0) left.EUR_NWC--; }
    const areas = AREAS.filter((a) => need[a]), demand = areas.flatMap((a) => Array(need[a]).fill([a]));
    const filled = maxMatch(demand, [...have].map((c) => tags(D, c).g || []));
    const missing = demand.length - filled + SPECIAL.reduce((a, k) => a + (left[k] || 0), 0);
    if (missing > openGE) errors.push(`${missing} general education requirements not met`);
    return {valid: !errors.length, errors, units, upper};
  }
  function conditionsOn(d, c, y, seen = new Set()) {
    const walk = (n) => !!n && (n.op ? n.args.some(walk) : !!n.course && (n.course === y || (!seen.has(n.course) && (seen.add(n.course), walk(d.trees.get(n.course))))));
    return walk(d.trees.get(c));
  }
  function maxMatch(demand, supply) {
    const owner = new Array(supply.length).fill(-1);
    const go = (i, seen) => { for (let j = 0; j < supply.length; j++) if (!seen[j] && demand[i].some((a) => supply[j].includes(a))) { seen[j] = 1; if (owner[j] < 0 || go(owner[j], seen)) { owner[j] = i; return true; } } return false; };
    return demand.reduce((k, _, i) => k + (go(i, []) ? 1 : 0), 0);
  }
  const matches = (slots, ids) => maxMatch(slots, ids.map((c) => [c])) === slots.length;

  const Degree = {load, plan, check, alternatives, simulate, next, geRules, countGE, RULES, AREAS, SPECIAL, base, isUpper, subjectOf, numberOf, tags, runs, quartersFrom};
  if (typeof module !== 'undefined' && module.exports) module.exports = Degree; else root.Degree = Degree;
})(typeof self !== 'undefined' ? self : this);
