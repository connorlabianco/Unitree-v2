// Dependency-free DOM smoke test for the actual public dashboard JS.
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const html=fs.readFileSync(new URL("../analytics/public/index.html",import.meta.url),"utf8");
const script=html.match(/<script>([\s\S]*?)<\/script>/)[1];
class Element {
  constructor(){this.children=[];this.events={};this.style={};this.hidden=true;this.textContent="";this.clientWidth=400;this.clientHeight=210;}
  get value(){return this._value??this.children[0]?.value??"";}
  set value(v){this._value=v;}
  get options(){return this.children;}
  append(...els){this.children.push(...els);}
  replaceChildren(){this.children=[];}
  addEventListener(name,fn){this.events[name]=fn;}
  getContext(){return new Proxy({}, {get:()=>()=>{},set:()=>true});}
}
const ids=[...html.matchAll(/id="([^"]+)"/g)].map(x=>x[1]);
async function boot(historical){
  const e=Object.fromEntries(ids.map(x=>[x,new Element()]));
  const data={dates:["2026-12-17"],observations:[{snapshot_date:"2026-12-17",quarter_code:"20271",subject_code:"CMPSC",offerings:1,enrolled:8,seats:10,comparable:8,blocked:0,open_seats:2}],historical};
  await vm.runInNewContext(script,{document:{getElementById:id=>e[id],createElement:()=>new Element()},
    window:{devicePixelRatio:1,addEventListener(){}},Option:class{constructor(t,v){this.textContent=t;this.value=v;}},
    fetch:async()=>({ok:true,json:async()=>data})});
  return e;
}
const history={as_of:"2026-12-30",quarters:["20261","20262"],subjects:[{subject:"CMPSC",courses:1,usually_full:0},{subject:"MATH",courses:1,usually_full:1}],
  observations:[{quarter:"20261",subject:"CMPSC",observed:1,full:0,enrolled:8,seats:10},{quarter:"20262",subject:"CMPSC",observed:1,full:1,enrolled:10,seats:10},{quarter:"20261",subject:"MATH",observed:1,full:1,enrolled:10,seats:10},{quarter:"20262",subject:"MATH",observed:1,full:1,enrolled:10,seats:10}]};
const e=await boot(history);
const metrics=()=>e["hist-metrics"].children.map(x=>x.children[1].textContent);
assert.equal(e.historical.hidden,false);
assert.deepEqual(metrics(),["4","3","75.0%","2","1"]);
assert.equal(e["hist-bars"].children.length,2);
e["hist-subject"].value="CMPSC";e["hist-subject"].events.change();
assert.deepEqual(metrics(),["2","1","50.0%","1","0"]);
e["hist-quarter"].value="20261";e["hist-quarter"].events.change();
assert.deepEqual(metrics(),["1","0","0.0%","10","8"]);
assert.equal(e.metrics.children[0].children[1].textContent,"1");
const old=await boot(null);assert.equal(old.historical.hidden,true);
console.log("Historical dashboard DOM smoke test passed: initial, subject and quarter filters, missing history.");
