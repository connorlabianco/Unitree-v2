'use strict';
/* Full-degree planner: one or more majors, general education, unit and residence rules, electives and a target graduation quarter.
   Built on the prerequisite and offering functions in engine.js. Requirement data: data/degrees.json, documented in
   unitree/etl/degrees.py. No DOM access; used by app.js, worker.js and the tests. */
(function (root) {
  const E = typeof module !== 'undefined' && module.exports ? require('./engine.js') : root.Engine;
  const INF = 1e6, SLOT = 4, SHARE_LIMIT = 8, HORIZON = 28;
  const AUTO = 99, MOST = 40, USUAL = 21;                  // AUTO: as many units as the graduation quarter needs, up to MOST. USUAL: UCSB's limit without a petition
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
  const countsForDegree = (id) => numberOf(id) < 300;                                                    // 300 to 499 are professional courses, which do not count toward a bachelor's degree
  const isSolo = (id) => /^(9[89]|19[0-9])/.test(id.slice(id.lastIndexOf(' ') + 1));                  // independent study, internships, honors theses
  const isHonors = (id) => /\dH$|\d[A-Z]H$/.test(id);

  // ---- data ---------------------------------------------------------------------------------------------------
  function load(d, json, schedule = null) {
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
    const known = new Set(d.known), titles = new Map(d.titles), listed = schedule ? Object.entries(schedule.classes) : [], extra = new Set(), published = new Set(listed.map(([c]) => c));
    for (const [c, [title, , , g, s]] of listed) {                                                      // a class UCSB is teaching exists, whatever the catalog lists say
      const i = info.get(c);
      if (!known.has(c) || !d.catalog.has(c)) extra.add(c);
      known.add(c); if (!titles.get(c)) titles.set(c, title);
      if ((g.length && !(i && i.g)) || (s.length && !(i && i.s))) info.set(c, {...i, g: (i && i.g) || g, s: (i && i.s) || s});
    }
    const ge = [...info].filter(([c, i]) => (i.g || i.s) && !i.d && !i.t && d.catalog.has(c)).map(([c]) => c);
    const live = (c) => published.has(c) || (d.catalog.has(c) && !(info.get(c) || {}).d), trees = new Map(), units = new Map(d.units);
    for (const [c, t] of d.trees) trees.set(c, usableTree(t, live));
    const span = new Map();
    for (const [c, i] of info) if (i.v) { units.set(c, Math.min(SLOT, i.v[1])); if (i.v[0] < i.v[1]) span.set(c, i.v); }                       // variable units: 4, or the most the course allows
    for (const [c, [, lo, hi]] of listed) { if (lo !== hi) span.set(c, [lo, hi]); if (!units.has(c)) units.set(c, Math.max(lo, Math.min(SLOT, hi))); }
    const byKey = new Map([...known].map((id) => [id.replace(/\s+/g, '').toUpperCase(), id]));
    return {d: {...d, known, titles, trees, units}, byKey, span, extra, info, majors, ge, live, term: json.term, published: schedule ? schedule.published : {}, fill: schedule ? schedule.fill : {}, asOf: schedule ? schedule.as_of : null};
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

  /* The published schedule: rows of [times, lecturers, enrolled, seats, closed], one per lecture */
  const isOpen = (x) => !x[4] && (!x[3] || x[2] < x[3]);
  const lecturesOf = (D, c, q) => (D.published[q] && D.published[q][c]) || null;
  const isFull = (D, c, q) => { const l = lecturesOf(D, c, q); return !!l && !l.some(isOpen); };
  const usuallyFills = (D, c) => { const f = D.fill[c]; return !!f && f[1] >= 2 && f[0] / f[1] >= 2 / 3; };
  const clash = (a, b) => a[0].some(([d1, s1, e1]) => b[0].some(([d2, s2, e2]) => s1 < e2 && s2 < e1 && [...d1].some((x) => d2.includes(x))));
  /* One lecture for each course with no two at the same time, or null. Discussion sections are not considered. */
  function timetable(D, q, ids, openOnly) {
    const lists = ids.map((c) => { const l = lecturesOf(D, c, q) || []; const open = l.filter(isOpen); return [c, openOnly && open.length ? open : [...open, ...l.filter((x) => !isOpen(x))]]; }).sort((a, b) => a[1].length - b[1].length), pick = [];
    const go = (i) => i === lists.length || lists[i][1].some((x) => { if (pick.some((y) => clash(x, y))) return false; pick.push(x); if (go(i + 1)) return true; pick.pop(); return false; });
    return go(0) ? new Map(lists.map(([c], i) => [c, pick[i]])) : null;
  }

  /* Will course c run in quarter q? The published schedule if there is one, then the offering model, then a pattern of the last three years, then a labelled assumption
     for courses that a degree needs but the grade records do not show (pass/no pass, small or new courses). */
  const strong = (D, c) => { if (D.real && D.real.knows(c)) return D.real.ever(c); const d = D.d, h = d.hist.get(c); const p = d.probs.get(c); return d.newCourses.has(c) || (!!h && h.some((n) => n >= 2)) || (!!p && p.filter((x) => x >= 0.5).length > 1); };
  function runs(D, c, q) {
    if (D.real && D.real.knows(c)) return D.real.runs(c, q);
    if (D.published[q]) return D.published[q][c] ? [true, 'scheduled', 1] : [false, '', 0];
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

  /* The course a class counts as: online (W) and honors (H) versions stand in for the regular course they repeat */
  function countsAs(D, c) {
    const at = c.lastIndexOf(' '), subj = c.slice(0, at), num = c.slice(at + 1), real = (x) => D.d.catalog.has(x);
    const plain = /W$/.test(subj) ? `${subj.replace(/\s*W$/, '')} ${num}` : '';
    if (plain && real(plain)) return plain;
    const base = /\d[A-Z]*H$/.test(num) ? `${subj} ${num.slice(0, -1)}` : '';
    return base && real(base) && ((tags(D, base).x || []).includes(c) || (tags(D, c).x || []).includes(base)) ? base : c;
  }

  /* Units the student set for a class (research, ensembles), and the units of an online or honors version */
  function withUnits(D, p) {
    const own = p.units || {}, units = new Map(D.d.units);
    let changed = false;
    for (const c of [...(p.taken || []), ...(p.enrolled || []), ...Object.keys(p.pins || {})]) {
      const as = countsAs(D, c), u = own[c] ?? (as !== c ? D.d.units.get(c) : undefined);
      if (u && u !== units.get(as)) { units.set(as, u); changed = true; }
    }
    return changed ? {...D, d: {...D.d, units}} : D;
  }

  /* Course ids, and the quarter heading above each, found in typed or pasted text */
  function findCourses(D, text) {
    const found = [], missing = [], Q = {winter: 1, spring: 2, summer: 3, fall: 4};
    const re = /\b(fall|winter|spring|summer)\s*(?:quarter)?\s*(\d{4})\b|(?<![A-Z0-9&])([A-Z][A-Z&]*(?: +[A-Z&]+){0,3}?)\s*(\d{1,3}[A-Z]{0,4}(?:- *\d+)?)(?![A-Z0-9])/gi;
    let quarter = null, m;
    while ((m = re.exec(text))) {
      if (m[1]) { quarter = `${m[2]}${Q[m[1].toLowerCase()]}`; continue; }
      const words = m[3].toUpperCase().split(/ +/);
      let id = null;
      for (let i = 0; i < words.length && !id; i++) id = D.byKey.get(words.slice(i).join('') + m[4].toUpperCase().replace(/ /g, ''));
      if (id) found.push([id, quarter]); else missing.push(`${m[3]} ${m[4]}`);
    }
    return {found, missing};
  }

  function geRules(D, majorIds, met = {}) {
    const need = {};
    for (const id of majorIds) {
      const m = D.majors.get(id), r = (GE[m.college] || GE.LS)[m.degree] || GE.LS.BA;
      for (const [k, v] of Object.entries(r)) need[k] = Math.max(need[k] || 0, v);
    }
    if (need.EUR && need.NWC) delete need.EUR_NWC;
    for (const [k, v] of Object.entries(met)) if (k !== 'all' && need[k]) need[k] = Math.max(0, need[k] - v);
    if (met.all) for (const k of Object.keys(need)) if (k !== 'AMH') need[k] = 0;                        // IGETC covers every GE area, but not American History and Institutions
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
      this.have = new Set(p.mine);                        // everything taken or chosen, for prerequisites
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
      const why = {major: mi, text: name || (upper ? 'Upper-division major' : 'Preparation for the major'), upper, gate: ctx.gate};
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
      mine.sort((a, b) => (this.p.mine.has(b) - this.p.mine.has(a)) || cmp(a, b));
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
      if (this.p.prepDone && major !== null && !upper) return;                                            // lower-division major work is done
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
    progress(mi, path) { let k = 0; for (const [p, keys] of this.cert[mi]) if (p === path || p.startsWith(`${path}.`)) for (const c of keys) if (this.p.mine.has(c)) k++; return k; }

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
      for (const c of p.wanted) if (p.waived.has(c) && !this.have.has(c)) { this.picks.set(c, {id: c, for: [{text: 'You added this', wanted: true}]}); this.have.add(c); }
      for (const c of p.wanted) if (!this.have.has(c) && (this.live(c) || p.pins[c])) this.add(c, {text: 'You added this', wanted: true});
      const work = [];
      p.majors.forEach((id, mi) => D.majors.get(id).sections.forEach((s, si) => {
        const units = () => { let u = 0; for (const [k] of this.use[mi]) { const [scope, key] = k.split('|'); if (scope === `s${si}`) u += E.unitsOf(d, base(key)); } for (const x of this.slots) if (x.major === mi && x.upper && x.section === si) u += x.units; return u; };
        const ctx = {upper: s.kind === 'ud', scope: `s${si}`, total: s.total, units, name: s.name, gate: s.name === 'Pre-major'};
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
      this.p.mine.forEach((c) => { if (!this.p.credited.has(c)) count(c); });                             // units of transferred courses are in otherUnits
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

  /* Put every chosen course in a quarter. Classes the student is enrolled in, and classes the student put in a quarter, are fixed. The rest are
     placed around them: each course gets a latest possible quarter from what depends on it and when it runs, then several placing orders are
     tried until everything is done by the graduation quarter, with the lightest steady load that works. */
  function schedule(D, p, ch) {
    const d = D.d, taken = p.taken, all = quartersFrom(p.start, HORIZON, true), at = new Map(all.map((q, i) => [q, i])), items = [], pinned = all.map(() => []);
    for (const [key, x] of ch.picks) {
      const it = {key, id: x.id, units: E.unitsOf(d, x.id), upper: isUpper(x.id), flex: x.for.every((w) => w.ge), for: x.for}, i = key === x.id ? at.get(p.pins[x.id]) : undefined;
      if (i === undefined) items.push(it); else { it.pinned = true; it.at = i; pinned[i].push(it); }
    }
    ch.slots.forEach((s, i) => items.push({key: `slot:${i}`, slot: s, units: s.units, upper: s.upper, flex: true, for: []}));
    const nodes = [...items.filter((x) => x.id), ...pinned.flat()], ids = [...new Set(nodes.map((x) => x.id))].sort(cmp), memo = new Map(), planned = new Set(ids);
    for (const x of [...items, ...pinned.flat()]) {
      x.depth = x.id ? ch.chain(x.id, ids, memo) : 0;
      x.unlocks = x.id ? ids.filter((o) => ch.refs(o).has(x.id)).length : 0;
      x.gate = x.for.some((w) => w.gate);
      x.fills = !!x.id && usuallyFills(D, x.id);
      x.rare = x.id ? [0, 1, 3].filter((k) => { const h = d.hist.get(x.id); return h && h[k] >= 2; }).length : 3;
      x.summerOnly = !!x.id && !p.summer && summerOnly(D, x.id);
    }
    const within = (id, seen = new Set()) => { for (const r of ch.refs(id)) if (!seen.has(r) && planned.has(r)) { seen.add(r); within(r, seen); } return seen; };
    for (const y of items) y.after = y.id ? ids.filter((c) => c !== y.id && needsHeadStart(D, c, y.id) && !within(c).has(y.id)) : [];
    const now = [...p.enrolled].map((c) => ({key: c, id: c, units: E.unitsOf(d, c), upper: isUpper(c), enrolled: true, for: [], flex: false, unlocks: ids.filter((o) => ch.refs(o).has(c)).length}));
    const size = (xs) => xs.reduce((a, x) => a + x.units, 0), nowUnits = size(now);
    const closed = now.length > 0 && p.loads[p.start] === undefined && !(p.addMore === null ? nowUnits < 12 : p.addMore);                     // the current quarter is settled
    const fixed = all.map((_, i) => [...(i ? [] : now), ...pinned[i]]), used = fixed.map(size), lastFixed = fixed.reduce((a, xs, i) => (xs.length ? i : a), -1);
    const special = all.map((q) => q[4] === '3' && !p.summer && p.loads[q] === undefined);                                                    // summers the student did not ask for: only for courses that run in no other quarter
    const most = all.map((q, i) => (i === 0 && closed ? 0 : p.loads[q] ?? (special[i] ? 0 : p.cap))), room = most.map((m, i) => Math.max(0, m - used[i]));
    const total = size(items) + size(pinned.flat()), open = size(items), bulk = size(items.filter((x) => !x.summerOnly)), begun = [...taken].some((c) => isUpper(c) && !p.credited.has(c));   // begun: already in upper-division courses
    let already = p.otherUnits; for (const c of taken) if (!p.credited.has(c)) already += E.unitsOf(d, c);

    const shut = (c, q) => p.noSeat.includes(`${c}|${q}`) || (p.skipFull && isFull(D, c, q) && !p.wanted.includes(c));
    for (const x of items) if (x.id) x.run = all.map((q, i) => (special[i] ? x.summerOnly : most[i] > 0) && runs(D, x.id, q)[0] && !shut(x.id, q));
    const fits = all.map((q, i) => !D.published[q] || !!timetable(D, q, fixed[i].map((x) => x.id), false));                                 // if the student's own classes clash, do not hold that against new ones

    /* what has to come first: x -> [[course that cannot be taken without x, whether both may share a quarter]] */
    const next = new Map(ids.map((c) => [c, []])), whole = new Set([...p.mine, ...ids]);
    for (const y of nodes) {
      const t = d.trees.get(y.id);
      if (t && !p.waived.has(y.id)) for (const r of ch.refs(y.id)) if (planned.has(r) && r !== y.id) { whole.delete(r); if (!E.satisfied(t, whole, whole)) next.get(r).push([y, concurrent(t, r)]); whole.add(r); }
      for (const c of y.after || []) next.get(c).push([y, false]);
    }
    /* latest quarter for each course if everything has to be done by quarter n */
    const dueBy = new Map();
    const deadlines = (n) => {
      if (dueBy.has(n)) return dueBy.get(n);
      const out = new Map(), go = (x) => {
        if (x.pinned) return x.at;
        if (out.has(x)) return out.get(x);
        out.set(x, n);
        let k = n;
        for (const [y, same] of next.get(x.id)) if (y !== x && y.id !== x.id) k = Math.min(k, go(y) - (same ? 0 : 1));
        while (k >= 0 && !x.run[k]) k--;
        out.set(x, k);
        return k;
      };
      for (const x of items) if (x.id) go(x);
      dueBy.set(n, out);
      return out;
    };
    /* earliest quarter for each course with no limit on units */
    const soonest = new Map();
    {
      const have = new Set(taken), left = new Set(items.filter((x) => x.id));
      for (let i = 0; i < all.length && left.size; i++) {
        const taking = new Set(fixed[i].map((x) => x.id));
        for (let more = true; more;) { more = false; for (const x of left) if (x.run[i] && !taking.has(x.id) && x.after.every((c) => have.has(c)) && (E.satisfied(d.trees.get(x.id), have, taking) || together(x, all[i], have, taking, left))) { soonest.set(x, i); left.delete(x); taking.add(x.id); more = true; } }
        taking.forEach((c) => have.add(c));
      }
    }
    /* a quick test that rules out most impossible cases: the courses that have to fall between two quarters need that much room there */
    const roomy = (n, load) => {
      const due = deadlines(n), list = items.map((x) => [x.id ? soonest.get(x) ?? Infinity : 0, x.id ? due.get(x) : n, x.units]), space = all.map((q, i) => (special[i] ? p.cap : p.loads[q] !== undefined || !most[i] ? room[i] : Math.max(0, Math.min(most[i], load + 2) - used[i])));
      if (list.some(([a, b]) => a > b)) return false;
      for (const from of new Set(list.map((x) => x[0]))) {
        const some = list.filter((x) => x[0] >= from).sort((a, b) => a[1] - b[1]);
        let need = 0, have = 0, i = from;
        for (let k = 0; k < some.length; k++) { need += some[k][2]; for (; i <= some[k][1]; i++) have += space[i]; if ((k + 1 === some.length || some[k + 1][1] > some[k][1]) && need > have + 1e-9) return false; }
      }
      return true;
    };
    const reach = Math.max(lastFixed, 0, ...items.filter((x) => x.id).map((x) => soonest.get(x) ?? 0));
    let holds = -1; for (let i = 0, u = 0; i < all.length && holds < 0; i++) { u += room[i]; if (u >= bulk - 1e-9) holds = i; }                // first quarter by which the units fit
    const first = Math.max(reach, holds < 0 ? all.length - 1 : bulk ? holds : 0);

    /* courses that list each other as corequisites have to start in the same quarter */
    function together(x, q, have, taking, left) {
      if (!x.mates) x.mates = [...ch.refs(x.id)].some((c) => planned.has(c) && concurrent(d.trees.get(x.id), c)) ? 1 : 2;
      if (x.mates === 2) return null;
      const group = [x], with_ = new Set([...taking, x.id]);
      for (let i = 0; i < group.length; i++) {
        for (const y of left) if (y.id && !with_.has(y.id) && ch.refs(group[i].id).has(y.id) && concurrent(d.trees.get(group[i].id), y.id) && y.run[at.get(q)]) { group.push(y); with_.add(y.id); }
      }
      return group.length > 1 && group.every((y) => E.satisfied(d.trees.get(y.id), have, with_)) ? group : null;
    }
    const electives = items.filter((x) => x.slot && x.slot.kind === 'elective');
    /* one placing order. margin: how many quarters before its latest one a course goes ahead of everything else. split: electives of any size fill the gaps. pack: pick the set of courses that uses the most of a quarter. shuffle: a random order, from this seed.
       learn: courses that missed their latest quarter in earlier tries go sooner */
    const attempt = (n, load, {mix = true, guard = true, margin = 0, split = false, strict = true, pack = false, shuffle = 0, learn = false, ceiling = p.cap} = {}) => {
      if (shuffle) { const random = E.rng(shuffle); for (const x of items) x.luck = random(); } else for (const x of items) x.luck = 0;
      const due = deadlines(n), left = new Set(split ? items.filter((x) => !electives.includes(x)) : items), have = new Set(taken), out = [];
      const pool = split ? [true, false].map((upper) => ({upper, units: size(electives.filter((x) => x.upper === upper)), name: (electives.find((x) => x.upper === upper) || {slot: {}}).slot.name})) : [];
      const waiting = () => left.size || pool.some((x) => x.units > 1e-9);
      let units = already, last = -1, made = 0;
      const sums = {core: 0, flex: 0, coreDone: 0, flexDone: 0};
      for (const x of items) sums[x.flex ? 'flex' : 'core'] += x.units;
      for (let i = 0; i < all.length && (waiting() || i <= lastFixed); i++) {
        if (strict) { const missed = i > n ? [...left] : [...left].filter((x) => x.id && due.get(x) < i); if (missed.length || i > n) { for (const x of missed) x.push = (x.push || 0) + 1; return null; } }
        const q = all[i], taking = new Set(fixed[i].map((x) => x.id)), row = fixed[i].map((x) => ({x, source: x.enrolled ? 'enrolled' : runs(D, x.id, q)[1], prob: x.enrolled ? 1 : runs(D, x.id, q)[2]}));
        const top = special[i] ? p.cap : p.loads[q] !== undefined ? most[i] : Math.min(most[i], ceiling), level = p.loads[q] ?? Math.min(load, top);
        let u = used[i], hard = 0, packed = false, chosen = null;                                                                        // hard: upper-division major units so far this quarter
        for (; top > 0;) {
          let best = null;
          const lag = mix && sums.flex && sums.core ? sums.flexDone / sums.flex - sums.coreDone / sums.core : 1, cands = [...left];
          if (!special[i]) for (const s of pool) {
            const gap = level - u; if (s.units < 1e-9 || gap < 1) continue;
            let k = Math.min(SLOT, s.units, gap); if (s.units - k > 1e-9 && s.units - k < 2 && gap >= s.units) k = s.units;
            cands.push({key: `slot:e${made}`, slot: {kind: 'elective', name: s.name, upper: s.upper, major: null}, units: k, upper: s.upper, flex: true, for: [], depth: 0, unlocks: 0, rare: 3, from: s});
          }
          if (pack && !packed) {
            packed = true;
            const urgent = [...left].filter((x) => x.id && due.get(x) - (learn ? x.push || 0 : 0) <= i + margin);
            chosen = fill(level - u, [...left].filter((x) => (special[i] ? x.summerOnly : true) && (!x.id || (x.run[i] && !taking.has(x.id) && (x.key === x.id || have.has(x.id)) && x.after.every((c) => have.has(c)) && E.satisfied(d.trees.get(x.id), have, taking)))), urgent, lag, units, due);
          }
          const menu = chosen && chosen.size ? [...chosen] : cands;
          for (const x of menu) {
            if (special[i] && !x.summerOnly) continue;
            if (x.id && (!x.run[i] || taking.has(x.id) || (x.key !== x.id && !have.has(x.id)))) continue;        // a repeat waits for the first time
            const end = x.id ? due.get(x) - (learn ? x.push || 0 : 0) : Infinity, critical = end <= i + margin, cap = critical ? top : Math.min(top, level + (p.loads[q] === undefined && u < level - 2 ? 2 : 0));
            if (u + x.units > cap + 1e-9) continue;
            if (best && better(best.x, x, lag, units, critical ? end : Infinity, best.end, guard && hard >= 12)) continue;
            let group = null;
            if (x.id) {
              if (x.after.some((c) => !have.has(c))) continue;
              if (!E.satisfied(d.trees.get(x.id), have, taking)) { group = together(x, q, have, taking, left); if (!group || u + size(group) > top + 1e-9) continue; }
              if (D.published[q] && !timetable(D, q, [...(fits[i] ? taking : [...taking].filter((c) => !fixed[i].some((y) => y.id === c))), ...(group || [x]).map((y) => y.id)], p.skipFull)) continue;
            }
            best = {x, end: critical ? end : Infinity, group};
          }
          if (!best && chosen && chosen.size) { chosen = null; continue; }                                  // the rest of the set clashes: carry on one at a time
          if (!best) break;
          for (const x of best.group || [best.x]) {
            if (chosen) chosen.delete(x);
            const o = x.id ? runs(D, x.id, q) : [true, '', null];
            if (x.from) { x.from.units -= x.units; made++; } else left.delete(x);
            row.push({x, source: o[1], prob: o[2]}); u += x.units;
            sums[x.flex ? 'flexDone' : 'coreDone'] += x.units;
            if (!x.flex && x.upper) hard += x.units;
            if (x.id) taking.add(x.id);
          }
        }
        taking.forEach((c) => have.add(c));
        units += u;
        if (row.length) { out.push({quarter: q, units: u, row}); last = i; }
      }
      return {out, left: new Set([...left, ...pool.filter((x) => x.units > 1e-9).map((x) => ({slot: {name: x.name}}))]), last};
    };
    /* true when a should still go before b. aEnd and bEnd are the latest quarters of courses that cannot wait, otherwise Infinity */
    function better(a, b, lag, units, bEnd, aEnd, full) {
      if (aEnd !== bEnd) return aEnd < bEnd;
      if (a.luck !== b.luck) return (a.luck || 0.5) + a.depth / 8 > (b.luck || 0.5) + b.depth / 8;
      const heavy = (x) => full && !x.flex && x.upper;                                                   // three upper-division major courses are enough if anything else fits
      if (heavy(a) !== heavy(b)) return heavy(b);
      const soon = (x) => x.upper && units < 44 && !begun;                                              // first-year students take lower-division courses first
      if (soon(a) !== soon(b)) return soon(b);
      if (a.gate !== b.gate && (a.gate ? b : a).upper) return a.gate;                                    // pre-major courses open the major, so they come before its upper-division courses
      const chain = (x) => !x.flex && x.depth >= 2;                                                     // two or more courses wait on it in sequence
      if (chain(a) !== chain(b) && (a.flex || b.flex)) return chain(a);
      if (a.flex !== b.flex) return lag > 0 ? !a.flex : a.flex;
      if (a.depth !== b.depth) return a.depth > b.depth;
      const early = (x) => (x.upper && units < 80 ? 1 : 0) + (x.slot ? 1 : 0);
      if (early(a) !== early(b)) return early(a) < early(b);
      if (a.unlocks !== b.unlocks) return a.unlocks > b.unlocks;
      if (a.rare !== b.rare) return a.rare < b.rare;
      if (a.fills !== b.fills) return !!a.fills;
      const na = a.id ? numberOf(a.id) : 999, nb = b.id ? numberOf(b.id) : 999;
      return na !== nb ? na < nb : a.key < b.key;
    }

    /* the set of courses that fills the space best, urgent ones first */
    function fill(space, ready, urgent, lag, units, due) {
      const cap = Math.round(space * 2), order = ready.sort((a, b) => (urgent.includes(b) - urgent.includes(a)) || (better(a, b, lag, units, Infinity, Infinity, false) ? -1 : 1)).slice(0, 24);
      if (cap <= 0 || !order.length) return new Set();
      let bestAt = new Array(cap + 1).fill(null); bestAt[0] = [0, []];
      order.forEach((x, k) => {
        const w = Math.round(x.units * 2), value = (urgent.includes(x) ? 1000 - (due.get(x) || 0) : 0) + 10 - k / 4;
        for (let c = cap; c >= w; c--) if (bestAt[c - w] && (!bestAt[c] || bestAt[c - w][0] + value > bestAt[c][0])) bestAt[c] = [bestAt[c - w][0] + value, [...bestAt[c - w][1], x]];
      });
      let pick = null;
      for (let c = cap; c >= 0; c--) if (bestAt[c]) { const score = bestAt[c][0] >= 900 ? Math.floor(bestAt[c][0] / 900) * 1000 + c : c; if (!pick || score > pick[0]) pick = [score, bestAt[c][1]]; }
      return new Set(pick[1]);
    }
    const STYLES = [{}, {mix: false}, {margin: 1}, {guard: false}, {guard: false, margin: 1}, {guard: false, margin: 2}, {guard: false, margin: 99}, {guard: false, pack: true}, {guard: false, margin: 1, pack: true}, {guard: false, margin: 2, pack: true}, {guard: false, mix: false, pack: true}, {guard: false, margin: 99, pack: true}];
    const LUCKY = Array.from({length: 24}, (_, i) => ({guard: false, margin: i % 3, pack: i % 2 === 0, shuffle: i + 1}));
    const LEARN = Array.from({length: 100}, (_, i) => ({guard: false, learn: true, pack: i % 3 === 2, mix: i % 2 === 0, shuffle: i < 30 ? 0 : i}));
    const search = (n, load, splits, hard = false) => {
      if (!roomy(n, load)) return null;
      for (const x of items) x.push = 0;
      for (const split of splits) for (const style of p.quick ? STYLES.filter((_, i) => i % 3 === 0) : hard && p.tries > 0 ? [...STYLES, ...LEARN, ...LUCKY] : STYLES) {
        p.tries--;
        const r = attempt(n, load, {...style, split, ceiling: load + 2});
        if (r && !r.left.size && r.last <= n) return {...r, split};
      }
      return null;
    };
    const any = electives.length ? [false, true] : [false];
    const steady = (n, found) => {                                                                      // same finish, lightest load that still works
      let quarters = 0; for (let i = 0; i <= n; i++) if (room[i] > 0 && !special[i]) quarters++;
      for (let load = Math.max(12, Math.ceil(bulk / Math.max(1, quarters))); load < p.cap; load++) { const r = search(n, load, [found.split]); if (r) return r; }
      return found;
    };
    const target = p.finish ? at.get(p.finish) ?? -1 : -1;
    let result = null;
    if (p.finish && target >= first) { const r = search(target, p.cap, any, true); if (r) result = steady(target, r); }
    const late = !!p.finish && !result;
    for (let n = Math.max(first, target + 1); n < all.length && !result; n++) { if (special[n] && !items.some((x) => x.summerOnly)) continue; const r = search(n, p.cap, any, true); if (r) result = steady(r.last, r); }
    if (!result) result = attempt(all.length - 1, p.cap, {strict: false});

    /* the courses that cannot be done by quarter n, whatever the load, and the sequence behind the last one */
    const blockers = (n) => { const due = deadlines(n); return items.filter((x) => x.id && due.get(x) < (soonest.get(x) ?? Infinity)); };
    const sequence = () => {
      const when = (x) => (x.pinned ? x.at : soonest.get(x) ?? -1), out = [];
      let x = nodes.reduce((a, b) => (!a || when(b) > when(a) ? b : a), null);
      while (x && out.length < 12) { out.unshift({id: x.id, quarter: all[when(x)], pinned: !!x.pinned}); const y = x; x = nodes.filter((z) => next.get(z.id).some(([w]) => w === y) && when(z) <= when(y) && !out.some((o) => o.id === z.id)).reduce((a, b) => (!a || when(b) > when(a) ? b : a), null); }
      return out;
    };
    const why = late ? (lastFixed > target ? {kind: 'own', items: pinned.flat().filter((x) => x.at > target).map((x) => x.id)} : reach > target ? {kind: 'order', sequence: sequence()} : {kind: 'units', units: open, quarters: room.slice(0, target + 1).filter((x) => x > 0).length}) : null;
    return {...result, late, why, total, items, nowUnits, closed, first, target, blockers, floor: holds};
  }

  // ---- the plan -----------------------------------------------------------------------------------------------------
  function normalize(D, p) {
    const as = (xs) => new Set([...xs].filter((c) => D.d.known.has(c)).map((c) => countsAs(D, c)));
    const taken = as(p.taken || []), enrolled = new Set([...as(p.enrolled || [])].filter((c) => !taken.has(c))), mine = new Set([...taken, ...enrolled]), pins = {};
    for (const [c, q] of Object.entries(p.pins || {})) { const as = D.d.known.has(c) && countsAs(D, c); if (as && !mine.has(as) && q >= p.start) pins[as] = q; }          // classes the student put in a quarter
    return {majors: p.majors.filter((m) => D.majors.has(m) && D.majors.get(m).sections.length).slice(0, 3), taken, enrolled, mine, addMore: p.addMore ?? null, units: Object.fromEntries(Object.entries(p.units || {}).map(([c, u]) => [countsAs(D, c), u])),
      rejected: (p.rejected || []).filter((c) => !mine.has(c) && !pins[c]), wanted: [...new Set([...Object.keys(pins), ...(p.wanted || []).filter((c) => D.d.known.has(c) && !mine.has(c) && !(p.rejected || []).includes(c))])], pins, loads: {...(p.loads || {})}, waived: new Set(p.waived || []), quick: !!p.quick, tries: 900, prepDone: !!p.prepDone, assumed: new Set(p.assumed || []),
      start: p.start, finish: p.finish || '', maxUnits: p.maxUnits || 18, cap: p.maxUnits === AUTO ? (p.finish ? MOST : USUAL) : p.maxUnits || 18, summer: !!p.summer, objective: p.objective || 'fewest', met: p.met || {}, otherUnits: +p.otherUnits || 0,
      credited: new Set([...as(p.credited || [])].filter((c) => taken.has(c))), skipFull: !!p.skipFull, noSeat: p.noSeat || []};                             // full classes stay in by default: the student may be enrolled
  }

  /* Choose courses. Transfer students can be taken to have finished the lower-division courses their major and its prerequisites need. */
  function choose(D, p, avoid) {
    for (;;) {
      const ch = new Chooser(D, p, avoid).run();
      const done = p.prepDone ? [...ch.picks.values()].filter((x) => numberOf(x.id) < 100 && !x.for.some((w) => w.wanted) && !x.for.every((w) => w.ge)).map((x) => x.id) : [];
      if (done.every((c) => p.taken.has(c))) { for (const [key, x] of ch.picks) if (done.includes(x.id)) ch.picks.delete(key); ch.slots = ch.slots.filter((x) => x.kind !== 'elective'); ch.electives(); return ch; }      // what is left are repeats of the same course
      for (const k of ['taken', 'credited', 'mine', 'assumed']) p[k] = new Set([...p[k], ...done]);
    }
  }

  /* Pick courses and place them. Courses that cannot be placed, and have a substitute, are avoided and the choice is made again. */
  function solve(D, p, avoid) {
    const refused = p.rejected, kept = new Set();
    let ch, s;
    for (let round = 0; round < 14; round++) {
      ch = choose(D, p, avoid);
      const needed = p.rejected.filter((c) => ch.forced.has(c));                                        // refused, but nothing else works: plan as if it had not been refused
      if (needed.length) { needed.forEach((c) => kept.add(c)); p.rejected = refused.filter((c) => !kept.has(c)); continue; }
      s = schedule(D, p, ch);
      const early = unready(D, p, s).filter((c) => !p.waived.has(c));                                    // put in a quarter before its prerequisites fit: the student's call, so do not plan around it
      if (early.length) { early.forEach((c) => p.waived.add(c)); continue; }
      const stuck = [...s.left].filter((x) => x.id && !ch.forced.has(x.id) && !avoid.has(x.id));
      if (!stuck.length) break;
      stuck.forEach((x) => avoid.add(x.id));
    }
    p.rejected = refused;
    return {ch, s, kept, avoid};
  }
  function unready(D, p, s) {
    const have = new Set(p.taken), out = [];
    for (const q of s.out) { const now = new Set(q.row.map(({x}) => x.id).filter(Boolean)); for (const {x} of q.row) if (x.pinned && !E.satisfied(D.d.trees.get(x.id), have, now)) out.push(x.id); now.forEach((c) => have.add(c)); }
    return out;
  }

  /* What a student should know about a class they put in a quarter themselves */
  function pinChecks(D, c, quarter, had, now, clashing) {
    const miss = E.satisfied(D.d.trees.get(c), had, now) ? '' : unmet(D.d.trees.get(c), had), [ok, , prob] = runs(D, c, quarter), out = [];
    if (miss) out.push(`needs ${miss} first`);
    if (D.published[quarter] && !ok) out.push('is not on the published schedule'); else if (!ok) out.push(prob ? `is not expected to run then (${Math.round(100 * prob)}%)` : 'is not expected to run then');
    if (clashing && (lecturesOf(D, c, quarter) || []).length) out.push('clashes with another class of yours');
    return out;
  }

  function plan(D0, profile) {
    const D = withUnits(D0, profile);
    const p = normalize(D, profile), d = D.d;
    let best = solve(D, p, new Set(p.avoid || []));
    /* if the plan ends later than asked, or later than its units need, look for choices that end sooner: swap out courses with a long sequence or a rare quarter */
    const ahead = (a, b) => a.s.left.size - b.s.left.size || a.s.late - b.s.late || a.s.last - b.s.last || a.ch.totals().units - b.ch.totals().units;
    const done = (x) => !x.s.left.size && (p.finish ? !x.s.late : x.s.last <= x.s.floor && x.ch.totals().units <= x.ch.goal());
    const tried = new Set();
    for (let i = 0; i < (p.quick ? 0 : 10) && !done(best); i++) {
      const {ch, s, avoid} = best, free = (x) => x.id && !x.pinned && !x.enrolled && !ch.forced.has(x.id) && !x.for.some((w) => w.wanted) && !tried.has(x.id);
      const tail = s.out.length ? s.out[s.out.length - 1].row.map(({x}) => x) : [], extra = ch.totals().units > ch.goal() ? s.items.filter((x) => x.id && x.for.every((w) => w.ge)) : [];
      const c = [...s.blockers(p.finish ? s.target : s.last - 1), ...tail, ...extra].find(free);
      if (!c) break;
      tried.add(c.id);
      const before = {taken: p.taken, credited: p.credited, mine: p.mine, assumed: p.assumed}, r = solve(D, p, new Set([...avoid, c.id]));
      if (ahead(r, best) < 0) best = r; else Object.assign(p, before);
    }
    const {ch, s, kept} = best;
    const ids = new Set([...p.mine, ...[...ch.picks.values()].map((x) => x.id)]), ge = countGE(D, ch.need, ids), areaOf = new Map();
    for (const [k, list] of Object.entries(ge)) for (const c of list) { if (!areaOf.has(c)) areaOf.set(c, []); areaOf.get(c).push(k); }
    const item = ({x, source, prob}) => {
      if (x.slot) return {key: x.key, slot: x.slot.kind, name: x.slot.name, units: x.units, upper: x.upper, major: x.slot.major};
      const g = d.gpa.get(x.id);
      if (x.enrolled) ch.use.forEach((m, mi) => { for (const k of m.keys()) if (k.endsWith(`|${x.id}`)) x.for.push({major: mi, text: D.majors.get(p.majors[mi]).sections[+k.slice(1).split('|')[0]].name}); });
      return {key: x.key, id: x.id, enrolled: !!x.enrolled, pinned: !!x.pinned, units: x.units, unitsAssumed: !d.units.has(x.id), upper: x.upper, source, prob, gpa: new E.Planner(d).expectedGpa(x.id), range: g ? [g[1], g[2]] : null,
        ge: areaOf.get(x.id) || [], majors: [...new Set(x.for.filter((w) => w.major != null).map((w) => w.major))], why: x.for, unlocks: x.unlocks, required: ch.forced.has(x.id) || kept.has(x.id), rejected: kept.has(x.id)};
    };
    const had = new Set(p.taken);
    const quarters = s.out.map((q) => {
      const items = q.row.map(item), idsNow = items.filter((x) => x.id).map((x) => x.id);
      const times = D.published[q.quarter] ? timetable(D, q.quarter, idsNow, p.skipFull) || timetable(D, q.quarter, items.filter((x) => x.id && !x.enrolled && !x.pinned).map((x) => x.id), p.skipFull) || new Map() : null;
      for (const x of items) if (x.id) { x.fill = D.fill[x.id] || null; if (times) { x.lecture = times.get(x.id) || ((x.enrolled || x.pinned) && (lecturesOf(D, x.id, q.quarter) || [])[0]) || null; x.full = !x.enrolled && isFull(D, x.id, q.quarter); } }
      const own = items.filter((x) => x.pinned || x.enrolled), clashing = D.published[q.quarter] && own.length > 1 && !timetable(D, q.quarter, own.map((x) => x.id), false);
      for (const x of items) if (x.pinned) x.checks = pinChecks(D, x.id, q.quarter, had, new Set(idsNow), clashing);
      idsNow.forEach((c) => had.add(c));
      return {quarter: q.quarter, units: q.units, items};
    }), t = ch.totals();
    const counted = [...p.enrolled].filter(countsForDegree).reduce((a, c) => a + E.unitsOf(d, c), 0), gpaUnits = quarters.flatMap((q) => q.items).filter((x) => x.gpa);
    const shared = [];
    for (let i = 0; i < p.majors.length; i++) for (let j = i + 1; j < p.majors.length; j++) shared.push({a: i, b: j, units: ch.sharedUnits(i, j), courses: [...ch.upperUse[i]].filter((c) => ch.upperUse[j].has(c)).map(base)});
    return {profile: p, settled: s.closed, quarters, unplaced: [...s.left].map((x) => x.id || x.slot.name), finish: quarters.length ? quarters[quarters.length - 1].quarter : p.start, late: s.late, why: s.why,
      totals: {...t, goal: ch.goal(), upperGoal: RULES.upper, planned: s.total, enrolled: counted, taken: t.units - s.total - counted}, ge: {need: ch.need, got: ge, full: geRules(D, p.majors)}, cert: ch.cert.map((m) => Object.fromEntries(m)),
      todo: ch.todo.map((x) => [...new Set(x)]), shared, gpa: gpaUnits.length ? gpaUnits.reduce((a, x) => a + x.gpa * x.units, 0) / gpaUnits.reduce((a, x) => a + x.units, 0) : null,
      residence: ch.upperUse.map((u) => [...u].reduce((a, c) => a + (p.credited.has(c) ? 0 : E.unitsOf(d, base(c))), 0))};
  }

  /* Changes that would let a late plan finish on time. Each one is tried by planning with it. */
  function ways(D, profile) {
    const out = [], heaviest = (r) => Math.max(0, ...r.quarters.map((q) => (q.items.every((x) => x.enrolled || x.pinned) ? 0 : q.units)));
    const now = normalize(D, profile), open = now.enrolled.size && now.loads[now.start] === undefined && !now.addMore, attempt = (patch) => { const r = plan(D, {...profile, ...patch}); if (!r.late && !r.unplaced.length) out.push({patch, most: heaviest(r), quarters: r.quarters.length}); return !r.late; };
    if (!profile.finish) return out;
    const units = now.cap < MOST ? [{}, {maxUnits: AUTO}] : [{}], more = open ? [{}, {addMore: true}] : [{}], summer = now.summer ? [{}] : [{}, {summer: true}];
    for (const m of more) for (const s of summer) for (const u of units) {
      const patch = {...m, ...s, ...u}, keys = Object.keys(patch);
      if (!keys.length || (keys.length > 1 && out.some((o) => Object.keys(o.patch).every((k) => patch[k] === o.patch[k])) && !(keys.includes('maxUnits') && keys.length === 2))) continue;
      if (u.maxUnits && out.some((o) => !o.patch.maxUnits && Object.keys(o.patch).every((k) => patch[k] === o.patch[k]))) continue;          // already works without more units
      attempt(patch);
    }
    return out.sort((a, b) => Object.keys(a.patch).length - Object.keys(b.patch).length || a.most - b.most).filter((o, i, all) => !all.slice(0, i).some((b) => b.most <= o.most && Object.keys(b.patch).every((k) => k in o.patch))).slice(0, 4);
  }

  // ---- schedule risk ------------------------------------------------------------------------------------------------
  /* Draw which courses run in each future quarter, follow the plan until a major course does not run, then replan from there.
     General education and elective courses can be swapped, so only major courses and their prerequisites count as misses. */
  function simulate(D, profile, {samples = 200, seed = 1, onProgress = null} = {}) {
    const p0 = plan(D, profile), d = D.d;
    if (!check(D, p0).valid) return {feasible: false};
    const random = E.rng(seed), target = p0.profile.finish && !p0.late ? p0.profile.finish : p0.finish, horizon = quartersFrom(p0.profile.start, HORIZON, true);
    const index = (q) => E.quarterIndex(q), core = (x) => x.id && !x.enrolled && !(x.why.every((w) => w.ge) || (x.why.some((w) => w.wanted) && !x.majors.length));
    const chance = (c, q) => {
      const [ok, src, pr] = runs(D, c, q);
      if (D.published[q]) return ok ? 1 : 0;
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
      const D2 = {...D, published: {}, real: {knows: (c) => chance(c, horizon[horizon.length - 1]) !== null, ever: (c) => horizon.some((q) => draw(c, q)), runs: (c, q) => [!!draw(c, q), 'drawn', 1]}};
      const taken = new Set(p0.profile.taken);
      let finish = p0.finish, missed = [];
      for (const q of p0.quarters) {
        missed = q.items.filter((x) => core(x) && draw(x.id, q.quarter) === false);
        if (missed.length) {
          const out = new Set(missed.map((x) => x.id)), p2 = plan(D2, {...p0.profile, quick: true, maxUnits: p0.profile.cap, pins: Object.fromEntries(Object.entries(p0.profile.pins).filter(([c]) => !out.has(c))), taken, enrolled: q.quarter === p0.profile.start ? p0.profile.enrolled : [], start: q.quarter, finish: index(target) >= index(q.quarter) ? target : ''});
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
    const x = where.items.find((i) => i.key === key), before = new Set(p.taken), inPlan = new Set(p.mine);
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
      .map((c) => ({id: c, ready: E.satisfied(d.trees.get(c), before, inPlan), runs: runs(D, c, where.quarter)[0], full: isFull(D, c, where.quarter), fill: D.fill[c] || null, known: strong(D, c), gpa: d.gpa.get(c) ? d.gpa.get(c)[0] : null, size: tags(D, c).n || 0}))
      .map((o) => ({...o, rank: (o.ready ? 0 : 40) + (o.runs ? 0 : 15) + (o.full ? 12 : 0) + (o.known ? 0 : 30) + (isHonors(o.id) || isSolo(o.id) ? 20 : 0) - 4 * Math.log10(1 + o.size) - (x.slot === 'elective' && home.has(subjectOf(o.id)) ? 6 : 0) + (x.slot === 'elective' ? 3 * Math.abs(E.unitsOf(d, o.id) - x.units) : 0) - (p.objective === 'gpa' && o.gpa ? 10 * (o.gpa - 3) : 0)}))
      .sort((a, b) => a.rank - b.rank || cmp(a.id, b.id)).slice(0, limit);
  }

  /* What is still missing from a prerequisite tree, in words */
  function unmet(n, have) {
    if (!n || E.satisfied(n, have, have)) return '';
    if (n.course) return n.course;
    const parts = [...new Set(n.args.map((x) => (n.op === 'AND' ? unmet(x, have) : x.course || (x.op ? unmet(x, have) : ''))).filter(Boolean))];
    const s = n.op === 'AND' ? parts.join(' and ') : parts.length > 4 ? `${parts.slice(0, 4).join(', ')} or others` : parts.join(' or ');
    return parts.length > 1 && n.op === 'OR' ? `(${s})` : s;
  }

  /* Every class of a quarter, with what it would count for and anything that may stand in the way. Nothing is hidden: the student may know
     better than the catalog, and may already be enrolled. */
  function next(D0, profile, quarter, scope = 'major') {
    const D = withUnits(D0, profile), p = normalize(D, {...profile, rejected: []});
    if (p.prepDone) choose(D, p, new Set());
    const ch = new Chooser(D, p, new Set()), mine = new Set(), need = geRules(D, p.majors, p.met), got = countGE(D, need, p.mine);
    const walk = (n) => { (n.pool || []).forEach((c) => mine.add(c)); (n.slots || []).forEach((x) => x.forEach((c) => mine.add(c))); (n.items || n.options || []).forEach(walk); };
    for (const id of p.majors) for (const s of D.majors.get(id).sections) s.items.forEach(walk);
    const open = Object.keys(need).filter((k) => need[k] > got[k].length), fills = (c) => open.filter((k) => (tags(D, c).g || []).includes(k) || (tags(D, c).s || []).includes(k) || (k === 'EUR_NWC' && (tags(D, c).s || []).some((s) => s === 'EUR' || s === 'NWC')));
    const all = D.published[quarter] ? Object.keys(D.published[quarter]) : [...D.d.catalog].filter((c) => { const r = runs(D, c, quarter); return D.live(c) && r[0] && r[1] !== 'assumed'; });
    return all.map((c) => ({id: c, as: countsAs(D, c)})).filter(({as}) => !p.mine.has(as)).map(({id, as}) => ({id, major: mine.has(id) || mine.has(as), fills: fills(as)}))
      .filter((x) => (scope === 'major' ? x.major : scope === 'ge' ? x.fills.length : true)).map((x) => {
        const t = D.d.trees.get(x.id), miss = unmet(t, p.taken), only = !x.major && !ch.open(x.id), over = (tags(D, x.id).x || []).filter((c) => p.mine.has(c));
        const checks = [...(miss ? [`Needs ${miss}`] : []), ...(only ? ['Open to some majors only'] : []), ...(over.length ? [`No extra credit after ${over[0]}`] : []), ...(numberOf(x.id) >= 200 ? ['Graduate course'] : [])];
        const run = runs(D, x.id, quarter);
        return {...x, checks, notes: [...new Set(E.conditions(t))].filter((s) => !/no longer offered/.test(s)), prob: run[2], lectures: lecturesOf(D, x.id, quarter), full: isFull(D, x.id, quarter), fill: D.fill[x.id] || null};
      }).sort((a, b) => (a.checks.length > 0) - (b.checks.length > 0) || b.fills.length - a.fills.length || cmp(a.id, b.id));
  }

  // ---- checking a plan -----------------------------------------------------------------------------------------------
  /* Re-checks a finished plan without using the planner: order, offerings, caps, every major requirement against the plan's own list of which
     course meets what, the sharing limit, general education and units. */
  function check(D0, plan) {
    const D = withUnits(D0, plan.profile);
    const d = D.d, p = plan.profile, errors = [], have = new Set(p.taken), count = new Map([...p.taken].map((c) => [c, 1]));
    const firstIds = new Set(((plan.quarters[0] || {}).quarter === p.start ? plan.quarters[0].items : []).filter((x) => x.enrolled).map((x) => x.id));
    for (const c of p.enrolled) if (!firstIds.has(c)) errors.push(`${c}: enrolled, but missing from ${p.start}`);
    let units = p.otherUnits, upper = 0;
    const tally = (id, u) => { if (!id || countsForDegree(id)) { units += u; } };
    for (const c of p.taken) if (!p.credited.has(c)) { tally(c, E.unitsOf(d, c)); if (isUpper(c)) upper += E.unitsOf(d, c); }
    let prev = '';
    for (const q of plan.quarters) {
      if (prev && E.quarterIndex(q.quarter) <= E.quarterIndex(prev)) errors.push(`${q.quarter}: quarters out of order`);
      prev = q.quarter;
      if (E.quarterIndex(q.quarter) < E.quarterIndex(p.start)) errors.push(`${q.quarter}: before the start quarter`);
      if (q.quarter[4] === '3' && !p.summer && !p.loads[q.quarter] && !q.items.every((x) => x.id && (x.pinned || summerOnly(D, x.id)))) errors.push(`${q.quarter}: summer not allowed`);
      const now = new Set(q.items.filter((x) => x.id).map((x) => x.id));
      let u = 0;
      const own = (x) => x.enrolled || x.pinned, settled = q.items.filter(own).map((x) => x.id);
      for (const x of q.items) if (x.pinned && p.pins[x.id] !== q.quarter) errors.push(`${q.quarter}: ${x.id} belongs in ${p.pins[x.id]}`);
      for (const x of q.items) {
        if (!own(x)) u += x.units; tally(x.id, x.units); if (x.id ? isUpper(x.id) : x.upper) upper += x.units;
        if (!x.id) continue;
        if (own(x)) { count.set(x.id, (count.get(x.id) || 0) + 1); continue; }                            // the student's own choice, not a suggestion
        if (x.key === x.id && have.has(x.id)) errors.push(`${q.quarter}: ${x.id} repeated`);
        for (const y of now) if (y !== x.id && needsHeadStart(D, x.id, y) && !conditionsOn(d, x.id, y)) errors.push(`${q.quarter}: ${x.id} earns no credit alongside ${y}`);
        if (!D.live(x.id)) errors.push(`${q.quarter}: ${x.id} is dormant`);
        if (p.rejected.includes(x.id) && !x.required) errors.push(`${q.quarter}: ${x.id} was rejected`);
        if (!E.satisfied(d.trees.get(x.id), have, now)) errors.push(`${q.quarter}: prerequisites of ${x.id} not met`);
        if (!runs(D, x.id, q.quarter)[0]) errors.push(`${q.quarter}: ${x.id} not expected to run`);
        count.set(x.id, (count.get(x.id) || 0) + 1);
      }
      if (u && u + q.items.filter(own).reduce((a, x) => a + x.units, 0) > (p.loads[q.quarter] ?? p.cap) + 1e-9) errors.push(`${q.quarter}: over the unit cap`);
      if (D.published[q.quarter]) {
        const mineFits = timetable(D, q.quarter, settled, false);
        if (now.size > settled.length && !timetable(D, q.quarter, [...now].filter((c) => mineFits || !settled.includes(c)), p.skipFull)) errors.push(`${q.quarter}: lecture times clash`);
        for (const c of now) if (p.noSeat.includes(`${c}|${q.quarter}`)) errors.push(`${q.quarter}: no seat in ${c}`);
        for (const c of now) if (!settled.includes(c) && p.skipFull && isFull(D, c, q.quarter) && !p.wanted.includes(c)) errors.push(`${q.quarter}: ${c} is full`);
      }
      now.forEach((c) => have.add(c));
    }
    for (const c of Object.keys(p.pins)) if (!plan.quarters.some((q) => q.items.some((x) => x.id === c && x.pinned))) errors.push(`${c}: missing from ${p.pins[c]}`);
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
          if ((count.get(b) || 0) < i && !p.assumed.has(b)) return false;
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

  const Degree = {AUTO, USUAL, load, ways, countsForDegree, withUnits, countsAs, findCourses, plan, check, alternatives, simulate, next, geRules, countGE, RULES, AREAS, SPECIAL, base, isUpper, subjectOf, numberOf, tags, runs, quartersFrom, isOpen, isFull, lecturesOf, usuallyFills, timetable};
  if (typeof module !== 'undefined' && module.exports) module.exports = Degree; else root.Degree = Degree;
})(typeof self !== 'undefined' ? self : this);
