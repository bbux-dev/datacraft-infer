v0.1.0
------
First release. The inference code of `datacraft` 0.14 moved here, and the way the type of a field is decided is new.

Same as `datacraft` 0.14:
* `from_examples`, `csv_to_spec` and `infer_csv_select`, with the keyword arguments `limit`, `limit_weighted` and
`duplication_threshold`
* The `infer-spec` command and every one of its options. `datacraft` 0.15 has the command and forwards it here
* The layout of the specs: `values`, weighted `values`, `rand_range`, `rand_int_range`, `geo.lat`, `geo.long`, `date`,
`date.iso`, `date.iso.ms`, `date.iso.us`, `uuid`, `ip`, `net.mac`, `nested`, `weighted_ref` and `refs`
* An analyzer registered with `@datacraft.registry.analyzers` is asked first. If one returns a score above 0, the one
with the highest score builds the spec
* The values of every field are copied into the spec unless you ask for a mask

Changed inferences. The type is now the candidate that describes the values in the fewest bits, with ten bits off
for a field name that suggests the type. The counts are for the 300 labelled fields of the independent corpus of the
scoring spike, where the spec type changed for 85:
* A field of floats is `geo.lat` or `geo.long` only when the name or the spread of the values suggests it. All
floats between -90 and 90 are no longer a latitude: 33 fields changed from `geo.lat` to `rand_range`, 3 from
`geo.long` to `rand_range`, 3 from `geo.lat` to `geo.long`, and 3 from `rand_range` to a geo type
* Whole numbers that are a few repeated codes, such as 200, 404 and 500, are weighted `values` with a cast to `int`,
not a `rand_int_range` between the smallest and the largest: 18 fields
* A few values of another type no longer change the type of the field. A field of dates, uuids, ip or mac addresses
with a few empty strings or bad values keeps its type, and the spec is built from the values that fit: 11 fields
changed from `values` to `ip`, `date`, `date.iso`, `date.iso.ms`, `uuid`, `net.mac` or a geo type
* Digit strings that are a few repeated codes are weighted `values`, not a range with a cast to `str`: 4 fields
* Values that are missing (`None` or NaN) are ignored when the type is decided. A field of whole numbers with missing
values is a `rand_int_range`, and it was a list of `values` with `_NONE_` in it. 6 fields changed from weighted
`values` to a range
* The other 4 fields: one `geo.lat` to weighted `values`, one weighted `values` to a list, and one `ip` and one
`net.mac` to weighted `values`
* In a field with floats where most of the values are numbers, whole numbers are read as floats. JSON and csv
write 5.0 as 5
* On the corpus the new decision is right for 232 fields, and the decision of 0.14 for 153

Changed reading of csv files:
* `pandas` is not used and not needed. The file is read with the `csv` module of the standard library
* The type of a cell is decided for the cell. A column of whole numbers with one text value has whole numbers and one
string, and with `pandas` every value of that column was a string. A column of whole numbers with empty cells has
whole numbers, and with `pandas` they were floats
* The cells that `pandas` reads as missing by default (`NA`, `null`, `NaN` and so on) are read as missing
* A row with too many cells is read without the extra cells and logs a warning. With `pandas` it was an error

New:
* `sample_size`, `sample_ratio` and `seed` (`--sample-size`, `--sample-ratio`, `--seed`): decide from a random sample
of the rows or records. The count of values and of distinct values of each field still come from every row. Off by
default
* `workers` (`--workers`): split the work on a csv file between processes. The result is the same as with one
* `mask` (`--mask FIELD`, repeatable): do not copy the values of the field into the spec. The spec generates values
of the same type, length and number of digits. A mask that matches no field is an error
* `mask_sensitive` (`--mask-sensitive`): mask every field that has a sensitivity hint
* `--report`: prints to stderr the type, the counts and the sensitivity hint of each field, and if its values were
copied
* `infer_examples` and `infer_csv` return the spec with the report for each field. `describe` returns the type, the
counts and the hint of one field, and no value
* Sensitivity hint for each field, from the values (email, phone, US social security number, credit card number, IBAN,
ip address) or from a word in the field name. A field with no hint is not known to be safe

Known gaps:
* 68 of the 300 corpus fields are still wrong
* Coordinates written as degrees, minutes and seconds are read as text
* Plain floats in a field named `long` are called a longitude because of the name
* `ip` and `net.mac` values mixed in one field are no longer a `weighted_ref`. Mixed date formats still are
* With no sample option a large csv file takes longer than with `datacraft` 0.14 on one process. See the timings in
the README
