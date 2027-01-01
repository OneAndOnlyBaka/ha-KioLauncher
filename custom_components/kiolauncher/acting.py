# SPDX-License-Identifier: GPL-3.0-or-later
"""On whose behalf something is done.

Home Assistant may keep a user from some players. What one of our actions asks of other integrations therefore carries
the user who asked, as a script does.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from homeassistant.core import Context

_CONTEXT: ContextVar[Context | None] = ContextVar("kiolauncher_context", default=None)


@contextmanager
def acting_for(context: Context | None) -> Iterator[None]:
    """Do everything within for whoever this belongs to; tasks begun within go on for them."""
    token = _CONTEXT.set(context)
    try:
        yield
    finally:
        _CONTEXT.reset(token)


def context() -> Context | None:
    """Return the one to hand on."""
    return _CONTEXT.get()
