"""Entry point for `python -m scitex_hpc`."""

import sys

from scitex_hpc._cli import main

if __name__ == "__main__":
    # Propagate the exit code (main() returns it; standalone_mode=False).
    sys.exit(main())
