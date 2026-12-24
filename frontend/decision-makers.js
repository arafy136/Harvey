/* Decision makers: who to write to at each lead's company. Harvey searches in the background; nothing goes into a lead
 * until "Use this person". Loaded after first-emails.js; reuses request(), escapeHtml(), setMessage() and slLink(). */

pageViews["decision-makers"] = document.querySelector("#decision-makers-page");

const dm = { data: null, tab: "needs", q: "", open: null, detail: null, picked: new Set(), busy: false, timer: null };
const dmEl = (id) => document.querySelector(`#dm-${id}`);
const DM_TABS = [["needs", "Needs a person"], ["found", "Found"], ["all", "All leads"]];
const DM_NEEDS = { name: "No name yet", email: "Only a general email" };
const DM_KIND = { known: ["ok", "Already in the lead"], published: ["ok", "On their website"], checked: ["ok", "Checked by GetProspect"], found: ["ok", "Seen on the source page"],
  typed: ["info", "Added by you"], search: ["warn", "From web search, not checked"], guess: ["bad", "Guess, not checked"] };
let dmClear = null;
function dmMessage(text, isError = false, keep = false) {
  clearTimeout(dmClear);
  setMessage(dmEl("message"), text, isError);
  if (!isError && !keep) dmClear = setTimeout(() => setMessage(dmEl("message"), ""), 7000);
}
const dmWorking = (l) => ["queued", "searching"].includes(l.status);
const dmIn = (l, tab) => tab === "all" || (tab === "found" ? l.people > 0 : Boolean(l.needs) && !l.used);
const dmRows = () => { const q = dm.q.trim().toLowerCase(); return (dm.data?.leads || []).filter((l) => dmIn(l, dm.tab) && (!q || [l.company, l.name, l.website, ...l.emails].join(" ").toLowerCase().includes(q))); };

function dmChip(l) {
  if (l.status === "searching") return '<span class="os-chip info">Searching</span>';
  if (l.status === "queued") return '<span class="os-chip soon">In line</span>';
  if (l.used) return '<span class="os-chip ok">Saved</span>';
  if (l.status === "error") return '<span class="os-chip bad">Problem</span>';
  if (l.people) return l.confirmed ? '<span class="os-chip ok">Found</span>' : '<span class="os-chip warn">Check</span>';
  return l.status === "done" ? '<span class="os-chip soon">Nobody found</span>' : "";
}
function dmRenderList() {
  dmEl("tabs").innerHTML = DM_TABS.map(([key, label]) => `<button type="button" data-dm-tab="${key}" aria-pressed="${dm.tab === key}">${label} (${dm.data.leads.filter((l) => dmIn(l, key)).length})</button>`).join("");
  for (const key of dm.picked) if (!dm.data.leads.some((l) => l.key === key && !dmWorking(l))) dm.picked.delete(key);
  const rows = dmRows();
  dmEl("list").innerHTML = rows.map((l) => `<li class="fe-row${l.key === dm.open ? " open" : ""}"><input type="checkbox" data-dm-pick="${escapeHtml(l.key)}" aria-label="Select ${escapeHtml(l.company || l.website)}"${dm.picked.has(l.key) ? " checked" : ""}${dmWorking(l) ? " disabled" : ""}>
      <button type="button" class="fe-open" data-dm-open="${escapeHtml(l.key)}"><strong>${escapeHtml(l.company || l.website)}</strong><small class="muted">${escapeHtml(l.status === "searching" ? l.step : l.name || DM_NEEDS[l.needs] || "")}</small></button>${dmChip(l)}</li>`).join("")
    || `<li class="empty-state">${dm.q ? "Nothing matches your search." : dm.tab === "needs" ? "Every lead has a person to write to." : "Nothing here yet."}</li>`;
  const free = rows.filter((l) => !dmWorking(l));
  dmEl("all").checked = free.length > 0 && free.every((l) => dm.picked.has(l.key));
  dmEl("picked").textContent = dm.picked.size ? `${dm.picked.size} selected` : "Select all";
  dmEl("many").textContent = dm.data.running ? "Stop" : "Find selected";
  dmEl("many").disabled = !dm.data.running && !dm.picked.size;
}

const dmSite = (url) => slLink(url, escapeHtml(url.replace(/^https?:\/\/(www\.)?/, "").split("/")[0]));
const DM_NAMES = { linkedin: "LinkedIn", facebook: "Facebook", instagram: "Instagram" };
function dmPerson(p, i) {
  const usable = p.emails.filter((e) => e.kind !== "guess");
  const first = usable.find((e) => e.kind !== "known") || usable[0];
  const mail = (e) => { const [tone, label] = DM_KIND[e.kind] || DM_KIND.guess; const chip = `<span class="os-chip ${tone}">${label}</span>`;
    return e.kind === "guess" ? `<li><span>${escapeHtml(e.address)}</span>${chip}</li>` : `<li><label><input type="radio" name="email-${i}" value="${escapeHtml(e.address)}"${e === first ? " checked" : ""}> ${escapeHtml(e.address)}</label>${chip}${/^http/.test(e.source) ? ` <small>${slLink(e.source, "source")}</small>` : ""}</li>`; };
  const links = Object.entries(p.links).map(([k, url]) => slLink(url, DM_NAMES[k])).join(" ");
  return `<article class="dm-person" data-dm-person="${i}">
    <header><div><h4>${escapeHtml(p.name)}</h4><small class="muted">${escapeHtml(p.title || "No title found")}</small></div>
      <span class="os-chip ${p.proof ? "ok" : p.typed ? "info" : "warn"}">${p.proof ? "Confirmed" : p.typed ? "Added by you" : "Not confirmed"}</span></header>
    ${p.proof ? `<p>Harvey saw this name with the company on ${dmSite(p.proof)}.</p>` : p.typed ? "" : `<p>Harvey could not check this itself. Open the source before you use it: ${p.sources.map(dmSite).join(", ")}</p>`}
    ${links ? `<div class="dm-links">${links}</div>` : ""}
    <ul class="dm-facts">${p.emails.map(mail).join("")}${p.phones.map((n, j) => `<li><label><input type="checkbox" name="phone-${i}" value="${escapeHtml(n.number)}"${n.source === "GetProspect" || n.source === "you" ? " checked" : ""}> ${escapeHtml(n.number)}</label><small class="muted">${escapeHtml(n.source === "you" ? "added by you" : n.source === "GetProspect" ? "from GetProspect" : "from web search, may be the company's number")}</small></li>`).join("")}
      ${p.emails.length || p.phones.length ? "" : '<li class="muted">No email or phone of their own found.</li>'}</ul>
    <div class="dm-actions"><button type="button" class="button primary" data-dm-use${dm.busy ? " disabled" : ""}>Use this person</button>
      ${dm.detail.getprospect && currentUser?.role === "admin" ? `<button type="button" class="button quiet" data-dm-ask="email"${dm.busy ? " disabled" : ""}>Ask GetProspect: email</button><button type="button" class="button quiet" data-dm-ask="phone"${dm.busy ? " disabled" : ""}>Phone ($0.12)</button>` : ""}</div>
  </article>`;
}
function dmRenderDetail() {
  const d = dm.detail;
  if (!d) { dmEl("detail").innerHTML = `<p class="empty-state">${dm.open ? "Opening…" : "Choose a lead, or select several and press Find selected. Each one takes about a minute."}</p>`; return; }
  const working = dmWorking(d);
  const links = Object.entries(DM_NAMES).map(([k, label]) => d.links[k] ? slLink(d.links[k].url, `${label}${d.links[k].from === "search" ? " (from search)" : ""}`) : /^https?:/.test(d[k]) ? slLink(d[k], label) : "").filter(Boolean).join(" ");
  dmEl("detail").innerHTML = `
    <header class="fe-head"><div><h3>${escapeHtml(d.company || d.website)}</h3><small class="muted">${escapeHtml(d.name || "No name in the lead yet")}${d.website ? ` · ${dmSite(/^http/.test(d.website) ? d.website : `https://${d.website}`)}` : ""}</small></div>
      <button type="button" class="button ${d.people.length ? "quiet" : "primary"}" data-dm-find${working ? " disabled" : ""}>${working ? (d.status === "queued" ? "In line…" : "Searching…") : d.status ? "Search again" : "Find decision maker"}</button></header>
    ${links ? `<div class="dm-links">${links}</div>` : ""}
    <p class="muted st-facts">In the lead now: ${escapeHtml(d.emails.join(", ") || "no email")}${d.phone ? ` · ${escapeHtml(d.phone)}` : ""}</p>
    ${working ? `<p class="fe-note">${escapeHtml(d.status === "queued" ? "Waiting for its turn." : `${d.step}…`)} You can leave this page; the search goes on while Harvey is open.</p>` : ""}
    ${d.error && !working ? `<p class="fe-note bad">${escapeHtml(d.error)}</p>` : ""}
    ${d.note && !working ? `<p class="fe-note">${escapeHtml(d.note)}</p>` : ""}
    ${d.used ? `<p class="fe-note"><b>${escapeHtml(d.used)}</b> is saved in this lead.</p>` : ""}
    ${d.people.map(dmPerson).join("") || (d.status === "done" ? '<p class="empty-state">Harvey found nobody it can name for this company. Small businesses often do not publish it.</p>' : "")}
    ${working ? "" : `<details class="dm-add"${d.status === "done" && !d.people.length ? " open" : ""}><summary>Look yourself, or add a person by hand</summary>
      <p class="muted st-facts">Pages that need a sign-in, like LinkedIn and Facebook, are for you to open. These open a Google search:</p>
      <div class="dm-links">${Object.entries(d.look).map(([k, url]) => slLink(url, k)).join(" ")}</div>
      <form class="fu-form" id="dm-form"><label>Name<input name="name" maxlength="80" required></label><label>Title<input name="title" maxlength="120" placeholder="Owner"></label>
        <label>Email<input name="email" type="email" maxlength="254"></label><label>Phone<input name="phone" type="tel" maxlength="40"></label>
        <label>LinkedIn, Facebook or Instagram link<input name="link" type="url" maxlength="500"></label><button type="submit" class="button">Add person</button></form></details>`}`;
}

async function loadMakers() {
  dm.data = await request("/api/decision-makers");
  dmRenderList();
  clearTimeout(dm.timer);
  if (dm.data.running) dm.timer = setTimeout(dmPoll, 4000);
}
async function dmPoll() {
  if (!token || pageViews["decision-makers"].hidden) return;     // the page asks again when it is opened
  if (dm.busy) { dm.timer = setTimeout(dmPoll, 1500); return; }   // a save is running: it refreshes the page itself
  const was = dm.detail && dmWorking(dm.detail);
  try {
    await loadMakers();
    if (was && dm.open) await dmOpen(dm.open);
    if (!dm.data.running) dmMessage("The search is finished.");
  } catch { dm.timer = setTimeout(dmPoll, 8000); }
}
async function dmOpen(key) {
  if (dm.open !== key) { dm.open = key; dm.detail = null; dmRenderDetail(); }
  const detail = await request("/api/decision-makers/open", { method: "POST", body: JSON.stringify({ key }) });
  if (dm.open !== key) return;
  dm.detail = detail;
  dmRenderList();
  dmRenderDetail();
}
const dmPost = (path, body) => request(`/api/decision-makers/${path}`, { method: "POST", body: JSON.stringify(body) });
async function dmFind(keys) {
  await dmPost("find", { keys });
  dm.picked.clear();
  await loadMakers();
  if (keys.includes(dm.open)) await dmOpen(dm.open);
}
/* From a lead's panel or a first email. */
async function dmShow(key) {
  document.querySelectorAll("dialog[open]").forEach((box) => box.close());
  setPage("decision-makers");
  dm.tab = "all"; dm.q = ""; dmEl("search").value = "";
  try { await loadMakers(); await dmOpen(key); dmEl("list").querySelector(".open")?.scrollIntoView({ block: "nearest" }); } catch (error) { dmMessage(error.message, true); }
}
document.addEventListener("click", async (e) => {
  const key = e.target.closest("[data-dm-lead]")?.dataset.dmLead;
  if (key && (pageViews["first-emails"].hidden || (await feLeave()))) dmShow(key);
});

document.querySelectorAll('[data-page-nav="decision-makers"]').forEach((button) => button.addEventListener("click", () => {
  if (!dm.detail) dmRenderDetail();
  loadMakers().then(() => (dm.open ? dmOpen(dm.open) : null)).catch((error) => dmMessage(error.message, true));
}));
dmEl("tabs").addEventListener("click", (e) => { const tab = e.target.closest("[data-dm-tab]")?.dataset.dmTab; if (tab) { dm.tab = tab; dm.picked.clear(); dmRenderList(); } });
dmEl("search").addEventListener("input", (e) => { dm.q = e.target.value; if (dm.data) dmRenderList(); });
dmEl("list").addEventListener("click", async (e) => {
  const key = e.target.closest("[data-dm-open]")?.dataset.dmOpen;
  if (!key) return;
  try { await dmOpen(key); } catch (error) { dmMessage(error.message, true); }
  if (window.innerWidth < 1000) dmEl("detail").scrollIntoView({ block: "start" });
});
dmEl("list").addEventListener("change", (e) => {
  const key = e.target.dataset.dmPick;
  if (!key) return;
  if (e.target.checked) dm.picked.add(key); else dm.picked.delete(key);
  dmRenderList();
});
dmEl("all").addEventListener("change", (e) => {
  dm.picked.clear();
  if (e.target.checked) for (const l of dmRows()) if (!dmWorking(l)) dm.picked.add(l.key);
  dmRenderList();
});
dmEl("many").addEventListener("click", async () => {
  try {
    if (dm.data.running) { await dmPost("stop", {}); await loadMakers(); dmMessage("Stopped. The ones being searched right now still finish."); return; }
    const keys = [...dm.picked];
    if (keys.length > 5 && !window.confirm(`Search for ${keys.length} leads? It takes about ${Math.ceil(keys.length / 2)} minutes and uses your ChatGPT plan's limit. Keep Harvey open.`)) return;
    await dmFind(keys);
  } catch (error) { dmMessage(error.message, true); }
});

async function dmDo(waiting, work) {
  if (dm.busy) return;
  dm.busy = true;
  dmEl("detail").querySelectorAll("button").forEach((b) => { b.disabled = true; });
  dmMessage(waiting, false, true);
  let said;
  try { said = [await work()]; } catch (error) { said = [error.message, true]; }
  dm.busy = false;
  try { await loadMakers(); await dmOpen(dm.open); } catch (error) { if (!said[1]) said = [error.message, true]; }
  dmMessage(...said);
}
dmEl("detail").addEventListener("click", async (e) => {
  const d = dm.detail;
  if (!d) return;
  if (e.target.closest("[data-dm-find]")) { try { await dmFind([d.key]); } catch (error) { dmMessage(error.message, true); } return; }
  const box = e.target.closest("[data-dm-person]");
  if (!box) return;
  const index = Number(box.dataset.dmPerson);
  const person = d.people[index];
  const what = e.target.closest("[data-dm-ask]")?.dataset.dmAsk;
  if (what) await dmDo("Asking GetProspect. This can take a minute…", async () => {
    const { found } = await dmPost("ask", { key: d.key, index, what });
    return found.length ? `Found: ${found.join(", ")}` : `GetProspect has no ${what} for ${person.name}.`;
  });
  if (e.target.closest("[data-dm-use]")) {
    const email = box.querySelector('input[type="radio"]:checked')?.value || "";
    const phone = box.querySelector('input[type="checkbox"]:checked')?.value || "";
    const warn = [d.name && d.name !== person.name ? `This replaces the name ${d.name}.` : "", !person.proof && !person.typed ? "Harvey could not confirm this person." : ""].filter(Boolean).join("\n");
    if (warn && !window.confirm(`Use ${person.name} for ${d.company}?\n\n${warn}`)) return;
    await dmDo("Saving…", async () => {
      const saved = await dmPost("use", { key: d.key, index, email, phone });
      dm.open = saved.key;
      return `${person.name} is saved in the lead.${saved.draft ? " The waiting first email now greets them; read it before you send it." : ""}`;
    });
  }
});
dmEl("detail").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target.elements;
  const body = { key: dm.detail.key, name: f.name.value, title: f.title.value, email: f.email.value, phone: f.phone.value, link: f.link.value };
  await dmDo("Saving…", async () => { await dmPost("person", body); return "Added. Press Use this person to put them in the lead."; });
});
