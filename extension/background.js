importScripts("core.js");

const HOST = "com.mllabs.report_router_public";
const { currentTag, marker, markerTags, open, profileIsValid, tagged, tagIsValid, version } = ReportRouter;
const neutralMarker = marker.slice(0, -1);
async function newProfile() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  const generated = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  await chrome.storage.local.set({ profile: generated });
  return generated;
}
async function loadProfile() {
  const { profile } = await chrome.storage.local.get("profile");
  return profileIsValid(profile) ? profile : newProfile();
}

let profileReady;
function rememberProfile(promise) {
  profileReady = promise;
  promise.catch(() => {
    if (profileReady === promise) profileReady = undefined;
  });
  return promise;
}

let connection;
let tagChanges = Promise.resolve();

async function waitForMarker(id, windowId, tag) {
  return new Promise((resolve) => {
    const timeout = setTimeout(() => finish(false), 1500);
    function finish(valid) {
      clearTimeout(timeout);
      chrome.tabs.onUpdated.removeListener(changed);
      resolve(valid);
    }
    function changed(tabId, _info, tab) {
      if (tabId === id && tab.windowId === windowId && currentTag(tab) === tag) finish(true);
    }
    chrome.tabs.onUpdated.addListener(changed);
    chrome.tabs.get(id).then((tab) => changed(id, {}, tab), () => finish(false));
  });
}

async function changeTag(windowId, tag) {
  if (!Number.isInteger(windowId)) return { error: "Use a regular Chrome window to set a tag." };
  if (tag !== null && !tagIsValid(tag)) return { error: "Use lowercase letters, digits, or hyphens. Start and end with a letter or digit." };
  const win = await chrome.windows.get(windowId);
  if (win.type !== "normal" || win.incognito) return { error: "Use a regular Chrome window to set a tag." };
  const all = await tagged();
  const here = all.filter((tab) => tab.windowId === windowId);
  if (tag && all.some((tab) => tab.windowId !== windowId && markerTags(tab).includes(tag))) {
    return { error: "That tag is in use in another window." };
  }
  if (here.length > 1) return { error: "Close the extra pinned tag tab before changing this window’s tag." };
  let id = here[0]?.id;
  const changed = { error: "The pinned tag changed. Open this panel to try again." };
  if (id !== undefined) {
    const current = await chrome.tabs.get(id);
    const original = currentTag(here[0]);
    if (!original || current.windowId !== windowId || currentTag(current) !== original) return changed;
  }
  if (tag) {
    if (id === undefined) {
      const neutral = (tab) => tab.windowId === windowId && !tab.pinned && tab.url === neutralMarker &&
        (!tab.pendingUrl || tab.pendingUrl === neutralMarker);
      const reusable = (await chrome.tabs.query({ windowId, pinned: false })).find(neutral);
      if (reusable && neutral(await chrome.tabs.get(reusable.id))) id = reusable.id;
    }
    const tab = id === undefined
      ? await chrome.tabs.create({ windowId, url: marker + tag, pinned: true, active: false })
      : await chrome.tabs.update(id, { pinned: true, url: marker + tag });
    id = tab?.id;
    if (id === undefined || !(await waitForMarker(id, windowId, tag))) {
      return { error: "Chrome did not confirm the tag. It may still appear. Reopen this panel to check." };
    }
  } else if (id !== undefined) {
    await chrome.tabs.update(id, { pinned: false, url: neutralMarker });
  }
  const confirmed = await tagged();
  const local = confirmed.filter((tab) => tab.windowId === windowId);
  if (!tag) return local.length ? changed : { tag: null };
  const matching = confirmed.filter((tab) => markerTags(tab).includes(tag));
  return local.length === 1 && local[0].id === id && currentTag(local[0]) === tag && matching.length === 1
    ? { tag } : changed;
}

async function connect(refresh = false) {
  const selected = profileReady ?? rememberProfile(loadProfile());
  const profile = await selected;
  if (selected !== profileReady) return connect(refresh);
  if (connection) {
    const existing = connection;
    const status = await existing.ready;
    if (!refresh || status !== "connected") return { profile, status };
    if (await existing.check()) return { profile, status };
    return connect();
  }

  let port;
  try { port = chrome.runtime.connectNative(HOST); } catch { return { profile, status: "offline" }; }
  let finish;
  const ready = new Promise((resolve) => { finish = resolve; });
  let health;
  let healthTimeout;
  const current = { port, ready, status: "connecting", close, check };
  connection = current;
  const deadline = setTimeout(() => close("offline", true), 1800);
  function finishHealth(alive) {
    clearTimeout(healthTimeout);
    health?.resolve(alive);
    health = undefined;
  }
  function close(status, disconnect = false) {
    if (current.status === "closed") return;
    current.status = "closed";
    clearTimeout(deadline);
    if (connection === current) connection = undefined;
    finish(status);
    finishHealth(false);
    if (disconnect) {
      try { port.disconnect(); } catch { /* Already disconnected. */ }
    }
  }
  function check() {
    if (current.status !== "connected") return Promise.resolve(false);
    if (health) return health.promise;
    let resolve;
    const promise = new Promise((finishCheck) => { resolve = finishCheck; });
    health = { promise, resolve };
    healthTimeout = setTimeout(() => close("offline", true), 1800);
    try { port.postMessage({ type: "health", version }); } catch { close("offline", true); }
    return promise;
  }
  port.onDisconnect.addListener(() => {
    void chrome.runtime.lastError;
    close("offline");
  });
  port.onMessage.addListener(async (message) => {
    if (connection !== current || !message || typeof message !== "object") return;
    if (current.status === "connecting") {
      if (message.version !== version) close("version", true);
      else if (message.type === "ready" && message.profile === profile) {
        clearTimeout(deadline);
        current.status = "connected";
        finish("connected");
      } else close(message.reason === "profile-in-use" ? "profile-in-use" : "offline", true);
      return;
    }
    if (current.status !== "connected") return;
    if (message.type === "alive" && message.version === version) {
      finishHealth(true);
      return;
    }
    const response = await open(message, () => connection === current && current.status === "connected");
    if (connection === current) {
      try { port.postMessage({ version, id: message.id, ...response }); } catch { /* Unknown to the CLI. */ }
    }
  });
  try { port.postMessage({ type: "hello", version, profile }); } catch { close("offline", true); }
  return { profile, status: await ready };
}

function start() { connect().catch(() => {}); }
chrome.runtime.onStartup.addListener(start);
chrome.runtime.onInstalled.addListener(start);
chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (sender.id !== chrome.runtime.id || sender.url !== chrome.runtime.getURL("popup.html")) return;
  if (message?.type === "change-tag") {
    const operation = tagChanges.then(() => changeTag(message.windowId, message.tag));
    tagChanges = operation.catch(() => {});
    operation.then(respond, () => respond({ error: "Chrome could not update this window’s tag." }));
    return true;
  }
  if (message?.type === "reset-profile") {
    rememberProfile(Promise.resolve(profileReady).then(newProfile, newProfile));
    connection?.close("offline", true);
  } else if (message?.type !== "status") return;
  connect(true).then(respond, () => respond({ status: "offline" }));
  return true;
});
