"""A hint that a field may hold personal data. A missing hint does not mean the field is safe.

Two kinds of evidence:

* values: at least half of the values match the pattern of a kind. This was almost never wrong on two public
  labelled datasets, and it found about one sensitive field in seven.
* name: a word in the field name suggests a kind. This found more and was wrong more often.

A match on values wins over a match on the name. The hint holds a kind and its evidence, never a value.
"""
import re
from typing import Any, Callable, Dict, List, Optional, Sequence

_TOKEN = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
_SSN = re.compile(r"\d{3}-\d{2}-\d{4}")
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"\+?\d?[ (.-]*\d{3}[ ).-]*\d{3}[ .-]*\d{4}")
_CARD = re.compile(r"\d(?:[ -]?\d){12,18}")
_IBAN = re.compile(r"[A-Z]{2}\d{2}(?: ?[A-Z\d]){11,30}")
_IPV4 = re.compile(r"(25[0-5]|2[0-4]\d|[01]?\d\d?)(\.(25[0-5]|2[0-4]\d|[01]?\d\d?)){3}")

# word in a field name -> kind
NAME_WORDS = {
    "name": "name", "first": "name", "last": "name", "surname": "name", "customer": "name",
    "ssn": "ssn", "social": "ssn",
    "email": "email", "mail": "email",
    "phone": "phone", "tel": "phone", "mobile": "phone",
    "address": "address", "street": "address", "postal": "address", "zip": "address",
    "dob": "birth_date", "birth": "birth_date",
    "iban": "iban", "card": "credit_card",
}


def _luhn(text: str) -> bool:
    digits = [int(c) for c in text if c.isdigit()]
    total = 0
    for index, digit in enumerate(reversed(digits)):
        if index % 2 == 1:
            digit = digit * 2 - 9 if digit > 4 else digit * 2
        total += digit
    return total % 10 == 0


def _is_card(text: str) -> bool:
    return bool(_CARD.fullmatch(text)) and _luhn(text)


def _is_iban(text: str) -> bool:
    if not _IBAN.fullmatch(text):
        return False
    compact = text.replace(" ", "")
    moved = compact[4:] + compact[:4]
    return int("".join(str(int(c, 36)) for c in moved)) % 97 == 1


# in the order they are tried. The first kind that at least half of the values match is the hint
VALUE_TESTS: Dict[str, Callable[[str], bool]] = {
    "ssn": lambda text: bool(_SSN.fullmatch(text)),
    "email": lambda text: bool(_EMAIL.fullmatch(text)),
    "credit_card": _is_card,
    "iban": _is_iban,
    "ip": lambda text: bool(_IPV4.fullmatch(text)),
    "phone": lambda text: bool(_PHONE.fullmatch(text)),
}
# kinds that are also tested on whole numbers, as a csv file has a card number with no spaces as a number
_ON_INTEGERS = ("credit_card",)


def kinds_from_name(name: str) -> List[str]:
    """ the kind for each word of the name that suggests one, in the order of the words """
    return [NAME_WORDS[token.lower()] for token in _TOKEN.findall(name) if token.lower() in NAME_WORDS]


def kind_from_name(name: str) -> Optional[str]:
    kinds = kinds_from_name(name)
    return kinds[0] if kinds else None


# the values are tested on at most this many of them, taken at even steps through the field
MAX_TESTED = 10000


def kind_from_values(values: Sequence[Any]) -> Optional[str]:
    if len(values) > MAX_TESTED:
        values = values[::-(-len(values) // MAX_TESTED)]
    strings = [v for v in values if isinstance(v, str)]
    integers = [str(v) for v in values if isinstance(v, int) and not isinstance(v, bool)]
    for kind, test in VALUE_TESTS.items():
        texts = strings + integers if kind in _ON_INTEGERS else strings
        # half of every value, so that a few matching strings in a field of something else is no hint
        if texts and sum(1 for text in texts if test(text)) * 2 >= len(values):
            return kind
    return None


def hint(name: str, values: Sequence[Any]) -> Optional[Dict[str, str]]:
    """
    The sensitivity hint for a field.

    Args:
        name: of the field
        values: the values of the field that are present

    Returns:
        None if nothing was detected, or the kind and the evidence: values, name or both
    """
    by_values = kind_from_values(values)
    by_name = kinds_from_name(name)
    if by_values:
        return {"kind": by_values, "evidence": "both" if by_values in by_name else "values"}
    if by_name:
        return {"kind": by_name[0], "evidence": "name"}
    return None
