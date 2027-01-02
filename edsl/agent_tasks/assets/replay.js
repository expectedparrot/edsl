// Show model usage in the comparison view and recorded actions in the player.
let person = 0, position = 0, timer = null;
const active = () => INTERVIEWS[person];
const toolName = (event, result) => {
  const path = event.action?.path;
  if (!path) return title(event.tool) + (result?.error ? " failed" : " tool");
  const verb = {read:"Read",write:"Wrote",edit:"Edited"}[event.tool];
  return (result?.error ? "Failed to " + event.tool : result ? verb : "Requested " + event.tool) + " " + path;
};
function sequence(a) {
  const steps = [{kind:"overview", label:"What happened", t:0}];
  if (Object.keys(a.inputs).length)
    steps.push({kind:"input",label:"Starting files", t:null});
  for(const s of a.stages) {
    steps.push({kind:"question", label:(s.shared ? "Shared · " : "") + stageTitle(s), t:s.start, s});
    for (const e of s.events) {
      const step = {kind:e.event, s, e, t:e.elapsed};
      if (e.event==="tool") {
        step.result = s.events.find(x=>x.event==="tool_result" && x.id===e.id);
        step.label = toolName(e,step.result);
      } else if (e.event==="answered") {
        step.label = s.files.length ? "EDSL saved snapshot" :
          "Answered " + (display(s.answer) ?? "").slice(0,28);
      } else if (e.event==="rejected") step.label="Reply rejected";
      else if (e.event==="correction") step.label="EDSL requested a correction";
      else if (e.event==="failed") step.label="Interview failed";
      else continue;
      steps.push(step);
    }
  }
  return steps;
}
function paragraph(text,cls="") {return make("p",cls,text)}
function snippet(heading, value, cls="") {
  const el=make("div","snippet "+cls);
  el.append(make("div","cap",heading),make("pre","",value));
  return el;
}
function roleMap(a, steps) {
  const map = make("div", "rolemap");
  map.append(make("div", "cap", "Who saw what"));
  const seen = new Set();
  for (const stage of a.stages) {
    const button = make("button", "roleturn");
    const message = stage.deliveries.map(f=>title(f.role)+" → "+f.dest).join("  ·  ");
    const label = stage.setup_failed ? "Setup failed" : !seen.has(stage.role) ? "New workspace" :
      stage.access ? "Resumed workspace" : "Same conversation · tools off";
    button.append(make("strong", "", title(stage.role)),
      make("span", "", title(stage.name)+"  ↗"),
      make("small", "", message || label));
    button.onclick = ()=>jump(steps.findIndex(step=>step.s===stage));
    map.append(button);
    seen.add(stage.role);
  }
  return map;
}
function overview(a, steps, pane) {
  const welcome=make("div","eyebrow","Interview summary · "+secs(a.duration));
  const changes=a.stages.flatMap(s=>s.files);
  const draft=changes[0], final=changes.at(-1);
  const updated=new Set(a.stages.map(s=>s.role)).size===1 && changes.length>1 && changes.every(f=>f.path===draft.path);
  const headline = a.status!=="Complete" ? title(a.name)+" · "+a.status :
    updated ? (final.state==="Changed" ? title(a.name)+" revised "+final.path : title(a.name)+" left "+final.path+" unchanged") :
    title(a.name)+" completed the interview";
  pane.append(welcome,make("h2","",headline));
  if (a.error) pane.append(paragraph("Interview stopped · " + a.error, "note"));
  const usage = a.stages.flatMap(calls);
  const summary = [count(a.stages.length,"question"), count(usage.length,"model call"),
    count(a.stages.flatMap(tools).length,"tool call")];
  const roles = new Set(a.stages.map(s=>s.role));
  if (roles.size > 1) summary.push(count(roles.size, "role"));
  if (a.cost != null) summary.push("$"+a.cost.toFixed(4)+(a.fork ? " allocated cost" : " estimated model cost"));
  pane.append(paragraph(summary.join(" · "), "synopsis"));
  if (!a.fork && updated && final.state==="Unchanged")
    pane.append(paragraph("The agent submitted a revision answer, but the two saved snapshots are identical.","note"));
  if (roles.size > 1) pane.append(roleMap(a, steps));
  else if (!a.inputs || !Object.keys(a.inputs).length)
    pane.append(paragraph("No starting files were selected for preview.","small"));
  for(const [path,text] of Object.entries(a.inputs))
    pane.append(snippet("Starting file · "+path,text,"source"));
  for (const s of a.stages) {
    const block=make("section","recap");
    const index=steps.findIndex(x=>x.s===s);
    const link=make("button","jump",stageTitle(s)+"  ↗");
    link.onclick=()=>jump(index);
    block.append(link);
    transfers(s, block);
    if (s.shared) block.append(make("span","small"," · Shared before fork"));
    if (s.prompt) block.append(paragraph(s.prompt,"instruction"));
    for(const r of s.events.filter(x=>x.event==="rejected")) {
      const note=make("div","note");
      note.append(make("strong","","Rejected reply · "+(s.access?"Tools enabled":"Tools off")),
        paragraph(r.response),paragraph(r.reason,"reason"));
      block.append(note);
    }
    if (s.answer!=null) block.append(paragraph((s.role==="main"?title(a.name):title(s.role))+"   “"+display(s.answer)+"”","said"));
    else block.append(paragraph("No answer was accepted.","small"));
    if (s.files.length && !tools(s).length)
      block.append(paragraph("No tool calls were recorded on this question.","small"));
    for (const f of s.files) block.append(fileBox(f));
    pane.append(block);
  }
}
function evidence(a,steps) {
  const step=steps[position], {s,e,result}=step;
  const pane=byId("evidence");
  pane.replaceChildren();
  if (!position) {
    overview(a,steps,pane);
    return;
  }
  pane.append(make("div","eyebrow",title(a.name)+"   /   "+(s?stageTitle(s):"Setup")+(step.t===null?"":"   /   "+secs(step.t))),
    make("h2","",step.label));
  if(s) {
    const prompt=make("div","brief");
    prompt.append(make("div","cap",s.setup_failed ? "Setup failed" : "EDSL question  ·  "+(s.access?"Tools enabled":"Tools off")),
      paragraph(s.prompt || "Question wording was not captured."));
    pane.append(prompt);
  }
  if(step.kind==="input") {
    for (const [name,text] of Object.entries(a.inputs)) pane.append(snippet(name,text));
    pane.append(paragraph("These files were supplied to "+title(a.name)+" at the start of the interview.","small"));
  } else if(step.kind==="question") {
    if (s.setup_failed) return;
    transfers(s, pane);
    for (const file of s.deliveries) {
      const source = a.stages.find(x=>x.name===file.source);
      const original = source.files.find(x=>x.path===file.path);
      pane.append(snippet("Received · "+file.dest, original.text ?? "Binary file"));
    }
    if (!s.access) pane.append(paragraph("The agent retained the conversation. It could not run commands or reopen files during this question.","note"));
    const prev=a.stages.slice(0,a.stages.indexOf(s)).filter(x=>x.role===s.role).flatMap(prev=>prev.files).at(-1);
    if (prev) pane.append(snippet("Previously saved · "+prev.path,prev.text ?? "Binary file"));
    else if (s.access && s.role==="main") for (const [name,text] of Object.entries(a.inputs)) pane.append(snippet(name,text));
  } else if(step.kind==="tool") {
    if(!e.action) pane.append(paragraph("The log records the tool name only. Its arguments were not captured.","small"));
    if(e.action?.arguments) pane.append(snippet("Tool input",e.action.arguments));
    if(e.action?.content!=null) pane.append(snippet("Content sent to the write tool",e.action.content));
    for (const edit of e.action?.edits ?? []) {
      pane.append(snippet("Original text",edit.oldText,"old"),snippet("Replacement text",edit.newText,"new"));
    }
    if(e.action?.truncated) pane.append(paragraph("The request exceeded the recording limit.","small"));
    if (result?.output) pane.append(snippet("Tool returned",result.output));
    pane.append(paragraph(!result?"No tool result recorded":result.error?"The tool returned an error.":"Tool completed at "+secs(result.elapsed)+".","small"));
  } else if (step.kind==="answered") {
    pane.append(make("div","cap","Accepted answer"),paragraph(display(s.answer) ?? "Answer unavailable","said"));
    if(s.files.length && !tools(s).length) pane.append(paragraph("No tool calls were recorded on this question.","note"));
    for (const f of s.files) {
      const prev=a.stages.slice(0,a.stages.indexOf(s)).filter(x=>x.role===s.role).flatMap(x=>x.files).filter(x=>x.path===f.path).at(-1);
      if(prev) pane.append(snippet("Previously saved · "+prev.path,prev.text ?? "Binary file"));
      pane.append(fileBox(f));
    }
    const next=steps[position+1];
    if(next?.kind==="question") pane.append(paragraph("EDSL continued to "+stageTitle(next.s)+".","small"));
  } else if(step.kind==="rejected") {
    pane.append(make("div","cap","Agent reply"),paragraph(e.response,"said"),paragraph(e.reason,"note"));
  } else if(step.kind==="correction") {
    pane.append(make("div","cap","EDSL sent this message to the same session"),paragraph(e.text,"said"));
  } else pane.append(paragraph(describe(e),"note"));
}
function stop() {
  clearInterval(timer);
  timer=null;
  byId("play").textContent=position===sequence(active()).length-1 ? "↺ Replay" : "▶ Play";
}
function jump(index,automatic=false) {
  const a=active(), steps=sequence(a), last=steps.length-1;
  position=Math.max(0,Math.min(index,last));
  if(!automatic || position===last) stop();
  byId("counter").textContent=position+" / "+last;
  byId("prev").disabled=position===0;
  byId("next").disabled=position===last;
  byId("play").disabled=!last;
  byId("slider").max=last;
  byId("slider").value=position;
  const buttons=byId("steps").querySelectorAll("button");
  buttons.forEach((b,i)=>b.setAttribute("aria-current",String(i===position)));
  const target=buttons[position], rail=byId("steps");
  if(target.offsetTop<rail.scrollTop || target.offsetTop+target.offsetHeight>rail.scrollTop+rail.clientHeight)
    rail.scrollTop=target.offsetTop-rail.clientHeight/2;
  evidence(a,steps);
  const top=byId("replay").getBoundingClientRect().top;
  if(top < -50 || (automatic && top>innerHeight/3)) byId("replay").scrollIntoView({block:"start"});
  byId("timing").textContent="Step through recorded actions with ← and →. Playback uses one step every 2.5 seconds. Times show actual elapsed seconds.";
}
function showPerson(index) {
  person=index;
  const a=active();
  byId("people").replaceChildren(...INTERVIEWS.map((p,i)=>{
    const b=make("button");
    b.append(who(p));
    b.setAttribute("aria-pressed", String(i===person));
    b.onclick=()=>showPerson(i);
    return b;
  }));
  byId("steps").replaceChildren(...sequence(a).map((step,i)=>{
    const button=make("button",step.kind);
    button.append(make("span","",step.label),make("time","",step.t!=null && i ? secs(step.t) : ""));
    button.onclick=()=>jump(i);
    return button;
  }));
  jump(0);
}
function mode(replay) {
  stop();
  byId("comparison").hidden=replay;
  byId("replay").hidden=!replay;
  byId("replayMode").setAttribute("aria-pressed",String(replay));
  byId("compareMode").setAttribute("aria-pressed",String(!replay));
}
byId("prev").onclick=()=>jump(position-1);
byId("next").onclick=()=>jump(position+1);
byId("slider").oninput=e=>jump(+e.target.value);
byId("play").onclick=()=>{
  if(timer) return stop();
  jump(position===sequence(active()).length-1 ? 1 : position+1);
  if(position===sequence(active()).length-1) return;
  byId("play").textContent="Ⅱ Pause";
  timer=setInterval(()=>jump(position+1,true),2500);
};
byId("replayMode").onclick=()=>mode(true);
byId("compareMode").onclick=()=>mode(false);
document.addEventListener("keydown",e=>{
  if(byId("replay").hidden || e.target.matches("select,input") || e.altKey || e.ctrlKey || e.metaKey) return;
  if (["ArrowLeft","ArrowRight"].includes(e.key)) {
    e.preventDefault();jump(position+(e.key==="ArrowLeft"?-1:1));
  }
});
function forkSummary() {
  const groups = new Map();
  INTERVIEWS.forEach((a,i)=>{
    if (!a.fork) return;
    const id = a.fork.checkpoint_id ?? a.fork.parent;
    if (!groups.has(id)) groups.set(id,[]);
    groups.get(id).push({a,i});
  });
  if (!groups.size) return;
  byId("compareMode").textContent = "Compare paths";
  const root = byId("forks");
  root.hidden = false;
  for (const rows of groups.values()) {
    const first = rows[0].a;
    const parent = first.stages.find(s=>s.name===first.fork.after);
    const panel = make("section","panel forkpanel");
    const head = make("div","spread");
    head.append(make("strong","","Shared through “"+title(first.fork.after)+"”"),
      make("span","small","Interview "+(first.fork.parent+1)+" · "+count(rows.length,"continuation")));
    panel.append(head);
    if (parent) {
      const details = [display(parent.answer),...parent.files.map(f=>f.path+" = "+(f.text ?? "Binary").trim())];
      panel.append(make("div","forkbase",details.filter(Boolean).map(x=>x.slice(0,90)).join("   ·   ")));
    }
    const list = make("div","forkgrid");
    for (const {a,i} of rows) {
      const after = a.stages.filter(s=>!s.shared);
      const last = after.at(-1);
      const item = make("button","forkpath");
      const value = a.error ? "Failed" : last ? display(last.answer) ?? "No answer" : "End of survey";
      item.append(make("span","cap",a.fork.branch+"  ↗"),
        make("strong","",value.slice(0,100)),
        make("span","small",a.error || (last ? title(last.name) : "Skipped")));
      const files = after.flatMap(s=>s.files);
      if (files.length) {
        const f = files.at(-1);
        item.append(make("span","small",f.path+" · "+f.state));
      }
      item.onclick=()=>{
        mode(true);
        showPerson(i);
        if (after.length) jump(sequence(a).findIndex(step=>step.s===after[0]));
      };
      list.append(item);
    }
    panel.append(list);
    root.append(panel);
  }
}
forkSummary();
showPerson(0);
