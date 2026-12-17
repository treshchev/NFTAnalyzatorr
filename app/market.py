"""Запись событий рынка в базу и очистка старых данных."""

import re
import time
from datetime import datetime

from .db import Database

KINDS = ("listed", "price_changed", "sold", "delisted")


def parse_event(msg: dict):
    """Сообщение потока -> плоская запись. None, если событие не про рынок. Данные о людях не берём."""
    event, card = msg.get("event") or {}, msg.get("card") or {}
    if msg.get("type") != "live" or event.get("kind") not in KINDS or not event.get("market"):
        return None
    if event.get("premarket") or not card.get("slug") or not card.get("collection"):
        return None
    model = card.get("model") or {}
    return {
        "at": int(datetime.fromisoformat(event["at"].replace("Z", "+00:00")).timestamp()),
        "kind": event["kind"], "market": event["market"],
        "usd": (event.get("price_usd") or {}).get("amount"),
        "slug": card["slug"], "collection": card["collection"], "num": card.get("num") or 0,
        "model": model.get("name"), "rarity": model.get("rarity_permille"),
    }


def pretty(code: str) -> str:
    """JoyfulBundle -> Joyful Bundle"""
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", code)


class MarketWriter:
    def __init__(self, db: Database) -> None:
        self.db = db

    def save(self, events: list) -> None:
        """Вся пачка пишется одной транзакцией: это и быстрее, и надёжнее."""
        if not events:
            return
        with self.db.transaction("сборщик") as tx:
            for e in events:
                self._save_one(tx, e)

    def _save_one(self, tx, e: dict) -> None:
        tx.run("INSERT INTO markets (code, name) VALUES (?, ?) ON CONFLICT (code) DO NOTHING",
               (e["market"], e["market"].title()))
        tx.run("INSERT INTO collections (code, name) VALUES (?, ?) ON CONFLICT (code) DO NOTHING",
               (e["collection"], pretty(e["collection"])))
        if e["model"]:
            tx.run("""INSERT INTO models (collection_id, name, rarity_permille)
SELECT id, ?, ? FROM collections WHERE code = ?
ON CONFLICT (collection_id, name) DO NOTHING""", (e["model"], e["rarity"], e["collection"]))
        tx.run("""INSERT INTO gifts (slug, num, collection_id, model_id)
SELECT ?, ?, c.id, m.id FROM collections c
LEFT JOIN models m ON m.collection_id = c.id AND m.name = ?
WHERE c.code = ?
ON CONFLICT (slug) DO UPDATE SET model_id = excluded.model_id WHERE gifts.model_id IS NOT excluded.model_id""",
               (e["slug"], e["num"], e["model"], e["collection"]))
        gift_id = tx.run("SELECT id FROM gifts WHERE slug = ?", (e["slug"],)).fetchone()[0]
        market_id = tx.run("SELECT id FROM markets WHERE code = ?", (e["market"],)).fetchone()[0]

        price = e["usd"] if e["usd"] and e["usd"] > 0 else None
        tx.run("""INSERT INTO events (gift_id, market_id, kind, price_cents, at) VALUES (?, ?, ?, ?, ?)
ON CONFLICT (gift_id, market_id, kind, at) DO NOTHING""", (gift_id, market_id, e["kind"], price, e["at"]))

        if e["kind"] in ("listed", "price_changed"):
            if price is None:
                return
            # UPSERT: новый лот вставляется, известный обновляется. Запоздавшие события не применяются.
            tx.run("""INSERT INTO lots (gift_id, market_id, price_cents, created_at, updated_at) VALUES (?, ?, ?, ?, ?)
ON CONFLICT (gift_id, market_id) DO UPDATE SET
    price_cents = excluded.price_cents, status = 'active', updated_at = excluded.updated_at
WHERE excluded.updated_at >= lots.updated_at""", (gift_id, market_id, price, e["at"], e["at"]))
        elif e["kind"] == "sold":  # проданный NFT больше не продаётся нигде
            tx.run("""UPDATE lots SET status = 'sold', updated_at = ?
WHERE gift_id = ? AND status = 'active' AND updated_at <= ?""", (e["at"], gift_id, e["at"]))
        else:
            tx.run("""UPDATE lots SET status = 'delisted', updated_at = ?
WHERE gift_id = ? AND market_id = ? AND status = 'active' AND updated_at <= ?""",
                   (e["at"], gift_id, market_id, e["at"]))

    def cleanup(self, keep_hours: int) -> None:
        border = int(time.time()) - keep_hours * 3600
        with self.db.transaction("очистка") as tx:
            tx.run("DELETE FROM notifications WHERE created_at < ?", (border,))
            tx.run("DELETE FROM events WHERE at < ?", (border,))
            tx.run("DELETE FROM lots WHERE updated_at < ?", (border,))
            tx.run("DELETE FROM audit_log WHERE at < ?", (border,))
            tx.run("""DELETE FROM gifts WHERE
    NOT EXISTS (SELECT 1 FROM lots          WHERE gift_id = gifts.id) AND
    NOT EXISTS (SELECT 1 FROM events        WHERE gift_id = gifts.id) AND
    NOT EXISTS (SELECT 1 FROM positions     WHERE gift_id = gifts.id) AND
    NOT EXISTS (SELECT 1 FROM notifications WHERE gift_id = gifts.id)""")
