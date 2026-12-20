"""Infers a datacraft Data Spec from example data.

The functions that were in datacraft.infer are here under the same names: from_examples, csv_to_spec and
infer_csv_select. infer_examples and infer_csv return the spec together with a report for each field.
"""
from .decide import Decision
from .engine import (Inference, csv_to_spec, describe, from_examples, infer_csv, infer_csv_select,
                     infer_examples)

__version__ = '0.1.0'

__all__ = ['Decision', 'Inference', 'csv_to_spec', 'describe', 'from_examples', 'infer_csv',
           'infer_csv_select', 'infer_examples']
