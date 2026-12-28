/* Harvey voice: a microphone orb on every page.
 *
 * Everything runs on this PC: the browser records, finds where speech starts and stops (voice activity),
 * resamples to 16 kHz and sends the samples to Harvey's backend, which turns them into text with a local
 * speech model and answers with instant commands or the local AI (Ollama). Replies are spoken with the
 * PC's own offline voices, sentence by sentence as they arrive.
 *
 * Talk: click the orb, or hold Space (when you are not typing), or press Ctrl+Space.
 * Channel (Command center page): after one click Harvey answers every sentence until you say "goodbye".
 * Hands-free: Harvey listens all the time and acts on sentences that start with "Harvey".
 */
(() => {
  const TARGET_RATE = 16000;
  const END_SILENCE_MS = 650;          // a pause this long ends a sentence
  const PRE_ROLL_MS = 300;             // keep a little audio from before speech started
  const MAX_MS = 20000;
  const MIN_SPEECH_MS = 250;
  const CHANNEL_MS = 5 * 60 * 1000;    // an open channel without a word closes by itself

  const voice = {
    settings: null, status: null, stream: null, context: null, source: null, node: null,
    mode: "off",                       // off | push (one sentence) | hands-free (after "Harvey") | channel (every sentence)
    capturing: false, chunks: [], preRoll: [], speechMs: 0, silenceMs: 0, noise: 0.006,
    startedAt: 0, busy: false, speaking: 0, holdSpace: false, voices: [],
  };

  // ------------------------------------------------------------------ UI
  const root = document.createElement("div");
  root.className = "hv-voice";
  root.innerHTML = `
    <div class="hv-panel" hidden>
      <header><strong>Harvey voice</strong><span class="hv-state">Ready</span>
        <button type="button" class="hv-close" aria-label="Close">×</button></header>
      <div class="hv-log" aria-live="polite"></div>
      <form class="hv-type"><input name="text" maxlength="2000" autocomplete="off" placeholder="Type a command, e.g. open lead hunter">
        <button type="submit" class="button quiet">Send</button></form>
      <details class="hv-settings"><summary>Voice settings</summary>
        <label>Speech recognition<select name="stt_model"></select></label>
        <label>Local brain<select name="brain"></select></label>
        <label>Language<select name="language">
          <option value="auto">Auto (Urdu is translated to English)</option><option value="en">English</option>
          <option value="ur">Urdu</option><option value="hi">Hindi</option></select></label>
        <label>Harvey's voice<select name="voice_name"></select></label>
        <label class="hv-check"><input type="checkbox" name="speak_replies"> Speak replies</label>
        <label class="hv-check"><input type="checkbox" name="hands_free"> Hands-free: always listen for "Harvey…"</label>
        <p class="hv-note"></p>
      </details>
      <small class="hv-help">Click the orb or hold Space to talk. Ctrl+Space also works. Everything stays on this PC.</small>
    </div>
    <span class="hv-hint">Hold <kbd>Space</kbd> to talk</span>
    <button type="button" class="hv-orb" aria-label="Talk to Harvey" title="Talk to Harvey (hold Space)">
      <span class="hv-ring"></span><span class="hv-core"></span></button>`;
  document.body.append(root);
  const orb = root.querySelector(".hv-orb");
  const panel = root.querySelector(".hv-panel");
  const log = root.querySelector(".hv-log");
  const stateLabel = root.querySelector(".hv-state");
  const form = root.querySelector(".hv-settings");

  function setState(name, label) {
    root.dataset.state = name;
    stateLabel.textContent = label;
    window.harveyMotion?.setBusy(["listening", "thinking"].includes(name));
    document.dispatchEvent(new CustomEvent("harvey-voice", { detail: { state: name, label, mode: voice.mode } }));
  }

  function rest() {
    if (voice.mode === "hands-free") setState("standby", "Listening for \"Harvey\"");
    else if (voice.mode === "channel") setState("standby", "The channel is open. Speak.");
    else setState("idle", "Ready");
  }

  function addLine(kind, text) {
    if (!text) return null;
    const line = document.createElement("p");
    line.className = `hv-${kind}`;
    line.textContent = text;
    log.append(line);
    while (log.children.length > 40) log.firstElementChild.remove();
    log.scrollTop = log.scrollHeight;
    return line;
  }

  function authHeaders(extra = {}) {
    const headers = { ...extra };
    if (typeof token !== "undefined" && token) headers.Authorization = `Bearer ${token}`;
    return headers;
  }

  // ------------------------------------------------------------------ speaking (offline Windows voices)
  function localVoices() {
    const all = window.speechSynthesis?.getVoices?.() || [];
    return all.filter((v) => v.localService);
  }

  function chosenVoice() {
    const wanted = voice.settings?.voice_name;
    const list = localVoices();
    return list.find((v) => v.name === wanted) || list.find((v) => /en[-_](US|GB)/i.test(v.lang)) || list[0] || null;
  }

  function speak(text) {
    if (!text || !voice.settings?.speak_replies || !("speechSynthesis" in window)) return;
    const utterance = new SpeechSynthesisUtterance(text);
    const picked = chosenVoice();
    if (picked) { utterance.voice = picked; utterance.lang = picked.lang; }
    utterance.rate = 1.05;
    voice.speaking += 1;
    setState("speaking", "Speaking");
    const done = () => {
      voice.speaking = Math.max(0, voice.speaking - 1);
      if (!voice.speaking && !voice.busy) rest();
    };
    utterance.onend = done;
    utterance.onerror = done;
    window.speechSynthesis.speak(utterance);
  }

  function stopSpeaking() {
    window.speechSynthesis?.cancel();
    voice.speaking = 0;
  }

  // ------------------------------------------------------------------ actions from Harvey
  function openPage(page, huntId, fill) {
    const button = document.querySelector(`.sidebar [data-page-nav="${page}"], [data-page-nav="${page}"]`);
    if (!button || button.hidden || button.disabled) return;
    button.click();
    if (fill) window.harveyFill?.(page, fill).catch(() => {});
    if (page === "lead-hunter" && huntId && typeof hunter !== "undefined") {
      hunter.id = huntId;
      if (typeof loadLeadHunter === "function") loadLeadHunter().catch(() => {});
    }
  }

  function perform(action) {
    if (!action) return;
    if (action.type === "stop") stopSpeaking();
    if (action.type === "end_channel") endChannel();
    if (action.type === "open_page") openPage(action.page, action.hunt_id, action.fill);
    if (action.type === "theme") {
      const dark = document.documentElement.dataset.theme === "dark";
      if ((action.value === "dark") !== dark) document.querySelector(".theme-toggle")?.click();
    }
  }

  async function readEvents(response) {
    if (!response.ok) {
      let detail = `Harvey could not handle that (${response.status}).`;
      try { detail = (await response.json()).detail || detail; } catch { /* keep the default */ }
      throw new Error(detail);
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let reply = null;
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let newline;
      while ((newline = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, newline).trim();
        buffer = buffer.slice(newline + 1);
        if (!line) continue;
        const event = JSON.parse(line);
        if (event.type === "transcript") {
          if (event.text) addLine("you", event.text);
          else addLine("note", "I didn't catch that.");
        } else if (event.type === "ignored") {
          log.lastElementChild?.classList.add("hv-faded");
        } else if (event.type === "action") {
          perform(event.action);
        } else if (event.type === "say") {
          reply = reply || addLine("harvey", "");
          if (reply) reply.textContent = `${reply.textContent} ${event.text}`.trim();
          else reply = addLine("harvey", event.text);
          speak(event.text);
        } else if (event.type === "error") {
          addLine("error", event.text);
        }
      }
    }
  }

  async function send(body, path) {
    voice.busy = true;
    setState("thinking", "Thinking");
    try {
      const response = await fetch(`${apiBaseUrl}${path}`, {
        method: "POST",
        headers: authHeaders(body instanceof ArrayBuffer ? { "Content-Type": "application/octet-stream" }
          : { "Content-Type": "application/json" }),
        body,
      });
      await readEvents(response);
    } catch (error) {
      addLine("error", error.message || "Harvey could not handle that.");
    } finally {
      voice.busy = false;
      if (!voice.speaking) rest();
    }
  }

  // ------------------------------------------------------------------ microphone and voice activity
  function resample(input, fromRate) {
    if (fromRate === TARGET_RATE) return input;
    const ratio = fromRate / TARGET_RATE;
    const out = new Float32Array(Math.floor(input.length / ratio));
    for (let i = 0; i < out.length; i += 1) {
      const start = Math.floor(i * ratio), end = Math.min(input.length, Math.floor((i + 1) * ratio));
      let sum = 0;
      for (let j = start; j < end; j += 1) sum += input[j];
      out[i] = sum / Math.max(1, end - start);        // average: a simple low-pass before decimating
    }
    return out;
  }

  async function openMicrophone() {
    if (voice.stream) return;
    if (!navigator.mediaDevices?.getUserMedia) throw new Error("This window cannot use the microphone.");
    voice.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
    voice.context = new AudioContext();
    if (voice.context.state === "suspended") await voice.context.resume();
    voice.source = voice.context.createMediaStreamSource(voice.stream);
    voice.node = voice.context.createScriptProcessor(2048, 1, 1);
    voice.node.onaudioprocess = (event) => onAudio(event.inputBuffer.getChannelData(0));
    voice.source.connect(voice.node);
    voice.node.connect(voice.context.destination);
  }

  function closeMicrophone() {
    voice.node?.disconnect();
    voice.source?.disconnect();
    voice.stream?.getTracks().forEach((track) => track.stop());
    voice.context?.close().catch(() => {});
    Object.assign(voice, { stream: null, context: null, source: null, node: null });
  }

  function onAudio(samples) {
    if (voice.mode === "off" || voice.busy) return;
    if (["hands-free", "channel"].includes(voice.mode) && voice.speaking) return;   // don't listen to Harvey's own voice
    const block = resample(new Float32Array(samples), voice.context.sampleRate);
    const ms = (block.length / TARGET_RATE) * 1000;
    let energy = 0;
    for (const s of block) energy += s * s;
    const level = Math.sqrt(energy / block.length);
    document.documentElement.style.setProperty("--hv-level", Math.min(1, level * 12).toFixed(3));
    const speech = level > Math.max(0.012, voice.noise * 3.2);
    if (!voice.capturing) {
      if (voice.mode === "channel" && Date.now() - voice.lastHeard > CHANNEL_MS) return endChannel("The channel closed after five quiet minutes.");
      voice.noise = voice.noise * 0.95 + level * 0.05;        // follow the room's background noise
      voice.preRoll.push(block);
      let held = voice.preRoll.reduce((n, b) => n + b.length, 0);
      while (held > TARGET_RATE * PRE_ROLL_MS / 1000) held -= voice.preRoll.shift().length;
      if (speech || voice.mode === "push") {
        if (!speech && voice.mode === "push" && Date.now() - voice.startedAt > 6000) return finishPush(true);
        if (!speech) return;
        voice.capturing = true;
        voice.chunks = [...voice.preRoll];
        voice.preRoll = [];
        voice.speechMs = 0;
        voice.silenceMs = 0;
        voice.captureStart = Date.now();
        voice.lastHeard = Date.now();
        if (voice.mode !== "push") setState("listening", "Listening");
      }
      return;
    }
    voice.chunks.push(block);
    if (speech) { voice.speechMs += ms; voice.silenceMs = 0; } else voice.silenceMs += ms;
    const tooLong = Date.now() - voice.captureStart > MAX_MS;
    if ((voice.silenceMs > END_SILENCE_MS && !voice.holdSpace) || tooLong) endUtterance();
  }

  function endUtterance() {
    const chunks = voice.chunks;
    const spoken = voice.speechMs;
    voice.capturing = false;
    voice.chunks = [];
    voice.preRoll = [];
    const wasPush = voice.mode === "push";
    if (wasPush) { voice.mode = "off"; closeMicrophone(); }
    if (spoken < MIN_SPEECH_MS) {
      if (wasPush) addLine("note", "I didn't hear anything.");
      rest();
      return;
    }
    const total = chunks.reduce((n, c) => n + c.length, 0);
    const audio = new Float32Array(total);
    let offset = 0;
    for (const c of chunks) { audio.set(c, offset); offset += c.length; }
    send(audio.buffer, `/api/voice-os/listen${voice.mode === "hands-free" ? "?wake=true" : ""}`);
  }

  function finishPush(nothing) {
    if (voice.mode !== "push") return;
    if (voice.capturing) return endUtterance();
    voice.mode = "off";
    closeMicrophone();
    if (nothing) addLine("note", "I didn't hear anything.");
    setState("idle", "Ready");
  }

  async function startPush() {
    if (voice.busy) return;
    stopSpeaking();
    if (["hands-free", "channel"].includes(voice.mode)) return;
    panel.hidden = Boolean(document.querySelector("#command-page:not([hidden])"));      // that page shows the conversation itself
    try {
      voice.mode = "push";
      voice.startedAt = Date.now();
      voice.capturing = false;
      setState("listening", "Listening");
      await openMicrophone();
    } catch (error) {
      voice.mode = "off";
      setState("idle", "Ready");
      addLine("error", error.message || "The microphone could not be opened.");
    }
  }

  async function openChannel() {
    if (voice.mode === "push") finishPush(false);
    voice.mode = "channel";
    voice.lastHeard = Date.now();
    voice.capturing = false;
    try {
      await openMicrophone();
      rest();
    } catch (error) {
      voice.mode = "off";
      rest();
      addLine("error", error.message || "The microphone could not be opened.");
    }
  }

  function endChannel(why) {
    if (voice.mode !== "channel") return;
    voice.mode = "off";
    voice.capturing = false;
    if (why) addLine("note", why);
    if (voice.settings?.hands_free) { setHandsFree(true); return; }
    closeMicrophone();
    if (!voice.busy && !voice.speaking) rest();
  }

  window.harveyVoice = {
    toggle: () => { if (voice.mode === "channel") { stopSpeaking(); endChannel("The channel is closed."); } else openChannel(); },
    say: (text) => { stopSpeaking(); return send(JSON.stringify({ text }), "/api/voice-os/command"); },
    settings: () => { panel.hidden = !panel.hidden; form.open = true; },
    log,
  };

  async function setHandsFree(on) {
    if (on) {
      try {
        voice.mode = "hands-free";
        await openMicrophone();
        setState("standby", "Listening for \"Harvey\"");
      } catch (error) {
        voice.mode = "off";
        addLine("error", error.message || "The microphone could not be opened.");
      }
    } else {
      voice.mode = "off";
      closeMicrophone();
      setState("idle", "Ready");
    }
  }

  // ------------------------------------------------------------------ controls
  orb.addEventListener("click", () => {
    if (voice.mode === "push") return voice.capturing ? endUtterance() : finishPush(false);
    if (voice.speaking) { stopSpeaking(); setState("idle", "Ready"); return; }
    startPush();
  });
  root.querySelector(".hv-close").addEventListener("click", () => { panel.hidden = true; });
  // the hint hides once the owner has used voice
  if (localStorage.getItem("harvey.voice.used")) root.classList.add("hv-used");
  orb.addEventListener("click", () => { localStorage.setItem("harvey.voice.used", "1"); root.classList.add("hv-used"); });
  orb.addEventListener("contextmenu", (event) => { event.preventDefault(); panel.hidden = !panel.hidden; });

  const typing = (target) => target?.closest?.("input, textarea, select, [contenteditable='true']");
  document.addEventListener("keydown", (event) => {
    if (!currentUserReady()) return;
    if (event.code === "Space" && event.ctrlKey) { event.preventDefault(); orb.click(); return; }
    if (event.code === "Space" && !event.repeat && !typing(event.target) && !["hands-free", "channel"].includes(voice.mode)) {
      event.preventDefault();
      voice.holdSpace = true;
      startPush();
    }
    if (event.key === "Escape" && voice.speaking) stopSpeaking();
  });
  document.addEventListener("keyup", (event) => {
    if (event.code === "Space" && voice.holdSpace) {
      voice.holdSpace = false;
      if (voice.mode === "push") voice.capturing ? endUtterance() : finishPush(true);
    }
  });

  root.querySelector(".hv-type").addEventListener("submit", (event) => {
    event.preventDefault();
    const input = event.target.elements.text;
    const text = input.value.trim();
    if (!text) return;
    input.value = "";
    stopSpeaking();                   // the transcript event adds the line
    send(JSON.stringify({ text }), "/api/voice-os/command");
  });

  function currentUserReady() {
    return typeof currentUser !== "undefined" && currentUser && !document.querySelector("#login-view:not([hidden])");
  }

  // ------------------------------------------------------------------ settings
  function fillVoices() {
    const select = form.querySelector('[name="voice_name"]');
    const list = localVoices();
    select.innerHTML = list.length
      ? list.map((v) => `<option value="${escapeHtml(v.name)}">${escapeHtml(v.name)} (${escapeHtml(v.lang)})</option>`).join("")
      : `<option value="">No offline voice found</option>`;
    const picked = chosenVoice();
    if (picked) select.value = picked.name;
  }
  window.speechSynthesis?.addEventListener?.("voiceschanged", fillVoices);

  function renderSettings() {
    const status = voice.status;
    if (!status) return;
    const s = status.settings;
    form.querySelector('[name="stt_model"]').innerHTML = status.speech_models.map((m) =>
      `<option value="${m.name}">${escapeHtml(m.label)}${m.installed ? "" : " (not downloaded)"}</option>`).join("");
    form.querySelector('[name="brain"]').innerHTML = status.brains.map((b) =>
      `<option value="${b.name}">${b.name}${b.installed ? "" : " (not installed in Ollama)"}</option>`).join("");
    for (const key of ["stt_model", "brain", "language"]) form.querySelector(`[name="${key}"]`).value = s[key];
    form.querySelector('[name="speak_replies"]').checked = s.speak_replies;
    form.querySelector('[name="hands_free"]').checked = s.hands_free;
    fillVoices();
    const notes = [];
    if (status.ollama.switched_off) notes.push("The local brain (Ollama) is switched off in focus mode; only instant commands work.");
    else if (!status.ollama.reachable) notes.push("Ollama is not running, so only instant commands work. Start Ollama to talk freely.");
    const missing = status.speech_models.find((m) => m.name === s.stt_model && !m.installed);
    if (missing) notes.push(`${missing.name} is not downloaded yet.`);
    const download = Object.entries(status.downloads || {}).map(([name, text]) => `${name}: ${text}`).join(" · ");
    if (download) notes.push(download);
    form.querySelector(".hv-note").innerHTML = notes.map(escapeHtml).join("<br>") +
      (missing ? ` <button type="button" class="button quiet" data-hv-download="${missing.name}">Download it</button>` : "");
  }

  async function loadStatus() {
    const response = await fetch(`${apiBaseUrl}/api/voice-os/status`, { headers: authHeaders() });
    if (!response.ok) return;
    voice.status = await response.json();
    voice.settings = voice.status.settings;
    renderSettings();
    root.hidden = false;
    if (voice.settings.hands_free && voice.mode === "off") setHandsFree(true);
  }

  form.addEventListener("change", async (event) => {
    const field = event.target;
    if (!field.name) return;
    const value = field.type === "checkbox" ? field.checked : field.value;
    if (field.name === "hands_free") setHandsFree(value);
    try {
      const response = await fetch(`${apiBaseUrl}/api/voice-os/settings`, {
        method: "PUT", headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ [field.name]: value }),
      });
      if (!response.ok) throw new Error((await response.json()).detail || "Could not save.");
      voice.settings = await response.json();
      await loadStatus();
    } catch (error) {
      addLine("error", error.message);
    }
  });

  form.addEventListener("click", async (event) => {
    const name = event.target.dataset?.hvDownload;
    if (!name) return;
    await fetch(`${apiBaseUrl}/api/voice-os/download?name=${encodeURIComponent(name)}`, { method: "POST", headers: authHeaders() });
    const poll = setInterval(async () => {
      await loadStatus();
      const text = voice.status?.downloads?.[name] || "";
      if (!text.startsWith("Downloading")) clearInterval(poll);
    }, 2000);
  });

  // Start once signed in: load settings and warm the speech model and the local brain.
  root.hidden = true;
  setState("idle", "Ready");
  const waitForSignIn = setInterval(() => {
    if (!currentUserReady()) return;
    clearInterval(waitForSignIn);
    loadStatus().catch(() => {});
    fetch(`${apiBaseUrl}/api/voice-os/warm-up`, { method: "POST", headers: authHeaders() }).catch(() => {});
  }, 700);
})();
