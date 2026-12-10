# dita_validation

Module C of the modular DITA document management (configuration
protocol, section 7 C). Checks DITA content (topics, maps) against the
matching DTDs and against the binding file conventions (DOCTYPE version,
`xml:lang`). Customer-neutral, exists once, mandatory for every product
(no `vars.USE_MODULE_X` needed, unlike the optional modules E, F, G, H
and Q).

## What this repository is responsible for - and what not

- **Responsible:** DTD conformance and reference integrity of `.dita` and
  `.ditamap` files (single-file check, complemented by a transitive check
  of every main map), convention check (DOCTYPE "1.3", `xml:lang`),
  protection of the source files against being overwritten by DITA-OT
  (from v2.0.0).
- **Not responsible:** `.tbx` (module F), `valuelists.xml`/
  `design-values.xml` (modules E/G/H) - each module checks its own file
  formats. Link check (module D), metadata Schematron (module E), naming
  (module Q), PDF/HTML publication (modules G/H).

## Structure

```
dita_validation/
├── README.md                            <- this file
├── .gitignore
├── .github/actions/validate/
│   ├── action.yml                       <- composite action, called by A/B
│   └── validate_dita.py                 <- file search, DTD/reference check via DITA-OT, convention check
└── tests/                               <- manual self-test, no CI job
    ├── test_validate_dita.py            <- unit tests (from v2.0.0)
    ├── valid/                           <- one valid example per type
    └── invalid/                         <- faulty counterparts, one error each
```

## Call from A or B

The calling `validate.yml` determines the main maps itself (every
`.ditamap` directly under `contents/`, except `contents/test.*.ditamap`)
and passes them to `root`:

```yaml
- uses: actions/checkout@v6
- name: Determine main maps
  id: main-maps
  run: ...                                  # see validate.yml of A and B
- uses: <org>/dita_validation/.github/actions/validate@v3.0.0
  with:
    path: .
    root: ${{ steps.main-maps.outputs.files }}   # e.g. "contents/operating_manual.ditamap contents/maintenance_manual.ditamap"
    exclude: contents/shared                      # only in A with B included, otherwise empty
```

| Input | Required | Meaning |
|---|---|---|
| `path` | no (default `.`) | Folder to check in the calling repository |
| `root` | no | Main maps for the additional transitive check, several separated by spaces. Each main map is checked on its own (from v3.0.0). A main map that does not exist is a usage error. |
| `exclude` | no (from v2.0.0) | Folders the single-file loop skips, several separated by spaces. A given folder that does not exist is a usage error - so in A set it only if B is included (see `validate.yml` of A). |

The version (`@v3.0.0`) is entered explicitly by the calling pipeline -
never updated automatically (configuration protocol section 6).
`actions/checkout` is necessary: the composite action does not check out
the calling repository.

**Inputs are passed as environment variables** (from v3.0.0), not as
expressions in the script text. The names of the main maps come from
file names in the calling repository; a file name can therefore never be
executed as a command. `root` and `exclude` are split at spaces, so main
map names must not contain spaces (`validate.yml` of A and B stops with
a message in that case).

## Important practical notes

**Two check modes, neither replaces the other.** The single-file loop
always runs and does not depend on the repository topology (it also
finds files that are in no map). The transitive check from each main map
adds errors that are only visible with the complete key space of that
map (e.g. wrong keys in `keyref`/`conkeyref`).

**Several main maps (from v3.0.0).** A repository A may contain several
documents, e.g. operating and maintenance manual from shared topics.
Each main map gets its own transitive DITA-OT run, because keys can
differ between the maps (e.g. `document.number`). Each finding of the
transitive check names its main map:

```
[ERROR] main map contents/maintenance_manual.ditamap (Transitive): Error: ... [DOTJ046E] ...
```

A topic used in two maps with a wrong key in both is reported once per
map. Measured with DITA-OT 4.4: one transitive run takes about 4 to 5 s
(mostly the start of Java and DITA-OT), the single-file loop about 3 to
4 s per file - an additional main map hardly changes the run time.

**Source files stay unchanged (from v2.0.0).** Without a special setting
DITA-OT 4.4 writes intermediate versions over source files that are
outside the folder of the checked file and are included by `keydef`,
`conref` or `conkeyref`. C therefore always calls DITA-OT with
`-Dclean-preprocess.use-result-filename=false`. In addition, C compares
checksums of all DITA files before and after the DITA-OT runs; a changed
file is an error.

**Files that were already overwritten are detected.** If a file has no
DOCTYPE line and carries the marks of a DITA-OT intermediate version
(`<?workdir ...?>`, `xtrf=`, `ditaarch:DITAArchVersion`), C reports an
error with a restore hint: `git restore <file>`, for files in the
submodule `shared_content` `git submodule update --force`.

**Notes instead of errors in the single-file check (from v2.0.0).** Two
messages only appear because a file is used on its own as the entry
point and do not block there (output as `[NOTE]`):

- `[DOTJ046E]` - a topic includes a fragment by `conkeyref` and, checked
  on its own, does not know the key. Applies only if `root` is set; the
  transitive check still reports a really wrong key as an error. Without
  `root` the message stays an error.
- `[DOTJ036W]` - a sub-map refers to files outside its folder. The
  transitive check still reports it as a warning.

**Do not check B twice in A.** With `exclude: contents/shared` the
single-file loop in A skips submodule B; B checks itself in its own
pipeline. The transitive check from the main maps of A still covers
everything A includes from B.

**The exit code of DITA-OT is unreliable.** Verified with DITA-OT 4.4.0:
for real DTD errors (severity `E`) DITA-OT still reports "BUILD
SUCCESSFUL" and returns exit code 0. The evaluation therefore uses the
message ID pattern `\[[A-Z]{4}\d{3}[EFW]\]` in the log text - for both
check modes.

**No `lxml`, no external Python dependencies.** The convention check
uses `xml.dom.minidom` from the standard library. `lxml.etree.DTD`
would be unsuitable for the DTD check anyway: tested with the real
DITA 1.3 DTDs, it aborts with "Maximum entity amplification factor
exceeded".

**DITA-OT is provided by this module itself**, no shared setup module
with D to H (configuration protocol section 4). Cached with
`actions/cache` (key `dita-ot-4.4.0`), only if it is not already on
PATH. Download, unpacking and cache are in `runner.temp` - never in the
working folder of the calling repository. As an additional safeguard the
file search skips every folder that is a DITA-OT installation (marked by
`plugins/org.dita.base`) and names it in the log.

**Run time is in the log.** At the end of each run the duration of the
single-file loop (total and per file) and of the transitive check of
each main map is printed.

**One-time manual step if this repository is private:** Under
"Settings > Actions > General > Access" access must be granted to A/B.
The modules are meant to stay public (ticket DITA-037).

**No `OPEN_ISSUES.md` (from v2.0.0).** Open points are tracked as
tickets in the Claude project. An `OPEN_ISSUES.md` from an earlier
version can be deleted.

## Messages

| Severity | Meaning |
|---|---|
| `[ERROR]` | Blocks (exit code 1): DITA-OT messages with severity E/F, convention violations, changed or already overwritten files |
| `[WARNING]` | DITA-OT messages with severity W; do not block |
| `[NOTE]` | Messages of the single-file check that only appear because a file is checked on its own; do not block |

Categories: `DTD/reference` (single-file check), `Transitive` (check of
a main map), `Convention` (DOCTYPE, `xml:lang`), `Source protection`.

Exit codes: 0 no errors, 1 at least one error, 2 usage error (DITA-OT
not found, path, main map or `exclude` folder does not exist).

## Versions

| Version | Change |
|---|---|
| v3.0.0 | Input `root` takes several main maps (separated by spaces), each is checked transitively in its own run, findings name the main map, run time per main map. Input `pfad` renamed to `path` (MAJOR: callers must change). All messages, severities (`[ERROR]`, `[WARNING]`, `[NOTE]`), categories, step names and outputs (`found`) in English. Inputs passed as environment variables. Test fixtures in English. |
| v2.0.0 | DITA-OT calls with `clean-preprocess.use-result-filename=false` (no overwritten sources); checksum comparison before/after the run; own message for already overwritten files; `[DOTJ046E]` (only with `root`) and `[DOTJ036W]` as a note in the single-file check; new input `exclude`; unit tests; no `OPEN_ISSUES.md`. MAJOR, because topics with `conkeyref` that were rejected before are now accepted. |
| v1.0.1 | DITA-OT is provided in `runner.temp` instead of the working folder; the file search skips DITA-OT installations; run time output. No change to the check result for real content. |
| v1.0.0 | First version. Known error: also checked DITA-OT's own files in the working folder - do not use any more. |

## Running the tests locally

From the repository root, no installation needed (DITA-OT must be on
PATH for the check runs):
```
python -m unittest discover -s tests -v                                   (all tests "OK" expected)
python .github\actions\validate\validate_dita.py --input tests\valid      (exit code 0 expected)
python .github\actions\validate\validate_dita.py --input tests\invalid    (exit code 1 expected)
```

The unit tests check the logic without DITA-OT; four integration tests
only run if `dita` is on PATH (otherwise "skipped").

Deliberately a manual step, no automated CI job - avoids two `.yml`
files with an unclear relation (one for the call by A/B, one only for
the self-test). A common self-test before every tag is open in DITA-023.
