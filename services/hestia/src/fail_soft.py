"""Shared fail-soft helpers for graceful, diagnosable degradation.

Public helpers:
* :func:`fail_soft` decorates sync or async functions.
* :func:`fail_soft_call` safely invokes a sync or async callable.
* :func:`fail_soft_ctx` provides a fail-soft async context manager.
"""

from __future__ import annotations

import functools
import inspect
import logging
from contextlib import asynccontextmanager
from typing import Any, Awaitable, Callable, TypeVar

from shared.correlation import get_correlation_id

T = TypeVar("T")


def _resolve_default(default: T | Callable[[], T]) -> T:
    return default() if callable(default) else default


def _log(logger: logging.Logger, message: str, exc: Exception, level: int) -> None:
    correlation_id = get_correlation_id()
    prefix = (
        f"{message} [correlation_id={correlation_id}]" if correlation_id else message
    )
    logger.log(level, "%s: %s", prefix, exc, exc_info=True)


def fail_soft(
    default: Any = None,
    *,
    logger: logging.Logger | None = None,
    message: str = "",
    level: int = logging.ERROR,
) -> Callable[[Callable[..., T]], Callable[..., T]]:
    """Return a decorator that logs exceptions and returns a fallback value."""

    def decorator(fn: Callable[..., T]) -> Callable[..., T]:
        target_logger = logger or logging.getLogger(fn.__module__)
        target_message = message or f"{fn.__qualname__} failed"

        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def async_wrapper(*args: Any, **kwargs: Any) -> T:
                try:
                    return await fn(*args, **kwargs)
                except Exception as exc:
                    _log(target_logger, target_message, exc, level)
                    return _resolve_default(default)

            return async_wrapper

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> T:
            try:
                return fn(*args, **kwargs)
            except Exception as exc:
                _log(target_logger, target_message, exc, level)
                return _resolve_default(default)

        return wrapper

    return decorator


async def fail_soft_call(
    fn: Callable[..., T | Awaitable[T]],
    *args: Any,
    default: Any = None,
    logger: logging.Logger | None = None,
    message: str = "",
    level: int = logging.ERROR,
    **kwargs: Any,
) -> T | Any:
    """Safely call a sync or async callable and return its fallback on failure."""
    target_logger = logger or logging.getLogger(fn.__module__)
    target_message = (
        message
        or f"{getattr(fn, '__qualname__', None) or getattr(fn, '__name__', 'callable')} failed"
    )
    try:
        result = fn(*args, **kwargs)
        if inspect.isawaitable(result):
            return await result
        return result
    except Exception as exc:
        _log(target_logger, target_message, exc, level)
        return _resolve_default(default)


class _FailSoftHolder:
    def __init__(self, default: Any) -> None:
        self.value: Any = None
        self.default = default


@asynccontextmanager
async def fail_soft_ctx(
    default: Any = None,
    *,
    logger: logging.Logger | None = None,
    message: str = "",
    level: int = logging.ERROR,
) -> Any:
    """Yield a holder whose value becomes the fallback if the body fails."""
    target_logger = logger or logging.getLogger(__name__)
    target_message = message or "operation failed"
    holder = _FailSoftHolder(default)
    try:
        yield holder
    except Exception as exc:
        _log(target_logger, target_message, exc, level)
        holder.value = _resolve_default(default)
