/* Mission control command center and header status chips.
 * Every number comes from /api/dashboard/command-center (counted from the
 * database); nothing is estimated. Text from agents and tasks is escaped. */

const commandCenter = { data: null, timer: null, brainDrawn: false };

const ccIcons = {
  running: '<span class="os-spin" aria-hidden="true"></span>',
  waiting: '<span class="os-ico warn" aria-hidden="true">?</span>',
  idle: '<span class="os-ico ok" aria-hidden="true">✓</span>',
  paused: '<span class="os-ico warn" aria-hidden="true">❚❚</span>',
  error: '<span class="os-ico bad" aria-hidden="true">!</span>',
};

function ccStatusLine(agent) {
  if (agent.status === "running") return agent.current_task ? `Working: ${agent.current_task}` : "Working now";
  if (agent.status === "paused") return "Paused";
  if (agent.status === "error") return agent.last_summary || "Stopped with an error";
  if (agent.last_summary) return agent.last_summary;
  if (agent.queued) return `${agent.queued} task${agent.queued === 1 ? "" : "s"} queued`;
  return "Ready for work";
}

function ccAgentCard(agent, index) {
  return `<button type="button" class="os-agent ${escapeHtml(agent.status)}" data-cc-agent="${agent.id}" data-page-target="agents">
    ${agent.status === "idle" && ["waiting_approval", "blocked"].includes(agent.last_run_status) ? ccIcons.waiting : ccIcons[agent.status] || ccIcons.idle}
    <span><strong>AGENT ${index + 1}: ${escapeHtml(agent.name.toUpperCase())}</strong>
      <small class="os-agent-title">${escapeHtml(agent.title)}</small>
      <small>${escapeHtml(ccStatusLine(agent))}</small></span>
  </button>`;
}

function drawBrain() {
  // A two-lobed mesh of points joined to their neighbours: decorative, generated once.
  const svg = document.querySelector("#os-brain");
  if (!svg || commandCenter.brainDrawn) return;
  commandCenter.brainDrawn = true;
  let seed = 7;
  const random = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
  const points = [];
  while (points.length < 150) {
    const x = random() * 200;
    const y = random() * 160;
    const left = ((x - 55) / 47) ** 2 + ((y - 76) / 62) ** 2 <= 1;
    const right = ((x - 145) / 47) ** 2 + ((y - 76) / 62) ** 2 <= 1;
    const gap = Math.abs(x - 100) < 4;
    if ((left || right) && !gap) points.push([x, y]);
  }
  const lines = [];
  points.forEach(([x, y], i) => {
    points.slice(i + 1).forEach(([u, v]) => {
      const d = Math.hypot(x - u, y - v);
      if (d < 22 && (x - 100) * (u - 100) > 0) lines.push(`<line x1="${x.toFixed(1)}" y1="${y.toFixed(1)}" x2="${u.toFixed(1)}" y2="${v.toFixed(1)}" style="--d:${(d / 22).toFixed(2)}"/>`);
    });
  });
  const folds = [
    "M30 70 Q50 40 80 55", "M28 100 Q55 80 85 100", "M45 128 Q65 110 90 125", "M60 30 Q75 50 92 38",
    "M170 70 Q150 40 120 55", "M172 100 Q145 80 115 100", "M155 128 Q135 110 110 125", "M140 30 Q125 50 108 38",
  ];
  svg.innerHTML = `<defs><radialGradient id="os-brain-glow"><stop offset="0" stop-color="var(--os-accent)" stop-opacity=".35"/><stop offset="1" stop-color="var(--os-accent)" stop-opacity="0"/></radialGradient></defs>
    <ellipse cx="100" cy="78" rx="96" ry="72" fill="url(#os-brain-glow)" class="os-brain-halo"/>
    <g class="os-brain-shell"><ellipse cx="55" cy="76" rx="48" ry="63"/><ellipse cx="145" cy="76" rx="48" ry="63"/></g>
    <g class="os-brain-lines">${lines.join("")}</g>
    <g class="os-brain-folds">${folds.map((d) => `<path d="${d}"/>`).join("")}</g>
    <g class="os-brain-dots">${points.map(([x, y], i) => `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${i % 9 === 0 ? 1.9 : 1.1}" style="--i:${i % 12}"/>`).join("")}</g>`;
}

function drawLinks() {
  const dispatch = document.querySelector("#os-dispatch");
  const svg = document.querySelector("#os-links");
  const core = dispatch?.querySelector(".os-core");
  if (!dispatch || !svg || !core || dispatch.offsetParent === null) return;
  const box = dispatch.getBoundingClientRect();
  const c = core.getBoundingClientRect();
  const cx = c.left + c.width / 2 - box.left;
  const cy = c.top + c.height / 2 - box.top;
  svg.setAttribute("viewBox", `0 0 ${box.width} ${box.height}`);
  svg.innerHTML = [...dispatch.querySelectorAll(".os-agent")].map((card) => {
    const r = card.getBoundingClientRect();
    const onLeft = r.left + r.width / 2 < c.left + c.width / 2;
    const x = (onLeft ? r.right : r.left) - box.left;
    const y = r.top + r.height / 2 - box.top;
    const tx = cx + (onLeft ? -c.width * 0.36 : c.width * 0.36);
    const ty = cy + (y - cy) * 0.25;
    const mid = (x + tx) / 2;
    const live = card.classList.contains("running");
    return `<path class="${live ? "live" : ""}" d="M${x},${y} C${mid},${y} ${mid},${ty} ${tx},${ty}"/>
      <circle cx="${x}" cy="${y}" r="3.2" class="${live ? "live" : ""}"/>`;
  }).join("");
}

function ccChip(text, tone = "") {
  return `<span class="os-chip ${tone}">${text}</span>`;
}

function renderChips(data) {
  const chips = document.querySelector("#os-chips");
  if (!chips) return;
  if (!data) {
    chips.innerHTML = ccChip("SYSTEM: OFFLINE", "bad");
    return;
  }
  const s = data.status;
  chips.innerHTML = [
    ccChip(s.agents_error ? "SYSTEM: NEEDS ATTENTION" : "SYSTEM: ACTIVE", s.agents_error ? "warn" : "ok"),
    ccChip(`ACTIVE GOALS: ${s.goals_active + s.missions_active}`),
    ccChip(`AGENTS: ${s.agents_available}/${s.agents_total} READY${s.agents_working ? ` · ${s.agents_working} WORKING` : ""}`),
    ccChip(`APPROVALS: ${s.approvals_pending}`, s.approvals_pending ? "warn" : ""),
  ].join("");
}

function renderCommandCenter(data) {
  commandCenter.data = data;
  renderChips(data);
  drawBrain();
  const { agents, performance: perf, leads, status } = data;

  const mission = document.querySelector("#os-mission");
  if (data.mission) {
    mission.innerHTML = `<span class="os-mission-id">MISSION-${data.mission.id} // ${escapeHtml(String(data.mission.status).replaceAll("_", " ").toUpperCase())}</span>Outcome: ${escapeHtml(data.mission.outcome)}`;
  } else if (status.goals_active) {
    mission.innerHTML = `<span class="os-mission-id">${status.goals_active} ACTIVE GOAL${status.goals_active === 1 ? "" : "S"}</span>Agents are working through the goals on the Goals &amp; tasks page.`;
  } else {
    mission.innerHTML = `<span class="os-mission-id">NO ACTIVE GOAL</span>Give Harvey a goal on the Goals &amp; tasks page, or a mission below.`;
  }

  document.querySelector("#os-agents-ready").textContent =
    `SPECIALIST AGENTS (${status.agents_available} OF ${status.agents_total} READY${status.agents_working ? `, ${status.agents_working} WORKING` : ""})`;
  const half = Math.ceil(agents.length / 2);
  const left = agents.slice(0, half).map((agent, i) => ccAgentCard(agent, i)).join("");
  const right = agents.slice(half).map((agent, i) => ccAgentCard(agent, i + half)).join("");
  view("#os-agents-left").html = left || `<p class="os-empty">No agents yet. Hire one on the AI workforce page.</p>`;
  view("#os-agents-right").html = right;
  requestAnimationFrame(drawLinks);

  const totalTasks = perf.tasks_done + perf.tasks_open + perf.tasks_blocked + perf.tasks_review;
  document.querySelector("#os-progress-label").textContent = totalTasks
    ? `${perf.tasks_done}/${totalTasks} TASKS DONE${perf.tasks_blocked ? ` · ${perf.tasks_blocked} BLOCKED` : ""}${perf.tasks_review ? ` · ${perf.tasks_review} IN REVIEW` : ""}`
    : "NO TASKS YET";
  document.querySelector("#os-progress-fill").style.width = `${totalTasks ? Math.round((perf.tasks_done / totalTasks) * 100) : 0}%`;

  const peak = Math.max(1, ...perf.runs_by_hour);
  const runs24 = perf.runs_by_hour.reduce((a, b) => a + b, 0);
  document.querySelector("#os-wave-label").textContent = `${runs24} RUN${runs24 === 1 ? "" : "S"} IN THE LAST 24 HOURS`;
  view("#os-wave").html = perf.runs_by_hour.map((count, i) =>
    `<span style="--h:${Math.max(8, Math.round((count / peak) * 100))}%;--i:${i}" class="${count ? "on" : ""}" title="${count} run${count === 1 ? "" : "s"}, ${23 - i}h ago"></span>`).join("");

  document.querySelector("#os-idle").textContent = perf.idle_rate == null ? "—" : `${perf.idle_rate}%`;
  document.querySelector("#os-success").textContent = perf.success_rate == null ? "No runs yet" : `${perf.success_rate}%`;
  view("#os-mini").html = agents.slice(0, 6).map((agent, i) => `
    <div class="os-mini ${escapeHtml(agent.status)}"><strong>${escapeHtml(agent.name)}</strong>
      <small>${agent.done} done${agent.queued ? ` · ${agent.queued} queued` : ""}</small>
      <small>${escapeHtml(agent.status === "running" ? "Working" : agent.status === "idle" ? "Ready" : agent.status)}</small></div>`).join("");

  view("#os-timeline").html = data.activity.length ? data.activity.map((item) => `
    <li><span class="os-dot" aria-hidden="true"></span><div><strong>${escapeHtml(String(item.event_type).replaceAll("_", " ").toUpperCase())}</strong>
      <small>${escapeHtml(item.message)}</small></div><time>${when(item.created_at)}</time></li>`).join("")
    : `<li class="empty">Receipts appear as agents work.</li>`;

  document.querySelector("#os-leads-total").textContent = leads.total;
  document.querySelector("#os-leads-today").textContent = leads.today ? `+${leads.today} today` : "";
  document.querySelector("#os-leads-qualified").textContent = leads.qualified;
  document.querySelector("#os-leads-drafts").textContent = leads.drafts;
  const stages = [["New", leads.new], ["Researched", leads.researched], ["Qualified", leads.qualified], ["Drafts", leads.drafts]];
  const stageTotal = stages.reduce((sum, [, n]) => sum + n, 0);
  view("#os-funnel").html = stageTotal
    ? stages.filter(([, n]) => n).map(([name, n], i) => `<span class="s${i}" style="flex:${n}" title="${name}: ${n}"></span>`).join("")
    : `<span class="empty"></span>`;
  view("#os-funnel-legend").html = stages.map(([name, n], i) => `<span><i class="s${i}"></i>${name} <b>${n}</b></span>`).join("");

  document.querySelector("#os-goals").textContent = status.goals_active;
  document.querySelector("#os-goals-done").textContent = perf.goals_achieved ? `${perf.goals_achieved} achieved` : "";
  document.querySelector("#os-tasks-open").textContent = perf.tasks_open;
  document.querySelector("#os-tasks-note").textContent = `${perf.tasks_done} done${perf.tasks_blocked ? ` · ${perf.tasks_blocked} blocked` : ""}`;
  document.querySelector("#os-approvals").textContent = status.approvals_pending;
  document.querySelector("#os-approvals-note").textContent = status.approvals_pending ? "Agents are waiting on your decision" : "Nothing needs a decision";
  document.querySelector("#os-approvals-tile").classList.toggle("attention", status.approvals_pending > 0);
  document.querySelector("#os-folders").textContent = data.computer.folders;
  document.querySelector("#os-desk-today").textContent = data.computer.actions_today;
  document.querySelector("#os-apps").textContent = `${data.computer.apps} app${data.computer.apps === 1 ? "" : "s"} allowed`;
}

async function refreshCommandCenter() {
  if (document.querySelector("#dashboard-view").hidden || document.hidden) return;
  if (!currentUser) {
    // The dashboard can appear a moment before the signed-in user has loaded.
    setTimeout(refreshCommandCenter, 400);
    return;
  }
  try {
    renderCommandCenter(await request("/api/dashboard/command-center"));
  } catch {
    renderChips(null);
  }
}

function startCommandCenter() {
  clearInterval(commandCenter.timer);
  refreshCommandCenter();
  commandCenter.timer = setInterval(refreshCommandCenter, 10000);
}

new MutationObserver(() => {
  if (!document.querySelector("#dashboard-view").hidden) startCommandCenter();
  else clearInterval(commandCenter.timer);
}).observe(document.querySelector("#dashboard-view"), { attributes: true, attributeFilter: ["hidden"] });

new MutationObserver(() => {
  if (!pageViews.dashboard.hidden) { refreshCommandCenter(); requestAnimationFrame(drawLinks); }
}).observe(pageViews.dashboard, { attributes: true, attributeFilter: ["hidden"] });

document.addEventListener("visibilitychange", refreshCommandCenter);
window.addEventListener("resize", () => requestAnimationFrame(drawLinks));
new ResizeObserver(() => requestAnimationFrame(drawLinks)).observe(document.querySelector("#os-dispatch"));

document.querySelector("#os-dispatch").addEventListener("click", (event) => {
  if (event.target.closest("[data-cc-agent]")) document.querySelector('.sidebar [data-page-nav="agents"]')?.click();
});

if (!document.querySelector("#dashboard-view").hidden) startCommandCenter();
