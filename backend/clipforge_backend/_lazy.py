"""Lazy proxies for optional runtime dependencies.

The production bundle intentionally does not ship speech or vision engines.
Importing QuickCuts modules must still succeed without them; the proxy only
imports the real module when an attribute is accessed or the callable is used.
"""

from __future__ import annotations

import importlib
from typing import Any


class LazyModule:
    """Module-like proxy that imports ``module_name`` on first attribute use."""

    def __init__(self, module_name: str, hint: str = "") -> None:
        object.__setattr__(self, "_module_name", module_name)
        object.__setattr__(self, "_hint", hint)
        object.__setattr__(self, "_module", None)

    def _load(self) -> Any:
        module = object.__getattribute__(self, "_module")
        if module is not None:
            return module
        name = object.__getattribute__(self, "_module_name")
        try:
            module = importlib.import_module(name)
        except ImportError as exc:
            hint = object.__getattribute__(self, "_hint")
            message = hint or f"Optional dependency {name!r} is not installed."
            raise ImportError(message) from exc
        object.__setattr__(self, "_module", module)
        return module

    def __getattr__(self, name: str) -> Any:
        return getattr(self._load(), name)

    def __setattr__(self, name: str, value: Any) -> None:
        # Allow tests and callers to monkeypatch attributes on the proxy.
        object.__setattr__(self, name, value)

    def __repr__(self) -> str:
        name = object.__getattribute__(self, "_module_name")
        return f"<LazyModule {name!r}>"

    def __dir__(self) -> list[str]:
        try:
            return dir(self._load())
        except ImportError:
            return []


class LazyCallable:
    """Callable proxy for a single attribute of an optional module."""

    def __init__(self, module_name: str, attr_name: str, hint: str = "") -> None:
        object.__setattr__(self, "_module_name", module_name)
        object.__setattr__(self, "_attr_name", attr_name)
        object.__setattr__(self, "_hint", hint)

    def _resolve(self) -> Any:
        name = object.__getattribute__(self, "_module_name")
        try:
            module = importlib.import_module(name)
        except ImportError as exc:
            hint = object.__getattribute__(self, "_hint")
            message = hint or f"Optional dependency {name!r} is not installed."
            raise ImportError(message) from exc
        return getattr(module, object.__getattribute__(self, "_attr_name"))

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self._resolve()(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._resolve(), name)

    def __repr__(self) -> str:
        module = object.__getattribute__(self, "_module_name")
        attr = object.__getattribute__(self, "_attr_name")
        return f"<LazyCallable {module}.{attr}>"
