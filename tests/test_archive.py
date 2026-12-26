"""Unit tests for read-only, non-extracting ZIP archive safety checks."""

from __future__ import annotations

import json
import shutil
import stat
import sys
import unittest
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "modeling-submission-check" / "scripts"
PROFILES_PATH = REPO_ROOT / "skills" / "modeling-submission-check" / "references" / "profiles.json"
TMP_BASE = REPO_ROOT / ".test-tmp"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import archive  # noqa: E402


class ArchiveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.work_dir = TMP_BASE / f"arch_{self._testMethodName}"
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: shutil.rmtree(self.work_dir, ignore_errors=True))
        self.profile = json.loads(PROFILES_PATH.read_text(encoding="utf-8"))["profiles"]["default"]

    def test_valid_clean_zip_passes_without_extracting(self) -> None:
        zpath = self.work_dir / "clean_bundle.zip"
        with zipfile.ZipFile(zpath, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("paper/submission.pdf", b"%PDF-1.4\n%%EOF\n")
            zf.writestr("results/metrics.json", json.dumps({"mae": 0.1}))
            zf.writestr("中文 说明/readme.txt", "Synthetic note")

        before = set(self.work_dir.rglob("*"))
        findings = archive.check_archive(zpath, "clean_bundle.zip", self.profile)
        after = set(self.work_dir.rglob("*"))
        self.assertEqual(before, after)
        self.assertEqual({f["status"] for f in findings}, {"PASS"})

    def test_zip_slip_traversal_and_absolute_paths_blocked_without_extract(self) -> None:
        zpath = self.work_dir / "slip.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("../escape.txt", "bad")
            zf.writestr("/etc/passwd", "bad")
            zf.writestr("C:\\Windows\\system32\\bad.txt", "bad")
        before = set(self.work_dir.rglob("*"))
        findings = archive.check_archive(zpath, "slip.zip", self.profile)
        after = set(self.work_dir.rglob("*"))
        self.assertEqual(before, after)
        unsafe = [f for f in findings if f["id"] == "ARCHIVE_UNSAFE_PATH" and f["status"] == "BLOCKED"]
        self.assertGreaterEqual(len(unsafe), 3)

    def test_symlink_entry_blocked(self) -> None:
        zpath = self.work_dir / "symlink.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            info = zipfile.ZipInfo("paper/link_to_secret")
            info.create_system = 3  # Unix
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "/outside/target")
        findings = archive.check_archive(zpath, "symlink.zip", self.profile)
        self.assertTrue(any(f["id"] == "ARCHIVE_SYMLINK_ENTRY" and f["status"] == "BLOCKED" for f in findings))

    def test_forbidden_files_and_extensions_blocked(self) -> None:
        zpath = self.work_dir / "forbidden.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("scripts/run.exe", b"MZ")
            zf.writestr(".DS_Store", b"junk")
            zf.writestr("secrets/.env", "TOKEN=fake")
        findings = archive.check_archive(zpath, "forbidden.zip", self.profile)
        blocked_ids = {f["id"] for f in findings if f["status"] == "BLOCKED"}
        self.assertIn("ARCHIVE_FORBIDDEN_EXTENSION", blocked_ids)
        self.assertIn("ARCHIVE_FORBIDDEN_NAME", blocked_ids)

    def test_zip_bomb_ratio_is_blocked_without_decompressing(self) -> None:
        zpath = self.work_dir / "bomb.zip"
        payload = b"0" * (2 * 1024 * 1024)  # highly compressible 2 MiB
        with zipfile.ZipFile(zpath, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("huge.txt", payload)

        # Ensure check_archive never calls read/open/extract/extractall on the bomb
        orig_open = zipfile.ZipFile.open
        orig_read = zipfile.ZipFile.read
        orig_extract = zipfile.ZipFile.extract
        orig_extractall = zipfile.ZipFile.extractall

        def forbid(*_args, **_kwargs):
            raise AssertionError("Must not decompress or extract archive entries!")

        zipfile.ZipFile.open = forbid  # type: ignore[method-assign]
        zipfile.ZipFile.read = forbid  # type: ignore[method-assign]
        zipfile.ZipFile.extract = forbid  # type: ignore[method-assign]
        zipfile.ZipFile.extractall = forbid  # type: ignore[method-assign]
        try:
            findings = archive.check_archive(zpath, "bomb.zip", self.profile)
        finally:
            zipfile.ZipFile.open = orig_open  # type: ignore[method-assign]
            zipfile.ZipFile.read = orig_read  # type: ignore[method-assign]
            zipfile.ZipFile.extract = orig_extract  # type: ignore[method-assign]
            zipfile.ZipFile.extractall = orig_extractall  # type: ignore[method-assign]

        self.assertTrue(any(f["id"] == "ARCHIVE_SUSPICIOUS_RATIO" and f["status"] == "BLOCKED" for f in findings))

    def test_encrypted_entry_is_unknown(self) -> None:
        zpath = self.work_dir / "enc.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("normal.txt", "hello")
        # Flip general purpose bit 0 in both local file header and central directory header
        raw = bytearray(zpath.read_bytes())
        lfh_pos = raw.index(b"PK\x03\x04")
        raw[lfh_pos + 6] |= 0x01
        cdh_pos = raw.index(b"PK\x01\x02")
        raw[cdh_pos + 8] |= 0x01
        zpath.write_bytes(bytes(raw))

        findings = archive.check_archive(zpath, "enc.zip", self.profile)
        self.assertTrue(any(f["id"] == "ARCHIVE_ENCRYPTED_ENTRY" and f["status"] == "UNKNOWN" for f in findings))

    def test_corrupt_zip_is_blocked(self) -> None:
        zpath = self.work_dir / "corrupt.zip"
        zpath.write_bytes(b"definitely not a zip")
        findings = archive.check_archive(zpath, "corrupt.zip", self.profile)
        self.assertTrue(any(f["id"] == "ARCHIVE_INVALID" and f["status"] == "BLOCKED" for f in findings))

    def test_duplicate_and_case_collision_entries(self) -> None:
        zpath = self.work_dir / "dups.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("results/Report.csv", "a,b\n1,2\n")
            zf.writestr("results/report.csv", "a,b\n3,4\n")
        findings = archive.check_archive(zpath, "dups.zip", self.profile)
        self.assertTrue(any(f["id"] == "ARCHIVE_CASE_COLLISION" and f["status"] == "REVIEW" for f in findings))

    def test_empty_zip_and_empty_name_entry_are_blocked(self) -> None:
        empty_zip = self.work_dir / "empty.zip"
        with zipfile.ZipFile(empty_zip, "w"):
            pass
        empty_findings = archive.check_archive(empty_zip, "empty.zip", self.profile)
        self.assertTrue(any(f["id"] == "ARCHIVE_EMPTY" and f["status"] == "BLOCKED" for f in empty_findings))
        self.assertFalse(any(f["id"] == "ARCHIVE_SAFETY_CHECK" and f["status"] == "PASS" for f in empty_findings))

        blank_entry_zip = self.work_dir / "blank_entry.zip"
        with zipfile.ZipFile(blank_entry_zip, "w") as zf:
            zf.writestr(zipfile.ZipInfo(""), "empty-name")
            zf.writestr("   ", "ws-name")
            zf.writestr("./", b"")
        entry_findings = archive.check_archive(blank_entry_zip, "blank_entry.zip", self.profile)
        unsafe = [f for f in entry_findings if f["id"] == "ARCHIVE_UNSAFE_PATH" and f["status"] == "BLOCKED"]
        self.assertEqual(len(unsafe), 3, entry_findings)

    def test_anonymity_clue_in_archive_name_and_entry_is_redacted(self) -> None:
        secret_email = "archive.owner@example.invalid"
        zpath = self.work_dir / f"{secret_email}.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr(f"dir/{secret_email}.txt", "ok")
        findings = archive.check_archive(zpath, f"{secret_email}.zip", self.profile)
        serialized = json.dumps(findings, ensure_ascii=False)
        self.assertTrue(any(f["id"] == "ANON_EMAIL" for f in findings))
        self.assertNotIn(secret_email, serialized)


if __name__ == "__main__":
    unittest.main()
