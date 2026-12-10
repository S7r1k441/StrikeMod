// StrikeMod UI. Talks to Python through window.pywebview.api (see strikemod/app.py).

// Set this to your checkout page (Stripe / Paddle / Lemon Squeezy) when you start selling.
const STORE_URL = "";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const S = { page: "games", status: {}, license: null, scanTypes: { first: [], next: [] }, scanStatus: {}, scanned: false, trainer: null };

const SCAN_LABELS = {
  exact: "Exact value", not: "Not equal to", bigger: "Bigger than", smaller: "Smaller than", between: "Value between",
  unknown: "Unknown initial value", increased: "Increased", decreased: "Decreased", increased_by: "Increased by",
  decreased_by: "Decreased by", changed: "Changed", unchanged: "Unchanged",
};
const NEEDS_VALUE = new Set(["exact", "not", "bigger", "smaller", "between", "increased_by", "decreased_by"]);
const TYPE_LABELS = { byte: "Byte", "2 bytes": "2 Bytes", "4 bytes": "4 Bytes", "8 bytes": "8 Bytes", float: "Float", double: "Double", aob: "Array of Bytes" };

// ------------------------------------------------------------------ api
async function call(name, ...args) {
  const r = await window.pywebview.api[name](...args);
  if (!r.ok) {
    if (r.upgrade) showUpgrade(r.error.replace(/^PRO:/, ""));
    else toast(r.error, true);
    const e = new Error(r.error); e.handled = true; throw e;
  }
  return r.data;
}
window.addEventListener("unhandledrejection", (e) => { if (e.reason?.handled) e.preventDefault(); });

function toast(msg, err = false) {
  const t = document.createElement("div");
  t.className = "toast" + (err ? " err" : "");
  t.textContent = msg;
  $("#toasts").appendChild(t);
  setTimeout(() => t.remove(), err ? 5000 : 2600);
}

// ------------------------------------------------------------------ modal helpers
function openModal(html) {
  $("#modal").innerHTML = html;
  $("#modal-bg").classList.remove("hidden");
  return $("#modal");
}
function closeModal() { $("#modal-bg").classList.add("hidden"); $("#modal").innerHTML = ""; document.onkeydown = null; }
$("#modal-bg").addEventListener("mousedown", (e) => { if (e.target.id === "modal-bg") closeModal(); });

function promptModal({ title, fields, ok = "OK", note = "" }) {
  return new Promise((resolve) => {
    const m = openModal(`
      <div class="modal-head"><h2>${esc(title)}</h2></div>
      <div class="modal-body">
        ${note ? `<p class="muted small" style="margin:0">${note}</p>` : ""}
        ${fields.map((f) => `<label>${esc(f.label)}</label>${f.options
          ? `<select name="${f.name}">${f.options.map((o) => `<option value="${esc(o[0])}" ${o[0] === f.value ? "selected" : ""}>${esc(o[1])}</option>`).join("")}</select>`
          : `<input name="${f.name}" value="${esc(f.value ?? "")}" placeholder="${esc(f.placeholder ?? "")}" autocomplete="off">`}`).join("")}
      </div>
      <div class="modal-foot"><button class="btn ghost" data-x>Cancel</button><button class="btn primary" data-ok>${esc(ok)}</button></div>`);
    const done = (v) => { closeModal(); resolve(v); };
    const submit = () => { const v = {}; $$("[name]", m).forEach((el) => (v[el.name] = el.value)); done(v); };
    $("[data-x]", m).onclick = () => done(null);
    $("[data-ok]", m).onclick = submit;
    m.addEventListener("keydown", (e) => { if (e.key === "Enter") submit(); if (e.key === "Escape") done(null); });
    setTimeout(() => $("input, select", m)?.focus(), 30);
  });
}

function showUpgrade(what) {
  const m = openModal(`
    <div class="modal-body upsell">
      <div class="logo"><svg viewBox="0 0 64 64" class="cat"><path class="cat-head" d="M9 6 25 19Q32 16.5 39 19L55 6 54.5 33Q55 55 32 57 9 55 9.5 33Z"/><path class="cat-eye" d="M15 28 29.5 34.5Q28 41.5 21.5 40.5 15 39 15 28Z"/><path class="cat-eye" d="M49 28 34.5 34.5Q36 41.5 42.5 40.5 49 39 49 28Z"/><ellipse class="cat-pupil" cx="23.5" cy="36.2" rx="1.3" ry="3.4"/><ellipse class="cat-pupil" cx="40.5" cy="36.2" rx="1.3" ry="3.4"/><path class="cat-mouth" d="M21 46Q32 52 43 46"/><path class="cat-fang" d="M25 47.6 27 53 28.8 48.8ZM39 47.6 37 53 35.2 48.8Z"/></svg></div>
      <h2 style="margin:0 0 6px">Unlock StrikeMod Pro</h2>
      <p class="muted">${esc(what || "This feature")} is part of Pro.</p>
    </div>
    <div class="modal-foot" style="justify-content:center"><button class="btn ghost" data-x>Not now</button><button class="btn primary" data-go>See plans</button></div>`);
  $("[data-x]", m).onclick = closeModal;
  $("[data-go]", m).onclick = () => { closeModal(); go("account"); };
}

function captureHotkey(current) {
  return new Promise((resolve) => {
    const m = openModal(`
      <div class="modal-head"><h2>Set hotkey</h2></div>
      <div class="modal-body" style="text-align:center">
        <p class="muted" style="margin:0">Press a key or combo (Ctrl / Shift / Alt + key). Backspace clears, Esc cancels.</p>
        <div class="hotkey" id="hk-preview" style="font-size:20px;padding:14px;margin:8px auto;min-width:160px">${esc(current || "…")}</div>
      </div>
      <div class="modal-foot"><button class="btn ghost" data-x>Cancel</button></div>`);
    $("[data-x]", m).onclick = () => { closeModal(); resolve(null); };
    document.onkeydown = (e) => {
      e.preventDefault();
      if (e.key === "Escape") { closeModal(); return resolve(null); }
      if (e.key === "Backspace") { closeModal(); return resolve(""); }
      const k = keyName(e);
      if (!k) return;
      const combo = [e.ctrlKey && "CTRL", e.shiftKey && "SHIFT", e.altKey && "ALT", k].filter(Boolean).join("+");
      closeModal(); resolve(combo);
    };
  });
}
function keyName(e) {
  const c = e.code;
  if (/^F\d+$/.test(c)) return c;
  if (c.startsWith("Key")) return c.slice(3);
  if (c.startsWith("Digit")) return c.slice(5);
  if (/^Numpad\d$/.test(c)) return "NUM" + c.slice(6);
  return { NumpadAdd: "NUMADD", NumpadSubtract: "NUMSUB", NumpadMultiply: "NUMMUL", NumpadDivide: "NUMDIV",
    Insert: "INSERT", Delete: "DELETE", Home: "HOME", End: "END", PageUp: "PAGEUP", PageDown: "PAGEDOWN" }[c] || null;
}
function needPro(feature, label) {
  if (S.license?.features?.[feature]?.allowed) return false;
  showUpgrade(label); return true;
}

// ------------------------------------------------------------------ navigation
function go(page) {
  S.page = page;
  $$(".page").forEach((p) => p.classList.toggle("active", p.id === "page-" + page));
  const navPage = page === "trainer" ? "games" : page;
  $$(".nav").forEach((n) => n.classList.toggle("active", n.dataset.page === navPage));
  if (page === "games") loadGames();
  if (page === "account") loadAccount();
  if (page === "table") refreshTable(true);
  if (page === "scanner") refreshResults();
}
$$(".nav").forEach((n) => (n.onclick = () => go(n.dataset.page)));

// ------------------------------------------------------------------ status / process
async function pollStatus() {
  try {
    const s = await call("status");
    S.status = s;
    $("#proc-card").classList.toggle("on", s.attached);
    $("#proc-name").textContent = s.attached ? s.name : "No game attached";
    $("#proc-sub").textContent = s.attached ? `PID ${s.pid} · ${s.bits}-bit` : "Pick a running process";
    $("#btn-attach").textContent = s.attached ? "Change process" : "Attach to process";
    $("#admin-warn").classList.toggle("hidden", s.admin);
    const pro = s.plan !== "free";
    $("#plan-badge").textContent = s.plan.toUpperCase();
    $("#plan-badge").classList.toggle("pro", pro);
    $("#btn-upgrade-side").classList.toggle("hidden", pro);
  } catch {}
}

async function pickProcess() {
  const procs = await call("processes");
  const m = openModal(`
    <div class="modal-head"><h2>Attach to a process</h2></div>
    <div class="modal-body">
      <input id="proc-filter" placeholder="Filter by name or window title…" autocomplete="off">
      <div class="proc-list" id="proc-list"></div>
    </div>
    <div class="modal-foot">${S.status.attached ? `<button class="btn ghost" data-detach>Detach</button>` : ""}<button class="btn ghost" data-x>Close</button></div>`);
  const render = (q = "") => {
    q = q.toLowerCase();
    const f = procs.filter((p) => !q || p.name.toLowerCase().includes(q) || p.title.toLowerCase().includes(q));
    const apps = f.filter((p) => p.title), rest = f.filter((p) => !p.title);
    const item = (p) => `<div class="proc-item" data-pid="${p.pid}" data-name="${esc(p.name)}"><span class="pid">${p.pid}</span>
      <div style="min-width:0"><div class="pn">${esc(p.name)}</div>${p.title ? `<div class="pt">${esc(p.title)}</div>` : ""}</div></div>`;
    $("#proc-list").innerHTML = (apps.length ? `<div class="proc-section">Applications</div>${apps.map(item).join("")}` : "")
      + (rest.length ? `<div class="proc-section">Background processes</div>${rest.map(item).join("")}` : "");
  };
  render();
  $("#proc-filter").oninput = (e) => render(e.target.value);
  setTimeout(() => $("#proc-filter").focus(), 30);
  $("#proc-list").onclick = async (e) => {
    const it = e.target.closest(".proc-item"); if (!it) return;
    try { await call("attach", +it.dataset.pid, it.dataset.name); closeModal(); toast(`Attached to ${it.dataset.name}`); resetScanUI(); pollStatus(); } catch {}
  };
  $("[data-x]", m).onclick = closeModal;
  const d = $("[data-detach]", m); if (d) d.onclick = async () => { await call("detach"); closeModal(); pollStatus(); };
}
$("#btn-attach").onclick = pickProcess;
$("#proc-card").onclick = pickProcess;
$("#admin-warn").onclick = () => call("relaunch_admin");
$("#btn-upgrade-side").onclick = () => go("account");

// ------------------------------------------------------------------ games
// Game art comes from Python at runtime (Steam cache / CDN, see strikemod/art.py), never bundled.
S.art = {}; const artReq = {};
function loadArt(id) {  // one request per game; every caller shares it
  return (artReq[id] ||= call("art", id).catch(() => ({})).then((a) => (S.art[id] = a)));
}
function coverStyle(t) {
  const art = S.art[t.id] || {};
  const img = art.cover || art.cover_wide || (t.steam_appid ? "" : t.cover);
  if (img) return `background-image:url('${img}')`;
  let h = 0; for (const c of t.name) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  const a = t.accent || `hsl(${h % 360} 70% 45%)`, b = `hsl(${(h >> 8) % 360} 60% 22%)`;
  return `background:linear-gradient(135deg, ${a}, ${b})`;
}
const initials = (n) => n.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase();

async function loadGames() {
  const list = await call("trainers");
  S.trainers = list;
  renderGames();
  list.forEach((t) => { if (!S.art[t.id]) loadArt(t.id).then(renderGames); });
}
let gamesSig = "";
function renderGames() {
  const q = $("#game-search").value.toLowerCase();
  const list = (S.trainers || []).filter((t) => !q || t.name.toLowerCase().includes(q) || t.process.toLowerCase().includes(q));
  const running = S.status.attached ? S.status.name.toLowerCase() : "";
  const sig = q + "|" + running + "|" + list.map((t) => t.id + t.locked + !!S.art[t.id]).join(",");
  if (sig === gamesSig) return;  // don't rebuild (and re-decode cover art) every poll
  gamesSig = sig;
  $("#game-grid").innerHTML = `
    <div class="card any" data-any>
      <div class="cover"><svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/></svg>
        <div class="any-title">Any game</div><div class="any-sub">Memory scanner for everything else</div></div>
      <div class="body"><div class="title">Scanner</div><div class="meta"><span>Any process</span></div></div></div>
    ${list.map((t) => {
      const isRunning = running && running === t.process.toLowerCase();
      return `
    <div class="card ${t.locked ? "locked" : ""} ${isRunning ? "running" : ""}" data-id="${esc(t.id)}">
      ${t.tier === "pro" ? `<span class="tag pro">PRO</span>` : t.origin === "user" ? `<span class="tag user">YOURS</span>` : ""}
      ${isRunning ? `<span class="tag live"><span class="run-dot"></span>RUNNING</span>` : ""}
      <div class="cover" style="${coverStyle(t)}">${coverStyle(t).startsWith("background-image") ? "" : `<span class="initials">${esc(initials(t.name))}</span>`}</div>
      <div class="body"><div class="title">${esc(t.name)}</div>
        <div class="meta"><span>${t.cheat_count} cheats</span>${t.locked ? `<span>Pro</span>` : ""}</div></div>
    </div>`; }).join("")}`;
}
$("#game-search").oninput = renderGames;
$("#game-grid").onclick = async (e) => {
  const c = e.target.closest(".card"); if (!c) return;
  if (c.dataset.any !== undefined) return go("scanner");
  try { const v = await call("open_trainer", c.dataset.id); renderTrainer(v); go("trainer"); } catch {}
};

// ------------------------------------------------------------------ trainer
function renderTrainer(v) {
  S.trainer = v;
  $("#trainer-name").textContent = v.name;
  $("#trainer-proc").textContent = v.process;
  $("#trainer-notes").textContent = v.notes || v.description || "";
  const a = S.art[v.id] || {};
  v = { ...v, hero: a.hero || (v.steam_appid ? "" : v.hero), logo: a.logo || (v.steam_appid ? "" : v.logo) };
  if (!S.art[v.id]) loadArt(v.id).then(() => { if (S.trainer?.id === v.id) renderTrainer(S.trainer); });
  const hero = $("#trainer-hero");
  hero.style.setProperty("--hero", v.accent || "#2a1418");
  hero.style.setProperty("--hero-img", v.hero ? `url('${v.hero}')` : "none");
  hero.classList.toggle("has-art", !!v.hero);
  const logo = $("#trainer-logo");
  logo.classList.toggle("hidden", !v.logo);
  if (v.logo) { logo.src = v.logo; logo.alt = v.name; }
  $("#trainer-name").classList.toggle("hidden", !!v.logo);
  const cats = {};
  v.cheats.forEach((c) => (cats[c.category || "Cheats"] ||= []).push(c));
  $("#cheat-list").innerHTML = Object.entries(cats).map(([cat, cs]) => `
    <div><div class="cat-title">${esc(cat)}</div><div class="cat">${cs.map(cheatRow).join("")}</div></div>`).join("");
  updateTrainer(v);
}
function cheatRow(c) {
  const sw = `<label class="switch"><input type="checkbox" data-toggle ${c.locked ? "disabled" : ""}><span></span></label>`;
  let ctl = "";
  if (c.type === "slider") {
    const val = c.current ?? c.default ?? c.min ?? 0;
    ctl = `<input type="range" data-slider min="${c.min ?? 0}" max="${c.max ?? 100}" step="${c.step ?? 1}" value="${val}"><span class="slider-val">${val}</span>${sw}`;
  } else if (c.type === "number") {
    ctl = `<input class="num" data-num value="${esc(c.current ?? c.default ?? "")}"><button class="btn sm" data-apply>Apply</button>${c.freezable ? sw : ""}`;
  } else ctl = sw;
  return `<div class="cheat ${c.locked ? "locked" : ""}" data-cid="${esc(c.id)}">
    <div><div class="cname">${esc(c.name)}${c.tier === "pro" ? `<span class="pro-lock">PRO</span>` : ""}</div>${c.description ? `<div class="cdesc">${esc(c.description)}</div>` : ""}</div>
    <div class="controls">${ctl}</div>
    <div class="hotkey ${c.hotkey && c.hotkeys_allowed ? "" : "unset"}" data-hotkey title="${c.hotkeys_allowed ? "Click to set hotkey" : "Hotkeys are a Pro feature"}">${esc(c.hotkey || "No key")}</div></div>`;
}
function updateTrainer(v) {
  const pill = $("#trainer-status");
  pill.textContent = !v.running ? "Waiting for game" : v.preparing ? "Reading game data…" : "Running";
  pill.classList.toggle("on", v.running && !v.preparing);
  $("#trainer-proc").textContent = v.running ? v.process : `Launch ${v.process}; it attaches automatically`;
  v.cheats.forEach((c) => {
    const row = $(`.cheat[data-cid="${CSS.escape(c.id)}"]`); if (!row) return;
    const t = $("[data-toggle]", row); if (t && document.activeElement !== t) t.checked = c.on;
    const h = $("[data-hotkey]", row); h.textContent = c.hotkey || "No key"; h.classList.toggle("unset", !c.hotkey || !c.hotkeys_allowed);
  });
}
$("#cheat-list").addEventListener("change", async (e) => {
  const row = e.target.closest(".cheat"); if (!row) return;
  const id = row.dataset.cid;
  if (e.target.matches("[data-toggle]")) {
    const on = e.target.checked;
    try {
      const sl = $("[data-slider]", row), num = $("[data-num]", row);
      if (on && sl) await call("trainer_set", id, +sl.value, false);
      if (on && num && num.value !== "") await call("trainer_set", id, +num.value, false);
      await call("trainer_toggle", id, on);
    } catch { e.target.checked = !on; }
  }
  if (e.target.matches("[data-slider]")) {
    try { await call("trainer_set", id, +e.target.value, $("[data-toggle]", row).checked); } catch {}
  }
});
$("#cheat-list").addEventListener("input", (e) => {
  if (e.target.matches("[data-slider]")) e.target.nextElementSibling.textContent = e.target.value;
});
$("#cheat-list").addEventListener("click", async (e) => {
  const row = e.target.closest(".cheat"); if (!row) return;
  const id = row.dataset.cid;
  if (e.target.matches("[data-apply]")) {
    const v = $("[data-num]", row).value;
    try { await call("trainer_set", id, +v, true); toast("Applied"); } catch {}
  }
  if (e.target.matches("[data-hotkey]")) {
    if (needPro("hotkeys", "Hotkeys")) return;
    const k = await captureHotkey(e.target.textContent);
    if (k === null) return;
    try { await call("trainer_hotkey", id, k); updateTrainer(await call("trainer_view")); } catch {}
  }
});
$("#trainer-back").onclick = () => go("games");

// ------------------------------------------------------------------ scanner
function fillScanTypes() {
  const vt = $("#value-type").value;
  let types = S.scanned ? S.scanTypes.next : S.scanTypes.first;
  if (vt === "aob") types = ["exact"];
  const cur = $("#scan-type").value;
  $("#scan-type").innerHTML = types.map((t) => `<option value="${t}">${SCAN_LABELS[t]}</option>`).join("");
  if (types.includes(cur)) $("#scan-type").value = cur;
  updateValueInputs();
}
function updateValueInputs() {
  const st = $("#scan-type").value, vt = $("#value-type").value;
  const need = NEEDS_VALUE.has(st);
  $("#value-row").classList.toggle("hidden", !need);
  $("#scan-v2").classList.toggle("hidden", st !== "between");
  $("#scan-v1").placeholder = vt === "aob" ? "e.g. 89 41 ?? 8B 45" : st === "between" ? "from" : "e.g. 100";
  $("#value-hint").textContent = vt === "aob" ? "(hex bytes, ?? = any)" : vt === "float" || vt === "double" ? "(rounded match)" : "";
}
$("#scan-type").onchange = updateValueInputs;
$("#value-type").onchange = fillScanTypes;

function resetScanUI() {
  S.scanned = false;
  $("#value-type").disabled = false;
  $("#opt-writable").disabled = $("#opt-fast").disabled = false;
  $("#btn-next").disabled = $("#btn-new").disabled = true;
  $("#btn-first").disabled = false;
  $("#result-count").textContent = "No scan yet";
  $("#scan-time").textContent = "";
  $("#result-body").innerHTML = "";
  $("#scan-tip").classList.remove("hidden");
  fillScanTypes();
}

async function doScan(first) {
  const st = $("#scan-type").value;
  try {
    if (first) await call("first_scan", $("#value-type").value, st, $("#scan-v1").value, $("#scan-v2").value, $("#opt-writable").checked, $("#opt-fast").checked);
    else await call("next_scan", st, $("#scan-v1").value, $("#scan-v2").value);
  } catch { return; }
  $("#btn-first").disabled = $("#btn-next").disabled = $("#btn-new").disabled = true;
  $("#scan-progress").classList.remove("hidden");
  $("#btn-cancel").classList.remove("hidden");
  watchScan();
}
async function watchScan() {
  const s = await call("scan_status");
  S.scanStatus = s;
  $("#scan-bar").style.width = (s.progress * 100).toFixed(1) + "%";
  if (s.running) return setTimeout(watchScan, 120);
  $("#scan-progress").classList.add("hidden");
  $("#btn-cancel").classList.add("hidden");
  if (s.error) toast(s.error, true);
  if (s.message) toast(s.message);
  const ok = s.scan_no > 0;
  S.scanned = ok;
  $("#btn-first").disabled = ok;
  $("#btn-next").disabled = $("#btn-new").disabled = !ok;
  $("#value-type").disabled = $("#opt-writable").disabled = $("#opt-fast").disabled = ok;
  $("#scan-tip").classList.toggle("hidden", ok);
  if (ok) $("#scan-time").textContent = `scan ${s.scan_no} · ${s.elapsed}s`;
  fillScanTypes();
  refreshResults();
}
$("#btn-first").onclick = () => doScan(true);
$("#btn-next").onclick = () => doScan(false);
$("#btn-new").onclick = async () => { await call("new_scan"); resetScanUI(); };
$("#btn-cancel").onclick = () => call("cancel_scan");
$("#scan-v1").addEventListener("keydown", (e) => { if (e.key === "Enter") (S.scanned ? $("#btn-next") : $("#btn-first")).click(); });

const SHOW_ROWS = 300;
async function refreshResults() {
  if (S.page !== "scanner" || S.scanStatus.running) return;
  const s = await call("scan_status");
  if (!s.scan_no) return;
  if (s.snapshot) {
    $("#result-count").textContent = `${s.count.toLocaleString()} possible addresses (snapshot taken)`;
    $("#result-body").innerHTML = `<tr><td colspan="4" class="muted" style="white-space:normal;padding:20px">Values are hidden for unknown-value scans. Change the value in game, then choose Increased / Decreased / Changed / Unchanged and press Next Scan.</td></tr>`;
    return;
  }
  const rows = await call("scan_results", 0, SHOW_ROWS);
  $("#result-count").textContent = s.count > SHOW_ROWS ? `Found ${s.count.toLocaleString()} (showing first ${SHOW_ROWS})` : `Found ${s.count.toLocaleString()}`;
  $("#result-body").innerHTML = rows.map((r) => `<tr data-addr="${r.address}">
    <td class="mono ${r.label.includes("+") ? "static" : ""}" title="${r.address}">${esc(r.label)}</td>
    <td class="mono ${r.value !== r.previous && r.previous !== "??" ? "changed" : ""}">${esc(r.value)}</td>
    <td class="mono muted">${esc(r.previous)}</td>
    <td style="text-align:right"><button class="btn sm row-btn" data-add>+ Add</button></td></tr>`).join("");
}
async function addResult(addr) {
  const vt = S.scanStatus.value_type || $("#value-type").value;
  const len = vt === "aob" ? $("#scan-v1").value.trim().split(/\s+/).length : 0;
  await call("table_add", addr, vt, "No description", len);
  toast(`Added ${addr} to cheat table`);
  pollStatus(); refreshTable(true);
}
$("#result-body").addEventListener("dblclick", (e) => { const tr = e.target.closest("tr[data-addr]"); if (tr) addResult(tr.dataset.addr); });
$("#result-body").addEventListener("click", (e) => { if (e.target.matches("[data-add]")) addResult(e.target.closest("tr").dataset.addr); });

// ------------------------------------------------------------------ cheat table
let tableSig = "";
async function refreshTable(force = false) {
  let rows;
  try { rows = await call("table"); } catch { return; }
  $("#table-count").textContent = rows.length;
  if (S.page !== "table" && !force) return;
  $("#table-empty").classList.toggle("hidden", rows.length > 0);
  const sig = rows.map((r) => [r.id, r.description, r.address, r.type, r.hotkey, r.frozen].join("|")).join("\n");
  if (force || sig !== tableSig) {
    tableSig = sig;
    $("#table-body").innerHTML = rows.map((r) => `<tr data-id="${r.id}">
      <td><label class="switch"><input type="checkbox" data-freeze ${r.frozen ? "checked" : ""}><span></span></label></td>
      <td class="editable" data-edit="description">${esc(r.description)}</td>
      <td class="mono editable" data-edit="address" title="${esc(r.resolved)}">${esc(r.address)}</td>
      <td class="editable" data-edit="type">${esc(TYPE_LABELS[r.type] || r.type)}</td>
      <td class="mono editable" data-edit="value" data-val>${esc(r.value)}</td>
      <td><span class="hotkey ${r.hotkey ? "" : "unset"}" data-hk>${esc(r.hotkey || "No key")}</span></td>
      <td style="text-align:right"><button class="btn sm ghost row-btn" data-del>Remove</button></td></tr>`).join("");
  } else {
    rows.forEach((r) => { const c = $(`tr[data-id="${r.id}"] [data-val]`); if (c) c.textContent = r.value; });
  }
}
$("#table-body").addEventListener("change", async (e) => {
  if (!e.target.matches("[data-freeze]")) return;
  const id = +e.target.closest("tr").dataset.id;
  try { await call("table_freeze", id, e.target.checked); } catch { e.target.checked = !e.target.checked; }
  refreshTable(true);
});
$("#table-body").addEventListener("click", async (e) => {
  const tr = e.target.closest("tr"); if (!tr) return;
  const id = +tr.dataset.id;
  if (e.target.matches("[data-del]")) { await call("table_remove", id); return refreshTable(true); }
  if (e.target.matches("[data-hk]")) {
    if (needPro("hotkeys", "Hotkeys")) return;
    const k = await captureHotkey(e.target.textContent);
    if (k !== null) { await call("table_update", id, { hotkey: k }); refreshTable(true); }
    return;
  }
  const td = e.target.closest("[data-edit]"); if (!td) return;
  const field = td.dataset.edit;
  let v;
  if (field === "type") {
    v = await promptModal({ title: "Value type", fields: [{ name: "v", label: "Type", value: Object.keys(TYPE_LABELS).find((k) => TYPE_LABELS[k] === td.textContent), options: Object.entries(TYPE_LABELS).filter(([k]) => k !== "aob") }] });
    if (v) await call("table_update", id, { type: v.v });
  } else if (field === "value") {
    v = await promptModal({ title: "Change value", fields: [{ name: "v", label: "New value", value: td.textContent }], ok: "Write" });
    if (v) { await call("table_set_value", id, v.v); toast("Value written"); }
  } else {
    v = await promptModal({ title: field === "address" ? "Edit address" : "Edit description",
      note: field === "address" ? "Hex address, <code>module.exe+offset</code>, or pointer chain like <code>[[game.exe+1A2B]+10]+4C</code>" : "",
      fields: [{ name: "v", label: field[0].toUpperCase() + field.slice(1), value: td.textContent }] });
    if (v) await call("table_update", id, { [field]: v.v });
  }
  refreshTable(true);
});
$("#btn-add-addr").onclick = async () => {
  const v = await promptModal({ title: "Add address", note: "Hex address, <code>module.exe+offset</code>, or pointer chain like <code>[[game.exe+1A2B]+10]+4C</code>",
    fields: [{ name: "desc", label: "Description", placeholder: "Health" }, { name: "addr", label: "Address", placeholder: "game.exe+1A2B3C" },
      { name: "type", label: "Type", value: "4 bytes", options: Object.entries(TYPE_LABELS).filter(([k]) => k !== "aob") }], ok: "Add" });
  if (v && v.addr) { await call("table_add", v.addr, v.type, v.desc); refreshTable(true); pollStatus(); }
};
$("#btn-save").onclick = async () => {
  if (needPro("save_tables", "Saving tables")) return;
  const v = await promptModal({ title: "Save cheat table", fields: [{ name: "n", label: "Name", value: S.status.name?.replace(/\.exe$/i, "") || "" }], ok: "Save" });
  if (v && v.n) { await call("save_table", v.n); toast("Table saved"); }
};
$("#btn-load").onclick = async () => {
  const names = await call("list_tables");
  if (!names.length) return toast("No saved tables yet");
  const v = await promptModal({ title: "Load cheat table", fields: [{ name: "n", label: "Table", options: names.map((n) => [n, n]) }], ok: "Load" });
  if (v) { await call("load_table", v.n); toast("Table loaded"); refreshTable(true); }
};
$("#btn-export").onclick = async () => {
  if (needPro("export_trainer", "Making trainers from tables")) return;
  const v = await promptModal({ title: "Make a trainer", note: "Turns this table into a trainer in your Games library. Use module-relative or pointer addresses so it keeps working after the game restarts.",
    fields: [{ name: "name", label: "Game name", value: S.status.name?.replace(/\.exe$/i, "") || "" }, { name: "proc", label: "Process", value: S.status.name || "" }], ok: "Create" });
  if (v && v.name) { await call("export_trainer", v.name, v.proc); toast("Trainer created: see Games"); }
};

// ------------------------------------------------------------------ account
async function loadAccount() {
  const L = await call("license");
  S.license = L;
  $("#plans").innerHTML = Object.entries(L.plans).map(([id, p]) => `
    <div class="plan ${id} ${L.plan === id ? "current" : ""}">
      <h2>${esc(p.name)}</h2><div class="price">${esc(p.price)}</div>
      <ul>${Object.entries(L.features).map(([f, info]) => `<li class="${p.features.includes(f) ? "" : "no"}">${esc(info.label)}</li>`).join("")}</ul>
      ${L.plan === id ? `<button class="btn block" disabled>Current plan</button>` : id !== "free" ? `<button class="btn primary block" data-buy="${id}">Upgrade to ${esc(p.name)}</button>` : ""}
    </div>`).join("");
  $("#license-state").textContent = L.plan === "free"
    ? (L.expired ? "Your subscription has expired. You're back on Free." : "You're on the Free plan.")
    : `${L.plan_name} active${L.expires ? ` until ${L.expires}` : ""} · key ${L.key}`;
  $("#btn-deactivate").classList.toggle("hidden", !L.key);
  $("#machine-id").textContent = `Machine ID: ${L.machine_id}`;
}
$("#plans").addEventListener("click", (e) => {
  if (!e.target.matches("[data-buy]")) return;
  if (STORE_URL) window.open(STORE_URL, "_blank");
  else toast("Checkout isn't set up yet. Enter a license key below.");
});
$("#btn-activate").onclick = async () => {
  try { await call("activate", $("#license-key").value); $("#license-key").value = ""; toast("License activated"); loadAccount(); pollStatus(); } catch {}
};
$("#btn-deactivate").onclick = async () => { await call("deactivate"); loadAccount(); pollStatus(); };

// ------------------------------------------------------------------ boot
async function boot() {
  const info = await call("info");
  $("#version").textContent = "v" + info.version;
  S.scanTypes = info.scan_types;
  S.license = await call("license");
  fillScanTypes();
  await pollStatus();
  loadGames();
  setInterval(pollStatus, 1000);
  setInterval(() => refreshTable(), 500);
  setInterval(() => { if (S.page === "scanner") refreshResults(); }, 900);
  setInterval(async () => { if (S.page === "trainer" && S.trainer) { try { updateTrainer(await call("trainer_view")); } catch {} } }, 1000);
  setInterval(() => { if (S.page === "games") renderGames(); }, 2000);
}
window.addEventListener("pywebviewready", boot);
