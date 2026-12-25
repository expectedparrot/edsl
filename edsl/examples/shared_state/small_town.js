// Harbor Town uses the recorded street nodes for motion. Within each node,
// a small formation spreads out people so that they remain clickable.
const set = (id, value) => ($(id).textContent = value);
function element(tag, text, cls) {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
const style = element(
  "style",
  `
#roster{display:flex;align-items:center;gap:9px;margin:10px 0}
#roster select{flex:1;min-width:0}
#roster canvas{width:50px;background:#394466;border-radius:6px}
#roster button{min-width:28px}
#bio{font-size:13px;min-height:0}
.map .avatar{width:4.8%;height:11%}
.avatar:not(.selected):not(:hover):not(:focus-visible) span{display:none}
.avatar.selected,.avatar:hover,.avatar:focus-visible{z-index:2}
.hud{z-index:3}
#bubble{display:none}
#stats{display:grid;grid-template-columns:repeat(5,1fr);margin:0 0 16px;padding:10px 4px}
#stats div{padding:0 16px;border-left:1px solid var(--line)}
#stats div:first-child{border:none}
#stats b{display:block;font:700 22px var(--mono);color:var(--green)}
#stats small{color:var(--sub);font-size:10px}
#stats div:last-child b{color:var(--sun)}
#talk{font:600 12px var(--mono);color:var(--sun);padding:5px 9px;min-height:24px}
#speech{font-size:14px}
.dialogue{min-height:118px}
#agenda{font:12px/1.7 var(--mono);padding-top:10px;color:var(--sub)}
#agenda .now{color:var(--sun)}
#panel article{font-size:13px}
#panel .logRow{padding:9px;font-size:13px}
.tabs button{font-size:11px}
.chapters{flex-wrap:wrap}
@media(max-width:650px){
 #stats div{padding:0 5px}#stats small{font-size:8px;letter-spacing:0}#stats b{font-size:17px}
 #stats{padding:6px 0}#speech{font-size:13px}
}
`,
);
document.head.append(style);
$("world").setAttribute(
  "aria-label",
  "Harbor Town. Click a resident to inspect their route.",
);
$("zip").download = "harbor-town.zip";
document.querySelector(".kicker").textContent = "25 residents · 2 days · EDSL";
document.querySelector("footer span:last-child").textContent =
  "← → Step   ·   Space Play   ·   Click a resident to follow";
$("help")
  .querySelectorAll("p")
  .forEach((el) => el.remove());
for (const note of [
  "Each morning residents select a destination for four parts of the day. A tick advances the clock 15 minutes and moves each person one road segment. Overnight is skipped.",
  "Seven social breaks give people at the same venue a chance to meet. The model may speak or pass. Select a conversation using the dialogue control or open Log for all exchanges so far.",
  "Only Ada starts with the party invitation. Only Mara starts with the campaign news. A mention of party or Valentine from an informed speaker delivers the invitation. A mention of mayor passes on campaign news. These are keyword rules, so a mention can count even when someone is declining.",
  "Gold marks party knowledge. Purple marks campaign knowledge. A connection counts two people paired during a break, even if they stay silent. At 19:00 on day two the café count includes everyone physically there. Open News paths to distinguish RSVPs from other visitors.",
  "Click a resident to pin the inspector. State shows their recorded fields. Model shows the inputs and answers up to this point. Code contains the full simulation and instructions to run it.",
])
  $("help").append(element("p", note));
const stats = element("div", null, "slab");
stats.id = "stats";
document.querySelector("header").after(stats);
const agenda = element("div");
agenda.id = "agenda";
document.querySelector(".summary").after(agenda);
const talk = element("button");
talk.id = "talk";
$("action").after(talk);
const picker = element("select");
picker.setAttribute("aria-label", "Inspect resident");
const icon = element("canvas");
icon.width = icon.height = 32;
const prev = element("button", "‹"),
  next = element("button", "›");
prev.setAttribute("aria-label", "Previous resident");
next.setAttribute("aria-label", "Next resident");
$("roster").append(icon, prev, picker, next);
const maps = {},
  costumes = Object.values(colors);
for (const [i, n] of names.entries()) {
  const palette = costumes[i % 5];
  colors[n] = [
    ...palette.slice(0, 3),
    "hsl(" + ((i * 137) % 360) + " 62% 55%)",
    "hsl(" + ((i * 137) % 360) + " 73% 78%)",
  ];
  const button = element("button", null, "avatar");
  button.title = n;
  button.append(element("span", n));
  maps[n] = button;
  button.onclick = () => pin(n);
  $("actors").append(button);
  picker.add(new Option(n, n));
}
for (const [i, r] of data.runs.entries())
  $("variant").add(new Option(r.label, i));
const sprites = {};
for (const n of names) {
  const sprite = element("canvas");
  sprite.width = sprite.height = 32;
  portrait(sprite, n);
  sprites[n] = sprite;
}
let dest = {},
  from = {},
  start = -1000,
  last = 0,
  duo = 0;
function layout(animate) {
  const groups = {};
  from = dest;
  dest = {};
  frame().place.forEach((p, i) => (groups[p] ??= []).push(names[i]));
  for (const [key, group] of Object.entries(groups)) {
    const [x, y] = data.points[key],
      cols = Math.min(5, group.length);
    group.forEach((n, i) => {
      const row = Math.floor(i / cols),
        width = Math.min(group.length - row * cols, cols);
      const shift = (i % cols) - (width - 1) / 2;
      dest[n] = [
        x + shift * (cols >= 4 ? 13 : 16),
        y + Math.min(11, Math.floor((group.length - 1) / cols) * 7) - row * 15,
      ];
    });
  }
  start =
    animate && !matchMedia("(prefers-reduced-motion: reduce)").matches
      ? performance.now()
      : -1000;
  last = 0;
  draw(performance.now());
}
function draw(t) {
  if (t - last < 56 && last) return;
  last = t;
  const f = frame(),
    u = Math.min(
      1,
      (t - start) / Math.min(530, 580 / parseFloat($("speed").value)),
    );
  const k = u * u * (3 - 2 * u),
    phase = Math.floor(t / 300);
  c = ctx;
  ctx.drawImage(scenery, 0, 0);
  for (let i = 0; i < 25; i++)
    rect(
      338 + ((i * 17 + phase) % 45),
      (i * 27 + 13) % 195,
      3 + (i % 5),
      1,
      "#b7e9e3",
    );
  const hour = parseInt(f.time);
  if (hour >= 17) rect(0, 0, 384, 208, hour < 19 ? "#ee77512c" : "#2d235a68");
  if (f.day === 2 && hour >= 18) {
    for (let j = 0; j < 11; j++)
      rect(
        53 + j * 6,
        103 + Math.round(Math.sin(j * 0.9) * 2),
        3,
        3,
        j % 2 ? "#ff6c7c" : "#fff3a1",
      );
  }
  const drawOrder = names.filter((n) => n !== selected).concat(selected);
  for (const name of drawOrder) {
    const i = names.indexOf(name),
      [x, y] = dest[name],
      [ox, oy] = from[name] || dest[name];
    const mx = Math.round(ox + (x - ox) * k),
      my = Math.round(oy + (y - oy) * k);
    const moving = u < 1 && (x !== ox || y !== oy);
    const b = maps[name];
    b.style.left = (mx / 384) * 100 + "%";
    b.style.top = (my / 208) * 100 + "%";
    oval(mx, my, 7, 2, selected === name ? "#ffe16b" : "#38284060");
    if (selected === name) oval(mx, my, 5, 1, "#995b44");
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(
      sprites[name],
      mx - 12,
      my - 22 + (moving ? Math.round(Math.sin(t / 48)) : 0),
      24,
      24,
    );
    if (f.invited_by[i]) {
      rect(mx + 5, my - 17, 5, 5, outline);
      rect(mx + 6, my - 16, 3, 3, "#ffda63");
    }
    if (f.news_from[i]) {
      rect(mx + 5, my - 12, 5, 5, outline);
      rect(mx + 6, my - 11, 3, 3, "#e0acff");
    }
    if (f.other[i]) {
      rect(mx - 6, my - 25, 12, 5, outline);
      rect(mx - 5, my - 24, 10, 3, shine);
      for (let j = -3; j <= 3; j += 3) rect(mx + j, my - 23, 1, 1, outline);
    }
  }
}
function loop(t) {
  draw(t);
  requestAnimationFrame(loop);
}
function pin(n) {
  selected = n;
  follow = false;
  const pair = conversations().findIndex(([a, b]) => a === n || b === n);
  if (pair >= 0) duo = pair;
  inspect();
  dialogue();
}
picker.onchange = () => pin(picker.value);
prev.onclick = () =>
  pin(names[(names.indexOf(selected) + names.length - 1) % names.length]);
next.onclick = () => pin(names[(names.indexOf(selected) + 1) % names.length]);
function timeLabel(t) {
  if (t === 8 && index === 0) return "Setup";
  return (
    "D" +
    (1 + Math.floor(t / 24)) +
    " " +
    String(Math.floor(t % 24)).padStart(2, "0") +
    ":" +
    String(Math.round((t % 1) * 60)).padStart(2, "0")
  );
}
function inspect() {
  const f = frame(),
    i = names.indexOf(selected),
    panel = $("panel"),
    runData = data.runs[run];
  picker.value = selected;
  portrait(icon, selected);
  for (const n of names) maps[n].classList.toggle("selected", n === selected);
  $("follow").classList.toggle("on", follow);
  $("follow").setAttribute("aria-pressed", follow);
  set("follow", follow ? "● Follow action" : "○ Follow action");
  set("who", selected);
  set("bio", data.people[selected][0]);
  set(
    "status",
    f.place[i] === f.destination[i] ? f.place[i] : "→ " + f.destination[i],
  );
  set(
    "source",
    f.invited_by[i] === "self" ? "Organizer" : f.invited_by[i] || "—",
  );
  set(
    "plan",
    f.going[i]
      ? "Party · Cafe"
      : f.invited_by[i]
        ? "Kept plans"
        : f.agenda[i].Evening,
  );
  if (index === 0 && !f.going[i]) set("plan", "Pending");
  const block = Math.min(3, Math.floor(((index - 1) % 49) / 12));
  agenda.replaceChildren();
  if (index > 0)
    Object.entries(f.agenda[i]).forEach(([key, dest], j) => {
      const target = f.day === 2 && j === 3 && f.going[i] ? "Cafe" : dest;
      agenda.append(
        element("span", (j ? " → " : "") + target, block === j ? "now" : ""),
      );
    });
  agenda.append(
    element(
      "div",
      "Campaign source · " +
        (f.news_from[i] || "—") +
        "    Contacts · " +
        f.contacts[i].length,
    ),
  );
  document.querySelectorAll("[data-tab]").forEach((b) => {
    b.classList.toggle("on", tab === b.dataset.tab);
    b.setAttribute("aria-pressed", tab === b.dataset.tab);
  });
  panel.replaceChildren();
  panel.scrollTop = 0;
  if (tab === "memory") {
    const records = runData.logs[i].slice(0, f.lengths[i]).reverse();
    if (!records.length) panel.append(element("p", "No memories yet."));
    for (const m of records) {
      const card = element("article"),
        label = element("div", null, "heading");
      label.append(
        element("span", m.kind, "tag " + m.kind),
        element(
          "small",
          "#" + m.id + " · " + timeLabel(m.time) + " · " + m.importance + "/10",
        ),
      );
      card.append(label, element("p", m.text));
      if (m.sources.length)
        card.append(
          element(
            "small",
            "Sources " + m.sources.map((id) => "#" + id).join("  "),
          ),
        );
      panel.append(card);
    }
  } else if (tab === "state") {
    const state = { day: f.day, time: f.time };
    for (const k of [
      "place",
      "destination",
      "agenda",
      "other",
      "contacts",
      "invited_by",
      "going",
      "present",
      "news_from",
    ])
      state[k] = f[k][i];
    if (index < 94) state.present = "Party has not started";
    state.memories = runData.logs[i].slice(0, f.lengths[i]);
    panel.append(element("pre", JSON.stringify(state, null, 2)));
  } else {
    for (const r of frames()
      .slice(0, index + 1)
      .reverse()) {
      for (const d of [...r.decisions].reverse()) {
        if (tab === "inputs") {
          if (d.index !== i) continue;
          const detail = element("details"),
            caption = element(
              "summary",
              "D" + r.day + " " + r.time + " · " + d.question,
            );
          detail.append(
            caption,
            element(
              "pre",
              JSON.stringify(
                { answer: d.answer, scenario: d.scenario },
                null,
                2,
              ),
            ),
          );
          if (!panel.children.length) detail.open = true;
          panel.append(detail);
        } else if (d.question === "greet" || d.question === "reply") {
          const entry = element("button", null, "logRow");
          entry.append(
            element(
              "small",
              "D" +
                r.day +
                " " +
                r.time +
                " · " +
                d.scenario.person +
                " → " +
                d.scenario.other,
            ),
            spoken(d),
          );
          entry.onclick = () => {
            seek(d.round, false);
            pin(d.scenario.person);
            tab = "memory";
            inspect();
          };
          panel.append(entry);
        }
      }
    }
    if (!panel.children.length)
      panel.append(
        element(
          "p",
          tab === "log"
            ? "No conversations yet. Jump to the first break below the map."
            : "No model calls for this resident yet.",
        ),
      );
  }
}
function spoken(d) {
  if (!d || d.answer.trim().toLowerCase() === "pass") return "Stayed silent.";
  if (d.answer !== "[script]") return d.answer;
  const f = frames()[d.round];
  return (
    data.runs[run].logs[d.index]
      .slice(0, f.lengths[d.index])
      .reverse()
      .find((m) => m.kind === "speech")
      ?.text.split(" heard me say ")
      .slice(1)
      .join(" heard me say ") || ""
  );
}
function conversations() {
  const ds = frame().decisions;
  return ds
    .filter((d) => d.question === "greet")
    .map((d) => [
      d.scenario.person,
      d.scenario.other,
      d,
      ds.find(
        (e) => e.question === "reply" && e.scenario.person === d.scenario.other,
      ),
    ]);
}
function dialogue() {
  const f = frame(),
    pairs = conversations(),
    pair = pairs[duo],
    i = names.indexOf(selected);
  const speaker = pair ? pair[0] : selected;
  set("speaker", speaker);
  portrait($("face"), speaker);
  $("face").style.background = colors[speaker][1];
  talk.hidden = pairs.length < 2;
  set("talk", "Next chat " + (duo + 1) + " / " + pairs.length + " ›");
  if (pair) {
    const [a, b, first, reply] = pair;
    set("action", "↔ " + b + " · " + first.scenario.place);
    $("speech").replaceChildren(element("div", a + " — " + spoken(first)));
    if (reply) $("speech").append(element("div", b + " — " + spoken(reply)));
  } else {
    const here = f.place[i],
      goal = f.destination[i];
    set(
      "action",
      index === 0
        ? "Opening conditions"
        : index >= 94
          ? "Party · 19:00"
          : (index - 1) % 49 === 0
            ? "Daily plan"
            : here === goal
              ? "At destination"
              : "Walking",
    );
    let text =
      here === goal
        ? selected + " is at the " + here + "."
        : selected + " is walking toward the " + goal + " via " + here + ".";
    if (index === 0)
      text =
        "Ada is organizing a Valentine's party. Mara is running for mayor. Only they know their own news.";
    else if ((index - 1) % 49 === 0)
      text =
        selected +
        " chose " +
        Object.values(f.agenda[i]).join(" → ") +
        "." +
        (f.day === 2 && f.going[i]
          ? " An RSVP takes precedence this evening."
          : "");
    if (index >= 94) {
      const attending = f.present.filter((v, j) => v && f.going[j]).length;
      text =
        "At 19:00, " +
        attending +
        " of " +
        f.going.filter(Boolean).length +
        " residents who planned to attend were at the Cafe. " +
        (f.present.filter(Boolean).length - attending) +
        " others were there too.";
    }
    set("speech", text);
  }
}
talk.onclick = () => {
  stop();
  duo = (duo + 1) % conversations().length;
  follow = true;
  selected = conversations()[duo][0];
  dialogue();
  inspect();
};
function render(animate = true) {
  const f = frame(),
    pairs = conversations();
  duo = 0;
  if (follow) selected = pairs.length ? pairs[0][0] : selected;
  else
    duo = Math.max(
      0,
      pairs.findIndex(([a, b]) => a === selected || b === selected),
    );
  set("clock", "Day " + f.day + " · " + f.time);
  set(
    "place",
    pairs.length
      ? pairs.length + " encounters"
      : index === 0
        ? "Setup"
        : index === 94
          ? "Party"
          : (index - 1) % 49 === 0
            ? "Planning"
            : "Harbor Town",
  );
  stats.replaceChildren();
  for (const [label, value] of [
    ["Party known", f.invited_by.filter(Boolean).length],
    ["Campaign", f.news_from.filter(Boolean).length],
    ["Connections", f.contacts.reduce((n, a) => n + a.length, 0) / 2],
    ["Plan to go", f.going.filter(Boolean).length],
    ["At café · 19h", index >= 94 ? f.present.filter(Boolean).length : "—"],
  ]) {
    const tile = element("div");
    tile.append(element("small", label), element("b", value));
    stats.append(tile);
  }
  set("count", "TICK " + index + " / 98");
  set(
    "totals",
    "Gold · invitation     Purple · campaign     " +
      frames()
        .slice(0, index + 1)
        .reduce((n, r) => r.decisions.length + n, 0) +
      " model calls",
  );
  $("back").disabled = index === 0;
  $("next").disabled = index === 98;
  $("timeline").max = 98;
  $("timeline").value = index;
  $("chapters").replaceChildren();
  const chapters = [
    [0, "Start"],
    [11, "First chat"],
    [35, "Afternoon"],
    [50, "Day 2"],
    [72, "Lunch"],
    [94, "Party"],
  ];
  chapters.forEach(([at, label], j) => {
    const b = element(
      "button",
      label,
      "chapter" +
        (index >= at && index < (chapters[j + 1]?.[0] ?? 99) ? " on" : ""),
    );
    b.onclick = () => seek(at, false);
    $("chapters").append(b);
  });
  inspect();
  dialogue();
  layout(animate);
}
function stop() {
  clearTimeout(timer);
  timer = null;
  set("play", index === 98 ? "↻ Replay" : "▶ Play");
}
function seek(i, animate = true) {
  index = Math.max(0, Math.min(98, i));
  stop();
  render(animate);
}
function schedule() {
  clearTimeout(timer);
  set("play", "Ⅱ Pause");
  timer = setTimeout(
    () => {
      index++;
      render();
      if (index >= 98) stop();
      else schedule();
    },
    (conversations().length ? 4100 : 760) / parseFloat($("speed").value),
  );
}
function toggle() {
  if (timer) {
    stop();
    return;
  }
  if (index === 98) seek(0, false);
  schedule();
}
$("play").onclick = toggle;
$("back").onclick = () => seek(index - 1);
$("next").onclick = () => seek(index + 1);
$("speed").onchange = () => {
  if (timer) schedule();
};
$("timeline").oninput = (e) => seek(+e.target.value, false);
$("variant").onchange = (e) => {
  run = +e.target.value;
  seek(index, false);
};
$("follow").onclick = () => {
  follow = !follow;
  if (follow && conversations().length) selected = conversations()[duo][0];
  inspect();
};
document.querySelectorAll("[data-tab]").forEach(
  (b) =>
    (b.onclick = () => {
      tab = b.dataset.tab;
      inspect();
    }),
);
// Reading a transfer in the ledger takes you to the exact encounter.
const network = element("dialog", null, "slab");
network.id = "network";
network.setAttribute("aria-label", "Where the news traveled");
document.body.append(network);
const openNews = element("button", "News paths");
openNews.id = "paths";
$("showCode").before(openNews);
const routesStyle = element(
  "style",
  `
#paths{color:var(--green)}
dialog#network{width:680px;max-width:94vw;overflow:auto}
#network table{width:100%;border-collapse:collapse;text-align:center;font-size:13px}
#network caption{text-align:left;margin:14px 0;color:var(--sun);font:600 13px var(--mono)}
#network td,#network th{border-bottom:1px solid var(--line);padding:8px 4px}
#network th:first-child,#network td:first-child{text-align:left}
#network p{font-size:14px}
#network h3{margin:22px 0 10px;color:var(--sun)}
#network .logRow{margin:5px 0;padding:10px 14px}
#network .row{position:sticky;top:-26px;background:var(--panel);padding:10px 0}
#network .tables{overflow:auto}
#panel details{padding:10px 0;border-bottom:1px solid var(--line)}
#panel summary{color:var(--green);font:600 13px var(--mono);cursor:pointer}
@media(max-width:660px){header nav{display:grid;grid-template-columns:repeat(3,1fr);width:100%;gap:6px}#variant{grid-column:1 / -1;width:100%;max-width:none}#network{padding:12px}#network .row{top:-12px}}
`,
);
document.head.append(routesStyle);
openNews.onclick = () => {
  stop();
  network.replaceChildren();
  const heading = element("div", null, "row"),
    close = element("button", "Close");
  heading.append(element("h2", "News paths"), close);
  close.onclick = () => network.close();
  const tables = element("div", null, "tables"),
    table = element("table");
  table.append(element("caption", "End of day two · all runs"));
  const cols = element("tr");
  for (const k of ["Run", "Party", "Campaign", "Pairs", "Yes", "At café"])
    cols.append(element("th", k));
  table.append(cols);
  for (const r of data.runs) {
    const s = r.summary,
      line = element("tr");
    for (const value of [
      r.label,
      s.aware,
      s.campaign,
      s.ties,
      s.intended,
      s.present,
    ])
      line.append(element("td", value));
    table.append(line);
  }
  tables.append(table);
  const s = data.runs[run].summary;
  network.append(
    heading,
    tables,
    element(
      "p",
      "Party and campaign totals include the original source. Pairs count distinct people who met, once per pair. Yes includes Ada.",
    ),
    element(
      "p",
      "In this run, " +
        s.arrived_with_rsvp +
        " of " +
        s.intended +
        " people planning to attend reached the café. " +
        (s.present - s.arrived_with_rsvp) +
        " others were there too. The RSVP changed " +
        s.changed_destination +
        " evening destinations.",
    ),
    element(
      "p",
      "Select a transfer below to replay it. The model can speak freely. The simulation detects keywords in what informed residents say.",
    ),
  );
  for (const [key, label] of [
    ["invited_by", "Party invitations"],
    ["news_from", "Campaign news"],
  ]) {
    network.append(element("h3", label));
    frames().forEach((f, t) => {
      f[key].forEach((sender, j) => {
        if (!sender || sender === frames()[t - 1]?.[key][j]) return;
        const entry = element("button", null, "logRow");
        entry.append(
          element(
            "small",
            t
              ? "Day " + f.day + " · " + f.time + " · " + f.place[j]
              : "Starting point",
          ),
          sender === "self" ? names[j] : sender + " → " + names[j],
        );
        entry.onclick = () => {
          network.close();
          tab = "memory";
          seek(t, false);
          pin(names[j]);
        };
        network.append(entry);
      });
    });
  }
  network.showModal();
};
document.addEventListener(
  "keydown",
  (e) => {
    if (network.open) e.stopImmediatePropagation();
  },
  true,
);

function sourceSections() {
  const file = "small_town.py";
  const key = conversations().length
    ? "speak"
    : index === 94
      ? "check"
      : index === 0
        ? "arrive"
        : (index - 1) % 49 === 0
          ? "plan"
          : "walk";
  return [
    [
      "Tick " + index + " · " + key,
      file,
      '"' + key + '": Command(',
      "A resident command executed during the selected tick.",
    ],
    ["Simulation"],
    [
      "Residents & goals",
      file,
      "",
      "All simulation logic is in this one Python file. The resident list supplies starting points and personas.",
    ],
    [
      "Street network",
      file,
      "def streets(",
      "Each edge takes one tick. Breadth-first search provides the next step toward any venue.",
    ],
    [
      "Memory & state",
      file,
      "def resident(",
      "Every resident has separate memories and a private plan.",
    ],
    [
      "Daily planning",
      file,
      "QuestionMatrix(",
      "Every morning the model chooses four destinations.",
    ],
    [
      "Conversation",
      file,
      "def speech(",
      "Each partner decides what to say, using their own context.",
    ],
    [
      "Social schedule",
      file,
      "social = [",
      "Potential partners must be at the same location.",
    ],
    [
      "Run commands",
      null,
      "",
      "Use this EDSL checkout with Rust installed. Live model responses can vary.",
    ],
    ["Supporting files"],
    ["Memory stream", "memory.py", "", "The general memory implementation."],
    [
      "Replay builder",
      "small_town_explorer.py",
      "",
      "How the recorded tables become a compact replay.",
    ],
    [
      "Town player",
      "small_town.js",
      "",
      "Resident inspection, playback and map positions.",
    ],
    [
      "Pixel art",
      "town_explorer.html.j2",
      "",
      "Shared map and character drawing code.",
    ],
  ];
}
