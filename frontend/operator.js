/* Operator page: whole-computer tasks, approvals, live screen and remote access.
 * Loaded after app.js and agents.js; reuses request(), escapeHtml(), showMessage(), when() and view(). */

pageViews.operator = document.querySelector("#operator-page");

const operator = { data: null, taskId: null, timer: null, screenTimer: null, screenUrl: null, imageWidth: 1280, busy: false };
const opStatus = {
  queued: ["Queued", ""], running: ["Working", "running"], waiting_approval: ["Needs your approval", "warn"],
  waiting_reply: ["Needs your answer", "warn"], done: ["Done", "ok"], failed: ["Failed", "bad"], stopped: ["Stopped", ""],
};

function opMessage(text, isError = false) { showMessage("#operator-message", text, isError); }

async function opImage(path) {
  const response = await fetch(`${apiBaseUrl}${path}`, { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" });
  if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || "The picture could not be loaded.");
  return URL.createObjectURL(await response.blob());
}

function opBadge(status) {
  const [label, tone] = opStatus[status] || [status, ""];
  return `<span class="os-chip ${tone}">${escapeHtml(label.toUpperCase())}</span>`;
}

async function loadOperator() {
  operator.data = await request("/api/operator");
  const { settings, tasks, gemini_ready: geminiReady } = operator.data;
  document.querySelector("#op-enabled").checked = settings.enabled;
  document.querySelector("#op-enabled-label").textContent = settings.enabled ? "Operator is on" : "Operator is off";
  document.querySelector("#op-mode").value = settings.approval_mode;
  document.querySelector("#op-steps").value = settings.max_steps;
  document.querySelector(".op-power").classList.toggle("on", settings.enabled);
  document.querySelector("#op-gemini-note").innerHTML = geminiReady
    ? (settings.approval_mode === "never" ? "<b>Full autonomy:</b> Harvey will not ask before deleting, sending or paying. Use with care." : "Gemini is connected.")
    : "<b>Gemini is not connected.</b> Add its API key on the Voice command page before running tasks.";
  document.querySelector("#op-gemini-note").classList.toggle("warn", !geminiReady || settings.approval_mode === "never");

  view("#op-tasks").html = tasks.length ? tasks.map((task) => `
    <button type="button" class="op-task ${task.id === operator.taskId ? "selected" : ""}" data-op-task="${task.id}">
      <span><strong>${escapeHtml(task.prompt.slice(0, 140))}</strong>
      <small>#${task.id} · ${task.step_count} steps · ${when(task.updated_at)}</small></span>${opBadge(task.status)}</button>`).join("")
    : `<p class="empty-state">No tasks yet. Turn the Operator on and describe what Harvey should do.</p>`;
  if (!operator.taskId && tasks.length) operator.taskId = tasks[0].id;
  if (operator.taskId) await loadOperatorTask();
  renderRemote(operator.data.remote);
}

async function loadOperatorTask() {
  const task = await request(`/api/operator/tasks/${operator.taskId}`);
  const detail = document.querySelector("#op-detail");
  detail.hidden = false;
  document.querySelector("#op-detail-title").innerHTML = `Task #${task.id} ${opBadge(task.status)}`;
  document.querySelector("#op-detail-prompt").textContent = task.prompt;
  document.querySelector("#op-stop").hidden = ["done", "failed", "stopped"].includes(task.status);
  document.querySelector("#op-resume").hidden = !["failed", "stopped"].includes(task.status);
  const waiting = task.steps.find((step) => step.status === "waiting");
  let alert = "";
  if (waiting && waiting.action === "ask_user") {
    alert = `<div class="op-alert ask"><strong>Harvey asks:</strong><p>${escapeHtml(waiting.result)}</p>
      <form id="op-reply-form" class="op-row"><input name="text" maxlength="2000" required placeholder="Your answer"><button class="button primary" type="submit">Reply</button></form></div>`;
  } else if (waiting) {
    alert = `<div class="op-alert"><strong>Approve this step?</strong>
      <p>${escapeHtml(waiting.thought || "")}</p>
      <p class="op-action"><code>${escapeHtml(waiting.action)}</code> ${escapeHtml(JSON.stringify(waiting.args))}</p>
      <p class="op-risk">${escapeHtml(waiting.risk_reason || "")}</p>
      <div class="op-row"><button type="button" class="button primary" data-op-decide="${waiting.id}" data-approve="1">Approve</button>
      <button type="button" class="button quiet" data-op-decide="${waiting.id}" data-approve="0">Reject</button></div></div>`;
  } else if (task.result && ["done", "failed", "stopped"].includes(task.status)) {
    alert = `<div class="op-alert ${task.status === "done" ? "ok" : ""}"><strong>${task.status === "done" ? "Result" : "Ended"}</strong><p>${escapeHtml(task.result)}</p></div>`;
  }
  view("#op-detail-alert").html = alert;
  view("#op-steps-list").html = task.steps.length ? task.steps.slice().reverse().map((step) => `
    <li class="op-step ${escapeHtml(step.status)} ${step.actor}">
      ${step.has_image ? `<button type="button" class="op-thumb" data-op-image="${step.id}" aria-label="Show screen for step ${step.id}"><span>▣</span></button>` : `<span class="op-thumb empty"></span>`}
      <div><strong>${escapeHtml(step.actor === "owner" ? "You" : "Harvey")} · ${escapeHtml(step.action.replaceAll("_", " "))}</strong>
        ${step.thought ? `<small class="op-thought">${escapeHtml(step.thought)}</small>` : ""}
        <small class="op-args">${escapeHtml(JSON.stringify(step.args).slice(0, 240))}</small>
        ${step.result ? `<pre>${escapeHtml(step.result.slice(0, 1200))}</pre>` : ""}
        ${step.risk_reason ? `<small class="op-risk">${escapeHtml(step.risk_reason)}</small>` : ""}</div>
      <span class="op-step-status">${escapeHtml(step.status === "note" ? "running" : step.status)}<br><small>${when(step.created_at)}</small></span>
    </li>`).join("") : `<li class="empty">Harvey is looking at the screen…</li>`;
}

function renderRemote(remote) {
  const chip = document.querySelector("#op-remote-chip");
  chip.textContent = remote.running ? `ON · ${remote.mode === "quick" ? "QUICK LINK" : "OWN DOMAIN"}` : "OFF";
  chip.className = `os-chip ${remote.running ? "ok" : ""}`;
  let body;
  if (!remote.installed) {
    body = `<p class="op-note">${remote.installing ? escapeHtml(remote.install_message) : "Cloudflare's connector (cloudflared) is not installed."}</p>
      <button type="button" class="button primary" data-remote="install" ${remote.installing ? "disabled" : ""}>${remote.installing ? "Installing…" : "Install cloudflared"}</button>
      <small class="muted">Installs Cloudflare's official app with winget and accepts its license terms.</small>`;
  } else if (remote.running) {
    body = remote.url
      ? `<p class="op-url"><a href="${escapeHtml(remote.url)}/dashboard/" target="_blank" rel="noopener">${escapeHtml(remote.url)}/dashboard/</a>
         <button type="button" class="button quiet" data-remote="copy">Copy</button></p>
         ${remote.mode === "quick" ? `<small class="muted">Quick links change every time remote access starts. Anyone with the link sees the Harvey sign-in page.</small>` : ""}`
      : `<p class="op-note">Connecting to Cloudflare…</p>`;
    body += `<div class="op-row"><button type="button" class="button quiet" data-remote="stop">Turn off remote access</button></div>`;
  } else {
    body = `<div class="op-row">
      <button type="button" class="button primary" data-remote="quick">Start quick link</button>
      <button type="button" class="button quiet" data-remote="named" ${remote.has_token ? "" : "disabled"} title="${remote.has_token ? "" : "Save a tunnel token below first"}">Start on my domain${remote.hostname ? ` (${escapeHtml(remote.hostname)})` : ""}</button></div>
      ${remote.port && remote.port !== 8770 ? `<small class="op-risk">Harvey is on port ${remote.port}, not 8770: a named tunnel expects 8770. Restart the desktop app if 8770 was busy.</small>` : ""}`;
  }
  if (remote.log?.length && !remote.url) body += `<pre class="op-log">${escapeHtml(remote.log.slice(-4).join("\n"))}</pre>`;
  view("#op-remote-body").html = body;
}

async function refreshScreen() {
  if (pageViews.operator.hidden || document.hidden || !document.querySelector("#op-live").checked) return;
  const box = document.querySelector("#op-screen");
  try {
    const url = await opImage(`/api/operator/screen?width=${Math.min(1600, Math.max(640, Math.round(box.clientWidth * (window.devicePixelRatio || 1))))}`);
    let image = box.querySelector("img");
    if (!image) {
      box.innerHTML = "";
      image = document.createElement("img");
      image.alt = "Live view of this PC's screen";
      image.draggable = false;
      box.append(image);
    }
    image.onload = () => { operator.imageWidth = image.naturalWidth; if (operator.screenUrl && operator.screenUrl !== url) URL.revokeObjectURL(operator.screenUrl); operator.screenUrl = url; };
    image.src = url;
  } catch (error) {
    box.innerHTML = `<p class="empty-state">${escapeHtml(error.message)}</p>`;
  }
}

function startOperatorTimers() {
  clearInterval(operator.timer);
  clearInterval(operator.screenTimer);
  operator.timer = setInterval(() => {
    if (pageViews.operator.hidden || document.hidden) return;
    loadOperator().catch(() => {});
  }, 2500);
  operator.screenTimer = setInterval(refreshScreen, 1200);
}

async function opAction(work, success) {
  try {
    const result = await work();
    if (success) opMessage(success);
    await loadOperator();
    return result;
  } catch (error) {
    opMessage(error.message, true);
    return null;
  }
}

document.querySelectorAll('[data-page-nav="operator"]').forEach((button) => button.addEventListener("click", () => {
  loadOperator().then(startOperatorTimers).catch((error) => opMessage(error.message, true));
}));

document.querySelector("#op-enabled").addEventListener("change", (event) => {
  const on = event.target.checked;
  if (on && !window.confirm("Turn on the Operator? Harvey will be able to see the screen and control this PC (mouse, keyboard, files, apps, commands) for the tasks you give it.")) {
    event.target.checked = false;
    return;
  }
  opAction(() => request("/api/operator/settings", { method: "PATCH", body: JSON.stringify({ enabled: on }) }),
    on ? "Operator is on." : "Operator is off. Running tasks were stopped.");
});
document.querySelector("#op-mode").addEventListener("change", (event) => {
  if (event.target.value === "never" && !window.confirm("Full autonomy: Harvey will delete, send, pay and run commands without asking. Continue?")) {
    event.target.value = operator.data.settings.approval_mode;
    return;
  }
  opAction(() => request("/api/operator/settings", { method: "PATCH", body: JSON.stringify({ approval_mode: event.target.value }) }), "Saved.");
});
document.querySelector("#op-steps").addEventListener("change", (event) => {
  opAction(() => request("/api/operator/settings", { method: "PATCH", body: JSON.stringify({ max_steps: Number(event.target.value) }) }), "Saved.");
});

document.querySelector("#op-task-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const prompt = document.querySelector("#op-prompt");
  opAction(async () => {
    const task = await request("/api/operator/tasks", { method: "POST", body: JSON.stringify({ prompt: prompt.value }) });
    operator.taskId = task.id;
    prompt.value = "";
    document.querySelector("#op-live").checked = true;
    return task;
  }, "Harvey started the task.");
});

document.querySelector("#op-tasks").addEventListener("click", (event) => {
  const item = event.target.closest("[data-op-task]");
  if (!item) return;
  operator.taskId = Number(item.dataset.opTask);
  loadOperator().catch((error) => opMessage(error.message, true));
});

document.querySelector("#op-resume").addEventListener("click", () => {
  if (operator.taskId) opAction(() => request(`/api/operator/tasks/${operator.taskId}/resume`, { method: "POST" }), "Harvey continues from where it stopped.");
});
document.querySelector("#op-open-browser").addEventListener("click", () => {
  opAction(() => request("/api/operator/browser/open", { method: "POST" }),
    "Harvey's Chrome is open. Sign in or sign up there yourself; Harvey will reuse those logins in later tasks.");
});

document.querySelector("#op-stop").addEventListener("click", () => {
  if (operator.taskId) opAction(() => request(`/api/operator/tasks/${operator.taskId}/stop`, { method: "POST" }), "Task stopped.");
});

document.querySelector("#op-detail").addEventListener("click", async (event) => {
  const decide = event.target.closest("[data-op-decide]");
  const picture = event.target.closest("[data-op-image]");
  if (decide) {
    const approve = decide.dataset.approve === "1";
    opAction(() => request(`/api/operator/steps/${decide.dataset.opDecide}/decision`, { method: "POST", body: JSON.stringify({ approve }) }),
      approve ? "Approved. Harvey continues." : "Rejected. Harvey will try another way or stop.");
  }
  if (picture) {
    try {
      const url = await opImage(`/api/operator/steps/${picture.dataset.opImage}/image`);
      const overlay = document.createElement("div");
      overlay.className = "op-lightbox";
      overlay.innerHTML = `<img src="${url}" alt="Screen at this step"><button type="button" class="button quiet">Close</button>`;
      overlay.addEventListener("click", () => { overlay.remove(); URL.revokeObjectURL(url); });
      document.body.append(overlay);
    } catch (error) { opMessage(error.message, true); }
  }
});
document.querySelector("#op-detail").addEventListener("submit", (event) => {
  if (event.target.id !== "op-reply-form") return;
  event.preventDefault();
  opAction(() => request(`/api/operator/tasks/${operator.taskId}/reply`, { method: "POST", body: JSON.stringify({ text: event.target.elements.text.value }) }), "Sent to Harvey.");
});

// ---- the owner's own remote control on the live screen
function opPoint(event) {
  const image = document.querySelector("#op-screen img");
  const box = image.getBoundingClientRect();
  return { x: Math.round((event.clientX - box.left) * image.naturalWidth / box.width), y: Math.round((event.clientY - box.top) * image.naturalHeight / box.height) };
}
function opInput(kind, data) {
  if (!document.querySelector("#op-control").checked) return Promise.resolve();
  return request("/api/operator/input", { method: "POST", body: JSON.stringify({ kind, data, image_width: operator.imageWidth }) })
    .then(() => setTimeout(refreshScreen, 250)).catch((error) => opMessage(error.message, true));
}
const screenBox = document.querySelector("#op-screen");
let opClickTimer;
screenBox.addEventListener("click", (event) => {
  if (!event.target.matches("img")) return;
  const point = opPoint(event);
  clearTimeout(opClickTimer);
  opClickTimer = setTimeout(() => opInput("click", point), 220);
});
screenBox.addEventListener("dblclick", (event) => {
  if (!event.target.matches("img")) return;
  clearTimeout(opClickTimer);
  opInput("click", { ...opPoint(event), double: true });
});
screenBox.addEventListener("contextmenu", (event) => {
  if (!event.target.matches("img") || !document.querySelector("#op-control").checked) return;
  event.preventDefault();
  opInput("click", { ...opPoint(event), button: "right" });
});
screenBox.addEventListener("wheel", (event) => {
  if (!event.target.matches("img") || !document.querySelector("#op-control").checked) return;
  event.preventDefault();
  opInput("scroll", { ...opPoint(event), amount: event.deltaY > 0 ? 3 : -3 });
}, { passive: false });
document.querySelector("#op-control").addEventListener("change", (event) => {
  document.querySelector("#op-keys").hidden = !event.target.checked;
  screenBox.classList.toggle("controlling", event.target.checked);
  if (event.target.checked) document.querySelector("#op-live").checked = true;
});
document.querySelector("#op-live").addEventListener("change", refreshScreen);
document.querySelector("#op-type-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const input = document.querySelector("#op-type");
  if (input.value) opInput("type", { text: input.value }).then(() => { input.value = ""; });
});
document.querySelector("#op-keys").addEventListener("click", (event) => {
  const key = event.target.closest("[data-key]");
  if (key) opInput("key", { keys: key.dataset.key });
});

// ---- remote access
document.querySelector("#op-remote-body").addEventListener("click", (event) => {
  const button = event.target.closest("[data-remote]");
  if (!button) return;
  const kind = button.dataset.remote;
  if (kind === "copy") {
    navigator.clipboard?.writeText(`${operator.data.remote.url}/dashboard/`).then(() => opMessage("Link copied."));
  } else if (kind === "install") {
    opAction(() => request("/api/operator/remote/install", { method: "POST" }), "Installing cloudflared…");
  } else if (kind === "stop") {
    opAction(() => request("/api/operator/remote/stop", { method: "POST" }), "Remote access is off.");
  } else if (window.confirm("Turn on remote access? Harvey's sign-in page becomes reachable from the internet at this address. Make sure your Harvey password is strong.")) {
    opAction(() => request("/api/operator/remote/start", { method: "POST", body: JSON.stringify({ mode: kind }) }), "Starting remote access…");
  }
});
document.querySelector("#op-named-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  opAction(() => request("/api/operator/remote/named", { method: "PUT", body: JSON.stringify({ token: form.elements.token.value, hostname: form.elements.hostname.value }) }),
    "Saved. The token is in Windows Credential Manager.").then(() => { form.elements.token.value = ""; });
});
document.querySelector("#op-named-forget").addEventListener("click", () => {
  if (window.confirm("Remove the saved tunnel token from this PC?")) opAction(() => request("/api/operator/remote/named", { method: "DELETE" }), "Token removed.");
});
