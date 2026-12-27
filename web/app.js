"use strict";

const THEME_STORAGE = "brewlog.theme";
const INVENTORY_STORAGE = "brewlog.inventory";

// Die Sitzung steckt in einem HttpOnly-Cookie. Absichtlich nichts davon im
// localStorage: Was JavaScript lesen kann, kann auch eingeschleustes
// JavaScript lesen.
let signedIn = false;
let currentUser = null;

// Browser geben WebAuthn nur im "secure context" frei - über HTTP gäbe es die
// Schnittstelle gar nicht. Muss vor der ersten Benutzung stehen.
const passkeysPossible = window.isSecureContext && !!window.PublicKeyCredential;

const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
};

// Zwischenspeicher, damit Formulare ihre Auswahllisten füllen können
let devices = [];
let beans = [];
let recipes = [];
// Alle Brews, neuester zuerst - für die Vorbelegung neuer Brews
let allBrews = [];

// ---------------------------------------------------------------- API

async function api(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    credentials: "same-origin",     // Sitzungs-Cookie mitschicken
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
  });
  if (res.status === 401) {
    signedIn = false;
    showLogin();
    throw new Error("unauthorized");
  }
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch (_) {}
    throw new Error(detail);
  }
  return res.status === 204 ? null : res.json();
}

function setStatus(text, isError) {
  const s = $("status");
  s.textContent = text;
  s.classList.toggle("error", !!isError);
  if (text) setTimeout(() => { if (s.textContent === text) s.textContent = ""; }, 4000);
}

/**
 * Unbehandelte Fehler sichtbar machen.
 *
 * Ohne das passiert bei einem Fehler in einem Klick-Handler schlicht nichts -
 * der Fehler landet nur in der Entwicklerkonsole, die niemand offen hat. Genau
 * so blieb ein Tippfehler beim Einbau der Übersetzung unbemerkt.
 */
window.addEventListener("error", (e) => {
  setStatus("JS: " + (e.message || "Fehler"), true);
});
window.addEventListener("unhandledrejection", (e) => {
  setStatus("JS: " + (e.reason?.message || e.reason || "Fehler"), true);
});

async function guard(fn, okMessage) {
  try {
    await fn();
    if (okMessage) setStatus(okMessage);
    return true;
  } catch (err) {
    setStatus(t("common.error", { msg: err.message }), true);
    return false;
  }
}

// ---------------------------------------------------------------- Anmeldung

const AUTH_SCREENS = ["setup", "login"];

function showScreen(which, message) {
  AUTH_SCREENS.forEach((id) => $(id).classList.toggle("hidden", id !== which));
  const main = document.querySelector("main");
  main.classList.toggle("hidden", which !== "app");
  // Ohne das stünde die untere Leiste auch im Anmeldebildschirm
  document.body.classList.toggle("logged-out", which !== "app");

  AUTH_SCREENS.forEach((id) => $(id + "Error").classList.add("hidden"));
  if (message && AUTH_SCREENS.includes(which)) {
    const errorBox = $(which + "Error");
    errorBox.textContent = message;
    errorBox.classList.remove("hidden");
  }
}

const showLogin = (message) => showScreen("login", message);

// Über HTTP gäbe der Browser WebAuthn gar nicht frei - dann den Knopf
// erst gar nicht zeigen, statt ihn ins Leere laufen zu lassen.
$("passkeyLoginBtn").classList.toggle("hidden", !passkeysPossible);

/** Fragt beim Server nach, was als Nächstes zu tun ist. */
async function checkAuthState() {
  const state = await (await fetch("/api/auth/state", { credentials: "same-origin" })).json();
  signedIn = state.signedIn;
  currentUser = state.signedIn
    ? { username: state.username, isAdmin: state.isAdmin }
    : null;

  if (state.needsSetup) { showScreen("setup"); return; }
  if (!state.signedIn) { showScreen("login"); return; }
  showScreen("app");
  showView(viewFromHash());
  await loadPreferences();
  await refreshAll();
  // Willkommen für neue Konten, "Was ist neu" nach einem Update - beides
  // aus onboarding.js. Ein Fehler dort darf die App nicht blockieren.
  try { await introAfterSignIn(); } catch (err) { console.error(err); }
}

/* ------------------------------------------------------------------
   Zeitmessung

   Die Zielfenster des Dial-In gelten ab Pumpenstart. Viele Waagen starten
   ihre Uhr aber von selbst, sobald das erste Gewicht ankommt - dann ist
   jede gemessene Zeit um die Vorlaufzeit kürzer. Der Server verschiebt das
   Fenster entsprechend; hier wird nur eingestellt und angezeigt.
   ------------------------------------------------------------------ */
let firstDropSeconds = 0;

/** Was der Server über das Konto weiß: Messweise, zuletzt gesehene Version,
    ob die Liste "Erste Schritte" ausgeblendet ist. */
let account = {};

async function loadPreferences() {
  const me = await api("/api/auth/me");
  account = me;
  firstDropSeconds = me.firstDropSeconds || 0;
  renderTiming();
  $("dialAssistant").checked = !!me.dialInAssistant;
}

// Dial-In-Assistent: erlaubt einer per Connector angebundenen KI, Tipps für
// die nächste Runde abzulegen. Die App kann die KI nicht selbst anstoßen -
// gefragt wird im Chat, der Tipp erscheint dann hier.
$("dialAssistant").addEventListener("change", async () => {
  const on = $("dialAssistant").checked;
  const ok = await guard(() => savePreferences({ dialInAssistant: on }),
    t(on ? "dialin.assistantOn" : "dialin.assistantOff"));
  if (!ok) $("dialAssistant").checked = !on;
  else if ($("dialResult").childElementCount) await $("dialStartBtn").onclick();
});

/** Kasten unter der Empfehlung: der Tipp der KI oder wie man sie fragt. */
function assistantBox(beanName, advice) {
  const box = el("div", "inset assistant");
  box.append(el("div", "reco-name", t("dialin.assistantTitle")));
  if (advice) box.append(el("p", null, advice));
  else box.append(el("p", "muted", t("dialin.assistantAsk", { bean: beanName || "" })));
  return box;
}

/** Speichert Kontoeinstellungen und behält die Antwort. */
async function savePreferences(values) {
  const r = await api("/api/auth/preferences", { method: "PUT", body: JSON.stringify(values) });
  account = { ...account, ...r };
  return r;
}

function renderTiming() {
  const drops = firstDropSeconds > 0;
  $("timingSelect").value = drops ? "drops" : "pump";
  $("firstDropWrap").classList.toggle("hidden", !drops);
  if (drops) $("firstDropInput").value = firstDropSeconds;
}

/** Zeitbezug, der für einen Brew ohne eigene Angabe gilt. */
const defaultTimedFrom = () => (firstDropSeconds > 0 ? "FIRST_DROP" : "PUMP");

async function saveTiming() {
  const drops = $("timingSelect").value === "drops";
  const wanted = drops ? Number($("firstDropInput").value || 8) : 0;
  const ok = await guard(async () => {
    const r = await savePreferences({ firstDropSeconds: wanted });
    firstDropSeconds = r.firstDropSeconds;
  }, t("settings.saved"));
  renderTiming();
  // Empfehlungen hängen davon ab - Dial-In und Startseite neu rechnen lassen
  if (ok) await Promise.all([loadDialIn(), loadHome()]);
}

$("timingSelect").onchange = () => {
  // Beim Umschalten auf Tropfen erst einen sinnvollen Wert vorschlagen
  if ($("timingSelect").value === "drops" && !Number($("firstDropInput").value)) {
    $("firstDropInput").value = 8;
  }
  saveTiming();
};
$("firstDropInput").onchange = saveTiming;

$("setupForm").onsubmit = async (e) => {
  e.preventDefault();
  if ($("setupPass").value !== $("setupPass2").value) {
    showScreen("setup", t("auth.mismatch"));
    return;
  }
  try {
    const result = await api("/api/auth/setup", {
      method: "POST",
      body: JSON.stringify({
        username: $("setupUser").value.trim(),
        password: $("setupPass").value,
      }),
    });
    setStatus(t("auth.claimed", { count: result.claimedRows }));
    await checkAuthState();
  } catch (err) {
    showScreen("setup", err.message);
  }
};

$("loginForm").onsubmit = async (e) => {
  e.preventDefault();
  try {
    await api("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({
        username: $("loginUser").value.trim(),
        password: $("loginPass").value,
      }),
    });
    $("loginPass").value = "";
    await checkAuthState();
  } catch (err) {
    showScreen("login", err.message === "unauthorized" ? t("auth.failed") : err.message);
  }
};

$("logoutBtn").onclick = async () => {
  try { await api("/api/auth/logout", { method: "POST" }); } catch (_) {}
  location.reload();
};

$("passwordForm").onsubmit = async (e) => {
  e.preventDefault();
  const ok = await guard(async () => {
    await api("/api/auth/password", {
      method: "POST",
      body: JSON.stringify({ current: $("pwCurrent").value, new: $("pwNew").value }),
    });
  }, t("auth.passwordChanged"));
  if (ok) {
    $("pwCurrent").value = "";
    $("pwNew").value = "";
    // Der Wechsel beendet auch die eigene Sitzung nicht - aber alle anderen
  }
};

// ---------------------------------------------------------------- Erscheinungsbild

/**
 * Drei Zustände: der Systemvorgabe folgen, oder fest hell/dunkel.
 *
 * "auto" setzt bewusst kein data-theme – dann greifen die Regeln aus
 * prefers-color-scheme, und ein Wechsel der Systemeinstellung wirkt sofort,
 * ohne dass die Seite etwas mitbekommen muss.
 */
const THEMES = ["auto", "light", "dark"];

function applyTheme(id) {
  const root = document.documentElement;
  if (id === "auto") root.removeAttribute("data-theme");
  else root.setAttribute("data-theme", id);
}

function currentTheme() {
  const stored = localStorage.getItem(THEME_STORAGE);
  return THEMES.includes(stored) ? stored : "auto";
}

$("themeSelect").onchange = () => {
  const value = $("themeSelect").value;
  if (value === "auto") localStorage.removeItem(THEME_STORAGE);
  else localStorage.setItem(THEME_STORAGE, value);
  applyTheme(value);
};

/**
 * Sprachwechsel zeichnet die festen Beschriftungen neu und lädt die Listen
 * nach - die Dial-In-Empfehlungen kommen als fertiger Text vom Server und
 * müssen deshalb neu geholt werden.
 */
$("langSelect").onchange = async () => {
  setLanguage($("langSelect").value);
  applyI18nToDom();
  // applyI18nToDom setzt die Beschriftung aus data-i18n zurück - die
  // abgeleiteten Texte müssen danach noch einmal drüber.
  applyInventoryMode();
  // Aromen-Chips und "nein/etwas/deutlich" kommen aus dem Code, nicht aus
  // data-i18n - sie werden in der neuen Sprache neu gebaut.
  setupRatings();
  // Das Zeit-Label trägt data-i18n und wäre sonst wieder "Zeit (Sekunden)"
  renderTiming();
  if (openSheet === "menuSheet") buildMenu();
  renderTimer(false);
  if (signedIn && !document.querySelector("main").classList.contains("hidden")) {
    await refreshAll();
  }
};

applyTheme(currentTheme());
$("themeSelect").value = currentTheme();
$("langSelect").value = localStorage.getItem(LANG_STORAGE) || "auto";
document.documentElement.lang = currentLang();
applyI18nToDom();

// ---------------------------------------------------------------- Navigation

/* Jede Ansicht hat ihre eigene Adresse (#/brews usw.). Ohne das blieb die URL
   immer gleich: Die Zurück-Geste unter Android schloss die installierte App,
   und Neuladen landete stets auf der Startseite. */
const viewFromHash = () => {
  const view = location.hash.replace(/^#\/?/, "");
  return document.querySelector(`nav button[data-view="${CSS.escape(view)}"]`) ? view : "home";
};

function showView(view) {
  const btn = document.querySelector(`nav button[data-view="${CSS.escape(view)}"]`);
  if (!btn) return;
  document.querySelectorAll("nav button").forEach((b) => {
    b.classList.remove("active");
    b.removeAttribute("aria-current");
  });
  btn.classList.add("active");
  btn.setAttribute("aria-current", "page");
  // Steckt der Eintrag im Menü, ist er auf schmalen Bildschirmen unsichtbar -
  // dann muss das Menü-Symbol die Hervorhebung tragen.
  if (btn.classList.contains("nav-in-menu")) $("navMenu").classList.add("active");
  document.querySelectorAll(".view").forEach((v) => v.classList.add("hidden"));
  $("view-" + view).classList.remove("hidden");
  window.scrollTo({ top: 0 });
}

document.querySelectorAll("nav button[data-view]").forEach((btn) => {
  btn.onclick = () => {
    const view = btn.dataset.view;
    // Derselbe Eintrag noch einmal angetippt: kein zweiter Schritt im Verlauf
    if (viewFromHash() !== view) history.pushState(null, "", "#/" + view);
    else history.replaceState(null, "", "#/" + view);
    showView(view);
  };
});

window.addEventListener("popstate", () => showView(viewFromHash()));

// ---------------------------------------------------------------- Formatierung

// Beschriftungen der festen Auswahllisten kommen aus dem Katalog
const label = (prefix, key) => t(`${prefix}.${key}`);
const FLOW_TONE = { FAST: "attention", ON_TARGET: "good", SLOW: "bad" };

const fmtG = (v) => (v === null || v === undefined ? "–" : Number(v).toFixed(1));
const dayToDate = (d) => (d ? new Date(d * 86400000).toISOString().slice(0, 10) : "");
const dateToDay = (s) => (s ? Math.floor(new Date(s + "T12:00:00Z").getTime() / 86400000) : null);
/* Datumsformat folgt der gewählten Sprache - fest "de-DE" hieß englische
   Oberfläche mit deutschem Datum. */
const dateLocale = () => (currentLang() === "en" ? "en-GB" : "de-DE");
const fmtDateTime = (ms) =>
  new Date(ms).toLocaleString(dateLocale(), { dateStyle: "short", timeStyle: "short" });
const fmtDate = (ms) =>
  new Date(ms).toLocaleDateString(dateLocale(), { day: "2-digit", month: "2-digit" });
const fmtDuration = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
const stars = (n) => "★".repeat(n) + "☆".repeat(Math.max(0, 5 - n));

/** Sterne als Badge, vorgelesen als "Sterne: 3 von 5" statt Zeichen für Zeichen */
function starBadge(n) {
  const node = badge(stars(n));
  node.setAttribute("role", "img");
  node.setAttribute("aria-label", `${t("brews.stars")}: ${t("scale.of", { n, max: 5 })}`);
  return node;
}

/** Eine ganze Zeile antippbar - und auch per Tastatur und Screenreader als
    Schaltfläche erreichbar. Ein div mit onclick allein ist für beide nicht da. */
function makeTappable(node, action) {
  node.classList.add("tappable");
  node.setAttribute("role", "button");
  node.tabIndex = 0;
  node.onclick = action;
  node.onkeydown = (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      action();
    }
  };
}

/** Wandelt Millisekunden in den Wert eines datetime-local-Feldes (Ortszeit). */
function msToLocalInput(ms) {
  const d = new Date(ms);
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
const localInputToMs = (v) => (v ? new Date(v).getTime() : Date.now());

// Schwellen müssen mit FreshnessBadge in der App übereinstimmen, sonst zeigen
// Tablet und Web-UI für dieselbe Bohne Unterschiedliches an.
/* Frischestufen je Art - muss mit FRESHNESS in brewlog/home.py übereinstimmen.
   Die Liste steht hier ein zweites Mal, weil die Bestandsliste im Browser
   gerechnet wird und nicht für jede Zeile den Server fragt.

   Kaffee altert schnell und in eine Richtung. Tee braucht je nach Sorte Monate
   bis Jahre, und Pu-Erh wie gelagerter Weißtee werden dabei besser - deshalb
   hat jede Art eine eigene Aussage für "darüber hinaus". */
const FRESHNESS = {
  COFFEE: { stages: [[5, "degassing", "attention"], [21, "optimal", "good"],
                     [42, "good", "ok"], [56, "fading", "warn"]],
            beyond: ["stale", "bad"] },
  GREEN:  { stages: [[180, "optimal", "good"], [540, "good", "ok"],
                     [1095, "fading", "warn"]], beyond: ["stale", "bad"] },
  YELLOW: { stages: [[180, "optimal", "good"], [540, "good", "ok"],
                     [1095, "fading", "warn"]], beyond: ["stale", "bad"] },
  HERBAL: { stages: [[180, "optimal", "good"], [365, "good", "ok"],
                     [730, "fading", "warn"]], beyond: ["stale", "bad"] },
  WHITE:  { stages: [[365, "optimal", "good"], [1095, "good", "ok"]],
            beyond: ["aged", "ok"] },
  OOLONG: { stages: [[365, "optimal", "good"], [730, "good", "ok"],
                     [1095, "fading", "warn"]], beyond: ["stale", "bad"] },
  BLACK:  { stages: [[730, "optimal", "good"], [1095, "good", "ok"],
                     [1460, "fading", "warn"]], beyond: ["stale", "bad"] },
  PUERH:  { stages: [], beyond: ["aging", "ok"] },
  TEA:    { stages: [[365, "optimal", "good"], [730, "good", "ok"],
                     [1095, "fading", "warn"]], beyond: ["stale", "bad"] },
};

function freshnessKey(kind, teaType) {
  if ((kind || "COFFEE") !== "TEA") return "COFFEE";
  return FRESHNESS[teaType] ? teaType : "TEA";
}

function freshness(roastDay, kind, teaType) {
  if (!roastDay) return { text: t("fresh.noDate"), tone: "neutral" };
  const days = Math.floor(Date.now() / 86400000) - roastDay;
  if (days < 0) return { text: t("fresh.future"), tone: "neutral" };
  const curve = FRESHNESS[freshnessKey(kind, teaType)];
  for (const [limit, reason, tone] of curve.stages) {
    if (days <= limit) return { text: t("fresh." + reason, { days }), tone };
  }
  const [reason, tone] = curve.beyond;
  return { text: t("fresh." + reason, { days }), tone };
}

/* Die Tabelle heißt intern weiter "beans" - der Sync mit der App und alle
   Backups hängen daran. Nach außen ist es das Inventar. */
const KINDS = ["COFFEE", "TEA"];
const TEA_TYPES = ["GREEN", "WHITE", "YELLOW", "OOLONG", "BLACK", "PUERH", "HERBAL"];

function isTea(item) { return (item && item.kind) === "TEA"; }
// Gefäße für viele kurze Aufgüsse; wie GONGFU_VESSELS in brewlog/tea.py
const GONGFU_VESSELS = ["GAIWAN", "TEAPOT", "KYUSU"];

/* Der Bestand heißt je nachdem, was drinsteht: "Bohnen", "Tee" oder neutral
   "Inventar". Abgeleitet statt eingestellt - wer nur Kaffee führt, soll nicht
   erst einen Schalter suchen müssen. Die Einstellung übersteuert das nur, etwa
   für einen noch leeren Bestand, der Tee werden soll. */
function inventoryMode() {
  const chosen = localStorage.getItem(INVENTORY_STORAGE);
  if (chosen && chosen !== "auto") return chosen;
  const hasTea = beans.some((b) => isTea(b));
  const hasCoffee = beans.some((b) => !isTea(b));
  if (hasTea && !hasCoffee) return "tea";
  if (hasTea && hasCoffee) return "both";
  return "coffee";
}

/** Überschrift des Bestands in der aktuellen Sprache. */
function inventoryLabel() {
  return t({ tea: "nav.tea", both: "nav.inventory" }[inventoryMode()] || "nav.beans");
}

/** Beschriftung fürs Anlegen. Bei gemischtem Bestand neutral, denn welche
 *  Art es wird, entscheidet sich erst im Formular. */
function inventoryNewLabel() {
  const mode = inventoryMode();
  return t(mode === "tea" ? "beans.newTea"
         : mode === "both" ? "beans.newAny" : "beans.new");
}

/** Welche Art ein neuer Eintrag zunächst bekommt. */
function defaultKind() {
  return inventoryMode() === "tea" ? "TEA" : "COFFEE";
}

/** Zieht Beschriftung und Symbol der Leiste nach. */
function applyInventoryMode() {
  const mode = inventoryMode();
  const button = document.querySelector('nav button[data-view="beans"]');
  if (!button) return;
  button.querySelector(".nav-label").textContent = inventoryLabel();
  button.setAttribute("aria-label", inventoryLabel());
  const wanted = { coffee: "icon-coffee", tea: "icon-tea", both: "icon-both" }[mode];
  button.querySelectorAll(".nav-icon").forEach((icon) => {
    icon.classList.toggle("hidden", !icon.classList.contains(wanted));
  });
  const heading = document.querySelector("#view-beans .toolbar h2");
  if (heading) heading.textContent = inventoryLabel();
  $("newBeanBtn").textContent = inventoryNewLabel();
}

$("inventorySelect").onchange = () => {
  const value = $("inventorySelect").value;
  if (value === "auto") localStorage.removeItem(INVENTORY_STORAGE);
  else localStorage.setItem(INVENTORY_STORAGE, value);
  applyInventoryMode();
};
$("inventorySelect").value = localStorage.getItem(INVENTORY_STORAGE) || "auto";

function fillSelect(select, items, { empty = "– keine Auswahl –", value = "uuid", label = "name" } = {}) {
  const previous = select.value;
  select.replaceChildren();
  if (empty !== null) select.append(new Option(empty, ""));
  items.forEach((it) => select.append(new Option(it[label], it[value])));
  if (previous) select.value = previous;
}

/** Ton ist ein Klassenname (good/ok/warn/attention/bad/info/neutral/accent).
 *  Feste Farbwerte wären im Dunkelmodus zu dunkel - die Klassen ziehen ihre
 *  Farbe aus den Theme-Variablen. */
function badge(text, tone) {
  return el("span", "badge" + (tone ? " " + tone : ""), text);
}

// ---------------------------------------------------------------- Brews

function brewFormData() {
  const tds = $("brewTds").value;
  return {
    beanUuid: $("brewBean").value || null,
    deviceUuid: $("brewDevice").value || null,
    recipeUuid: $("brewRecipe").value || null,
    dateEpochMillis: localInputToMs($("brewDate").value),
    doseGrams: Number($("brewDose").value || 0),
    yieldGrams: Number($("brewYield").value || 0),
    brewTimeSeconds: Number($("brewTime").value || 0),
    waterTempCelsius: Number($("brewTemp").value || 0),
    grindSetting: $("brewGrind").value.trim(),
    tds: tds === "" ? null : Number(tds),
    pressureBar: optionalNumber($("brewPressure").value),
    // Nur wo es erste Tropfen gibt; sonst leer = "wie eingestellt"
    timedFrom: isEspressoForm() ? $("brewTimedFrom").value || null : null,
    drink: $("brewDrink").value,
    withMilk: MILK_DRINKS.has($("brewDrink").value) ? 1 : 0,
    milkGrams: MILK_DRINKS.has($("brewDrink").value) && $("brewMilkGrams").value
      ? Number($("brewMilkGrams").value) : null,
    rating: Number($("brewRating").value),
    sourness: Number($("brewSourness").value),
    bitterness: Number($("brewBitterness").value),
    // Number("") wäre 0 - also "passt". Leer bleibt leer.
    strength: optionalNumber($("brewStrength").value),
    acidity: optionalNumber($("brewAcidity").value),
    sweetness: optionalNumber($("brewSweetness").value),
    flavorNotes: $("brewFlavorNotes").value,
    notes: $("brewNotes").value.trim(),
    isDialIn: $("brewIsDialIn").checked ? 1 : 0,
    dialInRound: $("brewIsDialIn").checked ? Number($("brewRound").value || 1) : 0,
    ...gongfuFormData(),
  };
}

// ---------------------------------------------------------------- Timer
//
// Die App zählt jede Sekunde eine Variable hoch. Im Browser wäre das falsch:
// Wird der Tab in den Hintergrund geschoben oder der Bildschirm gesperrt,
// drosseln Browser Intervalle massiv - auf dem Handy bis auf einen Aufruf pro
// Minute. Die Zeit ergibt sich deshalb aus Zeitstempeln, das Intervall
// aktualisiert nur die Anzeige.

const timer = { running: false, baseSeconds: 0, startedAt: null, tick: null };

function timerElapsed() {
  const running = timer.running && timer.startedAt !== null
    ? (Date.now() - timer.startedAt) / 1000
    : 0;
  return Math.max(0, Math.floor(timer.baseSeconds + running));
}

function renderTimer(writeField = true) {
  const seconds = timerElapsed();
  $("timerDisplay").textContent = fmtDuration(seconds);
  document.querySelector(".timer").classList.toggle("running", timer.running);
  $("timerStart").textContent = t(timer.running ? "timer.pause" : (seconds > 0 ? "timer.resume" : "timer.start"));
  if (writeField) $("brewTime").value = seconds;
  highlightRecipeStep(seconds);
}

function timerStop() {
  if (timer.running) {
    timer.baseSeconds = timerElapsed();
    timer.running = false;
    timer.startedAt = null;
  }
  if (timer.tick) { clearInterval(timer.tick); timer.tick = null; }
}

function timerSet(seconds) {
  timerStop();
  timer.baseSeconds = Math.max(0, Number(seconds) || 0);
  renderTimer(false);
}

$("timerStart").onclick = () => {
  if (timer.running) {
    timerStop();
  } else {
    timer.startedAt = Date.now();
    timer.running = true;
    timer.tick = setInterval(() => renderTimer(), 250);
  }
  renderTimer();
};

$("timerReset").onclick = () => {
  timerStop();
  timer.baseSeconds = 0;
  renderTimer();
};

// Von Hand eingetragene Zeit übernimmt der Timer als neuen Ausgangspunkt
$("brewTime").oninput = () => {
  if (!timer.running) {
    timer.baseSeconds = Math.max(0, Number($("brewTime").value) || 0);
    renderTimer(false);
  }
};

// Nach dem Zurückwechseln sofort den echten Stand zeigen, statt auf den
// nächsten gedrosselten Intervallaufruf zu warten
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && timer.running) renderTimer();
});

function updateRatio() {
  const dose = Number($("brewDose").value || 0);
  const out = Number($("brewYield").value || 0);
  if (isGongfuForm()) {
    // Beim Tee rechnet man in Gramm Blatt pro 100 ml, nicht 1:x
    $("brewRatio").textContent = dose > 0 && out > 0
      ? t("gongfu.ratio", { g: (dose / out * 100).toFixed(1) }) : "";
    return;
  }
  $("brewRatio").textContent = dose > 0
    ? t("brews.ratio", { ratio: (out / dose).toFixed(1) })
    : "";
}
["brewDose", "brewYield"].forEach((id) => { $(id).oninput = updateRatio; });

$("brewIsDialIn").onchange = () => {
  $("brewRoundWrap").classList.toggle("hidden", !$("brewIsDialIn").checked);
};

const optionalNumber = (v) => (v === "" || v == null ? null : Number(v));

/* Aus dem inneren Ring des SCA-Aromarads - muss mit FLAVOR_NOTES in
   brewlog/db.py übereinstimmen. Der Server verwirft unbekannte Schlüssel. */
const FLAVOR_NOTES = ["BERRY", "CITRUS", "STONE_FRUIT", "TROPICAL", "DRIED_FRUIT",
                      "FLORAL", "CARAMEL", "CHOCOLATE", "NUTTY", "SPICE", "FERMENTED"];

/* ------------------------------------------------------------------
   Tippbare Bewertung

   Sterne, Punkte und Segmente statt Auswahllisten. Den Wert trägt jeweils
   ein verstecktes Feld; die Bedienelemente schreiben nur hinein und zeichnen
   sich danach neu. Wer das Feld von außen setzt - Zurücksetzen, Bearbeiten -
   ruft danach renderRatings() auf.

   Tippt man den gewählten Punkt noch einmal an, wird die Skala geleert,
   sofern sie das erlaubt (data-clear). Bei den Sternen nicht: eine Bewertung
   muss es geben.
   ------------------------------------------------------------------ */
function scaleValue(field) {
  return field.value === "" ? null : Number(field.value);
}

function buildScale(box) {
  const field = $(box.dataset.for);
  const star = box.dataset.kind === "star";
  const min = Number(box.dataset.min);
  const max = Number(box.dataset.max);
  box.replaceChildren();
  for (let v = min; v <= max; v++) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = star ? "scale-star" : "scale-dot";
    b.dataset.value = String(v);
    if (star) b.textContent = "★";
    b.onclick = () => {
      const clearable = box.dataset.clear !== undefined;
      field.value = clearable && scaleValue(field) === v ? box.dataset.clear : String(v);
      renderScale(box);
    };
    box.append(b);
  }
}

function renderScale(box) {
  const field = $(box.dataset.for);
  const val = scaleValue(field);
  const max = Number(box.dataset.max);
  box.querySelectorAll("button").forEach((b) => {
    const v = Number(b.dataset.value);
    b.classList.toggle("on", val !== null && v <= val);
    b.setAttribute("aria-pressed", String(val === v));
    b.setAttribute("aria-label", t("scale.of", { n: v, max }));
  });
  const out = document.querySelector(`[data-value-of="${box.dataset.for}"]`);
  if (out) out.textContent = t(["taste.none", "taste.some", "taste.clearly"][val || 0]);
}

function buildSegments(box) {
  const field = $(box.dataset.for);
  box.querySelectorAll("button").forEach((b) => {
    b.onclick = () => {
      // Erneutes Antippen hebt die Wahl auf - "nicht beurteilt" bleibt
      // erreichbar. Nicht bei data-required: die Zeit läuft immer ab irgendwo.
      const clear = field.value === b.dataset.value && box.dataset.required === undefined;
      field.value = clear ? "" : b.dataset.value;
      renderSegments(box);
    };
  });
}

function renderSegments(box) {
  const field = $(box.dataset.for);
  box.querySelectorAll("button").forEach((b) => {
    const on = field.value === b.dataset.value;
    b.classList.toggle("on", on);
    b.setAttribute("aria-pressed", String(on));
  });
}

function buildFlavorChips() {
  const box = $("brewFlavorChips");
  const field = $("brewFlavorNotes");
  box.replaceChildren();
  FLAVOR_NOTES.forEach((key) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip";
    b.dataset.value = key;
    b.textContent = t("flavor." + key);
    b.onclick = () => {
      const chosen = new Set(field.value ? field.value.split(",") : []);
      chosen.has(key) ? chosen.delete(key) : chosen.add(key);
      // Feste Reihenfolge, wie der Server sie auch speichert
      field.value = FLAVOR_NOTES.filter((k) => chosen.has(k)).join(",");
      renderFlavorChips();
    };
    box.append(b);
  });
}

function renderFlavorChips() {
  const chosen = new Set($("brewFlavorNotes").value.split(",").filter(Boolean));
  $("brewFlavorChips").querySelectorAll(".chip").forEach((b) => {
    const on = chosen.has(b.dataset.value);
    b.classList.toggle("on", on);
    b.setAttribute("aria-pressed", String(on));
  });
}

function renderRatings() {
  document.querySelectorAll("#brewForm .scale[data-for]").forEach(renderScale);
  document.querySelectorAll("#brewForm .segments[data-for]").forEach(renderSegments);
  renderFlavorChips();
}

function setupRatings() {
  document.querySelectorAll("#brewForm .scale[data-for]").forEach(buildScale);
  document.querySelectorAll("#brewForm .segments[data-for]").forEach(buildSegments);
  buildFlavorChips();
  renderRatings();
}
setupRatings();

/** Hinweis unter dem Mahlgrad, solange er leer ist.
 *
 *  Drei der vier 5-Sterne-Brews im Bestand hatten keinen nachvollziehbaren
 *  Mahlgrad - gerade die besten Shots ließen sich also nicht wiederholen.
 *  Bewusst nur ein Hinweis, keine Sperre: bei manchen Zubereitungen gibt es
 *  schlicht nichts einzutragen, und beim Tee schon gar nicht.
 */
function updateGrindHint() {
  const device = devices.find((d) => d.uuid === $("brewDevice").value);
  const missing = !$("brewGrind").value.trim();
  $("brewGrindHint").classList.toggle("hidden", !missing || isTea(device));
}
$("brewGrind").addEventListener("input", updateGrindHint);
$("brewDevice").addEventListener("change", updateGrindHint);

/** Übernimmt Werte aus einem Rezept, ohne bereits Eingetipptes zu überschreiben. */
$("brewRecipe").onchange = () => {
  const r = recipes.find((x) => x.uuid === $("brewRecipe").value);
  renderRecipePanel();
  if (!r) return;
  $("brewDose").value = r.doseGrams;
  $("brewYield").value = r.targetYieldGrams;
  $("brewTemp").value = r.waterTempCelsius;
  if (r.grindSetting) $("brewGrind").value = r.grindSetting;
  if (r.pressureBar != null) $("brewPressure").value = r.pressureBar;
  setDrink(r.drink || (r.isMilkDrink ? "MILK" : ""));
  if (r.deviceUuid) $("brewDevice").value = r.deviceUuid;
  updateRatio();
  updateGrindHint();
  updateEspressoFields();
};

/** Ob das Formular gerade einen Espresso beschreibt.
 *
 *  Ohne gewähltes Gerät auch: die meisten Brews sind Shots, und ein
 *  Umschalter, der erst nach der Gerätewahl auftaucht, wird übersehen.
 */
function isEspressoForm() {
  const device = devices.find((d) => d.uuid === $("brewDevice").value);
  return !device || device.category === "ESPRESSO";
}

/** Getränke mit Milch; muss zu MILK_DRINKS in brewlog/db.py passen.
 *  MILK heißt "mit Milch, ohne Angabe" - so stehen ältere Brews da. */
const MILK_DRINKS = new Set(["CORTADO", "PICCOLO", "FLAT_WHITE", "CAPPUCCINO",
  "LATTE", "ICED_LATTE", "MILK"]);

function drinkLabel(b) {
  if (b.drink) return t("drink." + b.drink);
  return b.withMilk ? t("brews.milk") : null;
}

function setDrink(drink, milkGrams) {
  $("brewDrink").value = drink || "";
  $("brewMilkGrams").value = milkGrams ?? "";
  updateMilkField();
}

function updateMilkField() {
  $("brewMilkWrap").classList.toggle("hidden", !MILK_DRINKS.has($("brewDrink").value));
}
$("brewDrink").addEventListener("change", updateMilkField);

/** Druck und Zeitbezug gibt es nur am Siebträger. */
function updateEspressoFields() {
  const espresso = isEspressoForm();
  $("brewPressureWrap").classList.toggle("hidden", !espresso);
  $("brewTimedFromToggle").classList.toggle("hidden", !espresso);
  // Feste Temperaturstufen aus dem Gear-Profil als Vorschläge anbieten
  const device = devices.find((d) => d.uuid === $("brewDevice").value);
  $("brewTempOptions").replaceChildren(...((device && device.tempOptions) || "")
    .split(",").filter(Boolean).map((v) => new Option(v + " °C", v)));
}
$("brewDevice").addEventListener("change", updateEspressoFields);

/* ------------------------------------------------------------------
   Gongfu: eine Tee-Sitzung mit vielen kurzen Aufgüssen

   Ein Brew ist die ganze Sitzung. Jeder Aufguss kommt mit seiner echten
   Zeit in eine Liste; die nächste Zielzeit schlägt die App vor - vom
   letzten Mal mit diesem Tee, sonst aus den Startwerten der Teesorte.
   Startwerte liefert der Server (/api/tea/presets, brewlog/tea.py).
   ------------------------------------------------------------------ */
let teaPresets = null;
async function loadTeaPresets() {
  if (teaPresets) return;
  try { teaPresets = (await api("/api/tea/presets")).presets || {}; } catch { teaPresets = {}; }
}

function isGongfuDevice(device) {
  return !!device && (device.kind === "TEA" || GONGFU_VESSELS.includes(device.category));
}
function isGongfuForm() {
  const device = devices.find((d) => d.uuid === $("brewDevice").value);
  if (device) return isGongfuDevice(device);
  return isTea(beans.find((b) => b.uuid === $("brewBean").value));
}
function parseInfusions(value) {
  if (!value) return [];
  if (Array.isArray(value)) return value;
  try { const list = JSON.parse(value); return Array.isArray(list) ? list : []; } catch { return []; }
}
function currentTeaKey() {
  const bean = beans.find((b) => b.uuid === $("brewBean").value);
  return isTea(bean) && bean.teaType ? bean.teaType : "TEA";
}
function currentTeaPreset() {
  return teaPresets ? (teaPresets[currentTeaKey()] || teaPresets.TEA || null) : null;
}

const gongfu = { list: [], previous: [], running: false, startedAt: null, tick: null, alerted: false };
let gongfuAudio = null;

function gongfuElapsed() {
  return gongfu.running ? Math.max(0, Math.floor((Date.now() - gongfu.startedAt) / 1000)) : 0;
}

/** Wie brewlog/tea.next_target: das letzte Mal geht vor, sonst Startwert
 *  und Zuschlag (ab dem vierten Aufguss anderthalbfach). */
function gongfuNextTarget() {
  const n = gongfu.list.length;
  if (gongfu.previous[n] && gongfu.previous[n].s) return { s: gongfu.previous[n].s, fromLast: true };
  const p = currentTeaPreset() || { firstS: 15, stepS: 5 };
  if (n === 0) return { s: p.firstS, fromLast: false };
  const step = n < 3 ? p.stepS : Math.round(p.stepS * 1.5);
  return { s: (Number(gongfu.list[n - 1].s) || 0) + step, fromLast: false };
}

function gongfuStop() {
  if (gongfu.tick) { clearInterval(gongfu.tick); gongfu.tick = null; }
  gongfu.running = false;
  gongfu.startedAt = null;
}

function gongfuBeep() {
  try {
    if (!gongfuAudio) return;
    const osc = gongfuAudio.createOscillator();
    const gain = gongfuAudio.createGain();
    osc.frequency.value = 880;
    gain.gain.setValueAtTime(0.2, gongfuAudio.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, gongfuAudio.currentTime + 0.4);
    osc.connect(gain).connect(gongfuAudio.destination);
    osc.start();
    osc.stop(gongfuAudio.currentTime + 0.4);
  } catch { /* ohne Ton geht es auch */ }
}

function gongfuPour() {
  if (!gongfu.running) return;
  gongfu.list.push({ s: Math.max(1, gongfuElapsed()) });
  gongfuStop();
  $("brewTime").value = gongfu.list[0].s;
  renderGongfuList();
  renderGongfuTimer();
}

$("gongfuStart").onclick = () => {
  if (gongfu.running) { gongfuPour(); return; }
  // Der Ton braucht eine Nutzer-Geste, also hier anlegen
  try {
    gongfuAudio = gongfuAudio || new (window.AudioContext || window.webkitAudioContext)();
    gongfuAudio.resume?.();
  } catch { gongfuAudio = null; }
  gongfu.running = true;
  gongfu.startedAt = Date.now();
  gongfu.alerted = false;
  gongfu.tick = setInterval(() => {
    renderGongfuTimer();
    if (!gongfu.alerted && gongfuElapsed() >= gongfuNextTarget().s) {
      gongfu.alerted = true;
      navigator.vibrate?.(200);
      gongfuBeep();
    }
  }, 250);
  renderGongfuTimer();
};

$("gongfuAdd").onclick = () => {
  if (gongfu.running) return;
  gongfu.list.push({ s: gongfuNextTarget().s });
  $("brewTime").value = gongfu.list[0].s;
  renderGongfuList();
  renderGongfuTimer();
};

document.addEventListener("visibilitychange", () => {
  if (!document.hidden && gongfu.running) renderGongfuTimer();
});

function renderGongfuTimer() {
  const n = gongfu.list.length;
  const target = gongfuNextTarget();
  const elapsed = gongfuElapsed();
  const display = $("gongfuDisplay");
  display.textContent = fmtDuration(gongfu.running ? elapsed : target.s);
  display.classList.toggle("idle", !gongfu.running);
  display.classList.toggle("due", gongfu.running && elapsed >= target.s);
  $("gongfuTimer").classList.toggle("running", gongfu.running);
  $("gongfuTarget").textContent = gongfu.running
    ? t("gongfu.targetRunning", { n: n + 1, target: fmtDuration(target.s) })
    : t(target.fromLast ? "gongfu.nextFromLast" : "gongfu.next", { n: n + 1, s: target.s });
  $("gongfuStart").textContent = gongfu.running ? t("gongfu.pour") : t("gongfu.start", { n: n + 1 });
  $("gongfuAdd").disabled = gongfu.running;
  $("gongfuHint").textContent = gongfu.running ? ""
    : t(n === 0 ? "gongfu.hintFirst" : "gongfu.hintNext");
}

function renderGongfuList() {
  const list = $("gongfuList");
  list.replaceChildren();
  gongfu.list.forEach((step, i) => {
    const li = el("li", "gongfu-step");
    li.append(el("span", "gongfu-n", `${i + 1}.`));
    const secs = el("input", "gongfu-secs");
    secs.type = "number";
    secs.min = "1";
    secs.inputMode = "numeric";
    secs.value = step.s;
    secs.setAttribute("aria-label", t("gongfu.seconds", { n: i + 1 }));
    secs.oninput = () => {
      step.s = Math.max(1, Number(secs.value) || 1);
      if (i === 0) $("brewTime").value = step.s;
      renderGongfuTimer();
    };
    li.append(secs, el("span", "muted", "s"));
    const note = el("input", "gongfu-note");
    note.value = step.note || "";
    note.maxLength = 200;
    note.placeholder = t("gongfu.notePlaceholder");
    note.setAttribute("aria-label", t("gongfu.note", { n: i + 1 }));
    note.oninput = () => { step.note = note.value; };
    li.append(note);
    [[1, "👍", "gongfu.good"], [-1, "👎", "gongfu.bad"]].forEach(([value, icon, label]) => {
      const b = el("button", "gongfu-thumb" + (step.thumb === value ? " on" : ""), icon);
      b.type = "button";
      b.setAttribute("aria-label", t(label));
      b.setAttribute("aria-pressed", String(step.thumb === value));
      b.onclick = () => {
        step.thumb = step.thumb === value ? undefined : value;
        renderGongfuList();
      };
      li.append(b);
    });
    const rm = el("button", "gongfu-remove", "×");
    rm.type = "button";
    rm.setAttribute("aria-label", t("gongfu.remove", { n: i + 1 }));
    rm.onclick = () => {
      gongfu.list.splice(i, 1);
      if (gongfu.list[0]) $("brewTime").value = gongfu.list[0].s;
      renderGongfuList();
      renderGongfuTimer();
    };
    li.append(rm);
    list.append(li);
  });
}

function renderGongfuPreset() {
  const p = currentTeaPreset();
  const box = $("gongfuPreset");
  if (!p) { box.textContent = ""; return; }
  const lang = currentLang() === "en" ? "en" : "de";
  box.textContent = t("gongfu.preset", {
    type: t(currentTeaKey() === "TEA" ? "gongfu.anyTea" : "tea." + currentTeaKey()),
    ratio: `${p.ratioRange[0]}–${p.ratioRange[1]}`,
    temp: `${p.tempRange[0]}–${p.tempRange[1]}`,
    first: p.firstS, step: p.stepS,
    rinse: t(p.rinse ? "gongfu.rinseYes" : "gongfu.rinseNo"),
  }) + (p.tip && p.tip[lang] ? " " + p.tip[lang] : "");
}

/** Beschriftung samt i18n-Schlüssel tauschen, damit ein Sprachwechsel sie
 *  nicht zurücksetzt. */
function relabel(input, key) {
  const span = input.closest("label").querySelector("span[data-i18n]");
  if (!span) return;
  span.dataset.i18n = key;
  span.textContent = t(key);
}

/** Startwerte der Teesorte ins Formular: Blattmenge aus dem Gefäßvolumen. */
function applyTeaPreset() {
  if (!isGongfuForm()) return;
  const p = currentTeaPreset();
  if (!p) return;
  const device = devices.find((d) => d.uuid === $("brewDevice").value);
  const volume = (device && device.volumeMl) || 100;
  $("brewYield").value = volume;
  $("brewDose").value = Math.round(p.ratio * volume / 10) / 10;
  $("brewTemp").value = p.temp;
  $("brewTime").value = p.firstS;
  $("brewRinses").value = String(p.rinse);
  renderRatings();
  updateRatio();
  renderGongfuTimer();
}

/** Gerät oder Tee gewechselt: Felder umschalten, letzte Sitzung als
 *  Vorbild holen, bei einem neuen Brew ohne Vorgeschichte Startwerte setzen. */
function gongfuContextChanged(applyPreset) {
  const gong = isGongfuForm();
  $("brewGongfu").classList.toggle("hidden", !gong);
  document.querySelector("#brewForm .timer").classList.toggle("hidden", gong);
  [$("brewTime"), $("brewGrind"), $("brewDrink")].forEach((f) =>
    f.closest("label").classList.toggle("hidden", gong));
  relabel($("brewDose"), gong ? "gongfu.leaf" : "brews.dose");
  relabel($("brewYield"), gong ? "gongfu.water" : "brews.yield");
  const editing = !!$("brewUuid").value;
  const beanUuid = $("brewBean").value || null;
  const deviceUuid = $("brewDevice").value || null;
  const last = editing ? null : lastMatchingBrew(beanUuid, deviceUuid);
  gongfu.previous = last ? parseInfusions(last.infusions) : [];
  if (applyPreset && gong && !editing && !brewValuesTouched && !last) applyTeaPreset();
  if (gong) {
    renderGongfuPreset();
    renderGongfuList();
    renderGongfuTimer();
  } else {
    gongfuStop();
  }
  updateRatio();
}

function gongfuReset(list) {
  gongfuStop();
  gongfu.list = list.map((step) => ({ ...step }));
  gongfuContextChanged(false);
}

/** Was die Sitzung zum Speichern beiträgt. Beim Kaffee bleibt es leer. */
function gongfuFormData() {
  if (!isGongfuForm()) return { infusions: "", rinses: 0 };
  gongfuPour();  // läuft noch ein Aufguss, zählt er mit
  const list = gongfu.list.filter((step) => step.s > 0).map((step) => {
    const out = { s: step.s };
    if (step.note && step.note.trim()) out.note = step.note.trim();
    if (step.thumb) out.thumb = step.thumb;
    return out;
  });
  const out = {
    infusions: list,
    rinses: Number($("brewRinses").value || 0),
    grindSetting: "", pressureBar: null, timedFrom: null,
    drink: "", withMilk: 0, milkGrams: null,
  };
  if (list.length) out.brewTimeSeconds = list[0].s;
  return out;
}

/** Aufgüsse in der Detailansicht eines Brews. */
function gongfuDetail(b) {
  const list = parseInfusions(b.infusions);
  if (!list.length && !b.rinses) return [];
  const out = [el("h3", null, t("gongfu.title"))];
  if (b.rinses) out.push(el("p", "muted", t("gongfu.rinsedTimes", { n: b.rinses })));
  if (list.length) {
    const ol = el("ol", "gongfu-detail");
    list.forEach((step) => {
      const li = el("li");
      li.append(el("span", "step-time", `${step.s} s`));
      const extra = [step.note, step.thumb === 1 ? "👍" : step.thumb === -1 ? "👎" : null]
        .filter(Boolean).join(" ");
      if (extra) li.append(el("span", null, extra));
      ol.append(li);
    });
    out.push(ol);
  }
  return out;
}

$("brewDevice").addEventListener("change", () => gongfuContextChanged(true));
$("brewBean").addEventListener("change", () => gongfuContextChanged(true));

/* ------------------------------------------------------------------
   Rezept im Brew-Formular

   Wer nach Rezept brüht, will den Ablauf sehen, ohne das Formular zu
   verlassen. Der Knopf neben der Auswahl klappt ihn auf; läuft der Timer,
   ist der Schritt hervorgehoben, in dem man gerade steckt.
   ------------------------------------------------------------------ */
let recipePanelOpen = false;

function selectedRecipe() {
  return recipes.find((x) => x.uuid === $("brewRecipe").value) || null;
}

function renderRecipePanel() {
  const r = selectedRecipe();
  const toggle = $("brewRecipeToggle");
  const panel = $("brewRecipePanel");
  toggle.classList.toggle("hidden", !r);
  if (!r) recipePanelOpen = false;
  toggle.textContent = t(recipePanelOpen ? "brews.hideRecipe" : "brews.showRecipe");
  toggle.setAttribute("aria-expanded", String(recipePanelOpen));
  panel.classList.toggle("hidden", !recipePanelOpen);
  panel.replaceChildren();
  if (!r || !recipePanelOpen) return;

  const ratio = r.doseGrams > 0 ? (r.targetYieldGrams / r.doseGrams).toFixed(1) : null;
  const facts = [`${fmtG(r.doseGrams)} → ${fmtG(r.targetYieldGrams)} g`
    + (ratio ? ` (1:${ratio})` : ""), `${fmtG(r.waterTempCelsius)} °C`];
  if (r.grindSetting) facts.push(`${t("brews.grind")} ${r.grindSetting}`);
  if (r.pressureBar != null && isEspressoForm()) facts.push(`${fmtG(r.pressureBar)} bar`);
  panel.append(el("p", "recipe-panel-facts", facts.join(" · ")));

  if (r.steps?.length) {
    const ol = el("ol", "recipe-steps");
    [...r.steps]
      .sort((a, b) => (a.timeOffsetSeconds || 0) - (b.timeOffsetSeconds || 0))
      .forEach((step) => {
        const li = el("li");
        li.dataset.at = step.timeOffsetSeconds || 0;
        li.append(el("span", "step-time", fmtDuration(step.timeOffsetSeconds || 0)));
        li.append(el("span", null, step.instruction));
        if (step.waterAmountGrams != null) li.append(el("span", "step-water", `${fmtG(step.waterAmountGrams)} g`));
        ol.append(li);
      });
    panel.append(ol);
  } else {
    panel.append(el("p", "muted", t("brews.recipeNoSteps")));
  }
  if (r.notes) panel.append(el("p", "detail-notes", r.notes));
  highlightRecipeStep(timerElapsed());
}

/** Markiert den letzten Schritt, dessen Zeitpunkt erreicht ist. */
function highlightRecipeStep(seconds) {
  if (!recipePanelOpen) return;
  const items = [...$("brewRecipePanel").querySelectorAll("li[data-at]")];
  let current = null;
  if (timer.running || seconds > 0) {
    items.forEach((li) => { if (Number(li.dataset.at) <= seconds) current = li; });
  }
  items.forEach((li) => {
    const on = li === current;
    li.classList.toggle("current", on);
    if (on) li.setAttribute("aria-current", "step");
    else li.removeAttribute("aria-current");
  });
}

$("brewRecipeToggle").onclick = () => {
  recipePanelOpen = !recipePanelOpen;
  renderRecipePanel();
};

function resetBrewForm(prefill = {}) {
  $("brewUuid").value = "";
  brewValuesTouched = false;
  $("brewMore").open = false;
  $("brewSheetTitle").textContent = t("brews.new");
  fillSelect($("brewBean"), beans, { empty: t("brews.noBean") });
  fillSelect($("brewDevice"), brewers(), { empty: t("brews.noDevice") });
  fillSelect($("brewRecipe"), recipes.filter((r) =>
    r.status !== "DISCARDED" || r.uuid === prefill.recipeUuid), { empty: t("brews.noRecipe") });
  $("brewBean").value = prefill.beanUuid || "";
  $("brewDevice").value = prefill.deviceUuid || "";
  $("brewRecipe").value = prefill.recipeUuid || "";
  $("brewDate").value = msToLocalInput(Date.now());
  $("brewDose").value = prefill.doseGrams ?? 18;
  $("brewYield").value = prefill.yieldGrams ?? 36;
  $("brewTime").value = prefill.brewTimeSeconds ?? 28;
  $("brewTemp").value = prefill.waterTempCelsius ?? 93;
  $("brewGrind").value = prefill.grindSetting ?? "";
  $("brewTds").value = "";
  $("brewPressure").value = prefill.pressureBar ?? "";
  $("brewTimedFrom").value = prefill.timedFrom || defaultTimedFrom();
  setDrink(prefill.drink || (prefill.withMilk ? "MILK" : ""), prefill.milkGrams);
  $("brewRating").value = "3";
  $("brewSourness").value = "0";
  $("brewBitterness").value = "0";
  // Keine Vorauswahl: wer nichts antippt, hat nichts beurteilt
  $("brewStrength").value = "";
  $("brewAcidity").value = "";
  $("brewSweetness").value = "";
  $("brewFlavorNotes").value = "";
  $("brewDescribe").open = false;
  $("brewNotes").value = "";
  $("brewIsDialIn").checked = !!prefill.isDialIn;
  $("brewRound").value = prefill.dialInRound ?? 1;
  $("brewRoundWrap").classList.toggle("hidden", !$("brewIsDialIn").checked);
  $("brewRinses").value = String(prefill.rinses ?? 0);
  gongfuReset([]);
  timerSet($("brewTime").value);
  updateRatio();
  updateGrindHint();
  updateEspressoFields();
  renderRatings();
  // Kommt man über "Damit brühen", ist das Rezept der Anlass - gleich zeigen
  recipePanelOpen = !!prefill.recipeUuid && !!prefill.showRecipe;
  renderRecipePanel();
}

/** Die Auswahllisten füllen sich sonst erst, wenn die jeweilige Ansicht offen
    war. Von der Startseite aus stünde im Formular sonst "keine Bohnen". */
async function ensureLists() {
  const pending = [];
  if (!beans.length) pending.push(api("/api/beans").then((r) => (beans = r)));
  if (!devices.length) pending.push(api("/api/devices").then((r) => (devices = r)));
  if (!recipes.length) pending.push(api("/api/recipes").then((r) => (recipes = r)));
  if (!teaPresets) pending.push(loadTeaPresets());
  if (!allBrews.length) pending.push(api("/api/brews").then((r) => {
    allBrews = [...r].sort((a, b) => b.dateEpochMillis - a.dateEpochMillis);
  }));
  if (pending.length) await Promise.all(pending);
}

/* ------------------------------------------------------------------
   Vorbelegung neuer Brews

   Die meisten Brews wiederholen den letzten mit derselben Bohne am
   selben Gerät, oft mit einem Klick Unterschied am Mahlwerk. Vorher standen
   feste 18 g / 36 g / 28 s im Formular und Bohne und Gerät waren leer -
   nach einem V60 also Espresso-Werte und nichts ausgewählt.
   ------------------------------------------------------------------ */
const REPEAT_FIELDS = ["doseGrams", "yieldGrams", "brewTimeSeconds", "waterTempCelsius",
  "grindSetting", "pressureBar", "timedFrom", "rinses"];
// Milch bewusst nicht: ob der nächste Shot ein Cappuccino wird, sagt der
// letzte nicht voraus. Das übernimmt nur ein gewähltes Rezept.

/** Der jüngste Brew, der zu Bohne und Gerät passt; fehlt eins, zählt das andere. */
function lastMatchingBrew(beanUuid, deviceUuid) {
  const matches = (b) =>
    (!beanUuid || b.beanUuid === beanUuid) && (!deviceUuid || b.deviceUuid === deviceUuid);
  return allBrews.find(matches) || null;
}

function repeatValues(brew) {
  if (!brew) return {};
  return Object.fromEntries(REPEAT_FIELDS.map((k) => [k, brew[k]]));
}

/** Ob seit dem Öffnen eine der übernommenen Zahlen von Hand geändert wurde. */
let brewValuesTouched = false;
["brewDose", "brewYield", "brewTime", "brewTemp", "brewGrind", "brewPressure"].forEach((id) =>
  $(id).addEventListener("input", () => { brewValuesTouched = true; }));

/** Neue Bohne oder neues Gerät gewählt: deren letzte Werte nachziehen,
    solange noch nichts von Hand eingetippt ist. */
function refillFromLastBrew(e) {
  if ($("brewUuid").value || brewValuesTouched) return;
  let last = lastMatchingBrew($("brewBean").value, $("brewDevice").value);
  // Neue Bohne, die an diesem Gerät noch nie lief: dann ihr letztes Gerät.
  // Sonst stünden V60-Werte unter einer Espressobohne oder umgekehrt.
  if (!last && e?.target?.id === "brewBean" && $("brewBean").value) {
    last = lastMatchingBrew($("brewBean").value, null);
    if (last && devices.some((d) => d.uuid === last.deviceUuid)) {
      $("brewDevice").value = last.deviceUuid;
    }
  }
  if (!last) return;
  const v = repeatValues(last);
  $("brewDose").value = v.doseGrams;
  $("brewYield").value = v.yieldGrams;
  $("brewTime").value = v.brewTimeSeconds;
  $("brewTemp").value = v.waterTempCelsius;
  $("brewGrind").value = v.grindSetting || "";
  $("brewPressure").value = v.pressureBar ?? "";
  if (v.timedFrom) $("brewTimedFrom").value = v.timedFrom;
  timerSet($("brewTime").value);
  updateRatio();
  updateGrindHint();
  updateEspressoFields();
  renderRatings();
}
$("brewBean").addEventListener("change", refillFromLastBrew);
$("brewDevice").addEventListener("change", refillFromLastBrew);

async function openBrewForm(prefill = {}) {
  await guard(ensureLists);
  // Ohne Vorgabe: Bohne und Gerät des letzten Brews. Mit Vorgabe nur einer
  // Bohne (z. B. "Damit brühen"): das Gerät, an dem sie zuletzt lief.
  const latest = allBrews[0];
  let beanUuid = prefill.beanUuid
    ?? (prefill.deviceUuid ? lastMatchingBrew(null, prefill.deviceUuid)?.beanUuid : latest?.beanUuid);
  let deviceUuid = prefill.deviceUuid
    ?? (beanUuid ? lastMatchingBrew(beanUuid, null)?.deviceUuid : latest?.deviceUuid);
  // Ganz am Anfang gibt es keinen letzten Brew. Steht nur eine Sorte und ein
  // Gerät zur Wahl, ist die Frage schon beantwortet.
  const only = (list) => (list.length === 1 ? list[0].uuid : undefined);
  if (!latest && !beanUuid && !prefill.beanUuid) {
    beanUuid = only(beans.filter((b) => !b.isArchived));
  }
  if (!latest && !deviceUuid) deviceUuid = only(brewers());
  // Werte aus einem Vorschlag (Dial-In) gehen den alten vor
  const merged = {
    ...repeatValues(lastMatchingBrew(beanUuid, deviceUuid)),
    ...prefill,
    beanUuid: beanUuid || "",
    deviceUuid: deviceUuid || "",
  };
  // Eine Bohne, die es nicht mehr gibt, bliebe sonst unsichtbar ausgewählt
  if (!beans.some((b) => b.uuid === merged.beanUuid)) merged.beanUuid = "";
  if (!devices.some((d) => d.uuid === merged.deviceUuid)) merged.deviceUuid = "";
  resetBrewForm(merged);
  // Erster Tee an diesem Gefäß: Startwerte der Teesorte statt Kaffeewerten
  if (!lastMatchingBrew(merged.beanUuid, merged.deviceUuid) && prefill.doseGrams === undefined) {
    applyTeaPreset();
  }
  showSheet("brewSheet");
}

$("newBrewBtn").onclick = () => openBrewForm();
$("brewCancel").onclick = () => { timerStop(); gongfuStop(); hideSheet(); };

$("brewForm").onsubmit = async (e) => {
  e.preventDefault();
  const data = brewFormData();
  const uuid = $("brewUuid").value;
  const ok = await guard(async () => {
    if (uuid) await api("/api/brews/" + uuid, { method: "PUT", body: JSON.stringify(data) });
    else await api("/api/brews", { method: "POST", body: JSON.stringify(data) });
  }, t(uuid ? "brews.saved" : "brews.created"));
  if (!ok) return;
  timerStop();
  gongfuStop();
  hideSheet();
  await refreshAll();
};

function editBrew(b) {
  resetBrewForm();
  $("brewUuid").value = b.uuid;
  $("brewSheetTitle").textContent = t("brews.edit");
  $("brewBean").value = b.beanUuid || "";
  $("brewDevice").value = b.deviceUuid || "";
  // Ein alter Brew mit einem inzwischen verworfenen Rezept behält es
  if (b.recipeUuid && ![...$("brewRecipe").options].some((o) => o.value === b.recipeUuid)) {
    fillSelect($("brewRecipe"), recipes, { empty: t("brews.noRecipe") });
  }
  $("brewRecipe").value = b.recipeUuid || "";
  $("brewDate").value = msToLocalInput(b.dateEpochMillis);
  $("brewDose").value = b.doseGrams;
  $("brewYield").value = b.yieldGrams;
  $("brewTime").value = b.brewTimeSeconds;
  $("brewTemp").value = b.waterTempCelsius;
  $("brewGrind").value = b.grindSetting || "";
  $("brewTds").value = b.tds ?? "";
  $("brewPressure").value = b.pressureBar ?? "";
  // Beim Bearbeiten zählt oft gerade das Datum - und Gemessenes soll man sehen
  $("brewMore").open = true;
  // Ältere Brews haben keinen eigenen Bezug - es galt die Einstellung
  $("brewTimedFrom").value = b.timedFrom || defaultTimedFrom();
  setDrink(b.drink || (b.withMilk ? "MILK" : ""), b.milkGrams);
  $("brewRating").value = String(b.rating);
  $("brewSourness").value = String(b.sourness);
  $("brewBitterness").value = String(b.bitterness);
  $("brewStrength").value = b.strength == null ? "" : String(b.strength);
  $("brewAcidity").value = b.acidity == null ? "" : String(b.acidity);
  $("brewSweetness").value = b.sweetness == null ? "" : String(b.sweetness);
  $("brewFlavorNotes").value = b.flavorNotes || "";
  // Wer schon beschrieben hat, soll es beim Bearbeiten auch sehen
  $("brewDescribe").open = b.acidity != null || b.sweetness != null || !!b.flavorNotes;
  $("brewNotes").value = b.notes || "";
  $("brewIsDialIn").checked = !!b.isDialIn;
  $("brewRound").value = b.dialInRound || 1;
  $("brewRoundWrap").classList.toggle("hidden", !b.isDialIn);
  $("brewRinses").value = String(b.rinses || 0);
  gongfuReset(parseInfusions(b.infusions));
  timerSet(b.brewTimeSeconds);
  updateRatio();
  updateGrindHint();
  updateEspressoFields();
  renderRatings();
  recipePanelOpen = false;
  renderRecipePanel();
  showSheet("brewSheet");
}

/* ------------------------------------------------------------------
   Detailansicht

   Ein Antippen zeigt den Brew zusammengefasst; Bearbeiten und Löschen
   kommen erst danach. Wer nur nachsehen will, mit welchem Mahlgrad der
   gute Shot lief, landet so nicht mitten in einem Formular - und tippt
   auch nicht aus Versehen auf Löschen.
   ------------------------------------------------------------------ */
let detailBrew = null;

function fact(caption, value, hint) {
  const box = el("div", "fact");
  box.append(el("div", "fact-label", caption));
  box.append(el("div", "fact-value", value));
  if (hint) box.append(el("div", "fact-hint", hint));
  return box;
}

function showBrewDetail(b) {
  detailBrew = b;
  const bean = beans.find((x) => x.uuid === b.beanUuid);
  const device = devices.find((x) => x.uuid === b.deviceUuid);
  const recipe = recipes.find((x) => x.uuid === b.recipeUuid);
  const espresso = !device || device.category === "ESPRESSO";
  const body = $("brewDetailBody");
  body.replaceChildren();

  $("brewDetailTitle").textContent = bean?.name || b.beanName || t("brews.unknownBean");
  body.append(el("p", "muted", [fmtDateTime(b.dateEpochMillis),
    device?.name || b.deviceName, recipe?.name].filter(Boolean).join(" · ")));

  const badges = el("div", "detail-badges");
  badges.append(starBadge(b.rating));
  if (drinkLabel(b)) {
    badges.append(badge(drinkLabel(b) + (b.milkGrams
      ? " · " + t("brews.milkAmount", { grams: fmtG(b.milkGrams) }) : ""), "info"));
  }
  if (b.isDialIn) badges.append(badge("Dial-In #" + b.dialInRound, "accent"));
  body.append(badges);

  // Die Zahlen, mit denen man den Shot wiederholt
  const facts = el("div", "facts");
  const ratio = b.doseGrams > 0 ? (b.yieldGrams / b.doseGrams).toFixed(1) : null;
  if (isGongfuDevice(device)) {
    facts.append(fact(t("gongfu.leafWater"), `${fmtG(b.doseGrams)} g · ${fmtG(b.yieldGrams)} ml`,
      b.yieldGrams > 0 ? t("gongfu.ratio", { g: (b.doseGrams / b.yieldGrams * 100).toFixed(1) }) : null));
  } else {
    facts.append(fact(t("brews.dose2yield"),
      `${fmtG(b.doseGrams)} → ${fmtG(b.yieldGrams)} g`, ratio ? `1:${ratio}` : null));
  }
  const timedFrom = b.timedFrom || defaultTimedFrom();
  // Bei einer Gongfu-Sitzung stehen die Zeiten unten in der Aufgussliste
  if (!isGongfuDevice(device) || !parseInfusions(b.infusions).length) {
    facts.append(fact(t("detail.time"), fmtDuration(b.brewTimeSeconds),
      espresso ? t(timedFrom === "PUMP" ? "brews.timedFromPump" : "brews.timedFromDrops") : null));
  }
  // Gramm pro Sekunde - so lassen sich Rezepte wie Big Sur vergleichen,
  // auch wenn die Uhr mal ab Pumpe, mal ab Tropfen lief
  if (espresso && b.brewTimeSeconds > 0) {
    facts.append(fact(t("brews.flow"),
      `${(b.yieldGrams / b.brewTimeSeconds).toFixed(1)} g/s`));
  }
  facts.append(fact(t("detail.temp"), `${fmtG(b.waterTempCelsius)} °C`));
  if (b.grindSetting) facts.append(fact(t("brews.grind"), b.grindSetting));
  if (b.pressureBar != null) facts.append(fact(t("detail.pressure"), `${fmtG(b.pressureBar)} bar`));
  if (b.tds != null) facts.append(fact(t("brews.tds"), `${b.tds} %`));
  body.append(facts);
  gongfuDetail(b).forEach((n) => body.append(n));

  // Geschmack: nur, was auch beurteilt wurde
  const taste = [];
  if (b.acidity != null) taste.push(`${t("brews.acidity")} ${t("brews.scaleOf5", { v: b.acidity })}`);
  if (b.sweetness != null) taste.push(`${t("brews.sweetness")} ${t("brews.scaleOf5", { v: b.sweetness })}`);
  if (b.strength != null) {
    taste.push(`${t("brews.strength")}: ${t(["taste.watery", "taste.fits", "taste.bold"][b.strength + 1])}`);
  }
  if (b.sourness > 0) taste.push(`${t("brews.tooSour")}: ${t(["taste.none", "taste.some", "taste.clearly"][b.sourness])}`);
  if (b.bitterness > 0) taste.push(`${t("brews.tooBitter")}: ${t(["taste.none", "taste.some", "taste.clearly"][b.bitterness])}`);
  body.append(el("h3", null, t("brews.taste")));
  body.append(el("p", taste.length ? null : "muted", taste.length ? taste.join(" · ") : t("brews.noTaste")));
  if (b.flavorNotes) {
    const chips = el("div", "note-chips");
    b.flavorNotes.split(",").forEach((k) => chips.append(el("span", "note-chip", t("flavor." + k))));
    body.append(chips);
  }

  if (b.notes) {
    body.append(el("h3", null, t("brews.notes")));
    body.append(el("p", "detail-notes", b.notes));
  }

  showSheet("brewDetailSheet");
}

$("brewDetailClose").onclick = hideSheet;
$("brewDetailEdit").onclick = () => {
  if (detailBrew) editBrew(detailBrew);
};
$("brewDetailDelete").onclick = async () => {
  if (!detailBrew || !confirm(t("brews.confirmDelete"))) return;
  const uuid = detailBrew.uuid;
  if (await guard(() => api("/api/brews/" + uuid, { method: "DELETE" }), t("brews.deleted"))) {
    hideSheet();
    await refreshAll();
  }
};

async function loadBrews() {
  const brews = await api("/api/brews");
  allBrews = [...brews].sort((a, b) => b.dateEpochMillis - a.dateEpochMillis);
  const beanName = Object.fromEntries(beans.map((b) => [b.uuid, b.name]));
  const devName = Object.fromEntries(devices.map((d) => [d.uuid, d.name]));
  const list = $("brewList");
  list.replaceChildren();

  if (!brews.length) {
    list.append(el("p", "muted", t("brews.empty")));
    return;
  }

  brews.forEach((b) => {
    const item = el("div", "item");
    const main = el("div", "main");
    main.append(el("div", "title", beanName[b.beanUuid] || t("brews.unknownBean")));
    const ratio = b.doseGrams > 0 ? (b.yieldGrams / b.doseGrams).toFixed(1) : "–";
    const steps = parseInfusions(b.infusions);
    const facts = [devName[b.deviceUuid] || "–",
      steps.length
        ? `${fmtG(b.doseGrams)} g · ${Math.round(b.yieldGrams)} ml`
        : `${fmtG(b.doseGrams)} g → ${Math.round(b.yieldGrams)} g (1:${ratio})`,
      steps.length ? t("gongfu.count", { n: steps.length }) : fmtDuration(b.brewTimeSeconds)];
    if (b.pressureBar != null) facts.push(`${fmtG(b.pressureBar)} bar`);
    main.append(el("div", "sub", facts.join(" · ")));
    main.append(el("div", "sub", fmtDateTime(b.dateEpochMillis)));
    if (b.notes) main.append(el("div", "sub", b.notes));
    if (b.flavorNotes) {
      const notes = el("div", "note-chips");
      b.flavorNotes.split(",").forEach((k) => notes.append(el("span", "note-chip", t("flavor." + k))));
      main.append(notes);
    }
    item.append(main);

    item.append(starBadge(b.rating));
    if (drinkLabel(b)) item.append(badge(drinkLabel(b), "info"));
    if (b.isDialIn) item.append(badge("Dial-In #" + b.dialInRound, "accent"));

    makeTappable(item, () => showBrewDetail(b));
    list.append(item);
  });
}

// ---------------------------------------------------------------- Bohnen

function beanFormData() {
  return {
    name: $("beanName").value.trim(),
    roaster: $("beanRoaster").value.trim(),
    origin: $("beanOrigin").value.trim(),
    variety: $("beanVariety").value.trim(),
    kind: $("beanKind").value,
    teaType: $("beanKind").value === "TEA" ? $("beanTeaType").value : null,
    process: $("beanProcess").value,
    roastLevel: $("beanRoastLevel").value,
    roastDateEpochDay: dateToDay($("beanRoastDate").value),
    weightGrams: Number($("beanWeight").value || 0),
    remainingGrams: Number($("beanRemaining").value || 0),
    price: $("beanPrice").value === "" ? null : Number($("beanPrice").value),
    notes: $("beanNotes").value.trim(),
    isArchived: $("beanArchived").checked ? 1 : 0,
  };
}

function resetBeanForm() {
  $("beanUuid").value = "";
  ["beanName", "beanRoaster", "beanOrigin", "beanVariety", "beanPrice", "beanNotes", "beanRoastDate"]
    .forEach((id) => ($(id).value = ""));
  $("beanProcess").value = "WASHED";
  $("beanRoastLevel").value = "MEDIUM";
  // Neue Einträge folgen dem, was überwiegend geführt wird
  $("beanKind").value = defaultKind();
  $("beanTeaType").value = "GREEN";
  $("beanWeight").value = 250;
  $("beanRemaining").value = 250;
  $("beanArchived").checked = false;
  applyKindToBeanForm();
}

/** Blendet die Felder um, die nur für eine der beiden Arten gelten.
 *
 *  Röstgrad und Aufbereitung sind Kaffeebegriffe, die Teesorte umgekehrt. Das
 *  Röstdatum bleibt dasselbe Feld - bei Tee ist es das Erntedatum und heißt
 *  nur anders. */
function applyKindToBeanForm() {
  const tea = $("beanKind").value === "TEA";
  $("beanTeaTypeWrap").classList.toggle("hidden", !tea);
  $("beanProcessWrap").classList.toggle("hidden", tea);
  $("beanRoastLevelWrap").classList.toggle("hidden", tea);
  $("beanRoastDateLabel").textContent = t(tea ? "beans.harvestDate" : "beans.roastDate");
  $("beanRoasterLabel").textContent = t(tea ? "beans.vendor" : "beans.roaster");
}

$("beanKind").onchange = applyKindToBeanForm;

$("newBeanBtn").onclick = () => {
  resetBeanForm();
  openFormDialog("bean", false, "beanName", inventoryNewLabel());
};
$("beanCancel").onclick = hideSheet;
$("beanDialogClose").onclick = hideSheet;

$("beanForm").onsubmit = async (e) => {
  e.preventDefault();
  const data = beanFormData();
  if (!data.name) return;
  const uuid = $("beanUuid").value;
  const ok = await guard(async () => {
    if (uuid) await api("/api/beans/" + uuid, { method: "PUT", body: JSON.stringify(data) });
    else await api("/api/beans", { method: "POST", body: JSON.stringify(data) });
  }, t(uuid ? "beans.saved" : "beans.created"));
  if (!ok) return;

  if (uuid) {
    hideSheet();
  } else {
    resetBeanForm();
    $("beanDialogTitle").textContent = inventoryNewLabel();
    $("beanName").focus();          // direkt weitertippen
  }
  await refreshAll();
};

function editBean(b) {
  $("beanUuid").value = b.uuid;
  $("beanName").value = b.name;
  $("beanRoaster").value = b.roaster || "";
  $("beanOrigin").value = b.origin || "";
  $("beanVariety").value = b.variety || "";
  $("beanKind").value = b.kind || "COFFEE";
  $("beanTeaType").value = b.teaType || "GREEN";
  applyKindToBeanForm();
  $("beanProcess").value = b.process || "WASHED";
  $("beanRoastLevel").value = b.roastLevel || "MEDIUM";
  $("beanRoastDate").value = dayToDate(b.roastDateEpochDay);
  $("beanWeight").value = b.weightGrams;
  $("beanRemaining").value = b.remainingGrams;
  $("beanPrice").value = b.price ?? "";
  $("beanNotes").value = b.notes || "";
  $("beanArchived").checked = !!b.isArchived;
  // Beim Ändern steht fest, was es ist - da darf die Überschrift konkret sein
  openFormDialog("bean", true, "beanName",
                 t(isTea(b) ? "beans.editTea" : "beans.edit"));
}

async function showBeanDetail(bean) {
  const box = $("beanDetail");
  const allBrews = await api("/api/brews");
  const own = allBrews.filter((b) => b.beanUuid === bean.uuid);
  const devName = Object.fromEntries(devices.map((d) => [d.uuid, d.name]));

  box.replaceChildren();
  const head = el("div", "toolbar");
  head.append(el("h3", null, bean.name));
  const close = el("button", null, t("common.close"));
  close.onclick = () => box.classList.add("hidden");
  head.append(close);
  box.append(head);

  const meta = [bean.roaster, bean.origin, bean.variety,
    label("process", bean.process), label("roast", bean.roastLevel)]
    .filter(Boolean).join(" · ");
  if (meta) box.append(el("p", "muted", meta));
  box.append(el("p", "muted",
    t("beans.stock", { remaining: fmtG(bean.remainingGrams), total: fmtG(bean.weightGrams) }) +
    (bean.price ? ` · ${Number(bean.price).toFixed(2)} €` : "")));
  if (bean.notes) box.append(el("p", null, bean.notes));

  box.append(el("h3", null, t("beans.brewsWith", { count: own.length })));
  if (!own.length) {
    box.append(el("p", "muted", t("beans.noBrews")));
  } else {
    const avg = own.reduce((s, b) => s + b.rating, 0) / own.length;
    box.append(el("p", "muted", t("beans.avgRating", { value: avg.toFixed(1) })));
    own.forEach((b) => {
      const row = el("div", "item");
      const m = el("div", "main");
      const ratio = b.doseGrams > 0 ? (b.yieldGrams / b.doseGrams).toFixed(1) : "–";
      m.append(el("div", "title", fmtDateTime(b.dateEpochMillis)));
      m.append(el("div", "sub",
        `${devName[b.deviceUuid] || "–"} · ${fmtG(b.doseGrams)} g → ${Math.round(b.yieldGrams)} g (1:${ratio}) · ${fmtDuration(b.brewTimeSeconds)}`));
      row.append(m);
      row.append(starBadge(b.rating));
      makeTappable(row, () => showBrewDetail(b));
      box.append(row);
    });
  }

  box.classList.remove("hidden");
  box.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function loadBeans() {
  beans = await api("/api/beans");
  // Erst jetzt steht fest, ob Kaffee, Tee oder beides geführt wird
  applyInventoryMode();
  const list = $("beanList");
  list.replaceChildren();

  if (!beans.length) {
    list.append(el("p", "muted", t("beans.empty")));
    return;
  }

  beans.forEach((b) => {
    const item = el("div", "item" + (b.isArchived ? " archived" : ""));
    const main = el("div", "main");
    main.append(el("div", "title", b.name));
    // Bei Tee sagen Aufbereitung und Röstgrad nichts - dort steht die Sorte
    const parts = (isTea(b)
      ? [b.roaster, b.origin, label("tea", b.teaType)]
      : [b.roaster, b.origin, label("process", b.process), label("roast", b.roastLevel)]
    ).filter(Boolean);
    main.append(el("div", "sub", parts.join(" · ")));
    main.append(el("div", "sub", t("beans.stock", { remaining: fmtG(b.remainingGrams), total: fmtG(b.weightGrams) })));
    main.style.cursor = "pointer";
    main.onclick = () => showBeanDetail(b);
    item.append(main);

    const f = freshness(b.roastDateEpochDay, b.kind, b.teaType);
    item.append(badge(f.text, f.tone));

    const brewBtn = el("button", null, t("beans.logBrew"));
    brewBtn.onclick = () => {
      document.querySelector('nav button[data-view="brews"]').click();
      openBrewForm({ beanUuid: b.uuid });
    };
    item.append(brewBtn);

    const edit = el("button", null, t("common.edit"));
    edit.onclick = () => editBean(b);
    item.append(edit);

    const del = el("button", "danger", t("common.delete"));
    del.onclick = async () => {
      if (!confirm(t("beans.confirmDelete", { name: b.name }))) return;
      if (await guard(() => api("/api/beans/" + b.uuid, { method: "DELETE" }), t("beans.deleted"))) {
        await refreshAll();
      }
    };
    item.append(del);

    list.append(item);
  });
}

// ---------------------------------------------------------------- Geräte

$("newDeviceBtn").onclick = () => {
  $("deviceUuid").value = "";
  $("deviceName").value = "";
  $("deviceKind").value = defaultKind();
  $("deviceCategory").value = "OTHER";
  $("deviceRatio").value = 16;
  fillGearFields({});
  openFormDialog("device", false, "deviceName");
};

/** Mühlen brühen nicht: Sie stehen nicht in den Geräte-Auswahlen von Brew,
 *  Rezept und Dial-In, und Ratio, Temperatur und Druck gibt es bei ihnen nicht. */
const isGrinder = (d) => d && d.category === "GRINDER";
const brewers = () => devices.filter((d) => !isGrinder(d));

function fillGearFields(d) {
  $("deviceModel").value = d.model || "";
  $("deviceTempOptions").value = (d.tempOptions || "").split(",").filter(Boolean).join(", ");
  $("devicePressureProfiling").checked = !!d.pressureProfiling;
  $("deviceDetails").value = d.details || "";
  $("deviceVolume").value = d.volumeMl ?? "";
  $("deviceGear").open = !!(d.model || d.tempOptions || d.pressureProfiling || d.details || d.volumeMl);
  updateGearFields();
}

function updateGearFields() {
  const grinder = $("deviceCategory").value === "GRINDER";
  // Teegefäße: kein Brühverhältnis und keine Maschinenstufen, dafür Volumen
  const vessel = $("deviceKind").value === "TEA" || GONGFU_VESSELS.includes($("deviceCategory").value);
  $("deviceRatioField").classList.toggle("hidden", grinder || vessel);
  document.querySelectorAll("#deviceGear .gear-brewer")
    .forEach((n) => n.classList.toggle("hidden", grinder || vessel));
  document.querySelectorAll("#deviceGear .gear-tea")
    .forEach((n) => n.classList.toggle("hidden", !vessel));
  // Bei der Mühle sind die Details der eigentliche Inhalt
  if (grinder) $("deviceGear").open = true;
}
$("deviceCategory").addEventListener("change", updateGearFields);
$("deviceKind").addEventListener("change", updateGearFields);
$("deviceCancel").onclick = hideSheet;
$("deviceDialogClose").onclick = hideSheet;

$("deviceForm").onsubmit = async (e) => {
  e.preventDefault();
  const data = {
    name: $("deviceName").value.trim(),
    kind: $("deviceKind").value,
    category: $("deviceCategory").value,
    defaultRatio: Number($("deviceRatio").value || 16),
    isCustom: 1,
    model: $("deviceModel").value.trim(),
    tempOptions: $("deviceTempOptions").value,
    pressureProfiling: $("devicePressureProfiling").checked ? 1 : 0,
    details: $("deviceDetails").value.trim(),
    volumeMl: optionalNumber($("deviceVolume").value),
  };
  if (!data.name) return;
  const uuid = $("deviceUuid").value;
  const ok = await guard(async () => {
    if (uuid) await api("/api/devices/" + uuid, { method: "PUT", body: JSON.stringify(data) });
    else await api("/api/devices", { method: "POST", body: JSON.stringify(data) });
  }, t("devices.saved"));
  if (!ok) return;
  hideSheet();
  await refreshAll();
};

async function loadDevices() {
  devices = await api("/api/devices");
  const list = $("deviceList");
  list.replaceChildren();

  devices.forEach((d) => {
    const item = el("div", "item");
    const main = el("div", "main");
    main.append(el("div", "title", d.name));
    const facts = [d.model || label("category", d.category)];
    if (!isGrinder(d)) {
      facts.push(t("devices.defaultRatio", { ratio: fmtG(d.defaultRatio) }));
      if (d.tempOptions) facts.push(d.tempOptions.split(",").join(" / ") + " °C");
      if (d.pressureProfiling) facts.push(t("devices.profilingShort"));
    }
    main.append(el("div", "sub", facts.join(" · ")));
    item.append(main);
    if (!d.isCustom) item.append(badge(t("devices.default")));

    const edit = el("button", null, t("common.edit"));
    edit.onclick = () => {
      $("deviceUuid").value = d.uuid;
      $("deviceName").value = d.name;
      $("deviceKind").value = d.kind || "COFFEE";
      $("deviceCategory").value = d.category;
      $("deviceRatio").value = d.defaultRatio;
      fillGearFields(d);
      openFormDialog("device", true, "deviceName");
    };
    item.append(edit);

    const del = el("button", "danger", t("common.delete"));
    del.onclick = async () => {
      if (!confirm(t("devices.confirmDelete", { name: d.name }))) return;
      if (await guard(() => api("/api/devices/" + d.uuid, { method: "DELETE" }), t("devices.deleted"))) {
        await refreshAll();
      }
    };
    item.append(del);

    list.append(item);
  });
}

// ---------------------------------------------------------------- Dial-In

function renderSuggestion(container, data) {
  container.replaceChildren();
  if (!data.hasHistory) {
    container.append(el("p", "muted", t("dialin.noHistory")));
    const start = el("button", "primary", t("dialin.firstBrew"));
    start.onclick = () => {
      document.querySelector('nav button[data-view="brews"]').click();
      openBrewForm({
        beanUuid: $("dialBean").value,
        deviceUuid: $("dialDevice").value,
        isDialIn: true,
        dialInRound: 1,
      });
    };
    container.append(start);
    return;
  }

  const s = data.suggestion;
  const b = data.lastBrew;

  const card = el("div", "suggestion");
  card.append(el("div", "title", s.title));

  // Die Durchlaufzeit entscheidet mit, ob überhaupt am Mahlgrad gedreht wird -
  // deshalb sichtbar machen, wie sie eingeordnet wurde.
  if (s.flowPhase && s.flowPhase !== "UNKNOWN") {
    const row = el("div", "flowrow");
    row.append(badge(`${fmtDuration(b.brewTimeSeconds)} · ${t("flow." + s.flowPhase)}`, FLOW_TONE[s.flowPhase]));
    if (s.targetWindowSeconds) {
      const from = fmtDuration(s.targetWindowSeconds[0]);
      const to = fmtDuration(s.targetWindowSeconds[1]);
      const fenster = s.ratio
        ? t("dialin.windowRatio", { from, to, ratio: s.ratio })
        : t("dialin.window", { from, to });
      // Ein verschobenes Fenster sieht ungewohnt kurz aus - dazusagen, warum
      row.append(el("span", "muted", s.fromDrops
        ? `${fenster} ${t("dialin.fromDrops")}` : fenster));
    }
    card.append(row);
  }

  if (s.reasoning) card.append(el("p", "muted", s.reasoning));

  const ul = el("ul");
  s.bullets.forEach((t) => ul.append(el("li", null, t)));
  card.append(ul);

  if (!s.isDialedIn) card.append(badge(t("grind." + s.grindDirection), "accent"));
  if (s.suggestedTempCelsius && Math.abs(s.suggestedTempCelsius - b.waterTempCelsius) > 0.01) {
    card.append(badge(t("dialin.tempTo", { temp: fmtG(s.suggestedTempCelsius) }), "info"));
  }

  const ratio = b.doseGrams > 0 ? (b.yieldGrams / b.doseGrams).toFixed(1) : "–";
  card.append(el("p", "muted", t("dialin.lastBrew", {
    round: b.dialInRound, dose: fmtG(b.doseGrams), yield: Math.round(b.yieldGrams),
    ratio, time: fmtDuration(b.brewTimeSeconds), temp: fmtG(b.waterTempCelsius),
    grind: b.grindSetting || "–", stars: stars(b.rating),
  })));

  const next = el("button", "primary", s.isDialedIn
    ? t("dialin.brewAgain")
    : t("dialin.nextRound", { round: b.dialInRound + 1 }));
  next.onclick = () => {
    document.querySelector('nav button[data-view="brews"]').click();
    openBrewForm({
      beanUuid: b.beanUuid,
      deviceUuid: b.deviceUuid,
      doseGrams: s.suggestedDoseGrams ?? b.doseGrams,
      yieldGrams: s.suggestedYieldGrams ?? b.yieldGrams,
      brewTimeSeconds: s.suggestedTimeSeconds ?? b.brewTimeSeconds,
      waterTempCelsius: s.suggestedTempCelsius ?? b.waterTempCelsius,
      grindSetting: b.grindSetting,
      isDialIn: true,
      dialInRound: b.dialInRound + 1,
    });
  };
  card.append(next);
  container.append(card);
  if (account.dialInAssistant && data.lastBrew && data.lastBrew.isDialIn) {
    container.append(assistantBox(data.bean && data.bean.name, data.lastBrew.assistantAdvice));
  }
}

$("dialStartBtn").onclick = async () => {
  const beanUuid = $("dialBean").value;
  const deviceUuid = $("dialDevice").value;
  if (!beanUuid || !deviceUuid) {
    setStatus(t("dialin.pickBoth"), true);
    return;
  }
  await guard(async () => {
    const data = await api(`/api/dialin/suggest?beanUuid=${encodeURIComponent(beanUuid)}`
      + `&deviceUuid=${encodeURIComponent(deviceUuid)}&lang=${currentLang()}`);
    renderSuggestion($("dialResult"), data);
  });
};

async function loadDialIn() {
  // Sitzungen zuerst: sie entscheiden mit, welche Bohnen zur Wahl stehen.
  const sessions = await api("/api/dialin/sessions?lang=" + currentLang());

  // Zur Wahl steht nur, was auch im Inventar liegt. Eine leere oder abgelegte
  // Bohne lässt sich nicht brühen, eine Empfehlung dafür geht ins Leere.
  //
  // Ausgenommen sind Bohnen laufender Sitzungen: geht eine mitten im Dial-In
  // aus, soll sich die Sitzung trotzdem noch aufrufen lassen - sonst wäre sie
  // über den Knopf in der Liste erreichbar, über die Auswahl aber nicht mehr.
  const inSession = new Set(sessions.map((s) => s.beanUuid));
  const selectable = beans.filter((b) =>
    !isTea(b) && (inSession.has(b.uuid) || (!b.isArchived && b.remainingGrams > 0)));
  fillSelect($("dialBean"), selectable, { empty: t("dialin.pickBean") });

  // Dial-In rechnet vorerst nur Kaffee: seine Hebel sind Mahlgrad und Ratio,
  // und beim Tee gibt es den Mahlgrad nicht. Tee steht deshalb weder als
  // Gerät noch als Bohne zur Wahl, statt eine Empfehlung zu geben, die sich
  // nicht umsetzen lässt.
  const usableDevices = brewers().filter((d) => !isTea(d));
  fillSelect($("dialDevice"), usableDevices, { empty: t("dialin.pickDevice") });

  // Wer nur Tee führt, sah bisher "Bohne wählen" über einer leeren Liste.
  // Statt einer Auswahl, die nichts zu bieten hat, steht dort jetzt der Grund.
  const possible = selectable.length > 0 && usableDevices.length > 0;
  $("dialStartForm").classList.toggle("hidden", !possible);
  $("dialCoffeeOnly").classList.toggle("hidden", possible);

  const list = $("dialSessions");
  list.replaceChildren();

  if (!sessions.length) {
    list.append(el("p", "muted", t("dialin.noSessions")));
    return;
  }

  list.append(el("h3", null, t("dialin.running")));
  sessions.forEach((s) => {
    const item = el("div", "item");
    const main = el("div", "main");
    main.append(el("div", "title", `${s.beanName} · ${s.deviceName}`));
    main.append(el("div", "sub", `${t("dialin.round", { round: s.round })} · ${s.suggestion.title}`));
    item.append(main);
    if (s.suggestion.isDialedIn) item.append(badge(t("dialin.dialedIn"), "good"));
    if (account.dialInAssistant && s.lastBrew.assistantAdvice) {
      item.append(badge(t("dialin.assistantBadge"), "accent"));
    }

    const actions = el("div", "item-actions");
    const open = el("button", null, t("dialin.show"));
    open.onclick = async () => {
      $("dialBean").value = s.beanUuid;
      $("dialDevice").value = s.deviceUuid;
      await $("dialStartBtn").onclick();
      $("dialResult").scrollIntoView({ behavior: "smooth", block: "center" });
    };
    const close = el("button", s.suggestion.isDialedIn ? "primary" : null, t("dialin.close"));
    close.setAttribute("aria-label", t("dialin.closeLabel", { name: `${s.beanName} · ${s.deviceName}` }));
    close.onclick = () => closeDialInSession(s);
    actions.append(open, close);
    item.append(actions);
    list.append(item);
  });
}

/** Schließt eine Sitzung - mit Rückgängig statt Rückfrage: das Schließen
    löscht nichts, es räumt nur die Liste auf. */
async function closeDialInSession(s, done = true) {
  const ok = await guard(() => api("/api/dialin/close", {
    method: "POST",
    body: JSON.stringify({ beanUuid: s.beanUuid, deviceUuid: s.deviceUuid, done }),
  }));
  if (!ok) return;
  // Steht die Sitzung gerade offen im Ergebnis, ist sie dort jetzt fehl am Platz
  if (done && $("dialBean").value === s.beanUuid && $("dialDevice").value === s.deviceUuid) {
    $("dialResult").replaceChildren();
  }
  await Promise.all([loadDialIn(), loadHome()]);
  if (done) {
    toast(t("dialin.closed", { name: `${s.beanName} · ${s.deviceName}` }),
          t("common.undo"), () => closeDialInSession(s, false));
  }
}

// ---------------------------------------------------------------- Rezepte

function addStepRow(step = {}) {
  const row = el("div", "step-row");

  // Nicht "t" nennen - das ist die Übersetzungsfunktion
  const secWrap = el("label", "t");
  secWrap.append(document.createTextNode(t("recipes.stepSeconds")));
  const secInput = el("input");
  secInput.type = "number";
  secInput.value = step.timeOffsetSeconds ?? 0;
  secWrap.append(secInput);

  const instrWrap = el("label", "i");
  instrWrap.append(document.createTextNode(t("recipes.stepInstruction")));
  const instrInput = el("input");
  instrInput.value = step.instruction ?? "";
  instrWrap.append(instrInput);

  const waterWrap = el("label", "t");
  waterWrap.append(document.createTextNode(t("recipes.stepWater")));
  const waterInput = el("input");
  waterInput.type = "number";
  waterInput.value = step.waterAmountGrams ?? "";
  waterWrap.append(waterInput);

  const rm = el("button", "danger", "×");
  rm.type = "button";
  rm.onclick = () => row.remove();

  row.append(secWrap, instrWrap, waterWrap, rm);
  row._read = () => ({
    uuid: step.uuid,
    timeOffsetSeconds: Number(secInput.value || 0),
    instruction: instrInput.value.trim(),
    waterAmountGrams: waterInput.value === "" ? null : Number(waterInput.value),
  });
  $("stepList").append(row);
}

$("addStepBtn").onclick = () => addStepRow();
$("recipeCancel").onclick = hideSheet;
$("recipeDialogClose").onclick = hideSheet;

const PROCESS_KEYS = ["WASHED", "NATURAL", "HONEY", "ANAEROBIC", "OTHER"];
const ROAST_KEYS = ["LIGHT", "MEDIUM_LIGHT", "MEDIUM", "MEDIUM_DARK", "DARK"];

/** Chips zum Mehrfachwählen; der Wert ist eine Kommaliste. */
function fillKeyChips(box, keys, prefix, selected) {
  const on = new Set((selected || "").split(",").filter(Boolean));
  box.replaceChildren();
  keys.forEach((k) => {
    const chip = el("button", "chip" + (on.has(k) ? " on" : ""), t(prefix + k));
    chip.type = "button";
    chip.dataset.value = k;
    chip.setAttribute("aria-pressed", on.has(k));
    chip.onclick = () => {
      chip.classList.toggle("on");
      chip.setAttribute("aria-pressed", chip.classList.contains("on"));
    };
    box.append(chip);
  });
}
const chipValues = (box) =>
  [...box.querySelectorAll(".chip.on")].map((c) => c.dataset.value).join(",");

/** idea, tried, proven, discarded oder new - wie im Backend (home.catalog_state). */
function catalogState(r) {
  if (r.status === "DISCARDED") return "discarded";
  if ((r.bestRating || 0) >= 4) return "proven";
  if (r.brewCount) return "tried";
  return r.status === "IDEA" ? "idea" : "new";
}
const CATALOG_TONE = { idea: "info", tried: "neutral", proven: "good", discarded: "neutral" };

function fillCatalogFields(r = {}) {
  $("recipeStatus").value = r.status || "";
  $("recipeSource").value = r.source || "";
  $("recipeNeedsProfiling").checked = !!r.needsProfiling;
  fillKeyChips($("recipeFitsProcess"), PROCESS_KEYS, "process.", r.fitsProcess);
  fillKeyChips($("recipeFitsRoast"), ROAST_KEYS, "roast.", r.fitsRoast);
  $("recipeCatalog").open = !!(r.status || r.source || r.fitsProcess || r.fitsRoast || r.needsProfiling);
}

function resetRecipeForm() {
  fillCatalogFields();
  $("recipeUuid").value = "";
  $("recipeName").value = "";
  $("recipeGrind").value = "";
  $("recipeNotes").value = "";
  $("recipeDose").value = 15;
  $("recipeYield").value = 250;
  $("recipeTemp").value = 94;
  $("recipePressure").value = "";
  $("recipeFavorite").checked = false;
  $("recipeDrink").value = "";
  $("stepList").replaceChildren();
}

$("newRecipeBtn").onclick = () => {
  resetRecipeForm();
  openFormDialog("recipe", false, "recipeName");
};

$("recipeForm").onsubmit = async (e) => {
  e.preventDefault();
  const steps = Array.from($("stepList").children)
    .map((r) => r._read())
    .filter((s) => s.instruction);
  const data = {
    name: $("recipeName").value.trim(),
    deviceUuid: $("recipeDevice").value || null,
    doseGrams: Number($("recipeDose").value || 0),
    targetYieldGrams: Number($("recipeYield").value || 0),
    waterTempCelsius: Number($("recipeTemp").value || 0),
    grindSetting: $("recipeGrind").value.trim(),
    pressureBar: optionalNumber($("recipePressure").value),
    drink: $("recipeDrink").value,
    isMilkDrink: MILK_DRINKS.has($("recipeDrink").value) ? 1 : 0,
    notes: $("recipeNotes").value.trim(),
    isFavorite: $("recipeFavorite").checked ? 1 : 0,
    status: $("recipeStatus").value,
    source: $("recipeSource").value.trim(),
    fitsProcess: chipValues($("recipeFitsProcess")),
    fitsRoast: chipValues($("recipeFitsRoast")),
    needsProfiling: $("recipeNeedsProfiling").checked ? 1 : 0,
    steps,
  };
  if (!data.name) return;
  const uuid = $("recipeUuid").value;
  const ok = await guard(async () => {
    if (uuid) await api("/api/recipes/" + uuid, { method: "PUT", body: JSON.stringify(data) });
    else await api("/api/recipes", { method: "POST", body: JSON.stringify(data) });
  }, t("recipes.saved"));
  if (!ok) return;
  hideSheet();
  await refreshAll();
};

function editRecipe(r) {
  resetRecipeForm();
  $("recipeUuid").value = r.uuid;
  $("recipeName").value = r.name;
  $("recipeDevice").value = r.deviceUuid || "";
  $("recipeDose").value = r.doseGrams;
  $("recipeYield").value = r.targetYieldGrams;
  $("recipeTemp").value = r.waterTempCelsius;
  $("recipeGrind").value = r.grindSetting || "";
  $("recipeNotes").value = r.notes || "";
  $("recipePressure").value = r.pressureBar ?? "";
  $("recipeFavorite").checked = !!r.isFavorite;
  $("recipeDrink").value = r.drink || (r.isMilkDrink ? "MILK" : "");
  fillCatalogFields(r);
  (r.steps || []).forEach(addStepRow);
  openFormDialog("recipe", true, "recipeName");
}

async function loadRecipes() {
  recipes = await api("/api/recipes");
  const byUuid = Object.fromEntries(devices.map((d) => [d.uuid, d.name]));
  const list = $("recipeList");
  list.replaceChildren();

  if (!recipes.length) {
    list.append(el("p", "muted", t("recipes.empty")));
    return;
  }

  const order = { proven: 0, tried: 1, new: 1, idea: 2, discarded: 3 };
  [...recipes].sort((a, b) => order[catalogState(a)] - order[catalogState(b)]).forEach((r) => {
    const state = catalogState(r);
    const item = el("div", "item" + (state === "discarded" ? " dimmed" : ""));
    const main = el("div", "main");
    main.append(el("div", "title", (r.isFavorite ? "★ " : "") + r.name));
    if (state !== "new") {
      const tags = el("div", "detail-badges");
      tags.append(badge(t("catalog." + state), CATALOG_TONE[state]));
      if (r.suggestedBy && state === "idea") tags.append(badge(t("catalog.from", { name: r.suggestedBy })));
      main.append(tags);
    }
    const ratio = r.doseGrams > 0 ? (r.targetYieldGrams / r.doseGrams).toFixed(1) : "–";
    main.append(el("div", "sub",
      `${byUuid[r.deviceUuid] || "–"} · ${fmtG(r.doseGrams)} g → ${fmtG(r.targetYieldGrams)} g (1:${ratio}) · ${fmtG(r.waterTempCelsius)} °C`));
    if (r.steps?.length) main.append(el("div", "sub", t("recipes.stepCount", { count: r.steps.length })));
    item.append(main);

    makeTappable(item, () => showRecipeDetail(r));

    list.append(item);
  });
}

let detailRecipe = null;

function showRecipeDetail(r) {
  detailRecipe = r;
  const device = devices.find((d) => d.uuid === r.deviceUuid);
  const espresso = !device || device.category === "ESPRESSO";
  const body = $("recipeDetailBody");
  body.replaceChildren();
  $("recipeDetailTitle").textContent = (r.isFavorite ? "★ " : "") + r.name;

  // Wie oft und wie gut - der Grund, ein Rezept zu behalten oder nicht
  const used = allBrews.filter((b) => b.recipeUuid === r.uuid);
  const avg = used.length
    ? (used.reduce((sum, b) => sum + b.rating, 0) / used.length).toFixed(1) : null;
  body.append(el("p", "muted", [device?.name,
    used.length ? t("recipes.usage", { count: used.length, avg }) : t("recipes.unused"),
  ].filter(Boolean).join(" · ")));
  if (r.drink || r.isMilkDrink) {
    const badges = el("div", "detail-badges");
    badges.append(badge(r.drink ? t("drink." + r.drink) : t("brews.milk"), "info"));
    body.append(badges);
  }

  const facts = el("div", "facts");
  const ratio = r.doseGrams > 0 ? (r.targetYieldGrams / r.doseGrams).toFixed(1) : null;
  facts.append(fact(t("recipes.ratio"),
    `${fmtG(r.doseGrams)} → ${fmtG(r.targetYieldGrams)} g`, ratio ? `1:${ratio}` : null));
  facts.append(fact(t("detail.temp"), `${fmtG(r.waterTempCelsius)} °C`));
  if (r.grindSetting) facts.append(fact(t("brews.grind"), r.grindSetting));
  if (espresso && r.pressureBar != null) {
    facts.append(fact(t("detail.pressure"), `${fmtG(r.pressureBar)} bar`));
  }
  body.append(facts);
  catalogDetails(r).forEach((n) => body.append(n));

  if (r.steps?.length) {
    body.append(el("h3", null, t("recipes.steps")));
    const ol = el("ol", "recipe-steps");
    r.steps.forEach((step) => {
      const li = el("li");
      li.append(el("span", "step-time", fmtDuration(step.timeOffsetSeconds || 0)));
      li.append(el("span", null, step.instruction));
      if (step.waterAmountGrams != null) li.append(el("span", "step-water", `${fmtG(step.waterAmountGrams)} g`));
      ol.append(li);
    });
    body.append(ol);
  }
  if (r.notes) {
    body.append(el("h3", null, t("recipes.notes")));
    body.append(el("p", "detail-notes", r.notes));
  }
  showSheet("recipeDetailSheet");
}

/** Katalog-Angaben eines Rezepts für die Detailansicht. */
function catalogDetails(r) {
  const out = [];
  const state = catalogState(r);
  const tags = el("div", "detail-badges");
  if (state !== "new") tags.append(badge(t("catalog." + state), CATALOG_TONE[state]));
  (r.fitsProcess || "").split(",").filter(Boolean).forEach((k) => tags.append(badge(t("process." + k))));
  (r.fitsRoast || "").split(",").filter(Boolean).forEach((k) => tags.append(badge(t("roast." + k))));
  if (r.needsProfiling) tags.append(badge(t("recipes.needsProfiling")));
  if (tags.children.length) out.push(tags);
  if (r.source || r.suggestedBy) {
    const p = el("p", "muted");
    if (r.source) {
      p.append(document.createTextNode(t("recipes.source") + ": "));
      // Nur echte Webadressen als Link - alles andere bleibt Text
      if (/^https?:\/\//i.test(r.source)) {
        const a = el("a", null, r.source.replace(/^https?:\/\/(www\.)?/i, ""));
        a.href = r.source;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        p.append(a);
      } else {
        p.append(document.createTextNode(r.source));
      }
    }
    if (r.suggestedBy) {
      if (r.source) p.append(document.createTextNode(" · "));
      p.append(document.createTextNode(t("catalog.from", { name: r.suggestedBy })));
    }
    out.push(p);
  }
  return out;
}

/** Öffnet das Brew-Formular mit den Vorgaben des Rezepts.
 *
 *  Leere Vorgaben fallen weg, damit sie nicht die Werte des letzten Brews
 *  überschreiben: ein Rezept ohne Mahlgrad heißt "wie zuletzt", nicht "keiner".
 */
function brewWithRecipe(r, extra = {}) {
  const prefill = {
    ...extra,
    recipeUuid: r.uuid,
    deviceUuid: r.deviceUuid || undefined,
    doseGrams: r.doseGrams,
    yieldGrams: r.targetYieldGrams,
    waterTempCelsius: r.waterTempCelsius,
    withMilk: r.isMilkDrink ? 1 : 0,
    drink: r.drink || "",
    showRecipe: !!r.steps?.length,
  };
  if (r.grindSetting) prefill.grindSetting = r.grindSetting;
  if (r.pressureBar != null) prefill.pressureBar = r.pressureBar;
  hideSheet();
  document.querySelector('nav button[data-view="brews"]').click();
  openBrewForm(prefill);
}

$("recipeDetailClose").onclick = hideSheet;
$("recipeDetailBrew").onclick = () => { if (detailRecipe) brewWithRecipe(detailRecipe); };
$("recipeDetailEdit").onclick = () => {
  if (!detailRecipe) return;
  hideSheet();
  editRecipe(detailRecipe);
};
$("recipeDetailDelete").onclick = async () => {
  const r = detailRecipe;
  if (!r || !confirm(t("recipes.confirmDelete", { name: r.name }))) return;
  if (await guard(() => api("/api/recipes/" + r.uuid, { method: "DELETE" }), t("recipes.deleted"))) {
    hideSheet();
    await refreshAll();
  }
};

// ---------------------------------------------------------------- Statistik

function bars(container, entries) {
  container.replaceChildren();
  if (!entries.length) {
    container.append(el("p", "muted", t("stats.noData")));
    return;
  }
  const max = Math.max(...entries.map((e) => e.count));
  entries.forEach((e) => {
    const row = el("div", "bar-row");
    row.append(el("div", "name", e.name));
    const track = el("div", "track");
    const fill = el("div", "fill");
    fill.style.width = (100 * e.count / max) + "%";
    track.append(fill);
    row.append(track);
    row.append(el("div", "count", String(e.count)));
    container.append(row);
  });
}

async function loadStats() {
  const s = await api("/api/stats");
  const tiles = $("statTiles");
  tiles.replaceChildren();
  [[t("stats.brews"), s.brewCount], [t("stats.dialins"), s.dialInCount],
   [t("stats.avgRating"), s.averageRating ?? "–"], [t("stats.beans"), s.beanCount]]
    .forEach(([caption, value]) => {
      const tile = el("div", "tile");
      tile.append(el("div", "value", String(value)));
      tile.append(el("div", "label", caption));
      tiles.append(tile);
    });

  bars($("statDevices"), s.byDevice);
  bars($("statBeans"), s.byBean);
  // Die Tee-Karte erscheint nur, wenn es Tee-Brews gibt - sonst stünde da
  // eine leere Karte für jemanden, der nur Kaffee trinkt.
  const teas = s.byTea || [];
  $("statTeaCard").classList.toggle("hidden", !teas.length);
  bars($("statTeas"), teas);
  renderFlavorStats(s.flavorsByBean || []);
  renderPressureStats(s.pressureByBean || []);
  renderMilkStats(s.milkByBean || []);

  drawRatingTrend(s.ratingTrend);
}

/** Aromen je Bohne nebeneinander - die Vergleichsansicht für helle Kaffees.
 *
 *  Leer bleibt die Karte bewusst sichtbar, anders als die Tee-Karte: das
 *  Feature ist neu, und ohne Hinweis wüsste niemand, wo die Daten herkommen.
 */
function renderFlavorStats(groups) {
  const box = $("statFlavors");
  box.replaceChildren();
  if (!groups.length) {
    box.append(el("p", "muted", t("stats.noFlavors")));
    return;
  }
  groups.forEach((g) => {
    const row = el("div", "flavor-bean");
    row.append(el("div", "reco-name", g.name));
    const facts = [g.brews === 1 ? t("stats.brewCountOne") : t("stats.brewCount", { n: g.brews })];
    if (g.acidity != null) facts.push(t("stats.avgAcidity", { v: g.acidity }));
    if (g.sweetness != null) facts.push(t("stats.avgSweetness", { v: g.sweetness }));
    row.append(el("div", "reco-meta", facts.join(" · ")));
    if (g.notes.length) {
      const chips = el("div", "note-chips");
      g.notes.forEach((n) =>
        chips.append(el("span", "note-chip", `${t("flavor." + n.key)} ${n.count}×`)));
      row.append(chips);
    }
    box.append(row);
  });
}

/** Je Bohne eine Zeile pro Druckstufe - so steht 6 bar neben 4,5 bar.
 *  Erscheint erst, wenn irgendwo ein Druck eingetragen ist. */
function renderPressureStats(groups) {
  $("statPressureCard").classList.toggle("hidden", !groups.length);
  const box = $("statPressure");
  box.replaceChildren();
  groups.forEach((g) => {
    const row = el("div", "flavor-bean");
    row.append(el("div", "reco-name", g.name));
    g.steps.forEach((step) => {
      const parts = [`${fmtG(step.bar)} bar`, t("stats.ratingShort", { v: step.rating })];
      if (step.sweetness != null) parts.push(t("stats.sweetShort", { v: step.sweetness }));
      parts.push(step.count === 1 ? t("stats.brewCountOne") : t("stats.brewCount", { n: step.count }));
      row.append(el("div", "reco-meta", parts.join(" · ")));
    });
    box.append(row);
  });
}

/** Dieselbe Bohne pur und mit Milch nebeneinander. */
function renderMilkStats(groups) {
  $("statMilkCard").classList.toggle("hidden", !groups.length);
  const box = $("statMilk");
  box.replaceChildren();
  const side = (key, data) => {
    if (!data.count) return `${t(key)}: –`;
    const n = data.count === 1 ? t("stats.brewCountOne") : t("stats.brewCount", { n: data.count });
    return `${t(key)}: ${t("stats.ratingShort", { v: data.rating })} (${n})`;
  };
  groups.forEach((g) => {
    const row = el("div", "flavor-bean");
    row.append(el("div", "reco-name", g.name));
    row.append(el("div", "reco-meta",
      `${side("stats.straight", g.straight)} · ${side("stats.withMilk", g.milk)}`));
    box.append(row);
  });
}

const SVG_NS = "http://www.w3.org/2000/svg";

/** Kürzel für ein SVG-Element mit Attributen. */
function svgEl(name, attrs = {}) {
  const node = document.createElementNS(SVG_NS, name);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
  return node;
}

/** Bewertungsverlauf mit Achsen, Gitter und ablesbaren Punkten.
 *
 * Eine blanke Linie sagt nichts: ohne Skala links ist nicht zu erkennen, ob
 * ein Ausschlag von 2 auf 3 oder von 4 auf 5 geht, und ohne Datum unten
 * nicht, über welchen Zeitraum. Beides steht deshalb fest im Bild, die
 * Einzelwerte kommen beim Zeigen oder Antippen in die Zeile darunter.
 */
function drawRatingTrend(points) {
  const svg = $("ratingChart");
  const hint = $("ratingChartHint");
  svg.replaceChildren();
  hint.textContent = "";

  const pts = points || [];
  if (pts.length < 2) {
    hint.replaceChildren(el("span", "chart-value", t("stats.noTrend")));
    return;
  }

  // Rand links für die Skala, unten für die Daten. Die Maße sind
  // viewBox-Einheiten: das SVG wird auf die Kartenbreite heruntergerechnet,
  // ein 12er-Schriftgrad käme auf dem Handy als 6px an. Deshalb sind Schrift,
  // Strichstärken und Punkte hier bewusst groß angesetzt.
  const W = 640, H = 285;
  const L = 52, R = 16, T = 20, B = 66;
  const x = (i) => L + (i * (W - L - R)) / (pts.length - 1);
  // Bewertungen laufen von 1 bis 5 - bei 0 anzufangen verschenkt die Hälfte
  const y = (r) => T + ((5 - r) * (H - T - B)) / 4;

  // --- Gitter und Skala
  const grid = svgEl("g", { class: "grid" });
  for (let r = 1; r <= 5; r++) {
    grid.append(svgEl("line", { x1: L, x2: W - R, y1: y(r), y2: y(r) }));
    const label = svgEl("text", { x: L - 12, y: y(r), class: "axis" });
    label.textContent = String(r);
    grid.append(label);
  }
  svg.append(grid);

  // --- Durchschnitt als gestrichelte Bezugslinie
  const avg = pts.reduce((sum, p) => sum + p.rating, 0) / pts.length;
  svg.append(svgEl("line", {
    x1: L, x2: W - R, y1: y(avg), y2: y(avg), class: "avg",
  }));
  // Kurz und am linken Rand: eine volle Beschriftung am rechten Ende läge
  // regelmäßig auf dem letzten Punkt. Der Wert selbst steht ohnehin oben
  // als Kennzahl.
  const avgLabel = svgEl("text", { x: L + 8, y: y(avg) - 14, class: "axis avg-label" });
  avgLabel.textContent = t("stats.averageLine", { value: avg.toFixed(1) });
  svg.append(avgLabel);

  // --- Fläche unter der Linie, dann die Linie selbst
  const line = pts.map((p, i) => `${i ? "L" : "M"} ${x(i)} ${y(p.rating)}`).join(" ");
  svg.append(svgEl("path", {
    d: `${line} L ${x(pts.length - 1)} ${H - B} L ${L} ${H - B} Z`, class: "area",
  }));
  svg.append(svgEl("path", { d: line, class: "line" }));

  // --- Datumsbeschriftung: nur Anfang und Ende, sonst wird es zur Wand
  // Dicht unter der Achse statt am unteren Rand der Zeichenfläche - dort
  // stieß die Beschriftung in die Zeile unter dem Diagramm.
  const dateY = y(1) + 30;
  const first = svgEl("text", { x: L, y: dateY, class: "axis start" });
  first.textContent = fmtDate(pts[0].date);
  const last = svgEl("text", { x: W - R, y: dateY, class: "axis end" });
  last.textContent = fmtDate(pts[pts.length - 1].date);
  svg.append(first, last);

  // --- Punkte; der Trefferbereich ist größer als der sichtbare Punkt
  const summary = t("stats.trendRange", {
    count: pts.length, from: fmtDate(pts[0].date),
    to: fmtDate(pts[pts.length - 1].date),
  });

  // Zwei Teile statt eines langen Satzes: der Zeitraum passte zusammen mit
  // der Anleitung auf dem Handy gerade eben in eine Zeile. Der Hinweis wird
  // beim Ablesen nur unsichtbar, nicht entfernt - sonst springt die Karte
  // bei jeder Berührung in der Höhe.
  const value = el("span", "chart-value", summary);
  const note = el("span", "chart-note", t("stats.trendTap"));
  hint.replaceChildren(value, note);
  const setHint = (text, reading) => {
    value.textContent = text;
    note.classList.toggle("invisible", reading);
  };

  pts.forEach((p, i) => {
    const dot = svgEl("circle", { cx: x(i), cy: y(p.rating), r: 7, class: "dot" });
    const hit = svgEl("circle", { cx: x(i), cy: y(p.rating), r: 26, class: "hit" });
    const show = () => {
      setHint(t("stats.trendPoint", {
        date: fmtDateTime(p.date), rating: p.rating,
      }), true);
      dot.classList.add("active");
    };
    const clear = () => {
      setHint(summary, false);
      dot.classList.remove("active");
    };
    hit.addEventListener("pointerenter", show);
    hit.addEventListener("pointerleave", clear);
    // Auf dem Handy gibt es kein Zeigen - dort bleibt der Wert nach dem
    // Antippen stehen, bis woanders hingetippt wird.
    hit.addEventListener("click", show);
    svg.append(dot, hit);
  });

  // Nur einmal anhängen - die Punkte werden bei jedem Laden neu gezeichnet,
  // das SVG selbst bleibt und sammelte sonst bei jedem Besuch einen Zuhörer.
  if (!svg.dataset.leaveBound) {
    svg.dataset.leaveBound = "1";
    svg.addEventListener("pointerleave", () => {
      const box = $("ratingChartHint");
      box.querySelector(".chart-value").textContent = svg.dataset.summary || "";
      box.querySelector(".chart-note").classList.remove("invisible");
      svg.querySelectorAll(".dot.active").forEach((d) => d.classList.remove("active"));
    });
  }
  svg.dataset.summary = summary;
}

// ---------------------------------------------------------------- Backup

$("exportBtn").onclick = async () => {
  await guard(async () => {
    const data = await api("/api/backup");
    const stamp = new Date().toISOString().slice(0, 16).replace(/[:T]/g, "").replace(/(\d{8})(\d{4})/, "$1_$2");
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `brewlog-backup-${stamp}.json`;
    a.click();
    URL.revokeObjectURL(a.href);
  }, t("settings.exported"));
};

$("importFile").onchange = async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  if (!confirm(t("settings.confirmImport"))) {
    e.target.value = "";
    return;
  }
  await guard(async () => {
    const text = await file.text();
    const result = await api("/api/backup", { method: "POST", body: text });
    const c = result.imported;
    setStatus(t("settings.imported", { beans: c.beans, devices: c.devices, recipes: c.recipes, brews: c.brews }));
    await refreshAll();
  });
  e.target.value = "";
};

// ---------------------------------------------------------------- Start



// ---------------------------------------------------------------- Sheets
//
// Ein Formular, das von unten einfährt und den Inhalt darunter stehen lässt,
// wirkt wie ein Schritt zur Seite statt wie ein Sprung auf eine neue Seite.

let openSheet = null;

/* Ein offenes Sheet ist modal - auch für Tastatur und Screenreader. Vorher
   führte Tab aus dem Formular hinaus in die Seite dahinter, und VoiceOver
   las Einträge vor, die unter dem Sheet gar nicht zu sehen waren. */
const BEHIND_SHEET = () => [document.querySelector("main"), document.querySelector("nav")];
let focusBeforeSheet = null;

function showSheet(id) {
  if (openSheet) hideSheet({ keepFocus: true });
  else focusBeforeSheet = document.activeElement;
  const sheet = $(id);
  const backdrop = $("sheetBackdrop");
  sheet.classList.remove("hidden");
  backdrop.classList.remove("hidden");
  // Ein Lesezugriff erzwingt das Layout - erst danach sieht der Browser den
  // Klassenwechsel als Übergang und springt nicht. requestAnimationFrame täte
  // dasselbe, läuft aber in einem Tab im Hintergrund nicht: das Sheet bliebe
  // dann unsichtbar offen, mit gesperrtem Seitenlauf darunter.
  void sheet.offsetHeight;
  sheet.classList.add("open");
  backdrop.classList.add("open");
  document.body.style.overflow = "hidden";
  openSheet = id;
  BEHIND_SHEET().forEach((n) => n && (n.inert = true));
  // Das Sheet selbst, nicht das erste Feld: sonst ginge am Handy bei jedem
  // Öffnen die Tastatur auf.
  sheet.tabIndex = -1;
  sheet.focus({ preventScroll: true });
}

function hideSheet({ keepFocus = false } = {}) {
  if (!openSheet) return;
  BEHIND_SHEET().forEach((n) => n && (n.inert = false));
  if (!keepFocus && focusBeforeSheet && document.contains(focusBeforeSheet)) {
    focusBeforeSheet.focus({ preventScroll: true });
  }
  const sheet = $(openSheet);
  const backdrop = $("sheetBackdrop");
  sheet.classList.remove("open");
  backdrop.classList.remove("open");
  const done = () => {
    sheet.classList.add("hidden");
    backdrop.classList.add("hidden");
    sheet.style.transform = "";
  };
  // Erst nach dem Ausfahren verbergen, sonst verschwindet es abrupt. Die
  // Zeit muss zu --dur-exit passen; etwas Zugabe für die letzte Bildfolge.
  setTimeout(done, 490);
  document.body.style.overflow = "";
  const closed = openSheet;
  openSheet = null;
  // Für Fenster, die beim Schließen etwas festhalten müssen (Willkommen)
  document.dispatchEvent(new CustomEvent("sheetclosed", { detail: closed }));
}

/** Am Griff oder an der Kopfzeile nach unten ziehen schließt das Sheet.
 *
 * Nur dort, nicht am Inhalt: darunter liegt ein Formular, das selbst
 * gescrollt wird - eine Ziehgeste auf der ganzen Fläche würde damit
 * streiten. Unter der Schwelle federt es zurück, statt zu schließen.
 */
function enableSwipeToClose(sheet) {
  const CLOSE_AFTER_PX = 90;
  let startY = 0;
  let delta = 0;
  let dragging = false;

  const start = (y) => {
    // Am Desktop ist das Sheet ein mittiger Dialog, da gibt es nichts zu ziehen
    if (window.innerWidth > 720) return;
    dragging = true;
    startY = y;
    delta = 0;
    sheet.classList.add("dragging");
  };

  const move = (y) => {
    if (!dragging) return;
    // Nach oben lässt es sich nicht ziehen - es sitzt bereits am Anschlag
    delta = Math.max(0, y - startY);
    sheet.style.transform = `translateY(${delta}px)`;
  };

  const end = () => {
    if (!dragging) return;
    dragging = false;
    sheet.classList.remove("dragging");
    if (delta > Math.min(CLOSE_AFTER_PX, sheet.offsetHeight * 0.3)) {
      // Erst die Klasse weg, dann die eigene Verschiebung: so fährt es vom
      // Finger aus weiter nach unten statt vorher zurückzuspringen.
      hideSheet();
      sheet.style.transform = "";
    } else {
      sheet.style.transform = "";
    }
  };

  sheet.querySelectorAll(".sheet-grip, .sheet-head").forEach((grab) => {
    grab.addEventListener("touchstart", (e) => start(e.touches[0].clientY),
                          { passive: true });
    grab.addEventListener("touchmove", (e) => {
      move(e.touches[0].clientY);
      if (dragging && delta > 0) e.preventDefault();
    }, { passive: false });
    grab.addEventListener("touchend", end);
    grab.addEventListener("touchcancel", end);
  });
}

// Dialoge lassen sich nicht wegwischen - sie haben keinen Griff, und ein
// Fenster, das beim Scrollen im Formular davonrutscht, wäre ein Ärgernis.
document.querySelectorAll(".sheet:not(.dialog)").forEach(enableSwipeToClose);

/** Öffnet ein Anlege-Fenster und setzt seine Überschrift.
 *
 * Dieselbe Maske dient zum Anlegen und zum Ändern; welcher Fall vorliegt,
 * steht im versteckten uuid-Feld. Die Überschrift ist das Einzige, was
 * beides unterscheidet - deshalb hier und nicht an fünf Aufrufstellen.
 */
function openFormDialog(name, isEdit, focusId, title) {
  $(name + "DialogTitle").textContent =
    title || t(`${name}s.${isEdit ? "edit" : "new"}`);
  showSheet(name + "FormDialog");
  if (focusId) $(focusId).focus();
}

$("sheetBackdrop").onclick = hideSheet;
$("menuSheetClose").onclick = hideSheet;
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && openSheet) hideSheet();
});

// ---------------------------------------------------------------- Hinweis mit Aktion
//
// Unten eingeblendet, verschwindet von selbst. Für Rückgängig nach einer
// Aktion, die nichts löscht - eine Rückfrage vorher wäre dort nur lästig.

let toastTimer = null;

function toast(text, actionLabel, onAction) {
  const box = $("toast");
  box.replaceChildren(el("span", null, text));
  if (actionLabel) {
    const btn = el("button", "link-button", actionLabel);
    btn.onclick = () => { hideToast(); onAction(); };
    box.append(btn);
  }
  box.classList.remove("hidden");
  void box.offsetHeight;
  box.classList.add("open");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(hideToast, 6000);
}

function hideToast() {
  const box = $("toast");
  box.classList.remove("open");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => box.classList.add("hidden"), 300);
}

// ---------------------------------------------------------------- Menü

function buildMenu() {
  const list = $("menuEntries");
  list.replaceChildren();
  document.querySelectorAll("nav button.nav-in-menu").forEach((btn) => {
    const entry = el("button");
    entry.innerHTML = btn.querySelector("svg").outerHTML;
    entry.append(el("span", null, t(btn.dataset.i18nAria)));
    entry.onclick = () => {
      hideSheet();
      btn.click();
    };
    list.append(entry);
  });
}

$("navMenu").onclick = () => {
  buildMenu();
  showSheet("menuSheet");
};

$("navNewBrew").onclick = () => openBrewForm();
$("homeStartBrew").onclick = () => openBrewForm();
$("homeDialinBtn").onclick = () =>
  document.querySelector('nav button[data-view="dialin"]').click();

// ---------------------------------------------------------------- Startseite

function greetingKey() {
  const h = new Date().getHours();
  if (h < 11) return "home.greetingMorning";
  if (h < 18) return "home.greetingDay";
  return "home.greetingEvening";
}

/** Worauf man heute Lust hat. Gilt nur für diesen Besuch: morgen ist eine
 *  andere Laune, und die Frische-Auswahl ist der vernünftige Normalfall. */
let homeMode = "";
document.querySelectorAll("#homeMode button").forEach((b) => {
  b.onclick = () => guard(async () => {
    homeMode = homeMode === b.dataset.value ? "" : b.dataset.value;
    await loadHome();
  });
});

/** Zeile "Bewährt": der beste bisherige Brew mit der Bohne, zum Wiederholen. */
function provenBlock(r) {
  const p = r.proven;
  const block = el("div", "proven");
  if (!p) {
    block.append(el("p", "muted", t(r.mode === "milk" ? "home.provenNoneMilk"
      : r.mode === "straight" ? "home.provenNoneStraight" : "home.provenNone")));
    return block;
  }
  const what = [p.recipeName || p.deviceName,
    p.drink ? t("drink." + p.drink) : (p.withMilk ? t("brews.milk") : null)].filter(Boolean).join(" · ");
  block.append(el("div", "proven-title", t("home.proven") + ": " + what));
  const facts = [`${fmtG(p.doseGrams)} → ${fmtG(p.yieldGrams)} g`];
  if (p.brewTimeSeconds) facts.push(fmtDuration(p.brewTimeSeconds));
  if (p.waterTempCelsius) facts.push(`${fmtG(p.waterTempCelsius)} °C`);
  if (p.grindSetting) facts.push(t("home.provenGrind", { grind: p.grindSetting }));
  if (p.milkGrams) facts.push(t("brews.milkAmount", { grams: fmtG(p.milkGrams) }));
  facts.push("★".repeat(p.rating) + " · " + fmtDate(p.dateEpochMillis));
  block.append(el("div", "reco-meta", facts.join(" · ")));
  if (r.provenFallback) {
    block.append(el("p", "muted", t(r.mode === "milk" ? "home.provenFallbackMilk" : "home.provenFallbackStraight")));
  }
  return block;
}

/** Zeile "Neu": ein Rezept aus dem Katalog, das mit der Bohne noch nie lief. */
function newIdeaBlock(n) {
  const block = el("div", "proven");
  const what = [n.name, n.drink ? t("drink." + n.drink) : null].filter(Boolean).join(" · ");
  block.append(el("div", "proven-title", t(n.isIdea ? "home.newIdea" : "home.newForBean") + ": " + what));
  const facts = [`${fmtG(n.doseGrams)} → ${fmtG(n.targetYieldGrams)} g`];
  if (n.waterTempCelsius) facts.push(`${fmtG(n.waterTempCelsius)} °C`);
  if (n.deviceName) facts.push(n.deviceName);
  if (n.suggestedBy) facts.push(t("catalog.from", { name: n.suggestedBy }));
  block.append(el("div", "reco-meta", facts.join(" · ")));
  return block;
}

async function loadHome() {
  document.querySelectorAll("#homeMode button").forEach((b) =>
    b.classList.toggle("on", b.dataset.value === homeMode));
  const data = await api("/api/home?lang=" + currentLang() + (homeMode ? "&mode=" + homeMode : ""));
  $("homeGreeting").textContent = t(greetingKey(), { name: data.username || "" });

  // Zwei Zahlen - oder drei, wenn Kaffee und Tee nebeneinander geführt werden
  const sum = data.summary;
  const mode = inventoryMode();
  const stats = mode === "both"
    ? [[t("home.coffee"), sum.coffeeCount], [t("home.tea"), sum.teaCount],
       [t("home.brews"), sum.brewCount]]
    : [[inventoryLabel(), sum.beanCount], [t("home.brews"), sum.brewCount]];
  $("homeStats").replaceChildren(...stats.map(([caption, value]) => {
    const box = el("div", "stat");
    box.append(el("div", "label", caption));
    box.append(el("div", "value", String(value)));
    return box;
  }));
  $("homeStats").classList.toggle("three", stats.length === 3);

  // --- Bohne des Tages ---
  const box = $("homeRecommended");
  box.replaceChildren();
  // Überschrift folgt dem Vorschlag: eine Bohne des Tages ist kein Tee
  document.querySelector('[data-i18n="home.recommended"]').textContent =
    t(isTea(data.recommendedBean && data.recommendedBean.bean)
      ? "home.recommendedTea" : "home.recommended");
  if (!data.recommendedBean) {
    box.append(el("p", "muted", t("home.noRecommendation")));
  } else {
    const r = data.recommendedBean;
    const info = el("div", "inset");
    info.append(el("div", "reco-name", r.bean.name));
    const parts = [r.bean.roaster, r.bean.origin].filter(Boolean).join(" · ");
    if (parts) info.append(el("div", "reco-meta", parts));
    // Tee hat eigene Texte: "Tage nach der Röstung" wäre dort schlicht falsch,
    // und "gereift" ist bei ihm ein Lob statt einer Warnung.
    const prefix = isTea(r.bean) ? "reasonTea." : "reason.";
    info.append(el("p", null, t(prefix + r.reason, { days: r.daysSinceRoast })));
    info.append(el("p", "muted", r.averageRating
      ? t("home.ratingOf", { rating: r.averageRating, count: r.brewCount })
      : t("home.notRatedYet")));

    const f = freshness(r.bean.roastDateEpochDay, r.bean.kind, r.bean.teaType);
    info.append(badge(f.text, f.tone));
    info.append(badge(t("beans.stock", {
      remaining: fmtG(r.bean.remainingGrams), total: fmtG(r.bean.weightGrams),
    })));

    if (!isTea(r.bean)) info.append(provenBlock(r));
    if (r.newIdea) info.append(newIdeaBlock(r.newIdea));

    const foot = el("div", "inset-foot");
    const p = r.proven;
    if (p) {
      const again = el("button", "primary small", t("home.brewAgain"));
      again.onclick = () => openBrewForm({
        beanUuid: r.bean.uuid, deviceUuid: p.deviceUuid || undefined,
        recipeUuid: p.recipeUuid || "", doseGrams: p.doseGrams, yieldGrams: p.yieldGrams,
        brewTimeSeconds: p.brewTimeSeconds, waterTempCelsius: p.waterTempCelsius,
        grindSetting: p.grindSetting, pressureBar: p.pressureBar, timedFrom: p.timedFrom,
        // Ein Rückgriff auf den besten Shot soll trotzdem zur Lust passen
        drink: r.provenFallback ? (r.mode === "milk" ? "MILK" : "") : p.drink,
        withMilk: r.provenFallback ? r.mode === "milk" : p.withMilk,
        milkGrams: r.provenFallback ? null : p.milkGrams,
      });
      foot.append(again);
    }
    if (r.newIdea) {
      const tryIt = el("button", p ? "small" : "primary small", t("home.tryNew"));
      tryIt.onclick = () => {
        const full = recipes.find((x) => x.uuid === r.newIdea.uuid);
        if (full) brewWithRecipe(full, { beanUuid: r.bean.uuid });
      };
      foot.append(tryIt);
    }
    const go = el("button", p || r.newIdea ? "small" : "primary small", t("home.brewThis"));
    go.onclick = () => openBrewForm({ beanUuid: r.bean.uuid });
    foot.append(go);
    info.append(foot);
    box.append(info);
  }

  // --- Letzte Brews ---
  const last = $("homeLastBrew");
  last.replaceChildren();
  const recent = data.recentBrews || [];
  if (!recent.length) {
    last.append(el("p", "muted", t("home.noBrewYet")));
  } else {
    const list = el("div", "list");
    recent.forEach((b) => {
      const card = el("div", "card compact");
      const head = el("div", "compact-head");
      head.append(el("div", "reco-name", b.beanName || t("brews.noBean")));
      head.append(badge("★ " + b.rating));
      card.append(head);
      card.append(el("div", "reco-meta", [
        fmtDateTime(b.dateEpochMillis), b.deviceName,
      ].filter(Boolean).join(" · ")));
      card.append(el("div", "reco-meta", t("home.lastBrewFacts", {
        dose: fmtG(b.doseGrams), yield: fmtG(b.yieldGrams),
        time: b.brewTimeSeconds, temp: b.waterTempCelsius,
      })));
      card.onclick = () => guard(async () => {
        await ensureLists();
        showBrewDetail(b);
      });
      list.append(card);
    });
    last.append(list);
  }

  renderChecklist(data);

  // --- Offene Dial-In-Sitzung ---
  const dial = $("homeDialin");
  dial.replaceChildren();
  if (!data.dialIn) {
    dial.append(el("p", "muted", t("home.noDialin")));
  } else {
    const d = data.dialIn;
    dial.append(el("div", "reco-name", d.suggestion.title));
    dial.append(el("div", "reco-meta", t("home.dialinRound", {
      bean: d.beanName, device: d.deviceName, round: d.round,
    })));
    if (d.suggestion.bullets?.length) {
      dial.append(el("p", null, d.suggestion.bullets[0]));
    }
    if (!d.suggestion.isDialedIn) {
      dial.append(badge(t("grind." + d.suggestion.grindDirection), "accent"));
    }
    const go = el("button", "primary", t("home.continue"));
    go.style.marginTop = "14px";
    go.onclick = () => {
      document.querySelector('nav button[data-view="dialin"]').click();
      $("dialBean").value = d.beanUuid;
      $("dialDevice").value = d.deviceUuid;
      $("dialStartBtn").click();
    };
    dial.append(go);
  }
}

// ---------------------------------------------------------------- Passkeys
//
// WebAuthn tauscht Binärdaten aus, JSON kann nur Text. Der Server schickt
// deshalb URL-sicheres Base64, der Browser erwartet ArrayBuffer - und
// umgekehrt. Diese Umrechnung ist der größte Teil der Arbeit.

const b64ToBuf = (s) => {
  const pad = s.replace(/-/g, "+").replace(/_/g, "/");
  const bin = atob(pad + "=".repeat((4 - pad.length % 4) % 4));
  return Uint8Array.from(bin, (c) => c.charCodeAt(0));
};
const bufToB64 = (buf) =>
  btoa(String.fromCharCode(...new Uint8Array(buf)))
    .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

/** Wandelt die Vorgaben des Servers in das um, was der Browser erwartet. */
function decodeOptions(options) {
  const out = { ...options, challenge: b64ToBuf(options.challenge) };
  if (options.user) out.user = { ...options.user, id: b64ToBuf(options.user.id) };
  ["excludeCredentials", "allowCredentials"].forEach((key) => {
    if (options[key]) out[key] = options[key].map((c) => ({ ...c, id: b64ToBuf(c.id) }));
  });
  return out;
}

/** Wandelt die Antwort des Geräts zurück in übertragbaren Text. */
function encodeCredential(cred) {
  const r = cred.response;
  const base = { id: cred.id, rawId: bufToB64(cred.rawId), type: cred.type,
                 clientExtensionResults: cred.getClientExtensionResults() };
  if (r.attestationObject) {
    return { ...base, response: {
      clientDataJSON: bufToB64(r.clientDataJSON),
      attestationObject: bufToB64(r.attestationObject),
    }};
  }
  return { ...base, response: {
    clientDataJSON: bufToB64(r.clientDataJSON),
    authenticatorData: bufToB64(r.authenticatorData),
    signature: bufToB64(r.signature),
    userHandle: r.userHandle ? bufToB64(r.userHandle) : null,
  }};
}

$("addPasskeyBtn").onclick = async () => {
  await guard(async () => {
    const options = await api("/api/passkeys/register/start", { method: "POST" });
    let credential;
    try {
      credential = await navigator.credentials.create({ publicKey: decodeOptions(options) });
    } catch (err) {
      // Abbruch durch den Nutzer ist kein Fehler, nur ein Nein
      throw new Error(err.name === "NotAllowedError" ? t("passkey.cancelled") : err.message);
    }
    await api("/api/passkeys/register/finish", {
      method: "POST",
      body: JSON.stringify({
        credential: encodeCredential(credential),
        name: $("passkeyName").value.trim(),
      }),
    });
    $("passkeyName").value = "";
    await loadPasskeys();
  }, t("passkey.added"));
};

$("passkeyLoginBtn").onclick = async () => {
  try {
    const options = await api("/api/passkeys/login/start", { method: "POST" });
    const credential = await navigator.credentials.get({ publicKey: decodeOptions(options) });
    await api("/api/passkeys/login/finish", {
      method: "POST",
      body: JSON.stringify({ credential: encodeCredential(credential) }),
    });
    await checkAuthState();
  } catch (err) {
    showScreen("login", err.name === "NotAllowedError"
      ? t("passkey.cancelled") : err.message);
  }
};

async function loadPasskeys() {
  const data = await api("/api/passkeys");
  const possible = data.available && passkeysPossible;
  $("passkeyUnavailable").classList.toggle("hidden", possible);
  $("passkeyControls").classList.toggle("hidden", !possible);

  const list = $("passkeyList");
  list.replaceChildren();
  if (!data.credentials.length) {
    if (possible) list.append(el("p", "muted", t("passkey.none")));
    return;
  }
  data.credentials.forEach((c) => {
    const item = el("div", "item");
    const main = el("div", "main");
    main.append(el("div", "title", c.name || "Passkey"));
    main.append(el("div", "sub", c.lastUsedAtEpochMillis
      ? t("auth.lastUsed", { when: fmtDateTime(c.lastUsedAtEpochMillis) })
      : t("passkey.created", { when: fmtDateTime(c.createdAtEpochMillis) })));
    item.append(main);

    const del = el("button", "danger", t("common.delete"));
    del.onclick = async () => {
      if (!confirm(t("passkey.confirmRemove", { name: c.name || "Passkey" }))) return;
      if (await guard(() => api("/api/passkeys/" + encodeURIComponent(c.credentialId),
                                { method: "DELETE" }), t("passkey.removed"))) {
        await loadPasskeys();
      }
    };
    item.append(del);
    list.append(item);
  });
}

// ---------------------------------------------------------------- Konto

function renderAccount() {
  if (!currentUser) return;
  $("accountWho").textContent =
    t("auth.signedInAs", { name: currentUser.username })
    + (currentUser.isAdmin ? ` (${t("auth.admin")})` : "");
  $("usersCard").classList.toggle("hidden", !currentUser.isAdmin);
}

$("newTokenBtn").onclick = async () => {
  await guard(async () => {
    const result = await api("/api/auth/devices", {
      method: "POST",
      body: JSON.stringify({
        name: $("deviceTokenName").value.trim(),
        scope: $("tokenScope").value,
      }),
    });
    // Das Token gibt es nur dieses eine Mal - danach liegt nur noch sein Hash
    const box = $("tokenReveal");
    box.replaceChildren();
    box.append(el("div", null, t("auth.tokenOnce")));
    box.append(el("div", null, result.token));
    box.classList.remove("hidden");
    $("deviceTokenName").value = "";
    await loadTokens();
  });
};

async function loadTokens() {
  const tokens = await api("/api/auth/devices");
  const list = $("tokenList");
  list.replaceChildren();
  if (!tokens.length) {
    list.append(el("p", "muted", t("auth.noDevices")));
    return;
  }
  tokens.forEach((tok) => {
    const item = el("div", "item");
    const main = el("div", "main");
    main.append(el("div", "title", tok.name));
    main.append(el("div", "sub", tok.lastUsedAtEpochMillis
      ? t("auth.lastUsed", { when: fmtDateTime(tok.lastUsedAtEpochMillis) })
      : t("auth.neverUsed")));
    item.append(main);
    // Volles Recht fällt auf - es ist das, was man im Blick behalten sollte
    item.append(tok.scope === "read" ? badge(t("auth.scopeRead"), "neutral")
      : tok.scope === "ideas" ? badge(t("auth.scopeIdeas"), "info")
      : badge(t("auth.scopeFull"), "attention"));

    const revoke = el("button", "danger", t("auth.revoke"));
    revoke.onclick = async () => {
      if (!confirm(t("auth.confirmRevoke", { name: tok.name }))) return;
      if (await guard(() => api("/api/auth/devices/" + tok.tokenHash, { method: "DELETE" }))) {
        await loadTokens();
      }
    };
    item.append(revoke);
    list.append(item);
  });
}

async function loadAiConnections() {
  $("mcpUrl").textContent = location.origin + "/mcp";
  const grants = await api("/api/auth/connections");
  const list = $("aiList");
  list.replaceChildren();
  if (!grants.length) {
    list.append(el("p", "muted", t("ai.none")));
    return;
  }
  grants.forEach((g) => {
    const item = el("div", "item");
    const main = el("div", "main");
    main.append(el("div", "title", g.clientName));
    main.append(el("div", "sub", [
      g.host,
      t("ai.since", { when: fmtDateTime(g.createdAtEpochMillis) }),
      g.lastUsedAtEpochMillis
        ? t("auth.lastUsed", { when: fmtDateTime(g.lastUsedAtEpochMillis) })
        : t("auth.neverUsed"),
    ].filter(Boolean).join(" · ")));
    item.append(main);
    item.append(g.canWrite ? badge(t("ai.write"), "attention")
      : g.canSuggest ? badge(t("auth.scopeIdeas"), "info")
      : badge(t("auth.scopeRead"), "neutral"));
    const revoke = el("button", "danger", t("ai.disconnect"));
    revoke.onclick = async () => {
      if (!confirm(t("ai.confirm", { name: g.clientName }))) return;
      if (await guard(() => api("/api/auth/connections/" + g.id, { method: "DELETE" }))) {
        await loadAiConnections();
      }
    };
    item.append(revoke);
    list.append(item);
  });
}

$("newUserBtn").onclick = async () => {
  const ok = await guard(async () => {
    await api("/api/auth/users", {
      method: "POST",
      body: JSON.stringify({
        username: $("newUserName").value.trim(),
        password: $("newUserPass").value,
      }),
    });
  }, t("auth.userCreated"));
  if (ok) {
    $("newUserName").value = "";
    $("newUserPass").value = "";
    await loadUsers();
  }
};

async function loadUsers() {
  if (!currentUser?.isAdmin) return;
  const users = await api("/api/auth/users");
  const list = $("userList");
  list.replaceChildren();
  users.forEach((u) => {
    const item = el("div", "item");
    const main = el("div", "main");
    main.append(el("div", "title", u.username));
    main.append(el("div", "sub", fmtDateTime(u.createdAtEpochMillis)));
    item.append(main);
    if (u.isAdmin) item.append(badge(t("auth.admin"), "accent"));

    // Das eigene Konto bleibt stehen - sonst sperrt man sich selbst aus
    if (u.username !== currentUser.username) {
      const reset = el("button", null, t("auth.resetPassword"));
      reset.onclick = async () => {
        if (!confirm(t("auth.confirmResetPassword", { name: u.username }))) return;
        await guard(async () => {
          const r = await api(`/api/auth/users/${u.id}/password`, { method: "POST" });
          const box = $("userPasswordReveal");
          box.replaceChildren(
            el("span", null, t("auth.tempPassword", { name: u.username }) + " "),
            el("code", null, r.password));
          box.classList.remove("hidden");
          box.scrollIntoView({ behavior: "smooth", block: "center" });
        });
      };
      item.append(reset);
      const del = el("button", "danger", t("common.delete"));
      del.onclick = async () => {
        if (!confirm(t("auth.confirmDeleteUser", { name: u.username }))) return;
        if (await guard(() => api("/api/auth/users/" + u.id, { method: "DELETE" }),
                        t("auth.userDeleted"))) {
          await loadUsers();
        }
      };
      item.append(del);
    }
    list.append(item);
  });
}

async function refreshAll() {
  // Reihenfolge zählt: Bohnen und Geräte füllen die Auswahllisten der übrigen
  devices = await api("/api/devices");
  await loadBeans();
  fillSelect($("recipeDevice"), brewers(), { empty: t("brews.noDevice") });
  await loadRecipes();
  await Promise.all([loadDevices(), loadBrews(), loadStats(), loadDialIn()]);
  await loadHome();
  renderAccount();
  await loadPasskeys();
  await loadTokens();
  await loadAiConnections();
  await loadUsers();
}

// Das Tablet gleicht ab, wenn es in den Vordergrund kommt - die Web-UI würde
// davon sonst nichts mitbekommen. Deshalb regelmäßig nachladen, aber nur wenn
// der Tab sichtbar ist und gerade kein Formular offen steht: Ein Neuladen
// mitten im Tippen wäre ärgerlicher als eine Sekunde veraltete Anzeige.
const REFRESH_INTERVAL_MS = 30000;

function formOpen() {
  // Seit Bohne, Rezept und Gerät eigene Fenster haben, läuft jedes
  // Formular über showSheet - ein offenes Sheet ist die ganze Antwort.
  return !!openSheet;
}

async function autoRefresh() {
  if (document.hidden || formOpen() || !signedIn) return;
  if (document.querySelector("main").classList.contains("hidden")) return;
  try { await refreshAll(); } catch (_) { /* Server kurz weg - beim nächsten Mal */ }
}

setInterval(autoRefresh, REFRESH_INTERVAL_MS);
window.addEventListener("focus", autoRefresh);

checkAuthState().catch(() => showLogin());
