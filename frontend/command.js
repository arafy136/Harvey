/* Command center: voice channel, approvals, this computer and the owner's phone; and the Dashboard's chart and lists. Loaded after goals.js. */

pageViews.command = dlEl("command-page");
DL_PREFIX.command = "cc";
const cc = { data: null, timer: null, phone: "" };
const CC_TASK = { queued: ["In line", "info"], running: ["Working", "info"], waiting_approval: ["Needs your yes", "warn"], waiting_reply: ["Has a question", "warn"], done: ["Done", "ok"], failed: ["Did not work", "bad"], stopped: ["Stopped", "soon"] };
const CC_SAY = ["What is waiting for me?", "What should I do?", "Any replies?", "How much money is open?", "Find dentists in Austin", "Call me"];
const ccGo = (path, method = "POST", body) => request(`/api/command${path}`, { method, ...(body ? { body: JSON.stringify(body) } : {}) });
const ccTime = (at) => new Date(`${at.replace(" ", "T")}Z`).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const ccShow = (page) => { const b = document.querySelector(`.nav-item[data-page-nav="${page}"]`); if (b && !b.hidden) b.click(); };

const ccAsks = (list) => list.map((a) => `<li><div><strong>${escapeHtml(a.title)}</strong><small class="muted">Number ${a.id}${a.status === "calling" ? " · calling you now" : a.tries ? ` · called ${a.tries === 1 ? "once" : `${a.tries} times`}` : ""}</small>${a.note ? `<small class="muted">${escapeHtml(a.note)}</small>` : ""}</div>
  <div class="cc-yes"><button type="button" class="button primary" data-cc-yes="${a.id}">Approve</button><button type="button" class="button quiet" data-cc-no="${a.id}">Decline</button>${a.kind === "followups" ? '<button type="button" class="button quiet" data-cc-read>Read first</button>' : ""}</div></li>`).join("") || '<li class="empty-state">Nothing waits for you.</li>';
function ccBadge(list) {
  const badge = dlEl("cc-badge");
  badge.hidden = !list.length;
  badge.textContent = list.length;
}

/* ---------------- the page */
function ccRender() {
  const { asks, pc, checks, suggest } = cc.data;
  ccBadge(asks);
  dlEl("cc-asks").innerHTML = ccAsks(asks);
  dlEl("cc-pc-on").checked = pc.enabled;
  dlEl("cc-order").querySelector("button").disabled = !pc.enabled;
  dlEl("cc-tasks").innerHTML = pc.tasks.map((t) => {
    const [label, tone] = CC_TASK[t.status] || [t.status, ""], going = ["queued", "running", "waiting_approval", "waiting_reply"].includes(t.status);
    return `<li><div><strong>${escapeHtml(t.prompt)}</strong>${t.result ? `<small class="muted cc-result">${escapeHtml(t.result.slice(0, 400))}</small>` : ""}${t.status === "waiting_reply" ? `<form class="cc-reply" data-cc-reply="${t.id}"><input name="text" required maxlength="1000" aria-label="Your answer"><button class="button quiet">Answer</button></form>` : ""}</div>
      <span class="os-chip ${tone}">${label}</span>${going ? `<button type="button" class="button quiet" data-cc-stop="${t.id}">Stop</button>` : ""}</li>`;
  }).join("") || '<li class="empty-state">No orders yet.</li>';
  dlEl("cc-suggest").innerHTML = suggest.map((s) => `<li><div><strong>${escapeHtml(s.company)}</strong><small class="muted">${escapeHtml(s.why)}</small></div><button type="button" class="button quiet" data-cc-check="${s.id}" ${pc.enabled ? "" : "disabled"}>Check</button></li>`).join("")
    || `<li class="empty-state">${checks.length ? "No other lead needs a check now." : 'Leads that write back show up here. For any other lead, say "check" and its name.'}</li>`;
  const open = new Set([...dlEl("cc-checks").querySelectorAll("details[open]")].map((d) => d.dataset.id));
  dlEl("cc-checks").innerHTML = checks.map((c) => `<details class="cc-check" data-id="${c.lead_id}" ${open.has(String(c.lead_id)) ? "open" : ""}><summary><strong>${escapeHtml(c.company)}</strong> <span class="muted">${ccTime(c.at)}</span></summary>
    <div class="cc-found"><div><p><small class="muted">Runs it</small><br>${c.people.map((p) => `${escapeHtml(p.name)}, ${escapeHtml(p.title.toLowerCase())}`).join("<br>") || "No name on their website"}</p>
      <p><small class="muted">Reach them</small><br>${[...c.emails, ...c.phones].map(escapeHtml).join("<br>") || "Nothing published"}</p>
      <ul>${c.found.map(([tone, text]) => `<li class="${tone}">${escapeHtml(text)}</li>`).join("")}</ul></div><img alt="Their website on a phone" data-cc-picture="${c.lead_id}"></div></details>`).join("");
  dlEl("cc-checks").querySelectorAll("details[open]").forEach(ccPicture);
  ccPhone();
}
async function ccPicture(details) {
  const image = details.querySelector("img");
  if (!image || image.src) return;
  const answer = await fetch(`${apiBaseUrl}/api/command/check/${image.dataset.ccPicture}/picture`, { headers: { Authorization: `Bearer ${token}` } });
  if (answer.ok) image.src = URL.createObjectURL(await answer.blob());
}

function ccPhone() {
  const p = cc.data.phone, box = dlEl("cc-phone"), shape = JSON.stringify(p);
  if (shape === cc.phone || (box.contains(document.activeElement) && document.activeElement.matches("input, textarea"))) return;
  cc.phone = shape;
  const hours = (from, to, chosen) => Array.from({ length: to - from + 1 }, (_, i) => from + i).map((h) => `<option value="${h}" ${h === chosen ? "selected" : ""}>${String(h).padStart(2, "0")}:00</option>`).join("");
  if (!p.connected) {
    box.innerHTML = `<header><h3>Your phone</h3><span class="os-chip soon">Not connected</span></header>
      <p class="muted">A daily update on WhatsApp, commands from WhatsApp, and a call when something needs your yes. It runs through your own Twilio account, and Twilio charges you for calls and messages.</p>
      <ol class="cc-how"><li>Open an account on twilio.com and upgrade it. A trial cannot send your real update.</li><li>Buy a number that can make calls, and allow calls to your country under Voice, Settings, Geo permissions.</li><li>For WhatsApp, use your own Twilio WhatsApp number. To try it first, open Messaging, Try WhatsApp, send the join message from your phone and write +14155238886 below.</li><li>Copy the Account SID and Auth Token from the first page of the Console.</li></ol>
      <form id="cc-link"><label>Account SID<input name="sid" required autocomplete="off" placeholder="AC…"></label><label>Auth Token<input name="token" type="password" required autocomplete="off"></label>
        <label>Your mobile number<input name="phone" required placeholder="+92 300 1234567" inputmode="tel"></label><label>Twilio number for calls<input name="call_from" placeholder="+1 …" inputmode="tel"></label><label>WhatsApp number<input name="whatsapp_from" placeholder="+14155238886" inputmode="tel"></label>
        <button class="button primary">Connect my phone</button><small class="muted">The token is kept in Windows' own password store, not in Harvey's files.</small></form>`;
    return;
  }
  box.innerHTML = `<header><h3>Your phone</h3><span class="os-chip ok">Connected ${escapeHtml(p.phone)}</span></header>
    ${p.note ? `<p class="fe-note">${escapeHtml(p.note)}</p>` : ""}
    ${p.can_write ? `<div class="cc-set"><label class="cc-switch"><input type="checkbox" data-cc-set="daily_on" ${p.daily_on ? "checked" : ""}> Daily update on WhatsApp</label><input type="time" data-cc-set="daily_at" value="${p.daily_at}" aria-label="Time of the daily update"></div>
      <div class="dm-actions"><button type="button" class="button quiet" data-cc-do="preview">Show today's update</button><button type="button" class="button quiet" data-cc-do="update">Send it now</button></div><pre id="cc-preview" hidden></pre>
      ${p.sandbox ? '<small class="muted">This is Twilio\'s test number: your phone must join again every three days, and updates arrive only within 24 hours of your last message to it.</small>'
        : p.template_state === "approved" ? '<small class="muted">WhatsApp approved the daily message, so it arrives every day.</small>'
          : p.template_state ? `<small class="muted">WhatsApp is checking the daily message (${escapeHtml(p.template_state)}). <button type="button" class="os-link" data-cc-do="template">Look again</button></small>`
            : '<small class="muted">Without WhatsApp\'s approval the update arrives only within 24 hours of your last message. <button type="button" class="os-link" data-cc-do="template">Ask for approval</button></small>'}` : '<p class="muted">No WhatsApp number is connected.</p>'}
    ${p.can_call ? `<div class="cc-set"><label class="cc-switch"><input type="checkbox" data-cc-set="calls_on" ${p.calls_on ? "checked" : ""}> Call me when something needs my yes</label></div>
      <div class="cc-set"><label>From<select data-cc-set="call_from">${hours(0, 23, p.call_from)}</select></label><label>until<select data-cc-set="call_to">${hours(1, 24, p.call_to)}</select></label><label>after<select data-cc-set="wait_minutes">${[...new Set([5, 10, 30, 60, 120, p.wait_minutes])].sort((a, b) => a - b).map((m) => `<option value="${m}" ${m === p.wait_minutes ? "selected" : ""}>${m} minutes</option>`).join("")}</select></label></div>
      <small class="muted">Press 1 for yes, 2 for no, 3 for later. No key means no decision. At most ${p.calls_a_day} calls a day; today ${p.calls_today}. Harvey must be open on this PC.</small>
      <div class="dm-actions"><button type="button" class="button quiet" data-cc-do="test">Test call</button></div>` : '<p class="muted">No number for calls is connected.</p>'}
    <button type="button" class="os-link" data-cc-do="disconnect">Disconnect my phone</button>`;
}
async function loadCommand() {
  cc.data = await request("/api/command");
  ccRender();
  clearTimeout(cc.timer);
  cc.timer = setTimeout(() => { if (token && !pageViews.command.hidden) loadCommand().catch(() => {}); }, cc.data.pc.tasks.some((t) => ["queued", "running"].includes(t.status)) ? 3000 : 12000);
}
const ccDo = (work, said) => dlDo("command", async () => { const answer = await work(); await loadCommand(); return answer || undefined; }, said);

document.querySelectorAll('[data-page-nav="command"]').forEach((b) => b.addEventListener("click", () => loadCommand().catch((error) => dlMessage("command", error.message, true))));
dlEl("cc-chips").innerHTML = CC_SAY.map((text) => `<button type="button" class="button quiet" data-cc-say="${text}">${text}</button>`).join("");
const ccSay = (text) => window.harveyVoice?.say(text).then(() => { if (!pageViews.command.hidden) return loadCommand(); }).catch(() => {});
dlEl("cc-say").addEventListener("submit", (e) => { e.preventDefault(); const text = e.target.elements.text.value.trim(); e.target.reset(); if (text) ccSay(text); });
dlEl("cc-order").addEventListener("submit", (e) => { e.preventDefault(); const prompt = e.target.elements.text.value.trim(); if (prompt) ccDo(async () => { await request("/api/operator/tasks", { method: "POST", body: JSON.stringify({ prompt }) }); e.target.reset(); }, "Harvey is on it."); });
dlEl("cc-pc-on").addEventListener("change", (e) => { const enabled = e.target.checked; ccDo(() => request("/api/operator/settings", { method: "PATCH", body: JSON.stringify({ enabled }) }).then(() => ""), enabled ? "Harvey may use this computer." : "Harvey leaves this computer alone."); });
for (const id of ["cc-orb", "cc-channel"]) dlEl(id).addEventListener("click", () => window.harveyVoice?.toggle());
dlEl("cc-settings").addEventListener("click", () => window.harveyVoice?.settings());

document.addEventListener("harvey-voice", ({ detail }) => {
  pageViews.command.querySelector(".cc-voice").dataset.state = detail.state;
  dlEl("cc-state").textContent = detail.label;
  dlEl("cc-channel").textContent = detail.mode === "channel" ? "End voice channel" : "Start voice channel";
});
window.addEventListener("load", () => {
  const log = window.harveyVoice?.log, copy = () => { dlEl("cc-log").innerHTML = log.innerHTML; dlEl("cc-log").scrollTop = dlEl("cc-log").scrollHeight; };
  if (log) new MutationObserver(copy).observe(log, { childList: true, subtree: true, characterData: true, attributes: true });
});

function ccAnswer(event) {
  if (event.target.closest("[data-cc-read]")) { ccShow("followups"); return true; }
  const b = event.target.closest("[data-cc-yes], [data-cc-no]");
  if (!b) return false;
  const yes = "ccYes" in b.dataset, home = !pageViews.home.hidden;
  b.closest("li").querySelectorAll("button").forEach((x) => { x.disabled = true; });
  ccGo(`/asks/${b.dataset.ccYes || b.dataset.ccNo}`, "POST", { yes }).then((r) => [r.message], (error) => [error.message, true])
    .then(async ([text, bad]) => { await (home ? ccHome() : loadCommand()); if (home) showMessage("#hm-message", text, bad); else dlMessage("command", text, bad); }).catch(() => {});
  return true;
}
pageViews.home.addEventListener("click", ccAnswer);
pageViews.command.addEventListener("click", (e) => {
  if (ccAnswer(e)) return;
  const d = e.target.closest("button")?.dataset;
  if (!d) return;
  if (d.ccSay) ccSay(d.ccSay);
  else if (d.ccStop) ccDo(() => request(`/api/operator/tasks/${d.ccStop}/stop`, { method: "POST" }).then(() => "Stopped."));
  else if (d.ccCheck) ccDo(() => ccGo(`/check/${d.ccCheck}`).then(() => ""), "Harvey opens their website now.");
  else if (d.ccDo === "preview") request("/api/command/phone/update").then((r) => { const box = dlEl("cc-preview"); box.textContent = r.text; box.hidden = false; }).catch((error) => dlMessage("command", error.message, true));
  else if (d.ccDo === "update") ccDo(() => ccGo("/phone/update").then(() => ""), "Sent. If WhatsApp refuses it, the reason shows here in a minute.");
  else if (d.ccDo === "template") ccDo(() => ccGo("/phone/template").then((r) => `WhatsApp says: ${r.template_state || r.note}.`));
  else if (d.ccDo === "test") ccDo(() => ccGo("/phone/call?test=true").then((r) => r.note || "Harvey is calling you. Press 1."));
  else if (d.ccDo === "disconnect" && window.confirm("Disconnect your phone? Harvey forgets the Twilio token.")) ccDo(() => ccGo("/phone", "DELETE").then(() => "Disconnected."));
});
pageViews.command.addEventListener("submit", (e) => {
  if (e.target.id === "cc-link") {
    e.preventDefault();
    const values = Object.fromEntries(new FormData(e.target));
    ccDo(async () => { await ccGo("/phone", "PUT", values); document.activeElement?.blur(); cc.phone = ""; return "Your phone is connected. Press Test call."; });
  }
  if (e.target.dataset.ccReply) {
    e.preventDefault();
    const text = e.target.elements.text.value;
    ccDo(() => request(`/api/operator/tasks/${e.target.dataset.ccReply}/reply`, { method: "POST", body: JSON.stringify({ text }) }).then(() => "Harvey goes on."));
  }
});
pageViews.command.addEventListener("change", (e) => {
  const key = e.target.dataset.ccSet;
  if (!key) return;
  const value = e.target.type === "checkbox" ? e.target.checked : e.target.type === "time" ? e.target.value : Number(e.target.value);
  e.target.blur();
  ccDo(() => ccGo("/phone", "PATCH", { [key]: value }).then(() => ""), "Saved.");
});
dlEl("cc-checks").addEventListener("toggle", (e) => { if (e.target.open) ccPicture(e.target); }, true);

/* ---------------- the Dashboard: chart, what to do first, what waits, this month */
function ccChart(days) {
  const readable = days.every((d) => d.added !== null), series = [...(readable ? [["added", "New leads"]] : []), ["sent", "First emails sent"]];
  const top = Math.max(4, ...days.flatMap((d) => series.map(([k]) => d[k]))), step = [1, 2, 5, 10, 20, 25, 50, 100, 200, 500, 1000].find((s) => top / s <= 4) || Math.ceil(top / 4), high = Math.ceil(top / step) * step;
  const day = (d, long) => new Date(`${d.day}T00:00`).toLocaleDateString(undefined, long ? { weekday: "long", day: "numeric", month: "long" } : { day: "numeric", month: "short" });
  dlEl("hm-chart").innerHTML = `<figcaption><strong>Last 14 days</strong><span class="hm-legend">${series.map(([k, label]) => `<span class="${k}">${label}</span>`).join("")}</span></figcaption>
    <div class="hm-plot"><div class="hm-grid" aria-hidden="true">${Array.from({ length: high / step + 1 }, (_, i) => `<i style="bottom:${(i * step / high) * 100}%"><small>${i * step}</small></i>`).join("")}</div>
      ${days.map((d, i) => `<div class="hm-day" tabindex="0" aria-label="${day(d, true)}: ${series.map(([k, label]) => `${d[k]} ${label.toLowerCase()}`).join(", ")}">
        ${series.map(([k]) => `<b class="${k}" style="height:${(d[k] / high) * 100}%"></b>`).join("")}<small>${(days.length - 1 - i) % 3 === 0 ? day(d) : ""}</small>
        <span class="hm-tip" role="tooltip"><strong>${day(d, true)}</strong>${series.map(([k, label]) => `<span class="${k}">${label}: ${d[k]}</span>`).join("")}</span></div>`).join("")}</div>
    ${readable ? "" : '<small class="muted">Your sheet could not be read now, so new leads are missing here.</small>'}`;
}
async function ccHome() {
  const now = new Date(), hour = now.getHours();
  dlEl("hm-date").textContent = now.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
  dlEl("home-title").textContent = hour < 5 ? "Working late." : hour < 12 ? "Good morning." : hour < 18 ? "Good afternoon." : "Good evening.";
  const d = await request("/api/command/dashboard");
  if (!pageViews.home.contains(document.activeElement) || !document.activeElement.matches(".hm-day")) ccChart(d.days);
  if (!d.steps) return;
  ccBadge(d.asks);
  dlEl("hm-focus").innerHTML = glTodo(d.focus) || '<li class="empty-state">Nothing is waiting for you.</li>';
  dlEl("hm-asks").innerHTML = ccAsks(d.asks.slice(0, 3)) + (d.asks.length > 3 ? `<li><button type="button" class="os-link" data-hm-go="command">See all ${d.asks.length}</button></li>` : "");
  dlEl("hm-goals-card").hidden = !d.goals.length;
  dlEl("hm-goals").innerHTML = d.goals.map((g) => `<li><button type="button" class="gl-todo" data-hm-go="goals"><strong>${escapeHtml(g.text)}</strong><small class="muted">${g.steps ? `${g.done} of ${g.steps} steps done` : "Making the plan"}</small></button></li>`).join("");
  dlEl("hm-steps").innerHTML = d.steps.map(([page, label, n]) => `<li><button type="button" data-hm-go="${page}"><small>${label}</small><strong>${n === null ? "–" : n.toLocaleString("en-US")}</strong></button></li>`).join("");
}
pageViews.home.addEventListener("click", (e) => { const page = e.target.closest("[data-gl-go]")?.dataset.glGo; if (page) ccShow(page); });
