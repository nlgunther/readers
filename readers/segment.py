"""
segment.py — Text-processing layer: turn extracted text into paragraphs.

Separate from ``core.py`` on purpose (see readers-refactor-plan.md §4.4):
reading a file is a lossless extraction concern, recovering paragraph
boundaries is a text-processing concern with its own risk profile (a
heuristic that can be wrong), and downstream code composes the two rather
than a reader knowing anything about paragraphs.

    from readers import read_file, recover_paragraphs

    result = read_file("report.pdf")
    paragraphs = recover_paragraphs(result.content)

``split_paragraphs``/``split_sentences`` moved here 2026-07-12 from
``redline/text.py`` — consolidated so both projects share one
implementation instead of maintaining duplicate copies (see
``readers/JOURNAL_2026-07-12.md``). Both are format-agnostic splitters on
already-extracted plain text, unrelated to the PDF-specific
``recover_paragraphs`` heuristic below, but grouped here since this module
is now "text segmentation" broadly, not just PDF paragraph recovery.
"""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

# A line opening with a section number: "1 Intro", "2.3 Foo", "1. Foo", "1) Foo".
_SECTION_NUMBER_RE = re.compile(r"^\d+(\.\d+)*[.):]?\s+\S")

# Split after sentence-ending punctuation followed by whitespace and a
# capital letter, digit, quote, or opening paren. Doesn't special-case
# abbreviations (Mr., etc.) -- acceptable for v1 (carried over from redline).
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\"'])")


def split_paragraphs(text: str) -> List[str]:
    """Split plain text into paragraphs on blank lines.

    Example:
        split_paragraphs("First.\\n\\nSecond.")
        # -> ["First.", "Second."]
    """
    paras = re.split(r"\n\s*\n", text.strip())
    return [p.strip() for p in paras if p.strip()]


def split_sentences(text: str) -> List[str]:
    """Split a paragraph into sentences with a lightweight regex splitter.

    Example:
        split_sentences("Pay by May 1. Late fees apply after that.")
        # -> ["Pay by May 1.", "Late fees apply after that."]
    """
    text = text.strip()
    if not text:
        return []
    return [s.strip() for s in _SENTENCE_RE.split(text) if s.strip()]

_SENTENCE_END = (".", "!", "?")
_PARAGRAPH_END = (".", ",", ";", ":", "!", "?")


def _ends_sentence(line: str) -> bool:
    return line.rstrip().endswith(_SENTENCE_END)


def _looks_like_heading(line: str) -> bool:
    """A line that reads like a title rather than sentence prose.

    Two independent signals, either is sufficient: a leading section number,
    or a short (<=3 word) title-cased line with no trailing punctuation.
    A single capitalized *first* word (e.g. the start of a wrapped sentence,
    "A wrapped sentence...") does not count — every word must be
    capitalized, which is what separates "1 Intro" / "Executive Summary"
    from an ordinary sentence opener.
    """
    if _SECTION_NUMBER_RE.match(line):
        return True
    words = line.split()
    if not words or len(words) > 3:
        return False
    if line.rstrip().endswith(_PARAGRAPH_END):
        return False
    return all(w[0].isupper() for w in words if w[0].isalpha())


def _bridges_page_break(current: List[str]) -> bool:
    """True if the paragraph accumulated so far ends mid-sentence and
    should bridge into the next page's text, rather than the page break
    starting a fresh paragraph the way it normally would.

    Fixed 2026-07-12 (see readers/JOURNAL_2026-07-12.md and
    redline_main-11_vs_main_14.html): pypdf pagination shifts between PDF
    revisions of the same document (e.g. citations expanded from "?"
    placeholders to full references push later pages' content down a
    page), which can land a page break in the *middle of a sentence* that
    was a single, unbroken paragraph in the other revision. Blindly never
    merging across pages turned that shift into a spurious paragraph
    split, which then made redline's diff render an otherwise-near-
    identical paragraph as a full delete+insert instead of a word-level
    edit -- not a bug in the diff engine, a garbage-in-garbage-out
    mismatch caused by this heuristic disagreeing with itself across the
    two files. A page ending without sentence-final punctuation, and not
    itself a standalone heading, is a strong signal of a genuine
    mid-sentence cut worth bridging; a page ending on a completed sentence
    or a heading still starts fresh, since a page boundary is otherwise
    the only general-purpose paragraph signal this heuristic has for
    ordinary body text (see recover_paragraphs' docstring).
    """
    prev = current[-1]
    if len(current) == 1 and _looks_like_heading(prev):
        return False
    return not _ends_sentence(prev)


def recover_paragraphs(pages: List[str]) -> List[str]:
    """Best-effort paragraph reconstruction from pypdf-style per-page line
    text, which carries a newline at every visual line break and no
    blank-line paragraph signal.

    Heuristic: merge consecutive lines into one paragraph unless the join
    looks like a hard break — start a new paragraph when the previous line
    ends in sentence-final punctuation (.!?) and the next line looks like
    a heading, or when the previous line *was itself* a standalone heading
    (headings are one line; whatever follows starts fresh regardless of
    how the heading line ends). Page boundaries are treated the same way,
    with one addition: a page that ends *mid-sentence* (no trailing .!?,
    and not itself a heading) bridges into the next page rather than
    forcing a break — see ``_bridges_page_break`` for why. A page that
    ends cleanly, or on a heading, still starts a fresh paragraph on the
    next page, same as before.

    Biased toward *under*-splitting on purpose: for a diff consumer like
    redline a false split injects spurious insert/delete pairs and can
    misalign the block spine, whereas a false merge is recovered by
    sentence-level alignment inside the paragraph.

    Trailing bare page-number lines (pypdf includes printed page-number
    footers as ordinary text) are stripped before the mid-sentence check
    runs. Found by testing against a real document (main-11.pdf/
    main_14.pdf, see JOURNAL_2026-07-12.md): every page in both files ends
    with a lone digit footer, which never ends in ".!?" -- without this
    strip, the mid-sentence bridge above (mis)fired on *every* page
    boundary and merged almost the entire document into one paragraph.

    Example:
        recover_paragraphs(["A wrapped\\nsentence. A new one.\\n1 Intro\\nBody."])
        # -> ["A wrapped sentence. A new one.", "1 Intro", "Body."]
    """
    result: List[str] = []
    current: List[str] = []
    for page in pages:
        lines = [line.strip() for line in page.split("\n") if line.strip()]
        while lines and lines[-1].isdigit():
            lines.pop()
        if not lines:
            continue
        if current and not _bridges_page_break(current):
            result.append(" ".join(current))
            current = []
        for line in lines:
            if not current:
                current = [line]
                continue
            prev = current[-1]
            heading_exit = len(current) == 1 and _looks_like_heading(prev)
            heading_entry = _ends_sentence(prev) and _looks_like_heading(line)
            if heading_exit or heading_entry:
                result.append(" ".join(current))
                current = [line]
            else:
                current.append(line)
    if current:
        result.append(" ".join(current))
    return result


def _heading_level(line: str) -> int:
    """Best-effort heading depth, text-only (no font-size signal is
    available without a PDF library upgrade -- see JOURNAL_2026-07-12.md
    "Option B"). A section-number prefix gives real depth: "2.3 Foo" -> 2,
    "1 Intro" -> 1. A short title-cased heading with no number (e.g.
    "Abstract") has no depth signal at all, so it defaults to 1 -- top-
    level sections in an academic paper are usually exactly this shape.
    """
    match = _SECTION_NUMBER_RE.match(line)
    if not match:
        return 1
    number = line.split(None, 1)[0].rstrip(".):")
    return number.count(".") + 1


def split_into_sections(pages: List[str]) -> List[Tuple[Optional[str], int, str]]:
    """Group ``recover_paragraphs``' output into ``(heading, level, body)``
    sections: each detected heading starts a new section; every following
    non-heading paragraph is appended to that section's body (joined with
    spaces) until the next heading. ``heading`` is ``None`` for any text
    appearing before the first heading (e.g. a title/abstract block).

    Exists alongside ``recover_paragraphs`` rather than replacing it
    (2026-07-12, see JOURNAL_2026-07-12.md): ordinary paragraph-to-
    paragraph boundaries have no reliable signal in flat PDF text, and
    trying to preserve them caused the exact bug this session diagnosed --
    two revisions of the same document merge differently, so the diff
    engine compares mismatched blobs and renders a near-identical
    paragraph as a full delete+insert. Collapsing everything *between*
    headings into one section sidesteps that: headings are a comparatively
    stable, page-position-independent anchor, and redline's own sentence-
    level recursive alignment (see redline/align.py) finds the real,
    granular differences inside each section's body without needing
    paragraph-level structure at all.

    Example:
        split_into_sections(["1 Intro\\nFirst line.\\nSecond line."])
        # -> [("1 Intro", 1, "First line. Second line.")]
    """
    paragraphs = recover_paragraphs(pages)
    sections: List[Tuple[Optional[str], int, str]] = []
    heading: Optional[str] = None
    level = 1
    body_parts: List[str] = []
    for p in paragraphs:
        if _looks_like_heading(p):
            if heading is not None or body_parts:
                sections.append((heading, level, " ".join(body_parts)))
            heading, level, body_parts = p, _heading_level(p), []
        else:
            body_parts.append(p)
    if heading is not None or body_parts:
        sections.append((heading, level, " ".join(body_parts)))
    return sections
