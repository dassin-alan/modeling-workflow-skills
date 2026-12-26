# Troubleshooting Guide

This guide explains common findings, exit codes, and remediation steps for `modeling-submission-check`.

## Exit Code `3` (`UNKNOWN`)

### `DOCTOR_OPTIONAL_PYPDF` / `PDF_CONTENT_INSPECTION`

- **Cause:** Optional `pypdf` is not installed in the active Python environment.
- **Behavior:** Raw `%PDF-` header validation still runs, but page count, text extraction, metadata, and PDF body anonymity scanning are marked `UNKNOWN` so an uninspected PDF is never misreported as `PASS`.
- **Action:** Either run inside an environment that already has `pypdf` installed, or inspect the PDF manually (page count, text searchability, metadata fields, and anonymity).

### `PDF_ENCRYPTED` / `ARCHIVE_ENCRYPTED_ENTRY`

- **Cause:** The PDF or one or more ZIP entries are encrypted.
- **Action:** Produce an unencrypted submission copy if permitted by your venue rules, or review contents manually. The checker does not attempt decryption.

### `CONSISTENCY_PAPER_SOURCE_UNKNOWN`

- **Cause:** Neither `paper/claims.json`, inline text drafts (`paper/paper.md`, `paper/draft.txt`), nor extractable PDF text were available to verify metrics against `results/metrics.json` / `results/summary.csv`.
- **Action:** Provide a structured `paper/claims.json`, ensure PDF text is extractable with `pypdf`, or verify reported values manually.

## Exit Code `2` (`BLOCKED`)

### `PATH_ESCAPE_BLOCKED` / `PROJECT_SYMLINK_BLOCKED`

- **Cause:** A manifest entry, CLI path with `--root`, or filesystem entry attempted to traverse above `--root` (`..`, absolute/drive path) or used a symlink.
- **Action:** Replace symlinks and escaping paths with real relative paths inside the project root.

### `ARCHIVE_UNSAFE_PATH` / `ARCHIVE_SYMLINK_ENTRY` / `ARCHIVE_SUSPICIOUS_RATIO`

- **Cause:** A ZIP header contained Zip Slip traversal (`..`), absolute/drive paths, Unix symlink/special modes, or a suspicious compression ratio / oversized declared size.
- **Behavior:** The archive is never extracted and abnormal entries are never decompressed.
- **Action:** Rebuild the archive cleanly from a staged directory containing only intended regular files.

### `METRIC_MISMATCH_JSON` / `METRIC_MISMATCH_CSV` / `RESULTS_CROSS_FORMAT_MISMATCH`

- **Cause:** A claimed metric in `paper/claims.json` or paper text differs from `results/metrics.json` / `results/summary.csv` beyond `abs_tolerance` / `rel_tolerance`, or JSON and CSV disagree.
- **Action:** Re-run your result generation pipeline and synchronize all tables, text, and claims.

### `INPUT_DIGEST_MISMATCH` / `OUTPUT_DIGEST_MISMATCH`

- **Cause:** SHA-256 checksums of tracked inputs or outputs no longer match `results/run_manifest.json`.
- **Action:** Re-run modeling scripts on the current inputs and regenerate `results/run_manifest.json`.

### `PROFILE_INVALID` / `CLI_ARGUMENT_ERROR` / `ROOT_NOT_FOUND`

- **Cause:** Malformed CLI flags, missing target path, invalid custom profile JSON, or unknown `extends` base profile.
- **Action:** Check command syntax and compare custom JSON fields against `docs/configuration.md`.

## Exit Code `1` (`REVIEW`)

### `PDF_LOW_TEXT_NO_OCR`

- **Cause:** Average extractable characters per page fell below `pdf.min_chars_per_page`.
- **Note:** This tool has **no OCR support**. Scanned/image-only PDFs must be reviewed visually.

### `ANON_*` (Anonymity Clues)

- **Behavior:** Only rule ID, category, location, line numbers, and match count are reported; raw matched text is intentionally omitted.
- **Action:** Open the referenced location locally and inspect whether personal, school, advisor, contact, or repository identifiers should be removed.

### `ASSET_DUPLICATE` / `ASSET_UNREFERENCED`

- **Cause:** Multiple assets share identical SHA-256 content, or files exist in `figures/` / `attachments/` without manifest entries.
- **Action:** Confirm no duplicate figure was saved under two filenames and clean up obsolete files.

### `RUNTIME_VERSION_DRIFT`

- **Cause:** Recorded Python version in `results/run_manifest.json` differs from the active Python runtime at the configured `python_match_level` (default `minor`).
- **Action:** Confirm whether numerical results are sensitive to the Python version difference, or re-run in the recorded environment.

## Windows Console & Chinese Paths

- Scripts explicitly open JSON/CSV/text files with UTF-8 (`utf-8-sig`) and reconfigure `stdout`/`stderr` to UTF-8 with safe fallback replacement so Chinese directory names and spaces work reliably.
