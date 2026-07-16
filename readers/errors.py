"""
errors.py — Custom exceptions raised inside reader ``_extract`` hooks.

``BaseReader.read`` catches ``CorruptFileError`` and reports it as
``ReadStatus.CORRUPT_FILE``. Format-specific corruption (e.g. a malformed
PDF) is translated into this exception inside each reader's ``_extract``;
everything else (missing file, permission, unexpected errors) is handled
generically by the base template.
"""

from __future__ import annotations


class CorruptFileError(Exception):
    """Raised by a reader's ``_extract`` when the file is malformed."""
