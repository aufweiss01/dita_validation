#!/usr/bin/env python3
"""
validate_dita.py - module C (dita_validation), version v3.0.0

Checks DITA content (topics, maps) against the matching DTDs and against
the binding file conventions of the configuration protocol (section 4):
DOCTYPE public ID with version "1.3", xml:lang on the root element.

Scope (protocol sections 4 and 7 C):
  - ONLY DITA content (.dita/.ditamap) against the standard OASIS DTDs.
  - NOT responsible for .tbx (module F) or valuelists.xml/
    design-values.xml (modules E/G/H) - the file search does not
    collect these extensions at all.

Three check mechanisms (the third optional, complementary):
  1. DTD conformance + reference integrity per single file (mapref/
     keyref/conref): DITA-OT call (`dita -v -i ... -f dita -o ...`),
     log text evaluated against the documented message ID pattern:
       [PPPPnnnS]  P=prefix (4 capital letters), n=number (3 digits),
                   S=severity (E/F/W/I)
     E/F block, W warns, I is ignored. Exceptions of the single-file
     check: see "Classification" below.
  2. Convention check (DOCTYPE "1.3", xml:lang): non-validating XML
     parsing with the Python standard library (xml.dom.minidom) - no
     DTD loading, no external dependency. (lxml.etree.DTD is unsuitable
     for the real DITA 1.3 DTDs: the libxml2 amplification protection
     aborts. DITA-OT does the DTD check itself.)
  3. Optional transitive check (--root): checks the complete map chain
     of one or more main maps, each in its own DITA-OT run (A and A+B:
     every .ditamap directly under contents/, B alone:
     contents/shared_content.ditamap; the calling validate.yml
     determines the main maps). Catches reference and key errors that
     are only visible with the complete key space of a main map.
     Complements, does NOT replace the single-file loop. Every finding
     of this check names its main map.

Protection of the source files (v2.0.0, DITA-011, protocol section 4):
  - Every DITA-OT call gets -Dclean-preprocess.use-result-filename=false.
    Without this setting DITA-OT 4.4 writes, with -f dita, the
    intermediate version of files outside the folder of the input file
    (keydef, conref, conkeyref) over the source.
  - Checksums of all found files are compared before and after the
    DITA-OT runs. A changed file is an ERROR with a hint on how to
    restore it (safety net in case DITA-OT behaves differently in a
    future version).
  - A file that was already overwritten by DITA-OT before the check
    (e.g. by a local run without the setting) is recognised by the
    marks of the intermediate version (no DOCTYPE, but <?workdir ...?>,
    xtrf=, ditaarch:DITAArchVersion) and rejected with its own message
    and a restore hint.

Classification (v2.0.0, DITA-011) - only in the single-file loop:
  - [DOTJ046E] (conkeyref key unknown) becomes a NOTE if --root is
    given. A topic checked on its own does not know the keys of the
    main map; whether the key is correct is checked strictly by the
    transitive check (ERROR there). Without --root DOTJ046E stays an
    ERROR.
  - [DOTJ036W] (file outside the folder of the input file) becomes a
    NOTE: the message only appears because a sub-map is used on its own
    as the entry point. The transitive check still reports it as a
    WARNING.
  NOTES are printed but do not block.

File search: folders that are a DITA-OT installation (subfolder
plugins/org.dita.base) are skipped and named in the log. Folders given
with --exclude (e.g. submodule B under contents/shared in A) are also
skipped in the single-file loop and named in the log; the transitive
check still covers their files as far as a main map includes them.

Usage:
    python validate_dita.py --input <path> [<path> ...]
                            [--root <main-map> [<main-map> ...]]
                            [--exclude <folder> [<folder> ...]]
                            [--dita-ot <path-to-dita>]

Exit code:
    0  - no errors. Warnings and notes possible, they do not block.
    1  - at least one error (E/F, convention violation, changed file).
    2  - usage error (e.g. DITA-OT not found, path does not exist).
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

# --- Constants -----------------------------------------------------------

# Documented DITA-OT message ID convention: 4 capital letters prefix,
# 3-digit number, severity letter (I/W/E/F).
MESSAGE_PATTERN = re.compile(r"\[([A-Z]{4}\d{3})([EFW])\]")

REQUIRED_VERSION = "1.3"

# Protection against overwriting source files (protocol section 4,
# findings DITA-003). Set on every DITA-OT call.
DITA_OT_PROTECTION = "-Dclean-preprocess.use-result-filename=false"

# Messages classified differently in the single-file loop only.
CONKEYREF_UNKNOWN = "DOTJ046"   # only with --root -> NOTE
OUTSIDE_INPUT = "DOTJ036"       # always -> NOTE

# Severities.
ERROR = "ERROR"
WARNING = "WARNING"
NOTE = "NOTE"

# Categories of findings.
CAT_SINGLE = "DTD/reference"
CAT_TRANSITIVE = "Transitive"
CAT_CONVENTION = "Convention"
CAT_PROTECTION = "Source protection"

# Marks of a file overwritten by DITA-OT (intermediate version).
INTERMEDIATE_MARKS = ("<?workdir", "ditaarch:DITAArchVersion", 'xtrf="')

RESTORE_HINT = ("Restore it with 'git restore <file>' in the repository of the "
                "file; if it is in the submodule shared_content: "
                "'git submodule update --force'.")

# Known Windows installation path. Only a fallback if "dita"/"dita.bat"
# is not found on PATH and --dita-ot is missing.
DITA_OT_FALLBACK_WINDOWS = r"C:\Program Files\dita-ot\dita-ot-4.4\bin\dita.bat"

# Marker of a DITA-OT installation (subfolder of the base plugin).
DITA_OT_MARKER = Path("plugins") / "org.dita.base"


# --- Data class (kept simple, no external dependencies) -----------------

class Finding:
    def __init__(self, file, category, severity, message):
        self.file = file
        self.category = category    # CAT_SINGLE, CAT_TRANSITIVE, CAT_CONVENTION, CAT_PROTECTION
        self.severity = severity    # ERROR, WARNING or NOTE
        self.message = message

    def __str__(self):
        if self.category == CAT_TRANSITIVE:
            # The file of a transitive finding is always the main map.
            return f"[{self.severity}] main map {self.file} ({self.category}): {self.message}"
        return f"[{self.severity}] {self.file} ({self.category}): {self.message}"


# --- Step 1: find files --------------------------------------------------

def _dita_ot_folder(file, root, cache):
    """
    Returns the folder of the DITA-OT installation that contains `file`
    (searched up to `root`), otherwise None.
    """
    folder = file.parent
    while True:
        if folder not in cache:
            cache[folder] = (folder / DITA_OT_MARKER).is_dir()
        if cache[folder]:
            return folder
        if folder == root or folder == folder.parent:
            return None
        folder = folder.parent


def _excluded_by(file, excludes):
    """Returns the excluded folder that contains `file`, otherwise None."""
    resolved = file.resolve()
    for folder in excludes:
        if resolved == folder or folder in resolved.parents:
            return folder
    return None


def find_dita_files(roots, excludes=()):
    """
    Searches recursively for .dita and .ditamap files below the given
    root paths. .git, DITA-OT installations and the folders in
    `excludes` are left out.

    Returns: (file list,
              {DITA-OT folder: number of files},
              {excluded folder: number of files})
    """
    excludes = [Path(e).resolve() for e in excludes]
    found = []
    dita_ot_skipped = {}
    user_skipped = {e: 0 for e in excludes}
    marker_cache = {}
    for root in roots:
        root = Path(root)
        if not root.exists():
            raise FileNotFoundError(f"Path does not exist: {root}")
        for pattern in ("*.dita", "*.ditamap"):
            for file in root.rglob(pattern):
                if ".git" in file.parts:
                    continue
                excluded = _excluded_by(file, excludes)
                if excluded is not None:
                    user_skipped[excluded] += 1
                    continue
                dita_ot = _dita_ot_folder(file, root, marker_cache)
                if dita_ot is not None:
                    dita_ot_skipped[dita_ot] = dita_ot_skipped.get(dita_ot, 0) + 1
                    continue
                found.append(file)
    seen = set()
    unique = []
    for file in found:
        resolved = file.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(file)
    return unique, dita_ot_skipped, user_skipped


# --- Step 2: DTD conformance + reference integrity (DITA-OT) ------------

def find_dita_ot_executable(explicit):
    if explicit:
        path = Path(explicit)
        if path.exists():
            return str(path)
        raise FileNotFoundError(f"--dita-ot path not found: {path}")

    for name in ("dita", "dita.bat"):
        found = shutil.which(name)
        if found:
            return found

    fallback = Path(DITA_OT_FALLBACK_WINDOWS)
    if fallback.exists():
        return str(fallback)

    raise FileNotFoundError(
        "DITA-OT not found (neither on PATH nor at the known fallback path "
        f"'{DITA_OT_FALLBACK_WINDOWS}'). Please pass --dita-ot explicitly."
    )


def dita_ot_command(dita_ot_path, input_file, output_folder):
    """Command line for a DITA-OT run (the same for both modes)."""
    return [dita_ot_path, "-v", "-i", str(input_file), "-f", "dita",
            "-o", str(output_folder), DITA_OT_PROTECTION]


def classify(message_id, severity, single_file, root_given):
    """
    Returns ERROR, WARNING, NOTE or None (ignore) for a DITA-OT message.
    Exceptions apply only in the single-file check.
    """
    if single_file:
        if message_id == CONKEYREF_UNKNOWN and root_given:
            return NOTE
        if message_id == OUTSIDE_INPUT:
            return NOTE
    if severity in ("E", "F"):
        return ERROR
    if severity == "W":
        return WARNING
    return None


def parse_log(log_text, file, category, single_file, root_given):
    """Evaluates the DITA-OT log by message IDs (per line, without duplicates)."""
    findings = []
    seen = set()
    for line in log_text.splitlines():
        for message_id, severity in MESSAGE_PATTERN.findall(line):
            level = classify(message_id, severity, single_file, root_given)
            if level is None:
                continue
            message = line.strip()
            if level == NOTE and message_id == CONKEYREF_UNKNOWN:
                message += (" -- the single-file check does not know the keys of "
                            "the main map; the key is checked in the transitive "
                            "check.")
            elif level == NOTE and message_id == OUTSIDE_INPUT:
                message += (" -- only appears because the file is used on its own "
                            "as the entry point.")
            key = (level, message)
            if key in seen:
                continue
            seen.add(key)
            findings.append(Finding(file, category, level, message))
    return findings


def _dita_ot_run(input_file, dita_ot_path, output_folder, timeout, category,
                 single_file, root_given):
    try:
        result = subprocess.run(
            dita_ot_command(dita_ot_path, input_file, output_folder),
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return [Finding(input_file, category, ERROR,
                        f"DITA-OT call aborted after {timeout} s (timeout).")]
    log_text = (result.stdout or "") + (result.stderr or "")
    return parse_log(log_text, input_file, category, single_file, root_given)


def check_dtd(file, dita_ot_path, temp_base, root_given=False):
    """Single-file check with DITA-OT (mechanism 1)."""
    output_folder = Path(temp_base) / f"out_{abs(hash(str(file)))}"
    return _dita_ot_run(file, dita_ot_path, output_folder, 120,
                        CAT_SINGLE, True, root_given)


def check_transitive(main_map, dita_ot_path, temp_base, index=0):
    """
    Transitive check from one main map (mechanism 3). Strict: no
    exceptions in the classification. Here too DITA-OT returns exit code
    0 for E findings - only the log evaluation counts. Each main map
    gets its own output folder (`index`).
    """
    output_folder = Path(temp_base) / f"transitive_out_{index}"
    return _dita_ot_run(main_map, dita_ot_path, output_folder, 180,
                        CAT_TRANSITIVE, False, True)


# --- Source protection: checksums before/after ---------------------------

def checksums(files):
    sums = {}
    for file in files:
        try:
            sums[file] = hashlib.sha256(Path(file).read_bytes()).hexdigest()
        except OSError:
            sums[file] = None
    return sums


def check_unchanged(before, after):
    findings = []
    for file, checksum in before.items():
        if after.get(file) != checksum:
            findings.append(Finding(file, CAT_PROTECTION, ERROR,
                                    "File was changed during the check "
                                    "(probably overwritten by DITA-OT). "
                                    + RESTORE_HINT))
    return findings


# --- Step 3: convention check --------------------------------------------

def is_intermediate_file(file):
    """True if the file carries the marks of a DITA-OT intermediate version."""
    try:
        head = Path(file).read_text(encoding="utf-8", errors="replace")[:8000]
    except OSError:
        return False
    return any(mark in head for mark in INTERMEDIATE_MARKS)


def check_doctype_version(file):
    """Checks whether the DOCTYPE public ID contains the version '1.3'."""
    try:
        doc = xml.dom.minidom.parse(str(file))
    except ExpatError as e:
        return [Finding(file, CAT_CONVENTION, ERROR,
                        f"File cannot be read as XML: {e}")]

    doctype = doc.doctype
    public_id = doctype.publicId if doctype else None
    if not public_id:
        if is_intermediate_file(file):
            return [Finding(file, CAT_PROTECTION, ERROR,
                            "No DOCTYPE - the file is an intermediate version "
                            "created by DITA-OT; the source was probably "
                            "overwritten by a DITA-OT run without "
                            "clean-preprocess.use-result-filename=false. "
                            + RESTORE_HINT)]
        return [Finding(file, CAT_CONVENTION, ERROR,
                        "No DOCTYPE with a public ID found.")]
    if REQUIRED_VERSION not in public_id:
        return [Finding(file, CAT_CONVENTION, ERROR,
                        f"DOCTYPE public ID without version '{REQUIRED_VERSION}': "
                        f"'{public_id}'")]
    return []


def check_xml_lang(file):
    """Checks whether xml:lang is set on the root element."""
    try:
        doc = xml.dom.minidom.parse(str(file))
    except ExpatError:
        return []  # already reported by check_doctype_version

    root = doc.documentElement
    if not root.getAttribute("xml:lang"):
        return [Finding(file, CAT_CONVENTION, ERROR,
                        "xml:lang is missing on the root element.")]
    return []


# --- Orchestration --------------------------------------------------------

def _unique(paths):
    """Removes duplicates (same file), keeps the order."""
    seen = set()
    result = []
    for path in paths:
        resolved = Path(path).resolve()
        if resolved not in seen:
            seen.add(resolved)
            result.append(Path(path))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Module C - DTD and convention check for DITA content."
    )
    parser.add_argument("--input", nargs="+", required=True,
                        help="One or more repository root paths (A alone, A+B or B alone).")
    parser.add_argument("--dita-ot", default=None,
                        help="Explicit path to dita/dita.bat. Otherwise PATH, then a known fallback.")
    parser.add_argument("--root", nargs="+", action="extend", default=[],
                        help="Optional: one or more main maps for the additional transitive "
                             "check, each checked on its own (A: every .ditamap directly "
                             "under contents/, B alone: contents/shared_content.ditamap).")
    parser.add_argument("--exclude", nargs="*", default=[],
                        help="Optional: folders the single-file loop skips "
                             "(e.g. contents/shared in A). The transitive check "
                             "is not affected.")
    args = parser.parse_args(argv)

    try:
        dita_ot_path = find_dita_ot_executable(args.dita_ot)
    except FileNotFoundError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    for folder in args.exclude:
        if not Path(folder).is_dir():
            print(f"ERROR: --exclude folder not found: {folder}", file=sys.stderr)
            return 2

    main_maps = _unique(args.root)
    missing = [m for m in main_maps if not m.is_file()]
    if missing:
        for m in missing:
            print(f"ERROR: --root main map not found: {m}", file=sys.stderr)
        return 2

    try:
        files, dita_ot_skipped, user_skipped = find_dita_files(args.input, args.exclude)
    except FileNotFoundError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    for folder, count in dita_ot_skipped.items():
        print(f"NOTE: DITA-OT installation skipped: {folder} "
              f"({count} .dita/.ditamap file(s) not checked)")
    for folder, count in user_skipped.items():
        print(f"NOTE: folder skipped in the single-file loop (--exclude): "
              f"{folder} ({count} .dita/.ditamap file(s))")
    if main_maps:
        print(f"Main maps for the transitive check ({len(main_maps)}): "
              + ", ".join(str(m) for m in main_maps))

    if not files and not main_maps:
        print("No .dita/.ditamap files found.")
        return 0

    all_findings = []
    # Convention check first: detects files that were already
    # overwritten BEFORE this run.
    for file in files:
        all_findings.extend(check_doctype_version(file))
        all_findings.extend(check_xml_lang(file))

    # Checksums of all DITA files under --input (also the excluded ones,
    # because DITA-OT reads them through references).
    all_sources = [f for r in args.input for p in ("*.dita", "*.ditamap")
                   for f in Path(r).rglob(p) if ".git" not in f.parts]
    before = checksums(all_sources)

    transitive_times = []
    with tempfile.TemporaryDirectory(prefix="dita_validation_") as temp_base:
        start = time.monotonic()
        for file in files:
            all_findings.extend(check_dtd(file, dita_ot_path, temp_base,
                                          root_given=bool(main_maps)))
        single_time = time.monotonic() - start

        for index, main_map in enumerate(main_maps):
            start = time.monotonic()
            all_findings.extend(check_transitive(main_map, dita_ot_path,
                                                 temp_base, index))
            transitive_times.append((main_map, time.monotonic() - start))

    all_findings.extend(check_unchanged(before, checksums(all_sources)))

    errors = [f for f in all_findings if f.severity == ERROR]
    warnings = [f for f in all_findings if f.severity == WARNING]
    notes = [f for f in all_findings if f.severity == NOTE]

    print(f"\nChecked: {len(files)} file(s) individually")
    if main_maps:
        print(f"Checked transitively: {len(main_maps)} main map(s)")
    print(f"Errors:   {len(errors)}")
    print(f"Warnings: {len(warnings)}")
    print(f"Notes:    {len(notes)} (do not block)")
    if files:
        print(f"Runtime single-file loop: {single_time:.1f} s "
              f"({single_time / len(files):.1f} s per file)")
    for main_map, duration in transitive_times:
        print(f"Runtime transitive check {main_map}: {duration:.1f} s")
    print()

    for f in errors + warnings + notes:
        print(f)

    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
