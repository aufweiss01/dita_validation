#!/usr/bin/env python3
"""
validate_dita.py - Modul C (dita_validation), Stand v2.0.0

Prueft DITA-Content (Topics, Maps) gegen die passenden DTDs sowie gegen
die verbindlichen Datei-Konventionen aus dem Konfigurationsprotokoll
(Abschnitt 4): DOCTYPE-Public-ID mit Versionsangabe "1.3", xml:lang auf
dem Wurzelelement.

Zustaendigkeit (Protokoll Abschnitt 4/7):
  - NUR DITA-Content (.dita/.ditamap) gegen Standard-OASIS-DTDs.
  - NICHT zustaendig fuer .tbx (Modul F) oder valuelists.xml/
    design-values.xml (Module E/G/H) - diese Dateiendungen werden von
    der Dateisuche gar nicht erst erfasst.

Drei Pruefmechanismen (der dritte optional, ergaenzend):
  1. DTD-Konformitaet + Referenz-Integritaet je Einzeldatei (mapref/
     keyref/conref): Aufruf von DITA-OT (`dita -v -i ... -f dita -o ...`),
     Log-Text gegen das dokumentierte Message-ID-Muster ausgewertet:
       [PPPPnnnS]  P=Praefix (4 Grossbuchstaben), n=Nummer (3 Ziffern),
                   S=Schweregrad (E/F/W/I)
     E/F blockieren, W warnt, I wird ignoriert. Ausnahmen der
     Einzelpruefung siehe "Einstufung" unten.
  2. Konventionspruefung (DOCTYPE "1.3", xml:lang): nicht-validierendes
     XML-Parsen ueber die Python-Standardbibliothek (xml.dom.minidom) -
     kein DTD-Laden, keine externe Abhaengigkeit. (lxml.etree.DTD ist
     fuer die echten DITA-1.3-DTDs ungeeignet: libxml2s Amplification-
     Schutz bricht ab. DITA-OT leistet die DTD-Pruefung selbst.)
  3. Optionale transitive Root-Pruefung (--root): validiert die gesamte
     mapref-Kette einer Root-Map in einem Rutsch (A und A+B:
     contents/project_content.ditamap, B allein:
     contents/shared_content.ditamap). Faengt Referenz-/Keyref-Fehler
     ab, die nur bei vollstaendigem Keyspace sichtbar sind. Ergaenzt,
     ersetzt NICHT die Einzeldatei-Schleife.

Schutz der Quelldateien (v2.0.0, DITA-011, Protokoll Abschnitt 4):
  - Jeder DITA-OT-Aufruf erhaelt -Dclean-preprocess.use-result-filename=false.
    Ohne diese Einstellung schreibt DITA-OT 4.4 bei -f dita die
    Zwischenfassung von Dateien ausserhalb des Ordners der Eingabedatei
    (keydef, conref, conkeyref) ueber die Quelle.
  - Pruefsummen aller gefundenen Dateien werden vor und nach den
    DITA-OT-Laeufen verglichen. Hat sich eine Datei veraendert, ist das
    ein FEHLER mit Hinweis zur Wiederherstellung (Sicherheitsnetz, falls
    DITA-OT sich in einer kuenftigen Version anders verhaelt).
  - Eine Datei, die bereits vor der Pruefung von DITA-OT ueberschrieben
    wurde (z. B. durch einen lokalen Lauf ohne die Einstellung), wird an
    den Merkmalen der Zwischenfassung erkannt (kein DOCTYPE, dafuer
    <?workdir ...?>, xtrf=, ditaarch:DITAArchVersion) und mit eigener
    Meldung und Wiederherstellungshinweis abgelehnt.

Einstufung (v2.0.0, DITA-011) - nur in der Einzeldatei-Schleife:
  - [DOTJ046E] (conkeyref-Schluessel unbekannt) wird zum HINWEIS, wenn
    --root angegeben ist. Ein einzeln geprueftes Topic kennt die
    Schluessel der Root-Map nicht; ob der Schluessel stimmt, prueft die
    transitive Pruefung streng (dort weiterhin FEHLER). Ohne --root
    bleibt DOTJ046E ein FEHLER.
  - [DOTJ036W] (Datei ausserhalb des Ordners der Eingabedatei) wird zum
    HINWEIS: Die Meldung entsteht nur, weil eine Unter-Map einzeln als
    Einstieg dient. Die transitive Pruefung meldet sie weiterhin als
    WARNUNG.
  HINWEISE werden ausgegeben, blockieren aber nicht.

Dateisuche: Ordner, die eine DITA-OT-Installation sind (Unterordner
plugins/org.dita.base), werden uebersprungen und im Log genannt.
Mit --exclude angegebene Ordner (z. B. das Submodul B unter
contents/shared in A) werden in der Einzeldatei-Schleife ebenfalls
uebersprungen und im Log genannt; die transitive Pruefung erfasst
deren Dateien weiterhin, soweit die Root-Map sie einbindet.

Aufruf:
    python validate_dita.py --input <pfad> [<pfad> ...] [--root <root-map>]
                            [--exclude <ordner> [<ordner> ...]]
                            [--dita-ot <pfad-zu-dita>]

Exit-Code:
    0  - keine Fehler. Warnungen und Hinweise moeglich, blockieren nicht.
    1  - mindestens ein Fehler (E/F, Konventionsverstoss, veraenderte Datei).
    2  - Aufruffehler (z.B. DITA-OT nicht gefunden, Pfad existiert nicht).
"""

import argparse
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import xml.dom.minidom
from xml.parsers.expat import ExpatError

# --- Konstanten --------------------------------------------------------

# Dokumentierte DITA-OT-Message-ID-Konvention: 4 Grossbuchstaben-Praefix,
# 3-stellige Nummer, Schweregrad-Buchstabe (I/W/E/F).
MESSAGE_MUSTER = re.compile(r"\[([A-Z]{4}\d{3})([EFW])\]")

GEFORDERTE_VERSION = "1.3"

# Schutz vor dem Ueberschreiben von Quelldateien (Protokoll Abschnitt 4,
# Erkenntnisse DITA-003). Bei jedem DITA-OT-Aufruf gesetzt.
DITA_OT_SCHUTZ = "-Dclean-preprocess.use-result-filename=false"

# Meldungen, die nur in der Einzeldatei-Schleife anders eingestuft werden.
CONKEYREF_UNBEKANNT = "DOTJ046"   # nur mit --root -> HINWEIS
AUSSERHALB_EINGABE = "DOTJ036"    # immer -> HINWEIS

# Merkmale einer von DITA-OT ueberschriebenen Datei (Zwischenfassung).
ZWISCHENFASSUNG_MERKMALE = ("<?workdir", "ditaarch:DITAArchVersion", 'xtrf="')

WIEDERHERSTELLEN = ("Wiederherstellen mit 'git restore <datei>' im Repo der Datei; "
                    "liegt sie im Submodul shared_content: "
                    "'git submodule update --force'.")

# Bekannter Windows-Installationspfad. Nur Fallback, wenn "dita"/
# "dita.bat" nicht ueber PATH gefunden wird und --dita-ot fehlt.
DITA_OT_FALLBACK_WINDOWS = r"C:\Program Files\dita-ot\dita-ot-4.4\bin\dita.bat"


# --- Datenklassen (einfach gehalten, keine externen Abhaengigkeiten) ---

class Befund:
    def __init__(self, datei, kategorie, schweregrad, meldung):
        self.datei = datei
        self.kategorie = kategorie      # "DTD/Referenz", "Transitiv", "Konvention", "Quellschutz"
        self.schweregrad = schweregrad  # "FEHLER", "WARNUNG" oder "HINWEIS"
        self.meldung = meldung

    def __str__(self):
        return f"[{self.schweregrad}] {self.datei} ({self.kategorie}): {self.meldung}"


# --- Schritt 1: Dateien finden -----------------------------------------

# Kennzeichen einer DITA-OT-Installation (Unterordner des Basis-Plugins).
DITA_OT_KENNZEICHEN = Path("plugins") / "org.dita.base"


def _dita_ot_ordner(datei, wurzel, cache):
    """
    Gibt den Ordner der DITA-OT-Installation zurueck, in der `datei`
    liegt (relativ zu `wurzel` gesucht), sonst None.
    """
    ordner = datei.parent
    while True:
        if ordner not in cache:
            cache[ordner] = (ordner / DITA_OT_KENNZEICHEN).is_dir()
        if cache[ordner]:
            return ordner
        if ordner == wurzel or ordner == ordner.parent:
            return None
        ordner = ordner.parent


def _ausgeschlossen_durch(datei, ausschluesse):
    """Gibt den Ausschluss-Ordner zurueck, unter dem `datei` liegt, sonst None."""
    auf = datei.resolve()
    for ordner in ausschluesse:
        if auf == ordner or ordner in auf.parents:
            return ordner
    return None


def find_dita_files(wurzelpfade, ausschluesse=()):
    """
    Sucht rekursiv nach .dita- und .ditamap-Dateien unterhalb der
    uebergebenen Wurzelpfade. .git, DITA-OT-Installationen und die
    Ordner aus `ausschluesse` werden ausgeschlossen.

    Rueckgabe: (Dateiliste,
                {DITA-OT-Ordner: Dateizahl},
                {Ausschluss-Ordner: Dateizahl})
    """
    ausschluesse = [Path(a).resolve() for a in ausschluesse]
    gefunden = []
    dita_ot_aus = {}
    nutzer_aus = {a: 0 for a in ausschluesse}
    kennzeichen_cache = {}
    for wurzel in wurzelpfade:
        wurzel = Path(wurzel)
        if not wurzel.exists():
            raise FileNotFoundError(f"Pfad existiert nicht: {wurzel}")
        for muster in ("*.dita", "*.ditamap"):
            for datei in wurzel.rglob(muster):
                if ".git" in datei.parts:
                    continue
                aus = _ausgeschlossen_durch(datei, ausschluesse)
                if aus is not None:
                    nutzer_aus[aus] += 1
                    continue
                dita_ot = _dita_ot_ordner(datei, wurzel, kennzeichen_cache)
                if dita_ot is not None:
                    dita_ot_aus[dita_ot] = dita_ot_aus.get(dita_ot, 0) + 1
                    continue
                gefunden.append(datei)
    gesehen = set()
    eindeutig = []
    for datei in gefunden:
        auf = datei.resolve()
        if auf not in gesehen:
            gesehen.add(auf)
            eindeutig.append(datei)
    return eindeutig, dita_ot_aus, nutzer_aus


# --- Schritt 2: DTD-Konformitaet + Referenz-Integritaet (DITA-OT) ------

def dita_ot_ausfuehrbare_finden(explizit_angegeben):
    if explizit_angegeben:
        pfad = Path(explizit_angegeben)
        if pfad.exists():
            return str(pfad)
        raise FileNotFoundError(f"--dita-ot Pfad nicht gefunden: {pfad}")

    for name in ("dita", "dita.bat"):
        gefunden = shutil.which(name)
        if gefunden:
            return gefunden

    fallback = Path(DITA_OT_FALLBACK_WINDOWS)
    if fallback.exists():
        return str(fallback)

    raise FileNotFoundError(
        "DITA-OT nicht gefunden (weder ueber PATH noch am bekannten "
        f"Fallback-Pfad '{DITA_OT_FALLBACK_WINDOWS}'). Bitte --dita-ot "
        "explizit angeben."
    )


def dita_ot_befehl(dita_ot_pfad, eingabe, ausgabe_ordner):
    """Befehlszeile fuer einen DITA-OT-Lauf (einheitlich fuer beide Modi)."""
    return [dita_ot_pfad, "-v", "-i", str(eingabe), "-f", "dita",
            "-o", str(ausgabe_ordner), DITA_OT_SCHUTZ]


def einstufen(message_id, schwere, einzelpruefung, root_gesetzt):
    """
    Liefert "FEHLER", "WARNUNG", "HINWEIS" oder None (ignorieren) fuer
    eine DITA-OT-Meldung. Ausnahmen gelten nur in der Einzelpruefung.
    """
    if einzelpruefung:
        if message_id == CONKEYREF_UNBEKANNT and root_gesetzt:
            return "HINWEIS"
        if message_id == AUSSERHALB_EINGABE:
            return "HINWEIS"
    if schwere in ("E", "F"):
        return "FEHLER"
    if schwere == "W":
        return "WARNUNG"
    return None


def log_auswerten(log_text, datei, kategorie, einzelpruefung, root_gesetzt):
    """Wertet den DITA-OT-Log nach Message-IDs aus (je Zeile, ohne Dubletten)."""
    befunde = []
    gesehen = set()
    for zeile in log_text.splitlines():
        for message_id, schwere in MESSAGE_MUSTER.findall(zeile):
            stufe = einstufen(message_id, schwere, einzelpruefung, root_gesetzt)
            if stufe is None:
                continue
            meldung = zeile.strip()
            if stufe == "HINWEIS" and message_id == CONKEYREF_UNBEKANNT:
                meldung += (" -- Einzelpruefung kennt die Schluessel der Root-Map "
                            "nicht; geprueft wird der Schluessel in der transitiven "
                            "Pruefung.")
            elif stufe == "HINWEIS" and message_id == AUSSERHALB_EINGABE:
                meldung += (" -- entsteht nur, weil die Datei einzeln als Einstieg "
                            "dient.")
            schluessel = (stufe, meldung)
            if schluessel in gesehen:
                continue
            gesehen.add(schluessel)
            befunde.append(Befund(datei, kategorie, stufe, meldung))
    return befunde


def _dita_ot_lauf(eingabe, dita_ot_pfad, ausgabe_ordner, timeout, kategorie,
                  einzelpruefung, root_gesetzt):
    try:
        ergebnis = subprocess.run(
            dita_ot_befehl(dita_ot_pfad, eingabe, ausgabe_ordner),
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return [Befund(eingabe, kategorie, "FEHLER",
                       f"DITA-OT-Aufruf nach {timeout}s abgebrochen (Timeout).")]
    log_text = (ergebnis.stdout or "") + (ergebnis.stderr or "")
    return log_auswerten(log_text, eingabe, kategorie, einzelpruefung, root_gesetzt)


def check_dtd(datei, dita_ot_pfad, temp_basis, root_gesetzt=False):
    """Einzeldatei-Pruefung ueber DITA-OT (Mechanismus 1)."""
    ausgabe_ordner = Path(temp_basis) / f"out_{abs(hash(str(datei)))}"
    return _dita_ot_lauf(datei, dita_ot_pfad, ausgabe_ordner, 120,
                         "DTD/Referenz", True, root_gesetzt)


def check_transitive(root_datei, dita_ot_pfad, temp_basis):
    """
    Transitive Pruefung ab der Root-Map (Mechanismus 3). Streng: keine
    Ausnahmen bei der Einstufung. Auch hier liefert DITA-OT bei E-Befunden
    Exit-Code 0 - massgeblich ist allein die Log-Auswertung.
    """
    ausgabe_ordner = Path(temp_basis) / "transitiv_out"
    return _dita_ot_lauf(root_datei, dita_ot_pfad, ausgabe_ordner, 180,
                         "Transitiv", False, True)


# --- Quellschutz: Pruefsummen vorher/nachher ---------------------------

def pruefsummen(dateien):
    summen = {}
    for datei in dateien:
        try:
            summen[datei] = hashlib.sha256(Path(datei).read_bytes()).hexdigest()
        except OSError:
            summen[datei] = None
    return summen


def check_unveraendert(vorher, nachher):
    befunde = []
    for datei, summe in vorher.items():
        if nachher.get(datei) != summe:
            befunde.append(Befund(datei, "Quellschutz", "FEHLER",
                                  "Datei wurde waehrend der Pruefung veraendert "
                                  "(vermutlich von DITA-OT ueberschrieben). "
                                  + WIEDERHERSTELLEN))
    return befunde


# --- Schritt 3: Konventionspruefung ------------------------------------

def ist_zwischenfassung(datei):
    """True, wenn die Datei die Merkmale einer DITA-OT-Zwischenfassung traegt."""
    try:
        kopf = Path(datei).read_text(encoding="utf-8", errors="replace")[:8000]
    except OSError:
        return False
    return any(merkmal in kopf for merkmal in ZWISCHENFASSUNG_MERKMALE)


def check_doctype_version(datei):
    """Prueft, ob die DOCTYPE-Public-ID die Versionsangabe '1.3' enthaelt."""
    try:
        dok = xml.dom.minidom.parse(str(datei))
    except ExpatError as e:
        return [Befund(datei, "Konvention", "FEHLER",
                        f"Datei nicht als XML lesbar: {e}")]

    doctype = dok.doctype
    public_id = doctype.publicId if doctype else None
    if not public_id:
        if ist_zwischenfassung(datei):
            return [Befund(datei, "Quellschutz", "FEHLER",
                           "Kein DOCTYPE - die Datei ist eine von DITA-OT "
                           "erzeugte Zwischenfassung, die Quelle wurde "
                           "vermutlich von einem DITA-OT-Lauf ohne "
                           "clean-preprocess.use-result-filename=false "
                           "ueberschrieben. " + WIEDERHERSTELLEN)]
        return [Befund(datei, "Konvention", "FEHLER",
                        "Kein DOCTYPE mit Public-ID gefunden.")]
    if GEFORDERTE_VERSION not in public_id:
        return [Befund(datei, "Konvention", "FEHLER",
                        f"DOCTYPE-Public-ID ohne Versionsangabe '{GEFORDERTE_VERSION}': "
                        f"'{public_id}'")]
    return []


def check_xml_lang(datei):
    """Prueft, ob xml:lang am Wurzelelement gesetzt ist."""
    try:
        dok = xml.dom.minidom.parse(str(datei))
    except ExpatError:
        return []  # bereits von check_doctype_version gemeldet

    wurzel = dok.documentElement
    lang = wurzel.getAttribute("xml:lang")
    if not lang:
        return [Befund(datei, "Konvention", "FEHLER",
                        "xml:lang fehlt am Wurzelelement.")]
    return []


# --- Orchestrierung ------------------------------------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Modul C - DTD- und Konventionspruefung fuer DITA-Content."
    )
    parser.add_argument("--input", nargs="+", required=True,
                         help="Ein oder mehrere Repo-Wurzelpfade (A allein, A+B, oder B allein).")
    parser.add_argument("--dita-ot", default=None,
                         help="Expliziter Pfad zu dita/dita.bat. Sonst: PATH, dann bekannter Fallback.")
    parser.add_argument("--root", default=None,
                         help="Optional: Root-Map fuer die zusaetzliche transitive Pruefung "
                              "(A: contents/project_content.ditamap, B allein: "
                              "contents/shared_content.ditamap).")
    parser.add_argument("--exclude", nargs="*", default=[],
                         help="Optional: Ordner, die die Einzeldatei-Schleife ueberspringt "
                              "(z. B. contents/shared in A). Die transitive Pruefung "
                              "bleibt davon unberuehrt.")
    args = parser.parse_args(argv)

    try:
        dita_ot_pfad = dita_ot_ausfuehrbare_finden(args.dita_ot)
    except FileNotFoundError as e:
        print(f"FEHLER: {e}", file=sys.stderr)
        return 2

    for ordner in args.exclude:
        if not Path(ordner).is_dir():
            print(f"FEHLER: --exclude Ordner nicht gefunden: {ordner}", file=sys.stderr)
            return 2

    root_pfad = None
    if args.root:
        root_pfad = Path(args.root)
        if not root_pfad.exists():
            print(f"FEHLER: --root Pfad nicht gefunden: {root_pfad}", file=sys.stderr)
            return 2

    try:
        dateien, dita_ot_aus, nutzer_aus = find_dita_files(args.input, args.exclude)
    except FileNotFoundError as e:
        print(f"FEHLER: {e}", file=sys.stderr)
        return 2

    for ordner, anzahl in dita_ot_aus.items():
        print(f"HINWEIS: DITA-OT-Installation uebersprungen: {ordner} "
              f"({anzahl} .dita/.ditamap-Datei(en) nicht geprueft)")
    for ordner, anzahl in nutzer_aus.items():
        print(f"HINWEIS: Ordner in der Einzeldatei-Schleife uebersprungen (--exclude): "
              f"{ordner} ({anzahl} .dita/.ditamap-Datei(en))")

    if not dateien and root_pfad is None:
        print("Keine .dita/.ditamap-Dateien gefunden.")
        return 0

    alle_befunde = []
    # Zuerst die Konventionspruefung: erkennt Dateien, die schon VOR
    # diesem Lauf ueberschrieben waren.
    for datei in dateien:
        alle_befunde.extend(check_doctype_version(datei))
        alle_befunde.extend(check_xml_lang(datei))

    # Pruefsummen ueber alle DITA-Dateien unter --input (auch die
    # ausgeschlossenen, denn DITA-OT liest sie ueber Verweise mit).
    alle_quellen = [d for w in args.input for m in ("*.dita", "*.ditamap")
                    for d in Path(w).rglob(m) if ".git" not in d.parts]
    vorher = pruefsummen(alle_quellen)

    dauer_transitiv = None
    with tempfile.TemporaryDirectory(prefix="dita_validation_") as temp_basis:
        start = time.monotonic()
        for datei in dateien:
            alle_befunde.extend(check_dtd(datei, dita_ot_pfad, temp_basis,
                                          root_gesetzt=root_pfad is not None))
        dauer_einzeln = time.monotonic() - start

        if root_pfad is not None:
            start = time.monotonic()
            alle_befunde.extend(check_transitive(root_pfad, dita_ot_pfad, temp_basis))
            dauer_transitiv = time.monotonic() - start

    alle_befunde.extend(check_unveraendert(vorher, pruefsummen(alle_quellen)))

    fehler = [b for b in alle_befunde if b.schweregrad == "FEHLER"]
    warnungen = [b for b in alle_befunde if b.schweregrad == "WARNUNG"]
    hinweise = [b for b in alle_befunde if b.schweregrad == "HINWEIS"]

    print(f"\nGeprueft: {len(dateien)} Datei(en) einzeln"
          + (f", transitiv ab {root_pfad}" if root_pfad is not None else ""))
    print(f"Fehler:   {len(fehler)}")
    print(f"Warnungen: {len(warnungen)}")
    print(f"Hinweise: {len(hinweise)} (blockieren nicht)")
    if dateien:
        print(f"Laufzeit Einzeldatei-Schleife: {dauer_einzeln:.1f} s "
              f"({dauer_einzeln / len(dateien):.1f} s pro Datei)")
    if dauer_transitiv is not None:
        print(f"Laufzeit transitive Pruefung:  {dauer_transitiv:.1f} s")
    print()

    for b in fehler + warnungen + hinweise:
        print(b)

    return 1 if fehler else 0


if __name__ == "__main__":
    sys.exit(main())
