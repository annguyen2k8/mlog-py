"""mlog.beta: Compatibility alias for stabilized top-level hybrid array APIs (ADR-007).

``Array``, ``LocalArray``, and ``BlockArray`` have been promoted directly to the
top-level ``mlog`` namespace. This module preserves 100% backward compatibility
for code importing from ``mlog.beta``.
"""

from ..arrays import Array, BlockArray, LocalArray

__all__ = ["Array", "BlockArray", "LocalArray"]
