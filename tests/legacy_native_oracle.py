"""Compatibility entry point for tests.oracles.legacy_native (Python 3.5+)."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from tests.oracles.legacy_native import value, codes, behaviour, comparator, main

if __name__ == "__main__":
    main()
