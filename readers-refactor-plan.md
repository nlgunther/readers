# Readers Refactor — Plan

Not yet implemented. This is a **plan-before-code** design for restructuring
the shared `readers` package so it exposes a clean, composition-friendly
extraction API: a base class that extracts *text + metadata*, and a separate
segmentation layer that downstream processors (e.g. `redline`) use to parse
that text into paragraphs and sentences.

**Scope (confirmed with Ken, 2026-07-12): `readers` only.** Changes to
`search`/`docsearch` and `redline` are *not* proposed here. Where an
ecosystem change would yield a clear, repeated benefit it is flagged in §8
as a candidate — to be proposed and approved separately before any code is
written against it.

---

## 1. Problem

Three things are wrong with `readers/core.py` today, measured against the
objective ("a class high enough that only text — plus metadata downstream
processors need — is extracted; subclasses or composition classes parse the
text into sentences and paragraphs").

**1a. The error ladder is duplicated in every reader.** `PDFReader.read`,
`DocxReader.read`, `ExcelReader.read`, `OdtReader.read`, and
`PlainTextReader.read` each re-implement the same sequence: not-found check →
optional-dependency import check → read body → `PermissionError` →
`CorruptFile` → catch-all `Exception`. Five copies that must be kept in sync.
This is the original "DRY the readers" motivation.

**1b. Only flattened text escapes.** `read()` returns a single
`ReadResult.text` string — page texts joined with `"\n"`. The per-page (and,
for other formats, per-block) structure is computed and then immediately
thrown away inside the `"\n".join(...)`. Downstream consumers that need
paragraph boundaries (the `redline` use case) have no structured signal to
work from; the structure existed for one line and was discarded.

**1c. There is no segmentation layer.** Turning extracted text into
paragraphs/sentences is a real, reusable need, but `readers` offers nothing
for it. `redline` has its own `split_paragraphs`/`split_sentences` in
`redline/text.py`; other nlgcode projects reinvent the same thing.

`BaseReader` is currently a `typing.Protocol` (structural type only) — there
is no shared implementation to inherit, which is *why* 1a exists.

## 2. Design principles

- **Additive, not breaking.** Existing public behavior is preserved exactly
  (§3 pins the contract). New capability is added alongside, never by
  changing what current callers already receive.
- **Extraction is lossless; segmentation is separate.** The reader's job ends
  at "text + the richest structure it can produce without loss." Turning that
  into paragraphs is a *text-processing* concern and lives in its own module,
  not inside the format readers. (This resolves the tension between the
  2026-07-12 note "keep paragraph recovery reusable in `readers`" and the
  framing "readers extracts only text+metadata": it stays in `readers`, but
  as a distinct layer rather than conflated into `core.py`.)
- **Minimum code that solves the problem.** No speculative layout engine, no
  config knobs, no extensibility hooks beyond the one seam segmentation
  naturally provides (§4.4).
- **Junior-readable over clever.** Keep the flat, stateless reader style the
  package already uses; do not introduce deep inheritance or instance state
  where a class-method template suffices.

## 3. Compatibility contract (must not break)

Verified against the live `search`/`docsearch` consumers. The refactor must
preserve every item below byte-for-byte:

| Contract | Consumer relies on it via |
|---|---|
| `readers.models` exports `FileMetadata`, `ReadResult`, `ReadStatus`; `ReadResult.ok`, `.text` (str), `.metadata.to_dict()`; `FileMetadata.to_dict()` | `docsearch/models.py`, `batch.py`, `cli.py` |
| `readers.core` names: `BaseReader, PDFReader, DocxReader, ExcelReader, OdtReader, PlainTextReader, READER_REGISTRY, get_reader, get_supported_formats, read_file, read_file_preview` | `docsearch/readers.py` shim re-export |
| `READER_REGISTRY` stays a `dict[str, type]` (extension → reader **class**), each class callable no-arg and exposing `.read(filepath) -> ReadResult` | `docsearch/core.py`: `READER_REGISTRY.get(ext)`, `reader_cls().read(...)`, `set(READER_REGISTRY.keys())` |
| `read_file(path).text` identical output for every existing format — in particular PDF stays `"\n".join(page_texts)` | `docsearch/cli.py:416`, `batch.py:86` |
| `read_file_preview(path, n_tokens)` behavior identical | `docsearch/cli.py`, `batch.py` |

**Success criterion:** `search`'s existing test suite passes unchanged, and
`read_file` output is diff-clean against the current implementation on a
sample of each format. (Ken confirms all `search` tests currently pass; that
suite is the regression gate.)

## 4. Proposed architecture

### 4.1 `BaseReader` becomes a concrete class-method template

Replace the `Protocol` with a concrete base whose `read()` owns the error
ladder once and delegates the two format-specific steps to hooks. Keep
everything as **class methods** so both existing call styles keep working:
`SomeReader.read(path)` (used by `read_file`) *and* `SomeReader().read(path)`
(used by `docsearch/core.py`).

```python
class BaseReader:
    """Base for all readers. Owns the shared error ladder; subclasses
    implement _extract (format-specific) and, rarely, override _assemble_text.
    """
    required_package: ClassVar[str | None] = None   # e.g. "pypdf"
    install_hint:     ClassVar[str | None] = None    # e.g. "pip install 'readers[pdf]'"
    empty_message:    ClassVar[str] = "File is empty"

    @classmethod
    def read(cls, filepath: str) -> ReadResult:
        if not os.path.exists(filepath):
            return ReadResult(filepath, ReadStatus.NOT_FOUND, error="File not found")
        if cls.required_package and not _module_available(cls.required_package):
            return ReadResult(filepath, ReadStatus.UNSUPPORTED_FORMAT,
                              error=cls.install_hint)
        try:
            content, meta = cls._extract(filepath)          # list[str] + FileMetadata
            text = cls._assemble_text(content)
            if not text.strip():
                return ReadResult(filepath, ReadStatus.EMPTY_FILE, error=cls.empty_message)
            return ReadResult(filepath, ReadStatus.SUCCESS,
                              text=text, metadata=meta, content=content)
        except CorruptFileError as exc:
            return ReadResult(filepath, ReadStatus.CORRUPT_FILE, error=str(exc))
        except PermissionError:
            return ReadResult(filepath, ReadStatus.PERMISSION_DENIED, error="Permission denied")
        except Exception as exc:
            return ReadResult(filepath, ReadStatus.READ_ERROR, error=f"Error reading file: {exc}")

    @classmethod
    def _extract(cls, filepath: str) -> tuple[list[str], FileMetadata]:
        """Return (segments, metadata). One segment per page (PDF), per
        paragraph run (docx/odt), per sheet-and-row block (xlsx), or a
        single-element list (plain text). Raises CorruptFileError for
        malformed input; lets PermissionError propagate."""
        raise NotImplementedError

    @classmethod
    def _assemble_text(cls, content: list[str]) -> str:
        return "\n".join(content)   # default reproduces today's output exactly
```

Each concrete reader shrinks to just its `_extract` (and metadata) logic. For
example `PDFReader`:

```python
class PDFReader(BaseReader):
    required_package = "pypdf"
    install_hint     = "pypdf not installed — run: pip install 'readers[pdf]'"
    empty_message    = "PDF contains no extractable text"

    @classmethod
    def can_read(cls, filepath: str) -> bool:
        return filepath.lower().endswith(".pdf")

    @classmethod
    def _extract(cls, filepath: str) -> tuple[list[str], FileMetadata]:
        import pypdf
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                with open(filepath, "rb") as fh:
                    reader = pypdf.PdfReader(fh)
                    pages = [page.extract_text() or "" for page in reader.pages]
                    meta = FileMetadata(page_count=len(reader.pages),
                                        author=reader.metadata.get("/Author"),
                                        title=reader.metadata.get("/Title"),
                                        file_size=os.path.getsize(filepath))
            return pages, meta
        except pypdf.errors.PdfReadError as exc:
            raise CorruptFileError(f"Corrupt PDF: {exc}") from exc
```

Because `_assemble_text` defaults to `"\n".join(content)` and `_extract`
returns the same per-segment list the old code joined, `read().text` is
**identical** to today for every format. The only *new* thing is that the
segment list is now also surfaced on `ReadResult.content` (§4.3).

`can_read` stays per-class (unchanged behavior). `read_file`,
`read_file_preview`, `get_reader`, `get_supported_formats`, and
`READER_REGISTRY` are untouched in shape — `read_file` still does
`get_reader(path).read(path)`, which resolves to the class-method template.

### 4.2 Why class methods, not instances or a Protocol

`docsearch/core.py` calls `reader_cls().read(...)` (instantiates) while
`readers.read_file` calls `Class.read(...)` (no instance). A plain instance
method would break the second; a `@staticmethod` can't dispatch to subclass
hooks. `@classmethod` satisfies both and needs no state — consistent with the
package's existing stateless style and with "simple over clever."

### 4.3 Additive structured output: `ReadResult.content`

Add one optional field; nothing else about `ReadResult` changes.

```python
@dataclass
class ReadResult:
    filepath: str
    status:   ReadStatus
    text:     str = ""
    metadata: FileMetadata = field(default_factory=FileMetadata)
    error:    Optional[str] = None
    content:  list[str] = field(default_factory=list)   # NEW: pre-join segments

    # .ok and .to_dict() unchanged — to_dict deliberately does NOT include
    # `content`, so existing to_dict() consumers see identical output.
```

`content` is the lossless structure downstream code wants:

```python
res = read_file("paper.pdf")
res.text        # "page1\npage2\n..."   (unchanged, what search indexes)
res.content     # ["page1 text", "page2 text", ...]   (new, per-page)
res.metadata.page_count   # 15
```

Keeping page boundaries matters for segmentation: paragraph recovery must not
merge the last line of one page with the first line of the next.

### 4.4 Segmentation layer: `readers/segment.py`

A new module, separate from `core.py`, holding the text-processing logic that
turns extracted text into paragraphs — distinct from format reading.

Scoped to exactly one load-bearing function. `split_paragraphs`/
`split_sentences` are **not** added here: they already exist in
`redline/text.py`, and duplicating them is only justified by the §8
"consolidate text utils" proposal, which is a separate ask. This refactor
adds only what it needs.

```python
# readers/segment.py
def recover_paragraphs(pages: list[str]) -> list[str]:
    """Best-effort paragraph reconstruction from pypdf-style per-page line
    text, which carries a \\n at every visual line break and no blank-line
    paragraph signal.

    Heuristic: within a page, merge consecutive lines into one paragraph
    unless the join looks like a hard break — start a new paragraph when the
    previous line ends in sentence-final punctuation (.!?) AND the next line
    begins a heading-like token (capitalized, a section number ^\\d+(\\.\\d+)*,
    or short relative to its neighbours). Pages are never merged across.

    Biased toward *under*-splitting on purpose: for a diff consumer like
    redline a false split injects spurious insert/delete pairs and can
    misalign the block spine, whereas a false merge is recovered by
    sentence-level alignment inside the paragraph.

    Example:
        recover_paragraphs(["A wrapped\\nsentence. A new one.\\n1 Intro\\nBody."])
        # -> ["A wrapped sentence. A new one.", "1 Intro", "Body."]
    """
```

`recover_paragraphs` takes `list[str]` — exactly `ReadResult.content` — so a
consumer composes the two without the reader knowing anything about
paragraphs:

```python
from readers import read_file
from readers.segment import recover_paragraphs

res = read_file("paper.pdf")
paragraphs = recover_paragraphs(res.content)   # composition, not subclassing
```

**The seam (why layout can come later untouched).** A *seam* is a boundary
where one implementation can be swapped for another without editing the code
on either side. Here that boundary is the function call: consumers depend on
"give me paragraphs from this content," and `recover_paragraphs(content)` is
one implementation behind it. A future layout-aware recoverer — using pypdf's
`visitor_text` y-coordinate gaps for a stronger signal — arrives as a *purely
additive* change: a new function `recover_paragraphs_layout(spans)` plus a new
additive field carrying per-character geometry (`content` stays `list[str]`;
spans ride alongside). Nothing built now is modified or removed. The only
opt-in change is a consumer swapping its single call site — by choice, when it
wants the better result. No speculative layout code is written now; this plan
only guarantees the boundary is drawn so it can be.

## 5. What changes, what stays

**Changes (all internal to `readers`):**

- `readers/core.py`: `BaseReader` Protocol → concrete class-method template;
  each reader loses its copy of the error ladder, keeps only `_extract`
  (+ `can_read`, class attrs). New `CorruptFileError` internal exception and
  `_module_available` helper.
- `readers/models.py`: `ReadResult` gains optional `content: list[str]`.
- `readers/segment.py`: new module holding `recover_paragraphs` only (§4.4).
- `readers/__init__.py`: export `segment` helpers and `CorruptFileError`;
  all existing exports retained.

**Stays identical:** `read_file`, `read_file_preview`, `get_reader`,
`get_supported_formats`, `READER_REGISTRY` shape, and every existing field of
`ReadResult`/`FileMetadata` including both `to_dict()` methods.

## 6. Testing (readers-side only)

- **Regression:** golden-output test asserting `read_file(...).text` is
  unchanged for one sample of each format (pdf, docx, odt, xlsx, txt) — the
  guard that the additive refactor didn't shift existing output.
- **Error ladder:** one test per branch (not-found, missing optional dep,
  corrupt, permission, empty) — now testable once against the base instead of
  five times.
- **`content`:** assert `read_file("multipage.pdf").content` has one entry
  per page and joins back to `.text`.
- **Segmentation:** unit tests for `recover_paragraphs` on synthetic
  `list[str]` inputs (single paragraph, wrapped multi-line, multiple
  paragraphs, heading-like short line, page-boundary non-merge) — the
  heuristic is the risky part and is tested here, in `readers`, independent of
  any consumer. Plus a documented manual run against `redline/wip/main-11.pdf`
  and `main_14.pdf` across *all* pages (not just page 1) to sanity-check.

## 7. Decisions (resolved 2026-07-12)

1. **Segmentation home.** ✅ Separate `readers/segment.py`. Not in `core.py`.
2. **PDF recovery strategy.** ✅ Text heuristic now. A layout-aware recoverer
   may follow later as a purely additive change (new function + additive
   geometry field); nothing built now is modified when it does — see the seam
   discussion in §4.4.
3. **Downstream shape.** ✅ Composition (`recover_paragraphs(res.content)`),
   not reader subclasses. Segmentation depends on the shape of the text, not
   the source format, so it needs nothing private to a reader; subclassing
   would force paragraph concepts onto formats that don't have them (e.g.
   `ExcelReader`).

## 8. Ecosystem candidates — NOT proposed here (need your go-ahead)

Listed only so they aren't lost. Each would be its own plan; none is assumed
by the readers refactor above.

- **`redline.from_pdf`.** Clear repeated benefit: it's the motivating
  consumer. Once §4 lands, `from_pdf` is ~3 lines
  (`recover_paragraphs(read_file(path).content)`), plus `compare_pdf` and CLI
  wiring. Blocked on the packaging question (how `redline` depends on an
  unpublished `readers` — editable install vs. vendoring). *Propose separately?*
- **De-dup `split_paragraphs`/`split_sentences`.** `redline/text.py` and
  `readers/segment.py` would hold near-identical functions. Clear repeated
  benefit (single source of truth), but it makes `redline` import `readers`
  for text ops it currently owns standalone — a coupling decision that's
  yours. *Consolidate, or let them coexist?*
- **`search` TUI defect (out of scope, informational).** `docsearch/core.py`
  `_worker_process_file` calls `re.search(pattern, reader_cls().read(path))`
  without `.text`, so it passes a `ReadResult` to `re.search`. Reached only
  from `tui.py`, never from the CLI `search` command (which correctly uses
  `read_file(path).text`) — which is why your CLI works and all tests pass
  (no test exercises that TUI path). A one-line fix (`.read(path).text`), but
  it's a `search` change, so flagged not done. *Fix as a follow-up?*

---

## 9. Implementer notes (for Sonnet)

§7 is settled, so §1–§6 is buildable as written. §8 items stay out — do not
touch `docsearch`, `redline`, or packaging.

**Pinned decisions:** separate `readers/segment.py`; heuristic recoverer only;
composition, no reader subclasses; `readers` scope only; additive — never
change `ReadResult.text` output.

**Build order (each step compiles and tests green before the next):**

1. `models.py`: add `content: list[str] = field(default_factory=list)` to
   `ReadResult`. Leave `to_dict()` untouched. Add `CorruptFileError`
   (in `core.py` or a small `errors.py`).
2. `core.py`: turn `BaseReader` into the concrete class-method template
   (§4.1); port each reader to `_extract` + class attrs; delete the five
   copies of the error ladder. Default `_assemble_text` = `"\n".join(content)`.
3. `segment.py`: implement `recover_paragraphs` (§4.4), under-split biased.
4. `__init__.py`: export `recover_paragraphs` and `CorruptFileError`; keep all
   existing exports. Update the module docstring's quick-start.

**Verification gate (the guardrail against silent output drift):**

- Golden-output diff: assert `read_file(path).text` is byte-identical to the
  pre-refactor implementation for one file of each format (pdf, docx, odt,
  xlsx, txt). Capture the "before" strings on the current code first.
- Run `search`'s existing suite against the modified `readers` (editable
  install). It must stay green — that's the real cross-package regression
  gate, and Ken confirms it currently passes.
- Confirm both call styles still work: `PDFReader.read(p)` and
  `PDFReader().read(p)` return equal results (protects the `docsearch/core.py`
  instantiation path).

**Test revisions to suggest:**

- *Survey first.* Read the existing `readers` tests before editing; some may
  construct `ReadResult` positionally or assert on per-reader internals that
  the template changes — update those in place, don't rewrite wholesale.
- *Collapse duplication.* The old error-path tests (not-found, missing dep,
  corrupt, permission, empty) were likely repeated per reader. Reparametrize
  them once against `BaseReader` — the DRY win applies to tests too.
- *New: `content`.* One multi-page PDF asserting `len(content) == page_count`
  and `"\n".join(content) == text`.
- *New: `recover_paragraphs`.* Synthetic `list[str]` cases — single paragraph,
  wrapped multi-line, multiple paragraphs, heading-like short line, and a
  two-page input proving pages are never merged across. This is the heuristic
  gate; keep it in `readers`, not a consumer.
- *Manual, marked:* a `@pytest.mark.manual` (or skipped) run over all pages of
  `redline/wip/main-11.pdf` and `main_14.pdf` to eyeball the heuristic; not in
  CI (files are large and will change).

**Documentation revisions to suggest:**

- Docstrings first, per the code-documentation standard: `BaseReader.read`
  (the error ladder it owns), `_extract`/`_assemble_text` hooks (what a
  subclass must return), `recover_paragraphs` (heuristic + the under-split
  rationale + a one-line example), and the new `content` field. Explain *why*
  (e.g. why pages aren't merged), not *what*.
- Update `readers/__init__.py` and `core.py` module docstrings to mention
  `content` and the `segment` module in the quick-start.
- `readers` has no `docs/` folder today. A full README/CHEATSHEET/API set is
  worthwhile but is arguably its own task — flag it, and at minimum add a short
  "Structured extraction & segmentation" example to the package docstring so
  the new capability is discoverable. Don't silently expand scope.
- Regenerate `MANIFEST.txt` per `ken-manifest-verify` once files settle.

§8 items remain separate, ask-first proposals; nothing there is assumed by the
work above.
