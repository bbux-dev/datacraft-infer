import csv
import logging
import random

import pytest

from datacraft_infer import read


@pytest.mark.parametrize("text, expected", [
    ("", None), ("NA", None), ("null", None), ("nan", None),
    ("12", 12), ("-3", -3), ("007", 7), ("1.5", 1.5), ("-.5", -0.5), ("1e3", 1000.0),
    ("true", True), ("False", False),
    ("1_000", "1_000"), ("12a", "12a"), ("1.2.3", "1.2.3"), ("-", "-"), ("open", "open"), (" 5", " 5"),
])
def test_parse_cell(text, expected):
    result = read.parse_cell(text)
    assert result == expected and type(result) is type(expected)


@pytest.fixture
def big_csv(tmp_path):
    rng = random.Random(1)
    path = tmp_path / "big.csv"
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "status", "amount", "late"])
        for index in range(5000):
            writer.writerow([index, rng.choice(["open", "closed"]), round(rng.uniform(1, 500), 2),
                             f"note {index}" if index >= 4500 else ""])
    return path


def test_read_every_row(big_csv):
    table = read.read_csv(big_csv)
    assert table.names == ["id", "status", "amount", "late"]
    assert table.rows == 5000 and table.counts is None
    assert table.columns[0] == list(range(5000))
    assert table.columns[3][:4500] == [None] * 4500


def test_sample_size_keeps_the_counts_of_every_row(big_csv):
    table = read.read_csv(big_csv, sample_size=100, seed=5)
    assert table.rows == 5000
    assert [len(column) for column in table.columns] == [100] * 4
    assert [c.count for c in table.counts] == [5000, 5000, 5000, 500]
    assert [c.distinct for c in table.counts][0::3] == [5000, 500]
    assert table.counts[1].distinct == 2
    # rows from the end of the file are in the sample
    assert any(value is not None for value in table.columns[3])
    assert table.columns == read.read_csv(big_csv, sample_size=100, seed=5).columns
    assert table.columns != read.read_csv(big_csv, sample_size=100, seed=6).columns


def test_sample_ratio(big_csv):
    table = read.read_csv(big_csv, sample_ratio=0.1, seed=5)
    assert 350 < len(table.columns[0]) < 650
    assert table.counts[0].count == 5000


def test_distinct_is_counted_up_to_a_cap(big_csv, monkeypatch):
    monkeypatch.setattr(read, "DISTINCT_CAP", 1000)
    counts = read.read_csv(big_csv, sample_size=10, seed=1).counts
    assert (counts[0].distinct, counts[0].distinct_is_minimum) == (1000, True)
    assert (counts[1].distinct, counts[1].distinct_is_minimum) == (2, False)


@pytest.mark.parametrize("options", [
    {"sample_size": 10, "sample_ratio": 0.5}, {"sample_size": 0}, {"sample_ratio": 0}, {"sample_ratio": 1.5},
    {"sample_size": 2.5},
])
def test_invalid_sample_options(big_csv, options):
    with pytest.raises(ValueError):
        read.read_csv(big_csv, **options)


def test_workers_read_the_same_columns(big_csv):
    one = read.read_csv(big_csv)
    for workers in (2, 3, 7):
        many = read.read_csv(big_csv, workers=workers)
        assert many.columns == one.columns and many.rows == one.rows


def test_workers_with_a_sample_count_every_row(big_csv):
    table = read.read_csv(big_csv, sample_size=100, seed=5, workers=4)
    assert table.rows == 5000
    assert [c.count for c in table.counts] == [5000, 5000, 5000, 500]
    assert [c.distinct for c in table.counts] == [5000, 2, table.counts[2].distinct, 500]
    assert 96 <= len(table.columns[0]) <= 100


def test_line_break_inside_quotes_is_read_with_one_process(tmp_path, caplog):
    path = tmp_path / "notes.csv"
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "note", "more"])
        for index in range(400):
            writer.writerow([index, f"first line\nsecond line {index}", "x"])
    logging.disable(logging.NOTSET)
    with caplog.at_level(logging.WARNING):
        table = read.read_csv(path, workers=4)
    assert table.rows == 400
    assert table.columns[1][7] == "first line\nsecond line 7"
    assert any("one process" in record.getMessage() for record in caplog.records)


def test_ragged_rows_blank_lines_and_repeated_names(tmp_path):
    path = tmp_path / "ragged.csv"
    path.write_text("﻿a,b,a,\n1,2,3,4\n\n5\n6,7,8,9,10\n", encoding="utf-8")
    table = read.read_csv(path)
    assert table.names == ["a", "b", "a.1", "Unnamed: 3"]
    assert table.columns == [[1, 5, 6], [2, None, 7], [3, None, 8], [4, None, 9]]
    assert table.ragged_rows == 2


def test_header_only_and_empty_files(tmp_path):
    path = tmp_path / "header.csv"
    path.write_text("a,b\n")
    assert read.read_csv(path).rows == 0
    path.write_text("")
    assert read.read_csv(path).names == []


def test_sample_records_counts_nested_leaves():
    records = [{"id": i, "customer": {"email": f"p{i % 7}@quorble-mail.example"},
                "items": [{"sku": "A"}, {"sku": "B"}], "gone": None} for i in range(300)]
    sample, counts = read.sample_records(iter(records), sample_size=20, seed=2)
    assert len(sample) == 20
    assert counts[("id",)].count == 300 and counts[("id",)].distinct == 300
    assert counts[("customer", "email")].distinct == 7
    assert counts[("items", "sku")].count == 600 and counts[("items", "sku")].distinct == 2
    assert counts[("gone",)].count == 0
