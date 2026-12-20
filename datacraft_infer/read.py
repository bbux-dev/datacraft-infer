"""The Read layer: one pass over the input.

A csv file is read with the standard library into one list of values for each column. With a sample option
the pass keeps a random sample of the rows, counts the values of every row, and converts only the sampled
rows. A file can be split into byte ranges that are read by separate processes.

JSON files are loaded whole, as they were in datacraft 0.14.
"""
import csv
import json
import logging
import multiprocessing
import os
import random
import re
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

_log = logging.getLogger(__name__)

# distinct values are counted up to this number when the values are sampled
DISTINCT_CAP = 10000

# the cells that pandas reads as missing by default, so that a csv file reads as it did with datacraft 0.14
MISSING = frozenset(('', '#N/A', '#N/A N/A', '#NA', '-1.#IND', '-1.#QNAN', '-NaN', '-nan', '1.#IND', '1.#QNAN',
                     '<NA>', 'N/A', 'NA', 'NULL', 'NaN', 'None', 'n/a', 'nan', 'null'))
_BOOLEANS = {'True': True, 'TRUE': True, 'true': True, 'False': False, 'FALSE': False, 'false': False}
_INT = re.compile(r'[+-]?\d+\Z')
_FLOAT = re.compile(r'[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?\Z')
_NUMBER_START = frozenset('0123456789+-.')

Path = Tuple[str, ...]


@dataclass
class Counts:
    """ what the full pass counted for one field, when the values that were kept are only a sample """
    count: int = 0
    distinct: int = 0
    distinct_is_minimum: bool = False


@dataclass
class Table:
    """ the columns of a csv file """
    names: List[str]
    columns: List[list]
    rows: int  # rows in the file, the columns are shorter when they are a sample
    counts: Optional[List[Counts]] = None  # None when the columns have every row
    ragged_rows: int = 0


@dataclass
class _Part:
    """ what one process read from its byte range of a csv file """
    rows: int = 0
    ragged_rows: int = 0
    columns: Optional[List[list]] = None
    sample: List[list] = field(default_factory=list)
    counts: List[int] = field(default_factory=list)
    seen: List[set] = field(default_factory=list)
    capped: List[bool] = field(default_factory=list)


def parse_cell(text: str) -> Any:
    """ the cell of a csv file as None, a bool, an int, a float or the text itself """
    if text in MISSING:
        return None
    if text[0] in _NUMBER_START:
        if _INT.match(text):
            return int(text)
        if _FLOAT.match(text):
            return float(text)
        return text
    return _BOOLEANS.get(text, text)


def check_sample_options(sample_size: Optional[int], sample_ratio: Optional[float]) -> bool:
    """ validates the two sample options, returns True if the read is to sample """
    if sample_size is not None and sample_ratio is not None:
        raise ValueError('Use one of sample_size and sample_ratio, not both')
    if sample_size is not None and (isinstance(sample_size, bool) or not isinstance(sample_size, int)
                                    or sample_size < 1):
        raise ValueError('sample_size must be a whole number of 1 or more')
    if sample_ratio is not None and not 0 < sample_ratio <= 1:
        raise ValueError('sample_ratio must be above 0 and at most 1')
    return sample_size is not None or sample_ratio is not None


def csv_header(file_path) -> List[str]:
    """ names of the columns of a csv file. A repeated name gets a number, as pandas does it """
    with open(file_path, newline='', encoding='utf-8-sig') as handle:
        header = next(csv.reader(handle), None)
    if header is None:
        return []
    return _unique_names(header)


def _unique_names(header: Sequence[str]) -> List[str]:
    names: List[str] = []
    seen: Dict[str, int] = {}
    for position, name in enumerate(header):
        if name == '':
            name = f'Unnamed: {position}'
        if name in seen:
            seen[name] += 1
            name = f'{name}.{seen[name]}'
        seen.setdefault(name, 0)
        names.append(name)
    return names


def read_csv(file_path, sample_size: Optional[int] = None, sample_ratio: Optional[float] = None,
             seed: Optional[int] = None, workers: int = 1) -> Table:
    """
    Reads a csv file in one pass.

    Args:
        file_path: path to the csv file
        sample_size: keep a random sample of this many rows
        sample_ratio: keep each row with this probability
        seed: for the random sample
        workers: number of processes to split the read between

    Returns:
        the Table of the columns. With a sample option the columns have the sampled rows only, and the
        counts are from every row.
    """
    sampled = check_sample_options(sample_size, sample_ratio)
    file_path = os.fspath(file_path)
    names = csv_header(file_path)
    if not names:
        return Table([], [], 0)
    parts: Optional[List[_Part]] = None
    if workers and workers > 1:
        parts = _read_parts(file_path, len(names), sample_size, sample_ratio, seed, workers)
    if parts is None:
        with open(file_path, newline='', encoding='utf-8-sig') as handle:
            reader = csv.reader(handle)
            next(reader)
            parts = [_read_rows(reader, len(names), sample_size, sample_ratio, seed)]
    ragged = sum(part.ragged_rows for part in parts)
    if ragged:
        _log.warning('%d rows of %s do not have %d cells, missing cells are read as empty and extra cells are '
                     'ignored', ragged, file_path, len(names))
    if not sampled:
        columns = parts[0].columns or [[] for _ in names]
        for part in parts[1:]:
            for column, more in zip(columns, part.columns or []):
                column.extend(more)
        return Table(names, columns, sum(part.rows for part in parts), None, ragged)
    return _merge_samples(names, parts, sample_size, seed, ragged)


def _read_rows(reader: Iterable[List[str]], width: int, sample_size: Optional[int], sample_ratio: Optional[float],
               seed: Optional[int]) -> _Part:
    """ reads every row the reader has. Keeps every row, or a sample of the rows with counts of every row """
    part = _Part()
    if sample_size is None and sample_ratio is None:
        columns: List[list] = [[] for _ in range(width)]
        for row in reader:
            if len(row) != width:
                if not row:
                    continue  # a blank line
                part.ragged_rows += 1
                row = row[:width] + [''] * (width - len(row))
            for column, cell in zip(columns, row):
                column.append(parse_cell(cell))
        part.columns = columns
        part.rows = len(columns[0]) if columns else 0
        return part

    rng = random.Random(seed)
    empty = [0] * width  # cells that are missing, for each column
    seen: List[set] = [set() for _ in range(width)]
    capped = [False] * width
    counting = list(range(width))  # the columns whose distinct values are still counted
    sample: List[list] = []
    rows = 0
    missing = MISSING
    for row in reader:
        if len(row) != width:
            if not row:
                continue
            part.ragged_rows += 1
            row = row[:width] + [''] * (width - len(row))
        rows += 1
        if sample_ratio is not None:
            if rng.random() < sample_ratio:
                sample.append(row)
        elif rows <= sample_size:  # type: ignore[operator]
            sample.append(row)
        else:
            slot = rng.randrange(rows)
            if slot < sample_size:  # type: ignore[operator]
                sample[slot] = row
        if not missing.isdisjoint(row):
            for index, cell in enumerate(row):
                if cell in missing:
                    empty[index] += 1
        for index in counting:
            cell = row[index]
            if cell not in missing:
                values = seen[index]
                values.add(cell)
                if len(values) > DISTINCT_CAP:
                    capped[index] = True
                    seen[index] = set()
                    counting = [other for other in counting if other != index]
    counts = [rows - count for count in empty]
    part.rows, part.sample, part.counts, part.seen, part.capped = rows, sample, counts, seen, capped
    return part


def _merge_samples(names: List[str], parts: List[_Part], sample_size: Optional[int], seed: Optional[int],
                   ragged: int) -> Table:
    total = sum(part.rows for part in parts)
    rows: List[list] = []
    if sample_size is None or len(parts) == 1:
        for part in parts:
            rows.extend(part.sample)
    else:
        # each part gives rows in proportion to the number of rows it read
        rng = random.Random(seed)
        for part in parts:
            share = min(len(part.sample), round(sample_size * part.rows / total)) if total else 0
            rows.extend(rng.sample(part.sample, share))
    columns = [[parse_cell(row[index]) for row in rows] for index in range(len(names))]
    counts = []
    for index in range(len(names)):
        capped = any(part.capped[index] for part in parts if part.capped)
        seen: set = set()
        if not capped:
            for part in parts:
                if part.seen:
                    seen |= part.seen[index]
            capped = len(seen) > DISTINCT_CAP
        counts.append(Counts(count=sum(part.counts[index] for part in parts if part.counts),
                             distinct=DISTINCT_CAP if capped else len(seen),
                             distinct_is_minimum=capped))
    return Table(names, columns, total, counts, ragged)


def _read_parts(file_path: str, width: int, sample_size: Optional[int], sample_ratio: Optional[float],
                seed: Optional[int], workers: int) -> Optional[List[_Part]]:
    """ reads the file as byte ranges in separate processes. None if that is not possible for this file """
    try:
        context = multiprocessing.get_context('fork')
    except ValueError:
        _log.warning('This platform can not fork processes, reading %s with one process', file_path)
        return None
    size = os.path.getsize(file_path)
    step = size // workers + 1
    jobs = [(file_path, begin, min(begin + step, size), width, sample_size, sample_ratio,
             None if seed is None else seed + index)
            for index, begin in enumerate(range(0, size, step))]
    if len(jobs) < 2:
        return None
    with ProcessPoolExecutor(len(jobs), mp_context=context) as pool:
        parts = list(pool.map(_read_range, jobs))
    if any(part.ragged_rows for part in parts):
        # a line break inside quotes splits a row in two when the file is cut on line breaks
        _log.warning('%s has rows that do not match the header, reading it again with one process', file_path)
        return None
    return parts


def _read_range(job) -> _Part:
    file_path, begin, end, width, sample_size, sample_ratio, seed = job
    return _read_rows(csv.reader(_lines(file_path, begin, end)), width, sample_size, sample_ratio, seed)


def _lines(file_path: str, begin: int, end: int) -> Iterator[str]:
    """ whole lines after the header that start in [begin, end) """
    with open(file_path, 'rb') as handle:
        handle.readline()
        first = handle.tell()
        if begin <= first:
            handle.seek(first)
        else:
            handle.seek(begin - 1)
            handle.readline()
        while handle.tell() < end:
            line = handle.readline()
            if not line:
                break
            yield line.decode('utf-8')


def load_json_records(file_paths: Sequence[str], skip_invalid: bool = True) -> List[Any]:
    """ records from JSON files. A file is one record, a list of records, or one record on each line """
    combined_records: List[Any] = []

    for file_name in file_paths:
        with open(file_name, 'r', encoding='utf-8') as handle:
            content = handle.read()
        try:
            data = json.loads(content)
        except ValueError as err:
            # may be JSON lines, one record per line
            try:
                data = [json.loads(line) for line in content.splitlines() if line.strip() != '']
            except ValueError:
                if skip_invalid:
                    _log.warning("%s contains invalid JSON: %s.", file_name, err)
                    continue
                raise ValueError(f'{file_name} contains invalid JSON: {err}') from err
        if isinstance(data, (list, dict)) and len(data) == 0:
            _log.warning("%s contains empty data.", file_name)
            continue
        if isinstance(data, list):
            combined_records.extend(data)
        elif isinstance(data, dict):  # Assuming that individual records are dictionaries
            combined_records.append(data)
        else:
            _log.warning("%s contains neither a list nor a dictionary and was skipped.", file_name)
    return combined_records


def sample_records(records: Iterable[dict], sample_size: Optional[int] = None, sample_ratio: Optional[float] = None,
                   seed: Optional[int] = None) -> Tuple[List[dict], Dict[Path, Counts]]:
    """
    A random sample of the records, and the counts of every leaf field from all of the records.

    Returns:
        the sampled records, and the Counts for each path of keys to a leaf
    """
    check_sample_options(sample_size, sample_ratio)
    rng = random.Random(seed)
    sample: List[dict] = []
    seen: Dict[Path, set] = {}
    counts: Dict[Path, Counts] = {}
    total = 0
    for record in records:
        total += 1
        if sample_ratio is not None:
            if rng.random() < sample_ratio:
                sample.append(record)
        elif total <= sample_size:  # type: ignore[operator]
            sample.append(record)
        else:
            slot = rng.randrange(total)
            if slot < sample_size:  # type: ignore[operator]
                sample[slot] = record
        if isinstance(record, dict):
            _count_leaves(record, (), counts, seen)
    for path, values in seen.items():
        counts[path].distinct = DISTINCT_CAP if counts[path].distinct_is_minimum else len(values)
    return sample, counts


def _count_leaves(record: dict, path: Path, counts: Dict[Path, Counts], seen: Dict[Path, set]) -> None:
    for key, value in record.items():
        here = path + (key,)
        if isinstance(value, dict):
            _count_leaves(value, here, counts, seen)
        elif isinstance(value, list) and len(value) > 0 and isinstance(value[0], dict):
            for item in value:
                if isinstance(item, dict):
                    _count_leaves(item, here, counts, seen)
        else:
            stats = counts.get(here)
            if stats is None:
                stats = counts[here] = Counts()
                seen[here] = set()
            if value is None or value != value:
                continue
            stats.count += 1
            if not stats.distinct_is_minimum:
                values = seen[here]
                values.add(repr(value) if isinstance(value, list) else value)
                if len(values) > DISTINCT_CAP:
                    stats.distinct_is_minimum = True
                    seen[here] = set()
