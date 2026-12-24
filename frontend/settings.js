/* Settings: connect mailboxes and look after them (name, title, signature, password, on or off).
 * Loaded after followups.js; reuses request(), escapeHtml() and setMessage(). A password goes to Harvey once and is never read back. */

pageViews.settings = document.querySelector("#settings-page");

const st = { data: null, edit: null, busy: false };          // edit: { id, part: "details" | "signature" | "password" }
const stEl = (id) => document.querySelector(`#st-${id}`);
const ST_HINTS = [
  [/@(gmail|googlemail)\.com$/i, "Gmail needs an app password, not your normal one: Google Account, then Security, 2-Step Verification, App passwords."],
  [/@yahoo\./i, "Yahoo needs an app password from its Account security page, not your normal one."],
  [/@(outlook|hotmail|live|msn)\./i, "Microsoft no longer lets other programs sign in to these with a password, so Harvey can't connect them yet. A company mailbox works.", true],
];
function stMessage(text, isError = false) { setMessage(stEl("message"), text, isError); }

function stCard(m) {
  const state = m.status === "error" ? ["bad", "Problem"] : m.enabled ? ["ok", "Connected"] : ["soon", "Switched off"];
  const part = st.edit?.id === m.id ? st.edit.part : "";
  const sign = { pasted: "Signature pasted in Harvey", outlook: "Signature from Outlook on this PC", made: "Signature made from the name, title, phone and website" }[m.signature_from];
  return `<li class="os-card st-box" data-st-id="${m.id}">
    <header class="st-head"><div><h3>${escapeHtml(m.address)}</h3><small class="muted">${escapeHtml([m.sender_name || "No name set", m.sender_title, m.owner_id ? `Staff: ${m.owner_name || m.owner_email}` : ""].filter(Boolean).join(" · "))}</small></div>
      <span class="os-chip ${state[0]}">${state[1]}</span></header>
    ${m.status === "error" && m.last_error ? `<p class="fe-note bad">${escapeHtml(m.last_error)}</p>` : ""}
    <p class="muted st-facts">${m.sent_today} ${m.sent_today === 1 ? "email" : "emails"} sent in the last 24 hours · ${sign || "<b>Add a name so Harvey can make a signature</b>"}</p>
    ${m.signature && part !== "signature" ? `<details class="st-sign"><summary>See the signature</summary><iframe title="Signature of ${escapeHtml(m.address)}" sandbox="" data-st-frame="${m.id}"></iframe></details>` : ""}
    <div class="lh-row">
      <button type="button" class="button quiet" data-st-act="check">Check connection</button>
      <button type="button" class="button quiet" data-st-act="details" aria-expanded="${part === "details"}">Name, title, phone</button>
      <button type="button" class="button quiet" data-st-act="signature" aria-expanded="${part === "signature"}">Signature</button>
      ${m.mine ? `<button type="button" class="button quiet" data-st-act="password" aria-expanded="${part === "password"}">Change password</button>` : ""}
      <button type="button" class="button quiet" data-st-act="switch">${m.enabled ? "Switch off" : "Switch on"}</button></div>
    ${part === "details" ? `<form class="fu-form st-edit" data-st-form="details"><label>Name people see<input name="sender_name" maxlength="80" value="${escapeHtml(m.sender_name)}" required></label>
      <label>Your title in first emails<input name="sender_title" maxlength="80" value="${escapeHtml(m.sender_title)}" placeholder="for example Business Development Executive"></label>
      <label>Phone in the signature<input name="sender_phone" type="tel" maxlength="40" value="${escapeHtml(m.sender_phone)}"></label>
      <button type="submit" class="button primary">Save</button></form>` : ""}
    ${part === "signature" ? `<form class="fu-form st-edit" data-st-form="signature"><label>New signature <small>In Outlook, open an email you sent, copy your signature and paste it here.</small></label>
      <div class="fu-signature" contenteditable="true" data-signature role="textbox" aria-multiline="true" aria-label="New signature"></div>
      <div class="lh-row"><button type="submit" class="button primary">Save signature</button>${m.signature_from === "pasted" ? '<button type="button" class="button quiet" data-st-act="unsign">Remove</button>' : ""}</div></form>` : ""}
    ${part === "password" ? `<form class="fu-form st-edit" data-st-form="password"><label>New mailbox password<input name="password" type="password" maxlength="500" required autocomplete="new-password"></label>
      <button type="submit" class="button primary">Check and save</button></form>` : ""}
  </li>`;
}

function stRender() {
  const boxes = st.data?.mailboxes || [];
  stEl("boxes").innerHTML = boxes.map(stCard).join("") || '<li class="os-card empty-state">No mailbox connected yet. Add your first one with the form.</li>';
  for (const frame of stEl("boxes").querySelectorAll("[data-st-frame]")) {
    frame.srcdoc = `<body style="margin:8px;font:14.7px Calibri,sans-serif;background:#fff;color:#000">${boxes.find((m) => m.id === Number(frame.dataset.stFrame)).signature}</body>`;
  }
}
async function loadSettings() { st.data = await request("/api/followups/mailboxes"); stRender(); }
function stKeyState(s) {
  const chip = document.querySelector("#st-key-state");
  chip.className = `os-chip ${s.error ? "bad" : s.connected ? "ok" : "soon"}`;
  chip.textContent = s.error ? "Problem" : !s.connected ? "Not connected" : typeof s.credits === "number" ? `Connected · ${s.credits} emails left` : "Connected";
}
async function stLoadKey() {
  if (currentUser?.role !== "admin") return;
  try { stKeyState(await request("/api/decision-makers/getprospect")); } catch { stKeyState({ error: true }); }
}

/* One thing at a time; the form that was open stays open when something goes wrong. */
async function stDo(waiting, work, said) {
  if (st.busy) return false;
  st.busy = true;
  pageViews.settings.setAttribute("aria-busy", "true");
  stMessage(waiting);
  const buttons = [...pageViews.settings.querySelectorAll("button")];
  buttons.forEach((b) => { b.disabled = true; });
  let error = null;
  try { await work(); } catch (problem) { error = problem; }
  st.busy = false;
  pageViews.settings.removeAttribute("aria-busy");
  buttons.forEach((b) => { b.disabled = false; });
  if (!error) { st.edit = null; await loadSettings().catch(() => {}); }
  stMessage(error ? error.message : said, Boolean(error));
  return !error;
}
const stPatch = (id, values) => request(`/api/followups/mailboxes/${id}`, { method: "PATCH", body: JSON.stringify(values) });

document.querySelectorAll('[data-page-nav="settings"]').forEach((button) => button.addEventListener("click", () => {
  stMessage("");
  loadSettings().catch((error) => stMessage(error.message, true));
  document.querySelector("#st-key-form").hidden = currentUser?.role !== "admin";
  stLoadKey();
}));

document.querySelector("#st-key-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const field = e.target.elements.api_key;
  const api_key = field.value.trim();
  field.value = "";
  await stDo("Checking the key with GetProspect…", async () => stKeyState(await request("/api/decision-makers/getprospect", { method: "POST", body: JSON.stringify({ api_key }) })), "The key works and is saved.");
});

stEl("boxes").addEventListener("click", async (e) => {
  const act = e.target.closest("[data-st-act]")?.dataset.stAct;
  const m = st.data?.mailboxes.find((b) => b.id === Number(e.target.closest("[data-st-id]")?.dataset.stId));
  if (!act || !m) return;
  if (["details", "signature", "password"].includes(act)) {
    st.edit = st.edit?.id === m.id && st.edit.part === act ? null : { id: m.id, part: act };
    stRender();
    stEl("boxes").querySelector(".st-edit input, .st-edit [data-signature]")?.focus();
  }
  if (act === "check") {
    await stDo(`Signing in to ${m.address}…`, () => request(`/api/followups/mailboxes/${m.id}/check`, { method: "POST" }), `${m.address} works: Harvey can read and send.`);
    loadSettings().catch(() => {});
  }
  if (act === "unsign") await stDo("Saving…", () => stPatch(m.id, { signature_html: "" }), "Removed. Harvey uses the Outlook signature on this PC, or makes one from the name, title and phone.");
  if (act === "switch") {
    if (m.enabled && !window.confirm(`Switch off ${m.address}? Harvey stops reading it and sending from it until you switch it on again. Nothing is deleted.`)) return;
    await stDo("Saving…", () => stPatch(m.id, { enabled: !m.enabled }), m.enabled ? `${m.address} is switched off.` : `${m.address} is on again.`);
  }
});

stEl("boxes").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  const m = st.data.mailboxes.find((b) => b.id === Number(form.closest("[data-st-id]").dataset.stId));
  if (form.dataset.stForm === "details") {
    await stDo("Saving…", () => stPatch(m.id, { sender_name: form.elements.sender_name.value, sender_title: form.elements.sender_title.value, sender_phone: form.elements.sender_phone.value }), "Saved.");
  } else if (form.dataset.stForm === "signature") {
    const html = form.querySelector("[data-signature]").innerHTML.trim();
    if (!html) { stMessage("Paste your signature first.", true); return; }
    await stDo("Saving…", () => stPatch(m.id, { signature_html: html }), "Signature saved. Every email from this mailbox ends with it.");
  } else {
    const password = form.elements.password.value;
    form.elements.password.value = "";
    await stDo(`Signing in to ${m.address}…`, () => request("/api/followups/mailboxes", { method: "POST", body: JSON.stringify({ address: m.address, password,
      sender_name: m.sender_name, imap_host: m.imap_host, imap_port: m.imap_port, smtp_host: m.smtp_host, smtp_port: m.smtp_port }) }), "The new password works and is saved.");
  }
});

function stHint() {
  const found = ST_HINTS.find(([pattern]) => pattern.test(stEl("form").elements.address.value.trim()));
  stEl("hint").hidden = !found;
  stEl("hint").textContent = found?.[1] || "";
  stEl("hint").classList.toggle("bad", Boolean(found?.[2]));
}
stEl("form").elements.address.addEventListener("input", stHint);
stEl("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  const f = form.elements;
  const signature = form.querySelector("[data-signature]");
  const address = f.address.value.trim().toLowerCase();
  if (st.data?.mailboxes.some((m) => m.address === address)) { stMessage(`${address} is already here. To give it a new password, use Change password on its card.`, true); return; }
  const body = { address, password: f.password.value, sender_name: f.sender_name.value.trim(), sender_title: f.sender_title.value.trim(), sender_phone: f.sender_phone.value.trim(),
    imap_host: f.imap_host.value.trim(), imap_port: Number(f.imap_port.value) || 993, smtp_host: f.smtp_host.value.trim(), smtp_port: Number(f.smtp_port.value) || 465 };
  if (signature.innerHTML.trim()) body.signature_html = signature.innerHTML.trim();
  f.password.value = "";
  if (await stDo("Finding the mail server and signing in. This can take a minute…", () => request("/api/followups/mailboxes", { method: "POST", body: JSON.stringify(body) }),
    `${address} is connected. Its mail shows in the Inbox in a few minutes.`)) {
    form.reset();
    signature.innerHTML = "";
    stHint();
  }
});
