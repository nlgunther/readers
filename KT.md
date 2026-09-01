# KT — readers

> Last updated: 2026-07-12T16:30:00Z | Trigger: manual (\ukt) | Staleness: Fresh

---

## 1. Project Overview

`readers` is a shared file-reading primitives package for nlgcode projects — created
2026-06-30 by migrating shared reader code out of `search`'s `docsearch` package (which
now imports it via a `docsearch/readers.py` compatibility shim) so file-reading logic
is DRY across projects instead of duplicated per-package. It provides a single
`read_file(filepath)` entry point that dispatches to a format-specific reader (PDF,
docx, xlsx, odt, plain text/markup/code) via a registry, returning a uniform
`ReadResult` (text, metadata, status, and now structured per-page/paragraph `content`).
Current status: **Stabilizing** — the July 2026 refactor (base-class DRY-up +
structured `content` + segmentation layer) is implemented, tested, and verified; the
package is not yet consumed by its second planned caller (`redline`).

## 2. Goals & Constraints

**Goals:**
- One shared implementation of file-reading logic instead of duplicated per-project
  readers (original motivation for the package's existence).
- Support `search`/`docsearch` (existing consumer) and `redline` (planned consumer,
  for PDF ingestion — see `pdf-ingestion-plan.md`) from the same codebase.
- Keep the reader's job "lossless extraction only" — text + metadata + structure;
  push paragraph/sentence segmentation into a separate, composable layer rather than
  baking it into individual readers.
- Preserve existing public behavior exactly while adding new capability (additive,
  non-breaking refactor).

**Constraints:**
- Must not break `search`'s existing 37-test suite or its two call styles
  (`PDFReader.read(p)` and `PDFReader().read(p)`) — `docsearch/core.py` instantiates
  before calling.
- `to_dict()` output on `ReadResult` must stay unchanged (existing consumers depend
  on its exact shape) even though a new `content` field was added to the dataclass.
- Junior-readable over clever: flat, stateless class-method readers; no deep
  inheritance, no config knobs, no speculative extensibility hooks.
- Python >=3.10, no required runtime dependencies (pdf/docx/excel support is optional
  via extras: `readers[pdf]`, `readers[docx]`, `readers[excel]`, `readers[full]`).

**Non-goals (explicitly out of scope, per `readers-refactor-plan.md` §8):**
- Touching `redline` itself (integration is a separate, not-yet-started task).
- De-duplicating `redline/text.py`'s `split_paragraphs`/`split_sentences` against
  `readers/segment.py` (flagged as a future candidate, needs Ken's go-ahead).
- Fixing the known `search`/`docsearch` TUI bug (`tui.py` passes a `ReadResult` to
  `re.search` instead of `.text`) — informational only, not a `readers` change.
- A layout-aware PDF paragraph recoverer (current `recover_paragraphs` is a text-only
  heuristic; a geometry-aware version may follow later as a purely additive function).

## 3. Prototypes & Examples

Golden-output check (pre-refactor vs. post-refactor `core.py`): one sample per format
(pdf/docx/xlsx/odt/txt) confirmed byte-identical on `.text`, `.status`, `.error`, and
`.metadata.to_dict()` — done before the refactor session's mount issues began, not
re-diffed byte-for-byte after (the readers-side test suite instead pins the documented
contract directly; see §4/§6 of `readers-refactor-plan.md` for the distinction).

`recover_paragraphs` heuristic grounded in real pypdf output from `redline/wip/main-11.pdf`
and `main_14.pdf` (15 and 17 pages) — see `pdf-ingestion-plan.md` §3 for the raw
extraction sample that motivated the heuristic. A manual/skipped eyeball test against
those two files is stubbed in `tests/test_readers.py` but not run in CI (files aren't
in this checkout).

Usage example (from `readers/__init__.py` docstring):
```python
from readers import read_file, recover_paragraphs

result = read_file("report.pdf")
if result.ok:
    print(result.text[:500])
paragraphs = recover_paragraphs(result.content)
```

## 4. Architecture & Key Files

- `readers/__init__.py` — public API surface; exports models, errors, readers,
  registry/dispatch functions, and `recover_paragraphs`.
- `readers/core.py` — `BaseReader` (concrete class-method template owning the
  not-found → optional-dep-check → extract → corrupt/permission/other-error ladder),
  five concrete readers (`PDFReader`, `DocxReader`, `ExcelReader`, `OdtReader`,
  `PlainTextReader`) each reduced to a `_extract()` classmethod + class attributes,
  `READER_REGISTRY` (extension → reader class map, ~40 extensions), and
  `read_file`/`read_file_preview`/`get_reader`/`get_supported_formats`.
- `readers/models.py` — `ReadStatus` (enum), `FileMetadata`, `ReadResult` (now carries
  `content: List[str]`, deliberately excluded from `to_dict()` to keep existing
  consumers' output unchanged).
- `readers/errors.py` — `CorruptFileError`, raised inside `_extract` for
  format-specific corruption (currently only `PDFReader`'s `pypdf.errors.PdfReadError`;
  `OdtReader`/`PlainTextReader` decode/zip failures deliberately raise plain
  `ValueError` instead, to match pre-refactor `READ_ERROR` behavior rather than the
  plan's literal draft — see `REFACTOR_HANDOFF.md` for the reasoning).
- `readers/segment.py` — `recover_paragraphs(pages) -> list[str]`, a heuristic
  text-processing layer kept separate from `core.py` on purpose (extraction is
  lossless; segmentation is a separate, fallible concern). Biased toward
  under-splitting (a false merge is recoverable downstream; a false split isn't).
- `tests/conftest.py` / `tests/test_readers.py` — session-scoped fixtures generating
  one sample file per format (`pytest.importorskip`-guarded so a missing optional lib
  skips rather than fails); format-contract tests, a parametrized error-ladder test
  against `BaseReader`, `content` field tests, `TestCallStyles` (both call styles
  parity), and `recover_paragraphs` unit tests.
- `pyproject.toml` — package metadata; a comment under `[project]` documents that
  `search` (via shim) and `redline` (planned) are consumers.
- `MANIFEST.txt` / `verify_install.py` — file-integrity pair (per `ken-manifest-verify`
  skill), created 2026-07-12 (didn't exist before). Tracks the five `readers/*.py`
  source files plus `tests/conftest.py` and `tests/test_readers.py`.
- `readers-refactor-plan.md` / `pdf-ingestion-plan.md` — the design docs this refactor
  was built against; `REFACTOR_HANDOFF.md` — session-to-session handoff notes (see
  below, has more detail than this KT on the environment issues encountered).

## 5. Recent Decisions & Rationale

- **2026-07-12 — Verification gate closed; MANIFEST created.** Full `readers/` suite
  (21 passed, 5 skipped) and `search/` suite (37/37) both green; call-style parity
  confirmed. `MANIFEST.txt`/`verify_install.py` didn't exist for this package before —
  created both. Why: this was the last blocking item in the refactor's build order.
- **2026-07-12 — Diagnosed a misleading "cross-session" pytest traceback as a stale
  bytecode cache, not a real file leak.** A traceback showed a file path from a
  different Cowork session name. Root cause: undeletable `.pyc` assertion-rewrite
  cache files left in the mounted folder from an earlier session; a compiled code
  object embeds its compile-time source path. Fixed by running pytest with
  `PYTHONDONTWRITEBYTECODE=1 -B -p no:cacheprovider --assert=plain`. Why it matters:
  don't treat a foreign-session path in a traceback as an automatic hard stop —
  retry with those flags first.
- **2026-07-12 — Fixed a real (non-environmental) test bug.**
  `test_txt_text_is_raw_file_content` asserted stripped text, contradicting its own
  name and `PlainTextReader`'s raw-`fh.read()` behavior (which is correct, matches
  pre-refactor). Fixed the assertion, not the reader.
  `OdtReader`/`PlainTextReader` decode/zip failures raise plain `ValueError` (→
  `READ_ERROR`) rather than `CorruptFileError` (→ `CORRUPT_FILE`), even though the
  plan's literal draft implied the latter. Why: traced the *original* pre-refactor
  code and confirmed only `PDFReader` ever produced `CORRUPT_FILE`; using
  `CorruptFileError` elsewhere would have silently broken
  `search/tests/test_docsearch.py::test_invalid_odt_file`, which pins `READ_ERROR`.
- **2026-07-12 — `readers/segment.py` kept separate from `core.py`.** Per
  `readers-refactor-plan.md` §2/§4.4: extraction is lossless, segmentation is a
  fallible text-processing heuristic — different risk profiles, different module.
- **2026-06-30 — Package created**, migrated from `search`, which now imports it via
  `docsearch/readers.py` shim.

## 6. Open Questions & Blockers

1. **`redline` integration** (owner: Ken, not started) — blocked on the packaging
   question of how `redline` depends on an unpublished `readers` (editable install vs.
   vendoring). Tracked in `pdf-ingestion-plan.md`, explicitly out of scope for the
   `readers`-only refactor task.
2. **De-dup `redline/text.py`'s `split_paragraphs`/`split_sentences` against
   `readers/segment.py`** (owner: Ken, needs a decision) — clear repeated-benefit
   candidate, but couples `redline` to importing `readers` for text ops it currently
   owns standalone. Not proposed/implemented; needs Ken's go-ahead per
   `readers-refactor-plan.md` §8.
3. **`search`/`docsearch` TUI bug** (owner: unassigned, informational only) —
   `docsearch/core.py`'s `_worker_process_file` passes a `ReadResult` (not `.text`) to
   `re.search`, reached only from `tui.py`, never the CLI path, so no test catches it.
   Flagged as a `search`-side follow-up, not touched here.
4. **Docs for `readers`** — package has no `docs/` folder (README/CHEATSHEET/API set).
   Flagged in the plan as worthwhile but its own task; only the package docstring's
   quick-start was updated so far.

## 7. Next Steps

1. Propose (separately, needs Ken's go-ahead) the `redline.from_pdf` integration now
   that `recover_paragraphs`/`content` exist — per `pdf-ingestion-plan.md` §4, expected
   to be ~3 lines once the packaging question (§6 item 1) is resolved.
2. Decide on the `split_paragraphs`/`split_sentences` de-dup question (§6 item 2)
   before building anything against it.
3. If a full docs set (README/CHEATSHEET/API.md) for `readers` is wanted, scope it as
   its own task per `code-documentation-writing` skill.
4. Optional: fix the `search` TUI bug as a small standalone `search`-side follow-up
   (one-line fix, `.read(path).text`).

## 8. Last Updated

2026-07-12T16:30:00Z | Trigger: manual (\ukt) | Staleness: Fresh | Initial creation —
no prior KT.md existed for this project. Authored from a full file scan (source,
tests, both plan docs, `REFACTOR_HANDOFF.md`, `pyproject.toml`) plus this session's
verified test/verification-gate results. No git repo present, so no git-log input.
