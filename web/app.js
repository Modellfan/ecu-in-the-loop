import { FLOOR, MARGIN, Microphone, base64, column, drawWav, heightOf, louder, louderWav, pcm16, playTone, quantile, wav } from "./sound.js";
const fragment = new URLSearchParams(location.hash.slice(1)).get("token");
if (fragment) { localStorage.setItem("token", fragment); history.replaceState(null, "", location.pathname); }
const TOKEN = localStorage.getItem("token") || "";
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
const table = (head, rows) => h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, head.map((x, i) => h("th", { class: rows[0]?.children[i]?.className === "num" && "num" }, x)))), h("tbody", {}, rows)));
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
  if (/\/(csv|audio)$/.test(path) && r.ok) return r.blob();
  const data = await r.json().catch(() => null);
  if (!r.ok) throw new Error(typeof data?.detail === "string" ? data.detail : `Error ${r.status}`);
  return data;
}
const guard = (fn) => async (e) => { const b = e?.currentTarget; if (b?.tagName === "BUTTON") b.disabled = true; try { await fn(e); } catch (x) { toast(x.message); } finally { if (b?.tagName === "BUTTON") b.disabled = false; } };
function ask(title, text, action, run, danger = false) {
  const d = $("dialog");
  d.replaceChildren(h("h2", {}, title), h("div", {}, text), h("div", { class: "row end" }, h("button", { onclick: () => d.close() }, "Cancel"),
    h("button", { class: danger ? "danger" : "primary", onclick: guard(async () => { d.close(); await run(); }) }, action)));
  d.showModal();
}

let live = null, defs = null, view = sessionStorage.view || "main", sub = "Measurements", sessionId = null, dbcRev = null, script = null;
const state = () => live.state;

// Shared: project, connection and access ------------------------------------
const ACCESS = { listen: ["Listen only", "The app only listens. It sends no message, neither for diagnosis nor for the vehicle. Some CANable firmware still acknowledges frames of others."], read: ["Read only", "The app may ask the ECU by diagnosis: identification, values, fault memory. It cannot change anything and sends no vehicle messages."], full: ["Full access", "Emulator, sliders and output tests may also send, so the ECU can react, for example with sound. Diagnostic services that write still ask first."] };
let ports = [], busy = "", scripts = null;
const lines = (l) => h("ul", {}, l.map((x) => h("li", {}, x)));
const pick = (label, options, value, change, props = {}) => { const el = h("select", { "aria-label": label, ...props, onchange: guard(() => change(el.value)) }, options.map(([v, t]) => h("option", { value: v, selected: v === (value ?? "") }, t))); return el; };
const goto = (v, s) => { view = v; if (v === "project" && s) part = s; else if (s) sub = s; $("content").scrollTop = 0; return render(); };
const go = (label, v, s, cls = "link") => h("button", { class: cls, onclick: () => goto(v, s) }, label);
async function connect(project, port, mode, remember = true) {
  if (state().loop?.state === "running") throw new Error("Stop the run first");
  live.state = await api("POST", "/connect", { profile: project, port: port || null, mode, remember });
  dbcRev = sessionId = null; Object.assign(watch, { run: null, first: null, last: null, error: null, t: 0, ft: 0 });
}
// One long step at a time. The button says what is happening, a failure is shown and the page stays usable.
const step = (name, run) => async () => { if (busy) return; busy = name; render(); try { await run(); } catch (e) { toast(e.message); } finally { busy = ""; await reload(); } };
function changeAccess(mode) {
  const s = state(), run = step("access", () => connect(s.project, s.port, mode));
  if (mode === "full" && !s.simulated) ask("Allow full access?", "The emulator may then send messages to the ECU. Only on an isolated test bench, never on a vehicle.", "Allow", run, true); else run();
}
function connectReal(port) {
  const s = state();
  ask(`Connect ${port}?`, h("div", {}, "The app only listens at first. Please check:", lines(["The ECU is on an isolated bench, not in a vehicle.", "Bench power supply with current limit, common ground with the adapter.", "CAN high to CAN high, CAN low to CAN low. With power off 60 ohm between them.", `Bit rate of this ECU: ${(s.transport.bitrate || 500000) / 1000} kbit/s.`])), "Connect, listen only", step("connect", () => connect(s.project, port, "listen")));
}
const portName = (p) => { const x = ports.find((q) => q.port === p); return x ? `${x.text} (${x.port})` : p; };
// Virtual ECU or real bus. Opened from the header, so it is in reach on every page.
async function chooseConnection() {
  ports = await api("GET", "/ports");
  const s = state(), d = $("dialog"), locked = s.loop?.state === "running" || Boolean(busy), fictional = s.fictional.includes(s.profile);
  const row = (name, text, on, use) => h("div", { class: "item" }, h("div", {}, h("b", {}, name), h("div", { class: "small muted" }, text)), on ? badge("connected", "ok") : h("button", { disabled: locked, onclick: () => { d.close(); use(); } }, "Connect"));
  d.replaceChildren(h("div", {}, h("h2", {}, "Connection"), row("Virtual ECU", "For practice. Its answers say nothing about the real ECU.", s.simulated, step("connect", () => connect(s.project, null, "full"))),
    fictional ? h("p", { class: "small muted" }, "This ECU is fictional, so it cannot be used on a real bus.") : ports.map((p) => row(`${p.text} (${p.port})`, p.can ? "Starts by listening only." : "Not recognised as a CAN adapter.", p.port === s.port, () => connectReal(p.port))),
    !fictional && !ports.some((p) => p.can) && h("p", { class: "small muted" }, "No CANable found. Plug it in and open this window again."), locked && h("p", { class: "small" }, "Stop the run first."),
    h("div", { class: "row end" }, h("button", { onclick: () => d.close() }, "Close"))));
  d.showModal();
}
function accessNote(need, what) {
  const s = state(); if (s.mode === need || s.mode === "full") return null;
  return h("section", { class: "card note" }, h("div", { class: "row" }, h("span", { style: "flex:1" }, h("b", {}, ACCESS[s.mode][0] + ". "), what), h("button", { onclick: () => changeAccess(need) }, need === "read" ? "Allow reading" : "Allow full access")));
}
// Access as a symbol in the header, with the explanation of each level behind it
function chooseAccess() {
  const s = state(), d = $("dialog"), locked = s.loop?.state === "running" || Boolean(busy);
  d.replaceChildren(h("div", {}, h("h2", {}, "What may the app send?"), Object.entries(ACCESS).map(([m, [label, text]]) => h("div", { class: "item level" }, symbol(m), h("div", {}, h("b", {}, label), h("div", { class: "small muted" }, text)),
      m === s.mode ? badge("active", "ok") : h("button", { disabled: locked, "aria-label": `Choose ${label}`, onclick: () => { d.close(); changeAccess(m); } }, "Choose"))),
    locked && h("p", { class: "small" }, "Stop the run first."), h("div", { class: "row end" }, h("button", { onclick: () => d.close() }, "Close"))));
  d.showModal();
}
const symbol = (name) => h("span", { class: `level-icon ${name}` }, h("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, h("path", { d: ICON[name] })));
const accessSwitch = () => { const s = state(); return h("div", { class: "row choice access", role: "group", "aria-label": "Access" }, Object.entries(ACCESS).map(([m, [label, text]]) => h("button", { class: `tipped${m === s.mode ? " active" : ""}`, "data-tip": text, "aria-description": text, "aria-pressed": String(m === s.mode), disabled: Boolean(busy) || s.loop?.state === "running", onclick: () => m !== s.mode && changeAccess(m) }, label))); };
const variantPick = () => { const s = state(); return pick("Variant", s.variants.map((x) => [x.id, x.name]), s.variant, async (v) => { await api("POST", "/variant/" + v); await reload(); }); };
const configure = async (change) => { live.state = await api("PATCH", "/project", change); };

// Main: the ECU in its loop, the result --------------------------
let show = {};
const ICON = { logger: "M4 5h16v14H4zM7.500 9h9M7.500 12h9M7.500 15h5", listen: "M7 9a5 5 0 0 1 10 0c0 3-3 3.500-3 6.500a3 3 0 0 1-5.500 1.500M9.500 9a2.500 2.500 0 0 1 5 0c0 1.500-1.500 2-2 3", read: "M2.500 12S6 5.500 12 5.500 21.500 12 21.500 12 18 18.500 12 18.500 2.500 12 2.500 12zM12 9a3 3 0 1 0 .01 0", full: "M21 3L10 14M21 3l-7 18-4-7-7-4z", simulated: "M3 5h18v11H3zM9 20h6M12 16v4M7 11h2l1.500-3 3 5 1.500-2h2", plug: "M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4", ecu: "M7 7h10v10H7zM10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4", car: "M3 16v-3l2-5a2 2 0 0 1 2-1h8a2 2 0 0 1 2 1l3 4a2 2 0 0 1 1 2v2h-2M9 16h6M5 12h14M7 18a2 2 0 1 0 0-4 2 2 0 0 0 0 4M17 18a2 2 0 1 0 0-4 2 2 0 0 0 0 4", scope: "M9 4H6a1 1 0 0 0-1 1v4a4 4 0 0 0 8 0V5a1 1 0 0 0-1-1M9 13v2a5 5 0 0 0 10 0v-2M19 9a2 2 0 1 0 .01 0", mic: "M12 4a3 3 0 0 1 3 3v4a3 3 0 0 1-6 0V7a3 3 0 0 1 3-3M6 11a6 6 0 0 0 12 0M12 17v3M9 20h6", agent: "M12 4v3M6 8h12a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1M9.500 12v1.500M14.500 12v1.500M3 12v3M21 12v3" };
const icon = (n) => h("span", { class: "tile-icon", "aria-hidden": "true" }, h("svg", { viewBox: "0 0 24 24" }, h("path", { d: ICON[n] })));
const lane = (label, body, value) => h("div", { class: "lane" }, h("span", { class: "lane-name", title: label }, label), h("svg", { viewBox: "0 0 200 24", preserveAspectRatio: "none", "aria-hidden": "true" }, body), h("span", { class: "lane-value" }, value));
const tick = (x, cls) => h("line", { x1: x, x2: x, y1: 5, y2: 19, class: cls || "tick" });
const playhead = () => h("line", { x1: 0, x2: 0, y1: 0, y2: 24, class: "playhead" });
// Scenario: one curve per signal, one bar per message that is switched off
function scenarioArt(p, ends) {
  if (!p) return h("p", { class: "small muted" }, ends ? "No scenario." : "No scenario. The emulation runs until you stop it.");
  if (p.error) return h("p", { class: "small" }, badge("error", "bad"), " ", p.error);
  const end = p.duration_s || 20, curves = Object.entries(p.curves), X = (t) => t / end * 200;
  const rows = curves.map(([k, pts]) => { const v = pts.map((q) => q[1]), lo = Math.min(...v), hi = Math.max(...v), Y = (x) => hi === lo ? 12 : 21 - (x - lo) / (hi - lo) * 18; return lane(k.split(".")[1], [h("path", { class: "curve", d: pts.map((q, i) => `${i ? "L" : "M"}${X(q[0]).toFixed(1)} ${Y(q[1]).toFixed(1)}`).join("") }), playhead()], lo === hi ? fmt(lo) : `${fmt(lo)} – ${fmt(hi)}`); });
  for (const [m, ts] of Object.entries(p.off)) { const w = end / 160, x0 = X(ts[0]), x1 = X(ts.at(-1) + w); rows.push(lane(m, [h("line", { x1: 0, x2: 200, y1: 12, y2: 12, class: "curve" }), h("rect", { x: x0, y: 4, width: x1 - x0, height: 16, rx: 2, class: "gap" }), playhead()], "off")); }
  return h("div", { class: "lanes" }, rows.length ? rows : lane("no change", [h("line", { x1: 0, x2: 200, y1: 12, y2: 12, class: "curve" }), playhead()], ""), h("div", { class: "axis small muted" }, h("span", {}, "0 s"), h("span", {}, p.duration_s ? `${fmt(end)} s` : "open end")));
}
// Emulation: how often each message is sent within 200 ms
function emulationArt(p) {
  if (!p) return null; if (p.error) return h("p", { class: "small" }, badge("error", "bad"), " ", p.error);
  const sent = p.tasks.flatMap((t) => t.messages.map((m) => [m, t.every_ms])).sort((x, y) => x[1] - y[1]);
  if (!sent.length) return h("p", { class: "small muted" }, "Sends nothing. The ECU is only listened to and asked.");
  return h("div", { class: "lanes" }, sent.slice(0, 5).map(([m, ms]) => lane(m, Array.from({ length: Math.max(1, Math.min(40, Math.round(200 / ms))) }, (_, i) => tick(3 + i * Math.max(ms, 5))), `${fmt(ms)} ms`)), h("div", { class: "axis small muted" }, h("span", {}, "0 ms"), h("span", {}, sent.length > 5 ? `and ${sent.length - 5} more · 200 ms` : "200 ms")));
}
function diagnosticArt(p, end) {
  if (!p) return h("p", { class: "small muted" }, "The ECU is not asked during the run."); if (p.error) return h("p", { class: "small" }, badge("error", "bad"), " ", p.error);
  const rows = p.tasks.map((t) => lane(t.name, [...Array.from({ length: Math.max(1, Math.min(60, Math.floor(end * 1000 / t.every_ms))) }, (_, i, n = Math.max(1, Math.min(60, Math.floor(end * 1000 / t.every_ms)))) => tick(6 + (i + 1) * 188 / (n + 1), "tick ask")), playhead()], t.every_ms < 1000 ? `${fmt(t.every_ms)} ms` : `${fmt(t.every_ms / 1000)} s`));
  if (p.start) rows.unshift(lane("at the start", [h("line", { x1: 4, x2: 4, y1: 12, y2: 12, class: "dot-ask" })], "once")); if (p.finish) rows.push(lane("at the end", [h("line", { x1: 196, x2: 196, y1: 12, y2: 12, class: "dot-ask" })], "once"));
  return h("div", { class: "lanes" }, rows, h("p", { class: "small muted", style: "margin:4px 0 0" }, p.about.split("\n")[0]));
}
const needs = (c) => c.emulation !== "silent" ? "full" : c.diagnostic ? "read" : "listen";
async function startRun() {
  scripts = await api("GET", "/scripts");
  const s = state(), c = s.setup, need = needs(c), level = ["listen", "read", "full"];
  const declared = scripts.diagnostic.find((x) => x.name === c.diagnostic)?.source.match(/^WRITES\s*=\s*\[([^\]]*)\]/m)?.[1].trim();
  const run = async () => { if (level.indexOf(state().mode) < level.indexOf(need)) await connect(s.project, s.port, need); await launch({ script: c.emulation, scenario: c.scenario, diagnostic: c.diagnostic, confirmed: Boolean(declared) }); if (view !== "main") await goto("main"); await reload(); };
  const more = level.indexOf(s.mode) < level.indexOf(need) && !s.simulated;
  if (!declared && !more) return step("run", run)();
  ask(declared ? "This run changes the ECU" : need === "full" ? "Allow sending to the ECU?" : "Allow reading?", h("div", {}, more && h("p", {}, need === "full" ? "The emulator will send messages to the ECU. Only on an isolated test bench, never on a vehicle." : "The app will ask the ECU with services that only read. Nothing is written."), declared && h("p", {}, `The diagnostic script "${c.diagnostic}" may send: ${declared}. Everything else that writes stays blocked.`)), "Allow and run", step("run", run), need === "full" || Boolean(declared));
}
// What matters on the live bus at a glance: does the ECU send, how does it feel, is something unknown there
let loggerShape = null;
const fromEcu = () => live.messages.filter((m) => (m.sender === "bus" || m.sender.startsWith("ecu")) && m.id !== parseInt(state().transport.response_id, 16));
function watched() {
  const d = signals?.messages.filter((m) => m.from_ecu) || [], find = (key) => { const m = d.find((x) => key.startsWith(x.name + ".")), s = m?.signals.find((x) => `${m.name}.${x.name}` === key); return s && { m, s }; };
  return state().watch.length ? state().watch.map((w) => ({ ...find(w.signal), ...w })).filter((x) => x.s) : d.flatMap((m) => m.signals.filter((s) => !/_(BZ|CRC)$/.test(s.name)).map((s) => ({ m, s, label: s.name }))).slice(0, 6);
}
const late = (m) => Date.now() / 1000 - m.t > Math.max(2, 4 * (m.period_ms || 500) / 1000);
const put = (el, t) => { if (el && el.textContent !== t) el.textContent = t; };
function updateLogger() {
  const box = $("logger"); if (!box) return;
  const list = fromEcu(), now = Date.now() / 1000, total = live.messages.reduce((a, m) => a + m.count, 0), unknown = list.filter((m) => !defOf(m));
  $("logger-state").textContent = total ? `${fmt(total)} frame${total === 1 ? "" : "s"}, ${live.messages.length} message${live.messages.length === 1 ? "" : "s"}` : "nothing on the bus yet";
  const shape = JSON.stringify([signals?.rev, list.map(busKey)]);
  if (shape !== loggerShape) { loggerShape = shape;
    box.replaceChildren(...[h("div", { class: "part" }, h("div", { class: "part-head" }, h("span", {}, "Messages of the ECU")), list.length ? list.map((m) => h("div", { class: "fact" }, h("span", {}, h("i", { class: "pulse", "data-pulse": busKey(m) }), mono(hex(m.id, m.ext)), ` ${defOf(m)?.name || "not in the DBC"}`), h("span", { class: "small muted", "data-rate": busKey(m) }))) : h("p", { class: "small muted", style: "margin:6px 0 0" }, "Nothing yet. An ECU that sends on its own appears here as soon as it is switched on.")),
      unknown.length > 0 && h("p", { class: "small" }, badge(`${unknown.length} unknown`, "warn"), " not described in the DBC yet")].filter(Boolean)); }
  list.forEach((m) => { const k = CSS.escape(busKey(m)), gone = late(m); box.querySelector(`[data-pulse="${k}"]`)?.classList.toggle("on", !gone); put(box.querySelector(`[data-rate="${k}"]`), gone ? `silent for ${fmt(Math.round(now - m.t))} s` : m.period_ms ? `every ${fmt(Math.round(m.period_ms))} ms` : "once"); });
}
// What the ECU says about itself: the signals it sends on its own and the trouble codes it listed when it was last asked
let reportsShape = null, faultsShape = null, faultsOpen = false;
function updateReports() {
  const box = $("reports"); if (!box) return;
  const list = fromEcu(), facts = watched().map((w) => { const m = list.find((x) => x.id === w.m.id && Boolean(x.ext) === Boolean(w.m.ext)); return m && applies(w.s, w.m, bytesOf(m)) && [w, m]; }).filter(Boolean);
  const shape = JSON.stringify([signals?.rev, list.length > 0, facts.map(([w]) => w.signal || w.s.name)]);
  if (shape !== reportsShape) { reportsShape = shape;
    box.replaceChildren(h("div", { class: "part-head" }, h("span", {}, "The ECU reports")), ...(facts.length ? facts.map(([w], i) => h("div", { class: "fact", title: `${w.m.name}.${w.s.name}${w.s.comment ? ": " + w.s.comment : ""}` }, h("span", {}, w.label), h("span", { class: "badge", "data-fact": i }))) : [h("p", { class: "small muted", style: "margin:6px 0 0" }, list.length ? "None of its messages carries a signal known to the DBC." : "Nothing yet. It appears here as soon as the ECU is switched on.")])); }
  facts.forEach(([w, m], i) => { const el = box.querySelector(`[data-fact="${i}"]`), raw = rawOf(w.s, bytesOf(m)); put(el, w.values?.[raw] ?? plainText(valueOf(w.s, bytesOf(m)))); el.className = `badge ${late(m) ? "" : w.bad?.includes(raw) ? "bad" : w.good?.includes(raw) ? "ok" : "info"}`; });
  const f = state().fault_memory, mute = state().mode === "listen", codes = JSON.stringify([f?.codes, f?.untested, mute]);
  if (codes !== faultsShape) { faultsShape = codes;
    const active = f?.codes.filter((d) => d.active) || [], stored = f ? f.codes.length - active.length : 0;
    $("faults").replaceChildren(h("details", { open: faultsOpen, ontoggle: (e) => { faultsOpen = e.target.open; } },
      h("summary", {}, h("span", {}, "Fault codes"), f ? badge(`${active.length} active`, active.length ? "bad" : "ok") : badge("not read yet")),
      active.map((d) => h("div", { class: "fault", title: d.effect || "" }, h("b", {}, d.sae || d.code), h("span", {}, d.text ? plainText(d.text) : "not in the definitions"))),
      f && !active.length && h("p", { class: "small muted" }, "No code is active."),
      stored > 0 && h("p", { class: "small muted" }, `${stored} more stored, but not active.`),
      h("div", { class: "row" }, h("span", { class: "small muted", id: "faults-read", style: "flex:1" }), h("button", { disabled: mute, title: mute ? "Listen only: the ECU may not be asked" : "Asks the ECU for its fault memory. Only reads", onclick: guard(async () => { const r = await uds("1902FF"); if (r.result !== "positive") toast(`Not read: ${r.text || "no answer"}`); }) }, "Read now")))); }
  put($("faults-read"), f ? `Read at ${clock(f.t).slice(0, 8)}` : "");
}
async function main() {
  [ports, scripts, show, signals] = await Promise.all([api("GET", "/ports"), api("GET", "/scripts"), api("GET", "/preview"), api("GET", "/dbc")]); loggerShape = reportsShape = faultsShape = null;
  const s = state(), running = s.loop?.state === "running", set = s.setup;
  const edit = (kind) => h("button", { class: "link", onclick: () => { scriptKind = kind; script = set[kind]; goto("project", "Scripts"); } }, "Edit");
  const choose = (label, kind, none, art) => h("div", { class: "part" }, h("div", { class: "part-head" }, h("span", {}, label), edit(kind)), pick(label, [...(none ? [["", none]] : []), ...scripts[kind].map((x) => [x.name, x.name])], set[kind], async (v) => { await configure({ [kind]: v || null }); render(); }, { disabled: running }), art);
  drawnRunning = running; setTimeout(updateMain);
  const end = Math.min(show.scenario?.duration_s ?? 20, show.diagnostic?.duration_s || 20) || 20;
  return [
    h("section", { class: "stage", id: "stage", "aria-label": "The ECU on the CAN bus with vehicle emulator, diagnostic manager and CAN logger" },
      h("div", { class: "tile ecu" }, h("div", { class: "tile-head" }, icon("ecu"), h("div", {}, h("b", {}, "ECU"), h("div", { class: "small muted" }, s.simulated ? "Virtual ECU" : s.adapter)), h("span", { class: "small muted", id: "flow-received" }))),
      h("div", { class: "stub top" }), h("div", { class: "can" }, h("span", {}, "CAN"), h("div", { class: "cable" }), h("span", {}, `${(s.transport.bitrate || 500000) / 1000} kbit/s`), h("i", { class: "frames down" }), h("i", { class: "frames up" })), h("div", { class: "stub left" }), h("div", { class: "stub right" }), h("div", { class: "stub log" }),
      h("div", { class: "tile emu" }, h("div", { class: "tile-head" }, icon("car"), h("div", {}, h("b", {}, "Vehicle emulator"), h("div", { class: "small muted", id: "flow-sent" }))),
        choose("Scenario", "scenario", "none", scenarioArt(show.scenario, show.diagnostic?.duration_s != null)), h("div", { class: "plus", "aria-hidden": "true" }, "on top of"), choose("Emulation script", "emulation", null, emulationArt(show.emulation)), h("div", { class: "part dbc-line" }, h("span", {}, "DBC"), h("b", {}, `revision ${s.dbc_rev}`), h("span", { class: "muted" }, `${show.messages} messages`), go("Open", "project", "DBC"))),
      h("div", { class: "tile diag" }, h("div", { class: "tile-head" }, icon("scope"), h("div", {}, h("b", {}, "Diagnostic manager"), h("div", { class: "small muted", id: "flow-faults" }))),
        choose("Diagnostic script", "diagnostic", "none", diagnosticArt(show.diagnostic, end)), h("div", { class: "part", id: "reports" }), h("div", { class: "faults", id: "faults" }), h("div", { class: "part" }, h("div", { class: "part-head" }, h("span", {}, "ECU definitions")), variantPick(), h("p", { class: "small muted", style: "margin:6px 0 0" }, `${defs.dids.length} identifiers, ${defs.dtcs.length} trouble codes known`))),
      h("div", { class: "tile logger" }, h("div", { class: "tile-head" }, icon("logger"), h("div", {}, h("b", {}, "CAN logger"), h("div", { class: "small muted", id: "logger-state" })), go("Live bus", "project", "Live bus")), h("div", { id: "logger" })),
      h("div", { class: "agent-wire" }), h("div", { class: "agent-wire" }), h("div", { class: "agent-wire third" }), instrumentsTile(), h("div", { class: "agent-wire mid" }), h("div", { class: "tile agent", id: "node-agent" }, h("div", { class: "tile-head" }, icon("agent"), h("div", {}, h("b", {}, "AI agent"), h("div", { class: "small muted" }, `adapts DBC r${s.dbc_rev}, scripts and findings, reads the instruments`))))),
    h("div", { id: "report" }), h("div", { id: "charts" })];
}
let lastRun = "", drawnRunning = false;
// Run, Hold and Stop in the header
// A script or an agent asks for something to be done by hand or for a value. The run waits for the answer.
let promptId = null;
function showPrompt(q) {
  const d = $("prompt"), key = q && `${state().loop.session}/${q.id}`;
  if (key && key === promptId) { if (!d.open) d.showModal(); return; }
  if (!key && !promptId) return;
  promptId = key; document.title = key ? "● Your turn · ECU-in-the-Loop" : "ECU-in-the-Loop";
  if (!key) { d.close(); return; }
  const answer = (value) => guard(async () => { await api("POST", `/loop/questions/${q.id}`, { value: typeof value === "function" ? value() : value }); });
  const input = q.kind === "number" ? h("input", { inputmode: "decimal", autocomplete: "off", "aria-labelledby": "prompt-text" }) : q.kind === "text" ? h("textarea", { style: "min-height:80px;white-space:normal", "aria-labelledby": "prompt-text" }) : null;
  const read = () => { const t = input.value.trim(); if (q.kind === "text") return t; const n = Number(t.replace(",", ".")); if (!t || !Number.isFinite(n)) throw new Error("Enter a number"); return n; };
  const send = answer(read); if (q.kind === "number") input.addEventListener("keydown", (e) => { if (e.key === "Enter") send(); });
  d.replaceChildren(h("div", {}, h("small", { class: "muted" }, `Your turn · asked by the ${who(q.actor)}`), h("h2", { id: "prompt-text" }, q.text),
    input && h("label", {}, q.unit || (q.kind === "text" ? "Answer" : "Value"), input), q.kind === "choice" && h("div", { class: "choices" }, q.choices.map((c) => h("button", { onclick: answer(c) }, c))),
    h("div", { class: "row end" }, h("button", { class: "stop", onclick: guard(() => api("DELETE", "/loop")) }, "Stop run"), h("button", { onclick: answer(q.kind === "confirm" ? false : null) }, q.kind === "confirm" ? "Not done" : "Skip"),
      q.kind === "confirm" ? h("button", { class: "primary", onclick: answer(true) }, "Done") : input && h("button", { class: "primary", onclick: send }, "Save"))));
  if (d.open) d.close(); d.showModal(); input?.focus();
}
$("prompt").addEventListener("cancel", (e) => e.preventDefault());
const answered = (a) => a.kind === "confirm" ? badge(a.answer ? "done" : "not done", a.answer ? "ok" : "warn") : a.answer == null ? badge("skipped") : `${fmt(a.answer)}${a.unit ? ` ${a.unit}` : ""}`;
const answersView = (l) => [h("h4", {}, "Done and read off by hand"), table(["Time", "Asked", "Answer"], l.map((a) => h("tr", {}, num(fmt(a.t) + " s"), cell(a.text), cell(answered(a)))))];
// The agent symbol: free, or behind bars while it may not use the bus
const RAYS = [...Array(12)].map((_, i) => { const a = i * Math.PI / 6 + 0.13, r = i % 2 ? 8.6 : 10; return `M${(12 + 2.2 * Math.cos(a)).toFixed(2)} ${(12 + 2.2 * Math.sin(a)).toFixed(2)}L${(12 + r * Math.cos(a)).toFixed(2)} ${(12 + r * Math.sin(a)).toFixed(2)}`; }).join("");
function agentButton(s) {
  const free = s.agent_allowed && (s.simulated || s.mode !== "listen"), listen = !s.simulated && s.mode === "listen", set = guard(async () => { live.state = await api("POST", "/agent-access", { approve: !s.agent_allowed }); header(true); });
  const text = listen ? "Claude is locked out: with Listen only nobody may send" : free ? "Claude and other AI agents may use the bus. Click to lock them out" : "Claude and other AI agents are locked out: they can read logs but not use the bus. Click to let them";
  return h("button", { class: `claude ${free ? "" : "locked"}`, title: text, "aria-label": free ? "AI agent: allowed" : "AI agent: locked out", "aria-pressed": String(free), onclick: () => listen ? toast(text) : free || s.simulated ? set() : ask("Let Claude use the bus?", s.mode === "full" ? "Claude and other AI agents may then start runs, change signals and ask the ECU on the real bus. Writing diagnostic requests still ask you first. A new connection locks them out again." : "Claude and other AI agents may then ask the ECU by diagnosis and start runs that send no vehicle messages. A new connection locks them out again.", "Allow", set) },
    h("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, h("path", { class: "rays", d: RAYS }), !free && h("path", { class: "bars", d: "M3 4h18M3 20h18M6 4v16M10 4v16M14 4v16M18 4v16" })));
}
function updateRun() {
  const r = state().loop, on = r?.state === "running", endless = on && r.duration_s == null, hold = on && r.held;
  document.querySelector(".topbar").classList.toggle("running", on); document.querySelector(".topbar").classList.toggle("held", Boolean(hold)); showPrompt(on ? r.prompt : null);
  const time = on && (r.activity ? `${r.activity} …` : `${fmt(r.t)} s${endless ? "" : ` of ${fmt(r.duration_s)} s`}`);
  $("run-state").replaceChildren(...(busy === "run" ? ["Starting …"] : r ? [`Run ${r.number} `, badge(on ? hold ? "on hold" : "running" : STATES[r.state][0], on ? hold ? "warn" : "info" : STATES[r.state][1]), on ? ` ${time}` : ""] : []));
  if (on && narrow.matches) $("subtitle").textContent = `Run ${r.number}: ${hold ? "on hold, " : ""}${time}`;
  $("run-progress").hidden = !on || endless || !r.duration_s; $("run-progress").value = on ? r.progress : 0;
  $("run-start").disabled = on || Boolean(busy); $("run-hold").disabled = !on || !r.scenario; $("run-stop").disabled = !on;
  if (on && r.prompt) $("run-hold").disabled = true;
  const label = hold ? "Continue" : "Hold"; $("run-hold").title = hold ? label : "Hold: freezes the scenario, messages keep running"; $("run-hold").setAttribute("aria-label", label); $("run-hold").classList.toggle("active", Boolean(hold));
}
const narrow = matchMedia("(max-width:820px)");
$("run-start").onclick = guard(startRun);
$("run-hold").onclick = guard(async () => { await api("POST", "/loop/hold", { approve: !state().loop.held }); });
$("run-stop").onclick = guard(() => api("DELETE", "/loop"));
function updateMain(force) {
  if (!$("stage")) return;
  const s = state(), r = s.loop, on = r?.state === "running";
  if (drawnRunning !== on) { drawnRunning = on; reload().catch((e) => toast(e.message)); return; }  // choices lock during a run and open again after it
  const ids = (x) => new Set(live.messages.filter((m) => m.sender.startsWith(x)).map((m) => m.id)), received = new Set(live.messages.filter((m) => m.sender === "bus" || m.sender.startsWith("ecu")).map((m) => m.id)).size, faults = s.fault_memory?.codes, sends = on && r.script !== "silent" && !r.activity;
  $("stage").classList.toggle("sending", sends); $("stage").classList.toggle("asking", on && Boolean(r.diagnostic)); $("node-agent").classList.toggle("on", on && r.actor.startsWith("agent"));
  $("flow-sent").textContent = sends ? `${ids("emulator").size - r.muted.length} messages running${r.muted.length ? `, off: ${r.muted.join(", ")}` : ""}` : on ? "sends nothing" : "ready";
  updateLogger(); updateReports();
  $("flow-received").textContent = `${received} message${received === 1 ? "" : "s"} received`;
  put($("flow-faults"), faults ? `${faults.filter((d) => d.active).length} active faults, ${faults.length} stored` : "ready");
  const x = on && !r.activity && r.duration_s ? r.t / r.duration_s * 200 : 0; document.querySelectorAll(".playhead").forEach((l) => { l.setAttribute("x1", x); l.setAttribute("x2", x); l.classList.toggle("on", x > 0); });
  const key = JSON.stringify([r?.number, r?.state, r?.checks, r?.faults, r?.diagnostic_error, r?.error, r?.listen, r?.identify, r?.timeline, r?.sounds, r?.answers, r?.results]);
  if (key !== lastRun || force || !$("report").childElementCount) { $("report").replaceChildren(...(r ? [card(null, h("div", { class: "row" }, h("h3", { style: "flex:1;margin:0" }, `Result of run ${r.number}`), h("button", { onclick: noteObservation }, "Note observation")), reportView(r))] : [])); if (r && !on && (key !== lastRun || !$("charts").childElementCount)) loopCharts().catch((e) => toast(e.message)); lastRun = key; }
}
const STATES = { running: ["running", "info"], done: ["done", "ok"], error: ["error", "bad"], stopped: ["stopped", "warn"] };
function listenView(l) {
  return [h("h4", {}, `Listening: ${fmt(l.frames)} frames in ${fmt(l.seconds)} s`), l.hint && h("p", {}, l.hint),
    l.expected.length > 0 && h("p", {}, badge(`${l.expected.filter((e) => e.seen).length} of ${l.expected.length} known messages`, l.expected.every((e) => e.seen) ? "ok" : "warn"), " ", l.expected.map((e) => `${e.id} ${e.seen ? "seen" : "missing"}`).join(", ")), l.expected.length > 0 && state().tips.listen && h("p", { class: "muted small" }, state().tips.listen),
    l.messages.length > 0 && table(["ID", "Name in DBC", "Cycle", "Count"], l.messages.map((m) => h("tr", {}, cell(mono(hex(m.id, m.ext))), cell(m.name || h("span", { class: "muted" }, "unknown")), num(m.period_ms ? fmt(m.period_ms) + " ms" : "–"), num(fmt(m.count)))))];
}
function identifyView(i) {
  return [h("h4", {}, "Identity"), h("div", { class: "identity" }, h("b", { class: "big" }, i.variant || (i.reachable ? "Variant open" : "No answer")), i.variant && badge("fits exactly", "ok")), i.hint && h("p", {}, i.hint),
    table(["Identifier", "Answer"], i.answers.map((a) => h("tr", {}, cell(a.name || "–", " ", h("small", { class: "muted mono" }, a.did)), cell(a.result === "positive" ? [a.value || h("span", { class: "muted" }, "empty"), a.fields?.map((f) => h("div", { class: "small muted" }, `${f.name}: ${f.value}`))] : h("span", { class: "muted" }, a.text))))), state().tips.identify && h("p", { class: "muted small" }, state().tips.identify),
    i.findings?.length > 0 && h("p", { class: "muted small" }, `Logged with source as ${i.findings.join(", ")}. `, go("Open findings", "project", "Findings"))];
}
const timelineView = (l) => [h("h4", {}, "What changed in the fault memory"), table(["Time", "Trouble code", "Now", "Switched off", "Scenario"], l.map((x) => h("tr", {}, num(fmt(x.t) + " s"), cell(x.sae || x.code, " ", h("small", { class: "muted" }, x.text)), cell(badge(x.state, x.state === "active" ? "bad" : x.state === "gone" ? "ok" : "warn")), cell(x.off.join(", ") || "–"), cell(h("small", { class: "muted" }, Object.entries(x.scenario).map(([k, v]) => `${k.split(".")[1]} ${fmt(v)}`).join(", ") || "–")))))];

const dtcView = (d, extra) => h("div", { class: "item" }, h("div", {}, h("b", {}, d.sae || d.code), " ", d.text || "No definition", h("br"), h("small", { class: "muted mono" }, `${d.code} · Status 0x${d.status.toString(16).toUpperCase().padStart(2, "0")}`), d.condition && h("div", { class: "small muted" }, "Set when: " + d.condition), d.effect && h("div", { class: "small muted" }, "Effect: " + d.effect), extra?.[1]), extra?.[0], badge(d.active ? "active" : "stored", d.active ? "bad" : "warn"));
// Diagnostics: every answer appears in the row that asked --------------------
let got = {}, readings = {}, progress = null;
const clean = (r) => r.replace(/\s/g, "").toUpperCase();
async function uds(request, confirmed = false) {
  request = clean(request);
  const r = await api("POST", "/uds", { request, confirmed });
  if (r.result === "approval_required") throw new Error("This service needs a confirmation");
  got[request] = r; document.querySelectorAll(`[data-answer="${request}"]`).forEach((el) => el.replaceChildren(...answerView(r)));
  return r;
}
function answerView(r) {
  if (!r) return [h("span", { class: "muted small" }, "not read yet")];
  const value = (f) => h("div", { class: "value" }, r.fields.length > 1 && h("span", { class: "muted small" }, f.name + " "), h("span", { class: f.raw === f.value ? "mono" : "read" }, f.label ?? (f.value === "" ? "empty" : fmt(f.value))), f.unit && " " + unit(f.unit), " ", f.error && badge(f.error, "bad"), f.status !== "source_verified" && f.status !== "simulated" && evidence(f.status));
  return [r.result !== "positive" ? h("div", {}, badge(r.result === "timeout" ? "no answer" : "rejected", "bad"), " ", r.text) : r.fields ? h("div", {}, r.fields.map(value)) : h("div", {}, badge("done", "ok")),
    h("details", { class: "small muted" }, h("summary", {}, clock(r.t).slice(0, 8), r.simulated && " · simulated"), h("div", { class: "mono" }, "→ " + r.request), h("div", { class: "mono" }, "← " + (r.response || "none")), h("div", {}, `${fmt(r.ms)} ms, ${who(r.actor)}`))];
}
const answer = (request) => { request = clean(request); return h("div", { class: "answer", "data-answer": request, "aria-live": "polite" }, answerView(got[request])); };
async function readAll(group, list, read) {
  if (progress) return;
  const since = Date.now() / 1000 - 0.05; let n = 0, any = false;
  try {
    for (const d of list) { progress = `${++n} of ${list.length}`; if ($("read-all")) $("read-all").textContent = "Reading " + progress; const r = await uds(read(d)); if (r.result !== "timeout") any = true; if (r.result === "timeout" && n === 1) throw new Error("No answer. Check the connection, nothing else was tried."); }
  } finally { progress = null; if (any) readings[group] = await api("POST", "/readings", { group, since }); render(); }
}
function readingNote(group) {
  const r = readings[group]; if (!r) return h("p", { class: "small muted", style: "margin:6px 0 0" }, "Read all also saves the values with their meaning under Runs.");
  return h("p", { class: "small", style: "margin:6px 0 0" }, badge("saved", "ok"), ` ${r.values.length} values at ${clock(r.t).slice(0, 8)}. `, !r.compared_with ? "First record of this kind. " : r.changed.length ? h("b", {}, `Changed since the last record: ${r.changed.map((c) => `${c.name} ${c.before} → ${c.now}`).join(", ")}. `) : "No change since the last record. ", h("button", { class: "link", onclick: () => { sessionId = r.session; goto("runs"); } }, "Open"));
}
const fieldLabel = (s) => s.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
function codingEditor(d, read) {
  const resp = got[read(d)]?.response, curHex = resp ? resp.slice(9).replace(/\s+/g, "") : null;
  const need = Math.max(1, ...d.fields.map((f) => (f.byte || 0) + Math.ceil(((f.length || 8) + (f.bit || 0)) / 8)));
  const len = Math.max(need, curHex ? curHex.length / 2 : 0);
  const work = Array.from({ length: len }, (_, i) => (curHex ? parseInt(curHex.substr(i * 2, 2), 16) || 0 : 0));
  const getF = (f) => (work[f.byte || 0] >> (f.bit || 0)) & ((1 << (f.length || 8)) - 1);
  const out = h("b", { class: "mono", id: "coding-result-" + d.id });
  const refresh = () => { out.textContent = "0x" + work.map((b) => b.toString(16).toUpperCase().padStart(2, "0")).join(" "); };
  const setF = (f, v) => { const sh = f.bit || 0, mask = ((1 << (f.length || 8)) - 1) << sh; work[f.byte || 0] = (work[f.byte || 0] & ~mask) | ((v << sh) & mask); refresh(); };
  const row = (f) => {
    const cur = curHex ? getF(f) : null, opts = f.options;
    let ctrl;
    if ((f.length || 8) === 1 && opts) { const cb = h("input", { type: "checkbox", "aria-label": fieldLabel(f.name), checked: cur === 1, onchange: () => setF(f, cb.checked ? 1 : 0) }); ctrl = h("label", { class: "cb" }, cb, h("span", {}, (opts["1"] || "on") + " / " + (opts["0"] || "off"))); }
    else if (opts) ctrl = pick(fieldLabel(f.name), Object.entries(opts).map(([v, tx]) => [v, v + " \u00b7 " + tx]), String(cur ?? ""), (v) => setF(f, parseInt(v)));
    else { const inp = h("input", { type: "number", min: 0, max: (1 << (f.length || 8)) - 1, value: cur ?? 0, class: "mono", style: "width:5em", oninput: () => setF(f, parseInt(inp.value) || 0) }); ctrl = inp; }
    const bits = f.length ? "bit " + (f.bit || 0) + (f.length > 1 ? "\u2013" + ((f.bit || 0) + f.length - 1) : "") : "";
    return h("div", { class: "cfield" }, h("span", { class: "cname", title: f.name }, fieldLabel(f.name)), ctrl, h("small", { class: "muted mono" }, bits));
  };
  refresh();
  const write = () => ask("Write coding", `${d.name} (${d.id}) \u2192 ${out.textContent}. ${curHex ? "Value now: 0x" + curHex.toUpperCase() + "." : "Not read yet, so you could not go back."}${d.warning ? " " + d.warning : ""}`, "Write",
    async () => { const hex = work.map((b) => b.toString(16).padStart(2, "0")).join("").toUpperCase(); const w = await uds("2E" + d.id.slice(2) + hex, true); if (w.result !== "positive") toast(`Not written: ${w.text}`); await uds(read(d)); }, true);
  return h("div", { class: "coding-editor" }, !curHex && h("p", { class: "small muted" }, "Read first to preselect the current values."),
    h("div", { class: "coding-grid" }, d.fields.map(row)),
    h("div", { class: "row coding-result" }, h("span", { class: "muted small" }, "Result "), out, h("button", { class: "danger", disabled: state().mode !== "full", onclick: write }, "Write")));
}
async function diagnostics() {
  got = { ...got, ...await api("GET", "/answers") };
  const groups = { Measurements: [], Identification: [], "Fault memory": null, "Output tests": null, Coding: [] };
  for (const d of defs.dids) (groups[d.group] || groups.Measurements).push(d);
  const read = (d) => "22" + d.id.slice(2).padStart(4, "0");
  const confirm = (title, text, request, label) => ask(title, text, label, () => uds(request, true), true);
  const locked = state().mode !== "full", mute = state().mode === "listen";
  let body;
  if (groups[sub]) body = card(null, h("div", { class: "row" }, h("h3", { style: "flex:1;margin:0" }, `${groups[sub].length} identifiers`),
    h("button", { class: "primary", id: "read-all", disabled: mute || Boolean(progress), onclick: guard(() => readAll(sub, groups[sub], read)) }, progress ? "Reading " + progress : "Read all")), readingNote(sub),
    groups[sub].map((d) => { const hasEditor = sub === "Coding" && d.writable && d.fields && (d.fields.length > 1 || d.fields.some((f) => f.options)); return h("div", { class: "item did" + (hasEditor ? " coded" : "") }, h("div", {}, d.name, " ", d.status !== "source_verified" && evidence(d.status), h("br"), h("small", { class: "muted mono" }, d.id)), h("div", {}, answer(read(d)), d.writable && got["2E" + d.id.slice(2)]),
      h("div", { class: "row" }, h("button", { disabled: mute, onclick: guard(() => uds(read(d))) }, "Read"),
        sub === "Coding" && d.writable && !hasEditor && h("button", { class: "danger", disabled: locked, onclick: () => { const v = prompt(`New value for ${d.name} as hex`); if (v) ask("Write coding", `${d.name} (${d.id}) will be set to ${v}. ${got[read(d)]?.response ? "Value now: " + got[read(d)].response.slice(9) + "." : "The old value has not been read yet, so you could not go back."}${d.warning ? " Warning: " + d.warning : ""}`, "Write", async () => { const w = await uds("2E" + d.id.slice(2) + v, true); if (w.result !== "positive") toast(`Not written: ${w.text}`); await uds(read(d)); }, true); } }, "Write")),
      hasEditor && codingEditor(d, read)); }))
  else if (sub === "Fault memory") { const r = got["1902FF"], clear = got["14FFFFFF"];
    body = [card(null, h("div", { class: "row" }, h("h3", { style: "flex:1;margin:0" }, r?.dtcs ? `${r.dtcs.length} stored, ${r.dtcs.filter((d) => d.active).length} active` : "Fault memory"), h("button", { class: "primary", disabled: mute, onclick: guard(async () => { await uds("1902FF"); render(); }) }, "Read"),
      h("button", { class: "danger", disabled: locked, onclick: () => ask("Clear fault memory", "All entries and their environment data will be lost in the ECU.", "Clear", async () => { const c = await uds("14FFFFFF", true); toast(c.result === "positive" ? "Fault memory cleared" : `Not cleared: ${c.text || "no answer"}`); await uds("1902FF"); render(); }, true) }, "Clear")),
      !r ? h("p", { class: "muted" }, "Not read yet.") : !r.dtcs ? h("p", {}, badge(r.text, "bad")) : [h("p", { class: "small muted" }, `Read at ${clock(r.t).slice(0, 8)}`, r.simulated && " · simulated", r.untested?.length > 0 && ` · ${r.untested.length} more codes not tested by the ECU yet`), r.dtcs.length ? r.dtcs.slice().sort((a, b) => b.active - a.active).map((d) => { const ask6 = ["01", "02"].map((n) => `1906${d.code.slice(2)}${n}`); return dtcView(d, [h("button", { disabled: mute, onclick: guard(async () => { for (const q of ask6) await uds(q); render(); }) }, "Conditions"), ask6.some((q) => got[q]) && h("div", { class: "small" }, "Conditions when it was set (raw, layout not decoded yet):", ask6.map((q, i) => got[q] && h("div", { class: "mono" }, `record ${i + 1}: ${got[q].result === "positive" ? got[q].response.slice(18) || "empty" : got[q].text}`)))]); }) : h("p", {}, badge("No trouble code stored", "ok"))]),
      h("details", { class: "card" }, h("summary", {}, `All ${defs.dtcs.length} trouble codes this variant can report`), table(["Code", "Meaning"], defs.dtcs.map((d) => h("tr", {}, cell(mono(d.sae || d.wire || "–")), cell(d.text || "–", " ", d.status !== "source_verified" && evidence(d.status))))))]; }
  else body = card(null, h("p", { class: "muted" }, "Every start is confirmed individually."), defs.routines.length ? defs.routines.map((r) => { const requests = r.actions.map((a) => clean(a.request)), last = Object.values(got).filter((x) => requests.some((q) => clean(x.request).startsWith(q))).sort((a, b) => b.t - a.t)[0];
    return h("div", { class: "item did" }, h("div", {}, r.name, h("br"), h("small", { class: "muted mono" }, r.id)), h("div", { class: "answer" }, last ? answerView(last) : h("span", { class: "muted small" }, r.actions.every((a) => a.blocked) ? "part of flash programming, blocked" : "not started yet")),
      h("div", { class: "row" }, r.actions.filter((a) => !a.blocked).map((a) => h("button", { disabled: locked, onclick: () => {
        const extra = a.fields.length ? prompt(`${a.label}: parameters as hex\n` + a.fields.map((f) => `${f.name} (${f.length ? f.length + " bit" : "variable"}${f.unit ? ", " + unit(f.unit) : ""})`).join("\n")) : "";
        if (extra != null) ask(r.name, `${a.label}: send ${a.request} ${extra}?`, "Send", async () => { await uds(a.request + extra, true); render(); }, true); } }, a.label)))); }) : "No routines in this variant.");
  const input = h("input", { class: "mono", placeholder: "22 F1 9E", "aria-label": "UDS request as hex", style: "flex:1", value: rawText, oninput: () => { rawText = input.value; } }), rawBox = h("div", { class: "answer" }, got[clean(rawText)] && answerView(got[clean(rawText)]));
  return [accessNote(["Output tests"].includes(sub) ? "full" : mute ? "read" : "full", mute ? "Nothing can be read." : "Output tests and writing are locked."),
    h("div", { class: "tabs" }, Object.keys(groups).map((g) => h("button", { class: g === sub && "active", onclick: () => { sub = g; render(); } }, g))), body,
    h("details", { class: "card", open: Boolean(rawText) }, h("summary", {}, "Own request for unknown identifiers"), h("div", { class: "row", style: "margin-top:8px" }, input, h("button", { disabled: mute, onclick: guard(async () => { const v = clean(input.value); if (!/^([0-9A-F]{2})+$/.test(v)) throw new Error("Please enter complete hex bytes"); const send = async (c) => { const r = await uds(v, c); rawBox.replaceChildren(...answerView(r), ...(r.dtcs || []).map((d) => dtcView(d))); }; return /^(22|19|3E|10)/.test(v) ? send(false) : confirmSend(v, send); }) }, "Send")), rawBox, h("p", { class: "muted small" }, "Security access and programming are blocked."))];
}
let rawText = "";
const confirmSend = (v, send) => ask("Send writing service", v, "Send", () => send(true), true);

// Control: change something, see what the ECU makes of it, keep the observation ---------
let base = null, filter = "", controls = [], signals = null, picked = null, watch = { run: null, first: null, last: null, busy: false, on: true };
const queued = {}; let sending = false;
const UNITS = { KiloMeterPerHour: "km/h", MinutInver: "rpm", NewtoMeter: "Nm", PerCent: "%", PerCentPerSecon: "%/s", KiloWatt: "kW", MilliBar: "mbar", MeterPerSeconSquar: "m/s²", Secon: "s", Liter: "l", DegreCelsi: "°C", Volt: "V", Amper: "A" };
const unit = (u) => (u || "").replace(/^Unit_/, "").replace(/^.*$/, (x) => UNITS[x] || x);
const pinKey = () => "pins." + state().project;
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
  const base0 = localStorage["base." + state().project]; base = base0 || null;
  signals = await api("GET", "/signals" + (rev ? `?rev=${rev}` : "")); controls = [];
  const search = h("input", { type: "search", placeholder: "Find a signal or message", "aria-label": "Find a signal or message", value: filter, onchange: () => { filter = search.value.trim(); picked = null; render(); } });
  const all = signals.messages.filter((m) => !m.from_ecu).map((m) => [m, plain(m)]).filter(([, l]) => l.length), shown = all.map(([m, l]) => [m, m.name.toLowerCase().includes(q) ? l : l.filter((s) => s.name.toLowerCase().includes(q))]).filter(([, l]) => l.length);
  const pinned = pins().map((key) => { const [m] = all.find(([m]) => key.startsWith(m.name + ".")) || [], s = m?.signals.find((x) => `${m.name}.${x.name}` === key); return s && [m, s]; }).filter(Boolean);
  const own = (await api("GET", "/scripts")).emulation, chosenRun = [base, state().setup.emulation, "manual"].find((n) => own.some((x) => x.name === n));
  const source = h("select", { "aria-label": "Basis for the other signals", id: "ctrl-base", onchange: () => { base = source.value; localStorage["base." + state().project] = base; } }, own.map((x) => h("option", { selected: x.name === chosenRun }, x.name)));
  const every = (on) => guard(() => sendMessages(Object.fromEntries(all.map(([m]) => [m.name, on]))));
  setTimeout(updateControls);
  return [accessNote("full", "Signals cannot be sent."),
    card(null, h("div", { class: "row" }, h("span", { id: "ctrl-state", style: "flex:1" }), source,
      h("button", { class: "primary", id: "ctrl-start", onclick: guard(async () => { await launch({ script: source.value, note: "Controlled by hand" }); live.state = await api("GET", "/state"); render(); }) }, "Start sending"),
      h("button", { class: "danger", id: "ctrl-stop", onclick: guard(() => api("DELETE", "/loop")) }, "Stop"), h("button", { onclick: noteObservation }, "Note observation")), state().tips.control && h("p", { class: "muted small", style: "margin:8px 0 0" }, state().tips.control)),
    h("div", { class: "cols control" }, h("div", {},
      !q && pinned.length > 0 && h("section", { class: "card" }, h("div", { class: "row" }, h("h3", { style: "flex:1;margin:0" }, "Pinned signals"), h("button", { id: "ctrl-release", onclick: guard(() => api("POST", "/signals", { values: Object.fromEntries(Object.keys(state().loop?.overrides || {}).map((k) => [k, null])) })) }, "Release all")), pinned.map(([m, s]) => signalRow(m, s, true))),
      h("section", { class: "card" }, h("div", { class: "row" }, h("h3", { style: "flex:1;margin:0" }, `${all.length} messages`), search, h("button", { class: "ctrl-run", onclick: every(true) }, "All on"), h("button", { class: "ctrl-run", onclick: every(false) }, "All off")),
        h("p", { class: "muted small", style: "margin:8px 0 0" }, "Switch everything off and add messages one by one to see which the ECU needs. If this page is closed, signals set by hand go back to idle.")),
      shown.map(([m, l]) => messageCard(m, l, Boolean(q) || picked === m.name))),
      h("div", { class: "sticky" }, h("section", { class: "card", id: "ctrl-sound" }), h("section", { class: "card", id: "reaction", "aria-live": "off" })))];
}
function updateControls() {
  const run = state().loop, active = run?.state === "running", n = Object.keys(active ? run.overrides : {}).length;
  if (!$("ctrl-state")) return;
  $("ctrl-state").replaceChildren(active ? badge("sending", "ok") : badge("stopped"), active ? ` ${run.script}, DBC r${run.dbc_rev}. ${n ? n + " set by hand" : "Nothing set by hand"}${run.muted.length ? `, ${run.muted.length} message${run.muted.length === 1 ? "" : "s"} off` : ""}.` : state().mode === "full" ? " Start sending to control signals." : " Sending is locked.");
  $("ctrl-base").disabled = active; $("ctrl-start").disabled = active || state().mode !== "full"; $("ctrl-stop").disabled = !active;
  if ($("ctrl-release")) $("ctrl-release").disabled = !n;
  document.querySelectorAll(".ctrl-run").forEach((b) => { b.disabled = !active; });
  controls.forEach((update) => update());
  liveSound(); reaction();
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
  const f = active && s.loop.faults, map = (l) => Object.fromEntries(l.map((d) => [d.code, d]));
  // the diagnostic script of the run already reads the fault memory, then this page does not ask again
  if (f && f.t !== watch.ft) { if (watch.run !== s.loop.session) { watch.first = map(f.first); watch.run = s.loop.session; watch.since = Date.now(); } watch.ft = f.t; watch.last = map(f.now); watch.error = null; watch.t = Date.now(); }
  // a silent run promises that nothing is sent, so only the button asks then
  if (watch.on && active && s.loop.script !== "silent" && !watch.busy && Date.now() - (watch.t || 0) > (f ? 5000 : 3000)) readFaults();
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
    h("label", { class: "small row", style: "margin:6px 0" }, auto, "Read again every 3 s while sending, never in a silent run"),
    watch.error ? h("p", {}, badge(watch.error, "bad")) : !watch.last ? h("p", { class: "muted" }, "Fault memory not read yet.") : h("p", {}, badge(`${act} active`, act ? "bad" : "ok"), " ", badge(`${list.length - act} stored`), h("span", { class: "small muted" }, ` compared with ${new Date(watch.since).toLocaleTimeString("en-GB")}`), " ", h("button", { class: "link", onclick: () => { watch.first = watch.last; watch.since = Date.now(); watch.key = null; reaction(); } }, "Compare from now")),
    ...gone.map((d) => row({ ...d, active: false }, ["gone", "ok"])), ...list.map((d) => row(d, change(d))));
}
// Does it sound right now, and what was set when that last changed
const soundNow = () => { const r = state().loop; return r?.state === "running" ? state().instruments.microphone.now : null; };
const cause = (x) => [...Object.entries(x.hand).map(([k, v]) => `${k.split(".")[1]} ${fmt(v)}`), ...Object.entries(x.scenario).filter(([k]) => !(k in x.hand)).map(([k, v]) => `${k.split(".")[1]} ${fmt(v)}`), x.off.length && `off: ${x.off.join(", ")}`].filter(Boolean).join(", ");
const soundChange = (x) => h("tr", {}, num(fmt(x.t) + " s"), cell(badge(x.sound ? "sound" : "quiet", x.sound ? "ok" : "")), num(x.tone_hz ? `${fmt(x.tone_hz)} Hz` : "–"), cell(h("small", { class: "muted" }, cause(x) || "nothing changed by hand or scenario")));
const soundChanges = (l) => table(["Time", "Now", "Main tone", "Set at that moment"], l.map(soundChange));
let soundKey = "";
function liveSound() {
  const box = $("ctrl-sound"), r = state().loop, on = r?.state === "running", now = soundNow(), list = on ? r.sounds || [] : [], mic = state().instruments.microphone; if (!box) return;
  const key = JSON.stringify([on, Boolean(now), list.length, r?.number, mic.state, mic.text]);
  if (key !== soundKey || !box.childElementCount) { soundKey = key;
    box.replaceChildren(h("div", { class: "row" }, h("h3", { style: "flex:1;margin:0" }, "Sound"), h("span", { id: "sound-now" })), h("div", { class: "meter", "aria-hidden": "true" }, h("i", { id: "sound-level" })),
      ...(now ? list.length ? [soundChanges(list.slice(-5).reverse())] : [h("p", { class: "small muted" }, "No sound yet. Changes appear here with the values set at that moment.")] : [h("p", { class: "small muted" }, on ? mic.state === "error" ? mic.text : "The microphone is not recording this run." : "Listens as soon as you start sending. ", !on && go("Test the microphone", "main"))])); }
  $("sound-now").replaceChildren(...(now ? [badge(now.sound ? "sound" : "quiet", now.sound ? "ok" : ""), now.sound && now.tone_hz ? ` ${fmt(now.tone_hz)} Hz, +${fmt(Math.round(now.above_background_db))} dB` : ""] : []));
  $("sound-level").style.width = `${now ? Math.max(0, Math.min(100, now.above_background_db * 2)) : 0}%`;
}
function noteObservation() {
  const s = state(), run = s.loop?.state === "running" ? s.loop : null, set = Object.entries(run?.overrides || {}), acts = Object.values(watch.last || {}).filter((d) => d.active);
  const setup = [run ? `${run.script} with DBC r${run.dbc_rev}` : "nothing sent", set.length && "set by hand: " + set.map(([k, v]) => `${k} = ${fmt(v)}`).join(", "), run?.muted.length && "off: " + run.muted.join(", "), soundNow() && `microphone: ${soundNow().sound ? `sound, ${fmt(soundNow().tone_hz)} Hz, ${fmt(soundNow().above_background_db)} dB above the background` : "quiet"}`, watch.last && `active trouble codes: ${acts.map((d) => d.sae || d.code).join(", ") || "none"}`].filter(Boolean).join("; ");
  const text = h("textarea", { style: "min-height:90px;white-space:normal", placeholder: "For example: sound gets louder and higher" }), topic = h("input", { value: set.length === 1 ? `signal.${set[0][0]}.effect` : "observation" }), conf = h("select", {}, ["medium", "high", "low"].map((x) => h("option", {}, x))), d = $("dialog");
  d.replaceChildren(h("h2", {}, "Note observation"), h("label", {}, "What did you hear, see or measure?", text), h("p", { class: "small muted" }, "Saved with it: ", setup), h("details", {}, h("summary", {}, "Topic and confidence"), h("label", {}, "Topic", topic), h("label", {}, "Confidence", conf)),
    h("div", { class: "row end" }, h("button", { onclick: () => d.close() }, "Cancel"), h("button", { class: "primary", onclick: guard(async () => { const f = await api("POST", "/findings", { topic: topic.value, statement: text.value, value: null, confidence: conf.value, source: { kind: "measurement", ref: setup } }); d.close(); toast(`Saved as ${f.id} on the Findings page`); }) }, "Save"))); d.showModal(); text.focus();
}

// Runs: what was done, with setup, result and log ----------------------------
// Messages of the bus: the same view for the live bus and for a log. One row per message, opened it shows the signals.
// Built once and then only filled, so that a click never hits a row that was just replaced
const busOpen = new Set(), plotted = new Set(); let bus = null;
const busKey = (m) => `${m.sender}/${m.ext ? "x" : ""}${m.id}`, isAuto = (n) => /_(BZ|CRC)$/.test(n);
const defOf = (m) => signals?.messages.find((d) => d.id === (m.id ?? m.can_id) && Boolean(d.ext) === Boolean(m.ext));
const applies = (s, d, data) => { if (!s.mux) return true; const by = d.signals.find((x) => x.name === s.mux[0]); return !by || s.mux[1].includes(rawOf(by, data)); };
const plainText = (t) => t.replace(/_+/g, " ");
const varies = (r) => r && r.min !== r.max;
function rangeText(s, r) {
  if (!r) return "–"; if (!varies(r)) return "constant";
  if (Object.keys(s.choices).length && r.seen) return r.seen.map((x) => plainText(s.choices[x] || String(x))).join(", ");
  return `${fmt(r.min)} to ${fmt(r.max)} ${unit(s.unit)}`.trim();
}
function signalsTable(m, d) {
  const data = bytesOf(m), range = bus.stats[busKey(m)]?.signals || {};
  return h("div", { class: "decoded" }, table(["Plot", "Signal", bus.live ? "Value" : "Last value", "Min to max", "Meaning"], d.signals.map((s) => { const full = `${d.name}.${s.name}`;
    return h("tr", { "data-signal": s.name }, cell(h("input", { type: "checkbox", checked: plotted.has(full), "aria-label": `Plot ${s.name}`, onchange: (e) => { e.target.checked ? plotted.add(full) : plotted.delete(full); bus.drawn = 0; drawTracks(); } })), cell(s.name),
      cell(h("b", {}, applies(s, d, data) ? plainText(valueOf(s, data)) : "–")), h("td", { class: varies(range[s.name]) && !isAuto(s.name) ? "varies" : "muted", "data-range": "" }, rangeText(s, range[s.name])), cell(h("small", { class: "muted" }, s.comment || (/_CRC$/.test(s.name) ? "Checksum" : /_BZ$/.test(s.name) ? "Rolling counter" : "")))); })));
}
const logSignals = (d, data) => h("div", { class: "decoded" }, table(["Signal", "Value"], d.signals.filter((s) => applies(s, d, data)).map((s) => h("tr", {}, cell(s.name), cell(h("b", {}, plainText(valueOf(s, data))))))));
const changing = (m) => { const l = Object.entries(m?.signals || {}).filter(([n, r]) => varies(r) && !isAuto(n)).map(([n]) => n); return l.length ? `changes: ${l.slice(0, 3).join(", ")}${l.length > 3 ? ` and ${l.length - 3} more` : ""}` : m && !m.name && m.payloads > 1 ? `${m.payloads} different contents` : ""; };
function updateBus() {
  const box = $("bus"); if (!box || !signals || !bus) return;
  const list = bus.live ? live.messages : bus.list, shape = JSON.stringify([signals.rev, list.map((m) => [busKey(m), busOpen.has(busKey(m))])]);
  if (shape !== bus.shape) { bus.shape = shape;
    const toggle = (k) => () => { busOpen.has(k) ? busOpen.delete(k) : busOpen.add(k); updateBus(); [...box.querySelectorAll("[data-toggle]")].find((b) => b.dataset.toggle === k)?.focus(); };
    box.replaceChildren(list.length ? table(["Message", "Sender", bus.live ? "Data" : "Last data", "Cycle", "Count", "Origin"], list.flatMap((m) => { const k = busKey(m), d = defOf(m), open = d && busOpen.has(k);
      return [h("tr", { "data-row": k }, cell(d ? h("button", { class: "link fold", "data-toggle": k, "aria-expanded": String(Boolean(open)), onclick: toggle(k) }, h("span", { "aria-hidden": "true" }, open ? "▾ " : "▸ "), mono(hex(m.id, m.ext)), ` ${d.name}`) : [mono(hex(m.id, m.ext)), " ", h("small", { class: "muted" }, m.sender === "diagnostics" || m.id === parseInt(state().transport.response_id, 16) ? "diagnosis" : "not in the DBC")], h("div", { class: "small varies", "data-f": "changes" })),
        cell(badge(m.sender, m.sender === "emulator" ? "info" : m.sender === "diagnostics" ? "warn" : "")), cell(h("span", { class: "mono", "data-f": "data" })), h("td", { class: "num", "data-f": "cycle" }), h("td", { class: "num", "data-f": "count" }), cell(h("small", { class: "muted", "data-f": "origin" }))),
        open && h("tr", { "data-open": k }, h("td", { colspan: 6 }, signalsTable(m, d)))].filter(Boolean); })) : h("p", { class: "muted" }, bus.live ? "None yet. Start a run or connect an ECU that sends on its own." : "No message was recorded.")); }
  const put = (el, t) => { if (el && el.textContent !== t) el.textContent = t; }, by = (n) => Object.fromEntries([...box.querySelectorAll(`[data-${n}]`)].map((r) => [r.dataset[n], r])), rows = by("row"), opened = by("open");
  for (const m of list) { const k = busKey(m), f = (n) => rows[k]?.querySelector(`[data-f=${n}]`), stat = bus.stats[k];
    put(f("data"), m.data); put(f("cycle"), m.period_ms ? fmt(Math.round(m.period_ms)) + " ms" : "–"); put(f("count"), fmt(m.count)); put(f("origin"), m.origin || ""); put(f("changes"), changing(stat));
    if (stat?.gaps_ms && f("cycle")) f("cycle").title = `Shortest gap ${fmt(stat.gaps_ms[0])} ms, longest ${fmt(stat.gaps_ms[1])} ms`;
    if (opened[k]) { const d = defOf(m), data = bytesOf(m); opened[k].querySelectorAll("[data-signal]").forEach((r) => { const s = d.signals.find((x) => x.name === r.dataset.signal), range = stat?.signals[s.name], cellOf = r.querySelector("[data-range]");
      put(r.querySelector("b"), applies(s, d, data) ? plainText(valueOf(s, data)) : "–"); put(cellOf, rangeText(s, range)); cellOf.className = varies(range) && !isAuto(s.name) ? "varies" : "muted"; }); } }
}
// Ranges and plots come from the service, which has seen every frame. The page itself only sees a few per second
async function followBus() {
  const b = bus; if (!b?.live || b.busy || !$("bus") || Date.now() < b.next) return; b.busy = true; const t = Date.now();
  try { const r = await api("GET", "/traffic/live"); b.stats = Object.fromEntries(r.messages.map((m) => [busKey(m), m])); if (b === bus) { updateBus(); await drawTracks(); } } catch (e) { console.warn(e.message); } finally { b.busy = false; b.next = Date.now() + Math.max(1000, 5 * (Date.now() - t)); }
}
async function drawTracks() {
  const box = $("tracks"), b = bus; if (!box || !b) return;
  $("tracks-card").hidden = !plotted.size; if (!plotted.size) { box.replaceChildren(); return; }
  const known = [...plotted].filter((n) => { const i = n.indexOf("."), m = signals.messages.find((x) => x.name === n.slice(0, i)); return m?.signals.some((x) => x.name === n.slice(i + 1)); });
  const turn = b.drawing = (b.drawing || 0) + 1, r = known.length ? await api("GET", `/traffic/${b.sid}/signals?names=${encodeURIComponent(known.join(","))}${b.last ? `&last=${b.last}` : ""}`) : { signals: [] };
  if (bus !== b || b.drawing !== turn || box.matches(":hover") && b.live && b.drawn) return;  // do not pull the picture away from under the pointer
  b.drawn = 1; b.tracks = r.signals; const missing = known.filter((n) => !r.signals.some((x) => x.name === n));
  box.replaceChildren(...[r.signals.length > 0 && tracks(r.signals, box.clientWidth || 600), missing.length > 0 && h("p", { class: "small muted" }, `Not on the bus here: ${missing.join(", ")}`)].filter(Boolean));
}
// One signal below the other with a common time axis: different units never share a scale
function tracks(list, W) {
  const L = 8, R = 8, HEAD = 22, BODY = 64, H = HEAD + BODY + 10, t0 = Math.min(...list.map((s) => s.points[0][0])), t1 = Math.max(...list.map((s) => s.points.at(-1)[0]), t0 + 0.1), X = (t) => L + (t - t0) / (t1 - t0) * (W - L - R), total = H * list.length + 20;
  const text = (s, v) => { const c = s.choices[String(v)] ?? s.choices[v.toFixed(1)]; return c ? `${plainText(c)} (${fmt(v)})` : `${fmt(v)} ${unit(s.unit)}`.trim(); }, at = (s, t) => { let v = null; for (const p of s.points) { if (p[0] > t) break; v = p[1]; } return v; };
  const several = (s) => list.filter((x) => x.name === s.name).length > 1;
  const cross = h("line", { y1: HEAD, y2: total - 20, stroke: "#5b6370", visibility: "hidden" }), now = h("text", { y: total - 5, "text-anchor": "middle", class: "now", visibility: "hidden" }), values = [];
  const svg = h("svg", { width: W, height: total, role: "img", "aria-label": `Course of ${list.map((s) => s.name).join(", ")}` }, list.map((s, i) => { const top = i * H + HEAD, span = s.max - s.min, Y = (v) => span ? top + BODY - 5 - (v - s.min) / span * (BODY - 10) : top + BODY / 2;
      let path = ""; s.points.forEach(([t, v], k) => { path += k ? `H${X(t).toFixed(1)}V${Y(v).toFixed(1)}` : `M${X(t).toFixed(1)} ${Y(v).toFixed(1)}`; });
      const value = h("text", { x: W - R, y: top - 7, "text-anchor": "end", class: "now" }, span ? `${text(s, s.min)} to ${text(s, s.max)}` : `constant ${text(s, s.min)}`); values.push([s, value, value.textContent]);
      return [h("rect", { x: L, y: top, width: W - L - R, height: BODY, fill: "#f7f9fb" }), h("text", { x: L, y: top - 7, class: "track-name" }, s.name.split(".")[1] + (several(s) ? ` (${s.sender})` : "")), value, h("path", { d: path, fill: "none", stroke: "#0f6cbd", "stroke-width": 2, "stroke-linejoin": "round" })]; }),
    [0, 0.5, 1].map((f) => h("text", { x: X(t0 + (t1 - t0) * f), y: total - 5, "text-anchor": f === 1 ? "end" : f ? "middle" : "start", class: "axis" }, `${fmt(Math.round((t1 - t0) * f * 10) / 10)} s`)), cross, now);
  svg.addEventListener("pointermove", (e) => { const x = Math.min(W - R, Math.max(L, (e.clientX - svg.getBoundingClientRect().left) / svg.getBoundingClientRect().width * W)), t = t0 + (x - L) / (W - L - R) * (t1 - t0);
    cross.setAttribute("x1", x); cross.setAttribute("x2", x); now.setAttribute("x", Math.min(W - 30, Math.max(30, x))); now.textContent = `${fmt(Math.round((t - t0) * 100) / 100)} s`; [cross, now].forEach((el) => el.setAttribute("visibility", "visible")); svg.classList.add("reading"); values.forEach(([s, el]) => { const v = at(s, t); el.textContent = v == null ? "not received yet" : text(s, v); }); });
  svg.addEventListener("pointerleave", () => { [cross, now].forEach((el) => el.setAttribute("visibility", "hidden")); svg.classList.remove("reading"); values.forEach(([, el, t]) => { el.textContent = t; }); });
  return svg;
}
// The card for a log or, without one, for the live bus
async function busCard(sid = "live") {
  const on = sid === "live"; let r; [signals, r] = await Promise.all([api("GET", "/dbc"), api("GET", `/traffic/${sid}`)]);
  bus = { sid, live: on, list: r.messages, stats: Object.fromEntries(r.messages.map((m) => [busKey(m), m])), shape: null, next: 0, last: null };
  setTimeout(() => { updateBus(); drawTracks().catch((e) => toast(e.message)); });
  const window_ = h("select", { "aria-label": "Time shown", onchange: () => { bus.last = Number(window_.value) || null; bus.drawn = 0; drawTracks().catch((e) => toast(e.message)); } }, [["", on ? "Everything so far" : "Whole log"], ["10", "Last 10 s"], ["60", "Last 60 s"]].map(([v, t]) => h("option", { value: v }, t)));
  return [h("section", { class: "card", id: "tracks-card", hidden: !plotted.size }, h("div", { class: "row" }, h("h3", { style: "flex:1;margin:0" }, "Plot"), window_, h("button", { onclick: () => { plotted.clear(); $("bus").querySelectorAll("input:checked").forEach((x) => { x.checked = false; }); drawTracks(); } }, "Clear")), h("div", { id: "tracks" })),
    card(null, h("div", { class: "row" }, h("h3", { style: "flex:1;margin:0" }, "Messages on the bus"), h("button", { onclick: () => { const l = (bus.live ? live.messages : bus.list).filter(defOf), all = l.every((m) => busOpen.has(busKey(m))); l.forEach((m) => all ? busOpen.delete(busKey(m)) : busOpen.add(busKey(m))); updateBus(); } }, "Open or close all")),
      h("p", { class: "small muted" }, `Open a message to see its signals and tick the ones to plot. Read with DBC revision ${signals.rev}.`), h("div", { id: "bus" }))];
}
const resultsView = (l) => [h("h4", {}, "What the script found"), table(["Time", "Result", "Observation"], l.map((x) => h("tr", {}, num(fmt(x.t) + " s"), cell(badge(x.ok == null ? "info" : x.ok ? "ok" : "not ok", x.ok == null ? "info" : x.ok ? "ok" : "bad")), cell(x.text))))];
// Older logs also list codes whose test never ran
const isFault = (d) => (d.status & ~0x50) !== 0;
function reportView(r) {
  const list = (title, all, kind) => { const l = all.filter(isFault); return l.length > 0 && h("p", {}, badge(title, kind), " ", l.map((d) => `${d.sae || d.code} ${d.text || ""} (${d.active ? "active" : "stored only"})`).join(", ")); }, faults = r.dtcs && [...r.dtcs.new, ...r.dtcs.remaining].filter(isFault), untested = r.faults?.untested ?? (r.dtcs ? r.dtcs.remaining.length + r.dtcs.new.length - faults.length : 0);
  return [h("p", {}, badge(...(r.held ? ["on hold", "warn"] : STATES[r.state])), ` ${[r.scenario, r.script === "silent" ? "nothing sent" : r.script].filter(Boolean).join(" on ")}, DBC r${r.dbc_rev}, started by ${who(r.actor)} `, r.simulated && evidence("simulated")), r.error && h("p", {}, badge("error", "bad"), " ", r.error), !r.error && r.diagnostic_error && h("p", {}, badge("error", "bad"), " ", r.diagnostic_error),
    r.not_sent?.length > 0 && h("p", {}, badge("no effect", "warn"), ` The scenario changes ${r.not_sent.join(", ")}, but the emulation script does not send it.`),
    r.identify && identifyView(r.identify), r.listen && listenView(r.listen), r.timeline?.length > 0 && timelineView(r.timeline), r.state === "running" && r.sounds?.length > 0 && [h("h4", {}, "When the sound changed"), soundChanges(r.sounds.slice(-20))],
    r.results?.length > 0 && resultsView(r.results), r.answers?.length > 0 && answersView(r.answers),
    r.checks.length > 0 && table(["Signal", "Last sent", "Last read", "Largest deviation", "Ratio", "Result"], r.checks.map((c) => h("tr", {}, cell(c.signal, h("br"), h("small", { class: "muted mono" }, c.did)), num(fmt(c.sent)), num(fmt(c.read)), num(fmt(c.worst)), num(fmt(c.ratio)), cell(badge(c.ok ? "match" : c.text || "deviates", c.ok ? "ok" : "bad"))))),
    r.dtcs ? [list("New trouble codes", r.dtcs.new, "bad"), list("Gone", r.dtcs.gone, "ok"), list("Remaining", r.dtcs.remaining, "warn"), !faults.length && h("p", {}, badge("No trouble code stored", "ok")), untested > 0 && h("p", { class: "small muted" }, `${untested} more codes have not been tested by the ECU yet. That is no fault.`)] : r.state !== "running" && h("p", { class: "muted" }, r.diagnostic ? "The fault memory gave no answer." : "The fault memory was not read, no diagnostic script was chosen.")];
}
async function loopCharts() { const box = $("charts"), sid = state().loop?.session; if (!box || !sid) return; const [series, sound] = await Promise.all([api("GET", `/sessions/${sid}/series`), api("GET", `/sessions/${sid}/sound`)]); box.replaceChildren(...[soundView(sound), charts(series)].flat().filter(Boolean)); }
// Versions before runs opened a log with every connection. Those that stayed empty are left out.
const entries = async () => (await api("GET", "/sessions")).filter((s) => s.kind === "run" || s.counts.uds || s.counts.frames || s.readings.length);
const logTitle = (s) => s.kind === "run" ? `Run ${s.number ?? ""}`.trim() : s.readings.length ? `Read: ${[...new Set(s.readings.map((r) => r.group))].join(", ")}` : "Work by hand";
function logRow(s) {
  const e = s.end, faults = e?.dtcs?.new.length, setup = s.start && [s.start.scenario, s.start.script].filter(Boolean).join(" on ");
  const result = s.kind === "run" ? !e ? badge(s.id === state().loop?.session && state().loop.state === "running" ? "running" : "not finished", "info") : e.state === "error" ? badge("error", "bad") : faults ? badge(`${faults} new fault${faults > 1 ? "s" : ""}`, "bad") : badge(e.state === "stopped" ? "stopped" : e.dtcs ? "no new faults" : "done", e.state === "stopped" ? "" : "ok") : s.readings.some((r) => r.changed.length) ? badge("values changed", "warn") : badge(s.readings.length ? `${s.readings.reduce((n, r) => n + r.values.length, 0)} values` : `${s.counts.uds} request${s.counts.uds === 1 ? "" : "s"}`);
  return h("div", { class: "item" }, h("div", {}, h("b", {}, logTitle(s)), " ", s.meta.note, h("br"), h("small", { class: "muted" }, [new Date(s.meta.started * 1000).toLocaleString("en-GB"), setup, fmt(s.duration_s) + " s", s.meta.simulated ? "virtual ECU" : "real ECU"].filter(Boolean).join(" · "))), result, h("button", { onclick: () => { sessionId = s.id; logOffset = 0; goto("runs"); } }, "Open"));
}
let logTable = "uds", logSender = "", logOffset = 0, onlyRuns = false;
async function runs() {
  const list = await entries(), open = list.find((s) => s.id === sessionId);
  if (open) return runDetail(open);
  const shown = list.filter((s) => !onlyRuns || s.kind === "run");
  return [card(null, h("div", { class: "row" }, h("h3", { style: "flex:1;margin:0" }, `${list.filter((s) => s.kind === "run").length} runs, ${list.filter((s) => s.kind !== "run").length} by hand`), h("button", { "aria-pressed": String(onlyRuns), onclick: () => { onlyRuns = !onlyRuns; render(); } }, onlyRuns ? "Show all" : "Runs only")), shown.length ? shown.map(logRow) : h("p", { class: "muted" }, "Nothing recorded yet."))];
}
const readingView = (r) => card(`${r.group}, read at ${clock(r.t).slice(0, 8)}`, r.simulated && h("p", {}, evidence("simulated")), r.compared_with && h("p", {}, r.changed.length ? [badge(`${r.changed.length} changed`, "warn"), " ", r.changed.map((c) => `${c.name}: ${c.before} → ${c.now}`).join(", ")] : badge("no change since the last record", "ok")),
  table(["Identifier", "Meaning", "Raw"], r.values.map((v) => h("tr", {}, cell(v.name, h("br"), h("small", { class: "muted mono" }, v.did)), cell(v.result === "positive" ? v.fields.map((f) => h("div", {}, v.fields.length > 1 && h("span", { class: "muted" }, f.name + ": "), `${f.value === "" ? "empty" : fmt(f.value)} ${unit(f.unit)}`)) : h("span", { class: "muted" }, v.text)), cell(mono(v.raw || "–"))))));
async function runDetail(s) {
  const q = new URLSearchParams({ limit: 200, offset: logOffset }); if (logTable === "frames" && logSender) q.set("sender", logSender);
  const [sound, rows, series] = await Promise.all([api("GET", `/sessions/${s.id}/sound`), api("GET", `/sessions/${s.id}/${logTable}?${q}`), api("GET", `/sessions/${s.id}/series`)]);
  const messages = await busCard(s.id);
  const opened = (r, d) => { const box = h("details", { class: "frame" }, h("summary", {}, mono(r.data))); box.addEventListener("toggle", () => { if (box.open && box.childElementCount === 1) box.append(logSignals(d, bytesOf(r))); }); return box; };
  const views = {
    uds: () => table(["Time", "Who", "Request", "Response", "Duration", "Result"], rows.map((r) => h("tr", {}, cell(clock(r.t)), cell(who(r.actor)), cell(mono(r.request)), cell(mono(r.response || "–")), num(fmt(r.ms) + " ms"), cell(r.result.fields?.map((f) => `${f.name}: ${f.label ?? fmt(f.value)} ${f.unit}`).join(", ") || r.result.dtcs?.map((d) => d.sae || d.code).join(", ") || r.result.text || r.result.result)))),
    frames: () => table(["Time", "Sender", "Message", "Data", "Origin"], rows.map((r) => { const d = defOf({ can_id: r.can_id, ext: r.ext }); return h("tr", {}, cell(clock(r.t)), cell(r.sender), cell(mono(hex(r.can_id, r.ext)), d && ` ${d.name}`), cell(d ? opened(r, d) : mono(r.data)), cell(h("small", { class: "muted" }, r.origin))); })),
    events: () => table(["Time", "Who", "Event", "Details"], rows.map((r) => h("tr", {}, cell(clock(r.t)), cell(who(r.actor)), cell(r.kind), cell(h("details", {}, h("summary", {}, "Show"), h("pre", { class: "diff" }, Object.entries(r.detail).map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`).join("\n"))))))) };
  const download = guard(async () => { const url = URL.createObjectURL(await api("GET", `/sessions/${s.id}/${logTable}/csv`)); h("a", { href: url, download: `${s.id}_${logTable}.csv` }).click(); setTimeout(() => URL.revokeObjectURL(url), 1000); });
  const st = s.start, again = guard(async () => { await configure({ emulation: st.script, scenario: st.scenario ?? null, diagnostic: st.diagnostic ?? null, ...(plan.some((x) => x.id === s.meta.step) && { step: s.meta.step }) }); runNote = s.meta.note; toast(st.dbc_rev === state().dbc_rev ? "Setup loaded" : `Setup loaded. The run used DBC r${st.dbc_rev}, current is r${state().dbc_rev}.`); goto("main"); });
  const source = (label, name, text) => text && h("details", {}, h("summary", {}, `${label}: ${name}`), h("pre", { class: "diff" }, text));
  return [card(null, h("div", { class: "row" }, h("button", { onclick: () => { sessionId = null; render(); } }, "All entries"), h("b", { style: "flex:1" }, `${logTitle(s)} `, h("span", { class: "muted small" }, s.meta.note)), st && h("button", { class: "primary", onclick: again }, "Use this setup again"))),
    s.end && card("Result", reportView(s.end)), st && card("Setup of this run", source("Scenario", st.scenario, st.scenario_source), source("Emulation script", st.script, st.source), source("Diagnostic script", st.diagnostic, st.diagnostic_source), h("p", { class: "small muted" }, `DBC revision ${st.dbc_rev} · scripts as they were at the start of the run`)),
    s.readings.map(readingView), s.kind === "run" && !s.meta.simulated && !sound && h("p", { class: "small muted" }, "No sound was recorded in this run."), h("div", {}, soundView(sound), charts(series)), messages,
    card("Log", h("div", { class: "tabs" }, Object.entries({ uds: "Diagnostics", frames: "Single frames", events: "Events" }).map(([k, l]) => h("button", { class: k === logTable && "active", onclick: () => { logTable = k; logOffset = 0; render(); } }, `${l} (${fmt(s.counts[k])})`)),
      logTable === "frames" && h("select", { "aria-label": "Sender", onchange: (e) => { logSender = e.target.value; logOffset = 0; render(); } }, h("option", { value: "" }, "All senders"), Object.keys(s.senders).map((x) => h("option", { selected: x === logSender }, x))), h("button", { onclick: download }, "As CSV")),
      views[logTable](), h("div", { class: "row end" }, h("button", { disabled: !logOffset, onclick: () => { logOffset -= 200; render(); } }, "Back"), h("button", { disabled: rows.length < 200, onclick: () => { logOffset += 200; render(); } }, "Next")))];
}

// Project: everything a run is built from -------------------------------------
let part = "Setup", scriptKind = "emulation";
const KIND = { emulation: ["Emulation", "Sends the messages of the vehicle, each at its own cycle time."], scenario: ["Scenario", "Changes signals over time on top of the emulation, for example a speed ramp."], diagnostic: ["Diagnostics", "Asks the ECU during a run, for example for faults every 3 seconds."] };
async function project() {
  const parts = { Setup: projectSetup, DBC: dbcPage, "Live bus": busPage, Scripts: scriptPage, Findings: findings };
  return [h("div", { class: "tabs" }, Object.keys(parts).map((p) => h("button", { class: p === part && "active", onclick: () => { part = p; render(); } }, p))), ...await parts[part]()];
}
async function projectSetup() {
  ports = await api("GET", "/ports");
  const s = state(), running = s.loop?.state === "running", fictional = s.fictional.includes(s.profile), field = (label, ...c) => h("div", { class: "field" }, h("span", { class: "muted" }, label), h("div", {}, ...c));
  const open = (id) => step("connect", async () => { await connect(id, null, "full", false); got = {}; readings = {}; })();
  const create = () => { const d = $("dialog"), name = h("input", { placeholder: "For example: eSound left side" }), ecu = h("select", {}, Object.entries(s.profiles).map(([id, n]) => h("option", { value: id, selected: id === s.profile }, n)));
    d.replaceChildren(h("h2", {}, "New project"), h("label", {}, "Name", name), h("label", {}, "ECU definitions", ecu), h("p", { class: "small muted" }, "The project starts with the DBC and scripts of this ECU. Runs, findings and changes stay separate from other projects."), h("div", { class: "row end" }, h("button", { onclick: () => d.close() }, "Cancel"), h("button", { class: "primary", onclick: guard(async () => { const p = await api("POST", "/projects", { name: name.value, profile: ecu.value }); d.close(); open(p.id); }) }, "Create"))); d.showModal(); name.focus(); };
  return [card("Project", field("Open project", h("div", { class: "row" }, pick("Project", Object.entries(s.projects).map(([id, p]) => [id, p.name]), s.project, open, { disabled: running }), h("button", { onclick: create, disabled: running }, "New project"))),
      field("ECU definitions", s.ecu_name, h("br"), h("small", { class: "muted" }, `${defs.dids.length} identifiers, ${defs.dtcs.length} trouble codes, ${defs.routines.length} output tests`)), field("Variant", variantPick())),
    card("Interface", field("Connected", s.simulated ? "Virtual ECU" : s.adapter, " ", badge(ACCESS[s.mode][0])), s.adapter_error && h("p", {}, badge(s.adapter_error, "bad")),
      field("Use", h("div", { class: "row" }, h("button", { disabled: running || Boolean(busy) || s.simulated, onclick: step("connect", () => connect(s.project, null, "full")) }, "Virtual ECU"), !fictional && ports.map((p) => h("button", { class: p.can && s.simulated && "primary", disabled: running || Boolean(busy) || p.port === s.port, onclick: () => connectReal(p.port) }, `${p.text} (${p.port})`)))),
      fictional ? h("p", { class: "small muted" }, "This ECU is fictional, so it cannot be used on a real bus.") : !ports.some((p) => p.can) && h("p", { class: "small muted" }, "No CANable found. Plug it in and open this page again."),
      field("Access", accessSwitch(), h("small", { class: "muted" }, ACCESS[s.mode][1])), h("p", { class: "small muted" }, "A real bus always starts with listening. The project remembers the interface but never connects by itself.")),
    card("Files", field("Project folder", mono(s.folder)), field("ECU definitions", mono(s.profile_folder)), h("p", { class: "small muted" }, "The project folder holds dbc, scripts, sessions (one log file per entry), findings and readings."))];
}
async function scriptPage() {
  scripts = await api("GET", "/scripts");
  const list = scripts[scriptKind]; script = list.some((x) => x.name === script) ? script : list.some((x) => x.name === state().setup[scriptKind]) ? state().setup[scriptKind] : list[0]?.name;
  const now = list.find((x) => x.name === script), source = h("textarea", { "aria-label": "Script", spellcheck: "false", readonly: now?.builtin }); source.value = now?.source || "";
  const path = (n) => `/scripts/${scriptKind}/${n}`, copy = () => { const n = prompt("Name of the new script (a-z, 0-9, _)"); if (n) guard(async () => { await api("PUT", path(n), { source: source.value }); script = n; render(); })(); };
  return [card(null, h("div", { class: "row choice" }, Object.entries(KIND).map(([k, [label]]) => h("button", { class: k === scriptKind && "active", "aria-pressed": String(k === scriptKind), onclick: () => { scriptKind = k; script = null; render(); } }, label))), h("p", { class: "muted" }, KIND[scriptKind][1]),
    list.length ? [h("div", { class: "row", style: "margin-bottom:8px" }, pick("Script", list.map((x) => [x.name, x.name]), script, (v) => { script = v; render(); }), h("button", { class: "primary", disabled: now?.builtin, onclick: guard(async () => { await api("PUT", path(script), { source: source.value }); toast("Saved, the old version is kept"); }) }, "Save"), h("button", { onclick: copy }, "Save as copy"), h("button", { disabled: state().setup[scriptKind] === script, onclick: guard(async () => { await configure({ [scriptKind]: script }); toast(`The next run uses ${script}`); render(); }) }, "Use in next run")), now?.builtin && h("p", { class: "small muted" }, "Generated from the DBC, cannot be edited.") , source] : h("p", { class: "muted" }, "No script of this kind yet."))];
}
const busPage = () => busCard();
// DBC: bytes as rows, bits 7 to 0 as columns, every signal as a coloured block with its name ----------
let dbcView = "Layout", dbcMsg = null, dbcSig = null, dbcFind = "", bitSeen = {}, dbcNow = null;
const TINT = [["#dceafa", "#2b6cb0"], ["#fde6d5", "#b4530a"], ["#dcf2e3", "#1f7a42"], ["#ebe2fa", "#6b42b8"], ["#fbe3ec", "#ad2f63"], ["#d8f1f1", "#13716f"], ["#f8efc9", "#8a6400"], ["#e6e9d8", "#5b6b21"]];
// Bit numbers as in the DBC (byte * 8 + bit), least significant first
function bitsOf(s) { if (s.order === "little_endian") return Array.from({ length: s.length }, (_, i) => s.start + i); const out = []; let p = s.start; for (let i = 0; i < s.length; i++) { out.unshift(p); p = p % 8 ? p - 1 : p + 15; } return out; }
const bytesOf = (m) => m ? m.data.replace(/\s/g, "").match(/../g)?.map((x) => parseInt(x, 16)) || [] : null;
const liveOf = (id, ext) => live.messages.filter((m) => m.id === id && Boolean(m.ext) === Boolean(ext)).at(-1);
function rawOf(s, data) { let v = 0n; const bits = bitsOf(s); bits.forEach((p, i) => { if ((data[p >> 3] ?? 0) >> (p & 7) & 1) v |= 1n << BigInt(i); }); if (s.signed && v >> BigInt(bits.length - 1) & 1n) v -= 1n << BigInt(bits.length); return Number(v); }
function valueOf(s, data) { if (!data) return null; const n = rawOf(s, data); return s.choices[n] ? `${s.choices[n]} (${n})` : `${fmt(n * s.factor + s.offset)} ${unit(s.unit)}`; }
// Remembers which bits ever changed: that is where an unknown message carries information
function watchBits() {
  for (const m of live.messages) { const k = `${m.ext ? "x" : ""}${m.id}`, d = bytesOf(m), w = bitSeen[k] ??= { last: d, moved: d.map(() => 0) }; d.forEach((x, i) => { w.moved[i] |= x ^ (w.last[i] ?? x); }); w.last = d; }
  if (view === "project" && part === "DBC" && $("matrix")) updateBits();
}
function updateBits() {
  const m = dbcNow; if (!m) return; const f = liveOf(m.id, m.ext), d = bytesOf(f), w = bitSeen[`${m.ext ? "x" : ""}${m.id}`];
  document.querySelectorAll("#matrix [data-bit]").forEach((el) => { const p = Number(el.dataset.bit), t = d && p >> 3 < d.length ? d[p >> 3] >> (p & 7) & 1 : ""; if (el.textContent !== String(t)) el.textContent = t; el.classList.toggle("moved", Boolean(w && w.moved[p >> 3] >> (p & 7) & 1)); });
  document.querySelectorAll("[data-value]").forEach((el) => { const s = m.signals.find((x) => x.name === el.dataset.value); el.textContent = d && s ? valueOf(s, d) : "–"; });
  if ($("live-note")) $("live-note").textContent = f ? `Live from ${f.sender}${f.period_ms ? `, every ${fmt(Math.round(f.period_ms))} ms` : ""}. Bits that have changed are bold and underlined.` : "Not on the bus right now, so no live values.";
}
function matrix(m, choose) {
  const owner = {}; m.signals.forEach((s, i) => bitsOf(s).forEach((p) => { owner[p] ??= i; }));
  const bytes = Math.max(m.length, 1), segs = [], widest = {};
  for (let b = 0; b < bytes; b++) for (let c = 7; c >= 0;) { const o = owner[b * 8 + c]; let n = 1; while (o !== undefined && c - n >= 0 && owner[b * 8 + c - n] === o) n++; const seg = { b, c, n, o }; segs.push(seg); if (o !== undefined && n > (widest[o]?.n || 0)) widest[o] = seg; c -= n; }
  const bit = (p) => h("i", { "data-bit": p }, "");
  return h("div", { class: "matrix", id: "matrix", role: "group", "aria-label": `Bits of ${m.name}` }, h("span", { class: "corner" }, "Byte"), [7, 6, 5, 4, 3, 2, 1, 0].map((x) => h("span", { class: "bit-head" }, x)),
    segs.map((g) => { const s = m.signals[g.o], col = `grid-row:${g.b + 2};grid-column:${9 - g.c}/span ${g.n};`, bits = Array.from({ length: g.n }, (_, i) => bit(g.b * 8 + g.c - i)); const head = g.c === 7 && h("span", { class: "byte-head", style: `grid-row:${g.b + 2};grid-column:1` }, g.b);
      if (!s) return [head, h("span", { class: "bits free", style: col }, h("span", { class: "digits" }, bits))]; const auto = /_(BZ|CRC)$/.test(s.name), [bg, ink] = auto ? ["#e8eaee", "#4d5561"] : TINT[g.o % TINT.length];
      return [head, h("button", { class: `bits${s.name === dbcSig ? " picked" : dbcSig ? " faded" : ""}`, title: `${s.name}, ${s.length} bit`, "aria-label": `${s.name}, byte ${g.b}`, style: `${col}background:${bg};color:${ink};border-color:${ink}`, onclick: () => choose(s.name) }, h("span", { class: "sig" }, widest[g.o] === g ? s.name : ""), h("span", { class: "digits" }, bits))]; }));
}
async function dbcPage() {
  const d = await api("GET", "/dbc"), head = d.history.at(-1).rev; dbcRev = Math.min(dbcRev || head, head);
  const tabs = h("div", { class: "row", style: "margin-bottom:14px" }, h("div", { class: "row choice", role: "group", "aria-label": "View" }, ["Layout", "Text", "History"].map((v) => h("button", { class: v === dbcView && "active", "aria-pressed": String(v === dbcView), onclick: () => { dbcView = v; render(); } }, v))), pick("Revision", d.history.slice().reverse().map((r) => [String(r.rev), `r${r.rev}${r.rev === head ? " (current)" : ""}: ${r.message.slice(0, 50)}`]), String(dbcRev), (v) => { dbcRev = Number(v); render(); }));
  dbcNow = null;
  if (dbcView === "History") return [tabs, card("History", d.history.slice().reverse().map((r) => h("div", { class: "item" }, h("div", {}, h("b", {}, "r" + r.rev), " ", r.message, h("br"), h("small", { class: "muted" }, `${who(r.author)} · ${new Date(r.t * 1000).toLocaleString("en-GB")}`)), h("button", { onclick: () => { dbcRev = r.rev; dbcView = "Layout"; render(); } }, "View"), r.rev !== head && h("button", { onclick: guard(async () => { const n = await api("POST", `/dbc/${r.rev}/restore`); dbcRev = n.rev; toast(`r${r.rev} is current again, as r${n.rev}`); await reload(); }) }, "Restore"))))];
  if (dbcView === "Text") {
    const chosen = await api("GET", "/dbc/" + dbcRev), text = h("textarea", { "aria-label": "DBC text", spellcheck: "false" }), message = h("input", { placeholder: "What changes and why?", "aria-label": "Reason", style: "flex:1" }); text.value = chosen.text;
    return [tabs, card(`Text of revision ${dbcRev}`, chosen.diff && h("details", {}, h("summary", {}, "Change to predecessor"), diffView(chosen.diff)), text, h("div", { class: "row", style: "margin-top:8px" }, message, h("button", { class: "primary", onclick: guard(async () => { const r = await api("POST", "/dbc", { text: text.value, message: message.value, base: head }); dbcRev = r.rev; toast(`Revision ${r.rev} saved`); await reload(); }) }, "Save as new revision")))];
  }
  const [chosen, proof] = await Promise.all([dbcRev === head ? d : api("GET", "/signals?rev=" + dbcRev), api("GET", `/dbc/${dbcRev}/evidence`)]), proofOf = (m) => proof.messages.find((x) => x.id === m.id && x.ext === m.ext);
  const messages = chosen.messages.slice().sort((x, y) => x.id - y.id), known = new Set(messages.map((m) => `${m.ext}${m.id}`)), t = state().transport;
  const unknown = live.messages.filter((m, i, l) => !known.has(`${Boolean(m.ext)}${m.id}`) && ![t.request_id, t.response_id].some((x) => parseInt(x, 16) === m.id) && l.findIndex((x) => x.id === m.id && x.ext === m.ext) === i).map((m) => ({ id: m.id, ext: m.ext, name: "Unknown", length: bytesOf(m).length, signals: [], unknown: true }));
  const all = [...messages, ...unknown], keyOf = (m) => `${m.ext}${m.id}`, q = dbcFind.toLowerCase(), hit = (m) => !q || `${m.name} ${hex(m.id, m.ext)} ${m.signals.map((s) => s.name).join(" ")}`.toLowerCase().includes(q);
  const m = dbcNow = all.find((x) => keyOf(x) === dbcMsg) || all[0]; if (!m) return [tabs, card(null, "This DBC has no messages.")];
  const choose = (n) => { dbcSig = dbcSig === n ? null : n; render(); }, find = h("input", { type: "search", placeholder: "Find message or signal", "aria-label": "Find message or signal", value: dbcFind, id: "dbc-find", oninput: () => { dbcFind = find.value; document.querySelectorAll(".msg").forEach((b, i) => { b.hidden = !(dbcFind ? hitNow(all[i]) : true); }); } });
  const hitNow = (x) => `${x.name} ${hex(x.id, x.ext)} ${x.signals.map((s) => s.name).join(" ")}`.toLowerCase().includes(dbcFind.toLowerCase());
  setTimeout(updateBits);
  const picked = m.signals.find((s) => s.name === dbcSig), used = new Set(m.signals.flatMap(bitsOf)).size;
  return [tabs, h("div", { class: "dbc" }, h("section", { class: "card msgs" }, find, all.map((x) => h("button", { class: `msg${x === m ? " active" : ""}`, hidden: !hit(x), "aria-pressed": String(x === m), onclick: () => { dbcMsg = keyOf(x); dbcSig = null; render(); } }, mono(hex(x.id, x.ext)), h("b", {}, x.name, !x.unknown && mark(proofOf(x).level)), h("small", { class: "muted" }, x.unknown ? "on the bus, not in the DBC" : `${x.signals.length} signals${x.cycle_ms ? ` · ${fmt(x.cycle_ms)} ms` : ""}`))), h("div", { class: "legend small muted" }, Object.keys(MARK).map((l) => h("div", {}, mark(l), " ", MARK[l][1])))),
    h("div", {}, h("section", { class: "card" }, h("h3", {}, !m.unknown && [mark(proofOf(m).level), " "], `${m.name} `, h("span", { class: "muted mono" }, hex(m.id, m.ext))), h("p", { class: "small muted" }, `${m.length} bytes${m.cycle_ms ? `, every ${fmt(m.cycle_ms)} ms` : ""}, ${used} of ${m.length * 8} bits described. `, h("span", { id: "live-note" })), m.comment && h("p", { class: "small" }, m.comment), matrix(m, choose), picked && h("p", { style: "margin:12px 0 0" }, h("b", {}, picked.name), " now ", h("b", { "data-value": picked.name }, "–"), `, ${picked.length} bit, ${fmt(picked.min)} to ${fmt(picked.max)} ${unit(picked.unit)}. `, h("button", { class: "link", onclick: () => choose(picked.name) }, "Clear selection"))),
      originCard(m, proofOf(m), picked?.name, dbcRev),
      m.signals.length > 0 && card("Signals", table(["Signal", "Now", "Range", "Factor", "Bits"], m.signals.map((s, i) => { const b = bitsOf(s), auto = /_(BZ|CRC)$/.test(s.name); return h("tr", { class: s.name === dbcSig && "picked" }, cell(h("button", { class: "sigpick", "aria-pressed": String(s.name === dbcSig), onclick: () => choose(s.name) }, h("i", { style: `background:${auto ? "#4d5561" : TINT[i % TINT.length][1]}` }), s.name), " ", mark(proofOf(m).signals[s.name].level), s.name === dbcSig && s.comment && h("div", { class: "small muted" }, s.comment), s.name === dbcSig && Object.keys(s.choices).length > 0 && h("div", { class: "small muted" }, Object.entries(s.choices).map(([k, v]) => `${k} = ${v}`).join(", "))), h("td", { class: "read", "data-value": s.name }, "–"), cell(`${fmt(s.min)} to ${fmt(s.max)} ${unit(s.unit)}`), cell(s.factor === 1 && !s.offset ? "1" : `${fmt(s.factor)}${s.offset ? ` ${s.offset > 0 ? "+" : "−"} ${fmt(Math.abs(s.offset))}` : ""}`), cell(h("small", {}, `${s.length} bit from ${s.start}${s.order === "big_endian" ? ", big endian" : ""}${s.signed ? ", signed" : ""}`))); })))))];
}
const diffView = (t) => h("pre", { class: "diff" }, t.split("\n").map((l) => h("div", { class: l[0] === "+" ? "add" : l[0] === "-" ? "del" : "" }, l)));

// Chart: one plot per signal, sent and read via UDS on the same axis
const LINES = { sent: "#0f6cbd", uds: "#e8590c", microphone: "#0f6cbd" }, LABEL = { sent: "sent", uds: "read via UDS", microphone: "microphone" };
const UNIT = { "Sound level": "dBFS", "Main tone": "Hz" };
function charts(series) {
  const by = {};
  for (const [k, pts] of Object.entries(series)) { const [n, src] = k.split(" · "); (by[n] ??= {})[src] = pts; }
  const all = Object.entries(by).filter(([n]) => !/_(BZ|CRC)$/.test(n));
  // A constant signal without readback says nothing as a picture, its value fits into one line.
  const flat = all.filter(([, s]) => Object.keys(s).length === 1 && Object.values(s)[0].every((p) => p[1] === Object.values(s)[0][0][1]));
  return [...all.filter((x) => !flat.includes(x)).map(([n, s]) => chart(n, s)), flat.length && h("details", { class: "card" }, h("summary", {}, `${flat.length} signals stayed constant`), table(["Signal", "Value"], flat.map(([n, s]) => h("tr", {}, cell(n), num(fmt(Object.values(s)[0][0][1]))))))].filter(Boolean);
}
function chart(name, series) {
  const holder = h("div", { class: "chart" });
  // Redraw instead of stretching, so that text and lines are right at any width
  new ResizeObserver(([e]) => { const w = Math.round(e.contentRect.width); if (w && w !== holder.drawn) { holder.drawn = w; holder.replaceChildren(...plot(name, series, w)); } }).observe(holder);
  return card(UNIT[name] ? `${name} in ${UNIT[name]}` : name, h("div", { class: "legend" }, Object.keys(series).map((k) => h("span", {}, h("i", { style: `background:${LINES[k]}` }), LABEL[k]))), holder);
}
// The main tone only exists while there is sound. A line across the silence would invent one.
function unbroken(p) { const gaps = p.slice(1).map((q, i) => q[0] - p[i][0]), limit = Math.max(0.5, 4 * (quantile(gaps, 0.5) || 0)), out = [[]]; p.forEach((q, i) => { if (i && gaps[i - 1] > limit) out.push([]); out.at(-1).push(q); }); return out; }
function plot(name, series, W) {
  const all = Object.values(series).flat(), H = 190, L = 48, R = 10, T = 8, B = 22;
  const t0 = Math.min(...all.map((p) => p[0])), t1 = Math.max(...all.map((p) => p[0]), t0 + 0.1), lo = Math.min(0, ...all.map((p) => p[1])), hi = Math.max(...all.map((p) => p[1]), lo + 1);
  const X = (t) => L + (t - t0) / (t1 - t0) * (W - L - R), Y = (v) => H - B - (v - lo) / (hi - lo) * (H - T - B);
  const cross = h("line", { y1: T, y2: H - B, stroke: "#8b94a1", visibility: "hidden" }), tip = h("div", { class: "tip", hidden: true });
  const svg = h("svg", { width: W, height: H, role: "img", "aria-label": `${name} over time` },
    [0, 0.5, 1].map((f) => { const v = lo + (hi - lo) * f; return [h("line", { x1: L, x2: W - R, y1: Y(v), y2: Y(v), stroke: "#e5e7eb" }), h("text", { x: L - 6, y: Y(v) + 4, "text-anchor": "end" }, v.toLocaleString("en-GB", { maximumFractionDigits: 1 }))]; }),
    [0, 0.5, 1].map((f) => h("text", { x: X(t0 + (t1 - t0) * f), y: H - 6, "text-anchor": f === 1 ? "end" : f ? "middle" : "start" }, fmt(Math.round((t1 - t0) * f * 10) / 10) + " s")),
    Object.entries(series).flatMap(([k, p]) => (k === "microphone" ? unbroken(p) : [p]).map((q) => [k, q])).map(([k, p]) => h("polyline", { points: p.map(([t, v]) => `${X(t).toFixed(1)},${Y(v).toFixed(1)}`).join(" "), fill: "none", stroke: LINES[k], "stroke-width": 2, "stroke-linejoin": "round" })), cross);
  const move = (e) => { const box = svg.getBoundingClientRect(), x = Math.min(W - R, Math.max(L, (e.clientX - box.left) / box.width * W)), t = t0 + (x - L) / (W - L - R) * (t1 - t0);
    cross.setAttribute("x1", x); cross.setAttribute("x2", x); cross.setAttribute("visibility", "visible"); tip.hidden = false;
    tip.replaceChildren(h("div", { class: "muted" }, fmt(t - t0) + " s"), ...Object.entries(series).map(([k, p]) => h("div", {}, `${LABEL[k]}: ${fmt(p.reduce((a, b) => Math.abs(b[0] - t) < Math.abs(a[0] - t) ? b : a)[1])}`)));
    tip.style.left = x / W * 100 + "%"; tip.style.transform = x > W / 2 ? "translateX(-110%)" : "translateX(10px)"; };
  svg.addEventListener("pointermove", move); svg.addEventListener("pointerleave", () => { cross.setAttribute("visibility", "hidden"); tip.hidden = true; });
  return [svg, tip];
}

// Instruments: the microphone records every run, whoever started it -----------
const RECORDER = crypto.randomUUID(), QUIET = 1.2;  // s of silence measured before a run
let mic = null, micText = "", micBad = false, micNow = null, micJob = null, micTest = null, micRun = null, mics = [];
const micChoice = () => localStorage.getItem("microphone") ?? "default";
const micReport = (state, text) => api("POST", "/microphone", { state, device: mic?.name || null, text: text || null }).catch(() => {});
const micError = (e) => ({ NotAllowedError: "Not allowed. Permit the microphone for this page in the browser and in the Windows privacy settings.", NotFoundError: "No microphone found.", OverconstrainedError: "The chosen microphone is not connected.", NotReadableError: "The microphone is used by another program." })[e.name] || e.message;
function micSay(text, bad = false) { micText = text; micBad = bad; drawMic(); }
async function findMics() { try { mics = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "audioinput" && d.deviceId && !["default", "communications"].includes(d.deviceId)); } catch { mics = []; } }
function micClose() { mic?.close(); mic = micJob = micNow = null; }
async function micOpen(job) {
  micClose(); const m = mic = new Microphone(); micJob = job; job.levels = [];
  const wait = setTimeout(() => { if (!m.context) m.late = true, m.close(); }, 30000);  // nobody answered the question of the browser
  try {
    await m.open(micChoice() === "default" ? null : micChoice(), (x) => { if (mic !== m) return; micNow = x; job.levels.push(x.level); if (job.levels.length > 6000) job.levels.shift(); job.heard?.(x); drawMic(x); }, (text) => { if (mic === m) { micClose(); micRun = micRun && { ...micRun, over: true }; micSay(text, true); micReport("error", text); } });
    if (m.late || mic !== m) throw new Error("The browser did not get an answer for the microphone.");
    if (!mics.some((d) => d.label)) findMics().then(() => { const el = $("mic-choice"); if (el) el.replaceWith(micPick()); });
  } catch (e) { m.close(); if (mic === m) mic = micJob = null; throw e; } finally { clearTimeout(wait); }
}
// Play: microphone on, a moment of silence as reference, then the run. A missing microphone never stops a run.
async function launch(body) {
  if (micChoice() !== "off") {
    if (micTest) endTest();
    try { micSay("Measuring the background …"); await micOpen({ kind: "run" }); await new Promise((r) => setTimeout(r, QUIET * 1000)); if (micJob) micJob.background = quantile(micJob.levels.slice(2), 0.5); }
    catch (e) { const text = micError(e); micSay(text, true); toast(`Run without sound: ${text}`); micReport("error", text); micRun = { failed: true }; }
  }
  try { live.state.loop = await api("POST", "/loop", body); } catch (e) { if (micJob?.kind === "run") { micClose(); micSay(""); } micRun = null; throw e; }
  if (micRun?.failed) micRun = { sid: live.state.loop.session, over: true };
  followRun();
}
function followRun() {
  const r = state().loop, on = r?.state === "running";
  if (micRun?.failed) return;
  if (on && r.session && micRun?.sid !== r.session && micChoice() !== "off") record(r.session);
  else if (!on && micRun && !micRun.done) { micRun.done = micRun.over = true; if (micJob?.kind === "run") { micClose(); micReport("ready"); } if (micText.startsWith("Recording")) micSay(""); }
}
async function record(sid) {
  const run = micRun = { sid, over: false }, mine = micJob?.kind === "run";  // mine: started in this window
  try {
    if (micTest) endTest();
    if (micJob?.kind !== "run") await micOpen({ kind: "run" });  // started by an agent or in another window
    if (run.over) return micClose();
    const job = micJob, before = job.background != null, values = [], blocks = []; let sending = Promise.resolve(), failed = 0;
    await api("POST", "/microphone/start", { session: sid, recorder: RECORDER, rate: mic.rate, device: mic.name, background: job.background ?? null, before_run: before });
    const limit = () => (job.background ?? quantile(job.levels, 0.1) ?? -60) + MARGIN;
    const flush = () => { const v = values.splice(0), pcm = base64(pcm16(blocks.splice(0))); sending = sending.then(async () => { if (run.over) return; try { const { recording } = await api("POST", "/microphone/sound", { recorder: RECORDER, values: v, pcm }); if (!recording) run.over = true; } catch (e) { if (++failed === 3) { run.over = true; micSay(`Recording stopped: ${e.message}`, true); } } }); };
    job.heard = (x) => { if (run.over) return; values.push([x.t, x.level, x.level >= limit() ? x.tone : null]); blocks.push(x.samples); if (blocks.length >= 3) flush(); };
    micSay(`Recording run ${state().loop?.number ?? ""}`); micReport("recording");
  } catch (e) { run.over = true; if (micJob?.kind === "run") micClose(); const text = micError(e); micSay(text, true); if (!text.startsWith("Another window") && (mine || e.name !== "NotAllowedError")) micReport("error", text); }
}
// Test without a run: listen for some seconds, then say what was heard and play it back
const TEST = 8;
async function testMic() {
  if (micTest) return endTest();
  if (state().loop?.state === "running") throw new Error("The run is using the microphone");
  const test = micTest = { blocks: [], tones: [], clipped: false, audio: null };
  micSay("Waiting for the microphone …");
  try {
    await micOpen({ kind: "test", heard: (x) => { test.blocks.push(x.samples); test.tones.push([x.level, x.tone]); test.clipped ||= x.clipped; const left = TEST - test.blocks.length / 10; if (left <= 0) endTest(); else if (test.blocks.length % 5 === 1) micSay(`Listening, ${Math.ceil(left)} s left. Clap, whistle or play a tone.`); } });
    test.rate = mic.rate; test.name = mic.name;
  } catch (e) { micTest = null; const text = micError(e); micSay(text, true); micReport("error", text); }
}
function endTest() {
  const t = micTest; micTest = null; if (micJob?.kind === "test") micClose(); if (!t?.blocks.length) return micSay("");
  const levels = t.tones.slice(2).map((x) => x[0]), quiet = quantile(levels, 0.2), top = t.tones.slice(2).reduce((a, b) => b[0] > a[0] ? b : a, [FLOOR, 0]), above = top[0] - quiet;
  if (micPlay) URL.revokeObjectURL(micPlay.url);
  const heard = louder(pcm16(t.blocks)); micPlay = { url: URL.createObjectURL(wav(heard.ints, t.rate)), gain: heard.gain };
  const silent = !levels.length || top[0] <= -100;
  micSay(silent ? "The microphone delivers no signal. Is it muted, or blocked in the Windows privacy settings?" : t.clipped ? "Works, but too loud: the signal clips. Move the microphone away or lower its volume in Windows." : above >= MARGIN ? `Works. Heard ${fmt(Math.round(top[1]))} Hz, ${fmt(Math.round(above))} dB above the background.` : "Works, but only the background was heard. Try again and make a sound.", silent || t.clipped);
  micReport(silent ? "error" : "ready", micText);
}
let micPlay = null;
const raised = (gain) => gain > 1.5 && h("p", { class: "small muted", style: "margin:4px 0" }, `Played ${Math.round(20 * Math.log10(gain))} dB louder than recorded. The measured values stay as they are.`);
const micPick = () => pick("Microphone", [["default", "Default microphone"], ...mics.map((d, i) => [d.deviceId, d.label || `Microphone ${i + 1}`]), ["off", "Off, no recording"]], micChoice(), async (v) => { localStorage.setItem("microphone", v); if (micTest) endTest(); micSay(""); micReport(v === "off" ? "off" : "ready"); render(); }, { id: "mic-choice", disabled: state().loop?.state === "running" });
function instrumentsTile() {
  if (!mics.length) findMics().then(() => { if (mics.length && $("mic-choice")) $("mic-choice").replaceWith(micPick()); });
  setTimeout(drawMic);
  return h("div", { class: "tile instruments", id: "node-instruments" }, h("div", { class: "tile-head" }, icon("mic"), h("div", {}, h("b", {}, "Instruments"), h("div", { class: "small muted" }, "Measure what the ECU does outside the CAN bus"))),
    h("div", { class: "instrument" }, h("div", { class: "part" }, h("div", { class: "part-head" }, h("span", {}, "Microphone")), h("div", { class: "row mic-row" }, micPick(), h("button", { id: "mic-test", disabled: micChoice() === "off", onclick: guard(testMic) }, "Test"), h("button", { title: "Plays a tone of 880 Hz on this computer, to check the loudspeaker. During a test the microphone should hear it.", onclick: guard(() => playTone()) }, "Play tone")),
        h("p", { class: "small", id: "mic-text", role: "status" }), h("div", { id: "mic-play" })),
      h("div", { class: "part" }, h("div", { class: "part-head" }, h("span", {}, "Sound"), h("span", { id: "mic-value" })), h("div", { class: "meter", "aria-hidden": "true" }, h("i", { id: "mic-level" })), h("canvas", { id: "mic-picture", width: 400, height: 72, "aria-hidden": "true" }))));
}
function drawMic(x) {
  if (!$("node-instruments")) return;
  const on = state().loop?.state === "running", b = $("mic-test"), text = micText || (micChoice() === "off" ? "Runs are not recorded." : "Records during every run. The recording stays on this computer, AI agents can read it.");
  if ($("mic-text").textContent !== text) $("mic-text").textContent = text;
  $("mic-text").classList.toggle("wrong", micBad); $("node-instruments").classList.toggle("on", Boolean(mic));
  if (b.textContent !== (micTest ? "Stop test" : "Test")) b.textContent = micTest ? "Stop test" : "Test";
  b.disabled = on || micChoice() === "off";
  $("mic-level").style.width = `${micNow ? Math.max(0, Math.min(100, micNow.level + 100)) : 0}%`;
  $("mic-value").textContent = micNow ? `${micNow.level.toFixed(0)} dBFS · ${fmt(Math.round(micNow.tone))} Hz` : "";
  if (micPlay && !mic && $("mic-play").dataset.url !== micPlay.url) { $("mic-play").dataset.url = micPlay.url; $("mic-play").replaceChildren(h("audio", { controls: true, src: micPlay.url, "aria-label": "Recording of the test" }), raised(micPlay.gain) || ""); }
  if (x?.spectrum && mic) { const c = $("mic-picture"), g = c.getContext("2d"); g.drawImage(c, -2, 0); for (const k of [2, 1]) column(c, c.width - k, x.spectrum, mic.rate, quantile(micJob.levels.slice(-600), 0.2)); }
}
// Result: when was there sound, what was sent at that moment, what does it follow
function soundView(r) {
  if (!r) return null;
  const canvas = h("canvas", { width: 900, height: 140, class: "sound-picture", role: "img", "aria-label": "Spectrum of the recording over time" }), player = h("div", {}), show = guard(async () => { const blob = await api("GET", `/sessions/${r.session}/audio`), loud = await louderWav(blob), url = URL.createObjectURL(loud.blob); player.replaceChildren(h("div", { class: "spectrum" }, canvas, [200, 1000, 5000].map((f) => h("span", { style: `top:${heightOf(f) * 100}%` }, f >= 1000 ? `${f / 1000} kHz` : `${f} Hz`))), h("audio", { controls: true, src: url, "aria-label": "Recording of the run" }), raised(loud.gain) || ""); await drawWav(canvas, blob, r.background_db); });
  if (r.audio && r.seconds <= 300) show();
  const strength = (v) => v == null ? "–" : v.toFixed(2), signals = (o) => Object.entries(o).slice(0, 4).map(([k, v]) => h("div", {}, `${k.split(".")[1]}: ${fmt(v)}`));
  return card("Sound", h("p", {}, badge(r.heard ? `sound heard ${r.intervals.length} time${r.intervals.length > 1 ? "s" : ""}` : "no sound above the background", r.heard ? "ok" : ""), ` ${fmt(r.seconds)} s recorded, background ${fmt(r.background_db)} dBFS${r.background_before_run ? "" : " (estimated from the run itself)"}. `, r.simulated && ["The virtual ECU makes no sound, this is the room. ", evidence("simulated")]),
    player, r.audio && r.seconds > 300 && h("button", { onclick: show }, "Load recording"),
    r.heard && table(["Start", "Duration", "Loudest", "Main tone", "Sent at the start"], r.intervals.slice(0, 20).map((i) => h("tr", {}, cell(`${fmt(i.start_s)} s`), num(`${fmt(i.duration_s)} s`), num(`+${fmt(i.loudest_above_background_db)} dB`), num(i.tone_hz ? i.tone_max_hz - i.tone_min_hz > 0.1 * i.tone_hz ? `${fmt(i.tone_min_hz)} to ${fmt(i.tone_max_hz)} Hz` : `${fmt(i.tone_hz)} Hz` : "–"), cell(signals(i.signals_at_start))))),
    r.intervals.length > 20 && h("p", { class: "small muted" }, `and ${r.intervals.length - 20} more`),
    r.follows.length > 0 && [h("h4", {}, "Changes together with"), table(["Signal", "Level", "Main tone"], r.follows.slice(0, 8).map((f) => h("tr", {}, cell(f.signal), num(strength(f.level)), num(strength(f.tone))))), h("p", { class: "small muted" }, "1 rises together, -1 opposite, 0 no relation. A hint, not a proof: signals that move at the same time look alike.")]);
}

// Findings -------------------------------------------------------------------
const KINDS = { file: "File", can_log: "CAN log", measurement: "Measurement", web: "Web", dbc: "DBC", inference: "Inference", person: "Person" };
const CONF = { high: "ok", medium: "info", low: "warn" }, FSTATE = { open: "", confirmed: "ok", refuted: "bad" };
let onlyConflicts = false;
const reviewFinding = (f) => { const status = h("select", {}, Object.keys(FSTATE).map((x) => h("option", { selected: x === f.status }, x))), reason = h("textarea", { style: "min-height:80px;white-space:normal" }), d = $("dialog");
  d.replaceChildren(h("h2", {}, `Review ${f.id}`), h("p", {}, f.statement), h("label", {}, "Status", status), h("label", {}, "Reason and evidence", reason), h("div", { class: "row end" }, h("button", { onclick: () => d.close() }, "Cancel"),
    h("button", { class: "primary", onclick: guard(async () => { await api("POST", `/findings/${f.id}/review`, { status: status.value, reason: reason.value }); d.close(); render(); }) }, "Save review"))); d.showModal(); };
const findingRow = (f) => h("div", { class: "item finding" }, h("div", {}, f.value && [h("b", { class: "mono" }, f.value), " "], f.statement, f.method && h("div", { class: "small" }, h("b", {}, "How checked: "), f.method), !f.method && h("br"),
    h("small", { class: "muted" }, `${f.id} · ${KINDS[f.source.kind]}: ${f.source.ref} · ${who(f.author)}${f.t ? " · " + new Date(f.t * 1000).toLocaleString("en-GB") : ""}${f.session ? " · session " + f.session : ""}`),
    f.reviews.map((r) => h("div", { class: "small" }, badge(r.status, FSTATE[r.status]), ` ${r.reason} `, h("span", { class: "muted" }, `${who(r.author)}, ${new Date(r.t * 1000).toLocaleString("en-GB")}`)))),
    f.simulated && evidence("simulated"), f.stale && badge("DBC changed since", "warn"), badge(f.confidence + " confidence", CONF[f.confidence]), f.status !== "open" && badge(f.status, FSTATE[f.status]), h("button", { onclick: () => reviewFinding(f) }, "Review"));
async function findings() {
  const log = await api("GET", "/findings"), topics = Map.groupBy(log, (f) => f.topic), clash = (l) => l.some((f) => f.conflicts_with.length);
  const conflicts = [...topics.values()].filter(clash).length;
  return [card(null, h("div", { class: "row" }, h("span", { style: "flex:1" }, `${log.length} findings on ${topics.size} topics. `, conflicts ? badge(`${conflicts} conflict${conflicts > 1 ? "s" : ""}`, "bad") : badge("No conflicts", "ok")),
      h("button", { "aria-pressed": String(onlyConflicts), onclick: () => { onlyConflicts = !onlyConflicts; render(); } }, onlyConflicts ? "Show all" : "Conflicts only"), h("button", { class: "primary", onclick: () => addFinding() }, "Add finding"))),
    [...topics].filter(([, l]) => !onlyConflicts || clash(l)).sort((a, b) => clash(b[1]) - clash(a[1])).map(([topic, l]) => h("section", { class: `card ${clash(l) ? "conflict" : ""}` }, h("div", { class: "row" }, h("h3", { class: "mono", style: "margin:0" }, topic), clash(l) && badge("conflict", "bad")), l.map(findingRow)))];
}
function addFinding(topic = "", rev = null) {
  const d = $("dialog"), f = { topic: h("input", { placeholder: "signal.Drive.MotorSpeed.factor", value: topic }), value: h("input"), statement: h("textarea", { style: "min-height:80px;white-space:normal" }), kind: h("select", {}, Object.entries(KINDS).map(([k, v]) => h("option", { value: k }, v))), method: h("textarea", { style: "min-height:60px;white-space:normal", placeholder: "For example: message left out in run 5, U0100 became active" }), ref: h("input", { placeholder: "File and position, link or measurement" }), confidence: h("select", {}, ["low", "medium", "high"].map((x) => h("option", {}, x))) };
  d.replaceChildren(h("h2", {}, "Add finding"), h("label", {}, "Topic", f.topic), h("label", {}, "Value (optional, used to detect conflicts)", f.value), h("label", {}, "Statement", f.statement), h("label", {}, "Kind of source", f.kind), h("label", {}, "Source", f.ref), h("label", {}, "How was it checked? (optional)", f.method), h("label", {}, "Confidence", f.confidence),
    h("div", { class: "row end" }, h("button", { onclick: () => d.close() }, "Cancel"), h("button", { class: "primary", onclick: guard(async () => {
      await api("POST", "/findings", { topic: f.topic.value, value: f.value.value || null, statement: f.statement.value, source: { kind: f.kind.value, ref: f.ref.value }, method: f.method.value || null, dbc_rev: rev, confidence: f.confidence.value }); d.close(); render(); }) }, "Save"))); d.showModal();
}

// Where a message or signal of the DBC comes from and how it was checked
const MARK = { verified: ["✓", "Verified", "Measured on the real ECU or confirmed by a review"], source: ["✓", "Documented", "Stated by a manufacturer file, not checked on the ECU"], candidate: ["?", "Candidate", "Weak source or none"], conflict: ["!", "Conflict", "Sources contradict each other"] };
const mark = (l) => h("span", { class: `mark ${l}`, title: `${MARK[l][1]}: ${MARK[l][2]}`, role: "img", "aria-label": MARK[l][1] }, MARK[l][0]);
const ASPECT = { name: "Name and ID", layout: "Layout", cycle_ms: "Cycle time", crc: "Checksum", meaning: "Meaning", comment: "Comments", general: "General" };
function commentOn(topic, label, rev) {
  const text = h("textarea", { style: "min-height:100px;white-space:normal", "aria-label": "Comment" });
  ask(`Comment on ${label}`, text, "Save comment", guard(async () => { await api("POST", "/findings", { topic: topic + ".comment", statement: text.value, source: { kind: "person", ref: "Comment in the DBC view" }, confidence: "low", dbc_rev: rev }); render(); }));
}
function originCard(m, e, signal, rev) {
  const id = `0x${m.id.toString(16).toUpperCase().padStart(m.ext ? 8 : 3, "0")}`, of = signal ? e?.signals[signal] : e, topic = signal ? `signal.${m.name}.${signal}` : `message.${id}`, label = signal || m.name;
  const order = Object.keys(ASPECT), about = Object.entries(of?.about || {}).sort((x, y) => (order.indexOf(x[0]) + 99) % 99 - (order.indexOf(y[0]) + 99) % 99), parts = signal ? [] : Object.entries(e?.signals || {}).filter(([, s]) => Object.keys(s.about).length);
  return h("section", { class: "card", id: "origin" }, h("div", { class: "row" }, h("h3", { style: "margin:0;flex:1" }, `Where ${label} comes from`), h("button", { onclick: () => commentOn(topic, label, rev) }, "Comment"), h("button", { onclick: () => addFinding(topic + ".layout", rev) }, "Add evidence")),
    of && h("p", {}, mark(of.level), " ", h("b", {}, MARK[of.level][1]), `. ${MARK[of.level][2]}.`, signal && !of.about.layout && " This signal has no evidence of its own, the state is that of the message layout."),
    about.map(([aspect, a]) => h("div", {}, h("h4", {}, a.level && mark(a.level), " ", ASPECT[aspect] || aspect), a.findings.map(findingRow))),
    parts.length > 0 && h("p", { class: "small" }, "Signals with their own evidence: ", parts.map(([n, s], i) => [i > 0 && ", ", mark(s.level), " ", h("button", { class: "link", onclick: () => { dbcSig = n; render(); } }, n)])),
    !signal && e?.mentions.length > 0 && h("details", {}, h("summary", {}, `Also mentioned in ${e.mentions.length} finding${e.mentions.length > 1 ? "s" : ""}`), e.mentions.map(findingRow)));
}

// Frame ---------------------------------------------------------------------
const VIEWS = { main: ["Main", main, "M4 12a8 8 0 0 1 14-5l2 2M20 4v5h-5M20 12a8 8 0 0 1-14 5l-2-2M4 20v-5h5"], diagnostics: ["Diagnostics", diagnostics, "M9 4H6a1 1 0 0 0-1 1v4a4 4 0 0 0 8 0V5a1 1 0 0 0-1-1M9 13v2a5 5 0 0 0 10 0v-2M19 9a2 2 0 1 0 .01 0"], control: ["Control", control, "M5 4v9M5 17v3M12 4v3M12 11v9M19 4v11M19 19v1M3 15h4M10 9h4M17 17h4"], runs: ["Runs", runs, "M12 7v5l3 2M4 5v4h4M4.500 9A8 8 0 1 1 4 13"], project: ["Project", project, "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"] };
if (!VIEWS[view]) view = "main";
let turn = 0;
async function render() {
  const mine = ++turn; sessionStorage.view = view;
  $("title").textContent = VIEWS[view][0]; watch.key = null;
  $("nav").replaceChildren(...Object.entries(VIEWS).map(([k, [label, , icon]]) => h("button", { class: `nav-item ${k === view ? "active" : ""}`, "aria-current": k === view && "page", onclick: () => { if (k === "runs") sessionId = null; goto(k); } }, h("span", { class: "nav-icon" }, h("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, h("path", { d: icon }))), label)));
  try { const out = await VIEWS[view][1](); if (mine === turn) { $("content").replaceChildren(h("div", { id: "approvals" }), ...out.flat(9).filter(Boolean)); header(true); } } catch (e) { toast(e.message); }
}
let approvalKey = "", shownBadges = "";
function header(force) {
  const s = state();
  $("subtitle").textContent = `${s.profile_name} · ${s.adapter}`;
  updateRun();
  const shown = JSON.stringify([s.simulated, s.adapter, s.mode, s.adapter_error, s.agent_allowed]);
  if (force || shown !== shownBadges) { shownBadges = shown;  // not on every live update, or a click could hit a button that was just replaced
    $("badges").replaceChildren(h("button", { class: `connection ${s.simulated ? "info" : "bad"}`, title: `${s.simulated ? "Simulated session" : "Real hardware"}: ${s.adapter}. Click to change the connection`, "aria-label": `Connection: ${s.simulated ? "simulation" : "real hardware"}`, onclick: guard(chooseConnection) }, h("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, h("path", { d: s.simulated ? ICON.simulated : ICON.plug }))),
      h("button", { class: `connection access-${s.mode}`, title: `${ACCESS[s.mode][0]}: ${ACCESS[s.mode][1]} Click to change`, "aria-label": `Access: ${ACCESS[s.mode][0]}`, onclick: chooseAccess }, h("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, h("path", { d: ICON[s.mode] }))));
    if (s.adapter_error) $("badges").append(badge(s.adapter_error, "bad"));
    $("badges").append(agentButton(s)); }
  const open = s.approvals.filter((a) => a.state === "pending"), key = JSON.stringify(open);
  if (force || key !== approvalKey) { approvalKey = key;
    $("approvals")?.replaceChildren(...open.map((a) => h("section", { class: "card approval" }, h("div", { class: "row" }, h("div", { style: "flex:1" }, h("b", {}, `${who(a.actor)} wants to write: `), mono(a.request), h("br"), h("span", { class: "muted" }, a.reason || "No reason given")),
      h("button", { onclick: guard(() => api("POST", "/approvals/" + a.id, { approve: false })) }, "Deny"), h("button", { class: "primary", onclick: guard(async () => { const r = await api("POST", "/approvals/" + a.id, { approve: true }); if (r.result) { got[clean(r.result.request)] = r.result; render(); } else toast("The request has expired"); }) }, "Approve"))))); }
}
async function reload() { live = { state: await api("GET", "/state"), messages: (await api("GET", "/bus")).messages }; defs = await api("GET", "/profile"); await render(); }
let offline = false;
function connectLive() {
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/live`);
  ws.onopen = () => ws.send(TOKEN);
  ws.onmessage = (e) => {
    live = JSON.parse(e.data); header(); followRun();
    if (view === "control") updateControls();
    watchBits();
    if (view === "main") updateMain();
    if (view === "project" && $("bus") && bus?.live) { updateBus(); followBus(); }
  };
  ws.onclose = () => { $("subtitle").textContent = "No connection to the local service, retrying …"; setTimeout(connectLive, 2000); };
  let first = true; ws.addEventListener("message", () => { if (first && offline) reload().catch((e) => toast(e.message)); first = offline = false; }); ws.addEventListener("close", () => { offline = true; });
}
if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch((e) => console.warn("No offline cache:", e.message));
reload().then(connectLive).catch((e) => { $("subtitle").textContent = "Not connected"; $("content").replaceChildren(card("Access missing", h("p", {}, e.message))); });
