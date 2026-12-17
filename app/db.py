"""Работа с SQLite: соединения, транзакции и журнал выполненных запросов."""

import itertools
import sqlite3
import threading
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path

from .config import ROOT

SQL_DIR = ROOT / "sql"


class QueryError(Exception):
    """Ошибка в запросе из SQL-консоли."""


class Database:
    def __init__(self, path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.journal: deque = deque(maxlen=300)  # последние SQL-запросы для страницы «База данных»
        self._ids = itertools.count(1)
        self._write_lock = threading.RLock()     # SQLite допускает одного писателя
        self._local = threading.local()
        self._writer = self._connect()
        self._writer.execute("PRAGMA journal_mode = WAL")  # чтение не ждёт запись
        for file in sorted(SQL_DIR.glob("*.sql")):
            self._writer.executescript(file.read_text(encoding="utf-8"))

    def _connect(self) -> sqlite3.Connection:
        # isolation_level=None: транзакциями управляем сами через BEGIN/COMMIT.
        con = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None, timeout=10)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")  # в SQLite внешние ключи по умолчанию выключены
        con.execute("PRAGMA synchronous = NORMAL")
        return con

    def log(self, sql: str, ms: float, rows: int, source: str = "сайт", times: int = 1) -> None:
        self.journal.append({
            "id": next(self._ids), "sql": sql.strip(), "ms": round(ms, 2), "rows": rows,
            "source": source, "times": times, "at": int(time.time()),
        })

    def query(self, sql: str, params=()) -> list:
        """SELECT в соединении текущего потока."""
        con = getattr(self._local, "con", None)
        if con is None:
            con = self._local.con = self._connect()
        start = time.perf_counter()
        rows = [dict(r) for r in con.execute(sql, params)]
        self.log(sql, (time.perf_counter() - start) * 1000, len(rows))
        return rows

    def one(self, sql: str, params=()):
        rows = self.query(sql, params)
        return rows[0] if rows else None

    @contextmanager
    def transaction(self, source: str = "сайт"):
        """BEGIN ... COMMIT; при любой ошибке ROLLBACK."""
        with self._write_lock:
            tx = Transaction(self, source)
            tx.run("BEGIN IMMEDIATE")
            try:
                yield tx
                tx.run("COMMIT")
            except BaseException:
                if self._writer.in_transaction:
                    tx.run("ROLLBACK")
                raise
            finally:
                tx.flush()

    def console(self, sql: str, limit: int = 200, seconds: float = 2.0) -> dict:
        """Произвольный SELECT от посетителя: отдельное соединение только для чтения."""
        con = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True, check_same_thread=False)
        try:
            con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1_000_000)
            con.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 10_000)
            con.set_authorizer(_console_authorizer)
            start = time.perf_counter()
            con.set_progress_handler(lambda: time.perf_counter() - start > seconds, 10_000)
            cur = con.execute(sql)
            if cur.description is None:
                raise QueryError("Запрос пустой")
            rows = cur.fetchmany(limit + 1)
            ms = (time.perf_counter() - start) * 1000
            self.log(sql, ms, min(len(rows), limit), "консоль")
            return {
                "columns": [d[0] for d in cur.description],
                "rows": [[v.hex() if isinstance(v, bytes) else v for v in r] for r in rows[:limit]],
                "ms": round(ms, 2), "truncated": len(rows) > limit,
            }
        except (sqlite3.Error, sqlite3.Warning, MemoryError, OverflowError) as exc:
            text = str(exc)
            if text in ("not authorized", "authorization denied") or "prohibited" in text:
                text = "Консоль только для чтения: разрешён SELECT"
            elif text == "interrupted":
                text = f"Запрос остановлен: дольше {seconds:g} с"
            raise QueryError(text) from exc
        finally:
            con.close()

    def close(self) -> None:
        self._writer.close()


def _console_authorizer(action, arg1, arg2, _db, _trigger):
    if action == sqlite3.SQLITE_READ:
        if arg1 == "users" and arg2 == "token":
            return sqlite3.SQLITE_IGNORE  # вместо значения вернётся NULL
        return sqlite3.SQLITE_OK
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE):
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


class Transaction:
    """Запросы внутри одной транзакции. Повторы одного запроса в журнале складываются."""

    def __init__(self, db: Database, source: str) -> None:
        self.db, self.source = db, source
        self._stats: dict = {}

    def run(self, sql: str, params=()) -> sqlite3.Cursor:
        start = time.perf_counter()
        cur = self.db._writer.execute(sql, params)
        stat = self._stats.setdefault(sql, [0, 0.0, 0])
        stat[0] += 1
        stat[1] += (time.perf_counter() - start) * 1000
        stat[2] += max(cur.rowcount, 0)
        return cur

    def flush(self) -> None:
        for sql, (times, ms, rows) in self._stats.items():
            self.db.log(sql, ms, rows, self.source, times)
