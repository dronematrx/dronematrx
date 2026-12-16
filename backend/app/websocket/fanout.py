"""Tenant-scoped, batched fan-out of high-rate drone data (Sprint 9.3 / 10.3 D).

Before Sprint 9 telemetry, drone alerts, comms and ORCA snapshots were broadcast
to *every* connected client regardless of organization. Everything drone-related
now goes only to the drone's organization.

Telemetry batching: samples are collected per organization and flushed every
``TELEMETRY_BATCH_MS`` (default 100 ms) as one ``{"type": "telemetry_batch"}``
message containing *every* sample with its own timestamp (nothing is averaged
or dropped while within bounds). At 16 drones x 10 Hz that is 10 messages/s per
client instead of 160. Backpressure: a per-organization buffer is bounded
(``TELEMETRY_BATCH_MAX``); on overflow the oldest samples are dropped and
counted (the newest position always wins), and sockets that stall are already
closed by ConnectionManager after its send timeout so they reconnect.
Safety-critical messages (commands, safety alerts, notifications) are never
batched: they use ConnectionManager.broadcast_json directly.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import Any, Callable

from sqlalchemy import select

logger = logging.getLogger("dronematrx.fanout")


class DroneOrgIndex:
    """drone_id -> organization_id, refreshed from the database (throttled on misses)."""

    def __init__(self, session_factory: Callable | None, min_refresh_s: float = 2.0):
        self.session_factory = session_factory
        self.min_refresh_s = min_refresh_s
        self._map: dict[str, str] = {}
        self._last_refresh = 0.0

    def refresh(self) -> None:
        if self.session_factory is None:
            return
        from app.models.drone import Drone
        try:
            with self.session_factory() as db:
                self._map = {str(i): str(o) for i, o in db.execute(select(Drone.id, Drone.organization_id))}
        except Exception:  # noqa: BLE001 - keep the last good map
            logger.exception("drone/org index refresh failed")
        self._last_refresh = time.monotonic()

    def org_of(self, drone_id: Any) -> str | None:
        key = str(drone_id)
        org = self._map.get(key)
        if org is None and time.monotonic() - self._last_refresh >= self.min_refresh_s:
            self.refresh()
            org = self._map.get(key)
        return org

    def set(self, drone_id: str, org_id: str) -> None:
        self._map[str(drone_id)] = str(org_id)


def filter_for_org(payload: dict, org_id: str, index: DroneOrgIndex) -> dict:
    """Copy of a multi-drone snapshot keeping only `org_id`'s drones (list items with a drone_id)."""
    out: dict = {}
    for k, v in payload.items():
        if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
            if any("drone_id" in x for x in v):
                out[k] = [x for x in v if index.org_of(x.get("drone_id")) == org_id]
                continue
            if any("drones" in x and isinstance(x["drones"], list) for x in v):  # pair/conflict events
                out[k] = [x for x in v if all(index.org_of(d) == org_id for d in x.get("drones", []))]
                continue
        out[k] = v
    return out


class TelemetryBatcher:
    def __init__(self, connections, interval_ms: float = 100.0, max_per_org: int = 5000):
        self.connections = connections
        self.interval_s = interval_ms / 1000.0
        self.max_per_org = max_per_org
        self._buf: dict[str, deque] = {}
        self._task: asyncio.Task | None = None
        self.stats = {"samples": 0, "batches": 0, "dropped": 0, "max_batch": 0, "flush_ms_max": 0.0}

    async def add(self, org_id: str, item: dict) -> None:
        self.stats["samples"] += 1
        if self.interval_s <= 0:  # batching disabled: one message per sample (still org-scoped)
            await self.connections.broadcast_json({"type": "telemetry", "data": item}, organization_id=org_id)
            return
        q = self._buf.get(org_id)
        if q is None:
            q = self._buf[org_id] = deque()
        if len(q) >= self.max_per_org:
            q.popleft()
            self.stats["dropped"] += 1
        q.append(item)
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._flush_later())

    async def _flush_later(self) -> None:
        await asyncio.sleep(self.interval_s)
        await self.flush()

    async def flush(self) -> None:
        t0 = time.perf_counter()
        bufs, self._buf = self._buf, {}
        for org_id, q in bufs.items():
            if not q:
                continue
            items = list(q)
            self.stats["batches"] += 1
            self.stats["max_batch"] = max(self.stats["max_batch"], len(items))
            await self.connections.broadcast_json({"type": "telemetry_batch", "data": items}, organization_id=org_id)
        self.stats["flush_ms_max"] = max(self.stats["flush_ms_max"], round((time.perf_counter() - t0) * 1000, 3))
