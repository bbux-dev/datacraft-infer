import pytest

from datacraft_infer import sensitive


@pytest.mark.parametrize("name, values, expected", [
    ("contact", ["zyx.quorble@quorble-mail.example", "vim@quorble-mail.example"], {"kind": "email", "evidence": "values"}),
    ("email", ["zyx.quorble@quorble-mail.example"], {"kind": "email", "evidence": "both"}),
    ("field_7", ["000-12-3456", "000-98-7654"], {"kind": "ssn", "evidence": "values"}),
    ("field_8", ["555-201-4477", "(555) 201 4478"], {"kind": "phone", "evidence": "values"}),
    # test numbers that pass the checksum
    ("field_9", ["4111 1111 1111 1111", "5500-0000-0000-0004"], {"kind": "credit_card", "evidence": "values"}),
    ("field_9", [4111111111111111, 5500000000000004], {"kind": "credit_card", "evidence": "values"}),
    ("field_10", ["GB82 WEST 1234 5698 7654 32", "DE89370400440532013000"], {"kind": "iban", "evidence": "values"}),
    ("field_11", ["10.0.0.1", "192.168.4.20"], {"kind": "ip", "evidence": "values"}),
    ("firstName", ["Zyx", "Vim"], {"kind": "name", "evidence": "name"}),
    ("customer_dob", ["1990", "1991"], {"kind": "name", "evidence": "name"}),
    ("home_street", [1, 2], {"kind": "address", "evidence": "name"}),
    ("amount", [1.5, 2.5], None),
    ("status", ["open", "closed"], None),
])
def test_hint(name, values, expected):
    assert sensitive.hint(name, values) == expected


def test_numbers_that_fail_the_checksum_are_not_cards_or_ibans():
    assert sensitive.hint("field", ["4111 1111 1111 1112", "5500-0000-0000-0005"]) is None
    assert sensitive.hint("field", ["GB82 WEST 1234 5698 7654 33", "DE89370400440532013001"]) is None


def test_a_few_matching_values_are_not_a_hint():
    values = ["note"] * 10 + ["zyx.quorble@quorble-mail.example"]
    assert sensitive.hint("notes", values) is None


def test_names_that_the_word_list_misses():
    # known misses, a field with no hint is not known to be safe
    for name in ("firstname", "lname", "nin", "segment", "reading"):
        assert sensitive.kind_from_name(name) is None
