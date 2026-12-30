"""Generate a standalone, offline preview of the capacity and historical BI report."""
from __future__ import annotations

import json
from pathlib import Path

HTML = """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>UniTree | Capacity analytics</title>
<style>
:root{color-scheme:light;font-family:system-ui,sans-serif;color:#172f39;background:#f3f7f6}
*{box-sizing:border-box}body{margin:0}main{max-width:1200px;margin:auto;padding:32px 24px 64px}
header{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;flex-wrap:wrap}
h1{font-size:clamp(27px,4vw,40px);margin:0;letter-spacing:-1.2px}h2{font-size:19px;margin:0 0 14px}
p{margin:8px 0;line-height:1.5;color:#526970}.source{font-size:13px;color:#526970}
.filters{display:flex;flex-wrap:wrap;gap:12px;margin:26px 0 18px}
label{display:grid;gap:5px;font-size:12px;font-weight:600;color:#526970}
select{font:inherit;font-size:14px;padding:9px 12px;min-width:140px;border:1px solid #c5d3d2;border-radius:7px;background:#fff;color:#172f39}
.cards{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}
.card,.panel{background:#fff;border:1px solid #d9e4e1;border-radius:12px;padding:18px;min-width:0}
.kpi{font-size:clamp(24px,3vw,32px);font-weight:700;letter-spacing:-1px;font-variant-numeric:tabular-nums}
.label{font-size:13px;color:#526970}.note{font-size:12px;color:#526970;line-height:1.5;margin-top:7px}
.panels{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin:18px 0}
.panel.wide{margin-top:15px}.barrow{display:grid;grid-template-columns:90px 1fr 75px;gap:10px;align-items:center;font-size:13px;margin:12px 0}
.track{background:#eaf0ef;height:13px;border-radius:4px;overflow:hidden}.bar{height:100%;background:#237b71;border-radius:4px}
.num{text-align:right;font-variant-numeric:tabular-nums}.scroll{overflow:auto}table{width:100%;border-collapse:collapse;font-size:13px;text-align:left;white-space:nowrap}
th,td{padding:10px 9px;border-bottom:1px solid #e4eaea}th{font-size:12px;color:#576f75;font-weight:600}
.tag{background:#ffedcf;color:#82510c;padding:3px 7px;border-radius:5px;font-size:11px;font-weight:600}
footer{border-top:1px solid #d9e4e1;margin-top:26px;padding-top:15px;font-size:12px;color:#526970}
@media(max-width:800px){.cards{grid-template-columns:repeat(2,minmax(0,1fr))}.panels{grid-template-columns:1fr}}
</style></head>
<body><main>
<header><div><h1>Course capacity analytics</h1><p>UniTree · Published schedule and historical fill</p></div><div class="source">Schedule captured <strong id="date"></strong></div></header>
<div class="filters">
<label>Published quarter<select id="term"></select></label>
<label>Subject<select id="subject"></select></label>
<label>Course level<select id="level"><option value="">All levels</option><option value="lower">Lower division</option><option value="upper">Upper division</option><option value="grad">Graduate</option><option value="unknown">Unknown</option></select></label>
</div>
<div class="cards" id="cards"></div>
<div class="panels">
<section class="panel"><h2>Enrollment fill by subject</h2><p class="note">Top 10 subjects by reported capacity. Weighted by seats; excludes enrollment on zero-capacity lectures.</p><div id="fillbars"></div></section>
<section class="panel"><h2>Historical fill pressure</h2><p class="note">Past observations, not governed by the published-quarter filter. Top 10 by observed course-quarters.</p><div id="historybars"></div><p id="historysummary"></p></section>
</div>
<section class="panel wide"><h2>Full or closed course offerings</h2><p class="note">Ranked by known downstream prerequisite references, then enrolled seats. References can include alternatives; not all are mandatory prerequisites.</p>
<div class="scroll"><table><thead><tr><th>Course</th><th>Title</th><th>Enrollment</th><th>Reported seats</th><th>Fill</th><th>Past full</th><th>Downstream refs</th><th>Capacity data</th></tr></thead><tbody id="pressure"></tbody></table></div></section>
<footer>Unofficial planning analytics. Enrollment counts are occupied registrations, not unique students or unmet demand. Open reported seats are not a guarantee of eligibility. Historical data is a summary: no per-quarter time series is available. Source: existing UniTree public export; no student-level, instructor or meeting data used.</footer>
</main>
<script id="data" type="application/json">__DATA__</script>
<script>
"use strict";
const data=JSON.parse(document.getElementById("data").textContent);
const $=id=>document.getElementById(id);
const n=x=>x==null?"—":Number(x).toLocaleString("en-US");
const p=x=>x==null?"—":(100*x).toFixed(1)+"%";
const sum=(a,k)=>a.reduce((s,r)=>s+r[k],0);
const ratio=(a,b)=>b?a/b:null;
function add(parent,tag,txt,cls){const el=document.createElement(tag);if(txt!=null)el.textContent=txt;if(cls)el.className=cls;parent.append(el);return el}
function option(sel,val,txt){let x=add(sel,"option",txt);x.value=val}
$("date").textContent=data.as_of;
for(const t of data.terms)option($("term"),t.quarter_code,t.quarter_label);
option($("subject"),"","All subjects");
for(const s of [...new Set([...data.capacity,...data.history].map(r=>r.subject_code))].sort())option($("subject"),s,s);
function bar(parent,label,value){const r=add(parent,"div",null,"barrow");add(r,"span",label);const track=add(r,"div",null,"track");const b=add(track,"div",null,"bar");b.style.width=Math.min(100,Math.max(0,(value??0)*100))+"%";add(r,"span",p(value),"num")}
function bySubject(rows,sortField){let m=new Map();for(const row of rows){let group=m.get(row.subject_code)||[];group.push(row);m.set(row.subject_code,group)}
return [...m.entries()].sort((a,b)=>sum(b[1],sortField)-sum(a[1],sortField)||a[0].localeCompare(b[0])).slice(0,10)}
function update(){
 const term=$("term").value, subj=$("subject").value, level=$("level").value;
 const matches=r=>(!subj||r.subject_code===subj)&&(!level||r.level_band===level);
 const cap=data.capacity.filter(r=>r.quarter_code===term&&matches(r)), hist=data.history.filter(matches);
 const cards=[["Course offerings",n(sum(cap,"course_offerings")),"Distinct course–quarter rows"],
 ["Weighted seat fill",p(ratio(sum(cap,"enrollments_with_capacity"),sum(cap,"reported_seats"))),n(sum(cap,"reported_seats"))+" reported seats"],
 ["Full or closed",n(sum(cap,"fully_blocked_offerings")),"Every primary lecture full or closed"],
 ["Reported open seats",n(sum(cap,"open_reported_seats")),n(sum(cap,"zero_capacity_lectures"))+" lectures with zero reported seats"]];
 $("cards").replaceChildren();for(const [label,value,note] of cards){const c=add($("cards"),"div",null,"card");add(c,"div",label,"label");add(c,"div",value,"kpi");add(c,"div",note,"note")}
 $("fillbars").replaceChildren();for(const [key,rs] of bySubject(cap,"reported_seats"))bar($("fillbars"),key,ratio(sum(rs,"enrollments_with_capacity"),sum(rs,"reported_seats")));
 if(!cap.length)add($("fillbars"),"p","No published offerings for these filters.");
 $("historybars").replaceChildren();for(const [key,rs] of bySubject(hist,"observed_course_quarters"))bar($("historybars"),key,ratio(sum(rs,"full_course_quarters"),sum(rs,"observed_course_quarters")));
 $("historysummary").textContent=n(sum(hist,"usually_full_courses"))+" of "+n(sum(hist,"courses_with_history"))+" courses usually filled (at least 2 observations, at least two-thirds full).";
 const blocked=data.pressure.filter(r=>r.quarter_code===term&&r.all_full_or_closed===1&&matches(r))
 .sort((a,b)=>(b.transitive_dependents??-1)-(a.transitive_dependents??-1)||b.enrolled_total-a.enrolled_total||a.course_id.localeCompare(b.course_id));
 $("pressure").replaceChildren();
 for(const r of blocked.slice(0,25)){const tr=add($("pressure"),"tr");for(const value of [r.course_id,r.title||"—",n(r.enrolled_total),n(r.reported_seats),p(r.weighted_fill_rate),r.observed_quarters!=null?r.full_quarters+"/"+r.observed_quarters:"—",n(r.transitive_dependents)])add(tr,"td",value);const td=add(tr,"td");if(r.zero_capacity_lectures)add(td,"span","Zero capacity","tag");else td.textContent="Reported"}
 if(!blocked.length){const td=add(add($("pressure"),"tr"),"td","No full or closed offerings for these filters.");td.colSpan=8;}
}
for(const id of ["term","subject","level"])$(id).addEventListener("change",update);update();
</script></body></html>
"""


def render(con, path: Path, as_of: str):
    def rows(table, order):
        return [dict(r) for r in con.execute(f"SELECT * FROM {table} ORDER BY {order}")]
    data = dict(as_of=as_of, terms=rows("dim_term", "quarter_code"),
                capacity=rows("v_capacity_by_subject", "quarter_code, subject_code, level_band"),
                history=rows("v_history_by_subject", "subject_code, level_band"),
                pressure=rows("v_course_pressure", "quarter_code, course_id"))
    # The JSON is inside an HTML script element. Escape tag delimiters even in text fields.
    payload = json.dumps(data, separators=(",", ":"), ensure_ascii=True, allow_nan=False).replace("<", "\\u003c")
    path.write_text(HTML.replace("__DATA__", payload), encoding="utf-8")
