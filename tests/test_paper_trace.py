"""Exercise the actual CLI on disposable synthetic bundles."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "paper-claim-audit"
EXAMPLES = ROOT / "examples" / "paper-trace"
EXIT = {"PASS": 0, "REVIEW": 1, "BLOCKED": 2, "UNKNOWN": 3}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class PaperTrace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = self.tmp / "研究 bundle"
        self.root.mkdir()
        self.data = self.root / "counts.csv"
        self.data.write_text("run_id,arm,hits,total\nr1,A,30,50\nr1,A,34,50\nr1,B,9,10\n",
                             encoding="utf-8")
        self.paper = self.root / "paper.md"
        self.paper.write_text("# Results\n64%<!-- claim:C1 -->\n", encoding="utf-8")
        self.claim = dict(id="C1", source="trials", section="Results", value="0.64",
                          unit="%", display="64%", op="ratio", numerator="hits",
                          denominator="total", counts=[64, 100], n=2, where={"arm": "A"},
                          scope="All trials in arm A")
        self.file = dict(path="counts.csv", sha256=digest(self.data))
        self.doc = dict(version=1, run_id="r1", dependencies={"python": "3.12"},
                        files={"trials": self.file}, claims=[self.claim], figures=[])
        self.manifest = self.root / "trace.json"

    def invoke(self, expected, *extra, root=None, skill=SKILL):
        cmd = [sys.executable, "-B", str(skill / "scripts/check.py"),
               "--root", str(root or self.root), "--format", "json", *extra]
        proc = subprocess.run(cmd, cwd=self.tmp, capture_output=True, encoding="utf-8")
        self.assertEqual(proc.stderr, "")
        result = json.loads(proc.stdout)
        self.assertEqual((result["status"], proc.returncode), (expected, EXIT[expected]), result)
        self.assertNotIn(self.tmp.name, proc.stdout)
        return result

    def audit(self, expected, code=None, *extra):
        self.manifest.write_text(json.dumps(self.doc), encoding="utf-8")
        result = self.invoke(expected, *extra)
        if code:
            self.assertIn(code, [x["code"] for x in result["findings"]], result)
        return result

    def test_marker_cannot_split_quantity(self):
        self.claim.update(unit="1", display="0.64")
        text = "# Results\n0.64<!-- claim:C1 -->"
        self.paper.write_text(text + ".\n", encoding="utf-8")
        self.audit("PASS")
        for tail in ("%", " ％", "‰", "e2", "&#37;", "**%**", "3"):
            with self.subTest(tail=tail):
                self.paper.write_text(text + tail, encoding="utf-8")
                self.audit("BLOCKED", "display_mismatch")

    def test_filtered_repeated_claim(self):
        with self.paper.open("a") as f:
            f.write("Again 64%<!-- claim:C1 -->\n")
        report = self.audit("PASS")
        self.assertEqual(report["claims"][0]["lines"], [2, 3])
        self.assertEqual(report["claims"][0]["computed"], "0.64")
        self.assertEqual(report["claims"][0]["rows"], [1, 2])

    def test_denominator_is_recomputed(self):
        self.claim["counts"] = [64, 80]
        self.audit("BLOCKED", "count_mismatch")

    def test_zero_denominator(self):
        self.data.write_text("run_id,arm,hits,total\nr1,A,0,0\nr1,A,0,0\n")
        self.file["sha256"] = digest(self.data)
        self.audit("BLOCKED", "zero_denominator")

    def test_missing_external_does_not_erase_text_check(self):
        self.file["external"] = True
        report = self.audit("UNKNOWN", "external_unavailable")
        row = report["claims"][0]
        self.assertEqual((row["display_status"], row["source_status"], row["metric_status"]),
                         ("PASS", "UNKNOWN", "UNKNOWN"))
        src = self.tmp / "external"
        src.mkdir()
        shutil.copy2(self.data, src)
        self.audit("PASS", None, "--sources", str(src))
        (src / "counts.csv").write_text("changed")
        self.audit("BLOCKED", "hash_mismatch", "--sources", str(src))

    def test_text_mismatch_beats_missing_external_and_review(self):
        self.file["external"] = True
        del self.claim["scope"]
        self.paper.write_text("# Results\n164%<!-- claim:C1 -->\n")
        self.audit("BLOCKED", "display_mismatch")

    def test_review_for_unexplained_scope(self):
        self.claim["scope"] = ""
        self.audit("REVIEW", "scope_missing")

    def test_missing_local(self):
        self.file["path"] = "absent.csv"
        self.audit("BLOCKED", "file_missing")

    def test_unsafe_paths(self):
        for bad in ("../x", "C:/local.csv", "/bad.csv", "sub\\file", "//network/share"):
            with self.subTest(path=bad):
                self.file["path"] = bad
                self.audit("BLOCKED", "invalid_path")

    def test_ledger_bijection(self):
        self.doc["claims"].append(self.claim.copy())
        self.audit("BLOCKED", "duplicate_claim")
        self.doc["claims"].pop()
        self.paper.write_text("# Results\n64%<!-- claim:C2 -->\n")
        self.audit("BLOCKED", "unknown_claim")
        self.audit("BLOCKED", "unreferenced_claim")

    def test_invalid_source_rows(self):
        for data in ("run_id,arm,arm,hits,total\nr1,A,A,64,100\n",
                     "run_id,arm,hits,total\nr1,A,64,100,extra\n"):
            self.data.write_text(data)
            self.file["sha256"] = digest(self.data)
            self.audit("BLOCKED", "invalid_table")

    def test_duplicate_json_key_and_bad_encoding(self):
        for data in (b'{"version":1,"version":1}', b'\xff'):
            self.manifest.write_bytes(data)
            self.invoke("BLOCKED")

    def test_examples_and_portable_installation(self):
        copied = self.tmp / "stand alone"
        shutil.copytree(SKILL, copied)
        for name, expected in (("reproducible-paper", "PASS"), ("wrong-denominator", "BLOCKED"),
                               ("stale-figure", "BLOCKED"), ("missing-source", "UNKNOWN"),
                               ("unclear-scope", "REVIEW")):
            with self.subTest(name=name):
                root = EXAMPLES / name
                before = {p: digest(p) for p in root.rglob("*") if p.is_file()}
                result = self.invoke(expected, root=root, skill=copied)
                self.assertEqual(result, self.invoke(expected, root=root))
                self.assertEqual(before, {p: digest(p) for p in root.rglob("*") if p.is_file()})
                if name == "stale-figure":
                    self.assertIn("stale_figure", [x["code"] for x in result["findings"]])
        self.invoke("PASS", "--sources", str(EXAMPLES / "frozen-inputs"),
                    root=EXAMPLES / "missing-source", skill=copied)

    def test_missing_unit_is_a_finding(self):
        del self.claim["unit"]
        self.audit("BLOCKED", "invalid_unit")

    def test_unmarked_number_and_wrong_section(self):
        self.paper.write_text("# Results\n64%<!-- claim:C1 -->\nA second rate was 71%.\n")
        self.audit("REVIEW", "unmarked_number")
        self.claim["section"] = "Discussion"
        self.audit("BLOCKED", "section_mismatch")

    def test_malformed_reference(self):
        self.paper.write_text("# Results\n64%<!-- claim:C1 --> 77%<!-- claim: -->\n")
        self.audit("BLOCKED", "invalid_marker")

    def test_source_schema_checked_even_when_external_unavailable(self):
        self.file.update(external=True, sha256="bad")
        self.audit("BLOCKED", "invalid_digest")

    def test_foreign_run_and_filtered_row_count(self):
        self.doc["run_id"] = "unrelated"
        self.audit("BLOCKED", "run_mismatch")
        self.doc["run_id"] = "r1"
        self.claim["n"] = 3
        self.audit("BLOCKED", "sample_count")

    def test_inventory_cannot_attest_to_edited_data(self):
        self.data.write_text("changed")
        self.audit("BLOCKED", "hash_mismatch")
        result = self.invoke("PASS", "--inventory")
        self.assertEqual(result["mode"], "inventory")
        self.assertEqual(result["files"]["trials"]["sha256"], digest(self.data))
        self.assertEqual(result["claims"], [])
        self.invoke("BLOCKED")

    def test_invalid_json_duplicate_field_and_nan(self):
        for body in ('[{"run_id":"r1","run_id":"r2"}]', '[{"hits":NaN}]'):
            f = self.root / "data.json"
            f.write_text(body)
            self.file.update(path=f.name, sha256=digest(f))
            self.audit("BLOCKED", "invalid_table")

    def test_conditional_mean_and_units(self):
        self.claim.update(op="mean", column="elapsed", unit="ms", value="2", display="2 ms", n=2)
        for key in ("counts", "numerator", "denominator"):
            del self.claim[key]
        self.paper.write_text("# Results\n2 ms<!-- claim:C1 -->")
        self.data.write_text("run_id,arm,elapsed,unit\nr1,A,0,ms\nr1,A,,ms\nr1,A,4,ms\n")
        self.file["sha256"] = digest(self.data)
        self.audit("BLOCKED", "missing_value")
        self.claim["missing"] = "exclude"
        result = self.audit("PASS")["claims"][0]
        self.assertEqual(result["excluded"], [2])
        self.assertEqual(result["rows"], [1, 3])
        self.data.write_text(self.data.read_text().replace(",4,ms", ",4,s"))
        self.file["sha256"] = digest(self.data)
        self.audit("BLOCKED", "unit_mismatch")

    def test_exact_rounding_and_percent_scaling(self):
        self.data.write_text("run_id,arm,hits,total\nr1,A,1,8\n")
        self.file["sha256"] = digest(self.data)
        self.claim.update(n=1, counts=[1, 8], value="0.125", display="12%")
        self.paper.write_text("# Results\n12%<!-- claim:C1 -->")
        self.audit("PASS")
        self.claim["display"] = "13%"
        self.paper.write_text("# Results\n13%<!-- claim:C1 -->")
        self.audit("BLOCKED", "value_display_mismatch")

    def test_double_rounding_is_caught(self):
        self.data.write_text("run_id,arm,hits,total\nr1,A,1251,10000\n")
        self.file["sha256"] = digest(self.data)
        self.claim.update(n=1, counts=[1251, 10000], value="0.125", display="12%", precision=3)
        self.paper.write_text("# Results\n12%<!-- claim:C1 -->")
        self.audit("BLOCKED", "display_rounding")

    def test_sum_value_and_bad_quantile(self):
        self.claim = dict(id="C1", source="trials", op="sum", n=2, value="10",
                          column="x", unit="1", display="10", scope="Both rows", section="Results")
        self.doc["claims"] = [self.claim]
        self.paper.write_text("# Results\n10<!-- claim:C1 -->")
        self.data.write_text("run_id,x,unit\nr1,4,1\nr1,6,1\n")
        self.file["sha256"] = digest(self.data)
        self.audit("PASS")
        self.claim.update(op="value")
        self.audit("BLOCKED", "ambiguous_value")
        self.claim.update(op="quantile", q="1.01")
        self.audit("BLOCKED", "invalid_quantile")

    def test_figure_tracks_script_and_markdown(self):
        demo = self.root / "demo"
        shutil.copytree(EXAMPLES / "reproducible-paper", demo)
        paper = demo / "paper.md"
        paper.write_text(paper.read_text(encoding="utf-8").replace("response.svg", "other.svg"))
        report = self.invoke("BLOCKED", root=demo)
        self.assertEqual(report["findings"][0]["code"], "figure_link_mismatch")
        script = demo / "plot.py"
        script.write_text("raise AssertionError('do not execute source files')")
        doc = json.loads((demo / "trace.json").read_text())
        doc["files"]["plot"]["sha256"] = digest(script)
        (demo / "trace.json").write_text(json.dumps(doc))
        reasons = self.invoke("BLOCKED", root=demo)["findings"]
        self.assertIn("stale_figure", {r["code"] for r in reasons})

    def test_marker_inside_fenced_code_is_not_a_claim(self):
        self.paper.write_text("# Results\n~~~\n64%<!-- claim:C1 -->\n~~~\n")
        self.audit("BLOCKED", "unreferenced_claim")

    def test_mixed_counts_cannot_be_negative(self):
        self.data.write_text("run_id,arm,hits,total\nr1,A,-1,50\nr1,A,65,50\n")
        self.file["sha256"] = digest(self.data)
        self.audit("BLOCKED", "invalid_counts")

    def test_alias_cannot_silently_change_numeric_comparison(self):
        self.claim["where"] = {"arm": "B"}
        self.claim.update(n=1, counts=[9, 10])
        self.audit("BLOCKED", "metric_mismatch")

    def test_demos_locate_affected_section_and_give_next_step(self):
        report = self.invoke("BLOCKED", root=EXAMPLES / "stale-figure")
        figure = report["figures"][0]
        self.assertEqual(figure["locations"], [{"line": 7, "section": "Results"}])
        self.assertEqual(figure["changed"], ["counts"])
        self.assertIn("Rebuild", report["findings"][0]["action"])
        report = self.invoke("BLOCKED", root=EXAMPLES / "duplicate-claim")
        self.assertEqual(report["findings"][0]["subject"], "C1")
        self.assertIn("ID", report["findings"][0]["action"])

    def test_actual_source_drift_reaches_figure(self):
        demo = self.root / "demo"
        shutil.copytree(EXAMPLES / "reproducible-paper", demo)
        with (demo / "counts.csv").open("a") as stream:
            stream.write("pilot-01,A,0,1,1\n")
        report = self.invoke("BLOCKED", root=demo)
        self.assertIn("stale_figure", {f["code"] for f in report["findings"]})
        self.assertEqual(report["figures"][0]["changed"], ["counts"])

    def test_missing_source_keeps_local_coverage(self):
        report = self.invoke("UNKNOWN", root=EXAMPLES / "missing-source")
        self.assertEqual(report["summary"]["source"], 1)
        self.assertEqual(report["summary"]["display"], 2)
        self.assertEqual(report["summary"]["metric"], 1)
        self.assertEqual(report["claims"][0]["section"], "Results")
        self.assertTrue(report["claims"][0]["external"])
        self.assertFalse(report["claims"][1]["external"])
