#!/usr/bin/env python3
"""
Unit tests for validate_dita.py (module C, from v2.0.0, extended in
v3.0.0 for several main maps).

Run from the repository root:
    python -m unittest discover -s tests -v

Two groups:
  - Logic tests (without DITA-OT): classification of messages,
    detection of overwritten files, excluded folders, checksum
    comparison, command line, several main maps. DITA-OT is replaced by
    fixed log texts or by a stand-in for subprocess.run.
  - Integration tests with real DITA-OT (only if "dita" is reachable on
    PATH, otherwise skipped): small A+B tree with B under
    contents/shared/, sources unchanged after the run, conkeyref topic
    not rejected, wrong key reported through the main map; two main
    maps with a shared topic, key missing in one of them.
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

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / ".github" / "actions" / "validate"))

import validate_dita as vd  # noqa: E402


# --- Test tree A+B (B under contents/shared/) ------------------------------

XML = '<?xml version="1.0" encoding="UTF-8"?>\n'
DT_CONCEPT = '<!DOCTYPE concept PUBLIC "-//OASIS//DTD DITA 1.3 Concept//EN" "concept.dtd">\n'
DT_TASK = '<!DOCTYPE task PUBLIC "-//OASIS//DTD DITA 1.3 Task//EN" "task.dtd">\n'
DT_MAP = '<!DOCTYPE map PUBLIC "-//OASIS//DTD DITA 1.3 Map//EN" "map.dtd">\n'

HAZ = ('<hazardstatement type="warning" id="example"><messagepanel>'
       '<typeofhazard>x</typeofhazard><howtoavoid><sl><sli>x</sli></sl></howtoavoid>'
       '</messagepanel></hazardstatement>')


def _map(title, content):
    return XML + DT_MAP + f'<map xml:lang="en-US"><title>{title}</title>{content}</map>\n'


def build_tree(root, key="fr.warn.test"):
    """Small A+B tree: keydef, conref and conkeyref to files outside the
    folder of the respective input file."""
    files = {
        "contents/shared/contents/fr.warn/c.sh.004.warn.test.dita":
            XML + DT_CONCEPT + '<concept id="c.sh.004" xml:lang="en-US"><title>W</title>'
            f'<conbody>{HAZ}</conbody></concept>\n',
        "contents/shared/contents/fr.note/c.sh.005.note.test.dita":
            XML + DT_CONCEPT + '<concept id="c.sh.005" xml:lang="en-US"><title>N</title>'
            '<conbody><note id="example">x</note></conbody></concept>\n',
        "contents/shared/contents/maps/sh.fragments.ditamap":
            _map("F", '<keydef keys="fr.warn.test" href="../fr.warn/c.sh.004.warn.test.dita"/>'),
        "contents/maps/reference_collection.ditamap":
            _map("R", '<mapref href="../shared/contents/maps/sh.fragments.ditamap"/>'),
        "contents/to.task/t.001.warning.dita":
            XML + DT_TASK + '<task id="t.001" xml:lang="en-US"><title>T</title><taskbody>'
            f'<prereq><hazardstatement conkeyref="{key}/example"><messagepanel>'
            '<typeofhazard/><howtoavoid/></messagepanel></hazardstatement></prereq>'
            '<steps><step><cmd>x</cmd></step></steps></taskbody></task>\n',
        "contents/to.concept/c.001.conref.dita":
            XML + DT_CONCEPT + '<concept id="c.001" xml:lang="en-US"><title>C</title><conbody>'
            '<note conref="../shared/contents/fr.note/c.sh.005.note.test.dita#c.sh.005/example"/>'
            '</conbody></concept>\n',
        "contents/project_content.ditamap":
            _map("A", '<mapref href="maps/reference_collection.ditamap"/>'
                      '<topicref href="to.task/t.001.warning.dita"/>'
                      '<topicref href="to.concept/c.001.conref.dita"/>'),
    }
    for rel, content in files.items():
        path = Path(root) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def build_two_main_maps(root, key_in_second="fr.warn.test"):
    """Tree A+B with two main maps directly under contents/ that share the
    topic t.001 (conkeyref fr.warn.test/example). The second main map
    defines its fragment key itself, with the name `key_in_second` - a
    different name means the key is wrong in this map only."""
    build_tree(root)
    shared_topics = ('<topicref href="to.task/t.001.warning.dita"/>'
                     '<topicref href="to.concept/c.001.conref.dita"/>')
    files = {
        # First main map: key from B through the reference collection.
        "contents/operating_manual.ditamap":
            _map("Operating manual",
                 '<keydef keys="document.number"><topicmeta><linktext>OM-1</linktext>'
                 '</topicmeta></keydef><mapref href="maps/reference_collection.ditamap"/>'
                 + shared_topics),
        # Second main map: defines the fragment key directly.
        "contents/maintenance_manual.ditamap":
            _map("Maintenance manual",
                 '<keydef keys="document.number"><topicmeta><linktext>MM-1</linktext>'
                 f'</topicmeta></keydef><keydef keys="{key_in_second}" '
                 'href="shared/contents/fr.warn/c.sh.004.warn.test.dita"/>'
                 + shared_topics),
    }
    (Path(root) / "contents/project_content.ditamap").unlink()
    for rel, content in files.items():
        (Path(root) / rel).write_text(content, encoding="utf-8")


def sums(root):
    return {p: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(Path(root).rglob("*")) if p.is_file()}


INTERMEDIATE = (
    '<?xml version="1.0" encoding="UTF-8"?><?workdir /tmp/temp1?>'
    '<?doctype-public -//OASIS//DTD DITA 1.3 Concept//EN?>'
    '<concept xmlns:ditaarch="http://dita.oasis-open.org/architecture/2005/" '
    'id="c.sh.005" xml:lang="en-US" ditaarch:DITAArchVersion="1.3" '
    'class="- topic/topic concept/concept " xtrf="file:/x/c.sh.005.note.test.dita">'
    '<title class="- topic/title ">N</title></concept>')

LOG_046 = ("Error: file:/x/t.001.warning.dita:1:2: [DOTJ046E] The @conkeyref attribute "
           "value 'fr.warn.test/example' cannot be resolved")
LOG_036 = "Warning: file:/x/sh.fragments.ditamap:5:72: [DOTJ036W] The 'file:/x/c.dita' resource is outside"
LOG_088 = "Error: file:/x/t.dita:1:2: [DOTJ088E] XML parsing error"
LOG_047 = "Info: [DOTJ047I] Unable to find key definition"


def run_main(args):
    """Runs main() and returns (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = vd.main(args)
    return rc, out.getvalue(), err.getvalue()


# --- Logic tests (without DITA-OT) -----------------------------------------

class ClassificationTest(unittest.TestCase):

    def test_046_single_with_root_is_note(self):
        self.assertEqual(vd.classify("DOTJ046", "E", True, True), vd.NOTE)

    def test_046_single_without_root_stays_error(self):
        self.assertEqual(vd.classify("DOTJ046", "E", True, False), vd.ERROR)

    def test_046_transitive_stays_error(self):
        self.assertEqual(vd.classify("DOTJ046", "E", False, True), vd.ERROR)

    def test_036_single_is_note(self):
        self.assertEqual(vd.classify("DOTJ036", "W", True, False), vd.NOTE)

    def test_036_transitive_stays_warning(self):
        self.assertEqual(vd.classify("DOTJ036", "W", False, True), vd.WARNING)

    def test_other_errors_stay_errors(self):
        self.assertEqual(vd.classify("DOTJ088", "E", True, True), vd.ERROR)
        self.assertEqual(vd.classify("DOTX008", "F", True, True), vd.ERROR)

    def test_parse_log(self):
        log = "\n".join([LOG_046, LOG_036, LOG_088, LOG_047, LOG_088])
        findings = vd.parse_log(log, "t.dita", vd.CAT_SINGLE, True, True)
        levels = sorted(f.severity for f in findings)
        # 088 twice in the log -> reported once; 047 (info) ignored
        self.assertEqual(levels, [vd.ERROR, vd.NOTE, vd.NOTE])
        note_046 = [f for f in findings if "DOTJ046E" in f.message][0]
        self.assertIn("transitive", note_046.message)

    def test_transitive_finding_names_main_map(self):
        finding = vd.Finding(Path("contents/b.ditamap"), vd.CAT_TRANSITIVE,
                             vd.ERROR, LOG_046)
        self.assertTrue(str(finding).startswith(
            f"[ERROR] main map {Path('contents/b.ditamap')} (Transitive): "))


class CommandTest(unittest.TestCase):

    def test_protection_parameter_in_every_call(self):
        command = vd.dita_ot_command("dita", "x.dita", "/tmp/out")
        self.assertIn("-Dclean-preprocess.use-result-filename=false", command)
        self.assertEqual(command[command.index("-f") + 1], "dita")

    def test_single_and_transitive_use_the_same_command(self):
        calls = []

        def stand_in(command, **_kw):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0, "", "")

        with mock.patch.object(vd.subprocess, "run", stand_in):
            vd.check_dtd(Path("a.dita"), "dita", "/tmp")
            vd.check_transitive(Path("root.ditamap"), "dita", "/tmp")
        self.assertEqual(len(calls), 2)
        for command in calls:
            self.assertIn(vd.DITA_OT_PROTECTION, command)


class IntermediateFileTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_overwritten_file_own_message(self):
        file = self.tmp / "c.sh.005.note.test.dita"
        file.write_text(INTERMEDIATE, encoding="utf-8")
        findings = vd.check_doctype_version(file)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].severity, vd.ERROR)
        self.assertEqual(findings[0].category, vd.CAT_PROTECTION)
        self.assertIn("git restore", findings[0].message)
        self.assertIn("git submodule update --force", findings[0].message)

    def test_missing_doctype_without_marks_stays_convention(self):
        file = self.tmp / "c.001.dita"
        file.write_text('<?xml version="1.0"?><concept id="c.001" xml:lang="en-US">'
                        '<title>x</title></concept>', encoding="utf-8")
        findings = vd.check_doctype_version(file)
        self.assertEqual(findings[0].category, vd.CAT_CONVENTION)
        self.assertIn("No DOCTYPE", findings[0].message)

    def test_valid_file_no_finding(self):
        file = self.tmp / "c.001.dita"
        file.write_text(XML + DT_CONCEPT + '<concept id="c.001" xml:lang="en-US">'
                        '<title>x</title></concept>', encoding="utf-8")
        self.assertEqual(vd.check_doctype_version(file), [])


class FileSearchTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        build_tree(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_without_exclude_all_files(self):
        files, _, _ = vd.find_dita_files([self.tmp])
        self.assertEqual(len(files), 7)

    def test_exclude_submodule(self):
        files, _, skipped = vd.find_dita_files([self.tmp], [self.tmp / "contents" / "shared"])
        self.assertEqual(len(files), 4)
        self.assertTrue(all("shared" not in f.parts for f in files))
        self.assertEqual(list(skipped.values()), [3])

    def test_exclude_only_whole_folder(self):
        # "contents/sh" must not match "contents/shared"
        (self.tmp / "contents" / "sh").mkdir()
        files, _, _ = vd.find_dita_files([self.tmp], [self.tmp / "contents" / "sh"])
        self.assertEqual(len(files), 7)


class SourceProtectionTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        build_tree(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_changed_file_is_reported(self):
        file = self.tmp / "contents/shared/contents/fr.note/c.sh.005.note.test.dita"
        before = vd.checksums([file])
        file.write_text(INTERMEDIATE, encoding="utf-8")
        findings = vd.check_unchanged(before, vd.checksums([file]))
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].severity, vd.ERROR)
        self.assertIn("git restore", findings[0].message)

    def test_main_reports_overwriting_by_dita_ot(self):
        """Stand-in for DITA-OT that overwrites a source: main() must
        report it as an ERROR (safety net)."""
        victim = self.tmp / "contents/shared/contents/fr.note/c.sh.005.note.test.dita"

        def stand_in(command, **_kw):
            victim.write_text(INTERMEDIATE, encoding="utf-8")
            return subprocess.CompletedProcess(command, 0, "", "")

        with mock.patch.object(vd.subprocess, "run", stand_in):
            rc, out, _ = run_main(["--input", str(self.tmp), "--dita-ot", sys.executable,
                                   "--exclude", str(self.tmp / "contents/shared")])
        self.assertEqual(rc, 1)
        self.assertIn("changed during the check", out)

    def test_main_unknown_exclude_is_usage_error(self):
        rc, _, _ = run_main(["--input", str(self.tmp), "--dita-ot", sys.executable,
                             "--exclude", str(self.tmp / "doesnotexist")])
        self.assertEqual(rc, 2)


class SeveralMainMapsTest(unittest.TestCase):
    """v3.0.0 (DITA-055): --root takes several main maps, each is checked
    transitively on its own, findings name their main map."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        build_two_main_maps(self.tmp)
        self.map_a = self.tmp / "contents/operating_manual.ditamap"
        self.map_b = self.tmp / "contents/maintenance_manual.ditamap"
        self.calls = []

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _stand_in(self, faulty_map=None):
        """DITA-OT stand-in: reports DOTJ046E only for the transitive run
        of `faulty_map`."""
        def stand_in(command, **_kw):
            self.calls.append(command)
            input_file = command[command.index("-i") + 1]
            log = LOG_046 if faulty_map and input_file == str(faulty_map) else ""
            return subprocess.CompletedProcess(command, 0, log, "")
        return stand_in

    def _transitive_inputs(self):
        return [c[c.index("-i") + 1] for c in self.calls
                if c[c.index("-i") + 1].endswith(("operating_manual.ditamap",
                                                    "maintenance_manual.ditamap"))
                and Path(c[c.index("-o") + 1]).name.startswith("transitive_out_")]

    def test_each_main_map_checked_transitively(self):
        with mock.patch.object(vd.subprocess, "run", self._stand_in()):
            rc, out, _ = run_main(["--input", str(self.tmp), "--dita-ot", sys.executable,
                                   "--root", str(self.map_a), str(self.map_b)])
        self.assertEqual(rc, 0, out)
        self.assertEqual(self._transitive_inputs(), [str(self.map_a), str(self.map_b)])
        self.assertIn("Checked transitively: 2 main map(s)", out)
        self.assertIn(f"Runtime transitive check {self.map_a}", out)
        self.assertIn(f"Runtime transitive check {self.map_b}", out)

    def test_own_output_folder_per_main_map(self):
        with mock.patch.object(vd.subprocess, "run", self._stand_in()):
            run_main(["--input", str(self.tmp), "--dita-ot", sys.executable,
                      "--root", str(self.map_a), str(self.map_b)])
        folders = [Path(c[c.index("-o") + 1]).name for c in self.calls
                   if Path(c[c.index("-o") + 1]).name.startswith("transitive_out_")]
        self.assertEqual(folders, ["transitive_out_0", "transitive_out_1"])

    def test_error_in_one_main_map_names_it(self):
        with mock.patch.object(vd.subprocess, "run", self._stand_in(faulty_map=self.map_b)):
            rc, out, _ = run_main(["--input", str(self.tmp), "--dita-ot", sys.executable,
                                   "--root", str(self.map_a), str(self.map_b)])
        self.assertEqual(rc, 1, out)
        self.assertIn(f"[ERROR] main map {self.map_b} (Transitive): ", out)
        self.assertNotIn(f"main map {self.map_a} (Transitive)", out)

    def test_one_main_map_as_before(self):
        with mock.patch.object(vd.subprocess, "run", self._stand_in()):
            rc, out, _ = run_main(["--input", str(self.tmp), "--dita-ot", sys.executable,
                                   "--root", str(self.map_a)])
        self.assertEqual(rc, 0, out)
        self.assertEqual(self._transitive_inputs(), [str(self.map_a)])
        self.assertIn("Checked transitively: 1 main map(s)", out)

    def test_root_given_twice_and_duplicates(self):
        with mock.patch.object(vd.subprocess, "run", self._stand_in()):
            rc, _, _ = run_main(["--input", str(self.tmp), "--dita-ot", sys.executable,
                                 "--root", str(self.map_a), "--root", str(self.map_b),
                                 str(self.map_a)])
        self.assertEqual(rc, 0)
        self.assertEqual(self._transitive_inputs(), [str(self.map_a), str(self.map_b)])

    def test_missing_main_map_is_usage_error(self):
        missing = self.tmp / "contents/missing.ditamap"
        with mock.patch.object(vd.subprocess, "run", self._stand_in()):
            rc, _, err = run_main(["--input", str(self.tmp), "--dita-ot", sys.executable,
                                   "--root", str(self.map_a), str(missing)])
        self.assertEqual(rc, 2)
        self.assertIn(str(missing), err)
        self.assertEqual(self.calls, [], "no DITA-OT run after a usage error")

    def test_046_single_is_note_with_several_roots(self):
        """The single-file loop knows a main map is given -> DOTJ046E is a
        NOTE there, the transitive check of the other map stays strict."""
        def stand_in(command, **_kw):
            self.calls.append(command)
            return subprocess.CompletedProcess(command, 0, LOG_046, "")

        with mock.patch.object(vd.subprocess, "run", stand_in):
            rc, out, _ = run_main(["--input", str(self.tmp), "--dita-ot", sys.executable,
                                   "--root", str(self.map_a), str(self.map_b)])
        self.assertEqual(rc, 1)
        self.assertIn("[NOTE] ", out)
        self.assertIn(f"[ERROR] main map {self.map_a} (Transitive)", out)
        self.assertIn(f"[ERROR] main map {self.map_b} (Transitive)", out)


# --- Integration tests with real DITA-OT -----------------------------------

DITA = shutil.which("dita") or shutil.which("dita.bat")


@unittest.skipUnless(DITA, "DITA-OT not reachable on PATH")
class DitaOtIntegrationTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, roots, *extra):
        return run_main(["--input", str(self.tmp), "--dita-ot", DITA,
                         "--root", *[str(self.tmp / r) for r in roots], *extra])

    def test_sources_unchanged_and_conkeyref_accepted(self):
        build_tree(self.tmp)
        before = sums(self.tmp)
        rc, log, _ = self._run(["contents/project_content.ditamap"])
        self.assertEqual(sums(self.tmp), before, "source file changed")
        self.assertEqual(rc, 0, log)
        self.assertIn("[NOTE]", log)
        self.assertIn("DOTJ046E", log)

    def test_wrong_key_reported_through_main_map(self):
        build_tree(self.tmp, key="fr.warn.wrong")
        rc, log, _ = self._run(["contents/project_content.ditamap"],
                               "--exclude", str(self.tmp / "contents/shared"))
        self.assertEqual(rc, 1, log)
        self.assertIn("(Transitive): ", log)
        self.assertIn("fr.warn.wrong", log)

    def test_two_main_maps_valid(self):
        build_two_main_maps(self.tmp)
        before = sums(self.tmp)
        rc, log, _ = self._run(["contents/operating_manual.ditamap",
                                "contents/maintenance_manual.ditamap"],
                               "--exclude", str(self.tmp / "contents/shared"))
        self.assertEqual(sums(self.tmp), before, "source file changed")
        self.assertEqual(rc, 0, log)
        self.assertIn("Checked transitively: 2 main map(s)", log)

    def test_wrong_key_in_second_main_map_only(self):
        build_two_main_maps(self.tmp, key_in_second="fr.warn.tset")
        map_a = self.tmp / "contents/operating_manual.ditamap"
        map_b = self.tmp / "contents/maintenance_manual.ditamap"
        rc, log, _ = self._run(["contents/operating_manual.ditamap",
                                "contents/maintenance_manual.ditamap"],
                               "--exclude", str(self.tmp / "contents/shared"))
        self.assertEqual(rc, 1, log)
        self.assertIn(f"[ERROR] main map {map_b} (Transitive): ", log)
        self.assertIn("DOTJ046E", log)
        self.assertNotIn(f"[ERROR] main map {map_a} (Transitive)", log)


if __name__ == "__main__":
    unittest.main()
