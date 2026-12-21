"""Shared validator exceptions.

The CLI loads validate_docs.py as __main__. A second import of that module
would create a different SetupError class, so infrastructure failures must
use this shared identity.
"""


class SetupError(Exception):
    """Raised when the validator cannot run (not a findings problem)."""
