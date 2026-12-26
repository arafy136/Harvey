/* Invoices, their card links from Payment Studio, and payments. Loaded after deals.js; reuses its dl* helpers. Harvey takes no money. */

pageViews.invoices = dlEl("invoices-page");
DL_PREFIX.invoices = "iv";
const iv = { data: null, open: null, form: false, checked: 0 };
const IV_STATE = { draft: ["Draft", "soon"], sent: ["Sent", "info"], part: ["Partly paid", "info"], late: ["Late", "bad"], paid: ["Paid", "ok"], void: ["Cancelled", "soon"] };
const ivToday = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);
const ivChip = (i) => `<span class="os-chip ${IV_STATE[i.state][1]}">${IV_STATE[i.state][0]}</span>`;

function ivRender() {
  const d = iv.data, none = { currency: d.currency, open: 0, late: 0, month: 0 };
  dlEl("iv-sums").innerHTML = (d.sums.length ? d.sums : [none]).map((s) => [["Still to come", s.open], ["Late", s.late], ["Received this month", s.month]].map(([label, v]) => `<div><dt>${label}</dt><dd>${prMoney(s, v)}</dd></div>`).join("")).join("");
  dlEl("iv-ready").innerHTML = d.ready.map((p) => `<li><div class="mt-who"><strong>${escapeHtml(p.company)}</strong><small class="muted">${escapeHtml(p.title)}</small></div><div class="dm-actions">${p.parts.map(([part, label, amount]) => `<button type="button" class="button" data-iv-make="${p.id}" data-part="${escapeHtml(part)}">${escapeHtml(label)}: ${prMoney({ currency: d.currency }, amount)}</button>`).join("")}</div></li>`).join("");
  ivStudio();
  dlEl("iv-ready-card").hidden = !d.ready.length;
  dlEl("iv-list").innerHTML = d.invoices.map((i) => `<li class="fe-row${i.id === iv.open ? " open" : ""}"><button type="button" class="fe-open" data-iv-open="${i.id}"><strong>${escapeHtml(i.company)}</strong><small class="muted">${i.number} · ${prMoney(i, i.total)}</small></button>${ivChip(i)}</li>`).join("") || '<li class="empty-state">No invoices yet.</li>';
  ivDetail();
}

function ivForm() {
  const d = iv.data;
  return `<form id="iv-form" class="dl-form"><h3>New invoice</h3><p class="muted">For work without a proposal. An accepted proposal gets its invoice with one button.</p>
    <div class="dl-grid"><label>Lead<select name="lead_id">${dlLeadOptions(d.leads, null, "Someone else")}</select></label><label>Client<input name="company" maxlength="160"></label><label>Person<input name="person" maxlength="120"></label></div>
    <div id="iv-items">${ivItem()}</div><button type="button" class="button quiet" data-iv-add>+ Add a line</button>
    <div class="dl-grid"><label>Days to pay<input name="days" type="number" min="0" max="120" value="7"></label></div>
    <div class="dm-actions"><button class="button primary">Make the invoice</button><button type="button" class="button quiet" data-iv-close>Close</button></div></form>`;
}
const ivItem = () => `<div class="iv-item"><input name="service" aria-label="What for" maxlength="160" placeholder="What for"><input name="price" aria-label="Price" type="number" min="0" step="0.01" placeholder="Price"><input name="qty" aria-label="Quantity" type="number" min="0.5" step="0.5" value="1"><button type="button" class="button quiet" data-iv-drop>Remove</button></div>`;

/* The card link of one invoice. */
const IV_LINK = { making: ["No answer yet", "warn"], pending: ["Waiting for the client", "info"], processing: ["Being processed", "info"], paid: ["Paid by card", "ok"], left: ["Not followed any more", "soon"] };
function ivCard(i) {
  const l = i.link, on = iv.data.card.connected, live = l && l.status !== "canceled", test = l?.mode === "test";
  const again = !live || l.status === "making" || l.status === "left" || (l.status === "paid" && test) || (l.status === "paid" && i.open > 0);
  if (i.status === "void" || (!live && (!on || i.state === "paid"))) return "";
  const email = iv.data.leads.find((x) => x.id === i.lead_id)?.email || "";
  return `<div class="pr-next iv-card"><h4>Card payment ${live ? `<span class="os-chip ${IV_LINK[l.status][1]}">${test && l.status === "paid" ? "Test payment worked" : IV_LINK[l.status][0]}</span>${test ? ' <span class="os-chip warn">Test mode</span>' : ""}` : ""}</h4>
    ${live && l.url ? `<p class="iv-link">${slLink(l.url, escapeHtml(l.url))}</p>` : ""}${test && live ? '<p class="fe-note">This link is in Stripe test mode: no real money moves, and Harvey does not count it. Switch Payment Studio to Live before you send a link to a client.</p>' : ""}
    ${live && ["pending", "making"].includes(l.status) ? `<div class="dm-actions">${l.url ? '<button type="button" class="button" data-iv-link-copy>Copy link</button>' : ""}<button type="button" class="button quiet" data-iv-link-cancel>Cancel link</button></div>` : ""}
    ${on && again && i.state !== "paid" ? `<form id="iv-card" class="iv-card-form"><input name="email" type="email" maxlength="200" required placeholder="Client's email, for the Stripe receipt" aria-label="Client's email" value="${escapeHtml(email)}"><button class="button">${live && l.status === "making" ? "Try again" : `Make a card link for ${prMoney(i, i.status === "draft" ? i.total : i.open)}`}</button></form>` : ""}</div>`;
}
function ivStudio() {
  const c = iv.data.card;
  dlEl("iv-studio-state").textContent = c.connected ? `Connected · ${c.site}` : "Not connected";
  dlEl("iv-studio-state").className = `os-chip ${c.connected ? "ok" : "soon"}`;
  dlEl("iv-studio-form").hidden = c.connected;
  dlEl("iv-studio-on").hidden = !c.connected;
  const notify = dlEl("iv-studio-form").elements.notify;
  if (!notify.value) notify.value = currentUser?.email || "";
}
async function ivCheck() {
  if (!iv.data.card.connected || Date.now() - iv.checked < 60000 || !iv.data.invoices.some((i) => i.link && ["making", "pending", "processing"].includes(i.link.status))) return;
  iv.checked = Date.now();
  if ((await dlJson("card/check", "POST")).changed && !iv.form) await loadInvoices();
}

function ivDetail() {
  const box = dlEl("iv-detail"), d = iv.data;
  if (iv.form) { box.innerHTML = ivForm(); return; }
  const i = d.invoices.find((x) => x.id === iv.open);
  if (!i) { box.innerHTML = `<p class="empty-state">${d.invoices.length ? "Choose an invoice." : "When a proposal is accepted, its invoice is ready to make here."}</p>`; return; }
  const row = (label, value) => `<div><dt>${label}</dt><dd>${value}</dd></div>`;
  box.innerHTML = `<header class="fe-head"><div><h3>${i.number}</h3><small class="muted">${escapeHtml([i.company, i.person, i.title].filter(Boolean).join(" · "))}</small></div>${ivChip(i)}</header>
    ${d.pay_to || i.state === "paid" || i.link?.status === "pending" ? "" : '<p class="fe-note">The invoice does not say how to pay yet. Write it once under Proposals, Prices and rules.</p>'}
    <div class="pr-table"><table><thead><tr><th>Service</th><th>Qty</th><th>Amount</th></tr></thead><tbody>${i.items.map((x) => `<tr><td><strong>${escapeHtml(x.service)}</strong>${x.details ? `<small class="muted">${escapeHtml(x.details)}</small>` : ""}</td><td>${x.qty}</td><td>${prMoney(i, x.price * x.qty)}</td></tr>`).join("")}</tbody></table></div>
    <dl class="pr-sums">${row("Total", `<b>${prMoney(i, i.total)}</b>`)}${i.paid ? row("Paid", prMoney(i, i.paid)) + row("Open", prMoney(i, i.open)) : ""}${row("Pay by", lfDay(i.due))}</dl>
    <div class="dm-actions"><button type="button" class="button primary" data-iv-pdf>Make the PDF</button><button type="button" class="button" data-iv-copy>${{ late: "Copy a reminder", paid: "Copy a thank-you" }[i.state] || "Copy the email text"}</button>
      ${i.status === "draft" ? '<button type="button" class="button" data-iv-status="sent">I sent it</button><button type="button" class="button quiet" data-iv-delete>Delete draft</button>' : i.status === "sent" && !i.payments.length ? '<button type="button" class="button quiet" data-iv-status="void">Cancel this invoice</button>' : ""}</div>
    ${ivCard(i)}
    ${i.payments.length ? `<div class="pr-next"><h4>Payments</h4><ul class="iv-paid">${i.payments.map((p) => `<li><span>${lfDay(p.at)}${p.how ? ` · ${escapeHtml(p.how)}` : ""}${p.note ? ` · ${escapeHtml(p.note)}` : ""}</span><b>${prMoney(i, p.amount)}</b><button type="button" class="button quiet" data-iv-unpay="${p.id}">Remove</button></li>`).join("")}</ul></div>` : ""}
    ${i.status === "sent" && i.open > 0 ? `<form id="iv-pay" class="dl-form pr-next"><h4>A payment arrived</h4><p class="muted">Write it down after you see it in your own account.</p><div class="dl-grid"><label>Amount<input name="amount" type="number" min="0.01" step="0.01" max="${i.open}" value="${i.open}" required></label><label>Day<input name="at" type="date" max="${ivToday()}" value="${ivToday()}" required></label>
      <label>How<select name="how"><option value="">Not said</option>${d.how.map((h) => `<option>${h}</option>`).join("")}</select></label></div><button class="button primary">Save payment</button></form>` : ""}`;
}

async function loadInvoices() { iv.data = await request("/api/deals/invoices"); ivRender(); }
const ivTake = async (work) => { const saved = await work.catch(async (error) => { await loadInvoices(); throw error; }); if (saved?.id) iv.open = saved.id; iv.form = false; await loadInvoices(); };
dlEl("iv-new").addEventListener("click", () => { iv.form = true; ivDetail(); });
dlEl("iv-ready").addEventListener("click", (e) => { const b = e.target.closest("[data-iv-make]"); if (b) dlDo("invoices", () => ivTake(dlJson("invoices", "POST", { proposal_id: Number(b.dataset.ivMake), part: b.dataset.part })), "Invoice made. Look at it, then send it yourself."); });
dlEl("iv-list").addEventListener("click", (e) => { const id = e.target.closest("[data-iv-open]")?.dataset.ivOpen; if (id) { iv.open = Number(id); iv.form = false; ivRender(); } });
dlEl("iv-detail").addEventListener("change", (e) => {
  if (e.target.name !== "lead_id") return;
  const lead = iv.data.leads.find((l) => l.id === Number(e.target.value)), form = e.target.form;
  if (lead) { form.elements.company.value = lead.company; form.elements.person.value = lead.name; }
});
dlEl("iv-detail").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = Object.fromEntries(new FormData(e.target));
  if (e.target.id === "iv-card") { dlMessage("invoices", "Asking Payment Studio for the link…"); dlDo("invoices", () => ivTake(dlJson(`invoices/${iv.open}/card`, "POST", { email: f.email.trim() })), "Card link ready. Copy it, or copy the email text."); }
  else if (e.target.id === "iv-pay") dlDo("invoices", () => ivTake(dlJson(`invoices/${iv.open}/payments`, "POST", { amount: Number(f.amount), at: f.at, how: f.how })), "Payment saved.");
  else dlDo("invoices", () => ivTake(dlJson("invoices", "POST", { lead_id: Number(f.lead_id) || null, company: f.company, person: f.person, items: prRows(dlEl("iv-items")), days: Number(f.days) })), "Invoice made. Look at it, then send it yourself.");
});
dlEl("iv-detail").addEventListener("click", (e) => {
  const b = e.target.closest("button"), id = iv.open;
  if (!b) return;
  const has = (name) => name in b.dataset;
  if (has("ivAdd")) dlEl("iv-items").insertAdjacentHTML("beforeend", ivItem());
  else if (has("ivDrop")) b.parentElement.remove();
  else if (has("ivClose")) { iv.form = false; ivDetail(); }
  else if (has("ivPdf")) { dlMessage("invoices", "Making the PDF…"); dlDo("invoices", async () => `Saved and opened: ${(await dlJson(`invoices/${id}/pdf`, "POST")).path}`); }
  else if (has("ivCopy")) dlDo("invoices", async () => { await navigator.clipboard.writeText((await dlJson(`invoices/${id}/text`, "GET")).text); }, "Copied. Paste it into your email.");
  else if (has("ivLinkCopy")) dlDo("invoices", async () => { await navigator.clipboard.writeText(iv.data.invoices.find((i) => i.id === id).link.url); }, "Link copied.");
  else if (has("ivLinkCancel")) dlDo("invoices", () => ivTake(dlJson(`invoices/${id}/card`, "DELETE")), "Link cancelled. The client cannot pay with it any more.");
  else if (has("ivStatus")) dlDo("invoices", () => ivTake(dlJson(`invoices/${id}/status`, "POST", { status: b.dataset.ivStatus })), b.dataset.ivStatus === "sent" ? "Saved. Harvey tells you when it is late." : "Cancelled.");
  else if (has("ivDelete")) dlDo("invoices", async () => { await dlJson(`invoices/${id}`, "DELETE"); iv.open = null; await loadInvoices(); }, "Draft deleted.");
  else if (has("ivUnpay")) dlDo("invoices", () => ivTake(dlJson(`payments/${b.dataset.ivUnpay}`, "DELETE")), "Payment removed.");
});
document.querySelectorAll('[data-page-nav="invoices"]').forEach((b) => b.addEventListener("click", () => loadInvoices().then(ivCheck).catch((error) => dlMessage("invoices", error.message, true))));
dlEl("iv-studio-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = Object.fromEntries(new FormData(e.target));
  dlDo("invoices", async () => { const c = await dlJson("card", "PUT", { code: f.code.trim(), notify: f.notify.trim() }); e.target.reset(); await loadInvoices(); return `Payment Studio is connected, in ${c.mode === "live" ? "live mode" : "test mode: no real money until you switch it to Live in WordPress"}.`; });
});
dlEl("iv-studio-off").addEventListener("click", () => dlDo("invoices", async () => { const c = await dlJson("card", "DELETE"); await loadInvoices(); return `Harvey forgot the code.${c.left ? ` ${c.left} open card ${c.left === 1 ? "link still works" : "links still work"} on your website: cancel them there under Payments.` : ""}`; }));
