const fragment = new URLSearchParams(location.hash.slice(1)).get("token");
if (fragment) { sessionStorage.setItem("token", fragment); history.replaceState(null, "", location.pathname); }
const TOKEN = sessionStorage.getItem("token") || "";
const $ = (id) => document.getElementById(id);

// Text always enters the document as text, never as HTML: logs and scripts may contain any characters.
function h(tag, props = {}, ...children) {
  const svg = ["svg", "path", "rect", "circle", "line", "text", "g", "polyline"].includes(tag);
  const el = svg ? document.createElementNS("http://www.w3.org/2000/svg", tag) : document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "value") el.value = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...children.flat(9).filter((c) => c != null && c !== false));
  return el;
}
const badge = (text, kind = "") => h("span", { class: `badge ${kind}` }, text);
const card = (title, ...c) => h("section", { class: "card" }, title && h("h3", {}, title), ...c);
const table = (head, rows) => h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, head.map((x) => h("th", {}, x)))), h("tbody", {}, rows)));
const cell = (...c) => h("td", {}, ...c), num = (c) => h("td", { class: "num" }, c), mono = (c) => h("span", { class: "mono" }, c);
const fmt = (v) => typeof v === "number" ? v.toLocaleString("en-GB", { maximumFractionDigits: 3 }) : v ?? "–";
const clock = (t) => { const d = new Date(t * 1000); return d.toLocaleTimeString("en-GB") + "." + String(d.getMilliseconds()).padStart(3, "0"); };
const hex = (id, ext) => "0x" + id.toString(16).toUpperCase().padStart(ext ? 8 : 3, "0");
const STATUS = { source_verified: ["source", "ok"], bench_verified: ["bench", "ok"], inferred: ["inferred", "warn"], hypothesis: ["hypothesis", "warn"], refuted: ["refuted", "bad"], simulated: ["simulated", "info"], unknown: ["open", ""] };
const evidence = (s) => badge(...(STATUS[s] || STATUS.unknown));
const who = (a) => a === "human" ? "You" : a.replace("agent:", "Agent ");

let toastTimer;
function toast(text) { $("toast").textContent = text; $("toast").classList.add("show"); clearTimeout(toastTimer); toastTimer = setTimeout(() => $("toast").classList.remove("show"), 5000); }
async function api(method, path, body) {
  const r = await fetch("/api" + path, { method, headers: { "X-Token": TOKEN, ...(body && { "Content-Type": "application/json" }) }, body: body && JSON.stringify(body) });
  if (path.endsWith("/csv") && r.ok) return r.blob();
  const data = await r.json().catch(() => null);
  if (!r.ok) throw new Error(typeof data?.detail === "string" ? data.detail : `Error ${r.status}`);
  return data;
}
const guard = (fn) => async (e) => { const b = e?.currentTarget; if (b?.tagName === "BUTTON") b.disabled = true; try { await fn(e); } catch (x) { toast(x.message); } finally { if (b?.tagName === "BUTTON") b.disabled = false; } };
function ask(title, text, action, run, danger = false) {
  const d = $("dialog");
  d.replaceChildren(h("h2", {}, title), h("p", {}, text), h("div", { class: "row end" }, h("button", { onclick: () => d.close() }, "Cancel"),
    h("button", { class: danger ? "danger" : "primary", onclick: guard(async () => { d.close(); await run(); }) }, action)));
  d.showModal();
}

let live = null, defs = null, view = sessionStorage.view || "start", sub = "Measurements", sessionId = null, dbcRev = null, script = null, lastLoop = "";
const answers = [];
const state = () => live.state;

// Start: the way from the cable to the fault memory --------------------------
const ACCESS = { listen: ["Listen only", "No frame is sent."], read: ["Read only", "Only UDS services that read. Writing is refused, even by mistake."], full: ["Full access", "Emulator, control and output tests. Writing UDS services ask first."] };
let ports = [], busy = "", chosen = {}, seconds = 5;
async function connect(profile, port, mode) {
  live.state = await api("POST", "/connect", { profile, port: port || null, mode });
  dbcRev = script = sessionId = null; answers.length = 0;
}
// One long step at a time. The button says what is happening, a failure is shown and the page stays usable.
const step = (name, run) => async () => { if (busy) return; busy = name; render(); try { await run(); } catch (e) { toast(e.message); } finally { busy = ""; await reload(); } };
function changeAccess(mode) {
  const s = state(), run = step("access", () => connect(s.profile, s.port, mode));
  if (mode === "full" && !s.simulated) ask("Allow full access?", "The emulator may then send messages to the ECU. Only on an isolated test bench, never on a vehicle.", "Allow", run, true); else run();
}
function accessNote(need, what) {
  const s = state(); if (s.mode === need || s.mode === "full") return null;
  return h("section", { class: "card note" }, h("div", { class: "row" }, h("span", { style: "flex:1" }, h("b", {}, ACCESS[s.mode][0] + ". "), what), h("button", { onclick: () => changeAccess(need) }, need === "read" ? "Allow reading" : "Allow full access")));
}
async function start() {
  ports = await api("GET", "/ports");
  const s = state(), b = s.bench, listened = b.listen, read = b.read, real = !s.simulated, found = ports.filter((p) => p.can);
  const wish = chosen.port ?? s.port ?? (s.picked ? "" : found[0]?.port ?? "");
  // a fictional ECU has made-up CAN IDs, so it is never offered on a real bus
  const usable = Object.entries(s.profiles).filter(([id]) => !wish || !s.fictional.includes(id)), want = chosen.profile ?? s.profile;
  const ecu = usable.some(([id]) => id === want) ? want : usable[0]?.[0];
  const profile = h("select", { "aria-label": "ECU", onchange: () => { chosen.profile = profile.value; render(); } }, usable.map(([id, name]) => h("option", { value: id, selected: id === ecu }, name)));
  const port = h("select", { "aria-label": "Adapter", onchange: () => { chosen.port = port.value; render(); } }, h("option", { value: "" }, "Virtual ECU (practise)"), ports.map((p) => h("option", { value: p.port, selected: p.port === wish }, `${p.text} (${p.port})`)));
  const connected = ecu === s.profile && (wish || null) === s.port && !s.adapter_error;
  const now = busy ? 0 : !connected ? 1 : !listened ? 2 : !read?.identify.reachable ? 3 : 4;
  const card4 = (n, title, state, ...body) => h("section", { class: `card step ${n === now ? "current" : ""}`, "aria-current": n === now && "step" }, h("div", { class: "row" }, h("span", { class: `dot ${state ? "done" : ""}`, "aria-hidden": "true" }, state ? "✓" : n), h("h3", { style: "flex:1;margin:0" }, title), state), h("div", { class: "step-body" }, body));
  const button = (n, name, label, waiting, run) => h("button", { class: n === now && "primary", disabled: Boolean(busy) || !ecu || (n > 1 && !connected), onclick: step(name, run) }, busy === name ? waiting : label);
  const secs = h("input", { type: "number", min: 1, max: 60, value: seconds, "aria-label": "Seconds to listen", style: "width:72px", onchange: () => { seconds = Math.min(60, Math.max(1, Number(secs.value) || 5)); } });
  const go = (label, v, t) => h("button", { onclick: () => { view = v; if (t) sub = t; $("content").scrollTop = 0; render(); } }, label);
  const i = read?.identify, d = read?.dtcs, active = d?.dtcs?.filter((x) => x.active).length, missing = d?.dtcs?.filter((x) => x.active && x.message_id) || [];
  return [
    card4(1, "Connect", connected && badge(real ? "real bus" : "virtual ECU", real ? "ok" : "info"),
      h("div", { class: "row fields" }, h("label", {}, "ECU", profile), h("label", {}, "Adapter", port), button(1, "connect", connected ? "Reconnect" : wish ? "Connect, listen only" : "Connect", "Connecting …", async () => { await connect(profile.value, port.value, port.value ? "listen" : "full"); chosen = {}; watch = { ...watch, run: null, first: null, last: null, error: null, t: 0 }; })),
      !ecu && h("p", {}, "No profile for a real ECU yet. The README explains how to add one."),
      !found.length && h("p", { class: "muted small" }, "No CANable found. Plug it in and open this page again, or practise with the virtual ECU."),
      wish && h("details", {}, h("summary", {}, "Check before connecting"), h("ul", {}, ["The ECU is on an isolated bench, not in a vehicle.", "Supply from a bench power supply with current limit, common ground with the CANable.", "CAN high to CAN high, CAN low to CAN low. With power off, 60 ohm between them (120 ohm at both ends).", `Bit rate of this profile: ${(s.transport.bitrate || 500000) / 1000} kbit/s.`].map((x) => h("li", {}, x)))),
      s.adapter_error && h("p", {}, badge(s.adapter_error, "bad")), connected && s.adapter_note && h("p", { class: "muted small" }, s.adapter_note + ".")),
    card4(2, "Listen", listened && badge(`${fmt(listened.frames)} frames`, listened.frames ? "ok" : "warn"), h("p", { class: "muted" }, "Collects what the ECU sends on its own. The app sends no frame."),
      h("div", { class: "row" }, button(2, "listen", listened ? "Listen again" : "Listen", `Listening for ${seconds} s …`, async () => { await api("POST", "/bench-check", { seconds, read: false }); }), secs, " seconds"),
      listened?.hint && h("p", {}, listened.hint),
      listened?.expected.length > 0 && [h("p", {}, badge(`${listened.expected.filter((e) => e.seen).length} of ${listened.expected.length} known messages`, listened.expected.every((e) => e.seen) ? "ok" : "warn"), " ", listened.expected.map((e) => `${e.id} ${e.seen ? "seen" : "missing"}`).join(", ")), h("p", { class: "muted small" }, s.tips.listen)],
      listened?.messages.length > 0 && table(["ID", "Name in DBC", "Cycle", "Count"], listened.messages.map((m) => h("tr", {}, cell(mono(hex(m.id, m.ext))), cell(m.name || h("span", { class: "muted" }, "unknown")), num(m.period_ms ? fmt(m.period_ms) + " ms" : "–"), num(fmt(m.count)))))),
    card4(3, "Identify and read faults", i && badge(i.variant ? "variant found" : i.reachable ? "variant open" : "no answer", i.variant ? "ok" : "warn"),
      h("p", { class: "muted" }, `Asks on ${s.transport.request_id} for identification and trouble codes. Only reading services are possible, nothing is written.`),
      button(3, "read", s.mode === "listen" ? "Allow reading and read" : read ? "Read again" : "Read ECU", "Reading …", async () => { if (s.mode === "listen") await connect(s.profile, s.port, "read"); await api("POST", "/bench-check", { seconds: 0 }); }),
      i && [h("p", {}, i.variant && [h("b", {}, i.variant), " "], read.simulated && evidence("simulated"), " ", i.hint), table(["Identifier", "Answer"], i.answers.map((a) => h("tr", {}, cell(a.name || "–", " ", h("small", { class: "muted mono" }, a.did)), cell(a.result === "positive" ? [a.value || h("span", { class: "muted" }, "empty"), a.fields?.map((f) => h("div", { class: "small muted" }, `${f.name}: ${f.value}`))] : h("span", { class: "muted" }, a.text))))), s.tips.identify && h("p", { class: "muted small" }, s.tips.identify)],
      missing.length > 0 && h("p", {}, h("b", {}, `The ECU misses ${missing.length} message${missing.length === 1 ? "" : "s"}. `), "Send them on the Control page and watch the faults change. ", go("Control signals", "control")),
      d && [h("h4", {}, d.dtcs ? `${d.dtcs.length} trouble code${d.dtcs.length === 1 ? "" : "s"}, ${active} active` : `Fault memory: ${d.text}`), d.dtcs?.map(dtcView)],
      read?.findings.length > 0 && h("p", { class: "muted small" }, `Logged with source as ${read.findings.join(", ")}. `, go("Open findings", "findings"))),
    card4(4, "Go on", null, h("p", { class: "muted" }, "What this connection may do. You can change it at any time."),
      h("div", { class: "row choice" }, Object.entries(ACCESS).map(([m, [label]]) => h("button", { class: m === s.mode && "active", "aria-pressed": String(m === s.mode), disabled: Boolean(busy) || !connected, onclick: () => m !== s.mode && changeAccess(m) }, label))), h("p", { class: "small" }, ACCESS[s.mode][1]),
      h("label", { class: "row" }, "Variant ", (() => { const v = h("select", { onchange: guard(async () => { await api("POST", "/variant/" + v.value); await reload(); }) }, s.variants.map((x) => h("option", { value: x.id, selected: x.id === s.variant }, x.name))); return v; })()),
      h("div", { class: "row", style: "margin-top:12px" }, go("Read measurements", "diagnostics", "Measurements"), go("Control signals", "control"), go("Run a script", "loop")))];
}

const dtcView = (d) => h("div", { class: "item" }, h("div", {}, h("b", {}, d.sae || d.code), " ", d.text || "No definition", h("br"), h("small", { class: "muted mono" }, `${d.code} · Status 0x${d.status.toString(16).toUpperCase().padStart(2, "0")}`)), badge(d.active ? "active" : "stored", d.active ? "bad" : "warn"));
// Diagnostics ------------------------------------------------------------------
async function uds(request, confirmed = false) {
  const r = await api("POST", "/uds", { request, confirmed });
  if (r.result === "approval_required") throw new Error("This service needs a confirmation");
  answers.unshift(r); answers.length = Math.min(answers.length, 30);
  if (view === "diagnostics") render();
  return r;
}
function answerView(r) {
  return h("div", { class: "item" }, h("div", {},
    h("small", { class: "muted" }, `${clock(r.t)} · ${who(r.actor)} · ${fmt(r.ms)} ms${r.name ? " · " + r.name : ""} `, r.simulated && evidence("simulated")),
    r.result !== "positive" && h("div", {}, badge(r.result === "timeout" ? "No response" : "Rejected", "bad"), " ", r.text),
    (r.fields || []).map((f) => h("div", {}, h("span", { class: "muted small" }, f.name), h("div", {}, h("span", { class: f.raw === f.value ? "mono" : "big" }, f.label ?? fmt(f.value)), " ", f.unit, " ", f.error && badge(f.error, "bad"), " ", evidence(f.status)))),
    r.dtcs && (r.dtcs.length ? r.dtcs.map(dtcView) : h("p", {}, "No trouble code stored.")),
    h("div", { class: "mono muted" }, "→ " + r.request), h("div", { class: "mono" }, "← " + (r.response || "none"))));
}
function diagnostics() {
  const groups = { Measurements: [], Identification: [], "Fault memory": null, "Output tests": null, Coding: [], Raw: null };
  for (const d of defs.dids) (groups[d.group] || groups.Measurements).push(d);
  const read = (d) => "22" + d.id.slice(2).padStart(4, "0");
  const confirm = (title, text, request, label) => ask(title, text, label, () => uds(request, true), true);
  const locked = state().mode !== "full", mute = state().mode === "listen";
  let body;
  if (groups[sub]) body = card(null, h("div", { class: "row" }, h("h3", { style: "flex:1;margin:0" }, `${groups[sub].length} identifier(s)`),
    h("button", { disabled: mute, onclick: guard(async () => { for (const d of groups[sub]) await uds(read(d)); }) }, "Read all")),
    groups[sub].map((d) => h("div", { class: "item" }, h("div", {}, d.name, " ", evidence(d.status), h("br"), h("small", { class: "muted mono" }, "DID " + d.id)),
      h("button", { disabled: mute, onclick: guard(() => uds(read(d))) }, "Read"),
      sub === "Coding" && d.writable && h("button", { class: "danger", disabled: locked, onclick: () => { const v = prompt(`New value for ${d.name} as hex`); if (v) confirm("Write coding", `${d.name} (${d.id}) will be set to ${v}. Read the old value first.${d.warning ? " Warning: " + d.warning : ""}`, "2E" + d.id.slice(2) + v, "Write"); } }, "Write"))));
  else if (sub === "Fault memory") body = card("Fault memory", h("div", { class: "row" }, h("button", { class: "primary", disabled: mute, onclick: guard(() => uds("1902FF")) }, "Read"),
    h("button", { class: "danger", disabled: locked, onclick: () => confirm("Clear fault memory", "All entries and their environment data will be lost in the ECU.", "14FFFFFF", "Clear") }, "Clear")),
    h("h4", {}, `${defs.dtcs.length} known trouble codes of this variant`), table(["Code", "Meaning", "Evidence"], defs.dtcs.map((d) => h("tr", {}, cell(mono(d.sae || d.wire || "–")), cell(d.text || "–"), cell(evidence(d.status))))));
  else if (sub === "Output tests") body = card("Output tests and routines", h("p", { class: "muted" }, "Every start is confirmed individually."), defs.routines.length ? defs.routines.map((r) => h("div", { class: "item" }, h("div", {}, r.name, " ", evidence(r.status), h("br"), h("small", { class: "muted mono" }, r.id)),
    r.actions.map((a) => h("button", { disabled: a.blocked || locked, title: a.blocked ? "Part of flash programming, blocked" : "", onclick: () => {
      const extra = a.fields.length ? prompt(`${a.label}: parameters as hex\n` + a.fields.map((f) => `${f.name} (${f.length ? f.length + " bit" : "variable"}${f.unit ? ", " + f.unit : ""})`).join("\n")) : "";
      if (extra != null) confirm(r.name, `${a.label}: send ${a.request} ${extra}?`, (a.request + extra).replace(/\s/g, ""), "Send"); } }, a.label)))) : "No routines in this variant.");
  else { const input = h("input", { class: "mono", placeholder: "22 F1 9E", "aria-label": "UDS request as hex", style: "flex:1" });
    body = card("Raw UDS request", h("div", { class: "row" }, input, h("button", { class: "primary", disabled: mute, onclick: guard(() => { const v = input.value.replace(/\s/g, "").toUpperCase(); if (!/^([0-9A-F]{2})+$/.test(v)) throw new Error("Please enter complete hex bytes"); return /^(22|19|3E|10)/.test(v) ? uds(v) : confirm("Send writing service", v, v, "Send"); }) }, "Send")), h("p", { class: "muted small" }, "Security access and programming are blocked.")); }
  return [h("div", { class: "tabs" }, Object.keys(groups).map((g) => h("button", { class: g === sub && "active", "aria-pressed": String(g === sub), onclick: () => { sub = g; render(); } }, g))), accessNote(["Output tests", "Coding"].includes(sub) ? "full" : "read", ["Output tests", "Coding"].includes(sub) ? "Output tests and writing are locked." : "Reading is locked."),
    h("div", { class: "cols" }, h("div", {}, body), card("Responses", answers.length ? answers.map(answerView) : h("p", { class: "muted" }, "Nothing read yet.")))];
}

// Control: change something, see what the ECU makes of it, keep the observation ---------
let base = null, filter = "", controls = [], signals = null, picked = null, watch = { run: null, first: null, last: null, busy: false, on: true };
const queued = {}; let sending = false;
const UNITS = { KiloMeterPerHour: "km/h", MinutInver: "rpm", NewtoMeter: "Nm", PerCent: "%", PerCentPerSecon: "%/s", KiloWatt: "kW", MilliBar: "mbar", MeterPerSeconSquar: "m/s²", Secon: "s", Liter: "l", DegreCelsi: "°C", Volt: "V", Amper: "A" };
const unit = (u) => (u || "").replace(/^Unit_/, "").replace(/^.*$/, (x) => UNITS[x] || x);
const pinKey = () => "pins." + state().profile;
const pins = () => JSON.parse(localStorage[pinKey()] || "null") || signals.suggested;
// While a slider moves, only the newest value per signal is sent.
async function setSignal(key, value) {
  queued[key] = value;
  if (sending) return;
  sending = true;
  try { while (Object.keys(queued).length) { const values = { ...queued }; for (const k in values) delete queued[k]; const r = await api("POST", "/signals", { values }); if (r.not_sent_by_this_run.length) toast(`This run does not send ${r.not_sent_by_this_run.join(", ")}`); } }
  catch (e) { toast(e.message); } finally { sending = false; }
}
const sendMessages = (sending) => api("POST", "/messages", { sending });
function signalRow(m, s, pinnedCard) {
  const key = `${m.name}.${s.name}`, now = h("output", { class: "now" }), auto = h("button", { onclick: () => setSignal(key, null) }, "Release"), options = Object.entries(s.choices), physical = (v) => Number(v) * (s.factor || 1) + s.offset;
  const isPinned = pins().includes(key), star = h("button", { class: "star", "aria-pressed": String(isPinned), "aria-label": `${isPinned ? "Unpin" : "Pin"} ${key}`, title: isPinned ? "Unpin" : "Pin to the top", onclick: () => { localStorage[pinKey()] = JSON.stringify(isPinned ? pins().filter((x) => x !== key) : [...pins(), key]); render(); } }, isPinned ? "★" : "☆");
  // A few named values on a wide signal are special cases such as "Init" or "Error". Those signals still need a slider.
  const named = s.length <= 4 || options.length >= 2 ** s.length / 2;
  let input, show;
  if (named && options.length && options.length <= 6 || s.length === 1) {
    const list = options.length ? options : [["0", "Off"], ["1", "On"]], buttons = list.map(([v, t]) => h("button", { onclick: () => setSignal(key, Number(v) * (s.factor || 1) + s.offset) }, t));
    input = h("div", { class: "row choice" }, buttons);
    show = (v) => buttons.forEach((b, i) => { const on = v != null && Math.abs(Number(list[i][0]) * (s.factor || 1) + s.offset - v) < 1e-9; b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on)); });
  } else if (named && options.length) {
    input = h("select", { "aria-label": key, onchange: () => setSignal(key, Number(input.value)) }, options.map(([v, t]) => h("option", { value: Number(v) * (s.factor || 1) + s.offset }, `${v} ${t}`)));
    show = (v) => { if (v != null && document.activeElement !== input) input.value = v; };
  } else {
    const step = Math.max(Math.abs(s.factor), 1e-6), range = h("input", { type: "range", min: s.min, max: s.max, step, "aria-label": key, oninput: () => { box.value = range.value; setSignal(key, Number(range.value)); } });
    const box = h("input", { type: "number", min: s.min, max: s.max, step: "any", "aria-label": `${key} value`, onchange: () => { if (box.value !== "") { range.value = box.value; setSignal(key, Number(box.value)); } } });
    input = h("div", {}, h("div", { class: "slide" }, range, box), options.length > 0 && h("div", { class: "row special" }, options.slice(0, 6).map(([v, t]) => h("button", { onclick: () => setSignal(key, physical(v)) }, t))));
    show = (v) => { if (![range, box].includes(document.activeElement)) range.value = box.value = Number((v ?? Math.min(Math.max(0, s.min), s.max)).toFixed(4)); };
  }
  controls.push(() => {
    const run = state().loop, active = run?.state === "running", override = active ? run.overrides[key] : undefined, sent = live.sent?.[key], muted = active && run.muted.includes(m.name), read = active && !muted && run.checks.find((c) => c.signal === key);
    auto.disabled = override === undefined; input.toggleAttribute("inert", !active || muted); row.classList.toggle("manual", override !== undefined);
    show(override ?? sent);
    now.replaceChildren(muted ? "off" : active && sent != null ? `${fmt(sent)} ${unit(s.unit)}` : "–", ...(read ? [h("br"), h("small", { class: "muted" }, `UDS ${fmt(read.read)} `), badge(read.ok ? "match" : "deviates", read.ok ? "ok" : "bad")] : []));
  });
  const row = h("div", { class: "signal", title: s.comment || "" }, h("div", { class: "name" }, star, h("div", {}, s.name, h("br"), h("small", { class: "muted" }, pinnedCard ? `${m.name} · ` : "", `${fmt(s.min)} to ${fmt(s.max)} ${unit(s.unit)}`))), input, now, auto);
  return row;
}
function messageCard(m, l, open) {
  const box = h("input", { type: "checkbox", role: "switch", "aria-label": `Send ${m.name}`, onclick: (e) => e.stopPropagation(), onchange: guard(() => sendMessages({ [m.name]: box.checked })) }), hint = h("span", { class: "small muted" });
  controls.push(() => { const run = state().loop, active = run?.state === "running", on = active && !run.muted.includes(m.name); box.disabled = !active; if (document.activeElement !== box || on !== box.checked) box.checked = on; hint.textContent = !active ? "not running" : on ? "sending" : "off"; });
  return h("details", { class: "card", id: "msg-" + m.name, open }, h("summary", {}, h("span", { class: "row", style: "display:inline-flex;width:calc(100% - 20px)" }, h("span", { style: "flex:1" }, h("b", {}, m.name), " ", mono(hex(m.id, m.ext)), h("span", { class: "muted small" }, ` ${m.cycle_ms ? m.cycle_ms + " ms · " : ""}${l.length} signal${l.length === 1 ? "" : "s"}`)), hint, box)), l.map((s) => signalRow(m, s)));
}
const plain = (m) => m.signals.filter((s) => !/_(BZ|CRC)$/.test(s.name));
async function control() {
  const run = state().loop, rev = run?.state === "running" ? run.dbc_rev : null, q = filter.toLowerCase();
  const base0 = localStorage["base." + state().profile]; base = base0 || null;
  signals = await api("GET", "/signals" + (rev ? `?rev=${rev}` : "")); controls = [];
  const search = h("input", { type: "search", placeholder: "Find a signal or message", "aria-label": "Find a signal or message", value: filter, onchange: () => { filter = search.value.trim(); picked = null; render(); } });
  const all = signals.messages.map((m) => [m, plain(m)]).filter(([, l]) => l.length), shown = all.map(([m, l]) => [m, m.name.toLowerCase().includes(q) ? l : l.filter((s) => s.name.toLowerCase().includes(q))]).filter(([, l]) => l.length);
  const pinned = pins().map((key) => { const [m] = all.find(([m]) => key.startsWith(m.name + ".")) || [], s = m?.signals.find((x) => `${m.name}.${x.name}` === key); return s && [m, s]; }).filter(Boolean);
  const own = await api("GET", "/scripts"), scripts = own.some((x) => x.name === "manual") ? own : [{ name: "manual" }, ...own], chosenRun = [base, state().default_run, "manual"].find((n) => scripts.some((x) => x.name === n));
  const source = h("select", { "aria-label": "Basis for the other signals", id: "ctrl-base", onchange: () => { base = source.value; localStorage["base." + state().profile] = base; } }, scripts.map((x) => h("option", { selected: x.name === chosenRun }, x.name)));
  const every = (on) => guard(() => sendMessages(Object.fromEntries(all.map(([m]) => [m.name, on]))));
  setTimeout(updateControls);
  return [accessNote("full", "Signals cannot be sent."),
    card(null, h("div", { class: "row" }, h("span", { id: "ctrl-state", style: "flex:1" }), source,
      h("button", { class: "primary", id: "ctrl-start", onclick: guard(async () => { await api("POST", "/loop", { script: source.value, note: "Manual control" }); live.state = await api("GET", "/state"); render(); }) }, "Start sending"),
      h("button", { class: "danger", id: "ctrl-stop", onclick: guard(() => api("DELETE", "/loop")) }, "Stop"), h("button", { onclick: noteObservation }, "Note observation")), state().tips.control && h("p", { class: "muted small", style: "margin:8px 0 0" }, state().tips.control)),
    h("div", { class: "cols control" }, h("div", {},
      !q && pinned.length > 0 && h("section", { class: "card" }, h("div", { class: "row" }, h("h3", { style: "flex:1;margin:0" }, "Pinned signals"), h("button", { id: "ctrl-release", onclick: guard(() => api("POST", "/signals", { values: Object.fromEntries(Object.keys(state().loop?.overrides || {}).map((k) => [k, null])) })) }, "Release all")), pinned.map(([m, s]) => signalRow(m, s, true))),
      h("section", { class: "card" }, h("div", { class: "row" }, h("h3", { style: "flex:1;margin:0" }, `${all.length} messages`), search, h("button", { class: "ctrl-run", onclick: every(true) }, "All on"), h("button", { class: "ctrl-run", onclick: every(false) }, "All off")),
        h("p", { class: "muted small", style: "margin:8px 0 0" }, "Switch everything off and add messages one by one to see which the ECU needs. If this page is closed, signals set by hand go back to idle.")),
      shown.map(([m, l]) => messageCard(m, l, Boolean(q) || picked === m.name))),
      h("section", { class: "card sticky", id: "reaction", "aria-live": "off" }))];
}
function updateControls() {
  const run = state().loop, active = run?.state === "running", n = Object.keys(active ? run.overrides : {}).length;
  if (!$("ctrl-state")) return;
  $("ctrl-state").replaceChildren(active ? badge("sending", "ok") : badge("stopped"), active ? ` ${run.script}, DBC r${run.dbc_rev}. ${n ? n + " set by hand" : "Nothing set by hand"}${run.muted.length ? `, ${run.muted.length} message${run.muted.length === 1 ? "" : "s"} off` : ""}.` : state().mode === "full" ? " Start sending to control signals." : " Sending is locked.");
  $("ctrl-base").disabled = active; $("ctrl-start").disabled = active || state().mode !== "full"; $("ctrl-stop").disabled = !active;
  if ($("ctrl-release")) $("ctrl-release").disabled = !n;
  document.querySelectorAll(".ctrl-run").forEach((b) => { b.disabled = !active; });
  controls.forEach((update) => update());
  reaction();
}
// The fault memory is often the only answer an ECU gives, so it stays in view and is read again while messages are sent.
async function readFaults() {
  if (watch.busy) return;
  watch.busy = true; const run = state().loop, id = run?.state === "running" ? run.session : null;
  try { const r = await api("POST", "/uds", { request: "1902FF" }); watch.t = Date.now(); watch.error = r.dtcs ? null : r.text; if (r.dtcs) { const map = Object.fromEntries(r.dtcs.map((d) => [d.code, d])); if (!watch.first || id !== watch.run) { watch.first = map; watch.run = id; watch.since = Date.now(); } watch.last = map; } }
  catch (e) { watch.error = e.message; watch.t = Date.now(); } finally { watch.busy = false; }
  watch.key = null; reaction();
}
function reaction() {
  const box = $("reaction"), s = state(), active = s.loop?.state === "running"; if (!box) return;
  if (watch.on && active && !watch.busy && Date.now() - (watch.t || 0) > 3000) readFaults();
  const key = JSON.stringify([watch.last, watch.first, watch.error, watch.on, s.mode, active, active && s.loop.muted]); if (watch.key === key && box.childElementCount) return; watch.key = key;
  const now = watch.last || {}, first = watch.first || {}, list = Object.values(now).sort((a, b) => b.active - a.active || a.code.localeCompare(b.code));
  const change = (d) => { const f = first[d.code]; return !f ? ["new", "bad"] : f.active && !d.active ? ["no longer active", "ok"] : !f.active && d.active ? ["active again", "bad"] : null; };
  const gone = Object.values(first).filter((d) => !now[d.code]);
  const link = (d) => { if (!d.message_id) return null; const id = parseInt(d.message_id, 16), m = signals.messages.find((x) => x.id === id); if (!m) return h("span", { class: "small muted" }, `Needs ${d.message_id}, not in the DBC`);
    return h("button", { class: "link", onclick: () => { filter = ""; picked = m.name; render().then(() => $("msg-" + m.name)?.scrollIntoView({ block: "start" })); } }, `${m.name} ${active ? s.loop.muted.includes(m.name) ? "is off" : "is sent" : "→"}`); };
  const row = (d, c) => h("div", { class: "item fault", title: [d.condition && "Set when: " + d.condition, d.effect && "Effect: " + d.effect].filter(Boolean).join("\n") }, h("div", {}, h("b", {}, d.sae || d.code), " ", d.text || "No definition", d.effect && h("div", { class: "small muted" }, d.effect), h("div", {}, link(d))), h("div", { class: "end-col" }, badge(d.active ? "active" : "stored", d.active ? "bad" : ""), c && badge(...c)));
  const auto = h("input", { type: "checkbox", checked: watch.on, onchange: () => { watch.on = auto.checked; watch.key = null; reaction(); } });
  const act = list.filter((d) => d.active).length;
  box.replaceChildren(h("div", { class: "row" }, h("h3", { style: "flex:1;margin:0" }, "Reaction of the ECU"), h("button", { disabled: s.mode === "listen" || watch.busy, onclick: readFaults }, "Read")),
    h("label", { class: "small row", style: "margin:6px 0" }, auto, "Read again every 3 s while sending"),
    watch.error ? h("p", {}, badge(watch.error, "bad")) : !watch.last ? h("p", { class: "muted" }, "Fault memory not read yet.") : h("p", {}, badge(`${act} active`, act ? "bad" : "ok"), " ", badge(`${list.length - act} stored`), h("span", { class: "small muted" }, ` compared with ${new Date(watch.since).toLocaleTimeString("en-GB")}`), " ", h("button", { class: "link", onclick: () => { watch.first = watch.last; watch.since = Date.now(); watch.key = null; reaction(); } }, "Compare from now")),
    ...gone.map((d) => row({ ...d, active: false }, ["gone", "ok"])), ...list.map((d) => row(d, change(d))));
}
function noteObservation() {
  const s = state(), run = s.loop?.state === "running" ? s.loop : null, set = Object.entries(run?.overrides || {}), acts = Object.values(watch.last || {}).filter((d) => d.active);
  const setup = [run ? `${run.script} with DBC r${run.dbc_rev}` : "nothing sent", set.length && "set by hand: " + set.map(([k, v]) => `${k} = ${fmt(v)}`).join(", "), run?.muted.length && "off: " + run.muted.join(", "), watch.last && `active trouble codes: ${acts.map((d) => d.sae || d.code).join(", ") || "none"}`].filter(Boolean).join("; ");
  const text = h("textarea", { style: "min-height:90px;white-space:normal", placeholder: "For example: sound gets louder and higher" }), topic = h("input", { value: set.length === 1 ? `signal.${set[0][0]}.effect` : "observation" }), conf = h("select", {}, ["medium", "high", "low"].map((x) => h("option", {}, x))), d = $("dialog");
  d.replaceChildren(h("h2", {}, "Note observation"), h("label", {}, "What did you hear, see or measure?", text), h("p", { class: "small muted" }, "Saved with it: ", setup), h("details", {}, h("summary", {}, "Topic and confidence"), h("label", {}, "Topic", topic), h("label", {}, "Confidence", conf)),
    h("div", { class: "row end" }, h("button", { onclick: () => d.close() }, "Cancel"), h("button", { class: "primary", onclick: guard(async () => { const f = await api("POST", "/findings", { topic: topic.value, statement: text.value, value: null, confidence: conf.value, source: { kind: "measurement", ref: setup } }); d.close(); toast(`Saved as ${f.id} on the Findings page`); }) }, "Save"))); d.showModal(); text.focus();
}

// Bus and DBC ----------------------------------------------------------------
function busTable() {
  return table(["ID", "Sender", "Data", "Cycle", "Count", "Origin"], live.messages.map((m) => h("tr", {}, cell(mono(hex(m.id, m.ext))), cell(badge(m.sender, m.sender === "emulator" ? "info" : m.sender === "diagnostics" ? "warn" : "")), cell(mono(m.data)), num(m.period_ms ? fmt(Math.round(m.period_ms)) + " ms" : "–"), num(fmt(m.count)), cell(h("small", { class: "muted" }, m.origin)))));
}
async function can() {
  const d = await api("GET", "/dbc"), head = d.history.at(-1).rev;
  dbcRev = Math.min(dbcRev || head, head);
  const chosen = await api("GET", "/dbc/" + dbcRev);
  const text = h("textarea", { "aria-label": "DBC text", spellcheck: "false" }); text.value = chosen.text;
  const message = h("input", { placeholder: "What changes and why?", "aria-label": "Reason", style: "flex:1" });
  return [card("Messages on the bus", h("div", { id: "bus" }, live.messages.length ? busTable() : h("p", { class: "muted" }, "No messages in this connection yet."))),
    h("div", { class: "cols" }, card(`DBC revision ${dbcRev}`, chosen.diff && h("details", {}, h("summary", {}, "Change to predecessor"), diffView(chosen.diff)), text,
      h("div", { class: "row", style: "margin-top:8px" }, message, h("button", { class: "primary", onclick: guard(async () => { const r = await api("POST", "/dbc", { text: text.value, message: message.value, base: head }); dbcRev = r.rev; toast(`Revision ${r.rev} saved`); render(); }) }, "Save as new revision"))),
    card("History", d.history.slice().reverse().map((r) => h("div", { class: "item" }, h("div", {}, h("b", {}, "r" + r.rev), " ", r.message, h("br"), h("small", { class: "muted" }, `${who(r.author)} · ${new Date(r.t * 1000).toLocaleString("en-GB")}`)),
      h("button", { onclick: () => { dbcRev = r.rev; render(); } }, "View"), r.rev !== head && h("button", { onclick: guard(async () => { const n = await api("POST", `/dbc/${r.rev}/restore`); dbcRev = n.rev; toast(`r${r.rev} is current again, as r${n.rev}`); render(); }) }, "Restore")))))];
}
const diffView = (t) => h("pre", { class: "diff" }, t.split("\n").map((l) => h("div", { class: l[0] === "+" ? "add" : l[0] === "-" ? "del" : "" }, l)));

// Loop -----------------------------------------------------------------------
function topology(s, running) {
  const box = (x, y, w, t, sub, on, color = "#0f6cbd") => h("g", {}, h("rect", { x, y, width: w, height: 64, rx: 10, fill: on ? "#e8f1fb" : "#fff", stroke: on ? color : "#c5ccd6", "stroke-width": on ? 2 : 1.2 }), h("text", { x: x + w / 2, y: y + 28, "text-anchor": "middle", class: "h" }, t), h("text", { x: x + w / 2, y: y + 48, "text-anchor": "middle", class: "s" }, sub));
  const wire = (d, on, dash) => h("path", { d, fill: "none", stroke: on ? "#0f6cbd" : "#aab3bf", "stroke-width": on ? 2.5 : 1.5, "stroke-dasharray": dash && "5 5" });
  const pending = s.approvals.some((a) => a.state === "pending");
  return h("svg", { class: "topo", viewBox: "0 0 760 330", role: "img", "aria-label": "ECU on the CAN bus with vehicle emulator and diagnostic agent, both adapted by the AI" },
    wire("M380 74V120", true), wire("M170 130V170", running), wire("M590 130V170", true), wire("M170 234V262H270", false, true), wire("M590 234V262H490", false, true),
    box(270, 10, 220, "ECU", s.simulated ? "virtual" : s.profile_name.slice(0, 28), true),
    h("line", { x1: 60, x2: 700, y1: 121, y2: 121, stroke: "#0f6cbd", "stroke-width": 4 }), h("line", { x1: 60, x2: 700, y1: 129, y2: 129, stroke: "#e8590c", "stroke-width": 4 }), h("text", { x: 700, y: 110, "text-anchor": "end", class: "s" }, s.adapter),
    box(50, 170, 240, "Vehicle emulator", running ? s.loop.script : "waiting", running), box(470, 170, 240, "Diagnostic agent", pending ? "waiting for approval" : running ? "reading back" : "ready", running || pending),
    box(270, 254, 220, "AI agent", `DBC r${s.dbc_rev} and scripts`, s.loop?.actor.startsWith("agent") && running));
}
function reportView(r) {
  if (!r) return h("p", { class: "muted" }, "No run in this connection yet.");
  const names = { running: ["running", "info"], done: ["done", "ok"], error: ["error", "bad"], stopped: ["stopped", "warn"] };
  const list = (title, l, kind) => l.length > 0 && h("p", {}, badge(title, kind), " ", l.map((d) => `${d.sae || d.code} ${d.text || ""} (${d.active ? "active" : "stored only"})`).join(", "));
  return [h("p", {}, badge(...names[r.state]), ` ${r.script} with DBC r${r.dbc_rev}, started by ${who(r.actor)} `, r.simulated && evidence("simulated")), r.state === "running" && r.duration_s && h("progress", { value: r.progress, max: 1 }), r.error && h("p", {}, r.error),
    table(["Signal", "Sent", "Read", "Largest deviation", "Ratio", "Result"], r.checks.map((c) => h("tr", {}, cell(c.signal, h("br"), h("small", { class: "muted mono" }, "DID " + c.did)), num(fmt(c.sent)), num(fmt(c.read)), num(fmt(c.worst)), num(fmt(c.ratio)), cell(badge(c.ok ? "match" : c.text || "deviates", c.ok ? "ok" : "bad"))))),
    r.dtcs && [list("New trouble codes", r.dtcs.new, "bad"), list("Gone", r.dtcs.gone, "ok"), list("Remaining", r.dtcs.remaining, "warn"), !r.dtcs.new.length && !r.dtcs.remaining.length && h("p", {}, badge("No trouble code stored", "ok"))]];
}
async function loop() {
  const scripts = await api("GET", "/scripts"), s = state(), running = s.loop?.state === "running";
  script = scripts.some((x) => x.name === script) ? script : scripts[0]?.name;
  const source = h("textarea", { "aria-label": "Run script", spellcheck: "false" }); source.value = scripts.find((x) => x.name === script)?.source || "";
  const save = () => api("PUT", "/scripts/" + script, { source: source.value });
  return [accessNote("full", "Runs cannot send."), card(null, h("div", { id: "topo" }, topology(s, running))),
    card(null, h("div", { class: "row" }, h("select", { "aria-label": "Choose run script", onchange: (e) => { script = e.target.value; render(); } }, scripts.map((x) => h("option", { selected: x.name === script }, x.name))),
      h("button", { class: "primary", disabled: state().mode !== "full", onclick: guard(async () => { await save(); await api("POST", "/loop", { script }); toast("Run started"); }) }, "Start run"), h("button", { onclick: guard(() => api("DELETE", "/loop")) }, "Stop"),
      h("button", { onclick: () => { const n = prompt("Name of the new script (a-z, 0-9, _)"); if (n) guard(async () => { await api("PUT", "/scripts/" + n, { source: source.value }); script = n; render(); })(); } }, "Create copy"))),
    h("div", { class: "cols" }, h("div", {}, card("Result", h("div", { id: "report" }, reportView(s.loop))), h("div", { id: "charts" })),
      card("Run script", source, h("div", { class: "row", style: "margin-top:8px" }, h("button", { onclick: guard(async () => { await save(); toast("Script saved"); }) }, "Save"))))];
}
async function loopCharts() { const box = $("charts"), sid = state().loop?.session; if (box && sid) box.replaceChildren(...charts(await api("GET", `/sessions/${sid}/series`))); }

// Chart: one plot per signal, sent and read via UDS on the same axis
const LINES = { sent: "#0f6cbd", uds: "#e8590c" }, LABEL = { sent: "sent", uds: "read via UDS" };
function charts(series) {
  const by = {};
  for (const [k, pts] of Object.entries(series)) { const [n, src] = k.split(" · "); (by[n] ??= {})[src] = pts; }
  return Object.entries(by).filter(([n]) => !/_(BZ|CRC)$/.test(n)).map(([n, s]) => chart(n, s));
}
function chart(name, series) {
  const holder = h("div", { class: "chart" });
  // Redraw instead of stretching, so that text and lines are right at any width
  new ResizeObserver(([e]) => { const w = Math.round(e.contentRect.width); if (w && w !== holder.drawn) { holder.drawn = w; holder.replaceChildren(...plot(name, series, w)); } }).observe(holder);
  return card(name, h("div", { class: "legend" }, Object.keys(series).map((k) => h("span", {}, h("i", { style: `background:${LINES[k]}` }), LABEL[k]))), holder);
}
function plot(name, series, W) {
  const all = Object.values(series).flat(), H = 190, L = 48, R = 10, T = 8, B = 22;
  const t0 = Math.min(...all.map((p) => p[0])), t1 = Math.max(...all.map((p) => p[0]), t0 + 0.1), lo = Math.min(0, ...all.map((p) => p[1])), hi = Math.max(...all.map((p) => p[1]), lo + 1);
  const X = (t) => L + (t - t0) / (t1 - t0) * (W - L - R), Y = (v) => H - B - (v - lo) / (hi - lo) * (H - T - B);
  const cross = h("line", { y1: T, y2: H - B, stroke: "#8b94a1", visibility: "hidden" }), tip = h("div", { class: "tip", hidden: true });
  const svg = h("svg", { width: W, height: H, role: "img", "aria-label": `${name} over time` },
    [0, 0.5, 1].map((f) => { const v = lo + (hi - lo) * f; return [h("line", { x1: L, x2: W - R, y1: Y(v), y2: Y(v), stroke: "#e5e7eb" }), h("text", { x: L - 6, y: Y(v) + 4, "text-anchor": "end" }, v.toLocaleString("en-GB", { maximumFractionDigits: 1 }))]; }),
    [0, 0.5, 1].map((f) => h("text", { x: X(t0 + (t1 - t0) * f), y: H - 6, "text-anchor": f === 1 ? "end" : f ? "middle" : "start" }, fmt(Math.round((t1 - t0) * f * 10) / 10) + " s")),
    Object.entries(series).map(([k, p]) => h("polyline", { points: p.map(([t, v]) => `${X(t).toFixed(1)},${Y(v).toFixed(1)}`).join(" "), fill: "none", stroke: LINES[k], "stroke-width": 2, "stroke-linejoin": "round" })), cross);
  const move = (e) => { const box = svg.getBoundingClientRect(), x = Math.min(W - R, Math.max(L, (e.clientX - box.left) / box.width * W)), t = t0 + (x - L) / (W - L - R) * (t1 - t0);
    cross.setAttribute("x1", x); cross.setAttribute("x2", x); cross.setAttribute("visibility", "visible"); tip.hidden = false;
    tip.replaceChildren(h("div", { class: "muted" }, fmt(t - t0) + " s"), ...Object.entries(series).map(([k, p]) => h("div", {}, `${LABEL[k]}: ${fmt(p.reduce((a, b) => Math.abs(b[0] - t) < Math.abs(a[0] - t) ? b : a)[1])}`)));
    tip.style.left = x / W * 100 + "%"; tip.style.transform = x > W / 2 ? "translateX(-110%)" : "translateX(10px)"; };
  svg.addEventListener("pointermove", move); svg.addEventListener("pointerleave", () => { cross.setAttribute("visibility", "hidden"); tip.hidden = true; });
  return [svg, tip];
}

// Sessions -------------------------------------------------------------------
let logTable = "uds", logSender = "", logOffset = 0;
async function sessions() {
  const list = await api("GET", "/sessions");
  if (sessionId && list.some((s) => s.id === sessionId)) return sessionDetail(list.find((s) => s.id === sessionId));
  return [card("Recorded sessions", h("button", { onclick: guard(async () => { await api("POST", "/sessions", { note: prompt("Note for the new session") || "" }); render(); }) }, "Start new session"),
    table(["Start", "Note", "Duration", "Frames", "UDS", "Senders", ""], list.map((s) => h("tr", {}, cell(new Date(s.meta.started * 1000).toLocaleString("en-GB"), " ", s.id === state().session && badge("active", "ok"), h("br"), h("small", { class: "muted" }, `${s.meta.adapter} · DBC r${s.meta.dbc_rev}`)), cell(s.meta.note || "–"), num(fmt(s.duration_s) + " s"), num(fmt(s.counts.frames)), num(fmt(s.counts.uds)), cell(Object.entries(s.senders).map(([k, v]) => `${k}: ${fmt(v)}`).join(", ") || "–"), cell(h("button", { onclick: () => { sessionId = s.id; logOffset = 0; render(); } }, "Open"))))))];
}
async function sessionDetail(s) {
  const q = new URLSearchParams({ limit: 200, offset: logOffset }); if (logTable === "frames" && logSender) q.set("sender", logSender);
  const [rows, series] = await Promise.all([api("GET", `/sessions/${s.id}/${logTable}?${q}`), api("GET", `/sessions/${s.id}/series`)]);
  const views = {
    uds: () => table(["Time", "Who", "Request", "Response", "Duration", "Result"], rows.map((r) => h("tr", {}, cell(clock(r.t)), cell(who(r.actor)), cell(mono(r.request)), cell(mono(r.response || "–")), num(fmt(r.ms) + " ms"), cell(r.result.fields?.map((f) => `${f.name}: ${f.label ?? fmt(f.value)} ${f.unit}`).join(", ") || r.result.dtcs?.map((d) => d.sae || d.code).join(", ") || r.result.text || r.result.result)))),
    frames: () => table(["Time", "Sender", "ID", "Data", "Origin"], rows.map((r) => h("tr", {}, cell(clock(r.t)), cell(r.sender), cell(mono(hex(r.can_id, r.ext))), cell(mono(r.data)), cell(h("small", { class: "muted" }, r.origin))))),
    events: () => table(["Time", "Who", "Event", "Details"], rows.map((r) => h("tr", {}, cell(clock(r.t)), cell(who(r.actor)), cell(r.kind), cell(h("details", {}, h("summary", {}, "Show"), h("pre", { class: "diff" }, Object.entries(r.detail).map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`).join("\n"))))))) };
  const download = guard(async () => { const url = URL.createObjectURL(await api("GET", `/sessions/${s.id}/${logTable}/csv`)); h("a", { href: url, download: `${s.id}_${logTable}.csv` }).click(); setTimeout(() => URL.revokeObjectURL(url), 1000); });
  return [card(null, h("div", { class: "row" }, h("button", { onclick: () => { sessionId = null; render(); } }, "All sessions"), h("b", {}, s.id), h("span", { class: "muted" }, s.meta.note))), h("div", {}, charts(series)),
    card(null, h("div", { class: "tabs" }, Object.entries({ uds: "Diagnostics", frames: "CAN frames", events: "Events" }).map(([k, l]) => h("button", { class: k === logTable && "active", onclick: () => { logTable = k; logOffset = 0; render(); } }, l)),
      logTable === "frames" && h("select", { "aria-label": "Sender", onchange: (e) => { logSender = e.target.value; logOffset = 0; render(); } }, h("option", { value: "" }, "All senders"), Object.keys(s.senders).map((x) => h("option", { selected: x === logSender }, x))), h("button", { onclick: download }, "As CSV")),
      views[logTable](), h("div", { class: "row end" }, h("button", { disabled: !logOffset, onclick: () => { logOffset -= 200; render(); } }, "Back"), h("button", { disabled: rows.length < 200, onclick: () => { logOffset += 200; render(); } }, "Next")))];
}
// Findings -------------------------------------------------------------------
const KINDS = { file: "File", can_log: "CAN log", measurement: "Measurement", web: "Web", dbc: "DBC", inference: "Inference", person: "Person" };
const CONF = { high: "ok", medium: "info", low: "warn" }, FSTATE = { open: "", confirmed: "ok", refuted: "bad" };
let onlyConflicts = false;
async function findings() {
  const log = await api("GET", "/findings"), topics = Map.groupBy(log, (f) => f.topic), clash = (l) => l.some((f) => f.conflicts_with.length);
  const conflicts = [...topics.values()].filter(clash).length;
  const review = (f) => { const status = h("select", {}, Object.keys(FSTATE).map((x) => h("option", { selected: x === f.status }, x))), reason = h("textarea", { style: "min-height:80px;white-space:normal" }), d = $("dialog");
    d.replaceChildren(h("h2", {}, `Review ${f.id}`), h("p", {}, f.statement), h("label", {}, "Status", status), h("label", {}, "Reason and evidence", reason), h("div", { class: "row end" }, h("button", { onclick: () => d.close() }, "Cancel"),
      h("button", { class: "primary", onclick: guard(async () => { await api("POST", `/findings/${f.id}/review`, { status: status.value, reason: reason.value }); d.close(); render(); }) }, "Save review"))); d.showModal(); };
  const row = (f) => h("div", { class: "item finding" }, h("div", {}, f.value && [h("b", { class: "mono" }, f.value), " "], f.statement, h("br"),
    h("small", { class: "muted" }, `${f.id} · ${KINDS[f.source.kind]}: ${f.source.ref} · ${who(f.author)}${f.t ? " · " + new Date(f.t * 1000).toLocaleString("en-GB") : ""}${f.session ? " · session " + f.session : ""}`),
    f.reviews.map((r) => h("div", { class: "small" }, badge(r.status, FSTATE[r.status]), ` ${r.reason} `, h("span", { class: "muted" }, `${who(r.author)}, ${new Date(r.t * 1000).toLocaleString("en-GB")}`)))),
    f.simulated && evidence("simulated"), badge(f.confidence + " confidence", CONF[f.confidence]), f.status !== "open" && badge(f.status, FSTATE[f.status]), h("button", { onclick: () => review(f) }, "Review"));
  return [card(null, h("div", { class: "row" }, h("span", { style: "flex:1" }, `${log.length} findings on ${topics.size} topics. `, conflicts ? badge(`${conflicts} conflict${conflicts > 1 ? "s" : ""}`, "bad") : badge("No conflicts", "ok")),
      h("button", { "aria-pressed": String(onlyConflicts), onclick: () => { onlyConflicts = !onlyConflicts; render(); } }, onlyConflicts ? "Show all" : "Conflicts only"), h("button", { class: "primary", onclick: addFinding }, "Add finding"))),
    [...topics].filter(([, l]) => !onlyConflicts || clash(l)).sort((a, b) => clash(b[1]) - clash(a[1])).map(([topic, l]) => h("section", { class: `card ${clash(l) ? "conflict" : ""}` }, h("div", { class: "row" }, h("h3", { class: "mono", style: "margin:0" }, topic), clash(l) && badge("conflict", "bad")), l.map(row)))];
}
function addFinding() {
  const d = $("dialog"), f = { topic: h("input", { placeholder: "signal.Drive.MotorSpeed.factor" }), value: h("input"), statement: h("textarea", { style: "min-height:80px;white-space:normal" }), kind: h("select", {}, Object.entries(KINDS).map(([k, v]) => h("option", { value: k }, v))), ref: h("input", { placeholder: "File and position, link or measurement" }), confidence: h("select", {}, ["low", "medium", "high"].map((x) => h("option", {}, x))) };
  d.replaceChildren(h("h2", {}, "Add finding"), h("label", {}, "Topic", f.topic), h("label", {}, "Value (optional, used to detect conflicts)", f.value), h("label", {}, "Statement", f.statement), h("label", {}, "Kind of source", f.kind), h("label", {}, "Source", f.ref), h("label", {}, "Confidence", f.confidence),
    h("div", { class: "row end" }, h("button", { onclick: () => d.close() }, "Cancel"), h("button", { class: "primary", onclick: guard(async () => {
      await api("POST", "/findings", { topic: f.topic.value, value: f.value.value || null, statement: f.statement.value, source: { kind: f.kind.value, ref: f.ref.value }, confidence: f.confidence.value }); d.close(); render(); }) }, "Save"))); d.showModal();
}

// Frame ---------------------------------------------------------------------
const VIEWS = { start: ["Start", start, "M4 11l8-7 8 7M6 10v10h12V10M10 20v-6h4v6"], diagnostics: ["Diagnostics", diagnostics, "M9 4H6a1 1 0 0 0-1 1v4a4 4 0 0 0 8 0V5a1 1 0 0 0-1-1M9 13v2a5 5 0 0 0 10 0v-2M19 9a2 2 0 1 0 .01 0"], control: ["Control", control, "M5 4v9M5 17v3M12 4v3M12 11v9M19 4v11M19 19v1M3 15h4M10 9h4M17 17h4"], can: ["Bus", can, "M3 12h4l3-8 4 16 3-8h4"], loop: ["Loop", loop, "M4 12a8 8 0 0 1 14-5l2 2M20 4v5h-5M20 12a8 8 0 0 1-14 5l-2-2M4 20v-5h5"], sessions: ["Sessions", sessions, "M12 7v5l3 2M4 5v4h4M4.5 9A8 8 0 1 1 4 13"], findings: ["Findings", findings, "M9 18h6M10 21h4M12 3a6 6 0 0 0-4 10.5c.7.7 1 1.500 1 2.500h6c0-1 .3-1.800 1-2.500A6 6 0 0 0 12 3"] };
let turn = 0;
async function render() {
  const mine = ++turn; sessionStorage.view = view;
  $("title").textContent = VIEWS[view][0]; watch.key = null;
  $("nav").replaceChildren(...Object.entries(VIEWS).map(([k, [label, , icon]]) => h("button", { class: `nav-item ${k === view ? "active" : ""}`, "aria-current": k === view && "page", onclick: () => { view = k; $("content").scrollTop = 0; render(); } }, h("span", { class: "nav-icon" }, h("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, h("path", { d: icon }))), label)));
  try { const out = await VIEWS[view][1](); if (mine === turn) { $("content").replaceChildren(h("div", { id: "approvals" }), ...out.flat(9).filter(Boolean)); header(true); if (view === "loop") await loopCharts(); } } catch (e) { toast(e.message); }
}
let approvalKey = "";
function header(force) {
  const s = state();
  $("subtitle").textContent = `${s.profile_name} · ${s.adapter}`;
  $("badges").replaceChildren(badge(s.simulated ? "Simulation" : "Real bus", s.simulated ? "info" : "bad"), h("span", { class: "badge opt" }, ACCESS[s.mode][0]));
  if (s.adapter_error) $("badges").append(badge(s.adapter_error, "bad"));
  if (!s.simulated && s.mode !== "listen") $("badges").append(h("button", { onclick: guard(async () => { live.state = await api("POST", "/agent-access", { approve: !s.agent_allowed }); header(true); }) }, s.agent_allowed ? "Lock agent" : "Allow agent"));
  const open = s.approvals.filter((a) => a.state === "pending"), key = JSON.stringify(open);
  if (force || key !== approvalKey) { approvalKey = key;
    $("approvals")?.replaceChildren(...open.map((a) => h("section", { class: "card approval" }, h("div", { class: "row" }, h("div", { style: "flex:1" }, h("b", {}, `${who(a.actor)} wants to write: `), mono(a.request), h("br"), h("span", { class: "muted" }, a.reason || "No reason given")),
      h("button", { onclick: guard(() => api("POST", "/approvals/" + a.id, { approve: false })) }, "Deny"), h("button", { class: "primary", onclick: guard(async () => { const r = await api("POST", "/approvals/" + a.id, { approve: true }); if (r.result) { answers.unshift(r.result); render(); } else toast("The request has expired"); }) }, "Approve"))))); }
}
async function reload() { live = { state: await api("GET", "/state"), messages: (await api("GET", "/bus")).messages }; defs = await api("GET", "/profile"); await render(); }
function connectLive() {
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/live`);
  ws.onopen = () => ws.send(TOKEN);
  ws.onmessage = (e) => {
    live = JSON.parse(e.data); header();
    if (view === "control") updateControls();
    if (view === "can" && $("bus") && live.messages.length) $("bus").replaceChildren(busTable());
    const s = state(), key = JSON.stringify(s.loop);
    if (view === "loop" && $("report") && key !== lastLoop) { const ended = lastLoop && s.loop?.state !== "running"; $("report").replaceChildren(...[reportView(s.loop)].flat(9).filter(Boolean)); $("topo").replaceChildren(topology(s, s.loop?.state === "running")); if (ended) loopCharts().catch((x) => toast(x.message)); }
    lastLoop = key;
  };
  ws.onclose = () => { $("subtitle").textContent = "No connection to the local service, retrying …"; setTimeout(connectLive, 2000); };
}
$("connect").addEventListener("click", () => { view = "start"; $("content").scrollTop = 0; render(); });
if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch((e) => console.warn("No offline cache:", e.message));
reload().then(connectLive).catch((e) => { $("subtitle").textContent = "Not connected"; $("content").replaceChildren(card("Access missing", h("p", {}, e.message))); });
