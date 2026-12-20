import csv
import json
from typing import Any, Dict, Generator, List

import pytest

import datacraft
import datacraft_infer
from datacraft import RefsAggregator, ValueListAnalyzer
from datacraft_infer import __main__ as entrypoint
from datacraft_infer import build

from . import checker, fixtures


def by_field(inference):
    return {report["field"]: report for report in inference.fields}


def test_field_report():
    records, _ = fixtures.first_experiment()
    reports = by_field(datacraft_infer.infer_examples(records))
    assert reports["order_id"] == {"field": "order_id", "type": "uuid", "count": 3, "distinct": 3, "masked": False,
                                   "values_copied": False}
    assert reports["ssn"]["sensitive"] == {"kind": "ssn", "evidence": "both"}
    assert reports["customer"]["sensitive"] == {"kind": "name", "evidence": "name"}
    assert reports["customer"]["values_copied"] is True
    assert reports["lat"]["type"] == "geo.lat" and reports["long"]["type"] == "geo.long"
    assert reports["amount"]["values_copied"] is True


def test_default_copies_values_as_before():
    records, _ = fixtures.first_experiment()
    spec = datacraft_infer.from_examples(records)
    assert spec["ssn"] == {"type": "values", "data": ["000-12-3456", "000-98-7654", "000-55-1212"]}


def test_mask_sensitive_copies_no_value_of_a_field_with_a_hint():
    records, canaries = fixtures.orders()
    for record in records:
        del record["balances"]  # the name of a person as the name of a field, see the test of known misses
    inference = datacraft_infer.infer_examples(records, mask_sensitive=True)
    reports = by_field(inference)
    hinted = [f"customer.{key}" for key in ("name", "ssn", "email", "phone", "postal", "address")]
    for name in hinted:
        assert reports[name]["masked"] and not reports[name]["values_copied"], name
    found = checker.scan({cid: c["value"] for cid, c in canaries.items()
                          if c["tag"] == "sensitive" and ".".join(c["path"]) in hinted},
                         {"spec": json.dumps(inference.spec), "report": json.dumps(inference.fields)})
    assert found == []
    # the spec still generates
    assert len(datacraft.entries(inference.spec, 5)) == 5


def test_known_misses_of_the_detector_are_copied():
    # an identifier under the name reading, and names of people under the name segment, have no hint. Only
    # a mask by name protects them
    records, canaries = fixtures.orders()
    spec = datacraft_infer.from_examples(records, mask_sensitive=True)
    planted = {cid: c["value"] for cid, c in canaries.items()
               if c["tag"] == "sensitive" and c["path"] in (("reading",), ("segment",), ("notes",))}
    surface = {"spec": json.dumps(spec)}
    assert {cid[:3] for cid, _, _ in checker.scan(planted, surface)} == {"key", "seg", "not"}
    # a name of a person that is the name of a field is in the spec as the name of a field
    names = {cid: c["value"] for cid, c in canaries.items() if cid.startswith("objkey")}
    assert len(checker.scan(names, surface)) == 20
    spec = datacraft_infer.from_examples(records, mask_sensitive=True, mask=["reading", "segment", "notes"])
    assert checker.scan(planted, {"spec": json.dumps(spec)}) == []


def test_mask_by_name_or_path():
    records, _ = fixtures.orders()
    inference = datacraft_infer.infer_examples(records, mask=["customer.status", "reading"])
    reports = by_field(inference)
    assert reports["customer.status"]["masked"] and reports["reading"]["masked"]
    assert not reports["status"]["masked"]
    assert inference.spec["reading"] == {"type": "rand_int_range", "data": [1000000000, 9999999999]}
    assert inference.spec["customer"]["fields"]["status"]["type"] == "char_class"


def test_mask_that_matches_no_field_is_an_error():
    records, _ = fixtures.first_experiment()
    with pytest.raises(ValueError, match="custmer"):
        datacraft_infer.from_examples(records, mask=["custmer"])
    with pytest.raises(ValueError, match="custmer"):
        datacraft_infer.from_examples([], mask=["custmer"])


@pytest.mark.parametrize("label, values", [
    ("uuid", ["4bcd17e0-7a30-4d1c-8781-662fc3fccc57"]),
    ("ip", ["10.1.2.3", "10.1.2.4"]),
    ("date", ["15-03-2021", "01-03-2021"]),
    ("date.iso", ["2024-01-02T03:04:05"]),
    ("date.mixed", ["2024-01-02T03:04:05", "2024-01-02T03:04:05.123"]),
    ("int_range", [4815162967, 4815168580]),
    ("int_range", [-5, 3]),
    ("int_string", ["90210", "91234"]),
    ("float_range", [12.75, -3.5]),
    ("geo.lat", [37.12345]),
    ("list", ["Zyx Quorble", "Vim Tharkle"]),
    ("weighted", ["gold", "basic", "gold"]),
    ("list", ["000-12-3456", None, 12]),
    ("list", [None]),
    ("weighted", [200, 404, 200]),
])
def test_masked_spec_has_no_value_and_generates(label, values):
    spec = build.mask("field", values, label)
    text = json.dumps(spec)
    for value in values:
        if value is not None and len(str(value)) >= 4:
            assert str(value) not in text
    generated = datacraft.entries({"field": spec}, 20)
    assert not {str(r["field"]) for r in generated} & {str(v) for v in values if v is not None and len(str(v)) > 3}


def test_few_bad_values_do_not_break_the_builder():
    values = list(range(100000, 100500)) + ["see note", None]
    spec = datacraft_infer.from_examples([{"code": value} for value in values])
    assert spec == {"code": {"type": "rand_int_range", "data": [100000, 100499]}}


def test_repeated_codes_are_weighted_values_and_stay_numbers_as_json():
    records = [{"http_status": value} for value in [200] * 90 + [404] * 8 + [500] * 2]
    spec = datacraft_infer.from_examples(records)
    assert spec["http_status"]["data"] == {200: 0.9, 404: 0.08, 500: 0.02}
    generated = datacraft.entries(json.loads(json.dumps(spec)), 20)
    assert {r["http_status"] for r in generated} <= {200, 404, 500}


class OnlyTildes(ValueListAnalyzer):
    def compatibility_score(self, values: Generator[Any, None, None]) -> float:
        if all(isinstance(v, str) and v.startswith("~") for v in values):
            return ValueListAnalyzer.SOMEWHAT_COMPATIBLE
        return ValueListAnalyzer.NOT_COMPATIBLE

    def generate_spec(self, name: str, values: List[Any], refs: RefsAggregator, **kwargs) -> Dict[str, Any]:
        return {"type": "values", "data": ["tilde"], "config": {"limit_seen": kwargs.get("limit")}}


@datacraft.registry.analyzers("only-tildes")
def _only_tildes():
    return OnlyTildes()


def test_custom_analyzer_is_asked_first():
    inference = datacraft_infer.infer_examples([{"a": "~1~", "b": 5}, {"a": "~2~", "b": 9}], limit=3)
    assert inference.spec["a"] == {"type": "values", "data": ["tilde"], "config": {"limit_seen": 3}}
    assert inference.spec["b"] == {"type": "rand_int_range", "data": [5, 9]}
    assert by_field(inference)["a"]["analyzer"] == "OnlyTildes"
    # a mask wins over a custom analyzer
    assert datacraft_infer.from_examples([{"a": "~1~"}], mask=["a"])["a"]["type"] == "char_class"


def test_scores_of_the_analyzers_built_in_to_datacraft_are_not_used():
    # datacraft 0.14 calls any float between -90 and 90 a latitude once there are more than 10 of them
    records = [{"mach": 0.2 + i / 100} for i in range(60)]
    assert datacraft_infer.from_examples(records)["mach"]["type"] == "rand_range"


@pytest.fixture
def orders_csv(tmp_path):
    records, _ = fixtures.orders(n=400)
    rows = fixtures.flat(records)
    path = tmp_path / "orders.csv"
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def test_csv_with_workers_gives_the_same_spec(orders_csv):
    one = datacraft_infer.infer_csv(orders_csv)
    many = datacraft_infer.infer_csv(orders_csv, workers=4)
    assert many.spec == one.spec
    assert many.fields == one.fields
    masked = datacraft_infer.infer_csv(orders_csv, workers=3, mask=["reading"], mask_sensitive=True)
    assert by_field(masked)["reading"]["masked"] and by_field(masked)["customer.email"]["masked"]


def test_csv_sample_decides_the_same_types(orders_csv):
    full = by_field(datacraft_infer.infer_csv(orders_csv))
    sampled = by_field(datacraft_infer.infer_csv(orders_csv, sample_size=200, seed=1))
    assert {name: r["type"] for name, r in sampled.items()} == {name: r["type"] for name, r in full.items()}
    assert sampled["order_id"]["count"] == 400
    assert sampled["customer.name"]["distinct"] == 20


def test_examples_sample(orders_csv):
    records, _ = fixtures.orders(n=400)
    inference = datacraft_infer.infer_examples(iter(records), sample_ratio=0.5, seed=4)
    reports = by_field(inference)
    assert reports["order_id"]["count"] == 400
    assert reports["items.sku"]["distinct"] == 10
    assert inference.spec["items"]["type"] == "nested"


def test_csv_needs_no_pandas(orders_csv, monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "pandas", None)
    monkeypatch.setitem(sys.modules, "numpy", None)
    assert "order_id" in datacraft_infer.csv_to_spec(orders_csv)
    assert datacraft_infer.infer_csv_select(orders_csv)["placeholder"]["data"]["order_id"] == 1


def test_command_options(orders_csv, capsys):
    entrypoint.main(["--csv", str(orders_csv), "-l", "off", "--sample-size", "100", "--seed", "3", "--workers", "2",
                     "--mask", "reading", "--mask-sensitive", "--report"])
    captured = capsys.readouterr()
    spec = json.loads(captured.out)
    assert spec["reading"] == {"type": "rand_int_range", "data": [1000000000, 9999999999]}
    lines = captured.err.splitlines()
    assert lines[0].split() == ["field", "type", "count", "distinct", "sensitive", "values"]
    report = {line.split()[0]: line for line in lines[1:]}
    assert report["reading"].split()[2:4] == ["400", "20"] and report["reading"].endswith("masked")
    assert "email (by both)" in report["customer.email"]
    assert report["order_id"].endswith("not copied")
    assert report["segment"].endswith("copied") and not report["segment"].endswith("not copied")


def test_command_report_has_no_value(orders_csv, capsys):
    _, canaries = fixtures.orders(n=400)
    entrypoint.main(["--csv", str(orders_csv), "-l", "off", "--report", "--output", str(orders_csv) + ".json"])
    planted = {cid: c["value"] for cid, c in canaries.items() if c["tag"] in ("sensitive", "choice")}
    assert checker.scan(planted, {"report": capsys.readouterr().err}) == []


def test_command_sample_options_exclude_each_other(orders_csv):
    with pytest.raises(SystemExit):
        entrypoint.main(["--csv", str(orders_csv), "--sample-size", "10", "--sample-ratio", "0.5"])


def test_command_mask_in_a_directory_of_csv_files(tmp_path, capsys):
    tmp_path.joinpath("a.csv").write_text("id,name\n1,Zyx Quorble\n2,Vim Tharkle\n")
    tmp_path.joinpath("b.csv").write_text("code,city\n10,x\n20,y\n")
    entrypoint.main(["--csv-dir", str(tmp_path), "-l", "off", "--mask", "name"])
    assert "Quorble" not in capsys.readouterr().out
    with pytest.raises(ValueError, match="nme"):
        entrypoint.main(["--csv-dir", str(tmp_path), "-l", "off", "--mask", "nme"])
