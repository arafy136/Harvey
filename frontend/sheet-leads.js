/* Leads page: every lead in the Google Sheet, with what Harvey knows of its emails.
 * Loaded after followups.js; reuses request(), escapeHtml(), showMessage(), view(), fuChip() and FU_JOB_TYPES. */

pageViews["sheet-leads"] = document.querySelector("#sheet-leads-page");

const sl = { data: null, by: "added", range: "month", day: "", q: "", state: "", open: new Set(), view: "table", boardQ: "", who: "" };
const slKey = (lead) => (lead.row != null ? String(lead.row) : `h${lead.lead_id}`);       // sheet row, or a Harvey-only lead
const SL_STATES = { ...fuStates, no_email: ["No email yet", "warn"], not_checked: ["Not checked yet", ""] };

function slChip(key) {
  const [text, tone] = SL_STATES[key] || [key, ""];
  return `<span class="os-chip ${tone}">${escapeHtml(text.charAt(0).toUpperCase() + text.slice(1))}</span>`;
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
    if (sl.who && (sl.who === "owner" ? lead.owner_id : String(lead.owner_id) !== sl.who && String(lead.assigned_to) !== sl.who)) return false;
    if (sl.state && lead.state !== sl.state) return false;
    if (q && !slText(lead).includes(q)) return false;
    return sl.by === "added" ? slIn(lead.date, span) : slEmailsIn(lead, span).length > 0;
  });
  const sent = d.leads.flatMap((lead) => slEmailsIn(lead, span));
  const added = d.leads.filter((lead) => slIn(lead.date, span)).length;
  const firsts = sent.filter((e) => e.kind === "First email").length;
  const label = span ? (span[0] === span[1] ? slShowDay(span[0]) : `${slShowDay(span[0])} – ${slShowDay(span[1])}`) : "All time";
  view("#sl-summary").html = `
    <div><small>${escapeHtml(label)}</small><strong>${added}</strong><small class="muted">leads added</small></div>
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
    const key = slKey(lead);
    const open = sl.open.has(key);
    const who = lead.owner_name ? `<small class="sl-who" title="Added by">${escapeHtml(lead.owner_name)}</small>` : "";
    const details = open ? `<tr class="sl-detail"><td colspan="7"><dl>${Object.entries(lead.values).filter(([, v]) => v)
      .map(([h, v]) => `<div><dt>${escapeHtml(h)}</dt><dd>${/^https?:\/\//i.test(v) ? slLink(v, escapeHtml(v.length > 70 ? `${v.slice(0, 70)}…` : v)) : escapeHtml(v)}</dd></div>`).join("")}
      <div><dt>${lead.native ? "Added in Harvey" : "Sheet row"}</dt><dd>${lead.native ? escapeHtml(lead.owner_name || "") : lead.row} · <button type="button" class="sl-edit-link" data-sl-edit="${key}">Edit this lead</button></dd></div>${lead.subject ? `<div><dt>Thread</dt><dd>${escapeHtml(lead.subject)}</dd></div>` : ""}
      ${lead.stop_reason ? `<div><dt>Why stopped</dt><dd>${escapeHtml(lead.stop_reason)}</dd></div>` : ""}</dl></td></tr>` : "";
    return `<tr class="sl-row${open ? " open" : ""}" data-sl-row="${key}">
      <td class="sl-date">${lead.date ? escapeHtml(slShowDay(lead.date)) : "—"}</td>
      <td><strong>${escapeHtml(company || client || lead.emails_found[0] || "—")}</strong>${company && client ? `<small class="muted">${escapeHtml(client)}</small>` : ""}
        <span class="sl-links">${slLink(post, "Job post ↗")}${slLink(site, "Website ↗")}</span>${who}</td>
      <td>${slJobDot(job) || '<span class="muted">—</span>'}</td>
      <td>${lead.emails_found.map((e) => `<div>${escapeHtml(e)}</div>`).join("") || '<span class="muted">no email</span>'}${phone ? `<small class="muted">${escapeHtml(phone)}</small>` : ""}</td>
      <td><ul class="sl-emails">${emails}</ul></td>
      <td>${slChip(lead.state)}${lead.next_at ? `<small class="muted">next ${escapeHtml(slShowTime(lead.next_at))}${lead.away_until ? "<br>on holiday until then" : ""}</small>` : ""}</td>
      <td class="sl-more"><button type="button" class="sl-edit" data-sl-edit="${key}" title="Edit this lead" aria-label="Edit ${escapeHtml(company || client || "lead")}">✎</button>${open ? "▾" : "▸"}</td></tr>${details}`;
  }).join("");
  view("#sl-body").html = body || `<tr><td colspan="7" class="empty-state">No leads ${sl.by === "added" ? "added" : "emailed"} in this period.
    ${sl.range !== "all" || sl.q || sl.state ? `<button type="button" class="button quiet" style="margin-left:8px" data-sl-all>Show all ${d.leads.length} leads</button>` : ""}</td></tr>`;
  document.querySelector("#sl-read").textContent = d.sheet ? `Sheet "${d.sheet}" · read ${slShowTime(d.read_at)}` : `Read ${slShowTime(d.read_at)}`;
  const whoSelect = document.querySelector("#sl-who");
  if (whoSelect) {
    whoSelect.innerHTML = `<option value="">Everyone</option><option value="owner">My sheet</option>` +
      (d.team || []).filter((p) => p.role !== "admin").map((p) => `<option value="${p.id}">${escapeHtml(p.name)}</option>`).join("");
    whoSelect.value = sl.who;
  }
  document.querySelectorAll("[data-sl-range]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.slRange === sl.range)));
  document.querySelectorAll("[data-sl-by]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.slBy === sl.by)));
}

const slIsSales = () => currentUser?.role === "sales";
const slIsAdmin = () => currentUser?.role === "admin";

async function loadSheetLeads(refresh = false) {
  slApplyRole();
  const q = refresh ? "?refresh=true" : "";
  sl.data = await request(slIsAdmin() ? `/api/followups/all-leads${q}` : `/api/followups/board${q}`);
  if (!slIsAdmin() && sl.view === "team") slShowView("table");
  renderSheetLeads();
  renderBoard();
}

function slApplyRole() {
  const admin = slIsAdmin();
  document.querySelectorAll("#sheet-leads-page [data-admin-only]").forEach((el) => { el.hidden = !admin; });
  document.querySelector("#sheet-leads-page").classList.toggle("sl-staff", !admin);
  slWords(document.querySelector("#sheet-leads-page .page-header p.muted"), admin,
    "Your leads, with what Harvey found in your mailbox: the first email, each follow-up, replies and what comes next. An email you send from Outlook shows up here within a minute.");
  slWords(document.querySelector("#sl-refresh"), admin, "Refresh");
}

/* The owner's wording or the staff wording, whoever signed in last (no reload between them). */
function slWords(el, admin, staffText) {
  if (!el) return;
  if (el.dataset.ownerText === undefined) el.dataset.ownerText = el.textContent;
  el.textContent = admin ? el.dataset.ownerText : staffText;
}

function slPerson(id) {
  return (sl.data?.team || []).find((p) => p.id === id);
}

function slInitials(name) {
  return String(name || "?").split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join("");
}

function slMeetingBadge(at) {
  if (!at) return "";
  const when = slUtc(at), late = when < Date.now();
  const soon = !late && when - Date.now() < 36 * 3600000;
  return `<span class="sl-badge ${late ? "late" : soon ? "soon" : ""}" title="Next meeting">📅 ${escapeHtml(slShowTime(at))}</span>`;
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

function slStages() {
  const all = sl.data?.stages || [];
  const order = sl.data?.column_order || [];
  return [...order.map((k) => all.find((s) => s.key === k)).filter(Boolean), ...all.filter((s) => !order.includes(s.key))];
}

const slCardSort = (a, b) => {
  const pa = a.board_pos ?? -1, pb = b.board_pos ?? -1;                 // new cards on top, then the order you set
  return pa !== pb ? pa - pb : String(b.stage_at || b.replied_at || "").localeCompare(String(a.stage_at || a.replied_at || ""));
};

function renderBoard() {
  const d = sl.data;
  if (!d) return;
  const stages = slStages();
  const on = d.leads.filter((l) => l.stage && l.lead_id);
  document.querySelector("#sl-board-count").textContent = on.length ? String(on.length) : "";
  const q = sl.boardQ.trim().toLowerCase();
  const who = sl.person || "";
  const shown = on.filter((l) => (!q || slText(l).includes(q))
    && (!who || (who === "none" ? !l.assigned_to : l.assigned_to === Number(who))));
  const personSelect = document.querySelector("#sl-board-person");
  personSelect.innerHTML = `<option value="">Everyone</option><option value="none">Nobody yet</option>` +
    (d.team || []).map((p) => `<option value="${p.id}">${escapeHtml(p.name)}</option>`).join("");
  personSelect.value = who;
  view("#sl-board").html = stages.map((st) => {
    const cards = shown.filter((l) => l.stage === st.key).sort(slCardSort);
    return `<section class="sl-col sl-col-${st.key}" data-sl-col="${st.key}" aria-label="${escapeHtml(st.label)}">
      <header draggable="true" data-sl-col-drag="${st.key}" title="Drag to move this list"><span class="sl-col-title"><i class="sl-grip" aria-hidden="true">⋮⋮</i>${escapeHtml(st.label)}</span><b>${cards.length}</b></header>
      <div class="sl-col-body">${cards.map((l) => slCard(l, stages)).join("") || '<p class="sl-col-empty">Drop a lead here</p>'}</div>
    </section>`;
  }).join("");
  const per = Object.fromEntries(stages.map((st) => [st.key, on.filter((l) => l.stage === st.key).length]));
  const open = on.length - (per.won || 0) - (per.lost || 0) - (per.elsewhere || 0);
  view("#sl-board-stats").html = on.length
    ? `<span>On the board<b>${on.length}</b></span><span>Open deals<b>${open}</b></span><span>Want Upwork / other channel<b>${per.elsewhere || 0}</b></span><span>Calls booked<b>${per.call || 0}</b></span><span>Proposals out<b>${per.proposal || 0}</b></span><span>Won<b>${per.won || 0}</b></span>`
    : slIsAdmin() ? "<span>Nobody has replied yet. Replies land here by themselves.</span>" : "<span>No leads have been given to you yet.</span>";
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
    <div class="sl-card-meta">
      ${slMeetingBadge(lead.next_meeting_at)}
      ${lead.comments ? `<span class="sl-badge" title="Notes">💬 ${lead.comments}</span>` : ""}
      ${lead.assigned_to && slPerson(lead.assigned_to) ? `<span class="sl-avatar" title="${escapeHtml(slPerson(lead.assigned_to).name)}">${escapeHtml(slInitials(slPerson(lead.assigned_to).name))}</span>` : ""}
    </div>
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
  if (name === "team" && !slIsAdmin()) name = "table";
  sl.view = name;
  document.querySelector("#sl-table-view").hidden = name !== "table";
  document.querySelector("#sl-board-view").hidden = name !== "board";
  document.querySelector("#sl-team-view").hidden = name !== "team";
  if (name === "team") slLoadTeam();
  document.querySelector("#sheet-leads-page").classList.toggle("sl-board-mode", name === "board");
  document.querySelectorAll("[data-sl-view]").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.slView === name)));
}

document.querySelectorAll("[data-sl-view]").forEach((b) => b.addEventListener("click", () => { slShowView(b.dataset.slView); renderBoard(); }));
document.querySelector("#sl-board-search").addEventListener("input", (e) => { sl.boardQ = e.target.value; renderBoard(); });
document.querySelector("#sl-board-person").addEventListener("change", (e) => { sl.person = e.target.value; renderBoard(); });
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

// The conversation panel: who works it, the next meeting, the team's notes, Harvey's summary, then every email.
function slLocalInput(at) {
  if (!at) return "";
  const d = slUtc(at), pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

const SL_KIND = { comment: "Comment", plan: "Plan", meeting: "Meeting", stage: "Moved", assign: "Assigned" };

function slDealBox(d) {
  const team = d.team || [];
  const person = team.find((p) => p.id === d.assigned_to);
  const assign = slIsAdmin()
    ? `<select data-sl-assign>${[`<option value="">Nobody yet</option>`, ...team.map((p) => `<option value="${p.id}"${p.id === d.assigned_to ? " selected" : ""}>${escapeHtml(p.name)}${p.role === "admin" ? " (you)" : ""}</option>`)].join("")}</select>`
    : `<strong>${escapeHtml(person ? person.name : "You")}</strong>`;
  const stages = slStages();
  const notes = (d.activity || []).map((a) => `
    <li class="sl-act ${a.kind}">
      <span class="sl-avatar small">${escapeHtml(slInitials(a.author))}</span>
      <div><p class="sl-act-head"><b>${escapeHtml(a.author)}</b> <span class="sl-act-kind">${SL_KIND[a.kind] || a.kind}</span> <span class="muted">${escapeHtml(slShowTime(a.at))}</span>
        ${["comment", "plan"].includes(a.kind) && (slIsAdmin() || a.user_id === currentUser?.id) ? `<button type="button" class="sl-act-del" data-sl-act-del="${a.id}" title="Delete">×</button>` : ""}</p>
        <p class="sl-act-text">${escapeHtml(a.text)}</p></div>
    </li>`).join("");
  return `
    <section class="sl-deal">
      <div class="sl-deal-row">
        <label>Works this lead ${assign}</label>
        <label>Stage <select data-sl-brief-stage>${stages.map((st) => `<option value="${st.key}"${st.key === d.stage ? " selected" : ""}>${escapeHtml(st.label)}</option>`).join("")}</select></label>
      </div>
      <div class="sl-meet">
        <p class="sl-deal-title">📅 Next meeting ${d.next_meeting_at ? `<span class="sl-badge ${slUtc(d.next_meeting_at) < Date.now() ? "late" : "soon"}">${escapeHtml(slShowTime(d.next_meeting_at))}</span>` : `<span class="muted">none booked</span>`}</p>
        <div class="sl-meet-form">
          <input type="datetime-local" data-sl-meet-at value="${slLocalInput(d.next_meeting_at)}">
          <input type="text" data-sl-meet-note maxlength="300" placeholder="Zoom / call / where, and what it's about" value="${escapeHtml(d.next_meeting_note || "")}">
          <button type="button" class="button primary" data-sl-meet-save>Save</button>
          ${d.next_meeting_at ? `<button type="button" class="button quiet" data-sl-meet-clear>Clear</button>` : ""}
        </div>
      </div>
      <div class="sl-notes">
        <p class="sl-deal-title">Notes and plans</p>
        <div class="sl-compose">
          <textarea data-sl-act-text maxlength="2000" placeholder="What did you talk about? What's the plan?"></textarea>
          <div class="sl-compose-row">
            <div class="sl-kind" role="radiogroup">
              <label><input type="radio" name="sl-kind" value="comment" checked> Comment</label>
              <label><input type="radio" name="sl-kind" value="plan"> Plan</label>
            </div>
            <button type="button" class="button primary" data-sl-act-add>Add</button>
          </div>
        </div>
        ${notes ? `<ul class="sl-acts">${notes}</ul>` : `<p class="muted sl-acts-empty">No notes yet. Write what happened on calls or WhatsApp: the summary reads these too.</p>`}
      </div>
    </section>`;
}

async function slBriefAction(path, options, done) {
  try {
    await request(path, options);
    slMessage(done);
    loadSheetLeads().catch(() => {});
    slLoadBrief();
  } catch (error) {
    slMessage(error.message, true);
    const box = document.querySelector("#sl-brief-body");
    box.insertAdjacentHTML("afterbegin", `<p class="form-message error">${escapeHtml(error.message)}</p>`);
  }
}

// The conversation panel: Harvey's summary of the whole thread, then every email in it.
const slBriefDialog = document.querySelector("#sl-brief");
const slBriefState = { id: null, timer: null, open: {} };
const SL_MOOD = { warm: ["Warm", "ok"], neutral: ["Neutral", "info"], cooling: ["Cooling off", "warn"], cold: ["Cold", "bad"] };

/* Copy to the clipboard; where the page may not (the desktop window), copy the old way. */
async function slCopyText(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch { /* try the old way */ }
  const box = document.createElement("textarea");
  box.value = text;
  box.setAttribute("readonly", "");
  box.style.cssText = "position:fixed;top:0;left:0;opacity:0";
  (slBriefDialog.open ? slBriefDialog : document.body).appendChild(box);
  box.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch { ok = false; }
  box.remove();
  return ok;
}

/* Everything needed to reach the lead, at the top of the panel: each with a copy button. */
function slContactStrip(lead) {
  const split = (v) => String(v || "").split(/\s*(?:\/|,|;|\n)\s*/).map((x) => x.trim()).filter(Boolean);
  const phoneCol = Object.keys(lead.values || {}).find((h) => /contact|phone|mobile|whats ?app|cell/i.test(h) && !/name|person/i.test(h));
  const phones = phoneCol ? split(lead.values[phoneCol]).filter((p) => /\d{5,}/.test(p.replace(/\D/g, ""))) : [];
  const site = slPick(lead, /web ?site/i), post = slPick(lead, /job ?post|post link/i);
  const item = (icon, label, value, href) => `<div class="sl-contact">
      <span class="sl-contact-icon" aria-hidden="true">${icon}</span>
      ${href ? `<a href="${escapeHtml(href)}" ${/^https?:/i.test(href) ? 'target="_blank" rel="noopener noreferrer"' : ""}>${escapeHtml(value)}</a>` : `<span>${escapeHtml(value)}</span>`}
      <button type="button" class="sl-copy" data-sl-copy="${escapeHtml(value)}" title="Copy ${escapeHtml(label)}">Copy</button></div>`;
  const parts = [
    ...lead.emails_found.map((e) => item("✉", "email", e, `mailto:${e}`)),
    ...phones.map((p) => item("☎", "number", p, `tel:${p.replace(/[^\d+]/g, "")}`)),
  ];
  if (site && /^https?:\/\//i.test(site)) parts.push(item("🌐", "website", site, site));
  if (post && /^https?:\/\//i.test(post)) parts.push(item("📄", "job post", post, post));
  if (lead.lead_id && pageAllowed("decision-makers")) parts.push(`<div class="sl-contact"><button type="button" class="sl-copy" data-dm-lead="lead:${lead.lead_id}">Find decision maker</button></div>`);
  if (!lead.emails_found.length && !phones.length) parts.unshift('<div class="sl-contact muted">No email or number saved for this lead yet.</div>');
  return parts.join("");
}

function slOpenBrief(leadId, refresh = false) {
  const lead = sl.data.leads.find((l) => l.lead_id === leadId);
  const name = lead ? slName(lead) : { title: "Lead", client: "" };
  if (slBriefState.id !== leadId) slBriefState.open = {};
  slBriefState.id = leadId;
  document.querySelector("#sl-brief-title").textContent = name.title;
  document.querySelector("#sl-brief-sub").textContent = name.company && name.client ? name.client : "";
  document.querySelector("#sl-brief-contact").innerHTML = lead ? slContactStrip(lead) : "";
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
  const working = job.step === "emails" ? "Reading the mailboxes for new emails…" : job.step === "ai" ? "Harvey's AI is reading the emails and your notes and writing the summary…" : "";
  const mood = s ? SL_MOOD[s.mood] || SL_MOOD.neutral : null;
  const theirs = d.messages.filter((m) => m.side === "them").length;
  const summary = s ? `
    <div class="sl-brief-summary">
      <div class="sl-brief-headline"><span class="os-chip ${mood[1]}">${mood[0]}</span><p>${escapeHtml(s.headline)}</p></div>
      ${s.next_step ? `<div class="sl-brief-next"><small>Next step</small><p>${escapeHtml(s.next_step)}</p></div>` : ""}
      ${slList("What happened", s.story)}
      <div class="sl-brief-grid">${slList("What they want", s.they_want)}${slList("What we offered", s.we_promised)}</div>
      ${slList("Still open", s.open_questions)}
      <p class="sl-brief-foot">${s.stale ? "Something new came in since this summary. " : ""}Written ${escapeHtml(slAgo(s.written_at))} by ${escapeHtml(s.model || "the AI")} from ${s.emails} emails${s.notes ? ` and ${s.notes} notes` : ""}. It can miss things: the emails and notes are the record.</p>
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
  document.querySelector("#sl-brief-body").innerHTML = slDealBox(d) + `
    <div class="sl-brief-bar">
      <span>${d.messages.length} emails · ${theirs} from them${d.read_at ? ` · checked ${escapeHtml(slAgo(d.read_at))}` : ""}</span>
      <button type="button" class="button quiet" data-sl-brief-refresh ${job.step ? "disabled" : ""}>Rewrite summary</button>
    </div>
    ${working ? `<p class="sl-brief-wait busy">${working}</p>` : ""}
    ${job.error ? `<p class="form-message error">${escapeHtml(job.error)}</p>` : ""}
    ${summary}
    ${d.messages.length ? `<h4 class="sl-brief-mails-title">The emails, newest first</h4><div class="sl-mails">${mails}</div>` : working ? "" : `<p class="sl-brief-wait">No emails with this lead were found yet.</p>`}`;
}

slBriefDialog.addEventListener("change", (e) => {
  const id = slBriefState.id;
  if (e.target.matches("[data-sl-assign]")) {
    slBriefAction(`/api/followups/leads/${id}/assign`, { method: "PATCH", body: JSON.stringify({ user_id: e.target.value ? Number(e.target.value) : null }) },
      e.target.value ? `Given to ${e.target.selectedOptions[0].textContent}.` : "Taken back.");
  } else if (e.target.matches("[data-sl-brief-stage]")) {
    slBriefAction(`/api/followups/leads/${id}/stage`, { method: "PATCH", body: JSON.stringify({ stage: e.target.value }) }, "Moved.");
  }
});

// Close on the dark backdrop only when the press started there too: selecting text and letting go
// outside the panel must not close it.
let slPressOnBackdrop = false;
slBriefDialog.addEventListener("mousedown", (e) => { slPressOnBackdrop = e.target === slBriefDialog; });
slBriefDialog.addEventListener("click", (e) => {
  const copy = e.target.closest("[data-sl-copy]");
  if (copy) {
    slCopyText(copy.dataset.slCopy).then((ok) => {
      copy.textContent = ok ? "Copied" : "Select it";
      setTimeout(() => { copy.textContent = "Copy"; }, 1400);
    });
    return;
  }
  if (e.target.closest("[data-sl-brief-close]") || (e.target === slBriefDialog && slPressOnBackdrop && !String(window.getSelection())))
    { slBriefDialog.close(); return; }
  const id = slBriefState.id;
  if (e.target.closest("[data-sl-act-add]")) {
    const text = slBriefDialog.querySelector("[data-sl-act-text]").value.trim();
    if (!text) return;
    const kind = slBriefDialog.querySelector('input[name="sl-kind"]:checked').value;
    slBriefAction(`/api/followups/leads/${id}/activity`, { method: "POST", body: JSON.stringify({ kind, text }) }, kind === "plan" ? "Plan saved." : "Comment saved.");
    return;
  }
  const del = e.target.closest("[data-sl-act-del]")?.dataset.slActDel;
  if (del) { slBriefAction(`/api/followups/activity/${del}`, { method: "DELETE" }, "Note deleted."); return; }
  if (e.target.closest("[data-sl-meet-save]")) {
    const value = slBriefDialog.querySelector("[data-sl-meet-at]").value;
    if (!value) { slMessage("Pick the meeting's date and time first.", true); return; }
    const at = new Date(value).toISOString().slice(0, 19).replace("T", " ");
    const note = slBriefDialog.querySelector("[data-sl-meet-note]").value.trim();
    slBriefAction(`/api/followups/leads/${id}/meeting`, { method: "PUT", body: JSON.stringify({ at, note }) }, "Meeting saved.");
    return;
  }
  if (e.target.closest("[data-sl-meet-clear]")) {
    slBriefAction(`/api/followups/leads/${id}/meeting`, { method: "PUT", body: JSON.stringify({ at: "", note: "" }) }, "Meeting cleared.");
    return;
  }
  if (e.target.closest("[data-sl-brief-refresh]")) { slLoadBrief(true); return; }
  const key = e.target.closest("[data-sl-mail-toggle]")?.dataset.slMailToggle;
  if (key) {
    const box = e.target.closest(".sl-mail");
    box.classList.toggle("open");
    slBriefState.open[key] = box.classList.contains("open");
  }
});
slBriefDialog.addEventListener("close", () => { clearTimeout(slBriefState.timer); slBriefState.id = null; });

// Dragging: a card to another place (any list, any position), or a whole list by its header.
const slDrag = { kind: "", id: "" };
slBoard.addEventListener("dragstart", (e) => {
  const head = e.target.closest?.("[data-sl-col-drag]");
  if (head && !e.target.closest("[data-sl-card]")) {
    Object.assign(slDrag, { kind: "col", id: head.dataset.slColDrag });
    e.dataTransfer.setData("text/plain", `col:${slDrag.id}`);
    e.dataTransfer.effectAllowed = "move";
    head.closest(".sl-col").classList.add("dragging-col");
    return;
  }
  const card = e.target.closest("[data-sl-card]");
  if (!card) return;
  Object.assign(slDrag, { kind: "card", id: card.dataset.slCard });
  e.dataTransfer.setData("text/plain", card.dataset.slCard);
  e.dataTransfer.effectAllowed = "move";
  card.classList.add("dragging");
});
slBoard.addEventListener("dragend", () => {
  slBoard.querySelectorAll(".dragging, .dragging-col, .over, .sl-drop-before").forEach((el) => el.classList.remove("dragging", "dragging-col", "over", "sl-drop-before"));
  slDrag.kind = "";
});

function slCardAfter(col, y) {
  // the card the dropped one goes above (null: at the bottom)
  return [...col.querySelectorAll("[data-sl-card]:not(.dragging)")].find((card) => {
    const box = card.getBoundingClientRect();
    return y < box.top + box.height / 2;
  }) || null;
}

slBoard.addEventListener("dragover", (e) => {
  const col = e.target.closest("[data-sl-col]");
  if (!col) return;
  e.preventDefault();
  slBoard.querySelectorAll(".sl-col.over").forEach((c) => c !== col && c.classList.remove("over"));
  col.classList.add("over");
  slBoard.querySelectorAll(".sl-drop-before").forEach((el) => el.classList.remove("sl-drop-before"));
  if (slDrag.kind === "card") slCardAfter(col, e.clientY)?.classList.add("sl-drop-before");
});
slBoard.addEventListener("dragleave", (e) => {
  const col = e.target.closest("[data-sl-col]");
  if (col && !col.contains(e.relatedTarget)) col.classList.remove("over");
});
slBoard.addEventListener("drop", async (e) => {
  const col = e.target.closest("[data-sl-col]");
  if (!col) return;
  e.preventDefault();
  col.classList.remove("over");
  const target = col.dataset.slCol;
  if (slDrag.kind === "col") {                         // a whole list moved: the order is this person's own
    const keys = slStages().map((s) => s.key).filter((k) => k !== slDrag.id);
    const box = col.getBoundingClientRect();
    const at = keys.indexOf(target) + (e.clientX > box.left + box.width / 2 ? 1 : 0);
    keys.splice(Math.max(at, 0), 0, slDrag.id);
    sl.data.column_order = keys;
    renderBoard();
    try { await request("/api/followups/board/columns", { method: "PUT", body: JSON.stringify({ columns: keys }) }); }
    catch (error) { slMessage(error.message, true); }
    return;
  }
  const id = Number(e.dataTransfer.getData("text/plain"));
  const lead = sl.data.leads.find((l) => l.lead_id === id);
  if (!lead) return;
  const before = slCardAfter(col, e.clientY);
  const order = [...col.querySelectorAll("[data-sl-card]")].map((c) => Number(c.dataset.slCard)).filter((x) => x !== id);
  const at = before ? order.indexOf(Number(before.dataset.slCard)) : order.length;
  order.splice(at < 0 ? order.length : at, 0, id);
  order.forEach((leadId, i) => { const l = sl.data.leads.find((x) => x.lead_id === leadId); if (l) l.board_pos = i; });
  const moved = lead.stage !== target;
  if (moved) await slMove(id, target);
  else renderBoard();
  try { await request("/api/followups/board/order", { method: "PUT", body: JSON.stringify({ lead_ids: order }) }); }
  catch (error) { slMessage(error.message, true); }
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
    const lead = sl.data.leads.find((l) => slKey(l) === edit.dataset.slEdit);
    if (lead) {
      openLeadForm({ row: lead.row, leadId: lead.lead_id, native: Boolean(lead.native), values: lead.values, done: (result) => {
        slMessage(`Saved ${result.label}${lead.native ? "" : ` in row ${result.row} of your sheet`}.${result.email && lead.state === "no_email" ? " Follow-ups can start now that it has an email." : ""}`);
        loadSheetLeads(true).catch((error) => slMessage(error.message, true));
      } });
    }
    return;
  }
  const row = e.target.closest("[data-sl-row]");
  if (!row || String(window.getSelection()).trim()) return;          // selecting text to copy: leave the row as it is
  const n = row.dataset.slRow;
  sl.open.has(n) ? sl.open.delete(n) : sl.open.add(n);
  renderSheetLeads();
});
document.querySelector("#sl-state").innerHTML = '<option value="">All statuses</option>' +
  Object.entries(SL_STATES).map(([k, [t]]) => `<option value="${k}">${escapeHtml(t)}</option>`).join("");

document.querySelectorAll('[data-page-nav="sheet-leads"]').forEach((button) => button.addEventListener("click", () => {
  loadSheetLeads().catch((error) => slMessage(error.message, true));
}));

// Team: staff accounts the owner creates, and who works which leads.
async function slLoadTeam() {
  const box = document.querySelector("#sl-team-rows");
  try {
    const [users, stats] = await Promise.all([request("/auth/users"), request("/api/followups/team/stats").catch(() => ({ people: [] }))]);
    const byId = Object.fromEntries((stats.people || []).map((p) => [p.id, p]));
    slRenderStats(stats);
    const counts = {};
    (sl.data?.leads || []).forEach((l) => { if (l.assigned_to) counts[l.assigned_to] = (counts[l.assigned_to] || 0) + 1; });
    box.innerHTML = users.map((u) => {
      const me = u.id === currentUser?.id;
      const name = u.name || u.email.split("@")[0];
      return `<article class="sl-member ${u.account_status}">
        <span class="sl-avatar">${escapeHtml(slInitials(name))}</span>
        <div class="sl-member-who"><strong>${escapeHtml(name)}${me ? " (you)" : ""}</strong><small>${escapeHtml(u.email)}</small></div>
        <span class="os-chip ${u.role === "sales" ? "info" : u.role === "admin" ? "ok" : ""}">${escapeHtml(u.role)}</span>
        <span class="sl-member-leads">${byId[u.id]?.mailboxes?.length ? `✉ ${escapeHtml(byId[u.id].mailboxes.join(", "))}` : u.role === "sales" ? '<span class="muted">no mailbox yet</span>' : ""}</span>
        ${me ? "" : `<div class="sl-member-actions">
          <button type="button" class="button quiet" data-sl-u-rename="${u.id}">Rename</button>
          <button type="button" class="button quiet" data-sl-u-pass="${u.id}">New password</button>
          <button type="button" class="button quiet" data-sl-u-active="${u.id}" data-on="${u.account_status === "active" ? "0" : "1"}">${u.account_status === "active" ? "Switch off" : "Switch on"}</button>
        </div>`}
        <div class="sl-member-edit" data-sl-u-box="${u.id}" hidden></div>
      </article>`;
    }).join("") || '<p class="empty-state">Nobody yet.</p>';
  } catch (error) {
    box.innerHTML = `<p class="form-message error">${escapeHtml(error.message)}</p>`;
  }
}

function slTeamMessage(text, bad = false) {
  const el = document.querySelector("#sl-team-message");
  el.hidden = !text; el.textContent = text; el.classList.toggle("error", bad);
}

document.querySelector("#sl-team-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target, data = Object.fromEntries(new FormData(form));
  try {
    const user = await request("/auth/users", { method: "POST", body: JSON.stringify(data) });
    form.reset();
    slTeamMessage(`${user.name || user.email} can now sign in. Give them their leads from a card on the Deal board.`);
    slLoadTeam();
    loadSheetLeads().catch(() => {});
  } catch (error) {
    slTeamMessage(error.message, true);
  }
});

document.querySelector("#sl-team-rows").addEventListener("click", async (e) => {
  const patch = async (id, body, done) => {
    try { await request(`/auth/users/${id}`, { method: "PATCH", body: JSON.stringify(body) }); slTeamMessage(done); slLoadTeam(); loadSheetLeads().catch(() => {}); }
    catch (error) { slTeamMessage(error.message, true); }
  };
  const btn = e.target.closest("button");
  if (!btn) return;
  const ask = (id, kind) => {
    const box = document.querySelector(`[data-sl-u-box="${id}"]`);
    box.hidden = false;
    box.innerHTML = kind === "pass"
      ? `<input type="password" minlength="12" maxlength="1024" autocomplete="new-password" placeholder="New password, 12+ characters"><button type="button" class="button primary" data-sl-u-save="${id}" data-kind="pass">Set password</button>`
      : `<input type="text" maxlength="80" placeholder="Name"><button type="button" class="button primary" data-sl-u-save="${id}" data-kind="name">Save name</button>`;
    box.querySelector("input").focus();
  };
  if (btn.dataset.slURename) return ask(btn.dataset.slURename, "name");
  if (btn.dataset.slUPass) return ask(btn.dataset.slUPass, "pass");
  if (btn.dataset.slUActive) return patch(btn.dataset.slUActive, { active: btn.dataset.on === "1" }, btn.dataset.on === "1" ? "Switched on." : "Switched off and signed out.");
  if (btn.dataset.slUSave) {
    const value = btn.previousElementSibling.value.trim();
    if (!value) return;
    return btn.dataset.kind === "pass"
      ? patch(btn.dataset.slUSave, { password: value }, "New password set. They were signed out everywhere.")
      : patch(btn.dataset.slUSave, { name: value }, "Name saved.");
  }
});

function slRenderStats(stats) {
  const box = document.querySelector("#sl-team-stats");
  if (!box) return;
  const people = (stats.people || []);
  box.innerHTML = people.length ? `<p class="eyebrow">${escapeHtml(stats.month || "")}</p>
    <div class="sl-stats-grid">${people.map((p) => `
      <article class="sl-stat-card">
        <header><span class="sl-avatar">${escapeHtml(slInitials(p.name))}</span><div><strong>${escapeHtml(p.name)}${p.role === "admin" ? " (you)" : ""}</strong><small class="muted">${escapeHtml(p.role)}</small></div>
          <button type="button" class="button quiet" data-sl-see="${p.role === "admin" ? "owner" : p.id}">See leads</button></header>
        <div class="sl-stat-nums">
          <div><b>${p.leads_added}</b><small>leads added</small></div>
          <div><b>${p.first_emails}</b><small>first emails</small></div>
          <div><b>${p.followups_sent}</b><small>follow-ups</small></div>
          <div><b>${p.replies}</b><small>replies</small></div>
          <div><b>${p.on_board}</b><small>open deals</small></div>
          <div><b>${p.won}</b><small>won</small></div>
        </div>
        ${p.target_today != null ? `<p class="muted sl-stat-today">Today: ${p.target_today} new lead emails</p>` : ""}
        ${p.recent.length ? `<ul class="sl-stat-recent">${p.recent.map((r) => `<li><span>${escapeHtml(r.company || r.name || r.email)}</span><small class="muted">${escapeHtml(r.email)} · ${escapeHtml(slShowTime(r.first_sent_at))}${r.sent_count > 1 ? ` · ${r.sent_count - 1} follow-ups` : ""}</small></li>`).join("")}</ul>`
          : '<p class="muted sl-stat-today">No emails sent yet.</p>'}
      </article>`).join("")}</div>` : "";
}

document.querySelector("#sl-team-stats")?.addEventListener("click", (e) => {
  const who = e.target.closest("[data-sl-see]")?.dataset.slSee;
  if (!who) return;
  sl.who = who;
  sl.range = "all";
  slShowView("table");
  renderSheetLeads();
});
document.querySelector("#sl-who")?.addEventListener("change", (e) => { sl.who = e.target.value; renderSheetLeads(); });
