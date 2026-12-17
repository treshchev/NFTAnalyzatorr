-- Триггеры: логика, которую база выполняет сама.

DROP TRIGGER IF EXISTS trg_alert_on_insert;
DROP TRIGGER IF EXISTS trg_alert_on_update;
DROP TRIGGER IF EXISTS trg_alerts_limit;
DROP TRIGGER IF EXISTS trg_audit_watch_insert;
DROP TRIGGER IF EXISTS trg_audit_watch_delete;
DROP TRIGGER IF EXISTS trg_audit_alert_insert;
DROP TRIGGER IF EXISTS trg_audit_alert_update;
DROP TRIGGER IF EXISTS trg_audit_alert_delete;
DROP TRIGGER IF EXISTS trg_audit_buy;
DROP TRIGGER IF EXISTS trg_audit_sell;

-- Появился новый лот: проверяем все подходящие алерты.
CREATE TRIGGER trg_alert_on_insert AFTER INSERT ON lots
WHEN NEW.status = 'active'
BEGIN
    INSERT INTO notifications (alert_id, gift_id, market_id, price_cents, created_at)
    SELECT a.id, NEW.gift_id, NEW.market_id, NEW.price_cents, NEW.updated_at
    FROM alerts a
    JOIN gifts g ON g.collection_id = a.collection_id
    WHERE g.id = NEW.gift_id AND a.is_active = 1 AND a.max_price_cents >= NEW.price_cents
      AND NOT EXISTS (SELECT 1 FROM notifications n
                      WHERE n.alert_id = a.id AND n.gift_id = NEW.gift_id AND n.market_id = NEW.market_id);
END;

-- У лота изменилась цена или он снова активен.
CREATE TRIGGER trg_alert_on_update AFTER UPDATE OF price_cents, status ON lots
WHEN NEW.status = 'active' AND (NEW.price_cents <> OLD.price_cents OR OLD.status <> 'active')
BEGIN
    INSERT INTO notifications (alert_id, gift_id, market_id, price_cents, created_at)
    SELECT a.id, NEW.gift_id, NEW.market_id, NEW.price_cents, NEW.updated_at
    FROM alerts a
    JOIN gifts g ON g.collection_id = a.collection_id
    WHERE g.id = NEW.gift_id AND a.is_active = 1 AND a.max_price_cents >= NEW.price_cents
      AND NOT EXISTS (SELECT 1 FROM notifications n
                      WHERE n.alert_id = a.id AND n.gift_id = NEW.gift_id AND n.market_id = NEW.market_id);
END;

-- Ограничение, которое не выразить через CHECK.
CREATE TRIGGER trg_alerts_limit BEFORE INSERT ON alerts
WHEN (SELECT COUNT(*) FROM alerts WHERE user_id = NEW.user_id) >= 10
BEGIN
    SELECT RAISE(ABORT, 'Можно создать не больше 10 алертов');
END;

-- Аудит действий пользователя.
CREATE TRIGGER trg_audit_watch_insert AFTER INSERT ON watchlist BEGIN
    INSERT INTO audit_log (table_name, action, user_id, details, at)
    VALUES ('watchlist', 'INSERT', NEW.user_id, 'коллекция ' || NEW.collection_id, unixepoch());
END;
CREATE TRIGGER trg_audit_watch_delete AFTER DELETE ON watchlist BEGIN
    INSERT INTO audit_log (table_name, action, user_id, details, at)
    VALUES ('watchlist', 'DELETE', OLD.user_id, 'коллекция ' || OLD.collection_id, unixepoch());
END;
CREATE TRIGGER trg_audit_alert_insert AFTER INSERT ON alerts BEGIN
    INSERT INTO audit_log (table_name, action, user_id, details, at)
    VALUES ('alerts', 'INSERT', NEW.user_id, 'алерт ' || NEW.id || ', до ' || NEW.max_price_cents || ' центов', unixepoch());
END;
CREATE TRIGGER trg_audit_alert_update AFTER UPDATE ON alerts BEGIN
    INSERT INTO audit_log (table_name, action, user_id, details, at)
    VALUES ('alerts', 'UPDATE', NEW.user_id,
            'алерт ' || NEW.id || ', активен: ' || OLD.is_active || ' -> ' || NEW.is_active, unixepoch());
END;
CREATE TRIGGER trg_audit_alert_delete AFTER DELETE ON alerts BEGIN
    INSERT INTO audit_log (table_name, action, user_id, details, at)
    VALUES ('alerts', 'DELETE', OLD.user_id, 'алерт ' || OLD.id, unixepoch());
END;
CREATE TRIGGER trg_audit_buy AFTER INSERT ON positions BEGIN
    INSERT INTO audit_log (table_name, action, user_id, details, at)
    VALUES ('positions', 'INSERT', NEW.user_id, 'покупка за ' || NEW.buy_cents || ' центов', unixepoch());
END;
CREATE TRIGGER trg_audit_sell AFTER UPDATE OF sold_at ON positions BEGIN
    INSERT INTO audit_log (table_name, action, user_id, details, at)
    VALUES ('positions', 'UPDATE', NEW.user_id, 'продажа, получено ' || NEW.sell_cents || ' центов', unixepoch());
END;
