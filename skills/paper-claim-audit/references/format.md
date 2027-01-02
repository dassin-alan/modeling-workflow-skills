# Paper Trace format, version 1

## Try one claim

Create a directory called `bundle` beside the `scripts` directory. Save these files in UTF-8. The checker reads up to 16 MiB per file.

**paper.md**

~~~markdown
## Results

Group A responded on 64%<!-- claim:C1 --> of attempts.
~~~

**counts.csv**

~~~csv
run_id,group,hits,attempts
pilot-01,A,30,50
pilot-01,A,34,50
pilot-01,B,7,10
~~~

**trace.json**

~~~json
{
  "version": 1,
  "run_id": "pilot-01",
  "dependencies": {"python": "3.12"},
  "files": {
    "counts": {"path": "counts.csv", "sha256": "REPLACE_AT_FREEZE"}
  },
  "claims": [
    {
      "id": "C1", "section": "Results", "source": "counts",
      "scope": "All attempts in group A", "where": {"group": "A"},
      "op": "ratio", "numerator": "hits", "denominator": "attempts",
      "counts": [64, 100], "n": 2,
      "value": "0.64", "unit": "%", "display": "64%"
    }
  ]
}
~~~

Run from the skill directory.

~~~sh
python scripts/check.py --root bundle --inventory
~~~

Inventory prints the current SHA-256 of each listed file. It skips the paper and claims. An inventory success says only that the listed files could be read. At the initial freeze, verify the run and bytes independently, then put the 64 lowercase hex digits in place of `REPLACE_AT_FREEZE`. Preserve the approved ledger separately. Later changes to line endings also change a digest. Investigate differences before freezing another run.

~~~sh
python scripts/check.py --root bundle --format json
~~~

Expect `audit` mode, `PASS` and rows `[1, 2]`. The two selected rows contain 64 successes across 100 attempts. `n` counts rows. Changing the declared counts to `[64, 80]` and changing the ledger and paper to 80% still gives `count_mismatch`. Row selection and denominator choice matter even when the paper agrees with the ledger.

## Handoff and input rules

- Keep one `run_id` per ledger. IDs start with an ASCII letter or digit and contain up to 80 letters, digits, dots, underscores or hyphens. Use separate unique IDs for files, claims and figures. JSON keys must be unique.
- `dependencies` records nonempty names and version strings declared by the producer. The checker does not install packages, run producers or inspect their environment. Include additional frozen inputs and outputs in `files` to verify their digests.
- File paths use forward slashes relative to the bundle. Each path must be unique within its root. Omit absolute paths, parent components, symbolic links and junctions. A missing local file blocks the audit.
- Mark a file with `"external": true` to resolve it only under an explicitly supplied `--sources DIRECTORY`. A missing external file leaves its claims unresolved. A digest mismatch blocks the audit. Compare a bundle-only run with a second run using the original frozen sources.
- CSV requires distinct nonempty headers and rectangular data. JSON requires an array of objects. Row numbers are one-based data records, excluding the CSV header and empty CSV lines. Use strings for run IDs, filter fields and exact decimals.
- `where` is an optional object of exact string conditions combined with AND. Every row needs those fields and each selected row must carry the declared `run_id`. Document the population and rationale in `scope`. Missing scope triggers review. Check its meaning against the filter manually.
- Empty cells and JSON nulls fail by default. Set `"missing": "exclude"` to drop observations with missing measure values. Zero is a measurement. A missing column always fails. `rows` and `excluded` distinguish retained rows from missing values after filtering. `n` must equal the retained row count.

## Statistics and display

| Operation | Required fields and rules |
| --- | --- |
| `value` | `column` and exactly one retained row |
| `sum`, `mean`, `median` | `column` and one or more retained rows |
| `quantile` | `column` and `q` between 0 and 1. Interpolate linearly at zero-based position `(n - 1) × q` in sorted data |
| `ratio` | Distinct `numerator` and `denominator` column names and integer `counts` for the two totals. Each row must have 0 ≤ hits ≤ attempts. Divide the sums, requiring a positive total denominator |

Scalar operations require the same `unit` on every retained row and the claim. `1` has no suffix. `%` multiplies the raw fraction by 100 for presentation. Other units follow one space, as in `110 ms`. Ratios allow `1` or `%`.

Use decimal values, with `precision` from 0 to 12 fractional places (default 12). Calculations use rational arithmetic and round ties to even. Both the ledger value and the unrounded result must round to the printed number at its displayed precision. The report's `computed` string shows at most 12 decimals.

## Markers and figures

Use ATX headings starting in column one. The nearest heading's text must equal `section`. Place each marker immediately after the exact display string. Repeat the same marker for repeated mentions within that section. Every registered claim needs a mention. Duplicate ledger IDs, malformed markers and unknown IDs block the audit.

The scanner handles one-line markers and inline images of the form `![F1](response.svg)`. It ignores fenced code. Standalone unmarked numerals in body text prompt review. Dates can produce extra flags. Numbers in words, attached to other text, in headings or in complex markup may escape detection. Review coverage manually. This is a Markdown subset without PDF extraction.

Add a `figures` array to the ledger when the paper includes images. For example, register the chart, producer and data under `files` with their actual SHA-256 digests. At chart generation, record the exact producer and input digests in the figure record.

~~~json
{
  "id": "F1", "artifact": "chart", "script": "plot",
  "inputs": ["counts"],
  "built_from": {"plot": "<producer digest>", "counts": "<input digest>"}
}
~~~

`artifact` must identify the linked file. The keys of `built_from` must cover exactly the script and inputs. A difference between those build records and the declared or observed digests identifies a stale dependency. Rebuild separately in a trusted environment and review the output before updating its provenance. The checker never opens a network connection, executes the script or interprets chart pixels.

## Read the result

Omit `--format json` for a text report. The JSON report separates `display_status`, `source_status` (byte agreement) and `metric_status` for each claim. Summary counts refer to processed ledger records. A malformed ledger can stop processing early. Check `mode`, overall `status` and all `findings` before using coverage totals.

| Status | Exit | Action |
| --- | --- | --- |
| BLOCKED | 2 | Resolve a conflict, missing required file or malformed record |
| UNKNOWN | 3 | Supply the missing evidence or restore read access |
| REVIEW | 1 | Inspect scope or potential unmarked claims |
| PASS | 0 | Record the successful checks and remaining manual limits |

The highest status in this table wins. Report source coverage independently of display coverage. Keep the original bundle unchanged during verification.

### Mark the entire quantity

Use a literal decimal and its unit together, e.g. `64%<!-- claim:C1 -->`. A comment cannot interrupt the digits, exponent or percent sign. `0.64<!-- claim:C1 -->%` would render a hundredfold error. Use one plain quantity per marker, separated from following words by a space. Review rich markup, math and cross-line constructs separately.
