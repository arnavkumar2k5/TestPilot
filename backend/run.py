"""Uvicorn development launcher guaranteeing Windows ProactorEventLoop compatibility."""

from __future__ import annotations

import os

import uvicorn

from app.runtime import configure_windows_event_loop_policy


def main() -> None:
    configure_windows_event_loop_policy()
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8000"))
    reload_enabled = os.getenv("UVICORN_RELOAD", "true").strip().lower() not in {"0", "false", "no"}
    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        reload=reload_enabled,
        loop="app.runtime:create_proactor_event_loop",
    )


if __name__ == "__main__":
    main()
