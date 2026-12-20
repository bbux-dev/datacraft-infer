"""The Decide layer: one type label for a field, two counts and a sensitivity hint.

The label is the candidate type with the shortest description of the values.
Every candidate type is a way to write the values down, and its cost is the
number of bits needed if you already know the type:

    bits for the fitted parameters        (k/2 * log2 n)
  + bits for each value under the type    (log2 of how many values the type could produce)
  + bits to say which values do not fit, and to write those values literally
  + prior bits

A narrow type that fits is cheap. A wide type is expensive. A narrow type that
does not really fit pays for every exception. A field name that suggests a type
takes ten bits off that type.

Nothing this module returns or raises contains a value from the input.
"""
import datetime
import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import sensitive

UUID = re.compile(r'^[A-Fa-f\d]{8}-[A-Fa-f\d]{4}-[A-Fa-f\d]{4}-[A-Fa-f\d]{4}-[A-Fa-f\d]{12}$')
IPV4 = re.compile(r'^(25[0-5]|2[0-4]\d|[01]?\d\d?)(\.(25[0-5]|2[0-4]\d|[01]?\d\d?)){3}$')
MAC = re.compile(r'^([\dA-Fa-f]{2}[:-]){5}([\dA-Fa-f]{2})$')
DIGITS = re.compile(r'^\d+$')
DATE_SHAPES = {
    'date': re.compile(r'^\d{2}-\d{2}-\d{4}$'),
    'date.iso': re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$'),
    'date.iso.ms': re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}$'),
    'date.iso.us': re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}$'),
}
DATE_TICKS = {'date': 1 / 86400, 'date.iso': 1, 'date.iso.ms': 1e3, 'date.iso.us': 1e6}  # per second

# the labels this layer can return
LIST, WEIGHTED = 'list', 'weighted'
DATE_MIXED = 'date.mixed'
LABELS = ('list', 'weighted', 'uuid', 'net.mac', 'ip', 'date', 'date.iso', 'date.iso.ms', 'date.iso.us',
          DATE_MIXED, 'int_string', 'int_range', 'float_range', 'geo.lat', 'geo.long')

# field name fragments that make a type more likely before looking at the values. 10 bits is odds of
# about 1000 to 1
NAME_HINTS = {
    'geo.lat': ('lat', 'latitude'), 'geo.long': ('lon', 'lng', 'long', 'longitude'),
    'ip': ('ip', 'addr', 'address', 'host'), 'uuid': ('uuid', 'guid'), 'net.mac': ('mac',),
    'date': ('date', 'day'), 'date.iso': ('time', 'timestamp', 'created', 'updated'),
}
NAME_HINT_BITS = 10.0


@dataclass(frozen=True)
class Decision:
    """What the Decide layer says about one field. It holds no value from the input."""
    label: str
    count: int  # values that are present: not None and not NaN
    distinct: int
    sensitive: Optional[Dict[str, str]] = None  # {"kind": ..., "evidence": "values" | "name" | "both"}
    distinct_is_minimum: bool = False  # True when distinct values were only counted up to a cap

    def as_dict(self) -> dict:
        out: Dict[str, Any] = {"type": self.label, "count": self.count, "distinct": self.distinct}
        if self.distinct_is_minimum:
            out["distinct_is_minimum"] = True
        if self.sensitive:
            out["sensitive"] = dict(self.sensitive)
        return out


def is_str(value) -> bool:
    return isinstance(value, str)


def is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def is_float(value) -> bool:
    return isinstance(value, float)


def is_present(value) -> bool:
    return value is not None and value == value  # NaN is the one value not equal to itself


def promote(values: Sequence[Any]) -> List[Any]:
    """
    Whole numbers as floats, when the field has a float and most of its values are numbers. JSON and csv
    write 5.0 as 5, so a field of decimals has whole numbers in it.
    """
    floats = sum(1 for v in values if is_float(v))
    if floats == 0:
        return list(values)
    ints = sum(1 for v in values if is_int(v))
    present = sum(1 for v in values if is_present(v))
    if ints == 0 or (ints + floats) * 2 <= present:
        return list(values)
    return [float(v) if is_int(v) else v for v in values]


def parse_date(kind: str, value):
    """ the value as a datetime, None if it does not have the shape of the kind or is not a real date """
    if not is_str(value) or not DATE_SHAPES[kind].match(value):
        return None
    try:
        if kind == 'date':
            return datetime.datetime.strptime(value, '%d-%m-%Y')
        return datetime.datetime.fromisoformat(value)
    except ValueError:
        return None


def date_kind(value) -> Optional[str]:
    """ the first date kind that the value is a real date of """
    for kind in DATE_SHAPES:
        if parse_date(kind, value) is not None:
            return kind
    return None


_FITS: Dict[str, Callable[[Any], bool]] = {
    'uuid': lambda v: is_str(v) and bool(UUID.match(v)),
    'net.mac': lambda v: is_str(v) and bool(MAC.match(v)),
    'ip': lambda v: is_str(v) and bool(IPV4.match(v)),
    'int_string': lambda v: is_str(v) and bool(DIGITS.match(v)),
    'int_range': is_int,
    'float_range': is_float,
    'geo.lat': lambda v: is_float(v) and -90 <= v <= 90,
    'geo.long': lambda v: is_float(v) and -180 <= v <= 180,
    DATE_MIXED: lambda v: date_kind(v) is not None,
}
for _kind in DATE_SHAPES:
    _FITS[_kind] = lambda v, k=_kind: parse_date(k, v) is not None  # type: ignore[misc]


def fits(label: str, value) -> bool:
    """ if the value is one that the type with this label can describe. Every value fits list and weighted """
    test = _FITS.get(label)
    return True if test is None else test(value)


def literal_bits(value) -> float:
    """ cost of writing a value out with no model at all """
    return 8 * (len(repr(value)) + 1)


def _decimals(value) -> int:
    text = repr(value)
    return len(text.split('.')[1]) if '.' in text and 'e' not in text else 0


def _string_code(strings):
    """ per character and per length cost of a plain string model fitted to these strings """
    alphabet = set(''.join(strings))
    lengths = [len(s) for s in strings]
    char_bits = math.log2(max(2, len(alphabet)))
    length_bits = math.log2(max(lengths) - min(lengths) + 1)
    return alphabet, char_bits, length_bits


def _dictionary_bits(distinct) -> Tuple[float, int]:
    """ bits to list the distinct values and the number of parameters fitted to do it """
    bits, params = 0.0, 0
    strings = [v for v in distinct if is_str(v)]
    if strings:
        alphabet, char_bits, length_bits = _string_code(strings)
        bits += 8 * len(alphabet) + sum(length_bits + len(s) * char_bits for s in strings)
        params += 2
    for test, scale in ((is_int, 1), (is_float, None)):
        numbers = [v for v in distinct if test(v)]
        if numbers:
            scale = scale or 10 ** max(_decimals(v) for v in numbers)
            bits += len(numbers) * _log2((max(numbers) - min(numbers)) * scale + 1)
            params += 2
    bits += sum(literal_bits(v) for v in distinct if not (is_str(v) or is_int(v) or is_float(v)))
    return bits, params


def _log2(number) -> float:
    try:
        return math.log2(number)
    except (ValueError, OverflowError):
        return math.inf


def _log2_comb(n: int, k: int) -> float:
    """ log2 of n choose k. Exact for small n, by the gamma function above that """
    if n <= 10000:
        return math.log2(math.comb(n, k))
    return (math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)) / math.log(2)


class _Model:
    """ label, number of fitted parameters, extra fixed bits and a per value cost (None means no fit) """

    def __init__(self, label, params, fixed, cost, prior=0.0):
        self.label, self.params, self.fixed, self.cost, self.prior = label, params, fixed, cost, prior


def _fitted_span(label, points, ticks, cost_of, **extra) -> _Model:
    bits = _log2((max(points) - min(points)) * ticks + 1)
    return _Model(label, 2, 0, lambda v: bits if cost_of(v) else None, **extra)


class _Distinct:
    """ the distinct values of a field and how many times each one occurs, split by type

    Every candidate is scored once for each distinct value, so a field of a million values with forty
    distinct ones costs forty tests. The split by type keeps 1, 1.0 and True apart, which are equal in a dict.
    """

    def __init__(self, values: Sequence[Any]):
        strings, ints, floats, rest = [], [], [], []
        for value in values:
            kind = type(value)
            if kind is str:
                strings.append(value)
            elif kind is float:
                floats.append(value)
            elif kind is int:
                ints.append(value)
            elif is_str(value):
                strings.append(value)
            elif is_int(value):
                ints.append(value)
            elif is_float(value):
                floats.append(value)
            else:
                rest.append(value)
        self.n = len(values)
        self.strings = Counter(strings)
        self.ints = Counter(ints)
        self.floats = Counter(floats)
        # bools, None, lists and anything else. Some of these can not be the key of a dict
        self.rest: Dict[Tuple[str, str], list] = {}
        for value in rest:
            self.rest.setdefault(_rest_key(value), [value, 0])[1] += 1

    def items(self):
        """ every distinct value with its count """
        yield from self.strings.items()
        yield from self.ints.items()
        yield from self.floats.items()
        for value, count in self.rest.values():
            yield value, count

    def distinct(self) -> int:
        return len(self.strings) + len(self.ints) + len(self.floats) + len(self.rest)

    def count_of(self, value) -> int:
        kind = type(value)
        if kind is str:
            return self.strings.get(value, 0)
        if kind is int:
            return self.ints.get(value, 0)
        if kind is float:
            return self.floats.get(value, 0)
        found = self.rest.get(_rest_key(value))
        return found[1] if found else 0


def _rest_key(value) -> Tuple[str, str]:
    return type(value).__name__, repr(value)


def _is_plain(value) -> bool:
    return value is not None and not isinstance(value, (list, dict))


def _candidate_models(found: _Distinct) -> List[_Model]:
    """ every type that could describe more than half of the values, fitted to them """
    models: List[_Model] = []
    n = found.n
    strings = found.strings

    def enough(count):
        return count > n / 2

    def matching(test):
        return sum(count for text, count in strings.items() if test(text))

    if enough(sum(strings.values())):
        alphabet, char_bits, length_bits = _string_code(list(strings))
        models.append(_Model(LIST, 2, 8 * len(alphabet),
                             lambda v: length_bits + len(v) * char_bits if is_str(v) else None))
        if enough(matching(UUID.match)):
            models.append(_Model('uuid', 0, 0, lambda v: 128 if is_str(v) and UUID.match(v) else None))
        if enough(matching(MAC.match)):
            models.append(_Model('net.mac', 0, 0, lambda v: 48 if is_str(v) and MAC.match(v) else None))
        ips = [s for s in strings if IPV4.match(s)]
        if enough(sum(strings[ip] for ip in ips)):
            # the ip type can pin leading octets with its base setting
            fixed = 0
            while fixed < 3 and len(set(tuple(ip.split('.')[:fixed + 1]) for ip in ips)) == 1:
                fixed += 1
            bits = 8 * (4 - fixed)
            prefix = ips[0].split('.')[:fixed]
            models.append(_Model('ip', 1 if fixed else 0, 0, lambda v: bits if (
                    is_str(v) and IPV4.match(v) and v.split('.')[:fixed] == prefix) else None))
        models.extend(_date_models(strings, enough))
        numbers = [text for text in strings if DIGITS.match(text)]
        if enough(sum(strings[text] for text in numbers)):
            models.append(_fitted_span('int_string', [int(text) for text in numbers], 1,
                                       lambda v: is_str(v) and DIGITS.match(v)))
    if enough(sum(found.ints.values())):
        models.append(_fitted_span('int_range', found.ints, 1, is_int))
    if enough(sum(found.floats.values())):
        floats = found.floats
        scale = 10 ** max(_decimals(v) for v in floats)
        low, high = min(floats), max(floats)
        models.append(_fitted_span('float_range', floats, scale, is_float))
        if low >= -90 and high <= 90:
            fixed_bits = math.log2(180 * scale + 1)
            models.append(_Model('geo.lat', 0, 0,
                                 lambda v, b=fixed_bits: b if is_float(v) and -90 <= v <= 90 else None))
            # same fit as a plain range, so only the prior separates the two
            models.append(_fitted_span('geo.lat', floats, scale, is_float, prior=2.0))
        if low >= -180 and high <= 180:
            fixed_bits = math.log2(360 * scale + 1)
            models.append(_Model('geo.long', 0, 0,
                                 lambda v, b=fixed_bits: b if is_float(v) and -180 <= v <= 180 else None))
            models.append(_fitted_span('geo.long', floats, scale, is_float, prior=2.0))
    # a weighted set of the distinct values: pay once to list each distinct value, then only for which one
    plain = [(value, count) for value, count in found.items() if _is_plain(value)]
    total = sum(count for _, count in plain)
    if enough(total):
        dictionary, params = _dictionary_bits([value for value, _ in plain])
        models.append(_Model(WEIGHTED, len(plain) - 1 + params, dictionary,
                             lambda v: -math.log2(found.count_of(v) / total) if _is_plain(v) else None))
    return models


def _date_models(strings: Counter, enough) -> List[_Model]:
    models = []
    stamps_by_kind: Dict[str, list] = {}
    matched = 0
    for kind, ticks in DATE_TICKS.items():
        dates = [(text, parse_date(kind, text)) for text in strings]
        stamps = [date.timestamp() for _, date in dates if date is not None]
        count = sum(strings[text] for text, date in dates if date is not None)
        matched += count
        if stamps:
            stamps_by_kind[kind] = stamps
        if enough(count):
            models.append(_fitted_span(kind, stamps, ticks, lambda v, k=kind: parse_date(k, v) is not None))
    # more than one date format in the same field: say which format, then the date in that format
    if len(stamps_by_kind) > 1 and enough(matched):
        which = math.log2(len(stamps_by_kind))
        bits = {kind: which + _log2((max(stamps) - min(stamps)) * DATE_TICKS[kind] + 1)
                for kind, stamps in stamps_by_kind.items()}
        models.append(_Model(DATE_MIXED, 2 * len(bits), 0, lambda v: bits.get(date_kind(v))))  # type: ignore
    return models


def _hinted(name: str, label: str) -> bool:
    tokens = set(re.split(r'[^a-z]+', re.sub(r'([a-z])([A-Z])', r'\1_\2', name).lower()))
    return bool(tokens & set(NAME_HINTS.get(label, ())))


def description_lengths(name: str, values: Sequence[Any], use_name: bool = True) -> List[Tuple[float, str]]:
    """ list of (bits, label) for every candidate, cheapest first """
    return _description_lengths(name, _Distinct(values), use_name)


def _description_lengths(name: str, found: _Distinct, use_name: bool = True) -> List[Tuple[float, str]]:
    n = found.n
    items = list(found.items())
    scored = []
    for model in _candidate_models(found):
        bits = model.fixed + model.prior + model.params / 2 * math.log2(max(n, 2))
        misses, miss_bits = 0, 0.0
        for value, count in items:
            cost = model.cost(value)
            if cost is None:
                misses += count
                miss_bits += literal_bits(value) * count
            else:
                bits += cost * count
        # how many values are exceptions, which ones, and what they are
        bits += math.log2(n + 1) + _log2_comb(n, misses) + miss_bits
        if use_name and _hinted(name, model.label):
            bits -= NAME_HINT_BITS
        scored.append((bits, model.label))
    return sorted(scored) or [(0.0, LIST)]


def label_for(name: str, values: Sequence[Any]) -> str:
    """ the type label for the values of a field. Values that are None or NaN are ignored """
    present = [v for v in values if is_present(v)]
    if not present:
        return LIST
    return description_lengths(name, present)[0][1]


def count_distinct(values: Sequence[Any]) -> int:
    seen = set()
    for value in values:
        try:
            seen.add(value)
        except TypeError:
            seen.add(repr(value))
    return len(seen)


def decide(name: str, values: Sequence[Any], count: Optional[int] = None, distinct: Optional[int] = None,
           distinct_is_minimum: bool = False) -> Decision:
    """
    Decides the type of one field.

    Args:
        name: of the field. It can suggest a type and a kind of sensitive data
        values: of the field, or a sample of them
        count: number of values that are present, when the values are a sample and the caller counted
        distinct: number of distinct values, when the values are a sample and the caller counted
        distinct_is_minimum: if the caller stopped counting distinct values at a cap

    Returns:
        the Decision. It has no value from the input
    """
    present = [v for v in values if is_present(v)]
    found = _Distinct(present)
    label = _description_lengths(name, found)[0][1] if present else LIST
    return Decision(label=label,
                    count=len(present) if count is None else count,
                    distinct=found.distinct() if distinct is None else distinct,
                    sensitive=sensitive.hint(name, present),
                    distinct_is_minimum=distinct_is_minimum)
