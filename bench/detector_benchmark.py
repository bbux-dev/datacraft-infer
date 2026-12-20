"""Runs the sensitivity hint on two public labelled datasets and prints counts. It prints no value.

    python -I bench/detector_benchmark.py TRL_FOLDER DESSI_FOLDER

TRL_FOLDER has gittables_annotated.json of trl-lab/contextual-sensitive-data (CC BY-NC 4.0).
DESSI_FOLDER has test.csv and test_labels.csv of DeSSI v2 (its licence was not checked).
Neither dataset is part of this repository. Keep them outside of it, and publish counts only.
"""
import csv
import json
import sys
from pathlib import Path

from datacraft_infer import sensitive
from datacraft_infer.read import parse_cell


def evidence(name, values):
    found = sensitive.hint(name, [v for v in values if v is not None])
    return found["evidence"] if found else None


def score(rows):
    """ rows: [(is sensitive, evidence or None)] """
    positives = sum(1 for positive, _ in rows if positive)
    negatives = len(rows) - positives
    out = {"fields": len(rows), "sensitive": positives, "not_sensitive": negatives}
    for label, kinds in (("by_values", ("values", "both")), ("by_name_only", ("name",)),
                         ("any_hint", ("values", "both", "name"))):
        out[label] = {"sensitive_found": sum(1 for positive, found in rows if positive and found in kinds),
                      "not_sensitive_flagged": sum(1 for positive, found in rows if not positive and found in kinds)}
    return out


def trl(folder: Path):
    data = json.loads((folder / "gittables_annotated.json").read_text("utf-8"))
    rows = []
    for table in data.values():
        for name, column in table["columns"].items():
            values = [parse_cell(v) if isinstance(v, str) else v for v in column["records"]]
            rows.append((column["sensitivity_gt"] == 1, evidence(name, values)))
    return score(rows)


def dessi(folder: Path):
    csv.field_size_limit(10 ** 9)
    with open(folder / "test.csv", newline="", encoding="utf-8") as stream:
        table = list(csv.reader(stream))
    with open(folder / "test_labels.csv", newline="", encoding="utf-8") as stream:
        labels = [row[0] for row in list(csv.reader(stream))[1:]]
    header, body = table[0], table[1:]
    rows = []
    for index, (name, label) in enumerate(zip(header, labels)):
        values = [parse_cell(row[index]) for row in body]
        rows.append((label.split(",") != ["Other_data"], evidence(name, values)))
    return score(rows)


if __name__ == "__main__":
    print(json.dumps({"trl_lab": trl(Path(sys.argv[1])), "dessi_v2_test": dessi(Path(sys.argv[2]))}, indent=2))
