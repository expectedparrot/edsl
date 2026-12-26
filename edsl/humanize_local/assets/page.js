"use strict";
// Drives Coopr's respondent renderer against the local run, runs question.ready
// hooks, and sends ep.log events in batches with the hosted limits applied.
(() => {
  const MAX_NAME = 200, MAX_PAYLOAD = 4000, MAX_EVENTS = 10000;
  // Browsers let requests outlive a closed page only while their bodies total under 64 KiB.
  const KEEPALIVE_BYTES = 60000, CHUNK_BYTES = 24000;
  const prefix = location.pathname.endsWith("/") ? location.pathname : location.pathname + "/";
  const $ = id => document.getElementById(id);
  let generation = 0;
  let page = null, buffer = [], flushTimer = null, bufferedBytes = 0, keepaliveBytes = 0, payloadBytes = 0, loggedCount = 0, clientDropped = 0, reportedDropped = 0, dropSource = null, draft = null;
  let sending = Promise.resolve(), closing = false;
  const loadedHooks = new Set();
  const RESPONSE_KEY = "ep-local-response:" + prefix;   // per tab, survives reloads
  const DRAWER_KEY = "ep-local-dev-open";

  const byteLength = text => new TextEncoder().encode(text).length;

  async function api(action, body = {}) {
    const text = JSON.stringify({action, ...body});
    const size = byteLength(text);
    const keepalive = action === "log" && keepaliveBytes + size <= KEEPALIVE_BYTES;
    if (keepalive) keepaliveBytes += size;
    try {
      const response = await fetch(prefix + "api", {
        method: "POST", headers: {"Content-Type": "application/json"}, body: text, keepalive,
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || response.statusText);
      return data;
    } finally { if (keepalive) keepaliveBytes -= size; }
  }

  // ---- developer panel ---------------------------------------------------------
  function problem(text) {
    const box = $("problems");
    box.hidden = false;
    box.textContent = (box.textContent ? box.textContent + "\n" : "") + text;
    if (document.body.classList.contains("dev-closed")) $("dev-toggle").classList.add("alert");
    console.error("[local run]", text);
  }
  function logLine(text, cls) {
    const item = document.createElement("li");
    item.textContent = text;
    if (cls) item.className = cls;
    const list = $("event-log");
    list.prepend(item);
    while (list.children.length > 200) list.lastChild.remove();
  }
  function facts() {
    $("fact-response").textContent = page ? page.response_uuid.slice(0, 8) : "–";
    $("fact-question").textContent = page && page.question_name ? `${page.question_name} (${page.question_type})` : (page ? "complete" : "–");
    $("fact-hooks").textContent = page && page.hooks && page.hooks.length ? page.hooks.join(", ") : "none";
    $("fact-events").textContent = `${loggedCount} · ${(payloadBytes / 1024).toFixed(1)} KB`;
    const notShown = (page && page.not_shown) || [];
    $("not-shown").textContent = notShown.join("\n");
    $("not-shown").hidden = !notShown.length;
    if (!page) return;
    $("state-view").textContent = JSON.stringify(page.shared_state, null, 2);
    $("state-outcomes").textContent = JSON.stringify(page.state_outcomes, null, 2);
    $("answers-view").textContent = JSON.stringify(page.answers, null, 2);
  }

  // ---- ep.log ----------------------------------------------------------------------
  function makeEp(questionName) {
    const owner = page;
    function countDropped() {
      clientDropped += 1;
      dropSource = {response_uuid: owner.response_uuid, question_name: questionName};
      sendSoon();
    }
    return Object.freeze({
      log(eventName, payload) {
        if (page !== owner) return;
        if (typeof eventName !== "string" || !eventName) {
          console.warn("ep.log: eventName must be a non-empty string; event dropped");
          logLine("dropped: eventName must be a non-empty string", "dropped");
          problem(`ep.log on ${questionName}: eventName must be a non-empty string; event dropped`);
          countDropped();
          return;
        }
        const name = eventName.slice(0, MAX_NAME);
        let json;
        try { json = payload === undefined ? "null" : JSON.stringify(payload); }
        catch (error) {
          console.warn(`ep.log(${name}): payload isn't JSON (${error.message}); event dropped`);
          logLine(`dropped ${name}: payload isn't JSON`, "dropped");
          problem(`ep.log(${name}) on ${questionName}: payload isn't JSON; event dropped`);
          countDropped();
          return;
        }
        // Hosted previews echo every call like this, before any limit applies.
        console.info("[ep.log]", name, payload === undefined ? {} : JSON.parse(json));
        if (json.length > MAX_PAYLOAD) {
          console.warn(`ep.log(${name}): payload is ${json.length} characters; the limit is ${MAX_PAYLOAD}. Event dropped`);
          logLine(`dropped ${name}: ${json.length} characters > ${MAX_PAYLOAD}`, "dropped");
          problem(`ep.log(${name}) on ${questionName}: payload is ${json.length} characters; the limit is ${MAX_PAYLOAD}. Event dropped`);
          countDropped();
          return;
        }
        if (loggedCount >= MAX_EVENTS) {
          console.warn(`ep.log(${name}): ${MAX_EVENTS} events already logged for this response; event dropped`);
          countDropped();
          return;
        }
        loggedCount += 1;
        payloadBytes += json.length;
        const event = {response_uuid: owner.response_uuid, question_name: questionName, event_name: name,
                       payload: JSON.parse(json), client_ts: new Date().toISOString()};
        buffer.push(event);
        bufferedBytes += byteLength(JSON.stringify(event));
        logLine(`${questionName} · ${name} ${json.length > 120 ? json.slice(0, 120) + "…" : json}`);
        facts();
        sendSoon();
      },
    });
  }

  function sendSoon() {
    clearTimeout(flushTimer);
    // Steady logging keeps restarting the timer, so send a full buffer now.
    if (closing) queueMicrotask(sendAll);
    else if (bufferedBytes >= CHUNK_BYTES) flush();
    else flushTimer = setTimeout(flush, 400);
  }

  function flush() {
    // One batch at a time, so events are saved in the order they were logged.
    clearTimeout(flushTimer);
    sending = sending.then(async () => {
      // Unsent events stay in the buffer, so a closing page can still send them.
      let left = buffer.length;
      while (left > 0 && buffer.length) {
        const chunk = takeChunk();
        left -= chunk.length;
        await sendEvents(chunk);
      }
      if (clientDropped > reportedDropped) await sendEvents([]);
    });
    return sending;
  }

  function takeChunk() {
    // Consecutive events of one question, small enough to send while the page closes.
    const first = buffer[0];
    let size = 0, count = 0;
    for (const event of buffer) {
      const bytes = byteLength(JSON.stringify(event));
      if (count && (event.question_name !== first.question_name
          || event.response_uuid !== first.response_uuid || size + bytes > CHUNK_BYTES)) break;
      size += bytes; count += 1;
    }
    bufferedBytes -= size;
    return buffer.splice(0, count);
  }

  async function sendEvents(events) {
    // With no events, this only reports how many were dropped.
    const {response_uuid, question_name} = events[0] || dropSource;
    const count = clientDropped;
    try {
      const result = await api("log", {response_uuid, question_name, events, client_dropped: count});
      reportedDropped = count;
      for (const reason of result.dropped) problem(`Server dropped an event: ${reason}`);
    } catch (error) { problem(`Could not save events: ${error.message}`); }
  }

  // ---- hooks -------------------------------------------------------------------------
  function loadHooks(name) {
    if (loadedHooks.has(name)) return Promise.resolve();
    return new Promise(resolve => {
      const script = document.createElement("script");
      script.src = `${prefix}hooks/${name}.js?t=${Date.now()}`;
      script.onload = () => { loadedHooks.add(name); resolve(); };
      script.onerror = () => { problem(`Could not load the hook script for ${name}.`); resolve(); };
      document.head.append(script);
    });
  }

  // Mirrors coopr's surveyScript.tsx: the hook gets the question's
  // .edsl-question-container (the question without its comment field) and runs as
  // soon as the question mounts, without waiting for anything else.
  function questionElement(container, name) {
    const item = container.querySelector(`[data-question-name="${CSS.escape(name)}"]`);
    return item && (item.querySelector(".edsl-question-container") || item);
  }

  function whenReady(container, name) {
    return new Promise(resolve => {
      const ready = () => questionElement(container, name);
      const found = ready();
      if (found) return requestAnimationFrame(() => resolve(found));
      const observer = new MutationObserver(() => {
        const question = ready();
        if (question) { observer.disconnect(); requestAnimationFrame(() => resolve(question)); }
      });
      observer.observe(container, {childList: true, subtree: true});
      setTimeout(() => { observer.disconnect(); resolve(questionElement(container, name)); }, 3000);
    });
  }

  async function runHooks(current, container) {
    if (!current.hooks || !current.hooks.length) return;
    await loadHooks(current.question_name);
    const registered = (window.__epHooks || {})[current.question_name] || {};
    const fn = registered["question.ready"];
    if (!fn) return;
    const question = await whenReady(container, current.question_name);
    if (page !== current) return; // the respondent already moved on
    if (!question) problem(`Couldn't find ${current.question_name}'s element; hooks get the page area instead.`);
    const target = question || container;
    const self = Object.freeze({getQuestionContainer: () => target});
    try {
      const teardown = fn.call(self, Object.freeze({...current.context}), makeEp(current.question_name));
      // Hosted pages call a returned function when the question unmounts.
      if (typeof teardown === "function") teardowns.push([current.question_name, teardown]);
    }
    catch (error) { problem(`question.ready hook on ${current.question_name} threw: ${error && error.stack || error}`); }
  }

  // ---- pages -------------------------------------------------------------------------
  const teardowns = [];
  function runTeardowns() {
    while (teardowns.length) {
      const [name, teardown] = teardowns.pop();
      try { teardown(); } catch (error) { problem(`Teardown for ${name} threw: ${error && error.stack || error}`); }
    }
  }

  function freshContainer() {
    runTeardowns();
    try { EDSLRespondent.close(); } catch (_) {}
    const old = $("respondent");
    const next = document.createElement("div");
    next.id = "respondent";
    old.replaceWith(next); // drops listeners and nodes a hook added
    return next;
  }

  function show(next, savedDraft) {
    page = next;
    draft = savedDraft === undefined ? null : savedDraft;
    try { sessionStorage.setItem(RESPONSE_KEY, page.response_uuid); } catch (_) {}
    // For automated checks: who and where, and (below) when this page's hooks have run.
    document.body.dataset.responseUuid = page.response_uuid;
    document.body.dataset.question = page.question_name || "";
    document.body.dataset.status = page.status;
    delete document.body.dataset.hooksDone;
    $("error").hidden = true;
    facts();
    if (page.status === "completed") {
      freshContainer();
      $("controls").hidden = true;
      $("done").hidden = false;
      $("done-path").textContent = "responses.jsonl and events.jsonl in the run's output folder";
      return;
    }
    $("done").hidden = true;
    $("controls").hidden = !(page.optional && page.question_type !== "survey_message");
    const container = freshContainer();
    const current = page;
    EDSLRespondent.show(container, {
      sessionId: current.response_uuid,
      question: current.question,
      draft,
      progress: current.progress,
      onDraft(value) { if (page === current) draft = value; },
      onAnswer(value) {
        if (page !== current) return;
        submit(current, value);
      },
    });
    window.scrollTo(0, 0);
    // serve-local --check answers here, so leaving a question runs its cleanup.
    if (window.epLocalCheck) window.epLocalCheck.answer = async (value, skip) => {
      await submit(current, value, skip);
      return {left: page !== current, error: $("error").hidden ? null : $("error").textContent,
              problems: $("problems").textContent};
    };
    runHooks(current, container).finally(() => {
      if (page === current) document.body.dataset.hooksDone = current.question_name;
    });
  }

  async function submit(current, value, skip = false) {
    await flush();
    if (page !== current) return;
    try {
      const result = await api("submit", {response_uuid: current.response_uuid,
                                          question_name: current.question_name, value, skip});
      if (page !== current) return;
      if (result.error) {
        show(current, skip ? undefined : value);
        $("error").textContent = result.error;
        $("error").hidden = false;
        return;
      }
      show(result);
    } catch (error) { problem(error.message); }
  }

  function resetPanel() {
    loggedCount = 0; payloadBytes = 0; clientDropped = 0; reportedDropped = 0; loadedHooks.clear();
    $("event-log").textContent = "";
    $("problems").hidden = true; $("problems").textContent = "";
  }

  async function start() {
    const id = ++generation;
    const pending = flush();
    page = null;
    await pending;
    if (id !== generation) return;
    resetPanel();
    try {
      const next = await api("start");
      if (id === generation) show(next);
    } catch (error) { if (id === generation) problem(error.message); }
  }

  async function resume(responseUuid) {
    // A reload keeps the respondent: show where they were, with their events.
    const id = ++generation;
    resetPanel();
    const current = await api("page", {response_uuid: responseUuid});
    const {events} = await api("events", {response_uuid: responseUuid});
    if (id !== generation) return;
    for (const event of events) {
      const json = JSON.stringify(event.payload);
      logLine(`${event.question_name} · ${event.event_name} ${json.length > 120 ? json.slice(0, 120) + "…" : json}`);
    }
    loggedCount = current.events; payloadBytes = current.payload_bytes;
    show(current);
    logLine("— page reloaded; same respondent");
  }

  async function boot() {
    let stored = null;
    try { stored = sessionStorage.getItem(RESPONSE_KEY); } catch (_) {}
    if (stored) {
      try { return await resume(stored); } catch (_) { /* the server restarted; start fresh */ }
    }
    start();
  }

  // ---- file watching ---------------------------------------------------------------
  let version = null;
  async function poll() {
    try {
      const result = await api("version");
      if (version !== null && result.version !== version) {
        const notes = result.changed.slice(-(result.version - version));
        for (const note of notes) {
          if (note.error) problem(`${note.path}: ${note.error}`);
          else logLine(`— ${note.kind} changed: ${note.path.split("/").pop()}; reloaded`);
        }
        if (page && page.status !== "completed" && notes.some(n => !n.error)) {
          const current = page;
          await flush();
          const next = await api("page", {response_uuid: current.response_uuid});
          if (page === current) {
            loadedHooks.clear();
            show(next, draft);
          }
        }
      }
      version = result.version;
    } catch (_) { /* server stopped; keep the page as it is */ }
    setTimeout(poll, 1000);
  }

  // ---- developer drawer ---------------------------------------------------------------
  function setDrawer(open) {
    document.body.classList.toggle("dev-closed", !open);
    if (open) $("dev-toggle").classList.remove("alert");
    $("dev-toggle").setAttribute("aria-expanded", String(open));
    $("dev-toggle").textContent = open ? "Hide developer panel" : "Developer panel";
    try { localStorage.setItem(DRAWER_KEY, open ? "1" : "0"); } catch (_) {}
  }
  let savedDrawer = null;
  try { savedDrawer = localStorage.getItem(DRAWER_KEY); } catch (_) {}
  setDrawer(savedDrawer === null ? window.innerWidth >= 1000 : savedDrawer === "1");
  $("dev-toggle").addEventListener("click", () => setDrawer(document.body.classList.contains("dev-closed")));

  window.addEventListener("error", event => {
    if (event.filename && event.filename.includes("/hooks/")) {
      problem(`Hook script error: ${event.message} (line ${event.lineno - 3} of the hook)`);
    }
  });
  document.addEventListener("securitypolicyviolation", event => {
    problem(`Blocked by the survey's script rules: ${event.violatedDirective} ${event.blockedURI || ""}`.trim());
  });
  // A closing page can't wait its turn: start every remaining request now.
  // A hook's own pagehide listener may still log after this one runs.
  function sendAll() {
    clearTimeout(flushTimer); while (buffer.length) sendEvents(takeChunk());
    if (clientDropped > reportedDropped) sendEvents([]);
  }
  window.addEventListener("pagehide", () => { closing = true; sendAll(); });
  window.addEventListener("pageshow", () => { closing = false; });
  $("skip").addEventListener("click", () => page && submit(page, null, true));
  $("again").addEventListener("click", start);
  $("restart").addEventListener("click", start);
  boot();
  poll();
})();
