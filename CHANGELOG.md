# Changelog

All notable changes to this project will be documented in this file.

## Unreleased

- Add Paper Trace, a standalone offline skill for tracing marked manuscript claims to frozen table rows and figure inputs.
- Include six synthetic handoffs, a separate frozen source and CLI regression tests. The existing submission checker retains its commands and report format.

## [0.1.0] - 2026-12-26

### Added

- Standalone copyable skill `skills/modeling-submission-check/` (`SKILL.md`, `agents/openai.yaml`, `scripts/`, `references/`).
- Offline read-only CLI (`scripts/check.py`) with subcommands `doctor`, `project`, `paper`, `consistency`, `archive`, and `all`, supporting `--format text|json`, `--profile`, and deterministic exit codes (`0 PASS`, `1 REVIEW`, `2 BLOCKED`, `3 UNKNOWN`).
- PDF inspection module (`scripts/documents.py`) with `%PDF-` header validation, encryption detection, optional `pypdf` integration, low-text no-OCR warnings, metadata checks, and redacted anonymity clue scanning (matched raw strings never emitted).
- Consistency module (`scripts/consistency.py`) validating metric claims against JSON/CSV results, cross-format JSON/CSV agreement, figure/attachment manifest completeness and SHA-256 duplicates/orphans, run-manifest digest staleness, Python runtime version drift, and strict root path containment.
- Non-extracting ZIP archive safety inspector (`scripts/archive.py`) checking central-directory headers only for path traversal, symlinks/special modes, encrypted entries, duplicate/case-colliding names, forbidden files/extensions, nested archives, and size/compression-ratio limits.
- Built-in profiles (`default`, `anonymous-review`, `minimal`), JSON Schema (`report-schema.json`), and troubleshooting guide.
- Synthetic example projects (`examples/valid-project`, `examples/missing-evidence`, `examples/inconsistent-results`) and offline `unittest` suite covering valid, adversarial, Chinese-space-path, and standalone-copy scenarios.
- Bilingual documentation (`README.md`, `README.zh-CN.md`) and guides (`docs/workflow.md`, `docs/configuration.md`, `docs/upstream-skills.md`).
