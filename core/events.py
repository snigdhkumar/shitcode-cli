"""Async UI Event Bus bridging ShitCode tunnel/tool execution and the Textual TUI."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Callable, Dict, List, Optional


class UIEventBus:
    """Thread/task-safe lightweight pub-sub + async request bridge for the TUI."""

    def __init__(self) -> None:
        self._listeners: List[Callable[[Dict[str, Any]], None]] = []
        self._pending_perms: Dict[str, asyncio.Future[str]] = {}
        self._pending_token_future: Optional[asyncio.Future[Optional[str]]] = None

    def subscribe(self, handler: Callable[[Dict[str, Any]], None]) -> Callable[[], None]:
        if handler not in self._listeners:
            self._listeners.append(handler)

        def _unsub() -> None:
            try:
                self._listeners.remove(handler)
            except ValueError:
                pass

        return _unsub

    def emit(self, event_type: str, **payload: Any) -> None:
        event = {"type": event_type, "ts": round(time.time(), 3), **payload}
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception:
                pass

    async def request_permission(
        self,
        call_id: str,
        tool_name: str,
        arguments: Dict[str, Any],
    ) -> str:
        """Emit a permission_request event and await the TUI modal's decision."""
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[str] = loop.create_future()
        self._pending_perms[call_id] = fut
        self.emit(
            "permission_request",
            call_id=call_id,
            tool=tool_name,
            arguments=arguments,
        )
        try:
            decision = await fut
            return str(decision or "deny")
        finally:
            self._pending_perms.pop(call_id, None)

    def resolve_permission(self, call_id: str, decision: str) -> None:
        fut = self._pending_perms.get(call_id)
        if fut and not fut.done():
            fut.set_result(decision)

    async def request_token(self, reason: str = "") -> Optional[str]:
        """Request a new Client Token from the TUI (e.g. after 4003/4008 auth error)."""
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Optional[str]] = loop.create_future()
        self._pending_token_future = fut
        self.emit("token_required", reason=reason)
        try:
            return await fut
        finally:
            self._pending_token_future = None

    def resolve_token(self, token: Optional[str]) -> None:
        fut = self._pending_token_future
        if fut and not fut.done():
            fut.set_result(token)

    def cancel_all_pending(self) -> None:
        for fut in list(self._pending_perms.values()):
            if not fut.done():
                fut.set_result("deny")
        self._pending_perms.clear()
        if self._pending_token_future and not self._pending_token_future.done():
            self._pending_token_future.set_result(None)
