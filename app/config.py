"""Настройки: переменные окружения, локально их можно положить в файл .env."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        name, sep, value = line.strip().partition("=")
        if sep and not name.startswith("#"):
            os.environ.setdefault(name.strip(), value.strip())


_load_env_file(ROOT / ".env")

DB_PATH = Path(os.getenv("DB_PATH") or ROOT / "data" / "analyzer.db")
DEMO_FILE = ROOT / "data" / "demo.jsonl.gz"

# Внешний поток данных. Если FEED_URL не задан, сайт работает в демо-режиме.
FEED_URL = os.getenv("FEED_URL", "")
FEED_ORIGIN = os.getenv("FEED_ORIGIN", "")
FEED_KEY_PAGE = os.getenv("FEED_KEY_PAGE", "")
FEED_KEY_PATTERN = os.getenv("FEED_KEY_PATTERN", "")

KEEP_HOURS = int(os.getenv("KEEP_HOURS", "24"))  # сколько хранить историю рынка
