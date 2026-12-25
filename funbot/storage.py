"""SQLite: настройки, выбранные лоты, таймеры, история."""
from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path

HISTORY_LIMIT = 500


class Storage:
    def __init__(self, path: Path | str, clock=time.time):
        self.clock = clock
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        if str(path) != ":memory:":
            os.chmod(path, 0o600)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS selected_categories (
                category_id INTEGER, subcategory_id INTEGER,
                PRIMARY KEY(category_id, subcategory_id));
            CREATE TABLE IF NOT EXISTS timers (
                category_id INTEGER PRIMARY KEY,
                cooldown_until REAL DEFAULT 0, next_check_at REAL DEFAULT 0,
                last_raised_at REAL DEFAULT 0, last_error TEXT DEFAULT '');
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL,
                name TEXT, status TEXT, detail TEXT);
        """)
        self.db.commit()

    def get(self, key, default=None):
        row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set(self, key, value):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, str(value)))

    def delete(self, key):
        with self.db:
            self.db.execute("DELETE FROM settings WHERE key=?", (key,))

    def selected(self) -> set[tuple[int, int]]:
        return set(self.db.execute(
            "SELECT category_id, subcategory_id FROM selected_categories").fetchall())

    def select(self, keys, enabled: bool):
        sql = ("INSERT OR IGNORE INTO selected_categories VALUES (?, ?)" if enabled else
               "DELETE FROM selected_categories WHERE category_id=? AND subcategory_id=?")
        with self.db:
            self.db.executemany(sql, list(keys))

    def clear_selection(self):
        with self.db:
            self.db.execute("DELETE FROM selected_categories")

    def timer(self, category_id: int) -> dict:
        row = self.db.execute(
            "SELECT cooldown_until, next_check_at, last_raised_at, last_error "
            "FROM timers WHERE category_id=?", (category_id,)).fetchone()
        row = row or (0, 0, 0, "")
        return dict(zip(("cooldown_until", "next_check_at", "last_raised_at", "last_error"), row))

    def save_timer(self, category_id: int, **changes):
        data = self.timer(category_id) | changes
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO timers VALUES (?, ?, ?, ?, ?)",
                (category_id, data["cooldown_until"], data["next_check_at"],
                 data["last_raised_at"], data["last_error"]))

    def reset_checks(self):
        """Забыть отложенные проверки после ошибок (кулдауны FunPay остаются)."""
        with self.db:
            self.db.execute("UPDATE timers SET next_check_at=cooldown_until, last_error=''")

    def clear_timers(self):
        with self.db:
            self.db.execute("DELETE FROM timers")

    def add_history(self, name: str, status: str, detail: str = ""):
        with self.db:
            self.db.execute("INSERT INTO history (ts, name, status, detail) VALUES (?, ?, ?, ?)",
                            (self.clock(), name, status, detail[:200]))
            self.db.execute("DELETE FROM history WHERE id <= (SELECT MAX(id) FROM history) - ?",
                            (HISTORY_LIMIT,))

    def history(self, limit=8):
        return self.db.execute(
            "SELECT ts, name, status, detail FROM history ORDER BY id DESC LIMIT ?",
            (limit,)).fetchall()

    def stats_since(self, ts: float) -> dict[str, int]:
        return dict(self.db.execute(
            "SELECT status, COUNT(*) FROM history WHERE ts>=? GROUP BY status", (ts,)).fetchall())
