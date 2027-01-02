# modeling-workflow-skills

[Can a CSV hide a conflicting result?](docs/engineering.md) · [CI](https://github.com/dassin-alan/modeling-workflow-skills/actions/workflows/ci.yml)

[English](README.md) | [简体中文](README.zh-CN.md)

An **unofficial**, independent, **offline read-only** agent skill and CLI toolkit for pre-submission quality checks on mathematical-modeling deliverables.

> **Disclaimers**
> - **Unofficial:** Not affiliated with, endorsed by, or reproducing rules from any modeling competition organizer. Always verify final submission requirements against your venue's official notice.
> - **No OCR:** Scanned or image-only PDFs are not OCR'd. When `pypdf` is unavailable or extracted text is sparse, the checker reports `UNKNOWN` (exit `3`) or `REVIEW` (exit `1`).
> - **License status:** No repository license file is included yet; license selection is left to the repository owner. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Paper Trace · Can the reported 80% be reproduced?

The manuscript and its ledger both say 80%. The [source rows](examples/paper-trace/wrong-denominator/counts.csv) show 30 successes in 50 attempts and 34 in 50. A denominator of 80 silently changes the population. The rate across all attempts is **64%**.

![Group A had 64 successes across 100 attempts](examples/paper-trace/reproducible-paper/response.svg)

From the repository root, use Python 3.12+ with the standard library. The first command deliberately exits with code 2.

~~~sh
python skills/paper-claim-audit/scripts/check.py --root examples/paper-trace/wrong-denominator
python skills/paper-claim-audit/scripts/check.py --root examples/paper-trace/reproducible-paper --format json
~~~

The first report locates `C1` on line 5 in Results. The paper matches the ledger and the source digest checks out. The recomputation fails with `count_mismatch`. The corrected study also checks median, mean and a quantile.

| [Synthetic bundle](examples/paper-trace) | Expected result | Evidence |
| --- | --- | --- |
| `wrong-denominator` | BLOCKED · 2 | Source 64/100, declared 64/80 |
| `stale-figure` | BLOCKED · 2 | Figure F1 still uses a previous input |
| `duplicate-claim` | BLOCKED · 2 | Two ledger entries share C1 |
| `unclear-scope` | REVIEW · 1 | The rate agrees but the population is unspecified |
| `missing-source` | UNKNOWN · 3 | Both mentions match and one of two claims can be recomputed |
| `reproducible-paper` | PASS · 0 | Four recomputed claims and one chart with matching digests |

Try the same handoff with and without its external source. The first run returns 3. The second verifies both claims and returns 0.

~~~sh
python skills/paper-claim-audit/scripts/check.py --root examples/paper-trace/missing-source
python skills/paper-claim-audit/scripts/check.py --root examples/paper-trace/missing-source --sources examples/paper-trace/frozen-inputs
~~~

Read the [annotated paper](examples/paper-trace/reproducible-paper/paper.md), [ledger](examples/paper-trace/reproducible-paper/trace.json) and [format guide](skills/paper-claim-audit/references/format.md). The [standalone skill](skills/paper-claim-audit/SKILL.md) checks explicit Markdown markers, CSV and JSON rows and recorded chart inputs. Interpreting scope and verifying the chart itself require human review. The submission checker below has its own commands and input format.

## Features

- **Project & AI disclosure checks (`project`)**: Required directories, required files, filename hygiene (OS junk, temp prefixes, draft/copy markers), symlink blocking, `ai_disclosure.json` validation, and redacted anonymity clue scanning on configured text files.
- **PDF inspection (`paper`)**: Read-only `%PDF-` header check, encryption detection, optional `pypdf` page count bounds, extractable text threshold (flags image-only PDFs as `REVIEW`), metadata inspection, and redacted anonymity scanning without echoing matched raw strings.
- **Consistency & staleness (`consistency`)**: Compares `paper/claims.json` and inline paper text metrics against `results/metrics.json` and `results/summary.csv`, cross-checks JSON vs CSV, verifies `figures/` and `attachments/` manifests (missing, empty, duplicate SHA-256, unreferenced orphans), checks `results/run_manifest.json` SHA-256 digests and Python version drift, and blocks escaping paths/symlinks.
- **Safe ZIP inspection (`archive`)**: Central-directory header inspection only—**never extracts or decompresses entries**. Blocks Zip Slip (`..`, absolute/UNC/drive paths), symlinks/special Unix modes, forbidden extensions/names, duplicates, oversized entries, and suspicious compression ratios; flags encrypted entries as `UNKNOWN` and case collisions or nested archives as `REVIEW`.
- **Portable standalone skill**: `skills/modeling-submission-check/` has zero external repository dependencies and can be copied directly into an agent skills folder.

## Architecture

```text
modeling-workflow-skills/
├── skills/
│   ├── paper-claim-audit/           # Paper Trace
│   └── modeling-submission-check/   # Standalone copyable skill
│       ├── SKILL.md
│       ├── agents/openai.yaml
│       ├── scripts/
│       │   ├── check.py             # CLI entrypoint, profiles, report builder
│       │   ├── documents.py         # PDF header/pypdf inspection & redaction
│       │   ├── consistency.py       # Metrics, assets/duplicates, run staleness
│       │   └── archive.py           # Header-only non-extracting ZIP checks
│       └── references/
│           ├── profiles.json        # Built-in customizable profiles
│           ├── report-schema.json   # JSON Schema (Draft 2020-12)
│           └── troubleshooting.md
├── examples/
│   ├── paper-trace/                 # Paper Trace
│   ├── valid-project/               # Synthetic consistent fixture
│   ├── missing-evidence/            # Synthetic missing-files fixture
│   └── inconsistent-results/        # Synthetic mismatch, duplicate & stale fixture
├── docs/
│   ├── workflow.md
│   ├── configuration.md
│   └── upstream-skills.md
└── tests/                           # stdlib unittest suite (unit + CLI)
```

## Quick Start

Requires **Python 3.12+**. Core checks use the Python standard library only. Install `pypdf` separately in your own environment if you want PDF page/text/metadata inspection.

```bash
# Check environment and optional dependencies
python skills/modeling-submission-check/scripts/check.py doctor --format json

# Check project structure, naming, AI disclosure, and text anonymity clues
python skills/modeling-submission-check/scripts/check.py project --root examples/valid-project

# Check PDF (returns UNKNOWN/3 when pypdf is absent, never a false PASS)
python skills/modeling-submission-check/scripts/check.py paper --file paper/submission.pdf --root examples/valid-project

# Check metric consistency, figure/attachment manifests, and run manifest staleness
python skills/modeling-submission-check/scripts/check.py consistency --root examples/valid-project

# Check ZIP archive without extracting
python skills/modeling-submission-check/scripts/check.py archive --file <bundle.zip> --format json

# Run all checks with an optional custom profile template
python skills/modeling-submission-check/scripts/check.py all --root examples/valid-project --profile default --format json
```

### Exit Codes

| Exit Code | Status | Meaning |
| --- | --- | --- |
| `0` | `PASS` | All executed checks passed with no warnings or gaps. |
| `1` | `REVIEW` | No blockers or unknown required checks; manual review recommended. |
| `2` | `BLOCKED` | Hard failure, missing required item, mismatch, unsafe path/archive, or invalid input/profile. |
| `3` | `UNKNOWN` | Required verification incomplete (e.g., missing `pypdf`, encrypted PDF/ZIP entry, unreadable source). |

Status precedence: `BLOCKED` > `UNKNOWN` > `REVIEW` > `PASS`.

## Synthetic Examples

All example fixtures contain purely synthetic data with zero real competition materials:

- `examples/valid-project`: Matches `default` profile; `code/run_demo.py` reproduces `results/metrics.json` (`mae: 0.92`, `rmse: 0.9695`, `sample_count: 5`), matching `results/summary.csv`, `paper/claims.json`, and `results/run_manifest.json`.
- `examples/missing-evidence`: Missing `paper/submission.pdf`, `ai_disclosure.json`, `results/run_manifest.json`, and referenced `figures/fig_missing.svg`.
- `examples/inconsistent-results`: Contains metric mismatch (`mae`), duplicate SVG assets, stale input SHA-256 digest, Python minor-version drift, and a placeholder anonymity clue in `attachments/notes.txt` (redacted in reports).

## Running Tests

```bash
python -m unittest discover -s tests -v
```

Run one test process at a time per checkout. Submission tests reuse names under `.test-tmp`.

Tests run strictly offline using `unittest` and disposable temporary directories. They cover valid and negative cases including Chinese paths with spaces, root containment, Zip Slip, symlinks, zip-bomb ratio rejection without decompression, redacted anonymity checks, mocked `pypdf` inspection, uninspected PDF `UNKNOWN` handling, custom profiles, and standalone skill copying.

## Documentation

- [Workflow & Status Semantics](docs/workflow.md)
- [Configuration & Custom Profiles](docs/configuration.md)
- [Standalone Skill Integration](docs/upstream-skills.md)
- [Troubleshooting](skills/modeling-submission-check/references/troubleshooting.md)
- [Changelog](CHANGELOG.md)
- [Third-Party Notices](THIRD_PARTY_NOTICES.md)

## Interpreting the report

An empty set of checks or a run with only skipped checks returns UNKNOWN. A readable claims file can be checked without the PDF parser in consistency mode. Use all for a separate document check. Empty or incomplete PDF pages need human inspection. Treat reports as private because unrecognized names and project labels may remain.

## Known Limitations

- **No OCR:** Image-only or scanned PDFs require manual inspection.
- **Heuristic anonymity scanning:** Regex and custom-term rules can produce false positives or miss subtle clues (e.g., text embedded inside raster images).
- **Header-only ZIP checks:** Archive integrity CRCs inside payloads are intentionally not decompressed so suspicious or oversized entries are never expanded.
- **Inline text metric parsing:** Looks for known metric keys paired with simple separators (`=`, `:`, `is`, `was`, `of`, `为`, `是`); complex prose tables should be exported to `paper/claims.json`.
- **Single-version rule defaults:** Built-in profiles are generic templates, not official rules for any specific event.

Paper Trace rejects split percentages. Keep the complete decimal and unit before the invisible claim marker.
