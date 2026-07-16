"""
Shared fixtures: one sample file per supported format, built on disk once per
test session. Generation uses whatever optional-format libraries are
installed (pypdf's writer for PDF, python-docx, openpyxl, stdlib zipfile for
odt) so the suite doesn't depend on a specific PDF-authoring library being
present.
"""

import zipfile

import pytest


@pytest.fixture(scope="session")
def sample_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("readers_samples")


@pytest.fixture(scope="session")
def sample_pdf(sample_dir):
    reportlab = pytest.importorskip("reportlab.pdfgen.canvas")
    from reportlab.lib.pagesizes import letter

    path = sample_dir / "sample.pdf"
    c = reportlab.Canvas(str(path), pagesize=letter)
    c.drawString(72, 720, "Page one line one.")
    c.drawString(72, 700, "Page one line two.")
    c.showPage()
    c.drawString(72, 720, "Page two line one.")
    c.showPage()
    c.save()
    return str(path)


@pytest.fixture(scope="session")
def sample_docx(sample_dir):
    docx = pytest.importorskip("docx")

    path = sample_dir / "sample.docx"
    d = docx.Document()
    d.add_paragraph("First paragraph of the docx.")
    d.add_paragraph("Second paragraph here.")
    d.save(str(path))
    return str(path)


@pytest.fixture(scope="session")
def sample_xlsx(sample_dir):
    openpyxl = pytest.importorskip("openpyxl")

    path = sample_dir / "sample.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["a", "b", "c"])
    ws.append([1, 2, 3])
    wb.save(str(path))
    return str(path)


_ODT_CONTENT_XML = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-content
    xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
    xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
    <office:body>
        <office:text>
            <text:p>First odt paragraph.</text:p>
            <text:p>Second odt paragraph.</text:p>
        </office:text>
    </office:body>
</office:document-content>"""


@pytest.fixture(scope="session")
def sample_odt(sample_dir):
    path = sample_dir / "sample.odt"
    with zipfile.ZipFile(str(path), "w") as zf:
        zf.writestr("content.xml", _ODT_CONTENT_XML)
    return str(path)


@pytest.fixture(scope="session")
def sample_txt(sample_dir):
    path = sample_dir / "sample.txt"
    path.write_text("Plain text line one.\nPlain text line two.\n", encoding="utf-8")
    return str(path)
