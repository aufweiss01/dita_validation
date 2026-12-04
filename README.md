# dita_validation

Modul C aus dem modularisierten DITA-Dokumentenmanagement
(Konfigurationsprotokoll, Abschnitt 7 C). Prüft DITA-Content (Topics,
Maps) gegen die passenden DTDs sowie gegen die verbindlichen
Datei-Konventionen (DOCTYPE-Version, `xml:lang`) – kundenneutral,
einmalig/global, für jedes Produkt verbindlich (kein `vars.USE_MODULE_X`
nötig, anders als bei den optionalen Modulen E/F/G/H).

## Wofür dieses Repo zuständig ist – und wofür nicht

- **Zuständig:** DTD-Konformität und Referenz-Integrität von `.dita`-/
  `.ditamap`-Dateien (Einzeldatei-Prüfung, optional ergänzt um eine
  transitive Root-Map-Prüfung), Konventionsprüfung (DOCTYPE „1.3",
  `xml:lang`), Schutz der Quelldateien vor dem Überschreiben durch
  DITA-OT (ab v2.0.0).
- **Nicht zuständig:** `.tbx` (Modul F), `valuelists.xml`/
  `design-values.xml` (Module E/G/H) – Domäneneigene Dateiformate prüft
  das jeweils zuständige Modul selbst. Linkprüfung (Modul D),
  Metadaten-Schematron (Modul E), PDF-/HTML-Publikation (Module G/H).

## Struktur

```
dita_validation/
├── README.md                            ← diese Datei
├── .gitignore
├── .github/actions/validate/
│   ├── action.yml                       ← Composite Action, von A/B aufgerufen
│   └── validate_dita.py                 ← Dateisuche, DTD-/Referenzpruefung via DITA-OT, Konventionspruefung
└── tests/                                ← manueller Selbsttest, kein CI-Job
    ├── test_validate_dita.py             ← Unit-Tests (ab v2.0.0)
    ├── valid/                            ← je ein valides Beispiel pro Typ
    └── invalid/                          ← isoliert fehlerhafte Gegenstuecke
```

## Aufruf aus A oder B

```yaml
- uses: actions/checkout@v6
- uses: <org>/dita_validation/.github/actions/validate@v2.0.0
  with:
    pfad: .
    root: contents/project_content.ditamap   # bei B allein: contents/shared_content.ditamap
    exclude: contents/shared           # nur in A mit eingebundenem B, sonst leer
```

| Input | Pflicht | Bedeutung |
|---|---|---|
| `pfad` | nein (Standard `.`) | Zu prüfender Ordner im aufrufenden Repo |
| `root` | nein | Root-Map für die zusätzliche transitive Prüfung |
| `exclude` | nein (ab v2.0.0) | Ordner, die die Einzeldatei-Schleife überspringt, mehrere durch Leerzeichen getrennt. Ein angegebener Ordner, der nicht existiert, ist ein Aufruffehler – in A daher nur setzen, wenn B eingebunden ist (siehe `validate.yml` von A). |

Die Versionsnummer (`@v2.0.0`) wird von der aufrufenden Pipeline explizit
eingetragen – nie automatisch auf den neuesten Stand aktualisiert
(Konfigurationsprotokoll Abschnitt 6). `actions/checkout` ist notwendig:
Die Composite Action checkt das aufrufende Repo nicht automatisch aus.

## Wichtige praktische Hinweise

**Zwei Prüfmodi, keiner ersetzt den anderen.** Die Einzeldatei-Schleife
läuft immer und ist repo-topologie-unabhängig (findet auch Dateien, die
in keiner Map stehen). Der optionale `root`-Parameter ergänzt eine
transitive Prüfung ab einer Root-Map – deckt zusätzlich Fehler ab, die
nur bei vollständiger Schlüsselraum-Auflösung sichtbar werden (z. B.
falsche Schlüssel in `keyref`/`conkeyref`).

**Quelldateien bleiben unverändert (ab v2.0.0).** DITA-OT 4.4 schreibt
ohne besondere Einstellung beim Prüflauf Zwischenfassungen über
Quelldateien, die außerhalb des Ordners der geprüften Datei liegen und
per `keydef`, `conref` oder `conkeyref` eingebunden sind. C ruft DITA-OT
deshalb immer mit `-Dclean-preprocess.use-result-filename=false` auf.
Zusätzlich vergleicht C Prüfsummen aller DITA-Dateien vor und nach den
DITA-OT-Läufen; hat sich eine Datei verändert, ist das ein Fehler.

**Bereits überschriebene Dateien werden erkannt.** Fehlt einer Datei die
DOCTYPE-Zeile und trägt sie die Merkmale einer DITA-OT-Zwischenfassung
(`<?workdir …?>`, `xtrf=`, `ditaarch:DITAArchVersion`), meldet C das als
Fehler mit Wiederherstellungshinweis: `git restore <datei>`, bei Dateien
im Submodul `shared_content` `git submodule update --force`.

**Hinweise statt Fehler in der Einzelprüfung (ab v2.0.0).** Zwei
Meldungen entstehen nur, weil eine Datei einzeln als Einstieg dient, und
blockieren dort nicht mehr (Ausgabe als `[HINWEIS]`):

- `[DOTJ046E]` – ein Topic bindet einen Baustein per `conkeyref` ein und
  kennt einzeln geprüft den Schlüssel nicht. Gilt nur, wenn `root`
  gesetzt ist; die transitive Prüfung meldet einen wirklich falschen
  Schlüssel weiterhin als Fehler. Ohne `root` bleibt die Meldung ein
  Fehler.
- `[DOTJ036W]` – eine Unter-Map verweist auf Dateien außerhalb ihres
  Ordners. Die transitive Prüfung meldet sie weiterhin als Warnung.

**B in A nicht doppelt prüfen.** Mit `exclude: contents/shared`
überspringt die Einzeldatei-Schleife in A das Submodul B; B prüft sich in
seiner eigenen Pipeline. Die transitive Prüfung ab der Hauptmap von A
erfasst weiterhin alles, was A aus B einbindet.

**DITA-OTs Exit-Code ist unzuverlässig.** Real mit DITA-OT 4.4.0
verifiziert: Bei echten DTD-Fehlern (Schweregrad `E`) meldet DITA-OT
trotzdem „BUILD SUCCESSFUL" und liefert Exit-Code 0. Auswertung erfolgt
stattdessen über das Message-ID-Muster `\[[A-Z]{4}\d{3}[EFW]\]` im
Log-Text – gilt für beide Prüfmodi gleichermaßen.

**Kein `lxml`, keine externen Python-Abhängigkeiten.** Die
Konventionsprüfung nutzt `xml.dom.minidom` aus der Standardbibliothek.
`lxml.etree.DTD` wäre für die DTD-Konformität selbst ohnehin ungeeignet:
real getestet, bricht an den echten DITA-1.3-DTDs mit „Maximum entity
amplification factor exceeded" ab.

**DITA-OT wird von diesem Modul unabhängig bereitgestellt**, kein
gemeinsames Setup-Modul mit D–H (Konfigurationsprotokoll Abschnitt 4).
Gecacht über `actions/cache` (Schlüssel `dita-ot-4.4.0`), nur falls nicht
bereits über PATH verfügbar. Download, Entpacken und Cache liegen in
`runner.temp` – nie im Arbeitsordner des aufrufenden Repos. Als
zusätzliche Absicherung überspringt die Dateisuche jeden Ordner, der eine
DITA-OT-Installation ist (erkennbar an `plugins/org.dita.base`), und
nennt ihn im Log.

**Laufzeit steht im Log.** Am Ende jedes Laufs werden die Dauer der
Einzeldatei-Schleife (gesamt und pro Datei) sowie ggf. der transitiven
Prüfung ausgegeben.

**Einmaliger manueller Schritt, falls dieses Repo privat ist:** Unter
„Settings → Actions → General → Access" muss der Zugriff für A/B
freigegeben werden (Ticket DITA-037).

**Keine `OPEN_ISSUES.md` mehr (ab v2.0.0).** Offene Punkte stehen als
Tickets im Claude-Projekt. Eine `OPEN_ISSUES.md` aus einer früheren
Version kann gelöscht werden: Ihre beiden Punkte sind erfasst
(Sichtbarkeit des Repos: DITA-037; Durchlauf gegen echten A- und
B-Content: Prüfung von DITA-011).

## Versionen

| Version | Änderung |
|---|---|
| v2.0.0 | DITA-OT-Aufrufe mit `clean-preprocess.use-result-filename=false` (keine überschriebenen Quellen); Prüfsummenvergleich vor/nach dem Lauf; eigene Meldung für bereits überschriebene Dateien; `[DOTJ046E]` (nur mit `root`) und `[DOTJ036W]` in der Einzelprüfung als Hinweis; neuer Input `exclude`; Unit-Tests; keine `OPEN_ISSUES.md` mehr. MAJOR, weil bisher abgelehnte Topics mit `conkeyref` jetzt angenommen werden. |
| v1.0.1 | DITA-OT wird in `runner.temp` statt im Arbeitsordner bereitgestellt; Dateisuche überspringt DITA-OT-Installationen; Laufzeitausgabe. Keine Änderung am Prüfergebnis für echten Content. |
| v1.0.0 | Erste Version. Bekannter Fehler: prüfte DITA-OTs eigene Dateien im Arbeitsordner mit – nicht mehr verwenden. |

## Tests lokal ausführen

Von der Repo-Wurzel aus, keine Installation nötig (DITA-OT muss für die
Prüfläufe über PATH erreichbar sein):
```
python -m unittest discover -s tests -v                                   (alle Tests "OK" erwartet)
python .github\actions\validate\validate_dita.py --input tests\valid      (Exit-Code 0 erwartet)
python .github\actions\validate\validate_dita.py --input tests\invalid    (Exit-Code 1 erwartet)
```

Die Unit-Tests prüfen die Logik ohne DITA-OT; zwei Integrationstests
laufen nur, wenn `dita` über PATH erreichbar ist (sonst „skipped").

Bewusst ein manueller Schritt, kein automatisierter CI-Job – vermeidet
zwei `.yml`-Dateien mit unklarem Verhältnis zueinander (eine für den
eigentlichen Aufruf durch A/B, eine nur für den Selbsttest). Ein
einheitlicher Selbsttest vor jedem Tag ist in DITA-023 offen.
