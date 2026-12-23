"use strict";
// Motion: ONE switch. false turns every transition below off for everyone.
// Per browser: add ?fx=0 or ?fx=1 to the address once (remembered on the device).
const MOTION = true;
const FX = (() => {
  const q = new URLSearchParams(location.search).get("fx");
  if (q === "0" || q === "1") localStorage.setItem("fx", q);
  const own = localStorage.getItem("fx");
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return false;
  return own === null ? MOTION : own === "1";
})();
document.body.classList.toggle("fx", FX);
let lastPoint = null; // where the last tap was, so dialogs can grow from it
addEventListener(
  "pointerdown",
  (e) => {
    lastPoint = { x: e.clientX, y: e.clientY };
  },
  true,
);
if (FX) {
  const show = HTMLDialogElement.prototype.showModal;
  HTMLDialogElement.prototype.showModal = function () {
    show.call(this);
    const r = this.getBoundingClientRect();
    const ox = lastPoint ? Math.min(Math.max(lastPoint.x - r.left, 0), r.width) : r.width / 2;
    const oy = lastPoint ? Math.min(Math.max(lastPoint.y - r.top, 0), r.height) : r.height / 2;
    this.style.transformOrigin = `${ox}px ${oy}px`;
    this.classList.remove("dlg-in");
    void this.offsetWidth;
    this.classList.add("dlg-in");
  };
}
const glideLast = {};
// A highlight that slides to the chosen button instead of jumping.
function glide(container, key) {
  if (!FX) return;
  let pill = container.querySelector(":scope > .gpill");
  if (!pill) {
    pill = document.createElement("span");
    pill.className = "gpill";
    container.prepend(pill);
  }
  const act = container.querySelector('[aria-pressed="true"]');
  if (!act || !act.offsetWidth) {
    pill.style.opacity = "0";
    return;
  }
  pill.style.opacity = "1";
  const r = { x: act.offsetLeft, y: act.offsetTop, w: act.offsetWidth, h: act.offsetHeight };
  const put = (p, anim) => {
    pill.style.transition = anim ? "" : "none";
    pill.style.transform = `translate(${p.x}px, ${p.y}px)`;
    pill.style.width = `${p.w}px`;
    pill.style.height = `${p.h}px`;
  };
  const prev = glideLast[key];
  if (prev && (prev.x !== r.x || prev.y !== r.y || prev.w !== r.w)) {
    put(prev, false);
    void pill.offsetWidth;
    put(r, true);
  } else put(r, false);
  glideLast[key] = r;
}
// Screen mode for a tablet on a stand or wall: ?skjerm=1 / ?skjerm=0, or the link at the bottom.
let kiosk = (() => {
  const q = new URLSearchParams(location.search).get("skjerm");
  if (q === "0" || q === "1") localStorage.setItem("skjerm", q);
  return localStorage.getItem("skjerm") === "1";
})();
let wakeLock = null;
async function keepAwake() {
  if (!kiosk || !("wakeLock" in navigator) || document.hidden) return;
  try {
    wakeLock = await navigator.wakeLock.request("screen");
  } catch (e) {
    /* the browser said no; the tablet's own auto-lock setting decides */
  }
}
function applyKiosk() {
  document.body.classList.toggle("kiosk", kiosk);
  if (kiosk) keepAwake();
  else if (wakeLock) {
    wakeLock.release();
    wakeLock = null;
  }
  tick();
}
function tick() {
  const c = document.getElementById("clock");
  c.hidden = !kiosk;
  if (kiosk) c.textContent = new Date().toLocaleTimeString("nb-NO", { hour: "2-digit", minute: "2-digit" });
}
setInterval(tick, 20000);
document.addEventListener("visibilitychange", keepAwake);
let animateNext = true; // rows rise in on first paint and when the view changes
const $ = (id) => document.getElementById(id);
const WD = ["Søndag", "Mandag", "Tirsdag", "Onsdag", "Torsdag", "Fredag", "Lørdag"];
const WD3 = ["søn", "man", "tir", "ons", "tor", "fre", "lør"];
const MO = ["jan", "feb", "mar", "apr", "mai", "jun", "jul", "aug", "sep", "okt", "nov", "des"];
const MOL = [
  "januar",
  "februar",
  "mars",
  "april",
  "mai",
  "juni",
  "juli",
  "august",
  "september",
  "oktober",
  "november",
  "desember",
];
const KIND = {
  frist: "Frist",
  ma_svare: "Må svare",
  ta_med: "Ta med",
  husk: "Husk",
  kamp: "Kamp",
  arrangement: "Arrangement",
  til_info: "Til info",
};
const WX = {
  clearsky: "☀️",
  fair: "🌤️",
  partlycloudy: "⛅",
  cloudy: "☁️",
  fog: "🌫️",
  rain: "🌧️",
  lightrain: "🌦️",
  heavyrain: "🌧️",
  rainshowers: "🌦️",
  lightrainshowers: "🌦️",
  heavyrainshowers: "🌧️",
  sleet: "🌨️",
  lightsleet: "🌨️",
  heavysleet: "🌨️",
  sleetshowers: "🌨️",
  snow: "❄️",
  lightsnow: "❄️",
  heavysnow: "❄️",
  snowshowers: "❄️",
  lightsnowshowers: "❄️",
};

let board = null;
let who = localStorage.getItem("who") || "";
let showWx = localStorage.getItem("wx") === "1";
let showHidden = false;
let view = "idag"; // phone tabs: idag | imorgen | uka | fremover
const SRC = {
  skole: "Skolekalender",
  melding: "Fra melding",
  spond: "Spond",
  kidplan: "KidPlan",
  manuell: "Lagt inn på tavla",
};

const day = (s) => {
  const [y, m, d] = s.slice(0, 10).split("-").map(Number);
  return new Date(y, m - 1, d);
};
const iso = (d) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const addDays = (d, n) => {
  const x = new Date(d);
  x.setDate(x.getDate() + n);
  return x;
};
const short = (d) => `${WD3[d.getDay()]} ${d.getDate()}. ${MO[d.getMonth()]}`;
const diff = (a, b) => Math.round((a - b) / 86400000);
function isoWeek(d) {
  const t = new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()));
  t.setUTCDate(t.getUTCDate() + 4 - (t.getUTCDay() || 7));
  return Math.ceil(((t - Date.UTC(t.getUTCFullYear(), 0, 1)) / 86400000 + 1) / 7);
}
function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
}
function rel(n) {
  if (n < 14) return `om ${n} dager`;
  return `om ${Math.round(n / 7)} uker`;
}
const isNew = (it) => Date.now() - Date.parse(it.first_seen) < 36 * 3600 * 1000;
const hhmm = (s) => s.slice(11, 16);

function meta(it, extra) {
  const m = el("div", "meta");
  if (it.child) {
    const c = board.children.find((x) => x.name === it.child);
    const tag = el("span", "tag who", it.child);
    tag.style.background = (c && c.color) || "#555";
    m.append(tag);
  }
  if (it.kind) m.append(el("span", `tag k-${it.kind}`, KIND[it.kind]));
  for (const t of extra) if (t) m.append(el("span", null, t));
  m.append(el("span", "src", it.source));
  return m;
}
function titleNode(it) {
  const t = el("button", "title tbtn");
  t.type = "button";
  if (isNew(it)) {
    const dot = el("span", "dot");
    dot.title = "Ny";
    t.append(dot);
  }
  t.append(it.title);
  t.onclick = () => showDetail(it);
  return t;
}
function longDate(s) {
  const d = day(s);
  return `${WD[d.getDay()].toLowerCase()} ${d.getDate()}. ${MOL[d.getMonth()]}`;
}
function showDetail(it) {
  $("dtitle").textContent = it.title;
  $("dmeta").replaceChildren(...meta(it, []).childNodes);
  const facts = $("dfacts");
  facts.replaceChildren();
  const fact = (k, v) => {
    if (v) facts.append(el("dt", null, k), el("dd", null, v));
  };
  let when = longDate(it.start);
  if (!it.all_day)
    when += ` kl. ${hhmm(it.start)}${it.end && it.end.slice(0, 10) === it.start.slice(0, 10) ? `–${hhmm(it.end)}` : ""}`;
  if (it.end && it.end.slice(0, 10) !== it.start.slice(0, 10))
    when += ` til ${longDate(it.end)}${it.all_day ? "" : ` kl. ${hhmm(it.end)}`}`;
  fact("Når", when);
  fact("Hvor", it.location);
  fact("Hvem", it.child);
  fact("Kilde", SRC[it.source] || it.source);
  if (it.cancelled) fact("Status", "Avlyst");
  if (it.recurring) fact("Gjentas", "Ja");
  $("dnote").textContent = it.note || "";
  $("dnote").hidden = !it.note;
  const link = $("dlink");
  const full = $("dfull");
  full.hidden = true;
  full.replaceChildren();
  const read = $("dread");
  read.hidden = !(it.url && it.url.startsWith("msg:"));
  read.onclick = async () => {
    if (!msgCache) await loadMessages();
    const m = (msgCache || []).find((x) => x.id === it.url.slice(4));
    full.replaceChildren();
    if (m) {
      full.append(el("div", "mtitle", m.title || ""));
      const b = el("div", "mbody");
      linkify(b, m.body || "");
      full.append(b, attachments(m));
    } else full.append(el("p", "blank", "Meldingen ligger ikke lenger i listen."));
    full.hidden = false;
    read.hidden = true;
  };
  link.hidden = !(it.url && it.url.startsWith("https://"));
  if (!link.hidden) {
    link.href = it.url;
    link.textContent = `Åpne i ${SRC[it.source] || "kilden"}`;
  }
  $("ddlg").showModal();
}
function span(it) {
  return it.end && it.end.slice(0, 10) !== it.start.slice(0, 10)
    ? `${short(day(it.start))} – ${short(day(it.end))}`
    : null;
}

function xButton(it) {
  if (board.role === "guest") return el("span");
  const x = el("button", "x", it.hidden ? "↩" : "×");
  x.type = "button";
  if (it.source === "manuell") {
    x.setAttribute("aria-label", `Slett ${it.title}`);
    x.title = "Slett";
    x.onclick = async () => {
      await fetch(`/api/manual/${it.id.split(":")[1]}`, { method: "DELETE" });
      load();
    };
  } else {
    x.setAttribute("aria-label", `${it.hidden ? "Vis igjen" : "Skjul"} ${it.title}`);
    x.title = it.hidden ? "Vis igjen" : "Skjul fra tavla";
    x.onclick = async () => {
      const row = x.closest(".item, .lrow");
      if (FX && !it.hidden && row) {
        // the row folds away before the list is redrawn
        row.style.height = `${row.offsetHeight}px`;
        void row.offsetWidth;
        row.classList.add("leaving");
        await new Promise((r) => setTimeout(r, 230));
      }
      it.hidden = !it.hidden;
      render();
      await fetch("/api/hide", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: it.id, hidden: it.hidden }),
      });
    };
  }
  return x;
}

function itemRow(it) {
  const row = el("div", "item" + (it.cancelled ? " cancelled" : "") + (it.hidden ? " hidden-item" : ""));
  const t = el("div", "t");
  const multi = span(it);
  if (!it.all_day && !multi) {
    t.textContent = hhmm(it.start);
    if (it.end) t.append(el("small", null, hhmm(it.end)));
  } else if (multi) {
    t.className = "t allday";
    t.textContent = "HELE DAGEN";
  }
  const body = el("div");
  body.append(titleNode(it), meta(it, [multi, it.location]));
  row.append(t, body);
  row.append(xButton(it));
  return row;
}

function render() {
  const today = day(board.today);
  $("date").textContent = `${WD[today.getDay()]} ${today.getDate()}. ${MOL[today.getMonth()]}`;
  $("week").textContent = `uke ${isoWeek(today)}`;
  $("demo").hidden = !board.demo;
  const mine = board.items.filter((it) => !who || !it.child || it.child === who);
  const hiddenCount = mine.filter((it) => it.hidden).length;
  const items = mine.filter((it) => showHidden || !it.hidden);
  const fresh = items.filter((it) => isNew(it) && !it.hidden).length;
  $("newbadge").hidden = !fresh;
  $("newbadge").textContent = `${fresh} ny${fresh > 1 ? "e" : ""}`;

  const f = $("filters");
  f.replaceChildren();
  for (const name of ["", ...board.children.map((c) => c.name)]) {
    const b = el("button", "pill", name || "Alle");
    b.type = "button";
    b.setAttribute("aria-pressed", String(who === name));
    b.onclick = () => {
      who = name;
      localStorage.setItem("who", who);
      animateNext = true;
      render();
    };
    f.append(b);
  }
  glide(f, "who");
  $("wx").setAttribute("aria-pressed", String(showWx));
  $("wx").hidden = !board.place;

  const counts = [0, 0];
  $("add").hidden = board.role === "guest";
  $("msgcount").textContent = (board.new_messages || 0) + (board.unread_chats || 0) || "";
  const dg = board.digest;
  $("digest").hidden = !(dg && dg.day === board.today && dg.points && dg.points.length);
  if (!$("digest").hidden) {
    $("dighead").textContent = dg.headline;
    $("digpoints").replaceChildren(...dg.points.map((p) => el("li", null, p)));
    $("digfoot").textContent =
      `Oppsummert av Claude kl. ${dg.at.slice(11, 16)}. Sjekk detaljene under ved tvil.`;
  }
  $("plan").hidden = !(board.kidplan && board.kidplan.wanted);
  $("saybox").hidden = !board.ai;
  const col = $("week-col");
  col.replaceChildren();
  for (let i = 0; i < 7; i++) {
    const d = addDays(today, i),
      key = iso(d);
    const rows = items
      .filter((it) => {
        const s = it.start.slice(0, 10),
          e = (it.end || it.start).slice(0, 10);
        return s === key || (i === 0 && s < key && e >= key);
      })
      .sort((a, b) =>
        (a.all_day ? "0" : a.start.slice(11)).localeCompare(b.all_day ? "0" : b.start.slice(11)),
      );
    const sec = el("div", "day" + (i === 0 ? " today" : "") + (rows.length ? "" : " empty"));
    sec.dataset.i = String(i);
    if (i < 2) counts[i] = rows.length;
    const head = el("div", "day-head");
    head.append(el("h2", null, i === 0 ? "I dag" : i === 1 ? "I morgen" : WD[d.getDay()]));
    head.append(
      el(
        "span",
        "d",
        i < 2
          ? short(d).replace(/^\S+/, WD[d.getDay()].toLowerCase())
          : `${d.getDate()}. ${MO[d.getMonth()]}`,
      ),
    );
    if (!rows.length) head.append(el("span", "none", "ingenting"));
    const w = board.weather[key];
    if (showWx && w)
      head.append(
        el(
          "span",
          "wxd",
          `${WX[w.symbol] || ""} ${w.max}°${w.rain >= 1 ? ` · ${Math.round(w.rain)} mm` : ""}`,
        ),
      );
    if (d.getDay() === 1 && i > 0) head.append(el("span", "wk", `uke ${isoWeek(d)}`));
    sec.append(head);
    const dn = (board.dinners || {})[key];
    if (dn || board.role !== "guest") {
      const line = el(board.role === "guest" ? "div" : "button", "dline" + (dn ? "" : " none"));
      if (line.tagName === "BUTTON") {
        line.type = "button";
        line.onclick = () => openDinner(key);
      }
      line.append(el("span", "dicon", "🍽"), el("span", null, dn ? `Middag: ${dn.text}` : "Legg til middag"));
      sec.append(line);
    }
    rows.forEach((it) => sec.append(itemRow(it)));
    col.append(sec);
  }

  document.body.dataset.view = view;
  for (const b of $("tabs").children) {
    b.setAttribute("aria-pressed", String(b.dataset.view === view));
    const n = b.querySelector("span");
    if (n) n.textContent = counts[b.dataset.view === "idag" ? 0 : 1] || "";
  }
  glide($("tabs"), "tabs");
  const later = $("later");
  later.replaceChildren();
  const limit = iso(addDays(today, 6));
  const rest = items
    .filter((it) => it.start.slice(0, 10) > limit && (!it.recurring || it.kind === "frist" || it.cancelled))
    .sort((a, b) => a.start.localeCompare(b.start))
    .slice(0, 40);
  if (!rest.length) later.append(el("p", "blank", "Ingenting foreløpig."));
  for (const it of rest) {
    const d = day(it.start);
    const row = el("div", "lrow" + (it.cancelled ? " cancelled" : "") + (it.hidden ? " hidden-item" : ""));
    const cal = el("div", "cal");
    cal.append(
      el("div", "wd", WD3[d.getDay()]),
      el("div", "n", String(d.getDate())),
      el("div", "mo", MO[d.getMonth()]),
    );
    const body = el("div");
    const when = it.all_day ? null : `kl. ${hhmm(it.start)}`;
    body.append(titleNode(it), meta(it, [rel(diff(d, today)), span(it), when, it.location]));
    row.append(cal, body, xButton(it));
    later.append(row);
  }

  const src = $("sources");
  src.replaceChildren();
  for (const s of board.sources) {
    const at = new Date(s.at).toLocaleTimeString("nb-NO", { hour: "2-digit", minute: "2-digit" });
    src.append(
      el(
        "span",
        s.ok ? null : "bad",
        s.ok ? `${s.source}: ${s.count} · ${at}` : `${s.source}: feil (${s.message})`,
      ),
    );
  }
  if (hiddenCount) {
    const b = el(
      "button",
      "linkbtn",
      showHidden ? `Skjul de ${hiddenCount} igjen` : `${hiddenCount} skjult · Vis`,
    );
    b.type = "button";
    b.onclick = () => {
      showHidden = !showHidden;
      render();
    };
    src.append(b);
  } else showHidden = false;
  const guest = board.role === "guest";
  if (!guest && board.kidplan.wanted && !board.kidplan.connected) {
    const b = el("button", "linkbtn", "Koble til KidPlan");
    b.type = "button";
    b.onclick = () => {
      $("kpform").reset();
      $("kpmsg").classList.remove("bad");
      $("kdlg").showModal();
    };
    src.append(b);
  }
  if (!guest && board.spond.wanted && !board.spond.connected) {
    const b = el("button", "linkbtn", "Koble til Spond");
    b.type = "button";
    b.onclick = spondConnect;
    src.append(b);
  }
  const cal = board.calendar;
  const note = new URLSearchParams(location.search).get("kalender");
  if (note === "feil-konto") src.append(el("span", "bad", `Kalender: logg inn som ${cal.account}`));
  if (note === "ikke-godkjent") src.append(el("span", "bad", "Kalender: tilgangen ble ikke godkjent"));
  if (!guest && cal.wanted && !cal.connected) {
    const a = el("a", null, "Koble til Google Kalender");
    a.href = "/auth/google?kalender=1";
    src.append(a);
  }
  if (board.role !== "guest" && (board.planned || []).length)
    src.append(
      el(
        "span",
        null,
        `Forberedt, ikke koblet til: ${board.planned.map((p) => `${p.name} (${p.login})`).join(", ")}`,
      ),
    );
  if (board.role === "admin") {
    const b = el("button", "linkbtn", "Tilgang");
    b.type = "button";
    b.onclick = openMembers;
    src.append(b);
  }
  {
    const k = el("button", "linkbtn", kiosk ? "Skjermmodus av" : "Skjermmodus");
    k.type = "button";
    k.onclick = () => {
      kiosk = !kiosk;
      localStorage.setItem("skjerm", kiosk ? "1" : "0");
      applyKiosk();
      render();
    };
    src.append(k);
  }
  if (board.user) {
    src.append(el("span", null, board.user));
    const o = el("a", null, "Logg ut");
    o.href = "/logout";
    o.onclick = () => {
      localStorage.removeItem("msgs");
      localStorage.removeItem("chats");
    };
    src.append(o);
  }
  if (board.place && showWx) src.append(el("span", null, `Vær: ${board.place}, MET Norge`));
  document.body.classList.toggle("refreshing", board.refreshing);
  if (FX && animateNext) {
    animateNext = false;
    let n = 0;
    for (const row of document.querySelectorAll("#week-col .item, #week-col .dline, #later .lrow, #digest")) {
      if (!row.offsetParent) continue;
      row.classList.add("enter");
      row.style.animationDelay = `${Math.min(n++, 14) * 28}ms`;
    }
  }
}

async function load() {
  const r = await fetch("/api/board");
  if (r.status === 401) {
    localStorage.removeItem("msgs");
    location.href = "/login";
    return;
  }
  board = await r.json();
  Object.assign(SRC, board.labels || {});
  render();
  loadMessages();
  if (board.refreshing) setTimeout(load, 2500);
}

$("wx").onclick = () => {
  showWx = !showWx;
  localStorage.setItem("wx", showWx ? "1" : "0");
  render();
};
$("refresh").onclick = async () => {
  document.body.classList.add("refreshing");
  await fetch("/api/refresh", { method: "POST" });
  setTimeout(load, 1200);
};
$("add").onclick = () => {
  const sel = $("childsel");
  sel.replaceChildren(new Option("Alle", ""), ...board.children.map((c) => new Option(c.name, c.name)));
  $("addform").reset();
  $("addform").date.value = board.today;
  $("dlg").showModal();
};
$("cancel").onclick = () => $("dlg").close();
$("addform").onsubmit = async (e) => {
  e.preventDefault();
  const f = e.target;
  await fetch("/api/manual", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      title: f.title.value,
      start: f.date.value + (f.time.value ? `T${f.time.value}` : ""),
      child: f.child.value || null,
      kind: f.kind.value || null,
    }),
  });
  $("dlg").close();
  load();
};
async function post(url, body) {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  return { ok: r.ok, data: await r.json().catch(() => ({})) };
}
async function spondConnect() {
  const msg = $("spondmsg");
  $("spondform").reset();
  msg.textContent = "Logger inn …";
  msg.classList.remove("bad");
  $("sdlg").showModal();
  const r = await post("/api/spond/start");
  if (!r.ok) {
    msg.textContent = r.data.error || "Fikk ikke kontakt med Spond.";
    msg.classList.add("bad");
    return;
  }
  if (r.data.state === "connected") {
    $("sdlg").close();
    load();
    return;
  }
  msg.textContent = `Spond har sendt en kode${r.data.to ? ` til ${r.data.to}` : ""}. Skriv den inn her.`;
  $("spondform").code.focus();
}
// ---- Meldinger
let msgSource = "";
// Messages are kept in the page (and on the device) so opening one never waits for the server.
let msgCache = null;
try {
  msgCache = JSON.parse(localStorage.getItem("msgs") || "null");
} catch (e) {
  msgCache = null;
}
let chatCache = null;
try {
  chatCache = JSON.parse(localStorage.getItem("chats") || "null");
} catch (e) {
  chatCache = null;
}
let openChat = null;
async function loadChats() {
  try {
    const r = await fetch("/api/chats");
    if (!r.ok) return;
    chatCache = (await r.json()).chats;
    localStorage.setItem("chats", JSON.stringify(chatCache));
  } catch (e) {
    /* offline: keep what we have */
  }
}
function renderChats(list) {
  const rows = chatCache || [];
  if (openChat) {
    const c = rows.find((x) => x.id === openChat);
    if (c) return renderThread(list, c);
    openChat = null;
  }
  if (!rows.length) list.append(el("p", "blank", "Ingen samtaler ennå."));
  for (const c of rows) {
    const b = el("button", "chatrow");
    b.type = "button";
    const top = el("div", "meta");
    top.append(
      el("span", "src", SRC[c.source] || c.source),
      el("span", "tag k-til_info", c.kind || "Samtale"),
    );
    if (c.unread) top.append(el("span", "tag k-frist", "Ulest"));
    top.append(el("span", null, ago(c.at)));
    b.append(
      top,
      el("div", "mtitle", c.title || "Samtale"),
      el("div", "mbody clamp", (c.last_mine ? "Du: " : "") + (c.last || "")),
    );
    b.onclick = () => {
      openChat = c.id;
      openMessages();
    };
    list.append(b);
  }
}
function renderThread(list, c) {
  const back = el("button", "linkbtn", "← Alle samtaler");
  back.type = "button";
  back.onclick = () => {
    openChat = null;
    openMessages();
  };
  const head = el("div", "thead");
  head.append(
    el("div", "mtitle", c.title || "Samtale"),
    el("div", "meta", `${SRC[c.source] || c.source} · ${c.people > 2 ? `${c.people} deltakere` : c.kind}`),
  );
  const box = el("div", "bubbles");
  let lastDay = "";
  for (const m of c.messages || []) {
    const d = (m.at || "").slice(0, 10);
    if (d && d !== lastDay) {
      box.append(el("div", "bday", short(day(d))));
      lastDay = d;
    }
    const bub = el("div", "bub" + (m.mine ? " mine" : ""));
    if (!m.mine && m.sender) bub.append(el("div", "bwho", m.sender));
    const t = el("div", "btext");
    linkify(t, m.text || "");
    bub.append(t, el("div", "btime", (m.at || "").slice(11, 16)));
    box.append(bub);
  }
  if (!(c.messages || []).length)
    box.append(el("p", "blank", "Meldingene i denne samtalen er ikke hentet ennå."));
  list.append(back, head, box);
  if (c.can_reply && board.allow_replies && board.role !== "guest") {
    const form = el("form", "reply");
    const ta = el("textarea");
    ta.rows = 2;
    ta.maxLength = 2000;
    ta.required = true;
    ta.setAttribute("aria-label", `Svar til ${c.title}`);
    ta.placeholder = "Skriv et svar …";
    const note = el(
      "p",
      "dmsg",
      `Sendes fra kontoen deres i ${SRC[c.source]}${c.people > 2 ? `, til alle ${c.people} i samtalen` : ""}.`,
    );
    const send = el("button", "pill primary", "Send");
    send.type = "submit";
    let armed = false;
    ta.oninput = () => {
      armed = false;
      send.textContent = "Send";
    };
    if (FX) {
      // Touch and mouse: hold the button to send. Keyboard keeps the two-step confirm below.
      let timer = null,
        held = false;
      const fill = el("span", "holdfill");
      send.prepend(fill);
      send.classList.add("hold");
      const stop = () => {
        clearTimeout(timer);
        timer = null;
        send.classList.remove("holding");
      };
      send.addEventListener("pointerdown", (e) => {
        if (!ta.value.trim() || send.disabled) return;
        held = false;
        send.classList.add("holding");
        timer = setTimeout(() => {
          held = true;
          stop();
          armed = true;
          form.requestSubmit();
        }, 900);
      });
      for (const ev of ["pointerup", "pointerleave", "pointercancel"]) send.addEventListener(ev, stop);
      send.addEventListener("click", (e) => {
        if (e.detail === 0) return; // keyboard: fall through to the two-step confirm
        e.preventDefault();
        if (!held && ta.value.trim()) {
          note.textContent = `Hold knappen inne for å sende til ${c.title}${c.people > 2 ? ` (${c.people} deltakere)` : ""}.`;
          note.classList.remove("bad");
        }
        held = false;
      });
    }
    form.onsubmit = async (e) => {
      e.preventDefault();
      if (!ta.value.trim()) return;
      if (!armed) {
        armed = true;
        send.textContent = "Bekreft sending";
        note.textContent = `Trykk en gang til for å sende til ${c.title}${c.people > 2 ? ` (${c.people} deltakere)` : ""}.`;
        note.classList.remove("bad");
        return;
      }
      send.disabled = true;
      send.textContent = "Sender …";
      const r = await post("/api/chats/send", { id: c.id, text: ta.value });
      send.disabled = false;
      armed = false;
      send.textContent = "Send";
      if (!r.ok) {
        note.textContent = r.data.error || "Meldingen ble ikke sendt.";
        note.classList.add("bad");
        return;
      }
      c.messages = r.data.messages;
      c.last = ta.value;
      c.last_mine = 1;
      localStorage.setItem("chats", JSON.stringify(chatCache));
      openMessages();
    };
    form.append(ta, note, send);
    list.append(form);
  }
  box.scrollTop = box.scrollHeight;
  setTimeout(() => {
    box.scrollTop = box.scrollHeight;
  }, 0);
}
async function loadMessages() {
  loadChats().then(() => {
    if ($("gdlg").open && msgSource === "#chat" && !document.querySelector(".reply textarea")?.value)
      openMessages();
  });
  try {
    const r = await fetch("/api/messages");
    if (!r.ok) return;
    msgCache = (await r.json()).messages;
    localStorage.setItem("msgs", JSON.stringify(msgCache));
    if ($("gdlg").open) openMessages();
  } catch (e) {
    /* offline: keep what we have */
  }
}
function linkify(node, text) {
  const parts = text.split(/(https?:\/\/[^\s)]+)/g);
  for (const part of parts) {
    if (/^https?:\/\//.test(part)) {
      const a = el("a", null, part.length > 60 ? part.slice(0, 57) + "…" : part);
      a.href = part;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      node.append(a);
    } else node.append(part);
  }
}
function ago(iso) {
  const d = new Date(iso),
    days = diff(day(board.today), day(iso));
  const t = d.toLocaleTimeString("nb-NO", { hour: "2-digit", minute: "2-digit" });
  if (days === 0) return `i dag ${t}`;
  if (days === 1) return `i går ${t}`;
  return `${short(day(iso))}${days > 300 ? " " + d.getFullYear() : ""}`;
}
function kb(n) {
  return n > 1048576
    ? `${(n / 1048576).toFixed(1).replace(".", ",")} MB`
    : `${Math.max(1, Math.round(n / 1024))} kB`;
}
// Attachments and links of one message: images inline, files as cards, links as chips.
function attachments(m) {
  const box = el("div", "matt");
  const extra = m.extra || {};
  for (const f of extra.files || []) {
    if (f.ctype.startsWith("image/")) {
      const a = el("a", "mimg");
      a.href = `/files/${f.id}`;
      a.target = "_blank";
      a.rel = "noopener";
      const img = el("img");
      img.src = `/files/${f.id}`;
      img.alt = `Bilde i meldingen: ${m.title || ""}`;
      img.loading = "lazy";
      a.append(img);
      box.append(a);
      continue;
    }
    const card = el("div", "fcard");
    const kind = f.ctype === "application/pdf" ? "PDF" : "Word";
    const info = el("div", "finfo");
    info.append(el("span", "ftype", kind), el("span", "fname", f.name), el("span", "fsize", kb(f.size)));
    const acts = el("div", "facts");
    const open = el("a", "pill", kind === "PDF" ? "Åpne" : "Last ned");
    open.href = `/files/${f.id}`;
    open.target = "_blank";
    open.rel = "noopener";
    acts.append(open);
    const text = el("div", "ftext");
    text.hidden = true;
    if (f.has_text) {
      const b = el("button", "pill", "Les her");
      b.type = "button";
      b.setAttribute("aria-expanded", "false");
      b.onclick = async () => {
        if (text.hidden && !text.textContent) {
          const r = await fetch(`/api/files/${f.id}/text`);
          text.textContent = r.ok ? (await r.json()).text : "Fikk ikke hentet teksten.";
        }
        text.hidden = !text.hidden;
        b.setAttribute("aria-expanded", String(!text.hidden));
        b.textContent = text.hidden ? "Les her" : "Skjul tekst";
      };
      acts.prepend(b);
    }
    card.append(info, acts, text);
    box.append(card);
  }
  for (const l of extra.links || []) {
    let host = "";
    try {
      host = new URL(l.url).hostname.replace(/^www\./, "");
    } catch (e) {
      continue;
    }
    const a = el("a", "lchip");
    a.href = l.url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.append(el("span", null, l.label || host));
    if (l.label) a.append(el("small", null, host));
    box.append(a);
  }
  return box;
}
async function openMessages() {
  if (!msgCache) await loadMessages();
  const data = { messages: msgCache || [] };
  const sources = [...new Set(data.messages.map((m) => m.source))];
  const f = $("gfilter");
  f.replaceChildren();
  for (const s of ["", ...sources]) {
    const b = el("button", "pill", s ? SRC[s] || s : "Alle");
    b.type = "button";
    b.setAttribute("aria-pressed", String(msgSource === s));
    b.onclick = () => {
      msgSource = s;
      openMessages();
    };
    f.append(b);
  }
  const cb = el("button", "pill", "Samtaler");
  cb.type = "button";
  cb.setAttribute("aria-pressed", String(msgSource === "#chat"));
  const unread = (chatCache || []).filter((c) => c.unread).length;
  if (unread) cb.append(el("span", "count", String(unread)));
  cb.onclick = () => {
    msgSource = "#chat";
    openChat = null;
    openMessages();
  };
  f.append(cb);
  const list = $("glist");
  list.replaceChildren();
  setTimeout(() => glide(f, "msgfilter"), 0);
  if (msgSource === "#chat") {
    renderChats(list);
    if (!$("gdlg").open) $("gdlg").showModal();
    return;
  }
  const rows = data.messages.filter((m) => !msgSource || m.source === msgSource);
  if (!rows.length) list.append(el("p", "blank", "Ingen meldinger ennå."));
  for (const m of rows) {
    const art = el("article", "msg");
    const head = el("button", "mhead");
    head.type = "button";
    head.setAttribute("aria-expanded", "false");
    const top = el("div", "meta");
    top.append(
      el("span", "src", SRC[m.source] || m.source),
      el("span", "tag k-til_info", m.kind || "Melding"),
    );
    if (m.pinned) top.append(el("span", "tag k-ta_med", "Festet"));
    if (m.child) {
      const c = board.children.find((x) => x.name === m.child);
      const t = el("span", "tag who", m.child);
      t.style.background = (c && c.color) || "#555";
      top.append(t);
    }
    top.append(el("span", null, [m.grp, ago(m.at)].filter(Boolean).join(" · ")));
    head.append(top, el("div", "mtitle", m.title || ""));
    const body = el("div", "mbody clamp");
    linkify(body, m.body || "");
    head.onclick = () => {
      const open = body.classList.toggle("clamp");
      head.setAttribute("aria-expanded", String(!open));
      more.hidden = !body.classList.contains("clamp") && !m.url;
    };
    const more = el("a", "mopen", `Åpne i ${SRC[m.source] || "kilden"}`);
    if (m.url) {
      more.href = m.url;
      more.target = "_blank";
      more.rel = "noopener noreferrer";
    } else more.hidden = true;
    art.append(head, body, attachments(m), more);
    list.append(art);
  }
  if (!$("gdlg").open) $("gdlg").showModal();
}
$("msgs").onclick = openMessages;

// ---- Ukeplan (barnehage)
let planChild = "";
const REMIND = /husk|ta med|matpakke|kle |skiftetøy|regntøy/i;
async function openPlan() {
  const data = await (await fetch("/api/ukeplan")).json();
  const kids = Object.keys(data.children || {});
  if (!kids.includes(planChild)) planChild = who && kids.includes(who) ? who : kids[0] || "";
  const pk = $("pkids");
  pk.replaceChildren();
  for (const k of kids) {
    const c = board.children.find((x) => x.name === k);
    const b = el("button", "pill", k);
    b.type = "button";
    b.setAttribute("aria-pressed", String(k === planChild));
    if (k === planChild && c && c.color) {
      b.style.background = c.color;
      b.style.borderColor = c.color;
    }
    b.onclick = () => {
      planChild = k;
      openPlan();
    };
    pk.append(b);
  }
  const body = $("pbody");
  body.replaceChildren();
  const days = (data.children || {})[planChild] || [];
  if (!days.length) body.append(el("p", "blank", "Ingen ukeplan hentet fra KidPlan ennå."));
  const byWeek = new Map();
  for (const d of days) {
    const wk = isoWeek(day(d.date));
    if (!byWeek.has(wk)) byWeek.set(wk, new Map());
    const m = byWeek.get(wk);
    if (!m.has(d.date)) m.set(d.date, { lines: [], menu: [] });
    m.get(d.date).lines.push(...d.lines);
    m.get(d.date).menu.push(...(d.menu || []));
  }
  for (const [wk, m] of byWeek) {
    body.append(el("h3", "pweek", `Uke ${wk}`));
    const grid = el("div", "pgrid");
    for (const [date, d] of m) {
      const dd = day(date),
        n = diff(dd, day(board.today));
      const card = el("div", "pday" + (n === 0 ? " now" : n < 0 ? " past" : ""));
      const h = el("div", "pdh");
      h.append(
        el("strong", null, WD[dd.getDay()]),
        el("span", null, ` ${dd.getDate()}. ${MO[dd.getMonth()]}`),
      );
      if (n === 0) h.append(el("span", "badge", "I DAG"));
      else if (n === 1) h.append(el("span", "badge soft", "I MORGEN"));
      card.append(h);
      const remind = d.lines.filter((l) => REMIND.test(l)),
        rest = d.lines.filter((l) => !REMIND.test(l));
      for (const l of rest) card.append(el("div", "pline", l));
      if (remind.length) {
        const box = el("div", "premind");
        box.append(el("div", "plabel", "TA MED / HUSK"));
        remind.forEach((l) => box.append(el("div", null, l)));
        card.append(box);
      }
      for (const l of d.menu) card.append(el("div", "pmenu", `Mat: ${l}`));
      grid.append(card);
    }
    body.append(grid);
  }
  $("pfoot").textContent = data.fetched
    ? `Kilde: KidPlan, agenda for ${planChild}. Hentet ${ago(data.fetched)}. Sjekk KidPlan ved tvil.`
    : "";
  if (!$("pdlg").open) $("pdlg").showModal();
}
$("plan").onclick = openPlan;
for (const b of document.querySelectorAll("[data-close]")) b.onclick = () => b.closest("dialog").close();
for (const d of [$("gdlg"), $("pdlg")])
  d.onclick = (e) => {
    if (e.target === d) d.close();
  };

// ---- Middag
let dinnerIdeas = {};
async function saveDinner(dayKey, text) {
  await post("/api/dinner", { day: dayKey, text });
  board.dinners = board.dinners || {};
  if (text) board.dinners[dayKey] = { text, source: "app" };
  else delete board.dinners[dayKey];
  delete dinnerIdeas[dayKey];
  render();
}
function openDinner(focusDay) {
  const list = $("mdlist");
  list.replaceChildren();
  const guest = board.role === "guest";
  const today = day(board.today);
  for (let i = 0; i < 7; i++) {
    const d = addDays(today, i),
      key = iso(d),
      cur = (board.dinners || {})[key];
    const row = el("div", "mdrow");
    const lab = el("label");
    lab.append(
      el("span", "mdday", i === 0 ? "I dag" : i === 1 ? "I morgen" : WD[d.getDay()]),
      el("small", null, ` ${d.getDate()}. ${MO[d.getMonth()]}`),
    );
    const inp = el("input");
    inp.type = "text";
    inp.maxLength = 80;
    inp.value = cur ? cur.text : "";
    inp.placeholder = "Ikke bestemt";
    inp.disabled = guest;
    inp.autocomplete = "off";
    inp.onchange = () => saveDinner(key, inp.value.trim());
    lab.append(inp);
    row.append(lab);
    if (cur && cur.source.startsWith("kalender")) row.append(el("small", "mdsrc", "fra kalenderen"));
    const idea = dinnerIdeas[key];
    if (idea && !cur) {
      const chip = el("div", "mdidea");
      chip.append(el("span", null, idea.dish), el("small", null, idea.why || ""));
      const use = el("button", "pill", "Bruk");
      use.type = "button";
      use.onclick = async () => {
        await saveDinner(key, idea.dish);
        openDinner();
      };
      chip.append(use);
      row.append(chip);
    }
    list.append(row);
    if (key === focusDay) setTimeout(() => inp.focus(), 50);
  }
  $("mdsuggest").hidden = guest || !board.ai;
  if (!$("mddlg").open) {
    $("mdmsg").hidden = true;
    $("mddlg").showModal();
  }
}
$("dinner").onclick = () => openDinner();
$("mdsuggest").onclick = async () => {
  const msg = $("mdmsg"),
    btn = $("mdsuggest");
  btn.disabled = true;
  btn.textContent = "Tenker …";
  msg.hidden = true;
  const r = await post("/api/dinner/suggest");
  btn.disabled = false;
  btn.textContent = "Foreslå for tomme dager";
  if (!r.ok) {
    msg.textContent = r.data.error || "Fikk ikke laget forslag.";
    msg.classList.add("bad");
    msg.hidden = false;
    return;
  }
  dinnerIdeas = Object.fromEntries((r.data.suggestions || []).map((s) => [s.day, s]));
  if (!r.data.suggestions.length) {
    msg.textContent = "Alle dagene har allerede middag.";
    msg.classList.remove("bad");
    msg.hidden = false;
  }
  openDinner();
};
$("mddlg").onclick = (e) => {
  if (e.target === $("mddlg")) $("mddlg").close();
};
$("saygo").onclick = async () => {
  const msg = $("saymsg"),
    btn = $("saygo"),
    text = $("saytext").value.trim();
  if (text.length < 3) return;
  btn.disabled = true;
  btn.textContent = "Tolker …";
  msg.hidden = true;
  const r = await post("/api/say", { text });
  btn.disabled = false;
  btn.textContent = "Tolk og legg til";
  msg.hidden = false;
  msg.classList.toggle("bad", !r.ok);
  if (!r.ok) {
    msg.textContent = r.data.error || "Noe gikk galt.";
    return;
  }
  const a = r.data.added,
    parts = [];
  for (const d of a.dinners) parts.push(`Middag ${short(day(d.day))}: ${d.dish}`);
  for (const it of a.items)
    parts.push(
      `${short(day(it.start))}${it.start.length > 10 ? " kl. " + it.start.slice(11, 16) : ""}: ${it.title}`,
    );
  msg.textContent =
    (parts.length ? `Lagt til: ${parts.join(" · ")}.` : "Fant ikke noe å legge til.") +
    (a.unclear ? ` Uklart: ${a.unclear}` : "");
  if (parts.length) {
    $("saytext").value = "";
    load();
  }
};

const ROLE = { admin: "administrator", family: "familie", guest: "kan se" };
async function openMembers() {
  const r = await fetch("/api/members");
  const data = await r.json();
  const list = $("mlist");
  list.replaceChildren();
  for (const m of data.members) {
    const li = el("li");
    li.append(el("span", "memail", m.email), el("span", "tag k-til_info", ROLE[m.role]));
    if (!m.fixed) {
      const x = el("button", "x", "×");
      x.type = "button";
      x.setAttribute("aria-label", `Fjern ${m.email}`);
      x.onclick = async () => {
        await fetch(`/api/members/${encodeURIComponent(m.email)}`, { method: "DELETE" });
        openMembers();
      };
      li.append(x);
    }
    list.append(li);
  }
  if (!$("mdlg").open) $("mdlg").showModal();
}
$("mclose").onclick = () => $("mdlg").close();
$("mform").onsubmit = async (e) => {
  e.preventDefault();
  const msg = $("mmsg");
  msg.classList.remove("bad");
  const r = await post("/api/members", { email: e.target.email.value });
  if (!r.ok) {
    msg.textContent = r.data.error || "Noe gikk galt.";
    msg.classList.add("bad");
    return;
  }
  msg.textContent = `${e.target.email.value.trim().toLowerCase()} kan nå logge inn med Google.`;
  e.target.reset();
  openMembers();
};
$("dclose").onclick = () => $("ddlg").close();
$("ddlg").onclick = (e) => {
  if (e.target === $("ddlg")) $("ddlg").close();
};
for (const b of $("tabs").children)
  b.onclick = () => {
    view = b.dataset.view;
    animateNext = true;
    render();
    window.scrollTo(0, 0);
  };
$("kpshow").onchange = (e) => {
  $("kpform").password.type = e.target.checked ? "text" : "password";
};
$("kpcancel").onclick = () => $("kdlg").close();
$("kpform").onsubmit = async (e) => {
  e.preventDefault();
  const msg = $("kpmsg");
  msg.classList.remove("bad");
  msg.textContent = "Logger inn …";
  const r = await post("/api/kidplan/connect", {
    user: e.target.user.value,
    password: e.target.password.value,
  });
  if (!r.ok) {
    msg.textContent = r.data.error || "Noe gikk galt.";
    msg.classList.add("bad");
    return;
  }
  e.target.reset();
  $("kdlg").close();
  load();
};
$("spondcancel").onclick = () => $("sdlg").close();
$("spondform").onsubmit = async (e) => {
  e.preventDefault();
  const msg = $("spondmsg");
  const r = await post("/api/spond/verify", { code: e.target.code.value });
  if (!r.ok) {
    msg.textContent = r.data.error || "Noe gikk galt.";
    msg.classList.add("bad");
    return;
  }
  $("sdlg").close();
  load();
};
applyKiosk();
load();
setInterval(load, 5 * 60 * 1000);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) load();
});
