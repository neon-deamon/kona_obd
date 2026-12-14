// Kona EV Monitor – Oberfläche
const { lineChart, cellBars, divBars, heatmap, scatter, hBars, fmtNum, fmtTime } = window.Charts;
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const api = async (p, body) => {
  const r = await fetch("/api/" + p, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const j = await r.json();
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
};
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const dt = (ts) => ts ? new Date(ts * 1000).toLocaleString("de-DE", { day: "2-digit", month: "2-digit", year: "2-digit", hour: "2-digit", minute: "2-digit" }) : "–";
const dur = (s) => { if (s == null) return "–"; s = Math.round(s); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60); return h ? `${h} h ${m} min` : `${m} min`; };
const v = (x, d = 1, u = "") => x == null ? "–" : fmtNum(x, d) + (u ? ` <small>${u}</small>` : "");
const STATE = { fahrt: "Fahrt", stand: "Stand (an)", aus: "Ruhe", laden_ac: "Laden AC", laden_dc: "Laden DC", unbekannt: "–" };

let S = {}; // letzter Zustand
let tab = "overview";
let cellMode = "abs";
let heatRange = 1800, histRange = 3600;
let meta = null, selectedCharge = null;
let slowTimer = 0;

function kpi(label, value, hint = "", hero = false) {
  return `<div class="kpi${hero ? " hero" : ""}"><div class="label">${label}</div><div class="value">${value}</div>${hint ? `<div class="hint">${hint}</div>` : ""}</div>`;
}
function table(el, cols, rows, opts = {}) {
  if (!rows.length) { el.innerHTML = `<tr><td class="muted">${opts.empty || "Noch keine Einträge"}</td></tr>`; return; }
  el.innerHTML = `<thead><tr>${cols.map((c) => `<th class="${c.num ? "num" : ""}">${c.label}</th>`).join("")}</tr></thead><tbody>` +
    rows.map((r, i) => `<tr data-i="${i}" class="${opts.click ? "clickable" : ""} ${opts.selected && opts.selected(r) ? "selected" : ""}">${cols.map((c) => `<td class="${c.num ? "num" : ""}">${c.f ? c.f(r) : esc(r[c.k])}</td>`).join("")}</tr>`).join("") + "</tbody>";
  if (opts.click) el.querySelectorAll("tbody tr").forEach((tr) => tr.addEventListener("click", () => opts.click(rows[+tr.dataset.i])));
}

// ------------------------------------------------------------ Navigation
$$("#nav button").forEach((b) => b.addEventListener("click", () => {
  $$("#nav button").forEach((x) => x.classList.toggle("active", x === b));
  tab = b.dataset.tab;
  $$(".tab").forEach((t) => t.classList.toggle("active", t.id === "tab-" + tab));
  render(); slow();
}));
function seg(sel, cb) {
  $$(sel + " button").forEach((b) => b.addEventListener("click", () => {
    $$(sel + " button").forEach((x) => x.classList.toggle("active", x === b)); cb(b.dataset);
  }));
}
seg("#cell-mode", (d) => { cellMode = d.m; renderBattery(); });
seg("#heat-range", (d) => { heatRange = +d.r; slow(); });
seg("#hist-range", (d) => { histRange = +d.r; slow(); });

// ------------------------------------------------------------ Verbindung
const CONN_HINTS = {
  usb: "Adapter einstecken. Fehlt der COM-Port, braucht er meist einen CH340- oder FTDI-Treiber.",
  bt: "Adapter erst in Windows koppeln (PIN meist 1234 oder 0000). Danach erscheint ein COM-Port „Serielle Standardverbindung über Bluetooth“, meist ist der ausgehende der richtige. Alternativ die MAC-Adresse eintragen.",
  ble: "Für Adapter, die sich nicht koppeln lassen (z. B. vLinker, Veepeak BLE, iOS-Adapter). Nicht in Windows koppeln, sondern hier suchen. Braucht das Python-Paket „bleak“.",
  wifi: "Laptop mit dem WLAN des Adapters verbinden (heißt oft „WiFi_OBDII“). Standard ist 192.168.0.10, Port 35000; manche nutzen 192.168.4.1 und Port 35000.",
};
function connMode() {
  const m = $("#mode").value;
  $("#port-row").style.display = m === "usb" || m === "bt" ? "" : "none";
  $("#bt-row").style.display = m === "bt" ? "" : "none";
  $("#ble-row").style.display = m === "ble" ? "" : "none";
  $("#wifi-row").style.display = m === "wifi" ? "" : "none";
  $("#conn-hint").textContent = CONN_HINTS[m] || "";
  if (m === "usb" || m === "bt") loadPorts();
}
$("#mode").addEventListener("change", connMode);
$("#btn-ports").addEventListener("click", loadPorts);
async function loadPorts() {
  const bt = $("#mode").value === "bt";
  let ports = await api("ports");
  // Bluetooth-Ports bei „Bluetooth“ nach oben, bei „USB“ nach unten
  ports = ports.slice().sort((a, b) => (bt ? b.bluetooth - a.bluetooth : a.bluetooth - b.bluetooth));
  $("#port").innerHTML = ports.length ? ports.map((p) => `<option value="${esc(p.device)}">${esc(p.device)} – ${esc(p.description)}${p.bluetooth ? " (Bluetooth)" : ""}</option>`).join("")
    : `<option value="">${bt ? "Kein Port (gekoppelt?)" : "Kein COM-Port gefunden (Adapter eingesteckt? Treiber?)"}</option>`;
}
$("#btn-ble").addEventListener("click", async () => {
  const btn = $("#btn-ble"); btn.disabled = true;
  $("#ble-dev").innerHTML = `<option value="">Suche läuft (5 s) …</option>`;
  try {
    const r = await api("ble/scan");
    if (!r.available) {
      $("#ble-dev").innerHTML = `<option value="">„bleak“ fehlt</option>`;
      alert("Für Bluetooth LE fehlt das Python-Paket „bleak“.\nIm App-Ordner einmal ausführen:\n.venv\\Scripts\\python.exe -m pip install bleak\n(start.bat versucht das beim Start automatisch.)");
    } else {
      $("#ble-dev").innerHTML = r.devices.length ? r.devices.map((d) => `<option value="${esc(d.address)}">${esc(d.name || "(ohne Namen)")}${d.obd ? " ★" : ""} – ${esc(d.address)}</option>`).join("")
        : `<option value="">Nichts gefunden (Auto an? Adapter blinkt?)</option>`;
    }
  } catch (e) { $("#ble-dev").innerHTML = `<option value="">Suche fehlgeschlagen</option>`; alert("Bluetooth-Suche fehlgeschlagen:\n" + e.message); }
  btn.disabled = false;
});
$("#btn-connect").addEventListener("click", async () => {
  $("#btn-connect").disabled = true; $("#conn-text").textContent = "Verbinde …";
  const m = $("#mode").value;
  const body = { mode: m };
  if (m === "usb") body.port = $("#port").value;
  if (m === "bt") { body.port = $("#port").value; body.address = $("#bt-mac").value.trim(); }
  if (m === "ble") body.address = $("#ble-dev").value;
  if (m === "wifi") { body.host = $("#wifi-host").value.trim(); body.tcp_port = $("#wifi-port").value.trim(); }
  try { await api("connect", body); }
  catch (e) { alert("Verbindung fehlgeschlagen:\n" + e.message); }
  $("#btn-connect").disabled = false; tick(); slow();
});
$("#btn-disconnect").addEventListener("click", async () => { await api("disconnect", {}); tick(); });

// ------------------------------------------------------------ Hauptschleife
async function tick() {
  try { S = await api("state"); } catch (e) { $("#conn-text").textContent = "Server nicht erreichbar"; $("#conn-dot").className = "dot err"; return; }
  const st = S.status || {};
  $("#conn-dot").className = "dot " + (st.connected ? (st.message?.startsWith("Daten") ? "on" : "err") : "");
  $("#conn-text").textContent = st.connected ? `${st.mode === "sim" ? "Simulation" : st.port}: ${st.message}` : "Nicht verbunden";
  $("#btn-connect").style.display = st.connected ? "none" : ""; $("#btn-disconnect").style.display = st.connected ? "" : "none";
  $("#vin").textContent = S.vin || "";
  const ban = st.mode === "sim" ? `<div class="banner sim"><span><b>Simulation.</b> Die Werte kommen von einem simulierten Kona im Zeitraffer. Seine echte Kapazität ist absichtlich 93 %, damit du siehst, was die SOH-Schätzung leistet. Die Daten landen in einer eigenen Datenbank.</span></div>`
    : !st.connected ? `<div class="banner"><span><b>Nicht verbunden.</b> Wähle links deinen OBD-Adapter (USB, Bluetooth oder WLAN), oder starte die Simulation. Gespeicherte Daten bleiben sichtbar.</span></div>` : "";
  if ($("#banner").innerHTML !== ban) $("#banner").innerHTML = ban;
  render();
}
function render() {
  ({ overview: renderOverview, battery: renderBattery, charging: renderChargingLive, trips: renderTripsLive, vehicle: renderVehicle, modding: renderMods }[tab] || (() => {}))();
}
setInterval(tick, 1500);
setInterval(() => { if (++slowTimer % 6 === 0) slow(); }, 1500);
let resizeT;
window.addEventListener("resize", () => { clearTimeout(resizeT); resizeT = setTimeout(() => { $$(".chart").forEach((c) => c.style.minHeight = ""); render(); slow(); }, 200); });

const M = () => S.metrics || {};

// ------------------------------------------------------------ Übersicht
function sohEst() { return S.soh?.soh_est; }
function renderOverview() {
  const m = M(), r = S.range || {};
  const est = sohEst();
  const soc = m.soc_bms;
  $("#hero-soc").innerHTML = soc != null ? `${fmtNum(soc, 1)}<small>%</small>` : "–<small>%</small>";
  const charging = (m.state || "").startsWith("laden");
  $("#hero-meta").innerHTML = soc != null
    ? `Im Cockpit angezeigt: <b>${fmtNum(m.soc_display, 1)} %</b><br>${fmtNum(m.energy_left_kwh, 1)} kWh im Akku, etwa <b>${fmtNum(r.range_km, 0)} km</b> Reichweite${charging ? `<br>Lädt mit <b>${fmtNum(-(m.power_kw || 0), 1)} kW</b>` : ""}`
    : "Warte auf Daten vom Batteriesteuergerät";
  const fill = $("#hero-fill");
  fill.style.width = (soc ?? 0) + "%";
  fill.className = "pack-fill" + (charging ? " charging" : soc != null && soc < 15 ? " low" : "");
  renderCellband();
  renderCar();
  const s = S.soh || {};
  const bar = (l, x, c) => `<div class="compare"><div class="small">${l}</div><div class="bar"><div style="width:${Math.max(0, Math.min(100, ((x ?? 0) - 70) / 30 * 100))}%;background:${c}"></div></div><div class="num"><b>${x != null ? fmtNum(x, 1) + " %" : "–"}</b></div></div>`;
  $("#ov-health").innerHTML = bar("SOH laut BMS", m.soh_bms, "var(--series-7)") + bar("SOH geschätzt", est, "var(--charge)") +
    `<div class="small muted">${est != null ? `Geschätzt aus ${s.n} Messfenster${s.n === 1 ? "" : "n"}, Unsicherheit ± ${fmtNum(s.uncertainty, 1)} %. Echte Kapazität etwa ${fmtNum(s.cap_kwh_est, 1)} kWh.` : "Die Schätzung braucht eine Fahrt oder Ladung mit mindestens 10 % SOC-Hub."} Skala 70 bis 100 %.</div>`;
  $("#kpis").innerHTML = [
    kpi("Leistung", v(m.power_kw, 1, "kW"), (m.power_kw ?? 0) < 0 ? "lädt oder rekuperiert" : "entlädt"),
    kpi("Spannung", v(m.pack_v, 1, "V"), `${fmtNum(m.current_a, 1)} A`),
    kpi("Akku-Temperatur", m.temp_min != null ? `${fmtNum(m.temp_min, 0)}–${fmtNum(m.temp_max, 0)} <small>°C</small>` : "–", `Kühlmittel ${fmtNum(m.inlet_temp, 0)} °C`),
    kpi("Zellspreizung", v(m.cell_spread_mv, 0, "mV"), m.cell_v_min != null ? `${m.cell_v_min.toFixed(2)} bis ${m.cell_v_max.toFixed(2)} V` : ""),
    kpi("12V-Batterie", v(m.aux_v, 2, "V"), m.aux_soc != null ? `${fmtNum(m.aux_soc, 0)} % geladen` : ""),
    kpi("Zustand", STATE[m.state] || "–", m.speed != null ? `${fmtNum(m.speed, 0)} km/h, Stufe ${m.gear || "–"}` : ""),
    kpi("Außen / innen", m.outside_temp != null ? `${fmtNum(m.outside_temp, 0)} / ${fmtNum(m.cabin_temp, 0)} <small>°C</small>` : "–"),
  ].join("");
  renderAlarms($("#ov-alarms"));
}
// ------------------------------------------------------------ Fahrzeug von oben
const DOORS = [["fl", "Fahrertür"], ["fr", "Beifahrertür"], ["rl", "hinten links"], ["rr", "hinten rechts"]];
function renderCar() {
  const m = M(), car = $("#car");
  if (!car) return;
  const live = !!S.status?.connected;
  const has = (k) => live && m[k] != null;
  const on = (k) => has(k) && m[k] >= 0.5;
  const body = has("door_fl");
  const charging = (m.state || "").startsWith("laden");
  car.classList.toggle("nodata", !body);
  car.classList.toggle("lights", on("headlights"));
  car.classList.toggle("hazard", on("hazard"));
  car.classList.toggle("charging", live && charging);
  car.classList.toggle("driving", live && (m.speed || 0) >= 1);
  car.classList.toggle("on", live && (m.state === "fahrt" || m.state === "stand" || (m.ign_igpm || 0) > 0));
  for (const [d] of DOORS) {
    $("#door-" + d).classList.toggle("open", on("door_" + d));
    $("#dw-" + d).classList.toggle("open", on("door_" + d));
  }
  window.Car3D?.update({
    doors: Object.fromEntries(DOORS.map(([d]) => [d, on("door_" + d)])), trunk: on("trunk"), hood: on("hood"),
    lights: on("headlights"), hazard: on("hazard"), charging: live && charging, speed: live ? m.speed || 0 : 0, nodata: !body,
    on: live && (m.state === "fahrt" || m.state === "stand" || (m.ign_igpm || 0) > 0),
  });
  $("#car-trunk").classList.toggle("open", on("trunk"));
  $("#car-hood").classList.toggle("open", on("hood"));
  const locks = ["lock_fl", "lock_fr", "lock_rl", "lock_rr"];
  const lockKnown = locks.some(has), locked = lockKnown && locks.every(on) && !on("trunk");
  $("#car .lockmark").setAttribute("class", "lockmark " + (!lockKnown ? "unknown" : locked ? "locked" : "unlocked"));

  const na = '<b class="na">keine Daten</b>';
  const row = (l, val) => `<li><span>${l}</span>${val}</li>`;
  const yesno = (k, yes, no, warnYes = true) => !has(k) ? na : on(k) ? `<b class="${warnYes ? "warn" : "ok"}">${yes}</b>` : `<b class="ok">${no}</b>`;
  const openDoors = DOORS.filter(([d]) => on("door_" + d)).map(([, l]) => l);
  const doorTxt = !body ? na : openDoors.length ? `<b class="warn">offen: ${openDoors.join(", ")}</b>` : '<b class="ok">alle geschlossen</b>';
  const lockTxt = !lockKnown ? na : locked ? '<b class="ok">verriegelt</b>' : `<b class="warn">offen${locks.filter(on).length ? " (teilweise)" : ""}</b>`;
  const belts = has("belt_driver") ? [on("belt_driver") ? "Fahrer" : null, on("belt_passenger") ? "Beifahrer" : null].filter(Boolean) : null;
  $("#car-list").innerHTML = [
    row("Türen", doorTxt),
    row("Heckklappe", yesno("trunk", "offen", "zu")),
    row("Fronthaube", yesno("hood", "offen", "zu")),
    row("Zentralverriegelung", lockTxt),
    row("Abblendlicht", yesno("headlights", "an", "aus", false)),
    row("Warnblinker", yesno("hazard", "an", "aus")),
    row("Angeschnallt", belts == null ? na : `<b class="ok">${belts.length ? belts.join(" und ") : "niemand"}</b>`),
    row("Fahrstufe", live && m.gear ? `<b class="ok">${m.gear}${m.speed ? ` · ${fmtNum(m.speed, 0)} km/h` : ""}</b>` : na),
  ].join("");
  const badge = !live ? "Nicht verbunden" : charging ? `<b>Lädt</b> · ${fmtNum(-(m.power_kw || 0), 1)} kW` : (m.speed || 0) >= 1 ? `<b>Fährt</b> · ${fmtNum(m.speed, 0)} km/h` : !body ? "Karosseriedaten fehlen" : openDoors.length ? "<b>Tür offen</b>" : locked ? "<b>Geparkt</b> · verriegelt" : "<b>Steht</b>";
  $("#car-badge").innerHTML = badge;
  $("#car-note").style.display = live && body ? "none" : "";
  if (live && !body) $("#car-note").textContent = "Das Gateway-Steuergerät (IGPM) antwortet nicht. Bei manchen Autos klappt das nur mit eingeschalteter Zündung. Türen, Schloss und Licht bleiben dann leer.";
}
function renderCellband() {
  const box = $("#cellband"), cells = S.cells || [];
  const nc = cells.length || 98;
  if (box.children.length !== nc) box.innerHTML = Array.from({ length: nc }, (_, i) => `<div data-i="${i}"></div>`).join("");
  const vals = cells.filter((c) => c != null);
  const avg = vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : 0;
  const lo = vals.length ? Math.min(...vals) : 0, hi = vals.length ? Math.max(...vals) : 0;
  const mix = (a, b, t) => a.map((x, i) => Math.round(x + (b[i] - x) * t));
  const NEG = [0x33, 0x8c, 0xed], MID = [0x3a, 0x43, 0x50], POS = [0xeb, 0x62, 0x63];
  [...box.children].forEach((d, i) => {
    const c = cells[i];
    if (c == null) { d.style.background = ""; d.style.height = "30%"; d.style.alignSelf = "end"; return; }
    const dev = (c - avg) * 1000, t = Math.min(1, Math.abs(dev) / 40);
    d.style.background = `rgb(${mix(MID, dev < 0 ? NEG : POS, t).join(",")})`;
    d.style.height = `${Math.max(25, Math.min(100, 70 + dev * 0.6))}%`;
    d.style.alignSelf = "end";
  });
  const m = M();
  $("#band-info").textContent = vals.length ? `${nc} Zellen${S.pack ? " (" + S.pack.replace(/, \d+ Zellen/, "") + "-Akku)" : ""}, Mittel ${avg.toFixed(3)} V, niedrigste Zelle Nr. ${m.cell_min_no_calc ?? "–"}, Spreizung ${m.cell_spread_mv ?? "–"} mV` : "Zellspannungen werden geladen";
  if (!box.dataset.hover) {
    box.dataset.hover = 1;
    box.addEventListener("mousemove", (ev) => {
      const i = +ev.target.dataset.i, cs = S.cells || [], c = cs[i];
      if (isNaN(i) || c == null) return;
      const vs = cs.filter((x) => x != null), a = vs.reduce((p, q) => p + q, 0) / vs.length;
      Charts.showTip(ev, `<b>Zelle ${i + 1}</b><div>${c.toFixed(3)} V</div><div class="muted">${fmtNum((c - a) * 1000, 0)} mV zum Mittel</div>`);
    });
    box.addEventListener("mouseleave", Charts.hideTip);
  }
}
function renderAlarms(el) {
  const al = S.alarms || [];
  const icon = { kritisch: "!!", warnung: "!", info: "i" };
  const LV = { kritisch: "Kritisch", warnung: "Warnung", info: "Hinweis" };
  const html = al.length
    ? al.map((a) => `<div class="alarm ${a.level}"><div class="ic">${icon[a.level] || "!"}</div><div><div>${esc(a.message)}</div><div class="lv">${LV[a.level] || a.level}, seit ${dt(a.ts)}</div></div></div>`).join("")
    : `<div class="ok-note"><div class="ic">✓</div><div>Alles unauffällig. Überwacht werden Zellen, Temperaturen, 12V-Batterie, Reifendruck und das Ladeverhalten.</div></div>`;
  if (el.innerHTML !== html) el.innerHTML = html;
}

// ------------------------------------------------------------ Modding
const MODS = [
  { g: "app", t: "Daten, die das Cockpit verschweigt", d: "Alle Zellspannungen, der echte Gesundheitszustand, Ladekurven, Temperaturen jedes Moduls und die Lebensdauer-Zähler des BMS. Das Auto misst das alles, zeigt es aber nicht an.", h: "Ist in dieser App bereits freigeschaltet, nur lesend über den OBD-Adapter.", r: "app", tags: ["In dieser App"] },
  { g: "gruen", t: "Ladeziel und Ladestrom", d: "Ladeziel für AC und DC getrennt einstellen, z. B. 80 % im Alltag und 100 % nur vor langen Fahrten. Der AC-Ladestrom lässt sich reduzieren, etwa für schwache Hausanschlüsse.", h: "Infotainment: EV-Menü → Ladeeinstellungen", r: "gruen", tags: ["Akku schonen"] },
  { g: "gruen", t: "Rekuperation und Einpedal-Fahren", d: "Mit den Lenkradwippen wählst du die Rekuperationsstufe (0 bis 3). Die linke Wippe gedrückt halten bremst den Kona per Rekuperation bis zum Stillstand. Je nach Softwarestand gibt es eine automatische Stufe, die sich dem Verkehr anpasst.", h: "Lenkradwippen; Details im Fahrzeughandbuch unter „Regeneratives Bremsen“", r: "gruen", tags: ["Reichweite"] },
  { g: "gruen", t: "Vorklimatisieren und Ladeplanung", d: "Abfahrtszeit festlegen: Der Kona heizt oder kühlt den Innenraum am Ladekabel vor und lädt im günstigen Zeitfenster. Spart im Winter spürbar Reichweite.", h: "Infotainment: EV-Menü → Geplante Klimatisierung bzw. Ladezeiten; auch per Bluelink-App", r: "gruen", tags: ["Winter", "Reichweite"] },
  { g: "gruen", t: "Komfortfunktionen im Fahrzeugmenü", d: "Viele Dinge, die andere Marken nur per Codierung ändern, sind beim Kona im Menü: Anzahl der Komfortblinker, automatisches Ver- und Entriegeln, Begrüßungslicht, Nachleuchten der Scheinwerfer, je nach Ausstattung das Anklappen der Spiegel.", h: "Infotainment: Einstellungen → Fahrzeug (Benutzereinstellungen)", r: "gruen", tags: ["Komfort"] },
  { g: "gruen", t: "Eco+ und Nebenverbraucher", d: "Der Fahrmodus Eco+ begrenzt Klima, Heizung und Höchstgeschwindigkeit, wenn es mit der Reichweite knapp wird. Sitz- und Lenkradheizung brauchen deutlich weniger Energie als die Innenraumheizung.", h: "Fahrmodus-Taste an der Mittelkonsole", r: "gruen", tags: ["Reichweite"] },
  { g: "gruen", t: "Software- und Kartenupdates", d: "Infotainment-Updates bringen teils neue Funktionen (z. B. kabelloses Android Auto/CarPlay je nach Gerät). Steuergeräte-Updates, etwa für BMS oder Ladesteuerung, gibt es über Werkstatt-Kampagnen. Frag beim Händler nach offenen Aktionen für deine Fahrgestellnummer.", h: "Navigation Updater von Hyundai; Werkstatt für Steuergeräte", r: "gruen", tags: ["Neue Funktionen"] },
  { g: "gelb", t: "Variantencodierung beim Händler", d: "Mit dem Hyundai-Werkstatttester (GDS) lassen sich Ausstattungsoptionen in Steuergeräten aktivieren, wenn die Hardware verbaut ist, z. B. nach Nachrüstungen. Was geht, hängt stark von Ausstattung und Markt ab.", h: "Nur über eine Hyundai-Werkstatt; vorher fragen, ob die Garantie betroffen ist", r: "gelb", tags: ["Werkstatt"] },
  { g: "gelb", t: "Händlermodus im Radio", d: "Über das Versions-Menü und den Code 2400 gelangt man in einen Händlermodus. Laut Erfahrungsberichten zeigt er vor allem Systeminfos und nichts, was sich lohnt. Einige Untermenüs versetzen das Gerät in Testmodi für Spezialgeräte.", h: "Nur anschauen, nichts verstellen; vorher wissen, wie man ihn wieder verlässt", r: "gelb", tags: ["Wenig Nutzen"] },
  { g: "gelb", t: "Servicefunktionen mit Car Scanner", d: "Apps wie Car Scanner bieten für Hyundai/Kia vor allem das Zurücksetzen der Serviceanzeige. Das schreibt ins Steuergerät und braucht einen hochwertigen ELM327 mit vollem Befehlssatz.", h: "Nur mit gutem Adapter und bei stehendem Auto; diese App schreibt bewusst nichts", r: "gelb", tags: ["Schreibt ins Auto"] },
  { g: "rot", t: "Fußgänger-Warnton abschalten", d: "Der künstliche Fahrsound (AVAS) ist in der EU für E-Autos vorgeschrieben (Verordnung EU 540/2014). Abschalten führt zum Erlöschen der Betriebserlaubnis und gefährdet Fußgänger.", h: "Nicht machen", r: "rot", tags: ["Illegal"] },
  { g: "rot", t: "Akkupuffer freigeben oder schneller laden", d: "Die Grenzen für Spannung, Ladeleistung und Puffer sitzen im BMS und schützen vor Lithium-Plating, Überhitzung und Brand. Über OBD lassen sie sich nicht ändern, und das ist gut so.", h: "Nicht möglich und nicht sinnvoll", r: "rot", tags: ["Hochvolt", "Brandgefahr"] },
  { g: "rot", t: "Mehr Motorleistung", d: "Für den Kona Elektro gibt es kein seriöses Leistungstuning. Eingriffe in Motor- oder Inverter-Steuerung gefährden Typgenehmigung, Garantie und die Hochvoltsicherheit.", h: "Nicht machen", r: "rot", tags: ["Typgenehmigung"] },
  { g: "rot", t: "Fehlercodes löschen, um Warnungen loszuwerden", d: "Ein gelöschter Code beseitigt nicht die Ursache. Gerade bei Hochvolt-Fehlern (Isolation, Zellen, Kühlung) gehört das Auto in die Werkstatt. Diese App liest Fehler deshalb nur aus.", h: "Code notieren, Bedeutung im Reiter Diagnose nachsehen, Werkstatt fragen", r: "rot", tags: ["Sicherheit"] },
];
function renderMods() {
  const box = $("#mods");
  if (box.dataset.done) return;
  const RISK = { app: ["", "badge good"], gruen: ["Ohne Risiko", "badge good"], gelb: ["Mit Vorsicht", "badge warn"], rot: ["Nicht machen", "badge crit"] };
  const groups = [
    ["app", "Schon freigeschaltet", "Was diese App aus dem Auto herausholt, ohne etwas zu verändern."],
    ["gruen", "Offiziell einstellbar", "Funktionen, die viele nicht kennen, die aber ohne Werkzeug und ohne Risiko gehen."],
    ["gelb", "Nur mit Werkstatt oder Vorsicht", "Möglich, aber mit Aufwand, wenig Nutzen oder Schreibzugriff aufs Auto."],
    ["rot", "Finger weg", "Oft gefragt, aber illegal, gefährlich oder technisch nicht machbar."],
  ];
  box.innerHTML = groups.map(([k, h, p]) => `<div class="mod-group">${h}</div><p>${p}</p><div class="mods">` +
    MODS.filter((m) => m.g === k).map((m) => `<article class="mod" data-risk="${m.r}"><h3>${esc(m.t)}</h3><p>${esc(m.d)}</p><div class="how">${esc(m.h)}</div>
      <div class="meta">${RISK[m.r][0] ? `<span class="${RISK[m.r][1]}">${RISK[m.r][0]}</span>` : ""}${m.tags.map((t) => `<span class="badge">${esc(t)}</span>`).join("")}</div></article>`).join("") + "</div>").join("");
  box.dataset.done = 1;
}

// ------------------------------------------------------------ Batterie
function renderBattery() {
  const m = M();
  $("#bat-ncells-title").textContent = `Alle ${(S.cells || []).length || 98} Zellspannungen`;
  $("#bat-kpis").innerHTML = [
    kpi("Zelle min", m.cell_v_min != null ? `${m.cell_v_min.toFixed(2)} <small>V</small>` : "–", m.cell_v_min_no ? `Zelle #${m.cell_v_min_no}` : ""),
    kpi("Zelle max", m.cell_v_max != null ? `${m.cell_v_max.toFixed(2)} <small>V</small>` : "–", m.cell_v_max_no ? `Zelle #${m.cell_v_max_no}` : ""),
    kpi("Mittelwert", m.cell_v_avg != null ? `${m.cell_v_avg.toFixed(3)} <small>V</small>` : "–"),
    kpi("Spreizung", v(m.cell_spread_mv, 0, "mV"), m.cell_spread_mv == null ? "" : m.cell_spread_mv <= 30 ? "sehr gut balanciert" : m.cell_spread_mv <= 60 ? "normal" : "auffällig", true),
    kpi("Standardabw.", v(m.cell_v_sd_mv, 1, "mV")),
    kpi("Max. Ladeleistung", v(m.max_charge_kw, 1, "kW"), "Freigabe BMS"),
    kpi("Max. Entladeleistung", v(m.max_discharge_kw, 1, "kW"), "Freigabe BMS"),
  ].join("");
  cellBars($("#bat-cells"), S.cells || [], { mode: cellMode, height: 300, outliers: m.cell_outliers });
  $("#bat-cellstats").innerHTML = m.cell_outliers?.length ? `Auffällige Zellen (gelb markiert, ≥ 25 mV bzw. 3σ vom Mittel): <b>${m.cell_outliers.join(", ")}</b>` : (S.cells?.some((c) => c) ? "Keine auffälligen Zellen in dieser Momentaufnahme." : "");
  renderSoh();
  $("#bat-temps").innerHTML = [
    ["Modul 1", m.temp_m1], ["Modul 2", m.temp_m2], ["Modul 3", m.temp_m3], ["Modul 4", m.temp_m4],
    ["Kühlmittel-Einlass", m.inlet_temp], ["Batterieheizung", m.heater_temp],
  ].map(([l, t]) => kpi(l, v(t, 0, "°C"))).join("");
}
function renderSoh() {
  const m = M(), s = S.soh || {}, live = S.soh_live || {};
  const rows = [
    ["SOH laut BMS", m.soh_bms, "var(--series-1)"],
    ["Schätzung (Ah)", s.soh_est, "var(--series-2)"],
    ["Schätzung (kWh)", s.soh_est_kwh, "var(--series-3)"],
  ];
  $("#soh-compare").innerHTML = rows.map(([l, x, c]) => `<div class="compare"><div class="small">${l}</div><div class="bar"><div style="width:${Math.max(0, Math.min(100, ((x ?? 0) - 70) / 30 * 100))}%;background:${c}"></div></div><div class="small num"><b>${x != null ? fmtNum(x, 1) + " %" : "–"}</b></div></div>`).join("")
    + `<div class="small muted">Balken-Skala 70–100 %. ${s.cap_ah_est ? `Geschätzte echte Kapazität: <b>${fmtNum(s.cap_ah_est, 1)} Ah</b> bzw. <b>${fmtNum(s.cap_kwh_est, 1)} kWh</b> (Nenn: 180 Ah / 64 kWh), Unsicherheit ± ${fmtNum(s.uncertainty, 1)} %.` : "Noch keine Schätzung: Fahre oder lade mindestens 10 % SOC am Stück."}</div>`;
  const pct = Math.min(100, Math.abs(live.delta_soc || 0) / (live.min_delta || 10) * 100);
  $("#soh-live").innerHTML = live.soc_start != null ? `
    <div class="small">SOC ${fmtNum(live.soc_start, 1)} % → ${fmtNum(live.soc_end, 1)} % (Δ ${fmtNum(live.delta_soc, 1)} %), netto ${fmtNum(live.ah, 1)} Ah / ${fmtNum(live.kwh, 2)} kWh</div>
    <div class="bar" style="margin:6px 0"><div style="width:${pct}%"></div></div>
    <div class="small muted">${Math.abs(live.delta_soc || 0) >= (live.min_delta || 10) ? `Hochgerechnet: <b>${fmtNum(live.cap_ah, 1)} Ah → ${fmtNum(live.soh_ah, 1)} %</b> (± ${fmtNum(live.uncertainty, 1)} %). Wird am Ende der Fahrt/des Ladevorgangs gespeichert.` : `Noch ${fmtNum((live.min_delta || 10) - Math.abs(live.delta_soc || 0), 1)} % SOC-Hub bis zur ersten Schätzung.`}</div>` : `<div class="muted small">Warte auf BMS-Daten …</div>`;
  table($("#soh-table"), [
    { label: "Zeit", f: (r) => dt(r.ts) }, { label: "Methode", k: "method" },
    { label: "SOC", f: (r) => `${fmtNum(r.soc_start, 1)}→${fmtNum(r.soc_end, 1)}` },
    { label: "Ah", num: 1, f: (r) => fmtNum(r.cap_ah, 1) }, { label: "SOH Ah", num: 1, f: (r) => fmtNum(r.soh_ah, 1) + " %" },
    { label: "SOH kWh", num: 1, f: (r) => fmtNum(r.soh_kwh, 1) + " %" }, { label: "BMS", num: 1, f: (r) => fmtNum(r.soh_bms, 1) + " %" },
  ], s.estimates || []);
}
async function slowBattery() {
  const cols = ["temp_m1", "temp_m2", "temp_m3", "temp_m4", "inlet_temp", "heater_temp"];
  const h = await api(`history?range=${heatRange}&points=120&cols=${cols.join(",")}`);
  heatmap($("#bat-heat"), ["Modul 1", "Modul 2", "Modul 3", "Modul 4", "Kühlmittel-Einlass", "Heizung"], h.map((r) => r.ts), cols.map((c) => h.map((r) => r[c])), { unit: "°C" });
  const d = await api("cells/drift");
  $("#drift-info").textContent = d.snapshots ? `${d.snapshots} Momentaufnahmen, davon ${d.snapshots_low_soc} bei SOC < 35 %` : "";
  divBars($("#drift-chart"), (d.cells || []).map((c) => c.mean_dev_mv), { unit: "mV", minRange: 10, height: 190, emptyText: "Noch keine Momentaufnahmen (alle 20 s bei Verbindung)",
    tip: (i) => { const c = d.cells[i]; return `<b>Zelle ${c.cell}</b><div>Ø ${fmtNum(c.mean_dev_mv, 1)} mV zum Mittel</div>${c.low_soc_dev_mv != null ? `<div class="muted">bei SOC &lt; 35 %: ${fmtNum(c.low_soc_dev_mv, 1)} mV</div>` : ""}`; } });
  const weak = (d.cells || []).filter((c) => c.flag);
  const worst = [...(d.cells || [])].sort((a, b) => a.mean_dev_mv - b.mean_dev_mv).slice(0, 5);
  $("#drift-list").innerHTML = d.cells?.length ? (weak.length ? `<span class="badge warn">! Auffällig</span> Zelle(n) ${weak.map((c) => c.cell).join(", ")} liegen dauerhaft unter dem Mittel. ` : `<span class="badge good">✓ Unauffällig</span> `) +
    `Schwächste 5: ${worst.map((c) => `#${c.cell} (${fmtNum(c.mean_dev_mv, 1)} mV)`).join(", ")}` : "";
  const sp = await api("cells/history?n=400");
  lineChart($("#spread-chart"), { series: [{ name: "Spreizung", points: sp.map((r) => ({ x: r.ts, y: r.spread_mv })) }, { name: "Standardabweichung", points: sp.map((r) => ({ x: r.ts, y: r.sd_mv })) }], unit: "mV", zero: true, height: 200, gap: 3600 });
}

// ------------------------------------------------------------ Laden
function renderChargingLive() {
  const c = S.charge, m = M();
  $("#chg-live").innerHTML = c ? `<div class="kpis">${[
    kpi("Typ", c.type), kpi("Leistung", v(-(m.power_kw || 0), 1, "kW"), "", true),
    kpi("SOC", `${fmtNum(c.soc_start, 1)} → ${fmtNum(m.soc_bms, 1)} <small>%</small>`),
    kpi("Geladen", v(c.kwh_in, 2, "kWh"), `${fmtNum(c.ah_in, 1)} Ah`), kpi("Max.", v(c.max_power, 1, "kW")),
    kpi("Dauer", dur(S.ts - c.start_ts)), kpi("Akku-Temp.", v(m.temp_max, 0, "°C")), kpi("BMS-Freigabe", v(m.max_charge_kw, 1, "kW")),
  ].join("")}</div>` : `<div class="muted">Kein Ladevorgang aktiv. Ladevorgänge werden automatisch erkannt (Strom in den Akku bei Stillstand) und mit Ladekurve gespeichert.</div>`;
  const t = S.cap_test;
  $("#captest").innerHTML = t ? `
    <div class="small">Gestartet ${dt(t.started)} bei SOC ${fmtNum(t.start.soc_bms, 1)} %</div>
    ${t.live ? `<div class="kpis" style="margin-top:8px">${[kpi("SOC-Hub", v(t.live.delta_soc, 1, "%")), kpi("Entnommen", v(t.live.kwh, 2, "kWh"), `${fmtNum(t.live.ah, 1)} Ah`),
      kpi("Hochgerechnet", t.live.cap_kwh ? v(t.live.cap_kwh, 1, "kWh") : "–", t.live.cap_ah ? `${fmtNum(t.live.cap_ah, 1)} Ah` : ""), kpi("SOH (Ah)", t.live.soh_ah ? v(t.live.soh_ah, 1, "%") : "–", t.live.uncertainty ? `± ${fmtNum(t.live.uncertainty, 1)} %` : "", true)].join("")}</div>` : ""}
    <div class="row"><button class="primary" id="ct-stop">Test beenden und speichern</button><button id="ct-cancel">Verwerfen</button></div>`
    : `<button class="primary" id="ct-start" ${S.status?.connected ? "" : "disabled"}>Kapazitätstest starten</button>`;
  $("#ct-start")?.addEventListener("click", () => api("captest/start", {}).then(tick).catch((e) => alert(e.message)));
  $("#ct-stop")?.addEventListener("click", () => api("captest/stop", {}).then((w) => { alert(w.cap_kwh ? `Ergebnis: ${fmtNum(w.cap_kwh, 1)} kWh / ${fmtNum(w.cap_ah, 1)} Ah → SOH ${fmtNum(w.soh_ah, 1)} %` : "Zu wenig SOC-Hub für ein Ergebnis."); tick(); }));
  $("#ct-cancel")?.addEventListener("click", () => confirm("Test verwerfen?") && api("captest/cancel", {}).then(tick));
}
async function slowCharging() {
  const rows = await api("charges");
  if (!selectedCharge && rows.length) selectedCharge = rows[0].id;
  table($("#chg-table"), [
    { label: "Start", f: (r) => dt(r.start_ts) }, { label: "Typ", k: "type" },
    { label: "SOC", f: (r) => `${fmtNum(r.soc_start, 0)}→${r.soc_end != null ? fmtNum(r.soc_end, 0) : "…"} %` },
    { label: "kWh", num: 1, f: (r) => fmtNum(r.kwh_in, 1) }, { label: "Ø kW", num: 1, f: (r) => fmtNum(r.avg_power, 1) },
    { label: "Max kW", num: 1, f: (r) => fmtNum(r.max_power, 1) }, { label: "Dauer", f: (r) => r.end_ts ? dur(r.end_ts - r.start_ts) : "läuft" },
    { label: "Kosten", num: 1, f: (r) => r.cost != null ? fmtNum(r.cost, 2) + " €" : "–" },
  ], rows, { click: (r) => { selectedCharge = r.id; slowCharging(); }, selected: (r) => r.id === selectedCharge, empty: "Noch keine Ladevorgänge aufgezeichnet" });
  if (selectedCharge) {
    const pts = await api(`charges/${selectedCharge}/points`);
    const c = rows.find((r) => r.id === selectedCharge);
    $("#chg-curve-title").textContent = c ? `${c.type} · ${dt(c.start_ts)}` : "";
    lineChart($("#chg-curve"), { series: [{ name: "Ladeleistung", points: pts.map((p) => ({ x: p.soc, y: p.power_kw })) }], xType: "num", xUnit: "%", unit: "kW", zero: true, height: 220, emptyText: "Keine Messpunkte" });
    lineChart($("#chg-curve-temp"), { series: [{ name: "Akku-Temp. max", color: "var(--series-2)", points: pts.map((p) => ({ x: p.soc, y: p.temp_max })) }], xType: "num", xUnit: "%", unit: "°C", height: 160, digits: 0 });
  }
}

// ------------------------------------------------------------ Fahrten
function renderTripsLive() {
  const t = S.trip, r = S.range || {}, m = M();
  $("#trip-live").innerHTML = t ? `<div class="kpis">${[
    kpi("Strecke", v(t.km, 1, "km"), "", true), kpi("Verbrauch", v(t.kwh_per_100km, 1, "kWh/100km")),
    kpi("Energie", v(t.kwh_used, 2, "kWh")), kpi("Rekuperiert", v(t.kwh_regen, 2, "kWh")),
    kpi("Ø Tempo", v(t.avg_speed, 0, "km/h")), kpi("Dauer", dur(S.ts - t.start_ts)),
  ].join("")}</div>` : `<div class="muted">Keine Fahrt aktiv. Fahrten starten automatisch, sobald sich das Auto bewegt, und enden nach 5 min Stillstand.</div>`;
  $("#range").innerHTML = r.energy_left_kwh != null ? `
    <div class="kpis">${kpi("Reichweite", v(r.range_km, 0, "km"), `bei ${fmtNum(r.cons_used, 1)} kWh/100 km (${r.cons_trip ? "aktuelle Fahrt" : r.cons_hist ? "Ø letzte Fahrten" : "Standardwert"})`, true)}
    ${kpi("bis 10 % Rest", v(r.range_to_10_km, 0, "km"))}${kpi("Energie im Akku", v(r.energy_left_kwh, 1, "kWh"), sohEst() ? "mit geschätzter echter Kapazität" : "mit Nennkapazität × SOH (BMS)")}</div>
    <h3>Szenarien</h3>${Object.entries(r.scenarios || {}).map(([k, x]) => `<div class="compare"><div class="small">${k}</div><div class="bar"><div style="width:${Math.min(100, x / 500 * 100)}%"></div></div><div class="small num">${x} km</div></div>`).join("")}` : `<div class="muted">Warte auf Daten …</div>`;
}
async function slowTrips() {
  const [st, trips] = await Promise.all([api("stats"), api("trips")]);
  $("#regen").innerHTML = `<div class="kpis">${[
    kpi("Anteil zurückgewonnen", st.regen_share != null ? v(st.regen_share, 1, "%") : "–", "der Antriebsenergie", true),
    kpi("Rekuperiert gesamt", v(st.breakdown["Rekuperation (zurückgewonnen)"], 1, "kWh"), "aufgezeichnete Fahrten"),
    kpi("Max. Rekuleistung", v(Math.max(0, ...trips.map((t) => t.max_regen || 0)), 0, "kW")),
    kpi("Laufende Fahrt", S.trip ? v(S.trip.kwh_regen, 2, "kWh") : "–"),
  ].join("")}</div>`;
  const b = st.breakdown;
  hBars($("#cons-break"), [
    { label: "Antrieb (in Bewegung)", value: b["Antrieb"], color: "var(--series-1)" },
    { label: "Im Stand", value: b["Nebenverbraucher im Stand"], color: "var(--series-2)" },
    { label: "Rekuperation", value: b["Rekuperation (zurückgewonnen)"], color: "var(--series-3)", text: "− " + fmtNum(b["Rekuperation (zurückgewonnen)"], 1) + " kWh" },
  ], { unit: "kWh" });
  hBars($("#cons-speed"), Object.entries(st.speed_bands).map(([k, x]) => ({ label: `${k} km/h <span class="muted">(${fmtNum(x.km, 0)} km)</span>`, value: x.kwh_per_100km || 0, text: x.kwh_per_100km != null ? fmtNum(x.kwh_per_100km, 1) + " kWh" : "–" })));
  scatter($("#cons-temp"), st.temp_points.map((p) => ({ x: p.t, y: p.c, r: Math.max(4, Math.min(10, Math.sqrt(p.km) * 1.5)), tip: `${fmtNum(p.t, 1)} °C → <b>${fmtNum(p.c, 1)} kWh/100 km</b><br><span class="muted">${fmtNum(p.km, 1)} km</span>` })), { unit: "kWh/100km", xUnit: "°C", height: 200, emptyText: "Noch keine Fahrten" });
  $("#cons-sum").innerHTML = `<div class="kpis">${[
    kpi("Fahrten", st.trips), kpi("Strecke", v(st.km, 0, "km")), kpi("Ø Verbrauch", v(st.kwh_per_100km, 1, "kWh/100km"), "", true),
    kpi("Ladevorgänge", st.charges), kpi("Geladen", v(st.charged_kwh, 0, "kWh")), kpi("Ladekosten", v(st.charge_cost, 2, "€"), "inkl. ca. 8 % Ladeverlust"),
  ].join("")}</div>`;
  table($("#trip-table"), [
    { label: "Start", f: (r) => dt(r.start_ts) }, { label: "Dauer", f: (r) => dur(r.end_ts - r.start_ts) },
    { label: "km", num: 1, f: (r) => fmtNum(r.km, 1) }, { label: "kWh", num: 1, f: (r) => fmtNum(r.kwh_used, 2) },
    { label: "kWh/100", num: 1, f: (r) => fmtNum(r.kwh_per_100km, 1) }, { label: "Reku kWh", num: 1, f: (r) => fmtNum(r.kwh_regen, 2) },
    { label: "Ø km/h", num: 1, f: (r) => fmtNum(r.avg_speed, 0) }, { label: "SOC", f: (r) => `${fmtNum(r.soc_start, 0)}→${fmtNum(r.soc_end, 0)} %` },
    { label: "Außen", num: 1, f: (r) => r.outside_temp != null ? fmtNum(r.outside_temp, 0) + " °C" : "–" },
    { label: "km-Stand", num: 1, f: (r) => r.odo_end != null ? fmtNum(r.odo_end, 0) : "–" },
    { label: "Kosten", num: 1, f: (r) => fmtNum(r.cost, 2) + " €" },
    { label: "Notiz / Zweck", f: (r) => `<input class="note-input" data-id="${r.id}" value="${esc(r.note || "")}" placeholder="z. B. Arbeit">` },
  ], trips, { empty: "Noch keine Fahrten aufgezeichnet" });
  $$("#trip-table .note-input").forEach((i) => i.addEventListener("change", () => api(`trips/${i.dataset.id}/note`, { note: i.value })));
}

// ------------------------------------------------------------ Fahrzeug
function renderVehicle() {
  const m = M();
  const tire = (k, n) => {
    const p = m[`tpms_${k}_p`], t = m[`tpms_${k}_t`];
    const low = p != null && p < 2.2;
    return `<div class="tire ${low ? "low" : ""}"><div class="small muted">${n}</div><div class="p">${p != null ? fmtNum(p, 2) : "–"} <small>bar</small></div><div class="small muted">${t != null ? fmtNum(t, 0) + " °C" : ""}</div>${low ? `<div class="small" style="color:var(--warning)">! niedrig</div>` : ""}</div>`;
  };
  $("#tpms").innerHTML = `<div class="tpms">${tire("fl", "Vorne links")}<div class="car"></div>${tire("fr", "Vorne rechts")}${tire("rl", "Hinten links")}${tire("rr", "Hinten rechts")}</div>
    <p class="small muted">Empfohlen laut Türaufkleber (Kona EV, 17"): ca. 2,5 bar. Warnschwelle einstellbar unter Diagnose → Einstellungen.</p>`;
  const aux = m.aux_v;
  $("#aux-kpis").innerHTML = [kpi("Spannung", v(aux, 2, "V"), "", true), kpi("Ladezustand", v(m.aux_soc, 0, "%")), kpi("Strom", v(m.aux_a, 1, "A")), kpi("Laut BMS", v(m.aux_v_bms, 1, "V"), "zur Kontrolle")].join("");
  let ev = "";
  if (aux != null) ev = aux >= 13.2 ? "Der DC/DC-Wandler lädt gerade (Fahrzeug an oder Hochvolt-Nachladung)." : aux >= 12.5 ? "Ruhespannung gut (≥ 12,5 V)." : aux >= 12.2 ? "Ruhespannung mäßig: Batterie teilweise entladen." : "Ruhespannung niedrig: 12V-Batterie laden lassen oder prüfen. Ein schwacher 12V-Akku ist beim Kona eine häufige Ursache für Startprobleme.";
  $("#aux-eval").textContent = ev;
  table($("#veh-table"), [{ label: "Wert", k: "a" }, { label: "", k: "b" }], [
    { a: "Fahrgestellnummer", b: S.vin || "–" }, { a: "Kilometerstand", b: m.odo != null ? fmtNum(m.odo, 0) + " km" : "–" },
    { a: "Zustand", b: STATE[m.state] || "–" }, { a: "Fahrstufe", b: m.gear || "–" }, { a: "Geschwindigkeit", b: m.speed != null ? m.speed + " km/h" : "–" },
    { a: "Motor-Temperatur", b: m.motor_temp != null ? m.motor_temp + " °C" : "–" }, { a: "Inverter-Temperatur", b: m.inverter_temp != null ? m.inverter_temp + " °C" : "–" },
    { a: "Innenraum / Außen", b: m.cabin_temp != null ? `${fmtNum(m.cabin_temp, 1)} / ${fmtNum(m.outside_temp, 1)} °C` : "–" },
    { a: "Bordlader-Temperatur", b: m.obc_temp != null ? fmtNum(m.obc_temp, 0) + " °C" : "–" }, { a: "Batterie-Lüfter", b: m.fan_status != null ? "Stufe " + m.fan_status : "–" },
  ]);
  table($("#life-table"), [{ label: "Zähler", k: "a" }, { label: "", k: "b" }], [
    { a: "Geladen (kumuliert)", b: m.cum_chg_kwh != null ? `${fmtNum(m.cum_chg_kwh, 1)} kWh · ${fmtNum(m.cum_chg_ah, 0)} Ah` : "–" },
    { a: "Entladen (kumuliert)", b: m.cum_dis_kwh != null ? `${fmtNum(m.cum_dis_kwh, 1)} kWh · ${fmtNum(m.cum_dis_ah, 0)} Ah` : "–" },
    { a: "Äquivalente Vollzyklen", b: m.cum_dis_kwh != null ? fmtNum(m.cum_dis_kwh / 64, 0) : "–" },
    { a: "Betriebszeit BMS", b: m.op_time_s != null ? fmtNum(m.op_time_s / 3600, 0) + " h" : "–" },
    { a: "Ø Verbrauch seit Neu (Näherung)", b: m.cum_dis_kwh != null && m.odo ? fmtNum(m.cum_dis_kwh / m.odo * 100, 1) + " kWh/100 km (inkl. später rekuperierter Energie)" : "–" },
    { a: "Rekuperation (aufgezeichnet)", b: S.lifetime_regen_kwh != null ? fmtNum(S.lifetime_regen_kwh, 1) + " kWh" : "–" },
  ]);
}
async function slowVehicle() {
  const h = await api(`history?range=86400&points=300&cols=aux_v`);
  lineChart($("#aux-chart"), { series: [{ name: "12V", points: h.map((r) => ({ x: r.ts, y: r.aux_v })) }], unit: "V", height: 180, digits: 2, gap: 1800 });
}

// ------------------------------------------------------------ Historie
const HIST = [
  ["SOC", "%", [["soc_bms", "SOC (BMS)"], ["soc_display", "SOC (Anzeige)"]]],
  ["Leistung", "kW", [["power_kw", "Leistung"]]],
  ["Batteriespannung", "V", [["pack_v", "Spannung"]]],
  ["Akku-Temperatur", "°C", [["temp_max", "max"], ["temp_min", "min"], ["outside_temp", "außen"]]],
  ["Zellspreizung", "mV", [["cell_spread_mv", "Spreizung"]]],
  ["Zellspannung min/max", "V", [["cell_v_max", "max"], ["cell_v_min", "min"]]],
  ["Geschwindigkeit", "km/h", [["speed", "Geschwindigkeit"]]],
  ["12V-Batterie", "V", [["aux_v", "12V"]]],
];
async function slowHistory() {
  const cols = HIST.flatMap((h) => h[2].map((c) => c[0]));
  const h = await api(`history?range=${histRange}&points=500&cols=${cols.join(",")}`);
  const box = $("#hist-charts");
  if (box.children.length !== HIST.length) box.innerHTML = HIST.map((x, i) => `<div class="card"><h2>${x[0]}</h2><div class="chart" id="hc-${i}"></div></div>`).join("");
  HIST.forEach(([, unit, ser], i) => lineChart($("#hc-" + i), { series: ser.map(([k, n]) => ({ name: n, points: h.map((r) => ({ x: r.ts, y: r[k] })) })), unit, height: 190, gap: Math.max(600, histRange / 50), digits: unit === "V" ? 2 : 1 }));
  const ex = [["samples", "Messwerte"], ["cell_snapshots", "Zellspannungen (eine Spalte je Zelle)"], ["trips", "Fahrtenbuch"], ["charges", "Ladevorgänge"], ["charge_points", "Ladekurven-Punkte"], ["soh_estimates", "SOH-Schätzungen"], ["alarms", "Alarme"], ["dtcs", "Fehlercodes"], ["ecu_info", "Steuergeräte-Infos"], ["raw_responses", "Rohantworten"]];
  $("#exports").innerHTML = ex.map(([k, n]) => `<a href="/api/export/${k}.csv${["samples", "cell_snapshots"].includes(k) && histRange ? "?range=" + histRange : ""}"><button>${n}</button></a>`).join("");
  $("#dbpath").textContent = S.status?.db || "data/kona.db";
}

// ------------------------------------------------------------ Diagnose
$("#btn-dtc").addEventListener("click", async () => {
  $("#btn-dtc").disabled = true;
  try { const r = await api("dtc/read", {}); alert(r.length ? `${r.length} Fehlercode(s) gefunden.` : "Keine Fehlercodes gespeichert."); } catch (e) { alert(e.message); }
  $("#btn-dtc").disabled = false; slowDiag();
});
$("#btn-scan").addEventListener("click", async () => {
  $("#btn-scan").disabled = true; $("#btn-scan").textContent = "Scanne … (bis zu 2 min)";
  try { await api("scan", {}); } catch (e) { alert(e.message); }
  $("#btn-scan").disabled = false; $("#btn-scan").textContent = "Alle Steuergeräte abfragen"; slowDiag();
});
async function slowDiag() {
  const [dtcs, alarms, ecu, raw, logl, settings] = await Promise.all([api("dtc"), api("alarms"), api("ecuinfo"), api("raw?limit=40"), api("log"), api("settings")]);
  table($("#dtc-table"), [{ label: "Zeit", f: (r) => dt(r.ts) }, { label: "Steuergerät", k: "ecu" }, { label: "Code", f: (r) => `<b>${esc(r.code)}</b>` }, { label: "Art", k: "mode" }, { label: "Bedeutung", k: "description" }], dtcs, { empty: "Noch nicht ausgelesen" });
  table($("#alarm-table"), [{ label: "Beginn", f: (r) => dt(r.ts) }, { label: "Ende", f: (r) => r.cleared_ts ? dt(r.cleared_ts) : "aktiv" }, { label: "Stufe", k: "level" }, { label: "Meldung", k: "message" }], alarms, { empty: "Bisher keine Alarme" });
  table($("#ecu-table"), [{ label: "Steuergerät", k: "ecu" }, { label: "Wert", k: "name" }, { label: "Inhalt", f: (r) => `<span class="mono">${esc(r.text)}</span>` }], ecu, { empty: "Noch kein Scan" });
  table($("#raw-table"), [{ label: "Zeit", f: (r) => dt(r.ts) }, { label: "SG", k: "ecu" }, { label: "Anfrage", k: "request" }, { label: "Antwort", f: (r) => `<span class="mono">${esc(r.response_hex)}</span>` }], raw);
  $("#log").innerHTML = logl.slice().reverse().map((l) => `<div>${new Date(l.ts * 1000).toLocaleTimeString("de-DE")} ${esc(l.level)} ${esc(l.msg)}</div>`).join("");
  if (!meta) meta = await api("meta");
  table($("#pid-table"), [{ label: "Wert", f: (r) => esc(r.label) }, { label: "Einheit", k: "unit" }, { label: "SG", k: "ecu" }, { label: "Anfrage", k: "request" }, { label: "Status", f: (r) => r.verified ? `<span class="badge good">belegt</span>` : `<span class="badge warn">prüfen</span>` }],
    Object.values(meta.fields));
  if (!$("#settings").dataset.done) {
    const L = { price_home: "Strompreis zu Hause / AC (€/kWh)", price_dc: "Strompreis Schnelllader / DC (€/kWh)", nominal_kwh: "Nennkapazität (kWh)", nominal_ah: "Nennkapazität (Ah)", soh_min_delta_soc: "Min. SOC-Hub für SOH-Schätzung (%)", alarm_cell_spread_warn_mv: "Alarm Zellspreizung Warnung (mV)", alarm_cell_spread_crit_mv: "Alarm Zellspreizung kritisch (mV)", alarm_batt_temp_warn: "Alarm Akku-Temperatur (°C)", alarm_aux_v_warn: "Alarm 12V-Spannung unter (V)", alarm_tpms_min_bar: "Alarm Reifendruck unter (bar)", trip_end_idle_s: "Fahrtende nach Stillstand (s)" };
    $("#settings").innerHTML = `<div class="settings-grid">${Object.entries(L).map(([k, l]) => `<label class="small" for="set-${k}">${l}</label><input id="set-${k}" data-k="${k}" type="number" step="any" value="${settings[k]}">`).join("")}</div>
      <div class="row" style="margin-top:10px"><button class="primary" id="btn-save-settings">Speichern</button><span class="small muted">Gilt für die gerade verbundene Datenbank.</span></div>`;
    $("#settings").dataset.done = 1;
    $("#btn-save-settings").addEventListener("click", async () => {
      const b = {}; $$("#settings input").forEach((i) => b[i.dataset.k] = i.value);
      try { await api("settings", b); alert("Gespeichert."); } catch (e) { alert(e.message); }
    });
  }
}


// ------------------------------------------------------------ Aufzeichnungen
let recSel = null, recSnaps = [], recIdx = 0, recRows = [];
seg("#rec-db", async (d) => {
  try { await api("view", { mode: d.m }); recSel = null; $("#rec-detail").innerHTML = ""; slow(); }
  catch (e) { alert(e.message); slow(); }
});
async function slowRecords() {
  const r = await api("sessions");
  recRows = r.sessions;
  $$("#rec-db button").forEach((b) => { b.classList.toggle("active", b.dataset.m === r.view); b.disabled = r.connected; });
  $("#rec-dbnote").textContent = r.connected ? "Während der Verbindung siehst du die aktive Datenbank." : "";
  table($("#rec-table"), [
    { label: "Beginn", f: (x) => dt(x.t0) }, { label: "Dauer", f: (x) => dur(x.t1 - x.t0) },
    { label: "Name", f: (x) => x.note ? `<b>${esc(x.note)}</b>` : `<span class="muted">${x.mode === "sim" ? "Simulation" : "Aufzeichnung"} ${x.id}</span>` },
    { label: "SOC", f: (x) => `${fmtNum(x.soc_start, 0)} → ${fmtNum(x.soc_end, 0)} %` },
    { label: "km", num: 1, f: (x) => fmtNum(x.km, 1) }, { label: "Fahrten", num: 1, f: (x) => x.trips },
    { label: "Geladen", num: 1, f: (x) => x.kwh_charged ? fmtNum(x.kwh_charged, 1) + " kWh" : "–" },
    { label: "Zellbilder", num: 1, f: (x) => x.snapshots },
  ], recRows, { click: (x) => openRecord(x.id), selected: (x) => x.id === recSel, empty: "Noch keine Aufzeichnungen. Verbinde dich mit dem Auto oder starte die Simulation." });
  if (recSel == null && recRows.length) openRecord(recRows[0].id);
}
async function openRecord(id) {
  const first = recSel !== id;
  recSel = id;
  $$("#rec-table tbody tr").forEach((tr) => tr.classList.toggle("selected", recRows[+tr.dataset.i]?.id === id));
  const x = recRows.find((r) => r.id === id);
  if (!x) return;
  const det = await api(`sessions/${id}`);
  recSnaps = det.snapshots;
  if (first) recIdx = Math.max(0, recSnaps.length - 1);
  const box = $("#rec-detail");
  if (first || !box.dataset.id || +box.dataset.id !== id) {
    box.dataset.id = id;
    box.innerHTML = `
      <div class="rec-head"><h2>${dt(x.t0)} bis ${dt(x.t1)}</h2>
        <input id="rec-name" placeholder="Namen vergeben, z. B. Urlaubsfahrt Ostsee" value="${esc(x.note || "")}" aria-label="Name der Aufzeichnung"></div>
      <div class="kpis">${[
        kpi("Dauer", dur(x.t1 - x.t0)), kpi("SOC", `${fmtNum(x.soc_start, 0)} → ${fmtNum(x.soc_end, 0)} <small>%</small>`, "", true),
        kpi("Strecke", v(x.km, 1, "km"), `${x.trips} Fahrt${x.trips === 1 ? "" : "en"}`), kpi("Verbraucht", v(x.kwh_used, 1, "kWh")),
        kpi("Geladen", v(x.kwh_charged, 1, "kWh"), `${x.charges} Ladevorg${x.charges === 1 ? "ang" : "änge"}`),
        kpi("Messpunkte", fmtNum(x.n, 0), `${x.snapshots} Zellbilder`),
      ].join("")}</div>
      <div class="card"><h2>Zellspannungen zu einem Zeitpunkt <span class="sub">Regler ziehen, um durch die Aufzeichnung zu blättern</span></h2>
        <div class="timetravel"><div class="when" id="rec-when">–</div>
          <input type="range" id="rec-slider" min="0" max="${Math.max(0, recSnaps.length - 1)}" value="${recIdx}" aria-label="Zeitpunkt" ${recSnaps.length ? "" : "disabled"}>
          <div class="small muted" id="rec-snapinfo"></div></div>
        <div class="chart" id="rec-cells"></div></div>
      <div class="grid g2 stack" id="rec-charts"></div>
      <div class="grid g2 stack">
        <div class="card"><h2>Fahrten in dieser Aufzeichnung</h2><div class="scroll"><table id="rec-trips"></table></div></div>
        <div class="card"><h2>Ladevorgänge und Alarme</h2><div class="scroll"><table id="rec-charges"></table></div><h3>Alarme</h3><div class="scroll" style="max-height:200px"><table id="rec-alarms"></table></div></div>
      </div>`;
    $("#rec-name").addEventListener("change", (e) => api(`sessions/${id}/note`, { note: e.target.value }).then(slowRecords));
    $("#rec-slider").addEventListener("input", (e) => { recIdx = +e.target.value; showSnap(); });
    const RC = [["Ladezustand", "%", [["soc_bms", "SOC (BMS)"], ["soc_display", "SOC (Anzeige)"]]], ["Leistung", "kW", [["power_kw", "Leistung"]]],
      ["Akku-Temperatur", "°C", [["temp_max", "max"], ["temp_min", "min"]]], ["Zellspreizung", "mV", [["cell_spread_mv", "Spreizung"]]],
      ["Geschwindigkeit", "km/h", [["speed", "Geschwindigkeit"]]], ["12V-Batterie", "V", [["aux_v", "12V"]]]];
    $("#rec-charts").innerHTML = RC.map((c, i) => `<div class="card"><h2>${c[0]}</h2><div class="chart" id="rc-${i}"></div></div>`).join("");
    const cols = RC.flatMap((c) => c[2].map((k) => k[0]));
    const h = await api(`history?since=${x.t0 - 1}&until=${x.t1 + 1}&points=600&cols=${cols.join(",")}`);
    RC.forEach(([, unit, ser], i) => lineChart($("#rc-" + i), { series: ser.map(([k, n]) => ({ name: n, points: h.map((r) => ({ x: r.ts, y: r[k] })) })), unit, height: 190, gap: 900, digits: unit === "V" ? 2 : 1 }));
    showSnap();
  }
  table($("#rec-trips"), [{ label: "Start", f: (r) => dt(r.start_ts) }, { label: "km", num: 1, f: (r) => fmtNum(r.km, 1) }, { label: "kWh/100", num: 1, f: (r) => fmtNum(r.kwh_per_100km, 1) }, { label: "SOC", f: (r) => `${fmtNum(r.soc_start, 0)} → ${fmtNum(r.soc_end, 0)} %` }, { label: "Notiz", k: "note" }], det.trips, { empty: "Keine Fahrten" });
  table($("#rec-charges"), [{ label: "Start", f: (r) => dt(r.start_ts) }, { label: "Typ", k: "type" }, { label: "kWh", num: 1, f: (r) => fmtNum(r.kwh_in, 1) }, { label: "Max kW", num: 1, f: (r) => fmtNum(r.max_power, 0) }, { label: "SOC", f: (r) => `${fmtNum(r.soc_start, 0)} → ${r.soc_end != null ? fmtNum(r.soc_end, 0) : "…"} %` }], det.charges, { empty: "Keine Ladevorgänge" });
  table($("#rec-alarms"), [{ label: "Zeit", f: (r) => dt(r.ts) }, { label: "Meldung", k: "message" }], det.alarms, { empty: "Keine Alarme" });
}
async function showSnap() {
  if (!recSnaps.length) { $("#rec-when").textContent = "Keine Zellbilder"; Charts.cellBars($("#rec-cells"), [], {}); return; }
  const ts = recSnaps[recIdx];
  $("#rec-when").textContent = new Date(ts * 1000).toLocaleString("de-DE", { weekday: "short", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const s = await api(`cells/at?ts=${ts}`);
  if (!s || recSnaps[recIdx] !== ts) return;
  $("#rec-snapinfo").textContent = `Bild ${recIdx + 1} von ${recSnaps.length}, SOC ${fmtNum(s.soc_bms, 1)} %, Strom ${fmtNum(s.current_a, 0)} A, ${fmtNum(s.temp_avg, 0)} °C`;
  cellBars($("#rec-cells"), s.volts, { height: 260 });
}

// ------------------------------------------------------------ langsame Updates
async function slow() {
  try {
    if (tab === "overview") {
      const h = await api("history?range=1800&points=300&cols=power_kw,soc_bms,soc_display");
      lineChart($("#ov-power"), { series: [{ name: "Leistung", points: h.map((r) => ({ x: r.ts, y: r.power_kw })) }], unit: "kW", height: 190, gap: 300 });
      lineChart($("#ov-soc"), { series: [{ name: "SOC (BMS)", points: h.map((r) => ({ x: r.ts, y: r.soc_bms })) }, { name: "SOC (Anzeige)", points: h.map((r) => ({ x: r.ts, y: r.soc_display })) }], unit: "%", height: 190, gap: 300 });
    }
    if (tab === "battery") await slowBattery();
    if (tab === "charging") await slowCharging();
    if (tab === "trips") await slowTrips();
    if (tab === "vehicle") await slowVehicle();
    if (tab === "history") await slowHistory();
    if (tab === "records") await slowRecords();
    if (tab === "diag") await slowDiag();
  } catch (e) { console.error(e); }
}
tick().then(slow);
