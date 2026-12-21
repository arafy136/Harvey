/* Leads page: every lead in the Google Sheet, with what Harvey knows of its emails.
 * Loaded after followups.js; reuses request(), escapeHtml(), showMessage(), view(), fuChip() and FU_JOB_TYPES. */

pageViews["sheet-leads"] = document.querySelector("#sheet-leads-page");

const sl = { data: null, by: "added", range: "month", day: "", q: "", state: "", open: new Set(), view: "table", boardQ: "" };
const SL_STATES = { ...fuStates, no_email: ["No email in sheet", "warn"], not_checked: ["Not checked yet", ""] };

function slChip(key) {
  const [text, tone] = SL_STATES[key] || [key, ""];
  return `<span class="os-chip ${tone}">${escapeHtml(text.toUpperCase())}</span>`;
}

const slUtc = (t) => new Date(`${String(t).replace(" ", "T")}Z`);
const slDayKey = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const slLocal = (key) => { const [y, m, d] = key.split("-").map(Number); return new Date(y, m - 1, d); };
const slShowDay = (key) => slLocal(key).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
const slShowTime = (t) => slUtc(t).toLocaleString(undefined, { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });

/* The days a range covers, as [first, last] day keys (inclusive); null for everything. */
function slSpan() {
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const shift = (n) => { const d = new Date(today); d.setDate(d.getDate() + n); return d; };
  switch (sl.range) {
    case "today": return [slDayKey(today), slDayKey(today)];
    case "yesterday": return [slDayKey(shift(-1)), slDayKey(shift(-1))];
    case "week": { const back = (today.getDay() + 6) % 7; return [slDayKey(shift(-back)), slDayKey(today)]; }
    case "7days": return [slDayKey(shift(-6)), slDayKey(today)];
    case "month": return [slDayKey(new Date(today.getFullYear(), today.getMonth(), 1)), slDayKey(today)];
    case "lastmonth": return [slDayKey(new Date(today.getFullYear(), today.getMonth() - 1, 1)),
                              slDayKey(new Date(today.getFullYear(), today.getMonth(), 0))];
    case "day": return sl.day ? [sl.day, sl.day] : null;
    default: return null;
  }
}

const slIn = (key, span) => !span || (key && key >= span[0] && key <= span[1]);
const slEmailsIn = (lead, span) => lead.emails.filter((e) => slIn(slDayKey(slUtc(e.at)), span));

function slText(lead) {
  return [...Object.values(lead.values), ...lead.emails_found, lead.mailbox].join(" ").toLowerCase();
}

function slPick(lead, pattern) {
  const key = Object.keys(lead.values).find((h) => pattern.test(h.trim()));
  return key ? lead.values[key] : "";
}

function slJobDot(job) {
  if (!job) return "";
  const first = job.toLowerCase().split(/[ /]/)[0];
  const hit = FU_JOB_TYPES.find(([name]) => name.toLowerCase().startsWith(first));
  return `${hit ? hit[1] : "◽"} ${escapeHtml(job)}`;
}

function slLink(url, label) {
  if (!/^https?:\/\//i.test(url || "")) return "";
  return `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${label}</a>`;
}

function renderSheetLeads() {
  const d = sl.data;
  if (!d) return;
  const span = slSpan();
  const q = sl.q.trim().toLowerCase();
  const rows = d.leads.filter((lead) => {
    if (sl.state && lead.state !== sl.state) return false;
    if (q && !slText(lead).includes(q)) return false;
    return sl.by === "added" ? slIn(lead.date, span) : slEmailsIn(lead, span).length > 0;
  });
  const sent = d.leads.flatMap((lead) => slEmailsIn(lead, span));
  const added = d.leads.filter((lead) => slIn(lead.date, span)).length;
  const firsts = sent.filter((e) => e.kind === "First email").length;
  const label = span ? (span[0] === span[1] ? slShowDay(span[0]) : `${slShowDay(span[0])} – ${slShowDay(span[1])}`) : "All time";
  view("#sl-summary").html = `
    <div><small>${escapeHtml(label)}</small><strong>${added}</strong><small class="muted">leads added to the sheet</small></div>
    <div><small>Emails sent</small><strong>${sent.length}</strong><small class="muted">${firsts} first · ${sent.length - firsts} follow-ups</small></div>
    <div><small>Replied</small><strong>${d.leads.filter((l) => l.replied_at && slIn(slDayKey(slUtc(l.replied_at)), span)).length}</strong><small class="muted">in this period</small></div>
    <div><small>Showing</small><strong>${rows.length}</strong><small class="muted">of ${d.leads.length} leads</small></div>`;

  const body = rows.map((lead) => {
    const company = slPick(lead, /^company|business/i);
    const client = slPick(lead, /client name|^name$|contact name/i);
    const job = slPick(lead, /^job( ?type)?$/i);
    const phone = slPick(lead, /contact|phone|mobile|whatsapp/i);
    const post = slPick(lead, /job ?post|post link/i);
    const site = slPick(lead, /web ?site/i);
    const shown = sl.by === "emailed" ? slEmailsIn(lead, span) : lead.emails;
    const emails = shown.length ? shown.map((e) => `<li><b>${escapeHtml(e.kind)}</b> · ${escapeHtml(slShowTime(e.at))}<small class="muted"> · ${escapeHtml(e.mailbox)}</small></li>`).join("")
      : `<li class="muted">${lead.state === "no_email" ? "No email address yet" : "No email found in the mailboxes"}</li>`;
    const open = sl.open.has(lead.row);
    const details = open ? `<tr class="sl-detail"><td colspan="7"><dl>${Object.entries(lead.values).filter(([, v]) => v)
      .map(([h, v]) => `<div><dt>${escapeHtml(h)}</dt><dd>${/^https?:\/\//i.test(v) ? slLink(v, escapeHtml(v.length > 70 ? `${v.slice(0, 70)}…` : v)) : escapeHtml(v)}</dd></div>`).join("")}
      <div><dt>Sheet row</dt><dd>${lead.row} · <button type="button" class="sl-edit-link" data-sl-edit="${lead.row}">Edit this lead</button></dd></div>${lead.subject ? `<div><dt>Thread</dt><dd>${escapeHtml(lead.subject)}</dd></div>` : ""}
      ${lead.stop_reason ? `<div><dt>Why stopped</dt><dd>${escapeHtml(lead.stop_reason)}</dd></div>` : ""}</dl></td></tr>` : "";
    return `<tr class="sl-row${open ? " open" : ""}" data-sl-row="${lead.row}">
      <td class="sl-date">${lead.date ? escapeHtml(slShowDay(lead.date)) : "—"}</td>
      <td><strong>${escapeHtml(company || client || lead.emails_found[0] || "—")}</strong>${company && client ? `<small class="muted">${escapeHtml(client)}</small>` : ""}
        <span class="sl-links">${slLink(post, "Job post ↗")}${slLink(site, "Website ↗")}</span></td>
      <td>${slJobDot(job) || '<span class="muted">—</span>'}</td>
      <td>${lead.emails_found.map((e) => `<div>${escapeHtml(e)}</div>`).join("") || '<span class="muted">no email</span>'}${phone ? `<small class="muted">${escapeHtml(phone)}</small>` : ""}</td>
      <td><ul class="sl-emails">${emails}</ul></td>
      <td>${slChip(lead.state)}${lead.next_at ? `<small class="muted">next ${escapeHtml(slShowTime(lead.next_at))}</small>` : ""}</td>
      <td class="sl-more"><button type="button" class="sl-edit" data-sl-edit="${lead.row}" title="Edit this lead" aria-label="Edit ${escapeHtml(company || client || "lead")}">✎</button>${open ? "▾" : "▸"}</td></tr>${details}`;
  }).join("");
  view("#sl-body").html = body || `<tr><td colspan="7" class="empty-state">No leads ${sl.by === "added" ? "added" : "emailed"} in this period.
    ${sl.range !== "all" || sl.q || sl.state ? `<button type="button" class="button quiet" style="margin-left:8px" data-sl-all>Show all ${d.leads.length} leads</button>` : ""}</td></tr>`;
  document.querySelector("#sl-read").textContent = `Sheet "${d.sheet}" · read ${slShowTime(d.read_at)}`;
  document.querySelectorAll("[data-sl-range]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.slRange === sl.range)));
  document.querySelectorAll("[data-sl-by]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.slBy === sl.by)));
}

async function loadSheetLeads(refresh = false) {
  sl.data = await request(`/api/followups/all-leads${refresh ? "?refresh=true" : ""}`);
  renderSheetLeads();
  renderBoard();
}

/* Deal board: a lead that replies lands in the first column; the owner drags it on from there. */

function slName(lead) {
  const company = slPick(lead, /^company|business/i);
  const client = slPick(lead, /client name|^name$|contact name/i);
  return { company, client, title: company || client || lead.emails_found[0] || `Row ${lead.row}` };
}

function slAgo(t) {
  if (!t) return "";
  const days = Math.floor((Date.now() - slUtc(t)) / 86400000);
  return days <= 0 ? "today" : days === 1 ? "yesterday" : `${days} days ago`;
}

function renderBoard() {
  const d = sl.data;
  if (!d) return;
  const stages = d.stages || [];
  const on = d.leads.filter((l) => l.stage && l.lead_id);
  document.querySelector("#sl-board-count").textContent = on.length ? String(on.length) : "";
  const q = sl.boardQ.trim().toLowerCase();
  const shown = on.filter((l) => !q || slText(l).includes(q));
  view("#sl-board").html = stages.map((st) => {
    const cards = shown.filter((l) => l.stage === st.key)
      .sort((a, b) => String(b.stage_at || b.replied_at || "").localeCompare(String(a.stage_at || a.replied_at || "")));
    return `<section class="sl-col sl-col-${st.key}" data-sl-col="${st.key}" aria-label="${escapeHtml(st.label)}">
      <header><span class="sl-col-title">${escapeHtml(st.label)}</span><b>${cards.length}</b></header>
      <div class="sl-col-body">${cards.map((l) => slCard(l, stages)).join("") || '<p class="sl-col-empty">Drop a lead here</p>'}</div>
    </section>`;
  }).join("");
  const per = Object.fromEntries(stages.map((st) => [st.key, on.filter((l) => l.stage === st.key).length]));
  const open = on.length - (per.won || 0) - (per.lost || 0) - (per.elsewhere || 0);
  view("#sl-board-stats").html = on.length
    ? `<span>On the board<b>${on.length}</b></span><span>Open deals<b>${open}</b></span><span>Want Upwork / other channel<b>${per.elsewhere || 0}</b></span><span>Calls booked<b>${per.call || 0}</b></span><span>Proposals out<b>${per.proposal || 0}</b></span><span>Won<b>${per.won || 0}</b></span>`
    : "<span>Nobody has replied yet. Replies land here by themselves.</span>";
  const off = d.leads.filter((l) => l.lead_id && !l.stage).map((l) => [l.lead_id, slName(l).title]);
  document.querySelector("#sl-board-add").innerHTML = '<option value="">Choose a lead…</option>' +
    off.map(([id, title]) => `<option value="${id}">${escapeHtml(title)}</option>`).join("");
}

function slCard(lead, stages) {
  const { company, client, title } = slName(lead);
  const job = slPick(lead, /^job( ?type)?$/i);
  const site = slPick(lead, /web ?site/i);
  const post = slPick(lead, /job ?post|post link/i);
  const last = lead.emails[lead.emails.length - 1];
  return `<article class="sl-card" draggable="true" data-sl-card="${lead.lead_id}">
    <div class="sl-card-top"><strong>${escapeHtml(title)}</strong>${slJobDot(job) ? `<span class="sl-card-job">${slJobDot(job)}</span>` : ""}</div>
    <div class="sl-card-who">${company && client ? `<span>${escapeHtml(client)}</span>` : ""}${lead.emails_found[0] ? `<span>${escapeHtml(lead.emails_found[0])}</span>` : ""}</div>
    ${lead.subject ? `<div class="sl-card-thread" title="${escapeHtml(lead.subject)}">✉ ${escapeHtml(lead.subject)}</div>` : ""}
    <div class="sl-card-when">${[lead.replied_at ? `Replied ${escapeHtml(slAgo(lead.replied_at))}` : "", lead.stage_at && lead.stage !== "replied" ? `moved here ${escapeHtml(slAgo(lead.stage_at))}` : "", last ? `last email ${escapeHtml(slShowTime(last.at))}` : ""].filter(Boolean).join(" · ")}</div>
    ${lead.stage_note ? `<p class="sl-card-note">${escapeHtml(lead.stage_note)}</p>` : ""}
    ${slLink(post, "") || slLink(site, "") ? `<span class="sl-links">${slLink(post, "Job post ↗")}${slLink(site, "Website ↗")}</span>` : ""}
    <div class="sl-card-actions">
      <select data-sl-move="${lead.lead_id}" aria-label="Move ${escapeHtml(title)}">
        ${stages.map((st) => `<option value="${st.key}"${st.key === lead.stage ? " selected" : ""}>${escapeHtml(st.label)}</option>`).join("")}
        <option value="">Take off the board</option></select>
      <button type="button" class="button quiet" data-sl-note="${lead.lead_id}">${lead.stage_note ? "Edit note" : "Add note"}</button>
    </div>
    <div class="sl-note-edit" data-sl-note-box="${lead.lead_id}" hidden>
      <textarea maxlength="500" placeholder="What did they say? Next step?">${escapeHtml(lead.stage_note || "")}</textarea>
      <button type="button" class="button primary" data-sl-note-save="${lead.lead_id}">Save note</button>
    </div>
  </article>`;
}

async function slMove(leadId, stage, note) {
  const lead = sl.data.leads.find((l) => l.lead_id === Number(leadId));
  const before = lead ? { stage: lead.stage, stage_note: lead.stage_note } : null;
  if (lead) { if (stage !== undefined) lead.stage = stage; if (note !== undefined) lead.stage_note = note; renderBoard(); }
  try {
    const body = { stage: stage !== undefined ? stage : lead.stage };
    if (note !== undefined) body.note = note;
    const saved = await request(`/api/followups/leads/${leadId}/stage`, { method: "PATCH", body: JSON.stringify(body) });
    if (lead) Object.assign(lead, { stage: saved.stage, stage_at: saved.stage_at, stage_note: saved.stage_note || "", state: saved.state, replied_at: saved.replied_at });
    renderBoard();
    renderSheetLeads();
    const label = (sl.data.stages.find((s) => s.key === saved.stage) || {}).label;
    slMessage(note !== undefined && stage === undefined ? "Note saved." : label ? `${lead ? slName(lead).title : "Lead"} → ${label}.` : "Taken off the board.");
  } catch (error) {
    if (lead && before) { Object.assign(lead, before); renderBoard(); }
    slMessage(error.message, true);
  }
}

function slShowView(name) {
  sl.view = name;
  document.querySelector("#sl-table-view").hidden = name !== "table";
  document.querySelector("#sl-board-view").hidden = name !== "board";
  document.querySelector("#sheet-leads-page").classList.toggle("sl-board-mode", name === "board");
  document.querySelectorAll("[data-sl-view]").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.slView === name)));
}

document.querySelectorAll("[data-sl-view]").forEach((b) => b.addEventListener("click", () => { slShowView(b.dataset.slView); renderBoard(); }));
document.querySelector("#sl-board-search").addEventListener("input", (e) => { sl.boardQ = e.target.value; renderBoard(); });
document.querySelector("#sl-board-refresh").addEventListener("click", () => loadSheetLeads(true).then(() => slMessage("Read again.")).catch((e) => slMessage(e.message, true)));
document.querySelector("#sl-board-add").addEventListener("change", (e) => {
  const id = e.target.value;
  if (id) slMove(id, "replied");
});
const slBoard = document.querySelector("#sl-board");
slBoard.addEventListener("change", (e) => {
  const id = e.target.closest("[data-sl-move]")?.dataset.slMove;
  if (id) slMove(id, e.target.value);
});
slBoard.addEventListener("click", (e) => {
  const noteId = e.target.closest("[data-sl-note]")?.dataset.slNote;
  if (noteId) {
    const box = slBoard.querySelector(`[data-sl-note-box="${noteId}"]`);
    box.hidden = !box.hidden;
    if (!box.hidden) box.querySelector("textarea").focus();
    return;
  }
  const saveId = e.target.closest("[data-sl-note-save]")?.dataset.slNoteSave;
  if (saveId) slMove(saveId, undefined, slBoard.querySelector(`[data-sl-note-box="${saveId}"] textarea`).value.trim());
});
slBoard.addEventListener("click", (e) => {
  if (e.target.closest("select, button, a, textarea, input, .sl-note-edit")) return;
  const card = e.target.closest("[data-sl-card]");
  if (card) slOpenBrief(Number(card.dataset.slCard));
});

// The conversation panel: Harvey's summary of the whole thread, then every email in it.
const slBriefDialog = document.querySelector("#sl-brief");
const slBriefState = { id: null, timer: null, open: {} };
const SL_MOOD = { warm: ["Warm", "ok"], neutral: ["Neutral", "info"], cooling: ["Cooling off", "warn"], cold: ["Cold", "bad"] };

function slOpenBrief(leadId, refresh = false) {
  const lead = sl.data.leads.find((l) => l.lead_id === leadId);
  const name = lead ? slName(lead) : { title: "Lead", client: "" };
  if (slBriefState.id !== leadId) slBriefState.open = {};
  slBriefState.id = leadId;
  document.querySelector("#sl-brief-title").textContent = name.title;
  document.querySelector("#sl-brief-sub").textContent = [name.company && name.client ? name.client : "", lead?.emails_found?.[0] || ""].filter(Boolean).join(" · ");
  if (!slBriefDialog.open) {
    document.querySelector("#sl-brief-body").innerHTML = `<p class="sl-brief-wait">Opening the conversation…</p>`;
    slBriefDialog.showModal();
  }
  slLoadBrief(refresh);
}

async function slLoadBrief(refresh = false) {
  clearTimeout(slBriefState.timer);
  const id = slBriefState.id;
  try {
    const data = await request(`/api/followups/leads/${id}/brief${refresh ? "?refresh=true" : ""}`);
    if (id !== slBriefState.id || !slBriefDialog.open) return;
    slRenderBrief(data);
    if (data.job && data.job.step) slBriefState.timer = setTimeout(() => slLoadBrief(), 4000);
  } catch (error) {
    document.querySelector("#sl-brief-body").innerHTML = `<p class="form-message error">${escapeHtml(error.message)}</p>`;
  }
}

function slList(title, items) {
  return items && items.length ? `<section class="sl-brief-sec"><h4>${title}</h4><ul>${items.map((x) => `<li>${escapeHtml(x)}</li>`).join("")}</ul></section>` : "";
}

function slRenderBrief(d) {
  const s = d.summary, job = d.job || {};
  const working = job.step === "emails" ? "Reading the mailboxes for new emails…" : job.step === "ai" ? "Harvey's local AI is reading the thread and writing the summary. This takes a minute or two…" : "";
  const mood = s ? SL_MOOD[s.mood] || SL_MOOD.neutral : null;
  const theirs = d.messages.filter((m) => m.side === "them").length;
  const summary = s ? `
    <div class="sl-brief-summary">
      <div class="sl-brief-headline"><span class="os-chip ${mood[1]}">${mood[0]}</span><p>${escapeHtml(s.headline)}</p></div>
      ${s.next_step ? `<div class="sl-brief-next"><small>NEXT STEP</small><p>${escapeHtml(s.next_step)}</p></div>` : ""}
      ${slList("What happened", s.story)}
      <div class="sl-brief-grid">${slList("What they want", s.they_want)}${slList("What we offered", s.we_promised)}</div>
      ${slList("Still open", s.open_questions)}
      <p class="sl-brief-foot">${s.stale ? "A newer email came in since this summary. " : ""}Written ${escapeHtml(slAgo(s.written_at))} by the local AI from ${s.emails} emails. It can miss things: the emails below are the record.</p>
    </div>` : working ? "" : `<p class="sl-brief-wait">No summary yet.</p>`;
  const mails = d.messages.slice().reverse().map((m, i) => {
    const key = m.key || String(i);
    const open = slBriefState.open[key] ?? i === 0;
    return `<article class="sl-mail ${m.side}${open ? " open" : ""}" data-sl-mail="${escapeHtml(key)}">
      <button type="button" class="sl-mail-head" data-sl-mail-toggle="${escapeHtml(key)}">
        <span class="sl-mail-who">${m.side === "us" ? `You · ${escapeHtml(m.mailbox)}` : escapeHtml(m.from || m.from_address)}</span>
        <span class="sl-mail-when">${escapeHtml(slShowTime(m.at))}</span>
        <span class="sl-mail-peek">${escapeHtml((m.text || m.subject || "").slice(0, 140))}</span>
      </button>
      <div class="sl-mail-text">${escapeHtml(m.text || "(This email had no text Harvey could read.)")}</div>
    </article>`;
  }).join("");
  document.querySelector("#sl-brief-body").innerHTML = `
    <div class="sl-brief-bar">
      <span>${d.messages.length} emails · ${theirs} from them${d.read_at ? ` · checked ${escapeHtml(slAgo(d.read_at))}` : ""}</span>
      <button type="button" class="button quiet" data-sl-brief-refresh ${job.step ? "disabled" : ""}>Rewrite summary</button>
    </div>
    ${working ? `<p class="sl-brief-wait busy">${working}</p>` : ""}
    ${job.error ? `<p class="form-message error">${escapeHtml(job.error)}</p>` : ""}
    ${summary}
    ${d.messages.length ? `<h4 class="sl-brief-mails-title">The emails, newest first</h4><div class="sl-mails">${mails}</div>` : working ? "" : `<p class="sl-brief-wait">No emails with this lead were found yet.</p>`}`;
}

slBriefDialog.addEventListener("click", (e) => {
  if (e.target === slBriefDialog || e.target.closest("[data-sl-brief-close]")) { slBriefDialog.close(); return; }
  if (e.target.closest("[data-sl-brief-refresh]")) { slLoadBrief(true); return; }
  const key = e.target.closest("[data-sl-mail-toggle]")?.dataset.slMailToggle;
  if (key) {
    const box = e.target.closest(".sl-mail");
    box.classList.toggle("open");
    slBriefState.open[key] = box.classList.contains("open");
  }
});
slBriefDialog.addEventListener("close", () => { clearTimeout(slBriefState.timer); slBriefState.id = null; });

slBoard.addEventListener("dragstart", (e) => {
  const card = e.target.closest("[data-sl-card]");
  if (!card) return;
  e.dataTransfer.setData("text/plain", card.dataset.slCard);
  e.dataTransfer.effectAllowed = "move";
  card.classList.add("dragging");
});
slBoard.addEventListener("dragend", (e) => e.target.closest?.("[data-sl-card]")?.classList.remove("dragging"));
slBoard.addEventListener("dragover", (e) => {
  const col = e.target.closest("[data-sl-col]");
  if (!col) return;
  e.preventDefault();
  slBoard.querySelectorAll(".sl-col.over").forEach((c) => c !== col && c.classList.remove("over"));
  col.classList.add("over");
});
slBoard.addEventListener("dragleave", (e) => {
  const col = e.target.closest("[data-sl-col]");
  if (col && !col.contains(e.relatedTarget)) col.classList.remove("over");
});
slBoard.addEventListener("drop", (e) => {
  const col = e.target.closest("[data-sl-col]");
  if (!col) return;
  e.preventDefault();
  col.classList.remove("over");
  const id = e.dataTransfer.getData("text/plain");
  const lead = sl.data.leads.find((l) => l.lead_id === Number(id));
  if (id && lead && lead.stage !== col.dataset.slCol) slMove(id, col.dataset.slCol);
});

const slMessage = (text, isError = false) => showMessage("#sl-message", text, isError);

document.querySelectorAll("[data-sl-range]").forEach((b) => b.addEventListener("click", () => {
  sl.range = b.dataset.slRange; sl.day = ""; document.querySelector("#sl-day").value = ""; renderSheetLeads();
}));
document.querySelectorAll("[data-sl-by]").forEach((b) => b.addEventListener("click", () => { sl.by = b.dataset.slBy; renderSheetLeads(); }));
document.querySelector("#sl-day").addEventListener("change", (e) => { sl.day = e.target.value; sl.range = e.target.value ? "day" : "all"; renderSheetLeads(); });
document.querySelector("#sl-search").addEventListener("input", (e) => { sl.q = e.target.value; renderSheetLeads(); });
document.querySelector("#sl-state").addEventListener("change", (e) => { sl.state = e.target.value; renderSheetLeads(); });
document.querySelector("#sl-refresh").addEventListener("click", () => loadSheetLeads(true).then(() => slMessage("Read the sheet again.")).catch((e) => slMessage(e.message, true)));
document.querySelector("#sl-body").addEventListener("click", (e) => {
  if (e.target.closest("a")) return;
  if (e.target.closest("[data-sl-all]")) {
    Object.assign(sl, { range: "all", day: "", q: "", state: "" });
    document.querySelector("#sl-day").value = ""; document.querySelector("#sl-search").value = ""; document.querySelector("#sl-state").value = "";
    renderSheetLeads();
    return;
  }
  const edit = e.target.closest("[data-sl-edit]");
  if (edit) {
    const lead = sl.data.leads.find((l) => l.row === Number(edit.dataset.slEdit));
    if (lead) {
      openLeadForm({ row: lead.row, values: lead.values, done: (result) => {
        slMessage(`Saved ${result.label} in row ${result.row} of your sheet.${result.email && lead.state === "no_email" ? " Follow-ups can start now that it has an email." : ""}`);
        loadSheetLeads(true).catch((error) => slMessage(error.message, true));
      } });
    }
    return;
  }
  const row = e.target.closest("[data-sl-row]");
  if (!row) return;
  const n = Number(row.dataset.slRow);
  sl.open.has(n) ? sl.open.delete(n) : sl.open.add(n);
  renderSheetLeads();
});
document.querySelector("#sl-state").innerHTML = '<option value="">All statuses</option>' +
  Object.entries(SL_STATES).map(([k, [t]]) => `<option value="${k}">${escapeHtml(t)}</option>`).join("");

document.querySelectorAll('[data-page-nav="sheet-leads"]').forEach((button) => button.addEventListener("click", () => {
  loadSheetLeads().catch((error) => slMessage(error.message, true));
}));
