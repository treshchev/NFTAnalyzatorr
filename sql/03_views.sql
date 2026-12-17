-- Представления: вся аналитика описана здесь, сайт делает к ним простые SELECT.

DROP VIEW IF EXISTS v_deals;
DROP VIEW IF EXISTS v_sell_price;
DROP VIEW IF EXISTS v_floor;
DROP VIEW IF EXISTS v_sale_median;
DROP VIEW IF EXISTS v_events;

-- Лента событий с названиями вместо id.
CREATE VIEW v_events AS
SELECT e.id, e.kind, e.price_cents, e.at, g.slug, g.num,
       c.id AS collection_id, c.name AS collection, mo.name AS model, m.name AS market
FROM events e
JOIN gifts g       ON g.id = e.gift_id
JOIN collections c ON c.id = g.collection_id
JOIN markets m     ON m.id = e.market_id
LEFT JOIN models mo ON mo.id = g.model_id;

-- Минимальная цена (флор) коллекции на каждой площадке.
CREATE VIEW v_floor AS
SELECT g.collection_id, l.market_id,
       MIN(l.price_cents) AS floor_cents,
       COUNT(*)           AS lots
FROM lots l
JOIN gifts g ON g.id = l.gift_id
WHERE l.status = 'active'
GROUP BY g.collection_id, l.market_id;

-- Медиана продаж. В SQLite нет MEDIAN, поэтому считаем через оконные функции.
CREATE VIEW v_sale_median AS
WITH ranked AS (
    SELECT g.collection_id, e.price_cents,
           ROW_NUMBER() OVER (PARTITION BY g.collection_id ORDER BY e.price_cents) AS rn,
           COUNT(*)     OVER (PARTITION BY g.collection_id)                        AS n
    FROM events e
    JOIN gifts g ON g.id = e.gift_id
    WHERE e.kind = 'sold' AND e.price_cents IS NOT NULL
)
SELECT collection_id, CAST(AVG(price_cents) AS INTEGER) AS median_cents, MAX(n) AS sales
FROM ranked
WHERE rn IN ((n + 1) / 2, (n + 2) / 2)
GROUP BY collection_id;

-- За сколько реально продать: меньшее из флора площадки и медианы продаж, минус комиссия.
CREATE VIEW v_sell_price AS
SELECT f.collection_id, f.market_id, m.name AS market, m.fee_percent, f.floor_cents, f.lots,
       s.median_cents, COALESCE(s.sales, 0) AS sales,
       MIN(f.floor_cents, COALESCE(s.median_cents, f.floor_cents)) AS sell_cents,
       CAST(MIN(f.floor_cents, COALESCE(s.median_cents, f.floor_cents))
            * (100 - m.fee_percent) / 100 AS INTEGER) AS net_cents
FROM v_floor f
JOIN markets m ON m.id = f.market_id AND m.is_tradable = 1
LEFT JOIN v_sale_median s ON s.collection_id = f.collection_id;

-- Сделки: купить лот на одной площадке и продать на другой. Для каждого лота берём лучший вариант.
CREATE VIEW v_deals AS
WITH floors AS MATERIALIZED (SELECT * FROM v_sell_price),
options AS (
    SELECT l.id AS lot_id, l.market_id AS buy_market_id, l.price_cents AS buy_cents, l.updated_at,
           g.slug, g.num, g.collection_id, g.model_id,
           f.market AS sell_market, f.sell_cents, f.lots, f.sales,
           f.net_cents - l.price_cents AS profit_cents
    FROM lots l
    JOIN gifts g  ON g.id = l.gift_id
    JOIN floors f ON f.collection_id = g.collection_id AND f.market_id <> l.market_id
    WHERE l.status = 'active'
),
best AS (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY lot_id ORDER BY profit_cents DESC) AS place
    FROM options
    WHERE profit_cents > 0
)
SELECT b.lot_id, b.slug, b.num, b.collection_id, c.name AS collection, mo.name AS model,
       bm.name AS buy_market, b.buy_cents, b.sell_market, b.sell_cents, b.profit_cents,
       ROUND(100.0 * b.profit_cents / b.buy_cents, 1) AS roi_percent,
       b.lots, b.sales, b.updated_at
FROM best b
JOIN collections c ON c.id = b.collection_id
JOIN markets bm    ON bm.id = b.buy_market_id
LEFT JOIN models mo ON mo.id = b.model_id
WHERE b.place = 1;
