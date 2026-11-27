"""Compatibility CLI/imports for tests.oracles.verify_legacy."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tests.oracles.verify_legacy import (
    value, portable_codes, invoke, requests, check, archive_fixtures, main)

if __name__ == "__main__":
    sys.exit(main())
