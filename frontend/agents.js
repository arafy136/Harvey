/* Harvey AI workforce: agents, goals, tasks, approvals and activity.
 * Loaded after app.js and reuses its request(), escapeHtml(), setMessage(),
 * pageViews and currentUser. Every value shown here may come from an AI model
 * or a job post, so all text is escaped before it reaches the page. */

pageViews.agents = document.querySelector("#agents-page");
pageViews.work = document.querySelector("#work-page");

const workforce = {
  overview: null,
  tasks: [],
  selectedTaskId: null,
  editingAgentId: null,
  timer: null,
};

const STATUS_LABELS = {
  idle: "Idle", running: "Working", paused: "Paused", error: "Error",
  backlog: "Backlog", todo: "To do", in_progress: "In progress", blocked: "Blocked",
  in_review: "Needs review", done: "Done", cancelled: "Cancelled",
  active: "Active", achieved: "Achieved",
  succeeded: "Succeeded", waiting_approval: "Waiting approval", failed: "Failed",
  low: "Low", normal: "Normal", high: "High", urgent: "Urgent",
  timer: "Schedule", assignment: "New work", on_demand: "Wake now", comment: "Your comment", approval: "Your approval",
};
const BOARD_COLUMNS = ["todo", "in_progress", "blocked", "in_review", "done"];

const isAdmin = () => currentUser?.role === "admin";
const label = (value) => STATUS_LABELS[value] || String(value || "").replaceAll("_", " ");
const badge = (value) => `<span class="wf-badge wf-${escapeHtml(value)}">${escapeHtml(label(value))}</span>`;

function when(timestamp) {
  if (!timestamp) return "—";
  const date = new Date(`${String(timestamp).replace(" ", "T")}Z`);
  if (Number.isNaN(date.getTime())) return escapeHtml(timestamp);
  const seconds = Math.round((date.getTime() - Date.now()) / 1000);
  const abs = Math.abs(seconds);
  const unit = abs < 60 ? [seconds, "second"] : abs < 3600 ? [Math.round(seconds / 60), "minute"]
    : abs < 86400 ? [Math.round(seconds / 3600), "hour"] : [Math.round(seconds / 86400), "day"];
  return new Intl.RelativeTimeFormat(undefined, { numeric: "auto" }).format(unit[0], unit[1]);
}

function agentName(id) {
  const agent = workforce.overview?.agents.find((item) => item.id === id);
  return agent ? agent.name : "Unassigned";
}

function creator(value) {
  const text = String(value || "");
  if (text.startsWith("agent:")) return agentName(Number(text.slice(6)));
  if (text.startsWith("user")) return "you";
  return "Harvey";
}

function showMessage(selector, message, isError = false) {
  setMessage(document.querySelector(selector), message, isError);
  if (message && !isError) setTimeout(() => setMessage(document.querySelector(selector), ""), 4000);
}

function options(items, selected, empty) {
  const head = empty === undefined ? "" : `<option value="">${escapeHtml(empty)}</option>`;
  return head + items.map(([value, text]) =>
    `<option value="${escapeHtml(value)}"${String(value) === String(selected ?? "") ? " selected" : ""}>${escapeHtml(text)}</option>`).join("");
}

// Polling refreshes every few seconds; only touch the DOM when content changed
// so buttons are not replaced under the pointer.
function view(selector) {
  const element = document.querySelector(selector);
  return {
    set html(markup) {
      if (element.dataset.rendered === markup) return;
      element.innerHTML = markup;
      element.dataset.rendered = markup;
    },
  };
}

function userIsEditing(container) {
  const active = document.activeElement;
  return Boolean(container && active && container.contains(active) && ["INPUT", "TEXTAREA", "SELECT"].includes(active.tagName));
}

// ------------------------------------------------------------------ loading

async function loadWorkforce() {
  workforce.overview = await request("/api/agents/overview");
  renderRuntime();
  renderApprovals();
  renderOrg();
  renderRuns();
  fillSelects();
  if (!pageViews.work.hidden) await loadWork();
}

async function loadWork() {
  if (!workforce.overview) workforce.overview = await request("/api/agents/overview");
  fillSelects();
  workforce.tasks = await request("/api/agents/tasks/list");
  renderGoals();
  renderBoard();
  renderActivity();
  if (workforce.selectedTaskId && !userIsEditing(document.querySelector("#task-detail"))) {
    await openTask(workforce.selectedTaskId, false);
  }
}

function startPolling() {
  clearInterval(workforce.timer);
  workforce.timer = setInterval(() => {
    const visible = !pageViews.agents.hidden || !pageViews.work.hidden;
    if (!visible) { clearInterval(workforce.timer); return; }
    if (document.visibilityState !== "visible") return;
    loadWorkforce().catch(() => {});
  }, 5000);
}

document.querySelectorAll('[data-page-nav="agents"], [data-page-nav="work"]').forEach((button) => {
  button.addEventListener("click", () => {
    applyAdminVisibility();
    const target = button.dataset.pageNav === "agents" ? "#agents-message" : "#work-message";
    loadWorkforce().catch((error) => showMessage(target, error.message, true));
    startPolling();
  });
});

function applyAdminVisibility() {
  document.querySelectorAll("#agents-page [data-admin-only], #work-page [data-admin-only]").forEach((element) => {
    element.hidden = !isAdmin();
  });
}

// ------------------------------------------------------------------ runtime + approvals

function renderRuntime() {
  const { runtime, agents, approvals } = workforce.overview;
  const brains = runtime.brains || {};
  const working = agents.filter((agent) => agent.status === "running").length;
  const brainCard = (key, title) => {
    const brain = brains[key] || {};
    return `<div class="wf-stat"><span class="wf-dot ${brain.available ? "on" : "off"}"></span>
      <div><strong>${escapeHtml(title)}</strong><small>${escapeHtml(brain.available ? (brain.model || "Ready") : (brain.note || "Unavailable"))}</small></div></div>`;
  };
  view("#agents-runtime").html = `
    <div class="wf-stat"><span class="wf-dot ${runtime.scheduler_running ? "on" : "off"}"></span>
      <div><strong>Scheduler ${runtime.scheduler_running ? "running" : "stopped"}</strong>
      <small>${runtime.last_error ? escapeHtml(runtime.last_error) : `Last check ${when(runtime.last_tick_at)}`}</small></div></div>
    <div class="wf-stat"><div><strong>${agents.length} agents</strong><small>${working} working now · ${approvals.length} awaiting approval</small></div></div>
    ${brainCard("rules", "Built-in rules")}${brainCard("local", "Local AI")}${brainCard("gemini", "Gemini")}`;
}

function renderApprovals() {
  const { approvals } = workforce.overview;
  const panel = document.querySelector("#agents-approvals-panel");
  panel.hidden = approvals.length === 0;
  view("#agents-approvals").html = approvals.map((item) => `
    <article class="wf-approval">
      <div><strong>${escapeHtml(item.agent_name)}</strong> wants to <strong>${escapeHtml(item.tool_label)}</strong>
        ${item.task_title ? `for “${escapeHtml(item.task_title)}”` : ""}
        <pre>${escapeHtml(JSON.stringify(item.tool_input, null, 1))}</pre>
        ${item.reason ? `<p class="muted">${escapeHtml(item.reason)}</p>` : ""}</div>
      ${isAdmin() ? `<div class="wf-actions">
        <button type="button" class="button primary" data-approval="${item.id}" data-decision="approved">Approve</button>
        <button type="button" class="button quiet" data-approval="${item.id}" data-decision="rejected">Reject</button></div>` : ""}
    </article>`).join("");
}

document.querySelector("#agents-approvals").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-approval]");
  if (!button) return;
  button.disabled = true;
  try {
    await request(`/api/agents/approvals/${button.dataset.approval}`, {
      method: "POST", body: JSON.stringify({ decision: button.dataset.decision, note: "" }),
    });
    showMessage("#agents-message", button.dataset.decision === "approved" ? "Approved. The agent will continue shortly." : "Rejected.");
    await loadWorkforce();
  } catch (error) {
    showMessage("#agents-message", error.message, true);
    button.disabled = false;
  }
});

// ------------------------------------------------------------------ org chart

function agentCard(agent) {
  const counts = agent.task_counts || {};
  const brain = { rules: "Built-in rules", local: "Local AI", gemini: "Gemini" }[agent.brain] || agent.brain;
  const paused = agent.status === "paused";
  return `<article class="wf-agent ${escapeHtml(agent.status)}">
    <header><span class="wf-avatar" aria-hidden="true">${escapeHtml(agent.name.slice(0, 1).toUpperCase())}</span>
      <div><strong>${escapeHtml(agent.name)}</strong><small>${escapeHtml(agent.title)}</small></div>${badge(agent.status)}</header>
    <p class="wf-agent-meta">${escapeHtml(brain)} · ${agent.heartbeat_enabled ? `every ${agent.heartbeat_minutes} min` : "schedule off"}
      · ${agent.runs_this_month}/${agent.monthly_run_limit} runs this month</p>
    <p class="wf-agent-meta">${counts.todo || 0} to do · ${counts.in_progress || 0} in progress · ${counts.blocked || 0} blocked · ${counts.in_review || 0} to review</p>
    ${agent.pause_reason && paused ? `<p class="wf-warning">${escapeHtml(agent.pause_reason)}</p>` : ""}
    ${isAdmin() ? `<div class="wf-actions">
      <button type="button" class="button quiet" data-agent-edit="${agent.id}">Edit</button>
      <button type="button" class="button quiet" data-agent-wake="${agent.id}" ${paused || agent.status === "running" ? "disabled" : ""}>Wake now</button>
      <button type="button" class="button quiet" data-agent-pause="${agent.id}" data-paused="${paused}">${paused ? "Resume" : "Pause"}</button>
    </div>` : ""}
  </article>`;
}

function renderOrg() {
  const { agents } = workforce.overview;
  const ids = new Set(agents.map((agent) => agent.id));
  const children = (id) => agents.filter((agent) => (ids.has(agent.reports_to_agent_id) ? agent.reports_to_agent_id : null) === id);
  const branch = (agent) => {
    const reports = children(agent.id);
    return `<li>${agentCard(agent)}${reports.length ? `<ul>${reports.map(branch).join("")}</ul>` : ""}</li>`;
  };
  const roots = children(null);
  view("#agents-org").html = roots.length
    ? `<ul class="wf-tree">${roots.map(branch).join("")}</ul>`
    : `<p class="empty-state">No agents yet. Hire one to get started.</p>`;
}

document.querySelector("#agents-org").addEventListener("click", async (event) => {
  const edit = event.target.closest("[data-agent-edit]");
  if (edit) { openAgentEditor(Number(edit.dataset.agentEdit)); return; }
  const wake = event.target.closest("[data-agent-wake]");
  const pause = event.target.closest("[data-agent-pause]");
  const button = wake || pause;
  if (!button) return;
  button.disabled = true;
  try {
    if (wake) {
      await request(`/api/agents/${wake.dataset.agentWake}/wake`, { method: "POST" });
      showMessage("#agents-message", "Woken. The agent will start within a few seconds if it has work.");
    } else {
      const resume = pause.dataset.paused === "true";
      await request(`/api/agents/${pause.dataset.agentPause}/${resume ? "resume" : "pause"}`, { method: "POST" });
    }
    await loadWorkforce();
  } catch (error) {
    showMessage("#agents-message", error.message, true);
    button.disabled = false;
  }
});

document.querySelector("#agents-refresh").addEventListener("click", () => {
  loadWorkforce().catch((error) => showMessage("#agents-message", error.message, true));
});

// ------------------------------------------------------------------ agent editor

const agentForm = document.querySelector("#agent-form");

function openAgentEditor(agentId = null) {
  const { agents, catalog } = workforce.overview;
  const agent = agents.find((item) => item.id === agentId) || {
    name: "", title: "", role_key: "custom", reports_to_agent_id: agents.find((item) => item.role_key === "chief")?.id ?? null,
    brain: "local", instructions: "", heartbeat_minutes: 60, monthly_run_limit: 300, max_steps_per_run: 4,
    heartbeat_enabled: true, wake_on_assignment: true, skills: ["found_leads"], approval_tools: [],
  };
  workforce.editingAgentId = agentId;
  document.querySelector("#agent-editor-eyebrow").textContent = agentId ? "EDIT AGENT" : "HIRE AN AGENT";
  document.querySelector("#agent-editor-title").textContent = agentId ? `${agent.name} · ${agent.title}` : "New agent";
  agentForm.elements.name.value = agent.name;
  agentForm.elements.title.value = agent.title;
  agentForm.elements.role_key.innerHTML = options(Object.entries(catalog.roles).map(([key, text]) =>
    [key, `${key[0].toUpperCase()}${key.slice(1)} — ${text}`]), agent.role_key);
  agentForm.elements.reports_to_agent_id.innerHTML = options(
    agents.filter((item) => item.id !== agentId).map((item) => [item.id, `${item.name} (${item.title})`]),
    agent.reports_to_agent_id, "Nobody (top of the chart)");
  agentForm.elements.brain.innerHTML = options(Object.entries(catalog.brains), agent.brain);
  agentForm.elements.instructions.value = agent.instructions || "";
  agentForm.elements.heartbeat_minutes.value = agent.heartbeat_minutes;
  agentForm.elements.monthly_run_limit.value = agent.monthly_run_limit;
  agentForm.elements.max_steps_per_run.value = agent.max_steps_per_run;
  agentForm.elements.heartbeat_enabled.checked = agent.heartbeat_enabled;
  agentForm.elements.wake_on_assignment.checked = agent.wake_on_assignment;
  const skillRow = ([key, skill]) => `
    <div class="wf-skill">
      <label class="checkbox-label"><input type="checkbox" name="skill" value="${escapeHtml(key)}" data-kind="${escapeHtml(skill.kind)}" ${agent.skills.includes(key) ? "checked" : ""}>
        <span><strong>${escapeHtml(skill.label)}</strong><small>${escapeHtml(skill.description)}</small></span></label>
      ${skill.kind === "internal" ? "<span></span>" : `<label class="checkbox-label wf-ask"><input type="checkbox" name="approval" value="${escapeHtml(key)}" ${agent.approval_tools.includes(key) ? "checked" : ""}> Ask me first</label>`}
    </div>`;
  const groups = [["Sales & leads", (skill) => skill.group !== "computer"], ["Computer (folders and apps on the Computer page)", (skill) => skill.group === "computer"]];
  document.querySelector("#agent-skill-list").innerHTML = groups.map(([title, test]) =>
    `<h5 class="wf-skill-group">${escapeHtml(title)}</h5>` + Object.entries(catalog.skills).filter(([, skill]) => test(skill)).map(skillRow).join("")).join("");
  document.querySelector("#agent-archive").hidden = !agentId;
  setMessage(document.querySelector("#agent-form-message"), "");
  const editor = document.querySelector("#agent-editor");
  editor.hidden = false;
  editor.scrollIntoView({ behavior: "smooth", block: "start" });
}

document.querySelector("#agent-hire-button").addEventListener("click", () => openAgentEditor(null));

// Ticking a skill that acts on the computer also asks for approval by default; the owner can untick it.
document.querySelector("#agent-skill-list").addEventListener("change", (event) => {
  const input = event.target;
  if (input.name !== "skill" || !input.checked) return;
  const skill = workforce.overview.catalog.skills[input.value];
  if (skill?.group === "computer" && skill.kind === "write") {
    const ask = input.closest(".wf-skill").querySelector('input[name="approval"]');
    if (ask) ask.checked = true;
  }
});
document.querySelector("#agent-editor-close").addEventListener("click", () => {
  document.querySelector("#agent-editor").hidden = true;
});

agentForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = agentForm.elements;
  const checked = (name) => [...agentForm.querySelectorAll(`input[name="${name}"]:checked`)].map((input) => input.value);
  const payload = {
    name: form.name.value, title: form.title.value, role_key: form.role_key.value,
    reports_to_agent_id: form.reports_to_agent_id.value ? Number(form.reports_to_agent_id.value) : null,
    brain: form.brain.value, instructions: form.instructions.value,
    heartbeat_minutes: Number(form.heartbeat_minutes.value), monthly_run_limit: Number(form.monthly_run_limit.value),
    max_steps_per_run: Number(form.max_steps_per_run.value),
    heartbeat_enabled: form.heartbeat_enabled.checked, wake_on_assignment: form.wake_on_assignment.checked,
    skills: checked("skill"), approval_tools: checked("approval"),
  };
  const id = workforce.editingAgentId;
  try {
    const saved = await request(id ? `/api/agents/${id}` : "/api/agents", {
      method: id ? "PATCH" : "POST", body: JSON.stringify(payload),
    });
    document.querySelector("#agent-editor").hidden = true;
    showMessage("#agents-message", id ? `Saved ${saved.name}.` : `${saved.name} has joined the team.`);
    await loadWorkforce();
  } catch (error) {
    setMessage(document.querySelector("#agent-form-message"), error.message, true);
  }
});

document.querySelector("#agent-archive").addEventListener("click", async () => {
  const id = workforce.editingAgentId;
  if (!id || !window.confirm(`Archive ${agentName(id)}? Its history is kept and its open tasks move to its manager.`)) return;
  try {
    await request(`/api/agents/${id}`, { method: "DELETE" });
    document.querySelector("#agent-editor").hidden = true;
    showMessage("#agents-message", "Agent archived.");
    await loadWorkforce();
  } catch (error) {
    setMessage(document.querySelector("#agent-form-message"), error.message, true);
  }
});

// ------------------------------------------------------------------ runs

function stepsHtml(steps) {
  if (!steps?.length) return `<p class="muted">No steps recorded.</p>`;
  return `<ol class="wf-steps">${steps.map((step) => {
    if (step.type === "tool") {
      return `<li class="${step.ok ? "ok" : "bad"}"><strong>${escapeHtml(step.tool)}</strong>
        ${step.ok ? escapeHtml(step.summary || "done") : `failed: ${escapeHtml(step.error)}`}
        ${step.reason ? `<small>Why: ${escapeHtml(step.reason)}</small>` : ""}</li>`;
    }
    if (step.type === "delegate") return `<li class="ok">Delegated task #${step.task_id} “${escapeHtml(step.title)}” to ${escapeHtml(step.assignee)}</li>`;
    if (step.type === "approval") return `<li>Asked for approval to use <strong>${escapeHtml(step.tool)}</strong> (request #${step.approval_id})</li>`;
    return `<li>${escapeHtml(step.text)}</li>`;
  }).join("")}</ol>`;
}

function runHtml(run) {
  return `<details class="wf-run">
    <summary>${badge(run.status)} <strong>${escapeHtml(run.agent_name || agentName(run.agent_id))}</strong>
      <span class="muted">${escapeHtml(run.task_title || (run.goal_id ? "Planning a goal" : ""))} · ${escapeHtml(label(run.trigger))} · ${when(run.started_at)}</span>
      <span class="wf-run-summary">${escapeHtml(run.summary || run.error || "Working…")}</span></summary>
    ${run.error ? `<p class="wf-warning">${escapeHtml(run.error)}</p>` : ""}${stepsHtml(run.steps)}
  </details>`;
}

function renderRuns() {
  const { runs } = workforce.overview;
  const container = document.querySelector("#agents-runs");
  const open = new Set([...container.querySelectorAll("details[open]")].map((item) => item.dataset.run));
  container.innerHTML = runs.length ? runs.map((run) => runHtml(run).replace("<details", `<details data-run="${run.id}"${open.has(String(run.id)) ? " open" : ""}`)).join("")
    : `<p class="empty-state">No runs yet. Agents run when they have work.</p>`;
}

// ------------------------------------------------------------------ goals, board, tasks

function fillSelects() {
  const { agents, goals } = workforce.overview;
  const agentOptions = agents.map((agent) => [agent.id, `${agent.name} (${agent.title})`]);
  const goalOptions = goals.filter((goal) => goal.status === "active").map((goal) => [goal.id, goal.title]);
  const keep = (select, html) => {
    if (document.activeElement === select) return;
    const value = select.value;
    select.innerHTML = html;
    if ([...select.options].some((option) => option.value === value)) select.value = value;
  };
  const goalForm = document.querySelector("#goal-form").elements;
  const taskForm = document.querySelector("#task-form").elements;
  keep(goalForm.owner_agent_id, options(agentOptions, agents.find((agent) => agent.role_key === "chief")?.id));
  keep(taskForm.assignee_agent_id, options(agentOptions, "", "Choose an agent"));
  keep(taskForm.goal_id, options(goalOptions, "", "No goal"));
  keep(document.querySelector("#board-goal-filter"), options(goals.map((goal) => [goal.id, goal.title]), "", "All goals"));
  keep(document.querySelector("#board-agent-filter"), options(agentOptions, "", "All agents"));
}

function renderGoals() {
  const { goals } = workforce.overview;
  view("#goals-list").html = goals.length ? goals.map((goal) => {
    const counts = goal.task_counts || {};
    const total = Object.values(counts).reduce((sum, value) => sum + value, 0);
    const finished = (counts.done || 0) + (counts.cancelled || 0) + (counts.in_review || 0);
    const percent = total ? Math.round((finished / total) * 100) : 0;
    return `<article class="wf-goal">
      <div class="wf-goal-head"><div><strong>${escapeHtml(goal.title)}</strong>
        <small>Owner: ${escapeHtml(agentName(goal.owner_agent_id))} · ${goal.planned_at ? `planned ${when(goal.planned_at)}` : "waiting to be planned"} · created ${when(goal.created_at)}</small></div>
        ${badge(goal.status)}</div>
      ${goal.description ? `<p class="muted">${escapeHtml(goal.description)}</p>` : ""}
      <div class="wf-progress" role="progressbar" aria-valuenow="${percent}" aria-valuemin="0" aria-valuemax="100"><span style="width:${percent}%"></span></div>
      <small class="muted">${finished}/${total} tasks finished${counts.blocked ? ` · ${counts.blocked} blocked` : ""}</small>
      ${isAdmin() ? `<div class="wf-actions">
        ${goal.status === "active" ? `<button type="button" class="button quiet" data-goal="${goal.id}" data-goal-status="paused">Pause</button>` : ""}
        ${["paused", "achieved"].includes(goal.status) ? `<button type="button" class="button quiet" data-goal="${goal.id}" data-goal-status="active">Reactivate</button>` : ""}
        ${goal.status !== "cancelled" ? `<button type="button" class="button quiet" data-goal="${goal.id}" data-goal-replan="true">Plan again</button>
        <button type="button" class="button quiet" data-goal="${goal.id}" data-goal-status="cancelled">Cancel</button>` : ""}
        <button type="button" class="button quiet" data-goal-filter="${goal.id}">Show tasks</button>
      </div>` : ""}
    </article>`;
  }).join("") : `<p class="empty-state">No goals yet. Start one above.</p>`;
}

document.querySelector("#goals-list").addEventListener("click", async (event) => {
  const filter = event.target.closest("[data-goal-filter]");
  if (filter) {
    document.querySelector("#board-goal-filter").value = filter.dataset.goalFilter;
    renderBoard();
    document.querySelector("#task-board").scrollIntoView({ behavior: "smooth" });
    return;
  }
  const button = event.target.closest("[data-goal]");
  if (!button) return;
  if (button.dataset.goalStatus === "cancelled" && !window.confirm("Cancel this goal and its open tasks?")) return;
  const payload = button.dataset.goalReplan ? { replan: true, status: "active" } : { status: button.dataset.goalStatus };
  try {
    await request(`/api/agents/goals/${button.dataset.goal}`, { method: "PATCH", body: JSON.stringify(payload) });
    await loadWorkforce();
  } catch (error) {
    showMessage("#work-message", error.message, true);
  }
});

function renderBoard() {
  const goalFilter = document.querySelector("#board-goal-filter").value;
  const agentFilter = document.querySelector("#board-agent-filter").value;
  const tasks = workforce.tasks.filter((task) =>
    (!goalFilter || String(task.goal_id) === goalFilter) && (!agentFilter || String(task.assignee_agent_id) === agentFilter));
  const hidden = tasks.filter((task) => !BOARD_COLUMNS.includes(task.status)).length;
  view("#task-board").html = BOARD_COLUMNS.map((status) => {
    const column = tasks.filter((task) => task.status === status);
    return `<div class="wf-column"><h4>${escapeHtml(label(status))} <span>${column.length}</span></h4>
      ${column.map((task) => `<button type="button" class="wf-task ${task.id === workforce.selectedTaskId ? "selected" : ""} p-${escapeHtml(task.priority)}" data-task="${task.id}">
        <strong>#${task.id} ${escapeHtml(task.title)}</strong>
        <small>${escapeHtml(agentName(task.assignee_agent_id))}${task.priority !== "normal" ? ` · ${escapeHtml(task.priority)}` : ""}${task.depends_on_task_id ? ` · after #${task.depends_on_task_id}` : ""}</small>
        ${task.blocker ? `<span class="wf-warning">${escapeHtml(task.blocker)}</span>` : ""}
      </button>`).join("") || `<p class="muted">Nothing here.</p>`}</div>`;
  }).join("") + (hidden ? `<p class="muted wf-board-note">${hidden} backlog or cancelled tasks are not shown.</p>` : "");
}

document.querySelector("#board-goal-filter").addEventListener("change", renderBoard);
document.querySelector("#board-agent-filter").addEventListener("change", renderBoard);
document.querySelector("#task-board").addEventListener("click", (event) => {
  const card = event.target.closest("[data-task]");
  if (card) openTask(Number(card.dataset.task)).catch((error) => showMessage("#work-message", error.message, true));
});

async function openTask(taskId, scroll = true) {
  const task = await request(`/api/agents/tasks/${taskId}`);
  workforce.selectedTaskId = taskId;
  const { agents, catalog } = workforce.overview;
  const panel = document.querySelector("#task-detail");
  const editable = catalog.task_statuses.filter((status) => status !== "in_progress" || task.status === "in_progress");
  const markup = `
    <div class="section-heading"><div><p class="eyebrow">TASK #${task.id} · created by ${escapeHtml(creator(task.created_by))} · ${when(task.created_at)}</p>
      <h3>${escapeHtml(task.title)}</h3></div>
      <button type="button" class="button quiet" id="task-detail-close">Close</button></div>
    ${task.blocker ? `<p class="wf-warning"><strong>Blocked:</strong> ${escapeHtml(task.blocker)}</p>` : ""}
    ${task.result_summary ? `<p class="wf-result"><strong>Latest result:</strong> ${escapeHtml(task.result_summary)}</p>` : ""}
    <form id="task-edit-form" class="agent-form">
      <label>Task<input name="title" maxlength="300" value="${escapeHtml(task.title)}" required></label>
      <label>Details<textarea name="description" rows="3" maxlength="4000">${escapeHtml(task.description)}</textarea></label>
      <div class="work-form-row">
        <label>Status<select name="status">${options(editable.map((status) => [status, label(status)]), task.status)}</select></label>
        <label>Assigned to<select name="assignee_agent_id">${options(agents.map((agent) => [agent.id, `${agent.name} (${agent.title})`]), task.assignee_agent_id, "Unassigned")}</select></label>
        <label>Priority<select name="priority">${options(catalog.priorities.map((value) => [value, label(value)]), task.priority)}</select></label>
      </div>
      <button type="submit" class="button primary">Save changes</button>
    </form>
    <h4>Conversation</h4>
    <div class="wf-thread">${task.comments.map((comment) => `
      <article class="wf-comment ${escapeHtml(comment.author_type)}">
        <small>${escapeHtml(comment.author_type === "agent" ? agentName(comment.author_id) : comment.author_type === "user" ? "You" : "Harvey system")} · ${when(comment.created_at)}</small>
        <p>${escapeHtml(comment.body)}</p></article>`).join("") || `<p class="muted">No messages yet.</p>`}</div>
    <form id="task-comment-form" class="wf-comment-form">
      <label class="sr-only" for="task-comment-body">Message</label>
      <textarea id="task-comment-body" name="body" rows="2" maxlength="4000" required placeholder="Give direction or answer a question. A blocked task goes back to the agent."></textarea>
      <button type="submit" class="button primary">Send</button>
    </form>
    <h4>Runs on this task</h4>
    ${task.runs.map((run) => runHtml({ ...run, task_title: "" })).join("") || `<p class="muted">Not started yet.</p>`}`;
  if (panel.dataset.rendered !== markup) {
    panel.innerHTML = markup;
    panel.dataset.rendered = markup;
  }
  panel.hidden = false;
  if (scroll) panel.scrollIntoView({ behavior: "smooth", block: "start" });
  renderBoard();
}

document.querySelector("#task-detail").addEventListener("click", (event) => {
  if (event.target.id === "task-detail-close") {
    workforce.selectedTaskId = null;
    document.querySelector("#task-detail").hidden = true;
    renderBoard();
  }
});

document.querySelector("#task-detail").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  const id = workforce.selectedTaskId;
  try {
    if (form.id === "task-edit-form") {
      const payload = {
        title: form.elements.title.value, description: form.elements.description.value,
        priority: form.elements.priority.value,
        assignee_agent_id: form.elements.assignee_agent_id.value ? Number(form.elements.assignee_agent_id.value) : null,
      };
      if (form.elements.status.value !== "in_progress") payload.status = form.elements.status.value;
      await request(`/api/agents/tasks/${id}`, { method: "PATCH", body: JSON.stringify(payload) });
      showMessage("#work-message", "Task saved.");
    } else if (form.id === "task-comment-form") {
      await request(`/api/agents/tasks/${id}/comments`, { method: "POST", body: JSON.stringify({ body: form.elements.body.value }) });
    }
    document.activeElement?.blur();
    await loadWork();
    await openTask(id, false);
  } catch (error) {
    showMessage("#work-message", error.message, true);
  }
});

document.querySelector("#goal-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  try {
    await request("/api/agents/goals", { method: "POST", body: JSON.stringify({
      title: form.elements.title.value, description: form.elements.description.value,
      owner_agent_id: form.elements.owner_agent_id.value ? Number(form.elements.owner_agent_id.value) : null,
    }) });
    form.reset();
    showMessage("#work-message", "Goal started. Its owner will plan it within a few seconds.");
    await loadWorkforce();
  } catch (error) {
    showMessage("#work-message", error.message, true);
  }
});

document.querySelector("#task-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  try {
    const task = await request("/api/agents/tasks", { method: "POST", body: JSON.stringify({
      title: form.elements.title.value, description: form.elements.description.value,
      assignee_agent_id: form.elements.assignee_agent_id.value ? Number(form.elements.assignee_agent_id.value) : null,
      goal_id: form.elements.goal_id.value ? Number(form.elements.goal_id.value) : null,
      priority: form.elements.priority.value,
    }) });
    form.reset();
    showMessage("#work-message", `Task #${task.id} created.`);
    await loadWorkforce();
  } catch (error) {
    showMessage("#work-message", error.message, true);
  }
});

function renderActivity() {
  const { activity } = workforce.overview;
  view("#agents-activity").html = activity.length ? activity.map((item) => `
    <p class="wf-activity ${escapeHtml(item.actor_type)}"><small>${when(item.created_at)}</small> ${escapeHtml(item.message)}</p>`).join("")
    : `<p class="empty-state">Nothing has happened yet.</p>`;
}
