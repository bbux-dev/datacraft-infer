"""Time and peak memory of inference on a csv file. Each measurement runs in its own process.

    python bench/timing.py FILE.csv [--workers N] [--sample-size N] [--legacy]     one measurement, prints JSON
    python bench/timing.py FILE.csv --all [--runs 3]                                every mode, prints a table

The output has field names, type labels and counts. It has no value from the file.
"""
import argparse
import json
import os
import resource
import subprocess
import sys
import time


def one(args) -> dict:
    begin = time.perf_counter()
    if args.legacy:
        os.environ['DATACRAFT_LEGACY_INFER'] = '1'  # the code of datacraft 0.14, kept in 0.15
        import datacraft.infer
        import logging
        logging.disable(logging.CRITICAL)
        spec = datacraft.infer.csv_to_spec(args.file)
        types = {name: field.get('type') for name, field in spec.items()}
    else:
        import datacraft_infer
        inference = datacraft_infer.infer_csv(args.file, workers=args.workers, sample_size=args.sample_size, seed=5)
        spec = inference.spec
        types = {report['field']: report['type'] for report in inference.fields}
    seconds = time.perf_counter() - begin
    return {'seconds': round(seconds, 2),
            'peak_mib': round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024),
            'peak_mib_largest_worker': round(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024),
            'spec_mb': round(len(json.dumps(spec)) / 1e6, 1),
            'types': types}


def every(args) -> None:
    cores = os.cpu_count() or 1
    modes = [('datacraft 0.14 code', ['--legacy']),
             ('every value, 1 process', []),
             (f'every value, {cores} processes', ['--workers', str(cores)]),
             ('sample of 1000, 1 process', ['--sample-size', '1000']),
             (f'sample of 1000, {cores} processes', ['--sample-size', '1000', '--workers', str(cores)])]
    reference = None
    print(f'{"mode":34} {"seconds":>8} {"peak MiB":>9} {"worker MiB":>11} {"spec MB":>8}  types differ from every value')
    for name, flags in modes:
        runs = []
        for _ in range(args.runs):
            done = subprocess.run([sys.executable, __file__, args.file] + flags, capture_output=True, text=True)
            if done.returncode != 0:
                print(f'{name:34} failed: {done.stderr.strip().splitlines()[-1] if done.stderr.strip() else "?"}')
                break
            runs.append(json.loads(done.stdout))
        else:
            runs.sort(key=lambda run: run['seconds'])
            median = runs[len(runs) // 2]
            differ = '-'
            if '--legacy' not in flags:
                reference = reference or median['types']
                differ = ', '.join(sorted(n for n in reference if reference[n] != median['types'].get(n))) or 'none'
            print(f'{name:34} {median["seconds"]:8.2f} {median["peak_mib"]:9d} {median["peak_mib_largest_worker"]:11d} '
                  f'{median["spec_mb"]:8.1f}  {differ}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('file')
    parser.add_argument('--workers', type=int, default=1)
    parser.add_argument('--sample-size', type=int)
    parser.add_argument('--legacy', action='store_true')
    parser.add_argument('--all', action='store_true')
    parser.add_argument('--runs', type=int, default=3)
    parsed = parser.parse_args()
    if parsed.all:
        every(parsed)
    else:
        print(json.dumps(one(parsed)))
