"use strict";
(() => {
  const el = id => document.getElementById(id);
  const spec = JSON.parse(el("edsl-survey").textContent);
  const schema = JSON.parse(el("archive-schema").textContent);
  const {names, questions, blocks, shuffle} = spec.plan;
  const identity = {survey_id: spec.survey_id, survey_version: spec.survey_version};
  const sessions = new Map();
  const acknowledged = new Set();
  // Saved interviews that no longer pass validation. Kept so that saving can't erase them.
  let damaged = [];
  let dirty = false;
  // A replaced fieldworker link changes the page's address but not its sync address,
  // so hosted pages save under the latter to find the same interviews again.
  const collection = el("offline-readiness") ? el("sync-panel").dataset.endpoint : location.pathname;
  const recoveryKey = "edsl.offline.recovery:" + JSON.stringify([collection, identity.survey_id, identity.survey_version]);
  let recoveryStorage;
  // Whether the latest changes reached browser storage
  let saved = false;
  const now = () => new Date().toISOString();
  const own = (object, key) => Object.prototype.hasOwnProperty.call(object, key);
  const tell = message => { el("notice").textContent = message; };
  const refreshSync = setupOfflineSync({sessions, acknowledged, archiveData, saveRecovery});
  function node(tag, text, parent) {
    const element = document.createElement(tag);
    if (text !== null) element.textContent = text;
    parent.append(element);
    return element;
  }
  function button(parent, text, action, primary = false) {
    const b = node("button", text, parent);
    b.type = "button";
    if (primary) b.className = "primary";
    b.onclick = action;
    return b;
  }
  function backupStatus(message) {
    el("backup-status").textContent = message || (dirty
      ? "Changes since the last verified JSON backup. Export a session archive."
      : "Open a saved archive to restore your collection.");
  }
  function changed() {
    dirty = true;
    backupStatus();
    saveRecovery();
  }
  // Leaving loses nothing while the collection is saved in this browser as it changes.
  // A standalone file warns until its JSON backup is current, since that backup can be
  // made offline and is the only copy that leaves the device. A fieldworker link
  // doesn't: its interviews leave by syncing, which may not be possible yet, and the
  // sync panel counts the ones still to send. It still warns when the latest changes
  // couldn't be saved: storage is full, or another tab holds this collection.
  const hosted = Boolean(el("offline-readiness"));
  window.addEventListener("beforeunload", event => {
    if (dirty && !(hosted && saved)) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
  function canonical(value) {
    if (Array.isArray(value)) return value.map(canonical);
    if (value !== null && typeof value === "object")
      return Object.fromEntries(Object.keys(value).sort().map(k => [k, canonical(value[k])]));
    return value;
  }
  const same = (a, b) => JSON.stringify(canonical(a)) === JSON.stringify(canonical(b));
  function permute(items) {
    const copy = items.slice();
    for (let i = copy.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [copy[i], copy[j]] = [copy[j], copy[i]];
    }
    return copy;
  }
  function matches(condition, answers) {
    if (own(condition, "always")) return condition.always;
    if (!own(answers, condition.key)) return false;
    const value = answers[condition.key], target = condition.value;
    switch (condition.op) {
      case "==": return value === target;
      case "!=": return value !== target;
      case "<": return value < target;
      case "<=": return value <= target;
      case ">": return value > target;
      case ">=": return value >= target;
      case "in": return target.includes(value);
      case "not in": return !target.includes(value);
    }
    throw Error("Unknown rule operator.");
  }
  function next(order, answers, previous = null) {
    let candidate = order[0];
    if (previous !== null) {
      const jump = questions[previous].after.find(r => matches(r.condition, answers));
      candidate = jump ? jump.target : order[order.indexOf(previous) + 1];
    }
    while (candidate != null) {
      const skip = questions[candidate].before.find(r => matches(r.condition, answers));
      if (!skip) return candidate;
      candidate = skip.target;
    }
    return null;
  }
  function move(session, previous) {
    session.current_question = next(session.question_order, session.answers, previous);
    session.draft = null;
    if (session.current_question === null) {
      session.status = "completed";
      // The device clock can move back during an interview.
      const time = now();
      session.completed_at = time < session.started_at ? session.started_at : time;
    }
  }
  function start() {
    const worker = el("worker").value.trim();
    if (!worker) {
      tell("Enter a fieldworker ID before starting an interview.");
      el("worker").focus();
      return;
    }
    const order = names.slice();
    for (const block of blocks) order.splice(names.indexOf(block[0]), block.length, ...permute(block));
    const options = {};
    for (const name of names) {
      const choices = questions[name].question_options;
      if (choices) options[name] = shuffle.includes(name) ? permute(choices) : choices.slice();
    }
    const s = {...identity, session_id: crypto.randomUUID(), fieldworker_id: worker, started_at: now(),
      completed_at: null, status: "in_progress", answers: {}, question_order: order, option_order: options};
    move(s, null);
    sessions.set(s.session_id, s);
    changed();
    if (s.current_question === null) dashboard();
    else interview(s);
  }
  function dashboard(message = "") {
    EDSLRespondent.close();
    el("respondent").hidden = true;
    el("recovery-alert").hidden = true;
    el("fieldwork").hidden = false;
    el("dashboard").hidden = false;
    el("interview").hidden = true;
    el("restore").disabled = false;
    const list = el("list");
    list.replaceChildren();
    const counts = {in_progress: 0, completed: 0, abandoned: 0};
    for (const s of sessions.values()) {
      counts[s.status]++;
      const row = node("article", null, list);
      node("strong", s.status.replace("_", " ") + " · " + s.fieldworker_id, row);
      node("p", s.session_id, row);
      node("p", "Started " + s.started_at + (s.completed_at ? " · Completed " + s.completed_at : ""), row);
      if (s.status === "in_progress") {
        button(row, "Resume", () => interview(s));
        button(row, "Abandon", () => {
          if (!window.confirm("Abandon this interview? Its answers will remain in the archive.")) return;
          s.status = "abandoned";
          changed();
          dashboard("Interview marked abandoned.");
        });
      } else {
        button(row, "View responses", () => {
          const panel = openPanel();
          node("h2", "Interview responses", panel);
          node("p", s.session_id, panel);
          for (const name of s.question_order.filter(n => own(s.answers, n))) {
            node("strong", name, panel);
            node("pre", JSON.stringify(s.answers[name]), panel);
          }
          button(panel, "Return to dashboard", () => dashboard());
        });
      }
    }
    el("collection").textContent = sessions.size + " total · " + counts.completed + " completed · " +
      counts.in_progress + " in progress · " + counts.abandoned + " abandoned";
    tell(message);
    refreshSync();
  }
  function openPanel() {
    el("dashboard").hidden = true;
    el("restore").disabled = true;
    el("interview").hidden = false;
    el("interview").replaceChildren();
    tell("");
    return el("interview");
  }
  function valid(q, value, draft = false) {
    if (!conforms(value, draft ? q.draft_schema : q.answer_schema)) return false;
    if (draft) return true;
    switch (q.question_type) {
      case "numerical_range": return value.min <= value.max;
      case "rank": {
        const ranks = Object.values(value).sort((a, b) => a - b);
        return ranks.length === (q.num_selections ?? q.question_options.length) && ranks.every((v, i) => v === i + 1);
      }
      case "budget": {
        const amounts = Object.assign({}, ...value);
        return Object.keys(amounts).length === value.length &&
          Math.abs(Object.values(amounts).reduce((sum, v) => sum + v, 0) - q.budget_sum) < 1e-5;
      }
      case "distribution": return Math.abs(Object.values(value).reduce((sum, v) => sum + v, 0) - 1) <= q.tolerance;
      case "date": {
        const day = new Date(value);
        return Number.isFinite(day.getTime()) && day.toISOString().slice(0, 10) === value &&
          (!q.min_date || q.min_date <= value) && (!q.max_date || value <= q.max_date);
      }
      case "date_time": {
        const instant = Date.parse(value);
        return /(?:Z|[+-]\d\d:\d\d)$/.test(value) && Number.isFinite(instant) &&
          (!q.min_datetime || Date.parse(q.min_datetime) <= instant) && (!q.max_datetime || instant <= Date.parse(q.max_datetime));
      }
      case "email": return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value);
      case "url": return /^[a-z][a-z\d+.\-]*:\S/i.test(value);
      default: return true;
    }
  }

  function interview(s) {
    if (history.state?.interview !== s.session_id) history.pushState({interview: s.session_id}, "");
    el("fieldwork").hidden = true;
    el("respondent").hidden = false;
    el("recovery-alert").hidden = !el("recovery-alert").textContent;
    const name = s.current_question, q = questions[name];
    const pipe = text => text.replace(/{{\s*([a-zA-Z_]\w*)\.answer\s*}}/g, (_, key) =>
      own(s.answers, key) ? String(s.answers[key]) : "");
    const question = {...q, edsl_class_name: "QuestionBase", question_text: pipe(q.question_text),
      instructions: q.instructions.map(pipe)};
    const choices = s.option_order[name];
    if (choices) question.question_options = choices;
    const formUsesText = ["multiple_choice", "checkbox", "linear_scale", "matrix", "checkbox_matrix"].includes(q.question_type);
    const optionsByLabel = new Map();
    let draft = s.draft;
    if (formUsesText) {
      const labelsByOption = new Map(q.question_options.map((option, i) => {
        const label = q.choice_texts?.[i] ?? String(option);
        optionsByLabel.set(label, option);
        return [option, label];
      }));
      question.question_options = choices.map(option => labelsByOption.get(option));
      // Older matrix drafts may hold the selected number itself.
      if (q.question_type === "matrix" && draft) draft = Object.fromEntries(
        Object.entries(draft).map(([row, v]) => [row, typeof v === "number" ? labelsByOption.get(v) : v]));
    }
    EDSLRespondent.show(el("respondent"), {
      sessionId: s.session_id, question, draft,
      progress: s.question_order.indexOf(name) / s.question_order.length,
      onDraft(value) {
        if (s.current_question !== name || same(value, s.draft)) return;
        s.draft = structuredClone(value);
        changed();
      },
      onAnswer(value) {
        if (s.current_question !== name) return;
        const typed = label => optionsByLabel.get(label);
        if (q.question_type === "multiple_choice") value = typed(value);
        if (q.question_type === "checkbox") value = value.map(typed);
        if (q.question_type === "matrix" || q.question_type === "checkbox_matrix") {
          value = Object.fromEntries(Object.entries(value).map(([row, v]) =>
            [row, Array.isArray(v) ? v.map(typed) : typed(v)]));
        }
        if (!valid(q, value)) return "Please enter a valid answer for this question.";
        s.answers[name] = value;
        move(s, name);
        changed();
        if (s.status === "completed") {
          history.back();
          dashboard("Interview completed.");
        } else interview(s);
      },
    });
    window.scrollTo(0, 0);
  }
  window.addEventListener("popstate", event => {
    const s = sessions.get(event.state?.interview);
    if (s?.status === "in_progress") interview(s);
    else if (!el("respondent").hidden) dashboard();
  });

  // The structural schema comes from the Python archive model. Survey-specific
  // invariants (routing and the realized order) are checked after the shape.
  function conforms(value, shape) {
    if (shape.$ref) return conforms(value, schema.$defs[shape.$ref.split("/").pop()]);
    if (shape.anyOf) return shape.anyOf.some(s => conforms(value, s));
    if (own(shape, "const") && value !== shape.const) return false;
    if (shape.enum && !shape.enum.includes(value)) return false;
    if (!shape.type) return true; // JsonValue, or an enum/const without a type.
    if (typeof value === "number" && (value < (shape.minimum ?? -Infinity) || value > (shape.maximum ?? Infinity))) return false;
    switch (shape.type) {
      case "null": return value === null;
      case "boolean": return typeof value === "boolean";
      case "number": return Number.isFinite(value);
      case "integer": return Number.isInteger(value);
      case "string": return typeof value === "string" && value.length >= (shape.minLength || 0) &&
        (!shape.pattern || new RegExp(shape.pattern).test(value));
      case "array": return Array.isArray(value) && value.length >= (shape.minItems ?? 0) &&
        value.length <= (shape.maxItems ?? Infinity) && (!shape.uniqueItems || new Set(value).size === value.length) &&
        value.every(v => conforms(v, shape.items));
      case "object":
        if (value === null || typeof value !== "object" || Array.isArray(value)) return false;
        if (shape.required && !shape.required.every(k => own(value, k))) return false;
        return Object.keys(value).every(k => {
          const child = shape.properties && own(shape.properties, k) ? shape.properties[k] : shape.additionalProperties;
          return child && conforms(value[k], child);
        });
      default: return false;
    }
  }
  function expect(value, message) { if (!value) throw Error(message); }
  function checkIdentity(value) {
    expect(value.survey_id === identity.survey_id && value.survey_version === identity.survey_version,
      "Survey ID or version differs from this file.");
  }
  function timestamp(text) {
    const d = new Date(text);
    expect(Number.isFinite(d.getTime()) && d.toISOString() === text, "Invalid timestamp.");
  }
  function permutation(actual, expected) {
    return actual.length === expected.length && new Set(actual).size === expected.length &&
      actual.every(v => expected.includes(v));
  }
  function validateSession(s) {
    checkIdentity(s);
    timestamp(s.started_at);
    const complete = s.status === "completed";
    expect(complete === (s.completed_at !== null) && complete === (s.current_question === null), "Invalid completion state.");
    if (complete) {
      timestamp(s.completed_at);
      expect(s.started_at <= s.completed_at, "Completion precedes start.");
    }
    const expected = names.slice();
    for (const block of blocks) {
      const i = names.indexOf(block[0]);
      const actual = s.question_order.slice(i, i + block.length);
      expect(permutation(actual, block), "Invalid randomized question order.");
      expected.splice(i, block.length, ...actual);
    }
    expect(same(expected, s.question_order), "Invalid question order.");
    const choices = names.filter(n => questions[n].question_options);
    expect(Object.keys(s.option_order).length === choices.length, "Invalid displayed options.");
    for (const n of choices) {
      const opts = questions[n].question_options, actual = s.option_order[n];
      expect(Array.isArray(actual) && (shuffle.includes(n) ? permutation(actual, opts) : same(actual, opts)),
        "Invalid options for " + n + ".");
    }
    const accepted = {};
    let current = next(expected, accepted);
    while (current !== null && own(s.answers, current)) {
      const value = s.answers[current];
      expect(valid(questions[current], value), "Invalid answer for " + current + ".");
      accepted[current] = value;
      current = next(expected, accepted, current);
    }
    expect(current === s.current_question && same(accepted, s.answers), "Answers disagree with the survey route.");
    expect(s.draft === null || (current !== null && valid(questions[current], s.draft, true)), "Invalid draft.");
  }
  function validateArchive(data) {
    expect(conforms(data, schema), "Invalid session archive structure or schema version.");
    expect(data.sessions.length === data.session_count, "Archive session count differs from its contents.");
    expect(data.schema_version === spec.runtime_version, "Incompatible archive schema version.");
    checkIdentity(data);
    timestamp(data.exported_at);
    for (const s of data.sessions) validateSession(s);
  }
  function importArchive(data) {
    validateArchive(data);
    const additions = new Map(), conflicts = new Set();
    let skipped = 0;
    for (const s of data.sessions) {
      const prior = sessions.get(s.session_id) || additions.get(s.session_id);
      if (!prior) additions.set(s.session_id, s);
      else if (same(s, prior)) skipped++;
      else conflicts.add(s.session_id);
    }
    for (const id of conflicts) additions.delete(id);
    for (const [id, s] of additions) sessions.set(id, s);
    if (!el("worker").value) el("worker").value = data.fieldworker_id;
    const fullBackup = !conflicts.size && data.fieldworker_id === el("worker").value &&
      new Set(data.sessions.map(s => s.session_id)).size === sessions.size;
    if (fullBackup) {
      dirty = false;
      backupStatus("This collection matches the archive you opened.");
    } else if (additions.size) {
      dirty = true;
      backupStatus();
    }
    saveRecovery();
    dashboard("Imported " + additions.size + ", skipped " + skipped + ", conflicting " + conflicts.size + "." +
      (conflicts.size ? " Review these session IDs in the source archives: " + Array.from(conflicts).join(", ") : ""));
  }
  function download(text, suffix, mime) {
    const a = node("a", null, document.body);
    a.href = URL.createObjectURL(new Blob([text], {type: mime}));
    const prefix = (spec.title + "_" + el("worker").value).replace(/[^a-z0-9_-]+/gi, "_");
    a.download = prefix + "_" + now().replace(/[:.]/g, "-") + suffix;
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    return a.download;
  }
  function showTutorialCommands(archiveName = "fieldworker_archive.json") {
    if (!el("import-guide")) return;
    let htmlName = location.pathname.split("/").pop();
    try { htmlName = decodeURIComponent(htmlName); } catch (error) { /* Keep literal percent signs. */ }
    if (!/\.html$/i.test(htmlName)) htmlName = "survey.html";
    // Quoted relative paths also handle filenames beginning with a dash.
    const quote = value => "'" + value.replaceAll("'", "'\\''") + "'";
    const htmlPath = quote("./" + htmlName);
    const syncFlag = el("sync-panel").dataset.uploadToken ? " --sync" : "";
    el("export-command").textContent = "ep surveys export-offline survey.ep -o " + htmlPath +
      " --title " + quote(spec.title) + " --survey-id " + quote(spec.survey_id) + syncFlag;
    el("restore-command").textContent = "ep surveys import-offline " + htmlPath + " -o restored-survey.ep";
    const command = "ep surveys import-offline " + htmlPath + " " + quote("./" + archiveName) + " -o responses.ep";
    el("preview-command").textContent = command + " --dry-run";
    el("import-command").textContent = command;
  }
  function csvCell(value) {
    let text = value !== null && typeof value === "object" ? JSON.stringify(value) : String(value ?? "");
    if (typeof value === "string" && /^\s*[=+@\x2d\t\r]/.test(value)) text = "'" + text;
    return '"' + text.replace(/"/g, '""') + '"';
  }
  function archiveData(records = Array.from(sessions.values())) {
    return {...identity, format: "edsl.offline-archive", schema_version: spec.runtime_version, exported_at: now(),
      fieldworker_id: el("worker").value, session_count: records.length, sessions: records};
  }
  el("archive").onclick = () => {
    const filename = download(JSON.stringify(archiveData(), null, 2), "_archive.json", "application/json");
    showTutorialCommands(filename);
    backupStatus("Archive download requested. Check the downloaded file. Import it to verify your backup.");
  };
  el("restore").onclick = () => el("file").click();
  el("file").onchange = async event => {
    const file = event.target.files[0];
    event.target.value = "";
    if (!file) return;
    try {
      importArchive(JSON.parse(await file.text()));
      showTutorialCommands(file.name);
    }
    catch (error) { tell("Import failed. " + error.message); }
  };
  el("csv").onclick = () => {
    const headers = ["session_id", "fieldworker_id", "started_at", "completed_at"];
    const rows = [[...headers.map(k => "session." + k), ...names]];
    for (const s of sessions.values()) {
      if (s.status === "completed") rows.push([...headers.map(k => s[k]), ...names.map(n => own(s.answers, n) ? s.answers[n] : null)]);
    }
    download(rows.map(row => row.map(csvCell).join(",")).join("\r\n") + "\r\n", "_responses.csv", "text/csv;charset=utf-8");
    tell("CSV download requested for " + (rows.length - 1) + " completed interviews.");
  };
  function showDamaged() {
    el("export-damaged").hidden = !damaged.length;
    el("export-damaged").textContent = "Export damaged interviews (" + damaged.length + ")";
  }
  el("export-damaged").onclick = () => download(JSON.stringify(damaged, null, 2), "_damaged.json", "application/json");
  el("title").textContent = spec.title;
  document.title = spec.title + " · Offline Survey";
  el("question-count").textContent = names.length;
  el("survey-version").textContent = spec.survey_version.slice(0, 12);
  el("survey-version").title = spec.survey_version;
  showTutorialCommands();
  el("start").onclick = start;
  el("worker").oninput = changed;
  function recoveryStatus(message, failed = false) {
    el("recovery-status").textContent = message;
    if (el("offline-readiness")) window.dispatchEvent(new CustomEvent("fieldwork-storage", {detail: !failed}));
    el("recovery-alert").textContent = failed ? message : "";
    el("recovery-alert").hidden = !failed || el("respondent").hidden;
  }
  function saveRecovery() {
    saved = false;
    if (!recoveryStorage) return;
    try {
      recoveryStorage.setItem(recoveryKey, JSON.stringify({archive: archiveData(), verified: !dirty,
        sync_endpoint: el("sync-panel").dataset.endpoint, synced: [...acknowledged], damaged}));
      el("clear-local").hidden = false;
      saved = true;
      recoveryStatus("Current collection saved in this browser.");
    } catch {
      recoveryStatus("The browser could not save the latest changes. Export a JSON archive from the dashboard.", true);
    }
  }
  function openCollection(lock) {
    let message = "";
    try {
      if (!lock) throw Error("Browser recovery is unavailable in this tab. Use JSON archives for backups.");
      const storage = window.localStorage;
      const raw = storage.getItem(recoveryKey);
      if (raw !== null) {
        el("clear-local").hidden = false;
        const {archive, verified, synced, sync_endpoint, damaged: setAside = []} = JSON.parse(raw);
        validateArchive({...archive, sessions: [], session_count: 0});
        expect(typeof verified === "boolean" && Array.isArray(setAside) &&
          new Set(archive.sessions.map(s => s?.session_id)).size === archive.session_count, "Invalid recovery record.");
        for (const s of [...archive.sessions, ...setAside]) {
          try {
            validateArchive({...archive, sessions: [s], session_count: 1});
            expect(!sessions.has(s.session_id), "Repeated session ID.");
            sessions.set(s.session_id, s);
          } catch { damaged.push(s); }
        }
        if (Array.isArray(synced) && sync_endpoint === el("sync-panel").dataset.endpoint) {
          for (const id of synced) if (sessions.get(id)?.status === "completed") acknowledged.add(id);
        }
        el("worker").value = archive.fieldworker_id;
        dirty = !verified;
        if (verified) backupStatus("This collection matches your last verified JSON backup.");
        message = "Recovered the local collection. Select Resume to continue an unfinished interview.";
        if (damaged.length) message += "\n" + damaged.length + " damaged interview(s) could not be opened. They are still saved on this device. " +
          "Export them under Fieldwork files and send the file to the researcher.";
        showDamaged();
      }
      if (el("offline-readiness")) {
        const probe = recoveryKey + ":probe";
        storage.setItem(probe, "ready");
        expect(storage.getItem(probe) === "ready", "Local storage check failed.");
        storage.removeItem(probe);
      }
      recoveryStorage = storage;
      // What it holds is what was just restored
      saved = true;
      recoveryStatus(raw === null ? "Browser recovery will save changes on this device." : "Collection restored from this browser.");
    } catch {
      recoveryStatus(lock ? "Browser recovery could not be opened. Any previous copy is preserved. Use a JSON archive to restore and back up this tab." :
        "Browser recovery is unavailable in this tab. If this survey is open in another tab, use that tab. Otherwise, export JSON backups while collecting.", true);
    }
    if (!el("backup-status").textContent) backupStatus();
    dashboard(message);
    el("fieldwork").inert = false;
  }
  el("clear-local").onclick = () => {
    if (!window.confirm("Clear every interview and the fieldworker ID from this tab and its browser recovery copy? Keep a verified JSON archive to restore them.")) return;
    try {
      const storage = window.localStorage;
      storage.removeItem(recoveryKey);
      recoveryStorage = storage;
    } catch {
      recoveryStatus("The browser could not clear its recovery copy.", true);
      return;
    }
    sessions.clear();
    acknowledged.clear();
    damaged = [];
    showDamaged();
    el("sync-result").textContent = "";
    el("worker").value = "";
    el("clear-local").hidden = true;
    dirty = false;
    backupStatus();
    recoveryStatus("Local collection cleared. New interviews will be saved on this device.");
    dashboard();
  };
  // Only one tab may replace this snapshot. Chrome releases its lock on close or crash.
  if (navigator.locks) {
    navigator.locks.request(recoveryKey, {ifAvailable: true}, async lock => {
      openCollection(lock);
      if (lock) await new Promise(() => {});
    }).catch(() => openCollection(null));
  } else openCollection(null);
})();
