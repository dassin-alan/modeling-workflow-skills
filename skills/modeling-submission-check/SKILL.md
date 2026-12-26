---
name: modeling-submission-check
description: Offline, read-only pre-submission checker for mathematical-modeling deliverables covering folder structure, naming hygiene, AI disclosure JSON, PDF readability/metadata/anonymity clues (no OCR), metric consistency against JSON/CSV results, figure/attachment manifests and duplicates, run-manifest staleness, and non-extracting ZIP safety checks.
---

# Modeling Submission Check

An **unofficial**, independent, **read-only**, **offline** pre-submission checker for mathematical-modeling project directories and ZIP bundles.

> **Important Boundaries**
> - **Unofficial:** Not affiliated with or endorsed by any modeling competition organizer. Always confirm final rules against your target venue's official notice.
> - **No OCR:** Scanned or image-only PDFs cannot be read for text. When `pypdf` is absent or extracted text is too sparse, the checker reports `UNKNOWN` (exit `3`) or `REVIEW` (exit `1`), never a false `PASS` (`0`).
> - **Redacted anonymity checks:** Potential author/contact/affiliation clues are reported by rule ID, category, location, and match count only—matched raw text is never printed.
> - **No extraction & root containment:** ZIP archives are inspected via headers only (never extracted or decompressed). Paths or symlinks escaping `--root` are blocked.

## Requirements

- Python 3.12+ (standard library only for core checks).
- Optional: `pypdf` (user-installed) for PDF page count, text extraction, metadata, and body anonymity scanning.

## Commands

Run from this skill directory (or pass the path to `scripts/check.py`):

```bash
python scripts/check.py doctor [--format text|json]
python scripts/check.py project --root <project-dir> [--profile <name-or-json>] [--format text|json]
python scripts/check.py paper --file <submission.pdf> [--root <project-dir>] [--profile <name-or-json>] [--format text|json]
python scripts/check.py consistency --root <project-dir> [--profile <name-or-json>] [--format text|json]
python scripts/check.py archive --file <bundle.zip> [--root <project-dir>] [--profile <name-or-json>] [--format text|json]
python scripts/check.py all --root <project-dir> [--paper <pdf>] [--archive <zip>] [--profile <name-or-json>] [--format text|json]
```

## Exit Codes & Precedence

| Code | Status | Meaning |
| --- | --- | --- |
| `0` | `PASS` | All executed checks passed with no warnings or gaps. |
| `1` | `REVIEW` | No blockers or unverified required checks, but manual review is advised. |
| `2` | `BLOCKED` | Missing required artifact, mismatch, unsafe path/archive, invalid input/profile, or hard rule failure. |
| `3` | `UNKNOWN` | Verification could not finish (e.g., missing `pypdf`, encrypted PDF, encrypted ZIP entry, unparseable source). |

Precedence order: `BLOCKED` > `UNKNOWN` > `REVIEW` > `PASS`.

## Agent Workflow

1. Run `doctor --format json` first to verify Python version and whether `pypdf` is available.
2. Run `all --root <project-dir> --format json` (and pass `--archive <bundle.zip>` when a package exists).
3. Summarize `BLOCKED` items first, then `UNKNOWN` items (never treat `UNKNOWN` as passed), then `REVIEW` items.
4. For anonymity findings, never reconstruct or paste the redacted source text into external logs.
5. Re-run after the user fixes issues. Do not modify or extract user files during inspection.

## Bundled References

- `references/profiles.json` — Built-in profiles (`default`, `anonymous-review`, `minimal`).
- `references/report-schema.json` — JSON Schema (Draft 2020-12) for `--format json` output.
- `references/troubleshooting.md` — Remediation guide for common findings and exit codes.
