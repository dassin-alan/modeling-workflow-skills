"""Recompute a declared statistic using exact rational arithmetic."""
from __future__ import annotations

import csv
from decimal import Decimal
from fractions import Fraction
from io import StringIO
import re

from files import Issue, parse_json, require, text


def table(raw: str, suffix: str):
    try:
        if suffix == ".csv":
            it = csv.reader(StringIO(raw, newline=""), strict=True)
            header = [key.strip() for key in next(it)]
            require(header and all(header) and len(header) == len(set(header)), "invalid_table")
            rows = [dict(zip(header, row, strict=True)) for row in it if row]
        elif suffix == ".json":
            rows = parse_json(raw)
        else:
            raise Issue("unsupported_table")
        require(isinstance(rows, list) and rows and all(isinstance(r, dict) for r in rows),
                "invalid_table")
        return rows
    except (ValueError, StopIteration, csv.Error, RecursionError):
        raise Issue("invalid_table") from None


def number(v):
    require(isinstance(v, (int, str)) and not isinstance(v, bool), "invalid_number")
    s = str(v).strip()
    require(len(s) <= 80 and re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d{1,3})?", s),
            "invalid_number")
    return Fraction(Decimal(s))


def render(value, places):
    # Round half to even only at the declared output precision.
    n = round(value * 10**places)
    digits = str(abs(n)).zfill(places + 1)
    return ("-" if n < 0 else "") + (digits[:-places] + "." + digits[-places:] if places else digits)


def verify_display(claim):
    unit = claim.get("unit")
    require(text(unit) and unit == unit.strip() and len(unit) <= 30, "invalid_unit")
    shown = claim.get("display")
    require(text(shown), "invalid_display")
    suffix = "" if unit == "1" else "%" if unit == "%" else " " + unit
    require(shown.endswith(suffix), "unit_mismatch")
    digits = shown.removesuffix(suffix)
    require(re.fullmatch(r"-?\d{1,60}(?:\.\d{1,12})?", digits), "invalid_display")
    factor = 100 if unit == "%" else 1
    require(render(number(claim.get("value")) * factor, len(digits.partition(".")[2])) == digits,
            "value_display_mismatch")


def aggregate(values, op, claim):
    if op == "value":
        require(len(values) == 1, "ambiguous_value")
        return values[0]
    if op == "sum":
        return sum(values)
    if op == "mean":
        return sum(values) / len(values)
    require(op in ("median", "quantile"), "unknown_statistic")
    q = Fraction(1, 2) if op == "median" else number(claim.get("q"))
    require(0 <= q <= 1, "invalid_quantile")
    values = sorted(values)
    pos = (len(values) - 1) * q
    left = int(pos)
    right = min(left + 1, len(values) - 1)
    return values[left] + (pos - left) * (values[right] - values[left])


def compute(rows, claim, run_id, result):
    where = claim.get("where", {})
    require(isinstance(where, dict) and all(text(k) and text(v) for k, v in where.items()),
            "invalid_filter")
    require(all(where.keys() <= row.keys() for row in rows), "missing_filter")
    selected = [(i, r) for i, r in enumerate(rows, 1)
                if all(str(r[k]) == v for k, v in where.items())]
    require(selected, "no_rows")
    require(all(r.get("run_id") == run_id for _, r in selected), "run_mismatch")

    op = claim.get("op")
    ratio = op == "ratio"
    columns = ([claim.get("numerator"), claim.get("denominator")] if ratio
               else [claim.get("column")])
    require(all(text(c) for c in columns) and len(set(columns)) == len(columns), "invalid_column")
    require(claim.get("missing", "reject") in ("reject", "exclude"), "invalid_missing_policy")
    kept, dropped, values = [], [], []
    for i, row in selected:
        require(all(c in row for c in columns), "column_missing")
        if any(row[c] is None or row[c] == "" for c in columns):
            require(claim.get("missing") == "exclude", "missing_value")
            dropped.append(i)
            continue
        if not ratio:
            require(row.get("unit") == claim["unit"], "unit_mismatch")
        kept.append(i)
        values.append([number(row[c]) for c in columns])
    result.update(rows=kept, excluded=dropped)
    require(values and type(claim.get("n")) is int and len(values) == claim["n"], "sample_count")
    if ratio:
        require(claim["unit"] in ("%", "1"), "unit_mismatch")
        require(all(a.denominator == b.denominator == 1 and 0 <= a <= b for a, b in values),
                "invalid_counts")
        hits, total = (sum(col) for col in zip(*values))
        require(total > 0, "zero_denominator")
        result["counts"] = [int(hits), int(total)]
        counts = claim.get("counts")
        require(isinstance(counts, list) and len(counts) == 2 and all(type(v) is int for v in counts),
                "invalid_counts")
        result["declared_counts"] = counts
        actual = hits / total
    else:
        actual = aggregate([v[0] for v in values], op, claim)

    places = claim.get("precision", 12)
    require(type(places) is int and 0 <= places <= 12, "invalid_precision")
    result["computed"] = render(actual, 12).rstrip("0").rstrip(".")
    if ratio:
        require(counts == result["counts"], "count_mismatch")
    require(number(claim.get("value")) == number(render(actual, places)), "metric_mismatch")
    # Check the original statistic too: rounding twice can alter the printed value.
    verify_display(claim)
    printed = claim["display"].split(" ")[0].rstrip("%")
    require(render(actual * (100 if claim["unit"] == "%" else 1),
                   len(printed.partition(".")[2])) == printed, "display_rounding")
