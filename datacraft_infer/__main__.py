"""Main function for cli datacraft inference"""
import argparse
import json
import logging
import os
import sys
from typing import List

from . import engine, read

_log = logging.getLogger(__name__)
_LOG_LEVELS = [
    "critical",
    "fatal",
    "error",
    "warning",
    "warn",
    "info",
    "debug",
    "off",
    "stop",
    "disable"
]


def process_files(filepaths, filetype, args) -> engine.Inference:
    options = dict(limit=args.limit,
                   limit_weighted=args.limit_weighted,
                   duplication_threshold=args.duplication_threshold,
                   sample_size=args.sample_size,
                   sample_ratio=args.sample_ratio,
                   seed=args.seed,
                   workers=args.workers,
                   mask_sensitive=args.mask_sensitive)
    masks = list(args.mask or [])
    if filetype == "json":
        # a single file that was asked for must be valid, invalid files in a directory are skipped
        records = combine_json_records(filepaths, skip_invalid=bool(args.json_dir))
        return engine.infer_examples(records, mask=masks, **options)
    elif filetype == "csv":
        spec: dict = {}
        fields: List[dict] = []
        unused = set(masks)
        for filepath in filepaths:
            # a mask is for the files that have the field, it is an error only if no file has it
            names = set(read.csv_header(filepath))
            result = engine.infer_csv(filepath, mask=[mask for mask in masks if mask in names], **options)
            unused -= names
            duplicates = sorted(key for key in result.spec if key in spec and key != 'refs')
            if duplicates:
                _log.warning('Fields %s are in more than one csv file, using the ones from %s',
                             ', '.join(duplicates), filepath)
                fields = [report for report in fields if report['field'] not in duplicates]
            refs = dict(spec.get('refs', {}), **result.spec.get('refs', {}))
            spec.update(result.spec)
            if refs:
                spec['refs'] = refs
            fields.extend(result.fields)
        if unused:
            raise ValueError('No field found for mask: ' + ', '.join(sorted(unused)))
        return engine.Inference(spec, fields)
    else:
        raise ValueError(f"Unsupported file type: {filetype}")


def wrap_main():
    """wraps main with try except, exits with non zero status on error """
    try:
        main(sys.argv[1:])
    except Exception as exc:
        _log.error(str(exc))
        sys.exit(1)


def main(argv):
    """Runs the tool """
    parser = argparse.ArgumentParser(prog='infer-spec',
                                     description="Infer Data Spec from given CSV or JSON sample data.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--csv', help='Path to CSV file', type=str)
    group.add_argument('--json', help='Path to JSON file', type=str)
    group.add_argument('--csv-dir', type=str,
                       help='Directory path containing CSV files, only .csv files are used. The fields from all of '
                            'the files are combined into a single spec')
    group.add_argument('--json-dir', type=str,
                       help='Directory path containing JSON files, only .json and .jsonl files are used')
    group.add_argument('--csv-select', help='Path to CSV file, infers a csv-select spec from file', type=str)
    parser.add_argument('--output', help='Output file to write results', type=str)
    parser.add_argument('--limit', dest='limit', type=int, default=0,
                        help='Max size of lists or weighted values to populate when unable to infer a more specific '
                             'type from data')
    parser.add_argument('--limit-weighted', dest='limit_weighted', action='store_true',
                        help='If weighted values are to be created, take top limit weights')
    parser.add_argument("-dt", "--duplication-threshold", dest='duplication_threshold',
                        type=valid_range,
                        default=0.2,
                        help="Duplication ratio above which the lists of values are considered significantly "
                             "duplicated. Value should be between 0 and 1 (inclusive). Measures the ratio of unique "
                             "items to total items")
    parser.add_argument('-l', '--log-level', dest='log_level', default="info", choices=_LOG_LEVELS,
                        help='Logging level verbosity, default is info')
    sampling = parser.add_mutually_exclusive_group()
    sampling.add_argument('--sample-size', dest='sample_size', type=positive_int,
                          help='Decide the types from a random sample of this many rows or records. Default is to '
                               'use every one')
    sampling.add_argument('--sample-ratio', dest='sample_ratio', type=valid_ratio,
                          help='Decide the types from a random sample with this share of the rows or records, '
                               'above 0 and at most 1')
    parser.add_argument('--seed', type=int, help='Seed for the random sample, the same seed gives the same sample')
    parser.add_argument('--workers', type=positive_int, default=1,
                        help='Number of processes to split the work on a CSV file between, default is 1')
    parser.add_argument('--mask', action='append', metavar='FIELD',
                        help='Do not copy the values of this field into the spec, generate values of the same '
                             'shape. A name, or a path such as customer.email. Can be repeated')
    parser.add_argument('--mask-sensitive', dest='mask_sensitive', action='store_true',
                        help='Mask every field that has a sensitivity hint. A field with no hint is not known '
                             'to be safe')
    parser.add_argument('--report', action='store_true',
                        help='Print to stderr the type, the counts and the sensitivity hint of each field, and if '
                             'its values were copied into the spec')
    args = parser.parse_args(argv)

    files_to_process = []
    filetype = None

    _configure_logging(args.log_level)
    if args.csv_select:
        write_results(args, generate_csv_select(args))
        return
    elif args.csv:
        _log.info("Processing %s...", args.csv)
        files_to_process.append(args.csv)
        filetype = 'csv'
    elif args.json:
        _log.info("Processing %s...", args.json)
        files_to_process.append(args.json)
        filetype = 'json'
    elif args.csv_dir:
        _log.info("Processing CSVs from %s...", args.csv_dir)
        files_to_process = _files_with_extension(args.csv_dir, ('.csv',))
        filetype = 'csv'
    elif args.json_dir:
        _log.info("Processing JSONs from %s...", args.json_dir)
        files_to_process = _files_with_extension(args.json_dir, ('.json', '.jsonl'))
        filetype = 'json'

    result = process_files(files_to_process, filetype, args)
    write_results(args, result.spec)
    if args.report:
        print(format_report(result.fields), file=sys.stderr)


def format_report(fields: List[dict]) -> str:
    """ the report for each field as a table of text. It has names and counts, and no value """
    rows = [('field', 'type', 'count', 'distinct', 'sensitive', 'values')]
    for report in fields:
        hint = report.get('sensitive')
        distinct = str(report['distinct'])
        if report.get('distinct_is_minimum'):
            distinct = f'more than {distinct}'
        rows.append((report['field'], report['type'], str(report['count']), distinct,
                     f"{hint['kind']} (by {hint['evidence']})" if hint else '-',
                     'masked' if report['masked'] else 'copied' if report['values_copied'] else 'not copied'))
    widths = [max(len(row[index]) for row in rows) for index in range(len(rows[0]))]
    return '\n'.join('  '.join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip() for row in rows)


def _files_with_extension(directory, extensions):
    """ sorted paths of the files in the directory with one of the extensions """
    return [os.path.join(directory, filename) for filename in sorted(os.listdir(directory))
            if filename.lower().endswith(extensions)]


def generate_csv_select(args):
    return engine.infer_csv_select(args.csv_select)


def write_results(args, results):
    if args.output:
        with open(args.output, 'w') as outfile:
            json.dump(results, outfile, indent=4)
    else:
        print(json.dumps(results, indent=4))


def valid_range(arg):
    try:
        value = float(arg)
    except ValueError:
        raise argparse.ArgumentTypeError(f"Invalid float value: {arg}")
    if 0 <= value <= 1:
        return value
    else:
        raise argparse.ArgumentTypeError(f"Value {arg} is out of range [0, 1]")


def valid_ratio(arg):
    value = valid_range(arg)
    if value == 0:
        raise argparse.ArgumentTypeError("Value must be above 0")
    return value


def positive_int(arg):
    try:
        value = int(arg)
    except ValueError:
        raise argparse.ArgumentTypeError(f"Invalid whole number: {arg}")
    if value < 1:
        raise argparse.ArgumentTypeError(f"Value {arg} must be 1 or more")
    return value


def _configure_logging(loglevel):
    if str(loglevel).lower() in ['off', 'stop', 'disable']:
        logging.disable(logging.CRITICAL)
    else:
        numeric_level = getattr(logging, loglevel.upper(), None)
        if not isinstance(numeric_level, int):
            raise ValueError(f'Invalid log level: {loglevel}')
        logging.basicConfig(
            format='%(levelname)s [%(asctime)s] %(message)s',
            level=numeric_level,
            datefmt='%d-%b-%Y %I:%M:%S %p'
        )


def combine_json_records(file_paths, skip_invalid=True):
    return read.load_json_records(file_paths, skip_invalid)


if __name__ == "__main__":
    wrap_main()
