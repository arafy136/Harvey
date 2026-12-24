const sessionKey = "harvey.session-token";
const loginView = document.querySelector("#login-view");
const dashboardView = document.querySelector("#dashboard-view");
const loginForm = document.querySelector("#login-form");
const companyForm = document.querySelector("#company-form");
const loginError = document.querySelector("#login-error");
const dashboardMessage = document.querySelector("#dashboard-message");
const companyList = document.querySelector("#company-list");
const prospectList = document.querySelector("#prospect-list");
const sidebarToggle = document.querySelector("#sidebar-toggle");
const localDashboardUrl = "http://127.0.0.1:8000/dashboard/";
const openedFromFile = window.location.protocol === "file:";
// Served by Harvey itself: locally, or remotely through the owner's Cloudflare Tunnel.
const servedByHarvey = (
  window.location.protocol.startsWith("http")
  && window.location.pathname.startsWith("/dashboard")
);
const apiBaseUrl = servedByHarvey ? "" : "http://127.0.0.1:8000";

let token = sessionStorage.getItem(sessionKey);
let companySearchTimer;
let prospectSearchTimer;
let selectedCompany;
let selectedCompanyProspects = [];
let selectedProspect;
let companyCache = [];
let prospectCache = [];
let selectedOnboarding;
let currentUser;
let integrationStatus;
let lastDashboardSummary;
let voiceAiStatus;
let prospectingSearches = [];
let selectedProspectingSearch;
let autopilotState;
let missionControlState;
let leadSignals = [];
let selectedLeadSignal;
let selectedLeadSource;

function setSidebarCollapsed(collapsed) {
  document.querySelector(".dashboard-shell").classList.toggle("sidebar-collapsed", collapsed);
  sidebarToggle.setAttribute("aria-expanded", String(!collapsed));
  sidebarToggle.setAttribute("aria-label", collapsed ? "Expand navigation" : "Collapse navigation");
  sidebarToggle.title = collapsed ? "Expand navigation" : "Collapse navigation";
  try { localStorage.setItem("harvey.sidebar-collapsed", collapsed ? "true" : "false"); } catch { /* storage is optional */ }
}

sidebarToggle.addEventListener("click", () => {
  setSidebarCollapsed(!document.querySelector(".dashboard-shell").classList.contains("sidebar-collapsed"));
});

try { setSidebarCollapsed(localStorage.getItem("harvey.sidebar-collapsed") === "true"); } catch { /* keep the navigation expanded */ }

const voiceUi = {
  start: document.querySelector("#voice-start"),
  stop: document.querySelector("#voice-stop"),
  orb: document.querySelector("#voice-orb"),
  stateLabel: document.querySelector("#voice-state-label"),
  status: document.querySelector("#voice-status-badge"),
  transcript: document.querySelector("#voice-transcript"),
  reply: document.querySelector("#voice-reply"),
  form: document.querySelector("#voice-command-form"),
  input: document.querySelector("#voice-command-input"),
  activity: document.querySelector("#voice-activity"),
  outputAudio: document.querySelector("#voice-output-audio"),
  setup: document.querySelector("#voice-ai-setup"),
  setupForm: document.querySelector("#voice-ai-setup-form"),
  localSetupForm: document.querySelector("#voice-local-setup-form"),
  setupStatus: document.querySelector("#voice-ai-setup-status"),
  setupDescription: document.querySelector("#voice-ai-setup-description"),
};
const voiceState = {
  wantsListening: false,
  isListening: false,
  isProcessing: false,
  peerConnection: undefined,
  dataChannel: undefined,
  microphoneStream: undefined,
  recognition: undefined,
  assistantTranscript: "",
  speechQueue: [],
  speechInProgress: false,
  speechReplyStreaming: false,
  speechPendingText: "",
};

const pageViews = {
  dashboard: document.querySelector("#overview-page"),
  "lead-engine": document.querySelector("#lead-engine-page"),
  "lead-details": document.querySelector("#lead-details-page"),
  voice: document.querySelector("#voice-page"),
  system: document.querySelector("#system-page"),
  accounts: document.querySelector("#accounts-page"),
  prospecting: document.querySelector("#prospecting-page"),
  pipeline: document.querySelector("#pipeline-page"),
  outreach: document.querySelector("#outreach-page"),
  integrations: document.querySelector("#integrations-page"),
  onboarding: document.querySelector("#onboarding-page"),
  company: document.querySelector("#detail-view"),
};

// Focus mode: pages the owner is not working on now are hidden (the list comes from /api/focus; empty = all).
let focusPages = [];

function pageAllowed(page) {
  if (currentUser?.role === "sales") return ["home", "followups", "first-emails", "inbox", "decision-makers", "sheet-leads", "settings"].includes(page);   // sales staff: their own work
  return page === "home" || page === "settings" || !focusPages.length || focusPages.includes(page);      // the Dashboard is always there
}

function applyFocus() {
  for (const button of document.querySelectorAll("[data-page-nav]")) {
    button.hidden = !pageAllowed(button.dataset.pageNav);
  }
}

function setPage(page) {
  let activePage = page === "company" && !selectedCompany ? "pipeline" : page;
  if (!pageAllowed(activePage)) activePage = currentUser?.role === "sales" ? "sheet-leads" : "home";
  if (["integrations", "accounts", "computer", "operator"].includes(activePage) && currentUser?.role !== "admin") {
    activePage = "dashboard";
  }

  for (const [name, view] of Object.entries(pageViews)) {
    view.hidden = name !== activePage;
  }

  for (const button of document.querySelectorAll("[data-page-nav]")) {
    const selected = button.dataset.pageNav === activePage;
    button.classList.toggle("active", selected);
    button.setAttribute("aria-current", selected ? "page" : "false");
    if (button.dataset.pageNav === "company") {
      button.disabled = !selectedCompany;
    }
    if (["integrations", "accounts", "computer", "operator"].includes(button.dataset.pageNav)) {
      button.disabled = currentUser?.role !== "admin";
    }
  }
}

function setMessage(element, message = "", isError = false) {
  element.textContent = message;
  element.hidden = !message;
  element.classList.toggle("error", isError);
}

async function request(path, options = {}) {
  if (openedFromFile) {
    throw new Error(
      `This dashboard was opened as a file. Start Harvey, then open ${localDashboardUrl}`
    );
  }

  const headers = new Headers(options.headers || {});
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  let response;
  try {
    response = await fetch(`${apiBaseUrl}${path}`, { ...options, headers });
  } catch {
    throw new Error(
      `Harvey backend is not running. Start it, then open ${localDashboardUrl}`
    );
  }
  const contentType = response.headers.get("content-type") || "";
  const body = options.responseType === "text"
    ? await response.text()
    : (contentType.includes("application/json") ? await response.json() : null);

  if (!response.ok) {
    if (response.status === 401) signOut();
    throw new Error(
      (typeof body === "object" ? body?.detail : null)
      || "Harvey could not complete that request."
    );
  }
  return body;
}

function escapeHtml(value) {
  const element = document.createElement("span");
  element.textContent = value ?? "";
  return element.innerHTML;
}

function setVoiceStatus(label, tone = "ready") {
  voiceUi.status.textContent = label;
  voiceUi.status.className = `status-badge voice-status-badge ${tone}`;
}

function addVoiceActivity(speaker, message, tone) {
  const emptyState = voiceUi.activity.querySelector(".empty-state");
  if (emptyState) emptyState.remove();

  const entry = document.createElement("article");
  entry.className = `voice-log-entry ${tone}`;
  const label = document.createElement("span");
  label.className = "voice-log-speaker";
  label.textContent = speaker;
  const text = document.createElement("p");
  text.textContent = message;
  entry.append(label, text);
  voiceUi.activity.prepend(entry);
}

function clearVoiceActivity() {
  voiceUi.activity.replaceChildren();
  const emptyState = document.createElement("p");
  emptyState.className = "empty-state";
  emptyState.textContent = "Harvey will show your messages and replies here.";
  voiceUi.activity.append(emptyState);
}

function setVoiceListeningUi(isListening) {
  voiceState.isListening = isListening;
  voiceUi.orb.classList.toggle("listening", isListening);
  voiceUi.start.disabled = isListening;
  voiceUi.stop.disabled = !isListening && !voiceState.wantsListening;
  if (isListening) {
    voiceUi.stateLabel.textContent = "Harvey is listening…";
    setVoiceStatus("Listening", "listening");
  } else if (!voiceState.wantsListening) {
    voiceUi.stateLabel.textContent = voiceAiStatus?.configured
      ? "Press the microphone to start a conversation"
      : "Finish the local AI setup to activate voice";
    setVoiceStatus(voiceAiStatus?.configured ? "AI ready" : "AI setup needed", voiceAiStatus?.configured ? "ready" : "unavailable");
  }
}

function respondFromVoice(message) {
  voiceUi.reply.textContent = message;
  addVoiceActivity("Harvey", message, "assistant");
}

function updateRealtimeReply(message, final = false) {
  if (!message) return;
  voiceUi.reply.textContent = message;
  if (final) addVoiceActivity("Harvey", message, "assistant");
}

function renderVoiceAiStatus(status) {
  voiceAiStatus = status;
  const configured = Boolean(status?.configured);
  const local = status?.local || {};
  const cloud = status?.cloud || {};
  const localReady = Boolean(local.model_ready);
  document.querySelector("#voice-gemini-mic-option").hidden = status?.active_provider !== "gemini";
  const localRuntimeReady = Boolean(local.runtime_ready);
  voiceUi.setup.hidden = currentUser?.role !== "admin";
  document.querySelector("#voice-gemini-status").textContent = status?.gemini?.selected
    ? (status.gemini.configured ? "Gemini selected. The key has been saved; send a message to verify access." : "Gemini selected but its key is unavailable.")
    : "Gemini is not selected.";
  voiceUi.setupStatus.textContent = localReady ? "Free AI ready" : "Local setup needed";
  voiceUi.setupStatus.className = `status-badge ${localReady ? "status-approved" : "status-pending_approval"}`;
  if (localReady) {
    voiceUi.setupDescription.textContent = local.preferred_model_ready
      ? `${local.active_model} is ready on this computer. Harvey defaults to English and can respond in another clear language without an API key.`
      : `${local.active_model} is active as a lightweight fallback while the recommended ${local.model} finishes downloading. No action is needed from you.`;
  } else if (localRuntimeReady) {
    voiceUi.setupDescription.textContent = `The free local AI runtime is ready. Harvey's ${local.model || "selected"} model is downloading or still needs to be added.`;
  } else {
    voiceUi.setupDescription.textContent = "Harvey is preparing its free local AI engine. It runs on this computer, with no account, API key, or usage charges.";
  }
  voiceUi.start.textContent = configured
    ? (status.active_provider === "local" ? "Start free AI conversation" : "Start AI conversation")
    : "Set up free local AI";
  voiceUi.localSetupForm.querySelector("button").textContent = localReady
    ? "Free local AI ready"
    : "Activate free local AI";
  setVoiceListeningUi(false);
}

async function loadVoiceAiStatus() {
  renderVoiceAiStatus(await request("/api/voice/status"));
  try {
    const status = await request("/api/voice/elevenlabs-status");
    document.querySelector("#elevenlabs-status").textContent = status.configured ? "Key saved. Select the option below and test a reply to verify voice access." : "API key needed to use this voice.";
  } catch { document.querySelector("#elevenlabs-status").textContent = "Could not check ElevenLabs setup."; }
}

function normaliseVoiceCommand(value) {
  return String(value || "")
    .toLocaleLowerCase()
    .replace(/[،۔!?.,:;]/g, " ")
    .replace(/ڈیش\s*بورڈ/g, " dashboard ")
    .replace(/پائپ\s*لائن/g, " pipeline ")
    .replace(/آؤٹ\s*ریچ/g, " outreach ")
    .replace(/انٹیگریشنز?/g, " integrations ")
    .replace(/آن\s*بورڈنگ/g, " onboarding ")
    .replace(/کمپنی/g, " company ")
    .replace(/پراسپیکٹ/g, " prospect ")
    .replace(/ڈھونڈو|دھونڈو/g, " dhoondo ")
    .replace(/خلاصہ/g, " summary ")
    .replace(/مدد/g, " help ")
    .replace(/کھولو/g, " kholo ")
    .replace(/بند\s*کرو/g, " band karo ")
    .replace(/\s+/g, " ")
    .trim();
}

function commandValue(command, patterns) {
  for (const pattern of patterns) {
    const matched = command.match(pattern);
    if (matched?.[1]) return matched[1].replace(/\b(please|plz|kar do|kardo)\b$/g, "").trim();
  }
  return "";
}

function showVoicePage(page, reply) {
  setPage(page);
  if (page === "pipeline") companyForm.elements.name.focus();
  respondFromVoice(reply);
}

async function voiceSummary() {
  const summary = lastDashboardSummary || await request("/api/dashboard/summary");
  lastDashboardSummary = summary;
  const { metrics } = summary;
  respondFromVoice(
    `Your pipeline has ${metrics.companies} companies and ${metrics.prospects} prospects. ${metrics.verified_contacts} contacts are verified and ${metrics.pending_approvals} outreach approvals are pending.`
  );
}

async function executeLegacyVoiceCommand(rawCommand) {
  const transcript = String(rawCommand || "").trim();
  if (!transcript || voiceState.isProcessing) return;
  voiceState.isProcessing = true;
  voiceUi.transcript.textContent = `You: ${transcript}`;
  addVoiceActivity("You", transcript, "user");

  try {
    const command = normaliseVoiceCommand(transcript);
    if (/(?:stop listening|listening band|band karo|chup ho jao)/.test(command)) {
      stopVoiceListening();
      respondFromVoice("Listening has stopped. Start it again whenever you are ready.");
      return;
    }

    if (/(?:help|madad|commands|kya kar sakte)/.test(command)) {
      respondFromVoice("You can open the dashboard, pipeline, outreach, or onboarding; search for a company or prospect; ask for a summary; or add a company.");
      return;
    }

    if (/(?:summary|status|khulasa|haal batao)/.test(command)) {
      await voiceSummary();
      return;
    }

    if (/(?:email bhej|send email|mail bhej|meeting schedule|meet schedule|calendar event)/.test(command)) {
      const isMeeting = /meeting|meet|calendar/.test(command);
      setPage(isMeeting ? "integrations" : "outreach");
      respondFromVoice(
        isMeeting
          ? "I am opening the scheduling screen. Your clear confirmation is required before creating a Google Meet or sending an invitation."
          : "I am opening the outreach approval screen. Email is sent only after an approved draft and your deliberate confirmation."
      );
      return;
    }

    const companyToAdd = commandValue(command, [
      /(?:company|kampani)\s+(?:add(?:\s+karo)?|create(?:\s+karo)?|banao|banado)\s+(.+)/,
      /(?:add|create)\s+(?:company|kampani)\s+(.+)/,
    ]);
    if (companyToAdd) {
      if (companyToAdd.length < 2) {
        respondFromVoice("Please say the company name again.");
        return;
      }
      await request("/api/companies", {
        method: "POST",
        body: JSON.stringify({ name: companyToAdd, source: "Voice command centre" }),
      });
      await Promise.all([loadCompanies(), loadOverview()]);
      setPage("pipeline");
      respondFromVoice(`${companyToAdd} has been added to the pipeline.`);
      return;
    }

    const companySearch = commandValue(command, [
      /(?:company|companies|kampani)\s+(?:dhoondo|dhundo|search(?:\s+karo)?)\s+(.+)/,
      /(?:dhoondo|dhundo|search(?:\s+karo)?)\s+(?:company|kampani)\s+(.+)/,
    ]);
    if (companySearch) {
      setPage("pipeline");
      document.querySelector("#company-search").value = companySearch;
      await loadCompanies(companySearch);
      respondFromVoice(`Showing company results for ${companySearch}.`);
      return;
    }

    const prospectSearch = commandValue(command, [
      /(?:prospect|prospects)\s+(?:dhoondo|dhundo|search(?:\s+karo)?)\s+(.+)/,
      /(?:dhoondo|dhundo|search(?:\s+karo)?)\s+(?:prospect|prospects)\s+(.+)/,
    ]);
    if (prospectSearch) {
      setPage("pipeline");
      document.querySelector("#prospect-search").value = prospectSearch;
      await loadProspects(prospectSearch);
      respondFromVoice(`Showing prospect results for ${prospectSearch}.`);
      return;
    }

    if (/(?:voice|mic|microphone)/.test(command)) {
      setPage("voice");
      respondFromVoice("The Voice Command Center is open. You can start speaking.");
      return;
    }
    if (/(?:pipeline|companies|company)/.test(command)) {
      showVoicePage("pipeline", "The pipeline is open.");
      return;
    }
    if (/(?:outreach|email drafts|drafts)/.test(command)) {
      setPage("outreach");
      await loadOutreach();
      respondFromVoice("The outreach approval screen is open.");
      return;
    }
    if (/(?:integration|mailbox|calendar)/.test(command)) {
      if (currentUser?.role !== "admin") {
        respondFromVoice("Integrations are available to administrators only.");
        return;
      }
      setPage("integrations");
      await loadIntegrations();
      respondFromVoice("The integrations screen is open.");
      return;
    }
    if (/(?:onboarding|client|delivery)/.test(command)) {
      showVoicePage("onboarding", "Client onboarding is open.");
      return;
    }
    if (/(?:dashboard|overview|home)/.test(command)) {
      setPage("dashboard");
      await loadOverview();
      respondFromVoice("The dashboard is open.");
      return;
    }

    respondFromVoice("I could not understand that command. Ask for help or say something like 'open the pipeline'.");
  } catch (error) {
    respondFromVoice(`That command could not be completed: ${error.message}`);
  } finally {
    voiceState.isProcessing = false;
  }
}

function isRealtimeConnected() {
  return voiceState.dataChannel?.readyState === "open";
}

function isLocalVoiceActive() {
  return ["local", "gemini"].includes(voiceAiStatus?.active_provider);
}

function localSpeechVoice(message) {
  const voices = window.speechSynthesis?.getVoices?.() || [];
  const prefersEnglish = /^[\x00-\x7F\s\p{P}]+$/u.test(message);
  return voices.find((item) => /natural|online/i.test(item.name))
    || (prefersEnglish && voices.find((item) => /^en/i.test(item.lang) && /aria|jenny|sara|libby/i.test(item.name)))
    || (prefersEnglish && voices.find((item) => /en-(PK|GB|US)/i.test(item.lang)))
    || (prefersEnglish && voices.find((item) => /^en/i.test(item.lang)))
    || voices[0];
}

function resumeLocalListeningWhenReady() {
  if (
    voiceState.wantsListening
    && isLocalVoiceActive()
    && !voiceState.isProcessing
    && !voiceState.speechInProgress
    && !voiceState.speechReplyStreaming
  ) {
    window.setTimeout(startLocalVoiceListening, 250);
  }
}

function stopLocalSpeech() {
  voiceState.elevenGeneration = (voiceState.elevenGeneration || 0) + 1;
  voiceState.elevenController?.abort();
  voiceState.elevenAudio?.pause();
  if (voiceState.elevenUrl) URL.revokeObjectURL(voiceState.elevenUrl);
  voiceState.elevenAudio = undefined;
  voiceState.elevenUrl = undefined;
  if ("speechSynthesis" in window) window.speechSynthesis.cancel();
  voiceState.speechQueue = [];
  voiceState.speechInProgress = false;
  voiceState.speechReplyStreaming = false;
  voiceState.speechPendingText = "";
}

function speakNextLocalChunk() {
  if (!("speechSynthesis" in window)) {
    resumeLocalListeningWhenReady();
    return;
  }
  const message = voiceState.speechQueue.shift();
  if (!message) {
    voiceState.speechInProgress = false;
    resumeLocalListeningWhenReady();
    return;
  }
  voiceState.speechInProgress = true;
  if (document.querySelector("#elevenlabs-enabled")?.checked) {
    playElevenSpeech(message);
    return;
  }
  const utterance = new SpeechSynthesisUtterance(message);
  const voice = localSpeechVoice(message);
  const prefersEnglish = /^[\x00-\x7F\s\p{P}]+$/u.test(message);
  if (voice) utterance.voice = voice;
  utterance.lang = prefersEnglish ? "en-US" : (voice?.lang || navigator.language || "en-US");
  utterance.rate = 1.02;
  utterance.pitch = 1;
  utterance.onend = () => {
    voiceState.speechInProgress = false;
    speakNextLocalChunk();
  };
  utterance.onerror = () => {
    voiceState.speechInProgress = false;
    speakNextLocalChunk();
  };
  window.speechSynthesis.speak(utterance);
}

async function playElevenSpeech(message) {
  const generation = voiceState.elevenGeneration || 0;
  const controller = new AbortController();
  voiceState.elevenController = controller;
  try {
    const headers = new Headers({"Content-Type": "application/json"});
    if (token) headers.set("Authorization", `Bearer ${token}`);
    const response = await fetch(`${apiBaseUrl}/api/voice/elevenlabs-speech`, {method: "POST", headers, body: JSON.stringify({text: message, voice_id: document.querySelector("#elevenlabs-voice").value}), signal: controller.signal});
    if (!response.ok) {
      const result = await response.json().catch(() => ({}));
      throw new Error(result.detail || "ElevenLabs voice failed.");
    }
    const audio = await response.blob();
    if (generation !== voiceState.elevenGeneration) return;
    const url = URL.createObjectURL(audio);
    voiceState.elevenUrl = url;
    const player = new Audio(url);
    voiceState.elevenAudio = player;
    await new Promise((resolve, reject) => {
      player.onended = resolve;
      player.onerror = () => reject(new Error("Could not play ElevenLabs audio."));
      player.play().catch(reject);
    });
    URL.revokeObjectURL(url);
    voiceState.elevenUrl = undefined;
    voiceState.elevenAudio = undefined;
    if (generation === voiceState.elevenGeneration) { voiceState.speechInProgress = false; speakNextLocalChunk(); }
  } catch (error) {
    if (generation !== voiceState.elevenGeneration || error.name === "AbortError") return;
    voiceState.speechQueue = [];
    voiceState.speechInProgress = false;
    voiceState.wantsListening = false;
    setVoiceListeningUi(false);
    voiceUi.stateLabel.textContent = error.message || "ElevenLabs voice failed. Uncheck it to use the computer voice.";
  }
}

function queueLocalSpeechText(text, final = false) {
  if (!("speechSynthesis" in window)) {
    if (final) resumeLocalListeningWhenReady();
    return;
  }
  if (text) voiceState.speechPendingText += text;
  let boundary = -1;
  const sentenceEnd = /[.!?](?:\s|$)/g;
  let match;
  while ((match = sentenceEnd.exec(voiceState.speechPendingText))) boundary = match.index + match[0].length;
  if (boundary > 0) {
    const complete = voiceState.speechPendingText.slice(0, boundary).trim();
    voiceState.speechPendingText = voiceState.speechPendingText.slice(boundary);
    if (complete) voiceState.speechQueue.push(complete);
  }
  if (final && voiceState.speechPendingText.trim()) {
    voiceState.speechQueue.push(voiceState.speechPendingText.trim());
    voiceState.speechPendingText = "";
  }
  if (!voiceState.speechInProgress && voiceState.speechQueue.length) speakNextLocalChunk();
  if (final && !voiceState.speechQueue.length && !voiceState.speechInProgress) {
    resumeLocalListeningWhenReady();
  }
}

function beginLocalSpeechReply() {
  stopLocalSpeech();
  voiceState.speechReplyStreaming = true;
}

function finishLocalSpeechReply() {
  voiceState.speechReplyStreaming = false;
  queueLocalSpeechText("", true);
}

function speakLocalReply(message) {
  beginLocalSpeechReply();
  voiceState.speechReplyStreaming = false;
  queueLocalSpeechText(message, true);
}

async function streamLocalVoiceReply(message, onDelta) {
  if (openedFromFile) {
    throw new Error(`This dashboard was opened as a file. Start Harvey, then open ${localDashboardUrl}`);
  }
  const headers = new Headers({ "Content-Type": "application/json" });
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let response;
  try {
    response = await fetch(`${apiBaseUrl}/api/voice/local-chat-stream`, {
      method: "POST",
      headers,
      body: JSON.stringify({ message }),
    });
  } catch {
    throw new Error(`Harvey backend is not running. Start it, then open ${localDashboardUrl}`);
  }
  if (!response.ok || !response.body) {
    const contentType = response.headers.get("content-type") || "";
    const payload = contentType.includes("application/json") ? await response.json() : null;
    if (response.status === 401) signOut();
    throw new Error(payload?.detail || "Harvey could not start the local AI reply.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let action = null;
  let reply = "";
  const handleLine = (line) => {
    if (!line.trim()) return;
    let event;
    try { event = JSON.parse(line); } catch { return; }
    if (event.type === "error") throw new Error(event.message || "Harvey could not complete the local AI reply.");
    if (event.type === "delta" && typeof event.text === "string") {
      reply += event.text;
      onDelta(event.text, reply);
    }
    if (event.type === "done") action = event.action || null;
  };
  while (true) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
    let newline;
    while ((newline = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, newline);
      buffer = buffer.slice(newline + 1);
      handleLine(line);
    }
    if (done) break;
  }
  handleLine(buffer);
  return { reply, action };
}

async function runLocalVoiceAction(action) {
  if (!action) return;
  if (action.type === "prepare_system_action") {
    const payload = {kind: action.kind};
    if (action.kind === "list_folder") payload.relative_path = action.relative_path || "";
    else if (action.kind === "open_website") payload.url = action.url || "";
    else if (action.kind === "open_app") payload.app_name = action.app_name || "";
    else throw new Error("That system action is not available.");
    const result = await request("/api/os-actions", {method: "POST", body: JSON.stringify(payload)});
    await loadSystemActions();
    setPage("system");
    if (result.status === "completed") return {reply: "The action ran using your saved permission. See the result in System Control."};
    if (result.status === "failed") return {reply: "The action could not be completed. See System Control for details."};
    return {reply: currentUser?.role === "admin"
      ? "I prepared the action. Review it in System Control and approve it when ready."
      : "I prepared the action. An administrator can review it in System Control."};
  }
  if (action.type === "open_workspace") {
    if (action.workspace === "integrations" && currentUser?.role !== "admin") return;
    setPage(action.workspace);
    if (action.workspace === "outreach") await loadOutreach();
    if (action.workspace === "integrations") await loadIntegrations();
    if (action.workspace === "prospecting") await Promise.all([loadProspectingSearches(), loadAutopilot()]);
    if (action.workspace === "pipeline") companyForm.elements.name.focus();
    const names = {
      dashboard: "Overview",
      prospecting: "Prospect Finder",
      pipeline: "Pipeline",
      outreach: "Outreach approvals",
      integrations: "Integrations",
      onboarding: "Client onboarding",
    };
    return { reply: `Opened ${names[action.workspace] || "the requested workspace"}.` };
  }
  if (action.type === "create_mission") {
    if (currentUser?.role !== "admin") {
      return { reply: "Only an administrator can start a new Harvey mission." };
    }
    const mission = await request("/api/missions", {
      method: "POST",
      body: JSON.stringify({
        outcome: action.outcome,
        success_definition: action.success_definition || null,
        priority: action.priority || "normal",
      }),
    });
    renderMissionControl({ context: missionControlState?.context || {}, mission });
    setPage("dashboard");
    return {
      reply: `I created the mission: ${mission.outcome}. You can monitor its workers and receipts in Mission Control.`,
    };
  }
  if (action.type === "configure_and_run_prospecting") {
    if (currentUser?.role !== "admin") {
      return { reply: "Only an administrator can start a new Prospecting Autopilot mission." };
    }
    await request("/api/prospecting/autopilot", {
      method: "PUT",
      body: JSON.stringify(action.mission),
    });
    const result = await request("/api/prospecting/autopilot/run", { method: "POST" });
    await Promise.all([loadProspectingSearches(), loadAutopilot(), loadCompanies(), loadOverview()]);
    setPage("prospecting");
    return {
      reply: `${result.summary || "I completed the first prospecting cycle."} The mission remains active and will check again every 24 hours. No emails have been sent.`,
    };
  }
  if (action.type === "run_prospecting_autopilot") {
    if (currentUser?.role !== "admin") {
      return { reply: "Only an administrator can run Harvey's saved Prospecting Autopilot mission." };
    }
    const result = await request("/api/prospecting/autopilot/run", { method: "POST" });
    await Promise.all([loadProspectingSearches(), loadAutopilot(), loadCompanies(), loadOverview()]);
    setPage("prospecting");
    return { reply: result.summary || "Harvey completed the prospecting cycle." };
  }
  if (action.type === "create_company") {
    await request("/api/companies", {
      method: "POST",
      body: JSON.stringify({
        name: action.name,
        industry: action.industry || null,
        country: action.country || null,
        source: "Harvey local AI",
      }),
    });
    await Promise.all([loadCompanies(), loadOverview()]);
    setPage("pipeline");
    return { reply: `Added ${action.name} to the company pipeline.` };
  }
}

async function executeLocalVoiceCommand(rawCommand) {
  const message = String(rawCommand || "").trim();
  if (!message || voiceState.isProcessing) return;
  voiceState.isProcessing = true;
  voiceUi.transcript.textContent = `You: ${message}`;
  addVoiceActivity("You", message, "user");
  voiceUi.reply.textContent = "Harvey is preparing a reply…";
  voiceUi.stateLabel.textContent = "Harvey is replying…";
  setVoiceStatus("Replying", "listening");
  beginLocalSpeechReply();
  try {
    const response = await streamLocalVoiceReply(message, (delta, reply) => {
      updateRealtimeReply(reply, false);
      queueLocalSpeechText(delta);
    });
    let reply = response.reply.trim() || "I could not generate a response just now. Please try again.";
    const actionResult = await runLocalVoiceAction(response.action);
    if (actionResult?.reply) {
      stopLocalSpeech();
      reply = actionResult.reply;
      speakLocalReply(reply);
    } else {
      finishLocalSpeechReply();
    }
    updateRealtimeReply(reply, true);
    voiceUi.stateLabel.textContent = "Harvey is ready — speak naturally.";
    setVoiceStatus("AI ready", "ready");
  } catch (error) {
    stopLocalSpeech();
    const reply = error.message || "Harvey could not respond using local AI.";
    respondFromVoice(reply);
    voiceUi.stateLabel.textContent = voiceAiStatus?.active_provider === "gemini"
      ? "Gemini could not complete this request. Check the message above, then try again."
      : "Check the local AI setup, then try again.";
    setVoiceStatus("AI unavailable", "unavailable");
  } finally {
    voiceState.isProcessing = false;
    resumeLocalListeningWhenReady();
  }
}

async function startWindowsVoiceListening() {
  if (voiceState.windowsRecognition || voiceState.isProcessing || !voiceState.wantsListening) return;
  const controller = new AbortController();
  voiceState.windowsRecognition = controller;
  setVoiceListeningUi(true);
  setVoiceStatus("Listening", "listening");
  voiceUi.stateLabel.textContent = "Listening with Windows speech recognition. Speak English, then pause.";
  try {
    const headers = new Headers();
    if (token) headers.set("Authorization", `Bearer ${token}`);
    const response = await fetch(`${apiBaseUrl}/api/voice/windows-transcribe`,
      {method: "POST", headers, signal: controller.signal});
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "Windows speech recognition failed.");
    if (voiceState.windowsRecognition === controller) voiceState.windowsRecognition = undefined;
    if (!voiceState.wantsListening) return;
    if (result.text?.trim()) {
      voiceUi.transcript.textContent = `You: ${result.text.trim()}`;
      await executeLocalVoiceCommand(result.text.trim());
    } else {
      voiceUi.stateLabel.textContent = "No speech detected. Speak again.";
      resumeLocalListeningWhenReady();
    }
  } catch (error) {
    if (voiceState.windowsRecognition === controller) voiceState.windowsRecognition = undefined;
    if (error.name === "AbortError") return;
    voiceState.wantsListening = false;
    setVoiceListeningUi(false);
    setVoiceStatus("Microphone issue", "unavailable");
    voiceUi.stateLabel.textContent = error.message || "Windows speech recognition failed.";
  }
}

async function startGeminiVoiceListening() {
  if (voiceState.isProcessing || voiceState.geminiRecording || !voiceState.wantsListening) return;
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder || !window.AudioContext) {
    voiceState.wantsListening = false;
    setVoiceListeningUi(false);
    voiceUi.stateLabel.textContent = "This window cannot record audio. Check microphone access or try Harvey in Chrome.";
    return;
  }
  let stream, context, timer, recorder;
  try {
    voiceUi.stateLabel.textContent = "Connecting to your microphone…";
    stream = await navigator.mediaDevices.getUserMedia({audio: true});
    if (!voiceState.wantsListening) { stream.getTracks().forEach((t) => t.stop()); return; }
    context = new AudioContext();
    if (context.state === "suspended") await context.resume();
    const source = context.createMediaStreamSource(stream);
    const analyser = context.createAnalyser();
    analyser.fftSize = 2048;
    source.connect(analyser);
    const samples = new Uint8Array(analyser.fftSize);
    recorder = new MediaRecorder(stream);
    voiceState.geminiRecording = recorder;
    const chunks = [];
    recorder.ondataavailable = (event) => { if (event.data.size) chunks.push(event.data); };
    const finished = new Promise((resolve, reject) => {
      recorder.onerror = () => reject(new Error("Microphone recording failed."));
      recorder.onstop = () => resolve(new Blob(chunks, {type: recorder.mimeType || "audio/webm"}));
    });
    recorder.start();
    setVoiceListeningUi(true);
    setVoiceStatus("Listening", "listening");
    voiceUi.stateLabel.textContent = "Listening. Speak, then pause; your recording will be sent to Gemini.";
    let lastVoice = 0;
    const started = Date.now();
    timer = window.setInterval(() => {
      if (!voiceState.wantsListening) { window.clearInterval(timer); recorder.stop(); return; }
      analyser.getByteTimeDomainData(samples);
      const level = Math.sqrt(samples.reduce((sum, v) => sum + ((v - 128) / 128) ** 2, 0) / samples.length);
      if (level > 0.018) lastVoice = Date.now();
      if ((lastVoice && Date.now() - lastVoice > 1200) || Date.now() - started > 20000 || (!lastVoice && Date.now() - started > 8000)) { window.clearInterval(timer); recorder.stop(); }
    }, 100);
    const blob = await finished;
    window.clearInterval(timer);
    stream.getTracks().forEach((t) => t.stop());
    await context.close();
    voiceState.geminiRecording = undefined;
    if (!voiceState.wantsListening) return;
    if (!lastVoice) {
      voiceUi.stateLabel.textContent = "No speech detected. Check the microphone and speak again.";
      resumeLocalListeningWhenReady();
      return;
    }
    voiceUi.stateLabel.textContent = "Transcribing with Gemini…";
    const headers = new Headers({"Content-Type": blob.type});
    if (token) headers.set("Authorization", `Bearer ${token}`);
    const response = await fetch(`${apiBaseUrl}/api/voice/gemini-transcribe`, {method: "POST", headers, body: blob});
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "Transcription failed.");
    if (!voiceState.wantsListening) return;
    if (result.text?.trim()) await executeLocalVoiceCommand(result.text.trim());
    else { voiceUi.stateLabel.textContent = "No speech recognised. Try again."; resumeLocalListeningWhenReady(); }
  } catch (error) {
    if (timer) window.clearInterval(timer);
    if (stream) stream.getTracks().forEach((t) => t.stop());
    if (context && context.state !== "closed") context.close().catch(() => {});
    voiceState.geminiRecording = undefined;
    voiceState.wantsListening = false;
    setVoiceListeningUi(false);
    setVoiceStatus("Microphone issue", "unavailable");
    voiceUi.stateLabel.textContent = error.message || "Microphone access failed.";
  }
}

function startLocalVoiceListening() {
  if (voiceAiStatus?.active_provider === "gemini" && document.querySelector("#voice-gemini-mic").checked) return startGeminiVoiceListening();
  return startWindowsVoiceListening();
}

function startBrowserVoiceListening() {
  if (voiceState.recognition || voiceState.isProcessing || !isLocalVoiceActive()) return;
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition) {
    voiceUi.stateLabel.textContent = "This browser cannot transcribe microphone input. Type a message to Harvey instead.";
    setVoiceStatus("Type to chat", "unavailable");
    return;
  }
  const recognition = new SpeechRecognition();
  recognition.continuous = true;
  recognition.interimResults = true;
  recognition.maxAlternatives = 1;
  recognition.lang = "en-US";
  voiceState.wantsListening = true;
  voiceState.recognition = recognition;
  recognition.onstart = () => {
    setVoiceListeningUi(true);
    voiceUi.stateLabel.textContent = "Connecting to the microphone…";
    setVoiceStatus("Connecting microphone", "listening");
  };
  recognition.onaudiostart = () => {
    voiceUi.stateLabel.textContent = "Microphone connected. Speak in English to test.";
    setVoiceStatus("Listening", "listening");
  };
  recognition.onresult = (event) => {
    let finalTranscript = "";
    let interimTranscript = "";
    for (let index = event.resultIndex; index < event.results.length; index += 1) {
      const result = event.results[index];
      const text = result?.[0]?.transcript?.trim();
      if (!text) continue;
      if (result.isFinal) finalTranscript += `${text} `;
      else interimTranscript += `${text} `;
    }
    const transcript = (finalTranscript || interimTranscript).trim();
    if (transcript) voiceUi.transcript.textContent = `You: ${transcript}`;
    if (finalTranscript.trim()) {
      recognition.stop();
      executeLocalVoiceCommand(finalTranscript.trim());
    }
  };
  recognition.onerror = (event) => {
    if (event.error === "aborted" || event.error === "no-speech") return;
    const messages = {
      "not-allowed": "Microphone permission was denied. Allow microphone access for Harvey in Windows or the browser.",
      "service-not-allowed": "Speech recognition is not permitted in this window. Try Harvey in Chrome.",
      "audio-capture": "Harvey could not access an input device. Check the default microphone in Windows.",
      "network": "Speech recognition could not reach its recognition service. Check your connection or try Chrome.",
      "language-not-supported": "Speech recognition does not support the selected language.",
    };
    voiceState.wantsListening = false;
    setVoiceListeningUi(false);
    setVoiceStatus("Microphone issue", "unavailable");
    voiceUi.stateLabel.textContent = messages[event.error] || "Speech recognition stopped. Try again or use typed chat.";
  };
  recognition.onend = () => {
    if (voiceState.recognition === recognition) voiceState.recognition = undefined;
    if (!voiceState.isProcessing && voiceState.wantsListening && isLocalVoiceActive()) {
      window.setTimeout(startLocalVoiceListening, 300);
    }
  };
  try {
    recognition.start();
  } catch {
    voiceState.recognition = undefined;
    voiceState.wantsListening = false;
    setVoiceListeningUi(false);
    setVoiceStatus("Microphone issue", "unavailable");
    voiceUi.stateLabel.textContent = "Speech recognition could not start. Try Harvey in Chrome or check microphone permissions.";
  }
}

function sendRealtimeEvent(event) {
  if (!isRealtimeConnected()) throw new Error("AI conversation is not connected.");
  voiceState.dataChannel.send(JSON.stringify(event));
}

async function runRealtimeTool(name, argumentsObject) {
  if (name === "get_harvey_briefing") {
    return request("/api/dashboard/summary");
  }
  if (name === "search_harvey_companies") {
    const query = String(argumentsObject.query || "").trim();
    if (!query) return { companies: [], message: "A search term is required." };
    const companies = await request(`/api/companies?${new URLSearchParams({ search_term: query, limit: "10" })}`);
    return { companies };
  }
  if (name === "open_harvey_workspace") {
    const workspace = argumentsObject.workspace;
    if (workspace === "integrations" && currentUser?.role !== "admin") {
      return { opened: false, message: "Integrations are administrator-only." };
    }
    if (!pageViews[workspace]) return { opened: false, message: "Unknown workspace." };
    setPage(workspace);
    if (workspace === "outreach") await loadOutreach();
    if (workspace === "integrations") await loadIntegrations();
    if (workspace === "pipeline") companyForm.elements.name.focus();
    return { opened: true, workspace };
  }
  if (name === "create_harvey_company") {
    const nameValue = String(argumentsObject.name || "").trim();
    if (nameValue.length < 2) return { created: false, message: "A company name is required." };
    await request("/api/companies", {
      method: "POST",
      body: JSON.stringify({
        name: nameValue,
        industry: String(argumentsObject.industry || "").trim() || null,
        country: String(argumentsObject.country || "").trim() || null,
        source: "Harvey AI Voice",
      }),
    });
    await Promise.all([loadCompanies(), loadOverview()]);
    setPage("pipeline");
    return { created: true, company_name: nameValue };
  }
  return { completed: false, message: "That Harvey tool is not available." };
}

async function handleRealtimeToolCall(event) {
  if (!event.call_id || voiceState.handledToolCalls?.has(event.call_id)) return;
  voiceState.handledToolCalls ||= new Set();
  voiceState.handledToolCalls.add(event.call_id);
  let output;
  try {
    output = await runRealtimeTool(event.name, JSON.parse(event.arguments || "{}"));
  } catch (error) {
    output = { completed: false, message: error.message || "Harvey could not complete that action." };
  }
  if (!isRealtimeConnected()) return;
  sendRealtimeEvent({
    type: "conversation.item.create",
    item: {
      type: "function_call_output",
      call_id: event.call_id,
      output: JSON.stringify(output),
    },
  });
  sendRealtimeEvent({ type: "response.create" });
}

function handleRealtimeEvent(messageEvent) {
  let event;
  try {
    event = JSON.parse(messageEvent.data);
  } catch {
    return;
  }

  if (event.type === "error") {
    setVoiceStatus("AI unavailable", "unavailable");
    voiceUi.stateLabel.textContent = "Harvey could not continue the AI conversation.";
    return;
  }
  if (event.type === "input_audio_buffer.speech_started") {
    voiceState.assistantTranscript = "";
    setVoiceListeningUi(true);
    return;
  }
  if (event.type === "input_audio_buffer.speech_stopped") {
    voiceUi.stateLabel.textContent = "Harvey is processing what you said…";
    setVoiceStatus("Thinking", "listening");
    return;
  }
  if (event.type === "conversation.item.input_audio_transcription.completed") {
    const transcript = String(event.transcript || "").trim();
    if (transcript) {
      voiceUi.transcript.textContent = `You: ${transcript}`;
      addVoiceActivity("You", transcript, "user");
    }
    return;
  }
  if (event.type === "response.output_audio_transcript.delta" || event.type === "response.output_text.delta") {
    voiceState.assistantTranscript += event.delta || "";
    updateRealtimeReply(voiceState.assistantTranscript);
    return;
  }
  if (event.type === "response.output_audio_transcript.done" || event.type === "response.output_text.done") {
    const reply = String(event.transcript || event.text || voiceState.assistantTranscript).trim();
    if (reply) updateRealtimeReply(reply, true);
    return;
  }
  if (event.type === "response.function_call_arguments.done") {
    handleRealtimeToolCall(event);
    return;
  }
  if (event.type === "response.done") {
    voiceState.assistantTranscript = "";
    if (voiceState.wantsListening) setVoiceListeningUi(true);
  }
}

async function startVoiceListening() {
  if (!voiceAiStatus?.configured) {
    setVoiceStatus("AI setup needed", "unavailable");
    voiceUi.stateLabel.textContent = "Finish the free local AI setup below.";
    voiceUi.setup.scrollIntoView({ behavior: "smooth", block: "center" });
    window.setTimeout(() => voiceUi.localSetupForm.elements.model.focus(), 350);
    return;
  }
  if (isLocalVoiceActive()) {
    voiceState.wantsListening = true;
    startLocalVoiceListening();
    return;
  }
  if (isRealtimeConnected()) return;
  if (!navigator.mediaDevices?.getUserMedia || !window.RTCPeerConnection) {
    setVoiceStatus("Browser unsupported", "unavailable");
    voiceUi.stateLabel.textContent = "This browser does not support an AI voice conversation.";
    return;
  }

  voiceState.wantsListening = true;
  voiceUi.start.disabled = true;
  setVoiceStatus("Connecting", "listening");
    voiceUi.stateLabel.textContent = "Connecting Harvey securely…";
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const peerConnection = new RTCPeerConnection();
    const dataChannel = peerConnection.createDataChannel("oai-events");
    peerConnection.ontrack = (event) => {
      voiceUi.outputAudio.srcObject = event.streams[0];
      voiceUi.outputAudio.play().catch(() => {});
    };
    peerConnection.onconnectionstatechange = () => {
      const connectionState = peerConnection.connectionState;
      if (connectionState === "connected") {
        setVoiceListeningUi(true);
        voiceUi.stateLabel.textContent = "Harvey is live — speak naturally.";
      }
      if (["failed", "disconnected", "closed"].includes(connectionState) && voiceState.wantsListening) {
        stopVoiceListening();
        setVoiceStatus("Disconnected", "unavailable");
      }
    };
    dataChannel.addEventListener("message", handleRealtimeEvent);
    dataChannel.addEventListener("open", () => {
      setVoiceListeningUi(true);
      voiceUi.stateLabel.textContent = "Harvey is live — speak naturally.";
      respondFromVoice("I'm ready. I default to English and will respond in another language when you use it clearly.");
    });
    stream.getTracks().forEach((track) => peerConnection.addTrack(track, stream));
    const offer = await peerConnection.createOffer();
    await peerConnection.setLocalDescription(offer);
    const answerSdp = await request("/api/voice/realtime-session", {
      method: "POST",
      body: offer.sdp,
      headers: { "Content-Type": "application/sdp" },
      responseType: "text",
    });
    await peerConnection.setRemoteDescription({ type: "answer", sdp: answerSdp });
    voiceState.microphoneStream = stream;
    voiceState.peerConnection = peerConnection;
    voiceState.dataChannel = dataChannel;
    voiceState.handledToolCalls = new Set();
  } catch (error) {
    voiceState.wantsListening = false;
    setVoiceListeningUi(false);
    setVoiceStatus("Could not connect", "unavailable");
    voiceUi.stateLabel.textContent = "The AI conversation could not start. Check the setup and microphone permission.";
    respondFromVoice(error.message || "Harvey could not connect to the AI service.");
  }
}

function stopVoiceListening() {
  voiceState.wantsListening = false;
  voiceState.windowsRecognition?.abort();
  voiceState.windowsRecognition = undefined;
  voiceState.recognition?.abort();
  voiceState.recognition = undefined;
  stopLocalSpeech();
  if (voiceState.dataChannel?.readyState === "open") {
    try { voiceState.dataChannel.send(JSON.stringify({ type: "session.close" })); } catch {}
  }
  voiceState.dataChannel?.close();
  voiceState.peerConnection?.close();
  voiceState.microphoneStream?.getTracks().forEach((track) => track.stop());
  voiceUi.outputAudio.pause();
  voiceUi.outputAudio.srcObject = null;
  voiceState.dataChannel = undefined;
  voiceState.peerConnection = undefined;
  voiceState.microphoneStream = undefined;
  setVoiceListeningUi(false);
}

async function executeVoiceCommand(rawCommand) {
  const message = String(rawCommand || "").trim();
  if (!message) return;
  if (isLocalVoiceActive()) {
    await executeLocalVoiceCommand(message);
    return;
  }
  if (!isRealtimeConnected()) {
    respondFromVoice("Start an AI conversation first, then you can ask Harvey anything.");
    return;
  }
  voiceUi.transcript.textContent = `You: ${message}`;
  addVoiceActivity("You", message, "user");
  voiceState.assistantTranscript = "";
  sendRealtimeEvent({
    type: "conversation.item.create",
    item: { type: "message", role: "user", content: [{ type: "input_text", text: message }] },
  });
  sendRealtimeEvent({ type: "response.create" });
  voiceUi.stateLabel.textContent = "Harvey is thinking…";
  setVoiceStatus("Thinking", "listening");
}

function renderCompanies(companies) {
  companyCache = companies;
  renderOnboardingCompanyChoices();
  document.querySelector("#company-count").textContent = companies.length;
  companyList.innerHTML = companies.length
    ? companies.map((company) => `
      <button class="record record-button" type="button" data-company-id="${company.id}">
        <div>
          <p class="record-title">${escapeHtml(company.name)}</p>
          <p class="record-detail">${escapeHtml(company.industry || "Industry not set")} · ${escapeHtml(company.country || "Location not set")}</p>
        </div>
        <span class="record-score">${company.prospect_count}</span>
      </button>`).join("")
    : '<p class="empty-state">No companies match this view yet.</p>';
}

function renderDashboardSummary(summary) {
  lastDashboardSummary = summary;
  const { metrics, pipeline, actions, recent_companies: recentCompanies } = summary;
  document.querySelector("#company-count").textContent = metrics.companies;
  document.querySelector("#prospect-count").textContent = metrics.prospects;
  document.querySelector("#verified-contact-count").textContent = metrics.verified_contacts;
  document.querySelector("#pending-approval-count").textContent = metrics.pending_approvals;

  const actionsList = document.querySelector("#overview-actions");
  actionsList.innerHTML = actions.map((action) => `
    <button type="button" class="action-item ${escapeHtml(action.priority)}" data-overview-page="${escapeHtml(action.page)}">
      <span class="action-marker" aria-hidden="true">→</span>
      <span>
        <span class="action-title">${escapeHtml(action.title)}</span>
        <span class="action-detail">${escapeHtml(action.detail)}</span>
      </span>
    </button>`).join("");

  const highestPipelineCount = Math.max(...pipeline.map((item) => item.count), 1);
  document.querySelector("#overview-pipeline").innerHTML = pipeline.map((item) => `
    <div class="health-item">
      <div class="health-item-header">
        <span>${escapeHtml(item.label)}</span>
        <strong>${item.count}</strong>
      </div>
      <span class="health-track"><span class="health-fill ${escapeHtml(item.tone)}" style="width: ${Math.round((item.count / highestPipelineCount) * 100)}%"></span></span>
    </div>`).join("");

  document.querySelector("#overview-delivery").innerHTML = `
    <div class="delivery-stat">
      <span class="delivery-value">${metrics.active_onboardings}</span>
      <span>Active client engagement${metrics.active_onboardings === 1 ? "" : "s"}</span>
    </div>
    <div class="delivery-stat ${metrics.blocked_tasks ? "blocked" : ""}">
      <span class="delivery-value">${metrics.blocked_tasks}</span>
      <span>Blocked delivery task${metrics.blocked_tasks === 1 ? "" : "s"}</span>
    </div>
    <div class="delivery-stat subtle">
      <span class="delivery-value">${metrics.approved_drafts}</span>
      <span>Approved outreach draft${metrics.approved_drafts === 1 ? "" : "s"}</span>
    </div>`;

  document.querySelector("#overview-companies").innerHTML = recentCompanies.length
    ? recentCompanies.map((company) => `
      <button class="record record-button" type="button" data-overview-company-id="${company.id}">
        <div>
          <p class="record-title">${escapeHtml(company.name)}</p>
          <p class="record-detail">${escapeHtml(company.industry || "Industry not set")} · ${escapeHtml(company.country || "Location not set")}</p>
        </div>
        <span class="record-score">${company.prospect_count}</span>
      </button>`).join("")
    : '<p class="empty-state">Your newest companies will appear here.</p>';
}

function formatMissionStatus(value) {
  return String(value || "unknown").replaceAll("_", " ");
}

function setMissionMessage(message = "", isError = false) {
  setMessage(document.querySelector("#mission-message"), message, isError);
}

function renderMissionControl(control) {
  missionControlState = control;
  const context = control?.context || {};
  const mission = control?.mission;
  const current = document.querySelector("#mission-current");
  const workers = document.querySelector("#mission-workers");
  const receipts = document.querySelector("#mission-receipts");
  const status = document.querySelector("#mission-status");
  const workerSummary = document.querySelector("#mission-worker-summary");
  const contextForm = document.querySelector("#mission-context-form");
  const missionForm = document.querySelector("#mission-form");

  ["business_name", "services", "ideal_customer_profile", "brand_voice", "operating_constraints"].forEach((name) => {
    if (contextForm.elements[name]) contextForm.elements[name].value = context[name] || "";
  });

  const mayManage = currentUser?.role === "admin";
  missionForm.querySelectorAll("input, textarea, select, button").forEach((element) => {
    element.disabled = !mayManage;
  });
  contextForm.querySelectorAll("input, textarea, button").forEach((element) => {
    element.disabled = !mayManage;
  });

  if (!mission) {
    status.textContent = "No mission";
    status.className = "status-badge";
    current.innerHTML = `<p class="empty-state">${mayManage
      ? "Tell Harvey the result you want. It will build the operating plan and show its work here."
      : "An administrator can create the next Harvey mission from this screen."}</p>`;
    workers.innerHTML = '<p class="empty-state">Harvey will create purpose-built workers for the outcome you give it.</p>';
    receipts.innerHTML = '<p class="empty-state">Mission receipts will appear here.</p>';
    workerSummary.textContent = "Workers appear when a mission begins.";
    return;
  }

  status.textContent = formatMissionStatus(mission.status);
  status.className = `status-badge status-${escapeHtml(mission.status)}`;
  const blocker = mission.workers?.find((worker) => worker.status === "blocked")?.blocker;
  current.innerHTML = `
    <p class="mission-outcome">${escapeHtml(mission.outcome)}</p>
    ${mission.success_definition ? `<p class="mission-definition"><strong>Success:</strong> ${escapeHtml(mission.success_definition)}</p>` : ""}
    ${blocker ? `<p class="mission-blocker"><strong>Blocked honestly:</strong> ${escapeHtml(blocker)}</p>` : ""}
    ${mayManage && !["completed", "cancelled"].includes(mission.status)
      ? `<button type="button" class="button quiet mission-run-action" data-mission-run-id="${mission.id}">Run mission again</button>`
      : ""}`;

  const totalWorkers = mission.workers?.length || 0;
  const completedWorkers = mission.workers?.filter((worker) => worker.status === "completed").length || 0;
  workerSummary.textContent = `${completedWorkers}/${totalWorkers} workers completed`;
  workers.innerHTML = totalWorkers
    ? mission.workers.map((worker) => `
      <article class="mission-worker ${escapeHtml(worker.status)}">
        <div class="mission-worker-heading">
          <h4>${escapeHtml(worker.name)}</h4>
          <span class="status-badge status-${escapeHtml(worker.status)}">${escapeHtml(formatMissionStatus(worker.status))}</span>
        </div>
        <p>${escapeHtml(worker.output_summary || worker.purpose)}</p>
        ${worker.blocker ? `<p class="mission-worker-blocker">${escapeHtml(worker.blocker)}</p>` : ""}
      </article>`).join("")
    : '<p class="empty-state">No workers have been assigned yet.</p>';

  receipts.innerHTML = mission.receipts?.length
    ? mission.receipts.map((receipt) => `
      <article class="mission-receipt ${escapeHtml(receipt.event_type)}">
        <span class="mission-receipt-meta">${escapeHtml(formatMissionStatus(receipt.event_type))} · ${escapeHtml(receipt.created_at || "just now")}</span>
        <p>${escapeHtml(receipt.message)}</p>
      </article>`).join("")
    : '<p class="empty-state">Harvey has not recorded any mission receipts yet.</p>';
}

async function loadMissionControl() {
  renderMissionControl(await request("/api/missions/control"));
}

async function loadOverview() {
  const [summary, control] = await Promise.all([
    request("/api/dashboard/summary"),
    request("/api/missions/control"),
  ]);
  renderDashboardSummary(summary);
  renderMissionControl(control);
}

const freelancerPanel = document.querySelector("#freelancer-search-panel");
document.querySelector("#freelancer-connect-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget, message = document.querySelector("#freelancer-message");
  try {
    await request("/api/leads/freelancer/connection", {method:"PUT", body:JSON.stringify({access_token:form.elements.access_token.value})});
    message.textContent = "Freelancer search access verified. Search for projects below.";
  } catch (error) { message.textContent = error.message; }
  finally { form.elements.access_token.value = ""; }
});
document.querySelector("#freelancer-search-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget, message = document.querySelector("#freelancer-message"), results = document.querySelector("#freelancer-results");
  message.textContent = "Searching Freelancer…";
  try {
    const data = await request("/api/leads/freelancer/search-and-save", {method:"POST", body:JSON.stringify({query:form.elements.query.value})});
    message.textContent = `${data.saved} new opportunities saved; ${data.duplicates} already saved; ${data.reference_only} reference-only and ${data.needs_review} unclear listings skipped. Verify each business before outreach.`;
    results.textContent = "";
    await loadLeadEngine();
  } catch (error) { results.textContent = ""; message.textContent = error.message; }
});
function showLeadEngineMessage(message = "", isError = false) {
  setMessage(document.querySelector("#lead-engine-message"), message, isError);
}

function renderLeadSources(sources) {
  freelancerPanel.hidden = currentUser?.role !== "admin";
  const container = document.querySelector("#lead-source-list");
  container.innerHTML = sources.map((source) => `
    <article class="lead-source ${escapeHtml(source.status)}">
      <div class="lead-source-heading">
        <h4>${escapeHtml(source.display_name)}</h4>
        <span class="status-badge status-${escapeHtml(source.status)}">${escapeHtml(formatMissionStatus(source.connection_stage || source.status))}</span>
      </div>
      <p>${escapeHtml(source.access_note)}</p>
      ${source.setup && currentUser?.role === "admin" ? `
        <div class="lead-source-actions">
          <button type="button" class="button quiet" data-open-source-setup="${escapeHtml(source.source_key)}">Set up official access</button>
        </div>` : ""}
    </article>`).join("");
}

function renderLeadSourceSetup(source) {
  selectedLeadSource = source;
  const panel = document.querySelector("#lead-source-setup-panel");
  panel.hidden = !source;
  if (!source) return;
  const setup = source.setup || {};
  document.querySelector("#lead-source-setup-title").textContent = `Connect ${source.display_name}`;
  document.querySelector("#lead-source-setup-note").textContent = `${setup.capability || source.access_note} ${setup.limitation || ""}`;
  document.querySelector("#lead-source-setup-links").innerHTML = `
    <a class="text-action" href="${escapeHtml(setup.docs_url || "#")}" target="_blank" rel="noopener noreferrer">Read official requirements</a>
    <a class="text-action" href="${escapeHtml(setup.portal_url || "#")}" target="_blank" rel="noopener noreferrer">Open provider setup</a>`;
  const form = document.querySelector("#lead-source-setup-form");
  form.elements.client_id.value = "";
  form.elements.client_id.placeholder = source.configuration?.client_id_configured
    ? "Enter again only to replace the saved client ID"
    : "Paste the client ID created in the provider portal";
  form.elements.redirect_uri.value = source.configuration?.redirect_uri || "";
  form.elements.client_secret.value = "";
}

function renderLeadSignals(signals) {
  leadSignals = signals;
  const container = document.querySelector("#lead-signal-list");
  const warm = signals.filter((signal) => signal.lane === "warm").length;
  const cold = signals.filter((signal) => signal.lane === "cold").length;
  document.querySelector("#lead-queue-summary").textContent = signals.length
    ? `${warm} warm · ${cold} cold ${signals.length === 1 ? "opportunity" : "opportunities"}`
    : "No opportunities captured yet.";
  container.innerHTML = signals.length
    ? signals.map((signal) => `
      <article class="lead-signal ${escapeHtml(signal.lane)}">
        <div class="lead-signal-heading">
          <div>
            <p class="eyebrow">${escapeHtml(signal.lane)} · ${escapeHtml(signal.source_name || signal.source_key)}</p>
            <h4>${escapeHtml(signal.title)}</h4>
          </div>
          <span class="lead-score" title="Evidence-led opportunity score">${Number(signal.intent_score || 0)}</span>
        </div>
        <p>${escapeHtml(signal.business_name || "Business identity still needs research.")}</p>
        <div class="lead-signal-meta">
          <span>${escapeHtml(formatMissionStatus(signal.status))}</span>
          ${signal.budget_text ? `<span>Budget: ${escapeHtml(signal.budget_text)}</span>` : ""}
          ${signal.detected_services?.length ? `<span>${escapeHtml(signal.detected_services.join(", "))}</span>` : ""}
        </div>
        <div class="lead-signal-actions">
          <button type="button" class="button quiet" data-open-lead-id="${signal.id}">Open evidence</button>
          ${signal.target_website && currentUser?.role === "admin"
            ? `<button type="button" class="button primary" data-audit-lead-id="${signal.id}">Audit website</button>`
            : ""}
        </div>
      </article>`).join("")
    : '<p class="empty-state">Add a public request or a company website to begin Harvey’s evidence queue.</p>';
}

function renderLeadDetail(signal) {
  selectedLeadSignal = signal;
  const panel = document.querySelector("#lead-detail-panel");
  const content = document.querySelector("#lead-detail-content");
  panel.hidden = !signal;
  if (!signal) return;
  document.querySelector("#lead-detail-title").textContent = signal.title;
  const source = signal.source_url
    ? `<a class="text-action" href="${escapeHtml(signal.source_url)}" target="_blank" rel="noopener noreferrer">View original public signal</a>`
    : "";
  const website = signal.target_website
    ? `<a class="text-action" href="${escapeHtml(signal.target_website)}" target="_blank" rel="noopener noreferrer">Open audited website</a>`
    : "";
  const triage = signal.evidence?.length
    ? `<ul class="lead-findings">${signal.evidence.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul>`
    : "";
  const research = signal.research?.length
    ? signal.research.map((item) => {
      const audit = item.research_type === "website_audit" ? item.evidence : null;
      return `<article class="lead-research-card">
        <h4>${escapeHtml(formatMissionStatus(item.research_type))}</h4>
        <p>${escapeHtml(item.finding)}</p>
        ${audit?.issues?.length ? `<ul class="lead-findings">${audit.issues.map((issue) => `<li>${escapeHtml(issue)}</li>`).join("")}</ul>` : ""}
      </article>`;
    }).join("")
    : '<p class="empty-state">No research receipts have been recorded yet.</p>';
  const contacts = signal.contacts?.length
    ? signal.contacts.map((contact) => `<article class="lead-contact-card">
        <h4>${escapeHtml(contact.full_name || contact.email || contact.phone || "Public contact")}</h4>
        <p>${escapeHtml(contact.job_title || "Business role to verify")} · ${escapeHtml(formatMissionStatus(contact.verification_status))}</p>
      </article>`).join("")
    : '<p class="empty-state">No contact is ready yet. Add only a public business contact for verification.</p>';
  content.innerHTML = `
    <article class="lead-research-card">
      <h4>Signal briefing</h4>
      <p>${escapeHtml(signal.brief || "No public brief was captured.")}</p>
      ${triage}
      <div class="lead-signal-actions">${source}${website}</div>
    </article>
    <section><p class="eyebrow">RESEARCH RECEIPTS</p>${research}</section>
    <section><p class="eyebrow">CONTACT VERIFICATION QUEUE</p>${contacts}</section>`;
}

async function openLeadSignal(signalId) {
  renderLeadDetail(await request(`/api/leads/${signalId}`));
}

async function openLeadSourceSetup(sourceKey) {
  renderLeadSourceSetup(await request(`/api/leads/sources/${sourceKey}/setup`));
}

function renderFoundLeads() {
  const mode = document.querySelector("#lead-details-filter").value;
  const entries = leadSignals.filter((lead) => {
    const status = lead.identity_screening?.status || "needs_review";
    return mode === "all" || (mode === "qualified" ? status === "qualified" : status === mode);
  });
  document.querySelector("#lead-details-summary").textContent = `${entries.length} saved ${entries.length === 1 ? "lead" : "leads"} shown`;
  document.querySelector("#lead-details-list").innerHTML = entries.length ? entries.map((lead) => {
    const identity = lead.identity_screening || {};
    const contact = lead.contacts?.find((item) => item.full_name || item.linkedin_url);
    const emails = (lead.contacts || []).filter((item) => item.email).map((item) => item.email).join(", ");
    const website = lead.target_website || identity.company_website;
    const link = (url, label) => /^https?:\/\//i.test(url || "") ? `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${label}</a>` : "Not available";
    return `<article class="lead-signal"><div class="lead-signal-heading"><div><p class="eyebrow">${escapeHtml(lead.source_name || lead.source_key)} · ${escapeHtml(formatMissionStatus(identity.status || "needs_review"))}</p><h4>${escapeHtml(lead.title)}</h4></div><span class="status-badge">${escapeHtml(formatMissionStatus(lead.status))}</span></div>
      <p><strong>Identity:</strong> ${escapeHtml(lead.business_name || identity.company_name || "Not identified")} · ${escapeHtml(identity.reason || "Identity not yet reviewed.")}</p>
      <p><strong>Company website:</strong> ${link(website, escapeHtml(website || ""))} &nbsp; <strong>Budget:</strong> ${escapeHtml(lead.budget_text || "Not provided")} &nbsp; <strong>Lead date:</strong> ${escapeHtml(String(lead.created_at || "").slice(0,10))}</p>
      <p><strong>Decision maker:</strong> ${escapeHtml(contact?.full_name || "Not identified")} · <strong>Business contact email:</strong> ${escapeHtml(emails || "Not verified")} · <strong>LinkedIn:</strong> ${link(contact?.linkedin_url, "Open profile")}</p>
      <p><strong>Company LinkedIn, Facebook, Instagram:</strong> Not verified</p>
      <details><summary>Listing and evidence</summary><p>${escapeHtml(lead.brief || "No listing details available.")}</p>${(lead.research || []).map(item => `<p>${escapeHtml(item.finding)}</p>`).join("")}</details>
      <div class="lead-signal-actions">${link(lead.source_url, "Open original listing")}<button type="button" class="button quiet" data-review-lead="${Number(lead.id)}">Open research workspace</button></div></article>`;
  }).join("") : '<p class="empty-state">No saved leads match this filter.</p>';
}
async function loadFoundLeads() { leadSignals = await request("/api/leads"); renderFoundLeads(); }
document.querySelector("#lead-details-filter").addEventListener("change", renderFoundLeads);
document.querySelector("#lead-details-list").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-review-lead]");
  if (!button) return;
  try { setPage("lead-engine"); await loadLeadEngine(); await openLeadSignal(Number(button.dataset.reviewLead)); }
  catch (error) { showLeadEngineMessage(error.message, true); }
});

async function loadLeadEngine() {
  const [sources, signals] = await Promise.all([
    request("/api/leads/sources"),
    request("/api/leads"),
  ]);
  renderLeadSources(sources);
  renderLeadSignals(signals);
  if (selectedLeadSignal) {
    const stillVisible = signals.find((signal) => signal.id === selectedLeadSignal.id);
    if (stillVisible) await openLeadSignal(stillVisible.id);
    else renderLeadDetail(null);
  }
}

function renderOnboardingCompanyChoices() {
  const select = document.querySelector("#onboarding-company");
  const previousValue = select.value;
  select.innerHTML = [
    '<option value="">Select a company</option>',
    ...companyCache.map((company) => (
      `<option value="${company.id}">${escapeHtml(company.name)}</option>`
    )),
  ].join("");
  select.value = previousValue;
}

function showOnboardingMessage(message = "", isError = false) {
  setMessage(document.querySelector("#onboarding-message"), message, isError);
}

function renderOnboardings(onboardings) {
  const list = document.querySelector("#onboarding-list");
  list.innerHTML = onboardings.length
    ? onboardings.map((onboarding) => `
      <button class="record record-button" type="button" data-onboarding-id="${onboarding.id}">
        <div>
          <p class="record-title">${escapeHtml(onboarding.project_name)}</p>
          <p class="record-detail">${escapeHtml(onboarding.company_name)} · ${escapeHtml(onboarding.status.replaceAll("_", " "))}</p>
        </div>
        <span class="record-score">${onboarding.completed_task_count}/${onboarding.task_count}</span>
      </button>`).join("")
    : '<p class="empty-state">No client onboarding projects yet. Start one when a company becomes a client.</p>';
}

function renderOnboardingTasks(tasks) {
  const list = document.querySelector("#onboarding-task-list");
  const statuses = ["todo", "in_progress", "blocked", "completed"];
  list.innerHTML = tasks.length
    ? tasks.map((task) => `
      <article class="record">
        <div>
          <p class="record-title">${escapeHtml(task.title)}</p>
          <p class="record-detail">${escapeHtml(task.description || "No description")} · ${escapeHtml(task.due_date || "No due date")}</p>
        </div>
        <select class="task-status" data-task-id="${task.id}" aria-label="Status for ${escapeHtml(task.title)}">
          ${statuses.map((status) => `<option value="${status}" ${task.status === status ? "selected" : ""}>${status.replaceAll("_", " ")}</option>`).join("")}
        </select>
      </article>`).join("")
    : '<p class="empty-state">No delivery tasks yet. Add the first accountable next action.</p>';
}

async function loadOnboardings() {
  renderOnboardings(await request("/api/onboardings"));
}

async function openOnboardingDetail(onboardingId) {
  try {
    const detail = await request(`/api/onboardings/${onboardingId}`);
    selectedOnboarding = detail.onboarding;
    document.querySelector("#onboarding-detail-title").textContent = detail.onboarding.project_name;
    document.querySelector("#onboarding-detail-meta").textContent = [
      detail.onboarding.company_name,
      detail.onboarding.status.replaceAll("_", " "),
      `${detail.onboarding.completed_task_count}/${detail.onboarding.task_count} tasks complete`,
    ].join(" · ");
    renderOnboardingTasks(detail.tasks);
    document.querySelector("#onboarding-detail").hidden = false;
    setMessage(document.querySelector("#onboarding-detail-message"));
    document.querySelector("#onboarding-detail").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (error) {
    showOnboardingMessage(error.message, true);
  }
}

function renderProspects(prospects) {
  prospectCache = prospects;
  renderOutreachProspectChoices();
  document.querySelector("#prospect-count").textContent = prospects.length;
  prospectList.innerHTML = prospects.length
    ? prospects.map((prospect) => `
      <article class="record">
        <div>
          <p class="record-title">${escapeHtml(prospect.full_name || "Unnamed prospect")}</p>
          <p class="record-detail">${escapeHtml(prospect.company_name)} · ${escapeHtml(prospect.job_title || prospect.email || "Contact details pending")}</p>
        </div>
        <span class="record-score">${prospect.lead_score}</span>
      </article>`).join("")
    : '<p class="empty-state">No prospects match this view yet.</p>';
}

function renderOutreachProspectChoices() {
  const select = document.querySelector("#outreach-prospect");
  const previousValue = select.value;
  select.innerHTML = [
    '<option value="">Select a prospect</option>',
    ...prospectCache.map((prospect) => (
      `<option value="${prospect.id}">${escapeHtml(prospect.full_name || "Unnamed prospect")} — ${escapeHtml(prospect.company_name || "Company")}</option>`
    )),
  ].join("");
  select.value = previousValue;
}

function showOutreachMessage(message = "", isError = false) {
  setMessage(document.querySelector("#outreach-message"), message, isError);
}

function showIntegrationsMessage(message = "", isError = false) {
  setMessage(document.querySelector("#integrations-message"), message, isError);
}

function integrationLabel(status) {
  return {
    connected: "Connected",
    assistant_connected: "Assistant linked",
    oauth_required: "Setup needed",
    error: "Needs attention",
    not_configured: "Not connected",
  }[status] || "Not connected";
}

function setIntegrationStatusBadge(element, status) {
  element.textContent = integrationLabel(status);
  element.className = `status-badge integration-status ${status || "not_configured"}`;
}

function renderIntegrations(statuses) {
  integrationStatus = statuses;
  const mail = statuses.cpanel_mail;
  const calendar = statuses.google_calendar;
  const mailForm = document.querySelector("#cpanel-mail-form");
  const calendarForm = document.querySelector("#google-calendar-form");

  setIntegrationStatusBadge(document.querySelector("#cpanel-mail-status"), mail.status);
  setIntegrationStatusBadge(document.querySelector("#google-calendar-status"), calendar.status);
  if (mail.account_email) mailForm.elements.account_email.value = mail.account_email;
  if (calendar.account_email) calendarForm.elements.account_email.value = calendar.account_email;

  document.querySelector("#cpanel-mail-description").textContent = mail.status === "connected"
    ? `Mailbox connected as ${mail.account_email}. Approved outreach can now be delivered one message at a time.`
    : mail.status === "error"
      ? mail.last_error || "The mailbox connection needs attention."
      : "Connect your business inbox for reply tracking and approved delivery.";
  document.querySelector("#google-calendar-description").textContent = calendar.status === "assistant_connected"
    ? `Google Calendar is linked as ${calendar.account_email} for Harvey-assisted meeting planning.`
    : "Use availability before proposing or creating Google Meet calls.";
}

async function loadIntegrations() {
  renderIntegrations(await request("/api/integrations"));
}

function formatStatus(value) {
  return (value || "").replaceAll("_", " ");
}

function renderOutreachDrafts(drafts) {
  const list = document.querySelector("#outreach-list");
  const isAdmin = currentUser?.role === "admin";
  list.innerHTML = drafts.length
    ? drafts.map((draft) => {
      const submitAction = ["draft", "rejected"].includes(draft.status)
        ? `<button type="button" class="button quiet action-button" data-submit-outreach-id="${draft.id}">Submit for approval</button>`
        : "";
      const reviewAction = isAdmin && draft.status === "pending_approval"
        ? `<div class="outreach-review-actions">
            <input id="outreach-review-note-${draft.id}" maxlength="5000" placeholder="Review note (required to reject)">
            <button type="button" class="button quiet action-button" data-review-outreach-id="${draft.id}" data-review-decision="approved">Approve</button>
            <button type="button" class="button danger-button action-button" data-review-outreach-id="${draft.id}" data-review-decision="rejected">Reject</button>
          </div>`
        : "";
      const deliveryAction = isAdmin && draft.status === "approved"
        ? integrationStatus?.cpanel_mail?.status === "connected"
          ? `<button type="button" class="button primary action-button" data-deliver-outreach-id="${draft.id}">Send approved email</button>`
          : `<button type="button" class="button quiet action-button" data-open-integrations>Connect cPanel mail to deliver</button>`
        : "";
      const reviewDetail = draft.review_note
        ? `<p class="record-detail">Review note: ${escapeHtml(draft.review_note)}</p>`
        : "";
      return `
        <article class="outreach-record">
          <div class="outreach-record-heading">
            <div>
              <p class="record-title">${escapeHtml(draft.subject)}</p>
              <p class="record-detail">${escapeHtml(draft.prospect_name || "Unnamed prospect")} · ${escapeHtml(draft.company_name)} · ${escapeHtml(draft.prospect_email || "email missing")}</p>
            </div>
            <span class="status-badge status-${escapeHtml(draft.status)}">${escapeHtml(formatStatus(draft.status))}</span>
          </div>
          <p class="outreach-preview">${escapeHtml(draft.body)}</p>
          <p class="record-detail">Contact: ${escapeHtml(draft.contact_verification)} · Created by ${escapeHtml(draft.created_by_email)} · ${draft.event_count} recorded event${draft.event_count === 1 ? "" : "s"}</p>
          ${reviewDetail}
          <div class="outreach-actions">
            ${submitAction}
            ${reviewAction}
            ${deliveryAction}
            <button type="button" class="button quiet action-button" data-outreach-history-id="${draft.id}">View history</button>
          </div>
        </article>`;
    }).join("")
    : '<p class="empty-state">No outreach drafts yet. Harvey will only prepare drafts here; it will not send email.</p>';
}

function renderOutreachHistory(detail) {
  document.querySelector("#outreach-history-title").textContent = detail.draft.subject;
  document.querySelector("#outreach-history-events").innerHTML = detail.events.map((event) => `
    <article class="record">
      <div>
        <p class="record-title">${escapeHtml(formatStatus(event.action))}</p>
        <p class="record-detail">${escapeHtml(event.actor_email)} · ${escapeHtml(event.created_at)}</p>
        ${event.note ? `<p class="record-detail">${escapeHtml(event.note)}</p>` : ""}
      </div>
    </article>`).join("") || '<p class="empty-state">No approval events are recorded.</p>';
  document.querySelector("#outreach-history").hidden = false;
}

async function loadOutreach() {
  renderOutreachDrafts(await request("/api/outreach/drafts"));
}

function formPayload(form, checkboxNames = []) {
  const fields = Object.fromEntries(new FormData(form).entries());
  for (const name of checkboxNames) fields[name] = form.elements[name].checked;
  return Object.fromEntries(
    Object.entries(fields).filter(([, value]) => value !== "" && value !== null)
  );
}

function showDetailMessage(message = "", isError = false) {
  setMessage(document.querySelector("#detail-message"), message, isError);
}

function renderDetailProspects(prospects) {
  const list = document.querySelector("#detail-prospect-list");
  list.innerHTML = prospects.length
    ? prospects.map((prospect) => `
      <button class="record record-button" type="button" data-prospect-id="${prospect.id}">
        <div>
          <p class="record-title">${escapeHtml(prospect.full_name || "Unnamed prospect")}</p>
          <p class="record-detail">${escapeHtml(prospect.job_title || prospect.email || "Contact details pending")}</p>
        </div>
        <span class="record-score">${prospect.lead_score}</span>
      </button>`).join("")
    : '<p class="empty-state">No prospects yet. Add a contact when one is identified.</p>';
}

function renderResearch(research) {
  const list = document.querySelector("#research-list");
  list.innerHTML = research.length
    ? research.map((record) => `
      <article class="record">
        <div>
          <p class="record-title">${escapeHtml(record.finding)}</p>
          <p class="record-detail">${escapeHtml(record.research_type)} · ${escapeHtml(record.verification_status)} · ${escapeHtml(record.confidence_level)} confidence</p>
        </div>
      </article>`).join("")
    : '<p class="empty-state">No research evidence has been saved yet.</p>';
}

function renderOpportunities(opportunities) {
  const list = document.querySelector("#opportunity-list");
  list.innerHTML = opportunities.length
    ? opportunities.map((opportunity) => `
      <article class="record">
        <div>
          <p class="record-title">${escapeHtml(opportunity.finding)}</p>
          <p class="opportunity-tags">${opportunity.services.map(escapeHtml).join(" · ")}</p>
          <p class="record-detail">${escapeHtml(opportunity.priority)} priority · ${escapeHtml(opportunity.verification_status)}</p>
        </div>
      </article>`).join("")
    : '<p class="empty-state">Add evidence to identify relevant Nova Tek services.</p>';
}

async function openCompanyDetail(companyId) {
  try {
    const [company, prospects, research, opportunities] = await Promise.all([
      request(`/api/companies/${companyId}`),
      request(`/api/companies/${companyId}/prospects`),
      request(`/api/companies/${companyId}/research`),
      request(`/api/companies/${companyId}/opportunities`),
    ]);
    selectedCompany = company;
    selectedCompanyProspects = prospects;
    document.querySelector("#detail-company-name").textContent = company.name;
    document.querySelector("#detail-company-meta").textContent = [
      company.industry || "Industry not set",
      company.country || company.city || "Location not set",
      company.company_size || "Size not set",
    ].join(" · ");
    const website = document.querySelector("#detail-company-website");
    website.hidden = !company.website;
    if (company.website) website.href = company.website;
    renderDetailProspects(prospects);
    renderResearch(research);
    renderOpportunities(opportunities);
    setPage("company");
    document.querySelector("#prospect-review").hidden = true;
    showDetailMessage();
    document.querySelector("#detail-view").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (error) {
    setMessage(dashboardMessage, error.message, true);
  }
}

function openProspectReview(prospectId) {
  selectedProspect = selectedCompanyProspects.find((prospect) => prospect.id === prospectId);
  if (!selectedProspect) return;
  document.querySelector("#review-prospect-name").textContent = selectedProspect.full_name || "Unnamed prospect";
  document.querySelector("#review-prospect-meta").textContent = [
    selectedProspect.job_title,
    selectedProspect.email,
    `Current score: ${selectedProspect.lead_score}`,
  ].filter(Boolean).join(" · ");
  document.querySelector("#contact-verification-form").elements.contact_verification.value = selectedProspect.contact_verification || "unverified";
  document.querySelector("#prospect-review").hidden = false;
  setMessage(document.querySelector("#review-message"));
  document.querySelector("#prospect-review").scrollIntoView({ behavior: "smooth", block: "start" });
}

async function loadCompanies(searchTerm = "") {
  const query = new URLSearchParams({ limit: "50" });
  if (searchTerm) query.set("search_term", searchTerm);
  renderCompanies(await request(`/api/companies?${query}`));
}

async function loadProspects(searchTerm = "") {
  const query = new URLSearchParams();
  if (searchTerm) query.set("search_term", searchTerm);
  renderProspects(await request(`/api/prospects?${query}`));
}

function showProspectingMessage(message = "", isError = false) {
  setMessage(document.querySelector("#prospecting-message"), message, isError);
}

function prospectingSearchLabel(search) {
  return [
    search.search_query,
    search.industry,
    search.city || search.country,
  ].filter(Boolean).join(" · ");
}

function renderProspectingSearches(searches) {
  prospectingSearches = searches;
  const list = document.querySelector("#prospecting-search-list");
  list.innerHTML = searches.length
    ? searches.map((search) => `
      <button class="record record-button prospecting-search-record ${search.id === selectedProspectingSearch?.id ? "selected" : ""}" type="button" data-prospecting-search-id="${search.id}">
        <div>
          <p class="record-title">${escapeHtml(prospectingSearchLabel(search))}</p>
          <p class="record-detail">${escapeHtml(search.industry || "Company discovery")} · ${escapeHtml(search.created_at)}</p>
        </div>
        <span class="record-score" title="Candidates waiting for review">${Number(search.new_candidate_count || 0)}</span>
      </button>`).join("")
    : '<p class="empty-state">Your company discovery runs will appear here.</p>';
}

function renderProspectingCandidates(candidates, search) {
  const list = document.querySelector("#prospecting-candidate-list");
  const meta = document.querySelector("#prospecting-candidates-meta");
  if (search) {
    meta.textContent = `${candidates.length} public company candidate${candidates.length === 1 ? "" : "s"} for ${prospectingSearchLabel(search)}.`;
  } else {
    meta.textContent = "Run a target brief to see public company candidates.";
  }
  list.innerHTML = candidates.length
    ? candidates.map((candidate) => {
      const sourceLink = candidate.source_url
        ? `<a class="text-action candidate-source-link" href="${escapeHtml(candidate.source_url)}" target="_blank" rel="noopener noreferrer">View source</a>`
        : "";
      const actions = candidate.status === "new"
        ? `<button type="button" class="button primary action-button" data-import-prospecting-candidate-id="${candidate.id}">Add to pipeline</button>
           <button type="button" class="button quiet action-button" data-dismiss-prospecting-candidate-id="${candidate.id}">Dismiss</button>`
        : candidate.status === "imported"
          ? `<button type="button" class="button quiet action-button" data-open-prospecting-company-id="${candidate.imported_company_id}">Open in pipeline</button>`
          : '<span class="candidate-status">Dismissed</span>';
      const automation = candidate.automation_decision
        ? `<p class="candidate-assessment"><strong>Harvey’s assessment:</strong> ${escapeHtml(candidate.automation_decision.replaceAll("_", " "))} · ${candidate.automation_score}/100<br>${escapeHtml(candidate.automation_reasoning || "")}</p>`
        : "";
      return `
        <article class="prospecting-candidate ${escapeHtml(candidate.status)}">
          <div class="prospecting-candidate-content">
            <div>
              <p class="record-title">${escapeHtml(candidate.name)}</p>
              <p class="record-detail">${escapeHtml(candidate.website || "Website not available")} · ${escapeHtml(candidate.industry || "Industry to verify")}</p>
            </div>
            <span class="status-badge status-${escapeHtml(candidate.status)}">${escapeHtml(candidate.status)}</span>
          </div>
          ${candidate.summary ? `<p class="candidate-summary">${escapeHtml(candidate.summary)}</p>` : ""}
          ${automation}
          <div class="candidate-actions">${sourceLink}${actions}</div>
        </article>`;
    }).join("")
    : '<p class="empty-state">No company candidates were returned for this target brief. Refine the search and try again.</p>';
}

async function openProspectingSearch(searchId) {
  const search = prospectingSearches.find((entry) => entry.id === searchId)
    || await request("/api/prospecting/searches").then((searches) => searches.find((entry) => entry.id === searchId));
  if (!search) return;
  selectedProspectingSearch = search;
  renderProspectingSearches(prospectingSearches);
  renderProspectingCandidates(
    await request(`/api/prospecting/searches/${searchId}/candidates`),
    search,
  );
}

async function loadProspectingSearches() {
  const searches = await request("/api/prospecting/searches");
  prospectingSearches = searches;
  if (!searches.length) {
    selectedProspectingSearch = undefined;
    renderProspectingSearches(searches);
    renderProspectingCandidates([], undefined);
    return;
  }
  const activeSearch = searches.find((entry) => entry.id === selectedProspectingSearch?.id) || searches[0];
  selectedProspectingSearch = activeSearch;
  renderProspectingSearches(searches);
  renderProspectingCandidates(
    await request(`/api/prospecting/searches/${activeSearch.id}/candidates`),
    activeSearch,
  );
}

function autopilotStatusLabel(settings) {
  if (!settings.mission_ready) return "Mission needed";
  return settings.enabled ? "Autopilot active" : "Paused";
}

function renderAutopilot(state) {
  autopilotState = state;
  const settings = state.settings;
  const panel = document.querySelector("#autopilot-panel");
  const form = document.querySelector("#autopilot-form");
  const runNowButton = document.querySelector("#autopilot-run-now");
  const isAdmin = currentUser?.role === "admin";
  panel.hidden = false;
  form.hidden = !isAdmin;
  runNowButton.hidden = !isAdmin;
  const status = document.querySelector("#autopilot-status");
  status.textContent = autopilotStatusLabel(settings);
  status.className = `status-badge ${settings.enabled ? "status-approved" : "status-pending_approval"}`;
  document.querySelector("#autopilot-description").textContent = settings.enabled
    ? `Harvey is monitoring this mission every ${settings.run_interval_hours} hour${settings.run_interval_hours === 1 ? "" : "s"} while the local server is running.`
    : settings.mission_ready
      ? "Mission saved. Turn on Autopilot when Harvey should run this prospecting cycle by itself."
      : "Set one company mission, then turn on Autopilot so Harvey can continuously find and screen prospects.";

  form.elements.search_query.value = settings.search_query || "";
  form.elements.industry.value = settings.industry || "";
  form.elements.country.value = settings.country || "";
  form.elements.city.value = settings.city || "";
  form.elements.company_size.value = settings.company_size || "";
  form.elements.service_focus.value = settings.service_focus || "";
  form.elements.run_interval_hours.value = String(settings.run_interval_hours);
  form.elements.max_results.value = String(settings.max_results);
  form.elements.auto_import_min_score.value = settings.auto_import_min_score;
  form.elements.enabled.checked = settings.enabled;
  form.elements.auto_import_enabled.checked = settings.auto_import_enabled;

  const runs = document.querySelector("#autopilot-runs");
  runs.innerHTML = state.runs.length
    ? state.runs.slice(0, 4).map((run) => `
      <article class="autopilot-run ${escapeHtml(run.status)}">
        <div>
          <p class="record-title">${escapeHtml(run.status.replaceAll("_", " "))}</p>
          <p class="record-detail">${escapeHtml(run.completed_at || run.started_at)} · ${run.result_count} found · ${run.shortlisted_count} shortlisted · ${run.imported_count} added</p>
        </div>
        <p class="record-detail">${escapeHtml(run.summary || run.safe_error_message || "Harvey is preparing this cycle.")}</p>
      </article>`).join("")
    : '<p class="empty-state">No automated prospecting cycle has run yet.</p>';
}

async function loadAutopilot() {
  renderAutopilot(await request("/api/prospecting/autopilot"));
}

async function loadDashboard() {
  setMessage(dashboardMessage);
  try {
    const user = await request("/auth/me");
    currentUser = user;
    try {
      focusPages = (await request("/api/focus")).visible_pages || [];
    } catch {
      focusPages = [];
    }
    applyFocus();
    document.querySelector("#user-email").textContent = user.email;
    document.querySelector("#user-role").textContent = user.role;
    document.body.classList.toggle("harvey-sales", user.role === "sales");
    document.querySelectorAll("[data-admin-only]").forEach((el) => { el.hidden = user.role !== "admin"; });
    if (user.role === "sales") {                                                     // sales staff: Dashboard, Follow-ups, Leads
      document.querySelector('.sidebar [data-page-nav="home"]')?.click();
      return;
    }
    setPage("dashboard");
    document.querySelector('.sidebar [data-page-nav="home"]')?.click();               // Harvey opens on the Dashboard
    const requests = [
      loadCompanies(),
      loadProspects(),
      loadOnboardings(),
      loadOutreach(),
      loadOverview(),
      loadVoiceAiStatus(),
    ];
    if (user.role === "admin") requests.push(loadIntegrations());
    await Promise.all(requests);
  } catch (error) {
    setMessage(dashboardMessage, error.message, true);
  }
}

function showDashboard() {
  loginView.hidden = true;
  dashboardView.hidden = false;
  setPage("dashboard");
  loadDashboard();
}

function signOut() {
  stopVoiceListening();
  if ("speechSynthesis" in window) window.speechSynthesis.cancel();
  token = null;
  sessionStorage.removeItem(sessionKey);
  window.pywebview?.api?.clear_session?.().catch(() => {});
  dashboardView.hidden = true;
  loginView.hidden = false;
  loginForm.reset();
}

loginForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  setMessage(loginError);
  const form = new FormData(loginForm);

  try {
    const session = await request("/auth/login", {
      method: "POST",
      body: JSON.stringify({
        email: form.get("email"),
        password: form.get("password"),
        remember: Boolean(window.pywebview?.api),
      }),
    });
    token = session.access_token;
    sessionStorage.setItem(sessionKey, token);
    const signedInToken = token;
    loginForm.reset();
    showDashboard();
    // The bridge may exist before its methods are injected. Never block login
    // on the optional desktop vault, and retry when pywebview finishes loading.
    rememberDesktopSession(signedInToken);
  } catch (error) {
    setMessage(loginError, error.message, true);
  }
});

document.querySelector("#create-account-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const message = document.querySelector("#account-message");
  if (form.elements.password.value !== form.elements.confirmation.value) {
    setMessage(message, "Passwords do not match.", true);
    return;
  }
  try {
    await request("/auth/users", {method: "POST", body: JSON.stringify({
      email: form.elements.email.value, password: form.elements.password.value,
    })});
    form.reset();
    setMessage(message, "Operator account created. The new user can sign in.");
  } catch (error) {
    form.elements.password.value = "";
    form.elements.confirmation.value = "";
    setMessage(message, error.message, true);
  }
});

document.querySelector("#logout-button").addEventListener("click", async () => {
  try {
    await request("/auth/logout", { method: "POST" });
  } catch {
    // A local logout still clears a stale browser session.
  }
  signOut();
});

companyForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  setMessage(dashboardMessage);
  const payload = formPayload(companyForm);

  try {
    await request("/api/companies", { method: "POST", body: JSON.stringify(payload) });
    companyForm.reset();
    setMessage(dashboardMessage, "Company added to Harvey.");
    await loadCompanies();
  } catch (error) {
    setMessage(dashboardMessage, error.message, true);
  }
});

document.querySelector("#company-search").addEventListener("input", (event) => {
  clearTimeout(companySearchTimer);
  companySearchTimer = setTimeout(() => {
    loadCompanies(event.target.value).catch((error) => setMessage(dashboardMessage, error.message, true));
  }, 250);
});

document.querySelector("#prospect-search").addEventListener("input", (event) => {
  clearTimeout(prospectSearchTimer);
  prospectSearchTimer = setTimeout(() => {
    loadProspects(event.target.value).catch((error) => setMessage(dashboardMessage, error.message, true));
  }, 250);
});

document.querySelector("#prospecting-search-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const payload = formPayload(form);
  payload.max_results = Number(payload.max_results);
  const submitButton = form.querySelector("button[type='submit']");
  submitButton.disabled = true;
  showProspectingMessage();
  try {
    const discovery = await request("/api/prospecting/searches", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    form.reset();
    selectedProspectingSearch = discovery.search;
    prospectingSearches = [
      discovery.search,
      ...prospectingSearches.filter((search) => search.id !== discovery.search.id),
    ];
    renderProspectingSearches(prospectingSearches);
    renderProspectingCandidates(discovery.candidates, discovery.search);
    showProspectingMessage(
      `${discovery.candidates.length} company candidate${discovery.candidates.length === 1 ? "" : "s"} found. Review each one before adding it to the pipeline.`
    );
  } catch (error) {
    showProspectingMessage(error.message, true);
  } finally {
    submitButton.disabled = false;
  }
});

document.querySelector("#prospecting-search-list").addEventListener("click", (event) => {
  const search = event.target.closest("[data-prospecting-search-id]");
  if (search) {
    openProspectingSearch(Number(search.dataset.prospectingSearchId))
      .catch((error) => showProspectingMessage(error.message, true));
  }
});

document.querySelector("#prospecting-candidate-list").addEventListener("click", async (event) => {
  const importButton = event.target.closest("[data-import-prospecting-candidate-id]");
  const dismissButton = event.target.closest("[data-dismiss-prospecting-candidate-id]");
  const companyButton = event.target.closest("[data-open-prospecting-company-id]");
  try {
    if (importButton) {
      const result = await request(
        `/api/prospecting/candidates/${importButton.dataset.importProspectingCandidateId}/import`,
        { method: "POST" },
      );
      await Promise.all([loadCompanies(), loadOverview(), openProspectingSearch(selectedProspectingSearch.id)]);
      showProspectingMessage(
        result.already_in_pipeline
          ? `${result.company.name} was already in the pipeline and has been linked to this discovery result.`
          : `${result.company.name} was added to the pipeline with its public-web evidence.`
      );
    } else if (dismissButton) {
      await request(
        `/api/prospecting/candidates/${dismissButton.dataset.dismissProspectingCandidateId}/dismiss`,
        { method: "POST" },
      );
      await openProspectingSearch(selectedProspectingSearch.id);
      showProspectingMessage("Candidate dismissed. The discovery record remains available for accountability.");
    } else if (companyButton) {
      await openCompanyDetail(Number(companyButton.dataset.openProspectingCompanyId));
    }
  } catch (error) {
    showProspectingMessage(error.message, true);
  }
});

document.querySelector("#autopilot-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const payload = formPayload(form, ["enabled", "auto_import_enabled"]);
  payload.run_interval_hours = Number(payload.run_interval_hours);
  payload.max_results = Number(payload.max_results);
  payload.auto_import_min_score = Number(payload.auto_import_min_score);
  try {
    renderAutopilot(await request("/api/prospecting/autopilot", {
      method: "PUT",
      body: JSON.stringify(payload),
    }));
    showProspectingMessage(
      payload.enabled
        ? "Autopilot is active. Harvey will keep discovering and screening companies while the local server is running."
        : "Autopilot mission saved and paused. You can run a cycle whenever you are ready."
    );
  } catch (error) {
    showProspectingMessage(error.message, true);
  }
});

document.querySelector("#autopilot-run-now").addEventListener("click", async () => {
  const button = document.querySelector("#autopilot-run-now");
  button.disabled = true;
  showProspectingMessage("Harvey is running a company discovery cycle. This can take a moment.");
  try {
    const result = await request("/api/prospecting/autopilot/run", { method: "POST" });
    renderAutopilot(result);
    await Promise.all([loadProspectingSearches(), loadCompanies(), loadOverview()]);
    showProspectingMessage(result.summary || "Harvey completed the prospecting cycle.");
  } catch (error) {
    showProspectingMessage(error.message, true);
    loadAutopilot().catch(() => {});
  } finally {
    button.disabled = false;
  }
});

document.querySelectorAll("[data-page-nav]").forEach((button) => {
  button.addEventListener("click", () => {
    setPage(button.dataset.pageNav);
    if (button.dataset.pageNav === "outreach") {
      loadOutreach().catch((error) => showOutreachMessage(error.message, true));
    }
    if (button.dataset.pageNav === "integrations" && currentUser?.role === "admin") {
      loadIntegrations().catch((error) => showIntegrationsMessage(error.message, true));
    }
    if (button.dataset.pageNav === "voice") {
      loadVoiceAiStatus().catch((error) => {
        setVoiceStatus("AI unavailable", "unavailable");
        voiceUi.stateLabel.textContent = error.message;
      });
    }
    if (button.dataset.pageNav === "prospecting") {
      Promise.all([loadProspectingSearches(), loadAutopilot()])
        .catch((error) => showProspectingMessage(error.message, true));
    }
    if (button.dataset.pageNav === "lead-details") {
      loadFoundLeads().catch((error) => { document.querySelector("#lead-details-summary").textContent = error.message; });
    }
    if (button.dataset.pageNav === "lead-engine") {
      loadLeadEngine().catch((error) => showLeadEngineMessage(error.message, true));
    }
    if (button.dataset.pageNav === "system") {
      loadSystemActions().catch((error) => setMessage(document.querySelector("#system-message"), error.message, true));
    }
  });
});

const systemPermissionLabels = {
  list_folder: ["List folders in Documents", "Lists names only, within Documents; protected folders and files are excluded."],
  open_website: ["Open public websites", "Opens a public URL in your default browser; does not control the page."],
  open_app: ["Open Notepad and Calculator", "Launches only these two Windows apps."]
};
async function loadSystemPermissions() {
  const panel = document.querySelector("#system-permissions-panel");
  panel.hidden = currentUser?.role !== "admin";
  if (panel.hidden) return;
  const permissions = await request("/api/os-actions/permissions");
  document.querySelector("#system-permission-list").innerHTML = Object.entries(systemPermissionLabels).map(([kind, info]) => `<article class="lead-research-card"><h4>${escapeHtml(info[0])}</h4><p>${escapeHtml(info[1])}</p><p>Status: ${permissions[kind] ? "Allowed until revoked" : "Approval needed for each action"}</p><button class="button quiet" type="button" data-permission="${kind}" data-enabled="${permissions[kind] ? "false" : "true"}">${permissions[kind] ? "Revoke permission" : "Allow without asking again"}</button></article>`).join("");
}
document.querySelector("#system-permission-list").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-permission]");
  if (!button) return;
  button.disabled = true;
  try {
    await request(`/api/os-actions/permissions/${button.dataset.permission}`, {method:"PUT", body:JSON.stringify({enabled:button.dataset.enabled === "true"})});
    await loadSystemPermissions();
    setMessage(document.querySelector("#system-message"), "Permission updated.");
  } catch (error) { button.disabled = false; setMessage(document.querySelector("#system-message"), error.message, true); }
});
function systemActionMessage(action) {
  if (action.status === "completed") return "Action completed using your saved permission. See the result below.";
  if (action.status === "failed") return "Action failed. See the result below.";
  return "Action prepared. Review it below and approve it to continue.";
}

async function loadSystemActions() {
  const actions = await request("/api/os-actions");
  await loadSystemPermissions();
  const container = document.querySelector("#system-action-list");
  container.innerHTML = actions.length ? actions.map((action) => {
    const isWebsite = action.kind === "open_website";
    const isApp = action.kind === "open_app";
    const folder = isWebsite ? action.arguments?.url : isApp ? action.arguments?.app_name : (action.arguments?.relative_path || "Documents");
    const entries = action.result?.entries;
    const result = entries
      ? (entries.length ? '<ul>' + entries.map((entry) => '<li>' + escapeHtml(entry.name) + ' · ' + escapeHtml(entry.type) + '</li>').join("") + '</ul>' : "<p>No visible files or folders found.</p>")
      : action.result?.error ? '<p>' + escapeHtml(action.result.error) + '</p>'
      : action.result?.message ? '<p>' + escapeHtml(action.result.message) + '</p>' : "";
    const controls = action.status === "pending" && currentUser?.role === "admin"
      ? '<div class="lead-signal-actions"><button class="button primary" type="button" data-system-decision="approve" data-id="' + Number(action.id) + '">Approve and run</button><button class="button quiet" type="button" data-system-decision="deny" data-id="' + Number(action.id) + '">Deny</button></div>'
      : "";
    return '<article class="lead-research-card"><h4>' + (isWebsite ? 'Open website: ' : isApp ? 'Open app: ' : 'List folder: ') + escapeHtml(folder) + '</h4><p>Status: ' + escapeHtml(action.status) + ' · Requested ' + escapeHtml(action.created_at) + ' · Expires ' + escapeHtml(action.expires_at) + ' UTC</p>' + controls + result + (action.result?.truncated ? '<p>Showing the first 100 entries.</p>' : '') + '</article>';
  }).join("") : '<p class="empty-state">No system actions requested yet.</p>';
}

document.querySelector("#system-folder-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const message = document.querySelector("#system-message");
  try {
    const action = await request("/api/os-actions", {method: "POST", body: JSON.stringify({relative_path: event.currentTarget.elements.relative_path.value})});
    setMessage(message, systemActionMessage(action), action.status === "failed");
    await loadSystemActions();
  } catch (error) { setMessage(message, error.message, true); }
});

document.querySelector("#system-website-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const action = await request("/api/os-actions", {method: "POST", body: JSON.stringify({kind: "open_website", url: event.currentTarget.elements.url.value})});
    setMessage(document.querySelector("#system-message"), systemActionMessage(action), action.status === "failed");
    await loadSystemActions();
  } catch (error) { setMessage(document.querySelector("#system-message"), error.message, true); }
});

document.querySelector("#system-app-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const action = await request("/api/os-actions", {method: "POST", body: JSON.stringify({kind: "open_app", app_name: event.currentTarget.elements.app_name.value})});
    setMessage(document.querySelector("#system-message"), systemActionMessage(action), action.status === "failed");
    await loadSystemActions();
  } catch (error) { setMessage(document.querySelector("#system-message"), error.message, true); }
});

document.querySelector("#system-refresh").addEventListener("click", () => loadSystemActions().catch(
  (error) => setMessage(document.querySelector("#system-message"), error.message, true)));
document.querySelector("#system-action-list").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-system-decision]");
  if (!button) return;
  button.disabled = true;
  try {
    await request("/api/os-actions/" + Number(button.dataset.id) + "/" + button.dataset.systemDecision, {method: "POST"});
    setMessage(document.querySelector("#system-message"), "System action updated.");
    await loadSystemActions();
  } catch (error) {
    setMessage(document.querySelector("#system-message"), error.message, true);
    button.disabled = false;
  }
});

voiceUi.start.addEventListener("click", startVoiceListening);
voiceUi.stop.addEventListener("click", () => {
  stopVoiceListening();
  respondFromVoice("Listening has stopped. Start it again whenever you're ready.");
});
voiceUi.form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const command = voiceUi.input.value.trim();
  voiceUi.input.value = "";
  await executeVoiceCommand(command);
});
voiceUi.localSetupForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  try {
    const status = await request("/api/voice/local-configuration", {
      method: "PUT",
      body: JSON.stringify({ model: form.elements.model.value }),
    });
    renderVoiceAiStatus(status);
    respondFromVoice(
      status.local?.model_ready
        ? "Free local AI is ready. You can now speak naturally with Harvey."
        : "Free local AI has been selected. Harvey will be ready once the model download completes."
    );
  } catch (error) {
    voiceUi.setupDescription.textContent = error.message;
  }
});
document.querySelector("#voice-gemini-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const statusText = document.querySelector("#voice-gemini-status");
  try {
    const status = await request("/api/voice/gemini-configuration", { method: "PUT", body: JSON.stringify({api_key: form.elements.api_key.value}) });
    form.elements.api_key.value = "";
    renderVoiceAiStatus(status);
  } catch (error) {
    form.elements.api_key.value = "";
    statusText.textContent = error.message || "Gemini setup failed.";
  }
});
document.querySelector("#elevenlabs-setup-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const status = document.querySelector("#elevenlabs-status");
  try {
    await request("/api/voice/elevenlabs-configuration", {method: "PUT", body: JSON.stringify({api_key: form.elements.api_key.value})});
    status.textContent = "Key saved. Select the voice and test a reply to verify access.";
  } catch (error) { status.textContent = error.message || "Could not save the key."; }
  finally { form.elements.api_key.value = ""; }
});
voiceUi.setupForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  try {
    const status = await request("/api/voice/configuration", {
      method: "PUT",
      body: JSON.stringify(formPayload(form)),
    });
    form.elements.api_key.value = "";
    renderVoiceAiStatus(status);
    respondFromVoice("AI voice has been activated securely. Start an AI conversation when you are ready.");
  } catch (error) {
    form.elements.api_key.value = "";
    voiceUi.setupDescription.textContent = error.message;
  }
});
document.querySelectorAll("[data-voice-example]").forEach((button) => {
  button.addEventListener("click", async () => {
    await executeVoiceCommand(button.dataset.voiceExample);
  });
});
document.querySelector("#voice-clear-history").addEventListener("click", clearVoiceActivity);

function openOverviewPage(page) {
  setPage(page);
  if (page === "pipeline") {
    companyForm.elements.name.focus();
  }
  if (page === "prospecting") {
    Promise.all([loadProspectingSearches(), loadAutopilot()])
      .catch((error) => showProspectingMessage(error.message, true));
  }
}

document.querySelectorAll("[data-overview-page]").forEach((button) => {
  button.addEventListener("click", () => openOverviewPage(button.dataset.overviewPage));
});

document.querySelector("#mission-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const submit = form.querySelector("button[type='submit']");
  const payload = {
    outcome: form.elements.outcome.value.trim(),
    success_definition: form.elements.success_definition.value.trim() || null,
    priority: form.elements.priority.value,
  };
  if (!payload.outcome) return;
  submit.disabled = true;
  setMissionMessage("Harvey is building and running the mission…");
  try {
    const mission = await request("/api/missions", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    form.reset();
    renderMissionControl({ context: missionControlState?.context || {}, mission });
    setMissionMessage("Mission processed. Check the results and any remaining blocker below.");
  } catch (error) {
    setMissionMessage(error.message, true);
  } finally {
    submit.disabled = false;
  }
});

document.querySelector("#mission-context-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const submit = form.querySelector("button[type='submit']");
  submit.disabled = true;
  try {
    const context = await request("/api/missions/context", {
      method: "PUT",
      body: JSON.stringify({
        business_name: form.elements.business_name.value,
        services: form.elements.services.value,
        ideal_customer_profile: form.elements.ideal_customer_profile.value,
        brand_voice: form.elements.brand_voice.value,
        operating_constraints: form.elements.operating_constraints.value,
      }),
    });
    renderMissionControl({ context, mission: missionControlState?.mission || null });
    setMissionMessage("Business context saved. New missions will carry this briefing with them.");
  } catch (error) {
    setMissionMessage(error.message, true);
  } finally {
    submit.disabled = false;
  }
});

document.querySelector("#mission-current").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-mission-run-id]");
  if (!button) return;
  button.disabled = true;
  setMissionMessage("Harvey is running the mission…");
  try {
    const mission = await request(`/api/missions/${button.dataset.missionRunId}/run`, {
      method: "POST",
    });
    renderMissionControl({ context: missionControlState?.context || {}, mission });
    setMissionMessage("Mission run finished. Check the results and any remaining blocker below.");
  } catch (error) {
    setMissionMessage(error.message, true);
  } finally {
    button.disabled = false;
  }
});

document.querySelector("#lead-source-list").addEventListener("click", async (event) => {
  const setup = event.target.closest("[data-open-source-setup]");
  if (!setup) return;
  try {
    await openLeadSourceSetup(setup.dataset.openSourceSetup);
  } catch (error) {
    showLeadEngineMessage(error.message, true);
  }
});

document.querySelector("#lead-source-setup-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selectedLeadSource) return;
  const form = event.currentTarget;
  const button = form.querySelector("button[type='submit']");
  button.disabled = true;
  showLeadEngineMessage("Harvey is saving the provider setup securely on this computer…");
  try {
    const source = await request(`/api/leads/sources/${selectedLeadSource.source_key}/setup`, {
      method: "PUT",
      body: JSON.stringify({
        client_id: form.elements.client_id.value,
        client_secret: form.elements.client_secret.value,
        redirect_uri: form.elements.redirect_uri.value || null,
      }),
    });
    form.elements.client_secret.value = "";
    renderLeadSourceSetup(source);
    await loadLeadEngine();
    showLeadEngineMessage("Provider setup saved locally. Finish the provider's official authorization before Harvey starts monitoring this source.");
  } catch (error) {
    form.elements.client_secret.value = "";
    showLeadEngineMessage(error.message, true);
  } finally {
    button.disabled = false;
  }
});

document.querySelector("#close-lead-source-setup").addEventListener("click", () => {
  selectedLeadSource = undefined;
  renderLeadSourceSetup(null);
});

async function useChromeCapture(lane) {
  try {
    const { capture } = await request("/api/browser-capture");
    if (!capture) throw new Error("No Chrome page has been shared yet.");
    const form = document.querySelector(lane === "cold" ? "#cold-lead-form" : "#warm-lead-form");
    form.elements.title.value = capture.title || new URL(capture.url).hostname;
    form.elements[lane === "cold" ? "target_website" : "source_url"].value = capture.url;
    form.elements.brief.value = capture.selection;
    form.scrollIntoView({behavior: "smooth", block: "start"});
    showLeadEngineMessage("Chrome page loaded. Review the details, then save when ready.");
  } catch (error) {
    showLeadEngineMessage(error.message, true);
  }
}

document.querySelector("#chrome-to-cold").addEventListener("click", () => useChromeCapture("cold"));
document.querySelector("#chrome-to-warm").addEventListener("click", () => useChromeCapture("warm"));
document.querySelector("#chrome-clear").addEventListener("click", async () => {
  try {
    await request("/api/browser-capture", {method: "DELETE"});
    showLeadEngineMessage("Shared Chrome page cleared.");
  } catch (error) {
    showLeadEngineMessage(error.message, true);
  }
});

document.querySelector("#warm-lead-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector("button[type='submit']");
  button.disabled = true;
  showLeadEngineMessage("Harvey is structuring the public buying signal…");
  try {
    const signal = await request("/api/leads", {
      method: "POST",
      body: JSON.stringify({
        lane: "warm",
        source_key: "manual_intent",
        title: form.elements.title.value,
        source_url: form.elements.source_url.value || null,
        business_name: form.elements.business_name.value || null,
        budget_text: form.elements.budget_text.value || null,
        brief: form.elements.brief.value,
      }),
    });
    form.reset();
    await loadLeadEngine();
    renderLeadDetail(signal);
    showLeadEngineMessage("Warm signal added. Harvey has kept the initial evidence and service match visible.");
  } catch (error) {
    showLeadEngineMessage(error.message, true);
  } finally {
    button.disabled = false;
  }
});

document.querySelector("#cold-lead-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector("button[type='submit']");
  button.disabled = true;
  showLeadEngineMessage("Harvey is queuing the public website for evidence-led review…");
  try {
    const signal = await request("/api/leads", {
      method: "POST",
      body: JSON.stringify({
        lane: "cold",
        source_key: "public_website",
        title: form.elements.title.value,
        target_website: form.elements.target_website.value,
        business_name: form.elements.business_name.value || null,
        brief: form.elements.brief.value,
      }),
    });
    form.reset();
    await loadLeadEngine();
    renderLeadDetail(signal);
    showLeadEngineMessage("Cold opportunity queued. Run the website audit to capture visible digital gaps.");
  } catch (error) {
    showLeadEngineMessage(error.message, true);
  } finally {
    button.disabled = false;
  }
});

document.querySelector("#lead-signal-list").addEventListener("click", async (event) => {
  const audit = event.target.closest("[data-audit-lead-id]");
  const open = event.target.closest("[data-open-lead-id]");
  if (!audit && !open) return;
  try {
    if (audit) {
      audit.disabled = true;
      showLeadEngineMessage("Harvey is auditing the public website. It will record only observable evidence…");
      const signal = await request(`/api/leads/${audit.dataset.auditLeadId}/website-audit`, {
        method: "POST",
      });
      await loadLeadEngine();
      renderLeadDetail(signal);
      showLeadEngineMessage("Website audit complete. The evidence and observed gaps are now in this opportunity.");
      return;
    }
    await openLeadSignal(Number(open.dataset.openLeadId));
  } catch (error) {
    showLeadEngineMessage(error.message, true);
  } finally {
    if (audit) audit.disabled = false;
  }
});

document.querySelector("#lead-contact-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selectedLeadSignal) return;
  const form = event.currentTarget;
  const button = form.querySelector("button[type='submit']");
  button.disabled = true;
  try {
    const contact = await request(`/api/leads/${selectedLeadSignal.id}/contacts`, {
      method: "POST",
      body: JSON.stringify({
        full_name: form.elements.full_name.value || null,
        job_title: form.elements.job_title.value || null,
        email: form.elements.email.value || null,
        phone: form.elements.phone.value || null,
        source_url: form.elements.source_url.value || null,
        visibility: "public_business",
      }),
    });
    form.reset();
    await openLeadSignal(selectedLeadSignal.id);
    showLeadEngineMessage(`${contact.full_name || contact.email || "Public business contact"} is queued for verification.`);
  } catch (error) {
    showLeadEngineMessage(error.message, true);
  } finally {
    button.disabled = false;
  }
});

document.querySelector("#close-lead-detail").addEventListener("click", () => {
  selectedLeadSignal = undefined;
  renderLeadDetail(null);
});

document.querySelector("#overview-actions").addEventListener("click", (event) => {
  const action = event.target.closest("[data-overview-page]");
  if (action) openOverviewPage(action.dataset.overviewPage);
});

document.querySelector("#overview-companies").addEventListener("click", (event) => {
  const company = event.target.closest("[data-overview-company-id]");
  if (company) openCompanyDetail(Number(company.dataset.overviewCompanyId));
});

document.querySelector("#outreach-draft-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const payload = formPayload(event.currentTarget);
  payload.prospect_id = Number(payload.prospect_id);
  try {
    await request("/api/outreach/drafts", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    event.currentTarget.reset();
    renderOutreachProspectChoices();
    await loadOutreach();
    showOutreachMessage("Draft saved. Submit it only after verifying the recipient contact.");
  } catch (error) {
    showOutreachMessage(error.message, true);
  }
});

document.querySelector("#outreach-list").addEventListener("click", async (event) => {
  const submitButton = event.target.closest("[data-submit-outreach-id]");
  const reviewButton = event.target.closest("[data-review-outreach-id]");
  const historyButton = event.target.closest("[data-outreach-history-id]");
  const deliveryButton = event.target.closest("[data-deliver-outreach-id]");
  const integrationsButton = event.target.closest("[data-open-integrations]");
  try {
    if (submitButton) {
      await request(`/api/outreach/drafts/${submitButton.dataset.submitOutreachId}/submit`, {
        method: "POST",
      });
      await loadOutreach();
      showOutreachMessage("Draft submitted for administrator approval. It has not been sent.");
    } else if (reviewButton) {
      const draftId = reviewButton.dataset.reviewOutreachId;
      const note = document.querySelector(`#outreach-review-note-${draftId}`).value.trim();
      await request(`/api/outreach/drafts/${draftId}/review`, {
        method: "POST",
        body: JSON.stringify({ decision: reviewButton.dataset.reviewDecision, note: note || null }),
      });
      await loadOutreach();
      showOutreachMessage(`Draft ${reviewButton.dataset.reviewDecision}. It remains an internal record and was not sent.`);
    } else if (historyButton) {
      renderOutreachHistory(await request(`/api/outreach/drafts/${historyButton.dataset.outreachHistoryId}`));
    } else if (integrationsButton) {
      setPage("integrations");
    } else if (deliveryButton) {
      const confirmed = window.confirm(
        "Send this approved email now through the connected business mailbox?"
      );
      if (!confirmed) return;
      await request(`/api/outreach/drafts/${deliveryButton.dataset.deliverOutreachId}/deliver`, {
        method: "POST",
      });
      await loadOutreach();
      showOutreachMessage("Approved email delivered and recorded in Harvey.");
    }
  } catch (error) {
    showOutreachMessage(error.message, true);
  }
});

document.querySelector("#close-outreach-history").addEventListener("click", () => {
  document.querySelector("#outreach-history").hidden = true;
});

document.querySelector("#cpanel-mail-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const payload = formPayload(form);
  payload.imap_port = Number(payload.imap_port);
  payload.smtp_port = Number(payload.smtp_port);
  try {
    await request("/api/integrations/cpanel-mail", {
      method: "PUT",
      body: JSON.stringify(payload),
    });
    form.elements.password.value = "";
    await Promise.all([loadIntegrations(), loadOutreach()]);
    showIntegrationsMessage("Business mailbox verified and connected. Credentials remain in Windows Credential Manager.");
  } catch (error) {
    form.elements.password.value = "";
    showIntegrationsMessage(error.message, true);
  }
});

document.querySelector("#google-calendar-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await request("/api/integrations/google-calendar/assistant", {
      method: "PUT",
      body: JSON.stringify(formPayload(event.currentTarget)),
    });
    await loadIntegrations();
    showIntegrationsMessage("Google Calendar is linked for Harvey-assisted availability and Meet planning.");
  } catch (error) {
    showIntegrationsMessage(error.message, true);
  }
});

document.querySelector("#onboarding-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const payload = formPayload(event.currentTarget);
  payload.company_id = Number(payload.company_id);
  try {
    const onboarding = await request("/api/onboardings", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    event.currentTarget.reset();
    await loadOnboardings();
    showOnboardingMessage("Client onboarding created. Add the first delivery task next.");
    await openOnboardingDetail(onboarding.id);
  } catch (error) {
    showOnboardingMessage(error.message, true);
  }
});

document.querySelector("#onboarding-list").addEventListener("click", (event) => {
  const record = event.target.closest("[data-onboarding-id]");
  if (record) openOnboardingDetail(Number(record.dataset.onboardingId));
});

document.querySelector("#close-onboarding-detail").addEventListener("click", () => {
  selectedOnboarding = undefined;
  document.querySelector("#onboarding-detail").hidden = true;
});

document.querySelector("#onboarding-task-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selectedOnboarding) return;
  try {
    await request(`/api/onboardings/${selectedOnboarding.id}/tasks`, {
      method: "POST",
      body: JSON.stringify(formPayload(event.currentTarget)),
    });
    event.currentTarget.reset();
    await Promise.all([openOnboardingDetail(selectedOnboarding.id), loadOnboardings()]);
    setMessage(document.querySelector("#onboarding-detail-message"), "Delivery task added.");
  } catch (error) {
    setMessage(document.querySelector("#onboarding-detail-message"), error.message, true);
  }
});

document.querySelector("#onboarding-task-list").addEventListener("change", async (event) => {
  const control = event.target.closest("[data-task-id]");
  if (!control || !selectedOnboarding) return;
  try {
    await request(`/api/onboardings/tasks/${control.dataset.taskId}`, {
      method: "PATCH",
      body: JSON.stringify({ status: control.value }),
    });
    await Promise.all([openOnboardingDetail(selectedOnboarding.id), loadOnboardings()]);
    setMessage(document.querySelector("#onboarding-detail-message"), "Task status updated.");
  } catch (error) {
    setMessage(document.querySelector("#onboarding-detail-message"), error.message, true);
  }
});

companyList.addEventListener("click", (event) => {
  const record = event.target.closest("[data-company-id]");
  if (record) openCompanyDetail(Number(record.dataset.companyId));
});

document.querySelector("#close-detail").addEventListener("click", () => {
  selectedCompany = undefined;
  selectedCompanyProspects = [];
  selectedProspect = undefined;
  setPage("pipeline");
});

document.querySelector("#prospect-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selectedCompany) return;
  try {
    await request(`/api/companies/${selectedCompany.id}/prospects`, {
      method: "POST",
      body: JSON.stringify(formPayload(event.currentTarget, ["is_decision_maker"])),
    });
    event.currentTarget.reset();
    await Promise.all([openCompanyDetail(selectedCompany.id), loadDashboard()]);
    showDetailMessage("Prospect added to this company.");
  } catch (error) {
    showDetailMessage(error.message, true);
  }
});

document.querySelector("#research-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selectedCompany) return;
  try {
    await request(`/api/companies/${selectedCompany.id}/research`, {
      method: "POST",
      body: JSON.stringify(formPayload(event.currentTarget)),
    });
    event.currentTarget.reset();
    await openCompanyDetail(selectedCompany.id);
    showDetailMessage("Research evidence saved. Harvey has refreshed service opportunities.");
  } catch (error) {
    showDetailMessage(error.message, true);
  }
});

document.querySelector("#detail-prospect-list").addEventListener("click", (event) => {
  const record = event.target.closest("[data-prospect-id]");
  if (record) openProspectReview(Number(record.dataset.prospectId));
});

document.querySelector("#close-review").addEventListener("click", () => {
  document.querySelector("#prospect-review").hidden = true;
  selectedProspect = undefined;
});

document.querySelector("#scoring-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selectedProspect) return;
  const form = event.currentTarget;
  const serviceRelevance = form.elements.service_relevance.value;
  const actualNeed = form.elements.actual_need.value;
  const reason = form.elements.reason.value.trim();
  const evidence = form.elements.evidence.value.trim();
  if (!serviceRelevance && !actualNeed) {
    setMessage(document.querySelector("#review-message"), "Add at least one score, or leave this review without changing it.", true);
    return;
  }
  if (!reason || !evidence) {
    setMessage(document.querySelector("#review-message"), "A reason and supporting evidence are required for every score.", true);
    return;
  }
  const criterion = (value, maximum) => ({
    assessment_status: Number(value) > maximum * 0.6 ? "confirmed" : "weak",
    score: Number(value),
    reason,
    evidence,
    confidence: "medium",
  });
  const criteria = {};
  if (serviceRelevance) criteria.service_relevance = criterion(serviceRelevance, 25);
  if (actualNeed) criteria.actual_need = criterion(actualNeed, 20);
  try {
    const prospectId = selectedProspect.id;
    const result = await request(`/api/prospects/${prospectId}/score`, {
      method: "POST",
      body: JSON.stringify({ criteria, evidence }),
    });
    await Promise.all([openCompanyDetail(selectedCompany.id), loadDashboard()]);
    openProspectReview(prospectId);
    setMessage(document.querySelector("#review-message"), `Lead score saved: ${result.total_score}/100. Status: ${result.qualification_status.replaceAll("_", " ")}.`);
  } catch (error) {
    setMessage(document.querySelector("#review-message"), error.message, true);
  }
});

document.querySelector("#eligibility-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selectedProspect) return;
  const form = event.currentTarget;
  const payload = formPayload(form, ["business_suitable", "opt_out", "do_not_contact"]);
  payload.service_relevance_score = Number(payload.service_relevance_score);
  payload.actual_need_score = Number(payload.actual_need_score);
  try {
    const result = await request(`/api/prospects/${selectedProspect.id}/outreach-eligibility`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    setMessage(document.querySelector("#review-message"), `Outreach decision: ${result.decision.replaceAll("_", " ")}. ${result.reasons[0] || ""}`);
  } catch (error) {
    setMessage(document.querySelector("#review-message"), error.message, true);
  }
});

document.querySelector("#contact-verification-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selectedProspect) return;
  const contactVerification = event.currentTarget.elements.contact_verification.value;
  try {
    const updated = await request(`/api/prospects/${selectedProspect.id}/contact-verification`, {
      method: "PATCH",
      body: JSON.stringify({ contact_verification: contactVerification }),
    });
    selectedProspect.contact_verification = updated.contact_verification;
    const inCompany = selectedCompanyProspects.find((prospect) => prospect.id === updated.id);
    if (inCompany) inCompany.contact_verification = updated.contact_verification;
    await loadProspects();
    setMessage(document.querySelector("#review-message"), `Contact status saved: ${formatStatus(updated.contact_verification)}.`);
  } catch (error) {
    setMessage(document.querySelector("#review-message"), error.message, true);
  }
});

if (openedFromFile) {
  setMessage(
    loginError,
    `Open Harvey from ${localDashboardUrl}, not directly from the frontend file.`,
    true,
  );
} else if (token) {
  showDashboard();
}

function rememberDesktopSession(signedInToken) {
  const remember = () => {
    if (token !== signedInToken) return;
    const api = window.pywebview?.api;
    if (typeof api?.remember_session !== "function") return;
    try {
      Promise.resolve(api.remember_session(signedInToken)).then(() => {
        if (token !== signedInToken && typeof api.clear_session === "function") {
          return api.clear_session();
        }
      }).catch(() => {});
    } catch { /* The current session remains usable if the vault is unavailable. */ }
  };
  remember();
  if (typeof window.pywebview?.api?.remember_session !== "function") {
    window.addEventListener("pywebviewready", remember, {once: true});
  }
}

async function restoreDesktopSession() {
  if (token || typeof window.pywebview?.api?.restore_session !== "function") return;
  try {
    const restored = await window.pywebview.api.restore_session();
    if (restored && !token) {
      token = restored;
      sessionStorage.setItem(sessionKey, token);
      showDashboard();
    }
  } catch { /* Leave the sign-in form available if the vault is unavailable. */ }
}
window.addEventListener("pywebviewready", restoreDesktopSession);
if (window.pywebview?.api) restoreDesktopSession();

