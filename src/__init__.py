"""Smart Bus Optimization package.

Importing anything from ``src`` puts the repository root on ``sys.path`` so the
modules work no matter how they are launched:

    python src/model.py
    uvicorn src.api:app

which is what all the ``../data/...`` relative paths in the original scripts
could not do.
"""

import sys
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

__all__ = [
    "config",
    "store",
    "data_access",
    "generate_data",
    "clean_data",
    "model",
    "scheduler",
    "simulator",
    "admin",
    "security",
]
