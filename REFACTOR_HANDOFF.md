# Readers Refactor — Session Handoff

Written 2026-07-12 because the working session's shell sandbox developed an
intermittent file-mount staleness/truncation bug (confirmed on both
`pyproject.toml` and `models.py` — content served to the shell/Python differed
from the actual file on disk, non-deterministically). Restarting the Cowork
session to get a clean mount. This note lets a fresh session resume without
re-deriving context.

Executing against: `readers-refactor-plan.md` (see especially §9, the
implementer build order). Read that plan first if picking this back up.

## Done (written to disk via the Read/Edit/Write file tools — reliable,
## host-side; NOT verified by running tests yet, see "Not done" below)

1. **`pyproject.toml`** — added a comment under `[project]` noting `readers`
   is imported by `search` (via `docsearch/readers.py` shim) and `redline`
   (planned). No functional change.

2. **`readers/models.py`** — added `content: List[str] = field(default_factory=list)`
   to `ReadResult`, per plan §4.3. `to_dict()` deliberately NOT changed to
   include it. Added `List` to the typing import.

3. **`readers/errors.py`** (new file) — `CorruptFileError(Exception)`, per
   plan step 1 (chose the separate-module option, per Ken's answer to the
   clarifying question).

4. **`readers/core.py`** — full rewrite per plan §4.1:
   - `BaseReader` is now a concrete classmethod template (`Protocol` →
     class) owning the not-found → optional-dep-check → extract →
     corrupt/permission/other-error ladder.
   - `PDFReader`, `DocxReader`, `ExcelReader`, `OdtReader`, `PlainTextReader`
     each reduced to `_extract()` (+ class attrs); default `_assemble_text`
     is `"\n".join(content)`, reproducing old `.text` output exactly.
   - **Correction made vs. the plan's literal draft:** the plan's `_extract`
     sketch implied `CorruptFileError` for any format-specific parse failure.
     I traced through and confirmed the *original* code only ever returns
     `ReadStatus.CORRUPT_FILE` for `PDFReader`'s `pypdf.errors.PdfReadError`.
     `OdtReader`'s bad-zip/missing-content.xml and `PlainTextReader`'s
     decode-fallback failure both originally return `READ_ERROR`. Confirmed
     against `search/tests/test_docsearch.py::test_invalid_odt_file`, which
     asserts `ReadStatus.READ_ERROR` for a bad-zip `.odt` — using
     `CorruptFileError` there would have silently broken that test. Fixed by
     having those two cases raise a plain `ValueError` with the same message
     text (caught by `BaseReader.read`'s generic `except Exception` →
     `READ_ERROR`, message gets an `"Error reading file: "` prefix that
     wasn't there before — cosmetic only, no test depends on the exact
     string, only substring `'zip'`/`'ZIP'` which still matches).
   - Verified locally (before the mount broke) against a golden-output
     baseline (one sample per format: pdf/docx/xlsx/odt/txt) — `.text`,
     `.status`, `.error`, `.metadata.to_dict()` were all byte-identical to
     the pre-refactor implementation. This passed. Then the mount staleness
     bug surfaced and further verification (search's test suite re-run
     against the new core.py) has NOT been completed — do not assume it's
     green, re-run it.

## Not done yet (per plan §9 build order)

3. **`readers/segment.py`** — `recover_paragraphs(pages: list[str]) -> list[str]`,
   the paragraph-recovery heuristic (§4.4 / §3 of `pdf-ingestion-plan.md`).
   Not started.

4. **`readers/__init__.py`** — export `recover_paragraphs` and
   `CorruptFileError`; keep all existing exports; update module docstring
   quick-start. Not started (current `__init__.py` is still the original).

5. **Readers-side tests** — no `tests/` directory exists in `readers/` yet.
   Need: golden-output test (formalize the manual check above), error-ladder
   test (parametrized once against `BaseReader`), `content` field test
   (`len(content) == page_count`, join equals `.text`), `recover_paragraphs`
   unit tests (single/wrapped/multiple paragraphs, heading-like line,
   page-boundary non-merge). See plan §6/§9 for the exact list.

6. **Verification gate** — once a session has a stable shell:
   - `pip install -e <readers>[full] -e <search>` in a venv
   - Re-run the golden-output diff (samples can be regenerated the same way
     I did: `python-docx`, `openpyxl`, minimal zipfile-based `.odt`, and
     `fpdf2` for a text-bearing PDF — `reportlab` was not available in this
     sandbox, `fpdf2` was).
   - Run `search`'s test suite (`pytest tests/ -q` in `search/`) — was 37/37
     green on the pre-refactor baseline; must stay 37/37 after.
   - Confirm both call styles: `PDFReader.read(p)` and `PDFReader().read(p)`
     give equal results (protects `docsearch/core.py`'s instantiation path).

7. **Docs + MANIFEST** — docstrings for `BaseReader.read`,
   `_extract`/`_assemble_text` hooks, `recover_paragraphs`, the `content`
   field (per `code-documentation-writing` skill: explain *why*, examples
   over prose). Regenerate `MANIFEST.txt` per `ken-manifest-verify` skill
   once files settle.

## Scope reminder

§8 of the plan ("ecosystem candidates" — touching `redline`, de-duping
`split_paragraphs`/`split_sentences`, the `search` TUI bug) is explicitly
**not** part of this task. Don't touch `docsearch`, `redline`, or packaging
beyond what's listed above.

---

## Update — same day, second session (mount bug recurred)

Picked this handoff back up in a fresh Cowork session with `readers` and
`search` both attached. Verified via `bash`/`stat`/`md5sum` against the
Read-tool view that `core.py`, `models.py`, `errors.py`, `__init__.py`
(pre-update), and `pyproject.toml` were **not** stale at the start of this
session — the two views agreed. So build order items 1–2 (per plan §9) are
confirmed solid; no need to redo them.

### Done this session (via Read/Edit/Write — host-side, reliable)

3. **`readers/segment.py`** (new file) — `recover_paragraphs(pages: list[str])
   -> list[str]`, per plan §4.4. Heuristic: merge consecutive lines unless
   (a) the previous line ends in sentence-final punctuation and the next
   line looks like a heading, or (b) the previous accumulated paragraph
   *was itself* a standalone heading (headings are one line; whatever
   follows starts fresh). "Heading-like" = a leading section-number pattern
   (`^\d+(\.\d+)*[.):]?\s`) OR a <=3-word line where every word is
   capitalized and there's no trailing punctuation — deliberately stricter
   than "first word capitalized" so a wrapped sentence opener ("A wrapped
   sentence...") doesn't false-positive as a heading. Verified against the
   plan's own docstring example and several synthetic cases via
   `python3 -c` **before** the mount went stale (see below) — all matched,
   including the page-boundary non-merge case.

4. **`readers/__init__.py`** — exports `recover_paragraphs` and
   `CorruptFileError` now; all prior exports kept. Docstring quick-start
   updated with the `content` + segmentation example (plan §9 item 4).
   Confirmed correct via the Read tool (see mount-bug note below — bash
   disagreed with this one).

5. **Readers-side tests** — new `readers/tests/` directory:
   - `conftest.py`: session-scoped fixtures generating one sample file per
     format (pdf via reportlab, docx via python-docx, xlsx via openpyxl,
     odt via stdlib zipfile, txt plain) using `pytest.importorskip` so a
     missing optional lib skips rather than errors.
   - `test_readers.py`: format-contract tests (pins `.text` output per
     plan §3/§4.1 — **note:** no pre-refactor snapshot was available to
     diff byte-for-byte against in this environment, so these pin the
     documented contract directly rather than a literal diff; flagging so
     it's not mistaken for the stronger byte-diff guarantee described in
     plan §6/§9), error-ladder tests parametrized once against `BaseReader`
     (not-found, missing optional dep, corrupt, permission, generic error,
     empty, plus the odt-bad-zip→READ_ERROR pin from
     `search/tests/test_docsearch.py::test_odt_invalid_file`), `content`
     field tests (page count, join-equals-text, excluded from `to_dict()`),
     a parametrized `Reader.read(p)` vs `Reader().read(p)` parity test
     across all five readers, and `recover_paragraphs` unit tests (single
     paragraph, wrapped multi-line, heading split, page non-merge, empty
     pages skipped). Added a `pytest.mark.skip`'d placeholder for the
     manual `redline/wip/main-11.pdf` / `main_14.pdf` eyeball check from
     plan §9 — those files aren't in this checkout (`redline` isn't a
     mounted folder in this session) so it's documented, not run.
   - **Not yet run to green** — see mount bug below.

### Mount-staleness bug recurred — blocking the verification gate

Right after finishing `__init__.py`, `pytest tests/ -q` failed with
`ImportError: cannot import name 'recover_paragraphs' from 'readers'`.
Checked bash's view directly (`cat -A`, `wc -c`, `stat`): bash was serving a
980-byte, pre-edit copy of `readers/__init__.py` with an mtime of
**2026-06-30** — a stale snapshot from ~12 days earlier, cut off mid-line —
while the Read tool showed the correct, complete, current file. `stat` on
the whole package showed `core.py` and `models.py` also carrying old
(2026-06-30-ish) mtimes in bash, while `errors.py`, `segment.py`, and the
new `tests/*.py` files showed fresh, correct mtimes matching this session.
So it's the same non-deterministic per-file staleness the original handoff
described, just hitting a different subset of files this time (`__init__.py`
specifically, plus apparently `core.py`/`models.py` again).

**Practical consequence:** file edits via Read/Edit/Write are trustworthy;
anything run through `bash`/`python3` in the sandbox (imports, pytest) may
be silently operating on stale content for some files, unpredictably. Don't
trust a bash-side pass or failure without first sanity-checking (e.g.
`wc -c` / `stat` mtime) that the file bash sees matches what was just
written.

**What fixed it last time:** restarting the Cowork session (fresh mount).
Recommending the same here rather than continuing to poke at it.

## Not done yet (unchanged from before, plus one item)

6. **Verification gate** — blocked on the mount bug above. Once a session
   has a stable shell:
   - `pip install -e <readers>[full] -e <search>` in a venv (already done
     once this session for `readers[full]`; redo after restart to be safe).
   - Before trusting any bash-run check, spot-verify via `stat`/`wc -c`
     that `core.py`, `models.py`, `__init__.py`, `segment.py` in bash match
     what Read shows — cheap canary, do this first.
   - Run `pytest tests/ -q` in `readers/` (the new suite above) — should be
     green; if not, that's real signal now that the mount is trustworthy.
   - Run `search`'s test suite (`pytest tests/ -q` in `search/` — note:
     `search/docs/` contains an apparently-stale duplicate `docsearch`
     package + test file with different content; the real one is the
     top-level `search/docsearch/` + `search/tests/test_docsearch.py`,
     confirmed via `pyproject.toml`. Didn't touch `docs/`, out of scope.)
     Must stay 37/37 per the original handoff's baseline.
   - Confirm both call styles agree — now covered by the new parametrized
     test in `test_readers.py::TestCallStyles`, just needs to actually run.

7. **Docs + MANIFEST** — docstrings for `BaseReader.read`,
   `_extract`/`_assemble_text` hooks are already in place in `core.py` from
   the prior session. `recover_paragraphs` has its docstring (heuristic +
   under-split rationale + example) written this session in `segment.py`.
   Still to do: regenerate `MANIFEST.txt` per `ken-manifest-verify` skill —
   deferred until the verification gate is green, since the file set should
   be settled first.

---

## Update — same day, third session (mount bug recurred again, then escalated)

Picked this back up in a fresh Cowork session with `readers` and `search`
attached fresh.

### Canary check (per prior session's own recommendation) — failed again

`stat`/`md5sum` via bash showed `core.py`, `models.py`, `__init__.py` stuck
at stale ~June-30 mtimes / wrong byte counts (`__init__.py` at 980 bytes)
while `segment.py`/`errors.py`/`pyproject.toml` were fresh — same pattern as
both prior sessions, just hitting the same three files again. Confirmed via
`Read` tool that the correct, current content was present host-side; only
bash's view was stale.

**Fix applied (worked this time):** rewrote `core.py`, `models.py`,
`__init__.py` directly via `bash cat > file << 'EOF' ... EOF` using the
content already known-correct from the Read tool, forcing a fresh write on
the bash-visible mount rather than relying on the Read/Edit/Write tool's
write to propagate. Verified after: `wc -c`/`md5sum` in bash now match the
byte counts/content the Read tool shows, fresh mtimes, `python3 -c "import
ast; ast.parse(...)"` syntax-checked clean. **If picking this up fresh:**
the current on-disk `core.py`/`models.py`/`__init__.py` are correct — no
need to redo this rewrite unless a new canary check shows staleness again.

### Verification gate — partial progress, then blocked

- **venv:** `python3 -m venv` inside the mounted `outputs` folder failed —
  files created there could be written but **not deleted/removed**
  (`rm: Operation not permitted` on every file, including a `pip`
  self-upgrade that left a half-broken `pip` binary). This looks like the
  `outputs`/workspace mount enforcing write-once/no-delete semantics, same
  as the documented "workspace folder files can't be deleted or renamed"
  behavior — just also applying to the `outputs` scratch mount, which
  wasn't expected. **Workaround: create the venv outside any mounted
  folder**, e.g. `/sessions/<session>/venvs/rv` (a path not under `mnt/`).
  That worked cleanly: `pip install -e "readers[full]" -e "search"`
  succeeded with exit 0, no errors.
- **`pytest tests/ -q` in `readers/`:** 20 passed, 5 skipped, 1 failed —
  `TestFormatContract::test_txt_text_is_raw_file_content`. Real bug, not a
  mount artifact: the fixture (`conftest.py::sample_txt`) writes
  `"...line two.\n"` (trailing newline), and `PlainTextReader._extract` does
  a raw `fh.read()` (byte-identical to pre-refactor, per the original
  golden-output check) — so `.text` correctly includes the trailing
  newline. The assertion at `test_readers.py:68` stripped it, contradicting
  the test's own name ("raw file content"). **Fixed:** changed the
  assertion to `== "Plain text line one.\nPlain text line two.\n"`. This
  edit is written to disk via the Edit tool (host-side, should be
  reliable) but **has not been confirmed running green** — see below.
- **Re-run to confirm the fix:** the very next `pytest` run's failure
  traceback showed the test file path as
  `/sessions/vibrant-awesome-archimedes/mnt/readers/tests/test_readers.py`
  — a **different session name** than this one (`tender-vigilant-goodall`).
  That's not ordinary staleness, it's pytest resolving to (or reporting
  a path from) an entirely different session's mount. Stopped immediately
  rather than trying to patch around it — this is outside what's safe to
  fix by poking at the shell further. **Do not trust that pytest run's
  pass/fail result either way; the file it says it ran might not be the
  one just edited.**

### Not done / blocked, going into next session

- Confirm `tests/test_readers.py::TestFormatContract::test_txt_text_is_raw_file_content`
  actually passes with the fix above, from a clean shell in a clean session.
  Do the canary check *first* (see below), and if it's clean, also spot
  check that the pytest traceback's reported file path matches this
  session's own mount path before trusting the result.
- `search/tests/` suite — not yet run this session. Must stay 37/37.
- Call-style parity (`PDFReader.read(p)` vs `PDFReader().read(p)`) — covered
  by `test_readers.py::TestCallStyles`, just needs the full suite to
  actually run clean once.
- MANIFEST regen — still blocked on the above being green.

### Practical notes for the next session

- Do the `stat`/`md5sum` canary on `core.py`/`models.py`/`__init__.py` (and
  now also `tests/test_readers.py`, since it was just edited) **before**
  trusting any bash/pytest output. If stale, the direct
  `cat > file << 'EOF'` rewrite (content sourced from the Read tool) is a
  known-working fix — used twice now.
- Build the venv **outside** any mounted folder (e.g.
  `/sessions/<session-name>/venvs/`), not inside `outputs/` — the mounted
  scratch folder appears to disallow deletes, which breaks `pip`'s own
  self-upgrade/reinstall behavior. `pip install -e ...` without first
  upgrading pip worked fine.
- If a pytest (or any tool) traceback shows a file path under a **different
  session name** than the current one, stop and treat it as a hard blocker,
  not a retry-able flake — don't reason from that run's result at all.

---

## Update — fourth session: verification gate closed, blocker above resolved

Canary on `core.py`/`models.py`/`__init__.py`/`test_readers.py` was clean
(fresh mtimes/hashes, matched a repeat check later in the session).

**Root cause of the "different session name in traceback" blocker, found and
fixed:** it was not a cross-session file leak. `readers/tests/__pycache__/`
and `readers/readers/__pycache__/` already contained `.pyc` files (pytest's
assertion-rewrite cache) compiled in an earlier session — the same mounted
folders that disallow deletes (`rm: Operation not permitted` on all of them,
confirmed) also preserve those stale `.pyc`s across session restarts. A
compiled code object embeds the source path from compile time, so pytest's
default failure traceback printed that old, foreign-session path even though
the actual source pytest executed was current. Confirmed by re-running with
`PYTHONDONTWRITEBYTECODE=1 python3 -B -m pytest -p no:cacheprovider
--assert=plain` — bypasses bytecode/assertion caching entirely — and the
suite passed clean with no anomalous path. **If this recurs: don't treat a
foreign-session path in a traceback as an automatic hard stop — first retry
with those three flags/env var before concluding the mount itself is
compromised.**

- `readers/` suite: 21 passed, 5 skipped (clean, includes the
  `test_txt_text_is_raw_file_content` fix from the third session).
- `search/` suite: 37/37 passed — baseline held.
- `TestCallStyles`: 4 passed, 1 skipped (parity confirmed).
- venv built at `/sessions/<session>/venvs/rv` (outside any mount), `pip
  install -e "readers[full]" -e "search"` clean.
- **MANIFEST.txt / verify_install.py did not exist for `readers/` before this
  session** — created both per the `ken-manifest-verify` skill. Tracked:
  `readers/__init__.py`, `readers/core.py`, `readers/models.py`,
  `readers/errors.py`, `readers/segment.py`, `tests/conftest.py`,
  `tests/test_readers.py`. Bundle hash `c28668239912c2bda8d15dbf`.
  `verify_install.py` run from `readers/`: all `OK`, bundle `OK`.

### Not done — out of scope for this task, not forgotten

Per §8 of the plan (explicitly out of scope): `redline` integration,
de-duping `split_paragraphs`/`split_sentences`, the `search` TUI bug. Not
touched.

**This closes the verification gate and delivery checklist from the plan's
build order. The readers refactor work described in this handoff is done.**
