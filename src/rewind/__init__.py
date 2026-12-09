"""REWIND: an MCP stdio proxy with a durable journal and operator-recorded reconciliation.

It never retries or re-sends a call, makes no exactly-once claim, and does not decide what happened to an
uncertain call: an operator records evidence, and an unresolved outcome stays ``IN_DOUBT``.
"""

from rewind.constants import MCP_PROTOCOL_VERSION

__version__ = "0.4.0"

__all__ = ["MCP_PROTOCOL_VERSION", "__version__"]
