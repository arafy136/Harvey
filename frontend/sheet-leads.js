/* Leads page: every lead in the Google Sheet, with what Harvey knows of its emails.
 * Loaded after followups.js; reuses request(), escapeHtml(), showMessage(), view(), fuChip() and FU_JOB_TYPES. */

pageViews["sheet-leads"] = document.querySelector("#sheet-leads-page");

const sl = { data: null, by: "added", range: "month", day: "", q: "", state: "", open: new Set() };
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
}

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
