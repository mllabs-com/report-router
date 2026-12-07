/* Shared between the extension popup and the routing worker. */
globalThis.ReportRouter = (() => {
  const version = 2;
  const marker = `${chrome.runtime.getURL("marker.html")}#`;
  const tagIsValid = (tag) => typeof tag === "string" && /^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$(?![\s\S])/u.test(tag);
  const profileIsValid = (profile) => typeof profile === "string" && profile.length === 32 && /^[a-f0-9]+$/.test(profile);
  const fail = (reason) => ({ result: "rejected", reason });

  function markerTag(url) {
    if (!url?.startsWith(marker)) return null;
    const tag = url.slice(marker.length);
    return tagIsValid(tag) ? tag : null;
  }

  function currentTag(tab) {
    if (!tab.pinned || tab.incognito ||
        (tab.pendingUrl && tab.pendingUrl !== tab.url)) return null;
    return markerTag(tab.url);
  }

  function markerTags(tab) {
    return tab.pinned && !tab.incognito ? [markerTag(tab.url), markerTag(tab.pendingUrl)].filter(Boolean) : [];
  }

  async function tagged() {
    return (await chrome.tabs.query({ pinned: true })).filter((tab) => markerTags(tab).length);
  }

  function sameDestination(marks, tag, expected) {
    const matches = marks.filter((tab) => markerTags(tab).includes(tag));
    return matches.length === 1 && matches[0].id === expected.id && matches[0].windowId === expected.windowId &&
      currentTag(matches[0]) === tag && marks.filter((tab) => tab.windowId === expected.windowId).length === 1;
  }

  function target(value, file) {
    if (typeof value !== "string" || new TextEncoder().encode(value).length > 4096 ||
        /[\s\x00-\x1f\x7f\\]/u.test(value)) return null;

    try {
      const url = new URL(value);
      if (url.username || url.password) return null;
      if (file === false && /^https?:\/\//i.test(value) &&
          ["http:", "https:"].includes(url.protocol) && url.hostname) return url.href;
      if (file === true && /^file:\/\/\/[^/]/.test(value) && url.protocol === "file:" &&
          !url.host && !/[?#]/.test(value) && !/[\x00-\x1f\x7f\\]/.test(decodeURIComponent(url.pathname))) {
        return url.href;
      }
    } catch { /* An invalid URL is never passed to Chrome. */ }
    return null;
  }

  function isBlank(tab, windowId) {
    return tab.windowId === windowId && !tab.active && !tab.incognito && !tab.pinned &&
      [tab.url, tab.pendingUrl].every((url) => !url || url === "about:blank");
  }

  async function open(request, connected = () => true) {
    const { id, tag, url, file, expiresAt, budgetMs } = request;
    const href = target(url, file);
    if (Object.keys(request).sort().join(",") !== "budgetMs,expiresAt,file,id,tag,type,url,version" ||
        request.type !== "open" || request.version !== version || !Number.isSafeInteger(id) ||
        id < 1 || !tagIsValid(tag) || !href || !Number.isSafeInteger(expiresAt) ||
        !Number.isSafeInteger(budgetMs) || budgetMs < 1 || budgetMs > 8000) return fail("invalid-request");

    const wallRemaining = expiresAt - Date.now();
    // Reject a detectable clock rollback. Allow a little clock slew.
    if (wallRemaining > budgetMs + 25) return fail("request-expired-before-dispatch");
    const expiresMonotonic = performance.now() + Math.min(wallRemaining, budgetMs);
    const expired = () => Date.now() >= expiresAt || performance.now() >= expiresMonotonic;
    function preflight() {
      if (!connected()) return fail("destination-unavailable");
      if (expired()) return fail("request-expired-before-dispatch");
    }

    let dispatched = false;
    try {
      const initial = preflight();
      if (initial) return initial;
      const allowedFile = () => chrome.extension.isAllowedFileSchemeAccess();
      if (file && !(await allowedFile())) return fail("file-access-disabled");
      const marks = await tagged();
      const expected = marks.find((tab) => currentTag(tab) === tag);
      if (!expected) return fail(marks.some((tab) => markerTags(tab).includes(tag)) ? "destination-changed" : "untagged");
      if (!sameDestination(marks, tag, expected)) return fail("ambiguous-tag");
      const windowId = expected.windowId;
      const win = await chrome.windows.get(windowId);
      if (win.incognito || win.type !== "normal") return fail("destination-unavailable");

      const beforeCreate = preflight();
      if (beforeCreate) return beforeCreate;
      const { id: tabId } = await chrome.tabs.create({ windowId, url: "about:blank", active: false });
      if (file && !(await allowedFile())) return fail("file-access-disabled");
      const still = await tagged();
      const blank = await chrome.tabs.get(tabId);
      if (!isBlank(blank, windowId) || !sameDestination(still, tag, expected)) {
        return fail("destination-changed");
      }
      const beforeNavigation = preflight();
      if (beforeNavigation) return beforeNavigation;
      dispatched = true;
      const updated = await chrome.tabs.update(tabId, { url: href });
      if (updated?.id !== tabId || updated.windowId !== windowId ||
          !sameDestination(await tagged(), tag, expected) || (await chrome.tabs.get(tabId)).windowId !== windowId) {
        return { result: "unknown", reason: "destination-changed-after-dispatch" };
      }
      return { result: "opened" };
    } catch {
      return dispatched ? { result: "unknown", reason: "navigation-unconfirmed" } : fail("destination-unavailable");
    }
  }

  return { currentTag, marker, markerTags, open, profileIsValid, tagged, tagIsValid, version };
})();
