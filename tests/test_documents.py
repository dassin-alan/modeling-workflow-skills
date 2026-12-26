"""Unit tests for PDF inspection, metadata checks, and redacted anonymity scanning."""

from __future__ import annotations

import json
import shutil
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "modeling-submission-check" / "scripts"
PROFILES_PATH = REPO_ROOT / "skills" / "modeling-submission-check" / "references" / "profiles.json"
TMP_BASE = REPO_ROOT / ".test-tmp"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import documents  # noqa: E402


def build_minimal_pdf(
    pages_text: list[str],
    *,
    metadata: dict[str, str] | None = None,
    encrypt: bool = False,
) -> bytes:
    """Build a small, valid PDF 1.4 byte sequence for offline synthetic tests."""
    objects: list[bytes] = []

    def add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog_id = add_obj(b"")  # placeholder 1
    pages_id = add_obj(b"")  # placeholder 2
    font_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    page_ids: list[int] = []
    for text in pages_text:
        safe_text = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream_data = f"BT /F1 12 Tf 72 720 Td ({safe_text}) Tj ET".encode("latin-1", errors="replace")
        content_id = add_obj(
            b"<< /Length " + str(len(stream_data)).encode("ascii") + b" >>\nstream\n"
            + stream_data
            + b"\nendstream"
        )
        page_id = add_obj(
            (
                f"<< /Type /Page /Parent {pages_id} 0 R "
                f"/MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 {font_id} 0 R >> >> "
                f"/Contents {content_id} 0 R >>"
            ).encode("ascii")
        )
        page_ids.append(page_id)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[pages_id - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")
    objects[catalog_id - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode("ascii")

    info_ref = b""
    if metadata:
        entries = []
        for k, v in metadata.items():
            esc = v.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            entries.append(f"/{k} ({esc})")
        info_id = add_obj(("<< " + " ".join(entries) + " >>").encode("utf-8"))
        info_ref = f" /Info {info_id} 0 R".encode("ascii")

    encrypt_ref = b""
    if encrypt:
        enc_id = add_obj(b"<< /Filter /Standard /V 1 /R 2 /O (abc) /U (def) /P -4 >>")
        encrypt_ref = f" /Encrypt {enc_id} 0 R".encode("ascii")

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = [0]
    for idx, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("ascii"))
        out.extend(obj)
        out.extend(b"\nendobj\n")

    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))

    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R".encode("ascii")
        + info_ref
        + encrypt_ref
        + f" >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def make_fake_pypdf_module(pages: list[str], metadata: dict[str, str] | None = None, encrypted: bool = False):
    """Create an in-memory fake pypdf module for testing optional integration."""
    mod = types.ModuleType("pypdf")

    class FakePage:
        def __init__(self, text: str) -> None:
            self._text = text

        def extract_text(self) -> str:
            return self._text

    class FakeReader:
        def __init__(self, _stream) -> None:
            self.is_encrypted = encrypted
            self.pages = [FakePage(t) for t in pages]
            self.metadata = {f"/{k}": v for k, v in (metadata or {}).items()}

    mod.PdfReader = FakeReader
    return mod


class DocumentsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.work_dir = TMP_BASE / f"docs_{self._testMethodName}"
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: shutil.rmtree(self.work_dir, ignore_errors=True))
        self.profile = json.loads(PROFILES_PATH.read_text(encoding="utf-8"))["profiles"]["default"]

    def test_uninspected_pdf_without_pypdf_is_unknown_not_pass(self) -> None:
        pdf_path = self.work_dir / "paper.pdf"
        pdf_path.write_bytes(build_minimal_pdf(["Model achieved mae = 0.12 on validation set."]))
        with mock.patch.dict(sys.modules, {"pypdf": None}):
            findings = documents.check_pdf_document(pdf_path, "paper.pdf", self.profile)
        statuses = {f["status"] for f in findings}
        self.assertIn("UNKNOWN", statuses)
        self.assertNotIn("PASS", {f["status"] for f in findings if f["id"] == "PDF_CONTENT_INSPECTION"})

    def test_corrupt_non_pdf_bytes_are_blocked(self) -> None:
        bad_pdf = self.work_dir / "fake.pdf"
        bad_pdf.write_bytes(b"NOT A REAL PDF FILE")
        findings = documents.check_pdf_document(bad_pdf, "fake.pdf", self.profile)
        self.assertTrue(any(f["id"] == "PDF_INVALID_HEADER" and f["status"] == "BLOCKED" for f in findings))

    def test_empty_pdf_file_is_blocked(self) -> None:
        empty_pdf = self.work_dir / "empty.pdf"
        empty_pdf.write_bytes(b"")
        findings = documents.check_pdf_document(empty_pdf, "empty.pdf", self.profile)
        self.assertTrue(any(f["id"] == "PDF_EMPTY" and f["status"] == "BLOCKED" for f in findings))

    def test_encrypted_pdf_with_pypdf_is_unknown(self) -> None:
        pdf_path = self.work_dir / "locked.pdf"
        pdf_path.write_bytes(build_minimal_pdf(["secret text"], encrypt=True))
        fake_pypdf = make_fake_pypdf_module(["secret text"], encrypted=True)
        with mock.patch.dict(sys.modules, {"pypdf": fake_pypdf}):
            findings = documents.check_pdf_document(pdf_path, "locked.pdf", self.profile)
        self.assertTrue(any(f["id"] == "PDF_ENCRYPTED" and f["status"] == "UNKNOWN" for f in findings))

    def test_encrypted_pdf_without_pypdf_is_unknown(self) -> None:
        pdf_path = self.work_dir / "locked_nopypdf.pdf"
        pdf_path.write_bytes(build_minimal_pdf(["secret text"], encrypt=True))
        with mock.patch.dict(sys.modules, {"pypdf": None}):
            findings = documents.check_pdf_document(pdf_path, "locked_nopypdf.pdf", self.profile)
        self.assertTrue(any(f["id"] == "PDF_ENCRYPTED" and f["status"] == "UNKNOWN" for f in findings))

    def test_valid_pdf_with_pypdf_passes_all_checks(self) -> None:
        pdf_path = self.work_dir / "valid.pdf"
        text = " ".join(["Synthetic modeling evaluation summary with verified reproducible metrics."] * 3)
        pdf_path.write_bytes(build_minimal_pdf([text, text], metadata={"Title": "Synthetic Study"}))
        fake_pypdf = make_fake_pypdf_module([text, text], metadata={"Title": "Synthetic Study"})
        with mock.patch.dict(sys.modules, {"pypdf": fake_pypdf}):
            findings = documents.check_pdf_document(pdf_path, "valid.pdf", self.profile)
        statuses = {f["status"] for f in findings}
        self.assertEqual(statuses, {"PASS"})

    def test_image_only_low_text_pdf_requires_review_no_ocr(self) -> None:
        pdf_path = self.work_dir / "scanned.pdf"
        pdf_path.write_bytes(build_minimal_pdf(["", "  "]))
        fake_pypdf = make_fake_pypdf_module(["", "  "])
        with mock.patch.dict(sys.modules, {"pypdf": fake_pypdf}):
            findings = documents.check_pdf_document(pdf_path, "scanned.pdf", self.profile)
        self.assertTrue(any(f["id"] == "PDF_LOW_TEXT_NO_OCR" and f["status"] == "REVIEW" for f in findings))

    def test_page_count_exceeds_limit_is_blocked(self) -> None:
        profile = json.loads(json.dumps(self.profile))
        profile["pdf"]["max_pages"] = 2
        pages = ["Sufficient synthetic page text for checking page limits cleanly."] * 3
        pdf_path = self.work_dir / "toolong.pdf"
        pdf_path.write_bytes(build_minimal_pdf(pages))
        fake_pypdf = make_fake_pypdf_module(pages)
        with mock.patch.dict(sys.modules, {"pypdf": fake_pypdf}):
            findings = documents.check_pdf_document(pdf_path, "toolong.pdf", profile)
        self.assertTrue(any(f["id"] == "PDF_PAGE_LIMIT" and f["status"] == "BLOCKED" for f in findings))

    def test_anonymity_clues_in_text_and_metadata_never_echo_raw_match(self) -> None:
        secret_email = "alice.synthetic@example.invalid"
        secret_author = "Jane Synthetic Author"
        secret_phone = "13800138000"
        body = (
            f"This report is clean except Author: {secret_author} and "
            f"contact {secret_email} phone {secret_phone} for questions."
        )
        pdf_path = self.work_dir / "leaky.pdf"
        pdf_path.write_bytes(build_minimal_pdf([body], metadata={"Author": secret_author}))
        fake_pypdf = make_fake_pypdf_module([body], metadata={"Author": secret_author})
        with mock.patch.dict(sys.modules, {"pypdf": fake_pypdf}):
            findings = documents.check_pdf_document(pdf_path, "leaky.pdf", self.profile)

        serialized = json.dumps(findings, ensure_ascii=False)
        self.assertTrue(any(f["category"] == "anonymity" for f in findings))
        self.assertNotIn(secret_email, serialized)
        self.assertNotIn(secret_author, serialized)
        self.assertNotIn(secret_phone, serialized)

    def test_chinese_path_with_spaces_is_handled(self) -> None:
        cn_dir = self.work_dir / "中文 论文 目录"
        cn_dir.mkdir(parents=True)
        pdf_path = cn_dir / "测试 报告.pdf"
        text = "Synthetic Chinese path document with sufficient extractable characters."
        pdf_path.write_bytes(build_minimal_pdf([text]))
        fake_pypdf = make_fake_pypdf_module([text])
        with mock.patch.dict(sys.modules, {"pypdf": fake_pypdf}):
            findings = documents.check_pdf_document(pdf_path, "中文 论文 目录/测试 报告.pdf", self.profile)
        self.assertEqual({f["status"] for f in findings}, {"PASS"})

    def test_empty_and_invalid_anonymity_rules_are_rejected(self) -> None:
        bad_empty = json.loads(json.dumps(self.profile))
        bad_empty["anonymity"]["rules"] = []
        bad_empty["anonymity"]["custom_terms"] = []
        findings_empty = documents.scan_text_for_anonymity("clean text", "note.txt", bad_empty)
        self.assertTrue(any(f["id"] == "ANON_INVALID_RULE" and f["status"] == "BLOCKED" for f in findings_empty))

        bad_pattern = json.loads(json.dumps(self.profile))
        bad_pattern["anonymity"]["rules"] = [
            {"id": "EMPTY_PAT", "category": "email", "pattern": "", "severity": "REVIEW"},
            {"id": "BAD_SEV", "category": "email", "pattern": "foo", "severity": "WARN"},
            {"id": "BAD_RE", "category": "email", "pattern": "[unclosed", "severity": "BLOCKED"},
            "not-a-dict",
        ]
        bad_pattern["anonymity"]["custom_terms"] = ["   "]
        findings_bad = documents.scan_text_for_anonymity("foo text", "note.txt", bad_pattern)
        invalid_hits = [f for f in findings_bad if f["id"] == "ANON_INVALID_RULE" and f["status"] == "BLOCKED"]
        self.assertGreaterEqual(len(invalid_hits), 5)

    def test_blank_scanned_and_partial_error_pdfs_keep_anonymity_unknown(self) -> None:
        blank_pdf = self.work_dir / "blank.pdf"
        blank_pdf.write_bytes(build_minimal_pdf([""]))
        with mock.patch.dict(sys.modules, {"pypdf": make_fake_pypdf_module([""])}):
            blank_findings, blank_text = documents.inspect_pdf_with_text(blank_pdf, "blank.pdf", self.profile)
        blank_anon = [f for f in blank_findings if f["id"] == "PDF_ANONYMITY"]
        self.assertEqual([f["status"] for f in blank_anon], ["UNKNOWN"])
        self.assertIsNone(blank_text)

        scanned_pdf = self.work_dir / "scanned.pdf"
        scanned_pdf.write_bytes(build_minimal_pdf(["ab"]))
        with mock.patch.dict(sys.modules, {"pypdf": make_fake_pypdf_module(["ab"])}):
            scan_findings, scan_text = documents.inspect_pdf_with_text(scanned_pdf, "scanned.pdf", self.profile)
        scan_anon = [f for f in scan_findings if f["id"] == "PDF_ANONYMITY"]
        self.assertEqual([f["status"] for f in scan_anon], ["UNKNOWN"])
        self.assertIsNone(scan_text)

        partial_mod = types.ModuleType("pypdf")

        class PartialPage:
            def __init__(self, idx: int) -> None:
                self._idx = idx

            def extract_text(self) -> str:
                if self._idx == 1:
                    raise RuntimeError("page extraction failure")
                return "Sufficient readable synthetic text on page one for testing extraction errors."

        class PartialReader:
            def __init__(self, _stream) -> None:
                self.is_encrypted = False
                self.pages = [PartialPage(0), PartialPage(1)]
                self.metadata = {}

        partial_mod.PdfReader = PartialReader
        partial_pdf = self.work_dir / "partial.pdf"
        partial_pdf.write_bytes(build_minimal_pdf(["page one", "page two"]))
        with mock.patch.dict(sys.modules, {"pypdf": partial_mod}):
            part_findings, part_text = documents.inspect_pdf_with_text(partial_pdf, "partial.pdf", self.profile)
        part_anon = [f for f in part_findings if f["id"] == "PDF_ANONYMITY"]
        self.assertEqual([f["status"] for f in part_anon], ["UNKNOWN"])
        self.assertIsNone(part_text)

    def test_disabled_anonymity_reports_skipped_not_pass(self) -> None:
        profile = json.loads(json.dumps(self.profile))
        profile["anonymity"]["enabled"] = False
        text = "Synthetic modeling evaluation summary with sufficient extractable characters."
        pdf_path = self.work_dir / "anon_off.pdf"
        pdf_path.write_bytes(build_minimal_pdf([text]))
        with mock.patch.dict(sys.modules, {"pypdf": make_fake_pypdf_module([text])}):
            findings = documents.check_pdf_document(pdf_path, "anon_off.pdf", profile)
        anon = [f for f in findings if f["id"] == "PDF_ANONYMITY"]
        self.assertEqual([f["status"] for f in anon], ["SKIPPED"])

    def test_anonymity_clue_in_pdf_filename_is_redacted_everywhere(self) -> None:
        secret_email = "leaky.name@example.invalid"
        filename = f"paper/{secret_email}.pdf"
        text = "Synthetic modeling evaluation summary with sufficient extractable characters."
        pdf_path = self.work_dir / "leaky_name.pdf"
        pdf_path.write_bytes(build_minimal_pdf([text]))
        with mock.patch.dict(sys.modules, {"pypdf": make_fake_pypdf_module([text])}):
            findings = documents.check_pdf_document(pdf_path, filename, self.profile)
        serialized = json.dumps(findings, ensure_ascii=False)
        self.assertTrue(any(f["id"] == "ANON_EMAIL" for f in findings))
        self.assertNotIn(secret_email, serialized)


if __name__ == "__main__":
    unittest.main()
