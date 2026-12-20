"""Typed AI tools. Routes and the template autopilot call tools through `execute`, never the services directly."""

from app.services.tools.core import (  # noqa: F401
    REGISTRY, Actor, ToolResult, ToolSpec, approve, execute, mask_args, record_blocked, reject, register,
)
from app.services.tools import builtin  # noqa: F401  (registers the built-in tools)
