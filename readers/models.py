"""
models.py — Data primitives shared across file-reading code.

Exports
-------
ReadStatus  : Enum of possible read outcomes.
FileMetadata: Structured metadata extracted from a document.
ReadResult  : Return type for all reader operations.
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class ReadStatus(Enum):
    """Status of a file-reading operation."""

    SUCCESS          = "success"
    NOT_FOUND        = "not_found"
    PERMISSION_DENIED = "permission_denied"
    UNSUPPORTED_FORMAT = "unsupported_format"
    CORRUPT_FILE     = "corrupt_file"
    EMPTY_FILE       = "empty_file"
    READ_ERROR       = "read_error"


@dataclass
class FileMetadata:
    """Metadata extracted from a document."""

    page_count:    Optional[int] = None
    word_count:    Optional[int] = None
    author:        Optional[str] = None
    title:         Optional[str] = None
    created_date:  Optional[str] = None
    modified_date: Optional[str] = None
    file_size:     Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        """Return non-None fields as a plain dict."""
        return {k: v for k, v in self.__dict__.items() if v is not None}


@dataclass
class ReadResult:
    """Return value from a reader operation."""

    filepath: str
    status:   ReadStatus
    text:     str                        = ""
    metadata: FileMetadata               = field(default_factory=FileMetadata)
    error:    Optional[str]              = None
    # Lossless pre-join segments: one entry per page (PDF), paragraph run
    # (docx/odt), or sheet-and-row block (xlsx). Empty when a reader hasn't
    # been updated to populate it. Excluded from to_dict() on purpose so
    # existing to_dict() consumers see unchanged output.
    content:  List[str]                  = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True when the read succeeded."""
        return self.status == ReadStatus.SUCCESS

    def to_dict(self) -> Dict[str, Any]:
        return {
            "filepath": self.filepath,
            "status":   self.status.value,
            "text":     self.text,
            "metadata": self.metadata.to_dict(),
            "error":    self.error,
        }
