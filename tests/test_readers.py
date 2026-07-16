"""
Tests for the readers package (post readers-refactor-plan.md §4).

Sections:
    - Contract: pinned per-format ``.text`` output (readers-refactor-plan.md
      §3/§4.1 — PDF pages joined "\n", docx paragraphs joined "\n", etc).
      There is no pre-refactor snapshot available in this environment to
      diff byte-for-byte against, so these instead pin the documented
      contract directly; if `.text` output ever drifts from this, it's a
      breaking change to the compatibility contract.
    - Error ladder: one test per BaseReader.read() branch, run once against
      the base template instead of once per concrete reader.
    - content: the new lossless per-segment field.
    - Call styles: Reader.read(path) vs Reader().read(path) parity.
    - recover_paragraphs: the segmentation heuristic.
"""

import os

import pytest

from readers import (
    BaseReader,
    DocxReader,
    ExcelReader,
    OdtReader,
    PDFReader,
    PlainTextReader,
    ReadStatus,
    read_file,
    recover_paragraphs,
    split_into_sections,
    split_paragraphs,
    split_sentences,
)
from readers.errors import CorruptFileError
from readers.models import FileMetadata


# ---------------------------------------------------------------------------
# Contract: per-format .text output
# ---------------------------------------------------------------------------

class TestFormatContract:
    def test_pdf_text_is_pages_joined_by_newline(self, sample_pdf):
        result = read_file(sample_pdf)
        assert result.ok, result.error
        assert result.text == "\n".join(result.content)
        assert result.metadata.page_count == 2

    def test_docx_text_is_paragraphs_joined_by_newline(self, sample_docx):
        result = read_file(sample_docx)
        assert result.ok, result.error
        assert result.text == "First paragraph of the docx.\nSecond paragraph here."

    def test_xlsx_text_has_sheet_header_and_tab_joined_rows(self, sample_xlsx):
        result = read_file(sample_xlsx)
        assert result.ok, result.error
        assert "[Sheet: Sheet1]" in result.text
        assert "a\tb\tc" in result.text
        assert "1\t2\t3" in result.text

    def test_odt_text_is_paragraphs_joined_by_newline(self, sample_odt):
        result = read_file(sample_odt)
        assert result.ok, result.error
        assert result.text == "First odt paragraph.\nSecond odt paragraph."

    def test_txt_text_is_raw_file_content(self, sample_txt):
        result = read_file(sample_txt)
        assert result.ok, result.error
        assert result.text == "Plain text line one.\nPlain text line two.\n"


# ---------------------------------------------------------------------------
# Error ladder — tested once against BaseReader, not once per reader
# ---------------------------------------------------------------------------

class _MissingDependency(BaseReader):
    required_package = "definitely_not_a_real_package_xyz"
    install_hint = "pip install fake-package"


class _AlwaysCorrupt(BaseReader):
    @classmethod
    def _extract(cls, filepath):
        raise CorruptFileError("simulated corruption")


class _AlwaysPermissionDenied(BaseReader):
    @classmethod
    def _extract(cls, filepath):
        raise PermissionError()


class _AlwaysGenericError(BaseReader):
    @classmethod
    def _extract(cls, filepath):
        raise ValueError("simulated failure")


class _AlwaysEmpty(BaseReader):
    @classmethod
    def _extract(cls, filepath):
        return [], FileMetadata()


class TestErrorLadder:
    def test_not_found(self):
        result = BaseReader.read("/no/such/file.xyz")
        assert result.status == ReadStatus.NOT_FOUND

    def test_missing_optional_dependency(self, tmp_path):
        f = tmp_path / "x.xyz"
        f.write_text("data")
        result = _MissingDependency.read(str(f))
        assert result.status == ReadStatus.UNSUPPORTED_FORMAT
        assert result.error == "pip install fake-package"

    def test_corrupt_file(self, tmp_path):
        f = tmp_path / "x.xyz"
        f.write_text("data")
        result = _AlwaysCorrupt.read(str(f))
        assert result.status == ReadStatus.CORRUPT_FILE
        assert "simulated corruption" in result.error

    def test_permission_denied(self, tmp_path):
        f = tmp_path / "x.xyz"
        f.write_text("data")
        result = _AlwaysPermissionDenied.read(str(f))
        assert result.status == ReadStatus.PERMISSION_DENIED

    def test_generic_error(self, tmp_path):
        f = tmp_path / "x.xyz"
        f.write_text("data")
        result = _AlwaysGenericError.read(str(f))
        assert result.status == ReadStatus.READ_ERROR
        assert "simulated failure" in result.error

    def test_empty_file(self, tmp_path):
        f = tmp_path / "x.xyz"
        f.write_text("data")
        result = _AlwaysEmpty.read(str(f))
        assert result.status == ReadStatus.EMPTY_FILE

    def test_odt_bad_zip_is_read_error_not_corrupt(self, tmp_path):
        # Pinned per REFACTOR_HANDOFF.md: only PDFReader maps to CORRUPT_FILE;
        # OdtReader's bad-zip case must stay READ_ERROR to match
        # search/tests/test_docsearch.py::test_odt_invalid_file.
        f = tmp_path / "fake.odt"
        f.write_text("not a zip")
        result = OdtReader.read(str(f))
        assert result.status == ReadStatus.READ_ERROR
        assert "zip" in result.error.lower()


# ---------------------------------------------------------------------------
# content field
# ---------------------------------------------------------------------------

class TestContentField:
    def test_content_matches_page_count_and_joins_to_text(self, sample_pdf):
        result = read_file(sample_pdf)
        assert result.ok, result.error
        assert len(result.content) == result.metadata.page_count == 2
        assert "\n".join(result.content) == result.text

    def test_to_dict_excludes_content(self, sample_pdf):
        result = read_file(sample_pdf)
        assert "content" not in result.to_dict()


# ---------------------------------------------------------------------------
# Both call styles must agree (protects docsearch/core.py's instantiation path)
# ---------------------------------------------------------------------------

class TestCallStyles:
    @pytest.mark.parametrize(
        "reader_cls,sample_fixture",
        [
            (PDFReader, "sample_pdf"),
            (DocxReader, "sample_docx"),
            (ExcelReader, "sample_xlsx"),
            (OdtReader, "sample_odt"),
            (PlainTextReader, "sample_txt"),
        ],
    )
    def test_classmethod_and_instance_call_agree(self, reader_cls, sample_fixture, request):
        path = request.getfixturevalue(sample_fixture)
        assert reader_cls.read(path) == reader_cls().read(path)


# ---------------------------------------------------------------------------
# recover_paragraphs
# ---------------------------------------------------------------------------

class TestRecoverParagraphs:
    def test_single_paragraph(self):
        assert recover_paragraphs(["One line paragraph."]) == ["One line paragraph."]

    def test_wrapped_multiline_merges(self):
        pages = ["Line one wraps\nonto line two. Then a full sentence here."]
        assert recover_paragraphs(pages) == [
            "Line one wraps onto line two. Then a full sentence here."
        ]

    def test_multiple_paragraphs_split_on_heading(self):
        pages = ["A wrapped\nsentence. A new one.\n1 Intro\nBody."]
        assert recover_paragraphs(pages) == [
            "A wrapped sentence. A new one.",
            "1 Intro",
            "Body.",
        ]

    def test_heading_like_short_line(self):
        pages = ["This is a paragraph that ends here.\nExecutive Summary\nRevenue grew."]
        assert recover_paragraphs(pages) == [
            "This is a paragraph that ends here.",
            "Executive Summary",
            "Revenue grew.",
        ]

    def test_pages_bridge_a_genuine_mid_sentence_cut(self):
        # Fixed 2026-07-12: no trailing punctuation on page one means the
        # page break landed mid-sentence, so the two pages must merge into
        # one paragraph -- this used to stay split (see
        # JOURNAL_2026-07-12.md), which was the real bug behind a spurious
        # delete+insert in a redline run on main-11.pdf vs main_14.pdf.
        pages = ["End of page one text", "Start of page two text."]
        result = recover_paragraphs(pages)
        assert result == ["End of page one text Start of page two text."]

    def test_pages_still_split_after_a_completed_sentence(self):
        # Page one ends cleanly (trailing period), so the page break still
        # starts a fresh paragraph -- only a genuine mid-sentence cut
        # bridges (see test_pages_bridge_a_genuine_mid_sentence_cut).
        pages = ["End of page one.", "Start of page two."]
        result = recover_paragraphs(pages)
        assert result == ["End of page one.", "Start of page two."]

    def test_pages_still_split_after_a_standalone_heading(self):
        # A one-line heading paragraph on page one still starts fresh on
        # page two, even though it has no trailing sentence punctuation.
        pages = ["1 Intro", "Body text starts here."]
        result = recover_paragraphs(pages)
        assert result == ["1 Intro", "Body text starts here."]

    def test_mid_sentence_page_break_matches_real_pdf_bug(self):
        # Grounded in the actual redline_main-11_vs_main_14.html finding:
        # a citation-expansion-driven page shift cut this exact sentence
        # in half between page N and page N+1 in one PDF revision but not
        # the other.
        pages = [
            "...but the present paper provides a complete",
            "characterization of the resulting estimation error rather "
            "than focusing solely on consistency.",
        ]
        result = recover_paragraphs(pages)
        assert result == [
            "...but the present paper provides a complete characterization "
            "of the resulting estimation error rather than focusing solely "
            "on consistency."
        ]

    def test_page_number_footer_is_ignored_when_bridging(self):
        # Fixed 2026-07-12, second pass: a bare page-number footer line
        # (pypdf includes these as ordinary text) sitting at the very end
        # of a page must not be mistaken for real body content when
        # deciding whether the page ends mid-sentence -- found because the
        # first version of this fix bridged *every* page boundary in a
        # real document (every page ended with a page number, which never
        # ends in ".!?"), merging almost the whole document into one
        # paragraph.
        pages = [
            "...but the present paper provides a complete",
            "7",
            "characterization of the resulting estimation error.",
        ]
        result = recover_paragraphs(pages)
        assert result == [
            "...but the present paper provides a complete characterization "
            "of the resulting estimation error."
        ]

    def test_page_number_footer_does_not_force_a_bridge(self):
        # A page number footer after a *cleanly ended* sentence must not
        # itself be treated as unpunctuated content that forces a bridge.
        pages = ["End of page one.", "8", "Start of page two."]
        result = recover_paragraphs(pages)
        assert result == ["End of page one.", "Start of page two."]

    def test_empty_pages_are_skipped(self):
        assert recover_paragraphs(["", "  \n  ", "Text."]) == ["Text."]

    @pytest.mark.skip(
        reason=(
            "Manual sanity check only (readers-refactor-plan.md §6/§9): eyeball "
            "recover_paragraphs across all pages of redline/wip/main-11.pdf and "
            "main_14.pdf. Not run in CI — those files aren't part of the readers "
            "or search checkouts and weren't available in this session (redline "
            "isn't a mounted folder here)."
        )
    )
    def test_manual_recover_paragraphs_on_redline_samples(self):
        pass


# ---------------------------------------------------------------------------
# split_paragraphs / split_sentences (consolidated from redline/text.py,
# see JOURNAL_2026-07-12.md)
# ---------------------------------------------------------------------------

class TestSplitParagraphsAndSentences:
    def test_split_paragraphs_on_blank_lines(self):
        assert split_paragraphs("First.\n\nSecond.") == ["First.", "Second."]

    def test_split_paragraphs_ignores_extra_blank_lines(self):
        assert split_paragraphs("First.\n\n\n\nSecond.") == ["First.", "Second."]

    def test_split_paragraphs_empty_string(self):
        assert split_paragraphs("") == []

    def test_split_sentences_basic(self):
        assert split_sentences("Pay by May 1. Late fees apply after that.") == [
            "Pay by May 1.",
            "Late fees apply after that.",
        ]

    def test_split_sentences_empty_string(self):
        assert split_sentences("") == []

    def test_split_sentences_single_sentence(self):
        assert split_sentences("Just one sentence.") == ["Just one sentence."]


# ---------------------------------------------------------------------------
# split_into_sections (2026-07-12, see JOURNAL_2026-07-12.md "Option A")
# ---------------------------------------------------------------------------

class TestSplitIntoSections:
    def test_single_heading_and_body(self):
        pages = ["1 Intro\nFirst line.\nSecond line."]
        assert split_into_sections(pages) == [
            ("1 Intro", 1, "First line. Second line.")
        ]

    def test_multiple_sections(self):
        pages = ["1 Intro\nBody one.\n2 Methods\nBody two."]
        assert split_into_sections(pages) == [
            ("1 Intro", 1, "Body one."),
            ("2 Methods", 1, "Body two."),
        ]

    def test_text_before_first_heading_gets_none_heading(self):
        pages = ["Title line.\n1 Intro\nBody."]
        assert split_into_sections(pages) == [
            (None, 1, "Title line."),
            ("1 Intro", 1, "Body."),
        ]

    def test_section_number_gives_nesting_level(self):
        pages = ["2.3 Subsection\nBody text."]
        assert split_into_sections(pages) == [
            ("2.3 Subsection", 2, "Body text.")
        ]

    def test_title_cased_heading_defaults_to_level_one(self):
        pages = ["Some intro.\nExecutive Summary\nSummary body."]
        assert split_into_sections(pages) == [
            (None, 1, "Some intro."),
            ("Executive Summary", 1, "Summary body."),
        ]

    def test_consecutive_headings_produce_empty_body_section(self):
        pages = ["1 Intro\n1.1 Background\nBody."]
        assert split_into_sections(pages) == [
            ("1 Intro", 1, ""),
            ("1.1 Background", 2, "Body."),
        ]

    def test_empty_input(self):
        assert split_into_sections([]) == []
