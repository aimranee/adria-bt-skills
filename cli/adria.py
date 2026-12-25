"""Entry point: python cli/adria.py <command>. Standard library only."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from adria_bt.commands import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
