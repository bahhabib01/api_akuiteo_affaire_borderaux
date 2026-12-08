"""Cache mémoire avec durée de vie : limite les appels à Akuiteo et évite les rafales simultanées."""
from __future__ import annotations

import asyncio
import time
from typing import Any, Awaitable, Callable


class TTLCache:
    def __init__(self, ttl_seconds: int):
        self.ttl = ttl_seconds
        self._data: dict[str, tuple[float, Any]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def age(self, key: str) -> float | None:
        item = self._data.get(key)
        return None if item is None else time.monotonic() - item[0]

    def clear(self) -> None:
        self._data.clear()

    async def get_or_load(self, key: str, loader: Callable[[], Awaitable[Any]], ttl: int | None = None) -> Any:
        ttl = self.ttl if ttl is None else ttl
        if ttl <= 0:
            return await loader()
        item = self._data.get(key)
        if item and time.monotonic() - item[0] < ttl:
            return item[1]
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:  # un seul chargement à la fois ; les autres attendent le résultat
            item = self._data.get(key)
            if item and time.monotonic() - item[0] < ttl:
                return item[1]
            value = await loader()
            self._data[key] = (time.monotonic(), value)
            return value
