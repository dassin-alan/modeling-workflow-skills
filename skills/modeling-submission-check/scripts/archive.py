"""Read-only, non-extracting ZIP archive safety inspector."""

from __future__ import annotations

import posixpath
import re
import stat
import zipfile
from pathlib import Path
from typing import Any

from documents import scan_text_for_anonymity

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


def _is_unsafe_archive_path(raw_name: str) -> tuple[bool, str, str]:
    """Validate an archive entry name without touching the filesystem.

    Returns (is_unsafe, reason, normalized_posix_name).
    """
    if "\x00" in raw_name:
        return True, "Entry name contains NUL byte.", raw_name.replace("\x00", "\\x00")
    slash_name = raw_name.replace("\\", "/")
    if slash_name.startswith("/") or slash_name.startswith("//"):
        return True, "Absolute or UNC path is not permitted in archive.", slash_name
    if _DRIVE_PREFIX_RE.match(slash_name):
        return True, "Drive-prefixed path is not permitted in archive.", slash_name

    segments = slash_name.split("/")
    if any(seg == ".." for seg in segments):
        return True, "Parent traversal ('..') is not permitted in archive.", slash_name

    normalized = posixpath.normpath(slash_name)
    if not normalized.strip() or normalized.strip() == ".":
        return True, "Missing archive entry name.", slash_name
    if normalized == ".." or normalized.startswith("../"):
        return True, "Normalized path escapes archive root.", slash_name
    if slash_name.endswith("/") and not normalized.endswith("/"):
        normalized = normalized + "/"
    return False, "", normalized


def check_archive(
    archive_path: Path,
    display_location: str,
    profile: dict[str, Any],
) -> list[dict[str, Any]]:
    """Inspect a ZIP archive via central directory headers only; never extract or decompress entries."""
    name_hits = scan_text_for_anonymity(display_location, "[ZIP]", profile, scope="filename")
    if name_hits:
        display_location = "[ZIP]"
    if not archive_path.exists():
        return [_finding("ARCHIVE_MISSING", "archive", "BLOCKED", "Archive file does not exist.", location=display_location)]
    if not archive_path.is_file():
        return [_finding("ARCHIVE_NOT_A_FILE", "archive", "BLOCKED", "Archive target is not a regular file.", location=display_location)]

    cfg = profile.get("archive", {})
    max_entries = int(cfg.get("max_entries", 5000))
    max_uncompressed = int(cfg.get("max_uncompressed_bytes", 512 * 1024 * 1024))
    max_single = int(cfg.get("max_single_file_bytes", 100 * 1024 * 1024))
    max_ratio = float(cfg.get("max_compression_ratio", 100.0))
    ratio_min_bytes = int(cfg.get("ratio_check_min_bytes", 65536))
    forbidden_exts = {str(e).lower() for e in cfg.get("forbidden_extensions", [])}
    forbidden_names = {str(n).casefold() for n in cfg.get("forbidden_names", [])}
    nested_exts = {str(e).lower() for e in cfg.get("disallowed_archive_nesting", [])}
    required_root_files = [str(p).replace("\\", "/") for p in cfg.get("require_root_files", [])]

    try:
        zf_ctx = zipfile.ZipFile(archive_path, mode="r")
    except (zipfile.BadZipFile, OSError, ValueError, EOFError, RuntimeError) as exc:
        return [
            _finding(
                "ARCHIVE_INVALID",
                "archive",
                "BLOCKED",
                f"Archive is not a readable valid ZIP file ({type(exc).__name__}).",
                location=display_location,
                evidence={"error_type": type(exc).__name__},
            )
        ]

    findings = list(name_hits)
    with zf_ctx as zf:
        try:
            infos = zf.infolist()
        except (zipfile.BadZipFile, OSError, ValueError, EOFError, RuntimeError) as exc:
            return [
                _finding(
                    "ARCHIVE_INVALID",
                    "archive",
                    "BLOCKED",
                    f"Failed to read ZIP central directory ({type(exc).__name__}).",
                    location=display_location,
                )
            ]

        entry_count = len(infos)
        if not entry_count or all(item.filename.endswith("/") for item in infos):
            findings.append(_finding("ARCHIVE_EMPTY", "archive", "BLOCKED",
                                     "No files in archive.", location=display_location))
        safety_issue = bool(findings)
        limit_issue = False

        if entry_count > max_entries:
            limit_issue = True
            findings.append(
                _finding(
                    "ARCHIVE_TOO_MANY_ENTRIES",
                    "archive",
                    "BLOCKED",
                    f"Archive contains {entry_count} entries, exceeding limit {max_entries}.",
                    location=display_location,
                    evidence={"entry_count": entry_count, "max_entries": max_entries},
                )
            )

        seen_exact: set[str] = set()
        seen_folded: dict[str, str] = {}
        total_uncompressed = 0

        for index, info in enumerate(infos, 1):
            raw_name = info.orig_filename
            entry_location = f"{display_location}!entry-{index}"
            anon_findings = scan_text_for_anonymity(raw_name, entry_location, profile, scope="archive_entry_name")
            if anon_findings:
                safety_issue = True
                findings.extend(anon_findings)
            unsafe, reason, norm_name = _is_unsafe_archive_path(raw_name)
            if unsafe:
                safety_issue = True
                findings.append(
                    _finding(
                        "ARCHIVE_UNSAFE_PATH",
                        "security",
                        "BLOCKED",
                        f"{reason} Entry was not extracted or decompressed.",
                        location=entry_location,
                        evidence={"entry_safe": False, "decompressed": False},
                    )
                )
                continue

            # Detect Unix symlinks and special device/FIFO/socket entries via external_attr.
            unix_mode = info.external_attr >> 16
            file_type = stat.S_IFMT(unix_mode) if unix_mode else 0
            if file_type == stat.S_IFLNK:
                safety_issue = True
                findings.append(
                    _finding(
                        "ARCHIVE_SYMLINK_ENTRY",
                        "security",
                        "BLOCKED",
                        "Symbolic link entry is forbidden in submission archive; entry was not extracted.",
                        location=entry_location,
                        evidence={"decompressed": False},
                    )
                )
                continue
            if file_type in {stat.S_IFIFO, stat.S_IFSOCK, stat.S_IFBLK, stat.S_IFCHR}:
                safety_issue = True
                findings.append(
                    _finding(
                        "ARCHIVE_SPECIAL_ENTRY",
                        "security",
                        "BLOCKED",
                        "Special filesystem entry (FIFO/socket/device) is forbidden in archive.",
                        location=entry_location,
                        evidence={"decompressed": False, "mode_octal": oct(unix_mode)},
                    )
                )
                continue

            if info.flag_bits & 0x1:
                safety_issue = True
                findings.append(
                    _finding(
                        "ARCHIVE_ENCRYPTED_ENTRY",
                        "archive",
                        "UNKNOWN",
                        "Encrypted archive entry cannot be verified offline; entry was not decompressed.",
                        location=entry_location,
                        evidence={"decompressed": False},
                    )
                )

            if norm_name in seen_exact:
                safety_issue = True
                findings.append(
                    _finding(
                        "ARCHIVE_DUPLICATE_ENTRY",
                        "archive",
                        "BLOCKED",
                        "Duplicate normalized entry path found in archive.",
                        location=entry_location,
                    )
                )
            else:
                seen_exact.add(norm_name)
                folded = norm_name.casefold()
                if folded in seen_folded and seen_folded[folded] != norm_name:
                    safety_issue = True
                    findings.append(
                        _finding(
                            "ARCHIVE_CASE_COLLISION",
                            "archive",
                            "REVIEW",
                            "Case-insensitive entry name collision detected across archive paths.",
                            location=entry_location,
                            evidence={"case_collision": True},
                        )
                    )
                else:
                    seen_folded[folded] = norm_name

            clean_segments = [seg for seg in norm_name.split("/") if seg and seg != "."]
            matched_forbidden = next((seg for seg in clean_segments if seg.casefold() in forbidden_names), None)
            if matched_forbidden is not None:
                safety_issue = True
                findings.append(
                    _finding(
                        "ARCHIVE_FORBIDDEN_NAME",
                        "archive",
                        "BLOCKED",
                        f"Forbidden file or directory name '{matched_forbidden}' found in archive.",
                        location=entry_location,
                    )
                )

            is_dir = info.is_dir() or norm_name.endswith("/")
            if not is_dir:
                ext = posixpath.splitext(norm_name)[1].lower()
                if ext in forbidden_exts:
                    safety_issue = True
                    findings.append(
                        _finding(
                            "ARCHIVE_FORBIDDEN_EXTENSION",
                            "archive",
                            "BLOCKED",
                            f"Forbidden file extension '{ext}' found in archive.",
                            location=entry_location,
                            evidence={"extension": ext},
                        )
                    )
                elif ext in nested_exts:
                    safety_issue = True
                    findings.append(
                        _finding(
                            "ARCHIVE_NESTED_ARCHIVE",
                            "archive",
                            "REVIEW",
                            f"Nested archive extension '{ext}' detected; review whether nested archives are allowed.",
                            location=entry_location,
                            evidence={"extension": ext},
                        )
                    )

            # Size & compression-ratio bomb checks strictly from headers (no decompression).
            if info.file_size < 0 or info.compress_size < 0:
                limit_issue = True
                findings.append(
                    _finding(
                        "ARCHIVE_INVALID_HEADER",
                        "security",
                        "BLOCKED",
                        "Archive entry reports negative size metadata; entry skipped.",
                        location=entry_location,
                        evidence={"decompressed": False},
                    )
                )
                continue

            total_uncompressed += info.file_size
            if info.file_size > max_single:
                limit_issue = True
                findings.append(
                    _finding(
                        "ARCHIVE_FILE_TOO_LARGE",
                        "security",
                        "BLOCKED",
                        f"Archive entry declared size ({info.file_size} bytes) exceeds limit ({max_single} bytes).",
                        location=entry_location,
                        evidence={"file_size": info.file_size, "max_single_file_bytes": max_single, "decompressed": False},
                    )
                )

            if info.file_size >= ratio_min_bytes:
                if info.compress_size == 0 or (info.file_size / info.compress_size) > max_ratio:
                    ratio_val = None if info.compress_size == 0 else round(info.file_size / info.compress_size, 2)
                    limit_issue = True
                    findings.append(
                        _finding(
                            "ARCHIVE_SUSPICIOUS_RATIO",
                            "security",
                            "BLOCKED",
                            "Archive entry compression ratio exceeds safety threshold; entry was not decompressed.",
                            location=entry_location,
                            evidence={
                                "file_size": info.file_size,
                                "compress_size": info.compress_size,
                                "ratio": ratio_val,
                                "max_compression_ratio": max_ratio,
                                "decompressed": False,
                            },
                        )
                    )


        if total_uncompressed > max_uncompressed:
            limit_issue = True
            findings.append(
                _finding(
                    "ARCHIVE_TOTAL_TOO_LARGE",
                    "security",
                    "BLOCKED",
                    f"Archive total declared uncompressed size ({total_uncompressed} bytes) exceeds limit ({max_uncompressed} bytes).",
                    location=display_location,
                    evidence={
                        "total_uncompressed_bytes": total_uncompressed,
                        "max_uncompressed_bytes": max_uncompressed,
                        "decompressed": False,
                    },
                )
            )

        for req in required_root_files:
            if req not in seen_exact:
                safety_issue = True
                findings.append(
                    _finding(
                        "ARCHIVE_REQUIRED_MISSING",
                        "archive",
                        "BLOCKED",
                        f"Required entry '{req}' is missing from archive.",
                        location=display_location,
                        evidence={"required_entry": req},
                    )
                )

        if not safety_issue:
            findings.append(
                _finding(
                    "ARCHIVE_SAFETY_CHECK",
                    "archive",
                    "PASS",
                    f"Inspected {entry_count} archive header(s) read-only with no unsafe paths, symlinks, encrypted entries, or forbidden files.",
                    location=display_location,
                    evidence={"entry_count": entry_count, "extracted": False, "decompressed": False},
                )
            )
        if not limit_issue:
            findings.append(
                _finding(
                    "ARCHIVE_LIMITS_CHECK",
                    "archive",
                    "PASS",
                    "Archive entry count, declared sizes, and compression ratios are within safety limits.",
                    location=display_location,
                    evidence={
                        "entry_count": entry_count,
                        "total_uncompressed_bytes": total_uncompressed,
                        "max_compression_ratio": max_ratio,
                        "decompressed": False,
                    },
                )
            )

    return findings
