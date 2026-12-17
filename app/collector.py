"""Фоновый сборщик: живой поток по WebSocket или проигрывание записи (демо)."""

import asyncio
import gzip
import json
import logging
import re
import time

import httpx
import websockets

from . import config
from .market import MarketWriter, parse_event

log = logging.getLogger("collector")


class Collector:
    def __init__(self, writer: MarketWriter) -> None:
        self.writer = writer
        self.mode = "live" if config.FEED_URL else "demo"
        self.connected = False
        self.buffer: list = []

    async def run(self) -> None:
        source = self._live if self.mode == "live" else self._demo
        await asyncio.gather(source(), self._flush_loop(), self._cleanup_loop())

    async def _flush_loop(self) -> None:
        while True:
            await asyncio.sleep(1)
            batch, self.buffer = self.buffer, []
            try:
                await asyncio.to_thread(self.writer.save, batch)
            except Exception:
                log.exception("Пачка из %s событий не записана", len(batch))

    async def _cleanup_loop(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.writer.cleanup, config.KEEP_HOURS)
            except Exception:
                log.exception("Очистка не удалась")
            await asyncio.sleep(600)

    # --- живой поток ---

    async def _live(self) -> None:
        delay = 2
        while True:
            try:
                await self._session()
            except Exception as exc:
                log.warning("Поток прерван: %r", exc)
            if self.connected:
                delay = 2
            self.connected = False
            await asyncio.sleep(delay)
            delay = min(delay * 2, 120)

    async def _session(self) -> None:
        async with httpx.AsyncClient(timeout=15, headers={"User-Agent": "Mozilla/5.0"}) as http:
            page = (await http.get(config.FEED_KEY_PAGE)).raise_for_status().text
        match = re.search(config.FEED_KEY_PATTERN, page)
        if not match:
            raise RuntimeError("ключ потока не найден")
        async with websockets.connect(config.FEED_URL, origin=config.FEED_ORIGIN or None, max_size=2**22) as ws:
            await ws.send(json.dumps({"op": "auth", "key": match.group(0)}))
            if json.loads(await asyncio.wait_for(ws.recv(), 30)).get("type") != "hello":
                raise RuntimeError("поток не принял ключ")
            await ws.send(json.dumps({"op": "live"}))
            self.connected = True
            log.info("Поток подключён")
            while True:
                raw = await asyncio.wait_for(ws.recv(), 120)
                try:
                    event = parse_event(json.loads(raw))
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
                if event:
                    self.buffer.append(event)

    # --- демо ---

    async def _demo(self) -> None:
        """Большая часть записи загружается сразу, остальное идёт по кругу с исходными паузами."""
        with gzip.open(config.DEMO_FILE, "rt", encoding="utf-8") as file:
            events = sorted((json.loads(line) for line in file), key=lambda e: e["at"])
        self.connected = True
        split = len(events) * 3 // 4
        shift = int(time.time()) - events[split]["at"]
        self.buffer.extend({**e, "at": e["at"] + shift} for e in events[:split])
        while True:
            for prev, e in zip(events[split - 1:], events[split:]):
                await asyncio.sleep(min(e["at"] - prev["at"], 5) or 0.05)
                self.buffer.append({**e, "at": int(time.time())})
            split = 1
