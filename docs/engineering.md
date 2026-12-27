# Can a CSV hide a conflicting result?

A spreadsheet export can add whitespace around labels. In a long table, the header “metric, value” used to pass header recognition but fail the row lookup. In a wide table, the same mismatch could silently remove a column from the comparison.

~~~sh
python -m unittest discover -s tests -p test_consistency.py -v
~~~

| Input shape | Expected outcome |
| --- | --- |
| Long table with metric and value labels padded with spaces | Trim headers before reading any row |
| Single row with several metric columns | Read the numeric columns with their normalized names |
| Multiple splits with one row per split | Compare keys such as train.mae and test.mae |
| Two rows for the same split, missing fields, extra cells or duplicate normalized headers | Report METRICS_CSV_INVALID with status BLOCKED |

For example, two rows labelled model could contain 0.9 and 0.125 for the same error metric. Keeping only the last row can make an incorrect export agree with the paper. The checker rejects the ambiguity so the author can identify which run produced the number. Each row in a multi-row wide table needs a unique identifier in the first column.

[Parser](../skills/modeling-submission-check/scripts/consistency.py) · [Tests](../tests/test_consistency.py)

These are local consistency checks. A clean result cannot establish research validity or competition eligibility.

[Baseline 7876ddf](https://github.com/dassin-alan/modeling-workflow-skills/tree/7876ddf1bb689e6d0d1e4a83e4fa1e0c2e19df41) · AI assistance was used for this change and its tests.
