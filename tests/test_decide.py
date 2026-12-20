import json
import random
import uuid

import pytest

from datacraft_infer import decide, describe

from . import checker, fixtures

RNG = random.Random(3)


def floats(low, high, digits, n=200):
    return [round(RNG.uniform(low, high), digits) for _ in range(n)]


@pytest.mark.parametrize("name, values, expected", [
    ("id", [str(uuid.UUID(int=RNG.getrandbits(128), version=4)) for _ in range(50)], "uuid"),
    ("host", [f"10.0.{RNG.randrange(256)}.{RNG.randrange(256)}" for _ in range(50)], "ip"),
    ("mac", ["00:1A:2B:3C:4D:%02X" % i for i in range(50)], "net.mac"),
    ("day", ["%02d-03-2021" % i for i in range(1, 29)], "date"),
    ("created", ["2024-01-%02dT10:00:00" % i for i in range(1, 29)], "date.iso"),
    ("zip", [str(RNG.randrange(10000, 99999)) for _ in range(100)], "int_string"),
    ("quantity", [RNG.randrange(1, 40) for _ in range(200)], "int_range"),
    ("amount", floats(1, 500, 2), "float_range"),
    ("lat", floats(37.0, 38.0, 5), "geo.lat"),
    ("long", floats(-123.0, -122.0, 5), "geo.long"),
    ("status", RNG.choices(["open", "closed", "held"], [70, 25, 5], k=200), "weighted"),
    ("http_status", RNG.choices([200, 404, 500], [90, 8, 2], k=200), "weighted"),
    ("empty", [None, None], "list"),
    ("tags", [["a", "b"], ["c"]], "list"),
])
def test_label(name, values, expected):
    assert decide.label_for(name, values) == expected


# ranges of four fields of an aircraft position feed that datacraft 0.14 called a latitude
@pytest.mark.parametrize("name, low, high, digits", [
    ("rssi", -30.0, -2.0, 1),
    ("mach", 0.2, 0.9, 3),
    ("track_rate", -3.0, 3.0, 2),
    ("roll", -30.0, 30.0, 2),
])
def test_floats_in_the_range_of_a_latitude_are_not_a_latitude(name, low, high, digits):
    assert decide.label_for(name, floats(low, high, digits)) == "float_range"


def test_a_few_values_of_another_type_do_not_change_the_type():
    values = [RNG.randrange(100000, 999999) for _ in range(2000)] + ["see note"] * 3
    assert decide.label_for("code", values) == "int_range"


def test_missing_values_are_ignored():
    values = [RNG.randrange(1, 40) for _ in range(20)] + [None] * 200 + [float("nan")]
    decision = decide.decide("quantity", values)
    assert decision.label == "int_range"
    assert decision.count == 20


def test_whole_numbers_in_a_field_of_decimals_are_decimals():
    values = [10, 12.5, 7, 3.25, 8, 9.75]
    assert decide.promote(values) == [10.0, 12.5, 7.0, 3.25, 8.0, 9.75]
    assert decide.label_for("price", decide.promote(values)) == "float_range"
    # a field of mostly text keeps its whole numbers
    mostly_text = ["a", "b", "c", "d", 1, 2.5]
    assert decide.promote(mostly_text) == mostly_text


def test_counts():
    result = describe("status", ["open", "closed", "open", None])
    assert result == {"type": "weighted", "count": 3, "distinct": 2}


def test_counts_given_by_the_caller_are_used():
    decision = decide.decide("status", ["open", "closed"] * 20, count=1000, distinct=4, distinct_is_minimum=True)
    assert decision.as_dict() == {"type": "weighted", "count": 1000, "distinct": 4, "distinct_is_minimum": True}


def test_more_than_one_date_format():
    values = ["2020-05-12T14:20:30", "2020-05-12T14:20:30.123456"] * 5
    assert decide.label_for("ts", values) == decide.DATE_MIXED


def test_decision_has_no_value_from_the_input():
    records, canaries = fixtures.orders()
    columns = {}
    for row in fixtures.flat(records):
        for key, value in row.items():
            columns.setdefault(key, []).append(value)
    surfaces = {}
    for index, (name, values) in enumerate(columns.items()):
        decision = decide.decide(name, values)
        surfaces[f"field {index}"] = json.dumps(decision.as_dict()) + repr(decision)
    planted = {cid: c["value"] for cid, c in canaries.items() if c["tag"] in ("sensitive", "choice")}
    assert len(planted) > 150
    assert checker.scan(planted, surfaces) == []


@pytest.mark.parametrize("values", [
    ["Zyx Quorble", {"not": "expected"}, 12],
    [float("inf"), float("-inf"), 1.5],
    [10 ** 400, 3, 5],
    ["000-12-3456", b"bytes", ("tuple", "value")],
])
def test_odd_values_do_not_fail_and_are_not_repeated(values):
    try:
        text = json.dumps(decide.decide("field", values).as_dict())
    except Exception as err:  # the message of an error must not have a value in it either
        text = str(err)
    assert "Quorble" not in text and "000-12-3456" not in text and "bytes" not in text and "tuple" not in text
