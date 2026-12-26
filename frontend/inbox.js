/* Inbox: every conversation from the connected mailboxes, sorted by where it stands. The status of a lead is its place on
 * the deal board. Loaded after sheet-leads.js; reuses request(), escapeHtml(), setMessage(), slShowTime() and slOpenBrief(). */

pageViews.inbox = document.querySelector("#inbox-page");

const ib = { data: null, view: "replies", box: "", only: "all", q: "", found: null, open: null, detail: null, texts: {}, shown: 60, busy: false, turn: 0 };
const ibEl = (id) => document.querySelector(`#ib-${id}`);
const IB_FOLDERS = [["replies", "Replies"], ["waiting", "Waiting for your answer"], ["sent", "Sent, no reply yet"], ["archived", "Archived"], ["other", "Other mail"]];
const IB_TONE = { interested: "ok", meeting: "ok", won: "ok", not_interested: "bad", bounced: "bad", talking: "info", proposal: "info", elsewhere: "warn" };
const ibLabel = (key) => ib.data?.statuses.find((s) => s.key === key)?.label || "";
let ibClear = null;
function ibMessage(text, isError = false) {
  clearTimeout(ibClear);
  setMessage(ibEl("message"), text, isError);
  if (!isError) ibClear = setTimeout(() => setMessage(ibEl("message"), ""), 6000);
}

function ibIn(c, view) {
  if (view === "archived") return c.archived;
  if (c.archived) return false;
  if (view === "waiting") return c.needs_reply;
  if (view === "replies") return c.folder === "replies" && !["ooo", "auto", "bounced"].includes(c.status);   // people only
  if (["sent", "other"].includes(view)) return c.folder === view;
  return c.folder === "replies" && c.status === view;
}
const ibMine = () => (ib.data?.conversations || []).filter((c) => !ib.box || c.mailboxes.includes(ib.box));
const ibRows = () => ibMine().filter((c) => (ib.found ? ib.found.has(c.key) : ibIn(c, ib.view)) && (ib.only === "all" || c.unread));   // a search looks everywhere

function ibRenderSide() {
  const all = ibMine();
  const item = (key, label) => {
    const rows = all.filter((c) => ibIn(c, key));
    const fresh = rows.some((c) => c.unread) && key !== "other";
    return `<button type="button" data-ib-view="${key}" aria-pressed="${ib.view === key}"><span>${escapeHtml(label)}</span><b class="${fresh ? "new" : ""}">${rows.length}</b></button>`;
  };
  ibEl("folders").innerHTML = IB_FOLDERS.map(([key, label]) => item(key, label)).join("");
  ibEl("statuses").innerHTML = ib.data.statuses.map((s) => item(s.key, s.label)).join("");
  ibEl("box").innerHTML = `<option value="">All mailboxes</option>${ib.data.mailboxes.map((m) => `<option${m === ib.box ? " selected" : ""}>${escapeHtml(m)}</option>`).join("")}`;
}

function ibRenderList() {
  const rows = ibRows();
  ibEl("title").textContent = ib.found ? "Search results" : IB_FOLDERS.find(([key]) => key === ib.view)?.[1] || ibLabel(ib.view);
  ibEl("only").querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.ibOnly === ib.only)));
  ibEl("list").innerHTML = rows.slice(0, ib.shown).map((c) => `<li><button type="button" class="ib-row${c.unread ? " unread" : ""}${c.key === ib.open ? " open" : ""}" data-ib-open="${escapeHtml(c.key)}">
      <span class="ib-line"><strong>${escapeHtml(c.company || c.name)}</strong><time>${escapeHtml(slShowTime(c.at))}</time></span>
      <span class="ib-subject">${escapeHtml(c.subject || "(no subject)")}</span>
      <small>${c.last_side === "us" ? "You: " : ""}${escapeHtml(c.preview)}</small>
      ${c.status || c.needs_reply ? `<span class="ib-chips">${c.draft ? '<span class="os-chip info">Draft ready</span>' : ""}${c.status ? `<span class="os-chip ${IB_TONE[c.status] || ""}">${escapeHtml(ibLabel(c.status))}</span>` : ""}${c.needs_reply ? '<span class="os-chip warn">Waiting for you</span>' : ""}</span>` : ""}
    </button></li>`).join("") + (rows.length > ib.shown ? '<li><button type="button" class="button quiet" data-ib-more>Show more</button></li>' : "")
    || `<li class="empty-state">${ib.found ? "Nothing matches your search." : !ib.data.mailboxes.length ? "Connect a mailbox on the Settings page first." : !ib.data.checked_at && !ib.data.conversations.length ? "Reading your mailboxes for the first time. This takes a minute or two." : ib.only === "unread" ? "Nothing unread here." : "Nothing here."}</li>`;
}

function ibMessageHtml(m, last) {
  const to = [...m.to, ...m.cc].join(", ");
  return `<details class="ib-mail ${m.side}"${last ? " open" : ""}><summary><strong>${escapeHtml(m.side === "us" ? `You · ${m.mailbox}` : m.from_name || m.from_address)}</strong><time>${escapeHtml(slShowTime(m.at))}</time></summary>
    <small class="muted">${escapeHtml(m.side === "us" ? `To ${to}` : `${m.from_address} to ${to || m.mailbox}`)}</small>
    <div class="ib-text">${escapeHtml(m.text || "(This email has no text. Open it in Outlook.)")}</div>
    ${m.files.length ? `<small class="muted">Attached: ${escapeHtml(m.files.join(", "))}. Open in Outlook.</small>` : ""}</details>`;
}

/* Harvey's own draft of the answer: the owner reads it, changes it and presses Send. */
function ibDraftBar(d) {
  const draft = d.reply.draft, mine = ib.texts[d.key] !== undefined && ib.texts[d.key] !== draft?.text, off = ib.busy || ib.writing ? " disabled" : "";
  const said = ib.writing === d.key ? "Harvey is writing. This can take a minute." : draft && !mine ? "Harvey wrote this draft. Read it before you send it." : "";
  return `${said ? `<p class="fe-note">${said}</p>` : ""}${draft?.missing.length && !mine ? `<p class="fe-note warn">You still need to add: ${escapeHtml(draft.missing.join("; "))}</p>` : ""}
    <div class="ib-wish"><input name="wish" maxlength="600" placeholder="Tell Harvey what to say (optional)" aria-label="Tell Harvey what to say" value="${escapeHtml(ib.wish || "")}"${off}><button type="button" class="button" data-ib-draft${off}>${draft ? "Write it again" : "Write a draft"}</button></div>`;
}
async function ibDraft(key) {
  if (ib.writing) return;
  if (ib.texts[key]?.trim() && ib.texts[key] !== ib.detail.reply.draft?.text && !confirm("Harvey's draft replaces what you wrote here. Go on?")) return;
  ib.writing = key;
  ibRenderDetail();
  let said = null;
  try {
    const draft = await request("/api/inbox/draft", { method: "POST", body: JSON.stringify({ key, wish: (ib.wish || "").trim() }) });
    delete ib.texts[key];
    ib.wish = "";
    if (ib.detail?.key === key && ib.detail.reply) ib.detail.reply.draft = draft;
    const row = ib.data.conversations.find((c) => c.key === key);
    if (row) row.draft = row.needs_reply;
  } catch (error) { said = error.message; }
  ib.writing = "";
  ibRenderList();
  ibRenderDetail();
  if (said) ibMessage(said, true);
}

function ibRenderDetail() {
  const box = ibEl("detail");
  const d = ib.detail;
  if (!d) { box.innerHTML = `<p class="empty-state">${ib.open ? "Opening…" : "Choose a conversation to read it."}</p>`; return; }
  const r = d.reply;
  const options = ib.data.statuses.filter((s) => !s.automatic);
  const automatic = d.chosen ? "Let Harvey decide" : d.status ? `${ibLabel(d.status)} (by Harvey)` : "No status";
  box.innerHTML = `
    <header class="ib-head"><div><h3>${escapeHtml(d.company || d.name)}</h3><small class="muted">${escapeHtml([d.company ? d.name : "", d.address].filter((v, i, a) => v && a.indexOf(v) === i).join(" · "))}</small></div>
      <div class="ib-tools"><label>Status <select id="ib-status"><option value="">${escapeHtml(automatic)}</option>${options.map((s) => `<option value="${s.key}"${d.chosen && s.key === d.status ? " selected" : ""}>${escapeHtml(s.label)}</option>`).join("")}</select></label>
        ${d.lead_id ? '<button type="button" class="button quiet" data-ib-lead>Open lead</button>' : ""}
        <button type="button" class="button quiet" data-ib-unread>Mark unread</button>
        <button type="button" class="button quiet" data-ib-archive>${d.archived ? "Move back" : "Archive"}</button></div></header>
    <p class="ib-subject">${escapeHtml(d.subject || "(no subject)")}</p>
    <div class="ib-thread">${d.messages.map((m, i) => ibMessageHtml(m, i >= d.messages.length - 2)).join("")}</div>
    ${r ? `<form id="ib-form" class="ib-reply"><small class="muted">From <b>${escapeHtml(r.mailbox)}</b> to <b>${escapeHtml(r.to)}</b>${r.cc.length ? `, copy to ${escapeHtml(r.cc.join(", "))}` : ""}. ${r.signature ? "The signature is added for you." : "No signature found for this mailbox: only the sender's name is added."}</small>
      ${ibDraftBar(d)}
      <textarea name="text" maxlength="8000" rows="${ib.texts[d.key] || r.draft ? 11 : 6}" placeholder="Write your reply" aria-label="Your reply"${ib.busy ? " disabled" : ""}>${escapeHtml(ib.texts[d.key] ?? r.draft?.text ?? "")}</textarea>
      <button type="submit" class="button primary"${ib.busy ? " disabled" : ""}>${ib.busy ? "Sending…" : "Send reply"}</button></form>`
    : `<p class="muted">${d.folder === "sent" ? "No reply yet. The Follow-ups page takes care of this one." : "Nobody has written back here, so there is nothing to reply to."}</p>`}`;
  const thread = box.querySelector(".ib-thread");
  thread.scrollTop = thread.lastElementChild.offsetTop - thread.offsetTop;        // the newest email is in view
}

function ibRender() {
  ibRenderSide();
  ibRenderList();
  ibEl("auto-line").hidden = currentUser?.role !== "admin";
  ibEl("auto").checked = Boolean(ib.data.auto_drafts);
}
ibEl("auto").addEventListener("change", async (e) => {
  try { ib.data.auto_drafts = (await request("/api/inbox/auto-drafts", { method: "PUT", body: JSON.stringify({ on: e.target.checked }) })).on; ibMessage(ib.data.auto_drafts ? "Harvey drafts an answer to every new reply. You send it." : "Harvey writes a draft only when you ask."); }
  catch (error) { e.target.checked = !e.target.checked; ibMessage(error.message, true); }
});

async function loadInbox() {
  const turn = ++ib.turn;
  const q = ib.q.trim();
  const data = await request(`/api/inbox${q ? `?q=${encodeURIComponent(q)}` : ""}`);
  if (turn !== ib.turn) return;                         // a newer search is on its way
  if (q) {
    ib.found = new Set(data.conversations.map((c) => c.key));
    if (!ib.data) ib.data = data;
  } else { ib.found = null; ib.data = data; }
  ibRender();
  ibBadge();
  if (data.problems.length) ibMessage(`Could not read: ${data.problems.join(" | ")}`, true);
  const now = ib.data.conversations.find((c) => c.key === ib.open);
  if (now && ib.detail && now.count !== ib.detail.count && !ib.busy) await ibOpen(ib.open);   // a new email came in
}

function ibBadge(count) {
  const fresh = count ?? (ib.data?.conversations || []).filter((c) => c.unread && !c.archived && c.folder === "replies" && !["ooo", "auto", "bounced"].includes(c.status)).length;
  const badge = document.querySelector("#ib-badge");
  badge.hidden = !fresh;
  badge.textContent = String(fresh);
}

async function ibOpen(key) {
  if (ib.open !== key) { ib.open = key; ib.detail = null; ib.wish = ""; ibRenderDetail(); }
  try {
    const detail = await request("/api/inbox/open", { method: "POST", body: JSON.stringify({ key }) });
    if (ib.open !== key) return;
    ib.detail = detail;
    const row = ib.data.conversations.find((c) => c.key === key);
    if (row) Object.assign(row, { unread: false, count: detail.count });
    ibRender(); ibRenderDetail(); ibBadge();
  } catch (error) { ibMessage(error.message, true); }
}

async function ibUpdate(values, said) {
  const key = ib.open;
  try {
    const row = await request("/api/inbox", { method: "PATCH", body: JSON.stringify({ key, ...values }) });
    const old = ib.data.conversations.find((c) => c.key === key);
    if (old) Object.assign(old, row);
    if (ib.detail?.key === key) Object.assign(ib.detail, row);
    if (values.archived || values.read === false) { ib.open = null; ib.detail = null; }
    ibRender(); ibRenderDetail(); ibBadge();
    ibMessage(said);
  } catch (error) { ibMessage(error.message, true); ibRenderDetail(); }
}

async function ibSync() {
  try { if ((await request("/api/inbox/sync", { method: "POST" })).new || !ib.data?.checked_at) await loadInbox(); }
  catch (error) { ibMessage(error.message, true); }
}

document.querySelectorAll('[data-page-nav="inbox"]').forEach((button) => button.addEventListener("click", async () => {
  await loadInbox().catch((error) => ibMessage(error.message, true));
  if (!ib.detail) ibRenderDetail();
  ibSync();
}));
/* While Harvey is open: the page keeps itself fresh, and the menu shows how many new replies there are. */
setInterval(() => {
  if (!token || document.hidden) return;
  if (!pageViews.inbox.hidden) ibSync().then(() => (ib.q ? null : loadInbox())).catch(() => {});
  else if (pageAllowed("inbox")) request("/api/inbox/unread").then((r) => ibBadge(r.unread)).catch(() => {});
}, 60000);

ibEl("side").addEventListener("click", (e) => {
  const view = e.target.closest("[data-ib-view]")?.dataset.ibView;
  if (!view) return;
  ib.view = view;
  if (ib.found) { ib.found = null; ib.q = ""; ibEl("search").value = ""; }
  ib.shown = 60;
  ibRender();
});
ibEl("box").addEventListener("change", (e) => { ib.box = e.target.value; ib.shown = 60; ibRender(); });
ibEl("only").addEventListener("click", (e) => {
  const only = e.target.closest("[data-ib-only]")?.dataset.ibOnly;
  if (only) { ib.only = only; ibRenderList(); }
});
let ibTyping = null;
ibEl("search").addEventListener("input", (e) => {
  ib.q = e.target.value;
  clearTimeout(ibTyping);
  ibTyping = setTimeout(() => loadInbox().catch((error) => ibMessage(error.message, true)), 300);
});
ibEl("list").addEventListener("click", async (e) => {
  if (e.target.closest("[data-ib-more]")) { ib.shown += 60; ibRenderList(); return; }
  const key = e.target.closest("[data-ib-open]")?.dataset.ibOpen;
  if (!key) return;
  await ibOpen(key);
  if (window.innerWidth < 1100) ibEl("detail").scrollIntoView({ block: "start" });
});

ibEl("detail").addEventListener("input", (e) => { if (e.target.name === "text" && ib.detail) ib.texts[ib.detail.key] = e.target.value; if (e.target.name === "wish") ib.wish = e.target.value; });
ibEl("detail").addEventListener("change", (e) => {
  if (e.target.id !== "ib-status") return;
  e.target.disabled = true;
  ibUpdate({ status: e.target.value }, ib.detail.lead_id ? "Status saved. The deal board shows it too." : "Status saved.");
});
ibEl("detail").addEventListener("click", async (e) => {
  if (e.target.closest("[data-ib-draft]")) ibDraft(ib.detail.key);
  if (e.target.closest("[data-ib-archive]")) ibUpdate({ archived: !ib.detail.archived }, ib.detail.archived ? "Moved back." : "Archived. A new reply brings it back.");
  if (e.target.closest("[data-ib-unread]")) ibUpdate({ read: false }, "Marked unread.");
  if (e.target.closest("[data-ib-lead]")) {
    const id = ib.detail.lead_id;
    setPage("sheet-leads");
    try { await loadSheetLeads(); slOpenBrief(id); } catch (error) { slMessage(error.message, true); }
  }
});
ibEl("detail").addEventListener("submit", async (e) => {
  e.preventDefault();
  const d = ib.detail;
  const text = (ib.texts[d?.key] ?? d?.reply?.draft?.text ?? "").trim();
  if (!d || ib.busy) return;
  if (!text) { ibMessage("Write your reply first.", true); return; }
  if (/\[add:/i.test(text)) { ibMessage("There is still an [add: ...] in the text. Fill it in or take it out, then send.", true); return; }
  ib.texts[d.key] = text;
  ib.busy = true;
  ibRenderDetail();
  let said;
  try {
    const sent = await request("/api/inbox/reply", { method: "POST", body: JSON.stringify({ key: d.key, text, answers: d.reply.answers }) });
    delete ib.texts[d.key];
    said = [`Sent to ${sent.to} from ${sent.mailbox}. It shows in Outlook's Sent folder too.`];
  } catch (error) { said = [error.message, true]; }
  ib.busy = false;
  if (ib.open === d.key) await ibOpen(d.key);
  await loadInbox().catch(() => {});
  ibMessage(...said);
});
