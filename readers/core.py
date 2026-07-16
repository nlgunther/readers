"""
core.py — File readers for multiple document formats.

Provides a registry-based dispatch system: call ``read_file(filepath)`` and
the correct reader is selected automatically from ``READER_REGISTRY``.

Supported formats
-----------------
- PDF       (.pdf)        — requires ``pypdf`` (install readers[pdf])
- Word      (.docx)       — requires ``python-docx`` (install readers[docx])
- ODF text  (.odt)        — stdlib only (zipfile + xml)
- Plain text / markup     — any of: .txt .md .rst .csv .json .xml .html .htm
                            .log .yml .yaml and common code extensions

Usage
-----
    from readers.core import read_file, read_file_preview

    result = read_file("report.pdf")
    if result.ok:
        print(result.text[:200])

    preview = read_file_preview("large.pdf", n_tokens=250)

Structured extraction & segmentation
-------------------------------------
Every ``ReadResult`` also carries ``content``: the same text as ``.text``
but *not yet joined* — one entry per page (PDF), paragraph run (docx/odt),
or sheet-and-row block (xlsx). Pass it to ``readers.segment.recover_paragraphs``
to recover paragraph boundaries, e.g. from a PDF's per-page line text:

    from readers import read_file, recover_paragraphs

    result = read_file("report.pdf")
    paragraphs = recover_paragraphs(result.content)
"""

from __future__ import annotations

import importlib.util
import os
import warnings
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import ClassVar, Dict, List, Optional, Tuple, Type

from .errors import CorruptFileError
from .models import FileMetadata, ReadResult, ReadStatus


def _module_available(name: str) -> bool:
    """True if *name* can be imported without actually importing it."""
    return importlib.util.find_spec(name) is not None


# ---------------------------------------------------------------------------
# Base reader template
# ---------------------------------------------------------------------------

class BaseReader:
    """Base for all readers. Owns the shared error ladder (not-found →
    optional-dependency check → extract → corrupt/permission/other-error);
    subclasses implement ``_extract`` (format-specific) and, rarely, override
    ``_assemble_text``.

    Kept as classmethods so both existing call styles work: ``Reader.read(path)``
    (used by ``read_file``) and ``Reader().read(path)`` (used by callers that
    instantiate first).
    """

    required_package: ClassVar[Optional[str]] = None   # e.g. "pypdf"
    install_hint:     ClassVar[Optional[str]] = None    # e.g. "pip install 'readers[pdf]'"
    empty_message:    ClassVar[str] = "File is empty"

    @classmethod
    def read(cls, filepath: str) -> ReadResult:
        if not os.path.exists(filepath):
            return ReadResult(filepath=filepath, status=ReadStatus.NOT_FOUND,
                              error="File not found")
        if cls.required_package and not _module_available(cls.required_package):
            return ReadResult(filepath=filepath, status=ReadStatus.UNSUPPORTED_FORMAT,
                              error=cls.install_hint)
        try:
            content, meta = cls._extract(filepath)
            text = cls._assemble_text(content)
            if not text.strip():
                return ReadResult(filepath=filepath, status=ReadStatus.EMPTY_FILE,
                                  error=cls.empty_message)
            return ReadResult(filepath=filepath, status=ReadStatus.SUCCESS,
                              text=text, metadata=meta, content=content)
        except CorruptFileError as exc:
            return ReadResult(filepath=filepath, status=ReadStatus.CORRUPT_FILE,
                              error=str(exc))
        except PermissionError:
            return ReadResult(filepath=filepath, status=ReadStatus.PERMISSION_DENIED,
                              error="Permission denied")
        except Exception as exc:
            return ReadResult(filepath=filepath, status=ReadStatus.READ_ERROR,
                              error=f"Error reading file: {exc}")

    @classmethod
    def _extract(cls, filepath: str) -> Tuple[List[str], FileMetadata]:
        """Return (segments, metadata). One segment per page (PDF), per
        paragraph run (docx/odt), or per sheet-and-row block (xlsx); a
        single-element list for plain text. Raise ``CorruptFileError`` for
        malformed input; let ``PermissionError`` propagate.
        """
        raise NotImplementedError

    @classmethod
    def _assemble_text(cls, content: List[str]) -> str:
        return "\n".join(content)


# ---------------------------------------------------------------------------
# Concrete readers
# ---------------------------------------------------------------------------

class PDFReader(BaseReader):
    """Reader for PDF files (requires pypdf)."""

    required_package = "pypdf"
    install_hint      = "pypdf not installed — run: pip install 'readers[pdf]'"
    empty_message     = "PDF contains no extractable text"

    @staticmethod
    def can_read(filepath: str) -> bool:
        return filepath.lower().endswith(".pdf")

    @classmethod
    def _extract(cls, filepath: str) -> Tuple[List[str], FileMetadata]:
        import pypdf
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                with open(filepath, "rb") as fh:
                    reader = pypdf.PdfReader(fh)
                    pages = [page.extract_text() or "" for page in reader.pages]
                    meta = FileMetadata(
                        page_count=len(reader.pages),
                        author=reader.metadata.get("/Author"),
                        title=reader.metadata.get("/Title"),
                        file_size=os.path.getsize(filepath),
                    )
            return pages, meta
        except pypdf.errors.PdfReadError as exc:
            raise CorruptFileError(f"Corrupt PDF: {exc}") from exc


class DocxReader(BaseReader):
    """Reader for Word documents (requires python-docx)."""

    required_package = "docx"
    install_hint      = "python-docx not installed — run: pip install 'readers[docx]'"
    empty_message     = "Document contains no text"

    @staticmethod
    def can_read(filepath: str) -> bool:
        return filepath.lower().endswith(".docx")

    @classmethod
    def _extract(cls, filepath: str) -> Tuple[List[str], FileMetadata]:
        import docx
        doc = docx.Document(filepath)
        paragraphs = [p.text for p in doc.paragraphs]
        props = doc.core_properties
        text = "\n".join(paragraphs)
        meta = FileMetadata(
            author=props.author,
            title=props.title,
            created_date=str(props.created) if props.created else None,
            modified_date=str(props.modified) if props.modified else None,
            file_size=os.path.getsize(filepath),
            word_count=len(text.split()),
        )
        return paragraphs, meta


class ExcelReader(BaseReader):
    """Reader for Excel workbooks (.xlsx, .xlsm) — requires openpyxl."""

    required_package = "openpyxl"
    install_hint      = "openpyxl not installed — run: pip install 'readers[excel]'"
    empty_message     = "Workbook contains no cell data"

    @staticmethod
    def can_read(filepath: str) -> bool:
        return Path(filepath).suffix.lower() in {".xlsx", ".xlsm"}

    @classmethod
    def _extract(cls, filepath: str) -> Tuple[List[str], FileMetadata]:
        import openpyxl
        wb = openpyxl.load_workbook(filepath, read_only=True, data_only=True)
        parts: List[str] = []
        for sheet in wb.worksheets:
            parts.append(f"[Sheet: {sheet.title}]")
            for row in sheet.iter_rows(values_only=True):
                cells = [str(c) for c in row if c is not None]
                if cells:
                    parts.append("\t".join(cells))
        wb.close()
        text = "\n".join(parts)
        meta = FileMetadata(file_size=os.path.getsize(filepath),
                            word_count=len(text.split()))
        return parts, meta


class OdtReader(BaseReader):
    """Reader for OpenDocument Text (.odt) — stdlib only."""

    empty_message = "File is empty"

    @staticmethod
    def can_read(filepath: str) -> bool:
        return filepath.lower().endswith(".odt")

    @classmethod
    def _extract(cls, filepath: str) -> Tuple[List[str], FileMetadata]:
        # BadZipFile/KeyError are reported as READ_ERROR (not CORRUPT_FILE),
        # matching pre-refactor behavior — only PDFReader's PdfReadError maps
        # to CORRUPT_FILE. Re-raised as a plain exception so BaseReader.read's
        # catch-all produces READ_ERROR with this message.
        try:
            with zipfile.ZipFile(filepath, "r") as zf:
                content_xml = zf.read("content.xml")
        except zipfile.BadZipFile as exc:
            raise ValueError("Invalid ODT file (not a valid ZIP archive)") from exc
        except KeyError as exc:
            raise ValueError("Invalid ODT file (missing content.xml)") from exc

        root = ET.fromstring(content_xml)
        parts: List[str] = []
        for elem in root.iter():
            if elem.tag.endswith("}p") or elem.tag.endswith("}h"):
                if elem.text:
                    parts.append(elem.text)
                for child in elem.iter():
                    if child is elem:
                        continue
                    if child.text:
                        parts.append(child.text)
                    if child.tail:
                        parts.append(child.tail)
        text = "\n".join(parts)
        meta = FileMetadata(file_size=os.path.getsize(filepath),
                            word_count=len(text.split()))
        return parts, meta


class PlainTextReader(BaseReader):
    """Reader for plain-text and markup files (UTF-8, with latin-1 fallback)."""

    empty_message = "File is empty"

    @staticmethod
    def can_read(filepath: str) -> bool:
        return Path(filepath).suffix.lower() in READER_REGISTRY

    @classmethod
    def _extract(cls, filepath: str) -> Tuple[List[str], FileMetadata]:
        for enc in ("utf-8", "latin-1"):
            try:
                with open(filepath, "r", encoding=enc) as fh:
                    text = fh.read()
            except UnicodeDecodeError:
                continue
            meta = FileMetadata(file_size=os.path.getsize(filepath),
                                word_count=len(text.split()))
            return [text], meta
        # Reported as READ_ERROR (not CORRUPT_FILE), matching pre-refactor
        # behavior — see OdtReader._extract for the same convention.
        raise ValueError("Could not decode file as UTF-8 or latin-1")


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

#: Maps lower-cased extension → reader class.  Add new formats here.
READER_REGISTRY: Dict[str, Type] = {
    # Documents
    ".pdf":  PDFReader,
    ".docx": DocxReader,
    ".odt":  OdtReader,
    ".xlsx": ExcelReader,
    ".xlsm": ExcelReader,
    # Plain text & markup
    ".txt":  PlainTextReader,
    ".md":   PlainTextReader,
    ".rst":  PlainTextReader,
    ".csv":  PlainTextReader,
    ".json": PlainTextReader,
    ".xml":  PlainTextReader,
    ".html": PlainTextReader,
    ".htm":  PlainTextReader,
    ".log":  PlainTextReader,
    ".yml":  PlainTextReader,
    ".yaml": PlainTextReader,
    ".tex":  PlainTextReader,
    # Code
    ".py":   PlainTextReader,
    ".js":   PlainTextReader,
    ".ts":   PlainTextReader,
    ".java": PlainTextReader,
    ".c":    PlainTextReader,
    ".cpp":  PlainTextReader,
    ".h":    PlainTextReader,
    ".cs":   PlainTextReader,
    ".go":   PlainTextReader,
    ".rs":   PlainTextReader,
    ".rb":   PlainTextReader,
    ".php":  PlainTextReader,
    ".swift":PlainTextReader,
    ".kt":   PlainTextReader,
    ".r":    PlainTextReader,
    ".sql":  PlainTextReader,
    ".sh":   PlainTextReader,
    ".bash": PlainTextReader,
    ".ps1":  PlainTextReader,
    ".bat":  PlainTextReader,
    # Styling / config
    ".css":  PlainTextReader,
    ".scss": PlainTextReader,
    ".sass": PlainTextReader,
    ".less": PlainTextReader,
    ".ini":  PlainTextReader,
    ".conf": PlainTextReader,
    ".cfg":  PlainTextReader,
    ".toml": PlainTextReader,
    ".env":  PlainTextReader,
    ".xsl":  PlainTextReader,
    ".xslt": PlainTextReader,
}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def get_reader(filepath: str) -> Optional[Type]:
    """Return the reader class for *filepath*, or None if unsupported."""
    return READER_REGISTRY.get(Path(filepath).suffix.lower())


def read_file(filepath: str) -> ReadResult:
    """Read *filepath* and return a :class:`ReadResult`.

    Example:
        result = read_file("report.pdf")
        if result.ok:
            print(result.text[:500])
    """
    reader = get_reader(filepath)
    if reader is None:
        ext = Path(filepath).suffix
        return ReadResult(filepath=filepath, status=ReadStatus.UNSUPPORTED_FORMAT,
                          error=f"Unsupported format: {ext}")
    return reader.read(filepath)


def read_file_preview(filepath: str, n_tokens: int = 250) -> ReadResult:
    """Read the first *n_tokens* whitespace-separated tokens from *filepath*.

    Example:
        preview = read_file_preview("large_doc.pdf", n_tokens=500)
        print(preview.text)
    """
    result = read_file(filepath)
    if result.ok and n_tokens > 0:
        result.text = " ".join(result.text.split()[:n_tokens])
    return result


def get_supported_formats() -> Dict[str, str]:
    """Return a mapping of extension → reader class name."""
    return {ext: cls.__name__ for ext, cls in READER_REGISTRY.items()}
