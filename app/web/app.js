// Browser call simulator + operator view (plan V5 §4.1, §8.4).
// Safety rule implemented here and enforced again on the server: playback_finished is sent
// only when *every* segment of an order summary played to its natural end; stop, barge-in,
// a decode failure or a new turn cancels it (playback_cancelled) and the summary is re-read.

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const TARGET_RATE = 16000;
const MIN_UTTERANCE_S = 0.3;
const MAX_UTTERANCE_S = 28;

let ws = null;
let status = {};
let inCall = false;
let selectedRetailer = null;
let lastSummary = null;          // summary token of the current call, for the status line

// ------------------------------------------------------------------------ socket

function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.binaryType = "arraybuffer";
  ws.onmessage = (e) => (typeof e.data === "string" ? onJson(JSON.parse(e.data)) : onBinary(e.data));
  ws.onclose = () => {
    stopPlayback(false);
    setInCall(false);
    $("status").innerHTML = '<span class="warn">disconnected: reload the page</span>';
  };
}

function send(obj) {
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(obj));
}

function onJson(msg) {
  switch (msg.type) {
    case "ready":
    case "status":
      status = msg;
      renderStatus();
      break;
    case "turn":
      setBusy(false);
      if ((msg.llm_fallbacks || 0) !== (status.llm_fallbacks || 0)) {
        status.llm_fallbacks = msg.llm_fallbacks;
        renderStatus();
      }
      if (msg.kind === "opening") startedCall(msg);
      renderTurn(msg);
      if (msg.audio_segments > 0) beginPlayback(msg);
      break;
    case "ended":
      setBusy(false);
      addNote(`Call ended: ${msg.outcome ?? "no outcome"}.`);
      $("outcome").textContent = msg.outcome ?? "—";
      setInCall(false);
      loadPlan();
      if (document.querySelector('.tab.active').dataset.view === "operator") loadOperator();
      break;
    case "error":
      setBusy(false);
      dropPlaceholder();
      if (inCall) addNote(msg.message);
      else $("start-error").textContent = msg.message;
      break;
  }
}

// ------------------------------------------------------------------------ status + plan

function renderStatus() {
  const parts = [`sim ${esc((status.sim_time || "").replace("T", " ").slice(0, 16))}`];
  parts.push(`LLM ${esc(status.llm_model || status.llm_provider || "?")}`);
  parts.push(`STT ${esc(status.stt || "none")}`);
  parts.push(`TTS ${esc(status.tts || "none")}`);
  let warn = "";
  if (!status.voice_input) warn += '<br><span class="warn">voice input unavailable: typed input only</span>';
  if (status.tts === "silent") warn += '<br><span class="warn">agent audio off (silent, timed playback)</span>';
  if (status.llm_fallbacks > 0) warn += `<br><span class="warn">LLM failed on ${status.llm_fallbacks} turn(s): the rule interpreter answered (check the LLM server)</span>`;
  $("status").innerHTML = parts.join(" · ") + warn;
}

async function getJson(url, opts) {
  const res = await fetch(url, opts);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || `${res.status}`);
  return body;
}

async function loadPlan() {
  try {
    const plan = await getJson("/api/plan");
    const queue = $("queue");
    queue.innerHTML = "";
    if (!plan.queue.length) queue.innerHTML = '<li class="small">Nobody is eligible right now.</li>';
    plan.queue.forEach((e, i) => {
      const li = document.createElement("li");
      li.dataset.id = e.retailer_id;
      li.innerHTML = `<strong>${i + 1}. ${esc(e.name)}</strong> <span class="muted">${esc(e.retailer_id)} · ${esc(e.language)}</span>
        <span class="why">${esc(e.explanation)}</span>`;
      if (e.retailer_id === selectedRetailer) li.classList.add("selected");
      li.onclick = () => {
        selectedRetailer = e.retailer_id;
        queue.querySelectorAll("li").forEach((x) => x.classList.toggle("selected", x === li));
      };
      queue.appendChild(li);
    });
    if (!plan.queue.some((e) => e.retailer_id === selectedRetailer)) selectedRetailer = null;
    const others = [...plan.human_queue, ...plan.waiting, ...plan.blocked];
    $("not-callable-count").textContent = others.length;
    $("not-callable").innerHTML = others.map((e) =>
      `<li><strong>${esc(e.retailer_id)}</strong> ${esc(e.name)} · <em>${esc(e.route)}</em>: ${esc(e.explanation)}</li>`).join("");
  } catch (err) {
    $("start-error").textContent = `could not load the call plan: ${err.message}`;
  }
}

async function loadAccounts() {
  const accounts = await getJson("/api/accounts");
  $("account").innerHTML = accounts.map((a) =>
    `<option value="${esc(a.account_token)}">${esc(a.retailer_id)} · ${esc(a.name)} · ${esc(a.city)} · ${esc(a.language)}</option>`).join("");
}

// ------------------------------------------------------------------------ call lifecycle

function setInCall(on) {
  inCall = on;
  $("start").disabled = on;
  $("hangup").disabled = !on;
  $("talk").disabled = !on || !status.voice_input;
  $("typed-text").disabled = !on;
  $("typed-send").disabled = !on;
  document.querySelectorAll('input[name="mode"]').forEach((r) => (r.disabled = on));
  if (!on) {
    $("busy").hidden = true;
    if (recorder.recording) recorder.cancel();
  }
}

function setBusy(on) { $("busy").hidden = !on; }

$("start").onclick = async () => {
  $("start-error").textContent = "";
  await ensureAudioContext();          // user gesture: allow playback
  const mode = document.querySelector('input[name="mode"]:checked').value;
  const msg = { type: "start", mode };
  if (mode === "outbound") {
    if (!selectedRetailer) { $("start-error").textContent = "Pick a retailer from the queue."; return; }
    msg.retailer_id = selectedRetailer;
  } else {
    msg.account_token = $("account").value;
  }
  clearCall();
  setBusy(true);
  send(msg);
};

$("hangup").onclick = () => {
  stopPlayback(false);                 // the server cancels any summary on hang-up itself
  send({ type: "hangup" });
};

function startedCall(msg) {
  setInCall(true);
  const mode = document.querySelector('input[name="mode"]:checked').value;
  $("call-title").textContent = mode === "outbound" ? "Outbound call" : "Inbound call";
}

function clearCall() {
  $("transcript").innerHTML = "";
  $("cart").innerHTML = "";
  $("cart-total").textContent = "—";
  $("cart-version").textContent = "";
  for (const id of ["state", "language", "summary-status", "outcome", "lat-stt", "lat-ctl", "lat-first"]) $(id).textContent = "—";
  lastSummary = null;
}

document.querySelectorAll('input[name="mode"]').forEach((r) => (r.onchange = () => {
  const outbound = document.querySelector('input[name="mode"]:checked').value === "outbound";
  $("outbound-pick").hidden = !outbound;
  $("inbound-pick").hidden = outbound;
}));

// ------------------------------------------------------------------------ transcript

function addBubble(kind, text, meta, extraClass) {
  const li = document.createElement("li");
  li.className = kind + (extraClass ? ` ${extraClass}` : "");
  li.innerHTML = esc(text) + (meta ? `<span class="meta">${esc(meta)}</span>` : "");
  $("transcript").appendChild(li);
  li.scrollIntoView({ block: "end" });
  return li;
}
const addNote = (text) => addBubble("system", text);

let placeholder = null;
function dropPlaceholder() { if (placeholder) { placeholder.remove(); placeholder = null; } }

const NOTE_EVENTS = {
  "summary_cancelled:client_cancel": "Summary stopped before the end: it will be read again in full before a yes counts.",
  "summary_cancelled:barge_in": "You spoke during the summary: it was cancelled.",
  "playback_finished_ignored": null,
};

function renderTurn(msg) {
  if (msg.kind === "audio") {
    const heard = msg.transcript ? `“${msg.transcript}”` : "(nothing heard)";
    if (placeholder) {
      placeholder.innerHTML = esc(heard) + (msg.stt_problem ? `<span class="meta">not understood: ${esc(msg.stt_problem)}; asked to repeat</span>` : "");
      placeholder = null;
    } else {
      addBubble("retailer", heard, msg.stt_problem ? `not understood: ${msg.stt_problem}` : "");
    }
  }
  for (const ev of msg.events || []) {
    if (NOTE_EVENTS[ev]) addNote(NOTE_EVENTS[ev]);
    else if (ev.startsWith("playback_rejected")) addNote("The summary was out of date: reading the current one.");
  }
  if (msg.reply) {
    const meta = msg.summary ? "order summary: plays in full before a yes can confirm" : "";
    addBubble("agent", msg.reply, meta, msg.summary ? "summary" : "");
  }
  $("state").textContent = msg.state;
  $("language").textContent = msg.language;
  if (msg.outcome) $("outcome").textContent = msg.outcome;
  renderCart(msg.cart);
  if (msg.summary) { lastSummary = msg.summary; $("summary-status").textContent = `playing (cart v${msg.summary.cart_version})`; }
  else if (msg.state === "awaiting_confirmation") $("summary-status").textContent = "played in full: waiting for an explicit yes";
  else if (msg.outcome === "order_captured") $("summary-status").textContent = "confirmed";
  else if (msg.state !== "summary_playing" && lastSummary) $("summary-status").textContent = "not active";
  if (msg.kind === "audio") {
    const t = msg.timings || {};
    const s = (v) => (v == null ? "—" : `${v.toFixed(2)} s`);
    $("lat-stt").textContent = s(t.stt_s);
    $("lat-ctl").textContent = s(t.controller_s);
    $("lat-first").textContent = s(t.first_audio_s);
  }
}

function renderCart(cart) {
  if (!cart) return;
  $("cart-version").textContent = `v${cart.version}`;
  $("cart").innerHTML = cart.lines.length
    ? cart.lines.map((l) => `<tr><td>${esc(l.name)}</td><td class="num">${l.quantity}</td><td class="num">${esc(l.line_total)}</td></tr>`).join("")
    : '<tr><td class="muted">empty</td></tr>';
  $("cart-total").textContent = cart.total;
}

// ------------------------------------------------------------------------ playback

let audioCtx = null;
async function ensureAudioContext() {
  if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
  if (audioCtx.state === "suspended") await audioCtx.resume();
  return audioCtx;
}

let playback = null;   // { summary, expected, received, buffers, next, source, stopped, done }

function beginPlayback(msg) {
  stopPlayback(false);
  playback = { summary: msg.summary, expected: msg.audio_segments, received: 0, buffers: [],
               next: 0, source: null, stopped: false, done: false };
  $("speaking").hidden = false;
  $("stop").disabled = false;
}

function onBinary(data) {
  const pb = playback;
  if (!pb || pb.received >= pb.expected) return;      // stale frame from a stopped turn
  const index = pb.received++;
  ensureAudioContext()
    .then((ctx) => ctx.decodeAudioData(data))
    .then((buffer) => { pb.buffers[index] = buffer; pump(pb); })
    .catch(() => {
      if (playback !== pb) return;
      addNote("Audio could not be played.");
      stopPlayback(true);                                // a summary not heard is not finished
    });
}

function pump(pb) {
  if (pb !== playback || pb.stopped || pb.source) return;
  if (pb.next >= pb.expected) { finishPlayback(pb); return; }
  const buffer = pb.buffers[pb.next];
  if (!buffer) return;                                   // still decoding
  const src = audioCtx.createBufferSource();
  src.buffer = buffer;
  src.connect(audioCtx.destination);
  src.onended = () => {
    if (pb !== playback || pb.stopped) return;
    pb.source = null;
    pb.next += 1;
    pump(pb);
  };
  pb.source = src;
  src.start();
}

function finishPlayback(pb) {
  pb.done = true;
  playback = null;
  $("speaking").hidden = true;
  $("stop").disabled = true;
  if (pb.summary) {
    send({ type: "playback_finished", utterance_id: pb.summary.utterance_id, generation: pb.summary.generation });
  }
}

// userInitiated: stop button / barge-in / failure -> tell the server the summary was cut short.
function stopPlayback(userInitiated) {
  const pb = playback;
  if (!pb) return false;
  playback = null;
  pb.stopped = true;
  if (pb.source) { try { pb.source.stop(); } catch (_) { /* already ended */ } }
  $("speaking").hidden = true;
  $("stop").disabled = true;
  if (userInitiated && pb.summary && !pb.done) {
    send({ type: "playback_cancelled", utterance_id: pb.summary.utterance_id, generation: pb.summary.generation });
  }
  return true;
}

$("stop").onclick = () => stopPlayback(true);

// ------------------------------------------------------------------------ microphone

const recorder = {
  stream: null, node: null, chunks: [], recording: false, held: false, rate: 48000,

  async ensure() {
    if (this.stream) return;
    const ctx = await ensureAudioContext();
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
    this.rate = ctx.sampleRate;
    const source = ctx.createMediaStreamSource(this.stream);
    const sink = ctx.createGain();
    sink.gain.value = 0;                                 // keep the graph pulling, silently
    sink.connect(ctx.destination);
    const onSamples = (samples) => {
      if (!this.recording) return;
      this.chunks.push(samples);
      showLevel(samples);
    };
    try {
      await ctx.audioWorklet.addModule("/static/recorder-worklet.js");
      this.node = new AudioWorkletNode(ctx, "recorder-processor");
      this.node.port.onmessage = (e) => onSamples(e.data);
      this.post = (m) => this.node.port.postMessage(m);
    } catch (_) {                                        // fallback for browsers without AudioWorklet
      this.node = ctx.createScriptProcessor(4096, 1, 1);
      this.node.onaudioprocess = (e) => onSamples(new Float32Array(e.inputBuffer.getChannelData(0)));
      this.post = () => {};
    }
    source.connect(this.node);
    this.node.connect(sink);
  },

  async start() {
    if (!inCall || this.recording || !status.voice_input) return;
    this.held = true;
    stopPlayback(true);                                  // barge-in: talking stops the agent
    try {
      await this.ensure();
    } catch (err) {
      addNote(`Microphone unavailable (${err.message}). Type instead.`);
      this.held = false;
      return;
    }
    if (!this.held) return;                              // released before the mic was ready
    this.chunks = [];
    this.recording = true;
    this.started = performance.now();
    this.post("start");
    $("talk").classList.add("recording");
  },

  stop() {
    this.held = false;
    if (!this.recording) return;
    this.recording = false;
    this.post("stop");
    $("talk").classList.remove("recording");
    showLevel(null);
    const samples = concat(this.chunks);
    this.chunks = [];
    const seconds = samples.length / this.rate;
    if (seconds < MIN_UTTERANCE_S) { addNote("Too short: hold the button while you speak."); return; }
    if (seconds > MAX_UTTERANCE_S) { addNote("Too long: please say it in shorter parts."); return; }
    const wav = encodeWav(downsample(samples, this.rate, TARGET_RATE), TARGET_RATE);
    placeholder = addBubble("retailer", "…", "transcribing");
    setBusy(true);
    ws.send(wav);
  },

  cancel() {
    this.held = false;
    this.recording = false;
    this.chunks = [];
    if (this.post) this.post("stop");
    $("talk").classList.remove("recording");
    showLevel(null);
  },
};

function concat(chunks) {
  const out = new Float32Array(chunks.reduce((n, c) => n + c.length, 0));
  let offset = 0;
  for (const c of chunks) { out.set(c, offset); offset += c.length; }
  return out;
}

function downsample(samples, fromRate, toRate) {
  if (fromRate === toRate) return samples;
  const ratio = fromRate / toRate;
  const out = new Float32Array(Math.floor(samples.length / ratio));
  for (let i = 0; i < out.length; i++) {               // box filter: average the covered input
    const start = Math.floor(i * ratio);
    const end = Math.min(samples.length, Math.floor((i + 1) * ratio));
    let sum = 0;
    for (let j = start; j < end; j++) sum += samples[j];
    out[i] = sum / Math.max(1, end - start);
  }
  return out;
}

function encodeWav(samples, rate) {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const v = new DataView(buffer);
  const str = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  str(0, "RIFF"); v.setUint32(4, 36 + samples.length * 2, true); str(8, "WAVE");
  str(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  str(36, "data"); v.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    v.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  return buffer;
}

function showLevel(samples) {
  let peak = 0;
  if (samples) for (let i = 0; i < samples.length; i += 8) peak = Math.max(peak, Math.abs(samples[i]));
  $("level").firstElementChild.style.width = `${Math.min(100, peak * 140)}%`;
}

const talk = $("talk");
talk.addEventListener("pointerdown", (e) => { e.preventDefault(); talk.setPointerCapture(e.pointerId); recorder.start(); });
talk.addEventListener("pointerup", () => recorder.stop());
talk.addEventListener("pointercancel", () => recorder.stop());
const typing = () => ["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement?.tagName);
window.addEventListener("keydown", (e) => {
  if (e.code === "Space" && !e.repeat && inCall && !typing()) { e.preventDefault(); recorder.start(); }
});
window.addEventListener("keyup", (e) => {
  if (e.code === "Space" && !typing()) { e.preventDefault(); recorder.stop(); }
});

$("typed").onsubmit = (e) => {
  e.preventDefault();
  const text = $("typed-text").value.trim();
  if (!text || !inCall) return;
  stopPlayback(true);
  addBubble("retailer", text, "typed");
  $("typed-text").value = "";
  setBusy(true);
  send({ type: "text", text });
};

// ------------------------------------------------------------------------ operator view

document.querySelectorAll(".tab").forEach((tab) => (tab.onclick = () => {
  document.querySelectorAll(".tab").forEach((t) => {
    t.classList.toggle("active", t === tab);
    t.setAttribute("aria-selected", t === tab);
  });
  document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${tab.dataset.view}`));
  if (tab.dataset.view === "operator") loadOperator();
}));

function table(rows, cols, opts = {}) {
  if (!rows.length) return '<p class="muted small">none</p>';
  const head = cols.map(([, label, num]) => `<th${num ? ' class="num"' : ""}>${esc(label)}</th>`).join("");
  const body = rows.map((r, i) => `<tr${opts.click ? ` class="clickable" data-i="${i}"` : ""}>` +
    cols.map(([key, , num, fmt]) => `<td${num ? ' class="num"' : ""}>${fmt ? fmt(r[key], r) : esc(r[key])}</td>`).join("") + "</tr>").join("");
  return `<table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
}
const when = (v) => esc((v || "").replace("T", " ").slice(0, 16));
const badge = (v) => (v ? `<span class="badge ${esc(v)}">${esc(v)}</span>` : "");

async function loadOperator() {
  let d;
  try { d = await getJson("/api/operator"); } catch (err) { alert(err.message); return; }
  $("op-time").textContent = when(d.sim_time);
  $("op-outbox").textContent = `${d.outbox_pending} pending distributor export`;
  $("op-orders").innerHTML = table(d.orders, [
    ["confirmed_at", "When", false, when], ["retailer", "Retailer"],
    ["lines", "Lines", false, (ls) => ls.map((l) => `${esc(l.name)} × ${l.quantity}`).join("<br>")],
    ["total", "Total", true], ["assent_text", "Confirmed with"]]);
  $("op-sessions").innerHTML = table(d.sessions, [
    ["created_at", "Started", false, when], ["retailer", "Retailer"], ["mode", "Mode"],
    ["outcome", "Outcome", false, badge]], { click: true });
  $("op-sessions").querySelectorAll("tr.clickable").forEach((tr) =>
    (tr.onclick = () => showTranscript(d.sessions[Number(tr.dataset.i)])));
  $("op-callbacks").innerHTML = table(d.callbacks, [
    ["scheduled_at", "At", false, when], ["retailer", "Retailer"], ["status", "Status"], ["note", "Note"]]);
  $("op-tickets").innerHTML = table([
    ...d.complaints.map((c) => ({ id: c.complaint_id, who: c.retailer_id, what: `${c.category}: ${c.description}`, status: c.status, at: c.created_at })),
    ...d.escalations.map((e) => ({ id: e.escalation_id, who: e.retailer_id, what: `${e.reason}: ${e.summary}`, status: e.status, at: e.created_at })),
  ], [["at", "When", false, when], ["id", "Ticket"], ["who", "Retailer"], ["what", "Detail"], ["status", "Status"]]);
  $("op-insights").innerHTML = table(d.insights, [
    ["created_at", "When", false, when], ["retailer_id", "Retailer"], ["kind", "Kind"], ["text", "Said"]]);
  $("op-dnc").innerHTML = table(d.do_not_call, [["retailer_id", "Retailer"], ["name", "Name"]]);
  const lat = d.latency || {};
  const stages = [["stt_s", "Speech → text"], ["controller_s", "Understanding + rules"], ["tts_first_s", "First TTS segment"], ["first_audio_s", "First audio"], ["total_s", "Whole turn"]];
  $("op-latency").innerHTML = lat.turns
    ? table(stages.filter(([k]) => lat[k]).map(([k, label]) => ({ label, ...lat[k] })),
      [["label", "Stage"], ["median", "Median s", true], ["p95", "p95 s", true], ["max", "Max s", true], ["n", "n", true]])
    : '<p class="muted small">no voice turns yet</p>';
  $("op-audit").innerHTML = table(d.audit, [["at", "When", false, when], ["kind", "Kind"], ["action", "Action"], ["detail", "Detail"]]);
}

async function showTranscript(session) {
  const rows = await getJson(`/api/sessions/${encodeURIComponent(session.session_id)}/transcript`);
  $("td-title").textContent = `${session.retailer || ""} · ${session.mode} · ${session.outcome || "open"}`;
  $("td-body").innerHTML = rows.map((r) => `<li class="${esc(r.speaker)}">${esc(r.text)}</li>`).join("") ||
    '<li class="system">no turns</li>';
  $("transcript-dialog").showModal();
}

$("op-refresh").onclick = loadOperator;
$("op-time-set").onclick = async () => {
  const value = $("op-time-input").value;
  if (!value) return;
  try {
    await getJson("/api/admin/time", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ at: value }) });
    send({ type: "status" });
    loadOperator();
    loadPlan();
  } catch (err) { alert(err.message); }
};
$("op-reset").onclick = async () => {
  if (!confirm("Reset the demo data? All orders, callbacks, tickets and calls made in this demo are removed.")) return;
  try {
    await getJson("/api/admin/reset", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ confirm: true }) });
    clearCall();
    setInCall(false);
    loadOperator();
    loadPlan();
  } catch (err) { alert(err.message); }
};

// ------------------------------------------------------------------------ boot

connect();
loadPlan();
loadAccounts().catch(() => {});
