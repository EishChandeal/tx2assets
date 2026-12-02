"""Thin CLI entrypoint wrapper for tx2assets."""

import sys

from tx2assets.cli import main

if __name__ == "__main__":
    sys.exit(main())
