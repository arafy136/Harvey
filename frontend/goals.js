/* Goals: a wish in plain words, the steps Harvey made of it, and how far they are. Loaded after invoices.js. */

pageViews.goals = dlEl("goals-page");
DL_PREFIX.goals = "gl";
const gl = { data: null, timer: null };
const GL_STATE = { planning: ["Making the plan", "info"], working: ["Working", "info"], done: ["Reached", "ok"], stuck: ["Not fully reached", "warn"], stopped: ["Stopped", "soon"] };
const GL_MARK = { done: "✓", stuck: "!", working: "…", waiting: "" };
const glTodo = (list) => list.map((t) => `<li><button type="button" class="gl-todo" data-gl-go="${t.page}"><span class="os-chip">${escapeHtml(t.what)}</span><strong>${escapeHtml(t.who)}</strong><small class="muted">${escapeHtml(t.why)}</small></button></li>`).join("");

function glRender() {
  const d = gl.data;
  dlEl("gl-focus").innerHTML = glTodo(d.focus) || '<li class="empty-state">Nothing is waiting for you.</li>';
  dlEl("gl-list").innerHTML = d.goals.map((g) => {
    const running = ["planning", "working"].includes(g.status);
    return `<section class="os-card gl-goal"><header class="fe-head"><h3>${escapeHtml(g.text)}</h3><span class="os-chip ${GL_STATE[g.status][1]}">${GL_STATE[g.status][0]}</span></header>
      ${g.note ? `<p class="fe-note">${escapeHtml(g.note)}</p>` : ""}
      <ol class="gl-steps">${g.steps.map((s) => `<li class="${s.status}"><b aria-hidden="true">${GL_MARK[s.status]}</b><div><strong>${escapeHtml(s.label)}</strong>${s.want ? ` <span class="muted">${s.have} of ${s.want}</span>` : ""}
        ${s.trades.length || s.places.length ? `<small class="muted">${escapeHtml([s.trades.join(", "), s.places.join("; ")].filter(Boolean).join(" in "))}</small>` : ""}
        ${s.want ? `<div class="ls-bar"><span style="width:${Math.min(100, Math.round((s.have / s.want) * 100))}%"></span></div>` : ""}${s.note ? `<small>${escapeHtml(s.note)}</small>` : ""}${s.list.length ? `<ul class="gl-todos">${glTodo(s.list)}</ul>` : ""}</div></li>`).join("")}</ol>
      <div class="dm-actions"><button type="button" class="button quiet" data-gl-${running ? "stop" : "remove"}="${g.id}">${running ? "Stop" : "Remove"}</button>${running ? "" : `<button type="button" class="button quiet" data-gl-again="${g.id}">Do it again</button>`}</div></section>`;
  }).join("") || '<div class="os-card gl-goal"><p class="empty-state">No goals yet. Write one above.</p></div>';
  dlEl("gl-old").hidden = !d.old.length;
  dlEl("gl-old-list").innerHTML = d.old.map((text, i) => `<li><span>${escapeHtml(text)}</span><button type="button" class="button quiet" data-gl-old="${i}">Try it now</button></li>`).join("");
}
async function loadGoals() {
  gl.data = await request("/api/goals");
  glRender();
  clearTimeout(gl.timer);
  gl.timer = setTimeout(() => { if (token && !pageViews.goals.hidden) loadGoals().catch(() => {}); }, gl.data.goals.some((g) => ["planning", "working"].includes(g.status)) ? 8000 : 60000);
}
const glAdd = (text) => dlDo("goals", async () => { await request("/api/goals", { method: "POST", body: JSON.stringify({ text }) }); dlEl("gl-form").reset(); await loadGoals(); }, "Harvey is making a plan. It starts in a minute, and works while Harvey is open.");
dlEl("gl-form").addEventListener("submit", (e) => { e.preventDefault(); const text = e.target.elements.text.value.trim(); if (text) glAdd(text); });
dlEl("gl-old-list").addEventListener("click", (e) => { const i = e.target.closest("[data-gl-old]")?.dataset.glOld; if (i) glAdd(gl.data.old[i]); });
pageViews.goals.addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  if (b.dataset.glGo) document.querySelector(`.nav-item[data-page-nav="${b.dataset.glGo}"]`)?.click();
  else if (b.dataset.glStop) dlDo("goals", async () => { await request(`/api/goals/${b.dataset.glStop}/stop`, { method: "POST" }); await loadGoals(); }, "Stopped.");
  else if (b.dataset.glRemove) dlDo("goals", async () => { await request(`/api/goals/${b.dataset.glRemove}`, { method: "DELETE" }); await loadGoals(); }, "Removed. What it found stays.");
  else if (b.dataset.glAgain) glAdd(gl.data.goals.find((g) => g.id === Number(b.dataset.glAgain)).text);
});
document.querySelectorAll('[data-page-nav="goals"]').forEach((b) => b.addEventListener("click", () => loadGoals().catch((error) => dlMessage("goals", error.message, true))));

/* What a voice command filled in: the owner still presses the button. */
window.harveyFill = async (page, fill) => {
  if (page === "meetings") {
    await loadMeetings();
    dlEl("mt-lead").value = fill.lead_id;
    dlEl("mt-at").value = fill.at || "";
    dlEl("mt-at").focus();
    mtFree();
  }
  if (page === "proposals") {
    dl.form = "new";
    await loadProposals();
    const pick = dlEl("pr-form").elements.lead_id;
    pick.value = fill.lead_id || "";
    pick.dispatchEvent(new Event("change", { bubbles: true }));
  }
};
