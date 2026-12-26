"""Synthetic baseline script for offline example project (no external deps)."""

from __future__ import annotations

import csv
import json
from pathlib import Path


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    errors: list[float] = []
    with (root / "data" / "synthetic_series.csv").open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            errors.append(float(row["demand"]) - float(row["forecast"]))
    mae = sum(abs(e) for e in errors) / len(errors)
    rmse = (sum(e * e for e in errors) / len(errors)) ** 0.5
    metrics = {"mae": round(mae, 4), "rmse": round(rmse, 4), "sample_count": len(errors)}
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
