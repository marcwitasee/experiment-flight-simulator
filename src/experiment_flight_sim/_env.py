"""Environment knobs applied before NumPy loads.

One BLAS thread per process: the simulation pool runs one cell per process,
and nested BLAS threads only contend. Set as defaults (respect any explicit
setting) and must run before NumPy is imported, hence a dedicated module
imported first.
"""

from __future__ import annotations

import os

for _var in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",  # macOS Accelerate
):
    os.environ.setdefault(_var, "1")
