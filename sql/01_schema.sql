-- Таблицы и индексы. Деньги хранятся целым числом центов, время в unix-секундах.

-- ---------- Справочники ----------
CREATE TABLE IF NOT EXISTS markets (
    id          INTEGER PRIMARY KEY,
    code        TEXT    NOT NULL UNIQUE,
    name        TEXT    NOT NULL,
    fee_percent REAL    NOT NULL DEFAULT 5 CHECK (fee_percent BETWEEN 0 AND 50),
    is_tradable INTEGER NOT NULL DEFAULT 1 CHECK (is_tradable IN (0, 1))
);

CREATE TABLE IF NOT EXISTS collections (
    id   INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS models (
    id              INTEGER PRIMARY KEY,
    collection_id   INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    name            TEXT    NOT NULL,
    rarity_permille INTEGER,
    UNIQUE (collection_id, name)
);

CREATE TABLE IF NOT EXISTS gifts (
    id            INTEGER PRIMARY KEY,
    slug          TEXT    NOT NULL UNIQUE,
    num           INTEGER NOT NULL,
    collection_id INTEGER NOT NULL REFERENCES collections(id),
    model_id      INTEGER REFERENCES models(id)
);

-- ---------- Рынок ----------
-- Текущее состояние: один NFT на одной площадке = одна строка.
CREATE TABLE IF NOT EXISTS lots (
    id          INTEGER PRIMARY KEY,
    gift_id     INTEGER NOT NULL REFERENCES gifts(id),
    market_id   INTEGER NOT NULL REFERENCES markets(id),
    price_cents INTEGER NOT NULL CHECK (price_cents > 0),
    status      TEXT    NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'sold', 'delisted')),
    created_at  INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL,
    UNIQUE (gift_id, market_id)
);

-- История: всё, что происходило на рынке.
CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY,
    gift_id     INTEGER NOT NULL REFERENCES gifts(id),
    market_id   INTEGER NOT NULL REFERENCES markets(id),
    kind        TEXT    NOT NULL CHECK (kind IN ('listed', 'price_changed', 'sold', 'delisted')),
    price_cents INTEGER,
    at          INTEGER NOT NULL,
    UNIQUE (gift_id, market_id, kind, at)
);

-- ---------- Пользователи сайта ----------
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY,
    token         TEXT    NOT NULL UNIQUE,
    balance_cents INTEGER NOT NULL DEFAULT 10000 CHECK (balance_cents >= 0),
    created_at    INTEGER NOT NULL
);

-- Связь «многие ко многим»: пользователь и коллекции.
CREATE TABLE IF NOT EXISTS watchlist (
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    added_at      INTEGER NOT NULL,
    PRIMARY KEY (user_id, collection_id)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS alerts (
    id              INTEGER PRIMARY KEY,
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    collection_id   INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    max_price_cents INTEGER NOT NULL CHECK (max_price_cents > 0),
    is_active       INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at      INTEGER NOT NULL
);

-- Сюда пишет только триггер trg_alert_*.
CREATE TABLE IF NOT EXISTS notifications (
    id          INTEGER PRIMARY KEY,
    alert_id    INTEGER NOT NULL REFERENCES alerts(id) ON DELETE CASCADE,
    gift_id     INTEGER NOT NULL REFERENCES gifts(id),
    market_id   INTEGER NOT NULL REFERENCES markets(id),
    price_cents INTEGER NOT NULL,
    created_at  INTEGER NOT NULL
);

-- Виртуальные сделки: купили и, возможно, уже продали.
CREATE TABLE IF NOT EXISTS positions (
    id             INTEGER PRIMARY KEY,
    user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    gift_id        INTEGER NOT NULL REFERENCES gifts(id),
    buy_market_id  INTEGER NOT NULL REFERENCES markets(id),
    buy_cents      INTEGER NOT NULL CHECK (buy_cents > 0),
    bought_at      INTEGER NOT NULL,
    sell_market_id INTEGER REFERENCES markets(id),
    sell_cents     INTEGER,
    sold_at        INTEGER,
    CHECK ((sold_at IS NULL) = (sell_cents IS NULL) AND (sold_at IS NULL) = (sell_market_id IS NULL))
);

-- Журнал действий пользователей, заполняется триггерами.
CREATE TABLE IF NOT EXISTS audit_log (
    id         INTEGER PRIMARY KEY,
    table_name TEXT    NOT NULL,
    action     TEXT    NOT NULL CHECK (action IN ('INSERT', 'UPDATE', 'DELETE')),
    user_id    INTEGER,              -- без внешнего ключа: запись переживает удаление пользователя
    details    TEXT    NOT NULL DEFAULT '',
    at         INTEGER NOT NULL
);

-- ---------- Индексы ----------
CREATE INDEX IF NOT EXISTS idx_gifts_collection ON gifts(collection_id);
CREATE INDEX IF NOT EXISTS idx_gifts_model      ON gifts(model_id);
CREATE INDEX IF NOT EXISTS idx_events_at        ON events(at);
CREATE INDEX IF NOT EXISTS idx_events_kind_at   ON events(kind, at);
CREATE INDEX IF NOT EXISTS idx_alerts_lookup    ON alerts(collection_id, is_active, max_price_cents);
CREATE INDEX IF NOT EXISTS idx_notif_alert      ON notifications(alert_id, gift_id, market_id);
CREATE INDEX IF NOT EXISTS idx_notif_gift     ON notifications(gift_id);
CREATE INDEX IF NOT EXISTS idx_positions_gift   ON positions(gift_id);
-- Частичные индексы: только нужные строки.
CREATE INDEX IF NOT EXISTS idx_lots_active ON lots(gift_id, market_id, price_cents) WHERE status = 'active';
CREATE UNIQUE INDEX IF NOT EXISTS idx_positions_open ON positions(user_id, gift_id) WHERE sold_at IS NULL;

-- ---------- Начальные данные ----------
-- Комиссии за продажу на декабрь 2026. Telegram и Getgems проверены, Portals приблизительно,
-- MRKT и Fragment предположительно. После правки здесь и перезапуска прибыль пересчитается.
INSERT INTO markets (code, name, fee_percent, is_tradable) VALUES
    ('portals',  'Portals',  5,  1),
    ('mrkt',     'MRKT',     5,  1),
    ('telegram', 'Telegram', 2,  1),
    ('getgems',  'Getgems',  2,  1),
    ('fragment', 'Fragment', 5,  1),
    ('unknown',  'Другая',   0,  0)
ON CONFLICT (code) DO UPDATE SET
    name = excluded.name, fee_percent = excluded.fee_percent, is_tradable = excluded.is_tradable;
