# Pre-Submission Check Workflow

This document describes the recommended offline read-only verification workflow and status semantics.

## 1. Environment Check (`doctor`)

Run `doctor` first to verify Python version (`>= 3.12`), built-in reference files, and whether optional `pypdf` is available:

```bash
python skills/modeling-submission-check/scripts/check.py doctor --format json
```

- When `pypdf` is unavailable, `doctor` returns `REVIEW` (`1`) with `capabilities.pdf_text_extraction: false` and `capabilities.ocr: false`.
- When Python is older than 3.12 or built-in references are missing, `doctor` returns `BLOCKED` (`2`).

## 2. Targeted or Full Inspection

Run targeted checks while iterating, then run `all` before final packaging:

```bash
python skills/modeling-submission-check/scripts/check.py project --root <project-dir>
python skills/modeling-submission-check/scripts/check.py consistency --root <project-dir>
python skills/modeling-submission-check/scripts/check.py paper --file <project-dir>/paper/submission.pdf --root <project-dir>
python skills/modeling-submission-check/scripts/check.py archive --file <bundle.zip> --root <project-dir>
python skills/modeling-submission-check/scripts/check.py all --root <project-dir> --archive <bundle.zip> --format json
```

## 3. Exit Code Semantics & Precedence

| Exit Code | Status | Aggregation Rank | Meaning |
| --- | --- | --- | --- |
| `2` | `BLOCKED` | Highest | Definite failure, missing required item, mismatch, unsafe path/archive, or input/profile error. |
| `3` | `UNKNOWN` | Second | Required check incomplete (missing `pypdf`, encrypted PDF or ZIP entry, unparseable input). |
| `1` | `REVIEW` | Third | Manual review advised (anonymity clue, duplicate asset, orphan file, runtime drift, low-text PDF/no OCR). |
| `0` | `PASS` | Fourth | All executed checks passed cleanly. |
| — | `SKIPPED` | Non-blocking | Optional source absent (counted under `summary.skipped`, never counted as `pass`). |

Precedence guarantees two safety properties:
1. An uninspected PDF (`UNKNOWN`) is never reported as `PASS` or `REVIEW`.
2. A concrete blocker (`BLOCKED`) is never hidden behind an `UNKNOWN` warning.

## 4. Safety & Privacy Invariants

- **Offline & read-only:** The CLI never makes network requests, never writes files, and never modifies project contents.
- **Root containment:** When `--root` is supplied, every manifest reference, CLI file path, and directory traversal entry is validated to remain strictly inside `--root` without following symlinks.
- **No archive extraction:** ZIP inspection reads central-directory headers only. Malicious paths, symlinks, oversized files, and suspicious compression ratios are never decompressed.
- **Redacted anonymity output:** Findings record rule ID, clue category, location, line numbers, and match count only. Raw matched text is omitted in both text and JSON formats.
- **No OCR:** Image-only PDFs must be reviewed visually outside this tool.
