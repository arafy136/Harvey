/* Find leads: what Harvey found by itself, where it looks, and what goes on into scoring.
 * Loaded after lead-scoring.js; reuses request(), escapeHtml(), setMessage(), slLink() and the .fe-* / .ls-* layout. */

pageViews["lead-finder"] = document.querySelector("#lead-finder-page");

const lf = { data: null, tab: "request", q: "", open: null, busy: false, timer: null, form: false };
const lfEl = (id) => document.querySelector(`#lf-${id}`);
const LF_TABS = [["request", "Asking for work now"], ["business", "Businesses"], ["no_website", "Without a website"], ["added", "In your leads"], ["known", "Already known"]];
const LF_EMPTY = { request: "No open requests yet. Press Search now.", business: "No businesses yet. Press Search now, or choose a city above.", no_website: "Nothing here yet.", added: "You have not added any yet.", known: "Nothing here." };
let lfClear = null;
function lfMessage(text, isError = false) {
  clearTimeout(lfClear);
  setMessage(lfEl("message"), text, isError);
  if (isError) lfEl("message").scrollIntoView({ block: "center" });
  if (!isError) lfClear = setTimeout(() => setMessage(lfEl("message"), ""), 9000);
}
const lfDay = (d) => d ? new Date(`${d}T12:00:00`).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "";

function lfChip(l) {
  if (l.kind === "request") return l.deadline ? `<small class="muted">until ${lfDay(l.deadline)}</small>` : "";
  if (l.score !== null) return `<b class="ls-score${l.score >= lf.data.needed ? " good" : ""}">${l.score}</b>`;
  if (l.status === "sent") return l.scoring === "problem" ? '<span class="os-chip soon">Problem</span>' : '<span class="os-chip info">Scoring</span>';
  if (l.status === "no_website") return l.maybe ? '<span class="os-chip warn">See for yourself</span>' : l.checked_at ? '<span class="os-chip ok">Checked</span>' : '<span class="os-chip soon">Not checked</span>';
  return l.status === "waiting" ? '<span class="os-chip soon">Waiting</span>' : "";
}

function lfRender() {
  const d = lf.data, s = d.settings;
  lfEl("numbers").innerHTML = [["Sent to scoring today", `${d.sent_today} of ${s.daily_goal}`], [`Passed (${d.needed}+)`, d.passed], ["Waiting", d.waiting], ["Open requests", d.counts.request]]
    .map(([label, value]) => `<div><dt>${label}</dt><dd>${typeof value === "number" ? value.toLocaleString("en-US") : value}</dd></div>`).join("");
  lfEl("state").textContent = d.running ? `${d.step}…` : s.note || "Harvey has not searched yet.";
  lfEl("auto").checked = s.enabled;
  lfEl("auto-note").textContent = s.enabled ? "On. Harvey searches every hour until today's limit is reached, while it is open." : "Off. Harvey searches only when you press a button.";
  lfEl("run").textContent = d.running ? "Stop" : "Search now";
  lfEl("here").disabled = d.running;
  lfEl("trade").innerHTML ||= Object.entries(d.trades).map(([k, label]) => `<option value="${k}">${escapeHtml(label)}</option>`).join("");
  lfEl("places").innerHTML = s.places.map((p) => `<option value="${escapeHtml(p)}"></option>`).join("");
  if (!lf.form) {
    lf.form = true;
    lfEl("set-places").value = s.places.join("\n");
    lfEl("set-goal").value = s.daily_goal;
    const boxes = (name, all, on) => Object.entries(all).map(([k, label]) => `<label><input type="checkbox" name="${name}" value="${k}"${on.includes(k) ? " checked" : ""}> ${escapeHtml(label)}</label>`).join("");
    lfEl("set-trades").innerHTML = boxes("trades", d.trades, s.trades);
    lfEl("set-sources").innerHTML = boxes("sources", d.sources, s.sources);
  }
  lfEl("tabs").innerHTML = LF_TABS.map(([key, label]) => `<button type="button" data-lf-tab="${key}" aria-pressed="${lf.tab === key}">${label} (${d.counts[key].toLocaleString("en-US")})</button>`).join("");
  lfEl("list").innerHTML = d.leads.map((l) => `<li class="fe-row${l.id === lf.open ? " open" : ""}"><button type="button" class="fe-open" data-lf-open="${l.id}"><strong>${escapeHtml(l.title || l.company)}</strong><small class="muted">${escapeHtml([l.title ? l.company : l.trade, l.place, l.worth].filter(Boolean).join(" · "))}</small></button>${lfChip(l)}</li>`).join("")
    || `<li class="empty-state">${lf.q ? "Nothing matches your search." : LF_EMPTY[lf.tab]}</li>`;
  const more = d.counts[lf.tab] - d.leads.length;
  lfEl("more").textContent = more > 0 && !lf.q ? `${more.toLocaleString("en-US")} more. Search to find one.` : "";
  lfRenderDetail();
}

function lfRenderDetail() {
  const l = lf.data?.leads.find((x) => x.id === lf.open);
  if (!l) { lfEl("detail").innerHTML = `<p class="empty-state">${lf.data?.leads.length ? "Choose one to see the details." : "What Harvey finds opens here."}</p>`; return; }
  const off = lf.busy ? " disabled" : "", request_ = l.kind === "request";
  const facts = [["Where", l.place], ["Budget", l.worth], ["Answer before", lfDay(l.deadline)], ["Posted", lfDay(l.posted)], ["Email", l.email], ["Phone", l.phone], ["Found on", lf.data.sources[l.source] || l.source]].filter(([, v]) => v);
  const tender = ["contracts", "tenders", "ted"].includes(l.source);
  const said = request_ ? (tender ? "A public tender. Read on the notice who may apply and how; answers by email are often not accepted." : "They are asking for this work now. Open the post and answer there yourself.")
    : l.status === "no_website" ? l.note ? l.note : !l.checked_at ? "The map shows no website. Harvey has not looked on the web yet."
      : l.maybe ? "A business list names a website, or their own email address suggests one, but Harvey could not confirm it. Open it with care: it may belong to someone else by now. If they really have none, press Write the first email."
      : `Harvey looked in two business lists and at the web addresses their name suggests, and found no website. ${l.email ? "Harvey writes their first email on its next search." : "It has no email for them, so call them or find one."}`
    : ["known", "added"].includes(l.status) ? l.note || "In your leads." : l.status === "waiting" ? `Waits for scoring. ${l.note}` : l.score === null ? "Harvey is researching it. See Lead scoring." : l.score >= lf.data.needed ? "Passed. It is in your leads with a drafted email." : `Below ${lf.data.needed}: no email goes to this lead.`;
  lfEl("detail").innerHTML = `
    <header class="fe-head"><div><h3>${escapeHtml(l.title || l.company)}</h3><small class="muted">${escapeHtml(l.title ? l.company : l.trade)}</small></div>
      <div class="dm-actions">${l.link && request_ ? `<a class="button primary" href="${escapeHtml(l.link)}" target="_blank" rel="noopener noreferrer">Open the post</a>` : ""}
      ${["new", "no_website"].includes(l.status) ? `<button type="button" class="button${request_ ? "" : " primary"}" data-lf-do="add"${off}>Add to my leads</button><button type="button" class="button quiet" data-lf-do="hide"${off}>Not for us</button>` : ""}
      ${l.status === "no_website" && l.email && l.checked_at ? `<button type="button" class="button quiet" data-lf-do="first-email"${off}>Write the first email</button>` : ""}
      ${l.status === "no_website" ? `<button type="button" class="button quiet" data-lf-do="verify"${off}>Look again</button>` : ""}
      ${l.status === "waiting" ? `<button type="button" class="button quiet" data-lf-do="hide"${off}>Not for us</button>` : ""}</div></header>
    <p class="fe-note">${escapeHtml(said)}</p>
    <div class="fe-research"><dl>${facts.map(([k, v]) => `<div><dt>${k}</dt><dd>${escapeHtml(v)}</dd></div>`).join("")}</dl></div>
    <p class="dm-links">${[l.website && !/(facebook|instagram)\.com/i.test(l.website) && slLink(l.website, "Their website"), l.status === "no_website" && l.maybe && slLink(l.maybe, "Maybe their website"), l.social && slLink(l.social, l.social.includes("instagram") ? "Instagram" : "Facebook"),
      l.status === "no_website" && slLink(`https://www.google.com/search?q=${encodeURIComponent(`${l.company} ${l.place}`)}`, "Search the web"), l.link && !request_ && slLink(l.link, "Where it was found")].filter(Boolean).join(" ")}</p>
    ${l.about ? `<p class="lf-about">${escapeHtml(l.about)}</p>` : ""}`;
}

async function loadFinder() {
  const tab = lf.tab, q = lf.q;
  const data = await request(`/api/lead-finder?tab=${tab}&q=${encodeURIComponent(q)}`);
  if (tab !== lf.tab || q !== lf.q) return;
  lf.data = data;
  lfRender();
  clearTimeout(lf.timer);
  lf.timer = setTimeout(() => { if (token && !pageViews["lead-finder"].hidden) loadFinder().catch(() => {}); }, data.running ? 3000 : 20000);
}
async function lfDo(work, said) {
  if (lf.busy) return;
  lf.busy = true;
  lfEl("run").disabled = true;
  let text = [said];
  try { await work(); } catch (error) { text = [error.message, true]; }
  lf.busy = false;
  lfEl("run").disabled = false;
  await loadFinder().catch(() => {});
  if (text[0]) lfMessage(...text);
}
const lfPost = (path, body) => request(`/api/lead-finder/${path}`, { method: "POST", ...(body ? { body: JSON.stringify(body) } : {}) });
const lfSave = (values) => request("/api/lead-finder/settings", { method: "PUT", body: JSON.stringify(values) });

document.querySelectorAll('[data-page-nav="lead-finder"]').forEach((b) => b.addEventListener("click", () => loadFinder().catch((error) => lfMessage(error.message, true))));
lfEl("run").addEventListener("click", () => lf.data?.running ? lfDo(() => lfPost("stop"), "Harvey stops after this step.") : lfDo(() => lfPost("search", {}), "Harvey is searching. You can use other pages."));
lfEl("auto").addEventListener("change", (e) => lfDo(() => lfSave({ enabled: e.target.checked }), e.target.checked ? "Harvey now finds leads by itself." : "Harvey no longer searches by itself."));
lfEl("search-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const place = lfEl("place").value.trim();
  if (!place) { lfMessage("Write a city, for example: Austin, Texas, USA.", true); return; }
  lf.tab = "business";
  lfDo(() => lfPost("search", { place, trade: lfEl("trade").value }), `Searching in ${place}.`);
});
lfEl("settings").addEventListener("submit", (e) => {
  e.preventDefault();
  const picked = (name) => [...e.target.querySelectorAll(`[name="${name}"]:checked`)].map((x) => x.value);
  lfDo(async () => { await lfSave({ places: lfEl("set-places").value.split("\n"), trades: picked("trades"), sources: picked("sources"), daily_goal: Number(lfEl("set-goal").value) }); lf.form = false; }, "Saved.");
});
lfEl("tabs").addEventListener("click", (e) => {
  const tab = e.target.closest("[data-lf-tab]")?.dataset.lfTab;
  if (tab) { lf.tab = tab; lf.open = null; loadFinder().catch((error) => lfMessage(error.message, true)); }
});
lfEl("list").addEventListener("click", (e) => {
  const id = e.target.closest("[data-lf-open]")?.dataset.lfOpen;
  if (id) { lf.open = Number(id); lfRender(); if (matchMedia("(max-width: 1000px)").matches) lfEl("detail").scrollIntoView({ block: "start" }); }
});
lfEl("detail").addEventListener("click", (e) => {
  const what = e.target.closest("[data-lf-do]")?.dataset.lfDo;
  if (what === "verify" || what === "first-email") { let said = ""; lfDo(async () => { said = (await lfPost(`${lf.open}/${what}`)).message; }, "").then(() => said && lfMessage(said)); return; }
  if (what) lfDo(() => lfPost(`${lf.open}/${what}`), what === "add" ? "Added to your leads." : "Hidden.");
});
let lfTyping = null;
lfEl("search").addEventListener("input", (e) => { clearTimeout(lfTyping); lfTyping = setTimeout(() => { lf.q = e.target.value; loadFinder().catch(() => {}); }, 300); });
