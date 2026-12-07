import { readFileSync } from "node:fs";
import { equal, match } from "node:assert/strict";
import { test } from "node:test";
import { runInNewContext } from "node:vm";

const source = readFileSync(new URL("popup.js", import.meta.url), "utf8");

test("a copied profile cannot offer a pairing command until its own connection is ready", async () => {
  const code = "a".repeat(32);
  let next = { status: "profile-in-use", profile: code };
  let confirmText;
  const elements = new Map();
  const lookup = (id) => {
    if (!elements.has(id)) elements.set(id, { addEventListener(event, handler) { this[event] = handler; } });
    return elements.get(id);
  };
  const context = {
    document: { getElementById: lookup },
    window: { confirm(text) { confirmText = text; return false; } },
    chrome: {
      windows: { async getCurrent() { return { id: 1, type: "normal" }; } },
      extension: { async isAllowedFileSchemeAccess() { return false; } },
      runtime: { async sendMessage() { return next; } },
    },
    ReportRouter: { currentTag: () => null, tagged: async () => [], profileIsValid: () => true },
  };
  runInNewContext(source, context);
  await new Promise((resolve) => setImmediate(resolve));
  equal(lookup("profile").value, "");
  equal(lookup("pairing").hidden, true);
  match(lookup("connection").textContent, /Reset/);
  next = { status: "connected", profile: code };
  await context.showConnection("status");
  equal(lookup("pairing").hidden, false);
  equal(lookup("profile").value, code);
  next = { status: "offline", profile: code };
  await context.showConnection("status");
  equal(lookup("pairing").hidden, true);
  equal(lookup("profile").value, "");
  lookup("reset-profile").click();
  match(confirmText, /~\/\.local\/bin\/report-router unpair/);
});

test("marker page wraps a single long tag within its padded container", () => {
  const styles = readFileSync(new URL("style.css", import.meta.url), "utf8");
  match(styles, /\.marker main\s*\{[^}]*box-sizing:\s*border-box[^}]*max-width:\s*100%/);
  match(styles, /\.marker h1\s*\{[^}]*overflow-wrap:\s*anywhere/);
});
