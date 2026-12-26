/* Meetings, proposals (with the owner's price rules) and won clients.
 * Loaded after lead-finder.js; reuses request(), escapeHtml(), setMessage(), slLink(), slUtc() and slLocalInput(). */

const dl = { meetings: null, proposals: null, clients: null, open: { proposals: null, clients: null }, client: null, form: null, busy: false };
const dlEl = (id) => document.querySelector(`#${id}`);
for (const page of ["meetings", "proposals", "clients"]) pageViews[page] = dlEl(`${page}-page`);
const DL_PREFIX = { meetings: "mt", proposals: "pr", clients: "cl" };
const dlClear = {};
function dlMessage(page, text, isError = false) {
  clearTimeout(dlClear[page]);
  setMessage(dlEl(`${DL_PREFIX[page]}-message`), text, isError);
  if (isError) dlEl(`${DL_PREFIX[page]}-message`).scrollIntoView({ block: "center" });      // a long form hides the top of the page
  if (!isError) dlClear[page] = setTimeout(() => setMessage(dlEl(`${DL_PREFIX[page]}-message`), ""), 9000);
}
const dlJson = (path, method, body) => request(`/api/deals/${path}`, { method, ...(body ? { body: JSON.stringify(body) } : {}) });
async function dlDo(page, work, said) {
  if (dl.busy) return;
  dl.busy = true;
  document.body.classList.add("dl-busy");
  let text = [said];
  try { const answer = await work(); if (typeof answer === "string") text = [answer]; } catch (error) { text = [error.message, true]; }
  dl.busy = false;
  document.body.classList.remove("dl-busy");
  if (text[0]) dlMessage(page, ...text);
}
const dlLeadOptions = (leads, picked, empty) => `<option value="">${empty}</option>${leads.map((l) => `<option value="${l.id}"${l.id === picked ? " selected" : ""}>${escapeHtml(l.label)}</option>`).join("")}`;

/* ---------- meetings ---------- */

const mtTime = (at) => slUtc(at);
function mtRender() {
  const d = dl.meetings, now = Date.now(), days = {};
  const today = new Date().toDateString();
  for (const m of d.meetings) (days[mtTime(m.at).toDateString()] ||= []).push(m);
  const card = (m) => {
    const at = mtTime(m.at), past = at.getTime() + 30 * 60000 < now, who = m.company || m.name || m.email;
    const stamp = (t) => new Date(t).toISOString().replace(/[-:]|\.\d+/g, "");
    const google = `https://calendar.google.com/calendar/render?${new URLSearchParams({ action: "TEMPLATE", text: `Call with ${who}`, dates: `${stamp(at)}/${stamp(at.getTime() + 30 * 60000)}`, details: m.note })}`;
    return `<li class="mt-row"><time>${at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</time>
      <div class="mt-who"><strong>${escapeHtml(who)}</strong><small class="muted">${escapeHtml([m.name !== who && m.name, m.note, m.stage].filter(Boolean).join(" · "))}</small>${m.event ? `<small>${m.event.booked ? `In Google Calendar${m.event.invited ? ", client invited" : ""}` : "Not confirmed by Google. Press Change and book it again."}${m.event.meet ? ` · ${slLink(m.event.meet, "Meet link")}` : ""}</small>` : ""}</div>
      <div class="dm-actions">${past ? `<button type="button" class="button primary" data-mt-done="${m.lead_id}">It took place</button><button type="button" class="button quiet" data-mt-edit="${m.lead_id}">Move it</button>`
        : `<button type="button" class="button" data-mt-outlook="${m.lead_id}">Add to Outlook</button>${m.event ? "" : d.calendar.connected ? `<button type="button" class="button" data-mt-edit="${m.lead_id}">Google Calendar</button>` : `<a class="button" href="${escapeHtml(google)}" target="_blank" rel="noopener noreferrer">Google Calendar</a>`}<button type="button" class="button quiet" data-mt-edit="${m.lead_id}">Change</button><button type="button" class="button quiet" data-mt-clear="${m.lead_id}">Cancel</button>`}</div></li>`;
  };
  dlEl("mt-list").innerHTML = Object.entries(days).map(([day, list]) => {
    const late = new Date(day) < new Date(today);
    return `<section class="os-card mt-day${late ? " late" : ""}"><h3>${day === today ? "Today" : new Date(day).toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" })}${late ? ' <span class="muted">what happened?</span>' : ""}</h3><ul>${list.map(card).join("")}</ul></section>`;
  }).join("") || '<div class="os-card mt-day"><p class="empty-state">No meetings yet. Plan one above, or in a lead\'s own window.</p></div>';
  mtCalendar();
  if (!dlEl("mt-lead").value) dlEl("mt-lead").innerHTML = dlLeadOptions(d.leads, null, "Choose a lead");
  mtBadge();
}
function mtBadge() {
  const today = new Date().toDateString(), n = (dl.meetings?.meetings || []).filter((m) => mtTime(m.at).toDateString() === today && mtTime(m.at) > Date.now()).length;
  dlEl("mt-badge").hidden = !n;
  dlEl("mt-badge").textContent = n;
}
/* Google Calendar: free times and booking, once the owner has connected it. */
const MT_DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
function mtCalendar() {
  const c = dl.meetings.calendar, on = c.connected;
  dlEl("mt-book").hidden = !on;
  dlEl("mt-save").className = `button${on ? " quiet" : " primary"}`;
  dlEl("mt-save").textContent = on ? "Save without Google" : "Save meeting";
  dlEl("mt-google-state").textContent = on ? `Connected${c.account ? ` · ${c.account}` : ""}` : "Not connected";
  dlEl("mt-google-state").className = `os-chip ${on ? "ok" : "soon"}`;
  dlEl("mt-connect").hidden = on;
  dlEl("mt-hours").hidden = !on;
  if (!dlEl("mt-days").innerHTML) {
    dlEl("mt-days").innerHTML = MT_DAYS.map((d, i) => `<label><input type="checkbox" value="${i}"${c.days.includes(i) ? " checked" : ""}> ${d}</label>`).join("");
    dlEl("mt-from").value = c.from_hour;
    dlEl("mt-to").value = c.to_hour;
  }
  dlEl("mt-left").innerHTML = dl.meetings.left.map((l) => `<p class="fe-note">${escapeHtml(l.who)}: the call on ${escapeHtml(slShowTime(l.start))} is still in your Google Calendar. <button type="button" class="button quiet" data-mt-left="${l.lead_id}">Take it out</button></p>`).join("");
}
let mtTurn = 0;
async function mtFree() {
  const day = dlEl("mt-at").value.slice(0, 10), box = dlEl("mt-times"), turn = ++mtTurn;
  if (!dl.meetings?.calendar.connected || !day) { box.innerHTML = ""; return; }
  box.innerHTML = '<small class="muted">Looking at your calendar…</small>';
  try {
    const { times } = await request(`/api/deals/calendar/free?${new URLSearchParams({ day, minutes: dlEl("mt-minutes").value, ...(dlEl("mt-lead").value ? { lead_id: dlEl("mt-lead").value } : {}) })}`);
    if (turn !== mtTurn) return;
    const now = dlEl("mt-at").value;
    box.innerHTML = times.length ? `<small class="muted">You are free at</small>${times.map((t) => { const at = slLocalInput(t.replace("T", " ").replace("Z", "")); return `<button type="button" class="button quiet${at === now ? " on" : ""}" data-mt-time="${at}">${new Date(t).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</button>`; }).join("")}` : '<small class="muted">No free time on this day, inside your hours for calls.</small>';
  } catch (error) { if (turn === mtTurn) box.innerHTML = `<small class="muted">${escapeHtml(error.message)}</small>`; }
}
for (const id of ["mt-at", "mt-minutes", "mt-lead"]) dlEl(id).addEventListener("change", mtFree);
dlEl("mt-times").addEventListener("click", (e) => { const at = e.target.closest("[data-mt-time]")?.dataset.mtTime; if (at) { dlEl("mt-at").value = at; dlEl("mt-times").querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.mtTime === at)); } });
dlEl("mt-book-go").addEventListener("click", () => {
  const id = Number(dlEl("mt-lead").value), value = dlEl("mt-at").value, invite = dlEl("mt-invite").checked;
  if (!id || !value) { dlMessage("meetings", "Choose the lead and the time.", true); return; }
  dlDo("meetings", async () => {
    const made = await dlJson("calendar/book", "POST", { lead_id: id, at: new Date(value).toISOString(), minutes: Number(dlEl("mt-minutes").value), invite, note: dlEl("mt-note").value.trim() });
    dlEl("mt-form").reset();
    dlEl("mt-times").innerHTML = "";
    await loadMeetings();
    return `Booked in Google Calendar.${made.invited ? " Google sent the client an invitation." : " The client was not told: send them the time yourself."}`;
  });
});
dlEl("mt-script").addEventListener("click", () => dlDo("meetings", async () => { await navigator.clipboard.writeText((await dlJson("calendar/script", "POST")).script); }, "Script copied. Paste it into the new Google project."));
dlEl("mt-link-save").addEventListener("click", () => dlDo("meetings", async () => { const c = await dlJson("calendar", "PUT", { url: dlEl("mt-link").value.trim() }); dlEl("mt-link").value = ""; await loadMeetings(); return `Google Calendar is connected${c.account ? `: ${c.account}` : ""}.`; }));
dlEl("mt-hours-save").addEventListener("click", () => dlDo("meetings", async () => { await dlJson("calendar/hours", "PUT", { from_hour: Number(dlEl("mt-from").value), to_hour: Number(dlEl("mt-to").value), days: [...dlEl("mt-days").querySelectorAll(":checked")].map((x) => Number(x.value)) }); await loadMeetings(); mtFree(); }, "Hours saved."));
dlEl("mt-disconnect").addEventListener("click", () => dlDo("meetings", async () => { await dlJson("calendar", "DELETE"); await loadMeetings(); }, "Harvey forgot the link. Your events stay in Google Calendar."));
dlEl("mt-left").addEventListener("click", (e) => { const id = e.target.closest("[data-mt-left]")?.dataset.mtLeft; if (id) dlDo("meetings", async () => { await dlJson(`calendar/book/${id}`, "DELETE"); await loadMeetings(); }, "Taken out of Google Calendar."); });

async function loadMeetings() { dl.meetings = await request("/api/deals/meetings"); mtRender(); }
const mtSet = (id, at, note) => request(`/api/followups/leads/${id}/meeting`, { method: "PUT", body: JSON.stringify({ at, note }) });
dlEl("mt-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const id = Number(dlEl("mt-lead").value), value = dlEl("mt-at").value;
  if (!id || !value) { dlMessage("meetings", "Choose the lead and the time.", true); return; }
  dlDo("meetings", async () => {
    await mtSet(id, new Date(value).toISOString().slice(0, 19).replace("T", " "), dlEl("mt-note").value.trim());
    e.target.reset();
    await loadMeetings();
  }, "Meeting saved.");
});
dlEl("mt-list").addEventListener("click", (e) => {
  const b = e.target.closest("button"), id = Number(b && Object.values(b.dataset)[0]);
  if (!id) return;
  const m = dl.meetings.meetings.find((x) => x.lead_id === id);
  if ("mtOutlook" in b.dataset) dlDo("meetings", () => dlJson(`meetings/${id}/calendar`, "POST"), "Your calendar opens the meeting. Save it there.");
  else if ("mtEdit" in b.dataset) { dlEl("mt-lead").value = id; dlEl("mt-at").value = slLocalInput(m.at); dlEl("mt-note").value = m.note; if (m.event) dlEl("mt-minutes").value = m.event.minutes; dlEl("mt-at").focus(); mtFree(); }
  else if ("mtClear" in b.dataset) dlDo("meetings", async () => { if (m.event) await dlJson(`calendar/book/${id}`, "DELETE"); await mtSet(id, "", ""); await loadMeetings(); }, m.event?.invited ? "Cancelled. Google told the client." : "Meeting cancelled here. Tell the client yourself.");
  else if ("mtDone" in b.dataset) dlDo("meetings", async () => { await mtSet(id, "", ""); await loadMeetings(); }, "Noted. Next step: a proposal.");
});

/* ---------- proposals ---------- */

const prMoney = (p, v) => `${p.currency} ${v.toLocaleString("en-US", { minimumFractionDigits: v % 1 ? 2 : 0, maximumFractionDigits: 2 })}`;
const PR_STATUS = { draft: "Draft", sent: "Sent", accepted: "Accepted", declined: "Declined" };
function prRender() {
  const d = dl.proposals;
  dlEl("pr-list").innerHTML = d.proposals.map((p) => `<li class="fe-row${p.id === dl.open.proposals ? " open" : ""}"><button type="button" class="fe-open" data-pr-open="${p.id}"><strong>${escapeHtml(p.company)}</strong><small class="muted">${escapeHtml(p.title)} · ${prMoney(p, p.totals.total || p.totals.monthly)}</small></button><span class="os-chip ${p.status === "accepted" ? "ok" : p.status === "sent" ? "info" : "soon"}">${p.expired ? "Expired" : PR_STATUS[p.status]}</span></li>`).join("")
    || '<li class="empty-state">No proposals yet.</li>';
  prDetail();
}
function prItem(i = {}) {
  const units = dl.proposals.units;
  return `<fieldset class="pr-item"><label>Service<input name="service" list="pr-services" maxlength="120" value="${escapeHtml(i.service || "")}"></label>
    <label>Price<input name="price" type="number" min="0" step="0.01" value="${i.price || ""}"></label><label>Qty<input name="qty" type="number" min="0.5" step="0.5" value="${i.qty || 1}"></label>
    <label>Paid<select name="unit">${Object.entries(units).map(([k, v]) => `<option value="${k}"${k === i.unit ? " selected" : ""}>${v}</option>`).join("")}</select></label>
    <button type="button" class="button quiet" data-pr-drop aria-label="Remove this service">Remove</button>
    <label class="pr-wide">What is included<textarea name="details" rows="2" maxlength="1500">${escapeHtml(i.details || "")}</textarea></label></fieldset>`;
}
function prForm(p = {}) {
  const r = dl.proposals.rules;
  return `<form id="pr-form" class="dl-form"><h3>${p.id ? "Change the proposal" : "New proposal"}</h3>
    <div class="dl-grid"><label>Lead<select name="lead_id">${dlLeadOptions(dl.proposals.leads, p.lead_id, "Someone else")}</select></label>
      <label>Client<input name="company" maxlength="160" value="${escapeHtml(p.company || "")}"></label><label>Person<input name="person" maxlength="120" value="${escapeHtml(p.person || "")}"></label></div>
    <label>Title<input name="title" maxlength="160" placeholder="For example: New website for Sun Bakery" value="${escapeHtml(p.title || "")}"></label>
    <label>Introduction<textarea name="intro" rows="3" maxlength="4000" placeholder="What they told you they need, in one or two sentences">${escapeHtml(p.intro || "")}</textarea></label>
    <datalist id="pr-services">${r.prices.map((s) => `<option value="${escapeHtml(s.service)}"></option>`).join("")}</datalist>
    <div id="pr-items">${(p.items || [{}]).map(prItem).join("")}</div><button type="button" class="button quiet" data-pr-add>+ Add a service</button>
    <div class="dl-grid"><label>Discount % (up to ${r.max_discount})<input name="discount" type="number" min="0" max="100" step="0.5" value="${p.discount || 0}"></label>
      <label>Upfront %<input name="upfront" type="number" min="0" max="100" value="${p.upfront ?? r.upfront}"></label><label>Valid until<input name="valid_until" type="date" value="${p.valid_until || ""}"></label></div>
    <div class="dm-actions"><button class="button primary">Save proposal</button><button type="button" class="button quiet" data-pr-close>Close</button></div></form>`;
}
function prRules() {
  const r = dl.proposals.rules;
  return `<form id="pr-rules" class="dl-form"><h3>Prices and rules</h3><p class="muted">Harvey uses these in every proposal and refuses a discount above your limit.</p>
    <div class="dl-grid"><label>Your business name<input name="business" maxlength="80" value="${escapeHtml(r.business)}"></label><label>Contact line<input name="contact" maxlength="200" placeholder="Email, phone, website" value="${escapeHtml(r.contact)}"></label><label>Currency<input name="currency" maxlength="3" value="${escapeHtml(r.currency)}"></label></div>
    <div class="dl-grid"><label>Largest discount %<input name="max_discount" type="number" min="0" max="100" step="0.5" value="${r.max_discount}"></label><label>Upfront payment %<input name="upfront" type="number" min="0" max="100" value="${r.upfront}"></label><label>Valid for (days)<input name="valid_days" type="number" min="1" max="365" value="${r.valid_days}"></label></div>
    <h4>Your prices</h4><div id="pr-prices">${r.prices.map(prPrice).join("")}</div><button type="button" class="button quiet" data-pr-price>+ Add a service</button>
    <label>Terms on every proposal<textarea name="terms" rows="4" maxlength="4000">${escapeHtml(r.terms)}</textarea></label>
    <label>How to pay, on every invoice (your bank or PayPal details)<textarea name="pay_to" rows="3" maxlength="2000">${escapeHtml(r.pay_to)}</textarea></label>
    <label>Checklist for a new client (one step per line)<textarea name="checklist" rows="8">${escapeHtml(r.checklist.join("\n"))}</textarea></label>
    <div class="dm-actions"><button class="button primary">Save</button><button type="button" class="button quiet" data-pr-close>Close</button></div></form>`;
}
function prPrice(p = {}) {
  return `<div class="pr-price"><input name="service" aria-label="Service" maxlength="80" value="${escapeHtml(p.service || "")}"><input name="price" aria-label="Price" type="number" min="0" step="0.01" placeholder="Price" value="${p.price || ""}">
    <select name="unit" aria-label="Paid">${Object.entries(dl.proposals.units).map(([k, v]) => `<option value="${k}"${k === p.unit ? " selected" : ""}>${v}</option>`).join("")}</select><button type="button" class="button quiet" data-pr-drop aria-label="Remove">Remove</button></div>`;
}
function prDetail() {
  const box = dlEl("pr-detail"), d = dl.proposals;
  if (dl.form === "rules") { box.innerHTML = prRules(); return; }
  if (dl.form) { box.innerHTML = prForm(dl.form === "new" ? {} : dl.form); return; }
  const p = d.proposals.find((x) => x.id === dl.open.proposals);
  if (!p) {
    box.innerHTML = d.rules.prices.some((x) => x.price) ? '<p class="empty-state">Choose a proposal, or make a new one.</p>' : '<p class="empty-state">First set your prices once. Harvey never makes up a price.</p><div class="dm-actions pr-center"><button type="button" class="button primary" data-pr-rules>Set your prices</button></div>';
    return;
  }
  const t = p.totals, row = (label, value) => `<div><dt>${label}</dt><dd>${value}</dd></div>`;
  const next = { draft: [["sent", "I sent it", 1]], sent: [["accepted", "They accepted", 1], ["declined", "They declined"], ["draft", "Change it"]], accepted: [], declined: [["sent", "Open it again"]] }[p.status];
  box.innerHTML = `<header class="fe-head"><div><h3>${escapeHtml(p.title)}</h3><small class="muted">${escapeHtml([p.company, p.person].filter(Boolean).join(" · "))} · ${p.expired ? "expired" : "valid until"} ${lfDay(p.valid_until)}</small></div><span class="os-chip">${PR_STATUS[p.status]}</span></header>
    ${p.intro ? `<p>${escapeHtml(p.intro)}</p>` : ""}
    <div class="pr-table"><table><thead><tr><th>Service</th><th>Qty</th><th>Price</th><th>Amount</th></tr></thead><tbody>${p.items.map((i) => `<tr><td><strong>${escapeHtml(i.service)}</strong>${i.details ? `<small class="muted">${escapeHtml(i.details)}</small>` : ""}</td><td>${i.qty}</td><td>${prMoney(p, i.price)} <small class="muted">${d.units[i.unit]}</small></td><td>${prMoney(p, i.price * i.qty)}</td></tr>`).join("")}</tbody></table></div>
    <dl class="pr-sums">${t.off ? row("Subtotal", prMoney(p, t.once)) + row(`Discount (${p.discount}%)`, `-${prMoney(p, t.off)}`) : ""}${t.once ? row("Total", `<b>${prMoney(p, t.total)}</b>`) : ""}${t.monthly ? row("Monthly", prMoney(p, t.monthly)) : ""}${t.upfront ? row(`To start (${p.upfront}%)`, prMoney(p, t.upfront)) : ""}</dl>
    <div class="dm-actions"><button type="button" class="button primary" data-pr-pdf>Make the PDF</button><button type="button" class="button" data-pr-copy>Copy as email text</button>${p.status === "draft" ? '<button type="button" class="button" data-pr-edit>Change</button><button type="button" class="button quiet" data-pr-delete>Delete draft</button>' : '<button type="button" class="button quiet" data-pr-again>Make a copy</button>'}</div>
    ${next.length ? `<div class="pr-next"><p class="muted">Harvey sends nothing. ${p.status === "draft" ? "Send it from your own mailbox, then tell Harvey:" : "What did they say?"}</p><div class="dm-actions">${next.map(([s, label]) => `<button type="button" class="button" data-pr-status="${s}">${label}</button>`).join("")}</div></div>` : ""}
    ${p.status === "accepted" ? '<p class="fe-note">Won. The project and its checklist are on the Clients page, and its invoice is ready to make on the Invoices page.</p>' : ""}`;
}
async function loadProposals() { dl.proposals = await request("/api/deals/proposals"); prRender(); }
const prRows = (box) => [...box.children].map((row) => Object.fromEntries([...row.querySelectorAll("[name]")].map((x) => [x.name, x.type === "number" ? Number(x.value) : x.value])));
dlEl("pr-new").addEventListener("click", () => { dl.form = "new"; prDetail(); });
dlEl("pr-open-rules").addEventListener("click", () => { dl.form = "rules"; prDetail(); });
dlEl("pr-list").addEventListener("click", (e) => { const id = e.target.closest("[data-pr-open]")?.dataset.prOpen; if (id) { dl.open.proposals = Number(id); dl.form = null; prRender(); } });
dlEl("pr-detail").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = Object.fromEntries(new FormData(e.target));
  if (e.target.id === "pr-rules") {
    dlDo("proposals", async () => {
      await dlJson("rules", "PUT", { business: f.business, contact: f.contact, currency: f.currency, max_discount: Number(f.max_discount), upfront: Number(f.upfront), valid_days: Number(f.valid_days), terms: f.terms, pay_to: f.pay_to, prices: prRows(dlEl("pr-prices")), checklist: f.checklist.split("\n") });
      dl.form = null;
      await loadProposals();
    }, "Prices and rules saved.");
    return;
  }
  const id = dl.form?.id;
  dlDo("proposals", async () => {
    const saved = await dlJson(id ? `proposals/${id}` : "proposals", id ? "PUT" : "POST", { lead_id: Number(f.lead_id) || null, company: f.company, person: f.person, title: f.title, intro: f.intro, items: prRows(dlEl("pr-items")), discount: Number(f.discount), upfront: f.upfront === "" ? null : Number(f.upfront), valid_until: f.valid_until });
    dl.form = null;
    dl.open.proposals = saved.id;
    await loadProposals();
  }, "Proposal saved.");
});
dlEl("pr-detail").addEventListener("change", (e) => {
  if (e.target.name === "lead_id") {
    const lead = dl.proposals.leads.find((l) => l.id === Number(e.target.value)), form = e.target.form;
    if (lead) { form.elements.company.value = lead.company; form.elements.person.value = lead.name; }
  }
  if (e.target.name === "service" && e.target.closest(".pr-item")) {
    const known = dl.proposals.rules.prices.find((p) => p.service.toLowerCase() === e.target.value.trim().toLowerCase()), row = e.target.closest(".pr-item");
    if (known) { row.querySelector('[name="price"]').value = known.price || ""; row.querySelector('[name="unit"]').value = known.unit; }
  }
});
dlEl("pr-detail").addEventListener("click", (e) => {
  const b = e.target.closest("button"), id = dl.open.proposals;
  if (!b) return;
  const has = (name) => name in b.dataset;
  if (has("prAdd")) dlEl("pr-items").insertAdjacentHTML("beforeend", prItem());
  else if (has("prPrice")) dlEl("pr-prices").insertAdjacentHTML("beforeend", prPrice());
  else if (has("prDrop")) b.parentElement.remove();
  else if (has("prClose")) { dl.form = null; prDetail(); }
  else if (has("prRules")) { dl.form = "rules"; prDetail(); }
  else if (has("prEdit")) { dl.form = dl.proposals.proposals.find((p) => p.id === id); prDetail(); }
  else if (has("prAgain")) { dl.form = { ...dl.proposals.proposals.find((p) => p.id === id), id: undefined, valid_until: "" }; prDetail(); }
  else if (has("prDelete")) dlDo("proposals", async () => { await dlJson(`proposals/${id}`, "DELETE"); await loadProposals(); }, "Draft deleted.");
  else if (has("prPdf")) { dlMessage("proposals", "Making the PDF…"); dlDo("proposals", async () => `Saved and opened: ${(await dlJson(`proposals/${id}/pdf`, "POST")).path}`); }
  else if (has("prCopy")) dlDo("proposals", async () => { await navigator.clipboard.writeText((await dlJson(`proposals/${id}/text`, "GET")).text); }, "Copied. Paste it into your email.");
  else if (has("prStatus")) dlDo("proposals", async () => { await dlJson(`proposals/${id}/status`, "POST", { status: b.dataset.prStatus }); await loadProposals(); }, b.dataset.prStatus === "accepted" ? "Congratulations. The client's checklist is on the Clients page." : "Saved.");
});

/* ---------- clients ---------- */

const CL_STATUS = { discovery: "Starting", information_pending: "Waiting for the client", active_delivery: "In work", review: "Client is reviewing", complete: "Finished", paused: "Paused" };
function clRender() {
  dlEl("cl-list").innerHTML = dl.clients.clients.map((c) => `<li class="fe-row${c.id === dl.open.clients ? " open" : ""}"><button type="button" class="fe-open" data-cl-open="${c.id}"><strong>${escapeHtml(c.company)}</strong><small class="muted">${CL_STATUS[c.status]}${c.due ? ` · until ${lfDay(c.due)}` : ""}</small></button><small class="muted">${c.done} of ${c.tasks}</small></li>`).join("")
    || '<li class="empty-state">No clients yet. Move a lead to Won on the deal board, or mark a proposal as accepted.</li>';
  const c = dl.client, box = dlEl("cl-detail");
  if (!c) { box.innerHTML = `<p class="empty-state">${dl.clients.clients.length ? "Choose a client to see what is left to do." : "A won client gets a checklist here."}</p>`; return; }
  box.innerHTML = `<header class="fe-head"><div><h3>${escapeHtml(c.project_name)}</h3><small class="muted">${escapeHtml([c.company, c.person, c.email].filter(Boolean).join(" · "))}</small></div></header>
    <div class="dl-form"><div class="dl-grid"><label>Where it stands<select data-cl-field="status">${Object.entries(CL_STATUS).map(([k, v]) => `<option value="${k}"${k === c.status ? " selected" : ""}>${v}</option>`).join("")}</select></label><label>Promised for<input type="date" data-cl-field="due" value="${c.due || ""}"></label></div></div>
    ${c.service_scope ? `<p class="lf-about">${escapeHtml(c.service_scope)}</p>` : ""}
    <div class="ls-bar"><span style="width:${c.tasks ? Math.round((c.done / c.tasks) * 100) : 0}%"></span></div>
    <ul class="cl-tasks">${c.checklist.map((t) => `<li><label><input type="checkbox" data-cl-task="${t.id}"${t.status === "completed" ? " checked" : ""}> <span>${escapeHtml(t.title)}</span></label></li>`).join("")}</ul>
    <form id="cl-add" class="cl-add"><input name="title" maxlength="200" placeholder="Add a step" aria-label="Add a step" required><button class="button">Add</button></form>
    <div class="dl-form"><label>Notes for the team (never passwords)<textarea rows="4" maxlength="10000" data-cl-field="notes">${escapeHtml(c.notes || "")}</textarea></label></div>`;
}
async function loadClients() { dl.clients = await request("/api/deals/clients"); clRender(); }
const clTake = async (work) => { dl.client = await work; await loadClients(); };
dlEl("cl-list").addEventListener("click", (e) => { const id = Number(e.target.closest("[data-cl-open]")?.dataset.clOpen); if (id) dlDo("clients", async () => { dl.open.clients = id; dl.client = await dlJson(`clients/${id}`, "GET"); clRender(); }); });
dlEl("cl-detail").addEventListener("change", (e) => {
  const field = e.target.dataset.clField, task = e.target.dataset.clTask, id = dl.open.clients;
  if (field) dlDo("clients", () => clTake(dlJson(`clients/${id}`, "PATCH", { [field]: e.target.value })), "Saved.");
  if (task) dlDo("clients", () => clTake(dlJson(`clients/${id}/tasks/${task}`, "POST", { status: e.target.checked ? "completed" : "todo" })));
});
dlEl("cl-detail").addEventListener("submit", (e) => { e.preventDefault(); const title = e.target.elements.title.value.trim(); if (title) dlDo("clients", () => clTake(dlJson(`clients/${dl.open.clients}/tasks`, "POST", { title }))); });

for (const [page, load] of [["meetings", loadMeetings], ["proposals", loadProposals], ["clients", loadClients]])
  document.querySelectorAll(`[data-page-nav="${page}"]`).forEach((b) => b.addEventListener("click", () => load().catch((error) => dlMessage(page, error.message, true))));
setInterval(() => { if (token && currentUser?.role === "admin" && !document.hidden && pageViews.meetings.hidden) request("/api/deals/meetings").then((d) => { dl.meetings = d; mtBadge(); }).catch(() => {}); }, 300000);

/* ---------- the dashboard: the whole way from a found lead to a client ---------- */

async function dlHome() {
  if (currentUser?.role !== "admin") return;
  const [found, meetings, offers, clients, bills] = await Promise.all([request("/api/lead-finder"), request("/api/deals/meetings"), request("/api/deals/proposals"), request("/api/deals/clients"), request("/api/deals/invoices")]);
  dl.meetings = meetings;
  mtBadge();
  const next = meetings.meetings.find((m) => mtTime(m.at) > Date.now()), sent = offers.proposals.filter((p) => p.status === "sent").length, active = clients.clients.filter((c) => c.status !== "complete").length;
  const tiles = [["lead-finder", "Leads found", found.counts.business + found.counts.no_website, found.settings.enabled ? "Harvey searches by itself" : "Automatic search is off"], ["lead-finder", "Asking for work now", found.counts.request, "open requests to answer"],
    ["meetings", "Meetings", meetings.meetings.filter((m) => mtTime(m.at) > Date.now()).length, next ? `next: ${slShowTime(next.at)}` : "none planned"], ["proposals", "Proposals", sent, "waiting for an answer"], ["clients", "Clients", active, "projects in work"],
    ["invoices", "Invoices", bills.invoices.filter((i) => i.open > 0).length, bills.sums.filter((s) => s.open).map((s) => `${prMoney(s, s.open)} to come`).join(", ") || "nothing open"]];
  dlEl("hm-ways").innerHTML = tiles.filter(([page]) => pageAllowed(page)).map(([page, label, n, note]) => `<button type="button" class="os-card" data-hm-go="${page}"><small>${label}</small><strong>${n.toLocaleString("en-US")}</strong><small class="muted">${escapeHtml(note)}</small></button>`).join("");
}
dlEl("hm-ways").addEventListener("click", (e) => { const page = e.target.closest("[data-hm-go]")?.dataset.hmGo; if (page) document.querySelector(`.nav-item[data-page-nav="${page}"]`).click(); });
