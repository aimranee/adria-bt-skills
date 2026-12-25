"""Entry point: python cli/adria.py <command>. Standard library only."""
import os
import sys

if sys.version_info < (3, 9):
    print(f"adria: Python 3.9 or later is required, this is Python {sys.version_info[0]}.{sys.version_info[1]}")
    sys.exit(3)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from adria_bt.commands import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
