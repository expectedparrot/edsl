"use strict";
(() => {
  const status = document.getElementById("offline-readiness");
  const retry = document.getElementById("prepare-again");
  let pageCached = false, storageReady = false, cacheFailed = false;
  function update() {
    status.textContent = pageCached && storageReady ? "Ready for offline use" :
      cacheFailed ? "Offline preparation failed. Reconnect and retry before leaving coverage." :
      pageCached ? "Survey cached. Local interview storage must be available before fieldwork." :
      "Preparing this phone for offline use…";
    document.getElementById("start").disabled = !(pageCached && storageReady);
    retry.hidden = !cacheFailed;
  }
  window.addEventListener("fieldwork-storage", e => { storageReady = e.detail; update(); });
  // Ask the browser not to clear this site's storage, where unsynced interviews wait,
  // when the phone runs low on space. Each browser decides; if it says no, say so.
  async function keepStorage() {
    let kept = false;
    try {
      kept = await navigator.storage.persisted() || await navigator.storage.persist();
    } catch {}
    document.getElementById("storage-note").hidden = kept;
  }
  async function prepare() {
    pageCached = cacheFailed = false;
    update();
    const scope = new URL("./", location.href).href;
    try {
      const sw = navigator.serviceWorker;
      const script = new URL("worker.js", scope).href;
      const isPrepared = async () => {
        if (sw.controller?.scriptURL !== script) return false;
        const proof = await fetch(new URL("offline-ready", scope), {
          credentials: "omit", cache: "no-store", redirect: "error", signal: AbortSignal.timeout(5000)
        });
        return proof.ok && (await proof.text()) === new URL(scope).pathname.split("/").at(-2);
      };
      if (!(await isPrepared())) await sw.register(script, {scope, updateViaCache: "none"});
      // Only this publication’s controlling worker can answer the offline probe.
      for (let i = 0; i < 100; i++) {
        if (await isPrepared()) {
          pageCached = true;
          break;
        }
        await new Promise(resolve => setTimeout(resolve, 100));
      }
      cacheFailed = !pageCached;
    } catch { cacheFailed = true; }
    update();
  }
  retry.onclick = prepare;
  prepare();
  keepStorage();
})();
