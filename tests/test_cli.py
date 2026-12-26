"""End-to-end CLI tests covering exit codes, JSON schema contract, custom profiles, and containment."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import unittest
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = REPO_ROOT / "skills" / "modeling-submission-check"
CHECK_SCRIPT = SKILL_DIR / "scripts" / "check.py"
SCHEMA_PATH = SKILL_DIR / "references" / "report-schema.json"
TMP_BASE = REPO_ROOT / ".test-tmp"


def run_cli(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, str(CHECK_SCRIPT), *args],
        cwd=str(cwd or REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
    )


def assert_report_contract(tc: unittest.TestCase, payload: dict) -> None:
    required_keys = {
        "schema_version",
        "tool",
        "command",
        "profile",
        "overall_status",
        "exit_code",
        "summary",
        "findings",
        "limitations",
    }
    tc.assertTrue(required_keys.issubset(payload.keys()), f"Missing keys: {required_keys - set(payload.keys())}")
    tc.assertEqual(payload["schema_version"], "1.0")
    tc.assertTrue(payload["tool"]["unofficial"])
    tc.assertFalse(payload["tool"]["ocr_supported"])
    expected_code = {"PASS": 0, "REVIEW": 1, "BLOCKED": 2, "UNKNOWN": 3}[payload["overall_status"]]
    tc.assertEqual(payload["exit_code"], expected_code)
    for finding in payload["findings"]:
        for key in ("id", "category", "status", "message", "evidence"):
            tc.assertIn(key, finding)
        tc.assertIn(finding["status"], {"PASS", "REVIEW", "BLOCKED", "UNKNOWN", "SKIPPED"})


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.work_dir = TMP_BASE / f"cli_{self._testMethodName}"
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: shutil.rmtree(self.work_dir, ignore_errors=True))

    def test_report_schema_file_is_valid_json(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema.get("type"), "object")
        self.assertIn("overall_status", schema.get("required", []))

    def test_doctor_reports_capabilities_and_no_ocr(self) -> None:
        proc = run_cli("doctor", "--format", "json")
        self.assertIn(proc.returncode, (0, 1))
        data = json.loads(proc.stdout)
        assert_report_contract(self, data)
        self.assertEqual(data["command"], "doctor")
        self.assertFalse(data["capabilities"]["ocr"])
        self.assertTrue(data["capabilities"]["offline_readonly"])

    def test_invalid_root_returns_blocked_json_error(self) -> None:
        missing = self.work_dir / "does_not_exist"
        proc = run_cli("project", "--root", str(missing), "--format", "json")
        self.assertEqual(proc.returncode, 2)
        data = json.loads(proc.stdout)
        assert_report_contract(self, data)
        self.assertEqual(data["overall_status"], "BLOCKED")

    def test_custom_profile_template_overrides_required_dirs(self) -> None:
        proj = self.work_dir / "中文 项目 空格"
        (proj / "manuscript").mkdir(parents=True)
        (proj / "manuscript" / "note.txt").write_text("ok", encoding="utf-8")
        (proj / "ai_disclosure.json").write_text(
            json.dumps(
                {
                    "used_ai": False,
                    "tools": [],
                    "scope": "none",
                    "verification_note": "Manual synthetic check only.",
                    "statement_date": "2026-12-26",
                }
            ),
            encoding="utf-8",
        )
        custom_profile = self.work_dir / "custom_profile.json"
        custom_profile.write_text(
            json.dumps(
                {
                    "name": "custom-minimal",
                    "extends": "default",
                    "required_dirs": ["manuscript"],
                    "required_files": ["manuscript/note.txt", "ai_disclosure.json"],
                    "paper_patterns": [],
                }
            ),
            encoding="utf-8",
        )
        proc = run_cli("project", "--root", str(proj), "--profile", str(custom_profile), "--format", "json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = json.loads(proc.stdout)
        assert_report_contract(self, data)
        self.assertEqual(data["profile"]["name"], "custom-minimal")

    def test_archive_cli_blocks_unsafe_zip_and_passes_clean_zip(self) -> None:
        clean_zip = self.work_dir / "clean.zip"
        with zipfile.ZipFile(clean_zip, "w") as zf:
            zf.writestr("paper/report.txt", "ok")
        proc_ok = run_cli("archive", "--file", str(clean_zip), "--format", "json")
        self.assertEqual(proc_ok.returncode, 0, proc_ok.stdout)
        assert_report_contract(self, json.loads(proc_ok.stdout))

        bad_zip = self.work_dir / "bad.zip"
        with zipfile.ZipFile(bad_zip, "w") as zf:
            zf.writestr("../escape.txt", "no")
        proc_bad = run_cli("archive", "--file", str(bad_zip), "--format", "json")
        self.assertEqual(proc_bad.returncode, 2)
        assert_report_contract(self, json.loads(proc_bad.stdout))

    def test_paper_cli_blocks_outside_root(self) -> None:
        proj = self.work_dir / "proj"
        proj.mkdir()
        outside = self.work_dir / "outside.pdf"
        outside.write_bytes(b"%PDF-1.4\n%%EOF\n")
        proc = run_cli("paper", "--root", str(proj), "--file", str(outside), "--format", "json")
        self.assertEqual(proc.returncode, 2)
        data = json.loads(proc.stdout)
        assert_report_contract(self, data)
        self.assertTrue(any(f["id"] == "PATH_ESCAPE_BLOCKED" for f in data["findings"]))

    def test_standalone_copied_skill_runs_doctor(self) -> None:
        copied = self.work_dir / "独立 拷贝" / "modeling-submission-check"
        shutil.copytree(SKILL_DIR, copied)
        script = copied / "scripts" / "check.py"
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        proc = subprocess.run(
            [sys.executable, str(script), "doctor", "--format", "json"],
            cwd=str(copied),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            check=False,
        )
        self.assertIn(proc.returncode, (0, 1), proc.stdout + proc.stderr)
        assert_report_contract(self, json.loads(proc.stdout))

    def test_examples_valid_project_end_to_end(self) -> None:
        valid_dir = REPO_ROOT / "examples" / "valid-project"
        p_proj = run_cli("project", "--root", str(valid_dir), "--format", "json")
        self.assertEqual(p_proj.returncode, 0, p_proj.stdout)
        assert_report_contract(self, json.loads(p_proj.stdout))

        p_cons = run_cli("consistency", "--root", str(valid_dir), "--format", "json")
        self.assertEqual(p_cons.returncode, 0, p_cons.stdout)
        assert_report_contract(self, json.loads(p_cons.stdout))

        p_all = run_cli("all", "--root", str(valid_dir), "--format", "json")
        data_all = json.loads(p_all.stdout)
        assert_report_contract(self, data_all)
        if not data_all["tool"]["pypdf_available"]:
            # Without pypdf, uninspected PDF must never falsely pass.
            self.assertEqual(p_all.returncode, 3)
            self.assertEqual(data_all["overall_status"], "UNKNOWN")
        else:
            self.assertEqual(p_all.returncode, 0)

    def test_examples_missing_evidence_is_blocked(self) -> None:
        missing_dir = REPO_ROOT / "examples" / "missing-evidence"
        proc = run_cli("all", "--root", str(missing_dir), "--format", "json")
        self.assertEqual(proc.returncode, 2)
        data = json.loads(proc.stdout)
        assert_report_contract(self, data)
        ids = {f["id"] for f in data["findings"] if f["status"] == "BLOCKED"}
        self.assertIn("AI_DISCLOSURE_MISSING", ids)
        self.assertIn("ASSET_MISSING", ids)
        self.assertIn("PDF_MISSING", ids)

    def test_examples_inconsistent_results_blocks_and_redacts_anonymity(self) -> None:
        inc_dir = REPO_ROOT / "examples" / "inconsistent-results"
        proc = run_cli("all", "--root", str(inc_dir), "--format", "json")
        self.assertEqual(proc.returncode, 2)
        data = json.loads(proc.stdout)
        assert_report_contract(self, data)
        ids = {f["id"] for f in data["findings"]}
        self.assertIn("METRIC_MISMATCH_JSON", ids)
        self.assertIn("METRIC_MISMATCH_CSV", ids)
        self.assertIn("INPUT_DIGEST_MISMATCH", ids)
        self.assertIn("ASSET_DUPLICATE", ids)
        self.assertIn("ANON_AUTHOR_LABEL", ids)
        self.assertIn("ANON_EMAIL", ids)
        self.assertNotIn("Placeholder_Person", proc.stdout)
        self.assertNotIn("synthetic.contact@example.invalid", proc.stdout)

    def test_invalid_custom_profile_and_cli_error_return_json_blocked(self) -> None:
        bad_profile = self.work_dir / "bad_profile.json"
        bad_profile.write_text("{not valid json", encoding="utf-8")
        proc = run_cli("doctor", "--profile", str(bad_profile), "--format", "json")
        self.assertEqual(proc.returncode, 2)
        data = json.loads(proc.stdout)
        assert_report_contract(self, data)
        self.assertEqual(data["error_kind"], "profile_error")

        proc_arg = run_cli("project", "--format", "json")
        self.assertEqual(proc_arg.returncode, 2)
        data_arg = json.loads(proc_arg.stdout)
        assert_report_contract(self, data_arg)
        self.assertEqual(data_arg["error_kind"], "input_error")

    def test_anonymous_review_profile_blocks_anonymity_clues(self) -> None:
        inc_dir = REPO_ROOT / "examples" / "inconsistent-results"
        proc = run_cli("project", "--root", str(inc_dir), "--profile", "anonymous-review", "--format", "json")
        self.assertEqual(proc.returncode, 2)
        data = json.loads(proc.stdout)
        assert_report_contract(self, data)
        anon_blocked = [f for f in data["findings"] if f["category"] == "anonymity" and f["status"] == "BLOCKED"]
        self.assertGreaterEqual(len(anon_blocked), 2)
        self.assertNotIn("Placeholder_Person", proc.stdout)
        self.assertNotIn("synthetic.contact@example.invalid", proc.stdout)

    def test_text_format_output_works_with_chinese_path(self) -> None:
        cn_dir = self.work_dir / "建模 提交 测试"
        cn_dir.mkdir(parents=True)
        (cn_dir / "paper").mkdir()
        (cn_dir / "ai_disclosure.json").write_text(
            json.dumps(
                {
                    "used_ai": False,
                    "tools": [],
                    "scope": "none",
                    "verification_note": "Synthetic check.",
                    "statement_date": "2026-12-26",
                }
            ),
            encoding="utf-8",
        )
        proc = run_cli("project", "--root", str(cn_dir), "--profile", "minimal", "--format", "text")
        self.assertEqual(proc.returncode, 2)  # paper/submission.pdf missing
        self.assertIn("BLOCKED", proc.stdout)
        self.assertIn("no OCR", proc.stdout)

    def test_all_skipped_zero_check_never_passes(self) -> None:
        empty_dir = self.work_dir / "empty_proj"
        empty_dir.mkdir()
        profile = self.work_dir / "skip_all.json"
        profile.write_text(
            json.dumps(
                {
                    "name": "skip-all",
                    "extends": "default",
                    "consistency": {
                        "claims_file": None,
                        "paper_text_files": [],
                        "metrics_json_files": [],
                        "metrics_csv_files": [],
                        "figures_dir": None,
                        "figures_manifest": None,
                        "attachments_dir": None,
                        "attachments_manifest": None,
                        "run_manifest": None,
                    },
                }
            ),
            encoding="utf-8",
        )
        proc = run_cli("consistency", "--root", str(empty_dir), "--profile", str(profile), "--format", "json")
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        data = json.loads(proc.stdout)
        assert_report_contract(self, data)
        self.assertEqual(data["overall_status"], "UNKNOWN")

    def test_nested_profile_validation_rejects_bad_types_ranges_regex_globs_nan_and_zip_limits(self) -> None:
        cases = [
            ("empty_custom", "{}"),
            ("empty_anon_rules", json.dumps({"extends": "default", "anonymity": {"enabled": True, "rules": [], "custom_terms": []}})),
            ("bad_anon_regex", json.dumps({"extends": "default", "anonymity": {"rules": [{"id": "R1", "category": "x", "pattern": "[", "severity": "REVIEW"}]}})),
            ("bad_naming_regex", json.dumps({"extends": "default", "naming_rules": {"allowed_filename_regex": "["}})),
            ("empty_naming_regex", json.dumps({"extends": "default", "naming_rules": {"allowed_filename_regex": ""}})),
            ("abs_glob", json.dumps({"extends": "default", "anonymity": {"scan_text_globs": ["/etc/passwd"]}})),
            ("escape_glob", json.dumps({"extends": "default", "anonymity": {"scan_text_globs": ["../secret/*.txt"]}})),
            ("neg_abs_tol", json.dumps({"extends": "default", "consistency": {"abs_tolerance": -0.1}})),
            ("nan_rel_tol", '{"extends": "default", "consistency": {"rel_tolerance": NaN}}'),
            ("bool_max_pages", json.dumps({"extends": "default", "pdf": {"max_pages": True}})),
            ("min_gt_max_pages", json.dumps({"extends": "default", "pdf": {"min_pages": 10, "max_pages": 2}})),
            ("bad_match_level", json.dumps({"extends": "default", "consistency": {"python_match_level": "invalid"}})),
            ("bad_zip_entries", json.dumps({"extends": "default", "archive": {"max_entries": 0}})),
            ("bad_zip_ratio_nan", '{"extends": "default", "archive": {"max_compression_ratio": NaN}}'),
            ("bad_zip_ratio_neg", json.dumps({"extends": "default", "archive": {"max_compression_ratio": -2.0}})),
        ]
        for label, raw_json in cases:
            with self.subTest(case=label):
                p_file = self.work_dir / f"{label}.json"
                p_file.write_text(raw_json, encoding="utf-8")
                proc = run_cli("doctor", "--profile", str(p_file), "--format", "json")
                self.assertNotEqual(proc.returncode, 0, f"{label} unexpectedly passed: {proc.stdout}")
                self.assertEqual(proc.returncode, 2, f"{label} output: {proc.stdout}")
                data = json.loads(proc.stdout)
                assert_report_contract(self, data)
                self.assertEqual(data["error_kind"], "profile_error")

    def test_paper_relative_and_prefixed_paths_with_root_and_symlink_rejection(self) -> None:
        # Prefixed relative path matching README pattern must not nest root twice.
        proc_prefixed = run_cli(
            "paper",
            "--file",
            "examples/valid-project/paper/submission.pdf",
            "--root",
            "examples/valid-project",
            "--format",
            "json",
        )
        data_prefixed = json.loads(proc_prefixed.stdout)
        assert_report_contract(self, data_prefixed)
        self.assertFalse(any(f["id"] == "PDF_MISSING" for f in data_prefixed["findings"]), proc_prefixed.stdout)

        # Sibling directory sharing string prefix must be rejected.
        proj = self.work_dir / "proj"
        sibling = self.work_dir / "proj2"
        (proj / "paper").mkdir(parents=True)
        (sibling / "paper").mkdir(parents=True)
        target_pdf = proj / "paper" / "real.pdf"
        target_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
        sib_pdf = sibling / "paper" / "other.pdf"
        sib_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")

        proc_sib = run_cli("paper", "--root", str(proj), "--file", str(sib_pdf), "--format", "json")
        self.assertEqual(proc_sib.returncode, 2)
        self.assertTrue(any(f["id"] == "PATH_ESCAPE_BLOCKED" for f in json.loads(proc_sib.stdout)["findings"]))

    def test_real_file_symlink_is_rejected_for_absolute_input(self) -> None:
        proj = self.work_dir / "symlink-project"
        (proj / "paper").mkdir(parents=True)
        target_pdf = proj / "paper" / "real.pdf"
        target_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
        # Internal symlink inside root must be rejected even when passed as absolute path.
        link_pdf = proj / "paper" / "link.pdf"
        try:
            os.symlink(target_pdf, link_pdf)
        except OSError:
            self.skipTest("OS/user privilege does not allow creating symlinks in this environment")
        proc_link_abs = run_cli("paper", "--root", str(proj), "--file", str(link_pdf), "--format", "json")
        self.assertEqual(proc_link_abs.returncode, 2, proc_link_abs.stdout)
        data_link = json.loads(proc_link_abs.stdout)
        assert_report_contract(self, data_link)
        self.assertTrue(any(f["id"] == "PATH_ESCAPE_BLOCKED" for f in data_link["findings"]))

    def test_filename_email_is_redacted_in_json_and_text_reports(self) -> None:
        secret_email = "path.leak@example.invalid"
        proj = self.work_dir / f"proj_{secret_email}"
        (proj / "paper").mkdir(parents=True)
        pdf = proj / "paper" / f"{secret_email}.pdf"
        pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
        for fmt in ("json", "text"):
            proc = run_cli("paper", "--root", str(proj), "--file", f"paper/{secret_email}.pdf", "--format", fmt)
            self.assertNotIn(secret_email, proc.stdout, f"Leaked email in {fmt}: {proc.stdout}")
            self.assertNotIn(secret_email, proc.stderr, f"Leaked email in stderr: {proc.stderr}")

        # Also check project, consistency, and archive CLI outputs redact email paths/targets.
        (proj / "ai_disclosure.json").write_text(
            json.dumps(
                {
                    "used_ai": False,
                    "tools": [],
                    "scope": "none",
                    "verification_note": "Synthetic.",
                    "statement_date": "2026-12-26",
                }
            ),
            encoding="utf-8",
        )
        for args in (
            ("project", "--root", str(proj), "--format", "json"),
            ("project", "--root", str(proj), "--format", "text"),
            ("consistency", "--root", str(proj), "--format", "json"),
            ("consistency", "--root", str(proj), "--format", "text"),
        ):
            proc = run_cli(*args)
            self.assertNotIn(secret_email, proc.stdout, f"Leaked email for {args}: {proc.stdout}")

        zpath = proj / f"{secret_email}.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr(f"dir/{secret_email}.txt", "ok")
        for fmt in ("json", "text"):
            proc = run_cli("archive", "--root", str(proj), "--file", f"{secret_email}.zip", "--format", fmt)
            self.assertNotIn(secret_email, proc.stdout, f"Leaked email in archive {fmt}: {proc.stdout}")

    def test_valid_project_consistency_passes_under_simulated_python_312(self) -> None:
        valid_dir = REPO_ROOT / "examples" / "valid-project"
        code = (
            "import sys, json, pathlib; "
            f"sys.path.insert(0, {str(SKILL_DIR / 'scripts')!r}); "
            "import consistency; "
            f"prof = json.loads(pathlib.Path({str(SKILL_DIR / 'references' / 'profiles.json')!r}).read_text('utf-8'))['profiles']['default']; "
            "sys.version_info = type('VI', (), {'major': 3, 'minor': 12, 'micro': 9})(); "
            f"res = consistency.check_consistency(pathlib.Path({str(valid_dir)!r}), prof); "
            "print(json.dumps(res))"
        )
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        proc = subprocess.run(
            [sys.executable, "-B", "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        findings = json.loads(proc.stdout)
        self.assertEqual({f["status"] for f in findings}, {"PASS"}, findings)

    def test_blank_pdf_all_and_consistency_cli_do_not_pass(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "tests"))
        from test_documents import build_minimal_pdf

        proj = self.work_dir / "blank_proj"
        for sub in ("paper", "data", "code", "results", "figures"):
            (proj / sub).mkdir(parents=True)
        (proj / "paper" / "submission.pdf").write_bytes(build_minimal_pdf(["", "  "]))
        (proj / "results" / "metrics.json").write_text(json.dumps({"mae": 0.5}), encoding="utf-8")
        (proj / "ai_disclosure.json").write_text(
            json.dumps(
                {
                    "used_ai": False,
                    "tools": [],
                    "scope": "none",
                    "verification_note": "Synthetic.",
                    "statement_date": "2026-12-26",
                }
            ),
            encoding="utf-8",
        )
        (proj / "results" / "run_manifest.json").write_text("{}", encoding="utf-8")
        p_cons = run_cli("consistency", "--root", str(proj), "--format", "json")
        self.assertNotEqual(p_cons.returncode, 0, p_cons.stdout)
        d_cons = json.loads(p_cons.stdout)
        assert_report_contract(self, d_cons)
        self.assertEqual(d_cons["overall_status"], "UNKNOWN", p_cons.stdout)

        p_all = run_cli("all", "--root", str(proj), "--format", "json")
        self.assertNotEqual(p_all.returncode, 0, p_all.stdout)
        d_all = json.loads(p_all.stdout)
        assert_report_contract(self, d_all)
        self.assertIn(d_all["overall_status"], ("UNKNOWN", "BLOCKED"), p_all.stdout)

    def test_normal_directory_not_falsely_flagged_as_symlink_or_escape(self) -> None:
        normal_root = self.work_dir / "普通 目录"
        (normal_root / "paper").mkdir(parents=True)
        (normal_root / "paper" / "submission.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
        (normal_root / "ai_disclosure.json").write_text(
            json.dumps(
                {
                    "used_ai": False,
                    "tools": [],
                    "scope": "none",
                    "verification_note": "Synthetic.",
                    "statement_date": "2026-12-26",
                }
            ),
            encoding="utf-8",
        )
        proc = run_cli("project", "--root", str(normal_root), "--profile", "minimal", "--format", "json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = json.loads(proc.stdout)
        assert_report_contract(self, data)
        self.assertFalse(any(f["id"] in {"PROJECT_SYMLINK_BLOCKED", "PATH_ESCAPE_BLOCKED"} for f in data["findings"]))


if __name__ == "__main__":
    unittest.main()
