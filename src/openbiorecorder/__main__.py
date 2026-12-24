"""``python -m openbiorecorder`` does the same as ``openbiorecorder``."""
from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
