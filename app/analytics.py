"""Запросы для страниц сайта."""

import time

from .db import Database, QueryError

DEAL_SORTS = {"profit": "profit_cents DESC", "roi": "roi_percent DESC", "new": "updated_at DESC"}


class Analytics:
    def __init__(self, db: Database) -> None:
        self.db = db

    def overview(self) -> dict:
        hour_ago = int(time.time()) - 3600
        return self.db.one("""SELECT
    (SELECT COUNT(*) FROM lots WHERE status = 'active')                      AS active_lots,
    (SELECT COUNT(*) FROM events WHERE at >= :since)                         AS events,
    (SELECT COUNT(*) FROM events WHERE kind = 'sold' AND at >= :since)       AS sales,
    (SELECT COALESCE(SUM(price_cents), 0) FROM events
      WHERE kind = 'sold' AND at >= :since)                                  AS volume_cents,
    (SELECT MIN(at) FROM events)                                             AS since""", {"since": hour_ago})

    def deals(self, max_price: int, min_lots: int, min_sales: int, sort: str) -> list:
        # Сортировка берётся из словаря, а не из запроса посетителя: ORDER BY параметром не передать.
        return self.db.query(f"""SELECT * FROM v_deals
WHERE buy_cents <= ? AND lots >= ? AND sales >= ?
ORDER BY {DEAL_SORTS.get(sort, DEAL_SORTS['profit'])} LIMIT 60""", (max_price, min_lots, min_sales))

    def feed(self, after_id: int = 0, kind: str = "", limit: int = 40) -> list:
        return self.db.query("""SELECT * FROM v_events
WHERE id > ? AND (? = '' OR kind = ?)
ORDER BY id DESC LIMIT ?""", (after_id, kind, kind, limit))

    def activity(self) -> list:
        """События по минутам; рекурсивный CTE добавляет минуты, в которые ничего не было."""
        now = int(time.time()) // 60 * 60
        return self.db.query("""WITH RECURSIVE minutes(m) AS (
    SELECT :start UNION ALL SELECT m + 60 FROM minutes WHERE m < :stop
),
counted AS (
    SELECT at / 60 * 60 AS m, COUNT(*) AS n FROM events WHERE at >= :start GROUP BY 1
)
SELECT minutes.m AS at, COALESCE(n, 0) AS n FROM minutes LEFT JOIN counted USING (m)""",
                             {"start": now - 59 * 60, "stop": now})

    def collections(self, search: str) -> list:
        pattern = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        return self.db.query("""SELECT c.id, c.name, MIN(f.floor_cents) AS floor_cents, SUM(f.lots) AS lots,
       COUNT(f.market_id) AS markets, s.median_cents, COALESCE(s.sales, 0) AS sales
FROM collections c
JOIN v_floor f            ON f.collection_id = c.id
LEFT JOIN v_sale_median s ON s.collection_id = c.id
WHERE c.name LIKE ? ESCAPE '\\'
GROUP BY c.id
ORDER BY sales DESC, lots DESC""", (pattern,))

    def collection(self, collection_id: int):
        info = self.db.one("SELECT id, name FROM collections WHERE id = ?", (collection_id,))
        if info is None:
            return None
        info["markets"] = self.db.query("""SELECT market, floor_cents, lots, fee_percent, net_cents, median_cents
FROM v_sell_price WHERE collection_id = ? ORDER BY floor_cents""", (collection_id,))
        info["sales"] = self.db.query("""SELECT at, price_cents, market, slug, num, model FROM v_events
WHERE collection_id = ? AND kind = 'sold' AND price_cents IS NOT NULL ORDER BY at DESC LIMIT 200""", (collection_id,))
        info["models"] = self.db.query("""SELECT mo.name, mo.rarity_permille, COUNT(*) AS lots, MIN(l.price_cents) AS floor_cents
FROM models mo
JOIN gifts g ON g.model_id = mo.id
JOIN lots l  ON l.gift_id = g.id AND l.status = 'active'
WHERE mo.collection_id = ?
GROUP BY mo.id HAVING COUNT(*) >= 1
ORDER BY floor_cents LIMIT 12""", (collection_id,))
        return info

    # --- страница «База данных» ---

    def schema(self) -> dict:
        objects = self.db.query("""SELECT type, name, tbl_name AS parent, sql FROM sqlite_schema
WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY type, name""")
        tables = []
        for obj in objects:
            if obj["type"] != "table":
                continue
            name = obj["name"]  # имя из самой базы, не от посетителя
            tables.append({
                "name": name, "sql": obj["sql"],
                "rows": self.db.one(f'SELECT COUNT(*) AS n FROM "{name}"')["n"],
                "columns": self.db.query("SELECT name, type, pk FROM pragma_table_info(?)", (name,)),
                "links": self.db.query(
                    'SELECT "from" AS col, "table" AS target, on_delete FROM pragma_foreign_key_list(?)', (name,)),
            })
        size = self.db.one("SELECT page_count * page_size AS bytes FROM pragma_page_count(), pragma_page_size()")
        return {"tables": tables, "objects": [o for o in objects if o["type"] != "table"], "bytes": size["bytes"]}

    def audit(self) -> list:
        return self.db.query("SELECT * FROM audit_log ORDER BY id DESC LIMIT 15")

    def index_benchmark(self) -> list:
        """Один и тот же запрос без индекса и с ним."""
        target = self.db.one("SELECT gift_id FROM events ORDER BY id DESC LIMIT 1")
        if target is None:
            raise QueryError("В базе пока нет событий")
        result = []
        for title, hint in (("Без индекса", "NOT INDEXED"), ("С индексом", "")):
            sql = f"SELECT * FROM events {hint} WHERE gift_id = ?".replace("  ", " ")
            plan = self.db.query("EXPLAIN QUERY PLAN " + sql, (target["gift_id"],))
            times = []
            for _ in range(15):
                start = time.perf_counter()
                self.db.query(sql, (target["gift_id"],))
                times.append((time.perf_counter() - start) * 1000)
            result.append({"title": title, "sql": sql, "plan": [p["detail"] for p in plan],
                           "ms": round(sorted(times)[len(times) // 2], 3)})
        return result
