"""Windows asyncio event-loop compatibility helpers for Playwright subprocess execution."""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Callable

logger = logging.getLogger(__name__)


def configure_windows_event_loop_policy() -> None:
    """Ensure Windows uses WindowsProactorEventLoopPolicy before any event loop is created."""
    if sys.platform != "win32":
        return
    proactor_policy = getattr(asyncio, "WindowsProactorEventLoopPolicy", None)
    if proactor_policy is None:
        return
    current_policy = asyncio.get_event_loop_policy()
    if not isinstance(current_policy, proactor_policy):
        asyncio.set_event_loop_policy(proactor_policy())


def create_proactor_event_loop() -> asyncio.AbstractEventLoop:
    """Instantiate an event loop supporting subprocesses on Windows."""
    if sys.platform == "win32":
        return asyncio.ProactorEventLoop()
    return asyncio.SelectorEventLoop()


def proactor_loop_factory(use_subprocess: bool = False) -> Callable[[], asyncio.AbstractEventLoop]:
    """Return a loop constructor yielding ProactorEventLoop on Windows even with --reload."""
    del use_subprocess
    return create_proactor_event_loop


def event_loop_supports_subprocesses(loop: asyncio.AbstractEventLoop | None = None) -> bool:
    """Return True if the given (or running) event loop supports asyncio subprocess creation."""
    target = loop or asyncio.get_running_loop()
    if sys.platform == "win32":
        selector_cls = getattr(asyncio, "SelectorEventLoop", None)
        if selector_cls is not None and isinstance(target, selector_cls):
            return False
        proactor_cls = getattr(asyncio, "ProactorEventLoop", None)
        if proactor_cls is not None:
            return isinstance(target, proactor_cls)
    return True


def get_event_loop_diagnostics(loop: asyncio.AbstractEventLoop | None = None) -> dict[str, object]:
    """Return non-sensitive platform and asyncio event loop diagnostics."""
    target = loop or asyncio.get_running_loop()
    return {
        "platform": sys.platform,
        "loop_class": type(target).__name__,
        "loop_module": type(target).__module__,
        "subprocess_supported": event_loop_supports_subprocesses(target),
        "policy_class": type(asyncio.get_event_loop_policy()).__name__,
    }
