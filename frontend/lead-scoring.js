/* Lead scoring: upload the day's companies, watch the research, see every score with its reasons.
 * Loaded after decision-makers.js; reuses request(), escapeHtml(), setMessage(), slLink() and the first-emails page. */

pageViews["lead-scoring"] = document.querySelector("#lead-scoring-page");

const ls = { data: null, tab: "passed", q: "", open: null, detail: null, busy: false, timer: null };
const lsEl = (id) => document.querySelector(`#ls-${id}`);
const LS_EMPTY = { passed: "No lead has passed yet.", low: "Nothing here yet.", working: "Nothing is waiting. Upload a file to start.", problem: "No problems.", skipped: "Nothing was left out." };
let lsClear = null;
function lsMessage(text, isError = false, keep = false) {
  clearTimeout(lsClear);
  setMessage(lsEl("message"), text, isError);
  if (!isError && !keep) lsClear = setTimeout(() => setMessage(lsEl("message"), ""), 9000);
}
const lsNumber = (n) => Number(n || 0).toLocaleString("en-US");
const lsLeads = (n) => `${lsNumber(n)} ${n === 1 ? "lead" : "leads"}`;

function lsChip(l) {
  if (l.status === "queued") return '<span class="os-chip soon">In line</span>';
  if (l.status === "deep") return '<span class="os-chip soon">Waiting for search</span>';
  if (["checking", "searching", "saving"].includes(l.status)) return '<span class="os-chip info">Working</span>';
  if (l.status !== "done") return "";
  return `<b class="ls-score${l.score >= ls.data.needed ? " good" : ""}">${l.score}</b>`;
}
function lsRender() {
  const d = ls.data;
  const tabs = [["passed", `${d.needed} and above`], ["low", `Below ${d.needed}`], ["working", "In progress"], ["problem", "Problems"], ["skipped", "Left out"]];
  lsEl("tabs").innerHTML = tabs.map(([key, label]) => `<button type="button" data-ls-tab="${key}" aria-pressed="${ls.tab === key}">${label} (${lsNumber(d.counts[key])})</button>`).join("");
  lsEl("numbers").innerHTML = [["Given today", `${lsNumber(d.today.given)} of ${lsNumber(d.today.goal)}`], ["Scored today", lsNumber(d.today.scored)], [`${d.needed} and above today`, lsNumber(d.today.passed)], ["Emails ready to send", lsNumber(d.ready)]]
    .map(([label, value]) => `<div><dt>${label}</dt><dd>${value}</dd></div>`).join("");
  const working = d.counts.working;
  lsEl("bar").hidden = !working;
  lsEl("bar").firstElementChild.style.width = `${d.today.given ? Math.round((d.today.scored / d.today.given) * 100) : 0}%`;
  lsEl("state").textContent = !working ? "Nothing is running. Upload a CSV or Excel file to start."
    : d.stopped ? `Stopped. ${lsLeads(working)} still to do.`
    : d.paused ? `Waiting: ${d.paused.why} Harvey tries again by itself in about ${d.paused.minutes} min. ${lsLeads(working)} still to do.`
    : `Researching. ${lsLeads(working)} still to do. You can use other pages; keep Harvey open.`;
  lsEl("toggle").hidden = !working && !d.counts.problem;
  lsEl("toggle").textContent = working ? (d.stopped || d.paused ? "Continue now" : "Stop") : "Try problems again";
  lsEl("list").innerHTML = d.leads.map((l) => `<li class="fe-row${l.id === ls.open ? " open" : ""}"><button type="button" class="fe-open" data-ls-open="${l.id}"><strong>${escapeHtml(l.company || l.domain || l.email)}</strong><small class="muted">${escapeHtml(l.step || (["done", "queued", "deep"].includes(l.status) && !(l.score >= d.needed && l.note) ? l.domain || l.email : l.note) || l.email)}</small></button>${lsChip(l)}</li>`).join("")
    || `<li class="empty-state">${ls.q ? "Nothing matches your search." : LS_EMPTY[ls.tab]}</li>`;
  const more = d.counts[ls.tab] - d.leads.length;
  lsEl("more").textContent = more > 0 && !ls.q ? `${lsNumber(more)} more. Search to find one.` : "";
}

function lsRenderDetail() {
  const d = ls.detail;
  if (!d) { lsEl("detail").innerHTML = `<p class="empty-state">${ls.open ? "Opening…" : "Choose a lead to see its score and the reasons."}</p>`; return; }
  const passed = d.status === "done" && d.score >= d.needed;
  const parts = d.parts.map(([label, points, of, why, link]) => `<li><div><b>${escapeHtml(label)}</b><span>${points} of ${of}</span></div><progress max="${of}" value="${points}" aria-label="${escapeHtml(label)}"></progress>
      <p>${escapeHtml(why)}${/^https?:/.test(link || "") ? ` ${slLink(link, "source")}` : ""}</p></li>`).join("");
  const links = Object.entries(d.links).map(([k, url]) => slLink(url, k[0].toUpperCase() + k.slice(1))).join(" ");
  const off = ls.busy ? " disabled" : "";
  const action = d.draft_id ? `<button type="button" class="button primary" data-ls-email="${d.draft_id}">${d.draft === "draft" ? "Open the email" : "See the email"}</button>`
    : passed && d.lead_id ? `<button type="button" class="button primary" data-ls-write${off}>Write the email</button>`
    : d.status === "problem" ? `<button type="button" class="button primary" data-ls-retry${off}>Try again</button>` : "";
  lsEl("detail").innerHTML = `
    <header class="fe-head"><div><h3>${escapeHtml(d.company)}</h3><small class="muted">${[d.niche, d.place, d.email, d.phone].filter(Boolean).map(escapeHtml).join(" · ")}${d.site ? ` · ${slLink(d.site, escapeHtml(d.domain || "website"))}` : ""}</small></div>${action}</header>
    ${d.status === "done" ? `<p class="ls-verdict"><b class="ls-score big${passed ? " good" : ""}">${d.score}</b> <span>${passed ? "This lead gets an email." : `Below ${d.needed}: no email goes to this lead.`}</span></p>` : ""}
    ${d.note ? `<p class="fe-note${d.status === "problem" ? " bad" : ""}">${escapeHtml(d.note)}</p>` : ""}
    ${d.what ? `<p>${escapeHtml(d.what)}</p>` : ""}${links ? `<div class="dm-links">${links}</div>` : ""}
    ${parts ? `<ul class="ls-parts">${parts}</ul>` : ""}
    ${d.facts.length ? `<div class="fe-research"><h4>What their website needs</h4><dl>${d.facts.map(([label, value]) => `<div class="warn"><dt>${escapeHtml(label)}</dt><dd>${escapeHtml(value)}</dd></div>`).join("")}</dl></div>` : ""}
    ${["queued", "checking", "deep", "searching", "saving"].includes(d.status) ? '<p class="muted">The score appears here when the research is done.</p>' : ""}`;
}

/* Do higher scores really answer more? Counted from who was emailed and who wrote back. */
async function lsCheck() {
  const c = await request("/api/lead-scoring/check"), rate = (n, of) => (of ? `${Math.round((n / of) * 1000) / 10}%` : "");
  document.querySelector("#ls-check-text").textContent = c.verdict + (c.resting ? ` ${c.resting} more leads were emailed in the last five days and do not count yet.` : "");
  document.querySelector("#ls-check-table").innerHTML = `<thead><tr><th>Score</th><th>Emailed</th><th>Answered</th><th>Interested</th></tr></thead><tbody>${c.groups.map((g) => `<tr><td>${g.label}</td><td>${g.emailed}</td><td>${g.replied} <small class="muted">${rate(g.replied, g.emailed)}</small></td><td>${g.keen} <small class="muted">${rate(g.keen, g.emailed)}</small></td></tr>`).join("")}</tbody>`;
  document.querySelector("#ls-check-parts").innerHTML = c.parts.length ? `<h4>Average points, of the ones who answered and the ones who did not</h4><ul>${c.parts.map((p) => `<li><span>${escapeHtml(p.name)}</span><b>${p.replied}%</b><span class="muted">${p.silent}%</span></li>`).join("")}</ul>` : "";
}
document.querySelector("#ls-check").addEventListener("toggle", (e) => { if (e.target.open) lsCheck().catch((error) => lsMessage(error.message, true)); });

async function loadScoring() {
  const tab = ls.tab, q = ls.q;
  const data = await request(`/api/lead-scoring?tab=${tab}&q=${encodeURIComponent(q)}`);
  if (tab !== ls.tab || q !== ls.q) return;
  ls.data = data;
  lsRender();
  clearTimeout(ls.timer);
  if (data.counts.working && !data.stopped) ls.timer = setTimeout(lsPoll, 5000);
}
async function lsPoll() {
  if (!token || pageViews["lead-scoring"].hidden) return;        // the page asks again when it is opened
  const before = ls.data.leads.find((l) => l.id === ls.open)?.status;
  try {
    await loadScoring();
    if (ls.open && before && ls.data.leads.find((l) => l.id === ls.open)?.status !== before) await lsOpen(ls.open);
    if (!ls.data.counts.working) lsMessage("Every lead is scored.");
  } catch { ls.timer = setTimeout(lsPoll, 10000); }
}
async function lsOpen(id) {
  if (ls.open !== id) { ls.open = id; ls.detail = null; lsRenderDetail(); }
  const detail = await request(`/api/lead-scoring/${id}`);
  if (ls.open !== id) return;
  ls.detail = detail;
  if (ls.data) lsRender();
  lsRenderDetail();
}
async function lsDo(work, said) {
  if (ls.busy) return;
  ls.busy = true;
  lsEl("toggle").disabled = lsEl("file").disabled = true;
  if (ls.detail) lsRenderDetail();
  let text = [said];
  try { const answer = await work(); if (typeof answer === "string") text = [answer]; } catch (error) { text = [error.message, true]; }
  ls.busy = false;
  lsEl("toggle").disabled = lsEl("file").disabled = false;
  await loadScoring().catch(() => {});
  if (ls.open) await lsOpen(ls.open).catch(() => {});
  lsMessage(...text);
}
const lsPost = (path, body) => request(`/api/lead-scoring/${path}`, { method: "POST", ...(body ? { body: JSON.stringify(body) } : {}) });

function lsUpload(file) {
  if (!file) return;
  if (file.size > 10_000_000) { lsMessage("That file is too large (10 MB at most).", true); return; }
  lsMessage(`Reading ${file.name}…`, false, true);
  lsDo(async () => {
    const data = await new Promise((done, fail) => { const r = new FileReader(); r.onload = () => done(r.result.split(",")[1] || ""); r.onerror = () => fail(new Error("The file could not be read.")); r.readAsDataURL(file); });
    if (!data) throw new Error("That file is empty.");
    const { added, skipped } = await lsPost("upload", { name: file.name, data });
    ls.tab = added ? "working" : "skipped";
    return `${lsLeads(added)} added.${skipped ? ` ${lsNumber(skipped)} left out: already known, twice in the file, or marked do not contact.` : ""}${added ? " The research has started." : ""}`;
  });
}

document.querySelectorAll('[data-page-nav="lead-scoring"]').forEach((button) => button.addEventListener("click", () => {
  if (!ls.detail) lsRenderDetail();
  loadScoring().catch((error) => lsMessage(error.message, true));
}));
lsEl("file").addEventListener("change", (e) => { lsUpload(e.target.files[0]); e.target.value = ""; });
const lsDrop = lsEl("drop");
["dragover", "dragleave", "drop"].forEach((kind) => lsDrop.addEventListener(kind, (e) => {
  e.preventDefault();
  lsDrop.classList.toggle("over", kind === "dragover");
  if (kind === "drop" && !ls.busy) lsUpload(e.dataTransfer.files[0]);
}));
lsEl("toggle").addEventListener("click", () => {
  const d = ls.data;
  if (!d.counts.working) lsDo(() => lsPost("retry"), "Trying the problem leads again.");
  else if (d.stopped || d.paused) lsDo(() => lsPost("continue"), "Research continues.");
  else lsDo(() => lsPost("stop"), "Stopped. Leads being checked right now are finished first.");
});
lsEl("tabs").addEventListener("click", (e) => {
  const tab = e.target.closest("[data-ls-tab]")?.dataset.lsTab;
  if (tab) { ls.tab = tab; loadScoring().catch((error) => lsMessage(error.message, true)); }
});
let lsTyping = null;
lsEl("search").addEventListener("input", (e) => { ls.q = e.target.value; clearTimeout(lsTyping); lsTyping = setTimeout(() => loadScoring().catch((error) => lsMessage(error.message, true)), 250); });
lsEl("list").addEventListener("click", async (e) => {
  const id = Number(e.target.closest("[data-ls-open]")?.dataset.lsOpen);
  if (!id) return;
  try { await lsOpen(id); } catch (error) { lsMessage(error.message, true); }
  if (window.innerWidth < 1000) lsEl("detail").scrollIntoView({ block: "start" });
});
async function lsShowEmail(id) {
  setPage("first-emails");
  fe.q = ""; feEl("search").value = "";
  if (id) fe.open = id;
  await loadFirstEmails().catch((error) => feMessage(error.message, true));
  const draft = feDraft(id);
  if (draft) { fe.tab = draft.status === "draft" ? "draft" : "sent"; feRender(); feEl("list").querySelector(".open")?.scrollIntoView({ block: "nearest" }); }
  feLoadMissing();
}
lsEl("detail").addEventListener("click", (e) => {
  const email = e.target.closest("[data-ls-email]")?.dataset.lsEmail;
  if (email) lsShowEmail(Number(email));
  if (e.target.closest("[data-ls-write]")) { lsMessage("Harvey is writing the email. This takes about a minute.", false, true); lsDo(() => lsPost(`${ls.open}/write`), "The email is ready. Read it before you send it."); }
  if (e.target.closest("[data-ls-retry]")) lsDo(() => lsPost(`${ls.open}/retry`), "Back in line.");
});
