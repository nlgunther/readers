"""
readers — Shared file-reading primitives for nlgcode projects.

Install
-------
    pip install -e ".[pdf,docx]"    # from the readers/ project root

Quick start
-----------
    from readers import read_file, read_file_preview, ReadResult, ReadStatus

    result = read_file("report.pdf")
    if result.ok:
        print(result.text[:500])

Structured extraction & segmentation
-------------------------------------
Every ``ReadResult`` also carries ``content``: the same text as ``.text``
but not yet joined — one entry per page (PDF), paragraph run (docx/odt), or
sheet-and-row block (xlsx). Pass it to ``recover_paragraphs`` to recover
paragraph boundaries, e.g. from a PDF's per-page line text:

    from readers import read_file, recover_paragraphs

    result = read_file("report.pdf")
    paragraphs = recover_paragraphs(result.content)
"""

from .models import FileMetadata, ReadResult, ReadStatus
from .errors import CorruptFileError
from .segment import (
    recover_paragraphs,
    split_into_sections,
    split_paragraphs,
    split_sentences,
)
from .core import (
    BaseReader,
    DocxReader,
    ExcelReader,
    OdtReader,
    PDFReader,
    PlainTextReader,
    READER_REGISTRY,
    get_reader,
    get_supported_formats,
    read_file,
    read_file_preview,
)

__all__ = [
    # Models
    "ReadStatus",
    "FileMetadata",
    "ReadResult",
    # Errors
    "CorruptFileError",
    # Readers
    "BaseReader",
    "PDFReader",
    "DocxReader",
    "ExcelReader",
    "OdtReader",
    "PlainTextReader",
    # Registry & dispatch
    "READER_REGISTRY",
    "get_reader",
    "read_file",
    "read_file_preview",
    "get_supported_formats",
    # Segmentation
    "recover_paragraphs",
    "split_into_sections",
    "split_paragraphs",
    "split_sentences",
]
