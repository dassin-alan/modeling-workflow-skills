"""Read-only consistency checks: metrics vs claims, assets/duplicates, and run staleness."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")


def _finding(
    finding_id: str,
    category: str,
    status: str,
    message: str,
    location: str | None = None,
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": finding_id,
        "category": category,
        "status": status,
        "message": message,
        "location": location,
        "evidence": evidence or {},
    }


def safe_resolve_within(root: Path, raw_rel_path: str) -> tuple[Path | None, str | None]:
    """Resolve a relative path strictly inside root without following escaping symlinks.

    Returns (resolved_path, error_message). If error_message is not None, caller must not read.
    """
    if not isinstance(raw_rel_path, str) or not raw_rel_path.strip():
        return None, "Empty or non-string relative path."
    if "\x00" in raw_rel_path:
        return None, "Path contains NUL byte."
    normalized_str = raw_rel_path.replace("\\", "/")
    if normalized_str.startswith("/") or _DRIVE_PREFIX_RE.match(normalized_str):
        return None, "Absolute paths are not permitted inside project manifests."

    parts = [p for p in normalized_str.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None, "Parent directory traversal ('..') is not permitted."
    if not parts:
        return None, "Path resolves to root directory instead of a file."

    root_resolved = root.resolve(strict=False)
    current = root_resolved
    for part in parts:
        current = current / part
        try:
            if current.is_symlink() or current.is_junction():
                return None, "Symlink traversal is not permitted inside project root."
        except OSError:
            return None, "Unable to inspect path safety."

    resolved = current.resolve(strict=False)
    try:
        resolved.relative_to(root_resolved)
    except ValueError:
        return None, "Resolved path escapes project root."
    return resolved, None


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Repeated JSON keys")
    return result


def _load_json(path: Path) -> tuple[Any | None, str | None]:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_object), None
    except (OSError, ValueError, RecursionError) as exc:
        return None, type(exc).__name__


def _flatten_numeric(obj: Any, prefix: str = "") -> dict[str, float]:
    out: dict[str, float] = {}
    if not isinstance(obj, dict) or not obj:
        raise ValueError("Expected a nonempty mapping")
    for key, value in obj.items():
        full_key = f"{prefix}.{key}" if prefix else key
        if not key.strip():
            raise ValueError("Empty metric key")
        if isinstance(value, dict):
            entries = _flatten_numeric(value, full_key)
        elif type(value) in (int, float) and math.isfinite(value):
            entries = {full_key: float(value)}
        else:
            raise ValueError("Expected a finite number")
        if out.keys() & entries.keys():
            raise ValueError("Duplicate metric")
        out.update(entries)
    return out


def _parse_metrics_csv(path: Path) -> tuple[dict[str, float] | None, str | None]:
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            if not reader.fieldnames:
                return None, "CSV has no header row."
            fields = [f.strip() for f in reader.fieldnames if f is not None]
            lowered = {f.casefold(): f for f in fields}
            if len(lowered) != len(fields):
                return None, "Duplicate columns."
            if not all(fields):
                return None, "Empty column name."
            # DictReader otherwise keeps the untrimmed labels as row keys.
            reader.fieldnames = fields
            rows = list(reader)
            if not rows or any(None in row or None in row.values() for row in rows):
                return None, "Missing rows or inconsistent column count."
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        return None, str(exc)

    metrics: dict[str, float] = {}
    key_col = next((lowered[k] for k in ("metric", "name", "key") if k in lowered), None)
    val_col = next((lowered[k] for k in ("value", "val", "score") if k in lowered), None)

    if key_col and val_col:
        for row in rows:
            raw_key = (row.get(key_col) or "").strip()
            raw_val = (row.get(val_col) or "").strip()
            if not raw_key or not raw_val or raw_key in metrics:
                return None, "Empty or duplicate metric."
            try:
                metrics[raw_key] = float(raw_val)
            except ValueError:
                return None, "Expected a numeric value."
        return metrics, None

    if len(rows) == 1:
        row = rows[0]
        for col in fields:
            raw_val = (row.get(col) or "").strip()
            if not raw_val:
                continue
            try:
                metrics[col] = float(raw_val)
            except ValueError:
                continue
        return metrics, None

    id_col = fields[0]
    seen_ids: set[str] = set()
    for row in rows:
        row_id = (row.get(id_col) or "").strip()
        if not row_id or row_id in seen_ids:
            return None, "Empty or duplicate row identifier."
        seen_ids.add(row_id)
        for col in fields[1:]:
            raw_val = (row.get(col) or "").strip()
            if not raw_val:
                continue
            try:
                metric = f"{row_id}.{col}"
                if metric in metrics:
                    return None, "Ambiguous metric path."
                metrics[metric] = float(raw_val)
            except ValueError:
                continue
    return metrics, None


def _values_match(expected: float, actual: float, abs_tol: float, rel_tol: float) -> bool:
    if not (math.isfinite(expected) and math.isfinite(actual)):
        return False
    return abs(expected - actual) <= max(abs_tol, rel_tol * max(abs(expected), abs(actual)))


def _extract_inline_metric_claims(text: str, known_keys: set[str]) -> list[tuple[str, float]]:
    claims = []
    for key in sorted(known_keys):
        pattern = re.compile(
            rf"(?<![A-Za-z0-9_.]){re.escape(key)}\s*(?:=|:|：|\bis\b|\bwas\b|\bof\b|为|是)\s*([+\-]?\d+(?:\.\d+)?(?:[eE][+\-]?\d+)?)"
        )
        for match in pattern.finditer(text):
            claims.append((key, float(match.group(1))))
    return claims


def _check_metrics(
    root: Path,
    profile: dict[str, Any],
    paper_text: str | None,
) -> list[dict[str, Any]]:
    cfg = profile.get("consistency", {})
    abs_tol = float(cfg.get("abs_tolerance", 1e-4))
    rel_tol = float(cfg.get("rel_tolerance", 1e-4))
    findings: list[dict[str, Any]] = []

    json_metrics: dict[str, tuple[float, str]] = {}
    csv_metrics: dict[str, tuple[float, str]] = {}

    for rel in cfg.get("metrics_json_files", []):
        resolved, err = safe_resolve_within(root, rel)
        if err:
            findings.append(_finding("PATH_ESCAPE_BLOCKED", "security", "BLOCKED", err, location=rel))
            continue
        assert resolved is not None
        if not resolved.exists():
            continue
        data, load_err = _load_json(resolved)
        if load_err or not isinstance(data, dict):
            findings.append(
                _finding(
                    "METRICS_JSON_INVALID",
                    "consistency",
                    "BLOCKED",
                    f"Unable to parse metrics JSON: {load_err or 'root value must be an object'}",
                    location=rel,
                )
            )
            continue
        try:
            values = _flatten_numeric(data)
        except (ValueError, OverflowError, RecursionError):
            findings.append(_finding("METRIC_INVALID_VALUE", "consistency", "BLOCKED",
                                     "Expected unique finite metrics.", location=rel))
            continue
        for key, val in values.items():
            if key in json_metrics and not _values_match(json_metrics[key][0], val, abs_tol, rel_tol):
                findings.append(_finding("METRIC_CONFLICT", "consistency", "BLOCKED",
                                         "JSON results disagree.", location=rel))
            json_metrics[key] = (val, rel)

    for rel in cfg.get("metrics_csv_files", []):
        resolved, err = safe_resolve_within(root, rel)
        if err:
            findings.append(_finding("PATH_ESCAPE_BLOCKED", "security", "BLOCKED", err, location=rel))
            continue
        assert resolved is not None
        if not resolved.exists():
            continue
        parsed, parse_err = _parse_metrics_csv(resolved)
        if parse_err or parsed is None:
            findings.append(
                _finding(
                    "METRICS_CSV_INVALID",
                    "consistency",
                    "BLOCKED",
                    f"Unable to parse metrics CSV: {parse_err}",
                    location=rel,
                )
            )
            continue
        for key, val in parsed.items():
            if not math.isfinite(val):
                findings.append(
                    _finding(
                        "METRIC_INVALID_VALUE",
                        "consistency",
                        "BLOCKED",
                        f"CSV metric '{key}' has non-finite value.",
                        location=rel,
                        evidence={"metric": key},
                    )
                )
                continue
            if key in csv_metrics and not _values_match(csv_metrics[key][0], val, abs_tol, rel_tol):
                findings.append(_finding("METRIC_CONFLICT", "consistency", "BLOCKED",
                                         "CSV results disagree.", location=rel))
            csv_metrics[key] = (val, rel)

    # Cross-check JSON vs CSV directly where keys overlap.
    cross_mismatch = False
    for key in sorted(set(json_metrics) & set(csv_metrics)):
        j_val, j_rel = json_metrics[key]
        c_val, c_rel = csv_metrics[key]
        if not _values_match(j_val, c_val, abs_tol, rel_tol):
            cross_mismatch = True
            findings.append(
                _finding(
                    "RESULTS_CROSS_FORMAT_MISMATCH",
                    "consistency",
                    "BLOCKED",
                    f"Metric '{key}' differs between {j_rel} ({j_val}) and {c_rel} ({c_val}).",
                    location=c_rel,
                    evidence={"metric": key, "json_value": j_val, "csv_value": c_val},
                )
            )

    # Collect claims from structured claims.json, optional markdown/text drafts, and extracted PDF text.
    claims: list[tuple[str, float, str]] = []
    claims_rel = cfg.get("claims_file")
    if claims_rel:
        resolved, err = safe_resolve_within(root, claims_rel)
        if err:
            findings.append(_finding("PATH_ESCAPE_BLOCKED", "security", "BLOCKED", err, location=claims_rel))
        elif resolved is not None and resolved.exists():
            data, load_err = _load_json(resolved)
            if load_err or not isinstance(data, dict):
                findings.append(
                    _finding(
                        "CLAIMS_FILE_INVALID",
                        "consistency",
                        "BLOCKED",
                        f"Unable to parse claims JSON: {load_err or 'root value must be an object'}",
                        location=claims_rel,
                    )
                )
            else:
                metrics_obj = data.get("metrics", data)
                try:
                    claims.extend((key, value, claims_rel) for key, value in _flatten_numeric(metrics_obj).items())
                except (ValueError, OverflowError, RecursionError):
                    findings.append(_finding("CLAIMS_FILE_INVALID", "consistency", "BLOCKED",
                                             "Expected unique finite numeric claims.", location=claims_rel))

    known_keys = set(json_metrics) | set(csv_metrics)
    for rel in cfg.get("paper_text_files", []):
        resolved, err = safe_resolve_within(root, rel)
        if err:
            findings.append(_finding("PATH_ESCAPE_BLOCKED", "security", "BLOCKED", err, location=rel))
            continue
        assert resolved is not None
        if not resolved.exists() or not known_keys:
            continue
        try:
            text = resolved.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            continue
        for key, val in _extract_inline_metric_claims(text, known_keys):
            claims.append((key, val, rel))

    if paper_text and known_keys:
        for key, val in _extract_inline_metric_claims(paper_text, known_keys):
            claims.append((key, val, "paper_pdf_text"))

    if not claims:
        if paper_text is None and not json_metrics and not csv_metrics:
            findings.append(
                _finding(
                    "CONSISTENCY_NO_SOURCES",
                    "consistency",
                    "SKIPPED",
                    "No claims or metric result files were found to compare.",
                    location=None,
                )
            )
        else:
            findings.append(_finding("CONSISTENCY_PAPER_SOURCE_UNKNOWN", "consistency", "UNKNOWN",
                                     "No verifiable paper claims were found.", location=claims_rel))
        return findings

    mismatch_found = bool(findings)
    first_claim = {}
    for key, claimed_val, source_rel in claims:
        if not math.isfinite(claimed_val):
            mismatch_found = True
            findings.append(
                _finding(
                    "METRIC_INVALID_VALUE",
                    "consistency",
                    "BLOCKED",
                    f"Claimed metric '{key}' is not finite.",
                    location=source_rel,
                    evidence={"metric": key},
                )
            )
            continue

        previous = first_claim.setdefault(key, claimed_val)
        if not _values_match(previous, claimed_val, abs_tol, rel_tol):
            mismatch_found = True
            findings.append(_finding("METRIC_CLAIM_CONFLICT", "consistency", "BLOCKED",
                                     "Repeated claims disagree.", location=source_rel, evidence={"metric": key}))

        in_json = key in json_metrics
        in_csv = key in csv_metrics
        if not in_json and not in_csv:
            mismatch_found = True
            findings.append(
                _finding(
                    "METRIC_KEY_MISSING",
                    "consistency",
                    "BLOCKED",
                    f"Claimed metric '{key}' ({claimed_val}) was not found in configured JSON/CSV result files.",
                    location=source_rel,
                    evidence={"metric": key, "claimed_value": claimed_val},
                )
            )
            continue

        if in_json:
            j_val, j_rel = json_metrics[key]
            if not _values_match(claimed_val, j_val, abs_tol, rel_tol):
                mismatch_found = True
                findings.append(
                    _finding(
                        "METRIC_MISMATCH_JSON",
                        "consistency",
                        "BLOCKED",
                        f"Claimed metric '{key}' ({claimed_val}) does not match {j_rel} ({j_val}).",
                        location=source_rel,
                        evidence={
                            "metric": key,
                            "claimed_value": claimed_val,
                            "result_value": j_val,
                            "result_file": j_rel,
                            "abs_tolerance": abs_tol,
                            "rel_tolerance": rel_tol,
                        },
                    )
                )

        if in_csv:
            c_val, c_rel = csv_metrics[key]
            if not _values_match(claimed_val, c_val, abs_tol, rel_tol):
                mismatch_found = True
                findings.append(
                    _finding(
                        "METRIC_MISMATCH_CSV",
                        "consistency",
                        "BLOCKED",
                        f"Claimed metric '{key}' ({claimed_val}) does not match {c_rel} ({c_val}).",
                        location=source_rel,
                        evidence={
                            "metric": key,
                            "claimed_value": claimed_val,
                            "result_value": c_val,
                            "result_file": c_rel,
                            "abs_tolerance": abs_tol,
                            "rel_tolerance": rel_tol,
                        },
                    )
                )

    if not mismatch_found and not cross_mismatch:
        findings.append(
            _finding(
                "METRIC_CONSISTENCY",
                "consistency",
                "PASS",
                f"All {len(claims)} metric claim(s) match configured JSON/CSV result files.",
                location=None,
                evidence={"checked_claims": len(claims), "abs_tolerance": abs_tol, "rel_tolerance": rel_tol},
            )
        )
    return findings


def _check_asset_group(
    root: Path,
    group_name: str,
    asset_dir_rel: str | None,
    manifest_rel: str | None,
    *,
    check_duplicates: bool,
    check_orphans: bool,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    if not manifest_rel:
        return findings

    manifest_path, err = safe_resolve_within(root, manifest_rel)
    if err:
        return [_finding("PATH_ESCAPE_BLOCKED", "security", "BLOCKED", err, location=manifest_rel)]
    assert manifest_path is not None
    data, load_err = _load_json(manifest_path) if manifest_path.exists() else ([], None)
    if load_err:
        return [
            _finding(
                "ASSET_MANIFEST_INVALID",
                "consistency",
                "BLOCKED",
                f"Unable to parse {group_name} manifest: {load_err}",
                location=manifest_rel,
            )
        ]

    raw_items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(raw_items, list):
        return [
            _finding(
                "ASSET_MANIFEST_INVALID",
                "consistency",
                "BLOCKED",
                f"{group_name} manifest must be a list or an object with an 'items' list.",
                location=manifest_rel,
            )
        ]

    referenced_resolved: set[Path] = set()
    hash_to_paths: dict[str, list[str]] = {}
    issue_found = False

    for entry in raw_items:
        rel_path = entry.get("path") if isinstance(entry, dict) else entry
        if not isinstance(rel_path, str):
            issue_found = True
            findings.append(
                _finding(
                    "ASSET_MANIFEST_INVALID",
                    "consistency",
                    "BLOCKED",
                    f"Manifest entry in {manifest_rel} is missing a string 'path'.",
                    location=manifest_rel,
                )
            )
            continue

        resolved, path_err = safe_resolve_within(root, rel_path)
        if path_err:
            issue_found = True
            findings.append(
                _finding(
                    "PATH_ESCAPE_BLOCKED",
                    "security",
                    "BLOCKED",
                    path_err,
                    location=rel_path,
                    evidence={"group": group_name, "manifest": manifest_rel},
                )
            )
            continue
        assert resolved is not None
        referenced_resolved.add(resolved)

        if not resolved.exists() or not resolved.is_file():
            issue_found = True
            findings.append(
                _finding(
                    "ASSET_MISSING",
                    "consistency",
                    "BLOCKED",
                    f"Referenced {group_name} asset is missing.",
                    location=rel_path,
                    evidence={"group": group_name, "manifest": manifest_rel},
                )
            )
            continue

        try:
            size = resolved.stat().st_size
        except OSError as exc:
            issue_found = True
            findings.append(
                _finding(
                    "ASSET_UNREADABLE",
                    "consistency",
                    "BLOCKED",
                    f"Unable to stat {group_name} asset ({type(exc).__name__}).",
                    location=rel_path,
                )
            )
            continue

        if size == 0:
            issue_found = True
            findings.append(
                _finding(
                    "ASSET_EMPTY",
                    "consistency",
                    "BLOCKED",
                    f"Referenced {group_name} asset is empty (0 bytes).",
                    location=rel_path,
                    evidence={"group": group_name},
                )
            )
            continue

        if check_duplicates:
            try:
                digest = _sha256_file(resolved)
                hash_to_paths.setdefault(digest, []).append(rel_path)
            except OSError as exc:
                issue_found = True
                findings.append(
                    _finding(
                        "ASSET_UNREADABLE",
                        "consistency",
                        "BLOCKED",
                        f"Unable to hash {group_name} asset ({type(exc).__name__}).",
                        location=rel_path,
                    )
                )

    if check_duplicates:
        for digest, paths in hash_to_paths.items():
            if len(paths) > 1:
                issue_found = True
                findings.append(
                    _finding(
                        "ASSET_DUPLICATE",
                        "consistency",
                        "REVIEW",
                        f"Detected {len(paths)} duplicate {group_name} assets with identical SHA-256 content.",
                        location=paths[0],
                        evidence={"group": group_name, "sha256": digest, "paths": paths},
                    )
                )

    if check_orphans and asset_dir_rel:
        dir_resolved, dir_err = safe_resolve_within(root, asset_dir_rel)
        if dir_err:
            return findings + [_finding("PATH_ESCAPE_BLOCKED", "security", "BLOCKED", dir_err, location=asset_dir_rel)]
        if dir_resolved is not None and dir_resolved.is_dir():
            root_resolved = root.resolve(strict=False)
            for candidate in sorted(dir_resolved.rglob("*")):
                if candidate.is_symlink() or not candidate.is_file():
                    continue
                cand_resolved = candidate.resolve(strict=False)
                if cand_resolved == manifest_path.resolve(strict=False):
                    continue
                if cand_resolved not in referenced_resolved:
                    issue_found = True
                    rel_display = cand_resolved.relative_to(root_resolved).as_posix()
                    findings.append(
                        _finding(
                            "ASSET_UNREFERENCED",
                            "consistency",
                            "REVIEW",
                            f"{group_name} file exists on disk but is not listed in {manifest_rel}.",
                            location=rel_display,
                            evidence={"group": group_name, "manifest": manifest_rel},
                        )
                    )

    if not issue_found and not raw_items:
        findings.append(_finding(f"ASSET_GROUP_{group_name.upper()}", "consistency", "SKIPPED",
                                 "No assets were listed for inspection.", location=manifest_rel))
    elif not issue_found:
        findings.append(
            _finding(
                f"ASSET_GROUP_{group_name.upper()}",
                "consistency",
                "PASS",
                f"All {len(referenced_resolved)} {group_name} asset(s) exist, are non-empty, and are unique.",
                location=manifest_rel,
                evidence={"group": group_name, "count": len(referenced_resolved)},
            )
        )
    return findings


def _parse_version_tuple(version_str: str) -> tuple[int, ...] | None:
    parts = version_str.strip().split(".")
    nums: list[int] = []
    for part in parts[:3]:
        match = re.match(r"^(\d+)", part)
        if not match:
            return None
        nums.append(int(match.group(1)))
    return tuple(nums) if nums else None


def _check_digest_section(
    root: Path,
    section_name: str,
    entries: Any,
    *,
    mismatch_id: str,
    mismatch_status: str,
    missing_id: str,
) -> tuple[list[dict[str, Any]], bool]:
    findings: list[dict[str, Any]] = []
    had_issue = False
    if entries is None:
        return findings, had_issue
    if not isinstance(entries, dict):
        return (
            [
                _finding(
                    "MANIFEST_INVALID_SECTION",
                    "staleness",
                    "BLOCKED",
                    f"Run manifest section '{section_name}' must be an object mapping paths to SHA-256 digests.",
                )
            ],
            True,
        )

    for rel_path, spec in sorted(entries.items()):
        expected = spec.get("sha256") if isinstance(spec, dict) else spec
        if not isinstance(expected, str) or not _SHA256_RE.match(expected.strip()):
            had_issue = True
            findings.append(
                _finding(
                    "MANIFEST_INVALID_DIGEST",
                    "staleness",
                    "BLOCKED",
                    f"Invalid SHA-256 digest in run manifest section '{section_name}'.",
                    location=rel_path,
                )
            )
            continue

        resolved, path_err = safe_resolve_within(root, rel_path)
        if path_err:
            had_issue = True
            findings.append(_finding("PATH_ESCAPE_BLOCKED", "security", "BLOCKED", path_err, location=rel_path))
            continue
        assert resolved is not None
        if not resolved.exists() or not resolved.is_file():
            had_issue = True
            findings.append(
                _finding(
                    missing_id,
                    "staleness",
                    "BLOCKED",
                    f"File tracked in run manifest section '{section_name}' is missing.",
                    location=rel_path,
                )
            )
            continue

        actual = _sha256_file(resolved)
        if actual.lower() != expected.strip().lower():
            had_issue = True
            findings.append(
                _finding(
                    mismatch_id,
                    "staleness",
                    mismatch_status,
                    f"File digest changed since run manifest was recorded ({section_name}).",
                    location=rel_path,
                    evidence={
                        "section": section_name,
                        "expected_sha256": expected.strip().lower(),
                        "actual_sha256": actual.lower(),
                    },
                )
            )
    return findings, had_issue


def _check_run_manifest(root: Path, profile: dict[str, Any]) -> list[dict[str, Any]]:
    cfg = profile.get("consistency", {})
    manifest_rel = cfg.get("run_manifest")
    if not manifest_rel:
        return []

    manifest_path, err = safe_resolve_within(root, manifest_rel)
    if err:
        return [_finding("PATH_ESCAPE_BLOCKED", "security", "BLOCKED", err, location=manifest_rel)]
    assert manifest_path is not None
    if not manifest_path.exists():
        return [
            _finding(
                "RUN_MANIFEST_MISSING",
                "staleness",
                "SKIPPED",
                "Run manifest file not present; digest and runtime checks skipped.",
                location=manifest_rel,
            )
        ]

    data, load_err = _load_json(manifest_path)
    if load_err or not isinstance(data, dict):
        return [
            _finding(
                "RUN_MANIFEST_INVALID",
                "staleness",
                "BLOCKED",
                f"Unable to parse run manifest: {load_err or 'root value must be an object'}",
                location=manifest_rel,
            )
        ]

    findings: list[dict[str, Any]] = []
    if not data.get("inputs") or not isinstance(data.get("runtime"), dict) or not data["runtime"].get("python"):
        return [_finding("RUN_MANIFEST_INCOMPLETE", "staleness", "UNKNOWN",
                         "Input digests and Python version are required for a freshness check.", location=manifest_rel)]
    any_issue = False

    inp_findings, inp_issue = _check_digest_section(
        root,
        "inputs",
        data.get("inputs"),
        mismatch_id="INPUT_DIGEST_MISMATCH",
        mismatch_status="BLOCKED",
        missing_id="INPUT_FILE_MISSING",
    )
    findings.extend(inp_findings)
    any_issue = any_issue or inp_issue

    if cfg.get("check_code_digests", True) and "code" in data:
        code_findings, code_issue = _check_digest_section(
            root,
            "code",
            data.get("code"),
            mismatch_id="CODE_DIGEST_MISMATCH",
            mismatch_status="REVIEW",
            missing_id="CODE_FILE_MISSING",
        )
        findings.extend(code_findings)
        any_issue = any_issue or code_issue

    if cfg.get("check_output_digests", True) and "outputs" in data:
        out_findings, out_issue = _check_digest_section(
            root,
            "outputs",
            data.get("outputs"),
            mismatch_id="OUTPUT_DIGEST_MISMATCH",
            mismatch_status="BLOCKED",
            missing_id="OUTPUT_FILE_MISSING",
        )
        findings.extend(out_findings)
        any_issue = any_issue or out_issue

    runtime_cfg = data.get("runtime")
    if isinstance(runtime_cfg, dict) and "python" in runtime_cfg:
        recorded_raw = str(runtime_cfg["python"])
        recorded_tuple = _parse_version_tuple(recorded_raw)
        match_level = str(cfg.get("python_match_level", "minor"))
        depth = {"major": 1, "minor": 2, "patch": 3}.get(match_level, 2)
        current_tuple = (sys.version_info.major, sys.version_info.minor, sys.version_info.micro)
        if recorded_tuple is None:
            any_issue = True
            findings.append(
                _finding(
                    "RUNTIME_VERSION_UNKNOWN",
                    "staleness",
                    "UNKNOWN",
                    f"Could not parse recorded Python version '{recorded_raw}'.",
                    location=manifest_rel,
                )
            )
        else:
            cmp_len = min(depth, len(recorded_tuple), len(current_tuple))
            if recorded_tuple[:cmp_len] != current_tuple[:cmp_len]:
                any_issue = True
                findings.append(
                    _finding(
                        "RUNTIME_VERSION_DRIFT",
                        "staleness",
                        "REVIEW",
                        f"Run manifest Python version ({recorded_raw}) differs from current runtime ({sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}) at '{match_level}' level.",
                        location=manifest_rel,
                        evidence={
                            "recorded_python": recorded_raw,
                            "current_python": ".".join(str(x) for x in current_tuple),
                            "match_level": match_level,
                        },
                    )
                )

    if not any_issue:
        findings.append(
            _finding(
                "RUN_MANIFEST_FRESH",
                "staleness",
                "PASS",
                "Input, code, output digests and runtime Python version match the run manifest.",
                location=manifest_rel,
            )
        )
    return findings


def check_consistency(
    root: Path,
    profile: dict[str, Any],
    *,
    paper_text: str | None = None,
) -> list[dict[str, Any]]:
    """Run all read-only consistency, asset completeness, duplicate, and staleness checks."""
    cfg = profile.get("consistency", {})
    findings: list[dict[str, Any]] = []
    findings.extend(_check_metrics(root, profile, paper_text))
    findings.extend(
        _check_asset_group(
            root,
            "figures",
            cfg.get("figures_dir"),
            cfg.get("figures_manifest"),
            check_duplicates=bool(cfg.get("check_duplicate_hashes", True)),
            check_orphans=bool(cfg.get("check_orphan_assets", True)),
        )
    )
    findings.extend(
        _check_asset_group(
            root,
            "attachments",
            cfg.get("attachments_dir"),
            cfg.get("attachments_manifest"),
            check_duplicates=bool(cfg.get("check_duplicate_hashes", True)),
            check_orphans=bool(cfg.get("check_orphan_assets", True)),
        )
    )
    findings.extend(_check_run_manifest(root, profile))
    return findings
