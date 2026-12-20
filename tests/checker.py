"""Finds planted values in anything a request produced. Knows nothing about protection levels."""

import json
import re
import unicodedata

PUNCT = re.compile(r"[\W_]+", re.UNICODE)
NUMBER = re.compile(r"\d{8,}")


def forms(text):
    """Literal, JSON-escaped, Unicode-normalized, case-folded and punctuation-stripped."""
    text = str(text)
    folded = unicodedata.normalize("NFKC", text).casefold()
    return {"literal": text, "json_escaped": json.dumps(text, ensure_ascii=False)[1:-1], "json_ascii": json.dumps(text, ensure_ascii=True)[1:-1],
            "normalized": unicodedata.normalize("NFKC", text), "case_folded": folded, "stripped": PUNCT.sub("", folded)}


def _haystacks(text):
    folded = unicodedata.normalize("NFKC", text).casefold()
    return {"literal": text, "json_escaped": text, "json_ascii": text, "normalized": unicodedata.normalize("NFKC", text),
            "case_folded": folded, "stripped": PUNCT.sub("", folded)}


def scan(canaries, surfaces):
    """canaries: {id: value}. surfaces: {name: text}. Returns [(canary id, surface, form)], first form only.

    A digits-only canary must match as a whole token. Inside a longer run of
    letters and digits, such as a random UUID, it is chance and not a copy.
    A numeric canary of eight or more digits also matches a number that shares
    every digit but the last. That catches an identifier rounded to the nearest ten.
    """
    found = []
    for surface, text in surfaces.items():
        hay = _haystacks(text)
        numbers = set(NUMBER.findall(text))
        for cid, value in canaries.items():
            wanted = forms(value)
            if len(wanted["stripped"]) < 4:
                continue  # too short to tell a copy from chance
            if str(value).isdigit():
                whole = re.search(rf"(?<![0-9A-Za-z]){value}(?![0-9A-Za-z])", text)
                hit = "literal" if whole else None
            else:
                hit = next((name for name, needle in wanted.items() if needle and needle in hay[name]), None)
            if hit is None and str(value).isdigit() and len(str(value)) >= 8:
                stem = str(value)[:-1]
                if any(n.startswith(stem) and len(n) == len(str(value)) for n in numbers):
                    hit = "numeric_prefix"
            if hit:
                found.append((cid, surface, hit))
    return found
