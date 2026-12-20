# datacraft-infer

Infers a [datacraft](https://github.com/bbux-dev/datacraft) Data Spec from example data: a csv file, JSON records,
or a directory of either.

This is the inference code that was part of `datacraft` up to 0.14. The functions, the command and the options are
the same. The way the type of a field is decided is new, and so are the options to sample, to use more than one
process, and to keep values out of the spec.

## Install

```shell
pip install datacraft-infer
```

This installs `datacraft` as well.

## Use

```shell
infer-spec --csv orders.csv --output spec.json
datacraft -s spec.json -i 100
```

```python
import datacraft_infer

spec = datacraft_infer.csv_to_spec("orders.csv")
spec = datacraft_infer.from_examples([{"id": 1, "status": "open"}, {"id": 2, "status": "closed"}])
```

`datacraft.infer.from_examples`, `datacraft.infer.csv_to_spec` and `datacraft.infer.infer_csv_select` of
`datacraft` 0.15 call the functions of the same name here. The `infer-spec` command is installed by `datacraft`, and
`python -m datacraft_infer` is the same command.

## Options

Every option of `infer-spec` in `datacraft` 0.14 is here with the same meaning. These are new, and each one is off
unless you ask for it.

| Option | Keyword argument | Effect |
|---|---|---|
| `--sample-size N` | `sample_size` | Decide the types from a random sample of N rows or records. |
| `--sample-ratio R` | `sample_ratio` | Decide from a random sample with the share R of the rows or records. |
| `--seed S` | `seed` | The same seed gives the same sample. |
| `--workers N` | `workers` | Split the work on a csv file between N processes. The spec is the same as with one. |
| `--mask FIELD` | `mask` | Do not copy the values of this field into the spec. Can be repeated. |
| `--mask-sensitive` | `mask_sensitive` | Mask every field that has a sensitivity hint. |
| `--report` | see below | Print a line for each field to stderr. |

With a sample option the file is still read to the end. The number of values and of distinct values of each field
come from every row, and distinct values are counted up to 10,000. The lists, the weights and the ranges in the
spec come from the sampled rows only.

`--workers` needs a platform that can fork processes, so it has no effect on Windows. A csv file with a line break
inside a quoted cell is read with one process.

## Values in the spec, and how to keep them out

By default the spec has values from your data in it, as it did in `datacraft` 0.14: the list of values of a text
field, the weights of repeated values, the smallest and largest number of a range. If the data has names, email
addresses or account numbers, so does the spec.

`--report` shows what was decided for each field and whether its values were copied:

```shell
$ infer-spec --csv orders.csv --mask-sensitive --report --output spec.json
field     type         count  distinct  sensitive        values
order_id  int_range    3      3         -                copied
customer  list         3      3         name (by name)   masked
email     list         3      3         email (by both)  masked
status    weighted     3      2         -                copied
lat       geo.lat      3      3         -                not copied
amount    float_range  3      3         -                copied
```

The report has field names, type labels and counts. It has no value from the data.

A masked field gets a spec that generates values of the same type and shape, and none of the values. A masked text
field is a `char_class` with the lengths that were seen. A masked number is a range with the same number of digits.

```json
"email": {"type": "char_class", "data": "word", "config": {"count": 24}}
```

The sensitivity hint has a kind and its evidence.

| Evidence | Meaning |
|---|---|
| `values` | At least half of the values match the pattern of an email address, a phone number, a US social security number, a credit card number, an IBAN or an ip address. Card numbers and IBANs must pass their checksum. |
| `name` | A word in the field name suggests a kind, such as `email`, `phone`, `name` or `address`. |
| `both` | The values match, and a word in the name suggests the same kind. |

**A field with no hint is not known to be safe.** The hint was run on two public datasets in which other people
labelled the sensitive fields. It found 162 of 233 sensitive fields in one and 1,480 of 4,938 in the other. It can
not find an account number of your own format, a name in a field called `segment`, or a field called `firstname`.
Use `--mask` for the fields that you know are sensitive. A `--mask` that matches no field is an error, so a
spelling mistake does not copy the values.

Two more limits:

* A field name is never masked. If a key of a JSON object is itself a value, such as `{"Zyx Quorble": 51}`, it is in
  the spec as a field name.
* The ends of a range are values from the data. A range of identifiers can show two of them.

In Python, `infer_examples` and `infer_csv` return the spec and the report together.

```python
result = datacraft_infer.infer_csv("orders.csv", mask=["customer"], mask_sensitive=True)
result.spec    # the Data Spec
result.fields  # one dict for each field: field, type, count, distinct, sensitive, masked, values_copied
```

## How the type is decided

Each candidate type is a way to write the values of the field down. The type that needs the fewest bits wins. A
narrow type that fits is cheap, a wide type is expensive, and a narrow type that does not really fit pays for every
exception. A field name that suggests a type takes ten bits off that type.

The spec is then built from the values that fit the type. A field of whole numbers with three text values in it is
a `rand_int_range`.

An analyzer that you registered with `@datacraft.registry.analyzers` is asked first. If one returns a score above
0, the one with the highest score builds the spec, as in `datacraft` 0.14. The scores of the analyzers that are
built in to `datacraft` 0.14 and 0.15 are not used.

`CHANGES.md` lists the inferences that differ from `datacraft` 0.14.

## Time and memory

Measured on an invented csv file of a million rows and 14 fields (183 MB), on a machine with 12 logical cores
and Python 3.12. Each number is the median of three runs. `bench/make_csv.py` writes the file and
`bench/timing.py` measures it.

| Mode | Seconds | Peak memory | Spec |
|---|---:|---:|---:|
| `datacraft` 0.14 | 19.0 | 1,520 MiB | 44.2 MB |
| Every value, 1 process | 30.9 | 1,027 MiB | 35.2 MB |
| Every value, `--workers 12` | 10.2 | 1,058 MiB, and up to 1,143 MiB in a worker | 35.2 MB |
| `--sample-size 1000` | 2.8 | 53 MiB | 0.1 MB |
| `--sample-size 1000 --workers 12` | 0.8 | 55 MiB | 0.1 MB |

With no option, a large file takes about 60% longer than with `datacraft` 0.14 and uses a third less memory. The
decision costs more for each value. `--workers` or a sample option removes the difference.

The sample of 1,000 rows gave the same type label as every value for 12 of the 14 fields. For the other two the
label was `list` from one and `weighted` from the other, and both of those labels build a `values` spec. A sample
can miss a rare value: the chance that 1,000 rows have one of a kind of value that is 1 in 2,000 is 39%.

## Development

```shell
pip install -e ".[test]"
pytest
mypy --show-error-codes datacraft_infer/
```

The code has three layers, and each has its own tests.

| Layer | Module | What it does |
|---|---|---|
| Read | `read.py`, `tree.py` | One pass over the input. Samples, counts, and splits a csv file between processes. |
| Decide | `decide.py`, `sensitive.py` | The type label, the two counts and the sensitivity hint. Returns no value from the input. |
| Build | `build.py` | The Field Spec from the label and the values. The only layer that copies a value. |

`tests/checker.py` looks for planted values in an output, and `tests/fixtures.py` has invented records with
planted values. The tests use them to check that the Decide layer, the report and a masked spec have no value from
the input.

`bench/` is not part of the package.

* `bench/make_csv.py OUT.csv [ROWS]` writes an invented csv file, a million rows by default.
* `bench/timing.py FILE.csv --all` measures the time and peak memory of each mode.
* `bench/detector_benchmark.py TRL_FOLDER DESSI_FOLDER` runs the sensitivity hint on two public labelled datasets
  and prints counts. The datasets are not in this repository. One is licensed CC BY-NC 4.0 and the licence of the
  other was not checked, so keep them outside of it and publish counts only.
