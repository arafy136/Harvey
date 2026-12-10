/* Harvey Computer page: folders, files and apps opened to Harvey.
 * Loaded after app.js and agents.js; reuses request(), escapeHtml(),
 * setMessage(), pageViews, when() and agentName(). File names and contents
 * are untrusted, so everything is escaped or set as plain text. */

pageViews.computer = document.querySelector("#computer-page");

const computer = { overview: null, folderId: null, path: "", file: null, finding: "" };
const bridge = () => window.pywebview?.api;

function computerMessage(message, isError = false) {
  showMessage("#computer-message", message, isError);
}

function formatSize(bytes) {
  if (bytes == null) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1048576) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1048576).toFixed(1)} MB`;
}

async function loadComputer() {
  computer.overview = await request("/api/desktop");
  renderComputerFolders();
  renderComputerApps();
  renderComputerActions();
  const select = document.querySelector("#computer-folder-select");
  const enabled = computer.overview.folders.filter((folder) => folder.enabled);
  select.innerHTML = options(enabled.map((folder) => [folder.id, folder.label]), computer.folderId);
  if (!enabled.some((folder) => folder.id === computer.folderId)) {
    computer.folderId = enabled[0]?.id ?? null;
    computer.path = "";
  }
  select.value = computer.folderId ?? "";
  await loadEntries();
  const hasBridge = typeof bridge()?.choose_folder === "function";
  document.querySelectorAll("[data-browse]").forEach((button) => { button.hidden = !hasBridge; });
}

function renderComputerFolders() {
  const { folders } = computer.overview;
  view("#computer-folders").html = folders.length ? folders.map((folder) => `
    <article class="computer-item ${folder.enabled ? "" : "off"}">
      <div><strong>${escapeHtml(folder.label)}</strong><small>${escapeHtml(folder.path)}${folder.available ? "" : " · not found on this PC"}</small></div>
      <select data-folder-access="${folder.id}" aria-label="Access for ${escapeHtml(folder.label)}">
        ${options([["read", "Read only"], ["read_write", "Read and write"]], folder.access)}</select>
      <label class="checkbox-label"><input type="checkbox" data-folder-enabled="${folder.id}" ${folder.enabled ? "checked" : ""}> On</label>
      <button type="button" class="button quiet" data-folder-remove="${folder.id}">Remove</button>
    </article>`).join("") : `<p class="empty-state">No folders yet. Harvey cannot see any of your files.</p>`;
}

function renderComputerApps() {
  const { apps } = computer.overview;
  view("#computer-apps").html = apps.length ? apps.map((app) => `
    <article class="computer-item ${app.enabled ? "" : "off"}">
      <div><strong>${escapeHtml(app.label)}</strong><small>${escapeHtml(app.path)}${app.available ? "" : " · not found"}</small></div>
      <button type="button" class="button quiet" data-app-launch="${app.id}" ${app.enabled && app.available ? "" : "disabled"}>Launch</button>
      <label class="checkbox-label"><input type="checkbox" data-app-enabled="${app.id}" ${app.enabled ? "checked" : ""}> On</label>
      <button type="button" class="button quiet" data-app-remove="${app.id}">Remove</button>
    </article>`).join("") : `<p class="empty-state">No apps yet.</p>`;
}

function renderComputerActions() {
  const { actions } = computer.overview;
  view("#computer-actions").html = actions.length ? actions.map((action) => {
    const who = action.actor_type === "agent" ? agentName(action.actor_id) : action.actor_type === "user" ? "You" : "Harvey";
    return `<p class="wf-activity"><small>${when(action.created_at)}</small> ${badge(action.status === "completed" ? "done" : action.status === "refused" ? "blocked" : "failed")}
      <strong>${escapeHtml(who)}</strong> · ${escapeHtml(action.kind.replaceAll("_", " "))} · ${escapeHtml(action.message || action.target)}</p>`;
  }).join("") : `<p class="empty-state">Nothing yet.</p>`;
}

async function loadEntries() {
  const container = document.querySelector("#computer-entries");
  const actions = document.querySelector("#computer-file-actions");
  if (!computer.folderId) {
    actions.hidden = true;
    container.innerHTML = `<p class="empty-state">Add a folder above to start.</p>`;
    document.querySelector("#computer-breadcrumb").innerHTML = "";
    return;
  }
  actions.hidden = false;
  const query = computer.finding.trim();
  const result = query
    ? await request(`/api/desktop/folders/${computer.folderId}/find?q=${encodeURIComponent(query)}&path=${encodeURIComponent(computer.path)}`)
    : await request(`/api/desktop/folders/${computer.folderId}/list?path=${encodeURIComponent(computer.path)}`);
  const folder = computer.overview.folders.find((item) => item.id === computer.folderId);
  const writable = folder?.access === "read_write";
  actions.querySelectorAll('[data-file-action^="new"]').forEach((button) => { button.hidden = !writable; });
  const parts = computer.path ? computer.path.split("/") : [];
  document.querySelector("#computer-breadcrumb").innerHTML =
    `<button type="button" data-crumb="">${escapeHtml(folder?.label || "Folder")}</button>` +
    parts.map((part, index) => ` / <button type="button" data-crumb="${escapeHtml(parts.slice(0, index + 1).join("/"))}">${escapeHtml(part)}</button>`).join("") +
    (query ? ` · results for “${escapeHtml(query)}”` : "");
  const entries = query ? result.matches : result.entries;
  container.innerHTML = entries.length ? `<table class="computer-table"><thead><tr><th>Name</th><th>Size</th><th>Modified</th></tr></thead><tbody>
    ${entries.map((entry) => `<tr><td><button type="button" class="computer-entry" data-entry-path="${escapeHtml(entry.path)}" data-entry-type="${entry.type}">
      <span aria-hidden="true">${entry.type === "folder" ? "▸" : "·"}</span> ${escapeHtml(query ? entry.path : entry.name)}</button></td>
      <td>${formatSize(entry.size)}</td><td>${new Date(entry.modified * 1000).toLocaleString()}</td></tr>`).join("")}</tbody></table>
    ${result.truncated || result.complete === false ? `<p class="muted">Only the first results are shown.</p>` : ""}`
    : `<p class="empty-state">${query ? "No matches." : "This folder is empty."}</p>`;
}

async function openComputerFile(path) {
  const file = await request(`/api/desktop/folders/${computer.folderId}/file?path=${encodeURIComponent(path)}`);
  computer.file = file;
  document.querySelector("#computer-viewer-title").textContent = file.path;
  document.querySelector("#computer-viewer-note").textContent =
    `${formatSize(file.size)}${file.truncated ? " · only the first part is shown, so editing is disabled" : ""}` +
    (file.writable && !file.truncated ? " · you can edit and save; the current version is kept for undo" : " · read only");
  const text = document.querySelector("#computer-viewer-text");
  text.value = file.content;
  text.readOnly = !file.writable || file.truncated;
  document.querySelector("#computer-save").hidden = text.readOnly;
  document.querySelector("#computer-versions").innerHTML = file.versions.length ? file.versions.map((version) => `
    <p class="wf-activity"><small>${when(version.created_at)}</small> ${version.existed ? `${formatSize(version.size)} saved before a change` : "file did not exist yet"}
      by ${escapeHtml(version.actor_type === "agent" ? agentName(version.actor_id) : "you")}
      ${version.existed ? `<button type="button" class="button quiet" data-restore="${version.id}">Restore</button>` : ""}</p>`).join("")
    : `<p class="muted">No earlier versions. Harvey saves one whenever this file is changed.</p>`;
  const viewer = document.querySelector("#computer-viewer");
  viewer.hidden = false;
  viewer.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function computerAction(work, success) {
  try {
    const result = await work();
    computerMessage(success || result?.summary || "Done.");
    await loadComputer();
    return result;
  } catch (error) {
    computerMessage(error.message, true);
    return null;
  }
}

document.querySelectorAll('[data-page-nav="computer"]').forEach((button) => {
  button.addEventListener("click", () => {
    loadComputer().catch((error) => computerMessage(error.message, true));
    if (!workforce.overview) request("/api/agents/overview").then((data) => { workforce.overview = data; }).catch(() => {});
  });
});

document.querySelector("#computer-refresh").addEventListener("click", () => loadComputer().catch((error) => computerMessage(error.message, true)));

document.querySelector("#computer-folder-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  computerAction(() => request("/api/desktop/folders", { method: "POST", body: JSON.stringify({
    path: form.elements.path.value, label: form.elements.label.value, access: form.elements.access.value,
  }) })).then((result) => { if (result) { form.reset(); computer.folderId = result.id; computer.path = ""; } });
});

document.querySelector("#computer-app-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  computerAction(() => request("/api/desktop/apps", { method: "POST", body: JSON.stringify({
    path: form.elements.path.value, label: form.elements.label.value,
  }) })).then((result) => { if (result) form.reset(); });
});

document.querySelector("#computer-web-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  computerAction(() => request("/api/desktop/website", { method: "POST", body: JSON.stringify({ url: form.elements.url.value }) }))
    .then((result) => { if (result) form.reset(); });
});

document.querySelectorAll("[data-browse]").forEach((button) => {
  button.addEventListener("click", async () => {
    const api = bridge();
    const path = button.dataset.browse === "folder" ? await api?.choose_folder?.() : await api?.choose_program?.();
    if (path) button.closest("label").querySelector("input").value = path;
  });
});

document.querySelector("#computer-folders").addEventListener("change", (event) => {
  const access = event.target.closest("[data-folder-access]");
  const enabled = event.target.closest("[data-folder-enabled]");
  if (access) {
    computerAction(() => request(`/api/desktop/folders/${access.dataset.folderAccess}`, { method: "PATCH", body: JSON.stringify({ access: access.value }) }));
  } else if (enabled) {
    computerAction(() => request(`/api/desktop/folders/${enabled.dataset.folderEnabled}`, { method: "PATCH", body: JSON.stringify({ enabled: enabled.checked }) }));
  }
});

document.querySelector("#computer-folders").addEventListener("click", (event) => {
  const remove = event.target.closest("[data-folder-remove]");
  if (remove && window.confirm("Close this folder to Harvey? Your files are not touched.")) {
    computerAction(() => request(`/api/desktop/folders/${remove.dataset.folderRemove}`, { method: "DELETE" }));
  }
});

document.querySelector("#computer-apps").addEventListener("click", (event) => {
  const launch = event.target.closest("[data-app-launch]");
  const remove = event.target.closest("[data-app-remove]");
  if (launch) computerAction(() => request(`/api/desktop/apps/${launch.dataset.appLaunch}/launch`, { method: "POST" }));
  if (remove && window.confirm("Remove this app from Harvey's list?")) {
    computerAction(() => request(`/api/desktop/apps/${remove.dataset.appRemove}`, { method: "DELETE" }));
  }
});

document.querySelector("#computer-apps").addEventListener("change", (event) => {
  const enabled = event.target.closest("[data-app-enabled]");
  if (enabled) computerAction(() => request(`/api/desktop/apps/${enabled.dataset.appEnabled}`, { method: "PATCH", body: JSON.stringify({ enabled: enabled.checked }) }));
});

document.querySelector("#computer-folder-select").addEventListener("change", (event) => {
  computer.folderId = Number(event.target.value) || null;
  computer.path = "";
  loadEntries().catch((error) => computerMessage(error.message, true));
});

let computerFindTimer;
document.querySelector("#computer-find").addEventListener("input", (event) => {
  clearTimeout(computerFindTimer);
  computerFindTimer = setTimeout(() => {
    computer.finding = event.target.value;
    loadEntries().catch((error) => computerMessage(error.message, true));
  }, 350);
});

document.querySelector("#computer-breadcrumb").addEventListener("click", (event) => {
  const crumb = event.target.closest("[data-crumb]");
  if (!crumb) return;
  computer.path = crumb.dataset.crumb;
  computer.finding = "";
  document.querySelector("#computer-find").value = "";
  loadEntries().catch((error) => computerMessage(error.message, true));
});

document.querySelector("#computer-entries").addEventListener("click", (event) => {
  const entry = event.target.closest("[data-entry-path]");
  if (!entry) return;
  if (entry.dataset.entryType === "folder") {
    computer.path = entry.dataset.entryPath;
    computer.finding = "";
    document.querySelector("#computer-find").value = "";
    loadEntries().catch((error) => computerMessage(error.message, true));
  } else {
    openComputerFile(entry.dataset.entryPath).catch((error) => computerMessage(error.message, true));
  }
});

document.querySelector("#computer-file-actions").addEventListener("click", (event) => {
  const button = event.target.closest("[data-file-action]");
  if (!button || !computer.folderId) return;
  const base = computer.path ? `${computer.path}/` : "";
  const id = computer.folderId;
  if (button.dataset.fileAction === "explorer") {
    computerAction(() => request(`/api/desktop/folders/${id}/open`, { method: "POST", body: JSON.stringify({ path: computer.path }) }));
  } else if (button.dataset.fileAction === "new-folder") {
    const name = window.prompt("Name of the new folder");
    if (name) computerAction(() => request(`/api/desktop/folders/${id}/mkdir`, { method: "POST", body: JSON.stringify({ path: base + name }) }));
  } else {
    const name = window.prompt("Name of the new file (e.g. notes.md or list.txt)");
    if (name) {
      computerAction(() => request(`/api/desktop/folders/${id}/file`, { method: "PUT", body: JSON.stringify({ path: base + name, content: "", mode: "create" }) }))
        .then((result) => { if (result) openComputerFile(result.path).catch(() => {}); });
    }
  }
});

document.querySelector("#computer-save").addEventListener("click", () => {
  const file = computer.file;
  if (!file) return;
  computerAction(() => request(`/api/desktop/folders/${computer.folderId}/file`, { method: "PUT", body: JSON.stringify({
    path: file.path, content: document.querySelector("#computer-viewer-text").value, mode: "overwrite",
  }) })).then((result) => { if (result) openComputerFile(file.path).catch(() => {}); });
});

document.querySelector("#computer-open").addEventListener("click", () => {
  if (computer.file) computerAction(() => request(`/api/desktop/folders/${computer.folderId}/open`, { method: "POST", body: JSON.stringify({ path: computer.file.path }) }));
});

document.querySelector("#computer-viewer-close").addEventListener("click", () => {
  computer.file = null;
  document.querySelector("#computer-viewer").hidden = true;
});

document.querySelector("#computer-versions").addEventListener("click", (event) => {
  const restore = event.target.closest("[data-restore]");
  if (!restore || !window.confirm("Restore this version? The current content is saved first, so you can undo this too.")) return;
  const path = computer.file?.path;
  computerAction(() => request(`/api/desktop/versions/${restore.dataset.restore}/restore`, { method: "POST" }))
    .then((result) => { if (result && path) openComputerFile(path).catch(() => {}); });
});
