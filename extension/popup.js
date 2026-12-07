const { currentTag, profileIsValid, tagged } = ReportRouter;
const form = document.getElementById("tag-form");
const input = document.getElementById("tag");
const remove = document.getElementById("remove");
const status = document.getElementById("status");
const fileHelp = document.getElementById("file-help");
const connection = document.getElementById("connection");

async function tagsHere() {
  const win = await chrome.windows.getCurrent();
  if (win.type !== "normal" || win.incognito) throw new Error("Use a regular Chrome window to set a tag.");
  const all = await tagged();
  return all.filter((tab) => tab.windowId === win.id);
}

async function changeTag(event, tag) {
  event.preventDefault();
  const buttons = [...form.querySelectorAll("button")];
  buttons.forEach((button) => { button.disabled = true; });
  try {
    const win = await chrome.windows.getCurrent();
    const reply = await chrome.runtime.sendMessage({ type: "change-tag", windowId: win.id, tag });
    if (reply?.error) {
      status.textContent = reply.error;
      return;
    }
    if (!reply || reply.tag !== tag) throw new Error("unconfirmed-tag");
    input.value = tag || "";
    remove.hidden = !tag;
    status.textContent = tag ? `Window tagged ${tag}.` : "Tag removed.";
  } catch {
    status.textContent = "Chrome could not update this window’s tag.";
  } finally {
    buttons.forEach((button) => { button.disabled = false; });
  }
}

form.addEventListener("submit", (event) => changeTag(event, input.value));
remove.addEventListener("click", (event) => changeTag(event, null));
tagsHere().then((here) => {
  input.value = currentTag(here[0] || {}) || "";
  remove.hidden = !here.length;
}).catch(() => { status.textContent = "Use a regular Chrome window to set a tag."; });

chrome.extension.isAllowedFileSchemeAccess().then((allowed) => { fileHelp.hidden = allowed; }).catch(() => {});

const reset = document.getElementById("reset-profile");
const pairing = document.getElementById("pairing");
const code = document.getElementById("profile");
async function showConnection(type) {
  reset.disabled = true;
  pairing.hidden = true;
  code.value = "";
  connection.textContent = "Connecting to the Linux companion…";
  try {
    const link = await chrome.runtime.sendMessage({ type });
    if (link?.status === "connected" && profileIsValid(link.profile)) {
      code.value = link.profile;
      pairing.hidden = false;
    }
    connection.textContent = ({
      connected: "Companion connected.",
      version: "Update the extension and companion to matching versions.",
      "profile-in-use": "This code is in use by another profile. Reset it here, then pair after this profile connects.",
    })[link?.status] || "Install the Linux companion with this extension’s ID, then reopen this panel.";
  } catch { connection.textContent = "Could not connect to the Linux companion."; }
  finally { reset.disabled = false; }
}

reset.addEventListener("click", () => {
  if (window.confirm("The CLI keeps using the old code until you unpair it. To retire it, first run ~/.local/bin/report-router unpair. Generate a new code?")) {
    showConnection("reset-profile");
  }
});
showConnection("status");
