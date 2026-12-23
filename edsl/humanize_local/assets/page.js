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
  let page = null, buffer = [], flushTimer = null, bufferedBytes = 0, keepaliveBytes = 0, payloadBytes = 0, loggedCount = 0;
  let sending = Promise.resolve();
  const loadedHooks = new Set();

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
    if (!page) return;
    $("state-view").textContent = JSON.stringify(page.shared_state, null, 2);
    $("state-outcomes").textContent = JSON.stringify(page.state_outcomes, null, 2);
    $("answers-view").textContent = JSON.stringify(page.answers, null, 2);
  }

  // ---- ep.log ----------------------------------------------------------------------
  function makeEp(questionName) {
    const owner = page;
    return Object.freeze({
      log(eventName, payload) {
        if (page !== owner) return;
        if (typeof eventName !== "string" || !eventName) {
          console.warn("ep.log: eventName must be a non-empty string; event dropped");
          logLine("dropped: eventName must be a non-empty string", "dropped");
          return;
        }
        const name = eventName.slice(0, MAX_NAME);
        let json;
        try { json = payload === undefined ? "null" : JSON.stringify(payload); }
        catch (error) {
          console.warn(`ep.log(${name}): payload isn't JSON (${error.message}); event dropped`);
          logLine(`dropped ${name}: payload isn't JSON`, "dropped");
          return;
        }
        if (json.length > MAX_PAYLOAD) {
          console.warn(`ep.log(${name}): payload is ${json.length} characters; the limit is ${MAX_PAYLOAD}. Event dropped`);
          logLine(`dropped ${name}: ${json.length} characters > ${MAX_PAYLOAD}`, "dropped");
          return;
        }
        if (loggedCount >= MAX_EVENTS) {
          console.warn(`ep.log(${name}): ${MAX_EVENTS} events already logged for this response; event dropped`);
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
        clearTimeout(flushTimer);
        // Steady logging keeps restarting the timer, so send a full buffer now.
        if (bufferedBytes >= CHUNK_BYTES) flush();
        else flushTimer = setTimeout(flush, 400);
      },
    });
  }

  function flush() {
    // One batch at a time, so events are saved in the order they were logged.
    clearTimeout(flushTimer);
    sending = sending.then(async () => { for (const chunk of takeChunks()) await sendEvents(chunk); });
    return sending;
  }

  function takeChunks() {
    // Consecutive events of one question, small enough to send while the page closes.
    const batch = buffer, chunks = [];
    buffer = []; bufferedBytes = 0;
    let size = 0;
    for (const event of batch) {
      const bytes = byteLength(JSON.stringify(event)), last = chunks[chunks.length - 1];
      if (last && last[0].question_name === event.question_name
          && last[0].response_uuid === event.response_uuid && size + bytes <= CHUNK_BYTES) {
        last.push(event); size += bytes;
      } else { chunks.push([event]); size = bytes; }
    }
    return chunks;
  }

  async function sendEvents(events) {
    const {response_uuid, question_name} = events[0];
    try {
      const result = await api("log", {response_uuid, question_name, events});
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

  function whenReady(container) {
    // question.ready: the question has rendered and its inputs are on the page.
    return new Promise(resolve => {
      const ready = () => container.querySelector("input, textarea, select, button, [role=radio], [role=checkbox]");
      if (ready()) return requestAnimationFrame(() => resolve());
      const observer = new MutationObserver(() => {
        if (ready()) { observer.disconnect(); requestAnimationFrame(() => resolve()); }
      });
      observer.observe(container, {childList: true, subtree: true});
      setTimeout(() => { observer.disconnect(); resolve(); }, 3000);
    });
  }

  async function runHooks(current, container) {
    if (!current.hooks || !current.hooks.length) return;
    await loadHooks(current.question_name);
    const registered = (window.__epHooks || {})[current.question_name] || {};
    const fn = registered["question.ready"];
    if (!fn) return;
    await whenReady(container);
    if (page !== current) return; // the respondent already moved on
    const self = Object.freeze({getQuestionContainer: () => container});
    try { fn.call(self, Object.freeze({...current.context}), makeEp(current.question_name)); }
    catch (error) { problem(`question.ready hook on ${current.question_name} threw: ${error && error.stack || error}`); }
  }

  // ---- pages -------------------------------------------------------------------------
  function freshContainer() {
    try { EDSLRespondent.close(); } catch (_) {}
    const old = $("respondent");
    const next = document.createElement("div");
    next.id = "respondent";
    old.replaceWith(next); // drops listeners and nodes a hook added
    return next;
  }

  function show(next, draft) {
    page = next;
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
      draft: draft === undefined ? null : draft,
      progress: current.progress,
      onDraft() {},
      onAnswer(value) {
        if (page !== current) return;
        submit(current, value);
      },
    });
    window.scrollTo(0, 0);
    runHooks(current, container);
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

  async function start() {
    const id = ++generation;
    const pending = flush();
    page = null;
    await pending;
    if (id !== generation) return;
    loggedCount = 0; payloadBytes = 0; loadedHooks.clear();
    $("event-log").textContent = "";
    $("problems").hidden = true; $("problems").textContent = "";
    try {
      const next = await api("start");
      if (id === generation) show(next);
    } catch (error) { if (id === generation) problem(error.message); }
  }

  window.addEventListener("error", event => {
    if (event.filename && event.filename.includes("/hooks/")) {
      problem(`Hook script error: ${event.message} (line ${event.lineno - 3} of the hook)`);
    }
  });
  document.addEventListener("securitypolicyviolation", event => {
    problem(`Blocked by the survey's script rules: ${event.violatedDirective} ${event.blockedURI || ""}`.trim());
  });
  // A closing page can't wait its turn: start every remaining request now.
  window.addEventListener("pagehide", () => { clearTimeout(flushTimer); takeChunks().forEach(sendEvents); });
  $("skip").addEventListener("click", () => page && submit(page, null, true));
  $("again").addEventListener("click", start);
  $("restart").addEventListener("click", start);
  start();
})();
