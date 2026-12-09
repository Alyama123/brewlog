"""Dial-In-Empfehlungen.

Die erste Fassung schloss allein vom Geschmack auf den Mahlgrad: sauer =>
feiner, bitter => gröber. Das ist zu grob. Sauer heißt zwar unterextrahiert,
aber *warum* unterextrahiert wurde, verrät erst die Durchlaufzeit:

  * sauer und zu schnell  -> zu grob gemahlen, feiner hilft
  * sauer im Zielfenster  -> eher Ratio zu kurz oder Wasser zu kalt
  * sauer und zu langsam  -> feiner mahlen macht es schlimmer. Dann steckt
                             meist Kanalbildung, zu kaltes Wasser oder eine zu
                             kurze Ratio dahinter.

Ebenso ist bitter bei *kurzer* Zeit kein Mahlgradproblem, sondern deutet auf zu
heißes Wasser oder eine dunkle Röstung.

Die Texte liegen in `messages.py` in Deutsch und Englisch; hier steht nur die
Entscheidungslogik. Geprüft gegen `docs/dialin-cases-v2.json`. Die Android-App
nutzt noch die erste Fassung (`docs/dialin-cases.json`) – bis sie nachgezogen
ist, können App und Web-UI unterschiedliche Empfehlungen geben.
"""

from __future__ import annotations

from typing import Any

from .messages import translator

ESPRESSO = "ESPRESSO"

# Zielfenster der Durchlaufzeit in Sekunden.
# Beim Espresso hängt es von der Ratio ab: Ein Ristretto läuft kürzer, ein Lungo
# legitim länger. Ohne diese Staffelung würde jeder Lungo als "zu langsam"
# gelten. Für die übrigen Methoden sind die Fenster bewusst weit – dort streuen
# Rezepte so stark, dass die Zeit nur bei groben Ausreißern etwas aussagt.
ESPRESSO_WINDOWS = [
    (1.5, (20, 28)),    # bis 1:1.5  – Ristretto
    (2.5, (25, 32)),    # bis 1:2.5  – klassisch
    (99.0, (30, 42)),   # darüber    – Lungo
]
OTHER_WINDOWS = {
    "POUR_OVER": (150, 260),
    "IMMERSION": (180, 330),
    "MOKA_POT": (240, 360),
}

# Sinnvoller Temperaturbereich für die Brühgruppe
TEMP_MIN = 90.0
TEMP_MAX = 96.0

FAST, ON_TARGET, SLOW, UNKNOWN = "FAST", "ON_TARGET", "SLOW", "UNKNOWN"


def _fmt(value: float) -> str:
    return f"{value:.1f}"


def _fmt_time(seconds: int) -> str:
    return f"{seconds // 60}:{seconds % 60:02d}"


def target_window(device_category: str, ratio: float,
                  first_drop_seconds: int = 0) -> tuple[int, int] | None:
    """Zielfenster der Durchlaufzeit, oder None wenn die Zeit nichts aussagt.

    Die Espresso-Fenster gelten ab Pumpenstart. Wer ab den ersten Tropfen
    misst, dessen Zeiten sind um die Vorlaufzeit kürzer - also wandert das
    Fenster um genau diesen Betrag nach vorn. Die gemessenen Zeiten bleiben
    unangetastet, damit jede Zahl, die der Nutzer liest, in seiner eigenen
    Messweise steht.
    """
    if device_category == ESPRESSO:
        window = ESPRESSO_WINDOWS[-1][1]
        for limit, candidate in ESPRESSO_WINDOWS:
            if ratio <= limit:
                window = candidate
                break
        shift = max(0, int(first_drop_seconds or 0))
        return (max(1, window[0] - shift), max(2, window[1] - shift))
    # Filter, Moka und Co. haben keine "ersten Tropfen" im selben Sinn
    return OTHER_WINDOWS.get(device_category)


def flow_phase(seconds: int, window: tuple[int, int] | None) -> str:
    if window is None or seconds <= 0:
        return UNKNOWN
    low, high = window
    if seconds < low:
        return FAST
    if seconds > high:
        return SLOW
    return ON_TARGET


# Vorlauf, wenn ein Brew ab den ersten Tropfen gemessen ist, in den
# Einstellungen aber "ab Pumpenstart" steht - dort ist dann keine Zahl hinterlegt.
FIRST_DROP_FALLBACK = 8


def drop_offset(brew: dict[str, Any], first_drop_seconds: int = 0) -> int:
    """Um wie viele Sekunden die Zeit dieses Brews nach Pumpenstart beginnt.

    Seit es den Umschalter am Brew gibt, kann jeder Brew anders gemessen
    sein. Ohne Angabe gilt, was in den Einstellungen steht - so waren alle
    älteren Brews gemeint.
    """
    configured = max(0, int(first_drop_seconds or 0))
    timed_from = brew.get("timedFrom")
    if timed_from == "PUMP":
        return 0
    if timed_from == "FIRST_DROP":
        return configured or FIRST_DROP_FALLBACK
    return configured


def suggest(
    brew: dict[str, Any],
    device_category: str,
    bean: dict[str, Any] | None = None,
    lang: str | None = None,
    first_drop_seconds: int = 0,
) -> dict[str, Any]:
    """Leitet aus dem letzten Brew die nächste Anpassung ab.

    `first_drop_seconds` ist die Vorlaufzeit aus den Einstellungen; ob sie
    für diesen Brew gilt, entscheidet dessen eigener Zeitbezug.
    """
    shift = drop_offset(brew, first_drop_seconds)
    result = _suggest(brew, device_category, bean, lang, shift)
    # Die Oberfläche schreibt dazu, wenn das Fenster verschoben ist
    result["fromDrops"] = shift > 0 and device_category == ESPRESSO
    return result


def _suggest(
    brew: dict[str, Any],
    device_category: str,
    bean: dict[str, Any] | None,
    lang: str | None,
    first_drop_seconds: int,
) -> dict[str, Any]:
    t = translator(lang)

    sour = int(brew.get("sourness") or 0)
    bitter = int(brew.get("bitterness") or 0)
    strength = int(brew.get("strength") or 0)
    rating = int(brew.get("rating") or 0)
    dose = float(brew.get("doseGrams") or 0)
    yield_ = float(brew.get("yieldGrams") or 0)
    time_s = int(brew.get("brewTimeSeconds") or 0)
    temp = float(brew.get("waterTempCelsius") or 0)
    grind = (brew.get("grindSetting") or "").strip()

    is_espresso = device_category == ESPRESSO
    ratio = (yield_ / dose) if dose > 0 else 0.0
    window = target_window(device_category, ratio, first_drop_seconds)
    phase = flow_phase(time_s, window)
    window_text = _window_text(window, t)

    balanced = sour == 0 and bitter == 0 and strength == 0
    only_minor = sour <= 1 and bitter <= 1 and strength == 0

    if (balanced or only_minor) and rating >= 4:
        return _result(
            title=t("dialed_in.title"),
            reasoning=t("dialed_in.reasoning"),
            bullets=[
                t("dialed_in.grind", grind=grind or "–"),
                t("dialed_in.dose", dose=_fmt(dose)),
                t("dialed_in.yield", yield_=_fmt(yield_), ratio=f"{ratio:.1f}"),
                t("dialed_in.time", time=_fmt_time(time_s)),
            ],
            grind="SAME", dose=dose, yield_=yield_, time_s=time_s, temp=temp,
            phase=phase, window=window, ratio=ratio, dialed_in=True,
        )

    bullets: list[str] = []
    grind_direction = "SAME"
    s_time, s_dose, s_yield, s_temp = time_s, dose, yield_, temp
    title = t("minor.title")
    reasoning = ""

    # ----------------------------------------------------------- Kanalbildung
    if sour > 0 and bitter > 0:
        title = t("channeling.title")
        reasoning = t("channeling.reasoning")
        prefix = "channeling.espresso" if is_espresso else "channeling.filter"
        bullets += [t(f"{prefix}.{n}") for n in (1, 2, 3)]
        if phase == SLOW:
            grind_direction = "COARSER"
            bullets.append(t("channeling.slow", time=_fmt_time(time_s)))

    # ------------------------------------------------------------------ sauer
    elif sour > 0:
        if phase == FAST:
            title = t("sour_fast.title")
            grind_direction = "FINER"
            reasoning = t("sour_fast.reasoning", time=_fmt_time(time_s), window=window_text)
            bullets.append(t("sour_fast.finer"))
            if is_espresso:
                s_time = min(time_s + 3, (window or (0, 40))[1])
                bullets.append(t("sour_fast.espresso"))
            else:
                bullets.append(t("sour_fast.filter"))

        elif phase == SLOW:
            # Der eigentliche Kern der Überarbeitung: Hier wäre feiner falsch.
            title = t("sour_slow.title")
            grind_direction = "COARSER"
            reasoning = t("sour_slow.reasoning", time=_fmt_time(time_s), window=window_text)
            bullets += [t("sour_slow.coarser"), t("sour_slow.puck")]
            if temp and temp < 94:
                s_temp = min(temp + 1.5, TEMP_MAX)
                bullets.append(t("temp.up", temp=_fmt(s_temp)))
            if is_espresso and ratio and ratio < 2.0:
                s_yield = round(dose * 2.0, 1)
                bullets.append(t("ratio.extend", ratio=f"{ratio:.1f}", target=_fmt(s_yield)))

        else:  # ON_TARGET oder ohne verwertbare Zeit
            title = t("sour_ontarget.title")
            reasoning = t("sour_ontarget.reasoning")
            if is_espresso and ratio and ratio < 1.8:
                s_yield = round(dose * 2.0, 1)
                bullets.append(
                    t("sour_ontarget.ratio", ratio=f"{ratio:.1f}", target=_fmt(s_yield))
                )
            if temp and temp < 94:
                s_temp = min(temp + 1.5, TEMP_MAX)
                bullets.append(t("temp.up", temp=_fmt(s_temp)))
            if not bullets:
                grind_direction = "FINER"
                bullets.append(t("sour_ontarget.finer"))
            else:
                bullets.append(t("sour_ontarget.hold"))

    # ----------------------------------------------------------------- bitter
    elif bitter > 0:
        if phase == SLOW:
            title = t("bitter_slow.title")
            grind_direction = "COARSER"
            reasoning = t("bitter_slow.reasoning", time=_fmt_time(time_s), window=window_text)
            bullets.append(t("bitter_slow.coarser"))
            if is_espresso:
                s_time = max(time_s - 3, (window or (15, 0))[0])

        elif phase == FAST:
            title = t("bitter_fast.title")
            reasoning = t("bitter_fast.reasoning")
            if temp and temp > 92:
                s_temp = max(temp - 2, TEMP_MIN)
                bullets.append(t("temp.down", temp=_fmt(s_temp)))
            bullets += [t("bitter_fast.roast"), t("bitter_fast.hold")]

        else:
            title = t("bitter_ontarget.title")
            reasoning = t("bitter_ontarget.reasoning")
            if temp and temp > 92:
                s_temp = max(temp - 1.5, TEMP_MIN)
                bullets.append(t("temp.down", temp=_fmt(s_temp)))
            if is_espresso and ratio and ratio > 2.2:
                s_yield = round(dose * 2.0, 1)
                bullets.append(
                    t("bitter_ontarget.ratio", ratio=f"{ratio:.1f}", target=_fmt(s_yield))
                )
            if not bullets:
                grind_direction = "COARSER"
                bullets.append(t("bitter_ontarget.coarser"))

    # ----------------------------------------------------------------- Stärke
    if strength < 0:
        if not reasoning:
            title = t("weak.title")
            reasoning = t("weak.reasoning")
        step = 0.5 if is_espresso else 1.0
        bullets.append(t("weak.dose", step=_fmt(step)))
        s_dose = dose + step
    elif strength > 0:
        if not reasoning:
            title = t("strong.title")
            reasoning = t("strong.reasoning")
        bullets.append(t("strong.yield"))
        s_yield = yield_ + (2.0 if is_espresso else 10.0)

    # ------------------------------------------------- Bohnenalter als Hinweis
    age_note = _bean_age_note(bean, t)
    if age_note and (sour > 0 or rating <= 2):
        bullets.append(age_note)

    if not bullets:
        title = t("minor.title")
        reasoning = t("minor.reasoning")
        bullets += [t("minor.one"), t("minor.note")]

    return _result(
        title=title, reasoning=reasoning, bullets=bullets,
        grind=grind_direction, dose=s_dose, yield_=s_yield, time_s=s_time,
        temp=s_temp, phase=phase, window=window, ratio=ratio, dialed_in=False,
    )


def _window_text(window: tuple[int, int] | None, t) -> str:
    if window is None:
        return t("window.none")
    return f"{_fmt_time(window[0])}–{_fmt_time(window[1])}"


def _bean_age_note(bean: dict[str, Any] | None, t) -> str | None:
    """Sehr alte Bohnen schmecken flach und sauer, unabhängig von den Parametern."""
    if not bean:
        return None
    roast_day = bean.get("roastDateEpochDay")
    if not roast_day:
        return None
    import time as _time
    days = int(_time.time() // 86400) - int(roast_day)
    if days > 56:
        return t("bean.old", days=days)
    if days <= 3:
        return t("bean.fresh", days=days)
    return None


def _result(*, title, reasoning, bullets, grind, dose, yield_, time_s, temp,
            phase, window, ratio, dialed_in) -> dict[str, Any]:
    return {
        "title": title,
        "reasoning": reasoning,
        "bullets": bullets,
        "grindDirection": grind,
        "suggestedDoseGrams": dose,
        "suggestedYieldGrams": yield_,
        "suggestedTimeSeconds": time_s,
        "suggestedTempCelsius": temp,
        "flowPhase": phase,
        "targetWindowSeconds": list(window) if window else None,
        "ratio": round(ratio, 2) if ratio else None,
        "isDialedIn": dialed_in,
    }
