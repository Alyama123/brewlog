"""Textbausteine der Dial-In-Empfehlungen in Deutsch und Englisch.

Der Server erzeugt Prosa, die beim Nutzer landet. Ohne Katalog bekäme man
eine englische Oberfläche mit deutschen Empfehlungen.

Platzhalter in geschweiften Klammern werden mit `.format()` gefüllt; sie
müssen in beiden Sprachen denselben Namen tragen.
"""

from __future__ import annotations

DEFAULT_LANG = "de"

MESSAGES: dict[str, dict[str, str]] = {
    "de": {
        # Fertig
        "dialed_in.title": "Dialed in! 🎯",
        "dialed_in.reasoning": "Geschmack ist ausgewogen und die Bewertung ist hoch. "
                               "Diese Parameter kannst du als Rezept speichern.",
        "dialed_in.grind": "Mahlgrad: {grind}",
        "dialed_in.dose": "Dosis: {dose}g",
        "dialed_in.yield": "Ausbeute: {yield_}g (1:{ratio})",
        "dialed_in.time": "Zeit: {time}",

        # Kanalbildung
        "channeling.title": "Unausgewogen / Kanalbildung möglich",
        "channeling.reasoning": "Gleichzeitig sauer und bitter heißt: Ein Teil des "
                                "Kaffeemehls wurde überextrahiert, ein anderer kaum. Das "
                                "Wasser hat sich einen Weg gesucht statt gleichmäßig "
                                "durchzulaufen – am Mahlgrad liegt es zunächst nicht.",
        "channeling.espresso.1": "Puck-Vorbereitung prüfen: Klumpen auflösen (WDT), "
                                 "gleichmäßig verteilen, mittig und waagerecht tampen",
        "channeling.espresso.2": "Sieb und Dusche auf Rückstände prüfen",
        "channeling.espresso.3": "Mahlgrad vorerst nicht verändern – erst die Verteilung "
                                 "in den Griff bekommen",
        "channeling.filter.1": "Gleichmäßiger und langsamer aufgießen, das Kaffeebett "
                               "nicht durchbrechen",
        "channeling.filter.2": "Nach dem Bloom kurz umrühren oder schwenken, damit alles "
                               "benetzt ist",
        "channeling.filter.3": "Mahlgrad vorerst nicht verändern",
        "channeling.slow": "Die Zeit liegt mit {time} über dem Zielfenster – eine Stufe "
                           "gröber nimmt Druck aus dem Puck",

        # Sauer, zu schnell
        "sour_fast.title": "Zu sauer – zu schnell durchgelaufen",
        "sour_fast.reasoning": "Mit {time} liegt der Durchlauf unter dem Zielfenster "
                               "{window}. Das Wasser hatte zu wenig Kontakt – klassische "
                               "Unterextraktion.",
        "sour_fast.finer": "Mahlgrad 1–2 Stufen feiner stellen",
        "sour_fast.espresso": "Damit sollte die Zeit von selbst in den Zielbereich wandern",
        "sour_fast.filter": "Brüh-/Kontaktzeit leicht verlängern",

        # Sauer, zu langsam
        "sour_slow.title": "Zu sauer trotz langer Durchlaufzeit",
        "sour_slow.reasoning": "Mit {time} läuft der Bezug länger als das Zielfenster "
                               "{window} und schmeckt trotzdem unterextrahiert. Feiner "
                               "mahlen würde das verschlimmern. Wenn das Wasser lange "
                               "braucht und trotzdem wenig herauslöst, floss es "
                               "ungleichmäßig – oder es war schlicht zu kalt.",
        "sour_slow.coarser": "Mahlgrad 1 Stufe gröber statt feiner – der Durchfluss soll "
                             "wieder gleichmäßig werden",
        "sour_slow.puck": "Puck-Vorbereitung prüfen: ungleichmäßige Verteilung ist hier "
                          "die häufigste Ursache",

        # Sauer, Zeit passt
        "sour_ontarget.title": "Zu sauer bei passender Zeit",
        "sour_ontarget.reasoning": "Die Durchlaufzeit stimmt, es schmeckt aber "
                                   "unterextrahiert. Dann liegt es eher an Ratio und "
                                   "Temperatur als am Mahlgrad.",
        "sour_ontarget.ratio": "Ratio ist mit 1:{ratio} kurz – länger laufen lassen "
                               "({target}g). Süße löst sich später als Säure.",
        "sour_ontarget.finer": "Mahlgrad eine Stufe feiner stellen",
        "sour_ontarget.hold": "Mahlgrad vorerst beibehalten und nur eine Variable ändern",

        # Bitter
        "bitter_slow.title": "Zu bitter – zu lange gelaufen",
        "bitter_slow.reasoning": "Mit {time} liegt der Durchlauf über dem Zielfenster "
                                 "{window} – zu viel Kontaktzeit löst die bitteren Anteile "
                                 "mit heraus.",
        "bitter_slow.coarser": "Mahlgrad 1–2 Stufen gröber stellen",
        "bitter_fast.title": "Zu bitter trotz kurzer Zeit",
        "bitter_fast.reasoning": "Bitter bei kurzem Durchlauf ist kein Mahlgradproblem. "
                                 "Meist ist das Wasser zu heiß oder die Röstung sehr dunkel.",
        "bitter_fast.roast": "Bei dunkler Röstung hilft eine kürzere Ratio mehr als der "
                             "Mahlgrad",
        "bitter_fast.hold": "Mahlgrad zunächst unverändert lassen",
        "bitter_ontarget.title": "Zu bitter bei passender Zeit",
        "bitter_ontarget.reasoning": "Die Zeit stimmt, es schmeckt aber überextrahiert. "
                                     "Temperatur und Ratio sind hier die näherliegenden "
                                     "Stellschrauben.",
        "bitter_ontarget.ratio": "Ratio ist mit 1:{ratio} lang – auf 1:2 verkürzen "
                                 "({target}g)",
        "bitter_ontarget.coarser": "Mahlgrad eine Stufe gröber stellen",

        # Gemeinsame Stellschrauben
        "temp.up": "Wassertemperatur auf {temp} °C erhöhen",
        "temp.down": "Wassertemperatur auf {temp} °C senken",
        "ratio.extend": "Ratio ist mit 1:{ratio} kurz – auf 1:2 verlängern ({target}g)",

        # Stärke
        "weak.title": "Zu schwach",
        "weak.reasoning": "Der Bezug schmeckt zu dünn für deinen Geschmack.",
        "weak.dose": "Dosis leicht erhöhen (+{step} g) oder die Ausbeute reduzieren",
        "strong.title": "Zu stark",
        "strong.reasoning": "Der Bezug schmeckt zu intensiv für deinen Geschmack.",
        "strong.yield": "Ausbeute erhöhen (größere Ratio) oder Dosis reduzieren",

        # Bohnenalter
        "bean.old": "Die Bohne ist {days} Tage alt – ab etwa acht Wochen schmeckt Kaffee "
                    "flach und säuerlich, unabhängig von den Einstellungen",
        "bean.fresh": "Die Bohne ist erst {days} Tage alt und gast noch aus – das kann "
                      "ungleichmäßigen Durchfluss verursachen",

        # Nichts Auffälliges
        "minor.title": "Kleine Anpassung",
        "minor.reasoning": "Geschmack ist schon nah dran – jetzt feintunen und erneut "
                           "probieren.",
        "minor.one": "Ändere nur eine Variable auf einmal",
        "minor.note": "Notiere genau, was du änderst",

        "window.none": "(kein Richtwert)",
    },

    "en": {
        "dialed_in.title": "Dialed in! 🎯",
        "dialed_in.reasoning": "The taste is balanced and the rating is high. "
                               "You can save these parameters as a recipe.",
        "dialed_in.grind": "Grind: {grind}",
        "dialed_in.dose": "Dose: {dose}g",
        "dialed_in.yield": "Yield: {yield_}g (1:{ratio})",
        "dialed_in.time": "Time: {time}",

        "channeling.title": "Uneven extraction / channeling likely",
        "channeling.reasoning": "Sour and bitter at the same time means part of the coffee "
                               "was over-extracted while another part barely extracted at "
                               "all. The water found a path instead of flowing evenly – "
                               "the grind is not the first thing to blame.",
        "channeling.espresso.1": "Check puck prep: break up clumps (WDT), distribute "
                                 "evenly, tamp level and centred",
        "channeling.espresso.2": "Check basket and shower screen for residue",
        "channeling.espresso.3": "Leave the grind alone for now – fix the distribution first",
        "channeling.filter.1": "Pour more slowly and evenly, don't break the coffee bed",
        "channeling.filter.2": "After the bloom, stir or swirl briefly so everything is wetted",
        "channeling.filter.3": "Leave the grind alone for now",
        "channeling.slow": "At {time} the shot runs past the target window – one step "
                           "coarser takes pressure off the puck",

        "sour_fast.title": "Too sour – ran too fast",
        "sour_fast.reasoning": "At {time} the flow is below the target window {window}. "
                               "The water had too little contact – classic under-extraction.",
        "sour_fast.finer": "Grind 1–2 steps finer",
        "sour_fast.espresso": "That alone should bring the time back into range",
        "sour_fast.filter": "Extend the brew/contact time slightly",

        "sour_slow.title": "Still sour despite a long extraction",
        "sour_slow.reasoning": "At {time} the shot runs longer than the target window "
                               "{window} and still tastes under-extracted. Grinding finer "
                               "would make it worse. When water takes its time and still "
                               "extracts little, it flowed unevenly – or it was simply too "
                               "cold.",
        "sour_slow.coarser": "Grind one step coarser, not finer – the flow needs to even out",
        "sour_slow.puck": "Check puck prep: uneven distribution is the most common cause here",

        "sour_ontarget.title": "Too sour at the right time",
        "sour_ontarget.reasoning": "The flow time is fine but it tastes under-extracted. "
                                   "Then ratio and temperature are more likely culprits "
                                   "than the grind.",
        "sour_ontarget.ratio": "At 1:{ratio} the ratio is short – let it run longer "
                               "({target}g). Sweetness dissolves later than acidity.",
        "sour_ontarget.finer": "Grind one step finer",
        "sour_ontarget.hold": "Keep the grind for now and change only one variable",

        "bitter_slow.title": "Too bitter – ran too long",
        "bitter_slow.reasoning": "At {time} the flow is past the target window {window} – "
                                 "too much contact time pulls the bitter compounds along.",
        "bitter_slow.coarser": "Grind 1–2 steps coarser",
        "bitter_fast.title": "Bitter despite a short extraction",
        "bitter_fast.reasoning": "Bitterness on a fast shot is not a grind problem. Usually "
                                 "the water is too hot or the roast is very dark.",
        "bitter_fast.roast": "With a dark roast a shorter ratio helps more than the grind",
        "bitter_fast.hold": "Leave the grind unchanged for now",
        "bitter_ontarget.title": "Too bitter at the right time",
        "bitter_ontarget.reasoning": "The time is fine but it tastes over-extracted. "
                                     "Temperature and ratio are the closer levers here.",
        "bitter_ontarget.ratio": "At 1:{ratio} the ratio is long – shorten to 1:2 ({target}g)",
        "bitter_ontarget.coarser": "Grind one step coarser",

        "temp.up": "Raise the water temperature to {temp} °C",
        "temp.down": "Lower the water temperature to {temp} °C",
        "ratio.extend": "At 1:{ratio} the ratio is short – extend to 1:2 ({target}g)",

        "weak.title": "Too weak",
        "weak.reasoning": "The cup tastes too thin for your palate.",
        "weak.dose": "Raise the dose slightly (+{step} g) or reduce the yield",
        "strong.title": "Too strong",
        "strong.reasoning": "The cup tastes too intense for your palate.",
        "strong.yield": "Raise the yield (longer ratio) or reduce the dose",

        "bean.old": "These beans are {days} days old – past about eight weeks coffee tastes "
                    "flat and sour no matter the settings",
        "bean.fresh": "These beans are only {days} days old and still degassing – that can "
                      "cause uneven flow",

        "minor.title": "Small adjustment",
        "minor.reasoning": "The taste is already close – fine-tune and try again.",
        "minor.one": "Change only one variable at a time",
        "minor.note": "Write down exactly what you changed",

        "window.none": "(no reference)",
    },
}


def normalize(lang: str | None) -> str:
    """Nimmt auch 'de-DE' oder 'en-GB' entgegen und fällt sonst auf Deutsch zurück."""
    if not lang:
        return DEFAULT_LANG
    base = lang.split(",")[0].split("-")[0].strip().lower()
    return base if base in MESSAGES else DEFAULT_LANG


def translator(lang: str | None):
    """Liefert eine Funktion, die einen Schlüssel in Text übersetzt."""
    catalogue = MESSAGES[normalize(lang)]
    fallback = MESSAGES[DEFAULT_LANG]

    def t(key: str, **params) -> str:
        template = catalogue.get(key) or fallback.get(key) or key
        return template.format(**params) if params else template

    return t
