/* Lead Hunter page: job post → business → decision maker → email → draft.
 * Loaded after app.js and agents.js; reuses request(), escapeHtml(), showMessage(), when(), view() and apiBaseUrl/token. */

pageViews["lead-hunter"] = document.querySelector("#lead-hunter-page");

const hunter = { data: null, id: null, hunt: null, timer: null, dirty: false };
const lhStatus = {
  queued: ["Queued", ""], researching: ["Researching", "running"], ready: ["Ready to review", "ok"],
  failed: ["Failed", "bad"], emailed: ["Emailed", "ok"], replied: ["Replied", "ok"], skipped: ["Skipped", ""],
};
const lhGrades = { hot: ["Hot", "ok"], warm: ["Warm", "info"], cold: ["Cold", ""] };
const lhKinds = {
  on_website: ["On their website", "ok"], found_online: ["Found online", "info"], pattern: ["Company format", "info"],
  personal: ["Personal inbox", "warn"], guess: ["Guess", "warn"], company: ["Company inbox", ""],
};

function lhMessage(text, isError = false) { showMessage("#lh-message", text, isError); }
function lhChip(map, key) {
  const [label, tone] = map[key] || [key, ""];
  return `<span class="os-chip ${tone}">${escapeHtml(String(label).charAt(0).toUpperCase() + String(label).slice(1))}</span>`;
}
function lhUrl(value) { return /^https?:\/\//i.test(value || "") ? value : ""; }
function lhLink(url, label) {
  const safe = lhUrl(url);
  return safe ? `<a href="${escapeHtml(safe)}" target="_blank" rel="noopener noreferrer">${escapeHtml(label || safe.replace(/^https?:\/\/(www\.)?/, "").slice(0, 60))}</a>` : "";
}
function lhHost(url) { try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return url; } }

async function loadLeadHunter() {
  hunter.data = await request("/api/lead-hunter");
  renderRevenue(hunter.data.revenue);
  loadAutopilot().catch(() => {});
  const { hunts, settings, models } = hunter.data;
  const select = document.querySelector("#lh-model");
  if (!select.options.length) {
    select.innerHTML = models.map((m) => `<option value="${escapeHtml(m)}">${m === "local" ? "Local AI on this PC (no API, no cloud)" : m === "codex" ? "Codex (your ChatGPT plan)" : escapeHtml(m) + (m.includes("pro") ? " (needs Gemini billing)" : " (faster, weaker)")}</option>`).join("");
    const form = document.querySelector("#lh-settings-form");
    for (const [key, value] of Object.entries(settings)) {
      const field = form.elements[key];
      if (!field) continue;
      if (field.type === "checkbox") field.checked = Boolean(value);
      else field.value = value || "";
    }
    if (!settings.sender_name && !settings.portfolio) document.querySelector(".lh-settings").open = true;
  }
  view("#lh-list").html = hunts.length ? hunts.map((h) => `
    <button type="button" class="lh-item ${h.id === hunter.id ? "selected" : ""}" data-lh="${h.id}">
      <span><strong>${escapeHtml(h.company_name || "Unknown business")}</strong>
      <small>${escapeHtml([h.person_name, h.person_title].filter(Boolean).join(" · ") || h.stage || "")}</small>
      <small>#${h.id} · ${when(h.created_at)}${h.qualification ? ` · score ${h.qualification.score}` : ""}${h.outcome === "won" && h.deal_value ? ` · won ${escapeHtml(h.deal_currency)} ${Number(h.deal_value).toLocaleString()}` : ""}</small></span>
      <span class="lh-chips">${h.qualification ? lhChip(lhGrades, h.qualification.grade) : ""}${lhChip(lhStatus, h.status)}</span></button>`).join("")
    : `<p class="empty-state">No leads yet. Paste a job post above.</p>`;
  if (!hunter.id && hunts.length) hunter.id = hunts[0].id;
  if (hunter.id) await loadHunt();
  const busy = hunts.some((h) => ["queued", "researching"].includes(h.status));
  clearTimeout(hunter.timer);
  if (busy) hunter.timer = setTimeout(() => { if (!pageViews["lead-hunter"].hidden) loadLeadHunter().catch(() => {}); }, 2500);
}

async function loadHunt() {
  const hunt = await request(`/api/lead-hunter/hunts/${hunter.id}`);
  const sameDraft = hunter.hunt && hunter.hunt.id === hunt.id && hunter.dirty;
  const typing = sameDraft && document.activeElement?.closest?.("#lh-email-form");
  hunter.hunt = hunt;
  if (typing) return; // never redraw under the owner's cursor while they edit the draft
  renderHunt(hunt, sameDraft);
}

function renderJob(job, hunt) {
  if (!job || !job.need) return "";
  const list = (items) => (items || []).filter(Boolean).map((x) => `<span class="lh-tag">${escapeHtml(x)}</span>`).join("");
  return `<section class="os-card"><header class="os-card-head"><h3>The job</h3>${hunt.job_url ? lhLink(hunt.job_url, "Open post ↗") : ""}</header>
    <p class="lh-lead">${escapeHtml(job.need)}</p>
    ${job.deliverables?.length ? `<div class="lh-tags">${list(job.deliverables)}</div>` : ""}
    <dl class="lh-facts">
      ${job.budget ? `<dt>Budget</dt><dd>${escapeHtml(job.budget)}</dd>` : ""}
      ${job.what_to_send?.length ? `<dt>They want</dt><dd>${escapeHtml(job.what_to_send.join("; "))}</dd>` : ""}
      ${job.location_clues?.length ? `<dt>Location clues</dt><dd>${escapeHtml(job.location_clues.join(", "))}</dd>` : ""}
    </dl></section>`;
}

function renderCompany(hunt) {
  const c = hunt.company || {};
  const checks = hunt.checks || {};
  const site = checks.site || {};
  if (!c.company_name && !checks.domains?.length) return "";
  const socials = { ...(site.socials || {}), ...(c.socials || {}) };
  const reg = c.registry || {};
  const domains = (checks.domains || []).map((d) => {
    const r = d.registration || {};
    const mail = d.mail || {};
    return `<tr><td><strong>${escapeHtml(d.domain)}</strong>${d.resolves ? "" : ' <small class="muted">(no site)</small>'}</td>
      <td>${r.found ? `${escapeHtml(r.created || "?")}<br><small>${escapeHtml(r.registrar || "")}</small>` : '<small class="muted">not registered / hidden</small>'}</td>
      <td>${mail.checked === false ? '<small class="muted">unknown</small>' : mail.accepts_email ? `✓ ${escapeHtml(mail.provider || "receives email")}` : '<span class="lh-warn">✗ no email set up</span>'}</td></tr>`;
  }).join("");
  const officers = (reg.officers || []).filter((o) => o.name).map((o) => `${escapeHtml(o.name)}${o.role ? ` (${escapeHtml(o.role)})` : ""} ${lhLink(o.source, "source")}`).join("<br>");
  const generic = (checks.company_emails || []).map((e) => `<button type="button" class="lh-email-pick" data-email="${escapeHtml(e.address)}">${escapeHtml(e.address)}</button>`).join(" ");
  return `<section class="os-card"><header class="os-card-head"><h3>The business</h3>${c.confidence ? `<span class="os-chip ${c.confidence === "high" ? "ok" : c.confidence === "low" ? "warn" : ""}">${escapeHtml(c.confidence.toUpperCase())} CONFIDENCE</span>` : ""}</header>
    <p class="lh-lead"><strong>${escapeHtml(c.company_name || hunt.company_name || "")}</strong>${c.location ? ` · ${escapeHtml(c.location)}` : ""}${c.size ? ` · ${escapeHtml(c.size)}` : ""}</p>
    ${c.what_they_do ? `<p>${escapeHtml(c.what_they_do)}</p>` : ""}
    <dl class="lh-facts">
      <dt>Website</dt><dd>${hunt.website ? `${lhLink(hunt.website)} <span class="os-chip ok">CONFIRMED</span>`
        : checks.unconfirmed_site ? `<span class="muted">none found</span> <small class="muted">(${escapeHtml(lhHost(checks.unconfirmed_site.url))} exists but does not mention the brand, so it is someone else's)</small>`
        : '<span class="muted">none found</span>'}</dd>
      ${Object.entries(socials).some(([, v]) => lhUrl(v)) ? `<dt>Social</dt><dd>${Object.entries(socials).map(([k, v]) => lhLink(v, k)).filter(Boolean).join(" · ")}</dd>` : ""}
      ${reg.jurisdiction || reg.number ? `<dt>Registry</dt><dd>${escapeHtml([reg.jurisdiction, reg.number && `No. ${reg.number}`, reg.registered_on && `registered ${reg.registered_on}`, reg.status].filter(Boolean).join(" · "))} ${lhLink(reg.source, "source")}</dd>` : ""}
      ${officers ? `<dt>Officers</dt><dd>${officers}</dd>` : ""}
      ${site.phones?.length ? `<dt>Phones on site</dt><dd>${escapeHtml(site.phones.slice(0, 3).join(", "))}</dd>` : ""}
      ${generic ? `<dt>Company inbox</dt><dd>${generic}</dd>` : ""}
      ${checks.verified_pattern ? `<dt>Email format</dt><dd>${escapeHtml(checks.verified_pattern.pattern)} <small class="muted">(proven from ${checks.verified_pattern.proofs} published address${checks.verified_pattern.proofs > 1 ? "es" : ""})</small></dd>` : ""}
    </dl>
    ${domains ? `<table class="lh-domains"><thead><tr><th>Domain</th><th>Registered</th><th>Email</th></tr></thead><tbody>${domains}</tbody></table><small class="muted">Checked by Harvey itself (DNS and RDAP), not by the AI.</small>` : ""}
    ${lhBrandDomains(checks)}
    ${lhDeep(checks)}
    ${(c.facts || []).length ? `<details class="lh-more"><summary>What the search found (${c.facts.length})</summary><ul>${c.facts.map((f) => `<li>${escapeHtml(f.fact || "")} ${lhLink(f.source, "source")}</li>`).join("")}</ul></details>` : ""}
    ${c.notes ? `<p class="muted"><small>${escapeHtml(c.notes)}</small></p>` : ""}
  </section>`;
}

function lhBrandDomains(checks) {
  const list = checks.brand_domains || [];
  if (!list.length) return "";
  const rows = list.map((d) => `<tr><td><strong>${escapeHtml(d.domain)}</strong></td>
    <td>${escapeHtml(d.title || "")}</td>
    <td>${d.match ? '<span class="os-chip ok">FITS THE JOB</span>' : d.parked ? '<small class="muted">parked / for sale</small>'
      : d.brand_on_page ? '<small class="muted">has the name, different business</small>' : '<small class="muted">not this brand</small>'}</td></tr>`).join("");
  return `<details class="lh-more"><summary>Brand domains Harvey tried (${list.length} exist)</summary>
    <table class="lh-domains"><thead><tr><th>Domain</th><th>Page title</th><th>Verdict</th></tr></thead><tbody>${rows}</tbody></table></details>`;
}

function lhDeep(checks) {
  const deep = checks.deep;
  if (!deep) return "";
  const list = (items) => items.map((x) => `<li>${escapeHtml(String(x))}</li>`).join("");
  return `<details class="lh-more" open><summary>Deep search</summary>
    ${deep.notes ? `<p><small>${escapeHtml(deep.notes)}</small></p>` : ""}
    ${(deep.similar_but_different || []).length ? `<p class="muted"><small>Similar names that are <strong>not</strong> this business:</small></p><ul>${list(deep.similar_but_different)}</ul>` : ""}
    ${(deep.owner_can_check || []).length ? `<p class="muted"><small>You could check by hand:</small></p><ul>${list(deep.owner_can_check)}</ul>` : ""}
    <p class="muted"><small>Every search it ran is listed under Progress.</small></p></details>`;
}

function renderPeople(hunt) {
  const people = hunt.people || [];
  if (!people.length) {
    if (hunt.status !== "ready" && hunt.status !== "failed") return "";
    const none = (hunt.checks || {}).no_public_contact;
    return `<section class="os-card"><header class="os-card-head"><h3>Who to contact</h3></header><p class="empty-state">${none
      ? "This business has no public contact yet: no website, no named owner and no inbox were found, even after the deep search. The draft is written as a proposal: send it on the job platform."
      : "No person could be confirmed with a source. Use the company inbox, or add a name in the company field and research again."}</p></section>`;
  }
  return `<section class="os-card"><header class="os-card-head"><h3>Who to contact</h3><small class="muted">Best first</small></header>
    <div class="lh-people">${people.map((p, i) => `
      <article class="lh-person ${i === hunt.chosen_person ? "chosen" : ""}">
        <header><label><input type="radio" name="lh-person" value="${i}" ${i === hunt.chosen_person ? "checked" : ""}>
          <strong>${escapeHtml(p.name)}</strong></label>
          ${p.verified ? '<span class="os-chip ok">SOURCED</span>' : '<span class="os-chip warn">NO SOURCE</span>'}</header>
        ${p.title ? `<p class="lh-title">${escapeHtml(p.title)}</p>` : ""}
        ${p.why ? `<p class="muted">${escapeHtml(p.why)}</p>` : ""}
        <p class="lh-links">${[lhLink(p.linkedin, "LinkedIn"), p.phone ? `☎ ${escapeHtml(p.phone)}` : "", ...(p.sources || []).slice(0, 3).map((s) => lhLink(s, lhHost(s)))].filter(Boolean).join(" · ")}</p>
        <ul class="lh-emails">${(p.emails || []).map((e) => `
          <li><button type="button" class="lh-email-pick ${e.address === hunt.to_email ? "on" : ""}" data-email="${escapeHtml(e.address)}" data-person="${i}">${escapeHtml(e.address)}</button>
          ${lhChip(lhKinds, e.kind)} <small>${escapeHtml(e.note || "")} ${lhLink(e.source, "source")}</small></li>`).join("") || '<li class="muted">No email found or worked out for this person.</li>'}</ul>
      </article>`).join("")}</div></section>`;
}

function renderEmail(hunt, keepEdits) {
  if (!hunt.email_body && hunt.status !== "ready") return "";
  const form = document.querySelector("#lh-email-form");
  const values = keepEdits && form ? { to: form.elements.to_email.value, subject: form.elements.email_subject.value, body: form.elements.email_body.value }
    : { to: hunt.to_email, subject: hunt.email_subject, body: hunt.email_body };
  return `<section class="os-card lh-email"><header class="os-card-head"><h3>Email draft</h3><small class="muted">${escapeHtml(hunt.model_used || "")}</small></header>
    <form id="lh-email-form">
      ${hunt.checks?.greeting_name?.from === "a guess from their email address"
        ? `<p class="lh-warn"><small>The greeting name "${escapeHtml(hunt.checks.greeting_name.name)}" is a guess from their email address. Check it before sending.</small></p>` : ""}
      <label>To<input name="to_email" type="email" maxlength="254" value="${escapeHtml(values.to || "")}"></label>
      <label>Subject<input name="email_subject" maxlength="200" value="${escapeHtml(values.subject || "")}"></label>
      <label>Message<textarea name="email_body" rows="14" maxlength="8000">${escapeHtml(values.body || "")}</textarea></label>
      <div class="lh-row lh-actions">
        <button type="submit" class="button quiet">Save edits</button>
        <button type="button" class="button quiet" data-lh-act="redraft">Rewrite draft</button>
        <button type="button" class="button quiet" data-lh-act="copy-email">Copy email</button>
        <button type="button" class="button quiet" data-lh-act="mailto">Open in my mail app</button>
        <button type="button" class="button primary" data-lh-act="outlook">Open in Outlook</button>
      </div>
      <small class="muted">Nothing is sent by Harvey. Outlook opens a ready message on this PC; you press Send. On your phone use "Open in my mail app".</small>
    </form>
    <div class="lh-row lh-status-row"><span>After sending:</span>
      <button type="button" class="button quiet" data-lh-status="emailed">Mark as emailed</button>
      <button type="button" class="button quiet" data-lh-status="replied">They replied</button>
      <button type="button" class="button quiet" data-lh-status="skipped">Skip this lead</button>
      <button type="button" class="button quiet" data-lh-act="copy-row">Copy sheet row</button></div>
  </section>`;
}

function renderHunt(hunt, keepEdits = false) {
  const busy = ["queued", "researching"].includes(hunt.status);
  const log = (hunt.log || []).slice(-8).map((l) => `<li><small>${escapeHtml(l.at)}</small> ${escapeHtml(l.text)}</li>`).join("");
  const sources = (hunt.sources || []).map((s) => `<li>${lhLink(s.url, s.title || lhHost(s.url))}</li>`).join("");
  view("#lh-detail").html = `
    <section class="os-card lh-head">
      <div><p class="eyebrow">LEAD #${hunt.id}</p><h3>${escapeHtml(hunt.company_name || (hunt.status === "failed" ? "Business not found yet" : "Researching…"))}</h3>
        <p class="muted">${escapeHtml(busy ? hunt.stage || "Waiting to start" : hunt.status === "failed" ? "Research stopped" : hunt.stage || "")}</p>
        ${hunt.checks?.qualification ? `<p class="lh-score">${lhChip(lhGrades, hunt.checks.qualification.grade)} <strong>${hunt.checks.qualification.score}/100</strong>
          <small class="muted">${escapeHtml(hunt.checks.qualification.reasons)} · contact by ${escapeHtml(hunt.checks.qualification.route)}</small></p>` : ""}</div>
      <div class="lh-row">${lhChip(lhStatus, hunt.status)}
        <button type="button" class="button quiet" data-lh-act="research" ${busy ? "disabled" : ""}>Research again</button>
        <button type="button" class="button quiet" data-lh-act="delete" ${busy ? "disabled" : ""}>Delete</button></div>
    </section>
    ${["ready", "emailed", "replied"].includes(hunt.status) ? renderOutcome(hunt) : ""}
    ${hunt.error ? `<section class="os-card lh-error"><strong>Why it stopped</strong><p>${escapeHtml(hunt.error)}</p></section>` : ""}
    ${busy || hunt.status === "failed" ? `<section class="os-card"><header class="os-card-head"><h3>Progress</h3>${busy ? '<span class="lh-spinner" aria-hidden="true"></span>' : ""}</header><ol class="lh-log">${log || "<li>Starting…</li>"}</ol></section>` : ""}
    ${renderEmail(hunt, keepEdits)}
    ${renderPeople(hunt)}
    ${renderCompany(hunt)}
    ${renderJob(hunt.job, hunt)}
    ${sources ? `<details class="os-card lh-more"><summary>All search sources (${hunt.sources.length})</summary><ul>${sources}</ul></details>` : ""}
    <details class="os-card lh-more"><summary>Notes</summary>
      <form id="lh-notes-form"><textarea name="notes" rows="3" maxlength="4000">${escapeHtml(hunt.notes || "")}</textarea><button class="button quiet" type="submit">Save notes</button></form></details>`;
}

const lhOutcomes = { replied: "Replied", won: "Won", lost: "Lost", not_relevant: "Not relevant" };
function renderOutcome(hunt) {
  const current = hunt.outcome || "";
  const value = hunt.outcome === "won" && hunt.deal_value ? ` · ${escapeHtml(hunt.deal_currency || "USD")} ${Number(hunt.deal_value).toLocaleString()}` : "";
  return `<section class="os-card lh-outcome"><header class="os-card-head"><h3>What came of it?</h3>
      <small class="muted">${current ? `Marked: ${escapeHtml(lhOutcomes[current] || current)}${value}` : "Harvey learns which leads pay from this."}</small></header>
    <div class="lh-row">${Object.entries(lhOutcomes).map(([key, label]) =>
      `<button type="button" class="button ${current === key ? "primary" : "quiet"}" data-lh-outcome="${key}">${label}</button>`).join("")}</div></section>`;
}

function renderRevenue(r) {
  if (!r) return;
  const money = Object.entries(r.revenue || {}).map(([cur, v]) => `${escapeHtml(cur)} ${Number(v).toLocaleString()}`).join(" + ") || "0";
  const pct = (v) => (v === null || v === undefined ? "–" : `${v}%`);
  view("#lh-revenue").html = [["Leads", r.leads], ["Drafts ready", r.drafts_ready], ["Emailed", r.emailed], ["Replied", r.replied],
    ["Reply rate", pct(r.reply_rate)], ["Won", r.won], ["Win rate", pct(r.win_rate)], ["Revenue", money]]
    .map(([label, v]) => `<div><small>${label}</small><strong>${escapeHtml(String(v))}</strong></div>`).join("");
}

async function lhAct(work, success) {
  try {
    const result = await work();
    if (success) lhMessage(success);
    await loadLeadHunter();
    return result;
  } catch (error) {
    lhMessage(error.message, true);
    return null;
  }
}

function lhPatch(values, success) {
  return lhAct(() => request(`/api/lead-hunter/hunts/${hunter.id}`, { method: "PATCH", body: JSON.stringify(values) }), success);
}

async function lhCopy(text, done) {
  try {
    await navigator.clipboard.writeText(text);
    lhMessage(done);
  } catch {
    lhMessage("Copy was blocked by the browser. Select the text and copy it yourself.", true);
  }
}

async function lhSaveEmail() {
  const form = document.querySelector("#lh-email-form");
  if (!form || !hunter.dirty) return;
  await request(`/api/lead-hunter/hunts/${hunter.id}`, { method: "PATCH", body: JSON.stringify({
    to_email: form.elements.to_email.value.trim(), email_subject: form.elements.email_subject.value, email_body: form.elements.email_body.value }) });
  hunter.dirty = false;
}

document.querySelectorAll('[data-page-nav="lead-hunter"]').forEach((button) => button.addEventListener("click", () => {
  loadLeadHunter().catch((error) => lhMessage(error.message, true));
}));

document.querySelector("#lh-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  lhAct(async () => {
    const hunt = await request("/api/lead-hunter/hunts", { method: "POST", body: JSON.stringify({
      job_url: form.elements.job_url.value.trim(), job_text: form.elements.job_text.value, company_hint: form.elements.company_hint.value.trim(), client_info: form.elements.client_info.value.trim() }) });
    hunter.id = hunt.id;
    hunter.dirty = false;
    form.reset();
    return hunt;
  }, "Harvey is researching this lead. It usually takes two to four minutes.");
});

document.querySelector("#lh-settings-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const values = Object.fromEntries(new FormData(event.target).entries());
  values.opt_out = event.target.elements.opt_out.checked;
  lhAct(() => request("/api/lead-hunter/settings", { method: "PUT", body: JSON.stringify(values) }), "Saved. New drafts will use these details.");
});

document.querySelector("#lh-list").addEventListener("click", async (event) => {
  const item = event.target.closest("[data-lh]");
  if (!item) return;
  try { await lhSaveEmail(); } catch (error) { lhMessage(error.message, true); }
  hunter.id = Number(item.dataset.lh);
  hunter.dirty = false;
  loadLeadHunter().catch((error) => lhMessage(error.message, true));
});

document.querySelector("#lh-copy-all").addEventListener("click", async () => {
  try {
    const rows = await request("/api/lead-hunter/export?fmt=tsv", { responseType: "text" });
    if (!rows.trim()) { lhMessage("There are no leads to copy yet.", true); return; }
    lhCopy(rows, "Copied. Click the first empty row in your Google Sheet and paste.");
  } catch (error) { lhMessage(error.message, true); }
});

document.querySelector("#lh-csv").addEventListener("click", async () => {
  try {
    const response = await fetch(`${apiBaseUrl}/api/lead-hunter/export?fmt=csv`, { headers: { Authorization: `Bearer ${token}` } });
    if (!response.ok) throw new Error("The CSV could not be created.");
    const link = document.createElement("a");
    link.href = URL.createObjectURL(await response.blob());
    link.download = "harvey-leads.csv";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 4000);
  } catch (error) { lhMessage(error.message, true); }
});

const lhDetail = document.querySelector("#lh-detail");
lhDetail.addEventListener("input", (event) => { if (event.target.closest("#lh-email-form")) hunter.dirty = true; });
lhDetail.addEventListener("change", (event) => {
  if (event.target.name === "lh-person") {
    hunter.dirty = false;
    lhPatch({ chosen_person: Number(event.target.value) }, "Contact changed. Press 'Rewrite draft' to address the email to them.");
  }
});
lhDetail.addEventListener("submit", (event) => {
  event.preventDefault();
  if (event.target.id === "lh-email-form") {
    lhAct(async () => { hunter.dirty = true; await lhSaveEmail(); }, "Saved.");
  } else if (event.target.id === "lh-notes-form") {
    lhPatch({ notes: event.target.elements.notes.value }, "Notes saved.");
  }
});
lhDetail.addEventListener("click", async (event) => {
  const pick = event.target.closest(".lh-email-pick");
  if (pick) {
    const form = document.querySelector("#lh-email-form");
    if (form) { form.elements.to_email.value = pick.dataset.email; hunter.dirty = true; }
    const values = { to_email: pick.dataset.email };
    if (pick.dataset.person !== undefined && Number(pick.dataset.person) !== hunter.hunt.chosen_person) values.chosen_person = Number(pick.dataset.person);
    try { await lhSaveEmail(); } catch { /* the patch below reports problems */ }
    lhPatch(values, `Sending to ${pick.dataset.email}.`);
    return;
  }
  const outcome = event.target.closest("[data-lh-outcome]");
  if (outcome) {
    const key = outcome.dataset.lhOutcome;
    const body = { outcome: key === hunter.hunt.outcome ? "" : key };
    if (body.outcome === "won") {
      const raw = window.prompt("Deal value (e.g. 450 or 450 AUD)?", "");
      if (raw === null) return;
      const m = raw.trim().match(/^([\d.,]+)\s*([A-Za-z]{3})?$/);
      if (!m) { lhMessage("Enter the amount, e.g. 450 or 450 AUD.", true); return; }
      body.deal_value = Number(m[1].replace(/,/g, ""));
      body.deal_currency = (m[2] || "USD").toUpperCase();
    }
    lhAct(() => request(`/api/lead-hunter/hunts/${hunter.id}/outcome`, { method: "POST", body: JSON.stringify(body) }),
      body.outcome ? "Saved. Harvey will use this to pick better leads." : "Cleared.");
    return;
  }
  const status = event.target.closest("[data-lh-status]");
  if (status) {
    try { await lhSaveEmail(); } catch (error) { lhMessage(error.message, true); return; }
    lhPatch({ status: status.dataset.lhStatus }, "Status updated.");
    return;
  }
  const act = event.target.closest("[data-lh-act]")?.dataset.lhAct;
  if (!act) return;
  if (act === "research") {
    lhAct(() => request(`/api/lead-hunter/hunts/${hunter.id}/research`, { method: "POST" }), "Researching again.");
  } else if (act === "delete") {
    if (!window.confirm("Delete this lead and its research?")) return;
    await lhAct(() => request(`/api/lead-hunter/hunts/${hunter.id}`, { method: "DELETE" }), "Lead deleted.");
    hunter.id = null;
    loadLeadHunter().catch(() => {});
  } else if (act === "redraft") {
    if (hunter.dirty && !window.confirm("Rewrite the draft? Your unsaved edits will be replaced.")) return;
    hunter.dirty = false;
    lhMessage("Harvey is rewriting the draft…");
    lhAct(() => request(`/api/lead-hunter/hunts/${hunter.id}/redraft`, { method: "POST" }), "New draft written.");
  } else if (act === "copy-email") {
    const form = document.querySelector("#lh-email-form");
    lhCopy(`To: ${form.elements.to_email.value}\nSubject: ${form.elements.email_subject.value}\n\n${form.elements.email_body.value}`, "Email copied.");
  } else if (act === "copy-row") {
    try {
      const row = await request(`/api/lead-hunter/export?fmt=tsv&ids=${hunter.id}`, { responseType: "text" });
      lhCopy(row, "Row copied. Paste it into your Google Sheet.");
    } catch (error) { lhMessage(error.message, true); }
  } else if (act === "mailto" || act === "outlook") {
    try {
      await lhSaveEmail();
      if (act === "outlook") {
        await request(`/api/lead-hunter/hunts/${hunter.id}/open-email`, { method: "POST" });
        lhMessage("Outlook opened the message on this PC. Check it and press Send, then 'Mark as emailed'.");
      } else {
        const { mailto } = await request(`/api/lead-hunter/hunts/${hunter.id}/mailto`);
        window.location.href = mailto;
      }
    } catch (error) { lhMessage(error.message, true); }
  }
});


/* Agents autopilot: Scout searches Freelancer on its own and sends the best jobs to Lead Hunter. */
async function loadAutopilot(data) {
  data = data || await request("/api/lead-hunter/autopilot");
  const form = document.querySelector("#lh-auto-form");
  const s = data.settings;
  if (!form.contains(document.activeElement)) {
    form.elements.enabled.checked = s.enabled;
    for (const key of ["keywords", "every_hours", "max_per_run", "min_budget_usd", "max_age_hours", "target_countries", "max_bids", "min_score"]) form.elements[key].value = s[key] ?? "";
  }
  const state = !data.freelancer_connected ? "Connect Freelancer on the Accounts page first."
    : !data.scout ? "No active Market Researcher agent."
    : s.enabled ? `On · every ${s.every_hours} h${s.last_run_at ? " · last " + when(s.last_run_at) : ""}` : "Off";
  document.querySelector("#lh-auto-state").textContent = state;
  const rows = data.recent.slice(0, 15).map((r) => `<li class="${r.hunt_id ? "sent" : ""}">
      ${r.hunt_id ? `<button type="button" class="linkish" data-lh="${r.hunt_id}">${escapeHtml(r.title)}</button>` : lhLink(r.url, r.title)}
      <small>${[r.budget, r.country ? r.country.toUpperCase() : "", r.bids != null ? `${r.bids} bids` : "", r.score ? `score ${r.score}` : "", r.decision].filter(Boolean).map(escapeHtml).join(" · ")}</small>
      ${r.reasons ? `<small class="muted">${escapeHtml(r.reasons)}</small>` : ""}</li>`).join("");
  view("#lh-auto-log").html = (s.last_summary ? `<p class="muted">${escapeHtml(s.last_summary)}</p>` : "")
    + (rows ? `<ul>${rows}</ul>` : "");
}

document.querySelector("#lh-auto-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const f = event.target.elements;
  const body = { enabled: f.enabled.checked, keywords: f.keywords.value };
  for (const key of ["every_hours", "max_per_run", "min_budget_usd", "max_age_hours", "max_bids", "min_score"]) body[key] = Number(f[key].value);
  body.target_countries = f.target_countries.value;
  request("/api/lead-hunter/autopilot", { method: "PUT", body: JSON.stringify(body) })
    .then((data) => { loadAutopilot(data); lhMessage(body.enabled ? "Autopilot is on. Scout will search Freelancer on its own." : "Autopilot saved (off)."); })
    .catch((error) => lhMessage(error.message, true));
});

document.querySelector("#lh-auto-run").addEventListener("click", () => {
  request("/api/lead-hunter/autopilot/run", { method: "POST" })
    .then((data) => { loadAutopilot(data); lhMessage("Scout is searching Freelancer now. New jobs appear in Leads when found."); })
    .catch((error) => lhMessage(error.message, true));
});

document.querySelector("#lh-auto-log").addEventListener("click", (event) => {
  const item = event.target.closest("[data-lh]");
  if (!item) return;
  hunter.id = Number(item.dataset.lh);
  loadLeadHunter().catch((error) => lhMessage(error.message, true));
});
