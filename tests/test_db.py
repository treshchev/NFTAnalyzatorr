"""Проверка базы: python -m unittest discover tests"""

import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.accounts import Accounts, ActionError
from app.analytics import Analytics
from app.db import Database, QueryError
from app.market import MarketWriter, parse_event

NOW = int(time.time())


def event(slug, market, usd, kind="listed", at=NOW, collection="LolPop"):
    return {"at": at, "kind": kind, "market": market, "usd": usd, "slug": slug,
            "collection": collection, "num": 1, "model": "Gold", "rarity": 10}


class DatabaseTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.dir.name) / "test.db")
        self.market, self.accounts, self.analytics = MarketWriter(self.db), Accounts(self.db), Analytics(self.db)

    def tearDown(self):
        self.db.close()
        if con := getattr(self.db._local, "con", None):
            con.close()
        self.dir.cleanup()

    def value(self, sql, params=()):
        return next(iter(self.db.one(sql, params).values()))

    def lot(self, slug):
        return self.value("SELECT l.id FROM lots l JOIN gifts g ON g.id = l.gift_id WHERE g.slug = ?", (slug,))

    def test_deal_profit_includes_fee(self):
        self.market.save([event("A-1", "portals", 1000), event("B-1", "mrkt", 2000)])
        deals = self.analytics.deals(10**9, 1, 0, "profit")
        self.assertEqual([(d["slug"], d["buy_market"], d["sell_market"], d["profit_cents"]) for d in deals],
                         [("A-1", "Portals", "MRKT", 900)])  # 2000 - 5% - 1000

    def test_median_limits_sell_price(self):
        self.market.save([event("A-1", "portals", 1000), event("B-1", "mrkt", 9000)]
                         + [event(f"S-{i}", "mrkt", p, "sold") for i, p in enumerate((1000, 2000, 3000, 4000))])
        self.assertEqual(self.value("SELECT median_cents FROM v_sale_median"), 2500)
        self.assertEqual(self.analytics.deals(10**9, 1, 0, "roi")[0]["sell_cents"], 2500)

    def test_lot_lifecycle(self):
        self.market.save([event("A-1", "portals", 1000), event("A-1", "portals", 900, "price_changed", NOW + 5)])
        self.market.save([event("A-1", "portals", 5000, "price_changed", NOW - 50)])  # опоздавшее событие
        self.assertEqual(self.value("SELECT price_cents FROM lots"), 900)
        self.market.save([event("A-1", "unknown", 900, "sold", NOW + 9)])
        self.assertEqual(self.value("SELECT status FROM lots"), "sold")
        self.assertEqual(self.value("SELECT COUNT(*) FROM events"), 4)

    def test_failed_batch_is_rolled_back(self):
        with self.assertRaises(Exception):
            self.market.save([event("A-1", "portals", 1000), event("B-1", "portals", 1000, "wrong")])
        self.assertEqual(self.value("SELECT COUNT(*) FROM gifts"), 0)

    def test_buy_and_sell(self):
        _, user = self.accounts.create()
        self.market.save([event("A-1", "portals", 1000), event("B-1", "mrkt", 2000), event("C-1", "mrkt", 99999)])
        self.accounts.buy(user["id"], self.lot("A-1"))
        with self.assertRaisesRegex(ActionError, "UNIQUE"):
            self.accounts.buy(user["id"], self.lot("A-1"))
        with self.assertRaisesRegex(ActionError, "CHECK"):
            self.accounts.buy(user["id"], self.lot("C-1"))
        self.assertEqual(self.value("SELECT balance_cents FROM users"), 9000)
        self.assertEqual(self.value("SELECT COUNT(*) FROM positions"), 1)  # неудачная покупка откатилась
        position = self.accounts.positions(user["id"])[0]
        self.assertEqual(self.accounts.sell(user["id"], position["id"]), {"market": "MRKT", "net_cents": 1900})
        self.assertEqual(self.value("SELECT balance_cents FROM users"), 10900)
        with self.assertRaises(ActionError):
            self.accounts.sell(user["id"], position["id"])

    def test_alert_trigger_and_limit(self):
        self.market.save([event("A-1", "portals", 5000)])
        _, user = self.accounts.create()
        self.accounts.add_alert(user["id"], 1, 1500)
        self.market.save([event("A-1", "portals", 1400, "price_changed", NOW + 1), event("B-1", "mrkt", 1600)])
        self.market.save([event("A-1", "portals", 1300, "price_changed", NOW + 2)])  # повторно не сообщаем
        self.assertEqual([n["price_cents"] for n in self.accounts.notifications(user["id"])], [1400])
        for _ in range(9):
            self.accounts.add_alert(user["id"], 1, 1)
        with self.assertRaisesRegex(ActionError, "не больше 10"):
            self.accounts.add_alert(user["id"], 1, 1)

    def test_foreign_keys_and_cascade(self):
        self.market.save([event("A-1", "portals", 1000)])
        _, user = self.accounts.create()
        with self.assertRaisesRegex(ActionError, "FOREIGN KEY"):
            self.accounts.watch(user["id"], 999)
        self.accounts.watch(user["id"], 1)
        self.accounts.add_alert(user["id"], 1, 100)
        self.accounts.buy(user["id"], self.lot("A-1"))
        self.accounts.delete(user["id"])
        for name in ("watchlist", "alerts", "positions"):
            self.assertEqual(self.value(f"SELECT COUNT(*) FROM {name}"), 0)

    def test_cleanup_keeps_bought_gifts(self):
        old = NOW - 100 * 3600
        self.market.save([event("A-1", "portals", 1000, at=old), event("B-1", "portals", 1000, at=old), event("C-1", "mrkt", 5)])
        _, user = self.accounts.create()
        self.accounts.buy(user["id"], self.lot("A-1"))
        self.market.cleanup(24)
        self.assertEqual([g["slug"] for g in self.db.query("SELECT slug FROM gifts ORDER BY slug")], ["A-1", "C-1"])

    def test_console_is_read_only(self):
        token, _ = self.accounts.create()
        self.assertEqual(self.db.console("SELECT 1 AS one")["rows"], [[1]])
        self.assertEqual(self.db.console("SELECT token FROM users")["rows"], [[None]])
        self.assertTrue(self.db.console("EXPLAIN QUERY PLAN SELECT * FROM v_deals")["rows"])
        for sql in ("DELETE FROM users", "DROP TABLE users", "PRAGMA journal_mode=DELETE", "ATTACH 'x.db' AS x",
                    "SELECT 1; SELECT 2", "", "SELECT * FROM nope", "SELECT ?",
                    f"SELECT 1 FROM users WHERE token = '{token}'  AND nope",
                    "WITH RECURSIVE t(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM t) SELECT COUNT(*) FROM t"):
            with self.subTest(sql), self.assertRaises(QueryError):
                self.db.console(sql)
        self.assertEqual(self.db.console(f"SELECT 1 FROM users WHERE token = '{token}'")["rows"], [])

    def test_parser_drops_people_and_foreign_events(self):
        msg = {"type": "live", "event": {"kind": "listed", "at": "2026-01-01T00:00:00Z", "market": "mrkt",
                                         "price_usd": {"amount": 5}, "from": {"username": "someone"}},
               "card": {"slug": "LolPop-1", "collection": "LolPop", "num": 1}}
        self.assertNotIn("someone", str(parse_event(msg)))
        msg["event"]["kind"] = "transfer"
        self.assertIsNone(parse_event(msg))


if __name__ == "__main__":
    unittest.main()
