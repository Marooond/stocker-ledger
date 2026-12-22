"""One maths thread. With more, training the price-range model fights the local AI for the processor: 5 seconds becomes minutes."""
import os

for _name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_name, "1")
