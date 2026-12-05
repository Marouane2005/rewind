"""REWIND phase 1 foundation.

This package is a correctness foundation for a future recovery proxy.
It does not perform recovery, retry, or reconciliation.
"""

from rewind.constants import MCP_PROTOCOL_VERSION

__version__ = "0.2.0"

__all__ = ["MCP_PROTOCOL_VERSION", "__version__"]
