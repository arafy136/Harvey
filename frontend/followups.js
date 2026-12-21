/* Follow-ups page: mailboxes, Google Sheet link, timing, and the approval queue.
 * Loaded after app.js and agents.js; reuses request(), escapeHtml(), showMessage(), when() and view(). */

pageViews.followups = document.querySelector("#followups-page");
pageViews.home = document.querySelector("#home-page");

const fu = { data: null, timer: null };
const fuStates = {
  waiting: ["Waiting for reply", ""], due: ["Follow-up due", "warn"], replied: ["Replied", "ok"],
  done: ["No reply after follow-ups", ""], stopped: ["Stopped", "bad"], not_emailed: ["Not emailed yet", ""], new: ["Checking", ""], no_email: ["No email yet", ""],
};

function fuMessage(text, isError = false) {
  showMessage(pageViews.home && !pageViews.home.hidden ? "#hm-message" : "#fu-message", text, isError);
}
function fuChip(key) {
  const [text, tone] = fuStates[key] || [key, ""];
  return `<span class="os-chip ${tone}">${escapeHtml(text.toUpperCase())}</span>`;
}

async function loadFollowups() {
  fu.data = await request("/api/followups");
  const admin = currentUser?.role === "admin";
  slWords(document.querySelector("#followups-page .page-header p.muted"), admin,
    "Connect your mailbox once. Add your leads in Harvey, send the first email from Outlook as usual: Harvey finds it and writes each follow-up in the same thread, from your address. A reply, a bounce or an opt-out stops it. Every follow-up waits for your click.");
  slWords(document.querySelector("#fu-leads")?.closest(".os-card")?.querySelector(".os-card-head small"), admin, "your leads and your mailbox");
  renderFollowups();
}

/* Dashboard: the month's lead goal, Harvey's coaching, today's numbers. */
function renderGoal(g) {
  const card = document.querySelector("#hm-goal");
  card.dataset.level = g.level;
  document.querySelector("#hm-goal-month").textContent = `${g.month} · ${currentUser?.role === "admin" ? "new leads in your sheet" : "new leads you added"}`;
  document.querySelector("#hm-goal-number").textContent = `${g.found} / ${g.target}`;
  document.querySelector("#hm-goal-fill").style.width = `${g.share}%`;
  document.querySelector("#hm-goal-pace").style.left = `${Math.min(100, Math.round((g.expected_by_now / Math.max(g.target, 1)) * 100))}%`;
  document.querySelector("#hm-goal-note").textContent = g.problem ? g.problem
    : g.left ? `${g.left} to go · ${g.gap > 0 ? `${g.gap} behind an even pace` : "on pace"} · at this speed the month ends near ${g.projected}`
    : "Target reached.";
  const stat = (label, value, note = "") => `<div><small>${label}</small><strong>${escapeHtml(String(value))}</strong>${note ? `<small class="muted">${escapeHtml(note)}</small>` : ""}</div>`;
  view("#hm-goal-stats").html =
    stat("Days left", g.days_left, "today counts") +
    stat("Needed a day", g.per_day, `you average ${g.pace}`) +
    stat("Today", g.today, `yesterday ${g.yesterday}`) +
    stat("Last 7 days", g.last_7_days, `best day ${g.best_day}`);
  const input = document.querySelector("#hm-goal-input");
  if (document.activeElement !== input) input.value = g.target;
  const c = g.coach;
  document.querySelector("#hm-coach").dataset.mood = c.mood;
  document.querySelector("#hm-coach-head").textContent = c.headline;
  view("#hm-coach-lines").html = c.lines.map((line) => `<li>${escapeHtml(line)}</li>`).join("");
}

async function loadHome() {
  const [goal] = await Promise.all([
    request("/api/followups/goal").then(renderGoal),
    loadTarget(),
    loadDaily(),
  ]);
  return goal;
}

document.querySelector("#hm-goal-input").addEventListener("change", (event) => {
  const value = Number(event.target.value);
  if (!(value >= 1 && value <= 5000)) return;
  request("/api/followups/settings", { method: "PATCH", body: JSON.stringify({ monthly_target: value }) })
    .then(() => { fuMessage(`Monthly target: ${value} leads.`); return request("/api/followups/goal").then(renderGoal); })
    .catch((error) => fuMessage(error.message, true));
});

document.querySelectorAll('[data-page-nav="home"]').forEach((button) => button.addEventListener("click", () => {
  loadHome().catch((error) => fuMessage(error.message, true));
  clearInterval(fu.homeTimer);
  fu.homeTimer = setInterval(() => {
    if (pageViews.home.hidden) { clearInterval(fu.homeTimer); return; }
    loadHome().catch(() => {});
  }, 60000);
}));

function renderTarget(t) {
  const card = document.querySelector("#fu-target");
  card.dataset.level = t.level;
  document.querySelector("#fu-target-number").textContent = `${t.sent} / ${t.target}`;
  const boxes = Object.entries(t.by_mailbox || {}).map(([a, n]) => `${a.split("@")[0]} ${n}`).join(" · ");
  const words = { red: "Far from today's target", orange: "Getting there", yellow: "Almost there", green: "Target reached" };
  document.querySelector("#fu-target-note").textContent =
    `${words[t.level]}${t.left ? ` · ${t.left} more to go` : ""}${boxes ? ` · ${boxes}` : ""}. Follow-ups are not counted.`;
  document.querySelector("#fu-target-fill").style.width = `${Math.min(100, Math.round((t.sent / Math.max(t.target, 1)) * 100))}%`;
  const input = document.querySelector("#fu-target-input");
  if (document.activeElement !== input) input.value = t.target;
}

async function loadTarget(refresh = false) {
  renderTarget(await request(`/api/followups/target${refresh ? "?refresh=true" : ""}`));
}

document.querySelector("#fu-target-input").addEventListener("change", (event) => {
  const value = Number(event.target.value);
  if (!(value >= 1 && value <= 500)) return;
  fuDo(() => fuPatch({ daily_target: value }), `Daily target: ${value} new emails.`).then(() => loadTarget());
});

/* New lead: the sheet's own columns, written as a new row at the bottom of the sheet. */
const fuNative = (edit) => (edit ? Boolean(edit.native) : currentUser?.role !== "admin");    // a lead kept in Harvey, no sheet

async function openLeadForm(edit = null) {
  fu.editing = edit;                             // {row, values}: an existing sheet row, or null for a new lead
  const native = fuNative(edit);
  fu.native = native;
  document.querySelector("#fu-lead-title").textContent = edit ? (native ? "Edit lead" : `Edit lead · sheet row ${edit.row}`) : native ? "Add a lead" : "Add a lead to your sheet";
  document.querySelector("#fu-lead-save").textContent = edit ? "Save changes" : native ? "Add lead" : "Add to sheet";
  document.querySelector("#fu-lead-eyebrow").textContent = edit ? "EDIT LEAD" : "NEW LEAD";
  document.querySelector("#fu-lead-another").hidden = Boolean(edit);
  const dialog = document.querySelector("#fu-lead-dialog");
  const box = document.querySelector("#fu-lead-fields");
  showMessage("#fu-lead-message", "");
  document.querySelector("#fu-lead-message").hidden = true;
  if (!dialog.open) dialog.showModal();
  try {
    fu.form = await request(native ? "/api/followups/my-form" : "/api/followups/sheet/form");
  } catch (error) {
    box.innerHTML = `<p class="lh-warn">${escapeHtml(error.message)}</p>`;
    return;
  }
  document.querySelector("#fu-lead-sheet").textContent = native
    ? (edit ? "Add what you found or fix what changed." : "Fill in whatever you have; the email can wait. Then send your first email from Outlook: Harvey sees it and follows up for you.")
    : edit
    ? `Row ${edit.row} of your sheet "${fu.form.sheet}". Add what you found or fix what changed; empty a box to clear it in the sheet.`
    : `Same columns as your sheet "${fu.form.sheet}". Fill in whatever you have; the email can wait. It goes in as a new row at the bottom.`;
  box.innerHTML = fu.form.fields.map((f, i) => {
    const list = f.choices.length ? `<datalist id="fu-c${i}">${f.choices.map((c) => `<option value="${escapeHtml(c)}">`).join("")}</datalist>` : "";
    if (f.kind === "email" || f.kind === "phone") {
      const what = f.kind === "email" ? "email" : "number";
      return `<div class="fu-multi fu-wide" data-multi="${escapeHtml(f.header)}" data-kind="${f.kind}">
        <label>${escapeHtml(f.label)}</label>
        ${fuMultiRow(f.kind, true)}
        <button type="button" class="fu-multi-add">+ Add another ${what}</button></div>`;
    }
    if (/^job( ?type)?$/i.test(f.label.trim())) return fuJobSelect(f);
    if (f.kind === "list" && f.strict) {                   // the sheet's own drop-down: only its values
      return `<label>${escapeHtml(f.label)}<select data-header="${escapeHtml(f.header)}" class="fu-job">
        <option value="">Choose…</option>${f.choices.map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join("")}</select></label>`;
    }
    const value = f.kind === "date" ? fu.form.today : "";
    return `<label>${escapeHtml(f.label)}
      <input data-header="${escapeHtml(f.header)}" type="text" value="${escapeHtml(value)}" ${list ? `list="fu-c${i}"` : ""} autocomplete="off">${list}</label>`;
  }).join("");
  if (edit) fuFillLeadForm(box, edit.values || {});
  box.querySelector("input:not([value])")?.focus();
}

/* Edit: put the row's own values in the form. Several emails or numbers ("a / b") get a box each. */
function fuFillLeadForm(box, values) {
  box.querySelectorAll("[data-header]").forEach((input) => {
    const value = values[input.dataset.header] ?? "";
    if (input.tagName === "SELECT" && value && ![...input.options].some((o) => o.value === value)) {
      input.insertAdjacentHTML("beforeend", `<option value="${escapeHtml(value)}">◽ ${escapeHtml(value)}</option>`);
    }
    input.value = value;
  });
  box.querySelectorAll("[data-multi]").forEach((group) => {
    const parts = String(values[group.dataset.multi] ?? "").split(/\s*(?:\/|,|;|\n)\s*/).map((v) => v.trim()).filter(Boolean).slice(0, 5);
    const add = group.querySelector(".fu-multi-add");
    parts.forEach((part, n) => {
      if (n) add.insertAdjacentHTML("beforebegin", fuMultiRow(group.dataset.kind, false));
      group.querySelectorAll(".fu-multi-row input")[n].value = part;
    });
  });
}

/* Job type: a pick list, each with its own coloured dot. The sheet gets the plain name. */
const FU_JOB_TYPES = [
  ["Website", "🔵"], ["Shopify / E-commerce", "🟢"], ["Branding", "🟣"], ["Logo design", "🟠"],
  ["Graphic design", "🔴"], ["SEO", "🟡"], ["Social media marketing (SMM)", "🟤"], ["Paid ads (PPC)", "⚫"],
  ["UI/UX design", "🔷"], ["App development", "🟩"], ["Video editing", "🟥"], ["Content writing", "🟨"],
  ["Email marketing", "🟪"], ["Maintenance & support", "⚪"],
];

const FU_DOTS = ["🔵", "🟢", "🟣", "🟠", "🔴", "🟡", "🟤", "⚫", "🔷", "🟩", "🟥", "🟨", "🟪", "⚪"];

function fuJobSelect(f) {
  const option = (value, dot) => `<option value="${escapeHtml(value)}">${dot} ${escapeHtml(value)}</option>`;
  if (f.kind === "list" && f.strict) {                     // the sheet has its own Job list: use exactly that
    const dot = (name, n) => (FU_JOB_TYPES.find(([known]) => known.toLowerCase().startsWith(name.toLowerCase().split(/[ /]/)[0])) || [])[1] || FU_DOTS[n % FU_DOTS.length];
    return `<label>Job type
      <select data-header="${escapeHtml(f.header)}" class="fu-job">
        <option value="">Choose…</option>${f.choices.map((c, n) => option(c, dot(c, n))).join("")}
      </select></label>`;
  }
  const known = new Set(FU_JOB_TYPES.map(([name]) => name.toLowerCase()));
  const extra = f.choices.filter((c) => !known.has(c.toLowerCase()) &&
    !FU_JOB_TYPES.some(([name]) => name.toLowerCase().startsWith(c.toLowerCase())));
  return `<label>Job type
    <select data-header="${escapeHtml(f.header)}" class="fu-job">
      <option value="">Choose…</option>
      ${FU_JOB_TYPES.map(([name, dot]) => option(name, dot)).join("")}
      ${extra.map((c) => option(c, "◽")).join("")}
    </select></label>`;
}

function fuMultiRow(kind, first) {
  const hint = kind === "email" ? (first ? "name@company.com" : "another email") : (first ? "+1 555 123 4567" : "another number");
  return `<div class="fu-multi-row"><input type="${kind === "email" ? "email" : "tel"}" placeholder="${hint}" autocomplete="off"
>${first ? "" : '<button type="button" class="fu-multi-remove" aria-label="Remove">×</button>'}</div>`;
}

document.querySelector("#fu-lead-fields").addEventListener("click", (event) => {
  const add = event.target.closest(".fu-multi-add");
  if (add) {
    const group = add.closest(".fu-multi");
    if (group.querySelectorAll(".fu-multi-row").length >= 5) return;
    add.insertAdjacentHTML("beforebegin", fuMultiRow(group.dataset.kind, false));
    add.previousElementSibling.querySelector("input").focus();
    return;
  }
  const remove = event.target.closest(".fu-multi-remove");
  if (remove) remove.closest(".fu-multi-row").remove();
});

async function saveLead(keepOpen) {
  const form = document.querySelector("#fu-lead-form");
  if (!form.reportValidity()) return;
  const editing = fu.editing;
  const details = [...form.querySelectorAll("[data-header], [data-multi] input")]
    .filter((input) => !/^date$/i.test((input.dataset.header || "").trim()) && input.value.trim());
  if (!details.length && !editing) {
    showMessage("#fu-lead-message", "Fill in at least one detail: a name, company, phone, link or email.", true);
    return;
  }
  const values = {};
  form.querySelectorAll("[data-header]").forEach((input) => { if (input.value.trim() || editing) values[input.dataset.header] = input.value.trim(); });
  form.querySelectorAll("[data-multi]").forEach((group) => {      // several emails or numbers: "a / b", like the sheet
    const all = [...group.querySelectorAll("input")].map((input) => input.value.trim()).filter(Boolean);
    const unique = [...new Set(all.map((v) => (group.dataset.kind === "email" ? v.toLowerCase() : v)))];
    if (unique.length || editing) values[group.dataset.multi] = unique.join(" / ");
  });
  if (editing) {                                 // only what changed goes to the sheet
    Object.keys(values).forEach((h) => { if (values[h] === String(editing.values[h] ?? "").trim()) delete values[h]; });
    if (!Object.keys(values).length) { showMessage("#fu-lead-message", "Nothing changed yet.", true); return; }
  }
  const buttons = form.querySelectorAll("button");
  buttons.forEach((b) => { b.disabled = true; });
  try {
    if (editing) {
      const result = await request(fu.native ? `/api/followups/my-leads/${editing.leadId}` : `/api/followups/sheet/leads/${editing.row}`,
        { method: "PATCH", body: JSON.stringify({ values, expect: editing.values }) });
      document.querySelector("#fu-lead-dialog").close();
      fu.editing = null;
      if (typeof editing.done === "function") editing.done(result);
      else fuMessage(`Saved ${result.label} in row ${result.row} of your sheet.`);
      return;
    }
    const result = await request(fu.native ? "/api/followups/my-leads" : "/api/followups/sheet/leads", { method: "POST", body: JSON.stringify({ values }) });
    const where = fu.native ? "" : ` to row ${result.row} of your sheet`;
    if (keepOpen) {
      form.querySelectorAll("[data-header]").forEach((input) => { if (!/date/i.test(input.dataset.header)) input.value = ""; });
      form.querySelectorAll("select.fu-job").forEach((select) => { select.selectedIndex = 0; });
      form.querySelectorAll(".fu-multi").forEach((group) => {
        group.querySelectorAll(".fu-multi-row").forEach((row, n) => { if (n) row.remove(); else row.querySelector("input").value = ""; });
      });
      showMessage("#fu-lead-message", `Added ${result.label}${where}. Type the next one.`);
      form.querySelector("[data-header]:not([value])")?.focus();
    } else {
      document.querySelector("#fu-lead-dialog").close();
      fuMessage(`Added ${result.label}${where}.${result.email ? "" : " Follow-ups start once it has an email."}`);
      if (typeof loadSheetLeads === "function" && !document.querySelector("#sheet-leads-page").hidden) loadSheetLeads(true).catch(() => {});
    }
    loadFollowups().catch(() => {});
  } catch (error) {
    showMessage("#fu-lead-message", error.message, true);
  } finally {
    buttons.forEach((b) => { b.disabled = false; });
  }
}

document.querySelector("#fu-add-lead").addEventListener("click", () => { openLeadForm(); });
document.querySelector("#fu-lead-dialog").addEventListener("close", () => { fu.editing = null; });
document.querySelector("#fu-lead-form").addEventListener("submit", (event) => { event.preventDefault(); saveLead(false); });
document.querySelector("#fu-lead-another").addEventListener("click", () => saveLead(true));
document.querySelector("#fu-lead-close").addEventListener("click", () => document.querySelector("#fu-lead-dialog").close());

function dailyTiles(d, withGoals = true) {
  const tile = (label, value, note = "") => `<div><small>${label}</small><strong>${escapeHtml(String(value))}</strong>${note ? `<small class="muted">${escapeHtml(note)}</small>` : ""}</div>`;
  const boxes = Object.entries(d.yesterday_by_mailbox || {}).map(([a, n]) => `${a.split("@")[0]} ${n}`).join(" · ");
  const t = d.target;
  const g = d.goal;
  const month = g ? `<div><small>${escapeHtml(g.month_name)} leads (target)</small><strong class="lvl-${g.level}">${g.found} / ${g.target}</strong><small class="muted">${g.left ? `${g.per_day} a day for ${g.days_left} days` : "Target reached"}</small></div>` : "";
  const goal = t ? `<div><small>New lead emails today (target)</small><strong class="lvl-${t.level}">${t.sent} / ${t.target}</strong><small class="muted">${t.left ? `${t.left} more to send today` : "Target reached"}</small></div>` : "";
  return (withGoals ? month + goal : "") + tile("Emails sent yesterday", d.yesterday_sent, boxes) +
    tile("Follow-ups due today", d.due_today, (d.due_today_names || []).slice(0, 4).join(", ")) +
    tile("Waiting for your decision", d.waiting_total, `${d.waiting_followups} follow-ups · ${d.waiting_agents} agent requests`) +
    tile("Replies yesterday", d.replied_yesterday) +
    (d.approved_waiting ? tile("Approved, not sent yet", d.approved_waiting, d.agent_on ? "goes out in sending hours" : "turn the agent on to send") : "");
}

async function loadDaily() {
  const d = await request("/api/followups/daily");
  view("#fu-today").html = dailyTiles(d, false) + (d.problems?.length ? `<p class="lh-warn">${escapeHtml(d.problems.join(" "))}</p>` : "");
  const key = `harvey.daily.${d.date}`;
  if (!localStorage.getItem(key)) {
    localStorage.setItem(key, "1");
    const c = d.goal?.coach;
    const talk = c ? `<div class="hm-coach hm-coach-popup" data-mood="${escapeHtml(c.mood)}"><span class="hm-coach-mark" aria-hidden="true">H</span><div><p class="hm-coach-head">${escapeHtml(c.headline)}</p><ul>${c.lines.map((l) => `<li>${escapeHtml(l)}</li>`).join("")}</ul></div></div>` : "";
    document.querySelector("#fu-daily-body").innerHTML = `${talk}<div class="fu-today">${dailyTiles(d)}</div>`;
    const dialog = document.querySelector("#fu-daily");
    if (typeof dialog.showModal === "function" && !dialog.open) dialog.showModal();
  }
}

function renderFollowups() {
  const { settings: s, mailboxes, queue, leads } = fu.data;
  document.querySelector("#fu-state").textContent = s.enabled
    ? `Follow-ups are on · ${s.mode === "auto" ? "sending automatically" : "each one waits for your approval"}` : "Follow-ups are off";
  const admin = currentUser?.role === "admin";
  document.querySelector("#fu-last").textContent = !admin ? "Harvey checks your mailbox by itself; follow-ups for your leads wait here for your click."
    : s.last_run_at ? `Last check ${when(s.last_run_at)}: ${s.last_summary}` : "Not checked yet.";
  document.querySelector("#fu-enabled").checked = s.enabled;
  document.querySelector("#fu-mode").value = s.mode;
  document.querySelector("#fu-sheet-state").textContent = s.sheet_connected ? "CONNECTED" : "NOT CONNECTED";
  document.querySelector("#fu-sheet-state").className = `os-chip ${s.sheet_connected ? "ok" : ""}`;

  const waiting = queue.filter((q) => q.status === "waiting_approval");
  document.querySelector("#fu-waiting-count").textContent = waiting.length ? `${waiting.length}` : "";
  const typing = document.activeElement?.closest?.("#fu-queue");
  if (!typing) {
    view("#fu-queue").html = waiting.length ? waiting.map((q) => `
      <article class="fu-item" data-fu-item="${q.id}">
        <div class="lh-row"><strong>${escapeHtml(q.name || q.to_email)}</strong><small class="muted">${escapeHtml(q.company || "")} · follow-up ${q.step} · Reply all to ${escapeHtml(q.to_all || q.to_email)}${q.cc_all ? ` · cc ${escapeHtml(q.cc_all)}` : ""} · from ${escapeHtml(q.from_name ? `${q.from_name} <${q.mailbox}>` : q.mailbox || "")}</small></div>
        <input name="subject" value="${escapeHtml(q.subject)}" maxlength="200" aria-label="Subject">
        <textarea name="body" maxlength="8000" aria-label="Message">${escapeHtml(q.body)}</textarea>
        <div class="lh-row"><button type="button" class="button primary" data-fu-act="approve">Approve and send</button>
          <button type="button" class="button quiet" data-fu-act="skip">Skip</button></div>
      </article>`).join("") : '<p class="empty-state">Nothing waiting.</p>';
  }
  const approved = queue.filter((q) => q.status === "approved");
  document.querySelector("#fu-approved-card").hidden = !approved.length;
  document.querySelector("#fu-approved-count").textContent = approved.length ? `${approved.length}` : "";
  if (approved.length) {
    document.querySelector("#fu-approved-note").textContent = "These were approved but could not go out yet (for example today's limit was reached). Press Send now to try again.";
    view("#fu-approved").html = approved.map((q) => `
      <article class="fu-item fu-approved" data-fu-item="${q.id}">
        <div class="lh-row"><strong>${escapeHtml(q.name || q.company || q.to_email)}</strong><small class="muted">${escapeHtml(q.company || "")} · follow-up ${q.step} · to ${escapeHtml(q.to_all || q.to_email)}${q.cc_all ? ` · cc ${escapeHtml(q.cc_all)}` : ""} · from ${escapeHtml(q.mailbox || "")}</small></div>
        <div class="lh-row"><small>${escapeHtml(q.subject)}</small>
          <button type="button" class="button primary" data-fu-now="${q.id}">Send now</button></div>
      </article>`).join("");
  }
  const failed = queue.filter((q) => q.status === "failed").slice(0, 5);
  if (failed.length) fuMessage(`Could not send: ${failed.map((q) => `${q.to_email} (${q.error})`).join("; ")}`, true);

  view("#fu-leads").html = leads.length ? leads.map((l) => `<tr>
      <td><strong>${escapeHtml(l.name || l.company || l.email)}</strong><br><small>${escapeHtml(l.email || "no email yet")}${l.company ? ` · ${escapeHtml(l.company)}` : ""}</small></td>
      <td><small>${escapeHtml(l.from_name || "")}${l.mailbox ? `<br>${escapeHtml(l.mailbox)}` : ""}</small></td>
      <td>${l.sent_count || 0}</td><td>${l.last_sent_at ? when(l.last_sent_at) : "—"}</td>
      <td>${l.next_at ? when(l.next_at) : "—"}</td><td>${fuChip(l.state)}</td>
      <td>${["waiting", "due", "new", "not_emailed"].includes(l.state) ? `<button type="button" class="button quiet" data-fu-stop="${l.id}">Stop</button>` : ""}</td></tr>`).join("")
    : `<tr><td colspan="7" class="muted">${admin ? "No leads yet. Connect your sheet below." : "No leads yet. Add one with + New lead on the Dashboard."}</td></tr>`;

  view("#fu-mailboxes").html = mailboxes.length ? mailboxes.map((m) => `<li><span><strong>${escapeHtml(m.address)}</strong>
      <small class="muted">${m.status === "error" ? escapeHtml(m.last_error) : m.enabled ? "connected" : "switched off"}${admin && m.owner_id ? ` · ${escapeHtml(m.owner_name || m.owner_email || "staff")}` : ""}${m.has_signature ? " · own signature" : ""}</small></span>
      <span class="lh-row"><button type="button" class="button quiet" data-fu-sig="${m.id}">Signature</button>
      <button type="button" class="button quiet" data-fu-box="${m.id}" data-on="${m.enabled ? 0 : 1}">${m.enabled ? "Switch off" : "Switch on"}</button></span>
      <div class="fu-sig-edit" data-fu-sig-box="${m.id}" hidden><div class="fu-signature" contenteditable="true" data-signature></div>
        <button type="button" class="button primary" data-fu-sig-save="${m.id}">Save signature</button></div></li>`).join("")
    : '<li class="muted">No mailbox yet. Add the address you send your first emails from (the one in your Outlook).</li>';

  const form = document.querySelector("#fu-settings-form");
  if (admin && !form.contains(document.activeElement)) {
    s.waits.forEach((h, i) => { if (form.elements[`w${i + 1}`]) form.elements[`w${i + 1}`].value = h; });
    for (const key of ["send_start_hour", "send_end_hour", "daily_cap", "every_minutes"]) form.elements[key].value = s[key];
    s.templates.forEach((t, i) => { if (form.elements[`t${i + 1}`]) form.elements[`t${i + 1}`].value = t; });
    document.querySelector("#fu-sheet-form").elements.sheet_tab.value = s.sheet_tab || "";
  }
}

async function fuDo(work, success) {
  try {
    await work();
    if (success) fuMessage(success);
    await loadFollowups();
  } catch (error) {
    fuMessage(error.message, true);
  }
}

const fuPatch = (body) => request("/api/followups/settings", { method: "PATCH", body: JSON.stringify(body) });

document.querySelectorAll('[data-page-nav="followups"]').forEach((button) => button.addEventListener("click", () => {
  loadFollowups().catch((error) => fuMessage(error.message, true));
  clearInterval(fu.timer);
  fu.timer = setInterval(() => {
    if (pageViews.followups.hidden) { clearInterval(fu.timer); return; }
    loadFollowups().catch(() => {});
  }, 15000);
}));

document.querySelector("#fu-enabled").addEventListener("change", (event) =>
  fuDo(() => fuPatch({ enabled: event.target.checked }), event.target.checked ? "Follow-up agent is on." : "Follow-up agent is off."));
document.querySelector("#fu-mode").addEventListener("change", (event) => {
  if (event.target.value === "auto" && !window.confirm("Send follow-ups automatically, without asking you each time?")) {
    event.target.value = "approve";
    return;
  }
  fuDo(() => fuPatch({ mode: event.target.value }), "Saved.");
});
document.querySelector("#fu-run").addEventListener("click", () =>
  fuDo(() => request("/api/followups/run", { method: "POST" }), "Quill is checking your leads now. Results appear here in a minute."));

document.querySelector("#fu-queue").addEventListener("click", async (event) => {
  const act = event.target.closest("[data-fu-act]")?.dataset.fuAct;
  const card = event.target.closest("[data-fu-item]");
  if (!act || !card) return;
  const id = card.dataset.fuItem;
  if (act === "skip") return fuDo(() => request(`/api/followups/queue/${id}/skip`, { method: "POST" }), "Skipped.");
  event.target.disabled = true;
  await fuDo(async () => {
    await request(`/api/followups/queue/${id}`, { method: "PATCH", body: JSON.stringify({
      subject: card.querySelector('[name="subject"]').value, body: card.querySelector('[name="body"]').value }) });
    const item = await request(`/api/followups/queue/${id}/approve`, { method: "POST" });
    fuMessage(item.status === "sent" ? `Sent to ${item.to_all || item.to_email}. It shows in your Outlook Sent folder in about a minute.`
      : `Approved, but not sent: ${item.error || `${item.mailbox || "the mailbox"} may have reached today's limit`}. It is under "Approved, waiting to send".`, item.status !== "sent");
  });
});

function fuWhenLocal(at) {
  const now = new Date();
  const time = at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  if (at - now < 60000) return "on the next check, within a few minutes";
  const tomorrow = new Date(now); tomorrow.setDate(now.getDate() + 1);
  if (at.toDateString() === now.toDateString()) return `today at ${time}`;
  if (at.toDateString() === tomorrow.toDateString()) return `tomorrow at ${time}`;
  return `${at.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" })} at ${time}`;
}

document.querySelector("#fu-approved").addEventListener("click", async (event) => {
  const id = event.target.closest("[data-fu-now]")?.dataset.fuNow;
  if (!id) return;
  event.target.disabled = true;
  await fuDo(async () => {
    const item = await request(`/api/followups/queue/${id}/approve?now=true`, { method: "POST" });
    fuMessage(item.status === "sent" ? `Sent to ${item.to_all || item.to_email}. It is in your Outlook Sent folder in about a minute.`
      : `Not sent: ${item.error || "try again"}`, item.status !== "sent");
  });
});

document.querySelector("#fu-leads").addEventListener("click", (event) => {
  const id = event.target.closest("[data-fu-stop]")?.dataset.fuStop;
  if (id && window.confirm("Stop following up with this lead?")) fuDo(() => request(`/api/followups/leads/${id}/stop`, { method: "POST" }), "Stopped.");
});

document.querySelector("#fu-mailboxes").addEventListener("click", (event) => {
  const sig = event.target.closest("[data-fu-sig]")?.dataset.fuSig;
  if (sig) { const box = document.querySelector(`[data-fu-sig-box="${sig}"]`); box.hidden = !box.hidden; box.querySelector("[data-signature]").focus(); return; }
  const save = event.target.closest("[data-fu-sig-save]")?.dataset.fuSigSave;
  if (save) {
    const html = document.querySelector(`[data-fu-sig-box="${save}"] [data-signature]`).innerHTML.trim();
    fuDo(() => request(`/api/followups/mailboxes/${save}`, { method: "PATCH", body: JSON.stringify({ signature_html: html }) }),
      html ? "Signature saved: follow-ups from this mailbox end with it." : "Signature cleared: Harvey uses the Outlook one on this PC, if any.");
    return;
  }
  const button = event.target.closest("[data-fu-box]");
  if (button) fuDo(() => request(`/api/followups/mailboxes/${button.dataset.fuBox}`, { method: "PATCH", body: JSON.stringify({ enabled: button.dataset.on === "1" }) }), "Saved.");
});

document.querySelector("#fu-mailbox-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const f = event.target.elements;
  const body = { address: f.address.value.trim(), password: f.password.value, sender_name: f.sender_name.value.trim(),
    imap_host: f.imap_host.value.trim(), imap_port: Number(f.imap_port.value) || 993,
    smtp_host: f.smtp_host.value.trim(), smtp_port: Number(f.smtp_port.value) || 465 };
  const signature = event.target.querySelector("[data-signature]");
  if (signature && signature.innerHTML.trim()) body.signature_html = signature.innerHTML.trim();
  fuMessage("Finding the mail server and signing in…");
  fuDo(async () => {
    await request("/api/followups/mailboxes", { method: "POST", body: JSON.stringify(body) });
    event.target.reset();
    if (signature) signature.innerHTML = "";
  }, `${body.address} connected. What you send from it now shows up in Harvey.`);
});

document.querySelector("#fu-script").addEventListener("click", async () => {
  try {
    const { script } = await request("/api/followups/sheet/script", { method: "POST" });
    await navigator.clipboard.writeText(script);
    fuMessage("Script copied. Paste it in Apps Script, save, then deploy it as a Web app.");
  } catch (error) {
    fuMessage(error.message, true);
  }
});

document.querySelector("#fu-sheet-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const f = event.target.elements;
  fuMessage("Reading your sheet…");
  fuDo(async () => {
    await fuPatch({ sheet_tab: f.sheet_tab.value.trim() });
    if (f.url.value.trim()) {
      const r = await request("/api/followups/sheet", { method: "POST", body: JSON.stringify({ url: f.url.value.trim() }) });
      document.querySelector("#fu-sheet-info").textContent =
        `Connected to "${r.sheet}": ${r.leads} leads with an email out of ${r.rows} rows. Columns: email = ${r.columns.email}, name = ${r.columns.name || "—"}, company = ${r.columns.company || "—"}.`;
      f.url.value = "";
    }
  }, "Sheet saved.");
});

document.querySelector("#fu-settings-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const f = event.target.elements;
  const waits = ["w1", "w2", "w3"].map((k) => Number(f[k].value)).filter((n) => n > 0);
  const templates = ["t1", "t2", "t3"].map((k) => f[k].value.trim()).filter(Boolean);
  fuDo(() => fuPatch({ waits, templates, send_start_hour: Number(f.send_start_hour.value), send_end_hour: Number(f.send_end_hour.value),
    daily_cap: Number(f.daily_cap.value), every_minutes: Number(f.every_minutes.value) }), "Saved.");
});


/* Live: every 45 seconds Harvey looks at what is new in the Sent folders, so an email sent from Outlook
 * updates the lead and today's count without waiting for the follow-up round. */
async function fuLive() {
  if (document.hidden || !currentUser) return;
  const r = await request("/api/followups/live");
  if (!r.new_emails && !(r.updated || []).length) return;
  if (r.target) renderTarget(r.target);
  const who = (r.updated || []).slice(0, 3).join(", ");
  const said = r.new_emails ? `${r.new_emails} new email${r.new_emails > 1 ? "s" : ""} sent${r.target ? ` · today ${r.target.sent}/${r.target.target}` : ""}` : "";
  const text = [said, who && `updated: ${who}`].filter(Boolean).join(" — ");
  if (!pageViews.home.hidden) { loadHome().catch(() => {}); fuMessage(`Harvey saw it: ${text}`); }
  if (!pageViews.followups.hidden) { loadFollowups().catch(() => {}); fuMessage(`Harvey saw it: ${text}`); }
  if (pageViews["sheet-leads"] && !pageViews["sheet-leads"].hidden && typeof loadSheetLeads === "function") {
    loadSheetLeads(true).catch(() => {}); showMessage("#sl-message", `Harvey saw it: ${text}`);
  } else if (typeof sl !== "undefined") { sl.data = null; }
}
setInterval(() => { fuLive().catch(() => {}); }, 45000);
setTimeout(() => { fuLive().catch(() => {}); }, 8000);
