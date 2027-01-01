"""Rebuild the example chart on stdout. The audit never runs this file."""
import csv
from pathlib import Path

with Path(__file__).with_name("counts.csv").open(encoding="utf-8", newline="") as stream:
    group = [row for row in csv.DictReader(stream) if row["group"] == "A"]
hits = sum(int(row["hits"]) for row in group)
total = sum(int(row["attempts"]) for row in group)
percent = round(100 * hits / total)
print(f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 96">
  <title>Group A response rate</title>
  <rect width="480" height="96" rx="10" fill="#112438"/>
  <text x="20" y="34" font-size="18" fill="white">Group A · {hits} of {total} attempts · {percent}%</text>
  <rect x="20" y="54" width="440" height="18" rx="4" fill="#38536b"/>
  <rect x="20" y="54" width="{440*percent/100:.1f}" height="18" rx="4" fill="#4cd9ba"/>
</svg>""")
