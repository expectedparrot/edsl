"use strict";

// Only the dashboard talks to Coopr. Connectivity checks never carry survey data.
function setupOfflineSync({sessions, acknowledged, archiveData, saveRecovery}) {
  const el = id => document.getElementById(id);
  const endpoint = el("sync-panel").dataset.endpoint;
  const uploadToken = el("sync-panel").dataset.uploadToken;
  let authorized = Boolean(uploadToken);
  const protocol = "edsl.offline-sync.v1";
  let connected = false, checking = false, sending = false;
  let probeNumber = 0, lastProbe = 0;

  function pending() {
    return [...sessions.values()].filter(s => s.status === "completed" && !acknowledged.has(s.session_id));
  }
  function refresh() {
    const count = pending().length;
    el("sync-send").disabled = !authorized || !connected || sending || !count;
    el("sync-check").disabled = !authorized || checking || sending;
    el("clear-local").disabled = sending;
    el("sync-count").textContent = acknowledged.size + " synced · " + count + " completed awaiting sync";
  }
  async function request(options, timeout) {
    return fetch(endpoint, {...options, mode: "cors", credentials: "omit", redirect: "error",
      referrerPolicy: "no-referrer", cache: "no-store", signal: AbortSignal.timeout(timeout)});
  }
  async function check() {
    if (!authorized || sending || el("fieldwork").hidden || document.hidden) return;
    const attempt = ++probeNumber;
    lastProbe = Date.now();
    checking = true;
    if (!connected) el("sync-status").textContent = "Checking connection…";
    refresh();
    let available = false;
    try {
      if (navigator.onLine) {
        const response = await request({method: "GET"}, 5000);
        available = response.ok && (await response.json()).protocol === protocol;
      }
    } catch { /* Includes offline, timeout, CORS, and older Coopr deployments. */ }
    if (attempt !== probeNumber) return;
    checking = false;
    connected = available && navigator.onLine;
    el("sync-status").textContent = connected
      ? "Connected to Expected Parrot."
      : "Sync service unavailable. You can still collect interviews and export files.";
    refresh();
  }
  function validateReceipt(data, archive) {
    const remaining = new Set(archive.sessions.map(s => s.session_id));
    if (data.protocol !== protocol || data.survey_id !== archive.survey_id || data.survey_version !== archive.survey_version)
      throw Error("The receipt identifies a different survey or protocol.");
    for (const key of ["imported", "duplicates", "conflicts"]) {
      if (!Array.isArray(data[key]) || !data[key].every(id => remaining.delete(id)))
        throw Error("The receipt contains unexpected or repeated session IDs.");
    }
    if (!Array.isArray(data.rejected) || !data.rejected.every(r => typeof r?.reason === "string" && remaining.delete(r.session_id)))
      throw Error("The receipt contains unexpected or repeated session IDs.");
    if (remaining.size) throw Error("The receipt is missing session IDs.");
  }
  async function send() {
    if (el("sync-send").disabled) return;
    const queue = pending();
    sending = true;
    const conflicts = [], rejected = [];
    let retryProbe = false;
    el("sync-result").textContent = "Sending completed interviews…";
    refresh();
    try {
      // Keep request sizes bounded. Commit each receipt before sending the next batch.
      for (let start = 0; start < queue.length; start += 50) {
        const archive = archiveData(queue.slice(start, start + 50));
        const response = await request({method: "POST", headers: {"Content-Type": "application/json",
          Authorization: "Bearer " + uploadToken}, body: JSON.stringify(archive)}, 30000);
        if (response.status === 401 || response.status === 403) {
          authorized = false;
          ++probeNumber;
          el("sync-status").textContent = "Sync authorization expired or was revoked. Ask the researcher for a newly paired survey file.";
          throw Error("This file is no longer authorized to upload.");
        }
        if (!response.ok) throw Error("The service returned HTTP " + response.status + ".");
        const receipt = await response.json();
        validateReceipt(receipt, archive);
        for (const id of [...receipt.imported, ...receipt.duplicates]) acknowledged.add(id);
        conflicts.push(...receipt.conflicts);
        rejected.push(...receipt.rejected);
        saveRecovery();
        refresh();
      }
      el("sync-result").textContent = "Sync finished.";
    } catch (error) {
      el("sync-result").textContent = "Sync interrupted. " + error.message + " Unconfirmed interviews can be retried.";
      retryProbe = true;
    } finally {
      if (conflicts.length) el("sync-result").textContent += " Review conflicting session IDs: " + conflicts.join(", ");
      if (rejected.length) el("sync-result").textContent += " Not accepted: " +
        rejected.map(r => r.session_id + " (" + r.reason + ")").join(", ") +
        ". These stay on this device. Export a session archive and send it to the researcher.";
      sending = false;
      refresh();
      if (retryProbe || !navigator.onLine) {
        connected = false;
        refresh();
        check();
      }
    }
  }
  function offline() {
    if (!authorized) return;
    ++probeNumber;
    connected = checking = false;
    el("sync-status").textContent = "Offline. You can still collect interviews and export files.";
    refresh();
  }
  if (!authorized) {
    el("sync-status").textContent = "This file was exported for local collection. Transfer responses with a session archive.";
    el("sync-check").hidden = true;
    refresh();
    return refresh;
  }
  el("sync-send").addEventListener("click", send);
  el("sync-check").addEventListener("click", check);
  window.addEventListener("offline", offline);
  window.addEventListener("online", check);
  document.addEventListener("visibilitychange", check);
  window.setInterval(check, 30000);
  check();
  return () => {
    refresh();
    if (Date.now() - lastProbe > 30000) check();
  };
}
