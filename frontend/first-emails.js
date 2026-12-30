/* First emails: each new lead's draft beside its research, sent on a click from the chosen mailbox.
 * Loaded after sheet-leads.js; reuses request(), escapeHtml(), setMessage(), slLink() and slShowTime(). */

pageViews["first-emails"] = document.querySelector("#first-emails-page");

const FE_GAP = 20;                       // seconds between emails when several are sent together
const fe = { data: null, missing: null, missingError: "", tab: "draft", q: "", open: null, picked: new Set(), dirty: false, busy: false, stop: false, box: 0 };
const FE_TABS = [["draft", "To send"], ["sent", "Sent"], ["missing", "No draft yet"]];
const feEl = (id) => document.querySelector(`#fe-${id}`);
let feClear = null;
function feMessage(text, isError = false, keep = false) {
  clearTimeout(feClear);
  setMessage(feEl("message"), text, isError);
  if (!isError && !keep) feClear = setTimeout(() => setMessage(feEl("message"), ""), 6000);
}

const feBox = () => (fe.data?.mailboxes || []).find((m) => m.id === fe.box);
const feDraft = (id = fe.open) => (fe.data?.drafts || []).find((d) => d.id === id);
const feText = (text) => {
  const box = feBox();
  return box ? text.replaceAll("{sender_name}", box.sender_name).replaceAll("{sender_role}", box.role) : text;
};
const feCanSend = () => { const box = feBox(); return Boolean(box && box.signature && box.sender_name); };

const feScore = (s, big = "") => s ? `<b class="ls-score${big}${s.passed ? " good" : ""}" title="Lead score: ${s.score} of 100">${s.score}</b>` : "";

function feRows() {
  const q = fe.q.trim().toLowerCase();
  const hit = (...parts) => !q || parts.join(" ").toLowerCase().includes(q);
  if (fe.tab === "missing") return (fe.missing || []).filter((l) => hit(l.company, l.email));
  return (fe.data?.drafts || []).filter((d) => (d.status === "draft" || d.status === "sending") === (fe.tab === "draft") && hit(d.company, d.name, d.to_email));
}

function feRenderFrom() {
  const boxes = fe.data.mailboxes;
  if (!boxes.some((m) => m.id === fe.box)) fe.box = (boxes.find((m) => m.signature && m.sender_title) || boxes.find((m) => m.signature) || boxes[0])?.id || 0;
  feEl("mailbox").innerHTML = boxes.map((m) => `<option value="${m.id}">${escapeHtml(m.sender_name || "No name")} · ${escapeHtml(m.address)}</option>`).join("")
    || '<option value="0">No mailbox connected</option>';
  feEl("mailbox").value = String(fe.box);
  const box = feBox();
  if (document.activeElement !== feEl("role")) feEl("role").value = box?.sender_title || "";
  const note = feEl("from-note");
  note.classList.toggle("fe-problem", !feCanSend());
  note.textContent = !box ? "Connect a mailbox on the Settings page first."
    : !box.sender_name ? "This mailbox has no sender name, so it can't send yet."
    : !box.signature ? "This mailbox has no signature, so it can't send yet. Add its name on the Settings page."
    : `Its signature will be added. ${box.sent_today} ${box.sent_today === 1 ? "email" : "emails"} sent from it in the last 24 hours.`;
}

function feRenderList() {
  const counts = { draft: 0, sent: 0, missing: fe.missing?.length };
  for (const d of fe.data.drafts) counts[["draft", "sending"].includes(d.status) ? "draft" : "sent"] += 1;
  feEl("tabs").innerHTML = FE_TABS.map(([key, label]) => `<button type="button" data-fe-tab="${key}" aria-pressed="${fe.tab === key}">${label}${counts[key] === undefined ? "" : ` (${counts[key]})`}</button>`).join("");
  const rows = feRows();
  feEl("pick").hidden = fe.tab !== "draft" || !rows.length;
  if (fe.tab === "missing") {
    feEl("list").innerHTML = rows.map((l) => `<li class="fe-row"><div class="fe-open"><strong>${escapeHtml(l.company || l.email)}</strong><small class="muted">${escapeHtml(l.email)}${l.website ? "" : " · no website"}</small></div>${feScore(l.scored)}
      <button type="button" class="button quiet" data-fe-write="${l.lead_id}"${l.website ? "" : ' disabled title="Add this lead\'s website first"'}>Research and write</button></li>`).join("")
      || `<li class="empty-state">${escapeHtml(fe.missingError || (fe.missing ? "Every new lead has a draft." : "Reading your leads…"))}</li>`;
    return;
  }
  for (const id of fe.picked) if (feDraft(id)?.status !== "draft") fe.picked.delete(id);
  feEl("list").innerHTML = rows.map((d) => {
    const mark = d.error ? '<span class="os-chip bad">Not sent</span>' : d.hold ? '<span class="os-chip bad">Hold</span>' : d.note && d.status === "draft" ? '<span class="os-chip warn">Check</span>' : "";
    const side = d.status === "draft" ? `<input type="checkbox" data-fe-pick="${d.id}" aria-label="Select ${escapeHtml(d.company)}"${fe.picked.has(d.id) ? " checked" : ""}>` : "";
    const when = d.status === "closed" ? "stopped or replied" : d.sent_at ? `${d.status === "emailed" ? "sent from Outlook" : `from ${d.mailbox}`} · ${slShowTime(d.sent_at)}` : d.to_email;
    return `<li class="fe-row${d.id === fe.open ? " open" : ""}">${side}<button type="button" class="fe-open" data-fe-open="${d.id}"><strong>${escapeHtml(d.company || d.to_email)}</strong><small class="muted">${escapeHtml(when)}</small></button>${mark}${feScore(d.scored)}</li>`;
  }).join("") || `<li class="empty-state">${fe.q ? "Nothing matches your search." : fe.tab === "draft" ? "No drafts waiting." : "Nothing sent yet."}</li>`;
  const open = rows.filter((d) => d.status === "draft" && !d.hold);
  feEl("all").checked = open.length > 0 && open.every((d) => fe.picked.has(d.id));
  feEl("picked").textContent = fe.picked.size ? `${fe.picked.size} selected` : "Select all";
  const send = feEl("send-many");
  send.textContent = fe.busy ? "Stop" : "Send selected";
  send.disabled = !fe.busy && (!fe.picked.size || !feCanSend());
}

function feRenderDetail() {
  const box = feEl("detail");
  const d = fe.tab === "missing" ? null : feDraft();
  if (!d) {
    box.innerHTML = `<p class="empty-state">${fe.tab === "missing" ? "Harvey opens the lead's website, checks it page by page, and writes the email only from what it found. It takes about a minute." : "Choose an email on the left."}</p>`;
    return;
  }
  const draft = d.status === "draft";
  const r = d.research || {};
  const facts = (r.facts || []).map(([label, value, tone]) => `<div class="${tone === "warn" ? "warn" : ""}"><dt>${escapeHtml(label)}</dt><dd>${escapeHtml(value)}</dd></div>`).join("");
  const mine = feBox();
  box.innerHTML = `
    <header class="fe-head"><div><h3>${escapeHtml(d.company || d.to_email)}</h3><small class="muted">${escapeHtml(d.name || "No contact name")}${r.site ? ` · ${slLink(r.site, escapeHtml(r.site.replace(/^https?:\/\//, "").replace(/\/$/, "")))}` : ""}</small></div>
      ${draft && pageAllowed("decision-makers") ? `<button type="button" class="button quiet" data-dm-lead="lead:${d.lead_id}">Find decision maker</button>` : ""}</header>
    ${d.error ? `<p class="fe-note bad">${escapeHtml(d.error)}</p>` : ""}
    ${(d.note || d.hold) && draft ? `<p class="fe-note${d.hold ? " bad" : ""}"><b>${d.hold ? "On hold:" : "Check first:"}</b> ${escapeHtml(d.note || "you kept it back.")}</p>` : ""}
    <div class="fe-two">
      <form class="fe-mail" id="fe-form">
        <label>To ${d.addresses.length > 1 && draft ? `<select name="to_email">${d.addresses.map((a) => `<option${a === d.to_email ? " selected" : ""}>${escapeHtml(a)}</option>`).join("")}</select>` : `<input value="${escapeHtml(d.to_email)}" readonly>`}</label>
        <label>Subject <input name="subject" maxlength="200" value="${escapeHtml(d.subject)}"${draft ? "" : " readonly"}></label>
        <label>Email <textarea name="body" maxlength="8000"${draft ? "" : " readonly"}>${escapeHtml(feText(d.body))}</textarea></label>
        ${draft ? `<div class="fe-sign"><small class="muted">Signature added by Harvey</small>${mine?.signature ? '<iframe title="Signature" sandbox=""></iframe>' : '<p class="fe-note bad">No signature for this mailbox.</p>'}</div>
        <div class="lh-row"><button type="submit" class="button primary"${feCanSend() && !fe.busy ? "" : " disabled"}>Send from ${escapeHtml(mine?.address || "…")}</button>
          <button type="button" class="button quiet" data-fe-save>Save changes</button>
          ${fe.auto?.enabled ? `<button type="button" class="button quiet" data-fe-hold="${d.hold ? "" : "1"}">${d.hold ? "Let it go out" : "Keep it back"}</button>` : ""}</div>
        ${fe.auto?.enabled && d.id in fe.auto.reasons ? `<small class="muted">${fe.auto.reasons[d.id] ? `Harvey does not send this one by itself: ${escapeHtml(fe.auto.reasons[d.id])}.` : "This one goes out by itself when its turn comes."}</small>` : ""}` : ""}
      </form>
      <aside class="fe-research"><h4>Lead score</h4>
        ${d.scored ? `<p class="fe-score">${feScore(d.scored, " big")} <span class="muted">of 100</span></p>
        <dl class="fe-parts">${d.scored.parts.map(([label, points, of, why]) => `<div><dt>${escapeHtml(label)} <b>${points} of ${of}</b></dt><dd>${escapeHtml(why)}</dd></div>`).join("")}</dl>`
        : '<p class="muted">Not scored. This lead did not come through Lead scoring.</p>'}
        <h4>Research</h4>
        ${r.checked_at ? `<small class="muted">Website checked ${escapeHtml(slShowTime(r.checked_at))}</small>` : ""}
        ${facts ? `<dl>${facts}</dl>` : '<p class="muted">No research saved for this one.</p>'}</aside>
    </div>`;
  const area = box.querySelector("textarea");
  area.style.height = `${area.scrollHeight + 4}px`;
  const frame = box.querySelector("iframe");
  if (frame) frame.srcdoc = `<body style="margin:8px;font:14.7px Calibri,sans-serif;background:#fff;color:#000">${mine.signature}</body>`;
  fe.dirty = false;
}

function feRender() { feRenderFrom(); feRenderList(); feRenderDetail(); }

async function loadFirstEmails(keepText = false) {
  [fe.data] = await Promise.all([request("/api/first-emails"), feAuto().catch(() => { feEl("auto").hidden = true; })]);
  if (!feDraft()) fe.open = null;
  if (keepText && fe.dirty) { feRenderFrom(); feRenderList(); } else feRender();
}
async function feLoadMissing() {
  try { fe.missing = (await request("/api/first-emails/missing")).leads; fe.missingError = ""; }
  catch (error) { fe.missing = []; fe.missingError = error.message; }
  if (fe.data) feRenderList();
}

async function feSave() {
  const form = feEl("detail").querySelector("#fe-form");
  if (!form || !fe.dirty) return;
  await request(`/api/first-emails/${fe.open}`, { method: "PATCH", body: JSON.stringify({
    subject: form.elements.subject.value, body: form.elements.body.value, mailbox_id: fe.box,
    ...(form.elements.to_email ? { to_email: form.elements.to_email.value } : {}) }) });
  fe.dirty = false;
}
/* Edits are kept before anything redraws the email: another lead, another mailbox, another tab. */
async function feLeave() {
  try { await feSave(); return true; } catch (error) { feMessage(error.message, true); return false; }
}
const feSend = (id) => request(`/api/first-emails/${id}/send`, { method: "POST", body: JSON.stringify({ mailbox_id: fe.box }) });

document.querySelectorAll('[data-page-nav="first-emails"]').forEach((button) => button.addEventListener("click", () => {
  loadFirstEmails(true).catch((error) => feMessage(error.message, true));
  feLoadMissing();
}));

feEl("tabs").addEventListener("click", async (e) => {
  const tab = e.target.closest("[data-fe-tab]")?.dataset.feTab;
  if (!tab || !(await feLeave())) return;
  fe.tab = tab;
  fe.open = null;
  await loadFirstEmails().catch((error) => feMessage(error.message, true));
});
feEl("search").addEventListener("input", (e) => { fe.q = e.target.value; if (fe.data) feRenderList(); });

feEl("mailbox").addEventListener("change", async (e) => {
  const next = Number(e.target.value);
  if (!(await feLeave())) { e.target.value = String(fe.box); return; }
  fe.box = next;
  await loadFirstEmails().catch((error) => feMessage(error.message, true));
});
feEl("role").addEventListener("change", async (e) => {
  const title = e.target.value;
  if (!fe.box || !(await feLeave())) return;
  try {
    await request(`/api/followups/mailboxes/${fe.box}`, { method: "PATCH", body: JSON.stringify({ sender_title: title }) });
    await loadFirstEmails();
    feMessage("Title saved.");
  } catch (error) { feMessage(error.message, true); }
});

feEl("list").addEventListener("click", async (e) => {
  const open = e.target.closest("[data-fe-open]")?.dataset.feOpen;
  const write = e.target.closest("[data-fe-write]");
  if (open && (await feLeave())) {
    fe.open = Number(open);
    await loadFirstEmails().catch((error) => feMessage(error.message, true));
    if (window.innerWidth < 1000) feEl("detail").scrollIntoView({ block: "start" });
  }
  if (write) {
    write.disabled = true;
    write.textContent = "Researching…";
    feMessage("Harvey is reading the website and writing the email. This takes about a minute.", false, true);
    try {
      const { id } = await request(`/api/first-emails/write/${write.dataset.feWrite}`, { method: "POST" });
      fe.tab = "draft"; fe.open = id; fe.dirty = false;
      await Promise.all([loadFirstEmails(), feLoadMissing()]);
      feMessage("The draft is ready. Read it before you send it.");
    } catch (error) { feMessage(error.message, true); feRenderList(); }
  }
});
feEl("list").addEventListener("change", (e) => {
  const id = Number(e.target.dataset.fePick);
  if (!id) return;
  if (e.target.checked) fe.picked.add(id); else fe.picked.delete(id);
  feRenderList();
});
feEl("all").addEventListener("change", (e) => {
  for (const d of feRows()) if (d.status === "draft" && !d.hold) { if (e.target.checked) fe.picked.add(d.id); else fe.picked.delete(d.id); }
  if (!e.target.checked) fe.picked.clear();
  feRenderList();
});

feEl("detail").addEventListener("input", () => { fe.dirty = true; });
feEl("detail").addEventListener("click", async (e) => {
  if (e.target.closest("[data-fe-save]") && (await feLeave())) { await loadFirstEmails(); feMessage("Saved."); }
});
feEl("detail").addEventListener("click", async (e) => {
  const hold = e.target.closest("[data-fe-hold]");
  if (!hold || !(await feLeave())) return;
  try {
    await request(`/api/first-emails/${fe.open}`, { method: "PATCH", body: JSON.stringify({ hold: Boolean(hold.dataset.feHold) }) });
    await loadFirstEmails();
  } catch (error) { feMessage(error.message, true); }
});
feEl("detail").addEventListener("submit", async (e) => {
  e.preventDefault();
  const d = feDraft();
  if (!d || fe.busy || !(await feLeave())) return;
  const to = e.target.elements.to_email?.value || d.to_email;
  if (!window.confirm(`Send this email to ${to} from ${feBox().address}?${d.note ? `\n\n${d.hold ? "ON HOLD" : "Check first"}: ${d.note}` : ""}`)) return;
  const button = e.target.querySelector('[type="submit"]');
  button.disabled = true;
  button.textContent = "Sending…";
  fe.busy = true;
  let said = [];
  try {
    const sent = await feSend(d.id);
    said = [`Sent to ${sent.to_email}. It shows in Outlook's Sent folder in about a minute.`];
    fe.open = null;
  } catch (error) { said = [error.message, true]; }
  fe.busy = false;
  await loadFirstEmails().catch(() => {});
  feMessage(...said);
});

feEl("send-many").addEventListener("click", async () => {
  if (fe.busy) { fe.stop = true; feMessage("Stopping. No more emails will go out.", false, true); return; }
  if (!(await feLeave())) return;
  const ids = [...fe.picked];
  const flagged = ids.map((id) => feDraft(id)).filter((d) => d?.note);
  const minutes = Math.ceil(((ids.length - 1) * FE_GAP) / 60);
  if (!window.confirm(`Send ${ids.length} ${ids.length === 1 ? "email" : "emails"} from ${feBox().address}?${ids.length > 1 ? ` They go out ${FE_GAP} seconds apart, about ${minutes} min in all. Keep Harvey open.` : ""}${flagged.length ? `\n\nThese have a note to check first: ${flagged.map((d) => d.company).join(", ")}` : ""}`)) return;
  fe.busy = true;
  fe.stop = false;
  feEl("mailbox").disabled = true;
  feRender();
  let sent = 0, refused = 0;               // refused: failures at the mail server in a row
  const failed = [];
  for (const [index, id] of ids.entries()) {
    if (fe.stop) break;
    const name = feDraft(id)?.company || "this lead";
    feMessage(`Sending ${index + 1} of ${ids.length}: ${name}…`, false, true);
    try { await feSend(id); sent += 1; refused = 0; } catch (error) {
      failed.push(`${name}: ${error.message}`);
      refused = /^Sending to .* failed/.test(error.message) ? refused + 1 : 0;
    }
    fe.picked.delete(id);
    await loadFirstEmails(true).catch(() => {});
    if (!feCanSend() || refused === 3) break;       // the mail server is refusing: trying the rest would only make it worse
    for (let s = 0; s < FE_GAP && index < ids.length - 1 && !fe.stop; s += 1) await new Promise((done) => setTimeout(done, 1000));
  }
  fe.busy = false;
  feEl("mailbox").disabled = false;
  await loadFirstEmails(true).catch(() => {});
  const left = ids.length - sent - failed.length;
  feMessage(`${sent} sent.${refused === 3 ? " Stopped: the mail server refused 3 in a row." : ""}${left ? ` ${left} not sent yet.` : ""}${failed.length ? ` Problems: ${failed.join(" | ")}` : ""}`, failed.length > 0, true);
});

/* The monthly number in the email: only the owner sees and changes it. */
async function feEstimate(change) {
  const d = await request("/api/first-emails/estimate", change ? { method: "PUT", body: JSON.stringify(change) } : {});
  feEl("estimate").hidden = false;
  feEl("estimate-form").elements.enabled.checked = d.enabled;
  feEl("kinds").innerHTML = d.kinds.map((k) => `<div data-kind="${k.key}"><span>${escapeHtml(k.label)}</span><input type="number" min="1" max="1000" required value="${k.customers}" aria-label="${escapeHtml(k.label)}: customers a month"> × <input type="number" min="1" max="100000" required value="${k.value}" aria-label="${escapeHtml(k.label)}: value of one customer"></div>`).join("");
  return d;
}
document.querySelectorAll('[data-page-nav="first-emails"]').forEach((b) => b.addEventListener("click", () => feEstimate().catch(() => { feEl("estimate").hidden = true; })));
feEl("estimate-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const numbers = Object.fromEntries([...feEl("kinds").children].map((row) => [row.dataset.kind, [...row.querySelectorAll("input")].map((x) => Number(x.value))]));
  try {
    const d = await feEstimate({ enabled: e.target.elements.enabled.checked, numbers });
    if (!fe.dirty) await loadFirstEmails();
    feMessage(`Saved. ${d.changed} unsent ${d.changed === 1 ? "draft" : "drafts"} updated.`);
  } catch (error) { feMessage(error.message, true); }
});

/* First emails that go out by themselves: only the owner sees and changes this. */
const feHour = (h) => new Date(2000, 0, 1, h).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
async function feAuto(change) {
  const a = await request("/api/first-emails/auto", change ? { method: "PUT", body: JSON.stringify(change) } : {});
  fe.auto = a;
  feEl("auto").hidden = false;
  feEl("auto-state").textContent = a.enabled ? `On, ${feHour(a.from_hour)} to ${feHour(a.to_hour)}. ${a.ready} checked ${a.ready === 1 ? "lead is" : "leads are"} ready, ${a.held} wait for you.` : `Off. ${a.ready} checked ${a.ready === 1 ? "lead is" : "leads are"} ready.`;
  feEl("auto-boxes").innerHTML = a.enabled ? a.boxes.filter((b) => b.on).map((b) => {
    const goal = b.target || a.high;
    const next = b.note || (b.target && b.sent >= b.target ? "Done for today." : !a.open_now ? `Starts at ${feHour(a.from_hour)}.` : b.next_at ? `Next one around ${slShowTime(b.next_at)}.` : "Starts in a minute.");
    return `<li><strong>${escapeHtml(b.name || b.address)}</strong><span>${b.sent} of ${b.target || `${a.low} to ${a.high}`} sent today</span><progress max="${goal}" value="${Math.min(b.sent, goal)}" aria-label="${escapeHtml(b.name || b.address)}: sent today"></progress><small class="${b.note ? "fe-problem" : "muted"}">${escapeHtml(next)}</small></li>`;
  }).join("") : "";
  const form = feEl("auto-form");
  if (change || !form.closest("details").open) {
    form.elements.enabled.checked = a.enabled;
    feEl("auto-pick").innerHTML = a.boxes.map((b) => `<label class="mt-inline"><input type="checkbox" value="${b.id}"${b.on ? " checked" : ""}> ${escapeHtml(b.name || "No name")} · ${escapeHtml(b.address)}</label>`).join("");
    for (const name of ["from_hour", "to_hour"]) form.elements[name].innerHTML = Array.from({ length: 24 }, (_, h) => `<option value="${h}">${feHour(h)}</option>`).join("");
    for (const name of ["low", "high", "from_hour", "to_hour"]) form.elements[name].value = a[name];
  }
}
feEl("auto-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target.elements;
  try {
    await feAuto({ enabled: f.enabled.checked, mailboxes: [...feEl("auto-pick").querySelectorAll("input:checked")].map((x) => Number(x.value)),
      ...Object.fromEntries(["low", "high", "from_hour", "to_hour"].map((n) => [n, Number(f[n].value)])) });
    if (fe.data && !fe.dirty) feRender();
    feMessage(fe.auto.enabled ? "Saved. Harvey sends them by itself while it is open." : "Saved. Automatic emails are off.");
  } catch (error) { feMessage(error.message, true); }
});
setInterval(() => { if (!feEl("auto").hidden && !pageViews["first-emails"].hidden && !document.hidden) feAuto().catch(() => {}); }, 60000);
