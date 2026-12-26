# Configuration & Custom Profiles

`modeling-submission-check` ships with generic built-in profiles in `skills/modeling-submission-check/references/profiles.json`. None of them represent official rules for any specific competition.

## Built-In Profiles

- `default`: Standard project structure (`paper`, `data`, `code`, `results`, `figures`), required files, AI disclosure, PDF page limit (`30`), redacted anonymity rules (`REVIEW` for most clues, `BLOCKED` for ID labels), consistency checks, and ZIP safety limits.
- `anonymous-review`: Extends `default` with stricter anonymity enforcement (`Author`/`Creator` metadata forbidden if non-empty, anonymity clues promoted to `BLOCKED`, `max_pages: 25`).
- `minimal`: Extends `default` requiring only `paper/`, `paper/submission.pdf`, and `ai_disclosure.json`.

Select a built-in profile with `--profile anonymous-review`, or pass a path to your own JSON file with `--profile path/to/custom.json`.

## Custom Profile Template

A custom JSON file can override any subset of a built-in profile using `"extends"`:

```json
{
  "name": "my-venue-template",
  "extends": "default",
  "required_dirs": ["paper", "code", "results"],
  "required_files": ["paper/submission.pdf", "ai_disclosure.json", "results/metrics.json"],
  "pdf": {
    "min_pages": 1,
    "max_pages": 20,
    "min_chars_per_page": 25,
    "metadata_forbidden_fields_nonempty": ["Author"]
  },
  "anonymity": {
    "custom_terms": ["ReplaceWithYourInstitutionPlaceholder"]
  },
  "consistency": {
    "abs_tolerance": 0.0001,
    "rel_tolerance": 0.0001,
    "python_match_level": "minor"
  },
  "archive": {
    "max_entries": 2000,
    "max_compression_ratio": 80.0,
    "require_root_files": ["paper/submission.pdf"]
  }
}
```

Use a trusted profile. A partial override needs an extends field. Empty profiles, unknown fields, invalid regular expressions, non-finite tolerances and paths outside the project are rejected. File arguments with a root may be relative to it or include its path from the current working directory. Use project-relative paths inside manifests.

The portable synthetic fixture records Python major version 3. For reproducibility, record the actual interpreter version and use minor or patch matching as appropriate. Only recorded version components can be compared. Include input digests and a runtime version for freshness checks. Use nonempty maps of finite numeric values for metrics and claims.

## Expected Input File Schemas

### `ai_disclosure.json`

```json
{
  "used_ai": true,
  "tools": [{ "name": "Tool Name", "purpose": "Brief usage scope" }],
  "scope": "Description of where AI assistance was used.",
  "verification_note": "How outputs were checked by humans.",
  "statement_date": "2026-12-26"
}
```

### `paper/claims.json`

```json
{
  "metrics": {
    "mae": 0.92,
    "model.rmse": 0.9695
  }
}
```

Nested objects in `results/metrics.json` are flattened with dot notation (`model.rmse`). Inline metric claims in `paper/paper.md`, `paper/draft.txt`, or extracted PDF text match known exact metric keys followed by `=`, `:`, `：`, `is`, `was`, `of`, `为`, or `是`.

### `figures/manifest.json` & `attachments/manifest.json`

```json
{
  "items": [
    { "path": "figures/fig_trend.svg", "label": "Figure 1" }
  ]
}
```

Paths must be relative to `--root`, use no `..` traversal, and must not traverse symlinks.

### `results/run_manifest.json`

```json
{
  "runtime": { "python": "3.13" },
  "inputs": { "data/synthetic_series.csv": "<64-hex-sha256>" },
  "code": { "code/run_demo.py": "<64-hex-sha256>" },
  "outputs": { "results/metrics.json": "<64-hex-sha256>" }
}
```

Digest values may also be written as `{ "sha256": "<64-hex-sha256>" }`. Input and output mismatches emit `BLOCKED`; code mismatches and Python version drift emit `REVIEW`.

## Report Schema

Machine-readable `--format json` output conforms to `skills/modeling-submission-check/references/report-schema.json` (Draft 2020-12).
