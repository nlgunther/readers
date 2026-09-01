# PDF Ingestion — Plan

Not yet implemented. This is the design for adding `.pdf` support to
`redline`, written before any code changes so the approach can be reviewed
first (per the project's "plan before code" norm). A separate task will
implement this against `redline` only — it depends on the sibling
`readers` package eventually exposing a composition-friendly extraction
API (see §2), which is out of scope for that task and is being handled
separately by Ken.

---

## 1. Problem

`redline` currently ingests `.txt`, `.docx`, and `.odt` via
`redline/ingest.py`'s `from_text`/`from_docx`/`from_odt`, each producing
`list[Paragraph]` (`text` + `style`) — the unit Phase 0 block-anchoring and
Phase 1 recursive matching both operate on (see `KT.md` §4).

A sibling package, `readers` (`../readers`, shared across other nlgcode
projects), already has a `PDFReader` (pypdf-based). Its `read()` method
returns a single flattened `ReadResult.text` string — page texts joined
with `"\n"`, no paragraph boundaries preserved. That shape doesn't fit
`redline`'s needs directly: `split_paragraphs()` requires blank-line
separation (`\n\s*\n`) to find paragraph breaks, and pypdf's
`extract_text()` doesn't reliably produce blank lines between paragraphs
(see §3 for what it actually produces, checked against the real files in
`wip/`).

## 2. Dependency: readers-side refactor (tracked separately, not this task)

Ken is separately evaluating a split of each `readers` reader class into:

- `extract(filepath) -> (content, FileMetadata)` — format-specific, returns
  raw structured content (for PDF: `list[str]`, one entry per page, prior
  to any joining).
- `assemble_text(content) -> str` — flattens `content` into the single
  string `ReadResult.text` wants.
- `BaseReader.read()` — shared not-found/permission/exception handling,
  calling the two hooks above.

Ken's direction (2026-07-12): the PDF paragraph-recovery heuristic (§3)
should live **in `readers`**, as a reusable utility other nlgcode projects
can also call — not duplicated inside `redline`. Concretely, this plan
assumes `readers` will eventually expose something like:

```python
# readers/core.py (future)
def recover_paragraphs(page_texts: list[str]) -> list[str]:
    """Turn pypdf-style per-page line text into paragraph-level strings."""
```

`redline/ingest.py:from_pdf` (§4) is written against that assumed
signature. If the final shape differs, `from_pdf`'s call site is the only
place that needs to change — the rest of `redline`'s pipeline is agnostic
to how paragraphs were produced.

## 3. Paragraph-recovery heuristic — grounded in real extraction output

Checked directly against both files in `wip/` (`main-11.pdf`, 15 pages;
`main_14.pdf`, 17 pages) using `pypdf.PdfReader(...).pages[i].extract_text()`:

```
'Estimation Error in High-Dimensional Factor Models:\na principal-coordinate analysis\nAbstract\nWe quantify the error in an estimated principal factor direction of a high-dimensional model,\nin the regime where the number of variablespgrows while the number of observationsnis fixed.\n...'
```

Observations:

- Every visual line break becomes a `\n` — including mid-sentence line
  wraps (`"...number of variablespgrows..."` continues on the next line
  of raw text, not a paragraph break).
- There is **no blank-line signal** anywhere in the sample: pypdf does not
  insert `\n\n` between paragraphs the way a plain-text export would.
  `split_paragraphs()`'s existing blank-line splitter would treat an
  entire page as one paragraph if pointed at this text directly.
- Section headers (`"Abstract"`, `"1 Introduction"`) appear as their own
  short line, with no distinguishing marker beyond length and the absence
  of trailing punctuation.
- pypdf also drops most inter-word spacing around inline math/subscripts
  (`"variablespgrows"`, `"eigenvectorh_j"`) — a known pypdf limitation with
  this PDF's font encoding, not something a paragraph-boundary heuristic
  can fix. Worth flagging as a known limitation regardless of heuristic
  choice (see §6).

Proposed heuristic (to live in `readers.core.recover_paragraphs`, per §2):
merge consecutive lines within a page into one paragraph *unless* the
line looks like a hard break — i.e., start a new paragraph when the
previous line ends in sentence-final punctuation (`.!?`) **and** the next
line starts with a capital letter, a section-number pattern (`^\d+(\.\d+)*\s`),
or is short enough relative to surrounding lines to read as a heading.
This is a best-effort heuristic, not a guarantee — flagged explicitly in
§6 rather than presented as exact, consistent with how `redline` already
documents table-skipping and heading-non-rendering as deliberate v1 scope
cuts rather than silent gaps.

## 4. `redline`-side changes

**`redline/ingest.py`** — add:

```python
def from_pdf(path) -> list[Paragraph]:
    """Extract paragraphs from a PDF, using readers.core for extraction
    and paragraph recovery (pypdf gives no per-paragraph style info, so
    every Paragraph here is style="Normal").

    Raises:
        ImportError: if the readers package (or its pdf extra) isn't installed.
    """
    try:
        from readers.core import PDFReader
    except ImportError as exc:
        raise ImportError(
            "Reading .pdf files requires the 'readers' package with its "
            "pdf extra: pip install 'readers[pdf]'"
        ) from exc

    page_texts, _meta = PDFReader.extract(str(path))     # see §2
    return [Paragraph(p) for p in PDFReader.recover_paragraphs(page_texts)]
```

**`redline/pipeline.py`** — add `compare_pdf(old_path, new_path)` mirroring
`compare_docx`/`compare_odt` exactly (both are 6-line wrappers around
`_compare_paragraphs`).

**`redline/cli.py`** — add `".pdf": "pdf"` to the extension map, and
`"pdf"` to the `--format` choices; route to `compare_pdf` alongside the
existing `docx`/`odt` branches.

**`pyproject.toml`** — add a `pdf` optional-dependency group. Open
question: `readers` isn't published to PyPI, so this needs either a path/
editable dependency (`readers @ file://../readers`) or vendoring the one
function `redline` needs. Not resolved in this plan — needs Ken's call
before `pyproject.toml` is touched, since it affects how the project is
installed elsewhere.

## 5. Testing

`tests/test_ingest_pdf.py`, mirroring `test_ingest_odt.py`'s
`pytest.importorskip("readers")` pattern (parallel to the existing
`pytest.importorskip("odf")`):

- Small synthetic PDFs generated in the test itself (not the large `wip/`
  files — keep the suite fast), covering: single paragraph, multi-line
  wrapped paragraph, multiple paragraphs, a heading-like short line.
- One test asserting `from_pdf` raises `ImportError` with the expected
  message when `readers` isn't installed (matches `from_docx`/`from_odt`'s
  existing pattern).
- Separately, a manual/documented run against the real `wip/main-11.pdf`
  vs `wip/main_14.pdf` (not part of the automated suite — too large, and
  their content will change) to sanity-check the heuristic on real text
  before calling this feature done.

## 6. Docs to update once implemented

- `docs/API.md` "Known limitations": add PDF paragraph-boundary recovery
  as best-effort (not exact, per §3), and note pypdf's inter-word-spacing
  loss around inline math is a pass-through limitation, not something
  `redline` can correct.
- `docs/workflows.md`: new worked PDF example alongside the existing
  plain-text/docx/odt/CLI ones.
- `KT.md`: architecture section gains `from_pdf`/`compare_pdf`; Recent
  Decisions gets an entry for the `readers` dependency and why (avoids
  reimplementing PDF extraction, keeps `redline` focused on the diff
  algorithm rather than format parsing).
- `MANIFEST.txt` regenerated once files change, per `ken-manifest-verify`.

## 7. Open questions (need Ken's input before implementation starts)

1. Packaging: how does `redline` depend on `readers` given it isn't on
   PyPI (§4)?
2. Exact final shape of `readers.core.PDFReader.extract()` /
   `recover_paragraphs()` — this plan is written against the assumed
   signature in §2; confirm once the `readers`-side task lands.
3. Whether the heuristic in §3 needs tuning beyond what's checked here —
   only page 1 of each `wip/` file was inspected for this plan; worth a
   fuller pass across all pages (15 + 17) once the heuristic is coded,
   particularly around any multi-column layout or footnotes later pages
   might have that page 1 didn't show.
