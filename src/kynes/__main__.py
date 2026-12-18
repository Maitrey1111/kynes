"""Module entrypoint for `python -m kynes`."""

from __future__ import annotations

import sys

from kynes.cli.main import main

if __name__ == "__main__":
    sys.exit(main())
