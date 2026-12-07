function render() {
  const tag = location.hash.slice(1);
  const valid = /^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$/.test(tag);
  const title = valid ? `Reports: ${tag}` : "Report Router tag";
  document.title = title;
  document.getElementById("project").textContent = title;
  document.getElementById("marker-status").textContent = valid
    ? "Keep this tab pinned to route reports here."
    : "This tab has no project tag.";
}
addEventListener("hashchange", render);
render();
