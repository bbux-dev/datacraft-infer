"""The Build layer: the Field Spec for a field, from its type label and its values.

The builders are the generate_spec parts of the analyzers that were in datacraft 0.14. They are called by
label. This is the only layer that copies a value from the input into the spec. A masked field gets a spec
with a generator that only keeps the shape of the values: the type, the length, the number of digits.
"""
import math
import os
import random
from typing import Any, Dict, List, Optional

from . import decide, helpers
from .decide import fits, is_float, is_int, is_str, parse_date

_DATE_FORMAT = '%d-%m-%Y'  # format of the date type when none is specified
_NUMERIC_LABELS = ('int_range', 'float_range', 'geo.lat', 'geo.long')


def build(name: str, values: List[Any], label: str, refs, **kwargs) -> Dict[str, Any]:
    """
    Builds the Field Spec for a field.

    Args:
        name: of the field
        values: of the field
        label: the type label from the Decide layer
        refs: datacraft.RefsAggregator, for specs that need refs

    Keyword Args:
        limit (int): for lists or weighted values, down sample to this size if needed
        limit_weighted (bool): take top N limit weights
        duplication_threshold (float): ratio of unique to total items, above this weighted values are used

    Returns:
        the Field Spec
    """
    limit = kwargs.get('limit', 0)
    if label in (decide.LIST, decide.WEIGHTED):
        return _values_spec(label, values, **kwargs)
    if label in ('geo.lat', 'geo.long', 'net.mac', 'date.iso', 'date.iso.ms', 'date.iso.us'):
        # these specs have no value in them, one value of the type is enough
        return {"type": label} if any(fits(label, v) for v in values) else _default_spec(values, **kwargs)
    if label == 'uuid':
        return _uuid_spec(values)
    # the type was decided with exceptions allowed, the spec is built from the values that fit the type
    fit = [v for v in values if fits(label, v)]
    if not fit:
        return _default_spec(values, **kwargs)
    if label in ('int_range', 'float_range'):
        return numeric_spec(fit, limit)
    if label == 'int_string':
        spec = numeric_spec([int(v) for v in fit], limit)
        spec.setdefault("config", {})["cast"] = "str"
        return spec
    if label == 'ip':
        return _ip_spec(fit)
    if label == 'date':
        return _date_spec(fit)
    if label == decide.DATE_MIXED:
        return _mixed_dates_spec(name, fit, refs)
    raise ValueError(f'No builder for type label {label}')


def mask(name: str, values: List[Any], label: str) -> Dict[str, Any]:
    """
    The Field Spec for a field whose values must not be copied.

    Args:
        name: of the field
        values: of the field
        label: the type label from the Decide layer

    Returns:
        a Field Spec that has the type and the shape of the values, and none of the values
    """
    fit = [v for v in values if fits(label, v)]
    if label in ('uuid', 'net.mac', 'ip', 'date', 'date.iso', 'date.iso.ms', 'date.iso.us', 'geo.lat', 'geo.long'):
        return {"type": label}
    if label == decide.DATE_MIXED:
        return {"type": "date.iso"}
    if label == 'int_range' and fit:
        return _masked_int(fit)
    if label == 'int_string' and fit:
        spec = _masked_int([int(v) for v in fit])
        spec["config"] = {"cast": "str"}
        return spec
    if label == 'float_range' and fit:
        return _masked_float(fit)
    numbers = [v for v in values if is_int(v) or is_float(v)]
    texts = [v for v in values if is_str(v)]
    if numbers and not texts:
        return _masked_int(numbers) if all(is_int(v) for v in numbers) else _masked_float(numbers)
    return _masked_text([str(v) for v in values if v is not None])


def copies_values(spec: Any) -> bool:
    """ if the Field Spec has values from the input in it: a list, weights, the ends of a range, a base """
    if not isinstance(spec, dict):
        return True
    if 'data' in spec:
        return True
    config = spec.get('config') or {}
    return any(key in config for key in ('base', 'start', 'end'))


def numeric_spec(values: List[Any], limit: int) -> Dict[str, Any]:
    if helpers.is_nested_lists(v for v in values):
        return compute_list_range(values)
    if len(set(values)) > 1 and helpers.all_is_numeric(values):
        return compute_range(values)

    if limit > 0 and len(values) > limit:
        values = random.sample(values, limit)
    return {
        "type": "values",
        "data": list(set(values))
    }


def compute_range(values: List[Any]) -> Dict[str, Any]:
    """ rand_range or rand_int_range spec from the min and max of the values """
    if not helpers.all_is_numeric(values):
        raise ValueError("All values in the list must be numeric.")

    type_key = "rand_range"
    if all(isinstance(value, int) for value in values):
        type_key = "rand_int_range"

    return {
        "type": type_key,
        "data": [min(values), max(values)]
    }


def compute_list_range(values: list) -> dict:
    """ rand_range or rand_int_range spec for lists of numbers """
    if helpers._all_lists_empty(values):
        return {
            "type": "values",
            "data": [[]]
        }
    max_value = max(num for sublist in values for num in sublist)
    min_value = min(num for sublist in values for num in sublist)

    weights = helpers.calculate_list_size_weights(values)

    if helpers._all_lists_of_type(values, int):
        field_type = "rand_int_range"
    else:
        field_type = "rand_range"

    return {
        "type": field_type,
        "data": [min_value, max_value],
        "config": {"count": weights, "as_list": True}
    }


def compute_str_list_spec(values: list) -> dict:
    """ values spec for lists of strings """
    weights = helpers.calculate_list_size_weights(values)
    flat_list = [s for sublist in values for s in sublist]
    unique_strings = sorted(list(set(flat_list)))

    return {
        "type": "values",
        "data": unique_strings,
        "config": {"count": weights, "as_list": True}
    }


def _values_spec(label: str, values: List[Any], **kwargs) -> Dict[str, Any]:
    if values and helpers.is_nested_lists(v for v in values):
        return _default_spec(values, **kwargs)
    if helpers._all_is_str(values):
        return _string_spec(values, **kwargs)
    present = [v for v in values if decide.is_present(v)]
    if label == decide.WEIGHTED and present and helpers.all_is_numeric(present) and len(set(present)) > 1:
        return _weighted_numbers_spec(present, **kwargs)
    return _default_spec(values, **kwargs)


def _string_spec(values: List[Any], **kwargs) -> Dict[str, Any]:
    limit = kwargs.get('limit', 0)
    sample_weights = kwargs.get('limit_weighted', False)
    duplication_threshold = kwargs.get('duplication_threshold', 0.2)

    # unique values, just rotate through them
    if not values or not helpers.is_significantly_duplicated(values, duplication_threshold):
        if limit > 0 and len(values) > limit:
            values = random.sample(values, limit)
        return {
            "type": "values",
            "data": values
        }
    # use weighted values
    weighted_values = helpers.calculate_weights(values)
    if sample_weights:
        weighted_values = helpers.top_n_items(weighted_values, limit)
    return {
        "type": "values",
        "data": weighted_values
    }


def _weighted_numbers_spec(values: List[Any], **kwargs) -> Dict[str, Any]:
    """ numbers that are a few repeated codes and not a range, such as 200, 404 and 500 """
    weighted_values = helpers.calculate_weights(values)
    if kwargs.get('limit_weighted', False):
        weighted_values = helpers.top_n_items(weighted_values, kwargs.get('limit', 0))
    spec: Dict[str, Any] = {
        "type": "values",
        "data": weighted_values
    }
    # the keys are strings once the spec is written as JSON, the cast keeps the values numbers
    if all(is_int(v) for v in values):
        spec["config"] = {"cast": "int"}
    elif all(is_float(v) for v in values):
        spec["config"] = {"cast": "float"}
    return spec


def _default_spec(values: List[Any], **kwargs) -> Dict[str, Any]:
    """ when nothing else works """
    # handle leaf nodes that are lists
    if values and helpers.is_nested_lists(v for v in values):
        if helpers.all_is_numeric(values[0]):
            return compute_list_range(values)
        if helpers.all_list_is_str(values):
            return compute_str_list_spec(values)
        return {
            "type": "values",
            "data": values
        }
    if _count_distinct(values) > 1 and helpers.all_is_numeric(values):
        return compute_range(values)
    if helpers.requires_substitution(values):
        values = helpers.substitute(values)

    limit = kwargs.get('limit', 0)
    sample_weights = kwargs.get('limit_weighted', False)

    # unique values, just rotate through them
    if _count_distinct(values) == len(values):
        if limit > 0 and len(values) > limit:
            values = random.sample(values, limit)
        return {
            "type": "values",
            "data": values
        }
    # use weighted values
    weighted_values = _weights(values)
    if sample_weights:
        weighted_values = helpers.top_n_items(weighted_values, limit)
    return {
        "type": "values",
        "data": weighted_values
    }


def _count_distinct(values: List[Any]) -> int:
    return decide.count_distinct(values)


def _weights(values: List[Any]) -> dict:
    try:
        return helpers.calculate_weights(values)
    except TypeError:
        # a mix of lists and other values, a list can not be the key of a weight
        return helpers.calculate_weights([v if not isinstance(v, list) else repr(v) for v in values])


def _uuid_spec(values: List[Any]) -> Dict[str, Any]:
    if any(fits('uuid', value) and value == value.lower() for value in values):
        return {
            "type": "uuid"
        }
    return {
        "type": "uuid",
        "config": {
            "cast": "upper"
        }
    }


def _ip_spec(values: List[str]) -> Dict[str, Any]:
    spec: Dict[str, Any] = {"type": "ip"}
    base = os.path.commonprefix(values).rpartition('.')[0]
    if len(base) > 0:
        spec["config"] = {"base": base}
    return spec


def _date_spec(values: List[str]) -> Dict[str, Any]:
    spec: Dict[str, Any] = {"type": "date"}
    # keep the range of dates that was observed, default is dates around today
    dates = sorted(set(parse_date('date', value) for value in values))
    if len(dates) > 1:
        spec['config'] = {
            'start': dates[0].strftime(_DATE_FORMAT),
            'end': dates[-1].strftime(_DATE_FORMAT)
        }
    return spec


def _mixed_dates_spec(name: str, values: List[str], refs) -> Dict[str, Any]:
    """ weighted_ref of one ref for each date format that was observed """
    counts = {kind: 0 for kind in decide.DATE_SHAPES}
    for value in values:
        counts[decide.date_kind(value)] += 1  # type: ignore[index]
    counts = {kind: count for kind, count in counts.items() if count > 0}
    if len(counts) == 1:
        return {"type": next(iter(counts))}
    total = sum(counts.values())
    weighted_refs = {}
    for idx, (field_type, count) in enumerate(counts.items()):
        ref_key = f'{name}_ref{idx}'
        refs.add(ref_key, {"type": field_type})
        weighted_refs[ref_key] = count / total
    return {
        "type": "weighted_ref",
        "data": weighted_refs
    }


def _masked_int(values: List[int]) -> Dict[str, Any]:
    digits = max(len(str(abs(v))) for v in values)
    top = 10 ** digits - 1
    if any(v < 0 for v in values):
        return {"type": "rand_int_range", "data": [-top, top]}
    return {"type": "rand_int_range", "data": [0 if digits == 1 else 10 ** (digits - 1), top]}


def _masked_float(values: List[float]) -> Dict[str, Any]:
    finite = [abs(v) for v in values if math.isfinite(v)]
    largest = max(finite) if finite else 1.0
    top = 10.0 ** math.ceil(math.log10(largest)) if largest > 0 else 1.0
    precision = min(6, max((decide._decimals(v) for v in values), default=0))
    return {"type": "rand_range", "data": [-top if any(v < 0 for v in values) else 0.0, top],
            "config": {"precision": precision}}


def _masked_text(texts: List[str]) -> Dict[str, Any]:
    lengths = [len(text) for text in texts] or [8]
    characters = set(''.join(texts))
    name: Optional[str] = None
    for candidate, test in (("digits", str.isdigit), ("lower", lambda c: c.isascii() and c.islower()),
                            ("upper", lambda c: c.isascii() and c.isupper()),
                            ("letters", lambda c: c.isascii() and c.isalpha())):
        if characters and all(test(c) for c in characters):  # type: ignore[operator]
            name = candidate
            break
    spec: Dict[str, Any] = {"type": "char_class", "data": name or "word"}
    low, high = max(1, min(lengths)), max(1, max(lengths))
    spec["config"] = {"count": low} if low == high else {"min": low, "max": high}
    return spec
