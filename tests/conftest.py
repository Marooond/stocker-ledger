"""One maths thread per process, so test groups can run side by side."""
import os

os.environ["STOCKER_CLAUDE"] = "off"  # no test may use a real Claude Code; those about Claude name their own stand-in

for name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS"):
    os.environ.setdefault(name, "1")
