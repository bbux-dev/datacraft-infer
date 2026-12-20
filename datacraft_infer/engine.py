"""Joins the three layers: Read, Decide and Build."""
import logging
import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import datacraft
from datacraft import registries

from . import build, decide, read
from .tree import process_records

_log = logging.getLogger(__name__)

# modules of the analyzers that are built in to datacraft 0.14 and 0.15. Their scores are not used
_BUILT_IN_MODULES = ('datacraft._infer', 'datacraft_infer')


@dataclass
class Inference:
    """ the result of inference """
    spec: dict  # the Data Spec
    fields: List[dict] = field(default_factory=list)  # one report for each leaf field, with no value in it


@dataclass
class Options:
    limit: int = 0
    limit_weighted: bool = False
    duplication_threshold: float = 0.2
    sample_size: Optional[int] = None
    sample_ratio: Optional[float] = None
    seed: Optional[int] = None
    workers: int = 1
    mask: Sequence[str] = ()
    mask_sensitive: bool = False

    @classmethod
    def from_kwargs(cls, kwargs: dict) -> 'Options':
        known = {key: value for key, value in kwargs.items() if key in cls.__dataclass_fields__}
        options = cls(**known)
        if isinstance(options.mask, str):
            options.mask = [options.mask]
        options.mask = list(options.mask or ())
        options.workers = int(options.workers or 1)
        return options

    def builder_kwargs(self) -> dict:
        return {'limit': self.limit, 'limit_weighted': self.limit_weighted,
                'duplication_threshold': self.duplication_threshold}


class FieldHandler:
    """ decides and builds the spec of one field at a time """

    def __init__(self, options: Options, counts: Optional[Dict[read.Path, read.Counts]] = None):
        self.options = options
        self.counts = counts or {}
        # each handler has its own refs, so they are not shared between calls
        self.ref_agg = datacraft.RefsAggregator()
        self.reports: List[dict] = []
        self.masks_used: set = set()

    def handle(self, name: str, values: List[Any], path: read.Path) -> Any:
        dotted = '.'.join(path)
        counted = self.counts.get(path)
        promoted = decide.promote(values)
        if counted is None:
            decision = decide.decide(name, promoted)
        else:
            decision = decide.decide(name, promoted, counted.count, counted.distinct, counted.distinct_is_minimum)
        report = dict(field=dotted, **decision.as_dict())

        masked = self._masked(name, dotted, decision)
        if masked:
            spec = build.mask(name, promoted, decision.label)
        else:
            analyzer = _custom_analyzer(values)
            kwargs = self.options.builder_kwargs()
            if analyzer is not None:
                report['analyzer'] = type(analyzer).__name__
                spec = analyzer.generate_spec(name=name, values=values, refs=self.ref_agg, **kwargs)
            else:
                spec = build.build(name, promoted, decision.label, self.ref_agg, **kwargs)
        report['masked'] = masked
        report['values_copied'] = not masked and build.copies_values(spec)
        self.reports.append(report)
        _log.debug('Field: %s type: %s masked: %s', dotted, decision.label, masked)
        return spec

    def _masked(self, name: str, dotted: str, decision: decide.Decision) -> bool:
        masked = self.options.mask_sensitive and decision.sensitive is not None
        for mask in self.options.mask:
            if mask in (name, dotted):
                self.masks_used.add(mask)
                masked = True
        return masked

    def check_masks(self) -> None:
        """ a mask that matched no field is an error, the values of the field it was meant for were copied """
        unused = [mask for mask in self.options.mask if mask not in self.masks_used]
        if unused:
            raise ValueError('No field found for mask: ' + ', '.join(unused))


def _custom_analyzer(values: List[Any]):
    """ the analyzer that a user registered with the highest score above zero for the values, if any """
    best, top_score = None, 0.0
    for key in registries.registered_analyzers():
        candidate = registries.lookup_analyzer(key)
        if type(candidate).__module__.startswith(_BUILT_IN_MODULES):
            continue
        if candidate is None or not isinstance(candidate, datacraft.ValueListAnalyzer):
            raise LookupError(f"Analyzer with name {key} registered but not valid: {candidate}")
        score = candidate.compatibility_score(v for v in values)
        if score > top_score:
            best, top_score = candidate, score
    return best


def infer_examples(examples: Iterable[dict], **kwargs) -> Inference:
    """
    Infers the Data Spec for the example records, and reports what was decided for each field.

    Args:
        examples: records to infer the Data Spec from

    Keyword Args:
        limit (int): for lists or weighted values, down sample to this size if needed
        limit_weighted (bool): take top N limit weights
        duplication_threshold (float): ratio of unique to total items, above this weighted values are used
        sample_size (int): decide from a random sample of this many records
        sample_ratio (float): decide from a random sample with this share of the records
        seed (int): for the random sample
        mask (list): names or dotted paths of fields whose values must not be copied into the spec
        mask_sensitive (bool): do the same for each field that has a sensitivity hint

    Returns:
        Inference with the spec and the report for each field
    """
    options = Options.from_kwargs(kwargs)
    counts = None
    if read.check_sample_options(options.sample_size, options.sample_ratio):
        records, counts = read.sample_records(examples or [], options.sample_size, options.sample_ratio, options.seed)
    else:
        records = examples if isinstance(examples, list) else list(examples or [])
    if len(records) == 0:
        _check_no_masks(options)
        return Inference({})
    handler = FieldHandler(options, counts)
    spec = process_records(records, handler.handle)
    if len(handler.ref_agg.refs) > 0:
        spec["refs"] = handler.ref_agg.refs
    handler.check_masks()
    return Inference(spec, handler.reports)


def infer_csv(file_path, **kwargs) -> Inference:
    """
    Infers the Data Spec for a csv file with a header, and reports what was decided for each field.

    Args:
        file_path: path to the csv file

    Keyword Args:
        the ones of infer_examples, and
        workers (int): number of processes to split the work between

    Returns:
        Inference with the spec and the report for each field
    """
    options = Options.from_kwargs(kwargs)
    table = read.read_csv(file_path, options.sample_size, options.sample_ratio, options.seed, options.workers)
    if table.rows == 0:
        _check_no_masks(options)
        return Inference({})
    counts: Optional[Dict[read.Path, read.Counts]] = None
    if table.counts is not None:
        counts = {(name,): counted for name, counted in zip(table.names, table.counts)}
    handler = FieldHandler(options, counts)
    results = None
    if options.workers > 1 and table.counts is None and len(table.names) > 1:
        results = _handle_in_processes(handler, table, options.workers)
    if results is None:
        results = [handler.handle(name, values, (name,)) for name, values in zip(table.names, table.columns)]
    spec = dict(zip(table.names, results))
    if len(handler.ref_agg.refs) > 0:
        spec["refs"] = handler.ref_agg.refs
    handler.check_masks()
    return Inference(spec, handler.reports)


def _check_no_masks(options: Options) -> None:
    if options.mask:
        raise ValueError('No field found for mask: ' + ', '.join(options.mask))


# set before the processes are forked, so that they inherit the columns and nothing is copied through a pipe
_SHARED: Dict[str, Any] = {}


def _handle_in_processes(handler: FieldHandler, table: read.Table, workers: int) -> Optional[list]:
    try:
        context = multiprocessing.get_context('fork')
    except ValueError:
        return None
    _SHARED.update(handler=handler, table=table)
    try:
        with ProcessPoolExecutor(min(workers, len(table.names)), mp_context=context) as pool:
            outcomes = list(pool.map(_handle_one, range(len(table.names))))
    finally:
        _SHARED.clear()
    specs = []
    for spec, reports, refs, masks_used in outcomes:
        specs.append(spec)
        handler.reports.extend(reports)
        handler.masks_used.update(masks_used)
        for key, value in refs.items():
            handler.ref_agg.add(key, value)
    return specs


def _handle_one(index: int) -> Tuple[Any, list, dict, set]:
    handler, table = _SHARED['handler'], _SHARED['table']
    name = table.names[index]
    # a process handles more than one field, each result has only what its own field added
    handler.reports, handler.masks_used, handler.ref_agg = [], set(), datacraft.RefsAggregator()
    spec = handler.handle(name, table.columns[index], (name,))
    return spec, handler.reports, handler.ref_agg.refs, handler.masks_used


def from_examples(examples: List[dict], **kwargs) -> dict:
    """
    Generates a Data Spec from the list of example JSON records

    Args:
        examples (list): Data to infer Data Spec from

    Keyword Args:
        limit (int): for lists or weighted values, down sample to this size if needed
        limit_weighted (bool): take top N limit weights
        duplication_threshold (float): ratio of unique to total items, if above this threshold, use weighted values
        sample_size (int): decide from a random sample of this many records
        sample_ratio (float): decide from a random sample with this share of the records
        seed (int): for the random sample
        mask (list): names or dotted paths of fields whose values must not be copied into the spec
        mask_sensitive (bool): do the same for each field that has a sensitivity hint

    Returns:
        dict: Data Spec as dictionary

    Examples:
        >>> import datacraft_infer
        >>> xmpls = [{"bar": 22.3, "baz": "single"}, {"bar": 44.5, "baz": "double"}]
        >>> datacraft_infer.from_examples(xmpls)
        {'bar': {'type': 'rand_range', 'data': [22.3, 44.5]}, 'baz': {'type': 'values', 'data': ['single', 'double']}}
    """
    return infer_examples(examples, **kwargs).spec


def csv_to_spec(file_path, **kwargs) -> dict:
    """
    Reads the csv file and infers the Data Spec for its columns. The first row is the header.

    Args:
        file_path (str): The path to the CSV file.

    Keyword Args:
        the ones of from_examples, and
        workers (int): number of processes to split the work between

    Returns:
        dict: The inferred data spec from the CSV data.
    """
    return infer_csv(file_path, **kwargs).spec


def infer_csv_select(file_path) -> dict:
    """
    Infers a csv_select spec from the given csv file

    Args:
        file_path (str): The path to the CSV file.

    Returns:
        dict: The csv_select Data Spec for the given csv data.
    """
    names = read.csv_header(file_path)
    return {
        "placeholder": {
            "type": "csv_select",
            "data": {name: index + 1 for index, name in enumerate(names)},
            "config": {
                "datafile": os.path.basename(file_path),
                "headers": True,
            }
        }
    }


def describe(name: str, values: Sequence[Any]) -> dict:
    """
    The Decide layer alone, for one field: the type, the two counts and the sensitivity hint.

    Returns:
        dict with type, count, distinct and, if one was detected, sensitive. It has no value from the input.
    """
    return decide.decide(name, decide.promote(list(values))).as_dict()
