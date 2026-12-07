import { readFileSync } from "node:fs";
import { equal } from "node:assert/strict";
import { test } from "node:test";
import { runInNewContext } from "node:vm";

const source = readFileSync(new URL("background.js", import.meta.url), "utf8");
const profile = "a".repeat(32);
const marker = "chrome-extension://fixture/marker.html#";

function event() {
  const handlers = new Set();
  return { addListener: (fn) => handlers.add(fn), removeListener: (fn) => handlers.delete(fn),
    notify: (...args) => handlers.forEach((fn) => fn(...args)) };
}

test("popup reconnects after the first native handshake timed out", async () => {
  const ports = [];
  let deadline;
  const runtime = {
    id: "fixture", getURL: (path) => "chrome-extension://fixture/" + path,
    onStartup: event(), onInstalled: event(), onMessage: event(),
    connectNative() {
      const port = { onMessage: event(), onDisconnect: event(),
        disconnect() { /* Chrome does not notify the local end. */ },
        postMessage(message) {
          if (ports.length > 1) this.onMessage.notify({ type: "ready", version: 2, profile: message.profile });
        } };
      ports.push(port);
      return port;
    },
  };
  const context = {
    importScripts() {}, ReportRouter: { marker, version: 2, profileIsValid: () => true },
    chrome: { runtime, storage: { local: { async get() { return { profile }; } } } },
    setTimeout: (fn) => { deadline = fn; return 1; }, clearTimeout() { deadline = undefined; },
  };
  runInNewContext(source, context);
  const status = () => new Promise((resolve) => runtime.onMessage.notify({ type: "status" },
    { id: runtime.id, url: runtime.getURL("popup.html") }, resolve));
  const first = status();
  await new Promise((resolve) => setImmediate(resolve));
  deadline();
  equal((await first).status, "offline");
  equal((await status()).status, "connected");
  equal(ports.length, 2);
});

test("popup retires the older native process and connects to the new build", async () => {
  const ports = [];
  const runtime = {
    id: "fixture", getURL: (path) => "chrome-extension://fixture/" + path,
    onStartup: event(), onInstalled: event(), onMessage: event(),
    connectNative() {
      const port = {
        onMessage: event(),
        onDisconnect: event(),
        postMessage(message) {
          if (message.type === "hello") {
            this.onMessage.notify({ type: "ready", version: 2, profile: message.profile });
          } else if (message.type === "health") {
            if (ports.length === 1) this.onDisconnect.notify();
            else this.onMessage.notify({ type: "alive", version: 2 });
          }
        },
      };
      ports.push(port);
      return port;
    },
  };
  const context = {
    importScripts() {}, ReportRouter: { marker, version: 2, profileIsValid: () => true },
    chrome: { runtime, storage: { local: { async get() { return { profile }; } } } },
    setTimeout, clearTimeout,
  };
  runInNewContext(source, context);
  const status = () => new Promise((resolve) => runtime.onMessage.notify({ type: "status" },
    { id: runtime.id, url: runtime.getURL("popup.html") }, resolve));
  equal((await status()).status, "connected");
  equal((await status()).status, "connected");
  equal((await status()).status, "connected");
  equal(ports.length, 2);
});

test("concurrent tag changes confirm one window and reuse its neutral marker", async () => {
  const id = "fixture";
  const url = "chrome-extension://fixture/popup.html";
  const unrelated = { id: 10, windowId: 1, pinned: false, url: "https://example.com/" };
  const marks = [unrelated];
  const runtime = { id, getURL: () => url, onStartup: event(), onInstalled: event(), onMessage: event() };
  const context = {
    importScripts() {},
    ReportRouter: {
      version: 2, marker, profileIsValid: () => true, tagIsValid: (tag) => tag === "research",
      currentTag: (tab) => tab.url.slice(marker.length),
      markerTags: (tab) => [tab.url.slice(marker.length)],
      tagged: async () => marks.filter((tab) => tab.pinned && tab.url.startsWith(marker)),
    },
    chrome: {
      runtime, storage: { local: { async get() { return { profile }; } } },
      windows: { async get(windowId) { return { id: windowId, type: "normal" }; } },
      tabs: {
        onUpdated: event(),
        async get(tabId) { return marks.find((tab) => tab.id === tabId); },
        async query({ windowId, pinned }) { return marks.filter((tab) => tab.windowId === windowId && tab.pinned === pinned); },
        async create(tab) {
          await new Promise((resolve) => setImmediate(resolve));
          const created = { ...tab, id: marks.length + 1 };
          marks.push(created);
          return created;
        },
        async update(tabId, changes) {
          return Object.assign(marks.find((tab) => tab.id === tabId), changes);
        },
      },
    },
    setTimeout, clearTimeout,
  };
  runInNewContext(source, context);
  const set = (windowId, tag) => new Promise((resolve) => runtime.onMessage.notify(
    { type: "change-tag", tag, windowId }, { id, url }, resolve));
  const [first, second] = await Promise.all([set(1, "research"), set(2, "research")]);
  equal(first.tag, "research");
  equal(second.error, "That tag is in use in another window.");
  equal(marks.length, 2);
  const tagTab = marks.find((tab) => tab.id !== unrelated.id);
  equal(tagTab.windowId, 1);
  equal((await set(1, null)).tag, null);
  equal(tagTab.pinned, false);
  equal(tagTab.url, marker.slice(0, -1));
  equal((await set(1, "research")).tag, "research");
  equal(marks.length, 2);
  equal(tagTab.pinned, true);
  equal(tagTab.url, marker + "research");
  equal(marks[0].url, "https://example.com/");
});

test("one worker recovers after a failed profile read and failed reset write", async () => {
  let reads = 0;
  let writes = 0;
  const id = "fixture";
  const url = "chrome-extension://fixture/popup.html";
  const runtime = {
    id, getURL: () => url, onStartup: event(), onInstalled: event(), onMessage: event(),
    connectNative() {
      return { onMessage: event(), onDisconnect: event(), disconnect() {},
        postMessage(message) {
          if (message.type === "hello") this.onMessage.notify({ type: "ready", version: 2, profile: message.profile });
          if (message.type === "health") this.onMessage.notify({ type: "alive", version: 2 });
        },
      };
    },
  };
  const context = {
    importScripts() {}, ReportRouter: { marker, version: 2, profileIsValid: (value) => value === profile },
    chrome: { runtime, storage: { local: {
      async get() { if (++reads === 1) throw new Error("read failed"); return { profile }; },
      async set() { if (++writes === 1) throw new Error("write failed"); },
    } } },
    crypto: { getRandomValues: (bytes) => bytes.fill(255) },
    setTimeout, clearTimeout,
  };
  runInNewContext(source, context);
  const call = (type) => new Promise((resolve) => runtime.onMessage.notify({ type }, { id, url }, resolve));
  equal((await call("status")).status, "offline");
  equal((await call("status")).profile, profile);
  equal((await call("reset-profile")).status, "offline");
  const reset = await call("reset-profile");
  equal(reset.status, "connected");
  equal(reset.profile, "f".repeat(32));
  equal(reads, 2);
  equal(writes, 2);
});
