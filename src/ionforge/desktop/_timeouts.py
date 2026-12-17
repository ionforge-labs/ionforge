"""The default-timeout marker shared by the engine and its resources."""

from __future__ import annotations

from typing import Final


class _Default:
    def __repr__(self) -> str:
        return "DEFAULT"


DEFAULT: Final = _Default()
"""Use the engine's default timeout (``Engine(timeout=...)``)."""

TimeoutArg = float | None | _Default
"""Seconds, ``None`` for no limit, or :data:`DEFAULT`."""
