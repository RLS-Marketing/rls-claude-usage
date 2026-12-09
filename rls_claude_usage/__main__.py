"""Entry point for `python -m rls_claude_usage` and for running this file by path (the SessionEnd hook does)."""
import os
import sys

if not __package__:
    # Run by file path, e.g. from a clone that was never pip-installed: make the package importable.
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rls_claude_usage.cli import main  # noqa: E402

if __name__ == '__main__':
    sys.exit(main())
