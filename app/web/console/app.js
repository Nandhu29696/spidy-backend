// SPIDY Compliance Desk console. Plain JS, no build step.
// This browser registers as one of the owner's devices: a non-extractable
// P-256 key (WebCrypto, kept in IndexedDB) signs every state-changing request
// exactly like the Android app's Keystore key does.
"use strict";

const API = "/api/v1";
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const state = { access: null, refresh: localStorage.getItem("spidy.refresh"), deviceId: localStorage.getItem("spidy.device"),
  keys: null, running: false, runStartedAt: null, seenEvents: new Set(), lastOverview: null };

// ------------------------------------------------------------------ key storage (IndexedDB)
function idb() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open("spidy", 1);
    req.onupgradeneeded = () => req.result.createObjectStore("keys");
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}
async function idbGet(k) { const db = await idb(); return new Promise((r) => { const q = db.transaction("keys").objectStore("keys").get(k); q.onsuccess = () => r(q.result); q.onerror = () => r(null); }); }
async function idbPut(k, v) { const db = await idb(); return new Promise((r) => { const t = db.transaction("keys", "readwrite"); t.objectStore("keys").put(v, k); t.oncomplete = r; }); }

const b64 = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf)));
const hex = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");

async function ensureKeys() {
  state.keys = await idbGet("identity");
  if (!state.keys) {
    state.keys = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, false, ["sign", "verify"]);
    await idbPut("identity", state.keys);
  }
}
async function publicPem() {
  const spki = await crypto.subtle.exportKey("spki", state.keys.publicKey);
  return `-----BEGIN PUBLIC KEY-----\n${b64(spki).match(/.{1,64}/g).join("\n")}\n-----END PUBLIC KEY-----\n`;
}

// ------------------------------------------------------------------ HTTP
async function signedHeaders(method, path, body) {
  const ts = Math.floor(Date.now() / 1000).toString();
  const nonce = b64(crypto.getRandomValues(new Uint8Array(18))).replace(/[+/=]/g, "x");
  const bodyHash = hex(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(body)));
  const signing = [method, path, bodyHash, ts, nonce].join("\n");
  const sig = await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, state.keys.privateKey, new TextEncoder().encode(signing));
  return { "X-Spidy-Device": state.deviceId, "X-Spidy-Timestamp": ts, "X-Spidy-Nonce": nonce, "X-Spidy-Signature": b64(sig) };
}

async function refreshTokens() {
  if (!state.refresh) return false;
  const r = await fetch(`${API}/auth/refresh`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ refresh_token: state.refresh }) });
  if (!r.ok) return false;
  const t = await r.json();
  state.access = t.access_token;
  if (t.refresh_token) { state.refresh = t.refresh_token; localStorage.setItem("spidy.refresh", t.refresh_token); }
  return true;
}

async function api(method, path, body, { signed = false, raw = false } = {}, retried = false) {
  const full = API + path;
  const text = body === undefined ? "" : JSON.stringify(body);
  const headers = { Authorization: `Bearer ${state.access}` };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (signed) Object.assign(headers, await signedHeaders(method, new URL(full, location.href).pathname, text));
  const r = await fetch(full, { method, headers, body: body === undefined ? undefined : text });
  if (r.status === 401 && !retried && (await refreshTokens())) return api(method, path, body, { signed, raw }, true);
  if (r.status === 401) { signOut(); throw new Error("Signed out"); }
  if (raw) return r;
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(data.detail || `HTTP ${r.status}`), { status: r.status });
  return data;
}

// ------------------------------------------------------------------ auth
async function signIn(email, password, create) {
  $("auth-error").textContent = "";
  try {
    await ensureKeys();
    if (create) {
      const s = await fetch(`${API}/auth/signup`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email, password }) });
      if (!s.ok && s.status !== 409) throw new Error((await s.json()).detail || "Sign-up failed");
    }
    const login = (deviceId) => fetch(`${API}/auth/login`, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(deviceId ? { email, password, device_id: deviceId } : { email, password }) });
    // Known device -> login bound to it (gets a refresh token). Unknown or
    // revoked -> plain login, then register this browser as a new device.
    let r = state.deviceId ? await login(state.deviceId) : null;
    if (!r || !r.ok) {
      r = await login(null);
      if (!r.ok) throw new Error("Email or password is wrong");
      state.access = (await r.json()).access_token;
      const d = await api("POST", "/devices", { name: "Desk console (browser)", platform: "web", identity_pubkey: await publicPem(), integrity_token: "web-console" });
      state.deviceId = d.device.id; localStorage.setItem("spidy.device", state.deviceId);
      state.access = d.access_token; state.refresh = d.refresh_token;
    } else {
      const t = await r.json();
      state.access = t.access_token; state.refresh = t.refresh_token;
    }
    localStorage.setItem("spidy.refresh", state.refresh);
    start();
  } catch (e) { $("auth-error").textContent = e.message; }
}
function signOut() {
  state.access = null; state.refresh = null; localStorage.removeItem("spidy.refresh");
  $("console").classList.add("hidden"); $("auth").classList.remove("hidden");
}

// ------------------------------------------------------------------ workflow graph
const NODES = {
  listener: { x: 70, y: 125, label: "Listener", sub: "intent in" },
  guardian: { x: 210, y: 125, label: "Guardian", sub: "policy check" },
  brain: { x: 360, y: 125, label: "SPIDY brain", sub: "Gemini plan" },
  planner: { x: 520, y: 45, label: "Planner", sub: "rules + dates" },
  reader: { x: 520, y: 125, label: "Reader", sub: "vision" },
  doer: { x: 520, y: 205, label: "Doer", sub: "tools" },
  gate: { x: 680, y: 125, label: "Approval gate", sub: "signed device" },
  reply: { x: 830, y: 125, label: "Outcome", sub: "reply + results" },
};
const EDGES = [["listener", "guardian"], ["guardian", "brain"], ["brain", "planner"], ["brain", "reader"], ["brain", "doer"],
  ["planner", "brain"], ["doer", "gate"], ["planner", "gate"], ["gate", "doer"], ["brain", "reply"], ["gate", "reply"], ["guardian", "reply"]];

function drawGraph() {
  const svg = $("graph");
  const edgeSvg = EDGES.map(([a, b]) => {
    const A = NODES[a], B = NODES[b];
    const mx = (A.x + B.x) / 2;
    return `<path id="e-${a}-${b}" class="edge" d="M${A.x} ${A.y} C ${mx} ${A.y}, ${mx} ${B.y}, ${B.x} ${B.y}"/>`;
  }).join("");
  const nodeSvg = Object.entries(NODES).map(([k, n]) =>
    `<g class="node" id="n-${k}"><rect x="${n.x - 60}" y="${n.y - 26}" width="120" height="52"/>` +
    `<text x="${n.x}" y="${n.y - 6}">${n.label}</text><text class="sub" x="${n.x}" y="${n.y + 12}">${n.sub}</text></g>`).join("");
  svg.innerHTML = edgeSvg + nodeSvg;
}
function resetGraph() { document.querySelectorAll(".node").forEach((n) => n.setAttribute("class", "node")); document.querySelectorAll(".edge").forEach((e) => e.setAttribute("class", "edge")); }
let lastNode = null;
function lightNode(key, mode = "active") {
  if (!NODES[key]) return;
  document.querySelectorAll(".node.active").forEach((n) => n.setAttribute("class", "node done"));
  $(`n-${key}`).setAttribute("class", `node ${mode}`);
  if (lastNode && lastNode !== key) { const e = $(`e-${lastNode}-${key}`); if (e) e.setAttribute("class", "edge lit"); }
  lastNode = key;
}
function nodeFor(ev) {
  if (ev.agent === "listener") return ["listener"];
  if (ev.agent === "guardian") {
    if (ev.kind === "refused" || ev.kind === "approval_rejected") return ["guardian", "blocked"];
    if (["approval_requested"].includes(ev.kind)) return ["gate", "waiting"];
    if (["approved", "declined"].includes(ev.kind)) return ["gate"];
    return ["guardian"];
  }
  if (ev.agent === "spidy") return ev.kind === "replied" ? ["reply"] : ["brain", ev.kind === "model_error" ? "blocked" : "active"];
  if (ev.agent === "planner") return ["planner"];
  if (ev.agent === "reader") return ["reader"];
  if (ev.agent === "doer") return ["doer"];
  return [null];
}

// ------------------------------------------------------------------ trace rendering
function stepHtml(ev) {
  const usage = ev.detail && ev.detail.usage;
  const meta = [ev.duration_ms != null ? `${ev.duration_ms} ms` : "", usage && usage.total_tokens ? `${usage.total_tokens} tok` : ""].filter(Boolean).join(" · ");
  const detail = ev.detail && Object.keys(ev.detail).length ? `<details><summary>details</summary><pre>${esc(JSON.stringify(ev.detail, null, 2))}</pre></details>` : "";
  return `<li class="step ${esc(ev.kind)}"><span class="agent ${esc(ev.agent)}">${esc(ev.agent)}</span><span class="title">${esc(ev.title)}</span><span class="meta">${esc(meta)}</span>${detail}</li>`;
}
function addTraceStep(ev) {
  if (state.seenEvents.has(ev.run_id + ":" + ev.seq)) return;
  state.seenEvents.add(ev.run_id + ":" + ev.seq);
  $("trace").insertAdjacentHTML("beforeend", stepHtml(ev));
  const [node, mode] = nodeFor(ev);
  if (node) lightNode(node, mode);
}

// ------------------------------------------------------------------ run a task
async function runTask(text) {
  if (state.running || !text.trim()) return;
  state.running = true; state.runStartedAt = new Date(Date.now() - 1500);
  $("trace").innerHTML = ""; state.seenEvents.clear(); resetGraph(); lastNode = null;
  $("reply").classList.add("hidden"); $("run-state").textContent = "running…"; $("trace-meta").textContent = "";
  lightNode("listener");
  const t0 = performance.now();
  const poll = setInterval(pollLive, 700);
  try {
    const res = await api("POST", "/agent/message", { text }, { signed: true });
    clearInterval(poll);
    res.trace.forEach(addTraceStep);
    $("reply-text").textContent = res.reply; $("reply").classList.remove("hidden");
    $("run-state").textContent = res.pending_action ? "waiting for your approval" : "done";
    $("trace-meta").textContent = `${Math.round(performance.now() - t0)} ms end to end · run ${String(res.run_id).slice(0, 8)}`;
    if (!res.pending_action) document.querySelectorAll(".node.active").forEach((n) => n.setAttribute("class", "node done"));
    speak(res.reply);
  } catch (e) {
    clearInterval(poll);
    $("reply-text").textContent = e.message; $("reply").classList.remove("hidden"); $("run-state").textContent = "failed";
  } finally {
    state.running = false;
    refreshAll();
  }
}
async function pollLive() {
  try {
    const events = await api("GET", "/compliance/activity?limit=30");
    events.filter((e) => new Date(e.created_at + (e.created_at.endsWith("Z") || e.created_at.includes("+") ? "" : "Z")) >= state.runStartedAt).forEach(addTraceStep);
  } catch { /* the final response still renders everything */ }
}

// ------------------------------------------------------------------ panels
async function loadOverview() {
  const o = await api("GET", "/compliance/overview");
  state.lastOverview = o;
  $("company-name").textContent = o.company ? o.company.name : "No company yet";
  $("synthetic-badge").classList.toggle("hidden", !(o.company && o.company.synthetic));
  $("seed").classList.toggle("hidden", !!o.company);
  $("team").innerHTML = o.employees.length ? o.employees.map((e) => `
    <div class="emp" data-name="${esc(e.employee)}">
      <div class="emp-head"><span><span class="emp-name">${esc(e.employee)}</span><br><span class="emp-role">${esc(e.role || "")}</span></span><span class="sev ${esc(e.severity)}">${esc(e.severity)}</span></div>
      <div class="docs">${e.documents.map((d) => `<span class="doc ${esc(d.status)}">${esc(d.label)} · ${d.days_left < 0 ? `${-d.days_left}d overdue` : `${d.days_left}d`}</span>`).join("")}</div>
    </div>`).join("") : `<p class="muted">No employees yet. Load the synthetic demo company to try SPIDY.</p>`;
  document.querySelectorAll(".emp").forEach((el) => el.onclick = () => runTask(`What should ${el.dataset.name} renew first, and why?`));
}

async function loadBriefing() {
  const b = await api("GET", "/compliance/briefing");
  $("briefing").classList.remove("hidden"); $("briefing-text").textContent = b.sentence;
}

function packHtml(args) {
  return `<ul>${(args.reminders || []).map((r) => `<li>Reminder: ${esc(r.title)} · ${esc(r.due_at.slice(0, 10))}</li>`).join("")}
    <li>Calendar file with ${(args.calendar_events || []).length} event(s)</li></ul>
    ${args.draft_message ? `<div class="draft"><b>Draft to ${esc(args.draft_message.to)} (not sent):</b><br>${esc(args.draft_message.text)}</div>` : ""}`;
}

async function loadActions() {
  const actions = await api("GET", "/compliance/actions");
  const pending = actions.filter((a) => a.status === "pending" && new Date(a.expires_at + (a.expires_at.includes("+") || a.expires_at.endsWith("Z") ? "" : "Z")) > new Date());
  $("pending-count").textContent = pending.length ? `${pending.length} waiting` : "";
  $("approvals").innerHTML = pending.length ? pending.map((a) => `
    <div class="approval">
      <h3>${esc(a.args.employee ? `Renewal pack · ${a.args.employee}` : a.tool_id)}</h3>
      <p class="muted">${esc(a.spoken_summary)}</p>
      ${a.args.reminders ? packHtml(a.args) : `<pre class="hash">${esc(JSON.stringify(a.args))}</pre>`}
      ${a.payload_hash ? `<p class="hash">Payload fingerprint (SHA-256): ${esc(a.payload_hash)}</p>` : ""}
      <p class="muted">Expires ${new Date(a.expires_at + (a.expires_at.includes("+") || a.expires_at.endsWith("Z") ? "" : "Z")).toLocaleTimeString()}</p>
      <div class="row"><button class="primary" data-approve="${a.id}" data-hash="${esc(a.payload_hash || "")}">Approve with this device</button><button class="danger" data-decline="${a.id}">Decline</button></div>
    </div>`).join("") : `<p class="muted">Nothing is waiting for approval.</p>`;
  document.querySelectorAll("[data-approve]").forEach((b) => b.onclick = () => decide(b.dataset.approve, true, b.dataset.hash));
  document.querySelectorAll("[data-decline]").forEach((b) => b.onclick = () => decide(b.dataset.decline, false));

  const done = actions.filter((a) => a.status === "executed" && a.result).slice(0, 5);
  $("results").innerHTML = done.length ? done.map((a) => {
    const draft = a.result.draft_message;
    return `<div class="result"><h3>Done · ${esc(a.args.employee || a.tool_id)}</h3>
      <ul><li>${(a.result.reminder_ids || []).length} reminder(s) created in SPIDY</li><li>Calendar file ready</li><li>Draft message ready (you send it)</li></ul>
      ${draft ? `<div class="draft">${esc(draft.text)}</div>` : ""}
      <div class="row"><button class="small" data-ics="${a.id}">Download .ics</button>
      ${draft ? `<a class="small" target="_blank" rel="noopener" href="https://wa.me/?text=${encodeURIComponent(draft.text)}"><button class="small">Open in WhatsApp</button></a><button class="small" data-copy="${esc(draft.text)}">Copy draft</button>` : ""}</div></div>`;
  }).join("") : `<p class="muted">Approved actions and their outputs appear here.</p>`;
  document.querySelectorAll("[data-ics]").forEach((b) => b.onclick = () => downloadIcs(b.dataset.ics));
  document.querySelectorAll("[data-copy]").forEach((b) => b.onclick = () => navigator.clipboard.writeText(b.dataset.copy));
}

async function decide(id, approve, hash) {
  try {
    if (approve) {
      const res = await api("POST", `/actions/${id}/authorize`, { payload_hash: hash || null }, { signed: true });
      (res.trace || []).forEach(addTraceStep);
      lightNode("reply");
      $("reply-text").textContent = res.result_spoken_hint || "Done."; $("reply").classList.remove("hidden");
      $("run-state").textContent = "done"; speak(res.result_spoken_hint);
    } else {
      await api("POST", `/actions/${id}/cancel`, {}, { signed: true });
      $("reply-text").textContent = "Declined. Nothing was done."; $("reply").classList.remove("hidden");
      $("run-state").textContent = "declined";
    }
  } catch (e) { alert(e.message); }
  refreshAll();
}

async function downloadIcs(id) {
  const r = await api("GET", `/compliance/actions/${id}/calendar.ics`, undefined, { raw: true });
  const url = URL.createObjectURL(await r.blob());
  Object.assign(document.createElement("a"), { href: url, download: `spidy-renewals-${id.slice(0, 8)}.ics` }).click();
  URL.revokeObjectURL(url);
}

async function loadAudit() {
  const events = await api("GET", "/compliance/activity?limit=200");
  $("audit").innerHTML = events.slice().reverse().map((e) => `<li><span class="t">${esc(new Date(e.created_at + (e.created_at.includes("+") || e.created_at.endsWith("Z") ? "" : "Z")).toLocaleTimeString())}</span><span class="agent">${esc(e.agent)}</span><span>${esc(e.kind)}</span><span>${esc(e.title)}</span></li>`).join("");
  const runs = new Set(events.filter((e) => e.agent === "listener").map((e) => e.run_id));
  const toolCalls = events.filter((e) => e.kind === "tool_result").length;
  const approvals = events.filter((e) => e.kind === "approved").length;
  const refusals = events.filter((e) => e.kind === "refused").length;
  const totals = events.filter((e) => e.kind === "replied" && e.detail && e.detail.total_ms != null).map((e) => e.detail.total_ms);
  const avg = totals.length ? Math.round(totals.reduce((a, b) => a + b, 0) / totals.length) : null;
  $("metrics").innerHTML = [
    [runs.size, "agent runs (recent)"], [toolCalls, "tool calls executed"], [approvals, "human approvals"],
    [refusals, "unsafe requests refused"], [avg != null ? `${(avg / 1000).toFixed(1)} s` : "–", "avg time per run"],
  ].map(([v, l]) => `<div class="metric"><b>${esc(v)}</b><span>${esc(l)}</span></div>`).join("");
}

async function refreshAll() {
  await Promise.allSettled([loadOverview(), loadActions(), loadAudit()]);
}

// ------------------------------------------------------------------ document scan (Reader agent)
async function shrinkImage(file) {
  // Re-encode to JPEG, longest side <= 1600 px: smaller upload, same legibility.
  const img = await createImageBitmap(file);
  const scale = Math.min(1, 1600 / Math.max(img.width, img.height));
  const canvas = Object.assign(document.createElement("canvas"), { width: Math.round(img.width * scale), height: Math.round(img.height * scale) });
  canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
  const dataUrl = canvas.toDataURL("image/jpeg", 0.9);
  return { dataUrl, base64: dataUrl.split(",")[1] };
}

async function scanDocument(file) {
  const box = $("scan-result");
  box.classList.remove("hidden");
  box.innerHTML = `<div class="scan-card">Reader is reading the document…</div>`;
  state.runStartedAt = new Date(Date.now() - 1500); $("trace").innerHTML = ""; state.seenEvents.clear(); resetGraph(); lastNode = null;
  lightNode("reader");
  try {
    const { dataUrl, base64 } = await shrinkImage(file);
    const r = await api("POST", "/compliance/documents/extract", { image_base64: base64, mime_type: "image/jpeg" }, { signed: true });
    const events = await api("GET", `/compliance/activity?run_id=${r.run_id}`);
    events.forEach(addTraceStep);
    const employees = (state.lastOverview && state.lastOverview.employees) || [];
    const match = employees.find((e) => r.full_name && e.employee.toLowerCase() === r.full_name.toLowerCase());
    if (r.status !== "ok") {
      box.innerHTML = `<div class="scan-card retake"><img src="${dataUrl}" alt=""><b>Retake needed</b><br>${esc(r.advice || "Please take the photo again.")}<br><span class="muted">Issues: ${esc((r.issues || []).join(", "))}</span></div>`;
      $("run-state").textContent = "retake requested";
      return;
    }
    $("run-state").textContent = "read; waiting for your confirmation";
    box.innerHTML = `<div class="scan-card"><img src="${dataUrl}" alt="">
      <b>Read with confidence ${esc(r.confidence)}</b> <span class="muted">${esc((r.issues || []).join(", "))}</span>
      <label>Employee <select id="scan-emp">${employees.map((e) => `<option value="${esc(e.id)}" ${match && match.id === e.id ? "selected" : ""}>${esc(e.employee)}</option>`).join("")}<option value="__new" ${match ? "" : "selected"}>New employee: ${esc(r.full_name || "")}</option></select></label>
      <label>Name on document <input id="scan-name" value="${esc(r.full_name || "")}"></label>
      <label>Document type <select id="scan-type">${["passport", "residence_visa", "emirates_id"].map((t) => `<option ${t === r.doc_type ? "selected" : ""}>${t}</option>`).join("")}</select></label>
      <label>Number <input id="scan-number" value="${esc(r.document_number || "")}"></label>
      <label>Issue date <input id="scan-issue" type="date" value="${esc(r.issue_date || "")}"></label>
      <label>Expiry date <input id="scan-expiry" type="date" value="${esc(r.expiry_date || "")}"></label>
      <div class="row"><button class="primary" id="scan-save">Confirm and save</button><button class="ghost" id="scan-cancel">Discard</button></div></div>`;
    $("scan-cancel").onclick = () => box.classList.add("hidden");
    $("scan-save").onclick = async () => {
      const emp = $("scan-emp").value;
      const body = { doc_type: $("scan-type").value, number: $("scan-number").value || null, issue_date: $("scan-issue").value || null,
        expiry_date: $("scan-expiry").value, source: "scan" };
      if (emp === "__new") body.employee_name = $("scan-name").value; else body.employee_id = emp;
      try {
        const saved = await api("POST", "/compliance/documents", body, { signed: true });
        box.innerHTML = `<div class="scan-card">Saved ${esc(saved.employee)}'s ${esc(body.doc_type.replace("_", " "))}. SPIDY will plan from it.</div>`;
        refreshAll();
      } catch (e) { alert(e.message); }
    };
  } catch (e) {
    box.innerHTML = `<div class="scan-card retake">${esc(e.message)}</div>`;
  }
}

// ------------------------------------------------------------------ voice (browser built-ins, optional)
function speak(text) {
  if (!text || !("speechSynthesis" in window) || localStorage.getItem("spidy.voice") !== "on") return;
  speechSynthesis.cancel(); speechSynthesis.speak(new SpeechSynthesisUtterance(text));
}
function setupMic() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) return;
  const mic = $("mic"); mic.classList.remove("hidden");
  mic.onclick = () => {
    const rec = new SR(); rec.lang = "en-GB"; rec.interimResults = false;
    mic.classList.add("live");
    rec.onresult = (e) => { const t = e.results[0][0].transcript; $("command-input").value = t; runTask(t); };
    rec.onend = () => mic.classList.remove("live");
    rec.start();
  };
}

// ------------------------------------------------------------------ boot
const SUGGESTIONS = ["What needs my attention today?", "Sort out Aisha's renewals for me", "What should Aisha renew first, and why?", "Pay Rohan's Emirates ID fine"];

async function start() {
  $("auth").classList.add("hidden"); $("console").classList.remove("hidden");
  $("device-label").textContent = `signed device ${String(state.deviceId).slice(0, 8)}`;
  drawGraph();
  $("suggestions").innerHTML = SUGGESTIONS.map((s) => `<button class="chip" type="button">${esc(s)}</button>`).join("");
  document.querySelectorAll(".chip").forEach((c) => c.onclick = () => { $("command-input").value = c.textContent; runTask(c.textContent); });
  await refreshAll();
  loadBriefing().catch(() => {});
  setInterval(() => { if (!state.running) Promise.allSettled([loadActions(), loadAudit()]); }, 5000);
}

$("auth-form").onsubmit = (e) => { e.preventDefault(); signIn($("auth-email").value, $("auth-password").value, false); };
$("auth-signup").onclick = () => signIn($("auth-email").value, $("auth-password").value, true);
$("command").onsubmit = (e) => { e.preventDefault(); runTask($("command-input").value); };
$("sign-out").onclick = signOut;
$("seed").onclick = async () => { await api("POST", "/compliance/demo/seed", {}, { signed: true }); await refreshAll(); loadBriefing(); };
setupMic();
$("scan-file").onchange = (e) => { const f = e.target.files[0]; if (f) scanDocument(f); e.target.value = ""; };

(async () => {
  await ensureKeys().catch(() => {});
  if (state.refresh && state.deviceId && (await refreshTokens())) start();
  else $("auth").classList.remove("hidden");
})();
