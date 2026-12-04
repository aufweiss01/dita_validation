#!/usr/bin/env python3
"""
Unit-Tests fuer validate_dita.py (Modul C, ab v2.0.0, DITA-011).

Aufruf von der Repo-Wurzel aus:
    python -m unittest discover -s tests -v

Zwei Gruppen:
  - Logiktests (ohne DITA-OT): Einstufung der Meldungen, Erkennung
    ueberschriebener Dateien, Ausschluss von Ordnern, Pruefsummen-
    Vergleich, Befehlszeile. DITA-OT wird dort durch feste Log-Texte
    bzw. einen Ersatz fuer subprocess.run nachgebildet.
  - Integrationstests mit echtem DITA-OT (nur, wenn "dita" ueber PATH
    erreichbar ist, sonst uebersprungen): kleiner A+B-Baum mit B unter
    contents/shared/, Quellen nach dem Lauf unveraendert, conkeyref-Topic
    nicht abgelehnt, falscher Schluessel ueber die Root-Map gemeldet.
"""

import contextlib
import hashlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HIER = Path(__file__).resolve().parent
sys.path.insert(0, str(HIER.parent / ".github" / "actions" / "validate"))

import validate_dita as vd  # noqa: E402


# --- Testbaum A+B (B unter contents/shared/) ---------------------------

XML = '<?xml version="1.0" encoding="UTF-8"?>\n'
DT_CONCEPT = '<!DOCTYPE concept PUBLIC "-//OASIS//DTD DITA 1.3 Concept//EN" "concept.dtd">\n'
DT_TASK = '<!DOCTYPE task PUBLIC "-//OASIS//DTD DITA 1.3 Task//EN" "task.dtd">\n'
DT_MAP = '<!DOCTYPE map PUBLIC "-//OASIS//DTD DITA 1.3 Map//EN" "map.dtd">\n'

HAZ = ('<hazardstatement type="warning" id="beispiel"><messagepanel>'
       '<typeofhazard>x</typeofhazard><howtoavoid><sl><sli>x</sli></sl></howtoavoid>'
       '</messagepanel></hazardstatement>')


def _map(titel, inhalt):
    return XML + DT_MAP + f'<map xml:lang="de-DE"><title>{titel}</title>{inhalt}</map>\n'


def baue_baum(wurzel, schluessel="sh.warn.test"):
    """Kleiner A+B-Baum: keydef, conref und conkeyref auf Dateien ausserhalb
    des Ordners der jeweiligen Eingabedatei."""
    dateien = {
        "contents/shared/contents/fr.warn/c.sh.004.warn.test.dita":
            XML + DT_CONCEPT + '<concept id="c.sh.004" xml:lang="de-DE"><title>W</title>'
            f'<conbody>{HAZ}</conbody></concept>\n',
        "contents/shared/contents/fr.note/c.sh.005.note.test.dita":
            XML + DT_CONCEPT + '<concept id="c.sh.005" xml:lang="de-DE"><title>N</title>'
            '<conbody><note id="beispiel">x</note></conbody></concept>\n',
        "contents/shared/contents/maps/sh.fragments.ditamap":
            _map("F", '<keydef keys="sh.warn.test" href="../fr.warn/c.sh.004.warn.test.dita"/>'),
        "contents/maps/reference_collection.ditamap":
            _map("R", '<mapref href="../shared/contents/maps/sh.fragments.ditamap"/>'),
        "contents/to.task/t.001.warnung.dita":
            XML + DT_TASK + '<task id="t.001" xml:lang="de-DE"><title>T</title><taskbody>'
            f'<prereq><hazardstatement conkeyref="{schluessel}/beispiel"><messagepanel>'
            '<typeofhazard/><howtoavoid/></messagepanel></hazardstatement></prereq>'
            '<steps><step><cmd>x</cmd></step></steps></taskbody></task>\n',
        "contents/to.concept/c.001.conref.dita":
            XML + DT_CONCEPT + '<concept id="c.001" xml:lang="de-DE"><title>C</title><conbody>'
            '<note conref="../shared/contents/fr.note/c.sh.005.note.test.dita#c.sh.005/beispiel"/>'
            '</conbody></concept>\n',
        "contents/project_content.ditamap":
            _map("A", '<mapref href="maps/reference_collection.ditamap"/>'
                      '<topicref href="to.task/t.001.warnung.dita"/>'
                      '<topicref href="to.concept/c.001.conref.dita"/>'),
    }
    for rel, inhalt in dateien.items():
        pfad = Path(wurzel) / rel
        pfad.parent.mkdir(parents=True, exist_ok=True)
        pfad.write_text(inhalt, encoding="utf-8")


def summen(wurzel):
    return {p: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(Path(wurzel).rglob("*")) if p.is_file()}


ZWISCHENFASSUNG = (
    '<?xml version="1.0" encoding="UTF-8"?><?workdir /tmp/temp1?>'
    '<?doctype-public -//OASIS//DTD DITA 1.3 Concept//EN?>'
    '<concept xmlns:ditaarch="http://dita.oasis-open.org/architecture/2005/" '
    'id="c.sh.005" xml:lang="de-DE" ditaarch:DITAArchVersion="1.3" '
    'class="- topic/topic concept/concept " xtrf="file:/x/c.sh.005.note.test.dita">'
    '<title class="- topic/title ">N</title></concept>')

LOG_046 = ("Error: file:/x/t.001.warnung.dita:1:2: [DOTJ046E] The @conkeyref attribute "
           "value 'sh.warn.test/beispiel' cannot be resolved")
LOG_036 = "Warning: file:/x/sh.fragments.ditamap:5:72: [DOTJ036W] The 'file:/x/c.dita' resource is outside"
LOG_088 = "Error: file:/x/t.dita:1:2: [DOTJ088E] XML parsing error"
LOG_047 = "Info: [DOTJ047I] Unable to find key definition"


# --- Logiktests (ohne DITA-OT) -----------------------------------------

class EinstufungTest(unittest.TestCase):

    def test_046_einzeln_mit_root_ist_hinweis(self):
        self.assertEqual(vd.einstufen("DOTJ046", "E", True, True), "HINWEIS")

    def test_046_einzeln_ohne_root_bleibt_fehler(self):
        self.assertEqual(vd.einstufen("DOTJ046", "E", True, False), "FEHLER")

    def test_046_transitiv_bleibt_fehler(self):
        self.assertEqual(vd.einstufen("DOTJ046", "E", False, True), "FEHLER")

    def test_036_einzeln_ist_hinweis(self):
        self.assertEqual(vd.einstufen("DOTJ036", "W", True, False), "HINWEIS")

    def test_036_transitiv_bleibt_warnung(self):
        self.assertEqual(vd.einstufen("DOTJ036", "W", False, True), "WARNUNG")

    def test_andere_fehler_bleiben_fehler(self):
        self.assertEqual(vd.einstufen("DOTJ088", "E", True, True), "FEHLER")
        self.assertEqual(vd.einstufen("DOTX008", "F", True, True), "FEHLER")

    def test_log_auswerten(self):
        log = "\n".join([LOG_046, LOG_036, LOG_088, LOG_047, LOG_088])
        befunde = vd.log_auswerten(log, "t.dita", "DTD/Referenz", True, True)
        stufen = sorted(b.schweregrad for b in befunde)
        # 088 doppelt im Log -> einmal gemeldet; 047 (Info) ignoriert
        self.assertEqual(stufen, ["FEHLER", "HINWEIS", "HINWEIS"])
        hinweis_046 = [b for b in befunde if "DOTJ046E" in b.meldung][0]
        self.assertIn("transitiven", hinweis_046.meldung)


class BefehlTest(unittest.TestCase):

    def test_schutzparameter_in_jedem_aufruf(self):
        befehl = vd.dita_ot_befehl("dita", "x.dita", "/tmp/out")
        self.assertIn("-Dclean-preprocess.use-result-filename=false", befehl)
        self.assertEqual(befehl[befehl.index("-f") + 1], "dita")

    def test_einzel_und_transitiv_nutzen_denselben_befehl(self):
        aufrufe = []

        def ersatz(befehl, **_kw):
            aufrufe.append(befehl)
            return subprocess.CompletedProcess(befehl, 0, "", "")

        with mock.patch.object(vd.subprocess, "run", ersatz):
            vd.check_dtd(Path("a.dita"), "dita", "/tmp")
            vd.check_transitive(Path("root.ditamap"), "dita", "/tmp")
        self.assertEqual(len(aufrufe), 2)
        for befehl in aufrufe:
            self.assertIn(vd.DITA_OT_SCHUTZ, befehl)


class ZwischenfassungTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_ueberschriebene_datei_eigene_meldung(self):
        datei = self.tmp / "c.sh.005.note.test.dita"
        datei.write_text(ZWISCHENFASSUNG, encoding="utf-8")
        befunde = vd.check_doctype_version(datei)
        self.assertEqual(len(befunde), 1)
        self.assertEqual(befunde[0].schweregrad, "FEHLER")
        self.assertEqual(befunde[0].kategorie, "Quellschutz")
        self.assertIn("git restore", befunde[0].meldung)
        self.assertIn("git submodule update --force", befunde[0].meldung)

    def test_fehlender_doctype_ohne_merkmale_bleibt_konvention(self):
        datei = self.tmp / "c.001.dita"
        datei.write_text('<?xml version="1.0"?><concept id="c.001" xml:lang="de-DE">'
                         '<title>x</title></concept>', encoding="utf-8")
        befunde = vd.check_doctype_version(datei)
        self.assertEqual(befunde[0].kategorie, "Konvention")
        self.assertIn("Kein DOCTYPE", befunde[0].meldung)

    def test_gueltige_datei_kein_befund(self):
        datei = self.tmp / "c.001.dita"
        datei.write_text(XML + DT_CONCEPT + '<concept id="c.001" xml:lang="de-DE">'
                         '<title>x</title></concept>', encoding="utf-8")
        self.assertEqual(vd.check_doctype_version(datei), [])


class DateisucheTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        baue_baum(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_ohne_ausschluss_alle_dateien(self):
        dateien, _, _ = vd.find_dita_files([self.tmp])
        self.assertEqual(len(dateien), 7)

    def test_ausschluss_submodul(self):
        dateien, _, aus = vd.find_dita_files([self.tmp], [self.tmp / "contents" / "shared"])
        self.assertEqual(len(dateien), 4)
        self.assertTrue(all("shared" not in d.parts for d in dateien))
        self.assertEqual(list(aus.values()), [3])

    def test_ausschluss_nur_ganzer_ordner(self):
        # "contents/sh" darf "contents/shared" nicht treffen
        (self.tmp / "contents" / "sh").mkdir()
        dateien, _, _ = vd.find_dita_files([self.tmp], [self.tmp / "contents" / "sh"])
        self.assertEqual(len(dateien), 7)


class QuellschutzTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        baue_baum(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_veraenderte_datei_wird_gemeldet(self):
        datei = self.tmp / "contents/shared/contents/fr.note/c.sh.005.note.test.dita"
        vorher = vd.pruefsummen([datei])
        datei.write_text(ZWISCHENFASSUNG, encoding="utf-8")
        befunde = vd.check_unveraendert(vorher, vd.pruefsummen([datei]))
        self.assertEqual(len(befunde), 1)
        self.assertEqual(befunde[0].schweregrad, "FEHLER")
        self.assertIn("git restore", befunde[0].meldung)

    def test_main_meldet_ueberschreiben_durch_dita_ot(self):
        """Ersatz fuer DITA-OT, der eine Quelle ueberschreibt: main() muss
        das als FEHLER melden (Sicherheitsnetz)."""
        opfer = self.tmp / "contents/shared/contents/fr.note/c.sh.005.note.test.dita"

        def ersatz(befehl, **_kw):
            opfer.write_text(ZWISCHENFASSUNG, encoding="utf-8")
            return subprocess.CompletedProcess(befehl, 0, "", "")

        ausgabe = io.StringIO()
        with mock.patch.object(vd.subprocess, "run", ersatz), \
                contextlib.redirect_stdout(ausgabe):
            rc = vd.main(["--input", str(self.tmp), "--dita-ot", sys.executable,
                          "--exclude", str(self.tmp / "contents/shared")])
        self.assertEqual(rc, 1)
        self.assertIn("waehrend der Pruefung veraendert", ausgabe.getvalue())

    def test_main_unbekannter_ausschluss_ist_aufruffehler(self):
        with contextlib.redirect_stderr(io.StringIO()):
            rc = vd.main(["--input", str(self.tmp), "--dita-ot", sys.executable,
                          "--exclude", str(self.tmp / "gibtsnicht")])
        self.assertEqual(rc, 2)


# --- Integrationstests mit echtem DITA-OT ------------------------------

DITA = shutil.which("dita") or shutil.which("dita.bat")


@unittest.skipUnless(DITA, "DITA-OT nicht ueber PATH erreichbar")
class DitaOtIntegrationTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _lauf(self, *zusatz):
        ausgabe = io.StringIO()
        with contextlib.redirect_stdout(ausgabe):
            rc = vd.main(["--input", str(self.tmp), "--dita-ot", DITA,
                          "--root", str(self.tmp / "contents/project_content.ditamap"),
                          *zusatz])
        return rc, ausgabe.getvalue()

    def test_quellen_unveraendert_und_conkeyref_angenommen(self):
        baue_baum(self.tmp)
        vorher = summen(self.tmp)
        rc, log = self._lauf()
        self.assertEqual(summen(self.tmp), vorher, "Quelldatei veraendert")
        self.assertEqual(rc, 0, log)
        self.assertIn("[HINWEIS]", log)
        self.assertIn("DOTJ046E", log)

    def test_falscher_schluessel_ueber_root_map_gemeldet(self):
        baue_baum(self.tmp, schluessel="sh.warn.falsch")
        rc, log = self._lauf("--exclude", str(self.tmp / "contents/shared"))
        self.assertEqual(rc, 1, log)
        self.assertIn("(Transitiv): ", log)
        self.assertIn("sh.warn.falsch", log)


if __name__ == "__main__":
    unittest.main()
