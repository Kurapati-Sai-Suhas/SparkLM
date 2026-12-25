"""
QP-G96 GR-217: PDF text extraction after the PyPDF2 -> pypdf migration.

PyPDF2 3.0.1 was dead upstream and carried PYSEC-2026-1835: a content stream
ending in a comment with no line break sent its parser into an infinite loop,
pinning a CPU core. On SparkLM's single 0.1 vCPU instance, one crafted upload
would have stalled the service. CI ignored that advisory past its expiry date
(GR-208). QP-G96 replaced PyPDF2 with pypdf.

Neither PDF path had a single test before this file:

* ``groups.utils.extract_text_from_file``, used for study material;
* the ``upload-pdf/`` endpoint (``views.process_document``).

The PDFs below are assembled by hand: five objects, a correct xref table and
a standard Type 1 font. They depend on no PDF-writing library, so the tests
exercise only the reader the application actually uses.

No network and no production. Endpoint tests use the local test database.
"""

import inspect
import threading

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from rest_framework.test import APIClient

PHRASE = "SparkLM pypdf migration check"


def build_pdf(content: bytes) -> bytes:
    """A one-page PDF whose page content stream is exactly ``content``."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n".encode()
    out += f"startxref\n{xref_at}\n%%EOF\n".encode()
    return bytes(out)


def text_pdf(text: str = PHRASE) -> bytes:
    return build_pdf(f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode())


def blank_pdf() -> bytes:
    return build_pdf(b"")


def unterminated_comment_pdf() -> bytes:
    """The PYSEC-2026-1835 shape: the stream ends inside a comment."""
    return build_pdf(b"BT /F1 12 Tf 72 720 Td (Hi) Tj ET %unterminated")


def finishes_within(fn, seconds):
    """Run ``fn`` in a daemon thread; report whether it returned in time."""
    box = {}

    def run():
        box["value"] = fn()

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(seconds)
    return not worker.is_alive(), box.get("value")


# ── groups.utils.extract_text_from_file ──────────────────────────────────

def test_extracts_text_from_a_pdf(tmp_path):
    from groups.utils import extract_text_from_file

    path = tmp_path / "notes.pdf"
    path.write_bytes(text_pdf())

    assert PHRASE in extract_text_from_file(str(path))


def test_extracts_text_from_a_txt_file(tmp_path):
    from groups.utils import extract_text_from_file

    path = tmp_path / "notes.txt"
    path.write_text("plain notes\nsecond line", encoding="utf-8")

    assert extract_text_from_file(str(path)) == "plain notes\nsecond line"


def test_unsupported_extension_returns_none(tmp_path):
    from groups.utils import extract_text_from_file

    path = tmp_path / "notes.xyz"
    path.write_text("ignored", encoding="utf-8")

    assert extract_text_from_file(str(path)) is None


def test_a_corrupt_pdf_returns_empty_text_instead_of_raising(tmp_path):
    from groups.utils import extract_text_from_file

    path = tmp_path / "broken.pdf"
    path.write_bytes(b"this is not a pdf at all")

    assert extract_text_from_file(str(path)) == ""


def test_an_unterminated_comment_does_not_hang_the_reader(tmp_path):
    """
    Regression for PYSEC-2026-1835. Under PyPDF2 3.0.1 this call never
    returned. Twenty seconds is generous: with pypdf it takes milliseconds.
    """
    from groups.utils import extract_text_from_file

    path = tmp_path / "crafted.pdf"
    path.write_bytes(unterminated_comment_pdf())

    finished, _ = finishes_within(lambda: extract_text_from_file(str(path)), 20)

    assert finished, "PDF text extraction hung on an unterminated content-stream comment"


def test_both_pdf_paths_use_pypdf_not_pypdf2():
    import groups.utils as utils
    import groups.views as views

    assert views.PdfReader.__module__.split(".")[0] == "pypdf"
    assert not hasattr(views, "PyPDF2")
    assert "from pypdf import PdfReader" in inspect.getsource(utils.extract_text_from_file)


# ── the upload-pdf/ endpoint (views.process_document) ────────────────────

@pytest.fixture
def uploader(db):
    return get_user_model().objects.create_user(
        username="pdf_uploader", password="password", email="pdf_uploader@example.com")


@pytest.fixture
def api(uploader):
    client = APIClient()
    client.force_authenticate(user=uploader)
    return client


def _upload(client, payload: bytes):
    document = SimpleUploadedFile("doc.pdf", payload, content_type="application/pdf")
    return client.post(reverse("process_document"), {"document": document}, format="multipart")


@pytest.mark.django_db
def test_upload_requires_authentication():
    response = _upload(APIClient(), text_pdf())

    assert response.status_code in (401, 403)


def test_upload_extracts_and_chunks_the_pdf_text(api):
    response = _upload(api, text_pdf())

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "success"
    assert body["total_chunks"] >= 1
    assert PHRASE in body["preview_first_chunk"]


def test_upload_of_a_pdf_without_text_is_a_400(api):
    response = _upload(api, blank_pdf())

    assert response.status_code == 400
    assert "Could not extract text" in response.json()["error"]


def test_upload_without_a_document_is_a_400(api):
    response = api.post(reverse("process_document"), {}, format="multipart")

    assert response.status_code == 400
