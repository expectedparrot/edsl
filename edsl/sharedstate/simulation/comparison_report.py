"""Standalone paired-trial explorer. Only declared outcomes and controls are embedded."""

import json
import shlex


def render(comparison):
    # Encode labels and seed IDs as text (the JS number type loses large seed IDs).
    # IDs into the cell table keep baseline arrays shared across comparisons.
    h = comparison.hypothesis
    data = comparison.to_dict()
    cells = [c["levels"] for c in data["models"][0]["cells"]]
    index = {tuple(c.values()): i for i, c in enumerate(cells)}
    entries = []
    for row in comparison.summaries():
        if row["model"] == comparison.reference:
            grid = {k: [v] for k, v in row["fixed"].items()}
            grid[comparison.treatment] = [comparison.baseline, row["level"]]

            def position(value):
                levels = {**row["fixed"], comparison.treatment: value}
                return index[tuple(levels[k] for k in h.vary)]

            entries.append(
                dict(
                    outcome=row["outcome"],
                    level=str(row["level"]),
                    grid=shlex.quote(
                        json.dumps(grid, allow_nan=False, separators=(",", ":"))
                    ),
                    fixed=", ".join(f"{k} = {v}" for k, v in row["fixed"].items()),
                    base=position(comparison.baseline),
                    target=position(row["level"]),
                    rows=[],
                )
            )
        entries[-1]["rows"].append(row)
    patterns = {}
    if len(h.measure) > 1:
        for key, ids, row in comparison._pattern_groups():
            patterns.setdefault(index[key], []).append(
                [row["model"], list(row["directions"].items()), ids]
            )
    payload = dict(
        patterns=patterns,
        claim=h.text,
        treatment=comparison.treatment,
        baseline=str(comparison.baseline),
        descriptions=h.descriptions,
        tolerance=comparison.tolerance,
        seeds=[str(seed) for seed in comparison.seeds],
        entries=entries,
        models=[[cell["outcomes"] for cell in m["cells"]] for m in data["models"]],
        history=(
            [[c["rounds"] for c in m["cells"]] for m in data["models"]]
            if data["history"]
            else None
        ),
    )
    content = json.dumps(payload, allow_nan=False, separators=(",", ":")).replace(
        "<", r"\u003c"
    )
    return _PAGE.replace("@@DATA@@", content)


_PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Paired experiments · EDSL</title>
<style>
*{box-sizing:border-box}
:root{--ink:#182a39;--teal:#007c71;--purple:#7051b2;--line:#ced7db;--muted:#4d6271}
body{margin:0 auto;background:#f5f6f5;color:var(--ink);font:15px/1.5 system-ui,sans-serif;max-width:1190px;padding:24px 34px 70px;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
header,.row,.controls,.directions,.nav{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
header{padding-bottom:14px;border-bottom:1px solid #8ca0a9;color:var(--muted)}
header,small,label,th{font-weight:650;letter-spacing:.075em;text-transform:uppercase;font-size:11px}
h1,h2,p{margin:0}h1{font:normal clamp(32px,4vw,53px)/1.09 Georgia,serif;max-width:1000px;letter-spacing:-.026em;margin:24px 0 12px}
h2{font-size:19px;line-height:1.2;letter-spacing:-.025em}
p{color:var(--muted);max-width:840px;margin:8px 0 15px}
.controls{justify-content:flex-start;align-items:flex-end;margin:24px 0}
label{color:var(--muted);max-width:100%}
select,input,button{font:inherit;color:var(--ink);background:white;padding:8px 12px;border:1px solid #a8b7bf;border-radius:7px;cursor:pointer}
select{display:block;max-width:100%;font-size:15px;text-transform:none;letter-spacing:normal;font-weight:500;margin-top:5px}
button:hover,button:focus-visible{outline:2px solid #508ee5;outline-offset:2px}
main{display:grid;grid-template-columns:minmax(0,1.75fr) minmax(290px,1fr);gap:18px;align-items:start}
article,aside,.scroll{background:white;border:1px solid var(--line);border-radius:14px}
article{padding:18px 21px;margin-bottom:14px}
strong{font-size:28px;letter-spacing:-.04em;line-height:1.2}
.bar{display:flex;height:10px;overflow:hidden;border-radius:4px;background:#dae2e6;margin:17px 0 6px}
.directions{gap:6px;justify-content:flex-start}
.directions button{font-size:13px;padding:5px 8px;border:1px solid transparent;background:#f1f4f5}
.directions button[aria-pressed=true]{border-color:currentColor}
button:disabled{cursor:default;color:#62737a;outline:none}
#patterns{margin-top:22px}
#patterns button{display:flex;align-items:center;justify-content:space-between;text-align:left;width:100%;margin:6px 0;gap:8px;font-size:13px}
#patterns button[aria-pressed=true]{border-color:var(--teal);background:#e4f4ee}
#patterns b{white-space:nowrap}
aside{background:var(--ink);color:white;padding:22px;position:sticky;top:12px;min-width:0}
aside p,aside small{color:#bed3e0}aside b{color:#99e9dc}
aside button{background:#2a4153;border-color:#618093;color:white;font-size:13px}
aside select{max-width:155px;color:var(--ink);background:#f0f7fa;margin:0}
.nav{margin:18px 0;gap:7px;justify-content:flex-start}
.sample{padding:12px 0;border-top:1px solid #425765}
.sample .row{font-size:15px;margin-top:4px}
.sample svg{display:block;width:100%;margin:8px 0}
#time{color:white;border-top:1px solid #425765;padding-top:10px}
#time input{width:100%;accent-color:#9ae7da;padding:0;margin:8px 0}
#time label{color:white}.base{color:#fac48d}.target{color:#99e9dc}
[hidden]{display:none!important}
.scroll{overflow:auto;margin:15px 0}
table{border-collapse:collapse;text-align:right;width:100%;white-space:nowrap}
td,th{padding:11px 14px}td{border-top:1px solid var(--line)}td:first-child,th:first-child{text-align:left}
th{color:var(--muted)}footer{font-size:13px;color:var(--muted);max-width:950px}
canvas{width:100%;height:80px;display:block;margin:12px 0 4px;cursor:crosshair}
.note{font-size:12px;color:var(--muted)}.below{margin-top:15px}
summary{cursor:pointer;font-weight:600}pre{white-space:pre-wrap;overflow-wrap:anywhere;padding:15px;background:#fff;border-radius:8px}
@media(max-width:800px){body{padding:15px}main{grid-template-columns:100%;gap:0}aside{position:static;margin-bottom:20px}article{padding:14px}.directions button{font-size:12px;padding:5px}header{font-size:10px}}
</style></head><body>
<header><span>EDSL &nbsp; / &nbsp; Paired experiments</span><span id="size"></span></header>
<h1 id="claim"></h1>
<p id="intro"></p>
<div class="controls">
<label>Outcome<select id="outcome"></select></label>
<label id="fixedLabel">Held fixed<select id="fixed"></select></label>
<label><span id="axis"></span><select id="level"></select></label>
</div>
<main>
<div><div id="cards"></div><p class="note">Each plot orders changes from lowest to highest. Click a plot to select a trial, or choose a group by direction. The dot follows the same seed across models.</p>
<section id="patterns" hidden>
<h2>Which changes happened together?</h2>
<p class="note">Choose a combination to follow those seeds across outcomes. Each trial appears once per model.</p>
<div id="groups"></div></section></div>
<aside>
<small>Individual trial</small>
<h2 id="filter"></h2>
<div class="nav">
<button id="prev" aria-label="Previous trial">←</button>
<select id="seed" aria-label="Trial seed"></select>
<button id="next" aria-label="Next trial">→</button>
</div>
<div id="sample" aria-live="polite"></div>
<div id="time" hidden><label for="round">Inspect round <span id="tick"></span></label>
<input id="round" type="range" value="0" min="0">
<div class="row"><span class="base" id="baselineLabel"></span><span class="target" id="levelLabel"></span></div>
</div>
<p id="note"></p>
<div class="row">
<button id="reset">All seeds</button>
<button id="diverge">Largest disagreement</button>
</div>
</aside>
</main>
<details><summary>Recreate this pair of trials with EDSL</summary>
<p>Use the original plan for each model in place of source.plan.json. This sets the seed and all grid axes and records the history. Verify that the inputs and random draws align. Plans with model calls may incur costs or give different answers on rerun.</p>
<pre id="commands"></pre></details>
<h2 class="below">Average changes and uncertainty</h2>
<div class="scroll"><table>
<thead><tr><th>Model</th><th>Baseline</th><th>Alternative</th><th>Change</th><th>SE</th><th>Vs. first model</th><th>SE of gap</th></tr></thead>
<tbody id="summary"></tbody></table></div>
<footer><p>Each change is the alternative minus the baseline for the same seed. The gap subtracts the first model’s change within each pair. Standard errors (SE) measure Monte Carlo uncertainty across independent seeds. A single pair has no estimated SE.</p>
<p id="limits"></p>
<p>Shared seed IDs only establish the pairing. Check that the simulations align initial conditions and random draws. Differences describe the supplied mechanisms and include indirect effects.</p></footer>
<script type="application/json" id="data">@@DATA@@</script>
<script>
"use strict";
const $=id=>document.getElementById(id);
const d=JSON.parse($("data").textContent),all=d.seeds.map((_,i)=>i);
const colors=["#7051b2","#8295a1","#007c71"],labels=["Lower","Unchanged","Higher"];
const dir=v=>v < -d.tolerance?0:v > d.tolerance?2:1;
const num=x=>x===null?"—":(x===0?"0":Math.abs(x)<0.0001?x.toExponential(2):x.toLocaleString("en-US",{maximumSignificantDigits:6}));
const signed=x=>x>0?"+"+num(x):num(x);
function el(tag,parent,text,cls){const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;parent.append(e);return e}
function fill(id,values){const input=$(id);for(const x of new Set(values))input.add(new Option(x,x))}
let entry,fields,selected=0,indices=all,focus="",limit;
$("claim").textContent=d.claim;
$("size").textContent=d.models.length+" model"+(d.models.length===1?"":"s")+" · "+d.seeds.length.toLocaleString()+" paired seed"+(all.length===1?"":"s");
$("axis").textContent=d.treatment+" · baseline "+d.baseline;
$("limits").textContent="Changes within ±"+num(d.tolerance)+" of zero count as unchanged. This rule affects the direction counts only. The report contains the declared outcomes for individual trials.";
fill("outcome",d.entries.map(e=>e.outcome));fill("fixed",d.entries.map(e=>e.fixed));fill("level",d.entries.map(e=>e.level));
$("fixedLabel").hidden=!$("fixed").value;
$("level").selectedIndex=$("level").options.length-1;
function plot(f){
 const c=f.canvas,w=c.clientWidth,h=80,r=window.devicePixelRatio||1;
 if(!w)return;
 c.width=w*r;c.height=h*r;
 const g=c.getContext("2d");g.scale(r,r);
 const x=i=>6+(w-12)*(all.length===1?.5:i/(all.length-1));
 const y=v=>h/2-(h/2-6)*(v/limit);
 g.fillStyle="#d8dfe4";g.fillRect(0,h/2,w,1);
 const width=Math.min(w,Math.max(1,(w-12)/all.length));
 f.order.forEach((s,i)=>{
  const z=y(f.diff[s]);g.fillStyle=colors[dir(f.diff[s])];
  g.fillRect(x(i)-width/2,Math.min(z,h/2),width,Math.max(1,Math.abs(z-h/2)));
 });
 const mark=x(f.order.indexOf(selected));
 g.fillStyle="#172b3a";g.fillRect(mark-0.6,0,1.2,h);
 g.beginPath();g.arc(mark,y(f.diff[selected]),5,0,Math.PI*2);g.fill();g.lineWidth=2;g.strokeStyle="white";g.stroke();
}
function historyPlots(){
 if(!d.history)return;
 const box=$("time"),slider=$("round");
 box.hidden=false;
 $("baselineLabel").textContent="Baseline · "+d.baseline;
 $("levelLabel").textContent="Alternative · "+entry.level;
 const lines=d.history.map(m=>[entry.base,entry.target].map(k=>m[k][entry.outcome][selected]));
 let low=Infinity,high=-Infinity,last=0;
 for(const pair of lines)for(const line of pair){
   last=Math.max(last,line.length-1);
   for(const v of line){low=Math.min(low,v);high=Math.max(high,v)}
 }
 slider.max=last;
 const x=t=>6+288*t/(last||1),y=v=>high===low?47:86-78*(v-low)/(high-low);
 const containers=[...$("sample").children].map(node=>el("div",node));
 function scrub(){
  const t=Number(slider.value);$("tick").textContent=t+" / "+last;
  lines.forEach((pair,i)=>{
    const box=containers[i];box.replaceChildren();
    const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
    svg.setAttribute("viewBox","0 0 300 94");box.append(svg);
    const shape=(tag,attrs)=>{
      const node=document.createElementNS(svg.namespaceURI,tag);
      Object.entries(attrs).forEach(([k,v])=>node.setAttribute(k,v));
      svg.append(node);
    };
    shape("line",{x1:x(t),x2:x(t),y1:0,y2:94,stroke:"#8fa7b5"});
    const readout=el("div",box,undefined,"row");
    pair.forEach((values,j)=>{
      const color=j?"#99e9dc":"#fac48d";
      const points=values.map((v,t)=>x(t)+","+y(v)).join(" ");
      shape("polyline",{points,stroke:color,fill:"none","stroke-width":j?2:3,"stroke-dasharray":j?"5 3":"none"});
      const end=values.length-1;
      shape("circle",{cx:x(end),cy:y(values[end]),r:3,fill:color});
      if(t<=end)shape("circle",{cx:x(t),cy:y(values[t]),r:4,fill:color,stroke:"#182a39"});
      el("span",readout,t<=end?num(values[t]):"Ended at "+end,j?"target":"base");
    });
  });
 }
 slider.oninput=scrub;scrub();
}
function sample(){
 const area=$("sample");area.replaceChildren();$("seed").value=String(selected);
 fields.forEach(f=>{
  const box=el("div",area,undefined,"sample");
  el("small",box,f.row.model);
  const row=el("div",box,undefined,"row");
  el("span",row,num(f.a[selected])+" → "+num(f.b[selected]));
  el("b",row,signed(f.diff[selected]));
  f.buttons.forEach((button,i)=>button.setAttribute("aria-pressed",focus===f.index+"-"+i));
  plot(f);
 });
 historyPlots();
 $("filter").textContent=focus?indices.length+" matching trials":"All paired trials";
 $("commands").textContent="ep state plan source.plan.json --seed "+d.seeds[selected]+" --repetitions 1 --grid "+entry.grid+" --history -o pair.plan.json\nep state run-plan pair.plan.json --backend rust -o pair.runs.json";
 const group=focus.startsWith("group-");
 for(const b of $("groups").querySelectorAll("button")) b.setAttribute("aria-pressed",focus===b.id);
 $("note").textContent=group?$("seed").selectedIndex+1+" of "+indices.length+" · "+$(focus).firstChild.textContent:focus?$("seed").selectedIndex+1+" of "+indices.length+" · "+fields[Number(focus.split("-")[0])].row.model+" · "+labels[Number(focus.split("-")[1])].toLowerCase():"Switch seeds to follow a different trial across models.";
}
function subset(ids,tag=""){
 indices=ids;focus=tag;
 if(!ids.includes(selected))selected=ids[0];
 const choices=document.createDocumentFragment();
 for(const s of ids)choices.append(new Option("Seed "+d.seeds[s],s));
 $("seed").replaceChildren(choices);
 sample();
}
function render(){
 const previous=entry;
 entry=d.entries.find(e=>e.outcome===$("outcome").value&&e.fixed===$("fixed").value&&e.level===$("level").value);
 const name=entry.outcome;
 const desc=Object.hasOwn(d.descriptions,name)?d.descriptions[name]:name;
 const expectation=entry.rows[0].expected;
 $("intro").textContent=desc+" · "+d.treatment+" changes from "+d.baseline+" to "+entry.level+". "+(expectation?"The study predicts a "+expectation+" value on average.":"Explore the total change without a directional prediction.");
 $("summary").replaceChildren();$("cards").replaceChildren();limit=0;
 fields=entry.rows.map((row,index)=>{
   const a=d.models[index][entry.base][name],b=d.models[index][entry.target][name],diff=b.map((v,i)=>v-a[i]);
   const order=all.slice().sort((i,j)=>diff[i]-diff[j]);
   limit=Math.max(limit,Math.abs(diff[order[0]]),Math.abs(diff[order[order.length-1]]));
   const card=el("article",$("cards")),head=el("div",card,undefined,"row");
   el("h2",head,row.model);el("strong",head,signed(row.change));
   const line=el("div",card,undefined,"row note");el("span",line,num(row.baseline_mean)+" → "+num(row.mean));el("span",line,"Mean change");
   const canvas=el("canvas",card);canvas.setAttribute("aria-label","Sorted changes in "+name+" for "+row.model);
   canvas.onclick=e=>{const i=Math.round((e.offsetX-6)/(canvas.clientWidth-12)*(all.length-1)); selected=order[Math.min(all.length-1,Math.max(i,0))];subset(all)};
   const cap=el("div",card,undefined,"row note");el("span",cap,"Min "+signed(diff[order[0]]));el("span",cap,"Max "+signed(diff[order[order.length-1]]));
   const bar=el("div",card,undefined,"bar"),menu=el("div",card,undefined,"directions");
   const buttons=[row.lower,row.unchanged,row.higher].map((n,i)=>{
     const part=el("div",bar);part.style.width=(100*n/all.length)+"%";part.style.background=colors[i];
     const button=el("button",menu,labels[i]+" "+n.toLocaleString());button.disabled=!n;
     button.style.borderLeft="4px solid "+colors[i];
     button.onclick=()=>{
       const ids=order.filter(s=>dir(diff[s])===i).sort((a,b)=>Math.abs(diff[b])-Math.abs(diff[a]));
       selected=ids[0];subset(ids,index+"-"+i);
     };
     return button;
   });
   if(row.opposite){
     const find=el("button",card,"Inspect largest change against prediction");
     find.onclick=()=>buttons[expectation==="higher"?0:2].click();
   }
   const tr=el("tr",$("summary"));el("td",tr,row.model);
   [row.baseline_mean,row.mean,row.change,row.standard_error,row.difference,row.difference_se].forEach(v=>el("td",tr,num(v)));
   return {a,b,diff,order,canvas,buttons,row,index};
 });
 if(!limit)limit=1;
 $("diverge").hidden=fields.length<2;
 const groups=d.patterns[entry.target]||[];
 $("patterns").hidden=!groups.length;
 $("groups").replaceChildren();
 groups.forEach(([model,changes,ids],i)=>{
   const button=el("button",$("groups"));button.id="group-"+i;
   el("span",button,model+" · "+changes.map(([name,change])=>name+" "+change).join(", "));
   el("b",button,ids.length.toLocaleString()+" / "+all.length.toLocaleString());
   button.onclick=()=>subset(ids,button.id);
 });
 if(previous?.target===entry.target&&focus.startsWith("group-"))subset(indices,focus);
 else subset(all);
}
$("diverge").onclick=()=>{
 let best=-1;
 for(const i of all){const ds=fields.map(f=>f.diff[i]),gap=Math.max(...ds)-Math.min(...ds);if(gap>best){best=gap;selected=i}}
 subset(all);
};
$("reset").onclick=()=>subset(all);
$("seed").onchange=()=>{selected=Number($("seed").value);sample()};
for(const [id,offset] of [["prev",-1],["next",1]])$(id).onclick=()=>{selected=indices[($("seed").selectedIndex+offset+indices.length)%indices.length];sample()};
for(const id of ["level","outcome","fixed"])$(id).onchange=render;
window.onresize=()=>fields.forEach(plot);
render();
</script></body></html>"""
