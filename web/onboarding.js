"use strict";

/* ==================================================================
   Erster Start, Tour und "Was ist neu"

   Nach den Empfehlungen von Apple (Onboarding schnell, optional, nur
   das Nötigste vorab) und Nielsen Norman (keine lange Kartenfolge vor
   dem Start; Hilfe dort, wo sie gebraucht wird):

   - Neue Konten sehen drei kurze Seiten: worum es geht, eine
     Einrichtung, die Arbeit spart, und das Angebot einer Tour. Jede
     Seite lässt sich überspringen. Übersprungen kommt es nicht wieder,
     ist aber unter Einstellungen → Hilfe erreichbar.
   - Auf der Startseite steht danach "Erste Schritte" und hakt sich von
     selbst ab, sobald etwas angelegt ist.
   - "Was ist neu" erscheint nur nach einem Update, nie beim ersten
     Start, und fasst verpasste Versionen zusammen.

   Welche Version jemand gesehen hat, steht am Konto (seenVersion),
   nicht im Browser - sonst käme das Willkommen auf jedem Gerät neu.

   Benutzt die Helfer aus app.js ($, el, t, api, showSheet ...).
   ================================================================== */

// ---------------------------------------------------------------- Symbole
// Einfache Linien im Stil der Navigation; der Schlüssel kommt aus changelog.json.
const INTRO_ICONS = {
  brew: ["M4 8h11a3 3 0 0 1 0 6h-1M4 8v6a4 4 0 0 0 4 4h3a4 4 0 0 0 4-4M7 2v3M11 2v3"],
  dialin: ["M4 17a8 8 0 1 1 16 0", "M12 17l4.2-4.6", "M10.6 17a1.4 1.4 0 1 0 2.8 0a1.4 1.4 0 1 0-2.8 0"],
  bean: ["M15.4 4.6c2.9 2 3.2 6.8.5 10.6s-7.3 5-10.2 3-3.2-6.8-.5-10.6 7.3-5 10.2-3z", "M8 15.5c1.6-1.2 2.2-2.4 2-4-.2-1.6.4-2.8 2-4"],
  recipe: ["M6.5 3.5h11a2 2 0 0 1 2 2v13a2 2 0 0 1-2 2h-11a2 2 0 0 1-2-2v-13a2 2 0 0 1 2-2z", "M8 8h8M8 12h8M8 16h5"],
  stats: ["M4 20h16", "M6 12h3v6H6zM11 7h3v11h-3zM16 14h3v4h-3z"],
  ai: ["M12 3l1.8 4.6L18.5 9l-4.7 1.6L12 15l-1.8-4.4L5.5 9l4.7-1.4z", "M18 15l.9 2.1 2.1.9-2.1.9-.9 2.1-.9-2.1-2.1-.9 2.1-.9z"],
  help: ["M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18z", "M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6v.6", "M12 17h.01"],
  tablet: ["M6.5 3h11A1.5 1.5 0 0 1 19 4.5v15a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 5 19.5v-15A1.5 1.5 0 0 1 6.5 3z", "M11 18h2"],
  tea: ["M4 20c0-6 3.5-10 9-10.5", "M20 5c0 6-3.6 9.5-8 9.5-1.6 0-2.8-.4-3.6-1.1C7.2 12 8 8.5 11 6.8 13.4 5.4 17 5.2 20 5z"],
  timer: ["M12 5a8 8 0 1 0 0 16a8 8 0 1 0 0-16z", "M12 9v4l2.5 2", "M10 2h4"],
  lock: ["M6.5 11h11v9h-11z", "M8.5 11V8a3.5 3.5 0 0 1 7 0v3"],
  check: ["M5 12.5l4.5 4.5L19 7.5"],
};

function introIcon(name) {
  const svg = svgEl("svg", {
    viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": "1.7",
    "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true",
  });
  (INTRO_ICONS[name] || INTRO_ICONS.check).forEach((d) => svg.append(svgEl("path", { d })));
  return svg;
}

/** Eine Zeile mit Symbol, Titel und Satz - für Willkommen und Neuigkeiten. */
function featureRow(icon, title, text) {
  const li = el("li", "feature");
  const badge = el("span", "feature-icon");
  badge.append(introIcon(icon));
  const body = el("div", "feature-text");
  body.append(el("strong", null, title));
  body.append(el("span", null, text));
  li.append(badge, body);
  return li;
}

// ---------------------------------------------------------------- Versionen

let changelog = null;

async function loadChangelog() {
  if (changelog) return changelog;
  const res = await fetch("/static/changelog.json", { credentials: "same-origin" });
  changelog = res.ok ? await res.json() : { versions: [] };
  return changelog;
}

const currentVersion = () => changelog?.versions?.[0]?.version || null;

/** Vergleicht "1.10.0" und "1.9.2" als Zahlen, nicht als Text. */
function compareVersions(a, b) {
  const pa = String(a).split(".").map((n) => parseInt(n, 10) || 0);
  const pb = String(b).split(".").map((n) => parseInt(n, 10) || 0);
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const d = (pa[i] || 0) - (pb[i] || 0);
    if (d) return d;
  }
  return 0;
}

async function markVersionSeen() {
  const version = currentVersion();
  if (!version || account.seenVersion === version) return;
  try { await savePreferences({ seenVersion: version }); } catch (_) { /* beim nächsten Mal */ }
}

/** Nach dem Anmelden: Willkommen, Neuigkeiten oder nichts. */
async function introAfterSignIn() {
  await loadChangelog();
  const version = currentVersion();
  $("appVersion").textContent = version ? t("help.version", { version }) : "";
  if (!version || account.kind !== "user") return;

  const seen = account.seenVersion;
  if (!seen) {
    // Ein leeres Tagebuch heißt: zum ersten Mal hier. Wer schon Brews hat,
    // nutzt BrewLog von vor dieser Funktion und bekommt nur das Neueste.
    const fresh = !allBrews.length && !beans.length;
    if (fresh) openWelcome();
    else showWhatsNew(changelog.versions.slice(0, 1));
    return;
  }
  const missed = changelog.versions.filter((v) => compareVersions(v.version, seen) > 0);
  if (missed.length) showWhatsNew(missed);
}

// ---------------------------------------------------------------- Was ist neu

function showWhatsNew(versions) {
  const lang = currentLang();
  const body = $("whatsNewBody");
  body.replaceChildren();
  const several = versions.length > 1;
  versions.forEach((v) => {
    if (several || v.date) {
      const date = v.date ? new Date(v.date + "T12:00:00").toLocaleDateString(dateLocale(),
        { day: "numeric", month: "long", year: "numeric" }) : "";
      body.append(el("p", "whats-new-version",
        [t("help.version", { version: v.version }), date].filter(Boolean).join(" · ")));
    }
    const list = el("ul", "feature-list");
    v.items.forEach((item) => {
      const [title, text] = item[lang] || item.de;
      list.append(featureRow(item.icon, title, text));
    });
    body.append(list);
    if (v.url) {
      const link = el("a", "whats-new-link", t("whatsNew.more"));
      link.href = v.url;
      link.target = "_blank";
      link.rel = "noopener";
      body.append(link);
    }
  });
  showSheet("whatsNewSheet");
  // Einmal gezeigt ist gesehen - auch wenn es weggewischt wird
  markVersionSeen();
}

$("whatsNewClose").onclick = () => hideSheet();
$("whatsNewOk").onclick = () => hideSheet();
$("helpWhatsNew").onclick = async () => {
  await loadChangelog();
  if (changelog.versions.length) showWhatsNew(changelog.versions);
};

// ---------------------------------------------------------------- Willkommen

const WELCOME_FEATURES = [
  ["brew", "welcome.f1Title", "welcome.f1Text"],
  ["dialin", "welcome.f2Title", "welcome.f2Text"],
  ["bean", "welcome.f3Title", "welcome.f3Text"],
  ["stats", "welcome.f4Title", "welcome.f4Text"],
];

/* Startauswahl: die Geräte und Rezepte, mit denen die Android-App ihre
   erste Datenbank befüllt hat (SeedData.kt) - Namen, Ratios, Schritte wie
   dort. Die App legte alle an; hier wählt man, was man wirklich hat. Für
   Tee, den es damals noch nicht gab, drei Gefäße dazu.
   Ratio wie in der Geräteliste: Espresso Ausbeute je Gramm Kaffee, sonst
   Wasser je Gramm. */
const STARTER_DEVICES = [
  { id: "espresso", name: { de: "Siebträger", en: "Espresso machine" }, category: "ESPRESSO", kind: "COFFEE", ratio: 2 },
  { id: "v60", name: "Hario V60", category: "POUR_OVER", kind: "COFFEE", ratio: 16 },
  { id: "chemex", name: "Chemex", category: "POUR_OVER", kind: "COFFEE", ratio: 16 },
  { id: "kalita", name: "Kalita Wave", category: "POUR_OVER", kind: "COFFEE", ratio: 15 },
  { id: "melitta", name: { de: "Melitta Handfilter", en: "Melitta filter" }, category: "POUR_OVER", kind: "COFFEE", ratio: 16 },
  { id: "aeropress", name: "AeroPress", category: "IMMERSION", kind: "COFFEE", ratio: 15 },
  { id: "frenchpress", name: "French Press", category: "IMMERSION", kind: "COFFEE", ratio: 15 },
  { id: "moka", name: "Moka Pot", category: "MOKA_POT", kind: "COFFEE", ratio: 10 },
  { id: "clever", name: "Clever Dripper", category: "IMMERSION", kind: "COFFEE", ratio: 15 },
  { id: "coldbrew", name: "Cold Brew", category: "COLD_BREW", kind: "COFFEE", ratio: 8 },
  { id: "syphon", name: "Syphon", category: "OTHER", kind: "COFFEE", ratio: 15 },
  { id: "gaiwan", name: "Gaiwan", category: "GAIWAN", kind: "TEA", ratio: 20 },
  { id: "kyusu", name: "Kyusu", category: "KYUSU", kind: "TEA", ratio: 30 },
  { id: "teapot", name: { de: "Teekanne", en: "Teapot" }, category: "TEAPOT", kind: "TEA", ratio: 50 },
];

const STARTER_RECIPES = [
  {
    id: "v60-46", device: "v60", dose: 20, yield: 300, temp: 93,
    de: {
      name: "V60 – 4:6 Methode", grind: "Mittel-Fein",
      notes: "Nach Tetsu Kasuya. Erste Güsse steuern Süße/Säure, spätere Güsse steuern die Stärke.",
      steps: [[0, "Blooming – auf 60g aufgießen", 60], [45, "Auf 120g aufgießen", 60],
              [90, "Auf 200g aufgießen", 80], [135, "Auf 300g aufgießen", 100],
              [210, "Fertig – abtropfen lassen", null]],
    },
    en: {
      name: "V60 – 4:6 method", grind: "Medium-fine",
      notes: "After Tetsu Kasuya. The first pours steer sweetness/acidity, the later pours the strength.",
      steps: [[0, "Bloom – pour to 60g", 60], [45, "Pour to 120g", 60],
              [90, "Pour to 200g", 80], [135, "Pour to 300g", 100],
              [210, "Done – let it drain", null]],
    },
  },
  {
    id: "espresso", device: "espresso", dose: 18, yield: 36, temp: 93,
    de: {
      name: "Espresso – Klassisch", grind: "Fein", notes: "Ziel: 1:2 Ratio in 25–30 Sekunden.",
      steps: [[0, "Puck verteilen (WDT) und mittig tampen", null], [0, "Extraktion starten", null],
              [27, "Bei ca. 36g stoppen", null]],
    },
    en: {
      name: "Espresso – Classic", grind: "Fine", notes: "Target: 1:2 ratio in 25–30 seconds.",
      steps: [[0, "Distribute the puck (WDT) and tamp level", null], [0, "Start the extraction", null],
              [27, "Stop at about 36g", null]],
    },
  },
  {
    id: "frenchpress", device: "frenchpress", dose: 20, yield: 300, temp: 95,
    de: {
      name: "French Press – Standard", grind: "Grob",
      notes: "Nach James Hoffmann: 4 Minuten ziehen lassen, Kruste abschöpfen.",
      steps: [[0, "Wasser aufgießen, kurz umrühren", null], [240, "Kruste abschöpfen", null],
              [480, "Langsam abgießen, Satz zurücklassen", null]],
    },
    en: {
      name: "French Press – Standard", grind: "Coarse",
      notes: "After James Hoffmann: steep for 4 minutes, skim the crust.",
      steps: [[0, "Pour the water, stir briefly", null], [240, "Skim the crust", null],
              [480, "Pour slowly, leave the sediment behind", null]],
    },
  },
];

const localized = (v) => (typeof v === "string" ? v : v[currentLang()] || v.de);
const starterDevice = (id) => STARTER_DEVICES.find((d) => d.id === id);
const kindFits = (kind, deviceKind) =>
  kind === "both" || (kind === "tea") === (deviceKind === "TEA");

const welcome = { page: 0, kind: "coffee", devices: new Set(), recipes: new Set(), timing: "pump", busy: false };
const WELCOME_PAGES = 3;

function openWelcome() {
  welcome.page = 0;
  // Bewusst nichts vorgewählt: diese Antwort stellt das Inventar ein.
  // Wer schon festgelegt hat (Einführung erneut angesehen), sieht seine Wahl.
  const stored = localStorage.getItem(INVENTORY_STORAGE);
  welcome.kind = stored && stored !== "auto" ? stored : null;
  welcome.devices = new Set();
  welcome.recipes = new Set();
  welcome.createdRecipes = 0;
  welcome.timing = firstDropSeconds > 0 ? "drops" : "pump";
  const list = $("welcomeFeatures");
  list.replaceChildren(...WELCOME_FEATURES.map(([icon, title, text]) =>
    featureRow(icon, t(title), t(text))));
  renderWelcome();
  showSheet("welcomeSheet");
}

function renderWelcome() {
  document.querySelectorAll("#welcomeSheet .welcome-page").forEach((page) => {
    page.classList.toggle("hidden", Number(page.dataset.page) !== welcome.page);
  });
  $("welcomeDots").replaceChildren(...Array.from({ length: WELCOME_PAGES }, (_, i) =>
    el("span", i === welcome.page ? "dot on" : "dot")));
  const last = welcome.page === WELCOME_PAGES - 1;
  $("welcomeSkip").classList.toggle("invisible", last);
  $("welcomeNext").textContent = t(last ? "welcome.tour" : (welcome.page === 1 ? "welcome.setupDone" : "welcome.next"));
  $("welcomeExplore").classList.toggle("hidden", !last);
  $("welcomeNext").disabled = false;
  if (welcome.page === 1) renderWelcomeSetup();
  if (last) {
    const devicesMade = welcome.devices.size;
    const recipesMade = welcome.createdRecipes || 0;
    $("welcomeReadyText").textContent = devicesMade
      ? t(recipesMade ? "welcome.readyWithRecipes" : "welcome.readyWithDevices",
          { count: devicesMade, recipes: recipesMade })
      : t("welcome.readyText");
  }
  // Fokus an den Anfang der neuen Seite, damit Screenreader sie vorlesen
  const sheet = $("welcomeSheet");
  sheet.querySelector(".sheet-body").scrollTop = 0;
  sheet.focus({ preventScroll: true });
}

function renderWelcomeSetup() {
  document.querySelectorAll("#welcomeKind button").forEach((b) => {
    b.classList.toggle("on", b.dataset.value === welcome.kind);
    b.setAttribute("aria-pressed", String(b.dataset.value === welcome.kind));
  });
  // Erst die Art, dann alles, was davon abhängt
  const chosenKind = !!welcome.kind;
  $("welcomeNext").disabled = !chosenKind;
  $("welcomeSetupRest").classList.toggle("hidden", !chosenKind);
  if (!chosenKind) return;

  const chip = (text, on, onToggle) => {
    const c = el("button", "chip", text);
    c.type = "button";
    c.classList.toggle("on", on);
    c.setAttribute("aria-pressed", String(on));
    c.onclick = onToggle;
    return c;
  };

  // Geräte und Rezepte nur vorschlagen, solange noch keine da sind - wer
  // die Einführung später erneut ansieht, bekommt keine Doppelten.
  const offerDevices = !devices.length;
  $("welcomeDevicesWrap").classList.toggle("hidden", !offerDevices);
  $("welcomeDevices").replaceChildren(...STARTER_DEVICES
    .filter((d) => kindFits(welcome.kind, d.kind))
    .map((d) => chip(localized(d.name), welcome.devices.has(d.id), () => {
      if (welcome.devices.has(d.id)) {
        welcome.devices.delete(d.id);
        // Ohne sein Gerät hätte das Rezept keinen Platz
        STARTER_RECIPES.forEach((r) => { if (r.device === d.id) welcome.recipes.delete(r.id); });
      } else {
        welcome.devices.add(d.id);
      }
      renderWelcomeSetup();
    })));

  const offerRecipes = !recipes.length && offerDevices && welcome.kind !== "tea";
  $("welcomeRecipesWrap").classList.toggle("hidden", !offerRecipes);
  $("welcomeRecipes").replaceChildren(...STARTER_RECIPES.map((r) => {
    const texts = r[currentLang()] || r.de;
    return chip(texts.name, welcome.recipes.has(r.id), () => {
      if (welcome.recipes.has(r.id)) welcome.recipes.delete(r.id);
      else {
        welcome.recipes.add(r.id);
        welcome.devices.add(r.device);   // das Rezept bringt sein Gerät mit
      }
      renderWelcomeSetup();
    });
  }));

  // Die Frage nach der Uhr betrifft nur den Siebträger
  const espresso = [...welcome.devices].some((id) => starterDevice(id)?.category === "ESPRESSO")
    || devices.some((d) => d.category === "ESPRESSO");
  $("welcomeTimingWrap").classList.toggle("hidden", !espresso || welcome.kind === "tea");
  document.querySelectorAll("#welcomeTiming button").forEach((b) =>
    b.classList.toggle("on", b.dataset.value === welcome.timing));
}

$("welcomeKind").addEventListener("click", (e) => {
  const value = e.target.closest("button")?.dataset.value;
  if (!value) return;
  welcome.kind = value;
  // Sofort übernehmen: Symbol und Name des Inventars wechseln sichtbar mit
  localStorage.setItem(INVENTORY_STORAGE, value);
  $("inventorySelect").value = value;
  applyInventoryMode();
  // Abgewählte Art: ihre Geräte und Rezepte nicht stillschweigend mit anlegen
  STARTER_DEVICES.forEach((d) => { if (!kindFits(value, d.kind)) welcome.devices.delete(d.id); });
  STARTER_RECIPES.forEach((r) => { if (!welcome.devices.has(r.device)) welcome.recipes.delete(r.id); });
  renderWelcomeSetup();
});

$("welcomeTiming").addEventListener("click", (e) => {
  const value = e.target.closest("button")?.dataset.value;
  if (!value) return;
  welcome.timing = value;
  renderWelcomeSetup();
});

/** Übernimmt die Auswahl der zweiten Seite. */
async function applyWelcomeSetup() {
  // Inventar: dasselbe wie die Auswahl in den Einstellungen
  localStorage.setItem(INVENTORY_STORAGE, welcome.kind);
  $("inventorySelect").value = welcome.kind;
  applyInventoryMode();

  // isCustom 0 wie bei den Geräten der App: Vorgaben, keine Eigenbauten
  const chosen = STARTER_DEVICES.filter((d) => welcome.devices.has(d.id));
  const created = {};
  for (const d of chosen) {
    const row = await api("/api/devices", {
      method: "POST",
      body: JSON.stringify({
        name: localized(d.name), kind: d.kind, category: d.category,
        defaultRatio: d.ratio, isCustom: 0,
      }),
    });
    created[d.id] = row.uuid;
  }
  const chosenRecipes = STARTER_RECIPES.filter((r) => welcome.recipes.has(r.id) && created[r.device]);
  for (const r of chosenRecipes) {
    const texts = r[currentLang()] || r.de;
    await api("/api/recipes", {
      method: "POST",
      body: JSON.stringify({
        name: texts.name, deviceUuid: created[r.device], doseGrams: r.dose,
        targetYieldGrams: r.yield, waterTempCelsius: r.temp, grindSetting: texts.grind,
        notes: texts.notes, isFavorite: 0, isMilkDrink: 0,
        steps: texts.steps.map(([at, instruction, water]) =>
          ({ timeOffsetSeconds: at, instruction, waterAmountGrams: water })),
      }),
    });
  }
  welcome.createdRecipes = chosenRecipes.length;
  const espresso = chosen.some((d) => d.category === "ESPRESSO")
    || devices.some((d) => d.category === "ESPRESSO");
  if (espresso && welcome.kind !== "tea") {
    const wanted = welcome.timing === "drops" ? (firstDropSeconds || 8) : 0;
    if (wanted !== firstDropSeconds) {
      const r = await savePreferences({ firstDropSeconds: wanted });
      firstDropSeconds = r.firstDropSeconds;
      renderTiming();
    }
  }
  // Startseite und Listen folgen der neuen Art (Zahlen, Überschriften)
  await refreshAll();
}

async function finishWelcome(startTour) {
  hideSheet();
  await markVersionSeen();
  if (startTour) setTimeout(startTour, 350);
}

$("welcomeNext").onclick = async () => {
  if (welcome.busy) return;
  if (welcome.page === 1) {
    welcome.busy = true;
    $("welcomeNext").disabled = true;
    const ok = await guard(applyWelcomeSetup);
    welcome.busy = false;
    $("welcomeNext").disabled = false;
    if (!ok) return;
  }
  if (welcome.page < WELCOME_PAGES - 1) {
    welcome.page += 1;
    renderWelcome();
  } else {
    finishWelcome(startTour);
  }
};
$("welcomeExplore").onclick = () => finishWelcome(null);
$("welcomeSkip").onclick = () => finishWelcome(null);
$("helpWelcome").onclick = () => openWelcome();

// Weggewischt oder daneben getippt zählt wie Überspringen
document.addEventListener("sheetclosed", (e) => {
  if (e.detail === "welcomeSheet") markVersionSeen();
});

// ---------------------------------------------------------------- Tour

const isShown = (node) => {
  if (!node) return false;
  const r = node.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && getComputedStyle(node).visibility !== "hidden";
};
const firstShown = (...selectors) =>
  selectors.map((s) => document.querySelector(s)).find(isShown) || null;

const TOUR_STEPS = [
  { target: () => firstShown("#navNewBrew", "#homeStartBrew"), title: "tour.brewTitle", text: "tour.brewText" },
  { target: () => firstShown('nav button[data-view="beans"]'), title: "tour.beansTitle", text: "tour.beansText" },
  { target: () => firstShown('nav button[data-view="dialin"]'), title: "tour.dialinTitle", text: "tour.dialinText" },
  { target: () => firstShown("#homeChecklist"), title: "tour.startTitle", text: "tour.startText", optional: true },
  { target: () => firstShown("#navMenu", 'nav button[data-view="settings"]'), title: "tour.moreTitle", text: "tour.moreText" },
];

const tour = { steps: [], index: 0, focusBefore: null };

function startTour() {
  if (openSheet) hideSheet();
  // Auf der Startseite stehen alle Ziele
  const home = document.querySelector('nav button[data-view="home"]');
  if (viewFromHash() !== "home") home.click();
  tour.steps = TOUR_STEPS.filter((s) => !s.optional || s.target());
  tour.index = 0;
  tour.focusBefore = document.activeElement;
  $("tour").classList.remove("hidden");
  BEHIND_SHEET().forEach((n) => n && (n.inert = true));
  renderTourStep();
}

function endTour() {
  $("tour").classList.add("hidden");
  BEHIND_SHEET().forEach((n) => n && (n.inert = false));
  if (tour.focusBefore && document.contains(tour.focusBefore)) tour.focusBefore.focus({ preventScroll: true });
}

function renderTourStep() {
  const step = tour.steps[tour.index];
  const last = tour.index === tour.steps.length - 1;
  $("tourStep").textContent = t("tour.step", { n: tour.index + 1, total: tour.steps.length });
  $("tourTitle").textContent = t(step.title);
  $("tourText").textContent = t(step.text);
  $("tourNext").textContent = t(last ? "tour.done" : "welcome.next");
  $("tourSkip").classList.toggle("invisible", last);
  placeTour();
  $("tourBubble").focus({ preventScroll: true });
}

/** Lichtkegel auf das Ziel, Blase darüber oder darunter - je nachdem,
    wo mehr Platz ist. Ohne sichtbares Ziel steht die Blase mittig. */
function placeTour() {
  if ($("tour").classList.contains("hidden")) return;
  const step = tour.steps[tour.index];
  const target = step.target();
  const spot = $("tourSpot");
  const bubble = $("tourBubble");
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const margin = 12;

  if (!target) {
    spot.classList.add("centered");
    bubble.style.left = `${Math.max(margin, (vw - bubble.offsetWidth) / 2)}px`;
    bubble.style.top = `${Math.max(margin, (vh - bubble.offsetHeight) / 2)}px`;
    return;
  }
  target.scrollIntoView({ block: "nearest" });
  const r = target.getBoundingClientRect();
  const pad = 6;
  spot.classList.remove("centered");
  spot.style.left = `${r.left - pad}px`;
  spot.style.top = `${r.top - pad}px`;
  spot.style.width = `${r.width + 2 * pad}px`;
  spot.style.height = `${r.height + 2 * pad}px`;

  const bw = bubble.offsetWidth;
  const bh = bubble.offsetHeight;
  const below = vh - r.bottom;
  const top = below >= bh + 2 * margin || below > r.top
    ? Math.min(r.bottom + pad + margin, vh - bh - margin)
    : Math.max(margin, r.top - pad - margin - bh);
  const left = Math.min(Math.max(margin, r.left + r.width / 2 - bw / 2), vw - bw - margin);
  bubble.style.left = `${left}px`;
  bubble.style.top = `${top}px`;
}

$("tourNext").onclick = () => {
  if (tour.index < tour.steps.length - 1) {
    tour.index += 1;
    renderTourStep();
  } else {
    endTour();
  }
};
$("tourSkip").onclick = endTour;
$("helpTour").onclick = startTour;
window.addEventListener("resize", placeTour);
document.addEventListener("keydown", (e) => {
  if ($("tour").classList.contains("hidden")) return;
  if (e.key === "Escape") endTour();
  // Fokus bleibt in der Blase: nur ihre zwei Knöpfe
  if (e.key === "Tab") {
    const buttons = [$("tourSkip"), $("tourNext")].filter((b) => !b.classList.contains("invisible"));
    const i = buttons.indexOf(document.activeElement);
    e.preventDefault();
    const next = e.shiftKey ? (i <= 0 ? buttons.length - 1 : i - 1) : (i + 1) % buttons.length;
    buttons[next].focus();
  }
});

// ---------------------------------------------------------------- Erste Schritte

function openFromView(view, button) {
  document.querySelector(`nav button[data-view="${view}"]`).click();
  $(button).click();
}

function checklistItems() {
  const mode = inventoryMode();
  const items = [
    { done: devices.length > 0, title: "start.device", hint: "start.deviceHint",
      action: () => openFromView("devices", "newDeviceBtn") },
    { done: beans.length > 0, title: mode === "tea" ? "start.tea" : (mode === "both" ? "start.beanOrTea" : "start.bean"),
      hint: "start.beanHint", action: () => openFromView("beans", "newBeanBtn") },
    { done: allBrews.length > 0, title: "start.brew", hint: "start.brewHint",
      action: () => openBrewForm() },
  ];
  // Dial-In rechnet nur mit Kaffee
  if (mode !== "tea") {
    items.push({ done: allBrews.some((b) => b.isDialIn), title: "start.dialin", hint: "start.dialinHint",
      action: () => document.querySelector('nav button[data-view="dialin"]').click() });
  }
  return items;
}

function renderChecklist() {
  const items = checklistItems();
  const doneCount = items.filter((i) => i.done).length;
  const complete = doneCount === items.length;
  const show = !account.checklistHidden && !complete && account.kind === "user";
  $("homeChecklist").classList.toggle("hidden", !show);
  $("helpChecklist").classList.toggle("hidden", !account.checklistHidden || complete);
  if (!show) return;

  $("checklistProgress").textContent = t("start.progress", { done: doneCount, total: items.length });
  $("checklistBar").style.width = `${Math.round((doneCount / items.length) * 100)}%`;
  const list = $("checklistItems");
  list.replaceChildren();
  items.forEach((item) => {
    const row = el("button", "checklist-item" + (item.done ? " done" : ""));
    row.type = "button";
    const mark = el("span", "check-mark");
    if (item.done) mark.append(introIcon("check"));
    const text = el("span", "checklist-text");
    text.append(el("strong", null, t(item.title)));
    text.append(el("span", null, t(item.hint)));
    row.append(mark, text);
    if (item.done) {
      row.disabled = true;
      row.setAttribute("aria-label", `${t(item.title)} – ${t("start.doneLabel")}`);
    } else {
      row.append(el("span", "chevron", "›"));
      row.onclick = item.action;
    }
    list.append(row);
  });
}

$("checklistHide").onclick = async () => {
  await guard(() => savePreferences({ checklistHidden: true }));
  renderChecklist();
  toast(t("start.hidden"), t("common.undo"), async () => {
    await guard(() => savePreferences({ checklistHidden: false }));
    renderChecklist();
  });
};

$("helpChecklist").onclick = async () => {
  await guard(() => savePreferences({ checklistHidden: false }));
  renderChecklist();
  document.querySelector('nav button[data-view="home"]').click();
};
