"""Unit tests for metric consistency, asset completeness, duplicates, and run staleness."""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "modeling-submission-check" / "scripts"
PROFILES_PATH = REPO_ROOT / "skills" / "modeling-submission-check" / "references" / "profiles.json"
TMP_BASE = REPO_ROOT / ".test-tmp"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import consistency  # noqa: E402


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ConsistencyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = TMP_BASE / f"cons_{self._testMethodName}"
        self.root.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.profile = json.loads(PROFILES_PATH.read_text(encoding="utf-8"))["profiles"]["default"]
        for sub in ("paper", "data", "code", "results", "figures", "attachments"):
            (self.root / sub).mkdir(parents=True, exist_ok=True)

    def _seed_consistent_project(self) -> None:
        data_file = self.root / "data" / "input.csv"
        data_file.write_text("x,y\n1,2\n2,4\n", encoding="utf-8")
        code_file = self.root / "code" / "model.py"
        code_file.write_text("print('synthetic')\n", encoding="utf-8")
        metrics_file = self.root / "results" / "metrics.json"
        metrics_file.write_text(json.dumps({"mae": 0.125, "model": {"rmse": 0.25}}), encoding="utf-8")
        csv_file = self.root / "results" / "summary.csv"
        csv_file.write_text("metric,value\nmae,0.125\nmodel.rmse,0.25\n", encoding="utf-8")
        claims_file = self.root / "paper" / "claims.json"
        claims_file.write_text(
            json.dumps({"metrics": {"mae": 0.125, "model.rmse": 0.25}}),
            encoding="utf-8",
        )
        fig_file = self.root / "figures" / "fig1.svg"
        fig_file.write_text("<svg xmlns='http://www.w3.org/2000/svg'><rect width='10' height='10'/></svg>", encoding="utf-8")
        (self.root / "figures" / "manifest.json").write_text(
            json.dumps({"items": [{"path": "figures/fig1.svg", "label": "Figure 1"}]}),
            encoding="utf-8",
        )
        att_file = self.root / "attachments" / "appendix.txt"
        att_file.write_text("Synthetic appendix notes.\n", encoding="utf-8")
        (self.root / "attachments" / "manifest.json").write_text(
            json.dumps({"items": [{"path": "attachments/appendix.txt", "label": "Appendix A"}]}),
            encoding="utf-8",
        )
        py_minor = f"{sys.version_info.major}.{sys.version_info.minor}"
        manifest = {
            "runtime": {"python": py_minor},
            "inputs": {"data/input.csv": sha256_of(data_file)},
            "code": {"code/model.py": sha256_of(code_file)},
            "outputs": {
                "results/metrics.json": sha256_of(metrics_file),
                "results/summary.csv": sha256_of(csv_file),
            },
        }
        (self.root / "results" / "run_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    def test_absolute_input_checks_links_before_resolving_the_target(self) -> None:
        import check

        self._seed_consistent_project()
        target = (self.root / "paper" / "claims.json").absolute()
        for kind in ("is_symlink", "is_junction"):
            with self.subTest(kind=kind), mock.patch.object(Path, kind, lambda p: p == target):
                with self.assertRaises(check._InputError) as raised:
                    check._resolve_file_with_optional_root(str(target), self.root, "PDF")
                self.assertEqual(raised.exception.finding_id, "PATH_ESCAPE_BLOCKED")

    def test_duplicate_result_keys_cannot_silently_overwrite_values(self) -> None:
        self._seed_consistent_project()
        (self.root / "results" / "metrics.json").write_text('{"mae": 9, "mae": 0.125}', encoding="utf-8")
        (self.root / "results" / "summary.csv").write_text("metric,value\nmae,9\nmae,0.125\n", encoding="utf-8")
        findings = consistency.check_consistency(self.root, self.profile)
        blocked = {f["id"] for f in findings if f["status"] == "BLOCKED"}
        self.assertTrue({"METRICS_JSON_INVALID", "METRICS_CSV_INVALID"} <= blocked)

    def test_spaced_headers_work_for_long_and_wide_tables(self) -> None:
        target = self.root / "results/summary.csv"
        for content, expected in [
            (" metric, value \nmae, 0.92\n", {"mae": 0.92}),
            (" mae , rmse \n0.92,0.5\n", {"mae": 0.92, "rmse": 0.5}),
            (" split , mae \ntrain,0.1\ntest,0.2\n", {"train.mae": 0.1, "test.mae": 0.2}),
        ]:
            with self.subTest(content=content):
                target.write_text(content, encoding="utf-8-sig")
                self.assertEqual(consistency._parse_metrics_csv(target), (expected, None))

    def test_ambiguous_csv_cannot_hide_conflicting_evidence(self) -> None:
        self._seed_consistent_project()
        for source in [
            "split,mae\nmodel,0.9\nmodel,0.125\n",
            "metric,value\nmae,0.125,0.9\n",
            "metric,value, VALUE\nmae,0.9,0.125\n",
            "split,mae\ntrain,0.9\ntrain\n",
            "split,mae\n,0.9\ntrain,0.125\n",
        ]:
            with self.subTest(source=source):
                (self.root / "results/summary.csv").write_text(source, encoding="utf-8")
                found = consistency.check_consistency(self.root, self.profile)
                self.assertIn("METRICS_CSV_INVALID", [x["id"] for x in found if x["status"] == "BLOCKED"])

    def test_consistent_project_passes(self) -> None:
        self._seed_consistent_project()
        findings = consistency.check_consistency(self.root, self.profile)
        self.assertEqual({f["status"] for f in findings}, {"PASS"})

    def test_metric_mismatch_against_json_and_csv_is_blocked(self) -> None:
        self._seed_consistent_project()
        (self.root / "paper" / "claims.json").write_text(
            json.dumps({"metrics": {"mae": 0.999, "model.rmse": 0.25}}),
            encoding="utf-8",
        )
        findings = consistency.check_consistency(self.root, self.profile)
        blocked_ids = [f["id"] for f in findings if f["status"] == "BLOCKED"]
        self.assertIn("METRIC_MISMATCH_JSON", blocked_ids)
        self.assertIn("METRIC_MISMATCH_CSV", blocked_ids)

    def test_missing_metric_key_in_results_is_blocked(self) -> None:
        self._seed_consistent_project()
        (self.root / "paper" / "claims.json").write_text(
            json.dumps({"metrics": {"mae": 0.125, "nonexistent_metric": 1.0}}),
            encoding="utf-8",
        )
        findings = consistency.check_consistency(self.root, self.profile)
        self.assertTrue(any(f["id"] == "METRIC_KEY_MISSING" and f["status"] == "BLOCKED" for f in findings))

    def test_missing_and_duplicate_figures_detected(self) -> None:
        self._seed_consistent_project()
        dup_bytes = (self.root / "figures" / "fig1.svg").read_bytes()
        (self.root / "figures" / "fig1_copy.svg").write_bytes(dup_bytes)
        (self.root / "figures" / "manifest.json").write_text(
            json.dumps(
                {
                    "items": [
                        {"path": "figures/fig1.svg"},
                        {"path": "figures/fig1_copy.svg"},
                        {"path": "figures/fig_missing.svg"},
                    ]
                }
            ),
            encoding="utf-8",
        )
        findings = consistency.check_consistency(self.root, self.profile)
        self.assertTrue(any(f["id"] == "ASSET_MISSING" and f["status"] == "BLOCKED" for f in findings))
        self.assertTrue(any(f["id"] == "ASSET_DUPLICATE" and f["status"] == "REVIEW" for f in findings))

    def test_manifest_path_traversal_is_blocked(self) -> None:
        self._seed_consistent_project()
        outside_file = self.root.parent / "outside_secret.txt"
        outside_file.write_text("do not read", encoding="utf-8")
        self.addCleanup(lambda: outside_file.unlink(missing_ok=True))
        (self.root / "attachments" / "manifest.json").write_text(
            json.dumps({"items": [{"path": "../outside_secret.txt"}]}),
            encoding="utf-8",
        )
        findings = consistency.check_consistency(self.root, self.profile)
        self.assertTrue(any(f["id"] == "PATH_ESCAPE_BLOCKED" and f["status"] == "BLOCKED" for f in findings))

    def test_stale_input_digest_and_runtime_drift_detected(self) -> None:
        self._seed_consistent_project()
        (self.root / "data" / "input.csv").write_text("x,y\n1,99\n", encoding="utf-8")
        manifest_path = self.root / "results" / "run_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["runtime"]["python"] = "3.11"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        findings = consistency.check_consistency(self.root, self.profile)
        self.assertTrue(any(f["id"] == "INPUT_DIGEST_MISMATCH" and f["status"] == "BLOCKED" for f in findings))
        self.assertTrue(any(f["id"] == "RUNTIME_VERSION_DRIFT" and f["status"] == "REVIEW" for f in findings))

    def test_json_csv_cross_format_mismatch_and_inline_paper_md_claim(self) -> None:
        self._seed_consistent_project()
        (self.root / "results" / "summary.csv").write_text("metric,value\nmae,0.777\nmodel.rmse,0.25\n", encoding="utf-8")
        (self.root / "paper" / "paper.md").write_text("Our model obtains mae = 0.555 on holdout.\n", encoding="utf-8")
        findings = consistency.check_consistency(self.root, self.profile)
        blocked_ids = {f["id"] for f in findings if f["status"] == "BLOCKED"}
        self.assertIn("RESULTS_CROSS_FORMAT_MISMATCH", blocked_ids)
        self.assertIn("METRIC_MISMATCH_JSON", blocked_ids)
        self.assertIn("METRIC_MISMATCH_CSV", blocked_ids)

    def test_orphan_asset_is_flagged_for_review(self) -> None:
        self._seed_consistent_project()
        (self.root / "figures" / "unlisted_extra.svg").write_text("<svg/>", encoding="utf-8")
        findings = consistency.check_consistency(self.root, self.profile)
        self.assertTrue(any(f["id"] == "ASSET_UNREFERENCED" and f["status"] == "REVIEW" for f in findings))

    def test_missing_or_empty_asset_manifests_do_not_miss_unlisted_files_or_pass(self) -> None:
        self._seed_consistent_project()
        (self.root / "figures" / "manifest.json").unlink()
        (self.root / "attachments" / "manifest.json").write_text(json.dumps({"items": []}), encoding="utf-8")
        findings = consistency.check_consistency(self.root, self.profile)
        unreferenced_locs = {f["location"] for f in findings if f["id"] == "ASSET_UNREFERENCED" and f["status"] == "REVIEW"}
        self.assertIn("figures/fig1.svg", unreferenced_locs)
        self.assertIn("attachments/appendix.txt", unreferenced_locs)

        # Empty manifest + empty directory must be SKIPPED, never PASS.
        (self.root / "attachments" / "appendix.txt").unlink()
        findings_empty = consistency.check_consistency(self.root, self.profile)
        att_group = [f for f in findings_empty if f["id"] == "ASSET_GROUP_ATTACHMENTS"]
        self.assertEqual([f["status"] for f in att_group], ["SKIPPED"])

    def test_blank_or_whitespace_paper_text_without_claims_is_unknown(self) -> None:
        self._seed_consistent_project()
        (self.root / "paper" / "claims.json").unlink()
        for bad_text in ("", "   \n\t  "):
            findings = consistency.check_consistency(self.root, self.profile, paper_text=bad_text)
            self.assertTrue(
                any(f["id"] == "CONSISTENCY_PAPER_SOURCE_UNKNOWN" and f["status"] == "UNKNOWN" for f in findings),
                f"Expected UNKNOWN for paper_text={bad_text!r}, got {findings}",
            )
            self.assertFalse(any(f["id"] == "METRIC_CONSISTENCY" and f["status"] == "PASS" for f in findings))

    def test_duplicate_inline_metric_contradictions_are_caught(self) -> None:
        self._seed_consistent_project()
        (self.root / "paper" / "claims.json").unlink()
        text = "Abstract reports mae = 0.125 cleanly. Later section mistakenly says mae = 0.999."
        findings = consistency.check_consistency(self.root, self.profile, paper_text=text)
        blocked_ids = {f["id"] for f in findings if f["status"] == "BLOCKED"}
        self.assertIn("METRIC_MISMATCH_JSON", blocked_ids)
        self.assertIn("METRIC_MISMATCH_CSV", blocked_ids)
        self.assertIn("METRIC_CLAIM_CONFLICT", blocked_ids)

    def test_invalid_non_numeric_and_nan_claims_are_blocked(self) -> None:
        self._seed_consistent_project()
        (self.root / "paper" / "claims.json").write_text(
            json.dumps({"metrics": {"mae": "not-a-number", "model.rmse": True}}),
            encoding="utf-8",
        )
        findings = consistency.check_consistency(self.root, self.profile)
        blocked_ids = {f["id"] for f in findings if f["status"] == "BLOCKED"}
        self.assertTrue({"CLAIMS_FILE_INVALID", "METRIC_INVALID_VALUE"} & blocked_ids, findings)
        self.assertFalse(any(f["id"] == "METRIC_CONSISTENCY" and f["status"] == "PASS" for f in findings))

        (self.root / "paper" / "claims.json").write_text('{"metrics": {"mae": NaN}}', encoding="utf-8")
        findings_nan = consistency.check_consistency(self.root, self.profile)
        self.assertTrue(any(f["status"] == "BLOCKED" for f in findings_nan), findings_nan)

        (self.root / "paper" / "claims.json").write_text(json.dumps({"metrics": "bad"}), encoding="utf-8")
        findings_bad_obj = consistency.check_consistency(self.root, self.profile)
        self.assertTrue(any(f["id"] == "CLAIMS_FILE_INVALID" and f["status"] == "BLOCKED" for f in findings_bad_obj))

    def test_empty_run_manifest_is_not_pass(self) -> None:
        self._seed_consistent_project()
        (self.root / "results" / "run_manifest.json").write_text("{}", encoding="utf-8")
        findings = consistency.check_consistency(self.root, self.profile)
        self.assertFalse(any(f["id"] == "RUN_MANIFEST_FRESH" and f["status"] == "PASS" for f in findings))

    def test_python_version_drift_is_configurable_and_accepts_major_pin(self) -> None:
        self._seed_consistent_project()
        manifest_path = self.root / "results" / "run_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["runtime"]["python"] = "3.13"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        fake_312 = (3, 12, 8, "final", 0)
        with mock.patch.object(sys, "version_info", type("VI", (), {"major": 3, "minor": 12, "micro": 8})()):
            minor_findings = consistency.check_consistency(self.root, self.profile)
            self.assertTrue(any(f["id"] == "RUNTIME_VERSION_DRIFT" and f["status"] == "REVIEW" for f in minor_findings))

            major_profile = json.loads(json.dumps(self.profile))
            major_profile["consistency"]["python_match_level"] = "major"
            major_findings = consistency.check_consistency(self.root, major_profile)
            self.assertFalse(any(f["id"] == "RUNTIME_VERSION_DRIFT" for f in major_findings))
            self.assertEqual({f["status"] for f in major_findings}, {"PASS"})

            manifest["runtime"]["python"] = "3"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            pin_findings = consistency.check_consistency(self.root, self.profile)
            self.assertFalse(any(f["id"] == "RUNTIME_VERSION_DRIFT" for f in pin_findings))
            self.assertEqual({f["status"] for f in pin_findings}, {"PASS"})
        _ = fake_312


if __name__ == "__main__":
    unittest.main()
