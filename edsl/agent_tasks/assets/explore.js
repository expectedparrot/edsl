const byId = id => document.getElementById(id);
const make = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
};
const title = s => s.charAt(0).toUpperCase() + s.slice(1).replaceAll("_", " ");
const secs = n => n.toFixed(1) + "s";
const count = (n, name) => n.toLocaleString("en") + " " + name + (n === 1 ? "" : "s");
const calls = s => s.events.flatMap(e => e.calls || []);
const tools = s => s.events.filter(e => e.event === "tool");
const display = x => typeof x === "string" ? x : JSON.stringify(x, null, 2);
const stageTitle = s => s.role && s.role !== "main" ? title(s.role) + " · " + title(s.name) : title(s.name);
function transfers(stage, pane) {
  for (const file of stage.deliveries) {
    const item = make("div", "transfer");
    item.append(make("strong", "", title(file.role) + " → " + title(stage.role)),
      make("span", "", file.source + "/" + file.path + " → " + file.dest));
    pane.append(item);
  }
}
let selected;
function who(a) {
  const el = make("span", "who");
  const icon = make("span", "initial", a.name[0].toUpperCase());
  icon.setAttribute("aria-hidden", "true");
  el.append(icon, title(a.name));
  return el;
}
function choose(name, label, cls) {
  const el = make("button", cls, label);
  el.setAttribute("aria-pressed", selected === name);
  el.onclick = () => {
    selected = name;
    render();
    const active = byId("questions").querySelector('[aria-pressed="true"]');
    if (active) active.focus({preventScroll:true});
  };
  return el;
}
function chart(agents, names) {
  const lanes = byId("lanes");
  const max = Math.max(5, Math.ceil(Math.max(...agents.map(a=>a.duration))/5)*5);
  const axis = make("div", "axis"), ticks = make("div", "ticks");
  for (let n=0; n<=5; n++) ticks.append(make("span", "", n*max/5 + "s"));
  axis.append(make("span"), ticks, make("span", "time", "Total"));
  lanes.replaceChildren(axis);
  for (const a of agents) {
    const lane = make("div", "lane"), track = make("div", "track");
    const stages = [{start:0, end:a.stages[0]?.start ?? a.duration}, ...a.stages];
    for (const s of stages) {
      const width = 100*(s.end-s.start)/max;
      const label = s.name ? stageTitle(s) : "Setup";
      const short = s.name ? names.indexOf(s.name)+1 : "S";
      const text = width < (innerWidth < 650 ? 25 : 10) ? short : label;
      const cls = "segment s" + (s.name ? names.indexOf(s.name)%4+1 : 0);
      const el = s.name ? choose(s.name, text, cls) : make("span", cls, text);
      el.replaceChildren(make("span", "", text));
      el.style.left = 100*s.start/max + "%";
      el.style.width = width + "%";
      el.title = title(a.name) + " · " + label + " · " + secs(s.start) + " – " + secs(s.end);
      el.setAttribute("aria-label", el.title);
      track.append(el);
    }
    lane.append(who(a), track, make("span", "time", secs(a.duration)));
    lanes.append(lane);
  }
}
function fileBox(file) {
  const box = make("div", "file"), head = make("div", "filehead");
  head.append(make("span", "", file.path), make("span", "tag" + (file.state==="Unchanged" ? " warn" : ""), file.state));
  const code = make("pre"), diff = file.diff.length > 0;
  const lines = diff ? file.diff : (file.text ?? "Binary file").trimEnd().split("\n");
  for (const line of lines) {
    const style = diff && line.startsWith("+") ? " add" : diff && line.startsWith("-") ? " del" : "";
    code.append(make("span", "line"+style, line));
  }
  box.append(head,code);
  if (diff) {
    const full = make("details");
    full.append(make("summary","","Full file"),make("pre","",file.text));
    box.append(full);
  }
  return box;
}
function describe(e) {
  switch(e.event) {
    case "tool": return title(e.tool) + " " + (e.action?.path ?? "requested");
    case "correction": return e.text;
    case "tool_result": return e.error ? "Tool failed" : "Tool completed";
    case "failed": return "Failed · " + e.error;
    case "answered": return "Answer accepted by EDSL";
    case "rejected": return "Rejected · " + e.reason + " Reply: " + e.response;
    case "model_calls": return e.calls.map(c=>c.stopReason + " (" + (c.input ?? "?") + " in, " +
      (c.output ?? "?") + " out, " + (c.cacheRead ?? "?") + " cached)").join(" → ");
    default: return e.event;
  }
}
function agentCard(a, prompt) {
  const card = make("article","panel"), head = make("div","agenthead"), body = make("div","content");
  const s = a.stages.find(x => x.name === selected);
  const status = make("span", "tag" + (a.status==="Complete" ? "" : " bad"), a.status);
  head.append(who(a),status);
  card.append(head,body);
  if (!s) {
    body.append(make("div", "small", "This question was not reached."));
    return card;
  }
  const stats = make("div", "metrics");
  for (const value of [secs(s.end-s.start), count(calls(s).length,"model call"),
      s.setup_failed ? "Setup failed" : s.access ? count(tools(s).length,"tool call") : "Tools off"]) {
    stats.append(make("span", "", value));
  }
  if (s.role !== "main") body.append(make("div", "label", title(s.role)));
  body.append(stats);
  transfers(s, body);
  if (s.prompt && !prompt) body.append(make("p","",s.prompt));
  for (const e of s.events.filter(e=>e.event==="rejected")) {
    const note = make("div","note");
    note.append(make("strong","", "Attempt " + e.attempt + " rejected"), make("div","",e.response),make("div","",e.reason));
    body.append(note);
  }
  body.append(make("div","label","Agent answer"),make("p","answer",s.answer == null ? "No accepted answer." : display(s.answer)));
  if(s.files.length) {
    body.append(make("div","label","Saved files"));
    for(const file of s.files) body.append(fileBox(file));
  } else {
    body.append(make("p","small",s.access ? "No saved file snapshot." : "No workspace access on this question."));
  }
  const trace = make("details"), list = make("div","trace");
  trace.append(make("summary","", "Event log · " + (s.events.length + 1)),list);
  list.append(make("time","",secs(s.start)),make("span","",s.setup_failed ? "Setup started" : s.access ? "Tools enabled" : "Tools disabled"));
  for(const e of s.events) list.append(make("time","",secs(e.elapsed)),make("span","",describe(e)));
  body.append(trace);
  const runtime = make("details");
  const info = [a.harness, a.sandbox, a.provider, a.model, s.ready.pi && "Pi " + s.ready.pi,
    s.ready.edsl && "EDSL " + s.ready.edsl, s.ready.sandbox_id].filter(Boolean);
  runtime.append(make("summary","","Runtime details"), make("div","small",info.join(" · ")));
  body.append(runtime);
  return card;
}
function render() {
  const agents = INTERVIEWS;
  const stages = agents.flatMap(a=>a.stages);
  const names = [...new Set(stages.map(s=>s.name))];
  if(!names.includes(selected)) selected=names.at(-1);
  const models = [...new Set(agents.map(a=>a.model).filter(Boolean))];
  const where = [...new Set(agents.map(a=>a.harness+" / "+a.sandbox))].join(", ");
  byId("context").textContent = [where,...models].join("   /   ");
  const seen = new Set();
  const unique = agents.flatMap(a=>{
    if (!a.fork) return a.stages;
    const key = a.fork.checkpoint_id ?? a.fork.parent;
    const repeat = seen.has(key);
    seen.add(key);
    return a.stages.filter(s=>!repeat || !s.shared);
  });
  const retries = unique.flatMap(s=>s.events).filter(e=>e.event==="rejected").length;
  byId("summary").textContent = [count(agents.length,seen.size ? "path" : "agent"),count(unique.flatMap(calls).length,"model call"),
    count(unique.flatMap(tools).length,"tool call"), retries + (retries===1 ? " rejected reply" : " rejected replies")].join("   ·   ");
  chart(agents,names);
  byId("questions").replaceChildren(...names.map((n,i)=>{
    const button=choose(n,(i+1)+"  "+title(n),"");
    const failures=unique.filter(s=>s.name===n).flatMap(s=>s.events).filter(e=>e.event==="rejected").length;
    if (failures) button.append(make("span","retry",failures+" rejected"));
    return button;
  }));
  const prompts = [...new Set(stages.filter(s=>s.name===selected).map(s=>s.prompt).filter(Boolean))];
  const prompt = prompts.length===1 ? prompts[0] : "";
  byId("prompt").textContent = prompt || (names.length ? "" : "No question was reached.");
  byId("agents").replaceChildren(...agents.map(a=>agentCard(a,prompt)));
}

byId("export").onclick = () => {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([JSON.stringify(INTERVIEWS,null,2)], {type:"application/json"}));
  link.download = "interview-trace.json";
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),1000);
};
render();
