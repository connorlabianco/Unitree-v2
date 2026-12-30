// Dependency-free smoke test of the actual generated dashboard script.
// This exercises data/filter rendering through a minimal DOM, not browser layout.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const html = readFileSync(process.argv[2], "utf8");
const payload = html.match(/<script id="data" type="application\/json">([\s\S]*?)<\/script>/)[1];
const script = html.match(/<script>\s*("use strict";[\s\S]*?)<\/script>/)[1];
class Element {
  constructor(tag) { this.tag=tag; this.children=[]; this.textContent=""; this.style={}; this.events={}; }
  get value() { return this._value ?? this.children[0]?.value ?? ""; }
  set value(v) { this._value=v; }
  append(el) { this.children.push(el); }
  replaceChildren() { this.children=[]; }
  addEventListener(event, fn) { this.events[event]=fn; }
}
const elements = Object.fromEntries(
  ["data","date","term","subject","level","cards","fillbars","historybars","historysummary","pressure"]
    .map(id=>[id,new Element(id)])
);
elements.data.textContent=payload;
const document = {createElement: tag=>new Element(tag),getElementById:id=>elements[id]};
vm.runInNewContext(script,{document});
const data=JSON.parse(payload);
const term=data.terms[0].quarter_code;
const rows=data.capacity.filter(r=>r.quarter_code===term);
const sum=(a,k)=>a.reduce((s,r)=>s+r[k],0);
const values=()=>elements.cards.children.map(x=>x.children[1].textContent);
assert.equal(values()[0],sum(rows,"course_offerings").toLocaleString("en-US"));
assert.equal(values()[2],sum(rows,"fully_blocked_offerings").toLocaleString("en-US"));
assert.equal(values()[3],sum(rows,"open_reported_seats").toLocaleString("en-US"));
assert.equal(values()[1],(sum(rows,"enrollments_with_capacity")*100/sum(rows,"reported_seats")).toFixed(1)+"%");
assert.equal(elements.pressure.children.length,Math.min(25,data.pressure.filter(r=>r.quarter_code===term&&r.all_full_or_closed===1).length));
const subject=rows[0].subject_code;
elements.subject.value=subject;
elements.subject.events.change();
assert.equal(values()[0],sum(rows.filter(r=>r.subject_code===subject),"course_offerings").toLocaleString("en-US"));
assert.equal(elements.fillbars.children.length,1);
elements.level.value=rows[0].level_band;
elements.level.events.change();
assert.equal(values()[0],sum(rows.filter(r=>r.subject_code===subject&&r.level_band===rows[0].level_band),"course_offerings").toLocaleString("en-US"));
elements.subject.value="NOT A REAL SUBJECT";
elements.subject.events.change();
assert.equal(values()[0],"0");
assert.equal(values()[1],"—");
assert.match(elements.pressure.children[0].children[0].textContent,/No full or closed/);
console.log("Dashboard JS: initial KPIs, filters, counts and empty state passed");
