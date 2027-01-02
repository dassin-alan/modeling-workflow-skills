"""Paper Trace. Read a marked manuscript and its frozen experiment ledger."""
from __future__ import annotations

import argparse
from html import unescape
import unicodedata
import json
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True

from files import DIGEST, EXIT, RANK, Issue, identifier, parse_json, read, relative, require, sha, text
from metrics import compute, table, verify_display

MARK = re.compile(r"<!--\s*claim:([A-Za-z0-9_.-]+)\s*-->")
IMAGE = re.compile(r"!\[([^\]]+)\]\(([^)]+)\)")


ACTIONS = {
    "count_mismatch": "Compare the selected rows and the denominator with the stated population.",
    "zero_denominator": "Report the rate as undefined or supply observations with a positive total.",
    "duplicate_claim": "Give distinct claims unique IDs. Reuse a marker for repeated mentions.",
    "scope_missing": "Describe the population, exclusions and measurement conditions.",
    "unmarked_number": "Check whether the number needs a trace entry and a claim marker.",
    "stale_figure": "Rebuild the chart from reviewed inputs and record new build digests.",
    "external_unavailable": "Provide the frozen source directory with --sources and run again.",
    "hash_mismatch": "Restore the frozen bytes or review and freeze a new run.",
    "metric_mismatch": "Compare the recomputed statistic, filter, units and declared precision.",
    "display_mismatch": "Check both sides of the marker. Place the unit inside the declared display.",
    "section_mismatch": "Check the nearest heading of each mention against the declared section.",
    "run_mismatch": "Use the selected rows from the frozen run.",
    "sample_count": "Check the retained and excluded rows against the declared sample count.",
}


def references(paper, displays):
    """Scan the documented Markdown subset, ignoring fenced examples."""
    markers, images = {}, {}
    unmarked = []
    fence = None
    section = ""
    for line_no, line in enumerate(paper.splitlines(), 1):
        opening = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if fence:
            if opening and opening[1].startswith(fence) and not line[opening.end():].strip():
                fence = None
            continue
        if opening:
            fence = opening[1]
            continue
        heading = re.match(r"^#{1,6}\s+(.+)", line)
        if heading:
            section = heading[1].strip()
        require(not re.search(r"<!--\s*claim:", MARK.sub("", line)), "invalid_marker")
        remaining = list(line)
        for match in MARK.finditer(line):
            markers.setdefault(identifier(match[1]), []).append((line_no, section, line[:match.start()], line[match.end():]))
            shown = displays.get(match[1])
            start = match.start()
            if text(shown) and line[:start].endswith(shown):
                start -= len(shown)
            remaining[start:match.end()] = " " * (match.end() - start)
        prose = IMAGE.sub("", "".join(remaining))
        if not heading and re.search(r"(?<![\w.])[+-]?\d+(?:\.\d+)?%?(?!\w)", prose):
            unmarked.append(line_no)
        for match in IMAGE.finditer(line):
            images.setdefault(match[1], []).append((match[2], line_no, section))
    require(not fence, "unclosed_fence")
    return markers, images, unmarked


def check_display(claim, refs):
    require(refs, "unreferenced_claim")
    verify_display(claim)
    shown = claim["display"]
    suffix = re.compile(r"(?<![A-Za-z0-9_.+,\-−])" + re.escape(shown) + r"$")
    for _, heading, prefix, tail in refs:
        # A claim comment is invisible. Never let it divide a number or a unit.
        after = unicodedata.normalize("NFKC", unescape(tail))
        after = re.sub(r"^(?:[\s*_~\\\u200b\ufeff]|<!--.*?-->|</?[a-zA-Z][^>]*>)*", "", after)
        require(not re.match(r"[%‰‱\d]|[.,]\d|[eE][+−-]?\d|×\s*10|[–−-]\s*\d", after),
                "display_mismatch")
        require(not re.match(r"[A-Za-zµ°]", tail), "display_mismatch")
        require(text(claim.get("section")) and heading == claim["section"], "section_mismatch")
        require(suffix.search(prefix), "display_mismatch")


class Audit:
    def __init__(self, root, sources, inventory):
        self.root, self.sources, self.inventory = root, sources, inventory
        self.files = {}
        self.tables = {}
        self.report = dict(status="PASS", findings=[], files={}, claims=[], figures=[])

    def finding(self, code, subject=None, status="BLOCKED"):
        action = ACTIONS.get(code, "Check the named record and its inputs against the format guide.")
        self.report["findings"].append(dict(code=code, subject=subject, status=status, action=action))
        self.report["status"] = max(self.report["status"], status, key=RANK.get)
        return status

    def load_files(self, files):
        require(isinstance(files, dict) and files, "invalid_files")
        paths = set()
        for key, info in files.items():
            identifier(key)
            require(isinstance(info, dict), "invalid_file")
            name = relative(info.get("path"))
            external = info.get("external", False)
            require(type(external) is bool, "invalid_external")
            require((external, name.casefold()) not in paths, "duplicate_file")
            paths.add((external, name.casefold()))
            entry = self.report["files"][key] = {"external": external}
            try:
                expected = info.get("sha256")
                if not self.inventory:
                    require(text(expected) and DIGEST.fullmatch(expected), "invalid_digest")
                raw = read(self.sources if external else self.root, name, external)
                entry["sha256"] = sha(raw)
                if not self.inventory:
                    require(entry["sha256"] == expected, "hash_mismatch")
                entry["status"] = "PASS"
            except Issue as exc:
                entry["status"] = self.finding(exc.code, key, exc.status)
        self.files = files

    def source_table(self, key):
        if key not in self.tables:
            info = self.files[key]
            external = info.get("external", False)
            raw = read(self.sources if external else self.root, info["path"], external)
            require(sha(raw) == info["sha256"], "hash_mismatch")
            try:
                data = raw.decode("utf-8-sig")
            except UnicodeError:
                raise Issue("invalid_table") from None
            self.tables[key] = table(data, Path(info["path"]).suffix.lower())
        return self.tables[key]

    def claim(self, claim, key, refs):
        source = identifier(claim.get("source"))
        require(source in self.files, "unknown_source")
        source_status = self.report["files"][source]["status"]
        result = dict(id=key, source=source, external=self.files[source].get("external", False),
                      section=claim.get("section"), lines=[r[0] for r in refs],
                      source_status=source_status, metric_status="UNKNOWN")
        self.report["claims"].append(result)
        try:
            check_display(claim, refs)
            result["display_status"] = "PASS"
        except Issue as exc:
            result["display_status"] = self.finding(exc.code, key)
        if not text(claim.get("scope")):
            self.finding("scope_missing", key, "REVIEW")
        if source_status == "PASS":
            try:
                require(text(claim.get("unit")), "invalid_unit")
                compute(self.source_table(source), claim, self.report["run_id"], result)
                result["metric_status"] = "PASS"
            except Issue as exc:
                result["metric_status"] = self.finding(exc.code, key, exc.status)

    def figure(self, fig, key, links):
        asset = identifier(fig.get("artifact"))
        script = identifier(fig.get("script"))
        inputs = fig.get("inputs")
        built = fig.get("built_from")
        require(isinstance(inputs, list) and inputs and isinstance(built, dict), "invalid_figure")
        deps = [script] + [identifier(i) for i in inputs]
        require(len(set(deps + [asset])) == len(deps) + 1 and set(deps) == built.keys(),
                "invalid_figure")
        require(all(i in self.files for i in deps + [asset]), "unknown_source")
        states = [self.report["files"][i]["status"] for i in deps + [asset]]
        if not links or {link[0] for link in links} != {self.files[asset]["path"]}:
            states.append(self.finding("figure_link_mismatch", key))
        changed = [i for i in deps if built[i] != self.files[i].get("sha256")
                   or built[i] != self.report["files"][i].get("sha256", built[i])]
        if changed:
            states.append(self.finding("stale_figure", key))
        locations = [dict(line=line, section=section) for _, line, section in links]
        self.report["figures"].append(dict(id=key, status=max(states, key=RANK.get),
                                           locations=locations, changed=changed))

    def audit(self):
        doc = parse_json(read(self.root, "trace.json").decode("utf-8-sig"))
        require(isinstance(doc, dict) and type(doc.get("version")) is int
                and doc["version"] == 1, "invalid_version")
        self.report["run_id"] = identifier(doc.get("run_id"))
        deps = doc.get("dependencies")
        require(isinstance(deps, dict) and deps and all(text(k) and text(v) for k, v in deps.items()),
                "invalid_dependencies")
        self.load_files(doc.get("files"))
        if self.inventory:
            return
        claims = doc.get("claims")
        require(isinstance(claims, list) and claims, "invalid_ledger")
        displays = {}
        for claim in claims:
            require(isinstance(claim, dict), "invalid_record")
            key = identifier(claim.get("id"))
            if key in displays:
                self.finding("duplicate_claim", key)
                return
            displays[key] = claim.get("display")
        refs, links, unmarked = references(read(self.root, "paper.md").decode("utf-8-sig"), displays)
        for line in unmarked:
            self.finding("unmarked_number", f"line {line}", "REVIEW")
        for kind, records, mapping, check in (
            ("claim", doc.get("claims"), refs, self.claim),
            ("figure", doc.get("figures", []), links, self.figure),
        ):
            require(isinstance(records, list) and (records or kind == "figure"), "invalid_ledger")
            seen = set()
            for record in records:
                require(isinstance(record, dict), "invalid_record")
                key = identifier(record.get("id"))
                require(key not in seen, "duplicate_" + kind)
                seen.add(key)
                check(record, key, mapping.get(key, []))
            for key in sorted(mapping.keys() - seen):
                self.finding("unknown_" + kind, key if kind == "claim" else None)

    def run(self):
        self.report["mode"] = "inventory" if self.inventory else "audit"
        try:
            self.audit()
        except Issue as exc:
            self.finding(exc.code, status=exc.status)
        except (ValueError, RecursionError):
            self.finding("invalid_input")
        rows = self.report["claims"]
        self.report["summary"] = {
            "claims": len(rows),
            "references": sum(len(r["lines"]) for r in rows),
            **{part: sum(r[part + "_status"] == "PASS" for r in rows)
               for part in ("display", "source", "metric")},
        }
        return self.report


def emit(report):
    print(report["mode"], report["status"], report.get("run_id", ""))
    if report["mode"] == "inventory":
        for key, entry in report["files"].items():
            print(key, entry.get("sha256", entry["status"]))
    else:
        summary = report["summary"]
        print(f"{summary['claims']} claims, {summary['references']} references")
        for part in ("display", "source", "metric"):
            print(f"{part} verified {summary[part]}/{summary['claims']}")
        for row in report["claims"]:
            print(row["id"], row["section"], "lines", row["lines"],
                  "external" if row["external"] else "local", row["source"],
                  "rows", row.get("rows", []), "computed", row.get("computed", "unknown"))
            if "counts" in row:
                print("  source counts", row["counts"], "declared", row.get("declared_counts"))
        for fig in report["figures"]:
            print(fig["id"], fig["status"], fig["locations"], "changed", fig["changed"])
    for issue in report["findings"]:
        print(issue["status"], issue["code"], issue["subject"] or "-", issue["action"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="Directory with trace.json and paper.md")
    parser.add_argument("--sources", type=Path, help="Directory for explicitly external files")
    parser.add_argument("--inventory", action="store_true", help="Only print current file digests")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args()
    report = Audit(args.root.resolve(), args.sources.resolve() if args.sources else None,
                   args.inventory).run()
    if args.format == "json":
        print(json.dumps(report, sort_keys=True, allow_nan=False))
    else:
        emit(report)
    return EXIT[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
