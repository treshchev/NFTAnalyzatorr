"""Действия посетителя: избранное, алерты и виртуальный портфель."""

import secrets
import sqlite3
import time

from .db import Database

START_BALANCE = 10_000  # центов


class ActionError(Exception):
    """Понятная пользователю причина отказа."""


class Accounts:
    def __init__(self, db: Database) -> None:
        self.db = db

    # --- пользователь ---

    def find(self, token):
        if not token:
            return None
        return self.db.one("SELECT id, balance_cents FROM users WHERE token = ?", (token,))

    def create(self) -> tuple:
        token = secrets.token_urlsafe(24)
        with self.db.transaction() as tx:
            user_id = tx.run("INSERT INTO users (token, balance_cents, created_at) VALUES (?, ?, ?)",
                             (token, START_BALANCE, int(time.time()))).lastrowid
        return token, {"id": user_id, "balance_cents": START_BALANCE}

    def delete(self, user_id: int) -> None:
        """Одна команда: избранное, алерты и сделки удалит ON DELETE CASCADE."""
        with self.db.transaction() as tx:
            tx.run("DELETE FROM users WHERE id = ?", (user_id,))

    # --- избранное ---

    def watch(self, user_id: int, collection_id: int) -> None:
        try:
            with self.db.transaction() as tx:
                tx.run("""INSERT INTO watchlist (user_id, collection_id, added_at) VALUES (?, ?, ?)
ON CONFLICT (user_id, collection_id) DO NOTHING""", (user_id, collection_id, int(time.time())))
        except sqlite3.IntegrityError as exc:
            raise ActionError("Такой коллекции нет (сработал FOREIGN KEY)") from exc

    def unwatch(self, user_id: int, collection_id: int) -> None:
        with self.db.transaction() as tx:
            tx.run("DELETE FROM watchlist WHERE user_id = ? AND collection_id = ?", (user_id, collection_id))

    def watched(self, user_id: int) -> list:
        return self.db.query("""SELECT c.id, c.name, MIN(f.floor_cents) AS floor_cents, SUM(f.lots) AS lots
FROM watchlist w
JOIN collections c  ON c.id = w.collection_id
LEFT JOIN v_floor f ON f.collection_id = c.id
WHERE w.user_id = ?
GROUP BY c.id ORDER BY c.name""", (user_id,))

    # --- алерты ---

    def add_alert(self, user_id: int, collection_id: int, max_price_cents: int) -> None:
        try:
            with self.db.transaction() as tx:
                tx.run("""INSERT INTO alerts (user_id, collection_id, max_price_cents, created_at)
VALUES (?, ?, ?, ?)""", (user_id, collection_id, max_price_cents, int(time.time())))
        except sqlite3.IntegrityError as exc:
            text = str(exc)
            if "FOREIGN KEY" in text:
                text = "Такой коллекции нет (сработал FOREIGN KEY)"
            raise ActionError(text) from exc

    def set_alert_active(self, user_id: int, alert_id: int, active: bool) -> None:
        with self.db.transaction() as tx:
            tx.run("UPDATE alerts SET is_active = ? WHERE id = ? AND user_id = ?", (int(active), alert_id, user_id))

    def delete_alert(self, user_id: int, alert_id: int) -> None:
        with self.db.transaction() as tx:
            tx.run("DELETE FROM alerts WHERE id = ? AND user_id = ?", (alert_id, user_id))

    def alerts(self, user_id: int) -> list:
        return self.db.query("""SELECT a.id, a.max_price_cents, a.is_active, c.name AS collection, COUNT(n.id) AS hits
FROM alerts a
JOIN collections c        ON c.id = a.collection_id
LEFT JOIN notifications n ON n.alert_id = a.id
WHERE a.user_id = ?
GROUP BY a.id ORDER BY a.id DESC""", (user_id,))

    def notifications(self, user_id: int) -> list:
        return self.db.query("""SELECT n.id, n.price_cents, n.created_at, g.slug, g.num, c.name AS collection, m.name AS market
FROM notifications n
JOIN alerts a      ON a.id = n.alert_id
JOIN gifts g       ON g.id = n.gift_id
JOIN collections c ON c.id = g.collection_id
JOIN markets m     ON m.id = n.market_id
WHERE a.user_id = ?
ORDER BY n.id DESC LIMIT 30""", (user_id,))

    # --- портфель ---

    def buy(self, user_id: int, lot_id: int) -> dict:
        """Две записи в одной транзакции: либо пройдут обе, либо ни одной."""
        try:
            with self.db.transaction() as tx:
                lot = tx.run("""SELECT gift_id, market_id, price_cents FROM lots
WHERE id = ? AND status = 'active'""", (lot_id,)).fetchone()
                if lot is None:
                    raise ActionError("Лот уже продан или снят")
                tx.run("""INSERT INTO positions (user_id, gift_id, buy_market_id, buy_cents, bought_at)
VALUES (?, ?, ?, ?, ?)""", (user_id, lot["gift_id"], lot["market_id"], lot["price_cents"], int(time.time())))
                # Если денег не хватит, сработает CHECK (balance_cents >= 0) и покупка откатится.
                tx.run("UPDATE users SET balance_cents = balance_cents - ? WHERE id = ?",
                       (lot["price_cents"], user_id))
        except sqlite3.IntegrityError as exc:
            if "CHECK" in str(exc):
                raise ActionError("Не хватает средств: сработал CHECK, вся транзакция отменена (ROLLBACK)") from exc
            raise ActionError("Этот NFT уже в портфеле: сработал UNIQUE, транзакция отменена") from exc
        return {"price_cents": lot["price_cents"]}

    def sell(self, user_id: int, position_id: int) -> dict:
        with self.db.transaction() as tx:
            best = tx.run("""SELECT s.market_id, s.market, s.net_cents
FROM positions p
JOIN gifts g        ON g.id = p.gift_id
JOIN v_sell_price s ON s.collection_id = g.collection_id
WHERE p.id = ? AND p.user_id = ? AND p.sold_at IS NULL
ORDER BY s.net_cents DESC LIMIT 1""", (position_id, user_id)).fetchone()
            if best is None:
                raise ActionError("Сейчас для этой коллекции нет цены продажи")
            tx.run("UPDATE positions SET sell_market_id = ?, sell_cents = ?, sold_at = ? WHERE id = ?",
                   (best["market_id"], best["net_cents"], int(time.time()), position_id))
            tx.run("UPDATE users SET balance_cents = balance_cents + ? WHERE id = ?", (best["net_cents"], user_id))
        return {"market": best["market"], "net_cents": best["net_cents"]}

    def positions(self, user_id: int) -> list:
        return self.db.query("""SELECT p.id, p.buy_cents, p.bought_at, p.sell_cents, p.sold_at, g.slug, g.num,
       c.name AS collection, bm.name AS buy_market, sm.name AS sell_market,
       (SELECT MAX(net_cents) FROM v_sell_price s WHERE s.collection_id = g.collection_id) AS now_cents
FROM positions p
JOIN gifts g         ON g.id = p.gift_id
JOIN collections c   ON c.id = g.collection_id
JOIN markets bm      ON bm.id = p.buy_market_id
LEFT JOIN markets sm ON sm.id = p.sell_market_id
WHERE p.user_id = ?
ORDER BY p.sold_at IS NOT NULL, p.id DESC LIMIT 100""", (user_id,))
