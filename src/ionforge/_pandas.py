"""Lazy import of the optional pandas dependency."""

from __future__ import annotations

from types import ModuleType


def require_pandas() -> ModuleType:
    """Import pandas or raise a helpful error naming the extra."""
    try:
        import pandas
    except ImportError as exc:  # pragma: no cover - exercised via monkeypatch
        raise ImportError(
            "DataFrame accessors require pandas. "
            "Install it with: pip install ionforge[pandas]"
        ) from exc
    return pandas
