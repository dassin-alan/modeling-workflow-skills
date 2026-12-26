"""Read-only PDF inspection, metadata checks, and redacted anonymity scanning."""

from __future__ import annotations

import importlib
import re
from pathlib import Path
from typing import Any

MAX_RAW_SCAN_BYTES = 16 * 1024 * 1024  # Bound memory for heuristic raw header scan.
_ENCRYPT_TOKEN_RE = re.compile(rb"/Encrypt\b")
_PDF_VERSION_RE = re.compile(rb"%PDF-(\d+\.\d+)")


def make_finding(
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


def load_pypdf() -> Any | None:
    """Import optional pypdf without installing anything; returns None if unavailable."""
    try:
        module = importlib.import_module("pypdf")
    except (ImportError, ModuleNotFoundError):
        return None
    if module is None or not hasattr(module, "PdfReader"):
        return None
    return module


def scan_text_for_anonymity(
    text: str,
    location: str,
    profile: dict[str, Any],
    *,
    scope: str = "content",
) -> list[dict[str, Any]]:
    """Detect anonymity clues using profile rules without ever echoing matched raw text."""
    anon_cfg = profile.get("anonymity", {})
    if not anon_cfg.get("enabled", True) or not text:
        return []

    findings: list[dict[str, Any]] = []
    def invalid_rule() -> None:
        findings.append(make_finding("ANON_INVALID_RULE", "anonymity", "BLOCKED",
                                     "Invalid anonymity rule or empty rule set.", location=location))

    rules = anon_cfg.get("rules", [])
    if not rules and not anon_cfg.get("custom_terms"):
        invalid_rule()
    for rule in rules:
        if not isinstance(rule, dict) or not all(
            isinstance(rule.get(k), str) and rule[k].strip() for k in ("id", "category", "pattern")
        ) or rule.get("severity") not in ("REVIEW", "BLOCKED"):
            invalid_rule()
            continue
        rule_id, category, severity = rule["id"], rule["category"], rule["severity"]
        try:
            pattern = re.compile(rule["pattern"])
        except (re.error, OverflowError, RecursionError):
            invalid_rule()
            continue

        matches = list(pattern.finditer(text))
        if matches:
            line_numbers = sorted({text.count("\n", 0, m.start()) + 1 for m in matches})[:20]
            findings.append(
                make_finding(
                    rule_id,
                    "anonymity",
                    severity,
                    f"Detected {len(matches)} potential '{category}' clue(s) (raw text redacted).",
                    location=location,
                    evidence={
                        "rule_id": rule_id,
                        "clue_category": category,
                        "scope": scope,
                        "match_count": len(matches),
                        "lines": line_numbers,
                        "redacted": True,
                    },
                )
            )

    custom_terms = anon_cfg.get("custom_terms", [])
    lowered_text = text.casefold()
    for idx, term in enumerate(custom_terms, start=1):
        if not isinstance(term, str) or not term.strip():
            invalid_rule()
            continue
        needle = term.casefold()
        count = lowered_text.count(needle)
        if count > 0:
            findings.append(
                make_finding(
                    f"ANON_CUSTOM_TERM_{idx}",
                    "anonymity",
                    "BLOCKED",
                    f"Detected {count} match(es) for custom anonymity term #{idx} (raw text redacted).",
                    location=location,
                    evidence={
                        "term_index": idx,
                        "clue_category": "custom_term",
                        "scope": scope,
                        "match_count": count,
                        "redacted": True,
                    },
                )
            )

    return findings


def _inspect_raw_header(pdf_path: Path, display_location: str) -> tuple[list[dict[str, Any]], bool, str | None]:
    """Perform safe read-only byte header validation and heuristic encryption check."""
    findings: list[dict[str, Any]] = []
    try:
        size = pdf_path.stat().st_size
    except OSError as exc:
        return (
            [
                make_finding(
                    "PDF_UNREADABLE",
                    "document",
                    "BLOCKED",
                    f"Unable to stat PDF file ({type(exc).__name__}).",
                    location=display_location,
                )
            ],
            False,
            None,
        )

    if size == 0:
        return (
            [
                make_finding(
                    "PDF_EMPTY",
                    "document",
                    "BLOCKED",
                    "PDF file is empty (0 bytes).",
                    location=display_location,
                    evidence={"size_bytes": 0},
                )
            ],
            False,
            None,
        )

    try:
        with pdf_path.open("rb") as fh:
            head = fh.read(1024)
            tail_bytes = b""
            if size <= MAX_RAW_SCAN_BYTES:
                fh.seek(0)
                sample = fh.read(MAX_RAW_SCAN_BYTES)
            else:
                fh.seek(max(0, size - 65536))
                tail_bytes = fh.read(65536)
                sample = head + b"\n" + tail_bytes
    except OSError as exc:
        return (
            [
                make_finding(
                    "PDF_UNREADABLE",
                    "document",
                    "BLOCKED",
                    f"Unable to read PDF file ({type(exc).__name__}).",
                    location=display_location,
                )
            ],
            False,
            None,
        )

    if not head.startswith(b"%PDF-"):
        return (
            [
                make_finding(
                    "PDF_INVALID_HEADER",
                    "document",
                    "BLOCKED",
                    "File does not begin with a valid %PDF- header.",
                    location=display_location,
                    evidence={"size_bytes": size},
                )
            ],
            False,
            None,
        )

    version_match = _PDF_VERSION_RE.search(head)
    pdf_version = version_match.group(1).decode("ascii", errors="ignore") if version_match else None
    heuristic_encrypted = bool(_ENCRYPT_TOKEN_RE.search(sample))
    return findings, heuristic_encrypted, pdf_version


def inspect_pdf_with_text(
    pdf_path: Path,
    display_location: str,
    profile: dict[str, Any],
) -> tuple[list[dict[str, Any]], str | None]:
    """Inspect a PDF read-only and return (findings, extracted_text_or_None)."""
    anon_name_findings = scan_text_for_anonymity(display_location, "[PDF]", profile, scope="filename")
    if anon_name_findings:
        display_location = "[PDF]"
    if not pdf_path.exists():
        return (
            [
                make_finding(
                    "PDF_MISSING",
                    "document",
                    "BLOCKED",
                    "PDF file does not exist.",
                    location=display_location,
                )
            ],
            None,
        )

    if not pdf_path.is_file():
        return (
            [
                make_finding(
                    "PDF_NOT_A_FILE",
                    "document",
                    "BLOCKED",
                    "Target PDF path is not a regular file.",
                    location=display_location,
                )
            ],
            None,
        )

    header_findings, heuristic_encrypted, pdf_version = _inspect_raw_header(pdf_path, display_location)
    if header_findings:
        return header_findings, None

    findings: list[dict[str, Any]] = []
    findings.extend(anon_name_findings)

    pypdf_mod = load_pypdf()
    if pypdf_mod is None:
        if heuristic_encrypted:
            findings.append(
                make_finding(
                    "PDF_ENCRYPTED",
                    "document",
                    "UNKNOWN",
                    "Raw PDF bytes indicate possible encryption; cannot inspect content offline without decryption.",
                    location=display_location,
                    evidence={"pdf_version": pdf_version, "heuristic": True},
                )
            )
        findings.append(
            make_finding(
                "PDF_CONTENT_INSPECTION",
                "document",
                "UNKNOWN",
                "Optional dependency 'pypdf' is not installed; page count, text extraction, metadata, and body anonymity checks were NOT executed (no OCR supported).",
                location=display_location,
                evidence={
                    "pdf_version": pdf_version,
                    "pypdf_available": False,
                    "inspected": False,
                    "ocr_supported": False,
                },
            )
        )
        return findings, None

    pdf_cfg = profile.get("pdf", {})
    min_pages = pdf_cfg.get("min_pages", 1)
    max_pages = pdf_cfg.get("max_pages")
    min_chars_per_page = int(pdf_cfg.get("min_chars_per_page", 20))
    check_metadata = bool(pdf_cfg.get("check_metadata", True))
    metadata_fields = list(pdf_cfg.get("metadata_fields", ["Author", "Creator", "Producer", "Subject", "Keywords", "Title"]))
    forbidden_nonempty = [str(f) for f in pdf_cfg.get("metadata_forbidden_fields_nonempty", [])]

    try:
        with pdf_path.open("rb") as fh:
            reader = pypdf_mod.PdfReader(fh)
            if bool(getattr(reader, "is_encrypted", False)):
                findings.append(
                    make_finding(
                        "PDF_ENCRYPTED",
                        "document",
                        "UNKNOWN",
                        "PDF is encrypted; page text, metadata, and anonymity checks could not be executed.",
                        location=display_location,
                        evidence={"pdf_version": pdf_version, "pypdf_available": True, "encrypted": True},
                    )
                )
                return findings, None

            pages = list(getattr(reader, "pages", []))
            page_count = len(pages)
            if min_pages is not None and page_count < int(min_pages):
                findings.append(
                    make_finding(
                        "PDF_PAGE_LIMIT",
                        "document",
                        "BLOCKED",
                        f"PDF has {page_count} page(s), fewer than minimum {min_pages}.",
                        location=display_location,
                        evidence={"page_count": page_count, "min_pages": int(min_pages)},
                    )
                )
            elif max_pages is not None and page_count > int(max_pages):
                findings.append(
                    make_finding(
                        "PDF_PAGE_LIMIT",
                        "document",
                        "BLOCKED",
                        f"PDF has {page_count} page(s), exceeding maximum {max_pages}.",
                        location=display_location,
                        evidence={"page_count": page_count, "max_pages": int(max_pages)},
                    )
                )
            else:
                findings.append(
                    make_finding(
                        "PDF_PAGE_LIMIT",
                        "document",
                        "PASS",
                        f"PDF page count ({page_count}) is within configured bounds.",
                        location=display_location,
                        evidence={"page_count": page_count, "min_pages": min_pages, "max_pages": max_pages},
                    )
                )

            extracted_pages: list[str] = []
            page_errors = 0
            anon_body_found = False
            for page_idx, page in enumerate(pages, start=1):
                try:
                    raw_text = page.extract_text() or ""
                except Exception:
                    raw_text = ""
                    page_errors += 1
                extracted_pages.append(raw_text)
                page_anon = scan_text_for_anonymity(
                    raw_text,
                    f"{display_location}#page={page_idx}",
                    profile,
                    scope="pdf_text",
                )
                if page_anon:
                    anon_body_found = True
                    findings.extend(page_anon)

            combined_text = "\n".join(extracted_pages)
            total_non_ws = len("".join(combined_text.split()))
            avg_chars = (total_non_ws / page_count) if page_count > 0 else 0.0

            sparse = not total_non_ws or any(
                len("".join(page.split())) < max(min_chars_per_page, 1) for page in extracted_pages
            )
            if page_errors > 0:
                findings.append(
                    make_finding(
                        "PDF_TEXT_EXTRACTION_ERROR",
                        "document",
                        "UNKNOWN",
                        f"Text extraction failed on {page_errors} page(s); manual inspection is required.",
                        location=display_location,
                        evidence={"page_errors": page_errors, "page_count": page_count},
                    )
                )
            elif sparse:
                findings.append(
                    make_finding(
                        "PDF_LOW_TEXT_NO_OCR",
                        "document",
                        "REVIEW" if pdf_cfg.get("require_extractable_text", True) else "SKIPPED",
                        "PDF has little or no extractable text. This tool does not perform OCR; review scanned pages manually.",
                        location=display_location,
                        evidence={
                            "page_count": page_count,
                            "non_whitespace_chars": total_non_ws,
                            "avg_chars_per_page": round(avg_chars, 2),
                            "min_chars_per_page": min_chars_per_page,
                            "ocr_supported": False,
                        },
                    )
                )
            else:
                findings.append(
                    make_finding(
                        "PDF_CONTENT_INSPECTION",
                        "document",
                        "PASS",
                        f"Extracted readable text from {page_count} page(s).",
                        location=display_location,
                        evidence={
                            "pdf_version": pdf_version,
                            "page_count": page_count,
                            "non_whitespace_chars": total_non_ws,
                            "pypdf_available": True,
                        },
                    )
                )

            metadata_anon_found = False
            metadata_blocked_field = False
            if check_metadata:
                raw_meta = getattr(reader, "metadata", None) or {}
                present_fields: list[str] = []
                for field in metadata_fields:
                    val = raw_meta.get(f"/{field}")
                    if val is None:
                        val = raw_meta.get(field)
                    if val is None:
                        continue
                    text_val = str(val).strip()
                    if not text_val:
                        continue
                    present_fields.append(field)
                    if field in forbidden_nonempty:
                        metadata_blocked_field = True
                        findings.append(
                            make_finding(
                                "PDF_METADATA_FORBIDDEN_FIELD",
                                "anonymity",
                                "BLOCKED",
                                f"PDF metadata field '{field}' must be empty under the active profile (value redacted).",
                                location=f"{display_location}#metadata:{field}",
                                evidence={"field": field, "redacted": True},
                            )
                        )
                    meta_anon = scan_text_for_anonymity(
                        text_val,
                        f"{display_location}#metadata:{field}",
                        profile,
                        scope="pdf_metadata",
                    )
                    if meta_anon:
                        metadata_anon_found = True
                        findings.extend(meta_anon)

                if not metadata_anon_found and not metadata_blocked_field:
                    findings.append(
                        make_finding(
                            "PDF_METADATA",
                            "document",
                            "PASS",
                            "PDF metadata checked with no configured violations or anonymity clues.",
                            location=display_location,
                            evidence={"present_fields": present_fields},
                        )
                    )

            if not profile.get("anonymity", {}).get("enabled", True):
                findings.append(make_finding("PDF_ANONYMITY", "anonymity", "SKIPPED",
                                             "Anonymity rules disabled.", location=display_location))
            elif sparse or page_errors:
                findings.append(make_finding("PDF_ANONYMITY", "anonymity", "UNKNOWN",
                                             "Some pages require manual inspection.", location=display_location))
            elif not anon_name_findings and not anon_body_found and not metadata_anon_found and not metadata_blocked_field:
                findings.append(
                    make_finding(
                        "PDF_ANONYMITY",
                        "anonymity",
                        "PASS",
                        "No configured anonymity clues detected in PDF filename, metadata, or extracted text.",
                        location=display_location,
                        evidence={"redacted": True},
                    )
                )

            return findings, None if sparse or page_errors else combined_text
    except Exception as exc:
        return (
            [
                make_finding(
                    "PDF_PARSE_ERROR",
                    "document",
                    "BLOCKED",
                    f"Failed to parse PDF structure ({type(exc).__name__}).",
                    location=display_location,
                    evidence={"pdf_version": pdf_version, "error_type": type(exc).__name__},
                )
            ],
            None,
        )


def check_pdf_document(
    pdf_path: Path,
    display_location: str,
    profile: dict[str, Any],
) -> list[dict[str, Any]]:
    """Public check helper returning PDF findings list."""
    findings, _ = inspect_pdf_with_text(pdf_path, display_location, profile)
    return findings
