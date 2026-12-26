#!/usr/bin/env python3
"""Offline, read-only CLI for mathematical-modeling pre-submission checks.

Unofficial independent tool. Does not perform OCR on scanned/image-only PDFs.
Exit codes: 0 PASS, 1 REVIEW, 2 BLOCKED, 3 UNKNOWN.
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import re
import sys
from pathlib import Path, PureWindowsPath
from typing import Any

# Ensure sibling modules resolve cleanly even when the skill folder is copied standalone.
_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import archive as archive_mod  # noqa: E402
import consistency as consistency_mod  # noqa: E402
import documents as documents_mod  # noqa: E402

TOOL_NAME = "modeling-submission-check"
TOOL_VERSION = "0.1.0"
SCHEMA_VERSION = "1.0"

STATUS_EXIT = {
    "PASS": 0,
    "REVIEW": 1,
    "BLOCKED": 2,
    "UNKNOWN": 3,
}
# Highest precedence first: never let UNKNOWN hide behind REVIEW, nor BLOCKED behind UNKNOWN.
STATUS_PRECEDENCE = {
    "BLOCKED": 4,
    "UNKNOWN": 3,
    "REVIEW": 2,
    "PASS": 1,
    "SKIPPED": 0,
}

DEFAULT_LIMITATIONS = [
    "Unofficial independent tool; always verify against the target venue's latest official rules.",
    "No OCR support: scanned or image-only PDFs cannot be read for text and require manual review.",
    "Read-only offline inspection: ZIP archives are checked via headers only and are never extracted.",
    "Anonymity checks use configurable heuristics and redact matched text; manual review is still required.",
]


class _InputError(Exception):
    def __init__(self, message: str, *, error_kind: str = "input_error", finding_id: str = "INVALID_INPUT", status: str = "BLOCKED") -> None:
        super().__init__(message)
        self.error_kind = error_kind
        self.finding_id = finding_id
        self.status = status


class _CleanArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise _InputError(message, error_kind="input_error", finding_id="CLI_ARGUMENT_ERROR", status="BLOCKED")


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


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, val in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(val, dict):
            result[key] = _deep_merge(result[key], val)
        else:
            result[key] = copy.deepcopy(val)
    return result


def _references_dir() -> Path:
    return _SCRIPTS_DIR.parent / "references"


def load_profile(profile_arg: str | None) -> tuple[str, str, dict[str, Any]]:
    profiles_file = _references_dir() / "profiles.json"
    if not profiles_file.is_file():
        raise _InputError(
            "Built-in references/profiles.json is missing.",
            error_kind="missing_dependency",
            finding_id="PROFILES_FILE_MISSING",
            status="UNKNOWN",
        )
    try:
        builtin_bundle = json.loads(profiles_file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError) as exc:
        raise _InputError(f"Failed to load built-in profiles.json ({type(exc).__name__}).", error_kind="profile_error", finding_id="PROFILES_FILE_INVALID")

    builtin_profiles = builtin_bundle.get("profiles", {})
    if profile_arg is None:
        if "default" not in builtin_profiles:
            raise _InputError("Built-in 'default' profile is missing.", error_kind="profile_error", finding_id="PROFILE_MISSING")
        profile_arg = "default"

    if profile_arg in builtin_profiles:
        raw = copy.deepcopy(builtin_profiles[profile_arg])
        base_name = raw.pop("extends", None)
        if base_name:
            if base_name not in builtin_profiles:
                raise _InputError(f"Unknown base profile '{base_name}'.", error_kind="profile_error", finding_id="PROFILE_INVALID")
            raw = _deep_merge(builtin_profiles[base_name], raw)
        _validate_profile_schema(raw, builtin_profiles["default"])
        return profile_arg, f"builtin:{profile_arg}", raw

    custom_path = Path(profile_arg)
    if not custom_path.is_file():
        raise _InputError(
            "Specify a built-in profile or an existing JSON file.",
            error_kind="profile_error",
            finding_id="PROFILE_NOT_FOUND",
        )
    try:
        custom_data = json.loads(custom_path.read_text(encoding="utf-8-sig"), object_pairs_hook=consistency_mod._unique_object)
    except (OSError, ValueError, RecursionError) as exc:
        raise _InputError(f"Invalid custom profile JSON ({type(exc).__name__}).", error_kind="profile_error", finding_id="PROFILE_INVALID")

    if not isinstance(custom_data, dict):
        raise _InputError("Custom profile JSON root must be an object.", error_kind="profile_error", finding_id="PROFILE_INVALID")

    profile_name = str(custom_data.get("name") or custom_path.stem)
    extends = custom_data.get("extends")
    if extends is not None:
        if not isinstance(extends, str) or extends not in builtin_profiles:
            raise _InputError("Unknown base profile.", error_kind="profile_error", finding_id="PROFILE_INVALID")
        base_profile = copy.deepcopy(builtin_profiles[extends])
        base_parent = base_profile.pop("extends", None)
        if base_parent and base_parent in builtin_profiles:
            base_profile = _deep_merge(builtin_profiles[base_parent], base_profile)
        merged = _deep_merge(base_profile, custom_data)
    else:
        merged = custom_data

    merged.pop("extends", None)
    _validate_profile_schema(merged, builtin_profiles["default"])
    return profile_name, f"custom:{custom_path.name}", merged


def _validate_profile_schema(profile: dict[str, Any], template: dict[str, Any]) -> None:
    """Check a merged profile against the structure and types of the shipped defaults."""
    def reject(field: str) -> None:
        raise _InputError(f"Invalid profile field ({field}).", error_kind="profile_error", finding_id="PROFILE_INVALID")

    def check_path(value: str, *, glob: bool = False) -> None:
        path = PureWindowsPath(value)
        if path.anchor or not path.parts or ".." in path.parts or ":" in value or "\x00" in value:
            reject("relative path")
        if any("**" in part and part != "**" for part in path.parts):
            reject("glob")
        if not glob and any(c in value for c in "*?"):
            reject("path")

    def validate(obj: dict, expected: dict) -> None:
        if obj.keys() - expected.keys() - {"name"}:
            reject("unexpected field")
        for key, default in expected.items():
            if key == "description" and key not in obj:
                continue
            if key not in obj:
                reject(key)
            value = obj[key]
            if value is None and key in {"claims_file", "figures_dir", "figures_manifest",
                                          "attachments_dir", "attachments_manifest", "run_manifest"}:
                continue
            if type(default) is float:
                if type(value) not in (int, float) or not 0 <= value <= sys.float_info.max:
                    reject(key)
            elif type(value) is not type(default):
                reject(key)
            elif isinstance(value, dict):
                validate(value, default)
            elif isinstance(value, list) and key != "rules":
                for item in value:
                    if not isinstance(item, str) or not item.strip():
                        reject(key)
                    if key in {"required_dirs", "required_files", "optional_files", "paper_patterns",
                               "paper_text_files", "metrics_json_files", "metrics_csv_files",
                               "scan_text_globs", "require_root_files"}:
                        check_path(item, glob=key in {"paper_patterns", "scan_text_globs"})
            elif isinstance(value, str):
                if not value.strip():
                    reject(key)
                if key.endswith(("_file", "_dir", "_manifest")) or key == "file":
                    check_path(value)
            elif type(value) is int and (value < 0 or (value == 0 and key not in {"ratio_check_min_bytes", "min_chars_per_page"})):
                reject(key)

    validate(profile, template)
    if "name" in profile and (not isinstance(profile["name"], str) or not profile["name"].strip()):
        reject("name")
    if profile["pdf"]["min_pages"] > profile["pdf"]["max_pages"]:
        reject("pdf")
    if profile["archive"]["max_compression_ratio"] <= 0:
        reject("archive")
    if profile["consistency"]["python_match_level"] not in ("major", "minor", "patch"):
        reject("python_match_level")
    try:
        re.compile(profile["naming_rules"]["allowed_filename_regex"])
    except (re.error, OverflowError, RecursionError):
        reject("allowed_filename_regex")
    anon = profile["anonymity"]
    if anon["enabled"] or anon["rules"] or anon["custom_terms"]:
        probe = {"anonymity": dict(anon, enabled=True)}
        if any(f["id"] == "ANON_INVALID_RULE" for f in documents_mod.scan_text_for_anonymity("test", "", probe)):
            reject("anonymity")


def _redact_labels(value: Any, profile: dict[str, Any]) -> Any:
    """Also protect targets, nested evidence and diagnostic paths in both output formats."""
    if isinstance(value, dict):
        return {key: _redact_labels(item, profile) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_labels(item, profile) for item in value]
    if isinstance(value, str) and documents_mod.scan_text_for_anonymity(value, "", profile):
        return "[redacted]"
    return value


def _compute_overall_status(findings: list[dict[str, Any]]) -> str:
    if not any(item["status"] != "SKIPPED" for item in findings):
        return "UNKNOWN"
    best = "PASS"
    best_rank = STATUS_PRECEDENCE["PASS"]
    for finding in findings:
        status = finding["status"]
        rank = STATUS_PRECEDENCE.get(status, STATUS_PRECEDENCE["UNKNOWN"])
        if rank > best_rank:
            best = status
            best_rank = rank
    return best


def _build_report(
    command: str,
    profile_name: str,
    profile_source: str,
    target_label: str | None,
    findings: list[dict[str, Any]],
    *,
    capabilities: dict[str, Any] | None = None,
    error_kind: str | None = None,
) -> dict[str, Any]:
    counts = {"pass": 0, "review": 0, "blocked": 0, "unknown": 0, "skipped": 0}
    for f in findings:
        key = f["status"].lower()
        if key in counts:
            counts[key] += 1
    overall = _compute_overall_status(findings)
    pypdf_available = documents_mod.load_pypdf() is not None
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "tool": {
            "name": TOOL_NAME,
            "version": TOOL_VERSION,
            "unofficial": True,
            "ocr_supported": False,
            "pypdf_available": pypdf_available,
        },
        "command": command,
        "profile": {
            "name": profile_name,
            "source": profile_source,
        },
        "target": target_label,
        "overall_status": overall,
        "exit_code": STATUS_EXIT[overall],
        "error_kind": error_kind,
        "summary": {
            "total": len(findings),
            **counts,
        },
        "findings": findings,
        "limitations": list(DEFAULT_LIMITATIONS),
    }
    if capabilities is not None:
        report["capabilities"] = capabilities
    return report


def _render_text(report: dict[str, Any]) -> str:
    lines = [
        f"{report['tool']['name']} v{report['tool']['version']} (unofficial, offline read-only, no OCR)",
        f"Command: {report['command']} | Profile: {report['profile']['name']} ({report['profile']['source']})",
        f"Overall: {report['overall_status']} (exit {report['exit_code']})",
        (
            f"Summary: total={report['summary']['total']} "
            f"pass={report['summary']['pass']} review={report['summary']['review']} "
            f"blocked={report['summary']['blocked']} unknown={report['summary']['unknown']} "
            f"skipped={report['summary']['skipped']}"
        ),
    ]
    if report.get("target"):
        lines.append(f"Target: {report['target']}")
    if report.get("error_kind"):
        lines.append(f"Error kind: {report['error_kind']}")
    if report["findings"]:
        lines.append("")
        for f in report["findings"]:
            loc = f" [{f['location']}]" if f.get("location") else ""
            lines.append(f"[{f['status']}] {f['id']}{loc}: {f['message']}")
    return "\n".join(lines) + "\n"


def _emit(report: dict[str, Any], fmt: str) -> int:
    if fmt == "json":
        sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    else:
        sys.stdout.write(_render_text(report))
    return int(report["exit_code"])


def _check_root_dir(raw_root: str) -> Path:
    root = Path(raw_root)
    if root.is_symlink() or root.is_junction():
        raise _InputError("Linked root is not permitted.", error_kind="security_violation", finding_id="PATH_ESCAPE_BLOCKED")
    if not root.exists():
        raise _InputError("Project root directory does not exist.", error_kind="input_error", finding_id="ROOT_NOT_FOUND")
    if not root.is_dir():
        raise _InputError("Project root path is not a directory.", error_kind="input_error", finding_id="ROOT_NOT_DIRECTORY")
    return root


def _resolve_file_with_optional_root(raw_file: str, root: Path | None, label: str) -> tuple[Path, str]:
    candidate = Path(raw_file)
    if root is not None:
        # Strip a redundant CLI root prefix lexically, keeping symlink components for validation.
        try:
            rel_posix = candidate.absolute().relative_to(root.absolute()).as_posix()
        except ValueError:
            rel_posix = candidate.as_posix()
        resolved, err = consistency_mod.safe_resolve_within(root, rel_posix)
        if err or resolved is None:
            raise _InputError(
                err or f"{label} path escapes the provided --root directory.",
                error_kind="security_violation",
                finding_id="PATH_ESCAPE_BLOCKED",
            )
        return resolved, rel_posix

    if candidate.is_symlink() or candidate.is_junction():
        raise _InputError("Linked file is not permitted.", error_kind="security_violation", finding_id="PATH_ESCAPE_BLOCKED")
    if not candidate.exists():
        raise _InputError(f"{label} file does not exist.", error_kind="input_error", finding_id="FILE_NOT_FOUND")
    if not candidate.is_file():
        raise _InputError(f"{label} path is not a regular file.", error_kind="input_error", finding_id="FILE_NOT_REGULAR")
    return candidate, candidate.name


def _run_doctor() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    py_ok = sys.version_info >= (3, 12)
    pypdf_mod = documents_mod.load_pypdf()
    pypdf_ok = pypdf_mod is not None
    profiles_ok = (_references_dir() / "profiles.json").is_file()
    schema_ok = (_references_dir() / "report-schema.json").is_file()

    findings: list[dict[str, Any]] = [
        _finding(
            "DOCTOR_PYTHON_VERSION",
            "environment",
            "PASS" if py_ok else "BLOCKED",
            f"Python runtime version is {py_ver} ({'supported >= 3.12' if py_ok else 'requires >= 3.12'}).",
            evidence={"python_version": py_ver, "minimum": "3.12"},
        ),
        _finding(
            "DOCTOR_REFERENCES",
            "environment",
            "PASS" if (profiles_ok and schema_ok) else "BLOCKED",
            "Built-in profile and report schema files are present."
            if (profiles_ok and schema_ok)
            else "Missing built-in references/profiles.json or report-schema.json.",
            evidence={"profiles_json": profiles_ok, "report_schema_json": schema_ok},
        ),
        _finding(
            "DOCTOR_OPTIONAL_PYPDF",
            "environment",
            "PASS" if pypdf_ok else "REVIEW",
            "Optional 'pypdf' dependency is available for PDF page/text/metadata inspection."
            if pypdf_ok
            else "Optional 'pypdf' dependency is not installed; PDF content checks will report UNKNOWN instead of PASS.",
            evidence={"pypdf_available": pypdf_ok},
        ),
    ]
    capabilities = {
        "python_version": py_ver,
        "python_supported": py_ok,
        "stdlib_checks": True,
        "offline_readonly": True,
        "pdf_header_check": True,
        "pdf_text_extraction": pypdf_ok,
        "archive_header_inspection": True,
        "archive_extraction": False,
        "ocr": False,
    }
    return findings, capabilities


def _check_ai_disclosure(root: Path, profile: dict[str, Any]) -> list[dict[str, Any]]:
    cfg = profile.get("ai_disclosure", {})
    rel_path = cfg.get("file", "ai_disclosure.json")
    resolved, err = consistency_mod.safe_resolve_within(root, rel_path)
    if err:
        return [_finding("PATH_ESCAPE_BLOCKED", "security", "BLOCKED", err, location=rel_path)]
    assert resolved is not None
    if not resolved.exists() or not resolved.is_file():
        return [
            _finding(
                "AI_DISCLOSURE_MISSING",
                "ai_disclosure",
                "BLOCKED",
                "Required AI disclosure file is missing.",
                location=rel_path,
            )
        ]
    try:
        data = json.loads(resolved.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError) as exc:
        return [
            _finding(
                "AI_DISCLOSURE_INVALID",
                "ai_disclosure",
                "BLOCKED",
                f"AI disclosure file is not valid JSON ({type(exc).__name__}).",
                location=rel_path,
            )
        ]
    if not isinstance(data, dict):
        return [
            _finding(
                "AI_DISCLOSURE_INVALID",
                "ai_disclosure",
                "BLOCKED",
                "AI disclosure JSON root must be an object.",
                location=rel_path,
            )
        ]

    findings: list[dict[str, Any]] = []
    missing_fields = [f for f in cfg.get("required_fields", []) if f not in data]
    if missing_fields:
        findings.append(
            _finding(
                "AI_DISCLOSURE_INCOMPLETE",
                "ai_disclosure",
                "BLOCKED",
                f"AI disclosure is missing required field(s): {', '.join(missing_fields)}.",
                location=rel_path,
                evidence={"missing_fields": missing_fields},
            )
        )
        return findings

    used_ai = data.get("used_ai")
    if not isinstance(used_ai, bool):
        findings.append(
            _finding(
                "AI_DISCLOSURE_INVALID",
                "ai_disclosure",
                "BLOCKED",
                "Field 'used_ai' must be a boolean.",
                location=rel_path,
            )
        )

    tools = data.get("tools")
    if not isinstance(tools, list):
        findings.append(
            _finding(
                "AI_DISCLOSURE_INVALID",
                "ai_disclosure",
                "BLOCKED",
                "Field 'tools' must be a list.",
                location=rel_path,
            )
        )
    elif used_ai is True and cfg.get("require_tools_when_used", True) and len(tools) == 0:
        findings.append(
            _finding(
                "AI_DISCLOSURE_EMPTY_TOOLS",
                "ai_disclosure",
                "BLOCKED",
                "Field 'tools' must be non-empty when 'used_ai' is true.",
                location=rel_path,
            )
        )

    scope = data.get("scope")
    if not isinstance(scope, str) or (cfg.get("require_non_empty_scope", True) and not scope.strip()):
        findings.append(
            _finding(
                "AI_DISCLOSURE_INVALID_SCOPE",
                "ai_disclosure",
                "BLOCKED",
                "Field 'scope' must be a non-empty string.",
                location=rel_path,
            )
        )

    note = data.get("verification_note")
    if not isinstance(note, str) or not note.strip():
        findings.append(
            _finding(
                "AI_DISCLOSURE_INVALID_NOTE",
                "ai_disclosure",
                "BLOCKED",
                "Field 'verification_note' must be a non-empty string.",
                location=rel_path,
            )
        )

    date_val = data.get("statement_date")
    date_ok = False
    if isinstance(date_val, str):
        try:
            dt.date.fromisoformat(date_val.strip())
            date_ok = True
        except ValueError:
            date_ok = False
    if not date_ok:
        findings.append(
            _finding(
                "AI_DISCLOSURE_INVALID_DATE",
                "ai_disclosure",
                "BLOCKED",
                "Field 'statement_date' must be a valid ISO date (YYYY-MM-DD).",
                location=rel_path,
            )
        )

    if not findings:
        findings.append(
            _finding(
                "AI_DISCLOSURE_VALID",
                "ai_disclosure",
                "PASS",
                "AI disclosure file passed structural validation.",
                location=rel_path,
                evidence={"used_ai": used_ai, "tool_count": len(tools) if isinstance(tools, list) else 0},
            )
        )
    return findings


def _check_project(root: Path, profile: dict[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    root_resolved = root.resolve(strict=False)

    # Required directories.
    missing_dirs = False
    for rel_dir in profile.get("required_dirs", []):
        resolved, err = consistency_mod.safe_resolve_within(root, rel_dir)
        if err:
            missing_dirs = True
            findings.append(_finding("PATH_ESCAPE_BLOCKED", "security", "BLOCKED", err, location=rel_dir))
            continue
        assert resolved is not None
        if not resolved.exists() or not resolved.is_dir():
            missing_dirs = True
            findings.append(
                _finding(
                    "REQUIRED_DIR_MISSING",
                    "structure",
                    "BLOCKED",
                    f"Required directory '{rel_dir}' is missing.",
                    location=rel_dir,
                )
            )
    if not missing_dirs and profile.get("required_dirs"):
        findings.append(
            _finding(
                "REQUIRED_DIRS_OK",
                "structure",
                "PASS",
                f"All {len(profile['required_dirs'])} required director(ies) are present.",
                evidence={"count": len(profile["required_dirs"])},
            )
        )

    # Required files.
    missing_files = False
    for rel_file in profile.get("required_files", []):
        resolved, err = consistency_mod.safe_resolve_within(root, rel_file)
        if err:
            missing_files = True
            findings.append(_finding("PATH_ESCAPE_BLOCKED", "security", "BLOCKED", err, location=rel_file))
            continue
        assert resolved is not None
        if not resolved.exists() or not resolved.is_file():
            missing_files = True
            findings.append(
                _finding(
                    "REQUIRED_FILE_MISSING",
                    "structure",
                    "BLOCKED",
                    f"Required file '{rel_file}' is missing.",
                    location=rel_file,
                )
            )
    if not missing_files and profile.get("required_files"):
        findings.append(
            _finding(
                "REQUIRED_FILES_OK",
                "structure",
                "PASS",
                f"All {len(profile['required_files'])} required file(s) are present.",
                evidence={"count": len(profile["required_files"])},
            )
        )

    # Naming hygiene & symlink containment check across project tree (skip hidden cache dirs).
    naming_cfg = profile.get("naming_rules", {})
    allowed_re_raw = naming_cfg.get("allowed_filename_regex")
    allowed_re = re.compile(allowed_re_raw) if isinstance(allowed_re_raw, str) and allowed_re_raw else None
    forbidden_subs = [str(s).casefold() for s in naming_cfg.get("forbidden_filename_substrings", [])]
    junk_names = {str(n).casefold() for n in naming_cfg.get("junk_names", [])}
    temp_prefixes = tuple(str(p) for p in naming_cfg.get("temp_prefixes", []))
    naming_issue = False

    for entry in sorted(root_resolved.rglob("*")):
        rel_posix = entry.relative_to(root_resolved).as_posix()
        name = entry.name
        if entry.is_symlink() or entry.is_junction():
            naming_issue = True
            findings.append(
                _finding(
                    "PROJECT_SYMLINK_BLOCKED",
                    "security",
                    "BLOCKED",
                    "Symlink detected inside project tree; target is not read.",
                    location=rel_posix,
                )
            )
            continue

        if name.casefold() in junk_names or (temp_prefixes and name.startswith(temp_prefixes)):
            naming_issue = True
            findings.append(
                _finding(
                    "NAMING_JUNK_FILE",
                    "naming",
                    "REVIEW",
                    f"OS junk or temporary file '{name}' should be removed before submission.",
                    location=rel_posix,
                )
            )
            continue

        if allowed_re is not None and not allowed_re.match(name):
            naming_issue = True
            findings.append(
                _finding(
                    "NAMING_INVALID_CHARACTERS",
                    "naming",
                    "REVIEW",
                    "Entry name contains characters discouraged for cross-platform submission.",
                    location=rel_posix,
                )
            )

        folded_name = name.casefold()
        if entry.is_file() and any(sub in folded_name for sub in forbidden_subs):
            naming_issue = True
            findings.append(
                _finding(
                    "NAMING_DRAFT_TOKEN",
                    "naming",
                    "REVIEW",
                    "Filename contains a draft/copy/temporary marker; confirm this is the final deliverable.",
                    location=rel_posix,
                )
            )

    if not naming_issue:
        findings.append(
            _finding(
                "NAMING_RULES_OK",
                "naming",
                "PASS",
                "Project filenames passed naming hygiene checks.",
            )
        )

    # AI disclosure validation.
    findings.extend(_check_ai_disclosure(root, profile))

    # Redacted anonymity scan across configured non-PDF text files.
    anon_cfg = profile.get("anonymity", {})
    if anon_cfg.get("enabled", True):
        text_anon_hit = False
        for glob_pat in anon_cfg.get("scan_text_globs", []):
            for match in sorted(root_resolved.glob(glob_pat)):
                if match.is_symlink() or not match.is_file():
                    continue
                rel_posix = match.relative_to(root_resolved).as_posix()
                checked, err = consistency_mod.safe_resolve_within(root, rel_posix)
                if err or checked is None:
                    text_anon_hit = True
                    findings.append(_finding("PATH_ESCAPE_BLOCKED", "security", "BLOCKED",
                                             "Cannot inspect a linked text file.", location=rel_posix))
                    continue
                try:
                    content = checked.read_text(encoding="utf-8-sig")
                except (OSError, UnicodeDecodeError):
                    text_anon_hit = True
                    findings.append(_finding("PROJECT_TEXT_UNREADABLE", "anonymity", "UNKNOWN",
                                             "Could not inspect the configured text file.", location=rel_posix))
                    continue
                hits = documents_mod.scan_text_for_anonymity(content, rel_posix, profile, scope="project_text")
                if hits:
                    text_anon_hit = True
                    findings.extend(hits)
        if not text_anon_hit:
            findings.append(
                _finding(
                    "PROJECT_TEXT_ANONYMITY_OK",
                    "anonymity",
                    "PASS",
                    "No configured anonymity clues detected in scanned project text files.",
                    evidence={"redacted": True},
                )
            )

    return findings


def _discover_pdf_in_root(root: Path, profile: dict[str, Any]) -> tuple[Path | None, str | None]:
    default_rel = "paper/submission.pdf"
    resolved, err = consistency_mod.safe_resolve_within(root, default_rel)
    if not err and resolved is not None and resolved.is_file():
        return resolved, default_rel

    root_resolved = root.resolve(strict=False)
    for pat in profile.get("paper_patterns", ["paper/*.pdf"]):
        for candidate in sorted(root_resolved.glob(pat)):
            if candidate.is_symlink() or not candidate.is_file():
                continue
            rel_posix = candidate.relative_to(root_resolved).as_posix()
            safe, error = consistency_mod.safe_resolve_within(root, rel_posix)
            if not error and safe is not None:
                return safe, rel_posix
    return None, None


def _build_parser() -> _CleanArgumentParser:
    parser = _CleanArgumentParser(
        prog="check.py",
        description="Offline, read-only mathematical-modeling submission checker (unofficial; no OCR).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--format", dest="fmt", choices=["text", "json"], default="text", help="Output format.")
        p.add_argument("--profile", default=None, help="Built-in profile name or path to custom JSON profile.")

    p_doc = sub.add_parser("doctor", help="Check runtime environment and optional dependencies.")
    add_common(p_doc)

    p_proj = sub.add_parser("project", help="Check required directories, files, naming, and AI disclosure.")
    p_proj.add_argument("--root", required=True, help="Project root directory.")
    add_common(p_proj)

    p_paper = sub.add_parser("paper", help="Inspect submission PDF read-only.")
    p_paper.add_argument("--file", dest="file_path", required=True, help="Path to PDF file.")
    p_paper.add_argument("--root", default=None, help="Optional project root enforcing path containment.")
    add_common(p_paper)

    p_cons = sub.add_parser("consistency", help="Check metrics, asset manifests/duplicates, and run staleness.")
    p_cons.add_argument("--root", required=True, help="Project root directory.")
    add_common(p_cons)

    p_arch = sub.add_parser("archive", help="Inspect ZIP archive headers read-only without extraction.")
    p_arch.add_argument("--file", dest="file_path", required=True, help="Path to ZIP file.")
    p_arch.add_argument("--root", default=None, help="Optional project root enforcing path containment.")
    add_common(p_arch)

    p_all = sub.add_parser("all", help="Run project, paper, consistency, and optional archive checks.")
    p_all.add_argument("--root", required=True, help="Project root directory.")
    p_all.add_argument("--paper", dest="paper_file", default=None, help="Optional explicit PDF path inside --root.")
    p_all.add_argument("--archive", dest="archive_file", default=None, help="Optional explicit ZIP path inside --root.")
    add_common(p_all)

    return parser


def _detect_json_flag(argv: list[str]) -> str:
    for idx, tok in enumerate(argv):
        if tok == "--format=json":
            return "json"
        if tok == "--format" and idx + 1 < len(argv) and argv[idx + 1] == "json":
            return "json"
    return "text"


def _detect_command(argv: list[str]) -> str:
    valid = {"doctor", "project", "paper", "consistency", "archive", "all"}
    for tok in argv:
        if tok in valid:
            return tok
    return "doctor"


def main(argv: list[str] | None = None) -> int:
    # Ensure Chinese paths and messages render cleanly on Windows consoles.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass

    args_list = list(sys.argv[1:] if argv is None else argv)
    fallback_fmt = _detect_json_flag(args_list)
    fallback_cmd = _detect_command(args_list)

    try:
        parser = _build_parser()
        ns = parser.parse_args(args_list)
        fmt = ns.fmt
        cmd = ns.command
        profile_name, profile_source, profile = load_profile(ns.profile)

        capabilities: dict[str, Any] | None = None
        target_label: str | None = None
        findings: list[dict[str, Any]] = []

        if cmd == "doctor":
            findings, capabilities = _run_doctor()
        elif cmd == "project":
            root = _check_root_dir(ns.root)
            target_label = root.name
            findings = _check_project(root, profile)
        elif cmd == "paper":
            root = _check_root_dir(ns.root) if ns.root else None
            pdf_path, rel_label = _resolve_file_with_optional_root(ns.file_path, root, "PDF")
            target_label = rel_label
            findings = documents_mod.check_pdf_document(pdf_path, rel_label, profile)
        elif cmd == "consistency":
            root = _check_root_dir(ns.root)
            target_label = root.name
            paper_text: str | None = None
            pdf_path, pdf_rel = _discover_pdf_in_root(root, profile)
            if pdf_path is not None and pdf_rel is not None:
                _, paper_text = documents_mod.inspect_pdf_with_text(pdf_path, pdf_rel, profile)
            findings = consistency_mod.check_consistency(root, profile, paper_text=paper_text)
        elif cmd == "archive":
            root = _check_root_dir(ns.root) if ns.root else None
            arch_path, rel_label = _resolve_file_with_optional_root(ns.file_path, root, "Archive")
            target_label = rel_label
            findings = archive_mod.check_archive(arch_path, rel_label, profile)
        elif cmd == "all":
            root = _check_root_dir(ns.root)
            target_label = root.name
            findings.extend(_check_project(root, profile))

            paper_text = None
            if ns.paper_file:
                pdf_path, pdf_rel = _resolve_file_with_optional_root(ns.paper_file, root, "PDF")
            else:
                pdf_path, pdf_rel = _discover_pdf_in_root(root, profile)
            if pdf_path is not None and pdf_rel is not None:
                pdf_findings, paper_text = documents_mod.inspect_pdf_with_text(pdf_path, pdf_rel, profile)
                findings.extend(pdf_findings)
            else:
                findings.append(
                    _finding(
                        "PDF_MISSING",
                        "document",
                        "BLOCKED",
                        "No submission PDF was found under configured paper patterns.",
                        location="paper",
                    )
                )

            findings.extend(consistency_mod.check_consistency(root, profile, paper_text=paper_text))

            if ns.archive_file:
                arch_path, arch_rel = _resolve_file_with_optional_root(ns.archive_file, root, "Archive")
                findings.extend(archive_mod.check_archive(arch_path, arch_rel, profile))
            else:
                root_resolved = root.resolve(strict=False)
                zips = [p for p in sorted(root_resolved.glob("*.zip")) if not p.is_symlink() and p.is_file()]
                if zips:
                    for z in zips:
                        rel_z = z.relative_to(root_resolved).as_posix()
                        findings.extend(archive_mod.check_archive(z, rel_z, profile))
                elif profile.get("archive", {}).get("required_in_all", False):
                    findings.append(
                        _finding(
                            "ARCHIVE_MISSING",
                            "archive",
                            "BLOCKED",
                            "Archive is required by active profile, but no ZIP file was provided or discovered.",
                            location=None,
                        )
                    )
                else:
                    findings.append(
                        _finding(
                            "ARCHIVE_SKIPPED",
                            "archive",
                            "SKIPPED",
                            "No ZIP archive was provided or discovered at project root; archive check skipped.",
                            location=None,
                        )
                    )

        report = _build_report(cmd, profile_name, profile_source, target_label, findings, capabilities=capabilities)
        for key in ("profile", "target"):
            if key in report:
                report[key] = _redact_labels(report[key], profile)
        for finding in report["findings"]:
            for key in ("location", "message", "evidence"):
                if key in finding:
                    finding[key] = _redact_labels(finding[key], profile)
        return _emit(report, fmt)

    except _InputError as exc:
        report = _build_report(
            fallback_cmd,
            "unavailable",
            "none",
            None,
            [_finding(exc.finding_id, "input", exc.status, str(exc))],
            error_kind=exc.error_kind,
        )
        return _emit(report, fallback_fmt)


if __name__ == "__main__":
    raise SystemExit(main())
